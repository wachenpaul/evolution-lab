"""Loopback management API for the trusted ledger and operator."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
import hmac
import json
from pathlib import Path
from typing import Annotated, Literal, Protocol, TYPE_CHECKING

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .archive import ArchiveError
from .artifacts import ArtifactKind
from .capabilities import CapabilityGraph, CapabilityKind
from .api_models import (
    ActivityEvent, ArtifactRecord, AuditEvent, CommandInput, CurriculumDetail, CurriculumReport,
    FactoryDecisionInput, FactoryReviewDetail, Health,
    Job, Metric, MutationDecisionInput, MutationReviewDetail, Page, PreflightInput, Record, RunControl, RunInput,
    SchedulerInput, Window,
)
from .control import ControlError, ControlLedger
from .curriculum import FactoryDecision, FactoryRecord, FactoryState
from .evidence import EvidenceOutcome
from .experience import Opportunity, mine_experience
from .factory_store import FactoryStore, FactoryStoreError
from .mutation_reviews import MutationReviewStore, ReviewError, ReviewReceipt, ReviewState
from .observer import SummaryStatus, TrainingActivitySummary, summarize_training_activity
from .run_manifest import AdmissionBudget, MAX_SAFE_INTEGER, RunManifest

if TYPE_CHECKING:
    from .archive import ActivityArchive
    from .metrics import MetricStore
    from .registries import ProfileDeclaration


LOCAL_ORIGIN = 'http://127.0.0.1:8765'
MAX_BODY_BYTES = 16_384
PageLimit = Annotated[int, Query(ge=1, le=100)]
NameCursor = Annotated[str, Query(max_length=256)]
EventCursor = Annotated[int, Query(ge=0, le=MAX_SAFE_INTEGER)]


@dataclass(frozen=True, slots=True)
class PreflightDecision:
    report_ref: str
    passed: bool


class RuntimeAccess(Protocol):
    """Trusted process-local preflight and approval hooks."""

    def preflight(self, run: Mapping) -> PreflightDecision: ...

    def authorize(self, action: Literal['start', 'resume'], run: Mapping) -> bool: ...


class BoundedControlBody:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope['type'] != 'http' or not scope['path'].startswith('/api/v1/')
                or scope['method'] not in ('POST', 'PATCH')):
            await self.app(scope, receive, send)
            return
        body = bytearray()
        while True:
            chunk = await receive()
            if chunk['type'] == 'http.disconnect':
                return
            data = chunk.get('body', b'')
            if len(body) + len(data) > MAX_BODY_BYTES:
                await JSONResponse({'detail': 'Request body too large'}, status_code=413)(scope, receive, send)
                return
            body.extend(data)
            if not chunk.get('more_body', False):
                break

        message = {'type': 'http.request', 'body': bytes(body), 'more_body': False}

        async def replay():
            nonlocal message
            if message is not None:
                saved, message = message, None
                return saved
            return await receive()

        await self.app(scope, replay, send)


AUDIT_FIELDS = {
    'run.created': ('manifest_hash',),
    'preflight.recorded': ('passed',),
    'command.applied': ('id', 'action', 'revision', 'state'),
    'scheduler.changed': ('slots', 'revision'),
    'job.reserved': ('job_id', 'tokens', 'steps', 'deadline'),
    'job.recovery_required': ('job_id',),
    'job.settled': ('job_id', 'outcome', 'tokens', 'steps', 'unknown_tokens', 'unknown_steps', 'overrun'),
    'budget.violation': ('job_id',),
    'supervisor.idle_verified': ('state',),
}


def _audit_view(event: dict) -> AuditEvent:
    payload = event['payload']
    project = {key: payload[key] for key in AUDIT_FIELDS.get(event['kind'], ()) if key in payload}
    return AuditEvent.model_validate({**event, 'payload': project})


def _control_view(row: dict) -> RunControl:
    mode = row['manifest'].get('mode')
    return RunControl.model_validate({**row, 'mode': 'synthetic-fixtures' if mode == 'synthetic-fixtures' else None})


def _factory_detail(item: FactoryRecord, revision: int) -> FactoryReviewDetail:
    evidence = item.validation
    return FactoryReviewDetail(
        revision=revision, id=item.draft.sha256, family=item.draft.family, version=item.draft.version,
        state=item.state.value, editable=item.state is FactoryState.VALIDATED,
        report_sha256=evidence.report_sha256 if evidence else None,
        reference_passed=evidence.reference_passed if evidence else None,
        verifier_reviewed=evidence.verifier_reviewed if evidence else None,
        negative_cases=evidence.negative_cases if evidence else None,
        negatives_rejected=evidence.negatives_rejected if evidence else None,
    )


def _mutation_detail(item: ReviewReceipt) -> MutationReviewDetail:
    return MutationReviewDetail(
        revision=item.revision, id=item.id, parent_sha256=item.parent_sha256, child_sha256=item.child_sha256,
        state=item.state.value, outcome=item.outcome.value,
        editable=item.state in (ReviewState.TRAIN_RECORDED, ReviewState.HOLDOUT_RECORDED),
        can_approve=item.state is ReviewState.HOLDOUT_RECORDED and item.outcome is EvidenceOutcome.VERIFIED_GAIN,
    )


def _last_event_id(value: str | None) -> int:
    if value is None:
        return 0
    if not value.isascii() or not value.isdecimal() or len(value) > 16 or int(value) > MAX_SAFE_INTEGER:
        raise HTTPException(422, 'Invalid Last-Event-ID')
    return int(value)


def validate_management_token(token: str | None) -> None:
    if token is not None and (len(token) < 32 or not token.isascii() or not token.isprintable()
                              or any(character.isspace() for character in token)):
        raise ValueError('Management token must contain at least 32 printable ASCII characters without spaces')


def create_app(ledger: ControlLedger, *, token: str | None = None, control_origin: str = LOCAL_ORIGIN,
               runtime: RuntimeAccess | None = None, web_directory: Path | None = None,
               metrics_store: MetricStore | None = None, activity_archive: ActivityArchive | None = None,
               review_store: MutationReviewStore | None = None, factory_store: FactoryStore | None = None,
               capability_graph: CapabilityGraph | None = None, profiles: tuple[ProfileDeclaration, ...] = (),
               loop_root: Path | None = None) -> FastAPI:
    """Build the local API. A deployment without a runtime cannot start a run."""
    validate_management_token(token)
    app = FastAPI(title='Evolution Lab', version='1', docs_url=None, redoc_url=None, openapi_url=None,
                  telemetry={'tracing': False, 'metrics': False, 'logs': False})
    app.add_middleware(BoundedControlBody)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost'], www_redirect=False)

    @app.middleware('http')
    async def response_headers(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith('/api/v1/'):
            response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request: Request, exc: RequestValidationError):
        return JSONResponse({'detail': 'Invalid request'}, status_code=422)

    @app.exception_handler(ControlError)
    async def rejected_control(request: Request, exc: ControlError):
        if str(exc) == 'unknown run':
            status = 404
        elif str(exc) in ('invalid token_limit', 'invalid step_limit', 'invalid max_jobs', 'invalid wall_seconds'):
            status = 422
        else:
            status = 409
        return JSONResponse({'detail': str(exc)}, status_code=status)

    @app.exception_handler(ArchiveError)
    async def unavailable_archive(request: Request, exc: ArchiveError):
        return JSONResponse({'detail': 'Local activity archive unavailable'}, status_code=503)

    def require_token(authorization: str | None):
        if (authorization is None or token is None or not authorization.isascii()
                or not hmac.compare_digest(authorization, f'Bearer {token}')):
            raise HTTPException(401, 'Local operator token required', headers={'WWW-Authenticate': 'Bearer'})

    def authorize_read(authorization: Annotated[str | None, Header()] = None):
        if token is not None:
            require_token(authorization)

    def authorize_write(authorization: Annotated[str | None, Header()] = None,
                        origin: Annotated[str | None, Header()] = None):
        if token is None:
            raise HTTPException(403, 'Management writes are disabled')
        require_token(authorization)
        if origin is not None and origin != control_origin:
            raise HTTPException(403, 'Unapproved browser origin')

    @app.get('/api/v1/health')
    def health() -> Health:
        return Health(runtime_enabled=runtime is not None)

    routes = APIRouter(prefix='/api/v1', dependencies=[Depends(authorize_read)])
    write = [Depends(authorize_write)]

    @routes.get('/runs')
    def runs(after: NameCursor = '', limit: PageLimit = 100) -> Page[RunControl]:
        records = ledger.runs(after=after, limit=limit + 1)
        return Page(items=[_control_view(row) for row in records[:limit]],
                    next_cursor=records[limit - 1]['id'] if len(records) > limit else None)

    @routes.post('/runs', status_code=201, dependencies=write)
    def create_run(body: RunInput) -> RunControl:
        budget = body.manifest.budget.model_dump()
        metadata = body.manifest.model_dump(exclude={'budget', 'schema_version'})
        manifest = RunManifest(**metadata, budget=AdmissionBudget(**budget))
        return _control_view(ledger.create(body.id, manifest=manifest, **budget))

    @routes.get('/runs/{run_id}/control')
    @routes.get('/runs/{run_id}')
    def control(run_id: str) -> RunControl:
        return _control_view(ledger.view(run_id))

    @routes.post('/runs/{run_id}/preflight', dependencies=write)
    def preflight(run_id: str, body: PreflightInput) -> RunControl:
        if runtime is None:
            raise HTTPException(403, 'Trusted preflight is unavailable')
        run = ledger.view(run_id)
        if run['revision'] != body.expected_revision or run['state'] not in ('DRAFT', 'PREFLIGHT', 'READY'):
            raise HTTPException(409, 'Stale revision or invalid preflight state')
        result = runtime.preflight(run)
        updated = ledger.preflight(run_id, expected_revision=body.expected_revision,
                                   report_ref=result.report_ref, passed=result.passed)
        return _control_view(updated)

    @routes.post('/runs/{run_id}/commands', dependencies=write)
    def command(run_id: str, body: CommandInput) -> RunControl:
        command = body.model_dump()
        command.update(actor='local-operator', checkpoint_verified=body.action == 'resume')
        receipt = ledger.command_receipt(run_id, **command)
        if receipt is not None:
            return _control_view(receipt)
        if body.action in ('start', 'resume'):
            if runtime is None or runtime.authorize(body.action, ledger.view(run_id)) is not True:
                raise HTTPException(403, 'Trusted runtime approval is required')
        resume = getattr(runtime, 'resume_command', None)
        if body.action == 'resume' and resume is not None:
            return _control_view(resume(run_id, command))
        return _control_view(ledger.command(run_id, **command))

    @routes.patch('/runs/{run_id}/scheduler', dependencies=write)
    def scheduler(run_id: str, body: SchedulerInput) -> RunControl:
        return _control_view(ledger.adjust_scheduler(run_id, **body.model_dump()))

    @routes.get('/runs/{run_id}/jobs')
    def jobs(run_id: str, after: NameCursor = '', limit: PageLimit = 100) -> Page[Job]:
        records = ledger.jobs(run_id, after=after, limit=limit + 1)
        return Page(items=[Job.model_validate(row) for row in records[:limit]],
                    next_cursor=records[limit - 1]['id'] if len(records) > limit else None)

    @routes.get('/runs/{run_id}/audit')
    def audit(run_id: str, after: EventCursor = 0, limit: PageLimit = 100) -> Page[AuditEvent]:
        records = ledger.events(run_id, after=after, limit=limit + 1)
        return Page(items=[_audit_view(row) for row in records[:limit]],
                    next_cursor=records[limit - 1]['seq'] if len(records) > limit else None)

    @routes.get('/runs/{run_id}/events', response_class=Response)
    def events(run_id: str, after: EventCursor = 0,
               last_event_id: Annotated[str | None, Header()] = None) -> Response:
        records = ledger.events(run_id, after=max(after, _last_event_id(last_event_id)))
        fragments = ['retry: 1500\n\n']
        for row in records:
            public = _audit_view(row)
            fragments.append(f'id: {public.seq}\nevent: run-event\ndata: {public.model_dump_json()}\n\n')
        if not records:
            fragments.append(': idle\n\n')
        return Response(''.join(fragments), media_type='text/event-stream')

    @routes.get('/runs/{run_id}/metrics')
    def metrics(run_id: str, window: Window = 'run') -> Page[Metric]:
        ledger.view(run_id)
        samples = () if metrics_store is None else metrics_store.samples(run_id, window=window)
        return Page(items=[Metric.model_validate(asdict(sample)) for sample in samples])

    @routes.get('/runs/{run_id}/activity')
    def activity(run_id: str, after: EventCursor = 0, limit: PageLimit = 100) -> Page[ActivityEvent]:
        ledger.view(run_id)
        if activity_archive is None:
            return Page(items=[])
        try:
            records = activity_archive.replay(run_id, after=after, limit=limit + 1)
        except ValueError:
            raise HTTPException(422, 'Invalid activity cursor or run identifier') from None
        return Page(items=[
            ActivityEvent(cursor=row.cursor, occurred_at=row.occurred_at, run_id=row.run_id, kind=row.kind.value,
                          job_id=row.job_id, turn_id=row.turn_id, generation_id=row.generation_id, step=row.step)
            for row in records[:limit]
        ], next_cursor=records[limit - 1].cursor if len(records) > limit else None)

    @routes.get('/runs/{run_id}/observer')
    def observer(run_id: str, after: EventCursor = 0, limit: PageLimit = 50) -> TrainingActivitySummary:
        ledger.view(run_id)
        if activity_archive is None:
            return TrainingActivitySummary(run_id, SummaryStatus.UNAVAILABLE)
        try:
            return summarize_training_activity(activity_archive, run_id, after=after, limit=limit)
        except ValueError:
            raise HTTPException(422, 'Invalid observer cursor or run identifier') from None

    @routes.get('/runs/{run_id}/experience')
    def experience(run_id: str) -> Page[Opportunity]:
        ledger.view(run_id)
        if activity_archive is None:
            return Page(items=[])
        if token is None:
            raise HTTPException(403, 'Operator access is required for training opportunities')
        try:
            traces = activity_archive.approved_traces(run_id)
            return Page(items=list(mine_experience(traces)))
        except ValueError:
            raise HTTPException(422, 'Invalid training experience data') from None

    @routes.get('/runs/{run_id}/curriculum')
    def curriculum(run_id: str) -> CurriculumDetail:
        run = ledger.view(run_id)
        if token is None:
            raise HTTPException(403, 'Operator access is required for curriculum evidence')
        if activity_archive is None or run['manifest'].get('mode') != 'synthetic-fixtures':
            return CurriculumDetail()
        try:
            found = activity_archive.read_run_report(run_id, 'fixture-report.json')
            if found is None:
                return CurriculumDetail()
            artifact, contents = found
            data = json.loads(contents)
            if type(data) is not dict or data.get('id') != run_id or data.get('suite_sha256') != run['manifest']['suite_sha256']:
                raise ValueError('run report identity mismatch')
            if data.get('curriculum') is None:
                return CurriculumDetail()
            report = CurriculumReport.model_validate(data['curriculum'])
            if report.suite_sha256 != data['suite_sha256']:
                raise ValueError('curriculum suite identity mismatch')
            return CurriculumDetail(source_sha256=artifact.blob.sha256, report=report)
        except (ValueError, KeyError, RecursionError):
            raise HTTPException(503, 'Curriculum evidence is unavailable') from None

    @routes.get('/runs/{run_id}/evolution')
    def evolution(run_id: str, after: NameCursor = '', limit: PageLimit = 100) -> Page[Record]:
        run = ledger.view(run_id)
        candidate = run['manifest'].get('candidate_sha256')
        if review_store is None or candidate is None:
            return Page(items=[])
        if token is None:
            raise HTTPException(403, 'Operator access is required for mutation reviews')
        try:
            records = review_store.operator_reviews(candidate, after=after, limit=limit + 1)
        except ReviewError:
            raise HTTPException(422, 'Invalid mutation review query') from None
        return Page(items=[
            Record(id=item.id, label=f'{item.parent_sha256[:12]} → {item.child_sha256[:12]}',
                   kind='mutation review', status=item.state.value, detail=item.outcome.value.replace('_', ' '))
            for item in records[:limit]
        ], next_cursor=records[limit - 1].id if len(records) > limit else None)

    def find_mutation(run_id: str, review_id: str) -> ReviewReceipt:
        run = ledger.view(run_id)
        if token is None:
            raise HTTPException(403, 'Operator access is required for mutation reviews')
        candidate = run['manifest'].get('candidate_sha256')
        if review_store is None or candidate is None:
            raise HTTPException(404, 'Mutation review unavailable')
        try:
            receipt = review_store.operator_review(review_id)
        except ReviewError:
            raise HTTPException(404, 'Mutation review unavailable') from None
        if receipt.child_sha256 != candidate:
            raise HTTPException(404, 'Mutation review unavailable')
        return receipt

    @routes.get('/runs/{run_id}/evolution/{review_id}')
    def mutation_review(run_id: str, review_id: str) -> MutationReviewDetail:
        return _mutation_detail(find_mutation(run_id, review_id))

    @routes.post('/runs/{run_id}/evolution/{review_id}/decision', dependencies=write)
    def decide_mutation(run_id: str, review_id: str, body: MutationDecisionInput) -> MutationReviewDetail:
        find_mutation(run_id, review_id)
        assert review_store is not None
        try:
            result = review_store.decide(review_id, expected_revision=body.expected_revision, approve=body.approve,
                                         reviewer='local-operator', reason=body.reason)
        except ReviewError as error:
            raise HTTPException(409, str(error)) from None
        return _mutation_detail(result)

    @routes.get('/runs/{run_id}/artifacts')
    def artifacts(run_id: str, after: EventCursor = 0, limit: PageLimit = 100) -> Page[ArtifactRecord]:
        ledger.view(run_id)
        if activity_archive is None:
            return Page(items=[])
        if token is None:
            raise HTTPException(403, 'Operator access is required for artifacts')
        try:
            records = activity_archive.artifacts(run_id, after=after, limit=limit + 1)
        except ValueError:
            raise HTTPException(422, 'Invalid artifact query') from None
        return Page(items=[
            ArtifactRecord(id=item.id, name=item.info.name, kind=item.info.kind.value, size=item.blob.size,
                           sha256=item.blob.sha256, occurred_at=item.occurred_at, job_id=item.job_id,
                           snapshot_sha256=item.snapshot_sha256)
            for item in records[:limit]
        ], next_cursor=records[limit - 1].id if len(records) > limit else None)

    @routes.get('/runs/{run_id}/artifacts/{artifact_id}', response_class=Response)
    def artifact(run_id: str, artifact_id: int, preview: bool = False) -> Response:
        ledger.view(run_id)
        if token is None:
            raise HTTPException(403, 'Operator access is required for artifacts')
        try:
            found = activity_archive.read_artifact(run_id, artifact_id) if activity_archive is not None else None
        except ValueError:
            raise HTTPException(422, 'Invalid artifact query') from None
        if found is None:
            raise HTTPException(404, 'Artifact unavailable')
        record, contents = found
        if preview:
            if record.info.kind is ArtifactKind.SNAPSHOT:
                raise HTTPException(415, 'Snapshot archives are downloadable')
            if record.info.kind is ArtifactKind.PNG:
                content_type = 'image/png'
            elif len(contents) <= 256 * 1024:
                content_type = 'text/plain'
            else:
                raise HTTPException(413, 'Text exceeds the preview limit')
            headers = {'Content-Security-Policy': "default-src 'none'; sandbox"}
        else:
            content_type = 'application/octet-stream'
            headers = {'Content-Disposition': f'attachment; filename="{record.info.name}"'}
        return Response(contents, media_type=content_type, headers=headers)

    @routes.get('/benchmarks')
    def benchmarks() -> Page[Record]:
        from .benchmarks import Family

        return Page(items=[
            Record(id=family.value, label=family.value.replace('-', ' ').title(), kind='synthetic fixture',
                   status='available', detail=('L1–L6 pilot fixtures' if family is Family.RELEASE_HANDOFF
                                               else 'Deterministic L1–L3 fixtures'))
            for family in Family
        ])

    @routes.get('/factory')
    def factory(after: NameCursor = '', limit: PageLimit = 100) -> Page[Record]:
        if factory_store is None:
            return Page(items=[])
        if token is None:
            raise HTTPException(403, 'Operator access is required for benchmark drafts')
        records = sorted((item for item in factory_store.snapshot().records if item.draft.sha256 > after),
                         key=lambda item: item.draft.sha256)[:limit + 1]
        return Page(items=[
            Record(id=item.draft.sha256, label=item.draft.family, kind='benchmark draft',
                   status=item.state.value, detail=f'Version {item.draft.version}')
            for item in records[:limit]
        ], next_cursor=records[limit - 1].draft.sha256 if len(records) > limit else None)

    @routes.get('/factory/{draft_id}')
    def factory_review(draft_id: str) -> FactoryReviewDetail:
        if token is None:
            raise HTTPException(403, 'Operator access is required for benchmark drafts')
        if factory_store is not None:
            snapshot = factory_store.snapshot()
            for record in snapshot.records:
                if record.draft.sha256 == draft_id:
                    return _factory_detail(record, snapshot.revision)
        raise HTTPException(404, 'Benchmark draft unavailable')

    @routes.post('/factory/{draft_id}/decision', dependencies=write)
    def decide_factory(draft_id: str, body: FactoryDecisionInput) -> FactoryReviewDetail:
        if factory_store is None:
            raise HTTPException(404, 'Benchmark draft unavailable')
        try:
            decision = FactoryDecision(draft_id, 'local-operator', body.report_sha256, body.approved)
            changed = factory_store.decide(decision, expected_revision=body.expected_revision,
                                           command_id=body.command_id)
        except (FactoryStoreError, ValueError):
            raise HTTPException(409, 'Benchmark decision does not match the recorded draft and validation') from None
        return _factory_detail(changed.record, changed.revision)

    @routes.get('/capabilities')
    def capabilities(kind: CapabilityKind | None = None, tag: Annotated[str | None, Query(max_length=64)] = None,
                     after: NameCursor = '', limit: PageLimit = 100) -> Page[Record]:
        if capability_graph is None:
            return Page(items=[])
        if token is None:
            raise HTTPException(403, 'Operator access is required for capabilities')
        try:
            manifests = capability_graph.discover(kind=kind, tag=tag)
        except ValueError:
            raise HTTPException(422, 'Invalid capability filter') from None
        available = sorted((f'{item.key.name}@{item.key.version}', item) for item in manifests)
        records = []
        for identifier, item in available:
            if identifier <= after:
                continue
            dependencies = ', '.join(f'{key.name}@{key.version}' for key in item.dependencies)
            detail = f'Version {item.key.version}'
            if dependencies:
                detail += f' · Depends on {dependencies}'
            records.append(Record(id=identifier, label=item.key.name, kind=item.kind.value,
                                  status='reviewed', detail=detail))
            if len(records) > limit:
                break
        return Page(items=records[:limit], next_cursor=records[limit - 1].id if len(records) > limit else None)

    @routes.get('/profiles')
    def serving_profiles() -> Page[Record]:
        return Page(items=[
            Record(id=item.sha256, label=f'{item.engine} · {item.engine_build}', kind='inference profile',
                   status='declared', detail=f'{item.quantization} · KV {item.kv_cache} · MTP {item.mtp_depth}')
            for item in profiles
        ])

    if loop_root is not None:
        from .loop_api import loop_routes
        routes.include_router(loop_routes(loop_root))
    app.include_router(routes)
    if web_directory is not None:
        app.mount('/', StaticFiles(directory=web_directory, html=True), name='web')
    return app
