"""Two ways to pay.

Razorpay: create an order, verify the signature, accept webhooks. Confirmed automatically.
UPI QR: the business scans, pays and types the UTR. An admin checks the bank and confirms.
The UPI rows reuse the payments table: razorpay_order_id is "upi_..." and
razorpay_payment_id holds the UTR.
"""

import hashlib
import hmac
import json
import os
import re
import secrets
from urllib.parse import quote, urlencode

import razorpay
import segno
from database import get_db
from fastapi import APIRouter, Depends, Form, Header, HTTPException, Request
from models import AdminAuditLog, Application, Payment, Task, User
from sqlalchemy import select
from sqlalchemy.orm import Session
from web import check_csrf, go, need_role, notify, require_user

router = APIRouter()
KEY_ID = os.getenv("RAZORPAY_KEY_ID", "").strip()
KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "").strip()
WEBHOOK_SECRET = os.getenv("RAZORPAY_WEBHOOK_SECRET", "").strip()
UPI_ID = os.getenv("UPI_ID", "").strip()
UPI_NAME = os.getenv("UPI_NAME", "").strip() or "Yuvora"
PAYABLE = ("assigned", "submitted", "completed")


def upi_details(task: Task) -> dict | None:
    """The UPI link and its QR code, built fresh from the current UPI_ID."""
    if not UPI_ID:
        return None
    link = "upi://pay?" + urlencode(
        {"pa": UPI_ID, "pn": UPI_NAME, "am": f"{task.budget_paise / 100:.2f}",
         "cu": "INR", "tn": f"Yuvora task {task.id}"}, quote_via=quote, safe="@")
    qr = segno.make(link, error="m").svg_inline(scale=5, border=4, dark="#000", light="#fff")
    return {"id": UPI_ID, "name": UPI_NAME, "link": link, "qr": qr}


def pending_upi(db: Session, task_id: int) -> Payment | None:
    return db.scalar(select(Payment).where(Payment.task_id == task_id, Payment.status == "review"))


