import hashlib
import io
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Lock
import unittest
from unittest.mock import patch
import urllib.error

from evolution_lab.engine_bench.store import Artifact, ArtifactStore, StoreError, huggingface


REVISION = '85a51187d937d87d799be9a10fa30732ee31432c'


class Response(io.BytesIO):
    def __init__(self, body, status, headers):
        super().__init__(body)
        self.status = status
        self.headers = headers

    def getcode(self):
        return self.status


class Server:
    """Serves byte ranges of fixed files and records every request."""

    def __init__(self, files, *, ignore_range=False):
        self.files = files
        self.ignore_range = ignore_range
        self.requests = []
        self.fail = {}
        self.lock = Lock()

    def __call__(self, request, timeout):
        url = request.full_url
        start, end = map(int, re.fullmatch(r'bytes=(\d+)-(\d+)', request.get_header('Range')).groups())
        with self.lock:
            self.requests.append((url, start, end))
            failure = self.fail.get((url, start))
            if failure:
                self.fail[(url, start)] -= 1
        if failure:
            raise ConnectionResetError('synthetic drop')
        body = self.files[url]
        if self.ignore_range:
            return Response(body, 200, {})
        return Response(body[start:end + 1], 206, {'Content-Range': f'bytes {start}-{end}/{len(body)}'})


def artifact(name, body):
    return huggingface('unsloth/Qwen4-35B-A3B-GGUF', REVISION, name, hashlib.sha256(body).hexdigest(), len(body))


class ArtifactStoreTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.table = os.urandom(10_000)
        self.weights = os.urandom(7_000)

    def store(self, server, **options):
        options.setdefault('chunk_bytes', 1024)
        options.setdefault('connections', 4)
        return ArtifactStore(self.root / 'store', opener=server, sleep=lambda _: None, **options)

    def test_shared_shards_are_downloaded_once_and_linked_into_each_layout(self):
        first = artifact('UD-IQ2_M/model-00002-of-00002.gguf', self.table)
        second = artifact('UD-Q4_K_XL/model-00002-of-00002.gguf', self.table)
        weights = artifact('UD-IQ2_M/model-00001-of-00002.gguf', self.weights)
        server = Server({first.url: self.table, second.url: self.table, weights.url: self.weights})
        store = self.store(server)
        self.assertEqual(store.missing_bytes([first, second, weights]), 17_000)
        store.fetch_all([first, second, weights])
        self.assertEqual(sum(end - start + 1 for _, start, end in server.requests), 17_000)
        self.assertEqual(store.missing_bytes([first, second, weights]), 0)
        layout = store.materialize(self.root / 'llama', {'q2/model-00002-of-00002.gguf': first,
                                                         'q4/model-00002-of-00002.gguf': second})
        linked = layout / 'q2' / 'model-00002-of-00002.gguf'
        self.assertEqual(linked.read_bytes(), self.table)
        self.assertTrue(os.path.samefile(linked, store.blob(first.sha256)))
        store.materialize(self.root / 'llama', {'q2/model-00002-of-00002.gguf': first})
        before = len(server.requests)
        store.fetch_all([first])
        self.assertEqual(len(server.requests), before)

    def test_interrupted_download_resumes_with_the_missing_chunks_only(self):
        item = artifact('weights.gguf', self.weights)
        server = Server({item.url: self.weights})
        server.fail[(item.url, 3072)] = 99
        with self.assertRaises(StoreError):
            self.store(server, retries=1, connections=1).fetch(item)
        self.assertFalse(self.store(server).has(item))
        server.fail.clear()
        server.requests.clear()
        path = self.store(server).fetch(item)
        self.assertEqual(path.read_bytes(), self.weights)
        self.assertNotIn((item.url, 0, 1023), server.requests)
        self.assertIn((item.url, 3072, 4095), server.requests)
        self.assertEqual(os.listdir(self.root / 'store' / 'partial'), [])

    def test_transient_drops_are_retried(self):
        item = artifact('weights.gguf', self.weights)
        server = Server({item.url: self.weights})
        server.fail[(item.url, 1024)] = 2
        self.assertEqual(self.store(server).fetch(item).read_bytes(), self.weights)

    def test_wrong_bytes_never_become_a_blob(self):
        item = artifact('weights.gguf', self.weights)
        server = Server({item.url: os.urandom(len(self.weights))})
        store = self.store(server)
        with self.assertRaises(StoreError):
            store.fetch(item)
        self.assertFalse(store.has(item))
        self.assertEqual(os.listdir(self.root / 'store' / 'partial'), [])

    def test_server_that_ignores_ranges_is_rejected_for_split_downloads(self):
        item = artifact('weights.gguf', self.weights)
        with self.assertRaises(StoreError):
            self.store(Server({item.url: self.weights}, ignore_range=True), retries=0).fetch(item)
        whole = self.store(Server({item.url: self.weights}, ignore_range=True), chunk_bytes=8192).fetch(item)
        self.assertEqual(whole.read_bytes(), self.weights)

    def test_missing_files_fail_without_retries(self):
        item = artifact('weights.gguf', self.weights)
        calls = []

        def gone(request, timeout):
            calls.append(request)
            raise urllib.error.HTTPError(request.full_url, 404, 'missing', {}, None)

        with self.assertRaises(StoreError):
            self.store(gone, connections=1).fetch(item)
        self.assertEqual(len(calls), 1)

    def test_free_space_is_checked_before_downloading(self):
        item = artifact('weights.gguf', self.weights)
        server = Server({item.url: self.weights})
        usage = type('Usage', (), {'free': 1024})()
        with patch('shutil.disk_usage', return_value=usage), self.assertRaises(StoreError):
            self.store(server).fetch_all([item])
        self.assertEqual(server.requests, [])

    def test_pins_reject_unsafe_sources_and_layouts(self):
        digest = '0' * 64
        for url in ('http://huggingface.co/a', 'https://example.com/a', 'https://user@huggingface.co/a',
                    'https://huggingface.co:8443/a'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                Artifact(url, digest, 1)
        with self.assertRaises(ValueError):
            huggingface('unsloth/Qwen4-35B-A3B-GGUF', 'main', 'a.gguf', digest, 1)
        item = artifact('weights.gguf', self.weights)
        store = self.store(Server({item.url: self.weights}))
        store.fetch(item)
        for name in ('../escape', '/abs', 'a/../../b', 'C:/x', 'a\\b'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                store.materialize(self.root / 'layout', {name: item})


if __name__ == '__main__':
    unittest.main()
