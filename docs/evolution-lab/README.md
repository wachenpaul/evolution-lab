# Evolution Lab — P0 endpoint screening

See the [local operator workflow](OPERATOR.md) for the management application, synthetic software checks and ledger recovery. The target inference probe is described below. To compare inference engines automatically, including downloads and installation, use the [engine benchmark](ENGINE-BENCHMARK.md).

This is the initial implementation increment, not a complete DGM or an approved runtime for generated code. It preserves the upstream project and only adds namespaced files. Upstream base: `jennyzzt/dgm` commit `a565fd2d1dca504ef5104a7cc0f3bdc4ab9b4fd2`, Apache-2.0. Use Python 3.10+; the P0 probe has no third-party dependencies. Do not execute the upstream evolution loop until P1 isolation tests and manual approval are complete.

## Run on the Windows inference host

Keep the existing Qwen4 model running in Unsloth and start a PowerShell in the directory containing `evolution_lab/`. No administrative privileges are necessary. The default endpoint and model are the existing configuration. If needed, specify the exact served model ID using `--model` and a numeric loopback URL using `--url`. The model ID is checked, but does not prove checkpoint identity. For a server requiring authentication, set `EVOLUTION_LAB_LOCAL_API_KEY` locally; never commit it. The CLI disables proxies and HTTP redirects. It cannot reach a LAN-hosted endpoint; execute on the host itself.

```powershell
python -m unittest discover -s tests_evolution_lab -v
python -m evolution_lab.inference_probe preflight --output results/preflight.json
python -m evolution_lab.inference_probe bakeoff --confirm-bakeoff --concurrency 1 2 --repeats 1 --max-tokens 512 --output results/protocol-screen.json
```

Preflight makes only a model-list GET request and read-only local diagnostics. The second command that generates text is the explicitly confirmed bake-off. It uses 24 cases per trial, three separate warm-up calls and no executable model outputs. The small pilot has at most 51 requests and 26,112 requested completion tokens. Exit code 2: invalid arguments or missing endpoint/model. Exit code 3: protocol, quality or usage failure. Reports are written exclusively (choose a new filename each run). An existing report is never overwritten. Check the reports even on a nonzero exit code.

If the pilot works, test 1,2,4,8 with 3 repeats and a unique report path. For a longer structured output test, run separately:

```powershell
python -m evolution_lab.inference_probe bakeoff --confirm-bakeoff --concurrency 1 2 4 --repeats 1 --max-tokens 2048 --sustained-rows 80 --context-blocks 100 --output results/sustained-screen.json
```

The full loop and benchmark tasks are not run. Fixtures are synthetic arithmetic/coding, browser-state selection (not actual browser use), and fragmented native tool-call JSON. Sustained CSV output is a separate synthetic test. Actual prompt/completion tokens are taken from server usage; missing counts remain null. Time to first SSE output event is an approximation, not exact TTFT. Aggregate throughput divides the sum of server-reported completion tokens by a common trial wall clock, including overhead, never by summed request durations. Client output overlap alone does not establish GPU-side batching. GPU readings are point samples, not peaks or GPU-time measurements. Model quality screening is strict exact-match, not a comprehensive coding quality evaluation. HTTP socket inactivity timeout is 30 s at most, with an additional wall deadline checked between stream reads; this is not yet a guaranteed hard cancellation limit. No retries on protocol errors. The test runner doesn't archive raw model replies, prompts, keys or server error bodies. Do not publish local hardware reports without reviewing them.

## Record the declared profile identity

Pass `--profile-metadata results/profile.json` to attach the configuration checked by the operator. Save a UTF-8 JSON file using this schema and replace the example values with the target profile's values.

```json
{
  "schema_version": 1,
  "model_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "template_sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "engine": "llama.cpp",
  "engine_build": "b1234",
  "quantization": "UD-Q4_K_XL",
  "kv_cache": "f16",
  "mtp_depth": 0,
  "initial_cache_state": "cold"
}
```

Use the checkpoint SHA-256, or hash a reproducible manifest of checkpoint shards, and record the served chat template's SHA-256. Both digests use lowercase hexadecimal. The accepted engine names are `unsloth`, `llama.cpp`, `vllm`, and `sglang`. Use a release version, build number such as `b1234`, or Git commit ID for `engine_build`. Use ASCII format identifiers for quantization and KV cache, such as `NVFP4` and `fp8_e4m3`. The probe accepts an integer MTP depth from 0 to 3.

For `bakeoff`, a supplied profile must declare `initial_cache_state` as `cold` or `warm`. Preflight can omit this field. The declaration describes the cache at probe entry. Timed trials follow the three existing warm-up calls. The report labels the values `operator_declared`. Verify the served checkpoint, template and settings separately on the target host.

Only the shown fields are accepted. Keep credentials, paths and other host details out of the profile file. Invalid metadata stops the probe before it contacts the endpoint. Omitting the option keeps the existing report format. Keep each profile with its corresponding local report to reproduce the comparison.

## Comparison protocol

1. Test the Unsloth reference with the current GGUF. Record profile identity with `--profile-metadata`. Record CUDA/driver, sampling settings and model loading details separately.
2. Test llama.cpp CUDA with the same model/quantization before changing quantization. Compare a fitting higher-precision GGUF as a separate experiment.
3. Evaluate vLLM/NVFP4 and SGLang only with independently verified checkpoint/engine/driver compatibility. Do not deploy unreviewed remote code or privileged containers.
4. Keep input fixtures and limits identical for each profile. The CLI rotates concurrency order across repeats; caching and thermals may still confound results. Use cold/warm runs separately and record their configuration. Compare medians, tails, correctness, and errors. Missing usage is a blocked throughput comparison, not zero.
5. P0 is not complete until real RTX 5090 runs, exact model/template validation, engine-native telemetry and a small closed-loop, independently evaluated workload are available. The latter requires the P1 isolation and evaluation infrastructure first. Select a profile by correct tasks per GPU-hour rather than peak decode speed alone.

## Safety

Do not start an autonomous evolution campaign from this increment. Later P1 must enforce nonprivileged sandboxing, no network/host mounts/credentials, independent protected verifiers, human approval of candidate promotion, bounded budgets and external stop controls. Do not weaken these constraints to get a benchmark running.
