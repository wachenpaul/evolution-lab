import hashlib
import json
import os
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
import unittest

from evolution_lab.engine_bench.bench import BenchError, Benchmark, main, order_profiles, verify_remote_code
from evolution_lab.engine_bench.catalog import load_catalog
from evolution_lab.engine_bench.runner import Workloads
from evolution_lab.publishers import GpuReading


FAKE = str(Path(__file__).with_name('fake_engine.py'))
REVISION = '85a51187d937d87d799be9a10fa30732ee31432c'
WEIGHTS = b'synthetic weights'
CODE = b'print("reviewed")\n'


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class FakeGpu:
    executable = 'nvidia-smi'
    available = True

    def __init__(self, used=1000.0):
        self.used = used

    def read(self):
        return GpuReading(10.0, self.used, 32607.0, 40.0, 100.0)


def hf(path, body):
    return {'source': 'hf', 'repo': 'unsloth/Qwen4-35B-A3B-GGUF', 'revision': REVISION, 'path': path,
            'sha256': hashlib.sha256(body).hexdigest(), 'size': len(body)}


def profile(profile_id, port, *extra, layout=None, remote_code=None):
    return {'id': profile_id, 'engine': 'fake', 'served_model': 'qwen4-35b-a3b-fake', 'port': port,
            'layout': layout or {'model/weights.gguf': 'weights'}, 'remote_code': remote_code or {},
            'ready_timeout_s': 30,
            'args': [sys.executable, FAKE, '--port', '{port}', '--model', 'qwen4-35b-a3b-fake', *extra]}


@unittest.skipIf(os.name == 'nt', 'POSIX process-group test')
class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def catalog(self, profiles):
        data = {'schema_version': 1, 'model_family': 'Qwen4-35B-A3B',
                'files': {'weights': hf('a/weights.gguf', WEIGHTS), 'code': hf('a/code.py', CODE),
                          'other': hf('b/other.gguf', b'other weights')},
                'engines': {'fake': {'platform': 'windows', 'version': '1', 'license': 'Apache-2.0',
                                     'source': 'https://github.com/example/fake', 'install': {'kind': 'external'}}},
                'profiles': profiles}
        path = self.root / 'catalog.json'
        path.write_text(json.dumps(data))
        return load_catalog(path)

    def bench(self, catalog, gpu=None):
        bench = Benchmark(catalog, self.root / 'bench', self.root / 'results' / 'run', profiles=list(catalog.profiles),
                          workloads=Workloads(concurrency=(1, 2), repeats=1, max_tokens=256, decode_rows=10,
                                              decode_max_tokens=1024, prefill_blocks=20, timeout_seconds=30),
                          wsl_distro=None, gpu=gpu or FakeGpu(), log=lambda *_: None)

        def opener(request, timeout):
            raise AssertionError('files are already in the store')

        bench.store._open = opener
        for body in (WEIGHTS, CODE, b'other weights'):
            blob = bench.store.blob(hashlib.sha256(body).hexdigest())
            blob.parent.mkdir(parents=True, exist_ok=True)
            blob.write_bytes(body)
        return bench

    def test_each_profile_loads_once_runs_all_workloads_and_reports(self):
        catalog = self.catalog([
            profile('good', free_port(), '--load-seconds', '0.3',
                    layout={'model/weights.gguf': 'weights', 'model/code.py': 'code'},
                    remote_code={'model/code.py': hashlib.sha256(CODE).hexdigest()}),
            profile('broken', free_port(), '--fail'),
        ])
        bench = self.bench(catalog)
        reports = bench.run()
        good, broken = reports
        self.assertNotIn('error', good)
        self.assertGreaterEqual(good['load_seconds'], 0.3)
        summary = good['summary']
        self.assertEqual(summary['valid'], summary['requests'])
        self.assertEqual(summary['requests'], 2 * 24 + 2 + 2)  # two sweep trials, decode, prefill
        self.assertIsNotNone(summary['single_stream_decode_tps'])
        self.assertEqual(sorted(summary['aggregate_tps_by_concurrency']), ['1', '2'])
        self.assertIn('error', broken)
        results = self.root / 'results' / 'run'
        self.assertEqual(json.loads((results / 'good.json').read_text())['profile'], 'good')
        self.assertTrue((results / 'broken.json').exists())
        self.assertIn('| good |', (results / 'summary.md').read_text())
        self.assertEqual((self.root / 'bench' / 'models' / 'good' / 'model' / 'weights.gguf').read_bytes(), WEIGHTS)
        with self.assertRaises(FileExistsError):
            bench.run()

    def test_changed_remote_code_refuses_to_start(self):
        catalog = self.catalog([profile('pinned', free_port(), layout={'code.py': 'code'},
                                        remote_code={'code.py': '0' * 64})])
        bench = self.bench(catalog)
        with self.assertRaisesRegex(BenchError, 'reviewed SHA-256'):
            verify_remote_code(catalog.profiles[0], bench.model_dir(catalog.profiles[0]))

    def test_preflight_refuses_busy_gpu_and_missing_wsl(self):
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
        self.assertEqual([item.id for item in order_profiles(list(catalog.profiles))], ['a', 'c', 'd', 'b'])

    def test_plan_reports_distinct_download_size(self):
        self.catalog([profile('a', 20001), profile('b', 20002, layout={'x.gguf': 'weights'})])
        path = self.root / 'catalog.json'
        import contextlib
        import io
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            self.assertEqual(main(['plan', '--catalog', str(path), '--root', str(self.root / 'bench')]), 0)
        plan = json.loads(buffer.getvalue())
        self.assertEqual(plan['distinct_files'], 1)
        self.assertEqual(plan['profiles'], ['a', 'b'])


if __name__ == '__main__':
    unittest.main()
