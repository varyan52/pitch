#region Imports
import hashlib
import hmac
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta, timezone

import jwt
import razorpay
from database import Base, engine, get_db
from fastapi import Depends, FastAPI, Form, Header, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from models import (
    AdminAuditLog,
    Application,
    BusinessProfile,
    Notification,
    Payment,
    StudentProfile,
    Submission,
    Task,
    User,
)
from schemas import (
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
from security import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    create_session_token,
    hash_password,
    new_csrf_token,
    read_session_token,
    verify_password,
)
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

#endregion

#region Configuration and app setup
JWT_SECRET = os.environ.get("JWT_SECRET", "dev-change-me-in-prod")
JWT_ALGO = "HS256"
ACCESS_TOKEN_MINUTES = 60

def create_access_token(user_id: int, role: str) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=ACCESS_TOKEN_MINUTES)).timestamp()),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGO)

def require_api_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    token = authorization.removeprefix("Bearer ").strip()
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGO])
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return user
#endregion

#region Configuration and app setup
RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "")
RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "")

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield

app = FastAPI(title="Taskora MVP API", lifespan=lifespan)

def _dev_hash(password: str) -> str:
    # Placeholder for Step 1 CRUD testing; replace with passlib/argon2/bcrypt in Step 5.
    return hashlib.sha256(password.encode("utf-8")).hexdigest()

def _notify(db: Session, user_id: int, message: str) -> None:
    db.add(Notification(user_id=user_id, message=message[:300]))

@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/readyz")
def readyz(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        return {"status": "ready"}
    except Exception:
        raise HTTPException(status_code=503, detail="Database unavailable")

def notify(db: Session, user_id: int, message: str) -> None:
    db.add(
        Notification(
            user_id=user_id,
            message=message,
            is_read=False,
            created_at=datetime.now(UTC),
        )
    )

#endregion

# --- Authorization ---
#region Authentication
#region Session and authorization helpers
def get_current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    uid = read_session_token(token)
    if not uid:
        return None
    return db.get(User, uid)

def require_user(request: Request, db: Session = Depends(get_db)) -> User:
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Please log in at /login")
    return user

def verify_csrf(request: Request, csrf_token: str) -> None:
    cookie_token = request.cookies.get(CSRF_COOKIE)
    if not cookie_token or not csrf_token or cookie_token != csrf_token:
        raise HTTPException(status_code=403, detail="Invalid CSRF token")

#endregion

#region Login and logout routes
@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    csrf = request.cookies.get(CSRF_COOKIE) or new_csrf_token()
    resp = templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"csrf_token": csrf, "error": None},
    )
    resp.set_cookie(CSRF_COOKIE, csrf, httponly=True, samesite="lax")
    return resp

@app.post("/login")
def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    verify_csrf(request, csrf_token)
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if not user or not verify_password(password, user.password_hash):
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={"csrf_token": request.cookies.get(CSRF_COOKIE, ""), "error": "Invalid email or password"},
            status_code=401,
        )
    resp = RedirectResponse(url="/", status_code=303)
    resp.set_cookie(
        SESSION_COOKIE,
        create_session_token(user.id, user.role),
        httponly=True,
        samesite="lax",
    )
    return resp

@app.post("/logout")
def logout():
    resp = RedirectResponse(url="/login", status_code=303)
    resp.delete_cookie(SESSION_COOKIE)
    return resp

#endregion
#endregion

# --- Razorpay ---
#region Payments
def _rzp_client() -> razorpay.Client:
    if not RAZORPAY_KEY_ID or not RAZORPAY_KEY_SECRET:
        raise HTTPException(status_code=500, detail="Razorpay keys not configured in env")
    return razorpay.Client(auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET))

