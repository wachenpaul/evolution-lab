"""Fully automatic engine benchmark: preflight, download, install, then one load per profile.

Run ``scripts/benchmark-engines.ps1`` (or ``python -m evolution_lab.engine_bench
run --confirm-bakeoff``) on the Windows inference host. Everything goes below
one user-owned root directory (default
``%LOCALAPPDATA%\\EvolutionLab\\engine-bench``). No administrator rights are
used. Reports are written below ``results/engine-bench/<timestamp>/`` and are
never overwritten.

Order of work, chosen to keep the measurements clean and the downloads short:

1. Preflight: GPU, driver, a running Unsloth Studio (stopped, it holds the
   GPU), free GPU memory, free disk, RAM and the system libraries each engine
   needs. Profiles that cannot run here are skipped with the reason.
2. Download every distinct file once, before any measurement, so network and
   hashing never compete with a running engine.
3. Install every engine once.
4. For each profile: link its files, start the server once, run all
   workloads, stop it and wait until the GPU memory is released. Profiles
   that read the same model files run back to back, so later loads come from
   the operating system's file cache instead of the disk.
"""

from __future__ import annotations

import argparse
import ctypes
from dataclasses import replace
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
from .catalog import DEFAULT_CATALOG, Catalog, CatalogError, Engine, Profile, load_catalog, render
from .installers import InstallError, NotInstalled, engine_environment, find_external, install_archive
from .runner import Workloads, run_workloads
from .server import EngineServer, ServerError
from .store import ArtifactStore, StoreError


MIN_FREE_VRAM_MIB = 28_000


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
        package = None
        for line in Path('/proc/cpuinfo').read_text().splitlines():
            if line.startswith('physical id'):
                package = line.split(':')[1].strip()
            elif line.startswith('core id'):
                cores.add((package, line.split(':')[1].strip()))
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


def system_directory() -> Path | None:
    root = os.environ.get('SystemRoot')
    return Path(root) / 'System32' if os.name == 'nt' and root else None


def missing_libraries(engine: Engine, system_dir: Path | None) -> list[str]:
    """System DLLs the engine needs that Windows does not have (checked on Windows only)."""
    if system_dir is None:
        return []
    return [dll for dll in engine.install.requires if not (system_dir / dll).is_file()]


