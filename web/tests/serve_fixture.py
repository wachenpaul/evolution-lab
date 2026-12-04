"""Loopback-only test server backed by disposable synthetic run state."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from fastapi import FastAPI

from evolution_lab.__main__ import main as operator
from evolution_lab.api import create_app
from evolution_lab.archive import ActivityArchive, ActivityDraft, ActivityKind
from evolution_lab.benchmarks import CaseRequest, Difficulty, Family, generate_case
from evolution_lab.browser_fixture import BrowserFixture, create_browser_fixture_app
from evolution_lab.control import ControlLedger
from evolution_lab.curriculum import BenchmarkDraft, FactoryValidation
from evolution_lab.evaluation import Split, Verdict
from evolution_lab.experience import Tool, ToolMetadata
from evolution_lab.factory_store import FactoryStore


TOKEN = 'local-browser-test-token-not-a-credential'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        root = Path(directory)
        db = root / 'ledger.sqlite'
        activity = root / 'activity'
        activity.mkdir()
        if operator(['run-fixtures', '--db', str(db), '--archive-dir', str(activity),
                     'reference-suite', '--confirm']):
            raise RuntimeError('reference fixture failed')
        ledger = ControlLedger(db)
        ready = ledger.create('operator-control', manifest={'mode': 'synthetic-fixtures'}, token_limit=20,
                              step_limit=6, max_jobs=2, wall_seconds=600)
        ready = ledger.preflight('operator-control', expected_revision=ready['revision'],
                                 report_ref='fixture-control-proof', passed=True)
        ledger.command('operator-control', command_id='fixture-setup', actor='browser-test', action='start',
                       expected_revision=ready['revision'], reason='Fixture setup')

        frontend = Path(__file__).resolve().parents[1] / 'dist'
        archive = ActivityArchive(activity)
        archive.approve_training('reference-suite', 'fixture-0001')
        for step in (1, 2):
            archive.append(ActivityDraft('reference-suite', ActivityKind.TOOL_RESULT,
                                         job_id='experience-fixture', turn_id='turn', step=step, split=Split.TRAIN),
                           experience=ToolMetadata(Tool.READ_FILE, 1.5, subject_sha256='1' * 64))
        archive.append(ActivityDraft('reference-suite', ActivityKind.JOB_FINISHED,
                                     job_id='experience-fixture', split=Split.TRAIN))
        archive.approve_training('reference-suite', 'experience-fixture')
        factory = FactoryStore(root / 'factory.sqlite')
        factory.submit(BenchmarkDraft('synthetic-workflow', 1, 'fixture-author', '1' * 64), expected_revision=0)
        validated = BenchmarkDraft('validated-workflow', 1, 'fixture-author', '2' * 64)
        factory.submit(validated, expected_revision=1)
        factory.record_validation(FactoryValidation(validated.sha256, 'fixture-validator', '3' * 64,
                                                    '4' * 64, '5' * 64, True, 2, 2, True),
                                   expected_revision=2)
        management = create_app(ledger, token=TOKEN, control_origin=f'http://127.0.0.1:{args.port}',
                                web_directory=frontend, activity_archive=archive, factory_store=factory)
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None,
                      telemetry={'tracing': False, 'metrics': False, 'logs': False})
        triage_case = generate_case(CaseRequest(Family.ISSUE_TRIAGE, Difficulty.L2, 42, Split.TRAIN))
        calendar_case = generate_case(CaseRequest(Family.CALENDAR_BOOKING, Difficulty.L1, 21, Split.TRAIN))
        browser_fixtures = {'triage': BrowserFixture(triage_case), 'fresh-triage': BrowserFixture(triage_case),
                            'calendar': BrowserFixture(calendar_case)}

        @app.get('/fixture-checks')
        def verify_fixture_state():
            return {name: fixture.evaluate().verdict is Verdict.PASS for name, fixture in browser_fixtures.items()}

        @app.post('/fixture-checks/reset')
        def reset_fixture_state():
            for fixture in browser_fixtures.values():
                fixture.reset()
            return verify_fixture_state()

        for name, fixture in browser_fixtures.items():
            app.mount(f'/browser-fixtures/{name}', create_browser_fixture_app(fixture))
        app.mount('/', management)
        uvicorn.run(app, host='127.0.0.1', port=args.port, access_log=False, proxy_headers=False)


if __name__ == '__main__':
    main()
