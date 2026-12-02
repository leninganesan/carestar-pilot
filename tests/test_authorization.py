"""Recipient isolation and consent: the controls scored under 'AWS, permissions and security'."""
from datetime import timedelta

from sqlalchemy import select

from app.db import SessionLocal
from app.models import ConsentGrant, now
from app.security import audit
from tests.conftest import login


def test_caregiver_cannot_see_other_family(world, client, as_):
    maria = world["recipients"]["maria"]
    alice = as_(client, "alice")
    for path in [f"/api/recipients/{maria}", f"/api/recipients/{maria}/facts", f"/api/recipients/{maria}/documents",
                 f"/api/documents/{world['documents']['maria_meds']}", f"/api/documents/{world['documents']['maria_meds']}/original"]:
        r = client.get(path, headers=alice)
        assert r.status_code == 404, path  # existence not leaked
    r = client.post(f"/api/recipients/{maria}/guidance", json={"question": "medications?"}, headers=alice)
    assert r.status_code == 404
    me = client.get("/api/me", headers=alice).json()
    assert {x["display_name"] for x in me["recipients"]} == {"Rose Alvarez", "Frank Alvarez"}


def test_staff_requires_mfa(world, client):
    r = client.post("/api/auth/login", json={"username": "gina", "password": "CareStar-demo-2026"})
    assert r.status_code == 401 and r.json()["mfa_required"] is True
    r = client.post("/api/auth/login", json={"username": "gina", "password": "CareStar-demo-2026", "totp": "000000"})
    assert r.status_code == 401


def test_guide_limited_to_consented_recipient_and_scopes(world, client, as_):
    rose, frank = world["recipients"]["rose"], world["recipients"]["frank"]
    gina = as_(client, "gina")
    assert client.get(f"/api/recipients/{rose}", headers=gina).status_code == 200
    assert client.get(f"/api/recipients/{frank}", headers=gina).status_code == 404
    # consent has no "documents" scope -> raw documents forbidden
    assert client.get(f"/api/recipients/{rose}/documents", headers=gina).status_code == 403
    assert client.get(f"/api/documents/{world['documents']['rose_visit']}", headers=gina).status_code == 403
    # facts scope but not facts_confirm -> only confirmed facts are visible
    facts = client.get(f"/api/recipients/{rose}/facts", headers=gina).json()
    assert facts and all(f["status"] == "confirmed" for f in facts)
    alice_facts = client.get(f"/api/recipients/{rose}/facts", headers=as_(client, "alice")).json()
    assert any(f["status"] == "pending" for f in alice_facts)
    # cannot confirm or manage consent
    pending = next(f for f in alice_facts if f["status"] == "pending")
    assert client.post(f"/api/facts/{pending['id']}/review", json={"decision": "confirm"}, headers=gina).status_code == 403
    assert client.get(f"/api/recipients/{rose}/consents", headers=gina).status_code == 403


def test_revocation_is_immediate(world, client, as_):
    rose = world["recipients"]["rose"]
    alice, gina = as_(client, "alice"), as_(client, "gina")
    assert client.get(f"/api/recipients/{rose}/facts", headers=gina).status_code == 200
    grant = client.get(f"/api/recipients/{rose}/consents", headers=alice).json()["grants"][0]
    assert client.post(f"/api/consents/{grant['id']}/revoke", headers=alice).status_code == 200
    # same token, next request: denied everywhere including AI context
    assert client.get(f"/api/recipients/{rose}/facts", headers=gina).status_code == 404
    assert client.post(f"/api/recipients/{rose}/guidance", json={"question": "medications?"}, headers=gina).status_code == 404
    assert client.get("/api/guide/caseload", headers=gina).json() == []


def test_expired_consent_denied(world, client, as_):
    rose = world["recipients"]["rose"]
    with SessionLocal() as db:
        g = db.execute(select(ConsentGrant).where(ConsentGrant.recipient_id == rose)).scalar_one()
        g.expires_at = now() - timedelta(minutes=1)
        db.commit()
    assert client.get(f"/api/recipients/{rose}", headers=as_(client, "gina")).status_code == 404


def test_admin_has_no_recipient_data(world, client, as_):
    adam = as_(client, "adam")
    for rid in world["recipients"].values():
        assert client.get(f"/api/recipients/{rid}", headers=adam).status_code in (403, 404)
        assert client.get(f"/api/recipients/{rid}/facts", headers=adam).status_code in (403, 404)
    q = client.get("/api/admin/quality", headers=adam).json()
    assert "by_outcome" in q
    # caregivers cannot reach admin endpoints
    assert client.get("/api/admin/audit", headers=as_(client, "alice")).status_code == 403


def test_shared_family_caregiver_cannot_manage_consent_or_delete(world, client, as_):
    from app.models import Membership

    rose = world["recipients"]["rose"]
    with SessionLocal() as db:
        db.add(Membership(user_id=world["users"]["ben"], recipient_id=rose, role="caregiver"))
        db.commit()
    ben = login(client, "ben")
    assert client.get(f"/api/recipients/{rose}/facts", headers=ben).status_code == 200
    assert client.get(f"/api/recipients/{rose}/consents", headers=ben).status_code == 403
    assert client.delete(f"/api/recipients/{rose}", headers=ben).status_code == 403


def test_denials_are_audited_and_chain_detects_tampering(world, client, as_):
    maria = world["recipients"]["maria"]
    client.get(f"/api/recipients/{maria}", headers=as_(client, "alice"))
    adam = as_(client, "adam")
    events = client.get("/api/admin/audit?limit=500", headers=adam).json()
    assert any(e["decision"] == "deny" and e["recipient_id"] == maria and e["actor"] == "alice" for e in events)
    assert client.get("/api/admin/audit/verify", headers=adam).json()["chain_intact"] is True
    with SessionLocal() as db:
        from app.models import AuditEvent

        ev = db.execute(select(AuditEvent).where(AuditEvent.decision == "deny")).scalars().first()
        ev.reason = "tampered"
        db.commit()
        ok, bad = audit.verify_chain(db)
    assert ok is False and bad == ev.seq
