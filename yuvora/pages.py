"""Pages people browse: home, explore, post a task, task page, talent, profiles, about."""

import random
from urllib.parse import urlencode

import payments as pay
from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Request
from models import (
    AdminAuditLog,
    Application,
    BusinessProfile,
    Payment,
    StudentProfile,
    Submission,
    Task,
    User,
)
from payments import pending_upi, upi_details
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from web import (
    CATEGORIES,
    category,
    current_user,
    details,
    go,
    matched_skills,
    need_role,
    page,
    require_user,
)

router = APIRouter()


def applicant_counts(db: Session) -> dict[int, int]:
    return dict(db.execute(select(Application.task_id, func.count()).group_by(Application.task_id)).all())


def business_names(db: Session) -> dict[int, str]:
    names = dict(db.execute(select(User.id, User.name).where(User.role == "business")).all())
    names.update(dict(db.execute(select(BusinessProfile.user_id, BusinessProfile.display_name)).all()))
    return names


@router.get("/")
def home(request: Request, user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    if user and user.role == "business":
        return go("/dashboard")
    open_tasks = db.scalars(select(Task).where(Task.status == "open").order_by(Task.id.desc())).all()
    counts = {}
    for t in open_tasks:
        counts[category(t)] = counts.get(category(t), 0) + 1
    return page(
        request, "index.html", current_user=user, db=db,
        open_count=len(open_tasks),
        star=max(open_tasks, key=lambda t: t.budget_paise, default=None),
        tasks=open_tasks[:8],
        counts=applicant_counts(db),
        open_value=sum(t.budget_paise for t in open_tasks),
        names=business_names(db),
        categories=[(name, counts.get(name, 0)) for name in CATEGORIES],
    )


@router.get("/explore")
def explore(
    request: Request, q: str = "", cat: str = "", budget: str = "", status: str = "open",
    sort: str = "new", mode: str = "", user: User | None = Depends(current_user), db: Session = Depends(get_db),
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
    names = business_names(db)
    tasks = list(db.scalars(stmt).all())
    if cat:
        tasks = [t for t in tasks if category(t) == cat]
    word = q.strip().lower()
    if word:
        tasks = [t for t in tasks
                 if word in f"{t.title} {t.description} {names.get(t.business_id, '')}".lower()]
    if mode:
        tasks = [t for t in tasks if details(t)["mode"] == mode]
    if sort == "pay":
        tasks.sort(key=lambda t: t.budget_paise, reverse=True)
    elif sort == "due":
        def closeness(t):
            days = details(t)["days"]
            return days if days is not None and days >= 0 else 10**6
        tasks.sort(key=closeness)
    applied = set()
    if user and user.role == "student":
        applied = set(db.scalars(select(Application.task_id).where(Application.student_id == user.id)))
    return page(request, "explore.html", current_user=user, db=db, tasks=tasks, names=names,
                applied=applied, counts=applicant_counts(db), mode=mode, q=q, cat=cat, budget=budget, status=status, sort=sort,
                categories=list(CATEGORIES))


@router.get("/post-task")
def post_task(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    need_role(user, "business")
    return page(request, "post_task.html", current_user=user, db=db, categories=list(CATEGORIES))


@router.get("/tasks/{task_id}/view")
def view_task(
    request: Request, task_id: int,
    user: User | None = Depends(current_user), db: Session = Depends(get_db),
):
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    owner = bool(user and user.id == task.business_id)
    if user and user.role == "business" and not owner:
        raise HTTPException(status_code=403, detail="This task belongs to another business")
    manager = owner or bool(user and user.role == "admin")
    mine = user.id if user and user.role == "student" else None

    apps = db.execute(
        select(Application, User).join(User, User.id == Application.student_id)
        .where(Application.task_id == task_id).order_by(Application.id)
    ).all()
    subs = db.execute(
        select(Submission, User).join(User, User.id == Submission.student_id)
        .where(Submission.task_id == task_id).order_by(Submission.version.desc())
    ).all()
    my_app = next((a for a, u in apps if u.id == mine), None)
    accepted = sum(a.status == "accepted" for a, _ in apps)
    # Only the owner and admins see everyone's work. Students see their own.
    if not manager:
        apps = [(a, u) for a, u in apps if u.id == mine]
        subs = [(s, u) for s, u in subs if u.id == mine]
    paid = db.scalar(select(func.count()).select_from(Payment)
                     .where(Payment.task_id == task_id, Payment.status == "paid")) > 0
    skills = dict(db.execute(select(StudentProfile.user_id, StudentProfile.skills_text)).all())
    matches = {u.id: matched_skills(task, skills.get(u.id)) for _, u in apps}
    similar = [t for t in db.scalars(select(Task).where(Task.status == "open", Task.id != task_id)
                                     .order_by(Task.id.desc()))
               if category(t) == category(task)][:3]
    if user and user.role == "business":
        similar = []
    order = {"open": 1, "assigned": 2, "submitted": 3, "completed": 4, "cancelled": 0}
    step = order[task.status]
    steps = [("Posted", True), ("Student chosen", step >= 2), ("Work submitted", step >= 3),
             ("Approved", step >= 4), ("Paid", paid)]
    return page(request, "task_detail.html", matches=matches, similar=similar, steps=steps,
                names=business_names(db), categories=list(CATEGORIES),
                my_match=matched_skills(task, skills.get(mine)), current_user=user, db=db, task=task,
                business=business_names(db).get(task.business_id, "A business"),
                applications=apps, submissions=subs, my_app=my_app, accepted=accepted,
                owner=owner, manager=manager, paid=paid,
                upi=upi_details(task) if owner else None,
                upi_waiting=pending_upi(db, task_id) if manager else None)


@router.get("/talent")
def talent(request: Request, q: str = "", user: User = Depends(require_user), db: Session = Depends(get_db)):
    rows = db.execute(
        select(StudentProfile, User).join(User, User.id == StudentProfile.user_id)
        .where(StudentProfile.verification_status == "verified").order_by(User.name)
    ).all()
    word = q.strip().lower()
    if word:
        rows = [(p, u) for p, u in rows
                if word in f"{u.name} {p.skills_text} {p.college_name} {p.degree_or_stream}".lower()]
    return page(request, "talent.html", current_user=user, db=db, students=rows, q=q)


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
               Task.status == "completed")
    ).all()
    finished = len(done)
    if user.role == "business":
        done = [t for t in done if t.business_id == user.id]
    return page(request, "profile.html", finished=finished, current_user=user, db=db, student=student,
                profile=profile, done=done)


@router.get("/about")
def about(request: Request, user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    return page(request, "about.html", current_user=user, db=db)


@router.get("/faq")
def faq(request: Request, user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    return page(request, "faq.html", current_user=user, db=db)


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
    if task.status not in pay.PAYABLE:
        raise HTTPException(status_code=400, detail="Accept a student first, then you can pay.")
    students = db.execute(
        select(User).join(Application, Application.student_id == User.id)
        .where(Application.task_id == task_id, Application.status == "accepted")).scalars().all()
    paid = bool(money_rows(db, Payment.task_id == task_id, Payment.status == "paid"))
    return page(request, "pay.html", current_user=user, db=db, task=task, students=students, paid=paid,
                upi=upi_details(task), upi_waiting=pending_upi(db, task_id),
                razorpay_ready=bool(pay.KEY_ID and pay.KEY_SECRET),
                test_mode=pay.KEY_ID.startswith("rzp_test"))


@router.get("/payments")
def payments_page(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    due, history, work = [], [], []
    if user.role == "business":
        history = money_rows(db, Payment.payer_id == user.id)
        settled = {t.id for p, t in history if p.status in ("paid", "review")}
        due = [t for t in db.scalars(select(Task).where(Task.business_id == user.id, Task.status.in_(pay.PAYABLE))
                                     .order_by(Task.id.desc())) if t.id not in settled]
    elif user.role == "student":
        tasks = db.scalars(select(Task).join(Application, Application.task_id == Task.id)
                           .where(Application.student_id == user.id, Application.status == "accepted")
                           .order_by(Task.id.desc())).all()
        received = {t.id for p, t in money_rows(db, Payment.status == "paid")}
        work = [(t, t.id in received) for t in tasks]
    else:
        history = money_rows(db)
    return page(request, "payments.html", current_user=user, db=db, due=due, history=history, work=work,
                total=sum(p.amount_paise for p, _ in history if p.status == "paid"))


@router.get("/businesses/{business_id}")
def business_profile(request: Request, business_id: int,
                     user: User = Depends(require_user), db: Session = Depends(get_db)):
    business = db.get(User, business_id)
    if not business or business.role != "business":
        raise HTTPException(status_code=404, detail="Business not found")
    if user.role == "business" and user.id != business_id:
        raise HTTPException(status_code=403, detail="You can only open your own business profile")
    tasks = db.scalars(select(Task).where(Task.business_id == business_id).order_by(Task.id.desc())).all()
    return page(request, "business_profile.html", current_user=user, db=db, business=business,
                profile=db.get(BusinessProfile, business_id), names=business_names(db),
                counts=applicant_counts(db), open_tasks=[t for t in tasks if t.status == "open"],
                posted=len(tasks), completed=sum(t.status == "completed" for t in tasks))


@router.get("/me")
def my_profile(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    if user.role == "student":
        return go(f"/students/{user.id}")
    if user.role == "business":
        return go(f"/businesses/{user.id}")
    actions = db.scalars(select(AdminAuditLog).where(AdminAuditLog.admin_id == user.id)
                         .order_by(AdminAuditLog.id.desc()).limit(20)).all()
    return page(request, "admin_profile.html", current_user=user, db=db, actions=actions)
