"""Student, business and admin dashboards. Every page checks who is logged in."""

import re
from datetime import UTC, datetime

import app.services.geo as geo
import app.services.moderation as moderation
from app.core.database import get_db
from app.core.models import (
    AdminAuditLog,
    Application,
    BusinessProfile,
    Dispute,
    GoogleIdentity,
    Notification,
    Payment,
    StudentProfile,
    Task,
    User,
)
from app.core.ratelimit import rate_limit
from app.core.schemas import BusinessProfileUpsert, StudentProfileUpsert
from app.core.security import (
    SECURE_COOKIES,
    SESSION_COOKIE,
    create_session_token,
    hash_password,
    session_max_age,
    validate_password_strength,
    verify_password,
)
from app.core.web import check_csrf, current_user, details, go, need_role, render, require_user
from app.routers.pages import _resolve_user_loc
from app.routers.payments import (
    PAYABLE,
    escrow_breakdown,
    finder_fee_paise,
    format_fee_percent,
    process_due_auto_releases,
)
from app.services.ai_assistant import is_ai_configured
from app.services.leaderboard import invalidate_leaderboard_cache
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

router = APIRouter()
STATUSES = ("open", "assigned", "submitted", "completed", "finalized", "cancelled")
_RAZORPAY_ACCOUNT_RE = re.compile(r"^acc_[A-Za-z0-9]{10,32}$")


def _escrow_by_task(db: Session, task_ids: list[int]) -> dict[int, Payment]:
    ids = list(set(task_ids))
    if not ids:
        return {}
    rows = db.scalars(
        select(Payment)
        .where(Payment.task_id.in_(ids), Payment.status.in_(("paid", "refunded")))
        .order_by(Payment.id.desc())
    ).all()
    result: dict[int, Payment] = {}
    for p in rows:
        existing = result.get(p.task_id)
        if existing is None or (existing.payment_type != "escrow" and p.payment_type == "escrow"):
            result[p.task_id] = p
    return result


def _open_dispute_task_ids(db: Session, task_ids: list[int]) -> set[int]:
    ids = list(set(task_ids))
    if not ids:
        return set()
    return set(
        db.scalars(
            select(Dispute.task_id).where(
                Dispute.task_id.in_(ids),
                Dispute.status == "open",
            )
        ).all()
    )


def clean(form: dict) -> dict:
    """Trim text, turn empty optional links into None, and allow only web links."""
    data = {k: v.strip() for k, v in form.items()}
    for key in ("portfolio_url", "id_proof_url", "website_url", "gst_or_reg_number",
                "preferred_payment_method", "payment_handle", "razorpay_account_id",
                "city", "pincode"):
        if key in data and not data[key]:
            data[key] = None
    for key in ("portfolio_url", "id_proof_url", "website_url"):
        if data.get(key) and not data[key].lower().startswith(("http://", "https://")):
            raise ValueError("Links must start with http:// or https://")
    return data


