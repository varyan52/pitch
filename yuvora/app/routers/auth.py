"""Account creation and Google sign-in."""

import os
import re
import secrets
import warnings
from datetime import UTC, datetime

try:
    from authlib.deprecate import AuthlibDeprecationWarning
except ImportError:
    AuthlibDeprecationWarning = DeprecationWarning

warnings.filterwarnings(
    "ignore",
    message=r".*httpx module is deprecated.*",
    category=AuthlibDeprecationWarning,
    module=r"authlib\.integrations\.httpx_client",
)

from app.core.database import get_db  # noqa: E402
from app.core.models import GoogleIdentity, User  # noqa: E402
from app.core.ratelimit import rate_limit  # noqa: E402
from app.core.security import (  # noqa: E402
    IS_PRODUCTION,
    SECURE_COOKIES,
    SESSION_COOKIE,
    create_session_token,
    hash_password,
    session_max_age,
    validate_password_strength,
    verify_password,
)
from app.core.web import check_csrf, current_user, go  # noqa: E402
from app.core.web import page as render  # noqa: E402
from app.services.leaderboard import invalidate_leaderboard_cache  # noqa: E402
from authlib.integrations.starlette_client import OAuth, OAuthError  # noqa: E402
from fastapi import APIRouter, Depends, Form, HTTPException, Request  # noqa: E402
from fastapi.responses import HTMLResponse, RedirectResponse  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

router = APIRouter()

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
GOOGLE_ENABLED = bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)

# "admin" is deliberately missing: nobody can sign themselves up as an admin.
SIGNUP_ROLES = ("student", "business")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

oauth = OAuth()
oauth.register(
    name="google",
    client_id=GOOGLE_CLIENT_ID,
    client_secret=GOOGLE_CLIENT_SECRET,
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile"},
)


def page(request: Request, name: str, status_code: int = 200, **context):
    return render(request, name, status_code, google_enabled=GOOGLE_ENABLED, **context)


def start_session(user: User) -> RedirectResponse:
    """Log the user in by setting the session cookie, then go home."""
    max_age = session_max_age(user.role)
    tv = int(getattr(user, "token_version", 1) or 1)
    resp = RedirectResponse(url="/dashboard", status_code=303)
    resp.set_cookie(
        SESSION_COOKIE,
        create_session_token(user.id, user.role, token_version=tv, max_age_seconds=max_age),
        httponly=True,
        samesite="lax",
        secure=SECURE_COOKIES,
        max_age=max_age,
    )
    return resp


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


# ---------- Sign up with email + password ----------

@router.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request):
    return page(request, "auth/signup.html", form={}, accept_terms=False)


