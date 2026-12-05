"""Fully automatic engine benchmark: preflight, download, install, then one load per profile.

Run ``python -m evolution_lab.engine_bench run --confirm-bakeoff`` on the
Windows inference host. Everything goes below one user-owned root directory
(default ``%LOCALAPPDATA%\\EvolutionLab\\engine-bench``). No administrator rights
are used. Reports are written below ``results/engine-bench/<timestamp>/`` and
are never overwritten.

Order of work, chosen to keep the measurements clean and the downloads short:

1. Preflight: GPU, driver, free VRAM, free disk, RAM and (if needed) WSL2.
2. Download every distinct file once, before any measurement, so network and
   hashing never compete with a running engine.
3. Install every engine once.
4. For each profile: link its files, start the server once, run all
   workloads, stop it and wait until the GPU memory is released.
   Profiles that read the same model files run back to back, so later loads
   come from the operating system's file cache instead of the disk.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import subprocess
import sys
import time

from .. import inference_probe as probe
from ..publishers import NvidiaSmi
from .catalog import DEFAULT_CATALOG, Catalog, CatalogError, Profile, load_catalog, render_args
from .installers import InstallError, Wsl, install_archive, uv_install_script
from .runner import Workloads, run_workloads
from .server import EngineServer, ServerError
from .store import ArtifactStore, StoreError


EXCLUDE_NEWER = '2026-12-05T00:00:00Z'
MIN_FREE_VRAM_MIB = 30_000


class BenchError(RuntimeError):
    """The benchmark cannot continue safely."""


def default_root() -> Path:
    base = os.environ.get('LOCALAPPDATA')
    return Path(base) / 'EvolutionLab' / 'engine-bench' if base else Path.home() / '.cache' / 'evolution-lab-bench'


def physical_cores() -> int:
    logical = os.cpu_count() or 2
    if os.name == 'nt':
        try:
            output = subprocess.run(['powershell', '-NoProfile', '-Command',
                                     '(Get-CimInstance Win32_Processor | Measure-Object NumberOfCores -Sum).Sum'],
                                    capture_output=True, text=True, timeout=30, check=False).stdout.strip()
            return max(1, int(output))
        except (OSError, ValueError, subprocess.SubprocessError):
            return max(1, logical // 2)
    try:
        cores = set()
        core = package = None
        for line in Path('/proc/cpuinfo').read_text().splitlines():
            if line.startswith('physical id'):
                package = line.split(':')[1].strip()
            elif line.startswith('core id'):
                core = line.split(':')[1].strip()
                cores.add((package, core))
        return max(1, len(cores)) if cores else max(1, logical // 2)
    except OSError:
        return max(1, logical // 2)


def total_ram_bytes() -> int | None:
    if os.name == 'nt':
        class Status(ctypes.Structure):
            _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong), ('total', ctypes.c_ulonglong),
                        ('available', ctypes.c_ulonglong), ('page_total', ctypes.c_ulonglong),
                        ('page_available', ctypes.c_ulonglong), ('virtual_total', ctypes.c_ulonglong),
                        ('virtual_available', ctypes.c_ulonglong), ('extended', ctypes.c_ulonglong)]
        status = Status()
        status.length = ctypes.sizeof(Status)
        return status.total if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
    try:
        for line in Path('/proc/meminfo').read_text().splitlines():
            if line.startswith('MemTotal:'):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError):
        pass
    return None


def verify_remote_code(profile: Profile, model_dir: Path) -> None:
    """Refuse to start an engine whose executable model files differ from the reviewed pins."""
    for relative, expected in profile.remote_code.items():
        path = model_dir.joinpath(*PurePosixPath(relative).parts)
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            raise BenchError(f'{profile.id}: reviewed file {relative} is missing') from None
        if digest != expected:
            raise BenchError(f'{profile.id}: {relative} differs from the reviewed SHA-256; refusing to start')


def wait_for_vram(gpu: NvidiaSmi, baseline_mib: float | None, *, timeout: float = 120, sleep=time.sleep) -> float | None:
    """After a stop, wait until GPU memory falls back near the pre-profile level."""
    deadline = time.monotonic() + timeout
    while True:
        reading = gpu.read()
        used = None if reading is None else reading.memory_used_mib
        if used is None or baseline_mib is None or used <= baseline_mib + 1024 or time.monotonic() > deadline:
            return used
        sleep(2)


class Benchmark:
    def __init__(self, catalog: Catalog, root: Path, results: Path, *, profiles: list[Profile],
                 workloads: Workloads, wsl_distro: str | None, gpu: NvidiaSmi, log=print):
        self.catalog = catalog
        self.root = root
        self.results = results
        self.profiles = profiles
        self.workloads = workloads
        self.wsl = Wsl(wsl_distro) if wsl_distro else None
        self.gpu = gpu
        self.log = log
        self.store = ArtifactStore(root / 'store', progress=self._progress)
        self._last_progress = 0.0
        self.threads = physical_cores()
        self.engine_dirs: dict[str, str] = {}
        self.wsl_root: str | None = None

    def _progress(self, digest: str, done: int, total: int) -> None:
        now = time.monotonic()
        if now - self._last_progress >= 10 or done == total:
            self._last_progress = now
            self.log(f'  {digest[:12]}: {done / 1e9:.1f} / {total / 1e9:.1f} GB')

    def needs_wsl(self) -> bool:
        return any(self.catalog.engines[profile.engine].platform == 'wsl' for profile in self.profiles)

    def preflight(self) -> dict:
        reading = self.gpu.read()
        facts = {'os': platform.platform(), 'python': platform.python_version(), 'physical_cores': self.threads,
                 'ram_bytes': total_ram_bytes(), 'nvidia_smi': self.gpu.executable is not None,
                 'gpu': None if reading is None else {
                     'memory_total_mib': reading.memory_total_mib, 'memory_used_mib': reading.memory_used_mib}}
        if reading is None:
            raise BenchError('nvidia-smi did not report the GPU; install or repair the NVIDIA driver first')
        free = None if None in (reading.memory_total_mib, reading.memory_used_mib) else \
            reading.memory_total_mib - reading.memory_used_mib
        if free is not None and free < MIN_FREE_VRAM_MIB:
            raise BenchError(f'only {free:.0f} MiB of GPU memory are free; close other model servers '
                             '(for example Unsloth Studio) before the benchmark')
        if self.needs_wsl():
            if self.wsl is None:
                raise BenchError('selected profiles run in WSL2; pass --wsl-distro or deselect them')
            try:
                facts['wsl_kernel'] = self.wsl.bash('uname -r', timeout=120).strip()
                facts['wsl_gpu'] = self.wsl.bash('nvidia-smi --query-gpu=name --format=csv,noheader', timeout=120).strip()
            except (InstallError, OSError, subprocess.SubprocessError) as error:
                raise BenchError(f'WSL2 distribution {self.wsl.distro!r} is not usable with the GPU: {error}') from None
            self.wsl_root = self.wsl.home() + '/.local/share/evolution-lab-bench'
        self.store.check_space(self.catalog.artifacts_for(self.profiles).values())
        return facts

    def download(self) -> None:
        artifacts = self.catalog.artifacts_for(self.profiles)
        missing = self.store.missing_bytes(artifacts.values())
        self.log(f'Downloading {missing / 1e9:.1f} GB of {len(artifacts)} pinned files '
                 f'({sum(a.size for a in {x.sha256: x for x in artifacts.values()}.values()) / 1e9:.1f} GB distinct)')
        self.store.fetch_all(artifacts.values())

    def install(self) -> None:
        for name in sorted({profile.engine for profile in self.profiles}):
            engine = self.catalog.engines[name]
            self.log(f'Installing {name} {engine.version}')
            if engine.install.kind == 'archive':
                self.engine_dirs[name] = str(install_archive(engine, self.catalog, self.store, self.root / 'engines'))
            elif engine.install.kind == 'uv':
                uv = self._wsl_uv()
                self.wsl.bash(uv_install_script(engine, root=self.wsl_root, uv=uv, exclude_newer=EXCLUDE_NEWER),
                              timeout=7200)
                self.engine_dirs[name] = f'{self.wsl_root}/engines/{name}/{engine.version}'
            else:
                self.engine_dirs[name] = ''

    def _wsl_uv(self) -> str:
        uv = f'{self.wsl_root}/uv/uv'
        source = self.catalog.files.get('uv-linux')
        if source is None:
            raise BenchError('the catalog has no pinned uv for WSL2')
        archive = self.store.fetch(source)
        self.wsl.bash(f'set -e; mkdir -p {self.wsl_root}/uv; '
                      f'tar -xzf "$(wslpath -u {json.dumps(str(archive))})" --strip-components=1 -C {self.wsl_root}/uv; '
                      f'test -x {uv}', timeout=600)
        return uv

    def model_dir(self, profile: Profile) -> Path:
        return self.store.materialize(self.root / 'models' / profile.id,
                                      {path: self.catalog.files[name] for path, name in profile.layout.items()})

    def run_profile(self, profile: Profile) -> dict:
        engine = self.catalog.engines[profile.engine]
        model_dir = self.model_dir(profile)
        verify_remote_code(profile, model_dir)
        in_wsl = engine.platform == 'wsl'
        models = self.wsl.bash(f'wslpath -u {json.dumps(str(model_dir))}', timeout=60).strip() if in_wsl else str(model_dir)
        values = {'port': str(profile.port), 'models': models, 'engine': self.engine_dirs.get(profile.engine, ''),
                  'threads': str(self.threads)}
        argv = render_args(profile, values)
        if engine.install.binary and not in_wsl:
            argv[0] = str(Path(self.engine_dirs[profile.engine]) / argv[0])
        baseline = self.gpu.read()
        baseline_mib = None if baseline is None else baseline.memory_used_mib
        env = None if not profile.env or in_wsl else {**os.environ, **profile.env}
        if in_wsl and profile.env:
            argv = ['env', *[f'{key}={value}' for key, value in sorted(profile.env.items())], *argv]
        server = EngineServer(argv, port=profile.port, model=profile.served_model, env=env,
                              log_path=self.results / f'{profile.id}.log', wsl_distro=self.wsl.distro if in_wsl else None)
        report = {'profile': profile.id, 'engine': engine.name, 'engine_version': engine.version,
                  'description': profile.description, 'argv': argv,
                  'files': {path: self.catalog.files[name].sha256 for path, name in profile.layout.items()}}
        self.log(f'Profile {profile.id}: loading {engine.name} {engine.version}')
        try:
            server.start()
            report['load_seconds'] = server.wait_ready(profile.ready_timeout_s)
            self.log(f'  loaded in {report["load_seconds"]:.0f} s')
            report.update(run_workloads(server.url, profile.served_model, self.workloads, gpu=self.gpu, log=self.log))
        except (ServerError, ValueError, OSError) as error:
            report['error'] = str(error)
            self.log(f'  failed: {error}')
        finally:
            try:
                server.stop()
            except ServerError as error:
                report['stop_error'] = str(error)
                raise BenchError(f'{profile.id}: {error}') from None
            report['gpu_memory_after_stop_mib'] = wait_for_vram(self.gpu, baseline_mib)
        return report

    def run(self) -> list[dict]:
        self.results.mkdir(parents=True, exist_ok=False)
        environment = self.preflight()
        (self.results / 'environment.json').write_text(json.dumps(environment, indent=2), encoding='utf-8')
        self.download()
        self.install()
        reports = []
        for profile in order_profiles(self.profiles):
            report = self.run_profile(profile)
            probe.write_report(self.results / f'{profile.id}.json', report)
            reports.append(report)
        (self.results / 'summary.md').write_text(summary_markdown(reports, environment), encoding='utf-8')
        return reports


def order_profiles(profiles: list[Profile]) -> list[Profile]:
    """Keep profiles that share model files adjacent, in catalog order otherwise."""
    ordered, remaining = [], list(profiles)
    while remaining:
        current = remaining.pop(0)
        ordered.append(current)
        files = set(current.layout.values())
        sharing = [profile for profile in remaining if files & set(profile.layout.values())]
        for profile in sharing:
            remaining.remove(profile)
        ordered.extend(sharing)
    return ordered


def _cell(value, digits=1) -> str:
    return '–' if value is None else f'{value:.{digits}f}'


def summary_markdown(reports: list[dict], environment: dict) -> str:
    lines = ['# Engine benchmark summary', '',
             f'GPU memory {environment.get("gpu")}, {environment.get("physical_cores")} physical cores, '
             f'RAM {(environment.get("ram_bytes") or 0) / 1024**3:.0f} GiB.', '',
             '| Profile | Load s | Valid | Decode tok/s (1 stream) | Aggregate tok/s c=1 / c=8 | p95 s c=8 | '
             'Long prompt first output s | VRAM max MiB | Status |',
             '|---|---|---|---|---|---|---|---|---|']
    for report in reports:
        summary = report.get('summary', {})
        aggregate = summary.get('aggregate_tps_by_concurrency', {})
        status = report.get('error') or summary.get('blocked') or 'ok'
        lines.append(f'| {report["profile"]} | {_cell(report.get("load_seconds"), 0)} | '
                     f'{summary.get("valid", 0)}/{summary.get("requests", 0)} | '
                     f'{_cell(summary.get("single_stream_decode_tps"))} | '
                     f'{_cell(aggregate.get("1"))} / {_cell(aggregate.get("8"))} | '
                     f'{_cell(summary.get("p95_request_s_by_concurrency", {}).get("8"), 2)} | '
                     f'{_cell(summary.get("long_prompt_first_output_s"), 2)} | '
                     f'{_cell(summary.get("gpu_memory_max_mib"), 0)} | {status} |')
    lines += ['', 'Decode rate: server-reported output tokens over the streamed output window, median of two '
              'long structured outputs. Aggregate: server-reported output tokens per wall second across '
              '24 requests. Valid: exact-match synthetic checks. VRAM: nvidia-smi point samples.', '']
    return '\n'.join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog='python -m evolution_lab.engine_bench', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=['plan', 'download', 'run'])
    parser.add_argument('--catalog', type=Path, default=DEFAULT_CATALOG)
    parser.add_argument('--root', type=Path, default=default_root())
    parser.add_argument('--results', type=Path, default=Path('results') / 'engine-bench')
    parser.add_argument('--profile', action='append', help='run only these profile IDs (repeatable)')
    parser.add_argument('--wsl-distro', help='WSL2 distribution for Linux engines, e.g. Ubuntu')
    parser.add_argument('--nvidia-smi', default='nvidia-smi')
    parser.add_argument('--repeats', type=int, default=2)
    parser.add_argument('--confirm-bakeoff', action='store_true', help='required for run: sends model requests')
    args = parser.parse_args(argv)
    try:
        catalog = load_catalog(args.catalog)
        profiles = [catalog.profile(name) for name in args.profile] if args.profile else list(catalog.profiles)
        stamp = time.strftime('%Y%m%d-%H%M%S')
        bench = Benchmark(catalog, args.root, args.results / stamp, profiles=profiles,
                          workloads=Workloads(repeats=args.repeats), wsl_distro=args.wsl_distro,
                          gpu=NvidiaSmi(args.nvidia_smi))
        if args.command == 'plan':
            artifacts = catalog.artifacts_for(profiles)
            distinct = {artifact.sha256: artifact for artifact in artifacts.values()}
            print(json.dumps({'profiles': [profile.id for profile in order_profiles(profiles)],
                              'engines': sorted({profile.engine for profile in profiles}),
                              'files': len(artifacts), 'distinct_files': len(distinct),
                              'download_gb': round(sum(a.size for a in distinct.values()) / 1e9, 1),
                              'missing_gb': round(bench.store.missing_bytes(distinct.values()) / 1e9, 1),
                              'root': str(args.root)}, indent=2))
            return 0
        if args.command == 'download':
            bench.download()
            return 0
        if not args.confirm_bakeoff:
            parser.error('run starts engines and sends model requests; pass --confirm-bakeoff')
        reports = bench.run()
        print((bench.results / 'summary.md').read_text(encoding='utf-8'))
        return 0 if all('error' not in report for report in reports) else 3
    except (BenchError, CatalogError, StoreError, InstallError) as error:
        print(f'engine benchmark stopped: {error}', file=sys.stderr)
        return 2
