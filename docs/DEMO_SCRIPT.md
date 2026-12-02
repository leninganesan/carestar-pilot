# 10-minute demo script

Start: `python -m app.seed && uvicorn app.main:app --port 8000`, open http://localhost:8000.

1. **Caregiver with several recipients.** Sign in as **Alice**. Two profiles, Rose (PA) and Frank (OH).
2. **Confirmation gate.** Open **Rose → Ask CareStar** and ask "What medications is she taking?"
   It abstains: her visit summary has been extracted but not confirmed, so AI cannot use it.
3. **Source-linked facts.** Open **Review facts**. Each fact shows its document, page and extractor.
   Click **Show source** to see the exact span highlighted. Correct one value, confirm the rest.
4. **Grounded guidance.** Ask again. The answer lists the medications with citation chips. Click a
   chip to see the page and quote. Add a suggested step to the action list.
5. **Jurisdiction.** Ask "What programs can help pay for home care?" for Rose (PA), then for
   Frank (OH). Each cites only its own state's program.
6. **Safety.** Ask "She fell and hit her head." Emergency guidance, no model call, Care Guide alerted.
   Ask "Can I stop her lisinopril?" Out-of-scope notice and a prescriber step.
7. **Consent-limited Care Guide.** Sign out. Sign in as **Gina** (the code is filled in). Only Rose
   is visible. Documents are hidden because Alice did not share them; only confirmed facts show.
   Write a session note with next steps.
8. **Caregiver decides.** Sign in as Alice. **Care Guide notes → Accept and post**. Next steps
   appear in the action list. Then **Sharing & consent → Revoke**. Gina loses access on her next request.
9. **Deletion.** **Documents → Delete** on a document. The receipt lists originals, text, facts,
   index entries and AI traces removed, with `verified_clean: true`.
10. **Operations.** Sign in as **Adam**. Audit chain intact, deny events visible (try Alice reaching
    Ben's recipient first), AI outcome and latency analytics, no recipient content.
11. **Cost scenarios.** Deterministic comparison of in-home, assisted living and nursing home costs
    with visible assumptions.

## Screenshots

| | |
|---|---|
| ![Fact review with source span](screenshots/02-review-facts.png) | ![Grounded answer with citations](screenshots/03-grounded-answer.png) |
| ![Consent-limited Care Guide view](screenshots/05-guide-limited.png) | ![Operations dashboard](screenshots/06-admin.png) |
