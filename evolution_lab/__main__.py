"""Operator entry points for the Evolution Lab local software."""

from __future__ import annotations

import argparse
from contextlib import nullcontext
from dataclasses import asdict
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

from .archive import ActivityArchive, ActivityDraft, ActivityKind, ArchiveError
from .control import ControlError, ControlLedger
from .publishers import publish_run_event


def _write(value):
    print(json.dumps(value, sort_keys=True, allow_nan=False))


def _telemetry_arguments(parser):
    parser.add_argument('--nvidia-smi', default='nvidia-smi',
                        help='nvidia-smi executable for GPU point samples; missing tools read as unavailable')
    parser.add_argument('--gpu-index', type=int, default=0, help='index of the GPU this run reserves')


def _gpu_sampler(args):
    from .publishers import NvidiaSmi
    return NvidiaSmi(args.nvidia_smi, gpu_index=args.gpu_index)


def _parser():
    parser = argparse.ArgumentParser(prog='python -m evolution_lab')
    commands = parser.add_subparsers(dest='command', required=True)

    serve = commands.add_parser('serve', help='serve the loopback management API and optional built UI')
    serve.add_argument('--db', type=Path, required=True)
    serve.add_argument('--port', type=int, default=8765)
    serve.add_argument('--control-origin', help='exact loopback development frontend origin')
    serve.add_argument('--web', type=Path, help='reviewed Vite dist directory')
    serve.add_argument('--loop-root', type=Path, default=Path('results/loop'), help='DGM loop runs to show')
    serve.add_argument('--metrics-db', type=Path, help='optional trusted metrics database')
    _telemetry_arguments(serve)
    serve.add_argument('--archive-dir', type=Path, help='optional trusted activity directory')
    serve.add_argument('--review-db', type=Path, help='optional trusted mutation review database')
    serve.add_argument('--factory-db', type=Path, help='optional trusted benchmark factory database')
    serve.add_argument('--reference-run', help='prepare a fresh managed synthetic reference run')
    serve.add_argument('--confirm-fixtures', action='store_true', help='allow local operator Start for that fixture run')
    serve.add_argument('--training-suite', type=Path, help='optional manually approved training publication for the reference run')
    serve.add_argument('--training-suite-sha256', help='retained SHA-256 of that training publication')
    serve.add_argument('--profile-metadata', type=Path, action='append', default=[],
                       help='declare a serving profile for the local registry')
    serve.add_argument('--capability-graph', type=Path, help='reviewed capability graph export')
    serve.add_argument('--capability-sha256', help='independently retained capability graph digest')

    for name in ('status', 'stop'):
        action = commands.add_parser(name, help=f'{name} a run through the local trusted database')
        action.add_argument('--db', type=Path, required=True)
        action.add_argument('run_id')
        if name == 'stop':
            action.add_argument('--confirm', action='store_true')
            action.add_argument('--reason', default='Local operator stop')

    commands.add_parser('check-fixtures', help='verify the fixed synthetic suite using its independent verifier')
    commands.add_parser('check-coding-fixtures', help='execute and verify the fixed coding reference suite')
    commands.add_parser('api-schema', help='print the offline management API contract as OpenAPI JSON')
    comparison = commands.add_parser('export-comparison', help='export a published training comparison report')
    comparison.add_argument('--db', type=Path, required=True)
    comparison.add_argument('study_sha256')
    upstream = commands.add_parser('inspect-upstream-report', help='verify and summarize a pinned upstream benchmark report')
    upstream.add_argument('--plan', type=Path, required=True)
    upstream.add_argument('--plan-sha256', required=True)
    upstream.add_argument('--report', type=Path, required=True)
    upstream.add_argument('--report-sha256', required=True)
    training = commands.add_parser('publish-training-suite', help='publish an explicit suite of manually approved training cases')
    training.add_argument('--factory-db', type=Path, required=True)
    training.add_argument('--case', action='append', nargs=3, metavar=('FAMILY', 'LEVEL', 'SEED'), required=True)
    training.add_argument('--output', type=Path, required=True)
    fixtures = commands.add_parser('run-fixtures', help='record one bounded synthetic reference run')
    fixtures.add_argument('--db', type=Path, required=True)
    fixtures.add_argument('--archive-dir', type=Path)
    fixtures.add_argument('run_id')
    fixtures.add_argument('--confirm', action='store_true')

    context = commands.add_parser('prepare-snapshot-image', help='build the reviewed snapshot fixture context offline')
    context.add_argument('--context', type=Path, required=True)
    capability_context = commands.add_parser('prepare-capability-image', help='build the reviewed capability fixture context offline')
    capability_context.add_argument('--context', type=Path, required=True)
    coding_context = commands.add_parser('prepare-coding-image', help='prepare a reviewed native coding reference image context')
    coding_context.add_argument('--context', type=Path, required=True)
    coding_context.add_argument('--candidate-source', type=Path)
    coding_context.add_argument('--candidate-sha256')
    from .coding_job import FAMILIES
    coding_pin = commands.add_parser('coding-fixture-spec', help='print a pinned coding reference specification')
    coding_pin.add_argument('--image-id', required=True)
    coding_pin.add_argument('--family', choices=FAMILIES, required=True)
    coding_pin.add_argument('--candidate-sha256')
    for command in ('coding-proposal-spec', 'propose-coding-source'):
        proposal = commands.add_parser(command, help='plan or request one reviewed local coding proposal')
        proposal.add_argument('--family', choices=FAMILIES, required=True)
        proposal.add_argument('--model', required=True)
        proposal.add_argument('--url', required=True)
        proposal.add_argument('--seed', type=int, default=42)
        proposal.add_argument('--tokens', type=int, default=65_536)
        proposal.add_argument('--completion-limit', type=int, default=16_384)
        if command == 'propose-coding-source':
            proposal.add_argument('--db', type=Path, required=True)
            proposal.add_argument('--run', required=True)
            proposal.add_argument('--output', type=Path, required=True)
            proposal.add_argument('--confirm-proposal', action='store_true')
    workspace_context = commands.add_parser('prepare-workspace-image', help='build the reviewed workspace fixture context offline')
    workspace_context.add_argument('--context', type=Path, required=True)
    workspace_spec = commands.add_parser('workspace-batch-spec', help='print the fixed candidate workspace batch specification')
    workspace_spec.add_argument('--image-id', required=True)
    fixture_spec = commands.add_parser('snapshot-fixture-spec', help='print one fixture specification for a pinned image')
    fixture_spec.add_argument('--image-id', required=True)
    batch_spec = commands.add_parser('snapshot-batch-spec', help='print the fixed snapshot batch specification')
    batch_spec.add_argument('--image-id', required=True)
    capability_spec = commands.add_parser('capability-fixture-spec', help='print a pinned capability pilot specification')
    capability_spec.add_argument('--image-id', required=True)
    capability_spec.add_argument('--pilot', required=True)
    for mode, command in (('snapshot', 'execute-snapshot-fixture'), ('capability', 'execute-capability-fixture'),
                          ('snapshot batch', 'execute-snapshot-batch'), ('coding reference', 'execute-coding-fixture'),
                          ('workspace batch', 'execute-workspace-batch')):
        execution = commands.add_parser(command, help=f'execute a reviewed {mode} for an approved run')
        execution.add_argument('--db', type=Path, required=True)
        execution.add_argument('--run', required=True)
        execution.add_argument('--image-id', required=True)
        execution.add_argument('--docker-config', type=Path, required=True)
        execution.add_argument('--docker-bin', type=Path, default=Path('/usr/bin/docker'))
        execution.add_argument('--archive-dir', type=Path)
        execution.add_argument('--confirm-fixture', action='store_true')
        execution.add_argument('--metrics-db', type=Path, help='optional trusted metrics database for this run')
        _telemetry_arguments(execution)
        if mode == 'capability':
            execution.add_argument('--pilot', required=True)
        if mode == 'workspace batch':
            execution.add_argument('--workspace-root', type=Path, required=True,
                                   help='private directory on a dedicated size-bounded noexec,nosuid,nodev filesystem')
            execution.add_argument('--workspace-max-bytes', type=int, default=None)
        if mode == 'coding reference':
            execution.add_argument('--family', choices=FAMILIES, required=True)
            execution.add_argument('--candidate-sha256')

    backup = commands.add_parser('backup', help='create a new local SQLite backup')
    backup_source = backup.add_mutually_exclusive_group(required=True)
    backup_source.add_argument('--db', type=Path)
    backup_source.add_argument('--activity-dir', type=Path)
    backup.add_argument('--output', type=Path, required=True)
    verify = commands.add_parser('verify-backup', help='check a local backup against a retained SHA-256 digest')
    verify.add_argument('backup', type=Path)
    verify.add_argument('--sha256', required=True)
    verify.add_argument('--activity', action='store_true', help='verify an activity archive backup')
    restore = commands.add_parser('restore', help='restore a verified backup to a fresh local path')
    restore.add_argument('backup', type=Path)
    restore.add_argument('--sha256', required=True)
    restore.add_argument('--activity', action='store_true', help='restore an activity archive backup')
    restore.add_argument('--output', type=Path, required=True)
    return parser


