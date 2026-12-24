"""JSON API (see /docs). Anything that changes or reveals private data needs an admin login."""

from datetime import UTC, datetime

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from models import (
    AdminAuditLog, Application, BusinessProfile, Notification, StudentProfile,
    Submission, Task, User,
)
from schemas import (
    ApplicationCreate, ApplicationPatch, BusinessProfileUpsert, StudentProfileUpsert,
    SubmissionCreate, SubmissionPatch, TaskCreate, TaskPatch, UserCreate, UserOut,
    VerificationUpdate,
)
from security import hash_password
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from web import notify as _notify
from web import require_admin

router = APIRouter()
ADMIN = [Depends(require_admin)]

# --- Users & Profiles ---
#region Users, profiles, and verification
@router.post("/users", response_model=UserOut, status_code=201)
def create_user(payload: UserCreate, db: Session = Depends(get_db)):
    if payload.role == "admin":
        raise HTTPException(status_code=403, detail="Admin accounts cannot be self-registered")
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
    return user

@router.put("/users/{user_id}/student-profile", dependencies=ADMIN)
def upsert_student_profile(user_id: int, payload: StudentProfileUpsert, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user or user.role != "student":
        raise HTTPException(status_code=404, detail="Student user not found")

    profile = db.get(StudentProfile, user_id)
    if not profile:
        profile = StudentProfile(user_id=user_id, **payload.model_dump())
        db.add(profile)
    else:
        for k, v in payload.model_dump().items():
            setattr(profile, k, v)
        profile.verification_status = "pending"
    db.commit()
    return {"user_id": user_id, "verification_status": profile.verification_status}

@router.put("/users/{user_id}/business-profile", dependencies=ADMIN)
def upsert_business_profile(user_id: int, payload: BusinessProfileUpsert, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user or user.role != "business":
        raise HTTPException(status_code=404, detail="Business user not found")

    profile = db.get(BusinessProfile, user_id)
    if not profile:
        profile = BusinessProfile(user_id=user_id, **payload.model_dump())
        db.add(profile)
    else:
        for k, v in payload.model_dump().items():
            setattr(profile, k, v)
        profile.verification_status = "pending"
    db.commit()
    return {"user_id": user_id, "verification_status": profile.verification_status}

@router.patch("/admin/verify/student/{user_id}", dependencies=ADMIN)
def verify_student(user_id: int, payload: VerificationUpdate, db: Session = Depends(get_db)):
    admin = db.get(User, payload.admin_id)
    if not admin or admin.role != "admin":
        raise HTTPException(status_code=403, detail="Admin required")
    profile = db.get(StudentProfile, user_id)
    if not profile:
        raise HTTPException(status_code=404, detail="Student profile not found")

    profile.verification_status = payload.verification_status
    profile.verified_by_admin_id = admin.id
    profile.verified_at = datetime.utcnow()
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
    return {"user_id": user_id, "verification_status": profile.verification_status}

@router.patch("/admin/verify/business/{user_id}", dependencies=ADMIN)
def verify_business(user_id: int, payload: VerificationUpdate, db: Session = Depends(get_db)):
    admin = db.get(User, payload.admin_id)
    if not admin or admin.role != "admin":
        raise HTTPException(status_code=403, detail="Admin required")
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
    return [
        {
            "id": t.id,
            "business_id": t.business_id,
            "title": t.title,
            "description": t.description,
            "budget_paise": t.budget_paise,
            "status": t.status,
        }
        for t in tasks
    ]

@router.post("/tasks", status_code=201, dependencies=ADMIN)
def create_task(payload: TaskCreate, db: Session = Depends(get_db)):
    biz = db.get(User, payload.business_id)
    if not biz or biz.role != "business":
        raise HTTPException(status_code=404, detail="Business user not found")
    task = Task(**payload.model_dump())
    db.add(task)
    db.commit()
    db.refresh(task)
    return {"id": task.id, "status": task.status}

@router.get("/tasks/{task_id}")
def get_task(task_id: int, db: Session = Depends(get_db)):
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return {
        "id": task.id,
        "business_id": task.business_id,
        "title": task.title,
        "description": task.description,
        "budget_paise": task.budget_paise,
        "status": task.status,
    }

@router.patch("/tasks/{task_id}", dependencies=ADMIN)
def patch_task(task_id: int, payload: TaskPatch, db: Session = Depends(get_db)):
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    for k, v in payload.model_dump(exclude_none=True).items():
        setattr(task, k, v)
    db.commit()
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
    app_row.status = payload.status
    if payload.status == "accepted":
        task = db.get(Task, app_row.task_id)
        if task:
            task.status = "assigned"
    _notify(db, app_row.student_id, f"Application #{app_id} status: {payload.status}")
    db.commit()
    return {"id": app_row.id, "status": app_row.status}

#endregion

# --- Submissions (replaces deliverables) ---
#region Submissions API
@router.post("/tasks/{task_id}/submissions", status_code=201, dependencies=ADMIN)
def create_submission(task_id: int, payload: SubmissionCreate, db: Session = Depends(get_db)):
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    existing = db.scalars(select(Submission).where(Submission.task_id == task_id)).all()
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
    sub.status = payload.status
    task = db.get(Task, sub.task_id)
    if task:
        if payload.status == "accepted":
            task.status = "completed"
        elif payload.status == "changes_requested":
            task.status = "assigned"
    _notify(db, sub.student_id, f"Submission v{sub.version} marked: {payload.status}")
    db.commit()
    return {"id": sub.id, "status": sub.status}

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