@router.post("/signup")
def signup_submit(
    request: Request,
    name: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
    confirm_password: str = Form(""),
    role: str = Form(""),
    accept_terms: str = Form(""),
    csrf_token: str = Form(""),
    db: Session = Depends(get_db),
):
    rate_limit(request, "signup_ip", 8, 60)
    check_csrf(request, csrf_token)
    name = name.strip()
    email = email.strip().lower()
    accepted_terms = accept_terms.strip().lower() in {"1", "true", "on", "yes"}

    def fail(message: str, status_code: int = 400):
        form = {"name": name, "email": email, "role": role, "accept_terms": accepted_terms}
        return page(
            request,
            "auth/signup.html",
            status_code,
            error=message,
            form=form,
            accept_terms=accepted_terms,
        )

    if role not in SIGNUP_ROLES:
        return fail("Choose Student or Business.")
    if not 2 <= len(name) <= 120:
        return fail("Name must be 2 to 120 characters.")
    if len(email) > 255 or not EMAIL_RE.match(email):
        return fail("Enter a valid email address.")
    if password_error := validate_password_strength(password):
        return fail(password_error)
    if password != confirm_password:
        return fail("The two passwords do not match.")
    if not accepted_terms:
        return fail("Please accept the Terms of Service and Privacy Policy to create an account.")

    user = User(
        role=role,
        name=name,
        email=email,
        password_hash=hash_password(password),
        terms_accepted_at=_utc_now(),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return fail("That email is already registered. Please log in.", 409)
    invalidate_leaderboard_cache()
    return start_session(user)


# ---------- Sign in with Google ----------

def require_google() -> None:
    if not GOOGLE_ENABLED:
        raise HTTPException(status_code=503, detail="Google sign-in is not configured")


@router.get("/auth/google/login")
async def google_login(request: Request):
    require_google()
    redirect_uri = str(request.url_for("google_callback"))
    return await oauth.google.authorize_redirect(request, redirect_uri, prompt="select_account")


@router.get("/auth/google/callback", name="google_callback")
async def google_callback(request: Request, db: Session = Depends(get_db)):
    require_google()
    try:
        # Checks the "state" value and verifies Google's signed ID token.
        token = await oauth.google.authorize_access_token(request)
    except OAuthError:
        return page(request, "auth/login.html", 400, error="Google sign-in failed. Please try again.")

    info = token.get("userinfo") or {}
    sub = info.get("sub")
    email = (info.get("email") or "").strip().lower()
    email_verified = info.get("email_verified")
    if not sub or not email or not (email_verified is True or str(email_verified).lower() == "true"):
        return page(request, "auth/login.html", 400, error="Google did not confirm your email address.")

    # 1. This Google account has logged in here before.
    identity = db.get(GoogleIdentity, sub)
    if identity:
        linked_user = db.get(User, identity.user_id)
        if linked_user:
            return start_session(linked_user)
        db.delete(identity)
        db.commit()

    # 2. New Google account: remember it (in a signed cookie) and ask one more thing.
    name = (info.get("name") or email.split("@")[0]).strip()[:120]
    request.session["google"] = {"sub": sub, "email": email, "name": name}
    return RedirectResponse(url="/auth/google/finish", status_code=303)


def finish_page(request: Request, db: Session, status_code: int = 200, error: str | None = None):
    pending = request.session.get("google")
    if not pending:
        return RedirectResponse(url="/login", status_code=303)
    existing = db.scalar(select(User).where(User.email == pending["email"]))
    return page(request, "auth/google_finish.html", status_code,
                pending=pending, existing=existing is not None, error=error)


@router.get("/auth/google/finish", response_class=HTMLResponse)
def google_finish_page(request: Request, db: Session = Depends(get_db)):
    return finish_page(request, db)


@router.post("/auth/google/finish")
def google_finish_submit(
    request: Request,
    role: str = Form(""),
    password: str = Form(""),
    csrf_token: str = Form(""),
    db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)
    pending = request.session.get("google")
    if not pending:
        return RedirectResponse(url="/login", status_code=303)

    user = db.scalar(select(User).where(User.email == pending["email"]))
    is_new_user = user is None
    if user:
        # An account with this email already exists. Ask for its password before
        # linking, because sign-up does not yet verify who owns an email.
        if not verify_password(password, user.password_hash):
            return finish_page(request, db, 401, "Wrong password.")
    else:
        if role not in SIGNUP_ROLES:
            return finish_page(request, db, 400, "Choose Student or Business.")
        # Google users have no password here, so store a random one nobody knows.
        user = User(
            role=role,
            name=pending["name"],
            email=pending["email"],
            password_hash=hash_password(secrets.token_urlsafe(32)),
            terms_accepted_at=_utc_now(),
        )
        db.add(user)

    try:
        db.flush()  # gives a new user its id
        db.add(GoogleIdentity(google_sub=pending["sub"], user_id=user.id))
        db.commit()
    except IntegrityError:
        db.rollback()
        return finish_page(request, db, 409, "Could not link this account. Please try again.")

    if is_new_user:
        invalidate_leaderboard_cache()
    request.session.pop("google", None)
    return start_session(user)


# ---------- Log in / out with email + password ----------

@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, db: Session = Depends(get_db)):
    demos: list[tuple[str, str]] = []
    if not IS_PRODUCTION:
        known = [
            ("Student", "ananya@sample.yuvora.test"),
            ("Business", "freshbasket@sample.yuvora.test"),
            ("Admin", "admin@yuvora.local"),
        ]
        there = set(db.scalars(select(User.email).where(User.email.in_([e for _, e in known]))))
        demos = [(r, e) for r, e in known if e in there]
    return page(request, "auth/login.html", demos=demos)


@router.post("/login")
def login_submit(
    request: Request,
    email: str = Form(""),
    password: str = Form(""),
    csrf_token: str = Form(""),
    db: Session = Depends(get_db),
):
    norm_email = email.strip().lower()
    rate_limit(request, "login_ip", 15, 60)
    if norm_email:
        rate_limit(request, "login_email", 8, 60, subject=norm_email)
    check_csrf(request, csrf_token)
    user = db.scalar(select(User).where(User.email == norm_email))
    if not user or not verify_password(password, user.password_hash):
        return page(request, "auth/login.html", 401, error="Invalid email or password")
    return start_session(user)


@router.post("/logout")
def logout(
    request: Request,
    csrf_token: str = Form(""),
    db: Session = Depends(get_db),
    user: User | None = Depends(current_user),
):
    check_csrf(request, csrf_token)
    if user is not None:
        user.token_version = int(getattr(user, "token_version", 1) or 1) + 1
        db.commit()
    resp = go("/login")
    resp.delete_cookie(SESSION_COOKIE, httponly=True, samesite="lax", secure=SECURE_COOKIES)
    return resp
