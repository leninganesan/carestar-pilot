"""Authentication. Local mode issues short-lived JWTs after password + TOTP (MFA is mandatory
for named staff). Cognito mode verifies Cognito-issued JWTs against the user pool JWKS and
maps `sub` to a CareStar user; Cognito then owns passwords, MFA, and lockout."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import struct
import time
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import User
from app.security.authz import Principal, principal_from_user

# ---- passwords (PBKDF2; Cognito replaces this in AWS mode) ----


def hash_password(pw: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 310_000)
    return f"pbkdf2${salt.hex()}${dk.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    _, salt_hex, dk_hex = stored.split("$")
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt_hex), 310_000)
    return hmac.compare_digest(dk.hex(), dk_hex)


# ---- TOTP (RFC 6238) ----


def totp(secret_b32: str, at: float | None = None, step: int = 30, digits: int = 6) -> str:
    key = base64.b32decode(secret_b32.upper() + "=" * (-len(secret_b32) % 8))
    counter = int((at or time.time()) // step)
    h = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    code = (struct.unpack(">I", h[o : o + 4])[0] & 0x7FFFFFFF) % (10**digits)
    return str(code).zfill(digits)


def verify_totp(secret_b32: str, code: str) -> bool:
    t = time.time()
    return any(hmac.compare_digest(totp(secret_b32, t + d * 30), code) for d in (-1, 0, 1))


# ---- tokens ----


def issue_token(u: User, mfa: bool) -> str:
    s = get_settings()
    claims = {
        "sub": u.id,
        "role": u.role,
        "amr": ["pwd", "otp"] if mfa else ["pwd"],
        "iat": datetime.now(UTC),
        "exp": datetime.now(UTC) + timedelta(minutes=s.token_ttl_minutes),
        "iss": "carestar-local",
    }
    return jwt.encode(claims, s.jwt_secret, algorithm="HS256")


_jwks_client = None


def _verify_cognito(token: str) -> dict:
    global _jwks_client
    s = get_settings()
    issuer = f"https://cognito-idp.{s.aws_region}.amazonaws.com/{s.cognito_user_pool_id}"
    if _jwks_client is None:
        _jwks_client = jwt.PyJWKClient(f"{issuer}/.well-known/jwks.json")
    key = _jwks_client.get_signing_key_from_jwt(token)
    claims = jwt.decode(token, key.key, algorithms=["RS256"], issuer=issuer, options={"verify_aud": False})
    if claims.get("token_use") != "access" or claims.get("client_id") != s.cognito_app_client_id:
        raise jwt.InvalidTokenError("wrong token use or client")
    return claims


def current_principal(request: Request, db: Session = Depends(get_db)) -> Principal:
    s = get_settings()
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise HTTPException(401, "Missing bearer token")
    token = auth[7:]
    try:
        if s.identity_provider == "cognito":
            claims = _verify_cognito(token)
            u = db.execute(select(User).where(User.external_sub == claims["sub"])).scalar_one_or_none()
            mfa = "mfa" in str(claims.get("amr", "")) or s.env != "local"  # pool enforces MFA for staff group
        else:
            claims = jwt.decode(token, s.jwt_secret, algorithms=["HS256"], issuer="carestar-local")
            u = db.get(User, claims["sub"])
            mfa = "otp" in claims.get("amr", [])
    except jwt.PyJWTError as e:
        raise HTTPException(401, "Invalid token") from e
    if u is None:
        raise HTTPException(401, "Unknown user")
    return principal_from_user(u, mfa)