def _reference_suite():
    from .benchmarks import CaseRequest, Family, REFERENCE_DIFFICULTIES, build_suite
    from .evaluation import Split

    return build_suite(
        CaseRequest(family, level, seed, Split.TRAIN)
        for family in Family for level in REFERENCE_DIFFICULTIES for seed in (7, 42, 105)
    )


def _check_fixtures():
    from .benchmarks import run_reference
    from .evaluation import Verdict

    suite = _reference_suite()
    verified = sum(run_reference(case).verdict is Verdict.PASS for case in suite.cases)
    _write({'mode': 'synthetic-fixtures', 'version': suite.version, 'suite_sha256': suite.sha256,
            'cases': len(suite.cases), 'valid': verified})
    return 0 if verified == len(suite.cases) else 3


def _request_stop(ledger, run_id, reason):
    state = ledger.view(run_id)
    if state['state'] in ('RUNNING', 'PAUSING', 'DRAINING', 'PAUSED', 'RECOVERY_REQUIRED'):
        state = ledger.command(run_id, command_id=str(uuid4()), actor='local-cli', action='stop',
                               expected_revision=state['revision'], reason=reason, confirmed=True)
    return state


def _run_fixtures(args):
    from .fixture_runner import FixtureSupervisor, archive_fixture_completion

    if not args.confirm:
        raise ValueError('Recording a synthetic run requires --confirm')
    started = ActivityDraft(args.run_id, ActivityKind.RUN_STARTED)
    archive = ActivityArchive(args.archive_dir) if args.archive_dir is not None else None
    suite = _reference_suite()
    ledger = ControlLedger(args.db)
    runner = FixtureSupervisor.prepare(ledger, args.run_id, suite, parallelism=2,
                                       job_wall_seconds=4, run_wall_seconds=60)
    view = ledger.view(args.run_id)
    ledger.command(args.run_id, command_id='fixture-start', actor='local-cli', action='start',
                   expected_revision=view['revision'], reason='Explicit synthetic reference run')
    try:
        if archive is not None:
            archive.append(started)
        for _ in range(512):
            progress = runner.tick()
            if progress.state != 'RUNNING' or progress.blocked_reason is not None:
                break
    finally:
        if _request_stop(ledger, args.run_id, 'End of synthetic execution')['state'] == 'STOPPING':
            runner.tick()

    view = ledger.view(args.run_id)
    summary = runner.training_summary()
    report = {'id': args.run_id, 'mode': 'synthetic-fixtures', 'state': view['state'],
              'suite_sha256': suite.sha256, 'cases': len(suite.cases), 'valid': summary.passed}
    if archive is not None:
        archive_fixture_completion(archive, args.run_id, runner.results, report, suite=suite)

    _write(report)
    return 0 if view['state'] == 'COMPLETED' and summary.passed == len(suite.cases) else 3


