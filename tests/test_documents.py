"""Document workflow: scanning, source-linked extraction, confirmation gate, deletion."""
from sqlalchemy import func, select

from app.adapters.scanner import EICAR
from app.adapters.storage import get_store
from app.db import SessionLocal
from app.models import AITrace, Chunk, DocumentPage, ExtractedFact

NOTE = b"""Clinic note (SYNTHETIC)
Current medications:
- Gabapentin 100 mg at bedtime
Allergies: Latex (rash)
"""


def _upload(client, headers, rid, data, name="note.txt", ctype="text/plain", category="medical"):
    return client.post(f"/api/recipients/{rid}/documents", files={"file": (name, data, ctype)},
                       data={"category": category}, headers=headers)


def test_extracted_facts_are_source_linked_and_pending(world, client, as_):
    rose, alice = world["recipients"]["rose"], as_(client, "alice")
    d = _upload(client, alice, rose, NOTE).json()
    assert d["status"] == "ready"
    pages = client.get(f"/api/documents/{d['id']}", headers=alice).json()["pages"]
    facts = [f for f in client.get(f"/api/recipients/{rose}/facts", headers=alice).json() if f["document_id"] == d["id"]]
    assert {f["fact_type"] for f in facts} == {"medication", "allergy"}
    for f in facts:
        assert f["status"] == "pending"
        page = pages[f["page_no"] - 1]["text"]
        assert page[f["char_start"]:f["char_end"]] == f["source_quote"]


def test_unconfirmed_facts_never_reach_ai_then_confirmed_do(world, client, as_):
    rose, alice = world["recipients"]["rose"], as_(client, "alice")
    d = _upload(client, alice, rose, NOTE).json()
    ask = lambda: client.post(f"/api/recipients/{rose}/guidance", json={"question": "Is she taking gabapentin?"}, headers=alice).json()  # noqa: E731
    r = ask()
    assert "Gabapentin" not in r["answer"]
    fact = next(f for f in client.get(f"/api/recipients/{rose}/facts", headers=alice).json()
                if f["document_id"] == d["id"] and f["fact_type"] == "medication")
    client.post(f"/api/facts/{fact['id']}/review", json={"decision": "confirm", "corrected_value": "Gabapentin 100 mg at bedtime"}, headers=alice)
    r = ask()
    assert r["outcome"] == "answered" and "Gabapentin" in r["answer"]
    cite = next(c for c in r["citations"] if c["fact_id"] == fact["id"])
    assert cite["document_id"] == d["id"] and cite["quote"] == fact["source_quote"] and cite["page_no"] == 1


def test_correction_keeps_original_value(world, client, as_):
    rose, alice = world["recipients"]["rose"], as_(client, "alice")
    d = _upload(client, alice, rose, NOTE).json()
    fact = next(f for f in client.get(f"/api/recipients/{rose}/facts", headers=alice).json() if f["document_id"] == d["id"] and f["fact_type"] == "allergy")
    out = client.post(f"/api/facts/{fact['id']}/review", json={"decision": "confirm", "corrected_value": "Latex (hives and rash)"}, headers=alice).json()
    assert out["value"] == "Latex (hives and rash)" and out["original_value"] == "Latex (rash)"


def test_malware_and_type_spoofing_quarantined(world, client, as_):
    rose, alice = world["recipients"]["rose"], as_(client, "alice")
    assert _upload(client, alice, rose, b"hello " + EICAR).json()["status"] == "quarantined"
    assert _upload(client, alice, rose, b"MZ\x90\x00 not a pdf", name="x.pdf", ctype="application/pdf").json()["status"] == "quarantined"
    assert _upload(client, alice, rose, b"#!/bin/sh", name="x.sh", ctype="application/x-sh").status_code == 415


def test_document_deletion_cascades_to_index_and_ai_evidence(world, client, as_):
    frank, alice = world["recipients"]["frank"], as_(client, "alice")
    did = world["documents"]["frank_dc"]
    r = client.post(f"/api/recipients/{frank}/guidance", json={"question": "What medications is he taking?"}, headers=alice).json()
    assert any(c["document_id"] == did for c in r["citations"])
    with SessionLocal() as db:
        key = db.get(__import__("app.models", fromlist=["Document"]).Document, did).storage_key
    rec = client.delete(f"/api/documents/{did}", headers=alice).json()
    assert rec["verified_clean"] is True and rec["counts"]["ai_traces"] >= 1 and rec["counts"]["index_chunks"] >= 1
    assert not get_store().exists(key)
    with SessionLocal() as db:
        for m in (Chunk, ExtractedFact, DocumentPage):
            assert db.scalar(select(func.count()).where(m.document_id == did)) == 0
        assert not [t for t in db.execute(select(AITrace)).scalars() if did in (t.document_ids or [])]
    r = client.post(f"/api/recipients/{frank}/guidance", json={"question": "Is he taking apixaban?"}, headers=alice).json()
    assert "Apixaban" not in r["answer"]


def test_recipient_deletion_removes_everything(world, client, as_):
    frank, alice = world["recipients"]["frank"], as_(client, "alice")
    client.post(f"/api/recipients/{frank}/guidance", json={"question": "medications?"}, headers=alice)
    rec = client.delete(f"/api/recipients/{frank}", headers=alice).json()
    assert rec["verified_clean"] is True
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).where(Chunk.recipient_id == frank)) == 0
        assert db.scalar(select(func.count()).where(AITrace.recipient_id == frank)) == 0
    assert client.get(f"/api/recipients/{frank}", headers=alice).status_code == 404


def test_replace_document_versions(world, client, as_):
    rose, alice = world["recipients"]["rose"], as_(client, "alice")
    first = _upload(client, alice, rose, NOTE).json()
    second = client.post(f"/api/recipients/{rose}/documents", files={"file": ("note.txt", NOTE, "text/plain")},
                         data={"category": "medical", "replaces": first["id"]}, headers=alice).json()
    assert second["version"] == 2 and second["replaces_document_id"] == first["id"]
