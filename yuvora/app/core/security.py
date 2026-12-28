import os
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jwt
from dotenv import load_dotenv
from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError

_BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(_BASE_DIR / ".env", override=False)
load_dotenv(_BASE_DIR.parent / ".env", override=False)

_DEV_SECRET = "dev-change-me-in-production-yuvora-secret"
_LEGACY_DEV_SECRET = "dev-change-me-in-production-taskora-secret"
_db_env = os.getenv("DATABASE_URL", "").strip().lower()
IS_PRODUCTION = (
    os.getenv("ENV", "").strip().lower() == "production"
    or bool(os.getenv("RENDER"))
    or _db_env.startswith(("postgres://", "postgresql"))
)
_raw_secret = (
    os.getenv("YUVORA_SECRET_KEY", "").strip()
    or os.getenv("TASKORA_SECRET_KEY", "").strip()
)
if IS_PRODUCTION and (
    not _raw_secret
    or _raw_secret in (_DEV_SECRET, _LEGACY_DEV_SECRET)
    or len(_raw_secret) < 32
):
    raise RuntimeError(
        "YUVORA_SECRET_KEY must be set to a random value of at least 32 characters in production."
    )
SECRET_KEY = _raw_secret or _DEV_SECRET
SECURE_COOKIES = os.getenv("COOKIE_SECURE", "1" if IS_PRODUCTION else "0").strip().lower() in (
    "1",
    "true",
    "yes",
)
ALGORITHM = "HS256"
SESSION_COOKIE = "yuvora_session"
CSRF_COOKIE = "yuvora_csrf"

password_hash = PasswordHash.recommended()  # Argon2id


def validate_password_strength(password: str) -> str | None:
    if not 8 <= len(password) <= 128:
        return "Password must be 8 to 128 characters."
    missing = []
    if not any("A" <= ch <= "Z" for ch in password):
        missing.append("an uppercase letter")
    if not any("a" <= ch <= "z" for ch in password):
        missing.append("a lowercase letter")
    if not any("0" <= ch <= "9" for ch in password):
        missing.append("a number")
    if missing:
        if len(missing) == 1:
            detail = missing[0]
        elif len(missing) == 2:
            detail = f"{missing[0]} and {missing[1]}"
        else:
            detail = f"{missing[0]}, {missing[1]}, and {missing[2]}"
        return f"Password must include at least {detail}."
    return None


def hash_password(plain: str) -> str:
    return password_hash.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return password_hash.verify(plain, hashed)
    except UnknownHashError:  # e.g. an old SHA-256 hash from early testing
        return False


def session_max_age(role: str) -> int:
    return 12 * 3600 if role == "admin" else 7 * 86400


def create_session_token(
    user_id: int,
    role: str,
    days: int = 7,
    token_version: int = 1,
    max_age_seconds: int | None = None,
) -> str:
    now = datetime.now(UTC)
    ttl = timedelta(seconds=max_age_seconds) if max_age_seconds is not None else timedelta(days=days)
    payload = {
        "sub": str(user_id),
        "role": role,
        "tv": int(token_version),
        "iat": now,
        "exp": now + ttl,
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def read_session_payload(token: str) -> tuple[int, int] | None:
    if not token:
        return None
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return int(payload["sub"]), int(payload.get("tv", 1))
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        return None


def read_session_token(token: str) -> int | None:
    parsed = read_session_payload(token)
    return parsed[0] if parsed is not None else None


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)
