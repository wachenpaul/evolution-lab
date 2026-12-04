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


def _write(value):
    print(json.dumps(value, sort_keys=True, allow_nan=False))


def _parser():
    parser = argparse.ArgumentParser(prog='python -m evolution_lab')
    commands = parser.add_subparsers(dest='command', required=True)

    serve = commands.add_parser('serve', help='serve the loopback management API and optional built UI')
    serve.add_argument('--db', type=Path, required=True)
    serve.add_argument('--port', type=int, default=8765)
    serve.add_argument('--control-origin', help='exact loopback development frontend origin')
    serve.add_argument('--web', type=Path, help='reviewed Vite dist directory')
    serve.add_argument('--metrics-db', type=Path, help='optional trusted metrics database')
    serve.add_argument('--archive-dir', type=Path, help='optional trusted activity directory')
    serve.add_argument('--review-db', type=Path, help='optional trusted mutation review database')
    serve.add_argument('--factory-db', type=Path, help='optional trusted benchmark factory database')
    serve.add_argument('--reference-run', help='prepare a fresh managed synthetic reference run')
    serve.add_argument('--confirm-fixtures', action='store_true', help='allow local operator Start for that fixture run')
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
    fixtures = commands.add_parser('run-fixtures', help='record one bounded synthetic reference run')
    fixtures.add_argument('--db', type=Path, required=True)
    fixtures.add_argument('--archive-dir', type=Path)
    fixtures.add_argument('run_id')
    fixtures.add_argument('--confirm', action='store_true')

    backup = commands.add_parser('backup', help='create a new local SQLite ledger backup')
    backup.add_argument('--db', type=Path, required=True)
    backup.add_argument('--output', type=Path, required=True)
    verify = commands.add_parser('verify-backup', help='check a local backup against a retained SHA-256 digest')
    verify.add_argument('backup', type=Path)
    verify.add_argument('--sha256', required=True)
    restore = commands.add_parser('restore', help='restore a verified backup to a fresh local path')
    restore.add_argument('backup', type=Path)
    restore.add_argument('--sha256', required=True)
    restore.add_argument('--output', type=Path, required=True)
    return parser


def _reference_suite():
    from .benchmarks import CaseRequest, Difficulty, Family, build_suite
    from .evaluation import Split

    return build_suite(
        CaseRequest(family, level, seed, Split.TRAIN)
        for family in Family for level in Difficulty for seed in (7, 42, 105)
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
        runtime = ManagedFixtureRuntime(ledger, args.reference_run, _reference_suite(),
                                        archive=options.get('activity_archive'))
        options['runtime'] = runtime
    app = create_app(ledger, **options)
    with runtime.running() if runtime is not None else nullcontext():
        uvicorn.run(app, host='127.0.0.1', port=args.port, proxy_headers=False, access_log=False,
                    timeout_keep_alive=5, limit_concurrency=64)
    return 0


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
        if args.command in ('backup', 'verify-backup', 'restore'):
            from .backup import create_backup, restore_backup, verify_backup
            if args.command == 'backup':
                manifest = create_backup(args.db, args.output)
            elif args.command == 'verify-backup':
                manifest = verify_backup(args.backup, expected_sha256=args.sha256)
            else:
                manifest = restore_backup(args.backup, args.output, expected_sha256=args.sha256)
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
