import os
import tempfile

import pytest

_tmp = tempfile.mkdtemp(prefix="carestar-test-")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_tmp}/test.db")  # CI overrides with Postgres+pgvector
os.environ["CARESTAR_DATA_DIR"] = _tmp
os.environ["DEMO_MODE"] = "true"

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.adapters.storage import reset_store  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import SessionLocal, init_engine  # noqa: E402

get_settings.cache_clear()
reset_store()
init_engine()

from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.security.auth import totp  # noqa: E402
from app.seed import DEMO_PASSWORD, reset_and_seed  # noqa: E402


@pytest.fixture()
def world():
    """Fresh synthetic world per test: Rose's visit summary is left PENDING review."""
    ids = reset_and_seed(confirm_everything=False)
    return ids


@pytest.fixture()
def client():
    return TestClient(app)


def login(client, username, with_mfa=True):
    with SessionLocal() as db:
        u = db.execute(select(User).where(User.username == username)).scalar_one()
        code = totp(u.totp_secret) if (with_mfa and u.totp_secret) else None
    r = client.post("/api/auth/login", json={"username": username, "password": DEMO_PASSWORD, "totp": code})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


@pytest.fixture()
def as_():
    cache = {}

    def _f(client, username):
        if username not in cache:
            cache[username] = login(client, username)
        return cache[username]

    return _f
