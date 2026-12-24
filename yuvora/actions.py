"""Everything a form button does to a task. Each route checks the user, the CSRF token and the task state."""

from database import get_db
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from models import Application, Payment, Submission, Task, User
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from web import CATEGORIES, check_csrf, go, need_role, notify, require_user

router = APIRouter()


def bad(message: str, code: int = 400):
    raise HTTPException(status_code=code, detail=message)


def get_task(db: Session, task_id: int) -> Task:
    return db.get(Task, task_id) or bad("Task not found", 404)


def own_task(db: Session, task_id: int, user: User) -> Task:
    task = get_task(db, task_id)
    if task.business_id != user.id:
        bad("Only the business that posted this task can do that", 403)
    return task


def applications(db: Session, task_id: int) -> list[Application]:
    return list(db.scalars(select(Application).where(Application.task_id == task_id)))


@router.post("/tasks/new")
def create_task(
    request: Request,
    title: str = Form(""), description: str = Form(""), budget_rupees: float = Form(0),
    max_assignees: int = Form(1), category: str = Form(""), deliverables: str = Form(""),
    skills: str = Form(""), deadline: str = Form(""), work_mode: str = Form(""),
    csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    need_role(user, "business")
    check_csrf(request, csrf_token)
    title, description = title.strip(), description.strip()
    if not 3 <= len(title) <= 160 or len(description) < 5:
        bad("Give the task a title (3 to 160 letters) and a short description.")
    if not 1 <= budget_rupees <= 500000:
        bad("Budget must be between ₹1 and ₹5,00,000.")
    if not 1 <= max_assignees <= 20:
        bad("Students needed must be between 1 and 20.")
    # The extra details are kept inside the description, so no database change is needed.
    extras = [("Deliverables", deliverables), ("Skills", skills), ("Deadline", deadline),
              ("Work mode", work_mode), ("Category", category if category in CATEGORIES else "")]
    lines = "\n".join(f"{k}: {v.strip()}" for k, v in extras if v.strip())
    task = Task(business_id=user.id, title=title,
                description=f"{description}\n\n{lines}".strip(),
                budget_paise=round(budget_rupees * 100), max_assignees=max_assignees, status="open")
    db.add(task)
    db.commit()
    return go(f"/tasks/{task.id}/view?done=posted")


@router.post("/tasks/{task_id}/apply-form")
def apply(
    request: Request, task_id: int, pitch: str = Form(""), csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    need_role(user, "student")
    check_csrf(request, csrf_token)
    task = get_task(db, task_id)
    if task.status != "open":
        bad("This task is no longer open.")
    if len(pitch.strip()) < 3:
        bad("Write a short pitch first.")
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
    if task.status != "open":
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
    if task.status in ("completed", "cancelled"):
        bad("This task is closed.")
    url = submission_url.strip()
    if url and not url.lower().startswith(("http://", "https://")):
        bad("The link must start with http:// or https://")
    if not url and not notes.strip():
        bad("Add a link or some notes.")
    mine = db.scalars(select(Submission).where(Submission.task_id == task_id,
                                               Submission.student_id == user.id)).all()
    if any(s.status == "accepted" for s in mine):
        bad("Your work on this task is already approved.")
    db.add(Submission(task_id=task_id, student_id=user.id, version=len(mine) + 1,
                      submission_url=url[:500] or None, notes=notes.strip(), status="draft"))
    task.status = "submitted"
    notify(db, task.business_id, f"{user.name} submitted work for '{task.title}'")
    db.commit()
    return go(f"/tasks/{task_id}/view?done=submitted")


def review(db: Session, task_id: int, sub_id: int, user: User) -> tuple[Task, Submission]:
    task = own_task(db, task_id, user)
    sub = db.get(Submission, sub_id)
    if not sub or sub.task_id != task_id:
        bad("Submission not found", 404)
    if sub.status != "draft" or task.status in ("completed", "cancelled"):
        bad("This submission has already been reviewed.")
    return task, sub


def refresh_status(db: Session, task: Task) -> None:
    """Completed only when every accepted student has approved work."""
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
    sub.status = "accepted"
    refresh_status(db, task)
    notify(db, sub.student_id, f"Your work for '{task.title}' was approved")
    db.commit()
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
    sub.status = "changes_requested"
    sub.feedback = feedback.strip()
    refresh_status(db, task)
    notify(db, sub.student_id, f"Changes requested on '{task.title}'")
    db.commit()
    return go(f"/tasks/{task_id}/view?done=changes")


@router.post("/tasks/{task_id}/cancel")
def cancel(
    request: Request, task_id: int, csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)
    task = get_task(db, task_id)
    if user.role != "admin" and task.business_id != user.id:
        bad("You cannot cancel this task", 403)
    apps = applications(db, task_id)
    paid = db.scalar(select(Payment.id).where(Payment.task_id == task_id,
                                              Payment.status.in_(("paid", "review"))))
    if task.status != "open" or paid or any(a.status == "accepted" for a in apps):
        bad("A task with an accepted student or a payment cannot be cancelled.")
    task.status = "cancelled"
    for a in apps:
        notify(db, a.student_id, f"'{task.title}' was cancelled")
    db.commit()
    return go(f"/tasks/{task_id}/view?done=cancelled")


@router.post("/tasks/{task_id}/withdraw")
def withdraw(
    request: Request, task_id: int, csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    need_role(user, "student")
    check_csrf(request, csrf_token)
    task = get_task(db, task_id)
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
    if task.status != "open" or started or any(x.status == "accepted" for x in applications(db, task_id)):
        bad("A task can only be edited before a student is accepted or a payment is started.")
    title, description = title.strip(), description.strip()
    if not 3 <= len(title) <= 160 or len(description) < 5 or not 1 <= budget_rupees <= 500000:
        bad("Check the title, description and budget.")
    task.title, task.description = title, description
    task.budget_paise = round(budget_rupees * 100)
    for x in applications(db, task_id):
        notify(db, x.student_id, f"'{title}' was updated. Please check the details.")
    db.commit()
    return go(f"/tasks/{task_id}/view?done=edited")
