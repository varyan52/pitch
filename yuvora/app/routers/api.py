"""JSON API (see /docs). Anything that changes or reveals private data needs an admin login."""

import json
from datetime import UTC, datetime

from app.core.database import get_db
from app.core.models import (
    AdminAuditLog,
    Application,
    BusinessProfile,
    Notification,
    Payment,
    StudentProfile,
    Submission,
    Task,
    TaskOTP,
    User,
)
from app.core.ratelimit import rate_limit
from app.core.schemas import (
    ApplicationCreate,
    ApplicationPatch,
    BusinessProfileUpsert,
    StudentProfileUpsert,
    SubmissionCreate,
    SubmissionPatch,
    TaskCreate,
    TaskPatch,
    UserCreate,
    UserOut,
    VerificationUpdate,
)
from app.core.security import hash_password
from app.core.web import check_csrf, require_admin, require_user
from app.core.web import notify as _notify
from app.routers import payments as pay_mod
from app.routers.actions import OTP_MAX_ATTEMPTS, refresh_status
from app.routers.payments import finder_fee_paise
from app.services import moderation
from app.services.ai_assistant import generate_structured_task
from app.services.leaderboard import build_leaderboard_data, invalidate_leaderboard_cache
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

router = APIRouter()
ADMIN = [Depends(require_admin)]


def _task_dict(t: Task, active_pay: Payment | None = None) -> dict:
    bd = pay_mod.escrow_breakdown(t.budget_paise)
    platform_fee = (
        active_pay.platform_fee_paise
        if (active_pay is not None and active_pay.platform_fee_paise is not None)
        else bd["platform_fee_paise"]
    )
    student_payout = (
        active_pay.student_payout_paise
        if (active_pay is not None and active_pay.student_payout_paise is not None)
        else bd["student_payout_paise"]
    )
    return {
        "id": t.id,
        "business_id": t.business_id,
        "title": t.title,
        "description": t.description,
        "budget_paise": t.budget_paise,
        "finder_fee_paise": finder_fee_paise(t.budget_paise),
        "platform_fee_paise": platform_fee,
        "student_payout_paise": student_payout,
        "escrow_status": active_pay.escrow_status if active_pay is not None else "none",
        "auto_release_at": t.auto_release_at.isoformat() if t.auto_release_at else None,
        "status": t.status,
        "match_unlocked": bool(t.match_unlocked),
        "unlocked_at": t.unlocked_at.isoformat() if t.unlocked_at else None,
        "finalized_at": t.finalized_at.isoformat() if t.finalized_at else None,
    }


def _require_task_participant(db: Session, task_id: int, user: User) -> tuple[Task, bool]:
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    is_manager = user.role == "admin" or user.id == task.business_id
    if is_manager:
        return task, True
    accepted = db.scalar(
        select(Application.id).where(
            Application.task_id == task_id,
            Application.student_id == user.id,
            Application.status == "accepted",
        )
    )
    if not accepted:
        raise HTTPException(status_code=403, detail="Only the task owner, admin, or accepted student can view this")
    return task, False


