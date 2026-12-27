import logging
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv

_BASE_DIR = Path(__file__).resolve().parent
load_dotenv(_BASE_DIR / ".env", override=False)
load_dotenv(_BASE_DIR.parent / ".env", override=False)

import actions  # noqa: E402
import api  # noqa: E402
import auth  # noqa: E402
import dashboard  # noqa: E402
import pages  # noqa: E402
import payments  # noqa: E402
from database import ensure_schema, get_db  # noqa: E402
from fastapi import Depends, FastAPI, Request, Response  # noqa: E402
from fastapi.exception_handlers import http_exception_handler  # noqa: E402
from security import SECRET_KEY, SECURE_COOKIES  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from starlette.exceptions import HTTPException  # noqa: E402
from starlette.middleware.sessions import SessionMiddleware  # noqa: E402
from web import page  # noqa: E402


logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_schema()
    key_id, key_secret = payments.get_razorpay_keys()
    if key_id and key_secret:
        if key_id.startswith("rzp_test"):
            logger.info("Razorpay: configured (test mode)")
        else:
            logger.info("Razorpay: configured (live mode)")
    else:
        logger.info("Razorpay: not configured (checked yuvora/.env and .env)")
    if auth.GOOGLE_ENABLED:
        logger.info("Google SSO: configured")
    else:
        logger.info("Google SSO: not configured")
    yield


app = FastAPI(title="Yuvora API", lifespan=lifespan)
# Short-lived signed cookie that Google sign-in uses between redirects.
app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    session_cookie="yuvora_oauth",
    max_age=600,
    https_only=SECURE_COOKIES,
    same_site="lax",
)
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


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)
