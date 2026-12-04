"""Email-code signup endpoints for the GV Cosmetics frontend."""
import logging
import re
import secrets
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models, schemas
from ..auth import hash_password, verify_password, validate_password_strength
from ..database import get_db

router = APIRouter(prefix="/auth/signup", tags=["Signup verification"])
logger = logging.getLogger(__name__)
CODE_MINUTES = 10
RESEND_SECONDS = 60
MAX_ATTEMPTS = 5


def _email(value):
    return str(value).strip().lower()


def _existing_user(db, email):
    return db.query(models.User).filter(func.lower(models.User.email) == email).first()


def _pending(db, email):
    return (db.query(models.SignupRequest)
            .filter(models.SignupRequest.email == email)
            .with_for_update().first())


def _cooldown(row, now):
    if row and row.last_sent and now - row.last_sent < timedelta(seconds=RESEND_SECONDS):
        raise HTTPException(429, "Please wait 60 seconds before requesting another code.")


def _new_code(row, now):
    code = f"{secrets.randbelow(1_000_000):06d}"
    row.code_hash = hash_password(code)
    row.code_expires = now + timedelta(minutes=CODE_MINUTES)
    row.last_sent = now
    row.attempts = 0
    return code


def _send_code(email, code):
    # Reuse the existing Brevo helper. Import lazily so a mail configuration
    # problem does not stop unrelated routes from starting.
    try:
        from ..emails import send_custom_email
        result = send_custom_email(
            email, "GV Cosmetics - Verify your email",
            f"Your GV Cosmetics signup code is {code}. It expires in 10 minutes. "
            "Do not share this code. If you did not request it, ignore this email."
        )
        if (result is False or
            (isinstance(result, (tuple, list)) and result and result[0] is False) or
            (isinstance(result, dict) and (result.get("ok") is False or result.get("success") is False))):
            raise RuntimeError("Email helper reported failure")
    except Exception:
        logger.warning("Signup email delivery failed; check the email helper and Brevo configuration")
        raise HTTPException(503, "Could not send your verification code. Please try again.")


def _save_and_send(db, row, code):
    try:
        db.flush()
        _send_code(row.email, code)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A signup request already exists. Please try again.")
    except Exception:
        db.rollback()
        raise


def _response(email):
    return {"email": email, "resend_after": RESEND_SECONDS, "detail": "Verification code sent."}


@router.post("/start")
def start(payload: schemas.UserCreate, db: Session = Depends(get_db)):
    email = _email(payload.email)
    name = payload.name.strip()
    if not name or len(name) > 150:
        raise HTTPException(400, "Enter a valid name (up to 150 characters).")
    validate_password_strength(payload.password)
    if len(payload.password.encode("utf-8")) > 72:
        raise HTTPException(400, "Password must not exceed 72 bytes.")
    if _existing_user(db, email):
        raise HTTPException(409, "This email is already registered. Please sign in or reset your password.")
    now = datetime.utcnow()
    row = _pending(db, email)
    _cooldown(row, now)
    if row is None:
        row = models.SignupRequest(email=email, name=name, created_at=now)
        db.add(row)
    row.name = name
    row.password_hash = hash_password(payload.password)
    code = _new_code(row, now)
    _save_and_send(db, row, code)
    return _response(email)


@router.post("/resend")
def resend(payload: schemas.ResendCodeIn, db: Session = Depends(get_db)):
    email = _email(payload.email)
    if _existing_user(db, email):
        raise HTTPException(409, "This email is already registered. Please sign in.")
    row = _pending(db, email)
    if row is None:
        raise HTTPException(400, "Start your signup first.")
    now = datetime.utcnow()
    _cooldown(row, now)
    code = _new_code(row, now)
    _save_and_send(db, row, code)
    return _response(email)


@router.post("/confirm")
def confirm(payload: schemas.VerifyEmailIn, db: Session = Depends(get_db)):
    email = _email(payload.email)
    code = payload.code.strip()
    if not re.fullmatch(r"[0-9]{6}", code):
        raise HTTPException(400, "Enter the 6-digit verification code.")
    row = _pending(db, email)
    now = datetime.utcnow()
    if row is None or row.code_expires <= now or (row.attempts or 0) >= MAX_ATTEMPTS:
        raise HTTPException(400, "The code has expired or is invalid. Request a new code.")
    if not verify_password(code, row.code_hash):
        row.attempts = (row.attempts or 0) + 1
        if row.attempts >= MAX_ATTEMPTS:
            row.code_expires = now
        remaining = MAX_ATTEMPTS - row.attempts
        db.commit()
        raise HTTPException(400, f"Incorrect code. {remaining} attempts remaining." if remaining else "Too many attempts. Request a new code.")
    if _existing_user(db, email):
        raise HTTPException(409, "This email is already registered. Please sign in.")
    initials = "".join(part[0].upper() for part in row.name.split()[:2])
    user = models.User(email=email, name=row.name, initials=initials,
                       password_hash=row.password_hash, role=models.Role.customer,
                       approval_status="approved", email_verified=True, loyalty_points=0)
    db.add(user)
    db.delete(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This email is already registered. Please sign in.")
    return {"detail": "Your account is ready. Please sign in.", "approval_status": "approved"}