# --- Users & Profiles ---
#region Users, profiles, and verification
@router.post("/users", response_model=UserOut, status_code=201, dependencies=ADMIN)
def create_user(payload: UserCreate, db: Session = Depends(get_db)):
    if payload.role == "admin":
        raise HTTPException(status_code=403, detail="Admin accounts cannot be self-registered")
    mod_err = moderation.check_content(payload.name)
    if mod_err:
        raise HTTPException(status_code=400, detail=mod_err)
    user = User(
        role=payload.role,
        name=payload.name.strip(),
        email=payload.email.strip().lower(),
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Email already registered")
    db.refresh(user)
    invalidate_leaderboard_cache()
    return user


@router.put("/users/{user_id}/student-profile", dependencies=ADMIN)
def upsert_student_profile(user_id: int, payload: StudentProfileUpsert, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user or user.role != "student":
        raise HTTPException(status_code=404, detail="Student user not found")
    mod_err = moderation.check_content(
        payload.college_name,
        payload.degree_or_stream,
        payload.skills_text,
        payload.city,
        payload.payment_handle,
    )
    if mod_err:
        raise HTTPException(status_code=400, detail=mod_err)

    profile = db.get(StudentProfile, user_id)
    if not profile:
        profile = StudentProfile(user_id=user_id, **payload.model_dump())
        db.add(profile)
    else:
        skip = {
            "preferred_payment_method",
            "payment_handle",
            "city",
            "pincode",
            "razorpay_account_id",
        }
        data = payload.model_dump()
        changed = any(getattr(profile, k) != v for k, v in data.items() if k not in skip)
        for k, v in data.items():
            setattr(profile, k, v)
        if changed:
            profile.verification_status = "pending"
            profile.verified_by_admin_id = None
            profile.verified_at = None
    db.commit()
    invalidate_leaderboard_cache()
    return {"user_id": user_id, "verification_status": profile.verification_status}


@router.put("/users/{user_id}/business-profile", dependencies=ADMIN)
def upsert_business_profile(user_id: int, payload: BusinessProfileUpsert, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user or user.role != "business":
        raise HTTPException(status_code=404, detail="Business user not found")
    mod_err = moderation.check_content(
        payload.legal_name,
        payload.display_name,
        payload.address_line,
        payload.city,
        payload.state,
    )
    if mod_err:
        raise HTTPException(status_code=400, detail=mod_err)

    profile = db.get(BusinessProfile, user_id)
    if not profile:
        profile = BusinessProfile(user_id=user_id, **payload.model_dump())
        db.add(profile)
    else:
        for k, v in payload.model_dump().items():
            setattr(profile, k, v)
        profile.verification_status = "pending"
    db.commit()
    invalidate_leaderboard_cache()
    return {"user_id": user_id, "verification_status": profile.verification_status}


@router.patch("/admin/verify/student/{user_id}")
def verify_student(
    user_id: int,
    payload: VerificationUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    profile = db.get(StudentProfile, user_id)
    if not profile:
        raise HTTPException(status_code=404, detail="Student profile not found")

    profile.verification_status = payload.verification_status
    profile.verified_by_admin_id = admin.id
    profile.verified_at = datetime.now(UTC).replace(tzinfo=None)
    db.add(
        AdminAuditLog(
            admin_id=admin.id,
            action=f"student_{payload.verification_status}",
            target_type="student_profile",
            target_id=user_id,
        )
    )
    _notify(db, user_id, f"Your student verification is now: {payload.verification_status}")
    db.commit()
    invalidate_leaderboard_cache()
    return {"user_id": user_id, "verification_status": profile.verification_status}


@router.patch("/admin/verify/business/{user_id}")
def verify_business(
    user_id: int,
    payload: VerificationUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    profile = db.get(BusinessProfile, user_id)
    if not profile:
        raise HTTPException(status_code=404, detail="Business profile not found")

    profile.verification_status = payload.verification_status
    db.add(
        AdminAuditLog(
            admin_id=admin.id,
            action=f"business_{payload.verification_status}",
            target_type="business_profile",
            target_id=user_id,
        )
    )
    _notify(db, user_id, f"Your business verification is now: {payload.verification_status}")
    db.commit()
    invalidate_leaderboard_cache()
    return {"user_id": user_id, "verification_status": profile.verification_status}

#endregion


# --- Tasks ---
#region Tasks API
@router.get("/tasks")
def list_tasks(status: str | None = None, db: Session = Depends(get_db)):
    stmt = select(Task).order_by(Task.id.desc())
    if status:
        stmt = stmt.where(Task.status == status)
    tasks = db.scalars(stmt).all()
    pay_map: dict[int, Payment] = {}
    if tasks:
        tids = [t.id for t in tasks]
        for p in db.scalars(
            select(Payment)
            .where(
                Payment.task_id.in_(tids),
                Payment.status.in_(("paid", "refunded")),
            )
            .order_by(Payment.id.desc())
        ).all():
            existing = pay_map.get(p.task_id)
            if existing is None or (existing.payment_type != "escrow" and p.payment_type == "escrow"):
                pay_map[p.task_id] = p
    return [_task_dict(t, pay_map.get(t.id)) for t in tasks]


@router.post("/tasks", status_code=201, dependencies=ADMIN)
def create_task(payload: TaskCreate, db: Session = Depends(get_db)):
    biz = db.get(User, payload.business_id)
    if not biz or biz.role != "business":
        raise HTTPException(status_code=404, detail="Business user not found")
    mod_err = moderation.check_content(payload.title, payload.description)
    if mod_err:
        raise HTTPException(status_code=400, detail=mod_err)
    task = Task(**payload.model_dump())
    db.add(task)
    db.commit()
    db.refresh(task)
    invalidate_leaderboard_cache()
    return {"id": task.id, "status": task.status}


@router.get("/tasks/{task_id}")
def get_task(task_id: int, db: Session = Depends(get_db)):
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return _task_dict(task, pay_mod.active_escrow_payment(db, task.id))


@router.patch("/tasks/{task_id}", dependencies=ADMIN)
def patch_task(task_id: int, payload: TaskPatch, db: Session = Depends(get_db)):
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    updates = payload.model_dump(exclude_none=True)
    mod_err = moderation.check_content(updates.get("title"), updates.get("description"))
    if mod_err:
        raise HTTPException(status_code=400, detail=mod_err)
    if task.status == "finalized" and "status" in updates and updates["status"] != "finalized":
        raise HTTPException(status_code=409, detail="Finalized tasks cannot be reopened")
    if updates.get("status") == "finalized" and task.status != "finalized":
        raise HTTPException(status_code=409, detail="Tasks can only be finalized via student OTP verification")
    if "budget_paise" in updates and (task.match_unlocked or task.status != "open"):
        raise HTTPException(status_code=409, detail="Budget cannot be changed once the task is locked or assigned")
    for k, v in updates.items():
        setattr(task, k, v)
    db.commit()
    invalidate_leaderboard_cache()
    return {"id": task.id, "status": task.status}

#endregion


# --- Applications ---
#region Applications API
@router.post("/tasks/{task_id}/apply", status_code=201, dependencies=ADMIN)
def apply_to_task(task_id: int, payload: ApplicationCreate, db: Session = Depends(get_db)):
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    student = db.get(User, payload.student_id)
    if not student or student.role != "student":
        raise HTTPException(status_code=404, detail="Student not found")
    mod_err = moderation.check_content(payload.pitch)
    if mod_err:
        raise HTTPException(status_code=400, detail=mod_err)

    app_row = Application(task_id=task_id, student_id=payload.student_id, pitch=payload.pitch)
    db.add(app_row)
    try:
        _notify(db, task.business_id, f"New application on '{task.title}'")
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Already applied to this task")
    db.refresh(app_row)
    return {"id": app_row.id, "status": app_row.status}


@router.get("/tasks/{task_id}/applications", dependencies=ADMIN)
def list_applications(task_id: int, db: Session = Depends(get_db)):
    rows = db.scalars(select(Application).where(Application.task_id == task_id)).all()
    return [
        {"id": r.id, "student_id": r.student_id, "pitch": r.pitch, "status": r.status}
        for r in rows
    ]


@router.patch("/applications/{app_id}", dependencies=ADMIN)
def patch_application(app_id: int, payload: ApplicationPatch, db: Session = Depends(get_db)):
    app_row = db.get(Application, app_id)
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    task = db.get(Task, app_row.task_id)
    if payload.status == "accepted" and task:
        if task.status in ("finalized", "cancelled") or task.match_unlocked:
            raise HTTPException(status_code=409, detail="Cannot accept applicants on this task")
    app_row.status = payload.status
    db.flush()
    if payload.status == "accepted" and task and task.status == "open":
        accepted_count = len(db.scalars(select(Application.id).where(
            Application.task_id == task.id, Application.status == "accepted"
        )).all())
        if accepted_count >= task.max_assignees:
            task.status = "assigned"
    _notify(db, app_row.student_id, f"Application #{app_id} status: {payload.status}")
    db.commit()
    invalidate_leaderboard_cache()
    return {"id": app_row.id, "status": app_row.status}

#endregion


# --- Submissions ---
#region Submissions API
@router.post("/tasks/{task_id}/submissions", status_code=201, dependencies=ADMIN)
def create_submission(task_id: int, payload: SubmissionCreate, db: Session = Depends(get_db)):
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if task.status in ("open", "completed", "finalized", "cancelled"):
        raise HTTPException(status_code=409, detail="Task is not accepting submissions in its current status")
    mod_err = moderation.check_content(payload.notes)
    if mod_err:
        raise HTTPException(status_code=400, detail=mod_err)
    existing = db.scalars(
        select(Submission).where(
            Submission.task_id == task_id,
            Submission.student_id == payload.student_id,
        )
    ).all()
    next_version = len(existing) + 1

    sub = Submission(
        task_id=task_id,
        student_id=payload.student_id,
        version=next_version,
        submission_url=payload.submission_url,
        notes=payload.notes,
        status="draft",
    )
    task.status = "submitted"
    db.add(sub)
    _notify(db, task.business_id, f"Submission v{next_version} uploaded for '{task.title}'")
    db.commit()
    db.refresh(sub)
    return {"id": sub.id, "version": sub.version, "status": sub.status}


@router.patch("/submissions/{sub_id}", dependencies=ADMIN)
def patch_submission(sub_id: int, payload: SubmissionPatch, db: Session = Depends(get_db)):
    sub = db.get(Submission, sub_id)
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    task = db.get(Task, sub.task_id)
    if task and task.status == "finalized":
        raise HTTPException(status_code=409, detail="Finalized tasks cannot be modified")
    sub.status = payload.status
    if task:
        refresh_status(db, task)
    _notify(db, sub.student_id, f"Submission v{sub.version} marked: {payload.status}")
    db.commit()
    invalidate_leaderboard_cache()
    return {"id": sub.id, "status": sub.status}

#endregion


# --- Payments & OTP Status ---
#region Payments and OTP status API
@router.get("/tasks/{task_id}/payments")
def list_task_payments(
    task_id: int,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    _, is_manager = _require_task_participant(db, task_id, user)
    rows = db.scalars(
        select(Payment).where(Payment.task_id == task_id).order_by(Payment.id.desc())
    ).all()
    result = []
    for p in rows:
        item = {
            "id": p.id,
            "task_id": p.task_id,
            "payer_id": p.payer_id,
            "amount_paise": p.amount_paise,
            "currency": p.currency,
            "payment_type": p.payment_type,
            "task_budget_paise": p.task_budget_paise,
            "fee_percent": p.fee_percent,
            "platform_fee_paise": p.platform_fee_paise,
            "student_payout_paise": p.student_payout_paise,
            "escrow_status": p.escrow_status,
            "escrow_rail": p.escrow_rail,
            "escrow_held_at": p.escrow_held_at.isoformat() if p.escrow_held_at else None,
            "escrow_released_at": p.escrow_released_at.isoformat() if p.escrow_released_at else None,
            "status": p.status,
            "created_at": p.created_at.isoformat() if p.created_at else None,
        }
        if is_manager:
            item["razorpay_order_id"] = p.razorpay_order_id
            item["razorpay_payment_id"] = p.razorpay_payment_id
        result.append(item)
    return result


@router.get("/tasks/{task_id}/otp/status")
def get_otp_status(
    task_id: int,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    task, is_manager = _require_task_participant(db, task_id, user)
    accepted_apps = db.scalars(
        select(Application).where(
            Application.task_id == task_id,
            Application.status == "accepted",
        ).order_by(Application.id)
    ).all()
    visible_ids = [a.student_id for a in accepted_apps if is_manager or a.student_id == user.id]
    now = datetime.now(UTC).replace(tzinfo=None)
    otps = db.scalars(
        select(TaskOTP).where(
            TaskOTP.task_id == task_id,
            TaskOTP.student_id.in_(visible_ids),
        ).order_by(TaskOTP.id.desc())
    ).all() if visible_ids else []

    students_out = []
    for sid in visible_ids:
        rows_for = [o for o in otps if o.student_id == sid]
        verified_row = next((o for o in rows_for if o.verified_at is not None), None)
        active_row = next((o for o in rows_for if o.is_active and o.verified_at is None), None)
        has_active = False
        expires_at = None
        attempts = 0
        if active_row:
            exp = active_row.expires_at.replace(tzinfo=None) if active_row.expires_at and active_row.expires_at.tzinfo else active_row.expires_at
            attempts = active_row.attempts
            expires_at = exp.isoformat() if exp else None
            has_active = bool(exp and now < exp and active_row.attempts < OTP_MAX_ATTEMPTS)
        elif verified_row:
            attempts = verified_row.attempts
        elif rows_for:
            attempts = rows_for[0].attempts
        students_out.append({
            "student_id": sid,
            "has_active_otp": has_active,
            "verified": verified_row is not None,
            "verified_at": verified_row.verified_at.isoformat() if verified_row and verified_row.verified_at else None,
            "expires_at": expires_at if not verified_row else None,
            "attempts": attempts,
            "max_attempts": OTP_MAX_ATTEMPTS,
        })

    active_pay = pay_mod.active_escrow_payment(db, task.id)
    return {
        "task_id": task.id,
        "task_status": task.status,
        "match_unlocked": bool(task.match_unlocked),
        "escrow_status": active_pay.escrow_status if active_pay is not None else "none",
        "auto_release_at": task.auto_release_at.isoformat() if task.auto_release_at else None,
        "finalized_at": task.finalized_at.isoformat() if task.finalized_at else None,
        "students": students_out,
    }

#endregion


# --- Leaderboard ---
#region Leaderboard API
@router.get("/api/leaderboard")
def api_leaderboard(request: Request, verified: int = 0, db: Session = Depends(get_db)):
    rate_limit(request, "api_leaderboard", 60, 60)
    return build_leaderboard_data(db, verified_only=bool(verified))

#endregion


# --- Live Content Moderation ---
#region Moderation API
@router.post("/api/moderate")
async def api_moderate(
    request: Request,
    x_csrf_token: str = Header(""),
    user: User = Depends(require_user),
):
    check_csrf(request, x_csrf_token)
    rate_limit(request, "moderate", 60, 60, subject=str(user.id))
    raw = await request.body()
    if not raw or not raw.strip():
        return {"ok": True, "message": None}
    try:
        data = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid JSON body.")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="JSON body must be an object.")
    texts: list[str] = []
    if isinstance(data.get("texts"), list):
        for item in data["texts"]:
            if isinstance(item, str):
                texts.append(item)
    if isinstance(data.get("text"), str):
        texts.append(data["text"])
    err = moderation.check_content(*texts)
    return {"ok": err is None, "message": err}

#endregion


# --- GenAI Task Brief Builder ---
#region AI Assistant API
@router.post("/api/ai/generate-task")
async def api_ai_generate_task(
    request: Request,
    x_csrf_token: str = Header(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    if user.role not in ("business", "admin"):
        raise HTTPException(
            status_code=403,
            detail="Only businesses or admins can use the AI task brief builder.",
        )
    raw = await request.body()
    if not raw or not raw.strip():
        raise HTTPException(status_code=400, detail="Enter a short description of what you need.")
    try:
        data = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid JSON body.")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="JSON body must be an object.")

    csrf_token = str(data.get("csrf_token") or x_csrf_token or "")
    check_csrf(request, csrf_token)
    rate_limit(request, "ai_task_gen", 15, 60, subject=str(user.id))

    prompt = str(data.get("prompt") or "").strip()
    if not 5 <= len(prompt) <= 500:
        raise HTTPException(
            status_code=400,
            detail="Describe your task in 5 to 500 characters.",
        )
    mod_err = moderation.check_content(prompt)
    if mod_err:
        raise HTTPException(status_code=400, detail=mod_err)

    biz_profile = db.get(BusinessProfile, user.id) if user.role == "business" else None
    city = (biz_profile.city or "").strip() if biz_profile else ""
    business_name = (biz_profile.display_name or user.name or "").strip() if biz_profile else (user.name or "").strip()

    brief = generate_structured_task(prompt, city=city, business_name=business_name)
    return {"ok": True, "brief": brief}

#endregion


# --- Notifications ---
#region Notifications API
@router.get("/users/{user_id}/notifications", dependencies=ADMIN)
def list_notifications(user_id: int, db: Session = Depends(get_db)):
    rows = db.scalars(
        select(Notification).where(Notification.user_id == user_id).order_by(Notification.id.desc())
    ).all()
    return [
        {"id": r.id, "message": r.message, "is_read": r.is_read}
        for r in rows
    ]

#endregion
