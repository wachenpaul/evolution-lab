import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import unittest
import zipfile

from evolution_lab.engine_bench.catalog import CatalogError, load_catalog, render_args
from evolution_lab.engine_bench.installers import InstallError, NotInstalled, extract, find_external, install_archive
from evolution_lab.engine_bench.store import ArtifactStore


REVISION = '85a51187d937d87d799be9a10fa30732ee31432c'


def zipped(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as bundle:
        for name, body in entries.items():
            bundle.writestr(name, body)
    return buffer.getvalue()


def catalog_data(engine_zip, package=b'signed engine package'):
    return {
        'schema_version': 2,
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
            'package': {'source': 'url', 'url': 'https://github.com/example/strata/releases/download/v1/engine.tar.gz',
                        'sha256': hashlib.sha256(package).hexdigest(), 'size': len(package)},
        },
        'engines': {
            'llama.cpp': {'version': 'b1', 'license': 'MIT', 'source': 'https://github.com/ggml-org/llama.cpp',
                          'install': {'kind': 'archive', 'files': ['llama-zip'], 'binary': 'llama-server.exe'}},
            'launcher': {'version': '1', 'license': 'MIT', 'source': 'https://github.com/example/strata',
                         'env': {'STRATA_DATA_DIR': '{data}'},
                         'install': {'kind': 'archive', 'files': ['llama-zip'], 'binary': 'llama-server.exe',
                                     'links': {'packages/engine.tar.gz': 'package'},
                                     'setup': [['llama-server.exe', 'install-file', '{engine}/packages/engine.tar.gz']]}},
            'unsloth': {'version': 'owner-installed', 'license': 'Apache-2.0', 'source': 'https://github.com/unslothai/unsloth',
                        'install': {'kind': 'external', 'binary': 'unsloth',
                                    'candidates': ['{home}/.unsloth/studio/unsloth_studio/Scripts/unsloth.exe'],
                                    'running_port': 8888, 'running_marker': '.unsloth'}},
        },
        'profiles': [{
            'id': 'llama-q4', 'engine': 'llama.cpp', 'served_model': 'qwen4-35b-a3b',
            'layout': {'q4/main.gguf': 'q4-main', 'q4/table.gguf': 'table'},
            'args': ['llama-server.exe', '-m', '{models}/q4/main.gguf', '--port', '{port}', '-t', '{threads}'],
        }, {
            'id': 'unsloth-q4', 'engine': 'unsloth', 'served_model': 'auto',
            'layout': {'q4/main.gguf': 'q4-main'},
            'args': ['unsloth', 'run', '--model', '{models}/q4/main.gguf', '-p', '{port}'],
            'api_key_pattern': 'API Key:\\s+(sk-unsloth-\\S+)',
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
        self.assertEqual(sorted(catalog.artifacts_for([catalog.profile('unsloth-q4')])), ['q4-main'])
        self.assertEqual(render_args(profile, {'models': 'M', 'port': '1', 'threads': '16'}),
                         ['llama-server.exe', '-m', 'M/q4/main.gguf', '--port', '1', '-t', '16'])
        with self.assertRaises(CatalogError):
            render_args(profile, {'models': 'M'})

    def test_shipped_catalog_pins_shared_files_once(self):
        catalog = load_catalog()
        artifacts = catalog.artifacts_for(catalog.profiles)
        distinct = {artifact.sha256 for artifact in artifacts.values()}
        self.assertEqual(len(distinct), len(artifacts))
        self.assertEqual(sum(artifact.size for artifact in artifacts.values()), 52_646_952_053)
        for profile in catalog.profiles:
            self.assertIn('engram-iq4nl', profile.layout.values(), profile.id)
            self.assertEqual(profile.served_model, 'auto')
            if profile.engine == 'unsloth':
                self.assertIn('--disable-tools', profile.args)
            args = list(profile.args)
            loopback = '127.0.0.1' in args or ('--access' in args and args[args.index('--access') + 1] == 'local')
            self.assertTrue(loopback, profile.id)
            if profile.engine == 'strata':
                # Strata recognises Qwen4 files only through its family path; with own files MTP must be asked for.
                for flag, value in (('--family', 'qwen4-35b-a3b'), ('--model', 'UD-Q4_K_XL'), ('--mtp', 'on')):
                    self.assertEqual(args[args.index(flag) + 1], value)
        self.assertEqual({profile.engine for profile in catalog.profiles}, {'llama.cpp', 'strata', 'unsloth'})
        self.assertEqual(len(catalog.profiles), 10)

    def test_rejects_unpinned_or_unsafe_entries(self):
        changes = [
            lambda d: d['files']['q4-main'].update(revision='main'),
            lambda d: d['files']['llama-zip'].update(url='http://github.com/x.zip'),
            lambda d: d['profiles'][0].update(args=['llama-server.exe', '--port', '{shell}']),
            lambda d: d['profiles'][0].update(args=['cmd.exe', '/c', 'llama-server.exe']),
            lambda d: d['profiles'][0].update(stop_args=['taskkill', '/F']),
            lambda d: d['profiles'][1].update(api_key_pattern='sk-unsloth-\\S+'),
            lambda d: d['engines']['launcher']['install']['setup'][0].__setitem__(0, 'powershell.exe'),
            lambda d: d['engines']['launcher']['install'].update(links={'../x': 'package'}),
            lambda d: d['engines']['launcher'].update(env={'PATH': '{home}'}),
            lambda d: d['engines']['unsloth']['install'].update(files=['llama-zip']),
            lambda d: d['engines']['unsloth']['install'].update(running_marker=None),
            lambda d: d['engines']['unsloth']['install'].update(binary='..\\unsloth'),
            lambda d: d['profiles'][0].update(layout={'../escape.gguf': 'q4-main'}),
            lambda d: d['profiles'][0].update(remote_code={'processing_qwen4.py': 'unpinned'}),
            lambda d: d['profiles'][0].update(served_model='llama-3'),
            lambda d: d['profiles'].append(dict(d['profiles'][0])),
            lambda d: d.update(schema_version=1),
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

    def test_setup_steps_run_once_with_linked_packages_and_private_state(self):
        package = b'signed engine package'
        catalog = load_catalog(self.write(catalog_data(self.engine_zip, package)))
        store = ArtifactStore(self.root / 'store', opener=lambda request, timeout: self.fail('no download'))
        for body in (self.engine_zip, package):
            blob = store.blob(hashlib.sha256(body).hexdigest())
            blob.parent.mkdir(parents=True, exist_ok=True)
            blob.write_bytes(body)
        calls = []

        def runner(argv, **options):
            calls.append((argv, options['env']['STRATA_DATA_DIR']))
            self.assertEqual(Path(argv[2]).read_bytes(), package)
            return subprocess.CompletedProcess(argv, 0, b'', b'')

        engine = catalog.engines['launcher']
        target = install_archive(engine, catalog, store, self.root / 'engines', data_dir=self.root / 'data',
                                 runner=runner, log=lambda *_: None)
        self.assertEqual(calls, [([str(target / 'llama-server.exe'), 'install-file',
                                   f'{target}/packages/engine.tar.gz'], str(self.root / 'data'))])
        install_archive(engine, catalog, store, self.root / 'engines', data_dir=self.root / 'data', runner=runner,
                        log=lambda *_: None)
        self.assertEqual(len(calls), 1)

        def failing(argv, **options):
            return subprocess.CompletedProcess(argv, 5, b'not signed', b'')

        (target / '.evolution-lab-installed.json').unlink()
        with self.assertRaisesRegex(InstallError, 'not signed'):
            install_archive(engine, catalog, store, self.root / 'engines', runner=failing, log=lambda *_: None)
        self.assertFalse((target / '.evolution-lab-installed.json').exists())

    def test_external_engines_are_found_not_installed(self):
        catalog = load_catalog(self.write(catalog_data(self.engine_zip)))
        engine = catalog.engines['unsloth']
        home = self.root / 'home'
        with self.assertRaises(NotInstalled):
            find_external(engine, {'USERPROFILE': str(home)}, which=lambda name: None)
        self.assertEqual(find_external(engine, {'USERPROFILE': str(home)}, which=lambda name: '/usr/bin/unsloth'),
                         Path('/usr/bin/unsloth'))
        exe = home / '.unsloth' / 'studio' / 'unsloth_studio' / 'Scripts' / 'unsloth.exe'
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b'')
        self.assertEqual(find_external(engine, {'USERPROFILE': str(home)}, which=lambda name: None), exe)

if __name__ == '__main__':
    unittest.main()
