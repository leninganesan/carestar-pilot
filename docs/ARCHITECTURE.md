# Architecture

## Request flow (Appendix A.2)

```
Caregiver ──► API (FastAPI) ──► authorize(principal, recipient, permission) ──► audit (hash chain)
                │
  upload ──────►│ scan (EICAR / magic bytes / size) ──► quarantine  OR  private original store (S3 + KMS)
                │                                                     └─► queue (SQS) ─► worker
                │   worker: OCR (Textract) ─► page text (derivative store) ─► fact candidates
                │           every candidate carries page + char span + verbatim quote; spans verified
                │
  review ──────►│ caregiver (or consented guide with facts_confirm) confirms / corrects / rejects
                │   confirmed fact ─► chunk + embedding (Titan v2, 256-d) ─► pgvector
                │
  ask ─────────►│ safety triage (rules, before any model) ─► crisis: 911/988 + escalation
                │ retrieval: WHERE (knowledge AND jurisdiction IN (US, state))
                │                  OR (recipient_id = :selected_recipient)
                │ compose (Bedrock Converse + Guardrail, versioned prompt)
                │ validate: drop uncited / unsupported / invented-citation lines; abstain if nothing left
                └► response with citations (article+version, or document+page+span+quote) + AI trace
```

## Authorization model

One policy decision point, [`app/security/authz.py`](../app/security/authz.py). Default deny.

| Principal | Rule |
|---|---|
| Caregiver (owner) | Full control of recipients they own, including consent, deletion |
| Caregiver (shared family member) | Read, upload, confirm, ask, actions. No consent management or deletion |
| Care Guide | Only through an active, unexpired, unrevoked consent grant, only within its scopes (`profile`, `facts`, `facts_confirm`, `documents`, `guidance_context`, `notes`), and only with an MFA session |
| Admin | Audit and aggregate analytics. No recipient data |

Recipients the caller has no relationship with return 404, not 403, so their existence is not
disclosed. Every decision (allow or deny) is audited with ids only.

The AI path applies authorization twice: `authorize(..., "guidance.ask")` on the request, and the
recipient filter inside the vector query, so unauthorized rows are never scored and cannot reach a
prompt.

## Adapters: retain, refactor or replace

| Appendix A component | Pilot | Recommendation |
|---|---|---|
| Cognito | `IDENTITY_PROVIDER=cognito` verifies access tokens via JWKS and maps `sub` to CareStar users | **Retain.** Cognito owns passwords, MFA and lockout. Authorization stays in the application, where recipient-level rules live |
| FastAPI on ECS Fargate | FastAPI app + `app.worker` SQS consumer sharing one image | **Retain.** One application with background workers, as the assessment recommends |
| Aurora PostgreSQL + pgvector | SQLAlchemy models; pgvector with HNSW cosine index, numpy fallback for local | **Retain.** Keeping vectors beside relational data makes the permission filter a `WHERE` clause and makes deletion transactional |
| S3 | Private originals and a separate derivatives store, SSE-KMS, versioning, TLS-only policy; deletion removes all versions | **Retain** |
| SQS | Job queue with DLQ | **Retain** |
| Textract | `OCR_BACKEND=textract`, page-preserving output | **Retain, evaluate.** Run representative scanned documents through Textract and measure extraction accuracy before committing |
| Bedrock (existing Qwen) | Converse API, configurable model id, optional Guardrail, model allow-list in IAM | **Retain Bedrock as the access layer; treat model choice as an eval decision.** The harness compares Qwen and alternatives on the same golden set |
| SES | Not in pilot | **Retain** for generic notifications with no health content in payloads |
| CloudWatch, KMS, Secrets Manager | Minimal routine logs; AI evidence kept in a restricted table | **Retain** |

## Data lifecycle

- **Originals:** private object store, KMS-encrypted, never public.
- **Derived text and facts:** recipient-scoped tables; facts start `pending` and only `confirmed`
  facts enter the retrieval index.
- **AI traces:** question, retrieved ids, citations, model, prompt and embedding versions, latency,
  feedback. Restricted, retention-bounded (`AI_TRACE_RETENTION_DAYS`), and deleted when the source
  document or recipient is deleted.
- **Deletion:** document or recipient deletion removes originals (all S3 versions), page text,
  facts, index chunks and any AI trace that cited them, re-checks that nothing remains, and records
  a deletion receipt.
