# Evolution Lab development

Work on the development branch in small, tested commits. Preserve the upstream DGM reference and Apache-2.0 license. Check `docs/evolution-lab/PROGRESS.md` and `docs/evolution-lab/DECISIONS.md` before extending a phase.

- Install `requirements_evolution_lab_dev.txt` in a development environment. Run `python -m unittest discover -s tests_evolution_lab -v` for Evolution Lab and `python -m pytest -q tests` for upstream unit tests. Run `npm ci` and `npm run build` from `web/` for the management frontend. Use deterministic synthetic inputs for software tests and record hardware-dependent checks separately.
- Keep the kernel, budgets, credentials, protected evaluation, archive and experiment controls outside mutable candidate workspaces. Keep holdout results outside learning and any selection that feeds learning. Candidate promotion requires human review.
- Keep local model calls on the trusted side. Model-generated code requires verified isolation and explicit experiment approval. The legacy upstream runner is a comparison reference and has no approval as a sandbox.
- Keep private plans, historical traces, prototypes, credentials and raw machine reports out of Git. Store reproducible, public-safe test evidence in `docs/evolution-lab/`.
- Ask the repository owner before deciding open architectural questions or working around existing code, for example rebuilding upstream functionality instead of fixing the fork. Record the answer in `docs/evolution-lab/DECISIONS.md`; do not guess.
