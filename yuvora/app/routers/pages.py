"""Pages people browse: home, explore, post a task, task page, talent, profiles, legal, about."""

import math
import os
import random
from collections.abc import Iterable
from datetime import UTC, datetime
from urllib.parse import urlencode

import app.routers.payments as pay
import app.services.geo as geo
from app.core.database import get_db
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
from app.core.web import (
    CATEGORIES,
    CATEGORY_LIST,
    category,
    current_user,
    details,
    go,
    matched_skills,
    need_role,
    render,
    require_user,
)
from app.routers.actions import OTP_MAX_ATTEMPTS
from app.routers.payments import (
    active_escrow_payment,
    escrow_breakdown,
    finder_fee_paise,
    format_fee_percent,
    get_escrow_auto_release_hours,
    is_razorpay_route_enabled,
    pending_upi,
    process_due_auto_releases,
    upi_details,
)
from app.services.ai_assistant import is_ai_configured
from app.services.leaderboard import build_leaderboard_data
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

router = APIRouter()
VALID_RADII = ("2", "5", "10", "25")
DEFAULT_PER_PAGE = 18


def _valid_coords(lat, lng) -> tuple[float, float] | None:
    if lat is None or lng is None or isinstance(lat, bool) or isinstance(lng, bool):
        return None
    if isinstance(lat, str) and not lat.strip():
        return None
    if isinstance(lng, str) and not lng.strip():
        return None
    try:
        lat_f = float(lat)
        lng_f = float(lng)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat_f) and math.isfinite(lng_f)):
        return None
    if not (-90.0 <= lat_f <= 90.0 and -180.0 <= lng_f <= 180.0):
        return None
    return (lat_f, lng_f)


def _resolve_user_loc(request: Request, db: Session, user: User | None) -> dict | None:
    sess = request.session.get("loc") if hasattr(request, "session") else None
    sess_dict = sess if isinstance(sess, dict) else None
    if user:
        profile = None
        if user.role == "student":
            profile = db.get(StudentProfile, user.id)
        elif user.role == "business":
            profile = db.get(BusinessProfile, user.id)
        if profile and profile.lat is not None and profile.lng is not None:
            coords = _valid_coords(profile.lat, profile.lng)
            if coords:
                sess_label = None
                if (
                    sess_dict
                    and sess_dict.get("label")
                    and sess_dict.get("lat") == coords[0]
                    and sess_dict.get("lng") == coords[1]
                ):
                    sess_label = str(sess_dict["label"])
                label = sess_label or (profile.city or "").strip() or "your location"
                return {
                    "lat": coords[0],
                    "lng": coords[1],
                    "label": label,
                    "source": profile.location_source or "manual",
                }
    if sess_dict:
        coords = _valid_coords(sess_dict.get("lat"), sess_dict.get("lng"))
        if coords:
            label = str(sess_dict.get("label") or sess_dict.get("city") or "your location")
            return {
                "lat": coords[0],
                "lng": coords[1],
                "label": label,
                "source": str(sess_dict.get("source") or "manual"),
            }
    return None


