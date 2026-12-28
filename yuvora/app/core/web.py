"""Helpers shared by every page: who is logged in, CSRF, static asset hashing, rendering and notifications."""

import hashlib
import secrets
import threading
from datetime import date
from pathlib import Path

from app.core.database import get_db
from app.core.models import Notification, User
from app.core.security import CSRF_COOKIE, SECURE_COOKIES, SESSION_COOKIE, new_csrf_token, read_session_payload
from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session

BASE_DIR = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

_asset_lock = threading.Lock()
_asset_hashes: dict[str, str] = {}


def asset_url(path: str) -> str:
    """Return a cache-busted /static/<path>?v=<8-char sha256> URL for files under yuvora/static/."""
    rel = path.replace("\\", "/").lstrip("/")
    if not rel or ".." in Path(rel).parts:
        return f"/static/{rel}"
    with _asset_lock:
        digest = _asset_hashes.get(rel)
    if digest is None:
        target = (STATIC_DIR / rel).resolve()
        static_root = STATIC_DIR.resolve()
        try:
            target.relative_to(static_root)
        except ValueError:
            return f"/static/{rel}"
        if not target.is_file():
            return f"/static/{rel}"
        digest = hashlib.sha256(target.read_bytes()).hexdigest()[:8]
        with _asset_lock:
            _asset_hashes[rel] = digest
    return f"/static/{rel}?v={digest}"


def clear_asset_cache() -> None:
    with _asset_lock:
        _asset_hashes.clear()


CATEGORIES = {
    "Data Entry": ("data entry", "excel", "sheet", "rows", "cleanup", "clean up"),
    "Research": ("research", "survey", "audit", "compare"),
    "Graphic Design": ("design", "poster", "flyer", "logo", "canva", "cards"),
    "Social Media": ("social", "instagram", "hashtag"),
    "Presentation Design": ("presentation", "pitch deck", "slides"),
    "Video Editing": ("video", "reel"),
    "Marketing": ("marketing", "outreach", "promote"),
    "Writing": ("write", "writing", "blurb", "content", "copy"),
    "AI Assistance": ("prompt", "chatbot"),
    "Business Operations": ("operations", "vendor", "follow-up"),
}
CATEGORY_LIST = list(CATEGORIES) + ["Other"]


def rupees(paise: int) -> str:
    return f"₹{paise // 100:,}" if paise % 100 == 0 else f"₹{paise / 100:,.2f}"


def _parse_category_line(description: str) -> tuple[str | None, str]:
    """Return (explicit_category, custom_category) parsed from a 'Category: ...' line."""
    for line in description.splitlines():
        if line.startswith("Category: "):
            raw = line[10:].strip()
            if raw in CATEGORIES:
                return raw, ""
            if raw == "Other":
                return "Other", ""
            for sep in (" — ", " - ", "—", "-"):
                prefix = f"Other{sep}"
                if raw.startswith(prefix):
                    return "Other", raw[len(prefix):].strip()[:40]
    return None, ""


def category(task) -> str:
    """Read the category typed into the description, or guess it from keywords."""
    explicit, _ = _parse_category_line(task.description)
    if explicit is not None:
        return explicit
    title, text = task.title.lower(), task.description.lower()
    for source in (title, text):
        for name, words in CATEGORIES.items():
            if any(w in source for w in words):
                return name
    return "Other"


templates.env.filters["rupees"] = rupees
templates.env.globals["asset_url"] = asset_url
templates.env.globals["category"] = category
templates.env.globals["CATEGORY_LIST"] = CATEGORY_LIST
templates.env.globals["STATUS"] = {
    "open": "Open", "assigned": "In progress", "submitted": "In review",
    "completed": "Completed", "finalized": "Finalized", "cancelled": "Cancelled",
}
PAYMENT_METHODS = {
    "upi": "UPI",
    "bank_transfer": "Bank transfer (NEFT / IMPS)",
    "cash": "Cash on-site",
    "other": "Other (agree directly)",
}
templates.env.globals["PAYMENT_METHODS"] = PAYMENT_METHODS


