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
| `llamacpp-iq2m-unsloth` | llama.cpp b12977, CUDA 13.5 | Unsloth's documented low-memory placement: weights in VRAM, the n-gram table read on demand from the mapped file. |
| `llamacpp-iq2m-unsloth-mtp2` | llama.cpp | The same with MTP speculative decoding at depth 2. |
| `unsloth-iq2m` | installed Unsloth Studio | The reference with its automatic settings. |
| `llamacpp-q4xl-unsloth` | llama.cpp | The same placement on the Q4 quantization. |
| `llamacpp-q4xl-unsloth-mtp2` | llama.cpp | The same with MTP at depth 2. |
| `llamacpp-q4xl-studio-flags` | llama.cpp | The `llama-server` flags Unsloth Studio chose itself: one slot, 2 threads, flash attention, the whole model loaded instead of mapped, no prompt cache in RAM, MTP at depth 2. |
| `llamacpp-q4xl-studio-flags-np4` | llama.cpp | The same with 4 slots and 131,072 tokens of context. |
| `llamacpp-q4xl-unsloth-mtp2-t2` | llama.cpp | `llamacpp-q4xl-unsloth-mtp2` with 2 CPU threads instead of one per core. |
| `strata-q4xl` | Strata control 0.1.75.0, engine 0.1.74 | Strata's own Qwen4 path on the same files: hot experts in VRAM, the rest and the n-gram table in system RAM, MTP on. |
| `unsloth-q4xl` | installed Unsloth Studio | The reference on the Q4 quantization. |

llama.cpp keeps the n-gram table in system RAM in every profile. It is an input embedding, and llama.cpp places input embeddings in host memory.

## Downloads and loads

- Every file is pinned by URL or Hugging Face commit, size and SHA-256. It is downloaded once into a content-addressed store with eight parallel, resumable ranged requests and verified before use. Profiles link the stored files instead of copying them.
- The second shard of each Unsloth quantization holds only the n-gram table and is byte-identical for every quantization from UD-IQ1_S to UD-Q4_K_XL. It is stored once. IQ2_M and Q4_K_XL together need 51.3 GB instead of 62.9 GB. With both engines, the total is 52.6 GB.
- Strata recognizes Qwen4 files only through its family path (`--family qwen4-35b-a3b --model UD-Q4_K_XL` with `--model-path`). Its first start uses the linked files where they are, writes about 27 GB of prepared files into the benchmark folder and builds the MTP draft layer from about 1 GB of tensors that Strata's pinned tools fetch from the official `Qwen/Qwen4-35B-A3B` repository. With its own files, Strata leaves MTP out unless `--mtp on` is given. Strata checks the free space for the prepared files itself and stops when the drive of the benchmark folder has less than about 30 GB free.
- All downloads finish before the first measurement. Each profile starts its server once and runs every workload against that one load. Profiles that serve the same files run back to back, so later loads read from the file cache. Each report records its own load time.

## Workloads and report

The runner reuses the bounded synthetic fixtures and exact checks of `inference_probe`. Each profile gets one cold request and three warm-ups (any failure blocks the profile). It then runs a rotated sweep at 1, 2, 4 and 8 simultaneous requests with three repeats, two long structured outputs (120 CSV rows, up to 8,192 tokens) for the single-stream decode rate and two long prompts for prompt processing. Thinking stays at each engine's default, which is on for Qwen4; each result records the length of the reasoning text, not the text. `nvidia-smi` is sampled once per second. Each profile gets a JSON report and a server log. `summary.md` lists load time, valid answers, decode rate, aggregate throughput, p95 latency, first output after a long prompt, peak VRAM and the reason for any skipped profile. Prompts and model output are not stored.

## Safety and isolation

- Engines install only into the benchmark folder. Release archives are extracted with path, link and device checks.
- Strata's signed engine package is installed through Strata's own offline installer (`components install-file`), which checks its signature. Strata's state directories are redirected to the benchmark folder, so an existing Strata installation is left untouched.
- The Unsloth reference is not installed or updated. If Unsloth Studio is running, the benchmark stops it, because it holds the GPU. It stops a process listening on port 8888 only when that process or one of its two nearest parents names `unsloth` in its executable path or command line. A venv launcher such as `Scripts\unsloth.exe` starts the base Python interpreter, and that interpreter is the process that listens. The topmost matching process is stopped with its children, and the benchmark waits until the port is free. Anything else on that port stops the benchmark with a message. If Unsloth is not found in its usual places or on `PATH`, the launcher path of the stopped instance is used for the reference profiles. The reference runs with `--disable-tools`, so web search, Python and shell tools stay off. Its API key is read from the log, kept in memory and replaced by `[redacted]` in the saved log.
- Servers listen on 127.0.0.1 only. Each server's process tree is stopped after its profile, and the next profile starts only after the port is free and GPU memory has dropped.
- The benchmark checks for the Visual C++ runtime that llama.cpp needs. If it is missing, the llama.cpp profiles are skipped and the summary says that installing the redistributable needs administrator rights once.
- The catalog supports reviewed SHA-256 pins for remote model code. A profile does not start when a pinned file differs. None of the selected engines executes model-repository code.

