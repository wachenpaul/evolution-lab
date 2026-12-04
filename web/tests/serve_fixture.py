"""Loopback-only test server backed by disposable synthetic run state."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from evolution_lab.__main__ import main as operator
from evolution_lab.api import create_app
from evolution_lab.archive import ActivityArchive
from evolution_lab.control import ControlLedger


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
        app = create_app(ledger, token=TOKEN, control_origin=f'http://127.0.0.1:{args.port}',
                         web_directory=frontend, activity_archive=archive)
        uvicorn.run(app, host='127.0.0.1', port=args.port, access_log=False, proxy_headers=False)


if __name__ == '__main__':
    main()