def signature(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def mark_paid(db: Session, payment: Payment, payment_id: str) -> None:
    if payment.status == "paid":
        return
    payment.status = "paid"
    payment.razorpay_payment_id = payment_id
    task = db.get(Task, payment.task_id)
    for student_id in db.scalars(select(Application.student_id).where(
            Application.task_id == task.id, Application.status == "accepted")):
        notify(db, student_id, f"Payment received by Yuvora for '{task.title}'")
    db.commit()


@router.post("/tasks/{task_id}/create-payment-order")
def create_order(
    request: Request, task_id: int, x_csrf_token: str = Header(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    check_csrf(request, x_csrf_token)
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    if user.role != "business" or task.business_id != user.id:
        raise HTTPException(403, "Only the task owner can pay")
    if task.status not in ("assigned", "submitted", "completed"):
        raise HTTPException(400, "Accept a student before paying.")
    if db.scalar(select(Payment.id).where(Payment.task_id == task_id, Payment.status == "paid")):
        raise HTTPException(409, "This task is already paid.")
    if pending_upi(db, task_id):
        raise HTTPException(409, "A UPI payment for this task is waiting to be checked.")
    if not KEY_ID or not KEY_SECRET:
        raise HTTPException(503, "Payments are not set up yet. Add the Razorpay keys to .env.")
    try:
        order = razorpay.Client(auth=(KEY_ID, KEY_SECRET)).order.create(
            {"amount": task.budget_paise, "currency": "INR", "receipt": f"task_{task.id}"})
    except Exception as exc:  # wrong keys, no internet, amount rejected
        raise HTTPException(502, f"Razorpay could not create the order: {exc}") from exc
    db.add(Payment(task_id=task.id, payer_id=user.id, amount_paise=task.budget_paise,
                   currency="INR", razorpay_order_id=order["id"], status="created"))
    db.commit()
    return {"order_id": order["id"], "amount": task.budget_paise, "currency": "INR",
            "key_id": KEY_ID, "name": user.name, "email": user.email}


@router.post("/payments/verify")
def verify(
    request: Request,
    razorpay_order_id: str = Form(...), razorpay_payment_id: str = Form(...),
    razorpay_signature: str = Form(...), x_csrf_token: str = Header(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    check_csrf(request, x_csrf_token)
    payment = db.scalar(select(Payment).where(Payment.razorpay_order_id == razorpay_order_id))
    if not payment or payment.payer_id != user.id:
        raise HTTPException(404, "Payment order not found")
    expected = signature(KEY_SECRET, f"{razorpay_order_id}|{razorpay_payment_id}".encode())
    if not KEY_SECRET or not hmac.compare_digest(expected.encode(), razorpay_signature.encode()):
        raise HTTPException(400, "Invalid payment signature")
    mark_paid(db, payment, razorpay_payment_id)
    return {"status": "paid"}


@router.post("/payments/webhook")
async def webhook(request: Request, db: Session = Depends(get_db)):
    """Razorpay calls this even if the payer closes the tab. Needs a public address."""
    body = await request.body()
    sent = request.headers.get("x-razorpay-signature", "")
    if not WEBHOOK_SECRET or not hmac.compare_digest(signature(WEBHOOK_SECRET, body).encode(), sent.encode()):
        raise HTTPException(400, "Invalid webhook signature")
    data = json.loads(body)
    if data.get("event") in ("payment.captured", "order.paid"):
        entity = data["payload"]["payment"]["entity"]
        payment = db.scalar(select(Payment).where(Payment.razorpay_order_id == entity.get("order_id")))
        if payment and entity.get("amount") == payment.amount_paise:
            mark_paid(db, payment, entity["id"])
    return {"ok": True}


@router.post("/tasks/{task_id}/upi-payment")
def submit_upi(
    request: Request, task_id: int, utr: str = Form(""), csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    if user.role != "business" or task.business_id != user.id:
        raise HTTPException(403, "Only the task owner can pay")
    if not UPI_ID:
        raise HTTPException(503, "UPI payments are not set up yet.")
    if task.status not in PAYABLE:
        raise HTTPException(400, "Accept a student before paying.")
    if db.scalar(select(Payment.id).where(Payment.task_id == task_id, Payment.status == "paid")):
        raise HTTPException(409, "This task is already paid.")
    if pending_upi(db, task_id):
        raise HTTPException(409, "You already sent a UTR. Wait for it to be checked.")
    utr = utr.replace(" ", "")
    if not re.fullmatch(r"[0-9]{12}", utr):
        raise HTTPException(400, "The UTR is the 12-digit number shown in your UPI app after paying.")
    if db.scalar(select(Payment.id).where(Payment.razorpay_payment_id == utr)):
        raise HTTPException(409, "That UTR has already been used.")
    db.add(Payment(task_id=task.id, payer_id=user.id, amount_paise=task.budget_paise, currency="INR",
                   razorpay_order_id=f"upi_{secrets.token_hex(8)}", razorpay_payment_id=utr,
                   status="review"))
    for admin_id in db.scalars(select(User.id).where(User.role == "admin")):
        notify(db, admin_id, f"Check a UPI payment for '{task.title}'")
    db.commit()
    return go(f"/tasks/{task_id}/view?done=utr")


@router.post("/payments/upi/{payment_id}/{decision}")
def decide_upi(
    request: Request, payment_id: int, decision: str, csrf_token: str = Form(""),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    need_role(user, "admin")
    check_csrf(request, csrf_token)
    payment = db.get(Payment, payment_id)
    if not payment or payment.status != "review" or decision not in ("approve", "reject"):
        raise HTTPException(404, "Nothing to check")
    task = db.get(Task, payment.task_id)
    db.add(AdminAuditLog(admin_id=user.id, action=f"upi_{decision}",
                         target_type="payment", target_id=payment.id))
    if decision == "approve":
        notify(db, payment.payer_id, f"Your UPI payment for '{task.title}' was confirmed")
        mark_paid(db, payment, payment.razorpay_payment_id)
    else:
        payment.status = "rejected"
        # free the UTR so a genuine one can be sent again after a mistake
        payment.razorpay_payment_id = f"rejected_{payment.id}_{payment.razorpay_payment_id}"
        notify(db, payment.payer_id, f"We could not find your UPI payment for '{task.title}'. Check the UTR.")
    db.commit()
    return go("/dashboard?saved=" + ("upi_ok" if decision == "approve" else "upi_no"))