@app.post("/tasks/{task_id}/create-payment-order")
def create_payment_order(
    task_id: int,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if current_user.role != "business" or task.business_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only the task owner can pay")

    client = _rzp_client()
    order = client.order.create({
        "amount": task.budget_paise,  # already in paise!
        "currency": "INR",
        "receipt": f"task_{task.id}",
        "payment_capture": 1,
    })

    payment = Payment(
        task_id=task.id,
        payer_id=current_user.id,
        amount_paise=task.budget_paise,
        currency="INR",
        razorpay_order_id=order["id"],
        status="created",
    )
    db.add(payment)
    db.commit()

    return {
        "order_id": order["id"],
        "amount": task.budget_paise,
        "currency": "INR",
        "key_id": RAZORPAY_KEY_ID,
    }

@app.post("/payments/verify")
def verify_payment(
    razorpay_order_id: str = Form(...),
    razorpay_payment_id: str = Form(...),
    razorpay_signature: str = Form(...),
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    payment = db.scalar(select(Payment).where(Payment.razorpay_order_id == razorpay_order_id))
    if not payment:
        raise HTTPException(status_code=404, detail="Payment order not found")

    # Verify HMAC-SHA256 signature
    body = f"{razorpay_order_id}|{razorpay_payment_id}".encode("utf-8")
    expected = hmac.new(RAZORPAY_KEY_SECRET.encode("utf-8"), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, razorpay_signature):
        payment.status = "failed"
        db.commit()
        raise HTTPException(status_code=400, detail="Invalid payment signature")

    payment.razorpay_payment_id = razorpay_payment_id
    payment.status = "paid"
    db.commit()
    return {"status": "paid", "payment_id": payment.id}

#endregion

# --- UI ---
#region Web UI and task forms
templates = Jinja2Templates(directory="templates")

#region Task pages
@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)

@app.get("/", response_class=HTMLResponse)
def home(request: Request, status: str | None = None, db: Session = Depends(get_db)):
    stmt = select(Task).order_by(Task.id.desc())
    if status:
        stmt = stmt.where(Task.status == status)
    tasks = db.scalars(stmt).all()
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "tasks": tasks,
            "status": status or "",
            "current_user": get_current_user(request, db),
        },
    )