def _serve(args):
    from .api import create_app, validate_management_token
    import uvicorn

    if not 1024 <= args.port <= 65535:
        raise ValueError('Port must be between 1024 and 65535')
    origin = args.control_origin or f'http://127.0.0.1:{args.port}'
    address = urlsplit(origin)
    if (address.scheme != 'http' or address.hostname not in ('127.0.0.1', 'localhost')
            or address.port is None or address.path or address.query or address.fragment
            or address.username is not None or address.password is not None):
        raise ValueError('Control origin must be an explicit HTTP loopback origin')
    web = args.web
    if web is not None and not (web / 'index.html').is_file():
        raise ValueError('Web directory must contain the built index.html')
    token = os.environ.get('EVOLUTION_LAB_CONTROL_TOKEN')
    validate_management_token(token)
    if args.reference_run is not None and (not args.confirm_fixtures or token is None):
        raise ValueError('Managed fixtures require --confirm-fixtures and a local operator token')
    if (args.capability_graph is None) != (args.capability_sha256 is None):
        raise ValueError('Capability graph and its retained SHA-256 must be supplied together')
    if args.training_suite is not None or args.training_suite_sha256 is not None:
        if not (args.training_suite and args.training_suite_sha256 and args.reference_run and args.factory_db):
            raise ValueError('An approved training suite requires its digest, factory archive and managed reference run')
        if not args.factory_db.is_file():
            raise ValueError('Existing benchmark factory archive required')
    ledger = ControlLedger(args.db)
    options = dict(token=token, control_origin=origin, web_directory=web)
    if args.archive_dir is not None:
        options['activity_archive'] = ActivityArchive(args.archive_dir)
    if args.metrics_db is not None:
        from .metrics import MetricStore
        options['metrics_store'] = MetricStore(args.metrics_db)
    if args.review_db is not None:
        from .mutation_reviews import MutationReviewStore
        options['review_store'] = MutationReviewStore(args.review_db)
    if args.factory_db is not None:
        from .factory_store import FactoryStore
        options['factory_store'] = FactoryStore(args.factory_db)
    if args.capability_graph is not None:
        from .registries import load_capability_graph
        options['capability_graph'] = load_capability_graph(args.capability_graph, args.capability_sha256)
    if args.profile_metadata:
        from .registries import load_profile_catalog
        options['profiles'] = load_profile_catalog(args.profile_metadata)
    runtime = None
    if args.reference_run is not None:
        from .managed_runtime import ManagedFixtureRuntime
        if args.training_suite is None:
            suite = _reference_suite()
        else:
            from .suite_publication import load_approved_training_suite
            suite = load_approved_training_suite(options['factory_store'], args.training_suite,
                                                 args.training_suite_sha256).suite
        runtime = ManagedFixtureRuntime(ledger, args.reference_run, suite, archive=options.get('activity_archive'),
                                        publication_sha256=args.training_suite_sha256,
                                        metrics=options.get('metrics_store'), gpu=_gpu_sampler(args))
        options['runtime'] = runtime
    options['loop_root'] = args.loop_root.resolve()
    app = create_app(ledger, **options)
    with runtime.running() if runtime is not None else nullcontext():
        uvicorn.run(app, host='127.0.0.1', port=args.port, proxy_headers=False, access_log=False,
                    timeout_keep_alive=5, limit_concurrency=64)
    return 0