def current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    parsed = read_session_payload(request.cookies.get(SESSION_COOKIE) or "")
    if not parsed:
        return None
    uid, tv = parsed
    user = db.get(User, uid)
    if not user or int(getattr(user, "token_version", 1) or 1) != tv:
        return None
    return user


def require_user(user: User | None = Depends(current_user)) -> User:
    if not user:
        raise HTTPException(status_code=401, detail="Please log in to continue")
    return user


def require_admin(user: User = Depends(require_user)) -> User:
    need_role(user, "admin")
    return user


def need_role(user: User | None, role: str) -> None:
    if not user:
        raise HTTPException(status_code=401, detail="Please log in to continue")
    if user.role != role:
        raise HTTPException(status_code=403, detail=f"Only a {role} account can do this")


def check_csrf(request: Request, csrf_token: str) -> None:
    cookie = request.cookies.get(CSRF_COOKIE)
    if not cookie or not secrets.compare_digest(cookie.encode(), (csrf_token or "").encode()):
        raise HTTPException(status_code=403, detail="This page expired. Go back, refresh and try again.")


def page(request: Request, name: str, status_code: int = 200, **context):
    csrf = request.cookies.get(CSRF_COOKIE) or new_csrf_token()
    user = context.get("current_user")
    unread = 0
    if user:
        db = context.get("db")
        if db is not None:
            unread = db.scalar(select(func.count()).select_from(Notification)
                               .where(Notification.user_id == user.id, Notification.is_read.is_(False)))
    context.pop("db", None)
    resp = templates.TemplateResponse(request=request, name=name, status_code=status_code,
                                      context={"csrf_token": csrf, "unread": unread, **context})
    resp.set_cookie(CSRF_COOKIE, csrf, httponly=True, samesite="lax", secure=SECURE_COOKIES)
    return resp


render = page


def go(url: str) -> RedirectResponse:
    return RedirectResponse(url=url, status_code=303)


def notify(db: Session, user_id: int, message: str) -> None:
    db.add(Notification(user_id=user_id, message=message[:300], is_read=False))


DETAIL_KEYS = ("Deliverables", "Skills", "Deadline", "Work mode", "Category")


def details(task) -> dict:
    """Split a description into its text and the extra lines saved with it."""
    body, extra = [], {}
    for line in task.description.splitlines():
        key, sep, value = line.partition(": ")
        if sep and key in DETAIL_KEYS:
            extra[key] = value.strip()
        else:
            body.append(line)
    days = None
    try:
        days = (date.fromisoformat(extra.get("Deadline", "")) - date.today()).days
    except ValueError:
        pass
    due = None
    if days is not None:
        due = "Past deadline" if days < 0 else "Due today" if days == 0 else "Due tomorrow" if days == 1 else f"{days} days left"
    explicit_cat, custom_cat = _parse_category_line(task.description)
    matched_cat = explicit_cat if explicit_cat is not None else category(task)
    category_display = f"Other — {custom_cat}" if matched_cat == "Other" and custom_cat else matched_cat
    return {
        "body": "\n".join(body).strip(),
        "skills": [s.strip() for s in extra.get("Skills", "").split(",") if s.strip()],
        "deliverables": extra.get("Deliverables", ""),
        "deadline": extra.get("Deadline", ""),
        "mode": extra.get("Work mode", ""),
        "days": days,
        "due": due,
        "category_display": category_display,
        "custom_category": custom_cat,
    }


def matched_skills(task, skills_text: str | None) -> list[str]:
    """Which of a student's skills the task mentions."""
    text = f"{task.title} {task.description}".lower()
    return [s.strip() for s in (skills_text or "").split(",") if s.strip() and s.strip().lower() in text]


templates.env.globals["details"] = details
templates.env.globals["matched_skills"] = matched_skills