@app.post("/tasks/new")
def create_task_form(
    title: str = Form(...),
    description: str = Form(...),
    budget_rupees: float = Form(...),
    max_assignees: int = Form(1),
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    if current_user.role != "business":
        raise HTTPException(status_code=403, detail="Only businesses can post tasks")
    if max_assignees < 1:
        raise HTTPException(status_code=400, detail="max_assignees must be at least 1")
    
    task = Task(
        business_id=current_user.id,
        title=title.strip(),
        description=description.strip(),
        budget_paise=round(budget_rupees * 100),
        max_assignees=max_assignees,
        status="open",
    )
    db.add(task)
    db.commit()
    return RedirectResponse(url=f"/tasks/{task.id}/view", status_code=303)


@app.get("/tasks/{task_id}/view", response_class=HTMLResponse)
def view_task(
    request: Request,
    task_id: int,
    current_user: User | None = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    apps = db.scalars(
        select(Application).where(Application.task_id == task_id).order_by(Application.id.desc())
    ).all()
    subs = db.scalars(
        select(Submission).where(Submission.task_id == task_id).order_by(Submission.version.desc())
    ).all()
    return templates.TemplateResponse(
        request=request,
        name="task_detail.html",
        context={
            "task": task,
            "applications": apps,
            "submissions": subs,
            "current_user": current_user,
            "csrf_token": request.cookies.get(CSRF_COOKIE, ""),
        },
    )

#endregion

#region Task interaction forms
@app.post("/tasks/{task_id}/apply-form")
def apply_form(
    task_id: int,
    pitch: str = Form(...),
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    if current_user.role != "student":
        raise HTTPException(status_code=403, detail="Only students can apply")
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if task.status != "open":
        raise HTTPException(status_code=400, detail=f"Cannot apply to a '{task.status}' task")

    db.add(Application(task_id=task_id, student_id=current_user.id, pitch=pitch.strip()))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Already applied to this task")
    return RedirectResponse(url=f"/tasks/{task_id}/view", status_code=303)


@app.post("/tasks/{task_id}/submit-form")
def submit_form(
    task_id: int,
    submission_url: str = Form(""),
    notes: str = Form(""),
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    if current_user.role != "student":
        raise HTTPException(status_code=403, detail="Only students can submit work")
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if task.status not in ("assigned", "submitted"):
        raise HTTPException(status_code=400, detail=f"Cannot submit to a '{task.status}' task")

    existing = db.scalars(select(Submission).where(Submission.task_id == task_id)).all()
    sub = Submission(
        task_id=task_id,
        student_id=current_user.id,
        version=len(existing) + 1,
        submission_url=submission_url.strip() or None,
        notes=notes.strip(),
        status="draft",
    )
    task.status = "submitted"
    db.add(sub)
    db.commit()
    return RedirectResponse(url=f"/tasks/{task_id}/view", status_code=303)

#endregion
#endregion

# --- Users & Profiles ---
#region Users, profiles, and verification
@app.post("/users", response_model=UserOut, status_code=201)
def create_user(payload: UserCreate, db: Session = Depends(get_db)):
    user = User(
        role=payload.role,
        name=payload.name.strip(),
        email=payload.email.strip().lower(),
        password_hash=_dev_hash(payload.password),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Email already registered")
    db.refresh(user)
    return user

@app.put("/users/{user_id}/student-profile")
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

@app.put("/users/{user_id}/business-profile")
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

@app.patch("/admin/verify/student/{user_id}")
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

@app.patch("/admin/verify/business/{user_id}")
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
@app.get("/tasks")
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

@app.post("/tasks", status_code=201)
def create_task(payload: TaskCreate, db: Session = Depends(get_db)):
    biz = db.get(User, payload.business_id)
    if not biz or biz.role != "business":
        raise HTTPException(status_code=404, detail="Business user not found")
    task = Task(**payload.model_dump())
    db.add(task)
    db.commit()
    db.refresh(task)
    return {"id": task.id, "status": task.status}

@app.get("/tasks/{task_id}")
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

@app.patch("/tasks/{task_id}")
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
@app.post("/tasks/{task_id}/apply", status_code=201)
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

@app.get("/tasks/{task_id}/applications")
def list_applications(task_id: int, db: Session = Depends(get_db)):
    rows = db.scalars(select(Application).where(Application.task_id == task_id)).all()
    return [
        {"id": r.id, "student_id": r.student_id, "pitch": r.pitch, "status": r.status}
        for r in rows
    ]

@app.patch("/applications/{app_id}")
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
@app.post("/tasks/{task_id}/submissions", status_code=201)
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

@app.patch("/submissions/{sub_id}")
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
@app.get("/users/{user_id}/notifications")
def list_notifications(user_id: int, db: Session = Depends(get_db)):
    rows = db.scalars(
        select(Notification).where(Notification.user_id == user_id).order_by(Notification.id.desc())
    ).all()
    return [
        {"id": r.id, "message": r.message, "is_read": r.is_read}
        for r in rows
    ]

#endregion

# --- Task Management ---
#region Task management workflows
@app.post("/tasks/{task_id}/applications/{app_id}/accept")
def accept_application(
    request: Request,
    task_id: int,
    app_id: int,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    verify_csrf(request, request.cookies.get(CSRF_COOKIE, ""))
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if current_user.role != "business" or task.business_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only the task owner can accept applications")
    if task.status != "open":
        raise HTTPException(status_code=400, detail=f"Cannot assign a '{task.status}' task")

    app_row = db.get(Application, app_id)
    if not app_row or app_row.task_id != task_id:
        raise HTTPException(status_code=404, detail="Application not found")

    other_apps = db.scalars(select(Application).where(Application.task_id == task_id)).all()
    already_accepted = sum(1 for a in other_apps if a.status == "accepted" and a.id != app_id)

    if app_row.status != "accepted" and already_accepted >= task.max_assignees:
        raise HTTPException(status_code=400, detail="All slots for this task are already filled")

    app_row.status = "accepted"
    accepted_count = already_accepted + 1

    # Only close the task and reject remaining applicants once full
    if accepted_count >= task.max_assignees:
        task.status = "assigned"
        for a in other_apps:
            if a.id != app_id and a.status == "applied":
                a.status = "rejected"
    
    db.commit()
    return RedirectResponse(url=f"/tasks/{task_id}/view", status_code=303)


@app.post("/tasks/{task_id}/submissions/{sub_id}/accept")
def accept_submission(
    request: Request,
    task_id: int,
    sub_id: int,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    verify_csrf(request, request.cookies.get(CSRF_COOKIE, ""))
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if current_user.role != "business" or task.business_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only the task owner can accept submissions")
    if task.status != "submitted":
        raise HTTPException(status_code=400, detail=f"Cannot accept submission on a '{task.status}' task")

    sub = db.get(Submission, sub_id)
    if not sub or sub.task_id != task_id:
        raise HTTPException(status_code=404, detail="Submission not found")

    sub.status = "accepted"
    task.status = "completed"
    db.commit()
    return RedirectResponse(url=f"/tasks/{task_id}/view", status_code=303)

#endregion

# --- Request Changes ---
#region Submission change requests
@app.post("/tasks/{task_id}/submissions/{sub_id}/request-changes")
def request_submission_changes(
    request: Request,
    task_id: int,
    sub_id: int,
    feedback: str = Form(...),
    csrf_token: str = Form(...),
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    verify_csrf(request, csrf_token)

    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if current_user.role != "business" or task.business_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only the task owner can request changes")
    if task.status != "submitted":
        raise HTTPException(status_code=400, detail=f"Cannot request changes on a '{task.status}' task")

    sub = db.get(Submission, sub_id)
    if not sub or sub.task_id != task_id:
        raise HTTPException(status_code=404, detail="Submission not found")

    cleaned_feedback = feedback.strip()
    if not cleaned_feedback:
        raise HTTPException(status_code=400, detail="Feedback note is required")

    sub.status = "changes_requested"
    sub.feedback = cleaned_feedback
    task.status = "assigned"
    db.commit()
    return RedirectResponse(url=f"/tasks/{task_id}/view", status_code=303)

#endregion
