import hashlib
import io
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest
import zipfile

from evolution_lab.engine_bench.catalog import CatalogError, load_catalog, render_args
from evolution_lab.engine_bench.installers import InstallError, extract, install_archive, uv_install_script
from evolution_lab.engine_bench.store import ArtifactStore


REVISION = '85a51187d937d87d799be9a10fa30732ee31432c'


def zipped(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as bundle:
        for name, body in entries.items():
            bundle.writestr(name, body)
    return buffer.getvalue()


def catalog_data(engine_zip):
    return {
        'schema_version': 1,
        'model_family': 'Qwen4-35B-A3B',
        'files': {
            'q4-main': {'source': 'hf', 'repo': 'unsloth/Qwen4-35B-A3B-GGUF', 'revision': REVISION,
                        'path': 'UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf',
                        'sha256': 'a' * 64, 'size': 10},
            'table': {'source': 'hf', 'repo': 'unsloth/Qwen4-35B-A3B-GGUF', 'revision': REVISION,
                      'path': 'UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf',
                      'sha256': 'b' * 64, 'size': 10},
            'llama-zip': {'source': 'url', 'url': 'https://github.com/ggml-org/llama.cpp/releases/download/b1/x.zip',
                          'sha256': hashlib.sha256(engine_zip).hexdigest(), 'size': len(engine_zip)},
        },
        'engines': {
            'llama.cpp': {'platform': 'windows', 'version': 'b1', 'license': 'MIT',
                          'source': 'https://github.com/ggml-org/llama.cpp',
                          'install': {'kind': 'archive', 'files': ['llama-zip'], 'binary': 'llama-server.exe'}},
            'vllm': {'platform': 'wsl', 'version': '0.34.0', 'license': 'Apache-2.0',
                     'source': 'https://github.com/vllm-project/vllm',
                     'install': {'kind': 'uv', 'python': '3.12', 'packages': ['vllm==0.34.0']}},
        },
        'profiles': [{
            'id': 'llama-q4', 'engine': 'llama.cpp', 'served_model': 'qwen4-35b-a3b',
            'layout': {'q4/main.gguf': 'q4-main', 'q4/table.gguf': 'table'},
            'args': ['-m', '{models}/q4/main.gguf', '--port', '{port}', '-t', '{threads}'],
        }],
    }


class CatalogTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.engine_zip = zipped({'llama-server.exe': b'binary', 'ggml-cuda.dll': b'library'})

    def write(self, data):
        path = self.root / 'catalog.json'
        path.write_text(json.dumps(data))
        return path

    def test_loads_pins_and_renders_only_known_placeholders(self):
        catalog = load_catalog(self.write(catalog_data(self.engine_zip)))
        profile = catalog.profile('llama-q4')
        self.assertEqual(sorted(catalog.artifacts_for([profile])), ['llama-zip', 'q4-main', 'table'])
        self.assertEqual(render_args(profile, {'models': 'M', 'port': '1', 'threads': '16'}),
                         ['-m', 'M/q4/main.gguf', '--port', '1', '-t', '16'])
        with self.assertRaises(CatalogError):
            render_args(profile, {'models': 'M'})

    def test_rejects_unpinned_or_unsafe_entries(self):
        changes = [
            lambda d: d['files']['q4-main'].update(revision='main'),
            lambda d: d['files']['llama-zip'].update(url='http://github.com/x.zip'),
            lambda d: d['engines']['vllm']['install'].update(packages=['vllm>=0.34']),
            lambda d: d['engines']['vllm']['install'].update(index_urls=['http://download.pytorch.org/whl']),
            lambda d: d['profiles'][0].update(args=['--port', '{shell}']),
            lambda d: d['profiles'][0].update(layout={'../escape.gguf': 'q4-main'}),
            lambda d: d['profiles'][0].update(remote_code={'processing_qwen4.py': 'unpinned'}),
            lambda d: d['profiles'][0].update(served_model='llama-3'),
            lambda d: d['profiles'].append(dict(d['profiles'][0])),
            lambda d: d['engines']['llama.cpp'].update(platform='macos'),
        ]
        for change in changes:
            data = catalog_data(self.engine_zip)
            change(data)
            with self.subTest(change=change), self.assertRaises(CatalogError):
                load_catalog(self.write(data))

    def test_archive_install_is_verified_extracted_once_and_reused(self):
        catalog = load_catalog(self.write(catalog_data(self.engine_zip)))
        artifact = catalog.files['llama-zip']

        def opener(request, timeout):
            raise AssertionError('already downloaded')

        store = ArtifactStore(self.root / 'store', opener=opener)
        blob = store.blob(artifact.sha256)
        blob.parent.mkdir(parents=True)
        blob.write_bytes(self.engine_zip)
        engine = catalog.engines['llama.cpp']
        target = install_archive(engine, catalog, store, self.root / 'engines')
        self.assertEqual((target / 'llama-server.exe').read_bytes(), b'binary')
        (target / 'llama-server.exe').write_bytes(b'kept')
        self.assertEqual(install_archive(engine, catalog, store, self.root / 'engines'), target)
        self.assertEqual((target / 'llama-server.exe').read_bytes(), b'kept')

    def test_extraction_refuses_escapes_and_links(self):
        for name in ('../evil.dll', '/abs.dll', 'C:/evil.dll', 'dir/../../evil.dll'):
            path = self.root / 'bad.zip'
            path.write_bytes(zipped({name: b'x'}))
            with self.subTest(name=name), self.assertRaises(InstallError):
                extract(path, self.root / 'out')
        link = self.root / 'link.tar'
        with tarfile.open(link, 'w') as bundle:
            info = tarfile.TarInfo('bin/python')
            info.type = tarfile.SYMTYPE
            info.linkname = '/usr/bin/python3'
            bundle.addfile(info)
        with self.assertRaises(InstallError):
            extract(link, self.root / 'out')

    def test_uv_script_pins_versions_resolution_date_and_shared_cache(self):
        catalog = load_catalog(self.write(catalog_data(self.engine_zip)))
        script = uv_install_script(catalog.engines['vllm'], root='/home/u/.local/share/evolution-lab',
                                   uv='/home/u/.local/share/evolution-lab/uv/uv', exclude_newer='2026-12-01T00:00:00Z')
        self.assertIn('UV_CACHE_DIR=/home/u/.local/share/evolution-lab/uv-cache', script)
        self.assertIn('--exclude-newer 2026-12-01T00:00:00Z', script)
        self.assertIn("vllm==0.34.0", script)
        self.assertIn('engines/vllm/0.34.0', script)


if __name__ == '__main__':
    unittest.main()
