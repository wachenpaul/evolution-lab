# Inference engine benchmark

The engine benchmark compares local inference engines for Qwen4-35B-A3B on the Windows RTX 5090 target. It runs without administrator rights and needs no installed Python. It downloads, installs and measures everything automatically:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\benchmark-engines.ps1
```

The script downloads a pinned uv release and checks its SHA-256. uv provides a private Python 3.12, which then runs `python -m evolution_lab.engine_bench run --confirm-bakeoff`. Everything else goes below `%LOCALAPPDATA%\EvolutionLab\engine-bench`: the file store, linked model folders, engines and engine state. Reports go to `results\engine-bench\<timestamp>\` in the repository, which Git ignores. Run `-Command plan` to see the profiles and download size, or `-Command download` to fetch all files without measuring. Use `-Profiles ID` (repeatable) to measure only some profiles.

## Engines and profiles

The pinned catalog is `evolution_lab/engine_bench/catalog.json`. The owner chose Windows-native engines for the first run (see [decisions](DECISIONS.md)).

| Profile | Engine | What it measures |
|---|---|---|
| `llamacpp-iq2m-unsloth` | llama.cpp b12977, CUDA 13.5 | Unsloth's recommended placement: weights in VRAM, the n-gram table read on demand from the mapped file. |
| `llamacpp-iq2m-unsloth-mtp2` | llama.cpp | The same with MTP speculative decoding at depth 2. |
| `llamacpp-iq2m-all-vram-mtp2` | llama.cpp | Everything in VRAM, including the 11.5 GB n-gram table. |
| `unsloth-iq2m` | installed Unsloth Studio | The reference with its automatic settings. |
| `llamacpp-q4xl-unsloth` | llama.cpp | Q4 quality reference, Unsloth's published RTX 5090 setup. |
| `llamacpp-q4xl-unsloth-mtp2` | llama.cpp | The same with MTP at depth 2. |
| `llamacpp-q4xl-ncpumoe16-mtp2` | llama.cpp | N-gram table in VRAM, experts of the first 16 layers in system RAM. |
| `llamacpp-q4xl-moecache-mtp2` | llama.cpp | N-gram table in VRAM, all experts in system RAM with a 14 GB GPU expert cache. |
| `strata-q4xl` | Strata control 0.1.75.0, engine 0.1.74 | Strata's own tuning: hot experts in VRAM, cold experts and the n-gram table in system RAM. |
| `unsloth-q4xl` | installed Unsloth Studio | The reference on the Q4 quantization. |

The Q4 profiles cannot hold both all experts and the n-gram table in 32 GB of VRAM. They therefore test which of the two should stay in VRAM.

## Downloads and loads

- Every file is pinned by URL or Hugging Face commit, size and SHA-256. It is downloaded once into a content-addressed store with eight parallel, resumable ranged requests and verified before use. Profiles link the stored files instead of copying them.
- The second shard of each Unsloth quantization holds only the n-gram table and is byte-identical for every quantization from UD-IQ1_S to UD-Q4_K_XL. It is stored once. IQ2_M and Q4_K_XL together need 51.3 GB instead of 62.9 GB. With both engines, the total is 52.6 GB.
- All downloads finish before the first measurement. Each profile starts its server once and runs every workload against that one load. Profiles that serve the same files run back to back, so later loads read from the file cache. Each report records its own load time.

## Workloads and report

The runner reuses the bounded synthetic fixtures and exact checks of `inference_probe`. Each profile gets one cold request and three warm-ups (any failure blocks the profile). It then runs a rotated sweep at 1, 2, 4 and 8 simultaneous requests with three repeats, two long structured outputs for the single-stream decode rate and two long prompts for prompt processing. `nvidia-smi` is sampled once per second. Each profile gets a JSON report and a server log. `summary.md` lists load time, valid answers, decode rate, aggregate throughput, p95 latency, first output after a long prompt, peak VRAM and the reason for any skipped profile. Prompts and model output are not stored.

## Safety and isolation

- Engines install only into the benchmark folder. Release archives are extracted with path, link and device checks.
- Strata's signed engine package is installed through Strata's own offline installer (`components install-file`), which checks its signature. Strata's state directories are redirected to the benchmark folder, so an existing Strata installation is left untouched.
- The Unsloth reference is not installed or updated. If Unsloth Studio is running, the benchmark stops it, because it holds the GPU. It stops a process listening on port 8888 only when that process or one of its two nearest parents names `unsloth` in its executable path or command line. A venv launcher such as `Scripts\unsloth.exe` starts the base Python interpreter, and that interpreter is the process that listens. The topmost matching process is stopped with its children, and the benchmark waits until the port is free. Anything else on that port stops the benchmark with a message. If Unsloth is not found in its usual places or on `PATH`, the launcher path of the stopped instance is used for the reference profiles. The reference runs with `--disable-tools`, so web search, Python and shell tools stay off. Its API key is read from the log, kept in memory and replaced by `[redacted]` in the saved log.
- Servers listen on 127.0.0.1 only. Each server's process tree is stopped after its profile, and the next profile starts only after the port is free and GPU memory has dropped.
- The benchmark checks for the Visual C++ runtime that llama.cpp needs. If it is missing, the llama.cpp profiles are skipped and the summary says that installing the redistributable needs administrator rights once.
- The catalog supports reviewed SHA-256 pins for remote model code. A profile does not start when a pinned file differs. None of the selected engines executes model-repository code.

## Verification status

The software tests use a fake OpenAI-compatible engine for the full path. That covers download, verification, linking, archive installation with a setup step, readiness, API-key handling, launcher-and-stop engines, skipped profiles, stopping a running reference and report writing. The real llama.cpp and Strata archives were checked against their pins and installed in a Linux container with a simulated setup step. The Windows executables, the PowerShell entry point, the launch flags and all performance values still need the first run on the target PC.
