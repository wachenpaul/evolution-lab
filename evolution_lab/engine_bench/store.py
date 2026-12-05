"""Content-addressed, resumable store for pinned model and engine downloads.

Every file is identified by its SHA-256 and stored once under ``blobs/``. Two
quantizations or engines that need the same bytes (for example the shared
n-gram table shard of the Qwen4 GGUF quants, or the same GGUF for two engines)
share one blob. Engine layouts are built with hard links, so they cost no extra
disk space and no second download.

A download uses several ranged HTTPS connections, records finished chunks and
resumes after an interruption. A blob only appears in ``blobs/`` after its full
SHA-256 matched the pinned value, so an existing blob is a verified one.
No credentials are sent: all pinned sources are public.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
from threading import Event, Lock
import time
from typing import Callable
import urllib.error
import urllib.parse
import urllib.request


SHA256 = re.compile(r'[0-9a-f]{64}')
DEFAULT_CONNECTIONS = 8
DEFAULT_CHUNK_BYTES = 64 * 1024 * 1024
MAX_ARTIFACT_BYTES = 256 * 1024**3
FREE_SPACE_MARGIN = 2 * 1024**3
_READ_BYTES = 1024 * 1024
_ALLOWED_HOSTS = ('huggingface.co', 'github.com')


class StoreError(RuntimeError):
    """A download could not be completed or verified."""


@dataclass(frozen=True, slots=True)
class Artifact:
    """One pinned file: an immutable public HTTPS source and its exact digest."""

    url: str
    sha256: str
    size: int

    def __post_init__(self):
        parts = urllib.parse.urlsplit(self.url) if type(self.url) is str else None
        if (parts is None or parts.scheme != 'https' or parts.hostname not in _ALLOWED_HOSTS
                or parts.username or parts.password or parts.port not in (None, 443)):
            raise ValueError('artifacts come from pinned public HTTPS sources only')
        if type(self.sha256) is not str or SHA256.fullmatch(self.sha256) is None:
            raise ValueError('artifact SHA-256 must be 64 lowercase hex digits')
        if type(self.size) is not int or not 0 < self.size <= MAX_ARTIFACT_BYTES:
            raise ValueError('invalid artifact size')


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, url):
        if urllib.parse.urlsplit(url).scheme != 'https':
            raise StoreError('download redirect left HTTPS')
        return super().redirect_request(request, fp, code, message, headers, url)


def _default_open(request: urllib.request.Request, timeout: float):
    opener = urllib.request.build_opener(_HttpsOnly())
    return opener.open(request, timeout=timeout)


def _relative(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if (type(name) is not str or not name or path.is_absolute() or '\\' in name or ':' in name
            or any(part in ('', '.', '..') for part in path.parts)):
        raise ValueError('layout paths must be relative and stay inside the layout')
    return path


class ArtifactStore:
    """Verified blobs plus resumable partial downloads below one root directory."""

    def __init__(self, root: str | Path, *, connections: int = DEFAULT_CONNECTIONS,
                 chunk_bytes: int = DEFAULT_CHUNK_BYTES, timeout: float = 60.0, retries: int = 5,
                 opener: Callable = _default_open, progress: Callable[[str, int, int], None] | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        if type(connections) is not int or not 1 <= connections <= 32:
            raise ValueError('connections must be 1–32')
        if type(chunk_bytes) is not int or not 1 <= chunk_bytes <= 1024**3:
            raise ValueError('invalid chunk size')
        self.root = Path(root)
        self._blobs = self.root / 'blobs'
        self._partial = self.root / 'partial'
        self._blobs.mkdir(parents=True, exist_ok=True)
        self._partial.mkdir(parents=True, exist_ok=True)
        self._connections = connections
        self._chunk = chunk_bytes
        self._timeout = timeout
        self._retries = retries
        self._open = opener
        self._progress = progress
        self._sleep = sleep

    def blob(self, sha256: str) -> Path:
        if type(sha256) is not str or SHA256.fullmatch(sha256) is None:
            raise ValueError('invalid SHA-256')
        return self._blobs / sha256[:2] / sha256

    def has(self, artifact: Artifact) -> bool:
        path = self.blob(artifact.sha256)
        try:
            return path.stat().st_size == artifact.size
        except FileNotFoundError:
            return False

    def missing_bytes(self, artifacts) -> int:
        unique = {artifact.sha256: artifact for artifact in artifacts}
        return sum(artifact.size for artifact in unique.values() if not self.has(artifact))

    def check_space(self, artifacts) -> None:
        needed = self.missing_bytes(artifacts)
        free = shutil.disk_usage(self.root).free
        if needed and needed + FREE_SPACE_MARGIN > free:
            raise StoreError(f'downloads need {needed / 1e9:.1f} GB plus a 2 GB margin, '
                             f'but only {free / 1e9:.1f} GB are free below {self.root}')

    def fetch_all(self, artifacts) -> dict[str, Path]:
        """Fetch each distinct digest once, after checking free disk space."""
        unique = {}
        for artifact in artifacts:
            known = unique.setdefault(artifact.sha256, artifact)
            if known.size != artifact.size:
                raise ValueError('one digest is pinned with two different sizes')
        self.check_space(unique.values())
        return {digest: self.fetch(artifact) for digest, artifact in unique.items()}

    def fetch(self, artifact: Artifact) -> Path:
        if type(artifact) is not Artifact:
            raise ValueError('typed artifact required')
        target = self.blob(artifact.sha256)
        if self.has(artifact):
            return target
        part = self._partial / f'{artifact.sha256}.part'
        state_path = self._partial / f'{artifact.sha256}.json'
        chunks = [(start, min(start + self._chunk, artifact.size) - 1)
                  for start in range(0, artifact.size, self._chunk)]
        done = self._load_state(state_path, artifact, part)
        if not part.exists():
            with part.open('wb') as handle:
                handle.truncate(artifact.size)
            done = set()
        lock = Lock()
        received = [sum(end - start + 1 for start, end in chunks if start in done)]

        def record(start: int, count: int) -> None:
            with lock:
                received[0] += count
                if start is not None:
                    done.add(start)
                    self._save_state(state_path, artifact, done)
                if self._progress is not None:
                    self._progress(artifact.sha256, received[0], artifact.size)

        pending = [chunk for chunk in chunks if chunk[0] not in done]
        abort = Event()
        if pending:
            with ThreadPoolExecutor(max_workers=min(self._connections, len(pending)),
                                    thread_name_prefix='download') as pool:
                futures = [pool.submit(self._fetch_chunk, artifact, part, start, end, record, abort)
                           for start, end in pending]
                errors = [future.exception() for future in futures]
            failure = next((error for error in errors if error is not None), None)
            if failure is not None:
                raise failure
        digest = hashlib.sha256()
        with part.open('rb') as handle:
            while block := handle.read(_READ_BYTES * 8):
                digest.update(block)
        if digest.hexdigest() != artifact.sha256:
            part.unlink(missing_ok=True)
            state_path.unlink(missing_ok=True)
            raise StoreError(f'downloaded bytes do not match the pinned SHA-256 {artifact.sha256[:12]}')
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(part, target)
        state_path.unlink(missing_ok=True)
        return target

    @staticmethod
    def _load_state(path: Path, artifact: Artifact, part: Path) -> set[int]:
        try:
            state = json.loads(path.read_text(encoding='utf-8'))
            if (state.get('url') == artifact.url and state.get('size') == artifact.size
                    and part.stat().st_size == artifact.size):
                return {value for value in state.get('done', []) if type(value) is int}
        except (OSError, ValueError, AttributeError):
            pass
        part.unlink(missing_ok=True)
        return set()

    @staticmethod
    def _save_state(path: Path, artifact: Artifact, done: set[int]) -> None:
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps({'url': artifact.url, 'size': artifact.size, 'done': sorted(done)}),
                             encoding='utf-8')
        os.replace(temporary, path)

    def _fetch_chunk(self, artifact: Artifact, part: Path, start: int, end: int, record, abort: Event) -> None:
        for attempt in range(self._retries + 1):
            if abort.is_set():
                raise StoreError('download stopped after another chunk failed')
            written = 0
            try:
                request = urllib.request.Request(artifact.url, headers={
                    'Range': f'bytes={start}-{end}', 'User-Agent': 'evolution-lab-bench/1',
                    'Accept-Encoding': 'identity'})
                with self._open(request, self._timeout) as response, part.open('r+b') as handle:
                    status = getattr(response, 'status', None) or response.getcode()
                    expected = end - start + 1
                    if status == 200 and start == 0 and expected == artifact.size:
                        pass
                    elif status != 206 or not _range_matches(response.headers.get('Content-Range'), start, end):
                        raise StoreError('server ignored the byte range request')
                    handle.seek(start)
                    while written < expected:
                        block = response.read(min(_READ_BYTES, expected - written))
                        if not block:
                            break
                        handle.write(block)
                        written += len(block)
                        record(None, len(block))
                    if written != expected:
                        raise StoreError('download ended early')
                record(start, 0)
                return
            except (OSError, urllib.error.URLError, StoreError) as error:
                record(None, -written)
                if attempt == self._retries or (isinstance(error, urllib.error.HTTPError)
                                                and error.code in (401, 403, 404, 410)):
                    abort.set()
                    raise StoreError(f'download failed for {_display(artifact.url)}: {type(error).__name__}') from None
                self._sleep(min(30.0, 2.0 ** attempt))

    def materialize(self, directory: str | Path, layout: dict[str, Artifact]) -> Path:
        """Hard-link verified blobs into an engine's expected file layout."""
        base = Path(directory)
        base.mkdir(parents=True, exist_ok=True)
        for name, artifact in sorted(layout.items()):
            relative = _relative(name)
            source = self.blob(artifact.sha256)
            if not self.has(artifact):
                raise StoreError(f'{name} is not downloaded yet')
            target = base.joinpath(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                if os.path.samefile(source, target):
                    continue
                target.unlink()
            except FileNotFoundError:
                pass
            try:
                os.link(source, target)
            except OSError:
                shutil.copyfile(source, target)
        return base


def _range_matches(header: str | None, start: int, end: int) -> bool:
    match = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+|\*)', (header or '').strip())
    return match is not None and int(match.group(1)) == start and int(match.group(2)) == end


def _display(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return f'{parts.hostname}{parts.path}'


def huggingface(repo: str, revision: str, path: str, sha256: str, size: int) -> Artifact:
    """A file of a Hugging Face repository at an exact commit."""
    if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*', repo or '') is None:
        raise ValueError('invalid Hugging Face repository')
    if re.fullmatch(r'[0-9a-f]{40}', revision or '') is None:
        raise ValueError('pin Hugging Face files to a full commit ID')
    _relative(path)
    quoted = urllib.parse.quote(path)
    return Artifact(f'https://huggingface.co/{repo}/resolve/{revision}/{quoted}', sha256, size)