def _read_pinned_manifest(record):
    from .run_manifest import AdmissionBudget, RunManifest

    fields = dict(record)
    version = fields.pop('schema_version', None)
    if type(version) is not int or version != 1:
        raise ValueError('Invalid approved run manifest schema')
    try:
        fields['budget'] = AdmissionBudget(**fields['budget'])
        return RunManifest(**fields)
    except (TypeError, KeyError):
        raise ValueError('Invalid approved run manifest') from None


def _prepare_coding_proposal(args):
    from .benchmarks import Family
    from .coding_proposal import ProposalOutcome, ProposalPlan, propose_coding_source
    from .local_provider import LocalProvider

    plan = ProposalPlan(Family(args.family), args.model, args.seed, args.tokens, args.completion_limit, args.url)
    if args.command == 'coding-proposal-spec':
        _write(plan.specification())
        return 0
    if not args.confirm_proposal:
        raise ValueError('A model request requires --confirm-proposal')
    if os.path.lexists(args.output) or not args.output.parent.is_dir():
        raise ValueError('Private proposal output requires a fresh path in an existing directory')
    if not args.db.is_file():
        raise ValueError('Existing approved run ledger required')
    ledger = ControlLedger(args.db)
    run = ledger.view(args.run)
    manifest = _read_pinned_manifest(run['manifest'])
    provider = LocalProvider(plan.endpoint, timeout=600, max_attempts=1,
                             api_key=os.environ.get('EVOLUTION_LAB_LOCAL_API_KEY'))
    result = propose_coding_source(ledger, args.run, manifest, plan, run['preflight_ref'], provider)
    if result.outcome is ProposalOutcome.QUARANTINED:
        result.write_private_source(args.output)
    if result.outcome is not ProposalOutcome.RECOVERY_REQUIRED:
        run = ledger.view(args.run)
        if run['state'] == 'RUNNING':
            run = ledger.command(args.run, command_id='coding-proposal-complete', actor='coding-proposal', action='complete',
                                 expected_revision=run['revision'], confirmed=True, reason='Bounded model request settled')
    _write({'run_id': args.run, 'outcome': result.outcome.value, 'source_sha256': result.source_sha256})
    return 0 if result.outcome is ProposalOutcome.QUARANTINED else 3