def _paginate(request: Request, items: list, page_num: int, per_page: int = DEFAULT_PER_PAGE) -> tuple[list, dict]:
    total = len(items)
    total_pages = max(1, (total + per_page - 1) // per_page)
    cur = max(1, min(int(page_num or 1), total_pages))
    start = (cur - 1) * per_page
    sliced = items[start : start + per_page]

    base_params = [
        (k, v)
        for k, v in request.query_params.multi_items()
        if k != "page" and v != ""
    ]

    def _page_url(target_page: int) -> str:
        params = [*base_params, ("page", str(target_page))]
        return f"{request.url.path}?{urlencode(params)}"

    has_prev = cur > 1
    has_next = cur < total_pages
    pagination = {
        "page": cur,
        "per_page": per_page,
        "total": total,
        "total_pages": total_pages,
        "pages": total_pages,
        "has_prev": has_prev,
        "has_next": has_next,
        "prev_page": cur - 1 if has_prev else None,
        "next_page": cur + 1 if has_next else None,
        "prev_url": _page_url(cur - 1) if has_prev else None,
        "next_url": _page_url(cur + 1) if has_next else None,
    }
    return sliced, pagination


def _build_direct_payments(db: Session, task: Task, accepted_users: list[User]) -> list[dict]:
    if not accepted_users:
        return []
    profs = {
        p.user_id: p
        for p in db.scalars(
            select(StudentProfile).where(
                StudentProfile.user_id.in_([u.id for u in accepted_users])
            )
        ).all()
    }
    items: list[dict] = []
    for u in accepted_users:
        profile = profs.get(u.id)
        handle = (profile.payment_handle or "").strip() if profile and profile.payment_handle else None
        pref = profile.preferred_payment_method if profile else None
        if pref == "upi" and handle:
            upi = pay.student_upi_details(task, u.name, handle)
            method = "upi"
            is_cash_default = False
        elif pref in ("bank_transfer", "other"):
            upi = None
            method = pref
            is_cash_default = False
        else:
            upi = None
            method = "cash"
            is_cash_default = True
        items.append({
            "student": u,
            "method": method,
            "handle": handle,
            "upi": upi,
            "is_cash_default": is_cash_default,
        })
    return items


def applicant_counts(db: Session, task_ids: Iterable[int] | None = None) -> dict[int, int]:
    stmt = select(Application.task_id, func.count()).group_by(Application.task_id)
    if task_ids is not None:
        ids = list(set(task_ids))
        if not ids:
            return {}
        stmt = stmt.where(Application.task_id.in_(ids))
    return dict(db.execute(stmt).all())


def business_names(db: Session, business_ids: Iterable[int] | None = None) -> dict[int, str]:
    user_stmt = select(User.id, User.name).where(User.role == "business")
    prof_stmt = select(BusinessProfile.user_id, BusinessProfile.display_name)
    if business_ids is not None:
        ids = list(set(business_ids))
        if not ids:
            return {}
        user_stmt = user_stmt.where(User.id.in_(ids))
        prof_stmt = prof_stmt.where(BusinessProfile.user_id.in_(ids))
    names = dict(db.execute(user_stmt).all())
    names.update(dict(db.execute(prof_stmt).all()))
    return names


@router.get("/")
def home(request: Request, user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    if user and user.role == "business":
        return go("/dashboard")
    open_tasks = db.scalars(select(Task).where(Task.status == "open").order_by(Task.id.desc())).all()
    counts = {}
    for t in open_tasks:
        counts[category(t)] = counts.get(category(t), 0) + 1
    featured = open_tasks[:8]
    star = max(open_tasks, key=lambda t: t.budget_paise, default=None)
    needed_biz = {t.business_id for t in featured}
    if star:
        needed_biz.add(star.business_id)
    return render(
        request, "public/index.html", current_user=user, db=db,
        open_count=len(open_tasks),
        star=star,
        tasks=featured,
        counts=applicant_counts(db, [t.id for t in featured]),
        open_value=sum(t.budget_paise for t in open_tasks),
        names=business_names(db, needed_biz),
        categories=[(name, counts.get(name, 0)) for name in CATEGORIES],
    )


@router.get("/explore")
def explore(
    request: Request, q: str = "", cat: str = "", budget: str = "", status: str = "open",
    sort: str = "new", mode: str = "", radius: str = "", lat: str = "", lng: str = "",
    page: int = 1,
    user: User | None = Depends(current_user), db: Session = Depends(get_db),
):
    if user and user.role == "business":  # businesses search students, not other people's jobs
        return go("/talent?" + urlencode({"q": q}))
    stmt = select(Task).order_by(Task.id.desc())
    if status != "all":
        stmt = stmt.where(Task.status == status)
    limits = {"low": (0, 80000), "mid": (80000, 150001), "high": (150001, 10**12)}
    if budget in limits:
        low, high = limits[budget]
        stmt = stmt.where(Task.budget_paise >= low, Task.budget_paise < high)
    tasks = list(db.scalars(stmt).all())
    if cat:
        tasks = [t for t in tasks if category(t) == cat]

    word = q.strip().lower()
    names: dict[int, str] | None = None
    if word:
        names = business_names(db, {t.business_id for t in tasks})
        tasks = [t for t in tasks
                 if word in f"{t.title} {t.description} {t.location_label or ''} {names.get(t.business_id, '')}".lower()]
    if mode:
        tasks = [t for t in tasks if details(t)["mode"] == mode]

    user_loc = _resolve_user_loc(request, db, user)
    query_coords = _valid_coords(lat, lng)
    if query_coords:
        q_lat, q_lng = query_coords
        if not (user_loc and user_loc["lat"] == q_lat and user_loc["lng"] == q_lng):
            user_loc = {"lat": q_lat, "lng": q_lng, "label": "selected location", "source": "manual"}

    biz_ids = list({t.business_id for t in tasks})
    biz_coords: dict[int, tuple[float, float]] = {}
    if biz_ids and user_loc:
        for uid, blat, blng in db.execute(
            select(BusinessProfile.user_id, BusinessProfile.lat, BusinessProfile.lng)
            .where(BusinessProfile.user_id.in_(biz_ids))
        ).all():
            c = _valid_coords(blat, blng)
            if c:
                biz_coords[uid] = c

    task_details = {t.id: details(t) for t in tasks}
    distances: dict[int, str] = {}
    dist_km_map: dict[int, float | None] = {}
    if user_loc:
        u_lat, u_lng = user_loc["lat"], user_loc["lng"]
        for t in tasks:
            t_mode = task_details[t.id]["mode"]
            coords = _valid_coords(t.lat, t.lng)
            if coords is None and t_mode in ("On-site", "Hybrid"):
                coords = biz_coords.get(t.business_id)
            if coords is not None:
                d_km = geo.haversine_km(u_lat, u_lng, coords[0], coords[1])
                dist_km_map[t.id] = d_km
                distances[t.id] = geo.format_distance(d_km)
            else:
                dist_km_map[t.id] = None

    if radius in VALID_RADII and user_loc:
        max_km = float(radius)
        keep_remote = mode not in ("On-site", "Hybrid")
        filtered = []
        for t in tasks:
            t_mode = task_details[t.id]["mode"]
            if t_mode == "Remote":
                if keep_remote:
                    filtered.append(t)
            else:
                d_km = dist_km_map.get(t.id)
                if d_km is not None and d_km <= max_km:
                    filtered.append(t)
        tasks = filtered

    if sort == "pay":
        tasks.sort(key=lambda t: t.budget_paise, reverse=True)
    elif sort == "due":
        def closeness(t):
            days = task_details[t.id]["days"]
            return days if days is not None and days >= 0 else 10**6
        tasks.sort(key=closeness)
    elif sort == "near" and user_loc:
        filtered_biz_ids = list({t.business_id for t in tasks})
        biz_verified = set(
            db.scalars(
                select(BusinessProfile.user_id).where(
                    BusinessProfile.user_id.in_(filtered_biz_ids),
                    BusinessProfile.verification_status == "verified",
                )
            ).all()
        ) if filtered_biz_ids else set()
        stu_prof = db.get(StudentProfile, user.id) if (user and user.role == "student") else None
        stu_skills = stu_prof.skills_text if stu_prof else ""
        now = datetime.now(UTC).replace(tzinfo=None)

        def near_key(t: Task):
            td = task_details[t.id]
            is_remote = td["mode"] == "Remote"
            d_km = dist_km_map.get(t.id)
            req_skills = td["skills"]
            if req_skills and stu_skills:
                skill_ratio = len(matched_skills(t, stu_skills)) / len(req_skills)
            else:
                skill_ratio = 0.0
            created = t.created_at.replace(tzinfo=None) if (t.created_at and t.created_at.tzinfo) else t.created_at
            age_days = max(0.0, (now - created).total_seconds() / 86400.0) if created else 0.0
            score = geo.proximity_rank_score(
                d_km, skill_ratio, t.business_id in biz_verified, age_days, is_remote
            )
            if not is_remote and d_km is not None and d_km <= 25.0:
                tier = 2
            elif is_remote:
                tier = 1
            else:
                tier = 0
            return (tier, score, t.id)

        tasks.sort(key=near_key, reverse=True)

    page_tasks, pagination = _paginate(request, tasks, page, per_page=DEFAULT_PER_PAGE)
    page_task_ids = [t.id for t in page_tasks]
    if names is None:
        names = business_names(db, {t.business_id for t in page_tasks})

    applied = set()
    if user and user.role == "student" and page_task_ids:
        applied = set(
            db.scalars(
                select(Application.task_id).where(
                    Application.student_id == user.id,
                    Application.task_id.in_(page_task_ids),
                )
            )
        )
    return render(
        request, "tasks/explore.html", current_user=user, db=db, tasks=page_tasks, names=names,
        applied=applied, counts=applicant_counts(db, page_task_ids), mode=mode, q=q, cat=cat,
        budget=budget, status=status, sort=sort, radius=radius,
        distances=distances, user_loc=user_loc, pagination=pagination,
        location_presets=list(geo.STUDENT_LOCATION_PRESETS.items()),
        categories=list(CATEGORY_LIST),
    )


@router.get("/post-task")
def post_task(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    need_role(user, "business")
    business_profile = db.get(BusinessProfile, user.id)
    profile_complete = bool(
        business_profile
        and all(
            (getattr(business_profile, field, None) or "").strip()
            for field in ("legal_name", "address_line", "city", "state", "pincode", "contact_phone")
        )
    )
    sample_breakdown = escrow_breakdown(10000)
    return render(
        request,
        "tasks/post_task.html",
        current_user=user,
        db=db,
        categories=list(CATEGORY_LIST),
        business_profile=business_profile,
        profile_complete=profile_complete,
        fee_percent=sample_breakdown["fee_percent_str"],
        fee_percent_str=sample_breakdown["fee_percent_str"],
        student_percent_str=sample_breakdown["student_percent_str"],
        auto_release_window_hours=get_escrow_auto_release_hours(),
        ai_configured=is_ai_configured(),
    )


def render_task_page(
    request: Request,
    db: Session,
    task_id: int,
    user: User | None,
    generated_otps: dict[int, str] | None = None,
    otp_error: str | None = None,
    notice: str | None = None,
    status_code: int = 200,
):
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if process_due_auto_releases(db, task_id=task.id) > 0:
        db.refresh(task)
    owner = bool(user and user.id == task.business_id)
    if user and user.role == "business" and not owner:
        raise HTTPException(status_code=403, detail="This task belongs to another business")
    manager = owner or bool(user and user.role == "admin")
    mine = user.id if user and user.role == "student" else None

    all_apps = db.execute(
        select(Application, User).join(User, User.id == Application.student_id)
        .where(Application.task_id == task_id).order_by(Application.id)
    ).all()
    subs = db.execute(
        select(Submission, User).join(User, User.id == Submission.student_id)
        .where(Submission.task_id == task_id).order_by(Submission.version.desc())
    ).all()
    my_app = next((a for a, u in all_apps if u.id == mine), None)
    accepted_students = [(a, u) for a, u in all_apps if a.status == "accepted"]
    accepted = len(accepted_students)
    # Only the owner and admins see everyone's work. Students see their own.
    if manager:
        apps = all_apps
    else:
        apps = [(a, u) for a, u in all_apps if u.id == mine]
        subs = [(s, u) for s, u in subs if u.id == mine]

    unlocked = bool(task.match_unlocked)
    finalized = task.status == "finalized"
    paid = unlocked
    legacy_paid = False
    if not unlocked:
        legacy_paid = (
            db.scalar(
                select(func.count()).select_from(Payment).where(
                    Payment.task_id == task_id,
                    Payment.status == "paid",
                    Payment.payment_type == "legacy",
                )
            ) > 0
        )

    escrow_pay = active_escrow_payment(db, task.id)
    breakdown = escrow_breakdown(task.budget_paise)
    pending_upi_pay = pending_upi(db, task.id)
    all_task_disputes = list(
        db.scalars(
            select(Dispute)
            .where(Dispute.task_id == task.id)
            .order_by(Dispute.created_at.desc(), Dispute.id.desc())
        ).all()
    )
    open_dispute_row = next((d for d in all_task_disputes if d.status == "open"), None)
    dispute_user_ids = {d.opened_by_id for d in all_task_disputes} | {
        d.resolved_by_admin_id for d in all_task_disputes if d.resolved_by_admin_id
    }
    dispute_users_map = (
        dict(db.execute(select(User.id, User.name).where(User.id.in_(dispute_user_ids))).all())
        if dispute_user_ids
        else {}
    )

    is_accepted_student = bool(
        user is not None
        and user.role == "student"
        and any(a.student_id == user.id and a.status == "accepted" for a, _ in all_apps)
    )
    is_owner = bool(user is not None and user.role == "business" and task.business_id == user.id)
    escrow_status = (
        escrow_pay.escrow_status
        if escrow_pay
        else ("pending_funding" if pending_upi_pay else "unfunded")
    )
    can_dispute = bool(
        (is_owner or is_accepted_student)
        and task.match_unlocked
        and task.status not in ("finalized", "cancelled")
        and escrow_pay
        and escrow_pay.escrow_status == "held"
        and not open_dispute_row
    )
    can_approve_release = bool(
        is_owner
        and task.match_unlocked
        and task.status in ("assigned", "submitted", "completed")
        and escrow_pay
        and escrow_pay.escrow_status == "held"
        and not open_dispute_row
    )
    auto_release_window_hours = get_escrow_auto_release_hours()
    auto_release_at = task.auto_release_at if task.status == "submitted" else None
    auto_release_hours_left: int | None = None
    if (
        task.status == "submitted"
        and auto_release_at
        and escrow_status == "held"
        and not open_dispute_row
    ):
        ar_naive = (
            auto_release_at.replace(tzinfo=None)
            if auto_release_at.tzinfo
            else auto_release_at
        )
        remaining_sec = (ar_naive - datetime.now(UTC).replace(tzinfo=None)).total_seconds()
        auto_release_hours_left = max(0, math.ceil(remaining_sec / 3600.0))
    can_view_disputes = bool(manager or is_accepted_student)

    biz_profile_for_task = db.get(BusinessProfile, task.business_id)
    business_contact = None
    if unlocked and (manager or (my_app and my_app.status == "accepted")):
        biz_user = db.get(User, task.business_id)
        addr_parts = []
        if biz_profile_for_task:
            for part in (
                biz_profile_for_task.address_line,
                biz_profile_for_task.city,
                biz_profile_for_task.pincode,
            ):
                if part and part.strip():
                    addr_parts.append(part.strip())
        business_contact = {
            "email": biz_user.email if biz_user else "",
            "phone": biz_profile_for_task.contact_phone if biz_profile_for_task else "",
            "address": ", ".join(addr_parts),
        }

    task_distance = ""
    if user and user.role == "student":
        user_loc = _resolve_user_loc(request, db, user)
        if user_loc:
            t_coords = _valid_coords(task.lat, task.lng)
            if t_coords is None and details(task)["mode"] in ("On-site", "Hybrid") and biz_profile_for_task:
                t_coords = _valid_coords(biz_profile_for_task.lat, biz_profile_for_task.lng)
            if t_coords is not None:
                task_distance = geo.format_distance(
                    geo.haversine_km(user_loc["lat"], user_loc["lng"], t_coords[0], t_coords[1])
                )

    student_emails = (
        {u.id: u.email for _, u in accepted_students}
        if unlocked and manager
        else {}
    )
    student_payment_prefs = {}
    direct_pay_map = {}
    if unlocked and manager and accepted_students:
        accepted_users = [u for _, u in accepted_students]
        profs = db.scalars(
            select(StudentProfile).where(
                StudentProfile.user_id.in_([u.id for u in accepted_users])
            )
        ).all()
        for prof in profs:
            if prof.preferred_payment_method or prof.payment_handle:
                student_payment_prefs[prof.user_id] = {
                    "method": prof.preferred_payment_method,
                    "handle": prof.payment_handle,
                }
        direct_pay_map = {
            item["student"].id: item
            for item in _build_direct_payments(db, task, accepted_users)
        }

    visible_student_ids = (
        [u.id for _, u in accepted_students]
        if manager
        else ([mine] if my_app and my_app.status == "accepted" and mine is not None else [])
    )
    otp_state = {}
    if visible_student_ids:
        now = datetime.now(UTC).replace(tzinfo=None)
        otp_rows = db.scalars(
            select(TaskOTP)
            .where(TaskOTP.task_id == task_id, TaskOTP.student_id.in_(visible_student_ids))
            .order_by(TaskOTP.id.desc())
        ).all()
        for sid in visible_student_ids:
            rows_for = [o for o in otp_rows if o.student_id == sid]
            verified_row = next((o for o in rows_for if o.verified_at is not None), None)
            active_row = next((o for o in rows_for if o.is_active and o.verified_at is None), None)
            exp = None
            is_active = False
            attempts = 0
            if active_row:
                exp = active_row.expires_at.replace(tzinfo=None) if active_row.expires_at and active_row.expires_at.tzinfo else active_row.expires_at
                attempts = active_row.attempts
                is_active = bool(exp and now < exp and active_row.attempts < OTP_MAX_ATTEMPTS)
            elif verified_row:
                attempts = verified_row.attempts
            elif rows_for:
                attempts = rows_for[0].attempts
            otp_state[sid] = {
                "verified": verified_row is not None,
                "verified_at": verified_row.verified_at if verified_row else None,
                "active": is_active,
                "expires_at": exp if not verified_row else None,
                "attempts": attempts,
                "max_attempts": OTP_MAX_ATTEMPTS,
            }

    skill_user_ids = {u.id for _, u in apps}
    if mine is not None:
        skill_user_ids.add(mine)
    skills = (
        dict(
            db.execute(
                select(StudentProfile.user_id, StudentProfile.skills_text).where(
                    StudentProfile.user_id.in_(skill_user_ids)
                )
            ).all()
        )
        if skill_user_ids
        else {}
    )
    matches = {u.id: matched_skills(task, skills.get(u.id)) for _, u in apps}
    if user and user.role == "business":
        similar = []
    else:
        task_cat = category(task)
        similar = [
            t
            for t in db.scalars(
                select(Task).where(Task.status == "open", Task.id != task_id).order_by(Task.id.desc())
            )
            if category(t) == task_cat
        ][:3]
    names = business_names(db, {task.business_id} | {t.business_id for t in similar})
    order = {"open": 1, "assigned": 2, "submitted": 3, "completed": 4, "finalized": 5, "cancelled": 0}
    step = order.get(task.status, 0)
    steps = [
        ("Posted", True),
        ("Student chosen", step >= 2),
        ("Match unlocked", unlocked),
        ("Work approved", step >= 4),
        ("Finalized", finalized),
    ]
    return render(
        request, "tasks/task_detail.html", status_code=status_code,
        matches=matches, similar=similar, steps=steps,
        names=names, categories=list(CATEGORY_LIST),
        my_match=matched_skills(task, skills.get(mine)), current_user=user, db=db, task=task,
        business=names.get(task.business_id, "A business"),
        applications=apps, submissions=subs, my_app=my_app, accepted=accepted,
        accepted_students=accepted_students if manager else [],
        owner=owner, manager=manager, paid=paid, unlocked=unlocked,
        finalized=finalized, legacy_paid=legacy_paid,
        fee_paise=finder_fee_paise(task.budget_paise),
        fee_percent=breakdown["fee_percent_str"],
        fee_percent_str=breakdown["fee_percent_str"],
        student_percent_str=breakdown["student_percent_str"],
        min_fee_paise=pay.get_min_fee_paise(),
        upi_waiting=pending_upi_pay if manager else None,
        escrow_pay=escrow_pay,
        escrow=breakdown,
        breakdown=breakdown,
        escrow_status=escrow_status,
        task_disputes=all_task_disputes if can_view_disputes else [],
        open_dispute=open_dispute_row if can_view_disputes else None,
        dispute_users=dispute_users_map if can_view_disputes else {},
        is_accepted_student=is_accepted_student,
        is_owner=is_owner,
        can_dispute=can_dispute,
        can_approve_release=can_approve_release,
        auto_release_at=auto_release_at,
        auto_release_hours_left=auto_release_hours_left,
        auto_release_window_hours=auto_release_window_hours,
        business_contact=business_contact,
        task_distance=task_distance,
        student_emails=student_emails,
        student_payment_prefs=student_payment_prefs,
        direct_pay_map=direct_pay_map,
        otp_state=otp_state,
        generated_otps=generated_otps if (owner and generated_otps) else {},
        otp_error=otp_error,
        notice=notice,
    )


@router.get("/tasks/{task_id}/view")
def view_task(
    request: Request, task_id: int,
    user: User | None = Depends(current_user), db: Session = Depends(get_db),
):
    return render_task_page(request, db, task_id, user)


@router.get("/talent")
def talent(
    request: Request, q: str = "", sort: str = "name", radius: str = "", page: int = 1,
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    rows = list(db.execute(
        select(StudentProfile, User).join(User, User.id == StudentProfile.user_id)
        .where(StudentProfile.verification_status == "verified").order_by(User.name)
    ).all())
    word = q.strip().lower()
    if word:
        rows = [(p, u) for p, u in rows
                if word in f"{u.name} {p.skills_text} {p.college_name} {p.degree_or_stream} {p.city or ''}".lower()]

    user_loc = _resolve_user_loc(request, db, user)
    distances: dict[int, str] = {}
    dist_km_map: dict[int, float | None] = {}
    if user_loc:
        u_lat, u_lng = user_loc["lat"], user_loc["lng"]
        for p, u in rows:
            coords = _valid_coords(p.lat, p.lng)
            if coords is not None:
                d_km = geo.haversine_km(u_lat, u_lng, coords[0], coords[1])
                dist_km_map[u.id] = d_km
                distances[u.id] = geo.format_distance(d_km)
            else:
                dist_km_map[u.id] = None

    if radius in VALID_RADII and user_loc:
        max_km = float(radius)
        rows = [
            (p, u)
            for p, u in rows
            if dist_km_map.get(u.id) is not None and dist_km_map[u.id] <= max_km
        ]

    if sort == "near" and user_loc:
        rows.sort(
            key=lambda pair: (
                dist_km_map.get(pair[1].id) is None,
                dist_km_map.get(pair[1].id) if dist_km_map.get(pair[1].id) is not None else float("inf"),
                pair[1].name.lower(),
            )
        )

    page_rows, pagination = _paginate(request, rows, page, per_page=DEFAULT_PER_PAGE)
    return render(
        request, "public/talent.html", current_user=user, db=db, students=page_rows, q=q,
        distances=distances, sort=sort, radius=radius, user_loc=user_loc,
        pagination=pagination,
        business_location_presets=list(geo.CITY_PRESETS.items()),
        location_presets=list(geo.CITY_PRESETS.items()),
    )


@router.get("/leaderboard")
def leaderboard(
    request: Request,
    verified: int = 0,
    user: User | None = Depends(current_user),
    db: Session = Depends(get_db),
):
    data = build_leaderboard_data(db, verified_only=bool(verified))
    return render(
        request,
        "public/leaderboard.html",
        current_user=user,
        db=db,
        students=data["students"],
        businesses=data["businesses"],
        summary=data["summary"],
        verified_only=data["verified_only"],
    )


@router.get("/students/{student_id}")
def student_profile(
    request: Request, student_id: int,
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    student = db.get(User, student_id)
    profile = db.get(StudentProfile, student_id)
    if not student or student.role != "student":
        raise HTTPException(status_code=404, detail="Student not found")
    visible = bool(profile and profile.verification_status == "verified")
    applied_to_me = db.scalar(
        select(func.count()).select_from(Application).join(Task, Task.id == Application.task_id)
        .where(Application.student_id == student_id, Task.business_id == user.id))
    if not (visible or applied_to_me or user.id == student_id or user.role == "admin"):
        raise HTTPException(status_code=404, detail="This profile is not public yet")
    done = db.scalars(
        select(Task).join(Application, Application.task_id == Task.id)
        .where(Application.student_id == student_id, Application.status == "accepted",
               Task.status.in_(("completed", "finalized")))
    ).all()
    finished = len(done)
    if user.role == "business":
        done = [t for t in done if t.business_id == user.id]
    can_see_email = user.id == student_id or user.role == "admin"
    if not can_see_email and user.role == "business":
        unlocked_for_me = db.scalar(
            select(func.count()).select_from(Application)
            .join(Task, Task.id == Application.task_id)
            .where(
                Application.student_id == student_id,
                Application.status == "accepted",
                Task.business_id == user.id,
                Task.match_unlocked.is_(True),
            )
        )
        can_see_email = bool(unlocked_for_me)
    student_payment = (
        {"method": profile.preferred_payment_method, "handle": profile.payment_handle}
        if can_see_email and profile and (profile.preferred_payment_method or profile.payment_handle)
        else None
    )
    return render(
        request, "public/profile.html", finished=finished, current_user=user, db=db, student=student,
        profile=profile, done=done, student_email=student.email if can_see_email else None,
        student_payment=student_payment, ai_configured=is_ai_configured(),
    )


@router.get("/about")
def about(request: Request, user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    return render(request, "public/about.html", current_user=user, db=db)


@router.get("/faq")
def faq(request: Request, user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    return render(request, "public/faq.html", current_user=user, db=db)


def _legal_context() -> dict:
    sample_breakdown = escrow_breakdown(10000)
    return {
        "legal_entity": os.getenv("LEGAL_ENTITY_NAME", "").strip() or "Yuvora Technologies",
        "support_email": os.getenv("SUPPORT_EMAIL", "").strip() or "support@yuvora.in",
        "grievance_officer": os.getenv("GRIEVANCE_OFFICER", "").strip() or "Grievance Officer, Yuvora",
        "business_address": os.getenv("BUSINESS_ADDRESS", "").strip() or "Pune, Maharashtra, India",
        "support_phone": os.getenv("SUPPORT_PHONE", "").strip(),
        "effective_date": "December 28, 2026",
        "fee_percent_str": sample_breakdown["fee_percent_str"],
        "student_percent_str": sample_breakdown["student_percent_str"],
        "auto_release_window_hours": get_escrow_auto_release_hours(),
    }


@router.get("/privacy")
def privacy_page(request: Request, user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    return render(
        request,
        "legal/privacy.html",
        current_user=user,
        user=user,
        db=db,
        active_legal="privacy",
        **_legal_context(),
    )


@router.get("/terms")
def terms_page(request: Request, user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    return render(
        request,
        "legal/terms.html",
        current_user=user,
        user=user,
        db=db,
        active_legal="terms",
        **_legal_context(),
    )


@router.get("/refunds")
@router.get("/refund-policy")
def refunds_page(request: Request, user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    return render(
        request,
        "legal/refunds.html",
        current_user=user,
        user=user,
        db=db,
        active_legal="refunds",
        **_legal_context(),
    )


@router.get("/contact")
def contact_page(request: Request, user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    return render(
        request,
        "legal/contact.html",
        current_user=user,
        user=user,
        db=db,
        active_legal="contact",
        **_legal_context(),
    )


@router.get("/surprise")
def surprise(user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    """Jump to a random open task."""
    if user and user.role == "business":
        return go("/talent")
    ids = list(db.scalars(select(Task.id).where(Task.status == "open")))
    return go(f"/tasks/{random.choice(ids)}/view" if ids else "/explore")


def money_rows(db: Session, *where):
    return db.execute(select(Payment, Task).join(Task, Task.id == Payment.task_id)
                      .where(*where).order_by(Payment.id.desc())).all()


@router.get("/tasks/{task_id}/pay")
def pay_page(request: Request, task_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if user.id != task.business_id:
        raise HTTPException(status_code=403, detail="Only the business that posted this task can pay for it")
    if task.status not in pay.PAYABLE and not task.match_unlocked and task.status != "finalized":
        raise HTTPException(status_code=400, detail="Accept a student first, then you can pay.")
    students = db.execute(
        select(User).join(Application, Application.student_id == User.id)
        .where(Application.task_id == task_id, Application.status == "accepted")).scalars().all()
    unlocked = bool(task.match_unlocked)
    direct_payments = _build_direct_payments(db, task, list(students)) if unlocked else []
    breakdown = escrow_breakdown(task.budget_paise)
    escrow_pay = active_escrow_payment(db, task.id)
    key_id, key_secret = pay.get_razorpay_keys()
    return render(
        request, "tasks/pay.html", current_user=user, db=db, task=task, students=students,
        paid=unlocked, unlocked=unlocked, direct_payments=direct_payments,
        escrow=breakdown,
        escrow_pay=escrow_pay,
        auto_release_window_hours=get_escrow_auto_release_hours(),
        route_enabled=is_razorpay_route_enabled(),
        fee_paise=breakdown["platform_fee_paise"],
        fee_percent=breakdown["fee_percent_str"],
        fee_percent_str=breakdown["fee_percent_str"],
        student_percent_str=breakdown["student_percent_str"],
        min_fee_paise=pay.get_min_fee_paise(),
        upi=upi_details(task), upi_waiting=pending_upi(db, task_id),
        razorpay_ready=bool(key_id and key_secret),
        test_mode=key_id.startswith("rzp_test"),
    )


@router.get("/payments")
def payments_page(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    due, history, work, fee_map, escrow_by_task = [], [], [], {}, {}
    total = 0
    sample_breakdown = escrow_breakdown(10000)
    if user.role == "business":
        history = money_rows(db, Payment.payer_id == user.id)
        in_review = {t.id for p, t in history if p.status == "review"}
        due = [
            t for t in db.scalars(
                select(Task).where(
                    Task.business_id == user.id,
                    Task.status.in_(pay.PAYABLE),
                    Task.match_unlocked.is_(False),
                ).order_by(Task.id.desc())
            )
            if t.id not in in_review
        ]
        fee_map = {t.id: finder_fee_paise(t.budget_paise) for t in due}
        for p, t in history:
            if p.status in ("paid", "refunded") and t.id not in escrow_by_task:
                escrow_by_task[t.id] = p
        total = sum(p.amount_paise for p, _ in history if p.status == "paid" and p.payment_type in ("escrow", "finder_fee"))
    elif user.role == "student":
        tasks = db.scalars(
            select(Task).join(Application, Application.task_id == Task.id)
            .where(Application.student_id == user.id, Application.status == "accepted")
            .order_by(Task.id.desc())
        ).all()
        work = [(t, bool(t.match_unlocked), t.status == "finalized") for t in tasks]
        for t in tasks:
            ep = active_escrow_payment(db, t.id)
            if ep:
                escrow_by_task[t.id] = ep
    else:
        history = money_rows(db)
        for p, t in history:
            if p.status in ("paid", "refunded") and t.id not in escrow_by_task:
                escrow_by_task[t.id] = p
        total = sum(
            (p.platform_fee_paise if p.payment_type == "escrow" and p.platform_fee_paise is not None else p.amount_paise)
            for p, _ in history
            if p.status == "paid" and p.payment_type in ("escrow", "finder_fee")
        )
    return render(
        request, "tasks/payments.html", current_user=user, db=db,
        due=due, fee_map=fee_map, history=history, work=work, total=total,
        escrow_by_task=escrow_by_task,
        escrow_breakdown=escrow_breakdown,
        fee_percent=sample_breakdown["fee_percent_str"],
        fee_percent_str=sample_breakdown["fee_percent_str"],
        student_percent_str=sample_breakdown["student_percent_str"],
        auto_release_window_hours=get_escrow_auto_release_hours(),
    )


@router.get("/businesses/{business_id}")
def business_profile(request: Request, business_id: int,
                     user: User = Depends(require_user), db: Session = Depends(get_db)):
    business = db.get(User, business_id)
    if not business or business.role != "business":
        raise HTTPException(status_code=404, detail="Business not found")
    if user.role == "business" and user.id != business_id:
        raise HTTPException(status_code=403, detail="You can only open your own business profile")
    tasks = db.scalars(select(Task).where(Task.business_id == business_id).order_by(Task.id.desc())).all()
    open_tasks = [t for t in tasks if t.status == "open"]
    return render(
        request, "public/business_profile.html", current_user=user, db=db, business=business,
        profile=db.get(BusinessProfile, business_id), names=business_names(db, [business_id]),
        counts=applicant_counts(db, [t.id for t in open_tasks]), open_tasks=open_tasks,
        posted=len(tasks), completed=sum(t.status in ("completed", "finalized") for t in tasks),
    )


@router.get("/me")
def my_profile(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    if user.role == "student":
        return go(f"/students/{user.id}")
    if user.role == "business":
        return go(f"/businesses/{user.id}")
    actions = db.scalars(select(AdminAuditLog).where(AdminAuditLog.admin_id == user.id)
                         .order_by(AdminAuditLog.id.desc()).limit(20)).all()
    return render(request, "public/admin_profile.html", current_user=user, db=db, actions=actions)
