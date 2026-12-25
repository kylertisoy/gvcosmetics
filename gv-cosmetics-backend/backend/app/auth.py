"""Shared password and session helpers. All timestamps used by token checks are UTC."""

import os, json, secrets, time, unicodedata
from pathlib import Path
from datetime import timedelta
from contextvars import ContextVar
from typing import Optional
from dotenv import load_dotenv
from fastapi import Depends, HTTPException, APIRouter, Request
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from . import models
from .database import get_db, engine

load_dotenv()
SECRET_KEY = os.environ.get("SECRET_KEY", "")
if len(SECRET_KEY.encode()) < 32:
    raise RuntimeError(
        "Configure a random SECRET_KEY of at least 32 bytes before startup."
    )
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "60"))
if not 1 <= ACCESS_TOKEN_EXPIRE_MINUTES <= 1440:
    raise RuntimeError("Token lifetime must be 1–1440 minutes.")
pwd_context = CryptContext(
    schemes=["pbkdf2_sha256", "bcrypt"],
    deprecated="auto",
    pbkdf2_sha256__default_rounds=600000,
)
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")
router = APIRouter(tags=["Session"])
mfa_map = {
    str(int(k)): v for k, v in json.loads(os.getenv("GV_ADMIN_TOTP_JSON", "{}")).items()
}
if mfa_map:
    import pyotp

    if len({s.upper().rstrip("=") for s in mfa_map.values()}) != len(mfa_map):
        raise RuntimeError(
            "Each administrator must have a different authenticator key."
        )
    for val in mfa_map.values():
        if len(val) < 32:
            raise RuntimeError(
                "Each administrator needs an individual 32+ character base32 key."
            )
        pyotp.TOTP(val).now()
otp_input = ContextVar("gv_otp", default="")


def normalized(value):
    return unicodedata.normalize("NFC", value)


blocked = set()
for root in (
    "password",
    "administrator",
    "iloveyou",
    "letmein",
    "welcome",
    "qwerty",
    "gvcosmetics",
    "gv cosmetics",
    "1234567890",
    "abcdefghij",
    "admin",
    "passphrase",
):
    for suffix in (
        "",
        "123",
        "1234",
        "12345",
        "123456",
        "1234567",
        "12345678",
        "123456789",
        "1234567890",
        "2026",
        "2026!",
        "!",
        "@123",
        root,
        root + "123",
    ):
        blocked.add(root + suffix)
blocked.update(
    [
        "123456789012345",
        "1234567890123456",
        "qwertyuiopasdfgh",
        "correct horse battery staple",
        "this is a password",
        "thisismypassword",
        "abcdefghijklmnop",
        "passwordpassword!",
    ]
)
if os.getenv("GV_PASSWORD_BLOCKLIST"):
    with Path(os.environ["GV_PASSWORD_BLOCKLIST"]).open(encoding="utf-8") as file:
        blocked.update(normalized(v.rstrip("\r\n")).casefold() for v in file)


def validate_password_strength(password: str) -> None:
    s = normalized(password)
    if not 15 <= len(s) <= 128:
        raise HTTPException(400, "Use a passphrase of 15 to 128 characters.")
    if s.casefold() in blocked or len(set(s)) == 1:
        raise HTTPException(
            400, "This password is too common. Choose a longer, unique passphrase."
        )


def hash_password(password: str) -> str:
    # This helper also hashes verification codes. Password policy is enforced at password entry points.
    return pwd_context.hash(normalized(password))


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return pwd_context.verify(
            plain if hashed.startswith("$2") else normalized(plain), hashed
        )
    except (ValueError, TypeError):
        return False


def tick(scope, limit, window):
    with engine.begin() as conn:
        attempts = conn.execute(
            text("""INSERT INTO gv_login_windows(scope,started_at,attempts) VALUES(:scope,now(),1)
        ON CONFLICT(scope) DO UPDATE SET
        attempts=CASE WHEN gv_login_windows.started_at<=now()-:seconds*interval '1 second' THEN 1 ELSE gv_login_windows.attempts+1 END,
        started_at=CASE WHEN gv_login_windows.started_at<=now()-:seconds*interval '1 second' THEN now() ELSE gv_login_windows.started_at END
        RETURNING attempts"""),
            dict(scope=scope, seconds=window),
        ).scalar_one()
        if secrets.randbelow(100) == 0:
            conn.execute(text("DELETE FROM gv_invalid_tokens WHERE expires_at<now()"))
            conn.execute(
                text(
                    "DELETE FROM gv_login_windows WHERE started_at<now()-interval '1 day'"
                )
            )
    if attempts > limit:
        raise HTTPException(
            429,
            "Too many attempts. Please wait and try again.",
            headers={"Retry-After": str(window)},
        )