def _execute_approved_fixture(args):
    from .docker_backend import LocalDockerBackend
    from .sandbox import PinnedSandboxImage
    from .sandbox_lifecycle import FixtureHostApproval

    if not args.confirm_fixture:
        raise ValueError('Fixture execution requires --confirm-fixture')
    if not args.db.is_file():
        raise ValueError('Existing approved run ledger required')
    ledger = ControlLedger(args.db)
    run = ledger.view(args.run)
    pinned = _read_pinned_manifest(run['manifest'])
    image = PinnedSandboxImage(args.image_id)
    slots = 1
    if args.command == 'execute-capability-fixture':
        from .capability_pilot import execute_capability_pilot, reference_pilot
        job = reference_pilot(args.pilot)
        candidate, steps, execute = job.program.sha256, job.steps, execute_capability_pilot
    elif args.command == 'execute-snapshot-batch':
        from .snapshot_fixture_image import CANDIDATE_SHA256, reference_batch
        from .snapshot_job import execute_snapshot_batch
        job = reference_batch()
        candidate, steps, execute = CANDIDATE_SHA256, len(job.jobs), execute_snapshot_batch
        slots = job.slots
    elif args.command == 'execute-workspace-batch':
        from functools import partial
        from .candidate_job import execute_candidate_batch
        from .candidate_workspace import WorkspaceRoot
        from .workspace_fixture_image import PARENT_SHA256, reference_batch
        job = reference_batch()
        workspaces = WorkspaceRoot(args.workspace_root, max_filesystem_bytes=args.workspace_max_bytes)
        execute = partial(_with_workspaces, execute_candidate_batch, workspaces)
        candidate, steps, slots = PARENT_SHA256, len(job.jobs), job.slots
    elif args.command == 'execute-coding-fixture':
        from .coding_job import execute_coding_job, training_coding_job
        job = training_coding_job(args.family, args.candidate_sha256)
        candidate, steps, execute = job.candidate_sha256, 1, execute_coding_job
    else:
        from .snapshot_fixture_image import CANDIDATE_SHA256, reference_job
        from .snapshot_job import execute_snapshot_job
        job = reference_job()
        candidate, steps, execute = CANDIDATE_SHA256, 1, execute_snapshot_job
    if pinned.candidate_sha256 != candidate:
        raise ValueError('Run manifest does not approve the selected fixture')
    approval = FixtureHostApproval(image, pinned.policy_sha256, run['preflight_ref'])
    if (run['state'] != 'RUNNING' or job.fingerprint(approval.image) != pinned.benchmark_suite_sha256
            or pinned.budget.max_jobs != slots or pinned.budget.step_limit != steps):
        raise ValueError('Start the independently approved run bound to this image and fixture')
    backend = LocalDockerBackend(args.docker_bin, args.docker_config)
    archive = ActivityArchive(args.archive_dir) if args.archive_dir is not None else None
    options = {'archive': archive}
    telemetry = None
    if args.metrics_db is not None:
        from .metrics import MetricStore
        from .publishers import RunTelemetry
        telemetry = RunTelemetry(MetricStore(args.metrics_db), args.run, gpu=_gpu_sampler(args))
        if args.command != 'execute-workspace-batch':
            options['telemetry'] = telemetry
    publish_run_event(archive, args.run, ActivityKind.RUN_STARTED)
    if telemetry is not None:
        telemetry.start()
    try:
        result = execute(ledger, args.run, pinned, job, approval, backend, **options)
    finally:
        if telemetry is not None:
            telemetry.close()
    outcome = result.outcome.value
    successful = outcome in ('verified', 'captured', 'unchanged')
    if outcome != 'recovery_required':
        for _ in range(3):
            run = ledger.view(args.run)
            try:
                if successful and run['state'] == 'RUNNING':
                    run = ledger.command(args.run, command_id='isolated-fixture-complete', actor='isolated-fixture',
                                         action='complete', expected_revision=run['revision'], confirmed=True,
                                         reason='Approved isolated fixture verified and retired')
                elif run['state'] not in ('STOPPED', 'COMPLETED', 'FAILED', 'RECOVERY_REQUIRED'):
                    run = _request_stop(ledger, args.run, 'Approved isolated fixture is no longer active')
                    if run['state'] == 'STOPPING':
                        run = ledger.acknowledge_idle(args.run, expected_revision=run['revision'], supervisor_verified=True)
                break
            except ControlError:
                changed = ledger.view(args.run)
                if changed['revision'] == run['revision']:
                    raise
    run = ledger.view(args.run)
    if run['state'] in ('STOPPED', 'COMPLETED', 'FAILED'):
        publish_run_event(archive, args.run, ActivityKind.RUN_STOPPED)
    report = {'run_id': args.run, 'outcome': outcome, 'state': run['state']}
    if args.command == 'execute-snapshot-batch':
        report['jobs'] = [{'id': identifier, 'outcome': status.value} for identifier, status in result.outcomes]
    elif args.command == 'execute-workspace-batch':
        report['jobs'] = [{'id': identifier, 'outcome': item.outcome.value,
                           'child_sha256': None if item.child is None else item.child.identity.sha256}
                          for identifier, item in result.results]
    else:
        report['job_id'] = job.job_id
    if getattr(result, 'report_sha256', None) is not None:
        report['report_sha256'] = result.report_sha256
    _write(report)
    return 0 if successful and run['state'] == 'COMPLETED' else 3


