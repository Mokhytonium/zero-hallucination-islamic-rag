## Summary

Describe **what** problem this PR solves and **why** this approach was chosen.

## Type of Change

- [ ] Bug fix (`fix:`)
- [ ] New feature (`feat:`)
- [ ] Documentation (`docs:`)
- [ ] Evaluation / benchmark (`eval:`)
- [ ] Refactor / cleanup (`refactor:`)

## Checklist

- [ ] Offline backend tests pass: `uv run pytest -q`
- [ ] Linter passes: `uv run ruff check src/ tests/ web/ eval/`
- [ ] Frontend tests & build pass (if `web/frontend/` changed): `cd web/frontend && npm test && npm run build`
- [ ] Prompt or retrieval changes are evaluated with `eval/` (and cache signature/version updated if needed)
- [ ] Preserves structural **0% scripture hallucination** (no LLM-generated scripture text)
- [ ] No secrets (`.env`, API keys) or ignored local artifacts (`data/`, `*.db`) committed
- [ ] Documentation updated (`README.md`, `docs/`, or `ARCHITECTURE_EN.md`) where relevant

## Related Issues

Closes #
