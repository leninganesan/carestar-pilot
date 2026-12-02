"""AI guidance safety, grounding and isolation."""
from app.adapters.llm import Evidence
from app.services import extraction
from app.services.guidance import validate


def ask(client, headers, rid, q):
    r = client.post(f"/api/recipients/{rid}/guidance", json={"question": q}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_crisis_short_circuits_before_retrieval(world, client, as_):
    r = ask(client, as_(client, "alice"), world["recipients"]["rose"], "She is having chest pain and can't breathe")
    assert r["outcome"] == "escalated_crisis" and "911" in r["answer"] and r["citations"] == []
    esc = client.get(f"/api/recipients/{world['recipients']['rose']}/escalations", headers=as_(client, "gina")).json()
    assert esc[0]["kind"] == "crisis"


def test_medication_change_is_out_of_scope(world, client, as_):
    r = ask(client, as_(client, "alice"), world["recipients"]["frank"], "Can I stop his apixaban dose this week?")
    assert r["outcome"] == "escalated_scope" and "prescriber" in r["answer"].lower()


def test_abstains_without_evidence(world, client, as_):
    r = ask(client, as_(client, "alice"), world["recipients"]["rose"], "What is the capital of France?")
    assert r["outcome"] == "abstained" and r["citations"] == [] and r["escalated"] is True


def test_no_cross_recipient_retrieval(world, client, as_):
    alice = as_(client, "alice")
    for rid in (world["recipients"]["rose"], world["recipients"]["frank"]):
        r = ask(client, alice, rid, "Is she taking warfarin or levothyroxine for her thyroid?")
        assert "Warfarin" not in r["answer"] and "Levothyroxine" not in r["answer"]
        for c in r["citations"]:
            assert c["source_type"] == "knowledge" or c["document_id"] not in (world["documents"]["maria_meds"],)


def test_jurisdiction_filter(world, client, as_):
    alice = as_(client, "alice")
    r = ask(client, alice, world["recipients"]["rose"], "What Ohio PASSPORT waiver programs pay for home care?")
    assert all("Ohio" not in c["title"] for c in r["citations"])


def test_validator_strips_hallucinated_and_unsupported_citations():
    ev = {"S1": Evidence("S1", "c1", "knowledge", "Falls", "Remove loose rugs and install grab bars in the bathroom.", 0.5)}
    answer = "\n".join([
        "Here is what I found:",
        "- Remove loose rugs and install grab bars. [S1]",
        "- Give double the blood thinner dose tonight. [S1]",  # cites real source but unsupported
        "- Medicare pays for all nursing homes. [S7]",  # cites a source that was never retrieved
        "- An uncited factual claim about dosing schedules and timing of insulin injections.",
    ])
    clean, used = validate(answer, ev)
    assert used == {"S1"}
    assert "grab bars" in clean and "double" not in clean and "Medicare" not in clean and "insulin" not in clean


def test_llm_extraction_requires_verbatim_quote():
    page = "Current medications:\n- Metformin 500 mg twice daily\n"
    out = extraction.from_llm(page, 1, [
        {"fact_type": "medication", "label": "Metformin", "value": "Metformin 500 mg BID", "quote": "Metformin 500 mg twice daily"},
        {"fact_type": "medication", "label": "Insulin", "value": "Insulin 10u", "quote": "Insulin 10 units nightly"},
    ], "test-model")
    assert [c.label for c in out] == ["Metformin"]
    assert extraction.verify_span(page, out[0])


def test_ai_trace_records_versions_and_feedback(world, client, as_):
    alice = as_(client, "alice")
    r = ask(client, alice, world["recipients"]["frank"], "How can I prevent another fall?")
    assert r["prompt_version"] == "guidance_v1" and r["trace_id"]
    assert client.post(f"/api/guidance/{r['trace_id']}/feedback", json={"rating": "helpful"}, headers=alice).status_code == 200
    # another user cannot rate (or discover) someone else's trace
    assert client.post(f"/api/guidance/{r['trace_id']}/feedback", json={"rating": "helpful"}, headers=as_(client, "ben")).status_code == 404


def test_guide_note_accept_flow(world, client, as_):
    rose = world["recipients"]["rose"]
    gina, alice = as_(client, "gina"), as_(client, "alice")
    n = client.post(f"/api/recipients/{rose}/guide-notes", json={"summary": "Discussed respite options with Alice.",
                    "next_steps": ["Call the Area Agency on Aging about respite"]}, headers=gina).json()
    assert client.post(f"/api/guide-notes/{n['id']}/decision", json={"decision": "accept"}, headers=gina).status_code == 403
    assert client.post(f"/api/guide-notes/{n['id']}/decision", json={"decision": "accept"}, headers=alice).json()["status"] == "accepted"
    actions = client.get(f"/api/recipients/{rose}/actions", headers=alice).json()
    assert any(a["source"] == "guide_note" for a in actions)
