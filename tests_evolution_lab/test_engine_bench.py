import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
import urllib.request

from evolution_lab.engine_bench.bench import (BenchError, Benchmark, main, order_profiles, stop_running_instance,
                                              verify_remote_code)
from evolution_lab.engine_bench.catalog import load_catalog
from evolution_lab.engine_bench.runner import Workloads
from evolution_lab.publishers import GpuReading


FAKE = str(Path(__file__).with_name('fake_engine.py'))
REVISION = '85a51187d937d87d799be9a10fa30732ee31432c'
WEIGHTS = b'synthetic weights'
CODE = b'print("reviewed")\n'
PYTHON = Path(sys.executable).name


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class FakeGpu:
    executable = None
    available = True

    def __init__(self, used=1000.0):
        self.used = used

    def read(self):
        return GpuReading(10.0, self.used, 32607.0, 40.0, 100.0)


def hf(path, body):
    return {'source': 'hf', 'repo': 'unsloth/Qwen4-35B-A3B-GGUF', 'revision': REVISION, 'path': path,
            'sha256': hashlib.sha256(body).hexdigest(), 'size': len(body)}


def profile(profile_id, port, *extra, engine='fake', layout=None, remote_code=None, **settings):
    return {'id': profile_id, 'engine': engine, 'served_model': 'qwen4-35b-a3b-fake', 'port': port,
            'layout': layout or {'model/weights.gguf': 'weights'}, 'remote_code': remote_code or {},
            'ready_timeout_s': 30, 'args': [PYTHON, FAKE, '--port', '{port}', '--model', 'qwen4-35b-a3b-fake', *extra],
            **settings}


def engine(binary=PYTHON, **install):
    return {'version': '1', 'license': 'Apache-2.0', 'source': 'https://github.com/example/fake',
            'install': {'kind': 'external', 'binary': binary, **install}}