def gpu_identity(executable: str | None) -> dict:
    if executable is None:
        return {}
    try:
        line = subprocess.run([executable, '--id=0', '--query-gpu=name,driver_version,memory.total',
                               '--format=csv,noheader,nounits'], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=30, check=False).stdout.strip()
        name, driver, memory = (part.strip() for part in line.split(','))
        return {'name': name, 'driver': driver, 'memory_total_mib': float(memory)}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def windows_listener(port: int, runner=subprocess.run) -> list[tuple[int, str, str]]:
    """The process listening on a local port and its parents: ``(pid, executable, command line)``.

    Windows only, no administrator rights needed for the user's own processes.
    The parents matter because a Python venv launcher (``Scripts\\unsloth.exe``)
    starts the base interpreter, and that base process is the one that listens.
    """
    if os.name != 'nt':
        return []
    script = (f'$c = Get-NetTCPConnection -State Listen -LocalPort {int(port)} -ErrorAction SilentlyContinue | '
              'Select-Object -First 1; if ($c) { $id = $c.OwningProcess; for ($i = 0; $i -lt 6 -and $id; $i++) { '
              '$p = Get-CimInstance Win32_Process -Filter "ProcessId=$id" -ErrorAction SilentlyContinue; '
              'if (-not $p) { break }; Write-Output ("{0}`t{1}`t{2}" -f $p.ProcessId, $p.ExecutablePath, '
              "($p.CommandLine -replace \"`t\", ' ')); $id = $p.ParentProcessId } }")
    try:
        output = runner(['powershell', '-NoProfile', '-NonInteractive', '-Command', script], stdin=subprocess.DEVNULL,
                        capture_output=True, text=True, timeout=60, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    chain = []
    for line in (output or '').splitlines():
        pid, _, rest = line.strip().partition('\t')
        path, _, command = rest.partition('\t')
        if pid.isdigit():
            chain.append((int(pid), path.strip(), command.strip()))
    return chain


def stop_running_instance(engine: Engine, *, listener=windows_listener, runner=subprocess.run, log=print,
                          pause=time.sleep) -> dict | None:
    """Stop the owner's running instance of an engine (Unsloth Studio), because it holds the GPU.

    The listening process or one of its two nearest parents must name the
    engine's marker in its executable path or command line. The topmost
    process of that matching chain is stopped with its whole tree. Anything
    else on the port is reported and left alone.
    """
    port, marker = engine.install.running_port, engine.install.running_marker
    if port is None:
        return None
    chain = listener(port)
    if not chain:
        return None

    def matches(entry):
        return marker.lower() in (entry[1] + ' ' + entry[2]).lower()

    first = next((index for index, entry in enumerate(chain[:3]) if matches(entry)), None)
    if first is None:
        pid, path, _ = chain[0]
        raise BenchError(f'port {port} is used by {path or f"process {pid}"}, which is not {engine.name}; '
                         'close it before the benchmark')
    top = first
    while top + 1 < len(chain) and matches(chain[top + 1]):
        top += 1
    pid = chain[top][0]
    executable = next((entry[1] for entry in chain[first:top + 1]
                       if Path(entry[1].replace('\\', '/')).name.lower() == f'{engine.install.binary.lower()}.exe'), None)
    log(f'Stopping the running {engine.name} instance on port {port} (process {pid} and its children) to free the GPU')
    runner(['taskkill', '/PID', str(pid), '/T', '/F'], stdin=subprocess.DEVNULL, capture_output=True, timeout=120,
           check=False)
    for _ in range(60):
        if not listener(port):
            break
        pause(1)
    else:
        raise BenchError(f'{engine.name} on port {port} did not stop; close it before the benchmark')
    return {'stopped': f'{engine.name} process {pid} on port {port}', 'executable': executable}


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


def wait_for_vram(gpu, baseline_mib: float | None, *, timeout: float = 120, sleep=time.sleep) -> float | None:
    """After a stop, wait until GPU memory falls back near the pre-profile level."""
    deadline = time.monotonic() + timeout
    while True:
        reading = gpu.read()
        used = None if reading is None else reading.memory_used_mib
        if used is None or baseline_mib is None or used <= baseline_mib + 1024 or time.monotonic() > deadline:
            return used
        sleep(2)


def order_profiles(profiles: list[Profile]) -> list[Profile]:
    """Run profiles that serve the same model files back to back, groups in catalog order.

    The second and later loads of the same files then come from the operating
    system's file cache. Load times are reported per profile, so the cold
    first load stays visible.
    """
    groups: dict[frozenset, list[Profile]] = {}
    for profile in profiles:
        groups.setdefault(frozenset(profile.layout.values()), []).append(profile)
    return [profile for group in groups.values() for profile in group]


def _wait_for_interrupt() -> None:
    while True:
        time.sleep(3600)


class Benchmark:
    def __init__(self, catalog: Catalog, root: Path, results: Path, *, profiles: list[Profile],
                 workloads: Workloads, gpu, log=print, environ=None, system_dir: Path | None = None,
                 listener=windows_listener, runner=subprocess.run, pause=time.sleep):
        self.catalog = catalog
        self.root = root
        self.results = results
        self.profiles = list(profiles)
        self.workloads = workloads
        self.gpu = gpu
        self.log = log
        self.environ = os.environ if environ is None else environ
        self.system_dir = system_directory() if system_dir is None else system_dir
        self.listener = listener
        self.runner = runner
        self.pause = pause
        self.store = ArtifactStore(root / 'store', progress=self._progress)
        self._last_progress = 0.0
        self.threads = physical_cores()
        self.engine_paths: dict[str, Path] = {}
        self.engine_versions: dict[str, str] = {}
        self.skipped: dict[str, str] = {}

    def _progress(self, digest: str, done: int, total: int) -> None:
        now = time.monotonic()
        if now - self._last_progress >= 10 or done == total:
            self._last_progress = now
            self.log(f'  {digest[:12]}: {done / 1e9:.1f} / {total / 1e9:.1f} GB')

    def _skip_engine(self, name: str, reason: str) -> None:
        for profile in self.profiles:
            if profile.engine == name:
                self.skipped[profile.id] = reason
        self.profiles = [profile for profile in self.profiles if profile.engine != name]
        self.log(f'Skipping {name}: {reason}')

    def selected_engines(self) -> list[Engine]:
        return [self.catalog.engines[name] for name in sorted({profile.engine for profile in self.profiles})]

    def preflight(self) -> dict:
        facts = {'os': platform.platform(), 'python': platform.python_version(), 'physical_cores': self.threads,
                 'ram_bytes': total_ram_bytes(), 'gpu': gpu_identity(self.gpu.executable), 'stopped': []}
        discovered = {}
        for engine in self.catalog.engines.values():
            stopped = stop_running_instance(engine, listener=self.listener, runner=self.runner, log=self.log,
                                            pause=self.pause)
            if stopped:
                facts['stopped'].append(stopped['stopped'])
                if stopped['executable']:
                    discovered[engine.name] = Path(stopped['executable'])
                self.pause(5)
        for engine in self.selected_engines():
            if engine.install.kind == 'external':
                try:
                    self.engine_paths[engine.name] = find_external(engine, self.environ)
                except NotInstalled as error:
                    if engine.name in discovered and discovered[engine.name].is_file():
                        self.engine_paths[engine.name] = discovered[engine.name]
                    else:
                        self._skip_engine(engine.name,
                                          f'{error}; the reference runs only where the owner installed it')
        reading = self.gpu.read()
        if reading is None:
            detail = getattr(self.gpu, 'last_error', None)
            raise BenchError('nvidia-smi did not report the GPU' + (f' ({detail})' if detail else '')
                             + '; check that nvidia-smi works in a terminal, otherwise repair the NVIDIA driver')
        facts['gpu_memory_used_mib'] = reading.memory_used_mib
        if None not in (reading.memory_total_mib, reading.memory_used_mib):
            free = reading.memory_total_mib - reading.memory_used_mib
            if free < MIN_FREE_VRAM_MIB:
                raise BenchError(f'only {free:.0f} MiB of GPU memory are free; close other model servers and games '
                                 'before the benchmark')
        for engine in self.selected_engines():
            missing = missing_libraries(engine, self.system_dir)
            if missing:
                self._skip_engine(engine.name, f'Windows lacks {", ".join(missing)}; install the Microsoft Visual C++ '
                                               'Redistributable (x64) once, which needs administrator rights')
        if not self.profiles:
            raise BenchError('no profile can run on this computer: ' + '; '.join(sorted(set(self.skipped.values()))))
        self.store.check_space(self.catalog.artifacts_for(self.profiles).values())
        return facts

    def download(self) -> None:
        artifacts = self.catalog.artifacts_for(self.profiles)
        distinct = {artifact.sha256: artifact for artifact in artifacts.values()}
        missing = self.store.missing_bytes(distinct.values())
        self.log(f'Downloading {missing / 1e9:.1f} GB ({len(distinct)} distinct pinned files, '
                 f'{sum(a.size for a in distinct.values()) / 1e9:.1f} GB in total)')
        self.store.fetch_all(distinct.values())

    def data_dir(self, engine: Engine) -> Path:
        return self.root / 'data' / engine.name

    def install(self) -> None:
        for engine in self.selected_engines():
            if engine.install.kind == 'archive':
                self.log(f'Installing {engine.name} {engine.version}')
                try:
                    self.engine_paths[engine.name] = install_archive(
                        engine, self.catalog, self.store, self.root / 'engines', data_dir=self.data_dir(engine),
                        runner=self.runner, log=self.log)
                    self.engine_versions[engine.name] = engine.version
                except InstallError as error:
                    self._skip_engine(engine.name, f'installation failed: {error}')
            else:
                self.engine_versions[engine.name] = self._external_version(self.engine_paths[engine.name])

    def _external_version(self, executable: Path) -> str:
        try:
            output = self.runner([str(executable), '--version'], stdin=subprocess.DEVNULL, capture_output=True,
                                 text=True, timeout=120, check=False).stdout
            return ' '.join((output or '').split())[:120] or 'unknown'
        except (OSError, subprocess.SubprocessError):
            return 'unknown'

    def model_dir(self, profile: Profile) -> Path:
        return self.store.materialize(self.root / 'models' / profile.id,
                                      {path: self.catalog.files[name] for path, name in profile.layout.items()})

    def server(self, profile: Profile, log_path: Path) -> tuple[EngineServer, list[str]]:
        """The profile's server with the benchmark's own engine install, data folder and model links."""
        engine = self.catalog.engines[profile.engine]
        model_dir = self.model_dir(profile)
        verify_remote_code(profile, model_dir)
        location = self.engine_paths[engine.name]
        external = engine.install.kind == 'external'
        values = {'port': str(profile.port), 'models': str(model_dir), 'threads': str(self.threads),
                  'engine': str(location.parent if external else location), 'data': str(self.data_dir(engine))}
        self.data_dir(engine).mkdir(parents=True, exist_ok=True)
        executable = str(location if external else location.joinpath(*PurePosixPath(engine.install.binary).parts))
        argv = [executable, *render(profile.args[1:], values)]
        stop = [executable, *render(profile.stop_args[1:], values)] if profile.stop_args else None
        return EngineServer(argv, port=profile.port, model=profile.served_model, stop_argv=stop,
                            api_key_pattern=profile.api_key_pattern, env=engine_environment(engine, values),
                            cwd=Path(values['engine']), log_path=log_path), argv

    def serve(self, profile: Profile, port: int, wait=None) -> int:
        """Start one profile on ``port`` for the DGM loop and keep it running until Ctrl+C."""
        self.profiles = [profile]
        self.results.mkdir(parents=True, exist_ok=True)
        self.preflight()
        self.download()
        self.install()
        if not self.profiles:
            raise BenchError(f'{profile.id} cannot run: ' + '; '.join(self.skipped.values()))
        served = replace(profile, port=port)
        server, _ = self.server(served, self.results / f'serve-{profile.id}.log')
        self.log(f'Starting {profile.id} on 127.0.0.1:{port}')
        server.start()
        try:
            seconds = server.wait_ready(profile.ready_timeout_s)
            self.log(f'Ready after {seconds:.0f} s: {server.url} serves {server.served_model}. '
                     'Leave this window open; Ctrl+C stops the server.')
            (wait or _wait_for_interrupt)()
        except KeyboardInterrupt:
            pass
        finally:
            self.log('Stopping the server')
            server.stop()
        return 0

    def run_profile(self, profile: Profile) -> dict:
        engine = self.catalog.engines[profile.engine]
        server, argv = self.server(profile, self.results / f'{profile.id}.log')
        baseline = self.gpu.read()
        baseline_mib = None if baseline is None else baseline.memory_used_mib
        report = {'profile': profile.id, 'engine': engine.name,
                  'engine_version': self.engine_versions.get(engine.name, engine.version),
                  'description': profile.description, 'argv': argv,
                  'files': {path: self.catalog.files[name].sha256 for path, name in profile.layout.items()}}
        self.log(f'Profile {profile.id}: loading {engine.name} {report["engine_version"]}')
        try:
            server.start()
            report['load_seconds'] = server.wait_ready(profile.ready_timeout_s)
            report['served_model'] = server.served_model
            self.log(f'  loaded in {report["load_seconds"]:.0f} s')
            report.update(run_workloads(server.url, server.served_model, self.workloads, gpu=self.gpu,
                                        api_key=server.api_key, log=self.log))
        except (ServerError, ValueError, OSError) as error:
            report['error'] = str(error)
            self.log(f'  failed: {error}')
        finally:
            try:
                server.stop()
            except ServerError as error:
                report['stop_error'] = str(error)
                probe.write_report(self.results / f'{profile.id}.json', report)
                raise BenchError(f'{profile.id}: {error}') from None
            report['gpu_memory_after_stop_mib'] = wait_for_vram(self.gpu, baseline_mib)
        return report

    def run(self) -> list[dict]:
        self.results.mkdir(parents=True, exist_ok=False)
        environment = self.preflight()
        self.download()
        self.install()
        environment.update(engines=self.engine_versions, skipped=self.skipped)
        (self.results / 'environment.json').write_text(json.dumps(environment, indent=2), encoding='utf-8')
        reports = []
        for profile in order_profiles(self.profiles):
            report = self.run_profile(profile)
            probe.write_report(self.results / f'{profile.id}.json', report)
            reports.append(report)
        (self.results / 'summary.md').write_text(summary_markdown(reports, environment, self.skipped),
                                                 encoding='utf-8')
        return reports


def _cell(value, digits=1) -> str:
    return '–' if value is None else f'{value:.{digits}f}'


def summary_markdown(reports: list[dict], environment: dict, skipped: dict[str, str]) -> str:
    gpu = environment.get('gpu') or {}
    lines = ['# Engine benchmark summary', '',
             f'{gpu.get("name", "GPU unknown")}, driver {gpu.get("driver", "unknown")}, '
             f'{environment.get("physical_cores")} physical cores, '
             f'RAM {(environment.get("ram_bytes") or 0) / 1024**3:.0f} GiB.', '',
             '| Profile | Engine | Load s | Valid | Decode tok/s (1 stream) | Aggregate tok/s c=1 / c=8 | '
             'p95 s c=8 | Long prompt first output s | VRAM max MiB | Status |',
             '|---|---|---|---|---|---|---|---|---|---|']
    for report in reports:
        summary = report.get('summary', {})
        aggregate = summary.get('aggregate_tps_by_concurrency', {})
        status = report.get('error') or summary.get('blocked') or 'ok'
        lines.append(f'| {report["profile"]} | {report["engine"]} {report.get("engine_version", "")} | '
                     f'{_cell(report.get("load_seconds"), 0)} | '
                     f'{summary.get("valid", 0)}/{summary.get("requests", 0)} | '
                     f'{_cell(summary.get("single_stream_decode_tps"))} | '
                     f'{_cell(aggregate.get("1"))} / {_cell(aggregate.get("8"))} | '
                     f'{_cell(summary.get("p95_request_s_by_concurrency", {}).get("8"), 2)} | '
                     f'{_cell(summary.get("long_prompt_first_output_s"), 2)} | '
                     f'{_cell(summary.get("gpu_memory_max_mib"), 0)} | {status} |')
    if skipped:
        lines += ['', '## Skipped', ''] + [f'- `{profile}`: {reason}' for profile, reason in sorted(skipped.items())]
    if environment.get('stopped'):
        lines += ['', 'Stopped before the run: ' + '; '.join(environment['stopped']) + '.']
    lines += ['', 'Decode rate: server-reported output tokens over the streamed output window, median of two '
              'long structured outputs. Aggregate: server-reported output tokens per wall second. Valid: exact-match '
              'synthetic checks. VRAM: nvidia-smi point samples, once per second.', '']
    return '\n'.join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog='python -m evolution_lab.engine_bench', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=['plan', 'download', 'run', 'serve'])
    parser.add_argument('--catalog', type=Path, default=DEFAULT_CATALOG)
    parser.add_argument('--root', type=Path, default=default_root())
    parser.add_argument('--results', type=Path, default=Path('results') / 'engine-bench')
    parser.add_argument('--profile', action='append', help='run only these profile IDs (repeatable)')
    parser.add_argument('--nvidia-smi', default='nvidia-smi')
    parser.add_argument('--repeats', type=int, default=3,
                        help='sweep repeats, 1–3 (default 3, as the target acceptance requires)')
    parser.add_argument('--port', type=int, default=8080, help='serve: local port (default 8080, as the DGM loop expects)')
    parser.add_argument('--confirm-bakeoff', action='store_true', help='required for run: starts engines and sends '
                        'model requests')
    args = parser.parse_args(argv)
    try:
        catalog = load_catalog(args.catalog)
        profiles = [catalog.profile(name) for name in args.profile] if args.profile else list(catalog.profiles)
        bench = Benchmark(catalog, args.root, args.results / time.strftime('%Y%m%d-%H%M%S'), profiles=profiles,
                          workloads=Workloads(repeats=args.repeats),
                          gpu=NvidiaSmi(args.nvidia_smi, timeout_seconds=20))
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
        if args.command == 'serve':
            if len(profiles) != 1 or not args.profile:
                parser.error('serve takes exactly one --profile, e.g. --profile strata-q4xl')
            return bench.serve(profiles[0], args.port)
        if not args.confirm_bakeoff:
            parser.error('run starts engines and sends model requests; pass --confirm-bakeoff')
        reports = bench.run()
        print((bench.results / 'summary.md').read_text(encoding='utf-8'))
        print(f'Reports: {bench.results.resolve()}')
        return 0 if all('error' not in report for report in reports) and not bench.skipped else 3
    except (BenchError, CatalogError, StoreError, InstallError, ServerError) as error:
        print(f'engine benchmark stopped: {error}', file=sys.stderr)
        return 2
