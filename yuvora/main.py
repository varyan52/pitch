"""Yuvora: app setup. The routes live in the other files.

auth.py       sign up, log in, Google sign-in
pages.py      home, explore, post a task, task page, talent, profiles, about
actions.py    apply, accept, submit, review, cancel
dashboard.py  student, business and admin dashboards
payments.py   Razorpay
api.py        JSON API (/docs)
"""

from contextlib import asynccontextmanager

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


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)