@unittest.skipIf(os.name == 'nt', 'POSIX process-group test')
class BenchmarkTests(unittest.TestCase):
    def key_file(self, key):
        path = self.root / 'key.txt'
        path.write_text(key)
        return path

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def catalog(self, profiles, engines=None):
        data = {'schema_version': 2, 'model_family': 'Qwen4-35B-A3B',
                'files': {'weights': hf('a/weights.gguf', WEIGHTS), 'code': hf('a/code.py', CODE),
                          'other': hf('b/other.gguf', b'other weights')},
                'engines': engines or {'fake': engine()}, 'profiles': profiles}
        path = self.root / 'catalog.json'
        path.write_text(json.dumps(data))
        return load_catalog(path)

    def bench(self, catalog, gpu=None, **options):
        bench = Benchmark(catalog, self.root / 'bench', self.root / 'results' / 'run', profiles=list(catalog.profiles),
                          workloads=Workloads(concurrency=(1, 2), repeats=1, max_tokens=256, decode_rows=10,
                                              decode_max_tokens=1024, prefill_blocks=20, timeout_seconds=30),
                          gpu=gpu or FakeGpu(), log=lambda *_: None, environ={'USERPROFILE': str(self.root)},
                          pause=lambda seconds: None, **{'listener': lambda port: [], **options})

        def opener(request, timeout):
            raise AssertionError('files are already in the store')

        bench.store._open = opener
        for body in (WEIGHTS, CODE, b'other weights'):
            blob = bench.store.blob(hashlib.sha256(body).hexdigest())
            blob.parent.mkdir(parents=True, exist_ok=True)
            blob.write_bytes(body)
        return bench

    def test_each_profile_loads_once_runs_all_workloads_and_reports(self):
        key = 'sk-unsloth-' + 'b2' * 20
        pid_file = self.root / 'detached.pid'
        catalog = self.catalog([
            profile('reference', free_port(), '--load-seconds', '0.3', '--api-key-file', str(self.key_file(key)),
                    served_model='auto',
                    layout={'model/weights.gguf': 'weights', 'model/code.py': 'code'},
                    remote_code={'model/code.py': hashlib.sha256(CODE).hexdigest()},
                    api_key_pattern=r'API Key:\s+(sk-unsloth-\S+)'),
            profile('launcher', free_port(), '--detach', str(pid_file),
                    stop_args=[PYTHON, FAKE, '--stop', str(pid_file)]),
            profile('broken', free_port(), '--fail'),
        ])
        bench = self.bench(catalog)
        reports = {report['profile']: report for report in bench.run()}
        reference = reports['reference']
        self.assertNotIn('error', reference)
        self.assertGreaterEqual(reference['load_seconds'], 0.3)
        self.assertEqual(reference['served_model'], 'qwen4-35b-a3b-fake')
        summary = reference['summary']
        self.assertEqual(summary['valid'], summary['requests'])
        self.assertEqual(summary['requests'], 2 * 24 + 2 + 2)  # two sweep trials, decode, prefill
        self.assertIsNotNone(summary['single_stream_decode_tps'])
        self.assertEqual(summary['decode_reasoning_chars'], len('Plan the rows.'))
        self.assertGreater(summary['reasoning_chars_total'], 0)
        self.assertEqual(sorted(summary['aggregate_tps_by_concurrency']), ['1', '2'])
        self.assertNotIn('error', reports['launcher'])
        self.assertEqual(reports['launcher']['summary']['valid'], reports['launcher']['summary']['requests'])
        self.assertIn('error', reports['broken'])
        results = self.root / 'results' / 'run'
        self.assertNotIn(key, (results / 'reference.log').read_text())
        self.assertNotIn(key, (results / 'reference.json').read_text())
        self.assertTrue((results / 'broken.json').exists())
        self.assertIn('| reference |', (results / 'summary.md').read_text())
        self.assertEqual((self.root / 'bench' / 'models' / 'reference' / 'model' / 'weights.gguf').read_bytes(),
                         WEIGHTS)
        with self.assertRaises(FileExistsError):
            bench.run()

    def test_serve_keeps_one_profile_on_the_requested_port_until_interrupted(self):
        catalog = self.catalog([profile('served', free_port(), '--load-seconds', '0.1')])
        bench = self.bench(catalog)
        port = free_port()
        answers = []

        def wait():
            with urllib.request.urlopen(f'http://127.0.0.1:{port}/v1/models', timeout=10) as response:
                answers.append(json.load(response)['data'][0]['id'])
            raise KeyboardInterrupt

        self.assertEqual(bench.serve(catalog.profile('served'), port, wait=wait), 0)
        self.assertEqual(answers, ['qwen4-35b-a3b-fake'])
        with self.assertRaises(OSError):
            urllib.request.urlopen(f'http://127.0.0.1:{port}/v1/models', timeout=2)

    def test_missing_reference_and_runtime_libraries_skip_profiles_with_reasons(self):
        system = self.root / 'System32'
        system.mkdir()
        (system / 'present.dll').write_bytes(b'')
        catalog = self.catalog(
            [profile('runs', free_port(), engine='fake'),
             profile('no-reference', free_port(), engine='absent', args=['no-such-engine-here', 'run']),
             profile('no-runtime', free_port(), engine='needs-dll')],
            engines={'fake': engine(requires=['present.dll']), 'absent': engine('no-such-engine-here'),
                     'needs-dll': engine(requires=['MSVCP140.dll'])})
        bench = self.bench(catalog, system_dir=system)
        bench.preflight()
        self.assertEqual([item.id for item in bench.profiles], ['runs'])
        self.assertIn('not installed', bench.skipped['no-reference'])
        self.assertIn('MSVCP140.dll', bench.skipped['no-runtime'])

    def test_running_reference_is_stopped_through_its_launcher_chain(self):
        catalog = self.catalog([profile('one', free_port(), args=['unsloth', 'run'])],
                               engines={'fake': engine('unsloth', running_port=8888, running_marker='unsloth')})
        base = 'C:\\Users\\b\\AppData\\Roaming\\uv\\python\\cpython-3.13-windows-x86_64-none\\python.exe'
        launcher = 'C:\\Users\\b\\.unsloth\\studio\\unsloth_studio\\Scripts\\unsloth.exe'
        studio = [(4711, base, f'"{base}" -c "from unsloth_cli import main; main()" studio -p 8888'),
                  (4700, launcher, f'"{launcher}" studio -p 8888'),
                  (100, 'C:\\Windows\\explorer.exe', 'explorer.exe')]
        calls, running = [], [True]

        def runner(argv, **options):
            calls.append(argv)
            running[0] = False
            return subprocess.CompletedProcess(argv, 0, '', '')

        listener = lambda port: studio if running[0] else []
        stopped = stop_running_instance(catalog.engines['fake'], listener=listener, runner=runner,
                                        log=lambda *_: None, pause=lambda seconds: None)
        self.assertEqual(calls, [['taskkill', '/PID', '4700', '/T', '/F']])
        self.assertEqual(stopped, {'stopped': 'fake process 4700 on port 8888', 'executable': launcher})
        other = lambda port: [(77, 'C:\\Program Files\\Other\\server.exe', 'server.exe --port 8888'),
                              (60, 'C:\\Windows\\explorer.exe', 'explorer.exe')]
        with self.assertRaisesRegex(BenchError, 'not fake'):
            stop_running_instance(catalog.engines['fake'], listener=other, runner=runner)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(stop_running_instance(catalog.engines['fake'], listener=lambda port: [], runner=runner))
        stuck = lambda port: studio
        with self.assertRaisesRegex(BenchError, 'did not stop'):
            stop_running_instance(catalog.engines['fake'], listener=stuck, runner=runner, log=lambda *_: None,
                                  pause=lambda seconds: None)

    def test_reference_found_through_its_running_instance(self):
        launcher = self.root / 'Studio' / 'Scripts' / 'unsloth.exe'
        launcher.parent.mkdir(parents=True)
        launcher.write_bytes(b'')
        catalog = self.catalog([profile('reference', free_port(), args=['unsloth', 'run'])],
                               engines={'fake': engine('unsloth', running_port=8888, running_marker='unsloth')})
        running = [True]

        def runner(argv, **options):
            running[0] = False
            return subprocess.CompletedProcess(argv, 0, '', '')

        chain = [(5, '/uv/python/python.exe', 'python.exe studio -p 8888'), (4, str(launcher), 'unsloth studio')]
        bench = self.bench(catalog, listener=lambda port: chain if running[0] else [], runner=runner)
        facts = bench.preflight()
        self.assertEqual(bench.engine_paths['fake'], launcher)
        self.assertEqual(facts['stopped'], ['fake process 4 on port 8888'])

    def test_changed_remote_code_refuses_to_start(self):
        catalog = self.catalog([profile('pinned', free_port(), layout={'code.py': 'code'},
                                        remote_code={'code.py': '0' * 64})])
        bench = self.bench(catalog)
        with self.assertRaisesRegex(BenchError, 'reviewed SHA-256'):
            verify_remote_code(catalog.profiles[0], bench.model_dir(catalog.profiles[0]))

    def test_preflight_refuses_busy_gpu_and_missing_driver(self):
        catalog = self.catalog([profile('one', free_port())])
        with self.assertRaisesRegex(BenchError, 'GPU memory are free'):
            self.bench(catalog, FakeGpu(used=20_000.0)).preflight()

        class NoGpu(FakeGpu):
            def read(self):
                return None

        with self.assertRaisesRegex(BenchError, 'NVIDIA driver'):
            self.bench(catalog, NoGpu()).preflight()

    def test_profiles_sharing_files_run_back_to_back(self):
        catalog = self.catalog([
            profile('a', 20001), profile('b', 20002, layout={'x.gguf': 'other'}),
            profile('c', 20003, layout={'y.gguf': 'weights', 'z.gguf': 'other'}),
            profile('d', 20004)])
        self.assertEqual([item.id for item in order_profiles(list(catalog.profiles))], ['a', 'd', 'b', 'c'])

    def test_plan_reports_distinct_download_size(self):
        self.catalog([profile('a', 20001), profile('b', 20002, layout={'x.gguf': 'weights'})])
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            self.assertEqual(main(['plan', '--catalog', str(self.root / 'catalog.json'),
                                   '--root', str(self.root / 'bench')]), 0)
        plan = json.loads(buffer.getvalue())
        self.assertEqual(plan['distinct_files'], 1)
        self.assertEqual(plan['profiles'], ['a', 'b'])


if __name__ == '__main__':
    unittest.main()
