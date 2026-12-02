# AI-assisted engineering

This pilot was built with Claude Code working from photos of the RFP. The same workflow is
proposed for the engagement, with humans accountable for every merge.

## How it was built

1. **Requirements to scope.** The RFP pages and Appendix A were read and the A.2 flow was chosen
   as the pilot's spine because it touches the three highest-weighted criteria (75% of the score).
2. **Design before code.** Data model with `recipient_id` as the unit of authorization, isolation,
   retrieval and deletion. One policy decision point. Adapters for each AWS service.
3. **Tests and evals as the contract.** Authorization matrix, isolation, revocation, deletion
   cascade, grounding and safety were encoded as tests and eval gates. Two real defects were caught
   this way during the build: a validator that kept long uncited bullets, and sentence splitting
   that truncated "Dr." names in answers. Both were fixed and are now covered.
   Pilot review then found a third: "What medications is she taking?" returned general medication
   articles instead of saying that none of Rose's medications were confirmed yet. Record questions
   now answer from confirmed structured facts, and two new eval gates (record completeness and
   pending-fact exposure) keep it fixed.
4. **Automated gates in CI.** ruff, bandit (SAST), pip-audit (dependencies), pytest, and AI eval
   gates on SQLite and on Postgres + pgvector.

## Guardrails for AI-assisted delivery on CareStar

- AI agents work on branches and open pull requests. They do not merge, deploy, or touch
  production data.
- Synthetic data only in development and test. No production records in prompts to coding tools.
- Every pull request passes lint, SAST, dependency audit, tests and eval gates, and gets a named
  human reviewer. Security-sensitive paths (`app/security`, `app/services/vectors.py`,
  `app/services/deletion.py`, IaC) need a second reviewer.
- Generated code is held to the same standard as human code: tests first for authorization and
  data-handling changes.
- Repository, CI and cloud accounts are CareStar-owned from day one, which simplifies IP handover.

See [CLAUDE.md](../CLAUDE.md) for the rules coding agents follow in this repository.
