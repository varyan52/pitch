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

import actions
import api
import auth
import dashboard
import pages
import payments
from database import Base, engine
from fastapi import FastAPI, Request, Response
from fastapi.exception_handlers import http_exception_handler
from security import SECRET_KEY
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware
from web import page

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


app = FastAPI(title="Yuvora API", lifespan=lifespan)
# Short-lived signed cookie that Google sign-in uses between redirects.
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY, session_cookie="taskora_oauth", max_age=600)
for module in (auth, pages, actions, dashboard, payments, api):
    app.include_router(module.router)


@app.exception_handler(HTTPException)
async def friendly_errors(request: Request, exc: HTTPException):
    """People in a browser get a readable page; scripts and the API get JSON."""
    if "text/html" in request.headers.get("accept", ""):
        return page(request, "error.html", exc.status_code, code=exc.status_code, message=exc.detail)
    return await http_exception_handler(request, exc)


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

@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)
