import logging
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv

_BASE_DIR = Path(__file__).resolve().parent
load_dotenv(_BASE_DIR / ".env", override=False)
load_dotenv(_BASE_DIR.parent / ".env", override=False)

from app.core.database import ensure_schema, get_db  # noqa: E402
from app.core.security import IS_PRODUCTION, SECRET_KEY, SECURE_COOKIES  # noqa: E402
from app.core.web import page  # noqa: E402
from app.routers import actions, api, auth, dashboard, pages, payments  # noqa: E402
from fastapi import Depends, FastAPI, Request, Response  # noqa: E402
from fastapi.exception_handlers import http_exception_handler  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from starlette.exceptions import HTTPException  # noqa: E402
from starlette.middleware.gzip import GZipMiddleware  # noqa: E402
from starlette.middleware.sessions import SessionMiddleware  # noqa: E402

logger = logging.getLogger("uvicorn.error")


class CachedStaticFiles(StaticFiles):
    """Serve versioned static assets with immutable caching, unversioned with 1h cache."""

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            query = (scope.get("query_string") or b"").decode("latin-1")
            has_version = any(
                part.startswith("v=") and len(part) > 2 for part in query.split("&")
            )
            if has_version:
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            else:
                response.headers["Cache-Control"] = "public, max-age=3600"
        return response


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


app = FastAPI(
    title="Yuvora API",
    lifespan=lifespan,
    docs_url=None if IS_PRODUCTION else "/docs",
    redoc_url=None if IS_PRODUCTION else "/redoc",
    openapi_url=None if IS_PRODUCTION else "/openapi.json",
)
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    incoming_id = (request.headers.get("x-request-id") or "").strip()
    request_id = incoming_id if _REQUEST_ID_RE.match(incoming_id) else secrets.token_hex(8)
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(self), camera=(), microphone=()"
    if SECURE_COOKIES:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


# Short-lived signed cookie that Google sign-in uses between redirects.
app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    session_cookie="yuvora_oauth",
    max_age=600,
    https_only=SECURE_COOKIES,
    same_site="lax",
)
app.add_middleware(GZipMiddleware, minimum_size=500)

app.mount("/static", CachedStaticFiles(directory=str(_BASE_DIR / "static")), name="static")

for module in (auth, pages, actions, dashboard, payments, api):
    app.include_router(module.router)


@app.exception_handler(HTTPException)
async def friendly_errors(request: Request, exc: HTTPException):
    """People in a browser get a readable page; scripts and the API get JSON."""
    if "text/html" in request.headers.get("accept", ""):
        resp = page(
            request, "public/error.html", exc.status_code, code=exc.status_code, message=exc.detail
        )
        if exc.headers:
            for key, value in exc.headers.items():
                resp.headers[key] = value
        return resp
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