def student_context(db: Session, user: User) -> dict:
    rows = db.execute(
        select(Application, Task)
        .join(Task, Task.id == Application.task_id)
        .where(Application.student_id == user.id)
        .order_by(Application.id.desc())
    ).all()
    accepted = [t for a, t in rows if a.status == "accepted"]
    done = [t for t in accepted if t.status in ("completed", "finalized")]
    profile = db.get(StudentProfile, user.id)
    fields = ("college_name", "degree_or_stream", "graduation_year", "skills_text",
              "portfolio_url", "id_proof_url", "preferred_payment_method")
    filled = sum(1 for f in fields if profile and getattr(profile, f))
    notes = db.scalars(
        select(Notification).where(Notification.user_id == user.id)
        .order_by(Notification.id.desc()).limit(6)
    ).all()
    words = [w.strip().lower() for w in (profile.skills_text if profile else "").split(",") if w.strip()]
    seen = {t.id for _, t in rows}
    fresh = [t for t in db.scalars(select(Task).where(Task.status == "open").order_by(Task.id.desc()))
             if t.id not in seen]
    fresh.sort(key=lambda t: sum(w in f"{t.title} {t.description}".lower() for w in words), reverse=True)
    due = [(details(t), t) for t in accepted if t.status in ("assigned", "submitted")]
    checklist = [
        ("Add your college and course", bool(profile and profile.college_name), "/dashboard#profile"),
        ("List your skills", bool(profile and profile.skills_text), "/dashboard#profile"),
        ("Add a portfolio link", bool(profile and profile.portfolio_url), "/dashboard#profile"),
        ("Set preferred payment method", bool(profile and profile.preferred_payment_method), "/dashboard#profile"),
        ("Get verified", bool(profile and profile.verification_status == "verified"), "/dashboard#profile"),
        ("Apply to your first task", bool(rows), "/explore"),
        ("Complete your first task", bool(done), "/explore"),
    ]
    task_ids = [t.id for _, t in rows]
    sample_breakdown = escrow_breakdown(10000)
    return {
        "checklist": checklist,
        "deadlines": sorted([(d, t) for d, t in due if d["days"] is not None], key=lambda x: x[0]["days"]),
        "pipeline": [(name, sum(a.status == name for a, _ in rows))
                     for name in ("applied", "shortlisted", "accepted", "rejected")],
        "active": [t for t in accepted if t.status in ("assigned", "submitted")],
        "recommended": fresh[:4],
        "rows": rows,
        "profile": profile,
        "ai_configured": is_ai_configured(),
        "escrow_by_task": _escrow_by_task(db, task_ids),
        "open_dispute_task_ids": _open_dispute_task_ids(db, task_ids),
        "fee_percent_str": sample_breakdown["fee_percent_str"],
        "student_percent_str": sample_breakdown["student_percent_str"],
        "complete": round(100 * filled / len(fields)),
        "notes": notes,
        "stats": [("Applications sent", len(rows), ""), ("Accepted", len(accepted), ""),
                  ("Tasks completed", len(done), ""),
                  ("Completed task value", sum(t.budget_paise for t in done) // 100, "₹")],
    }


def notes_for(db: Session, user_id: int):
    return db.scalars(select(Notification).where(Notification.user_id == user_id)
                      .order_by(Notification.id.desc()).limit(6)).all()


def business_context(db: Session, user: User) -> dict:
    tasks = db.scalars(select(Task).where(Task.business_id == user.id).order_by(Task.id.desc())).all()
    counts = dict(db.execute(
        select(Application.task_id, func.count())
        .where(Application.task_id.in_([t.id for t in tasks]))
        .group_by(Application.task_id)
    ).all()) if tasks else {}
    payments = db.execute(
        select(Payment, Task).join(Task, Task.id == Payment.task_id)
        .where(Payment.payer_id == user.id, Payment.status == "paid").order_by(Payment.id.desc())
    ).all()
    fee_payments = [(p, t) for p, t in payments if p.payment_type == "finder_fee"]
    legacy_paid_ids = {t.id for p, t in payments if p.payment_type == "legacy"}
    unlocked_tasks = {t.id for t in tasks if t.match_unlocked}
    in_review_ids = set(
        db.scalars(
            select(Payment.task_id).where(
                Payment.payer_id == user.id,
                Payment.status == "review",
            )
        ).all()
    ) if tasks else set()
    fee_map = {t.id: finder_fee_paise(t.budget_paise) for t in tasks}
    checklist = [
        ("Fill in your business profile", db.get(BusinessProfile, user.id) is not None, "/dashboard#profile"),
        ("Post your first task", bool(tasks), "/post-task"),
        ("Accept a student", any(t.status in ("assigned", "submitted", "completed", "finalized") for t in tasks), "/dashboard"),
        ("Fund 100% upfront Escrow to unlock the match", bool(unlocked_tasks), "/payments"),
        ("Approve work or verify OTP to release escrow", any(t.status in ("completed", "finalized") for t in tasks), "/dashboard"),
        ("Finalize a task & complete escrow payout", any(t.status == "finalized" for t in tasks), "/dashboard"),
    ]
    waiting = db.execute(
        select(Application, User, Task).join(User, User.id == Application.student_id)
        .join(Task, Task.id == Application.task_id)
        .where(Task.business_id == user.id, Task.status == "open",
               Application.status.in_(("applied", "shortlisted")))
        .order_by(Application.id.desc()).limit(6)
    ).all()
    hires = db.execute(
        select(Application, User, Task).join(User, User.id == Application.student_id)
        .join(Task, Task.id == Application.task_id)
        .where(Task.business_id == user.id, Application.status == "accepted")
        .order_by(Application.id.desc())
    ).all()
    fees_owed_total = sum(
        fee_map[t.id] for t in tasks if t.status in PAYABLE and not t.match_unlocked
    )
    direct_owed_total = sum(
        t.budget_paise for t in tasks if t.status in PAYABLE and t.id not in legacy_paid_ids
    )
    paid_total = sum(
        p.amount_paise for p, _ in payments if p.payment_type in ("escrow", "finder_fee")
    )
    students = db.execute(
        select(StudentProfile, User).join(User, User.id == StudentProfile.user_id)
        .where(StudentProfile.verification_status == "verified").order_by(User.id.desc()).limit(6)
    ).all()
    task_ids = [t.id for t in tasks]
    sample_breakdown = escrow_breakdown(10000)
    return {
        "hires": hires,
        "paid_tasks": unlocked_tasks,
        "unlocked_tasks": unlocked_tasks,
        "in_review_ids": in_review_ids,
        "escrow_by_task": _escrow_by_task(db, task_ids),
        "open_dispute_task_ids": _open_dispute_task_ids(db, task_ids),
        "fee_map": fee_map,
        "fee_percent": sample_breakdown["fee_percent_str"],
        "fee_percent_str": sample_breakdown["fee_percent_str"],
        "student_percent_str": sample_breakdown["student_percent_str"],
        "fees_owed_total": fees_owed_total,
        "direct_owed_total": direct_owed_total,
        "owed_total": fees_owed_total,
        "students": students,
        "checklist": checklist,
        "waiting": waiting,
        "review": [t for t in tasks if t.status == "submitted"],
        "payments": payments,
        "paid_total": paid_total,
        "notes": notes_for(db, user.id),
        "tasks": tasks,
        "applicants": counts,
        "profile": db.get(BusinessProfile, user.id),
        "by_status": [(s, sum(t.status == s for t in tasks)) for s in STATUSES],
        "stats": [("Tasks posted", len(tasks), ""),
                  ("Applications received", sum(counts.values()), ""),
                  ("Waiting for your review", sum(t.status == "submitted" for t in tasks), ""),
                  ("Total budget posted", sum(t.budget_paise for t in tasks if t.status != "cancelled") // 100, "₹")],
    }


def admin_context(db: Session) -> dict:
    def pending(model):
        return db.execute(
            select(model, User).join(User, User.id == model.user_id)
            .where(model.verification_status == "pending")
        ).all()

    students, businesses = pending(StudentProfile), pending(BusinessProfile)
    roles = dict(db.execute(select(User.role, func.count()).group_by(User.role)).all())
    by_status = dict(db.execute(select(Task.status, func.count()).group_by(Task.status)).all())
    paid_fee_rows = db.scalars(
        select(Payment).where(
            Payment.status == "paid",
            Payment.payment_type.in_(("escrow", "finder_fee")),
        )
    ).all()
    finder_fee_total = sum(
        (p.platform_fee_paise if p.payment_type == "escrow" and p.platform_fee_paise is not None else p.amount_paise)
        for p in paid_fee_rows
    )
    upi_checks = db.execute(
        select(Payment, Task).join(Task, Task.id == Payment.task_id)
        .where(Payment.status == "review").order_by(Payment.id.asc())
    ).all()

    all_disputes = list(
        db.scalars(
            select(Dispute).order_by(Dispute.created_at.desc(), Dispute.id.desc())
        ).all()
    )
    dispute_task_ids = list({d.task_id for d in all_disputes})
    dispute_payment_ids = list({d.payment_id for d in all_disputes if d.payment_id is not None})
    tasks_map = (
        {t.id: t for t in db.scalars(select(Task).where(Task.id.in_(dispute_task_ids))).all()}
        if dispute_task_ids
        else {}
    )
    payments_map = (
        {p.id: p for p in db.scalars(select(Payment).where(Payment.id.in_(dispute_payment_ids))).all()}
        if dispute_payment_ids
        else {}
    )
    accepted_by_task: dict[int, list[User]] = {}
    if dispute_task_ids:
        for app_row, stu_user in db.execute(
            select(Application, User)
            .join(User, User.id == Application.student_id)
            .where(Application.task_id.in_(dispute_task_ids), Application.status == "accepted")
            .order_by(Application.id)
        ).all():
            accepted_by_task.setdefault(app_row.task_id, []).append(stu_user)

    related_user_ids: set[int] = set()
    for d in all_disputes:
        related_user_ids.add(d.opened_by_id)
        if d.resolved_by_admin_id:
            related_user_ids.add(d.resolved_by_admin_id)
        t_row = tasks_map.get(d.task_id)
        if t_row:
            related_user_ids.add(t_row.business_id)
    users_map = (
        {u.id: u for u in db.scalars(select(User).where(User.id.in_(related_user_ids))).all()}
        if related_user_ids
        else {}
    )

    open_disputes: list[dict] = []
    resolved_disputes: list[dict] = []
    for d in all_disputes:
        t_row = tasks_map.get(d.task_id)
        p_row = payments_map.get(d.payment_id) if d.payment_id is not None else None
        entry = {
            "dispute": d,
            "task": t_row,
            "payment": p_row,
            "business_user": users_map.get(t_row.business_id) if t_row else None,
            "accepted_students": accepted_by_task.get(d.task_id, []),
            "opened_by_user": users_map.get(d.opened_by_id),
            "resolved_by_admin": users_map.get(d.resolved_by_admin_id) if d.resolved_by_admin_id else None,
            "breakdown": escrow_breakdown(t_row.budget_paise) if t_row else escrow_breakdown(0),
        }
        if d.status == "open":
            open_disputes.append(entry)
        else:
            resolved_disputes.append(entry)

    held_payments = db.scalars(
        select(Payment).where(Payment.status == "paid", Payment.escrow_status == "held")
    ).all()
    held_escrow_count = len(held_payments)
    held_escrow_total_paise = sum(int(p.amount_paise or 0) for p in held_payments)
    now = datetime.now(UTC).replace(tzinfo=None)
    due_auto_release_count = (
        db.scalar(
            select(func.count())
            .select_from(Task)
            .where(
                Task.status == "submitted",
                Task.match_unlocked.is_(True),
                Task.auto_release_at.is_not(None),
                Task.auto_release_at <= now,
            )
        )
        or 0
    )
    sample_breakdown = escrow_breakdown(10000)

    return {
        "users": db.scalars(select(User).order_by(User.id.desc()).limit(50)).all(),
        "tasks": db.scalars(select(Task).order_by(Task.id.desc()).limit(50)).all(),
        "payments": db.execute(select(Payment, Task).join(Task, Task.id == Payment.task_id)
                               .order_by(Payment.id.desc()).limit(30)).all(),
        "upi_checks": upi_checks,
        "finder_fee_total": finder_fee_total,
        "students": students,
        "pending_students": students,
        "ai_configured": is_ai_configured(),
        "businesses": businesses,
        "open_disputes": open_disputes,
        "resolved_disputes": resolved_disputes,
        "open_dispute_count": len(open_disputes),
        "held_escrow_count": held_escrow_count,
        "held_escrow_total_paise": held_escrow_total_paise,
        "due_auto_release_count": int(due_auto_release_count),
        "fee_percent_str": sample_breakdown["fee_percent_str"],
        "student_percent_str": sample_breakdown["student_percent_str"],
        "by_status": [(s, by_status.get(s, 0)) for s in STATUSES],
        "log": db.scalars(select(AdminAuditLog).order_by(AdminAuditLog.id.desc()).limit(8)).all(),
        "stats": [("Students", roles.get("student", 0), ""), ("Businesses", roles.get("business", 0), ""),
                  ("Tasks", sum(by_status.values()), ""),
                  ("Waiting for verification", len(students) + len(businesses), "")],
    }


def show(request: Request, db: Session, user: User, error: str | None = None):
    if user.role == "student":
        context = student_context(db, user)
        context["location_presets"] = list(geo.STUDENT_LOCATION_PRESETS.items())
        context["user_loc"] = _resolve_user_loc(request, db, user)
    elif user.role == "business":
        context = business_context(db, user)
        context["business_location_presets"] = list(geo.CITY_PRESETS.items())
        context["location_presets"] = list(geo.CITY_PRESETS.items())
        context["user_loc"] = _resolve_user_loc(request, db, user)
    else:
        context = admin_context(db)
    return render(
        request,
        f"dashboard/{user.role}_dashboard.html",
        400 if error else 200,
        current_user=user,
        db=db,
        error=error,
        saved=request.query_params.get("saved"),
        **context,
    )


@router.get("/dashboard")
def dashboard(request: Request, user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    if not user:
        return go("/login")
    process_due_auto_releases(db)
    return show(request, db, user)


@router.post("/notifications/read")
def mark_read(
    request: Request, csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)
    for note in db.scalars(select(Notification).where(Notification.user_id == user.id)):
        note.is_read = True
    db.commit()
    return go("/dashboard")


@router.post("/dashboard/student-profile")
def save_student(
    request: Request,
    college_name: str = Form(""), degree_or_stream: str = Form(""),
    graduation_year: str = Form(""), skills_text: str = Form(""),
    portfolio_url: str = Form(""), id_proof_url: str = Form(""),
    preferred_payment_method: str = Form(""), payment_handle: str = Form(""),
    razorpay_account_id: str = Form(""),
    city: str = Form(""), pincode: str = Form(""),
    csrf_token: str = Form(""),
    user: User | None = Depends(current_user), db: Session = Depends(get_db),
):
    need_role(user, "student")
    check_csrf(request, csrf_token)
    clean_rzp_acc = razorpay_account_id.strip()
    if clean_rzp_acc and not _RAZORPAY_ACCOUNT_RE.fullmatch(clean_rzp_acc):
        return show(
            request,
            db,
            user,
            "Razorpay Route account ID must start with 'acc_' followed by 10 to 32 letters or digits (e.g. acc_AbCd1234EfGh56).",
        )
    try:
        data = StudentProfileUpsert(**clean({
            "college_name": college_name, "degree_or_stream": degree_or_stream,
            "graduation_year": graduation_year, "skills_text": skills_text,
            "portfolio_url": portfolio_url, "id_proof_url": id_proof_url,
            "preferred_payment_method": preferred_payment_method,
            "payment_handle": payment_handle,
            "razorpay_account_id": clean_rzp_acc,
            "city": city, "pincode": pincode,
        })).model_dump()
    except (ValidationError, ValueError):
        return show(request, db, user, "Check your details: fill college, stream, skills, and city, use a graduation year from 1990 to 2035, choose a valid payment method, and start links with https://")

    mod_err = moderation.check_content(
        college_name, degree_or_stream, skills_text, city, payment_handle
    )
    if mod_err:
        return show(request, db, user, mod_err)

    existing = db.get(StudentProfile, user.id)
    if not (existing and existing.location_source == "gps"):
        keep_campus = bool(
            existing
            and existing.location_source == "campus"
            and existing.lat is not None
            and existing.lng is not None
            and existing.city == data.get("city")
            and existing.pincode == data.get("pincode")
        )
        if not keep_campus and (data.get("city") or data.get("pincode")):
            preset = (
                geo.resolve_location_preset(data.get("city") or "")
                or geo.resolve_location_preset(data.get("pincode") or "")
            )
            if preset:
                data["lat"] = geo.round_coord(preset["lat"], 2)
                data["lng"] = geo.round_coord(preset["lng"], 2)
                data["location_source"] = "manual"
                data["location_updated_at"] = datetime.now(UTC).replace(tzinfo=None)
    return save(db, StudentProfile, user.id, data)


@router.post("/dashboard/business-profile")
def save_business(
    request: Request,
    legal_name: str = Form(""), display_name: str = Form(""), address_line: str = Form(""),
    city: str = Form(""), state: str = Form(""), pincode: str = Form(""),
    contact_phone: str = Form(""), gst_or_reg_number: str = Form(""), website_url: str = Form(""),
    csrf_token: str = Form(""),
    user: User | None = Depends(current_user), db: Session = Depends(get_db),
):
    need_role(user, "business")
    check_csrf(request, csrf_token)
    try:
        data = BusinessProfileUpsert(**clean({
            "legal_name": legal_name, "display_name": display_name, "address_line": address_line,
            "city": city, "state": state, "pincode": pincode, "contact_phone": contact_phone,
            "gst_or_reg_number": gst_or_reg_number, "website_url": website_url,
        })).model_dump()
    except (ValidationError, ValueError):
        return show(request, db, user, "Check your details: legal name, display name, full address (5+ chars), city, state, a valid 6-digit Indian pincode, and a valid 10-digit business phone are required, and website links must start with https://")

    mod_err = moderation.check_content(legal_name, display_name, address_line, city, state)
    if mod_err:
        return show(request, db, user, mod_err)

    existing = db.get(BusinessProfile, user.id)
    if not (existing and existing.location_source == "gps"):
        preset = (
            geo.resolve_location_preset(data.get("city") or "", allow_campuses=False)
            or geo.resolve_location_preset(data.get("pincode") or "", allow_campuses=False)
        )
        if preset:
            data["lat"] = float(preset["lat"])
            data["lng"] = float(preset["lng"])
            data["location_source"] = "manual"
            data["location_updated_at"] = datetime.now(UTC).replace(tzinfo=None)
    return save(db, BusinessProfile, user.id, data)


def save(db: Session, model, user_id: int, data: dict):
    profile = db.get(model, user_id)
    if not profile:
        db.add(model(user_id=user_id, **data))
    else:
        if model is StudentProfile:
            skip = {
                "preferred_payment_method",
                "payment_handle",
                "razorpay_account_id",
                "city",
                "pincode",
                "lat",
                "lng",
                "location_source",
                "location_updated_at",
            }
        else:
            skip = {"lat", "lng", "location_source", "location_updated_at"}
        changed = any(getattr(profile, k) != v for k, v in data.items() if k not in skip)
        for k, v in data.items():
            setattr(profile, k, v)
        if changed:  # edited verification details must be checked again
            profile.verification_status = "pending"
            if model is StudentProfile:
                profile.verified_by_admin_id = None
                profile.verified_at = None
                if hasattr(profile, "ai_id_status"):
                    profile.ai_id_status = None
                    profile.ai_id_confidence = None
                    profile.ai_id_notes = None
                    profile.ai_id_checked_at = None
    db.commit()
    invalidate_leaderboard_cache()
    return go("/dashboard?saved=profile")


@router.post("/dashboard/verify/{kind}/{user_id}")
def verify(
    request: Request, kind: str, user_id: int,
    decision: str = Form(...), csrf_token: str = Form(""),
    user: User | None = Depends(current_user), db: Session = Depends(get_db),
):
    need_role(user, "admin")
    check_csrf(request, csrf_token)
    model = {"student": StudentProfile, "business": BusinessProfile}.get(kind)
    profile = db.get(model, user_id) if model else None
    if not profile or decision not in ("verified", "rejected"):
        raise HTTPException(status_code=404, detail="Nothing to verify")
    profile.verification_status = decision
    if kind == "student":
        profile.verified_by_admin_id = user.id
        profile.verified_at = datetime.now(UTC).replace(tzinfo=None)
    db.add(AdminAuditLog(admin_id=user.id, action=f"{kind}_{decision}",
                         target_type=f"{kind}_profile", target_id=user_id))
    db.add(Notification(user_id=user_id, message=f"Your {kind} verification is now: {decision}",
                        is_read=False))
    db.commit()
    invalidate_leaderboard_cache()
    return go("/dashboard?saved=" + decision)


@router.get("/notifications")
def notifications(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    notes = db.scalars(select(Notification).where(Notification.user_id == user.id)
                       .order_by(Notification.id.desc()).limit(100)).all()
    return render(request, "dashboard/notifications.html", current_user=user, db=db, notes=notes)


def account_page(request: Request, db: Session, user: User, status: int = 200, **context):
    has_google_login = db.scalar(
        select(GoogleIdentity.google_sub).where(GoogleIdentity.user_id == user.id)
    ) is not None
    return render(
        request, "dashboard/account.html", status, current_user=user, db=db,
        has_google_login=has_google_login, **context,
    )


@router.get("/account")
def account(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    return account_page(request, db, user, saved=request.query_params.get("saved"))


@router.post("/account/name")
def change_name(
    request: Request, name: str = Form(""), csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)
    name = name.strip()
    if not 2 <= len(name) <= 120:
        return account_page(request, db, user, 400, error="A name needs 2 to 120 characters.")
    mod_err = moderation.check_content(name)
    if mod_err:
        return account_page(request, db, user, 400, error=mod_err)
    user.name = name
    db.commit()
    invalidate_leaderboard_cache()
    return go("/account?saved=name")


@router.post("/account/password")
def change_password(
    request: Request, current: str = Form(""), new: str = Form(""), confirm: str = Form(""),
    csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)
    rate_limit(request, "pw_change", 8, 60, subject=str(user.id))
    has_google_login = db.scalar(
        select(GoogleIdentity.google_sub).where(GoogleIdentity.user_id == user.id)
    ) is not None
    if not has_google_login and not verify_password(current, user.password_hash):
        return account_page(request, db, user, 400, error="Your current password is not right.")
    if new != confirm:
        return account_page(request, db, user, 400, error="New passwords do not match.")
    strength_error = validate_password_strength(new)
    if strength_error:
        return account_page(request, db, user, 400, error=strength_error)
    user.password_hash = hash_password(new)
    user.token_version = int(getattr(user, "token_version", 1) or 1) + 1
    db.commit()
    max_age = session_max_age(user.role)
    token = create_session_token(
        user.id,
        user.role,
        token_version=user.token_version,
        max_age_seconds=max_age,
    )
    resp = go("/account?saved=password")
    resp.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        samesite="lax",
        secure=SECURE_COOKIES,
        max_age=max_age,
    )
    return resp