## Verification status

The software tests use a fake OpenAI-compatible engine for the full path. That covers download, verification, linking, archive installation with a setup step, readiness, API-key handling, launcher-and-stop engines, skipped profiles, stopping a running reference and report writing. The real llama.cpp and Strata archives were checked against their pins and installed in a Linux container with a simulated setup step. The Windows executables, the PowerShell entry point, the launch flags and all performance values still need the first run on the target PC.

## First run on the target (2026-12-05)

RTX 5090 (driver 610.88), 16 physical cores, 190 GiB RAM, Windows 11. Decode limit 3,072 tokens; see the findings below.

| Profile | Decode tok/s, 1 stream | Aggregate tok/s, c=1 / c=8 | VRAM max MiB |
|---|---|---|---|
| `unsloth-q4xl` | 295.6 | 218 / 235 | 31,329 |
| `unsloth-iq2m` | 276.8 | 191 / 205 | 31,096 |
| `llamacpp-iq2m-all-vram-mtp2` (removed) | 271.8 | 179 / 222 | 23,547 |
| `llamacpp-iq2m-unsloth-mtp2` | 271.5 | 177 / 230 | 23,547 |
| `llamacpp-q4xl-unsloth-mtp2` | 244.9 | 184 / 267 | 31,496 |
| `llamacpp-iq2m-unsloth` | 198.4 | 148 / 248 | 22,142 |
| `llamacpp-q4xl-unsloth` | 197.4 | 162 / 223 | 30,954 |
| `llamacpp-q4xl-moecache-mtp2` (removed) | 170.3 | 121 / 179 | 25,357 |
| `llamacpp-q4xl-ncpumoe16-mtp2` (removed) | 103.8 | 87 / 132 | 24,785 |
| `strata-q4xl` | not started: Strata did not recognize the files through `--model-path` alone | | |

Findings:

- Unsloth Studio started its own `llama-server` with `--parallel 1 --flash-attn on --threads 2 --load-mode none --lazy-mode off --cache-ram 0 --ctx-checkpoints 0` and MTP at depth 2, and kept the n-gram table in RAM. The `studio-flags` profiles measure these flags on the pinned llama.cpp build.
- With 2 to 4 simultaneous requests, llama.cpp with 8 slots decoded each stream at 25 to 40 tokens per second, against about 200 for a single stream. Each decode step took 30 to 40 ms whatever the batch size, and the server log shows no graph reuse during those steps. Eight parallel requests therefore reached only 220 to 270 tokens per second in total. The cause is not confirmed; the `np4` and `t2` profiles narrow it down.
- The profiles that were meant to hold the n-gram table in VRAM measured nothing different: llama.cpp left the table in host memory, so `all-vram` used exactly as much VRAM as the mapped placement. With all experts in VRAM, the table does not fit into 32 GB. The owner replaced these profiles with the diagnostic ones.
- Every profile failed the same two checks: both long structured outputs stopped at the 3,072-token limit, most likely because the model thinks first. The limit is now 8,192 tokens.

## Strata on the target (2026-12-05)

The Strata profile ran on its own after the catalog change, with the 8,192-token decode limit. The first start checked the linked files, prepared the model once and loaded it in 175 s in total; the load itself took about 15 s.

| Profile | Valid | Decode tok/s, 1 stream | Aggregate tok/s, c=1 / c=2 / c=4 / c=8 | p95 s, c=8 | Long prompt first output s | VRAM max MiB |
|---|---|---|---|---|---|---|
| `strata-q4xl` | 292/292 | 492.9 | 257 / 180 / 242 / 246 | 3.89 | 1.57 | 30,220 |

- Both long structured outputs finished correctly: about 3,300 tokens each, including about 1,200 characters of reasoning, in 6.8 s of client wall time. Qwen4 writes each digit as its own token, so 120 CSV rows take about 2,300 tokens of output.
- The CSV rows are very predictable, which favors speculative decoding. The rotated sweep of short mixed answers shows a smaller lead: 257 tokens per second at one request, against 218 for Unsloth Studio and 184 for llama.cpp with MTP on the same quantization in the first run.
- Like Unsloth Studio, Strata did not gain from parallel requests: the total stayed near 250 tokens per second up to eight requests, with a dip at two.
- The llama.cpp and Unsloth numbers above come from the first run with the 3,072-token limit, so their validity counts are not directly comparable.

