# Working in this repository

CareStar pilot: caregiving platform handling sensitive consumer health data. Synthetic data only.

## Commands
- `make lint` (ruff + bandit), `make test` (pytest), `make eval` (AI eval gates). All must pass before a PR.
- `python -m app.seed` resets the local database with synthetic data.

## Non-negotiable rules
- Every endpoint that touches recipient data calls `authorize(db, principal, recipient_id, permission)`
  from `app/security/authz.py` before reading anything. Add a test proving a non-member gets 404.
- Every table with recipient data has a `recipient_id` column and is covered by
  `app/services/deletion.py`. Add it to the deletion verification and a test.
- Retrieval must keep the recipient filter inside the query in `app/services/vectors.py`.
- Only `confirmed` facts may be indexed for AI. Never index raw document text.
- Never log document text, questions, answers or facts. Audit events carry ids only.
- Prompt changes create a new versioned file in `app/prompts/` and must pass `make eval`.
- No real personal or health data in code, tests, fixtures, prompts or commits.
