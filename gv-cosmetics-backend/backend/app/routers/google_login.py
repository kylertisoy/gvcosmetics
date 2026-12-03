"""
"Continue with Google" on the log-in and sign-up pages.

  GET  /auth/google/config   -> {"client_id": ...}   (null until GOOGLE_CLIENT_ID is set: the buttons stay hidden)
  POST /auth/google          {credential}            -> signs the customer in (creating their account if new)

How it works: the Google button on the page gives the browser a signed "ID token" for the Google account
the customer picked. The browser sends it here; this file checks it properly before trusting it:
  * the signature is verified with Google's public keys (https://www.googleapis.com/oauth2/v3/certs),
  * the token was issued FOR YOUR SITE (aud = your GOOGLE_CLIENT_ID), by Google (iss), and hasn't expired,
  * Google says the email address is verified.
Then:
  * an existing customer with that email just signs in;
  * a new email gets a new customer account, already approved (Google has confirmed the address, which
    replaces both the emailed code and the admin's approval);
  * admin accounts can NOT use Google sign-in (they sign in with their password);
  * an account the admin rejected stays blocked.
Google accounts get a random password nobody knows; the customer can use "Forgot password" any time to
set one and also sign in with email and password.

Setup (once): create a Web "OAuth client ID" in Google Cloud Console, add your website's address under
"Authorized JavaScript origins", and put the Client ID in Render as GOOGLE_CLIENT_ID.
Uses python-jose, which auth.py already needs, so nothing new to install.
"""
import json
import os
import secrets
import time
import urllib.request
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import models, auth
from ..database import get_db

router = APIRouter(prefix="/auth/google", tags=["google-login"])

JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("accounts.google.com", "https://accounts.google.com")
JWKS_TTL_SECONDS = 3600          # Google's keys change rarely; keep them for an hour
JWKS_MIN_REFETCH_SECONDS = 60    # a bad token can force a key refresh at most once a minute
MAX_CREDENTIAL_CHARS = 5000


class GoogleLogin(BaseModel):
    credential: str


def client_id():
    return (os.getenv("GOOGLE_CLIENT_ID") or "").strip() or None


# ───────────── checking the token ─────────────
_jwks = {"at": 0.0, "keys": None}


def _fetch_jwks() -> dict:
    with urllib.request.urlopen(JWKS_URL, timeout=8) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _get_jwks(force: bool = False) -> dict:
    if force or _jwks["keys"] is None or time.time() - _jwks["at"] > JWKS_TTL_SECONDS:
        _jwks["keys"], _jwks["at"] = _fetch_jwks(), time.time()
    return _jwks["keys"]


def _decode(credential: str, jwks: dict, cid: str) -> dict:
    """Verifies the signature (any of Google's current keys), the audience and the expiry."""
    from jose import jwt
    return jwt.decode(credential, jwks, algorithms=["RS256"], audience=cid, options={"verify_at_hash": False})


def verify_google_credential(credential: str, cid: str) -> dict:
    if not credential or len(credential) > MAX_CREDENTIAL_CHARS or credential.count(".") != 2:
        raise HTTPException(401, "That Google sign-in could not be verified. Please try again.")
    try:
        jwks = _get_jwks()
    except Exception as e:
        print(f"[google-login] could not fetch Google's keys: {e}")
        raise HTTPException(502, "Could not reach Google to check your sign-in. Please try again in a moment.")
    try:
        claims = _decode(credential, jwks, cid)
    except ImportError:
        raise HTTPException(503, "The server is missing the library that checks Google sign-ins (python-jose).")
    except Exception:
        # Google may have rotated its keys: look once more, but never more than once a minute
        if time.time() - _jwks["at"] <= JWKS_MIN_REFETCH_SECONDS:
            raise HTTPException(401, "That Google sign-in could not be verified. Please try again.")
        try:
            claims = _decode(credential, _get_jwks(force=True), cid)
        except Exception:
            raise HTTPException(401, "That Google sign-in could not be verified. Please try again.")
    if claims.get("iss") not in ISSUERS:
        raise HTTPException(401, "That Google sign-in could not be verified. Please try again.")
    if not (claims.get("email") or "").strip() or claims.get("email_verified") not in (True, "true"):
        raise HTTPException(401, "Your Google email address is not verified, so it can't be used here.")
    return claims


# ───────────── accounts ─────────────
def _display_name(claims: dict, email: str) -> str:
    name = " ".join((claims.get("name") or "").split())
    if 2 <= len(name) <= 60 and all(c.isalpha() or c in " '-." for c in name):
        return name
    local = "".join(c if c.isalpha() else " " for c in email.split("@")[0])
    return " ".join(local.split()).title()[:60] or "Customer"


def _user_out(user) -> dict:
    return {
        "id": user.id, "email": user.email, "name": user.name, "initials": user.initials,
        "role": user.role.value if hasattr(user.role, "value") else str(user.role),
        "loyalty_points": user.loyalty_points or 0, "approval_status": user.approval_status,
        "email_verified": bool(user.email_verified),
        "created_at": user.created_at.isoformat() if getattr(user, "created_at", None) else None,
    }


@router.get("/config")
def google_config():
    return {"client_id": client_id()}


@router.post("")
def google_login(payload: GoogleLogin, db: Session = Depends(get_db)):
    cid = client_id()
    if not cid:
        raise HTTPException(503, "Google sign-in is not set up yet.")
    claims = verify_google_credential(payload.credential, cid)
    email = claims["email"].strip().lower()

    user = db.query(models.User).filter(func.lower(models.User.email) == email).first()
    if user:
        if user.role != models.Role.customer:
            raise HTTPException(403, "Admin accounts must sign in with their email and password.")
        if user.approval_status == "rejected":
            raise HTTPException(403, "This account is not allowed to sign in. Please contact the shop.")
        changed = False
        if user.approval_status != "approved":          # an older sign-up that was still waiting
            user.approval_status, changed = "approved", True
        if not user.email_verified:
            user.email_verified, changed = True, True
        if changed:
            db.commit()
    else:
        name = _display_name(claims, email)
        user = models.User(
            email=email,
            password_hash=auth.hash_password(secrets.token_urlsafe(32)),     # nobody knows it: Google is the way in
            name=name,
            initials="".join(w[0] for w in name.split()[:2]).upper(),
            role=models.Role.customer,
            approval_status="approved",
            email_verified=True,
            loyalty_points=0,
        )
        db.add(user)
        db.commit()
        db.refresh(user)

    token = auth.create_access_token({"sub": str(user.id)})
    return {"access_token": token, "token_type": "bearer", "user": _user_out(user)}
