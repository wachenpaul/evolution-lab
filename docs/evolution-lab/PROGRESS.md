# Progress — initial P0 increment

- [x] Verified fork and upstream match at `a565fd2d1dca504ef5104a7cc0f3bdc4ab9b4fd2` through GitHub metadata/commit reads.
- [x] Inspected upstream README, DGM_outer.py, self_improve_step.py, llm.py, coding_agent.py and utils/docker_utils.py.
- [x] Reviewed existing local configuration and full private Masterplan v2.0.
- [x] Added standalone read-only preflight and bounded synthetic endpoint bake-off; no agent execution.
- [x] 20 tests passed on Python 3.13.5, including actual HTTP/SSE mock-server requests and four simultaneous client requests.
- [x] Fork is now listed among selected installation repositories.
- [ ] BLOCKED: both branch creation and file creation continue to return HTTP 403 (integration resource inaccessible). No commits/branches created remotely. The owner can apply the reviewed P0 patch manually.
- [ ] BLOCKED: no access to target Qwen server, RTX 5090 or Docker in development container. Hardware preflight returned code 2; no hardware throughput measurements.
- [ ] P0 remaining: exact model/engine revisions, real hardware matrix and profile selection; full-loop pilot depends on P1 and P2.
- [ ] P1–P9 not implemented by this increment. No claim of production safety or completed release.

## Upstream review findings to address at P1

1. `DGM_outer.py` argparse choices concatenate `score_child_prop` and `best` (missing comma). The `best` selection branch sorts in ascending order and takes the first candidates. Add focused regression tests; preserve an explicitly documented upstream comparison mode.
2. `DGM_outer.py` compares `unresolved_ids == 0` although the variable is a list. A fully solved candidate can reach random choice of an empty list. Test empty population, fully solved candidates and valid parents; distinguish no candidate from infrastructure failure.
3. `llm.py` has no Qwen4 adapter; `self_improve_step.py` uses a fixed o1 diagnosis model and `coding_agent.py` uses Claude. A local provider needs separate integration and verified chat/tool contracts; do not silently fall back to paid cloud inference.
4. `utils/docker_utils.py` calls `client.containers.run(image=..., name=..., detach=True)` without explicit network isolation, read-only filesystem, unprivileged user or resource controls in that call. Docker's defaults alone do not satisfy the trusted-boundary acceptance criteria. Review all container build/run paths before enabling model-generated code; no use of upstream runner as a production sandbox by default.
5. Preserve old population separately and do not import historical CAD sessions. Original v3 demo includes historical data; retain it privately and rebuild production UI with synthetic placeholders and then actual authorized API data.
