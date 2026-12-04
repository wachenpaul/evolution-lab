"""Loopback HTTP surface for the two synthetic browser task families.

A trusted harness owns each fixture instance. The browser receives the public
task form and public state, while verification and reset stay in the harness.
"""

from __future__ import annotations

from html import escape
import re
from threading import RLock
from urllib.parse import parse_qsl

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .benchmarks import BenchmarkCase, BenchmarkError, Family
from .evaluation import Evaluation


_MAX_FORM_BYTES = 4096
_BROWSER_FAMILIES = {Family.ISSUE_TRIAGE, Family.CALENDAR_BOOKING}


def _label(name: str) -> str:
    return escape(name.replace('_', ' ').capitalize())


def _fields(values) -> str:
    return ''.join(f'<dt>{_label(name)}</dt><dd>{escape(str(value)) if value is not None else "Unset"}</dd>'
                   for name, value in values)


def _control(name: str, kind: type) -> str:
    safe = escape(name, quote=True)
    label = _label(name)
    if kind is int:
        value = '<input name="value" type="number" min="0" max="1000000" step="1" required>'
    elif kind is bool:
        value = '<select name="value"><option value="true">True</option><option value="false">False</option></select>'
    else:
        value = '<input name="value" type="text" maxlength="512" required>'
    return (
        f'<form method="post"><input type="hidden" name="action" value="{safe}">'
        f'<label>{label} {value}</label><button type="submit">Apply {label.lower()}</button></form>'
    )


class BrowserFixture:
    def __init__(self, case: BenchmarkCase):
        if type(case) is not BenchmarkCase or case.request.family not in _BROWSER_FAMILIES:
            raise BenchmarkError('browser surface requires a synthetic browser case')
        self._case = case
        self._lock = RLock()
        self._session = case.open_session()

    def reset(self) -> None:
        with self._lock:
            self._session = self._case.open_session()

    def evaluate(self) -> Evaluation:
        with self._lock:
            return self._case.evaluate(self._session)

    def apply_form(self, name: str, value: str) -> None:
        with self._lock:
            actions = dict(self._session.public_actions())
            kind = actions.get(name)
            if kind is str:
                parsed = value
            elif kind is int and re.fullmatch(r'[0-9]{1,7}', value):
                parsed = int(value)
            elif kind is bool and value in ('true', 'false'):
                parsed = value == 'true'
            else:
                raise BenchmarkError('invalid synthetic browser action')
            self._session.apply(name, parsed)

    def render(self) -> str:
        with self._lock:
            family = _label(self._case.request.family.value.replace('-', ' '))
            task = self._case.public_task
            public_fields = _fields(task.inputs)
            state = _fields(self._session.observe().items())
            controls = ''.join(_control(name, kind) for name, kind in self._session.public_actions())
            return f'''<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{family} · Synthetic fixture</title>
<style>
  body {{ margin: 2rem auto; padding: 0 1rem; max-width: 46rem; font: 1rem/1.5 system-ui; color: #24292c; background: #f9f8f2; }}
  section {{ border-block-start: 1px solid #d5d6cb; margin-block: 1.75rem; }}
  dt {{ font-weight: 600; }} dd {{ margin: 0 0 .5rem; }}
  form {{ display: flex; flex-wrap: wrap; align-items: end; gap: .75rem; margin-block: 1rem; }}
  label {{ display: grid; gap: .3rem; }} input, select, button {{ font: inherit; padding: .3rem .6rem; }}
</style>
<main><h1>{family}</h1>
<p>{escape(task.instructions)}</p><dl>{public_fields}</dl>
<section><h2>Actions</h2>{controls}</section>
<section><h2>Current state</h2><dl>{state}</dl></section>
</main></html>'''


def create_browser_fixture_app(fixture: BrowserFixture) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None,
                  telemetry={'tracing': False, 'metrics': False, 'logs': False})
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost'], www_redirect=False)

    def page() -> HTMLResponse:
        return HTMLResponse(fixture.render(), headers={
            'Cache-Control': 'no-store',
            'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
            'Referrer-Policy': 'same-origin',
            'X-Content-Type-Options': 'nosniff',
        })

    @app.get('/')
    def public_fixture():
        return page()

    @app.post('/')
    async def perform_action(request: Request):
        origin = request.headers.get('origin')
        if origin is not None and origin != f'{request.url.scheme}://{request.url.netloc}':
            raise HTTPException(403, 'Unapproved browser origin')
        content_type = request.headers.get('content-type', '').partition(';')[0]
        if content_type != 'application/x-www-form-urlencoded':
            raise HTTPException(415, 'Expected a fixture form')
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > _MAX_FORM_BYTES:
                raise HTTPException(413, 'Fixture form too large')
            raw.extend(part)
        try:
            pairs = parse_qsl(raw.decode('ascii'), strict_parsing=True, keep_blank_values=True,
                              max_num_fields=2, errors='strict')
            fields = dict(pairs)
            if len(pairs) != 2 or set(fields) != {'action', 'value'}:
                raise BenchmarkError('invalid fixture form')
            fixture.apply_form(fields['action'], fields['value'])
        except ValueError:
            raise HTTPException(422, 'Invalid fixture action') from None
        return page()

    return app