async def guard(request: Request):
    if request.method != "POST":
        return
    path = request.url.path.rstrip("/").rsplit("/", 1)[-1]
    if path not in {
        "login",
        "forgot-password",
        "reset-password",
        "change-password",
        "register",
        "start",
        "confirm",
        "resend",
    }:
        return
    ip = request.client.host if request.client else "unknown"
    await run_in_threadpool(tick, "ip:" + path + ":" + ip, 60, 300)
    try:
        data = await request.form() if path == "login" else await request.json()
        if not hasattr(data, "get"):
            raise ValueError()
    except (ValueError, UnicodeError):
        raise HTTPException(400, "Invalid request body.")
    if path == "login":
        otp_input.set(str(data.get("otp", "")).strip())
    who = (
        str(data.get("username" if path == "login" else "email", ""))
        .strip()
        .casefold()[:320]
    )
    if who:
        await run_in_threadpool(
            tick, "account:" + path + ":" + who, 10 if path == "login" else 6, 300
        )
    if path in {"register", "start", "reset-password", "change-password"}:
        v = data.get(
            "new_password"
            if path in {"reset-password", "change-password"}
            else "password"
        )
        if not isinstance(v, str):
            raise HTTPException(400, "Enter a password.")
        validate_password_strength(v)


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    claims = dict(data)
    uid = str(data["sub"])
    if uid in mfa_map:
        step = int(time.time()) // 30
        if not pyotp.TOTP(mfa_map[uid]).verify(otp_input.get(), for_time=step * 30):
            raise HTTPException(
                401, "Enter the current code from your authenticator app."
            )
        tick("otp:" + uid + ":" + str(step), 1, 90)
        claims["otp"] = True
    ttl = (
        expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    ).total_seconds()
    now = time.time()
    claims.update(
        sub=uid,
        exp=int(now + ttl),
        iat=int(now),
        issued=now,
        jti=secrets.token_urlsafe(24),
    )
    return jwt.encode(claims, SECRET_KEY, algorithm=ALGORITHM)


def get_current_user(
    token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)
) -> models.User:
    denied = HTTPException(
        401, "Please sign in again.", headers={"WWW-Authenticate": "Bearer"}
    )
    try:
        claims = jwt.decode(
            token, SECRET_KEY, algorithms=[ALGORITHM], options={"require_exp": True}
        )
        uid = int(claims["sub"])
        jti = claims["jti"]
        issued = float(claims["issued"])
        if str(uid) in mfa_map and claims.get("otp") is not True:
            raise denied
    except (JWTError, KeyError, TypeError, ValueError):
        raise denied
    if db.execute(
        text("""SELECT EXISTS (SELECT FROM gv_invalid_tokens WHERE jti=:j)
        OR EXISTS(SELECT FROM gv_password_changes WHERE user_id=:u AND changed_at>=to_timestamp(:t))"""),
        dict(j=jti, u=uid, t=issued),
    ).scalar_one():
        raise denied
    user = db.get(models.User, uid)
    if not user:
        raise denied
    db.info.update(gv_actor=uid, gv_jti=jti, gv_exp=claims["exp"])
    return user


def get_current_admin(user: models.User = Depends(get_current_user)) -> models.User:
    if user.role != models.Role.admin:
        raise HTTPException(403, "Admin access required")
    return user


@router.post("/auth/logout")
def logout(
    user: models.User = Depends(get_current_user), db: Session = Depends(get_db)
):
    db.execute(
        text(
            "INSERT INTO gv_invalid_tokens VALUES(:j,to_timestamp(:exp)) ON CONFLICT DO NOTHING"
        ),
        dict(j=db.info["gv_jti"], exp=db.info["gv_exp"]),
    )
    db.commit()
    return {"ok": True}
