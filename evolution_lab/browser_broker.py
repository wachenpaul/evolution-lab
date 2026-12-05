"""Headless Chromium on the trusted host, driven through validated actions.

Owner decision: the browser runs on the host. It never reaches a network:

- The DevTools protocol travels over a private pipe (``--remote-debugging-pipe``),
  so no debugging port is opened.
- Every request the page makes is paused by ``Fetch`` interception and answered
  from the trusted ``BrowserFixture`` object in this process. Requests for any
  other origin fail. A closed proxy and a resolver rule that maps every host to
  a failure guard against requests that interception would miss.
- When the supervisor runs as root, Chromium starts as ``nobody`` through
  ``setpriv`` so that its own sandbox stays enabled. ``--no-sandbox`` is never
  passed.

The model only sends element indexes and text values. The broker runs fixed
scripts and passes those values as JSON data, never as code. The fixture state
and its verifier stay in the trusted process.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import select
import shutil
import signal
import tempfile
from threading import Event
import time
from urllib.parse import parse_qsl, urlsplit

from .benchmarks import BenchmarkError
from .browser_fixture import BrowserFixture


FIXTURE_ORIGIN = 'http://fixture.evolution-lab.invalid'
FIXTURE_URL = f'{FIXTURE_ORIGIN}/'
# Optional observation and action caps; None means unlimited.
MAX_ELEMENTS = None
MAX_TEXT = None
MAX_FIELD_TEXT = None
MAX_OPTIONS = None
MAX_VALUE = None
MAX_MESSAGE_BYTES = 4 * 1024 * 1024
_NOBODY = (65534, 65534)
_SETPRIV = Path('/usr/bin/setpriv')
_INDEX_ATTRIBUTE = 'data-evolution-lab-index'
_CSP = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
_FLAGS = (
    '--headless', '--remote-debugging-pipe', '--no-first-run', '--no-default-browser-check', '--disable-gpu',
    '--disable-dev-shm-usage', '--disable-extensions', '--disable-sync', '--disable-background-networking',
    '--disable-component-update', '--disable-default-apps', '--disable-breakpad', '--disable-domain-reliability',
    '--metrics-recording-only', '--mute-audio', '--dns-prefetch-disable', '--no-pings',
    '--proxy-server=127.0.0.1:9', '--proxy-bypass-list=<-loopback>', '--host-resolver-rules=MAP * ~NOTFOUND',
    '--disable-features=MediaRouter,OptimizationHints,Translate,InterestFeedContentSuggestions',
)


def valid_action_arguments(index, value) -> bool:
    """Check an element index and value against the optional caps."""
    return (type(index) is int and index >= 0 and (MAX_ELEMENTS is None or index < MAX_ELEMENTS)
            and type(value) is str and (MAX_VALUE is None or len(value) <= MAX_VALUE))


_OBSERVE = '''(() => {
  const attribute = %s;
  const [maxElements, maxText, maxField, maxOptions] = %s;
  const cap = (items, limit) => limit === null ? items : items.slice(0, limit);
  const nodes = cap(Array.from(document.querySelectorAll(
    'input:not([type=hidden]), select, textarea, button, a[href]')), maxElements);
  const text = (value, limit) => cap(String(value || '').replace(/\\s+/g, ' ').trim(), limit);
  const elements = nodes.map((element, index) => {
    element.setAttribute(attribute, String(index));
    const tag = element.tagName.toLowerCase();
    const label = element.labels && element.labels.length ? element.labels[0].innerText
      : element.getAttribute('aria-label') || element.innerText || element.getAttribute('name');
    const editable = tag === 'input' || tag === 'textarea' || tag === 'select';
    return {index, tag, type: tag === 'input' ? element.type : null, label: text(label, maxField),
            value: editable ? text(element.value, maxField) : null,
            options: tag === 'select' ? cap(Array.from(element.options), maxOptions).map((item) => item.value) : null};
  });
  return {title: text(document.title, maxField), text: text(document.body && document.body.innerText, maxText), elements};
})()''' % (json.dumps(_INDEX_ATTRIBUTE), json.dumps([MAX_ELEMENTS, MAX_TEXT, MAX_FIELD_TEXT, MAX_OPTIONS]))

_ACT = '''((attribute, index, kind, value) => {
  const element = document.querySelector('[' + attribute + '="' + index + '"]');
  if (!element) return 'missing';
  const tag = element.tagName.toLowerCase();
  if (kind === 'fill') {
    if (!(tag === 'textarea' || (tag === 'input' && !['checkbox', 'radio', 'submit', 'button', 'file', 'image', 'reset'].includes(element.type)))) return 'invalid';
    element.focus();
    element.value = value;
    element.dispatchEvent(new Event('input', {bubbles: true}));
    element.dispatchEvent(new Event('change', {bubbles: true}));
    return 'ok';
  }
  if (kind === 'select') {
    if (tag !== 'select' || !Array.from(element.options).some((item) => item.value === value)) return 'invalid';
    element.value = value;
    element.dispatchEvent(new Event('change', {bubbles: true}));
    return 'ok';
  }
  if (kind === 'click') {
    element.click();
    return 'ok';
  }
  return 'invalid';
})'''


class BrowserError(RuntimeError):
    """The browser could not be started, controlled or retired safely."""


@dataclass(frozen=True, slots=True)
class BrowserActionResult:
    accepted: bool
    page: dict = field(repr=False)


def _check(deadline: float, cancellation: Event | None) -> float:
    if cancellation is not None and cancellation.is_set():
        raise InterruptedError('browser session cancelled')
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('browser session deadline elapsed')
    return remaining


@dataclass(frozen=True, slots=True)
class ChromiumLauncher:
    """An operator-approved headless Chromium executable on this host."""

    executable: Path

    def __post_init__(self):
        path = self.executable
        if (not isinstance(path, Path) or not path.is_absolute() or not path.is_file()
                or not os.access(path, os.X_OK)):
            raise BrowserError('Chromium requires an absolute approved executable path')
        if os.geteuid() == 0 and not (_SETPRIV.is_file() and os.access(_SETPRIV, os.X_OK)):
            raise BrowserError('a root supervisor needs setpriv to start Chromium without root privileges')

    @classmethod
    def from_environment(cls) -> ChromiumLauncher:
        configured = os.environ.get('EVOLUTION_LAB_CHROMIUM')
        if not configured:
            raise BrowserError('set EVOLUTION_LAB_CHROMIUM to the approved headless Chromium executable')
        return cls(Path(configured))

    def open(self, fixture: BrowserFixture, *, deadline: float, cancellation: Event | None = None) -> BrowserSession:
        return BrowserSession(self, fixture, deadline=deadline, cancellation=cancellation)


class BrowserSession:
    """One fresh browser profile and page bound to one trusted fixture."""

    def __init__(self, launcher: ChromiumLauncher, fixture: BrowserFixture, *, deadline: float,
                 cancellation: Event | None = None):
        if type(launcher) is not ChromiumLauncher or type(fixture) is not BrowserFixture:
            raise BrowserError('typed launcher and trusted browser fixture required')
        self._fixture = fixture
        self._deadline = deadline
        self._cancellation = cancellation
        self._buffer = b''
        self._next_id = 0
        self._session_id: str | None = None
        self._loading = False
        self.blocked_requests = 0
        self.fixture_requests = 0
        self._pid: int | None = None
        self._profile = tempfile.mkdtemp(prefix='evolution-lab-browser-')
        try:
            self._spawn(launcher)
            self._attach()
            self._navigate()
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> BrowserSession:
        return self

    def __exit__(self, *_):
        self.close()

    # Process and transport -------------------------------------------------

    def _spawn(self, launcher: ChromiumLauncher) -> None:
        argv = [str(launcher.executable), *_FLAGS, f'--user-data-dir={self._profile}', 'about:blank']
        if os.geteuid() == 0:
            os.chown(self._profile, *_NOBODY)
            argv = [str(_SETPRIV), f'--reuid={_NOBODY[0]}', f'--regid={_NOBODY[1]}', '--clear-groups', '--', *argv]
        os.chmod(self._profile, 0o700)
        commands_read, self._commands = os.pipe()
        self._responses, responses_write = os.pipe()
        actions = [(os.POSIX_SPAWN_DUP2, commands_read, 3), (os.POSIX_SPAWN_DUP2, responses_write, 4),
                   (os.POSIX_SPAWN_OPEN, 0, '/dev/null', os.O_RDONLY, 0),
                   (os.POSIX_SPAWN_OPEN, 1, '/dev/null', os.O_WRONLY, 0), (os.POSIX_SPAWN_DUP2, 1, 2)]
        environment = {'PATH': '/usr/bin:/bin', 'HOME': self._profile, 'LANG': 'C.UTF-8', 'TZ': 'UTC'}
        try:
            self._pid = os.posix_spawn(argv[0], argv, environment, file_actions=actions, setpgroup=0)
        except OSError:
            raise BrowserError('Chromium could not be started') from None
        finally:
            os.close(commands_read)
            os.close(responses_write)

    def _send(self, method: str, params: dict | None = None, *, session: bool = True) -> int:
        self._next_id += 1
        message = {'id': self._next_id, 'method': method, 'params': params or {}}
        if session and self._session_id is not None:
            message['sessionId'] = self._session_id
        data = json.dumps(message, ensure_ascii=True, separators=(',', ':')).encode('ascii') + b'\0'
        while data:
            _check(self._deadline, self._cancellation)
            try:
                data = data[os.write(self._commands, data):]
            except BrokenPipeError:
                raise BrowserError('Chromium closed its control pipe') from None
        return self._next_id

    def _messages(self, timeout: float):
        """Yield decoded messages that arrive within the timeout."""
        end = time.monotonic() + timeout
        while True:
            while b'\0' in self._buffer:
                raw, self._buffer = self._buffer.split(b'\0', 1)
                try:
                    yield json.loads(raw)
                except ValueError:
                    raise BrowserError('Chromium sent an invalid protocol message') from None
            remaining = min(end - time.monotonic(), _check(self._deadline, self._cancellation))
            if remaining <= 0:
                return
            ready, _, _ = select.select([self._responses], [], [], min(remaining, .05))
            if ready:
                chunk = os.read(self._responses, 65536)
                if not chunk:
                    raise BrowserError('Chromium closed its protocol pipe')
                self._buffer += chunk
                if len(self._buffer) > MAX_MESSAGE_BYTES:
                    raise BrowserError('Chromium protocol message exceeds the size limit')

    def _call(self, method: str, params: dict | None = None, *, session: bool = True) -> dict:
        identifier = self._send(method, params, session=session)
        while True:
            for message in self._messages(30):
                if message.get('id') == identifier:
                    if 'error' in message or type(message.get('result')) is not dict:
                        raise BrowserError(f'Chromium rejected {method}')
                    return message['result']
                self._event(message)

    def _pump(self, seconds: float) -> None:
        for message in self._messages(seconds):
            self._event(message)

    # Request interception --------------------------------------------------

    def _event(self, message: dict) -> None:
        method = message.get('method')
        params = message.get('params') if type(message.get('params')) is dict else {}
        if method == 'Fetch.requestPaused':
            self._answer(params)
        elif method == 'Page.frameStartedLoading':
            self._loading = True
        elif method == 'Page.loadEventFired':
            self._loading = False
        elif method == 'Target.detachedFromTarget' or method == 'Inspector.detached':
            raise BrowserError('Chromium detached the fixture page')

    def _answer(self, params: dict) -> None:
        request_id = params.get('requestId')
        request = params.get('request') if type(params.get('request')) is dict else {}
        url = request.get('url')
        if type(request_id) is not str or type(url) is not str:
            raise BrowserError('Chromium paused an invalid request')
        parts = urlsplit(url)
        if f'{parts.scheme}://{parts.netloc}' != FIXTURE_ORIGIN:
            self.blocked_requests += 1
            self._send('Fetch.failRequest', {'requestId': request_id, 'errorReason': 'BlockedByClient'})
            return
        self.fixture_requests += 1
        status, body = self._fixture_response(parts.path, parts.query, request)
        headers = [{'name': 'Content-Type', 'value': 'text/html; charset=utf-8'},
                   {'name': 'Cache-Control', 'value': 'no-store'},
                   {'name': 'Content-Security-Policy', 'value': _CSP},
                   {'name': 'X-Content-Type-Options', 'value': 'nosniff'}]
        self._send('Fetch.fulfillRequest', {'requestId': request_id, 'responseCode': status, 'responseHeaders': headers,
                                            'body': base64.b64encode(body.encode('utf-8')).decode('ascii')})

    def _fixture_response(self, path: str, query: str, request: dict) -> tuple[int, str]:
        if path != '/' or query:
            return 404, '<!doctype html><title>Not found</title><p>Not found.</p>'
        method = request.get('method')
        if method == 'GET':
            return 200, self._fixture.render()
        if method != 'POST':
            return 405, '<!doctype html><title>Unsupported</title><p>Unsupported request.</p>'
        headers = request.get('headers') if type(request.get('headers')) is dict else {}
        content_type = next((value for name, value in headers.items() if name.lower() == 'content-type'), '')
        if type(content_type) is not str or content_type.partition(';')[0].strip() != 'application/x-www-form-urlencoded':
            return 415, '<!doctype html><title>Unsupported</title><p>Expected a fixture form.</p>'
        raw = self._post_data(request)
        try:
            pairs = parse_qsl(raw.decode('ascii'), strict_parsing=True, keep_blank_values=True, max_num_fields=2,
                              errors='strict')
            fields = dict(pairs)
            if len(pairs) != 2 or set(fields) != {'action', 'value'}:
                raise BenchmarkError('invalid fixture form')
            self._fixture.apply_form(fields['action'], fields['value'])
        except (ValueError, UnicodeDecodeError):
            return 422, self._fixture.render()
        return 200, self._fixture.render()

    @staticmethod
    def _post_data(request: dict) -> bytes:
        entries = request.get('postDataEntries')
        if type(entries) is list:
            data = b''
            for entry in entries:
                encoded = entry.get('bytes') if type(entry) is dict else None
                if type(encoded) is str:
                    data += base64.b64decode(encoded, validate=True)
            if len(data) <= 4096:
                return data
        text = request.get('postData')
        if type(text) is str and len(text) <= 4096:
            return text.encode('utf-8')
        return b''

    # Page control ------------------------------------------------------------

    def _attach(self) -> None:
        target = self._call('Target.createTarget', {'url': 'about:blank'}, session=False)
        attached = self._call('Target.attachToTarget', {'targetId': target.get('targetId'), 'flatten': True},
                              session=False)
        if type(attached.get('sessionId')) is not str:
            raise BrowserError('Chromium did not attach the fixture page')
        self._session_id = attached['sessionId']
        self._call('Page.enable')
        self._call('Fetch.enable', {'patterns': [{'urlPattern': '*', 'requestStage': 'Request'}]})

    def _settle(self) -> None:
        self._pump(.15)
        while self._loading:
            self._pump(.05)

    def _navigate(self) -> None:
        self._loading = True
        result = self._call('Page.navigate', {'url': FIXTURE_URL})
        if result.get('errorText'):
            raise BrowserError('fixture page could not be loaded')
        self._settle()

    def _evaluate(self, expression: str):
        result = self._call('Runtime.evaluate', {'expression': expression, 'returnByValue': True,
                                                 'awaitPromise': False, 'userGesture': True})
        if 'exceptionDetails' in result or type(result.get('result')) is not dict:
            raise BrowserError('fixture page script failed')
        return result['result'].get('value')

    def observe(self) -> dict:
        """Return the page title, text and indexed interactive elements."""
        page = self._evaluate(_OBSERVE)
        if type(page) is not dict or type(page.get('elements')) is not list:
            raise BrowserError('invalid fixture page observation')
        return page

    def act(self, kind: str, index: int, value: str = '') -> BrowserActionResult:
        """Fill, select or click one element from the latest observation."""
        if (kind not in ('fill', 'select', 'click') or not valid_action_arguments(index, value)):
            raise ValueError('invalid browser action')
        arguments = json.dumps([_INDEX_ATTRIBUTE, index, kind, value], ensure_ascii=True)
        outcome = self._evaluate(f'{_ACT}(...{arguments})')
        if kind == 'click' and outcome == 'ok':
            self._settle()
        return BrowserActionResult(outcome == 'ok', self.observe())

    def close(self) -> None:
        """End every Chromium process of this session and delete its profile."""
        pid, self._pid = self._pid, None
        if pid is not None:
            try:
                self._send('Browser.close', session=False)
            except (BrowserError, TimeoutError, InterruptedError, OSError):
                pass
            end = time.monotonic() + 3
            while time.monotonic() < end:
                finished, _ = os.waitpid(pid, os.WNOHANG)
                if finished:
                    break
                time.sleep(.02)
            else:
                try:
                    os.killpg(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        for descriptor in ('_commands', '_responses'):
            fd = getattr(self, descriptor, None)
            if fd is not None:
                os.close(fd)
                setattr(self, descriptor, None)
        shutil.rmtree(self._profile, ignore_errors=True)