def _with_workspaces(execute, workspaces, ledger, run_id, manifest, job, approval, backend, *, archive=None):
    try:
        return execute(ledger, run_id, manifest, job, approval, backend, workspaces, archive=archive)
    finally:
        workspaces.close()


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        if args.command == 'check-fixtures':
            return _check_fixtures()
        if args.command == 'check-coding-fixtures':
            from .coding_fixtures import check_coding_references
            report = check_coding_references()
            _write(report)
            return 0 if report['valid'] == report['negative_rejected'] == report['cases'] else 3
        if args.command == 'prepare-snapshot-image':
            from .snapshot_fixture_image import prepare_image_context
            _write(prepare_image_context(args.context))
            return 0
        if args.command == 'prepare-capability-image':
            from .capability_pilot import prepare_capability_context
            _write(prepare_capability_context(args.context))
            return 0
        if args.command == 'prepare-coding-image':
            from .coding_image import prepare_coding_context
            _write(prepare_coding_context(args.context, source=args.candidate_source, expected_sha256=args.candidate_sha256))
            return 0
        if args.command in ('coding-proposal-spec', 'propose-coding-source'):
            return _prepare_coding_proposal(args)
        if args.command == 'coding-fixture-spec':
            from .coding_job import coding_spec, training_coding_job
            from .sandbox import PinnedSandboxImage
            _write(coding_spec(training_coding_job(args.family, args.candidate_sha256), PinnedSandboxImage(args.image_id)))
            return 0
        if args.command == 'prepare-workspace-image':
            from .workspace_fixture_image import prepare_image_context as prepare_workspace_context
            _write(prepare_workspace_context(args.context))
            return 0
        if args.command == 'workspace-batch-spec':
            from .sandbox import PinnedSandboxImage
            from .workspace_fixture_image import batch_spec as workspace_batch_spec
            _write(workspace_batch_spec(PinnedSandboxImage(args.image_id)))
            return 0
        if args.command == 'snapshot-fixture-spec':
            from .sandbox import PinnedSandboxImage
            from .snapshot_fixture_image import fixture_spec
            _write(fixture_spec(PinnedSandboxImage(args.image_id)))
            return 0
        if args.command == 'snapshot-batch-spec':
            from .sandbox import PinnedSandboxImage
            from .snapshot_fixture_image import batch_spec
            _write(batch_spec(PinnedSandboxImage(args.image_id)))
            return 0
        if args.command == 'capability-fixture-spec':
            from .capability_pilot import pilot_spec, reference_pilot
            from .sandbox import PinnedSandboxImage
            _write(pilot_spec(reference_pilot(args.pilot), PinnedSandboxImage(args.image_id)))
            return 0
        if args.command in ('execute-snapshot-fixture', 'execute-capability-fixture', 'execute-snapshot-batch',
                            'execute-coding-fixture', 'execute-workspace-batch'):
            return _execute_approved_fixture(args)
        if args.command == 'api-schema':
            from .api import create_app
            with TemporaryDirectory() as work:
                _write(create_app(ControlLedger(Path(work) / 'schema.db')).openapi())
            return 0
        if args.command == 'run-fixtures':
            return _run_fixtures(args)
        if args.command == 'serve':
            return _serve(args)
        if args.command == 'export-comparison':
            from .comparison_archive import ComparisonArchive
            if not args.db.is_file():
                raise ValueError('Existing comparison archive required')
            _write(ComparisonArchive(args.db).export(args.study_sha256))
            return 0
        if args.command == 'inspect-upstream-report':
            from .upstream_reports import read_report_files
            result = read_report_files(args.plan, args.plan_sha256, args.report, args.report_sha256)
            _write(result.summary())
            return 0
        if args.command == 'publish-training-suite':
            from .benchmarks import CaseRequest, Difficulty, Family
            from .evaluation import Split
            from .factory_store import FactoryStore
            from .suite_publication import build_approved_training_suite
            if not args.factory_db.is_file():
                raise ValueError('Existing benchmark factory archive required')
            requests = tuple(CaseRequest(Family(family), Difficulty(int(level)), int(seed), Split.TRAIN)
                             for family, level, seed in args.case)
            publication = build_approved_training_suite(FactoryStore(args.factory_db), requests)
            publication.write(args.output)
            _write({'suite_sha256': publication.suite.sha256, 'publication_sha256': publication.sha256,
                    'cases': len(publication.suite.cases)})
            return 0
        if args.command in ('backup', 'verify-backup', 'restore'):
            from .backup import create_backup, restore_backup, verify_backup
            if args.command == 'backup':
                source = args.activity_dir / ActivityArchive.DATABASE if args.activity_dir is not None else args.db
                manifest = create_backup(source, args.output, activity=args.activity_dir is not None)
            elif args.command == 'verify-backup':
                manifest = verify_backup(args.backup, expected_sha256=args.sha256, activity=args.activity)
            else:
                manifest = restore_backup(args.backup, args.output, expected_sha256=args.sha256, activity=args.activity)
            _write(asdict(manifest))
            return 0
        if not args.db.is_file():
            raise ValueError('Existing ledger required')
        ledger = ControlLedger(args.db)
        state = ledger.view(args.run_id)
        if args.command == 'stop':
            if not args.confirm:
                raise ValueError('Stop requires --confirm')
            state = _request_stop(ledger, args.run_id, args.reason)
            if state['state'] not in ('STOPPING', 'STOPPED'):
                raise ValueError('Run cannot accept a stop in its current state')
        _write({key: state[key] for key in ('id', 'state', 'revision', 'active_or_unknown_jobs', 'admission_open')})
        return 0
    except (ArchiveError, ControlError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 2
    except (OSError, sqlite3.Error):
        print('Local storage could not complete the operation', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
