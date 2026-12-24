import os
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError

SECRET_KEY = os.getenv("TASKORA_SECRET_KEY", "dev-change-me-in-production-taskora-secret")
ALGORITHM = "HS256"
SESSION_COOKIE = "taskora_session"
CSRF_COOKIE = "taskora_csrf"

password_hash = PasswordHash.recommended()  # Argon2id

def hash_password(plain: str) -> str:
    return password_hash.hash(plain)

def verify_password(plain: str, hashed: str) -> bool:
    try:
        return password_hash.verify(plain, hashed)
    except UnknownHashError:  # e.g. an old SHA-256 hash from early testing
        return False

def create_session_token(user_id: int, role: str, days: int = 7) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "role": role,
        "iat": now,
        "exp": now + timedelta(days=days),
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)

def read_session_token(token: str) -> int | None:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        return None

def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)