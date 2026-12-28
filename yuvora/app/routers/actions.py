"""Everything a form button does to a task. Each route checks the user, the CSRF token and the task state."""

import hashlib
import hmac
import json
import math
import os
import re
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.core import security
from app.core.database import IS_SQLITE, get_db
from app.core.models import (
    AdminAuditLog,
    Application,
    BusinessProfile,
    Dispute,
    Payment,
    StudentProfile,
    Submission,
    Task,
    TaskOTP,
    User,
)
from app.core.ratelimit import rate_limit
from app.core.web import CATEGORIES, check_csrf, go, need_role, notify, require_user
from app.routers import payments as pay_mod
from app.services import geo, moderation
from app.services.ai_assistant import verify_student_id
from app.services.leaderboard import invalidate_leaderboard_cache
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

router = APIRouter()
OTP_MAX_ATTEMPTS = 5
MAX_ID_FILE_BYTES = 3 * 1024 * 1024
DISPUTE_REASON_CATEGORIES = (
    "non_delivery",
    "quality_mismatch",
    "no_show",
    "business_ghosting",
    "safety_conduct",
    "other",
)


def _detect_id_file_mime(data: bytes) -> str | None:
    """Validate uploaded ID file by magic bytes (JPEG, PNG, WebP, or PDF)."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    return None


def _sanitize_id_filename(filename: str | None) -> str:
    base = Path(filename or "").name.strip()
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return cleaned[:80] or "college_id"


def _apply_ai_id_result(profile: StudentProfile, result: dict, checked_at: datetime) -> None:
    status_val = str(result.get("status") or "needs_review").strip().lower()
    if status_val not in ("likely_valid", "needs_review", "suspicious"):
        status_val = "needs_review"
    try:
        conf_val = max(0, min(100, int(result.get("confidence", 0))))
    except (TypeError, ValueError):
        conf_val = 0
    notes_val = str(result.get("summary") or "").strip()[:1000]
    profile.ai_id_status = status_val
    profile.ai_id_confidence = conf_val
    profile.ai_id_notes = notes_val
    profile.ai_id_checked_at = checked_at


def get_otp_ttl_minutes() -> int:
    raw = os.getenv("OTP_TTL_MINUTES", "60").strip()
    try:
        minutes = int(raw)
    except ValueError:
        minutes = 60
    return max(1, min(1440, minutes))


def utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def hash_otp(task_id: int, student_id: int, otp: str) -> str:
    msg = f"{task_id}:{student_id}:{otp}".encode("utf-8")
    return hmac.new(security.SECRET_KEY.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def generate_otp_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def wants_json(request: Request) -> bool:
    accept = request.headers.get("accept", "").lower()
    ctype = request.headers.get("content-type", "").lower()
    return "application/json" in accept or ctype.startswith("application/json")


async def read_payload(request: Request) -> dict:
    ctype = request.headers.get("content-type", "").lower()
    if ctype.startswith("application/json"):
        raw = await request.body()
        if not raw or not raw.strip():
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            bad("Invalid JSON body.")
        if not isinstance(data, dict):
            bad("JSON body must be an object.")
        return data
    form = await request.form()
    return dict(form)


def bad(message: str, code: int = 400):
    raise HTTPException(status_code=code, detail=message)


def _parse_optional_coord(raw, label: str, low: float, high: float) -> float | None:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if isinstance(raw, bool):
        bad(f"Invalid {label}.")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        bad(f"Invalid {label}.")
    if not math.isfinite(value) or not (low <= value <= high):
        bad(f"{label} must be between {low:g} and {high:g}.")
    return value


def _safe_next(raw_next, user: User) -> str:
    default = "/talent" if user.role == "business" else "/explore"
    if not isinstance(raw_next, str):
        return default
    candidate = raw_next.strip()
    if (
        not candidate
        or not candidate.startswith("/")
        or candidate.startswith("//")
        or "\\" in candidate
        or "\r" in candidate
        or "\n" in candidate
    ):
        return default
    return candidate


@router.post("/location/update")
async def update_location(
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    payload = await read_payload(request)
    is_json = wants_json(request)
    csrf_token = str(payload.get("csrf_token") or request.headers.get("x-csrf-token") or "")
    check_csrf(request, csrf_token)
    rate_limit(request, "loc_update", 30, 60, subject=str(user.id))

    lat_val = _parse_optional_coord(payload.get("lat"), "latitude", -90.0, 90.0)
    lng_val = _parse_optional_coord(payload.get("lng"), "longitude", -180.0, 180.0)
    if (lat_val is None) != (lng_val is None):
        bad("Provide both latitude and longitude, or neither.")

    place = str(payload.get("place") or "").strip()[:120]
    city = str(payload.get("city") or "").strip()[:100]
    pincode = str(payload.get("pincode") or "").strip()[:12]
    raw_source = str(payload.get("source") or "").strip().lower()
    if raw_source and raw_source not in ("gps", "manual", "campus"):
        bad("Invalid location source.")

    if lat_val is None and lng_val is None:
        allow_campuses = user.role != "business"
        preset = None
        for candidate in (place, city, pincode):
            if candidate:
                preset = geo.resolve_location_preset(candidate, allow_campuses=allow_campuses)
                if preset:
                    break
        if not preset:
            bad("Could not recognize that location. Choose a city/campus preset or use GPS.")
        lat_val = float(preset["lat"])
        lng_val = float(preset["lng"])
        city = city or str(preset.get("city") or "")[:100]
        pincode = pincode or str(preset.get("pincode") or "")[:12]
        label = str(preset.get("label") or city or place or pincode)[:120]
        source = raw_source or str(preset.get("source") or "manual")
    else:
        source = raw_source or "gps"
        label = (place or city or pincode)[:120]

    if user.role == "student":
        lat_val = geo.round_coord(lat_val, 2)
        lng_val = geo.round_coord(lng_val, 2)

    if not label:
        if source == "gps":
            nearest_city = None
            nearest_dist = None
            for preset in geo.CITY_PRESETS.values():
                dist = geo.haversine_km(lat_val, lng_val, preset["lat"], preset["lng"])
                if nearest_dist is None or dist < nearest_dist:
                    nearest_dist = dist
                    nearest_city = preset.get("city") or preset.get("label")
            if nearest_city and nearest_dist is not None and nearest_dist <= 35.0:
                label = str(nearest_city)[:120]
            else:
                label = f"GPS ({lat_val:.2f}, {lng_val:.2f})"
        else:
            label = "your location"

    now = utc_now()
    if user.role == "student":
        profile = db.get(StudentProfile, user.id)
        if profile:
            profile.lat = lat_val
            profile.lng = lng_val
            profile.location_source = source
            profile.location_updated_at = now
            if city:
                profile.city = city
            if pincode:
                profile.pincode = pincode
            db.commit()
            if city:
                invalidate_leaderboard_cache()
    elif user.role == "business":
        profile = db.get(BusinessProfile, user.id)
        if profile:
            profile.lat = lat_val
            profile.lng = lng_val
            profile.location_source = source
            profile.location_updated_at = now
            db.commit()

    request.session["loc"] = {
        "lat": lat_val,
        "lng": lng_val,
        "label": label,
        "city": city or None,
        "source": source,
    }

    if is_json:
        return {
            "ok": True,
            "lat": lat_val,
            "lng": lng_val,
            "label": label,
            "source": source,
        }
    return go(_safe_next(payload.get("next"), user))


@router.post("/location/clear")
async def clear_location(
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    payload = await read_payload(request)
    is_json = wants_json(request)
    csrf_token = str(payload.get("csrf_token") or request.headers.get("x-csrf-token") or "")
    check_csrf(request, csrf_token)

    if user.role == "student":
        profile = db.get(StudentProfile, user.id)
        if profile:
            profile.lat = None
            profile.lng = None
            profile.location_source = None
            profile.location_updated_at = None
            db.commit()
    elif user.role == "business":
        profile = db.get(BusinessProfile, user.id)
        if profile:
            profile.lat = None
            profile.lng = None
            profile.location_source = None
            profile.location_updated_at = None
            db.commit()

    request.session.pop("loc", None)

    if is_json:
        return {"ok": True, "cleared": True}
    return go(_safe_next(payload.get("next"), user))


@router.post("/students/id-check")
async def student_ai_id_check(
    request: Request,
    id_file: UploadFile | None = File(None),
    csrf_token: str = Form(""),
    x_csrf_token: str = Header(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    need_role(user, "student")
    check_csrf(request, csrf_token or x_csrf_token)
    rate_limit(request, "student_id_check", 10, 60, subject=str(user.id))

    profile = db.get(StudentProfile, user.id)
    if not profile:
        bad("Save your student profile first before running an AI ID check.", 400)

    file_bytes: bytes | None = None
    detected_mime: str | None = None
    uploaded_filename: str | None = None

    if id_file is not None and (id_file.filename or "").strip():
        raw_bytes = await id_file.read(MAX_ID_FILE_BYTES + 1)
        await id_file.close()
        if len(raw_bytes) > MAX_ID_FILE_BYTES:
            bad("ID file must be 3 MB or smaller.", 400)
        if not raw_bytes:
            bad("Uploaded ID file is empty.", 400)
        detected_mime = _detect_id_file_mime(raw_bytes)
        if not detected_mime:
            bad("Please upload a valid JPEG, PNG, WebP, or PDF college ID file.", 400)
        file_bytes = raw_bytes
        uploaded_filename = _sanitize_id_filename(id_file.filename)

    if file_bytes is None and not (profile.id_proof_url or "").strip():
        bad("Upload a college ID photo/PDF or add an ID proof link in your profile first.", 400)

    result = verify_student_id(
        student_name=user.name,
        college_name=profile.college_name,
        graduation_year=profile.graduation_year,
        city=profile.city or "",
        id_proof_url=profile.id_proof_url,
        file_bytes=file_bytes,
        mime_type=detected_mime,
    )
    now = utc_now()
    _apply_ai_id_result(profile, result, now)
    if file_bytes is not None and not (profile.id_proof_url or "").strip():
        profile.id_proof_url = f"uploaded://{uploaded_filename}"
    db.commit()

    if wants_json(request):
        return {"ok": True, "result": result}
    return go("/dashboard?tab=profile&saved=ai_id_checked")


@router.post("/admin/students/{student_id}/ai-verify")
async def admin_ai_verify_student(
    request: Request,
    student_id: int,
    csrf_token: str = Form(""),
    next: str = Form(""),
    x_csrf_token: str = Header(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    need_role(user, "admin")
    check_csrf(request, csrf_token or x_csrf_token)
    rate_limit(request, "admin_ai_verify", 20, 60, subject=str(user.id))

    student = db.get(User, student_id)
    profile = db.get(StudentProfile, student_id)
    if not student or student.role != "student" or not profile:
        bad("Student profile not found.", 404)

    result = verify_student_id(
        student_name=student.name,
        college_name=profile.college_name,
        graduation_year=profile.graduation_year,
        city=profile.city or "",
        id_proof_url=profile.id_proof_url,
    )
    now = utc_now()
    _apply_ai_id_result(profile, result, now)
    db.add(
        AdminAuditLog(
            admin_id=user.id,
            action="ai_id_precheck",
            target_type="student_profile",
            target_id=student_id,
        )
    )
    db.commit()

    if wants_json(request):
        return {"ok": True, "student_id": student_id, "result": result}
    candidate = next.strip()
    if (
        candidate
        and candidate.startswith("/")
        and not candidate.startswith("//")
        and "\\" not in candidate
        and "\r" not in candidate
        and "\n" not in candidate
    ):
        return go(candidate)
    return go("/dashboard?saved=ai_id_checked")


def get_task(db: Session, task_id: int) -> Task:
    return db.get(Task, task_id) or bad("Task not found", 404)


def own_task(db: Session, task_id: int, user: User) -> Task:
    task = get_task(db, task_id)
    if task.business_id != user.id:
        bad("Only the business that posted this task can do that", 403)
    return task


def applications(db: Session, task_id: int) -> list[Application]:
    return list(db.scalars(select(Application).where(Application.task_id == task_id)))


def _business_profile_complete(profile: BusinessProfile | None) -> bool:
    if not profile:
        return False
    return all(
        bool((getattr(profile, field, None) or "").strip())
        for field in ("legal_name", "address_line", "city", "state", "pincode", "contact_phone")
    )


@router.post("/tasks/new")
def create_task(
    request: Request,
    title: str = Form(""), description: str = Form(""), budget_rupees: float = Form(0),
    max_assignees: int = Form(1), category: str = Form(""), custom_category: str = Form(""),
    deliverables: str = Form(""), skills: str = Form(""), deadline: str = Form(""),
    work_mode: str = Form(""), location_label: str = Form(""), lat: str = Form(""),
    lng: str = Form(""), radius_km: str = Form(""),
    csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    need_role(user, "business")
    check_csrf(request, csrf_token)
    biz_profile = db.get(BusinessProfile, user.id)
    if not _business_profile_complete(biz_profile):
        bad("Complete your Business Profile (legal name, phone, and full address) in your dashboard before posting a task.")

    title, description = title.strip(), description.strip()
    if not 3 <= len(title) <= 160 or len(description) < 5:
        bad("Give the task a title (3 to 160 letters) and a short description.")
    if not 1 <= budget_rupees <= 500000:
        bad("Budget must be between ₹1 and ₹5,00,000.")
    if not 1 <= max_assignees <= 20:
        bad("Students needed must be between 1 and 20.")

    clean_cat = category.strip()
    clean_custom_cat = " ".join(custom_category.split())
    if clean_cat == "Other":
        if len(clean_custom_cat) > 40:
            bad("Custom category must be 40 characters or fewer.")
        category_value = f"Other — {clean_custom_cat}" if clean_custom_cat else "Other"
    elif clean_cat in CATEGORIES:
        category_value = clean_cat
    else:
        category_value = ""

    mod_err = moderation.check_content(
        title, description, deliverables, skills, clean_custom_cat, location_label
    )
    if mod_err:
        bad(mod_err)

    lat_val = _parse_optional_coord(lat, "latitude", -90.0, 90.0)
    lng_val = _parse_optional_coord(lng, "longitude", -180.0, 180.0)
    if (lat_val is None) != (lng_val is None):
        bad("Provide both latitude and longitude, or neither.")

    radius_val: int | None = None
    if radius_km.strip():
        try:
            radius_val = int(radius_km.strip())
        except ValueError:
            bad("Radius must be a whole number of kilometres.")
        if not 1 <= radius_val <= 500:
            bad("Radius must be between 1 and 500 km.")

    clean_label = location_label.strip()[:120] or None
    clean_mode = work_mode.strip()
    if clean_mode == "Remote":
        lat_val = None
        lng_val = None
        clean_label = None
        radius_val = None
    elif lat_val is None and lng_val is None and clean_mode in ("On-site", "Hybrid"):
        if biz_profile:
            if biz_profile.lat is not None and biz_profile.lng is not None:
                lat_val = biz_profile.lat
                lng_val = biz_profile.lng
            elif biz_profile.city or biz_profile.pincode:
                preset = (
                    geo.resolve_location_preset(biz_profile.city or "", allow_campuses=False)
                    or geo.resolve_location_preset(biz_profile.pincode or "", allow_campuses=False)
                )
                if preset:
                    lat_val = float(preset["lat"])
                    lng_val = float(preset["lng"])
            if not clean_label and biz_profile.city:
                clean_label = biz_profile.city.strip()[:120]
        if lat_val is None and clean_label:
            preset = geo.resolve_location_preset(clean_label, allow_campuses=False)
            if preset:
                lat_val = float(preset["lat"])
                lng_val = float(preset["lng"])

    # The extra details are kept inside the description, so no database change is needed.
    extras = [("Deliverables", deliverables), ("Skills", skills), ("Deadline", deadline),
              ("Work mode", work_mode), ("Category", category_value)]
    lines = "\n".join(f"{k}: {v.strip()}" for k, v in extras if v.strip())
    task = Task(
        business_id=user.id,
        title=title,
        description=f"{description}\n\n{lines}".strip(),
        budget_paise=round(budget_rupees * 100),
        max_assignees=max_assignees,
        status="open",
        lat=lat_val,
        lng=lng_val,
        location_label=clean_label,
        radius_km=radius_val,
    )
    db.add(task)
    db.commit()
    invalidate_leaderboard_cache()
    return go(f"/tasks/{task.id}/view?done=posted")


@router.post("/tasks/{task_id}/apply-form")
def apply(
    request: Request, task_id: int, pitch: str = Form(""), csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    need_role(user, "student")
    check_csrf(request, csrf_token)
    task = get_task(db, task_id)
    if task.status != "open" or task.match_unlocked:
        bad("This task is no longer open.")
    if len(pitch.strip()) < 3:
        bad("Write a short pitch first.")
    mod_err = moderation.check_content(pitch)
    if mod_err:
        bad(mod_err)
    db.add(Application(task_id=task_id, student_id=user.id, pitch=pitch.strip()[:2000]))
    notify(db, task.business_id, f"{user.name} applied to '{task.title}'")
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        bad("You have already applied to this task.", 409)
    return go(f"/tasks/{task_id}/view?done=applied")


@router.post("/tasks/{task_id}/applications/{app_id}/{decision}")
def decide_application(
    request: Request, task_id: int, app_id: int, decision: str, csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)
    task = own_task(db, task_id, user)
    if task.status != "open" or task.match_unlocked:
        bad("Applicants can only be chosen while the task is open.")
    others = applications(db, task_id)
    chosen = next((a for a in others if a.id == app_id), None) or bad("Application not found", 404)
    if decision not in ("accept", "shortlist", "reject") or chosen.status in ("accepted", "rejected"):
        bad("That application has already been decided.")
    chosen.status = {"accept": "accepted", "shortlist": "shortlisted", "reject": "rejected"}[decision]
    notify(db, chosen.student_id, f"Your application for '{task.title}' was {chosen.status}")
    if decision == "accept" and sum(a.status == "accepted" for a in others) >= task.max_assignees:
        task.status = "assigned"
        for a in others:
            if a.status in ("applied", "shortlisted"):
                a.status = "rejected"
                notify(db, a.student_id, f"'{task.title}' is now filled")
    db.commit()
    if decision == "accept":
        invalidate_leaderboard_cache()
    return go(f"/tasks/{task_id}/view?done={chosen.status}")


@router.post("/tasks/{task_id}/submit-form")
def submit_work(
    request: Request, task_id: int, submission_url: str = Form(""), notes: str = Form(""),
    csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    need_role(user, "student")
    check_csrf(request, csrf_token)
    task = get_task(db, task_id)
    if not any(a.student_id == user.id and a.status == "accepted" for a in applications(db, task_id)):
        bad("Only students accepted for this task can submit work.", 403)
    if task.status in ("open", "completed", "finalized", "cancelled"):
        bad("Work can be submitted once the task is assigned and open spots are filled.")
    url = submission_url.strip()
    if url and not url.lower().startswith(("http://", "https://")):
        bad("The link must start with http:// or https://")
    if not url and not notes.strip():
        bad("Add a link or some notes.")
    mod_err = moderation.check_content(notes)
    if mod_err:
        bad(mod_err)
    mine = db.scalars(select(Submission).where(Submission.task_id == task_id,
                                               Submission.student_id == user.id)).all()
    if any(s.status == "accepted" for s in mine):
        bad("Your work on this task is already approved.")
    db.add(Submission(task_id=task_id, student_id=user.id, version=len(mine) + 1,
                      submission_url=url[:500] or None, notes=notes.strip(), status="draft"))
    task.status = "submitted"
    escrow_pay = pay_mod.active_escrow_payment(db, task_id)
    if (
        task.match_unlocked
        and escrow_pay is not None
        and escrow_pay.escrow_status == "held"
        and not pay_mod.has_open_dispute(db, task_id)
    ):
        hours = pay_mod.get_escrow_auto_release_hours()
        task.auto_release_at = utc_now() + timedelta(hours=hours)
        notify(
            db,
            task.business_id,
            f"New submission on '{task.title}'. You have {hours} hours to approve, request changes, "
            "or open a dispute — otherwise locked escrow auto-releases to the student.",
        )
    else:
        notify(db, task.business_id, f"{user.name} submitted work for '{task.title}'")
    db.commit()
    return go(f"/tasks/{task_id}/view?done=submitted")


def review(db: Session, task_id: int, sub_id: int, user: User) -> tuple[Task, Submission]:
    task = own_task(db, task_id, user)
    sub = db.get(Submission, sub_id)
    if not sub or sub.task_id != task_id:
        bad("Submission not found", 404)
    if sub.status != "draft" or task.status in ("completed", "finalized", "cancelled"):
        bad("This submission has already been reviewed.")
    return task, sub


def refresh_status(db: Session, task: Task) -> None:
    """Completed only when every accepted student has approved work. Never changes a finalized task."""
    if task.status == "finalized":
        return
    db.flush()
    subs = db.scalars(select(Submission).where(Submission.task_id == task.id)).all()
    approved = {s.student_id for s in subs if s.status == "accepted"}
    needed = {a.student_id for a in applications(db, task.id) if a.status == "accepted"}
    if needed and needed <= approved:
        task.status = "completed"
    elif any(s.status == "draft" for s in subs):
        task.status = "submitted"
    else:
        task.status = "assigned"


@router.post("/tasks/{task_id}/submissions/{sub_id}/accept")
def approve_work(
    request: Request, task_id: int, sub_id: int, csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)
    task, sub = review(db, task_id, sub_id, user)
    if pay_mod.has_open_dispute(db, task.id):
        bad("Cannot approve while an open dispute exists. Wait for admin resolution.", 409)
    sub.status = "accepted"
    refresh_status(db, task)
    if task.status != "submitted":
        task.auto_release_at = None
    escrow_pay = pay_mod.active_escrow_payment(db, task.id)
    if (
        task.match_unlocked
        and task.status == "completed"
        and escrow_pay is not None
        and escrow_pay.escrow_status == "held"
    ):
        now = utc_now()
        task.status = "finalized"
        task.finalized_at = now
        task.auto_release_at = None
        pay_mod.release_escrow(db, task, reason="business_approved", commit=False)
    notify(db, sub.student_id, f"Your work for '{task.title}' was approved")
    db.commit()
    invalidate_leaderboard_cache()
    return go(f"/tasks/{task_id}/view?done=approved")


@router.post("/tasks/{task_id}/submissions/{sub_id}/request-changes")
def request_changes(
    request: Request, task_id: int, sub_id: int, feedback: str = Form(""), csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)
    task, sub = review(db, task_id, sub_id, user)
    if not feedback.strip():
        bad("Tell the student what to change.")
    mod_err = moderation.check_content(feedback)
    if mod_err:
        bad(mod_err)
    sub.status = "changes_requested"
    sub.feedback = feedback.strip()
    task.auto_release_at = None
    refresh_status(db, task)
    notify(db, sub.student_id, f"Changes requested on '{task.title}'")
    db.commit()
    return go(f"/tasks/{task_id}/view?done=changes")


@router.post("/tasks/{task_id}/escrow/approve-release")
async def approve_release_escrow(
    request: Request,
    task_id: int,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    need_role(user, "business")
    payload = await read_payload(request)
    is_json = wants_json(request)
    csrf_token = str(payload.get("csrf_token") or request.headers.get("x-csrf-token") or "")
    check_csrf(request, csrf_token)
    rate_limit(request, "escrow_approve_release", 10, 60, subject=f"{user.id}:{task_id}")

    t_stmt = select(Task).where(Task.id == task_id)
    if not IS_SQLITE:
        t_stmt = t_stmt.with_for_update()
    task = db.scalar(t_stmt)
    if not task:
        bad("Task not found", 404)
    if task.business_id != user.id:
        bad("Only the business that posted this task can do that", 403)
    if task.status == "finalized":
        bad("This task is already finalized.", 409)
    if task.status not in ("assigned", "submitted", "completed"):
        bad("Escrow can only be released on an active assigned, submitted, or completed task.", 400)
    if not task.match_unlocked:
        bad("Fund task escrow before releasing payout.", 400)
    if pay_mod.has_open_dispute(db, task_id):
        bad("Cannot release escrow while an open dispute exists. Wait for admin resolution.", 409)
    escrow_pay = pay_mod.active_escrow_payment(db, task_id)
    if escrow_pay is None or escrow_pay.escrow_status != "held":
        bad("No held escrow payment is available to release for this task.", 409)

    now = utc_now()
    task.status = "finalized"
    task.finalized_at = now
    task.auto_release_at = None
    released = pay_mod.release_escrow(db, task, reason="business_approved", commit=False)
    db.commit()
    invalidate_leaderboard_cache()

    if is_json:
        return {
            "ok": True,
            "task_id": task_id,
            "task_status": task.status,
            "escrow_status": released.escrow_status if released else "released",
            "finalized_at": task.finalized_at.isoformat() if task.finalized_at else None,
        }
    return go(f"/tasks/{task_id}/view?done=escrow_released")


@router.post("/tasks/{task_id}/cancel")
def cancel(
    request: Request, task_id: int, csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)
    task = get_task(db, task_id)
    if user.role != "admin" and task.business_id != user.id:
        bad("You cannot cancel this task", 403)
    escrow_pay = pay_mod.active_escrow_payment(db, task_id)
    if pay_mod.has_open_dispute(db, task_id) or (
        escrow_pay is not None and escrow_pay.escrow_status in ("held", "disputed")
    ):
        bad("Escrow is already funded for this task. Open a dispute for admin refund/cancellation.", 409)
    apps = applications(db, task_id)
    paid = db.scalar(select(Payment.id).where(Payment.task_id == task_id,
                                              Payment.status.in_(("paid", "review"))))
    if task.match_unlocked or task.status != "open" or paid or any(a.status == "accepted" for a in apps):
        bad("A task with an accepted student, unlocked match or payment cannot be cancelled.")
    task.status = "cancelled"
    for a in apps:
        notify(db, a.student_id, f"'{task.title}' was cancelled")
    db.commit()
    invalidate_leaderboard_cache()
    return go(f"/tasks/{task_id}/view?done=cancelled")


@router.post("/tasks/{task_id}/withdraw")
def withdraw(
    request: Request, task_id: int, csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    need_role(user, "student")
    check_csrf(request, csrf_token)
    task = get_task(db, task_id)
    if task.status == "finalized" or task.match_unlocked:
        bad("You can only withdraw an application that is still waiting.")
    mine = next((x for x in applications(db, task_id) if x.student_id == user.id), None)
    if not mine or mine.status not in ("applied", "shortlisted"):
        bad("You can only withdraw an application that is still waiting.")
    db.delete(mine)
    notify(db, task.business_id, f"{user.name} withdrew from '{task.title}'")
    db.commit()
    return go(f"/tasks/{task_id}/view?done=withdrawn")


@router.post("/tasks/{task_id}/edit")
def edit_task(
    request: Request, task_id: int,
    title: str = Form(""), description: str = Form(""), budget_rupees: float = Form(0),
    csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)
    task = own_task(db, task_id, user)
    started = db.scalar(select(Payment.id).where(Payment.task_id == task_id))
    if task.match_unlocked or task.status != "open" or started or any(x.status == "accepted" for x in applications(db, task_id)):
        bad("A task can only be edited before a student is accepted, a match is unlocked or a payment is started.")
    title, description = title.strip(), description.strip()
    if not 3 <= len(title) <= 160 or len(description) < 5 or not 1 <= budget_rupees <= 500000:
        bad("Check the title, description and budget.")
    mod_err = moderation.check_content(title, description)
    if mod_err:
        bad(mod_err)
    task.title, task.description = title, description
    task.budget_paise = round(budget_rupees * 100)
    for x in applications(db, task_id):
        notify(db, x.student_id, f"'{title}' was updated. Please check the details.")
    db.commit()
    return go(f"/tasks/{task_id}/view?done=edited")


@router.post("/tasks/{task_id}/otp/generate")
async def generate_otp(
    request: Request,
    task_id: int,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    need_role(user, "business")
    payload = await read_payload(request)
    is_json = wants_json(request)
    csrf_token = str(payload.get("csrf_token") or request.headers.get("x-csrf-token") or "")
    check_csrf(request, csrf_token)
    rate_limit(request, "otp_gen", 10, 60, subject=f"{user.id}:{task_id}")
    task = own_task(db, task_id, user)
    if task.status == "finalized":
        bad("This task is already finalized.", 409)
    if task.status not in ("assigned", "submitted", "completed"):
        bad("Accept a student before generating an OTP.", 400)
    if not task.match_unlocked:
        bad("Fund task escrow before generating a completion OTP.", 402)
    if pay_mod.has_open_dispute(db, task_id):
        bad("This task has an open dispute. Escrow is frozen pending admin resolution.", 409)

    accepted_apps = [a for a in applications(db, task_id) if a.status == "accepted"]
    if not accepted_apps:
        bad("No accepted students found for this task.", 400)
    accepted_ids = {a.student_id for a in accepted_apps}
    verified_ids = set(db.scalars(
        select(TaskOTP.student_id).where(
            TaskOTP.task_id == task_id,
            TaskOTP.verified_at.is_not(None),
        )
    ).all())

    raw_student_id = payload.get("student_id")
    if raw_student_id is None or (isinstance(raw_student_id, str) and not raw_student_id.strip()):
        unverified = [a.student_id for a in accepted_apps if a.student_id not in verified_ids]
        if len(unverified) == 1:
            target_student_id = unverified[0]
        elif not unverified:
            bad("All accepted students are already OTP-verified.", 409)
        else:
            bad("Select which accepted student to generate an OTP for.", 400)
    else:
        if isinstance(raw_student_id, bool):
            bad("Invalid student_id.")
        try:
            target_student_id = int(str(raw_student_id).strip())
        except ValueError:
            bad("Invalid student_id.")
        if target_student_id not in accepted_ids:
            bad("That student is not accepted on this task.", 400)
        if target_student_id in verified_ids:
            bad("This student has already been OTP-verified.", 409)

    now = utc_now()
    expires_at = now + timedelta(minutes=get_otp_ttl_minutes())
    prior = db.scalars(select(TaskOTP).where(
        TaskOTP.task_id == task_id,
        TaskOTP.student_id == target_student_id,
        TaskOTP.is_active.is_(True),
        TaskOTP.verified_at.is_(None),
    )).all()
    for row in prior:
        row.is_active = False

    code = generate_otp_code()
    db.add(TaskOTP(
        task_id=task_id,
        student_id=target_student_id,
        otp_hash=hash_otp(task_id, target_student_id, code),
        expires_at=expires_at,
        attempts=0,
        is_active=True,
        verified_at=None,
    ))
    notify(db, target_student_id, f"A completion OTP was generated for '{task.title}'. Ask the business for the 6-digit code to finalize.")
    db.commit()

    if is_json:
        return JSONResponse(
            content={
                "task_id": task_id,
                "student_id": target_student_id,
                "otp": code,
                "expires_at": expires_at.isoformat(),
                "status": "generated",
            },
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )
    from app.routers.pages import render_task_page
    resp = render_task_page(
        request, db, task_id, user,
        generated_otps={target_student_id: code},
        notice="otp_generated",
    )
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Pragma"] = "no-cache"
    return resp


@router.post("/tasks/{task_id}/otp/verify")
async def verify_otp(
    request: Request,
    task_id: int,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    need_role(user, "student")
    payload = await read_payload(request)
    is_json = wants_json(request)
    csrf_token = str(payload.get("csrf_token") or request.headers.get("x-csrf-token") or "")
    check_csrf(request, csrf_token)
    rate_limit(request, "otp_verify", 10, 60, subject=f"{user.id}:{task_id}")
    rate_limit(request, "otp_verify_ip", 20, 60)
    task = get_task(db, task_id)
    accepted_apps = [a for a in applications(db, task_id) if a.status == "accepted"]
    accepted_ids = {a.student_id for a in accepted_apps}
    if user.id not in accepted_ids:
        bad("Only students accepted for this task can verify an OTP.", 403)

    def otp_fail(message: str, code: int):
        if is_json:
            bad(message, code)
        from app.routers.pages import render_task_page
        return render_task_page(request, db, task_id, user, otp_error=message, status_code=code)

    if task.status == "finalized":
        return otp_fail("This task is already finalized.", 409)
    if task.status == "cancelled":
        return otp_fail("This task has been cancelled.", 400)
    if not task.match_unlocked:
        return otp_fail("The business has not unlocked this match yet.", 400)
    if pay_mod.has_open_dispute(db, task_id):
        return otp_fail("This task has an open dispute. Escrow is frozen pending admin resolution.", 409)

    already_verified = db.scalar(select(TaskOTP.id).where(
        TaskOTP.task_id == task_id,
        TaskOTP.student_id == user.id,
        TaskOTP.verified_at.is_not(None),
    ))
    if already_verified:
        return otp_fail("Your completion OTP is already verified for this task.", 409)

    otp = str(payload.get("otp") or "").strip()
    if not re.fullmatch(r"[0-9]{6}", otp):
        return otp_fail("Enter the exact 6-digit numeric OTP.", 400)

    row = db.scalar(select(TaskOTP).where(
        TaskOTP.task_id == task_id,
        TaskOTP.student_id == user.id,
        TaskOTP.is_active.is_(True),
        TaskOTP.verified_at.is_(None),
    ).order_by(TaskOTP.id.desc()))
    if not row:
        return otp_fail("No active OTP found. Ask the business to generate a new code.", 400)

    now = utc_now()
    exp = row.expires_at.replace(tzinfo=None) if row.expires_at and row.expires_at.tzinfo else row.expires_at
    if not exp or now >= exp:
        row.is_active = False
        db.commit()
        return otp_fail("This OTP has expired. Ask the business to generate a new code.", 400)

    if row.attempts >= OTP_MAX_ATTEMPTS:
        row.is_active = False
        db.commit()
        return otp_fail("Too many wrong attempts. Ask the business to generate a new OTP.", 429)

    expected = hash_otp(task_id, user.id, otp)
    if not hmac.compare_digest(expected.encode("utf-8"), row.otp_hash.encode("utf-8")):
        # Atomic conditional increment prevents concurrent requests bypassing OTP_MAX_ATTEMPTS.
        res = db.execute(
            update(TaskOTP)
            .where(
                TaskOTP.id == row.id,
                TaskOTP.is_active.is_(True),
                TaskOTP.verified_at.is_(None),
                TaskOTP.attempts < OTP_MAX_ATTEMPTS,
            )
            .values(attempts=TaskOTP.attempts + 1)
        )
        if res.rowcount == 0:
            db.commit()
            return otp_fail("Too many wrong attempts. Ask the business to generate a new OTP.", 429)
        db.expire(row)
        updated = db.get(TaskOTP, row.id)
        if not updated or updated.attempts >= OTP_MAX_ATTEMPTS:
            if updated:
                updated.is_active = False
            db.commit()
            return otp_fail("Too many wrong attempts. Ask the business to generate a new OTP.", 429)
        left = OTP_MAX_ATTEMPTS - updated.attempts
        db.commit()
        return otp_fail(f"Incorrect OTP. {left} attempt{'s' if left != 1 else ''} remaining.", 400)

    win = db.execute(
        update(TaskOTP)
        .where(
            TaskOTP.id == row.id,
            TaskOTP.is_active.is_(True),
            TaskOTP.verified_at.is_(None),
            TaskOTP.attempts < OTP_MAX_ATTEMPTS,
        )
        .values(verified_at=now, is_active=False)
    )
    if win.rowcount == 0:
        db.rollback()
        return otp_fail("This OTP is no longer active. Ask the business to generate a new code.", 409)
    db.flush()
    verified_ids = set(db.scalars(select(TaskOTP.student_id).where(
        TaskOTP.task_id == task_id,
        TaskOTP.verified_at.is_not(None),
    )).all())
    if accepted_ids and accepted_ids <= verified_ids:
        task.status = "finalized"
        task.finalized_at = now
        task.auto_release_at = None
        pay_mod.release_escrow(db, task, reason="otp_verified", commit=False)
        notify(db, task.business_id, f"All completion OTPs verified. '{task.title}' is now finalized.")
        notify(db, user.id, f"OTP verified. '{task.title}' is now finalized.")
    else:
        remaining = len(accepted_ids - verified_ids)
        notify(db, task.business_id, f"{user.name} verified their completion OTP for '{task.title}' ({remaining} remaining).")
        notify(db, user.id, f"Your completion OTP for '{task.title}' is verified. Waiting on {remaining} other student(s).")
    db.commit()
    if task.status == "finalized":
        invalidate_leaderboard_cache()

    if is_json:
        return {
            "task_id": task_id,
            "student_id": user.id,
            "verified": True,
            "task_status": task.status,
            "finalized_at": task.finalized_at.isoformat() if task.finalized_at else None,
        }
    done_flag = "finalized" if task.status == "finalized" else "otp_verified"
    return go(f"/tasks/{task_id}/view?done={done_flag}")


@router.post("/tasks/{task_id}/dispute")
async def open_dispute(
    request: Request,
    task_id: int,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    payload = await read_payload(request)
    is_json = wants_json(request)
    csrf_token = str(payload.get("csrf_token") or request.headers.get("x-csrf-token") or "")
    check_csrf(request, csrf_token)
    rate_limit(request, "dispute_open", 10, 60, subject=f"{user.id}:{task_id}")

    t_stmt = select(Task).where(Task.id == task_id)
    if not IS_SQLITE:
        t_stmt = t_stmt.with_for_update()
    task = db.scalar(t_stmt)
    if not task:
        bad("Task not found", 404)

    accepted_apps = [a for a in applications(db, task_id) if a.status == "accepted"]
    accepted_ids = {a.student_id for a in accepted_apps}
    is_owner_biz = user.role == "business" and task.business_id == user.id
    is_accepted_stu = user.role == "student" and user.id in accepted_ids
    if not (is_owner_biz or is_accepted_stu):
        bad("Only the task owner or an accepted student can open a dispute.", 403)

    if pay_mod.has_open_dispute(db, task_id):
        bad("An open dispute already exists for this task.", 409)
    if task.status in ("finalized", "cancelled"):
        bad("Cannot open a dispute on a finalized or cancelled task.", 409)
    if not task.match_unlocked:
        bad("Escrow must be funded before opening a dispute.", 400)

    active_pay = pay_mod.active_escrow_payment(db, task_id)
    if active_pay is not None and not IS_SQLITE:
        active_pay = db.scalar(
            select(Payment).where(Payment.id == active_pay.id).with_for_update()
        )
    if active_pay is None or active_pay.escrow_status != "held":
        bad("Escrow is not currently held for this task.", 409)

    reason_category = str(payload.get("reason_category") or "").strip()
    if reason_category not in DISPUTE_REASON_CATEGORIES:
        bad("Select a valid dispute reason category.", 400)
    description = str(payload.get("description") or "").strip()
    if not 10 <= len(description) <= 1500:
        bad("Describe the issue in 10 to 1,500 characters.", 400)
    mod_err = moderation.check_content(description)
    if mod_err:
        bad(mod_err, 400)

    raw_evidence = str(payload.get("evidence_url") or "").strip()
    if raw_evidence:
        if len(raw_evidence) > 500 or not raw_evidence.lower().startswith(("http://", "https://")):
            bad("Evidence link must start with http:// or https:// (max 500 characters).", 400)
        evidence_url: str | None = raw_evidence
    else:
        evidence_url = None

    dispute = Dispute(
        task_id=task.id,
        payment_id=active_pay.id,
        opened_by_id=user.id,
        opened_by_role=user.role,
        reason_category=reason_category,
        description=description,
        evidence_url=evidence_url,
        status="open",
    )
    db.add(dispute)
    active_pay.escrow_status = "disputed"
    task.auto_release_at = None
    db.flush()

    freeze_msg = f"A dispute was opened on '{task.title}'. Escrow is frozen pending admin review."
    if is_owner_biz:
        for sid in accepted_ids:
            notify(db, sid, freeze_msg)
    else:
        notify(db, task.business_id, freeze_msg)

    admin_ids = db.scalars(select(User.id).where(User.role == "admin")).all()
    admin_msg = f"Dispute #{dispute.id} opened on '{task.title}' ({reason_category}). Escrow is frozen pending admin review."
    for aid in admin_ids:
        notify(db, aid, admin_msg)

    db.commit()

    if is_json:
        return {
            "ok": True,
            "dispute_id": dispute.id,
            "escrow_status": "disputed",
        }
    return go(f"/tasks/{task_id}/view?done=dispute_opened")


@router.post("/admin/disputes/{dispute_id}/resolve")
async def admin_resolve_dispute(
    request: Request,
    dispute_id: int,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    need_role(user, "admin")
    payload = await read_payload(request)
    is_json = wants_json(request)
    csrf_token = str(payload.get("csrf_token") or request.headers.get("x-csrf-token") or "")
    check_csrf(request, csrf_token)
    rate_limit(request, "admin_dispute_resolve", 30, 60, subject=str(user.id))

    decision = str(payload.get("decision") or "").strip()
    if decision not in ("release_student", "refund_business", "dismiss"):
        bad("Decision must be release_student, refund_business, or dismiss.", 400)
    resolution_notes = str(payload.get("resolution_notes") or "").strip()
    if not 5 <= len(resolution_notes) <= 1500:
        bad("Resolution notes must be 5 to 1,500 characters.", 400)

    d_stmt = select(Dispute).where(Dispute.id == dispute_id)
    if not IS_SQLITE:
        d_stmt = d_stmt.with_for_update()
    dispute = db.scalar(d_stmt)
    if not dispute:
        bad("Dispute not found", 404)
    if dispute.status != "open":
        bad("This dispute has already been resolved.", 409)

    t_stmt = select(Task).where(Task.id == dispute.task_id)
    if not IS_SQLITE:
        t_stmt = t_stmt.with_for_update()
    task = db.scalar(t_stmt)
    if not task:
        bad("Task not found", 404)

    now = utc_now()
    if decision == "release_student":
        dispute.status = "resolved_student"
        task.status = "finalized"
        task.finalized_at = now
        task.auto_release_at = None
        pay_mod.release_escrow(
            db, task, reason="admin_dispute_release", admin_id=user.id, commit=False
        )
        decision_summary = "Escrow released to student"
    elif decision == "refund_business":
        dispute.status = "resolved_business"
        task.status = "cancelled"
        task.auto_release_at = None
        pay_mod.refund_escrow(
            db, task, admin_id=user.id, reason="admin_dispute_refund", commit=False
        )
        decision_summary = "Escrow refunded to business"
    else:
        dispute.status = "dismissed"
        pay_row = (
            db.get(Payment, dispute.payment_id)
            if dispute.payment_id
            else pay_mod.active_escrow_payment(db, task.id)
        )
        if pay_row is not None and not IS_SQLITE:
            pay_row = db.scalar(
                select(Payment).where(Payment.id == pay_row.id).with_for_update()
            )
        if pay_row is not None and pay_row.escrow_status == "disputed":
            pay_row.escrow_status = "held"
        if task.status == "submitted":
            task.auto_release_at = now + timedelta(hours=pay_mod.get_escrow_auto_release_hours())
        decision_summary = "Dispute dismissed; escrow remains held"

    dispute.resolution_notes = resolution_notes
    dispute.resolved_by_admin_id = user.id
    dispute.resolved_at = now
    db.add(
        AdminAuditLog(
            admin_id=user.id,
            action=f"dispute_{decision}",
            target_type="dispute",
            target_id=dispute.id,
        )
    )

    msg = f"Dispute #{dispute.id} on '{task.title}': {decision_summary}. Notes: {resolution_notes}"
    notify(db, task.business_id, msg)
    for app_row in applications(db, task.id):
        if app_row.status == "accepted":
            notify(db, app_row.student_id, msg)

    db.commit()
    invalidate_leaderboard_cache()

    if is_json:
        return {
            "ok": True,
            "dispute_id": dispute.id,
            "status": dispute.status,
            "decision": decision,
            "task_status": task.status,
        }
    return go("/dashboard?saved=dispute_resolved#disputes")
