# Trusted local inference transport

`execute_agent_fixture_job()` admits one model-driven training fixture against the matching manifest and a trusted preflight receipt. It reserves the full declared token and step budget, uses only the synthetic fixture tool broker, and scores the resulting state independently. The operator's approval must bind the supplied provider and confirm the serving profile's terminal-frame semantics. A disconnect or ambiguous response after an attempt retains the reservation pending reconciliation. The activity archive receives only terminal outcome metadata. There is no model-driven startup in the default service.

`LocalProvider.complete` accepts a typed `ChatRequest` and returns an `InferenceResult`. The caller configures a numeric HTTP loopback endpoint with an explicit port and `/v1` path. The provider sends only `/v1/chat/completions` requests to that endpoint. It uses no proxy, hostname resolution, redirects or external fallback. The local authorization token, if configured, travels only in the request header.

A single monotonic deadline covers the request and all attempts. The caller can tighten it and supply a cancellation event. The transport checks both around nonblocking socket operations, including while response headers or body bytes arrive slowly. It closes the client connection on interruption. Server-side termination and token accounting after a disconnected request require independent verification on the chosen engine.

The provider bounds request and SSE sizes and includes the requested completion token limit. A completed response preserves the engine's finish reason, including length and content filtering. Usage may be absent. Reported token overruns produce a distinct status and retain the reported counts for the trusted ledger. A failed, cancelled or expired request exposes no partial chat response. Retries are bounded and apply to connection establishment failures and explicit HTTP 429 responses. An ambiguous post-send failure or invalid stream ends the request.

Tool declarations and calls are data. The provider rejects returned calls outside the declared function set. The caller still owns schema validation, authorization, resource reservation and any separately approved tool execution. Reasoning effort is sent only with an explicitly selected wire format for the serving profile.

Run the deterministic transport tests with `python -m unittest discover -s tests_evolution_lab -p test_local_provider.py -v`. They use a synthetic loopback HTTP server. Actual engine compatibility, server-side cancellation and hardware measurements remain separate target-host checks.

## Synthetic closed-loop integration

`evaluate_fixture()` connects a caller-supplied trusted provider to one fresh synthetic case and its independent verifier. The model receives only the public task and the names and scalar input types of the case's allowed tools. Each turn may invoke one fixture action. Model prose never enters the verifier.

The supplied budget bounds the number of turns, tool calls, output tokens per request and wall time. Reported token totals include prompt and output. Missing usage or a reported overrun ends the task without releasing a result. The estimate of remaining total tokens is based on reported usage, so the target must establish its actual server-side prompt and compute ceilings separately.

The loopback integration test uses a mock SSE server. It submits a fixture action, receives the structured acknowledgement and scores the resulting state in the trusted process. Real inference and the operator-approved worker lifecycle remain part of target preparation.
