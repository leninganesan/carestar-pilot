# CareStar Pilot

A working pilot for the CareStar platform RFP (EI Innovations). It demonstrates the RFP's
Appendix A.2 flow end to end, on synthetic data:

> A caregiver uploads a visit summary. The application verifies permissions, checks and privately
> stores the original, queues processing, then presents source-linked extracted facts for
> confirmation. Only an explicitly authorized Human Care Guide can view the document or approved
> facts. AI guidance uses approved knowledge and only the selected care recipient's authorized
> records, with source references and clear uncertainty and failure states.

It runs on a laptop with no AWS account, and every external dependency sits behind an adapter
that switches to the Appendix A service (Cognito, S3 + KMS, SQS, Textract, Bedrock, Aurora
PostgreSQL + pgvector) by environment variable.

## Quick start

```bash
pip install -r requirements-dev.txt
python -m app.seed                 # synthetic personas, recipients, documents, approved knowledge
uvicorn app.main:app --port 8000   # open http://localhost:8000
```

Or with Postgres + pgvector: `docker compose up --build`.

Quality gates (the same ones CI enforces):

```bash
make lint    # ruff + bandit
make test    # 26 tests: authorization, isolation, consent, deletion, grounding, safety
make eval    # 30-case AI evaluation with pass/fail gates
```

## Demo personas (synthetic)

All passwords are `CareStar-demo-2026`. The sign-in page lists them and fills the current
authenticator code for staff, so reviewers can walk the MFA flow.

| Persona | Role | Can access |
|---|---|---|
| Alice Alvarez | Caregiver | Rose (mother, PA) and Frank (father, OH) |
| Ben Chen | Caregiver | Maria (aunt, PA). Used to prove cross-family isolation |
| Gina Park | Care Guide, MFA required | Rose only, by Alice's consent: profile, confirmed facts, AI context, notes. Not raw documents |
| Adam Lee | Admin, MFA required | Audit log and aggregate AI quality. No recipient records |

See [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) for a 10-minute walkthrough.

## What the pilot proves, mapped to the RFP scoring

| RFP criterion (weight) | Evidence in this repo |
|---|---|
| AWS, permissions, security (30%) | Single policy decision point for recipient-level authorization ([app/security/authz.py](app/security/authz.py)) used by every API, file download, search and AI retrieval path; consent grants that are scoped, expiring and revocable with immediate effect; MFA for named staff; hash-chained audit log; malware and type-spoofing quarantine; deletion across originals, derived text, facts, vector index and AI evidence with a verified receipt; AWS reference IaC ([infra/terraform](infra/terraform)) |
| AI-assisted engineering (25%) | Built with Claude Code from the RFP text; CI with lint, SAST, dependency audit, tests and AI eval gates; [docs/AI_ASSISTED_ENGINEERING.md](docs/AI_ASSISTED_ENGINEERING.md) describes the workflow and guardrails |
| LLM/RAG and privacy (20%) | Permission filter inside the vector query; only human-confirmed facts are retrievable; citations to the exact page and character span; citation and groundedness validation that strips unsupported claims; deterministic crisis and scope triage before any model call; abstention with escalation; versioned prompts, models and knowledge; protected AI traces kept out of logs; [docs/AI_EVALUATION.md](docs/AI_EVALUATION.md) |
| Responsive, accessibility, integrations (15%) | Responsive UI with landmarks, skip link, labelled controls, keyboard tabs, visible focus, live regions, 44px targets, reduced motion; strict CSP; adapter seams for Bedrock, Textract, S3, SQS, Cognito |
| Delivery credibility (10%) | Running code, tests, evals and CI on day one; explicit known limitations; architecture decisions to retain, refactor or replace ([docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)) |

## Repository map

```
app/
  security/   auth (local JWT + TOTP, Cognito verifier), authz (policy decision point), audit (hash chain)
  adapters/   storage (local/S3+KMS), scanner, ocr (local/Textract), embeddings (local/Titan v2),
              llm (local extractive/Bedrock Converse + Guardrails), queue (inline/SQS)
  services/   documents, extraction, vectors (numpy/pgvector), guidance, safety, knowledge, deletion, finance
  prompts/    versioned prompts
  static/     accessible single-page UI (no frameworks, no inline script)
knowledge/    approved, versioned knowledge articles (synthetic demo content, pending domain review)
sample_docs/  synthetic medical, insurance and legal documents
evals/        golden set, thresholds and harness
infra/        Terraform reference for the AWS target (not yet applied)
```

## Configuration

| Variable | Local default | AWS value |
|---|---|---|
| `DATABASE_URL` | SQLite file | Aurora PostgreSQL (`postgresql+psycopg://...`) |
| `VECTOR_BACKEND` | `auto` (numpy on SQLite, pgvector on Postgres) | `pgvector` |
| `IDENTITY_PROVIDER` | `local` | `cognito` (+ `COGNITO_USER_POOL_ID`, `COGNITO_APP_CLIENT_ID`) |
| `STORAGE_BACKEND` | `local` | `s3` (+ `S3_BUCKET`, `S3_KMS_KEY_ID`) |
| `OCR_BACKEND` | `local` | `textract` |
| `LLM_BACKEND` / `EMBEDDING_BACKEND` | `local` | `bedrock` (+ `BEDROCK_MODEL_ID`, `BEDROCK_GUARDRAIL_ID`) |
| `QUEUE_BACKEND` | `inline` | `sqs` (+ `SQS_QUEUE_URL`, run `python -m app.worker`) |
| `DEMO_MODE` | `true` | `false` (disables the persona and TOTP helper endpoint) |

## Important limits

- All people, documents and records are synthetic. Knowledge articles are demo content written
  for the pilot and need CareStar clinical, benefits and legal review before any real use.
- The local LLM is an extractive composer so evals are reproducible offline. The Bedrock adapter
  is implemented but has not been run against a live account in this pilot.
- The Terraform is a reference for the proposal and has not been applied.
- This pilot does not claim HIPAA, SOC 2 or any other certification. It produces evidence
  (tests, eval reports, audit chain, deletion receipts) that controls work as designed.
