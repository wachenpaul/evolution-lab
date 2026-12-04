"""Operator entry points for the Evolution Lab local software."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import sqlite3
import sys
from urllib.parse import urlsplit
from uuid import uuid4

from .archive import ActivityArchive, ActivityDraft, ActivityKind, ArchiveError
from .artifacts import ArtifactInfo, ArtifactKind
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

    for name in ('status', 'stop'):
        action = commands.add_parser(name, help=f'{name} a run through the local trusted database')
        action.add_argument('--db', type=Path, required=True)
        action.add_argument('run_id')
        if name == 'stop':
            action.add_argument('--confirm', action='store_true')
            action.add_argument('--reason', default='Local operator stop')

    commands.add_parser('check-fixtures', help='verify the fixed synthetic suite using its independent verifier')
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
    from .evaluation import Split
    from .fixture_runner import FixtureOutcome, FixtureSupervisor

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
        kinds = {
            FixtureOutcome.COMPLETED: ActivityKind.JOB_FINISHED,
            FixtureOutcome.FAILED: ActivityKind.JOB_FAILED,
            FixtureOutcome.CANCELLED: ActivityKind.JOB_CANCELLED,
            FixtureOutcome.TIMED_OUT: ActivityKind.JOB_CANCELLED,
        }
        for result in runner.results:
            evaluation = result.evaluation
            payload = {'outcome': result.outcome.value, 'steps': result.steps}
            if evaluation is not None:
                payload.update(verdict=evaluation.verdict.value, score=evaluation.score)
            archive.append(ActivityDraft(args.run_id, kinds[result.outcome], job_id=result.job_id, split=Split.TRAIN),
                           payload=json.dumps(payload, sort_keys=True).encode())
        archive.append(ActivityDraft(args.run_id, ActivityKind.ARTIFACT),
                       payload=json.dumps(report, sort_keys=True, indent=2).encode(),
                       artifact=ArtifactInfo('fixture-report.json', ArtifactKind.TEXT))
        archive.append(ActivityDraft(args.run_id, ActivityKind.RUN_STOPPED))

    _write(report)
    return 0 if view['state'] == 'COMPLETED' and summary.passed == len(suite.cases) else 3


def _serve(args):
    from .api import create_app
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
    ledger = ControlLedger(args.db)
    options = dict(token=os.environ.get('EVOLUTION_LAB_CONTROL_TOKEN'), control_origin=origin, web_directory=web)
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
    app = create_app(ledger, **options)
    uvicorn.run(app, host='127.0.0.1', port=args.port, proxy_headers=False, access_log=False,
                timeout_keep_alive=5, limit_concurrency=64)
    return 0


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        if args.command == 'check-fixtures':
            return _check_fixtures()
        if args.command == 'run-fixtures':
            return _run_fixtures(args)
        if args.command == 'serve':
            return _serve(args)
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
