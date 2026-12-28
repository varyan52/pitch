"""Public leaderboard aggregation service with SQL GROUP BY and 30s TTL caching."""

from __future__ import annotations

import copy
import threading
import time

from app.core.models import Application, BusinessProfile, StudentProfile, Task, User
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

LEADERBOARD_CACHE_TTL_SECONDS = 30.0

_CACHE_LOCK = threading.Lock()
_CACHE: dict[tuple[str, bool], tuple[float, dict]] = {}


def _bind_key(db: Session) -> str:
    try:
        bind = db.get_bind()
        if bind is None:
            return ""
        return f"{id(bind)}:{getattr(bind, 'url', '')}"
    except Exception:
        return ""


def invalidate_leaderboard_cache() -> None:
    """Clear cached leaderboard snapshots immediately after task/verification mutations."""
    with _CACHE_LOCK:
        _CACHE.clear()


def build_leaderboard_data(
    db: Session,
    verified_only: bool = False,
    *,
    use_cache: bool = True,
) -> dict:
    """Build strictly public leaderboard rankings for students and businesses."""
    ver_flag = bool(verified_only)
    cache_key = (_bind_key(db), ver_flag)

    if use_cache:
        now = time.monotonic()
        with _CACHE_LOCK:
            entry = _CACHE.get(cache_key)
            if entry is not None:
                expires_at, payload = entry
                if now < expires_at:
                    return copy.deepcopy(payload)
                _CACHE.pop(cache_key, None)

    stu_stmt = (
        select(User, StudentProfile)
        .outerjoin(StudentProfile, StudentProfile.user_id == User.id)
        .where(User.role == "student")
    )
    if ver_flag:
        stu_stmt = stu_stmt.where(StudentProfile.verification_status == "verified")
    stu_rows = db.execute(stu_stmt).all()

    stu_stats: dict[int, dict[str, int]] = {}
    for student_id, fin, comp, earned in db.execute(
        select(
            Application.student_id,
            func.coalesce(func.sum(case((Task.status == "finalized", 1), else_=0)), 0),
            func.coalesce(func.sum(case((Task.status == "completed", 1), else_=0)), 0),
            func.coalesce(func.sum(Task.budget_paise), 0),
        )
        .join(Task, Task.id == Application.task_id)
        .where(
            Application.status == "accepted",
            Task.status.in_(("finalized", "completed")),
        )
        .group_by(Application.student_id)
    ).all():
        stu_stats[student_id] = {
            "finalized": int(fin or 0),
            "completed": int(comp or 0),
            "earned_paise": int(earned or 0),
        }

    student_ranked = []
    for u, prof in stu_rows:
        st = stu_stats.get(u.id, {"finalized": 0, "completed": 0, "earned_paise": 0})
        verified = bool(prof and prof.verification_status == "verified")
        fin = st["finalized"]
        comp = st["completed"]
        skills_list = [
            s.strip() for s in ((prof.skills_text if prof else "") or "").split(",") if s.strip()
        ][:3]
        student_ranked.append((
            (-fin, -comp, -(1 if verified else 0), -st["earned_paise"], u.id),
            {
                "user_id": u.id,
                "name": u.name,
                "college_name": (prof.college_name or "") if prof else "",
                "degree_or_stream": (prof.degree_or_stream or "") if prof else "",
                "city": (prof.city or "") if prof else "",
                "verified": verified,
                "finalized_count": fin,
                "completed_count": comp,
                "total_done": fin + comp,
                "skills": skills_list,
            },
        ))
    student_ranked.sort(key=lambda item: item[0])
    students_out = [
        {"rank": idx, **row}
        for idx, (_, row) in enumerate(student_ranked, start=1)
    ]

    biz_stmt = (
        select(User, BusinessProfile)
        .outerjoin(BusinessProfile, BusinessProfile.user_id == User.id)
        .where(User.role == "business")
    )
    if ver_flag:
        biz_stmt = biz_stmt.where(BusinessProfile.verification_status == "verified")
    biz_rows = db.execute(biz_stmt).all()

    biz_stats: dict[int, dict[str, int]] = {}
    for business_id, posted, fin, comp, open_cnt, unlocked in db.execute(
        select(
            Task.business_id,
            func.count(Task.id),
            func.coalesce(func.sum(case((Task.status == "finalized", 1), else_=0)), 0),
            func.coalesce(func.sum(case((Task.status == "completed", 1), else_=0)), 0),
            func.coalesce(func.sum(case((Task.status == "open", 1), else_=0)), 0),
            func.coalesce(func.sum(case((Task.match_unlocked.is_(True), 1), else_=0)), 0),
        )
        .group_by(Task.business_id)
    ).all():
        biz_stats[business_id] = {
            "posted": int(posted or 0),
            "finalized": int(fin or 0),
            "completed": int(comp or 0),
            "open": int(open_cnt or 0),
            "unlocked": int(unlocked or 0),
        }

    biz_ranked = []
    for u, prof in biz_rows:
        st = biz_stats.get(
            u.id, {"finalized": 0, "completed": 0, "unlocked": 0, "posted": 0, "open": 0}
        )
        verified = bool(prof and prof.verification_status == "verified")
        fin = st["finalized"]
        comp = st["completed"]
        biz_ranked.append((
            (-fin, -comp, -st["unlocked"], -(1 if verified else 0), -st["posted"], u.id),
            {
                "user_id": u.id,
                "display_name": (prof.display_name if prof and prof.display_name else u.name),
                "city": (prof.city or "") if prof else "",
                "verified": verified,
                "finalized_count": fin,
                "completed_count": comp,
                "total_done": fin + comp,
                "open_count": st["open"],
            },
        ))
    biz_ranked.sort(key=lambda item: item[0])
    businesses_out = [
        {"rank": idx, **row}
        for idx, (_, row) in enumerate(biz_ranked, start=1)
    ]

    total_finalized = sum(st["finalized"] for st in biz_stats.values())
    total_completed = sum(st["finalized"] + st["completed"] for st in biz_stats.values())
    verified_students = (
        db.scalar(
            select(func.count())
            .select_from(StudentProfile)
            .where(StudentProfile.verification_status == "verified")
        )
        or 0
    )
    verified_businesses = (
        db.scalar(
            select(func.count())
            .select_from(BusinessProfile)
            .where(BusinessProfile.verification_status == "verified")
        )
        or 0
    )

    result = {
        "verified_only": ver_flag,
        "summary": {
            "total_finalized": int(total_finalized),
            "total_completed": int(total_completed),
            "verified_students": int(verified_students),
            "verified_businesses": int(verified_businesses),
        },
        "students": students_out,
        "businesses": businesses_out,
    }

    if use_cache:
        with _CACHE_LOCK:
            _CACHE[cache_key] = (
                time.monotonic() + LEADERBOARD_CACHE_TTL_SECONDS,
                copy.deepcopy(result),
            )

    return result
