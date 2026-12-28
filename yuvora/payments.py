"""Non-escrow finder's-fee payments.

Businesses pay a percentage finder's fee to Yuvora to unlock a matched student's contact
details. The task budget itself is paid directly off-platform before on-site OTP finalization.

Razorpay: create an order, verify the signature, accept webhooks. Confirmed automatically.
UPI QR: optional fallback where the business scans, pays the finder's fee, and enters the UTR.
An admin checks the bank statement and confirms. UPI rows reuse the payments table with
razorpay_order_id prefixed by "upi_" and razorpay_payment_id holding the UTR.
"""

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
from datetime import UTC, datetime
from urllib.parse import quote, urlencode

import razorpay
import segno
from database import IS_SQLITE, get_db
from fastapi import APIRouter, Depends, Form, Header, HTTPException, Request
from models import AdminAuditLog, Application, Payment, Task, User
from ratelimit import rate_limit
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from web import check_csrf, go, need_role, notify, require_user

logger = logging.getLogger(__name__)
router = APIRouter()
PAYABLE = ("assigned", "submitted", "completed")


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def get_razorpay_keys() -> tuple[str, str]:
    return (
        os.getenv("RAZORPAY_KEY_ID", "").strip(),
        os.getenv("RAZORPAY_KEY_SECRET", "").strip(),
    )


def get_webhook_secret() -> str:
    return os.getenv("RAZORPAY_WEBHOOK_SECRET", "").strip()


def get_upi_config() -> tuple[str, str]:
    return (
        os.getenv("UPI_ID", "").strip(),
        os.getenv("UPI_NAME", "").strip() or "Yuvora",
    )


def get_fee_percent() -> int:
    raw = os.getenv("FINDER_FEE_PERCENT", "10").strip()
    try:
        pct = int(raw)
    except ValueError:
        pct = 10
    return max(1, min(100, pct))


def get_min_fee_paise() -> int:
    raw = os.getenv("MIN_FINDER_FEE_PAISE", "100").strip()
    try:
        min_fee = int(raw)
    except ValueError:
        min_fee = 100
    return max(100, min_fee)


def finder_fee_paise(budget_paise: int) -> int:
    pct = get_fee_percent()
    min_fee = get_min_fee_paise()
    return max(min_fee, (budget_paise * pct + 50) // 100)


def upi_details(task: Task) -> dict | None:
    """The UPI link and its QR code for the finder's fee, built fresh from UPI_ID."""
    upi_id, upi_name = get_upi_config()
    if not upi_id:
        return None
    amount_paise = finder_fee_paise(task.budget_paise)
    link = "upi://pay?" + urlencode(
        {
            "pa": upi_id,
            "pn": upi_name,
            "am": f"{amount_paise / 100:.2f}",
            "cu": "INR",
            "tn": f"Yuvora finder fee task {task.id}",
        },
        quote_via=quote,
        safe="@",
    )
    qr = segno.make(link, error="m").svg_inline(scale=5, border=4, dark="#000", light="#fff")
    return {
        "id": upi_id,
        "name": upi_name,
        "link": link,
        "qr": qr,
        "amount_paise": amount_paise,
    }


def student_upi_details(task: Task, student_name: str, upi_id: str | None) -> dict | None:
    """The UPI link and its QR code for paying the student directly off-platform."""
    clean_upi = (upi_id or "").strip()
    if not clean_upi:
        return None
    clean_name = (student_name or "").strip() or "Student"
    amount_paise = task.budget_paise
    link = "upi://pay?" + urlencode(
        {
            "pa": clean_upi,
            "pn": clean_name,
            "am": f"{amount_paise / 100:.2f}",
            "cu": "INR",
            "tn": f"Yuvora task {task.id} direct pay",
        },
        quote_via=quote,
        safe="@",
    )
    qr = segno.make(link, error="m").svg_inline(scale=5, border=4, dark="#000", light="#fff")
    return {
        "id": clean_upi,
        "name": clean_name,
        "link": link,
        "qr": qr,
        "amount_paise": amount_paise,
    }


def pending_upi(db: Session, task_id: int) -> Payment | None:
    return db.scalar(
        select(Payment).where(Payment.task_id == task_id, Payment.status == "review")
    )


def _has_paid_finder_fee(db: Session, task_id: int) -> bool:
    return (
        db.scalar(
            select(Payment.id).where(
                Payment.task_id == task_id,
                Payment.status == "paid",
                Payment.payment_type == "finder_fee",
            )
        )
        is not None
    )


def signature(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify_razorpay_signature(
    secret: str, order_id: str, payment_id: str, sent_signature: str
) -> bool:
    if not secret or not order_id or not payment_id or not sent_signature:
        return False
    expected = signature(secret, f"{order_id}|{payment_id}".encode())
    return hmac.compare_digest(expected.encode(), sent_signature.encode())


def mark_paid(db: Session, payment: Payment, payment_id: str) -> None:
    if payment.status == "paid":
        return
    if payment.status not in ("created", "review"):
        raise HTTPException(409, "This payment can no longer be confirmed.")
    payment.status = "paid"
    payment.razorpay_payment_id = payment_id
    task = db.get(Task, payment.task_id)
    if task:
        accepted_student_ids = list(
            db.scalars(
                select(Application.student_id).where(
                    Application.task_id == task.id,
                    Application.status == "accepted",
                )
            )
        )
        if payment.payment_type == "finder_fee":
            task.match_unlocked = True
            if task.unlocked_at is None:
                task.unlocked_at = _utc_now()
            notify(
                db,
                task.business_id,
                f"Finder's fee paid for '{task.title}'. Match unlocked — pay the student directly off-platform before on-site OTP finalization.",
            )
            for student_id in accepted_student_ids:
                notify(
                    db,
                    student_id,
                    f"Match unlocked for '{task.title}'. Arrange direct off-platform payment with the business before on-site OTP finalization.",
                )
        else:
            for student_id in accepted_student_ids:
                notify(db, student_id, f"Payment received by Yuvora for '{task.title}'")
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        existing = db.get(Payment, payment.id)
        if existing and existing.status == "paid":
            return
        raise HTTPException(409, "That payment reference has already been recorded.") from exc


@router.post("/tasks/{task_id}/create-payment-order")
def create_order(
    request: Request,
    task_id: int,
    x_csrf_token: str = Header(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    check_csrf(request, x_csrf_token)
    rate_limit(request, "pay_order_task", 10, 60, subject=f"{user.id}:{task_id}")
    rate_limit(request, "pay_order_ip", 20, 60)
    stmt = select(Task).where(Task.id == task_id)
    if not IS_SQLITE:
        stmt = stmt.with_for_update()
    task = db.scalar(stmt)
    if not task:
        raise HTTPException(404, "Task not found")
    if user.role != "business" or task.business_id != user.id:
        raise HTTPException(403, "Only the task owner can pay")
    if task.status == "finalized":
        raise HTTPException(409, "This task is already finalized.")
    if task.status not in PAYABLE:
        raise HTTPException(400, "Accept a student before paying.")
    if task.match_unlocked or _has_paid_finder_fee(db, task_id):
        raise HTTPException(409, "The finder's fee for this task is already paid.")
    if pending_upi(db, task_id):
        raise HTTPException(409, "A UPI payment for this task is waiting to be checked.")
    key_id, key_secret = get_razorpay_keys()
    if not key_id or not key_secret:
        raise HTTPException(503, "Online payments are temporarily unavailable. Please try again shortly.")
    fee_pct = get_fee_percent()
    fee_paise = finder_fee_paise(task.budget_paise)
    existing = db.scalar(
        select(Payment)
        .where(
            Payment.task_id == task.id,
            Payment.payer_id == user.id,
            Payment.status == "created",
            Payment.payment_type == "finder_fee",
            Payment.amount_paise == fee_paise,
            Payment.razorpay_order_id.is_not(None),
        )
        .order_by(Payment.id.desc())
    )
    if existing and existing.razorpay_order_id and not existing.razorpay_order_id.startswith("upi_"):
        return {
            "order_id": existing.razorpay_order_id,
            "amount": existing.amount_paise,
            "finder_fee_paise": existing.amount_paise,
            "task_budget_paise": (
                existing.task_budget_paise
                if existing.task_budget_paise is not None
                else task.budget_paise
            ),
            "fee_percent": existing.fee_percent if existing.fee_percent is not None else fee_pct,
            "currency": existing.currency,
            "key_id": key_id,
            "name": user.name,
            "email": user.email,
        }
    receipt = f"fee_{task.id}_{secrets.token_hex(4)}"
    try:
        order = razorpay.Client(auth=(key_id, key_secret)).order.create(
            {
                "amount": fee_paise,
                "currency": "INR",
                "receipt": receipt,
                "notes": {"purpose": "finder_fee", "task_id": str(task.id)},
            }
        )
    except Exception as exc:  # wrong keys, no internet, amount rejected
        logger.exception("Razorpay order creation failed for task %s: %s", task.id, exc)
        raise HTTPException(502, "Razorpay could not create the payment order. Please try again.") from exc
    order_id = order.get("id") if isinstance(order, dict) else None
    if not isinstance(order_id, str) or not order_id:
        raise HTTPException(502, "Razorpay returned an invalid order response.")
    db.add(
        Payment(
            task_id=task.id,
            payer_id=user.id,
            amount_paise=fee_paise,
            currency="INR",
            razorpay_order_id=order_id,
            status="created",
            payment_type="finder_fee",
            task_budget_paise=task.budget_paise,
            fee_percent=fee_pct,
        )
    )
    db.commit()
    return {
        "order_id": order_id,
        "amount": fee_paise,
        "finder_fee_paise": fee_paise,
        "task_budget_paise": task.budget_paise,
        "fee_percent": fee_pct,
        "currency": "INR",
        "key_id": key_id,
        "name": user.name,
        "email": user.email,
    }


@router.post("/payments/verify")
def verify(
    request: Request,
    razorpay_order_id: str = Form(...),
    razorpay_payment_id: str = Form(...),
    razorpay_signature: str = Form(...),
    x_csrf_token: str = Header(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    check_csrf(request, x_csrf_token)
    need_role(user, "business")
    if razorpay_order_id.startswith("upi_"):
        raise HTTPException(400, "Invalid Razorpay order ID")
    p_stmt = select(Payment).where(Payment.razorpay_order_id == razorpay_order_id)
    if not IS_SQLITE:
        p_stmt = p_stmt.with_for_update()
    payment = db.scalar(p_stmt)
    if not payment or payment.payer_id != user.id:
        raise HTTPException(404, "Payment order not found")
    if payment.status not in ("created", "paid"):
        raise HTTPException(409, "This payment order cannot be verified.")
    _, key_secret = get_razorpay_keys()
    if not key_secret:
        raise HTTPException(503, "Online payments are temporarily unavailable. Please try again shortly.")
    if not verify_razorpay_signature(
        key_secret, razorpay_order_id, razorpay_payment_id, razorpay_signature
    ):
        raise HTTPException(400, "Invalid payment signature")
    mark_paid(db, payment, razorpay_payment_id)
    task = db.get(Task, payment.task_id)
    return {
        "status": "paid",
        "match_unlocked": bool(task and task.match_unlocked),
        "task_id": payment.task_id,
        "amount": payment.amount_paise,
    }


@router.post("/payments/webhook")
async def webhook(request: Request, db: Session = Depends(get_db)):
    """Razorpay calls this even if the payer closes the tab. Needs a public address."""
    body = await request.body()
    sent = request.headers.get("x-razorpay-signature", "")
    webhook_secret = get_webhook_secret()
    if (
        not webhook_secret
        or not sent
        or not hmac.compare_digest(signature(webhook_secret, body).encode(), sent.encode())
    ):
        raise HTTPException(400, "Invalid webhook signature")
    try:
        data = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(400, "Invalid webhook payload")
    if not isinstance(data, dict):
        raise HTTPException(400, "Invalid webhook payload")
    if data.get("event") in ("payment.captured", "order.paid"):
        payload = data.get("payload")
        payment_wrapper = payload.get("payment") if isinstance(payload, dict) else None
        entity = payment_wrapper.get("entity") if isinstance(payment_wrapper, dict) else None
        if isinstance(entity, dict):
            order_id = entity.get("order_id")
            payment_id = entity.get("id")
            amount = entity.get("amount")
            currency = entity.get("currency")
            entity_status = entity.get("status")
            if (
                isinstance(order_id, str)
                and order_id
                and not order_id.startswith("upi_")
                and isinstance(payment_id, str)
                and payment_id
                and isinstance(amount, int)
                and not isinstance(amount, bool)
                and entity_status in (None, "captured")
            ):
                p_stmt = select(Payment).where(Payment.razorpay_order_id == order_id)
                if not IS_SQLITE:
                    p_stmt = p_stmt.with_for_update()
                payment = db.scalar(p_stmt)
                if (
                    payment
                    and payment.status in ("created", "paid")
                    and amount == payment.amount_paise
                    and (currency is None or currency == payment.currency)
                ):
                    mark_paid(db, payment, payment_id)
    return {"ok": True}


@router.post("/tasks/{task_id}/upi-payment")
def submit_upi(
    request: Request,
    task_id: int,
    utr: str = Form(""),
    csrf_token: str = Form(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)
    rate_limit(request, "upi_submit", 10, 60, subject=f"{user.id}:{task_id}")
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    if user.role != "business" or task.business_id != user.id:
        raise HTTPException(403, "Only the task owner can pay")
    upi_id, _ = get_upi_config()
    if not upi_id:
        raise HTTPException(503, "UPI finder's fee payments are currently unavailable. Please use Razorpay.")
    if task.status == "finalized":
        raise HTTPException(409, "This task is already finalized.")
    if task.status not in PAYABLE:
        raise HTTPException(400, "Accept a student before paying.")
    if task.match_unlocked or _has_paid_finder_fee(db, task_id):
        raise HTTPException(409, "The finder's fee for this task is already paid.")
    if pending_upi(db, task_id):
        raise HTTPException(409, "You already sent a UTR. Wait for it to be checked.")
    utr = utr.replace(" ", "")
    if not re.fullmatch(r"[0-9]{12}", utr):
        raise HTTPException(400, "The UTR is the 12-digit number shown in your UPI app after paying.")
    if db.scalar(select(Payment.id).where(Payment.razorpay_payment_id == utr)):
        raise HTTPException(409, "That UTR has already been used.")
    fee_pct = get_fee_percent()
    fee_paise = finder_fee_paise(task.budget_paise)
    db.add(
        Payment(
            task_id=task.id,
            payer_id=user.id,
            amount_paise=fee_paise,
            currency="INR",
            razorpay_order_id=f"upi_{secrets.token_hex(8)}",
            razorpay_payment_id=utr,
            status="review",
            payment_type="finder_fee",
            task_budget_paise=task.budget_paise,
            fee_percent=fee_pct,
        )
    )
    for admin_id in db.scalars(select(User.id).where(User.role == "admin")):
        notify(db, admin_id, f"Check a UPI finder's fee payment for '{task.title}'")
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "That UTR has already been used.") from exc
    return go(f"/tasks/{task_id}/view?done=utr")


@router.post("/payments/upi/{payment_id}/{decision}")
def decide_upi(
    request: Request,
    payment_id: int,
    decision: str,
    csrf_token: str = Form(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    need_role(user, "admin")
    check_csrf(request, csrf_token)
    p_stmt = select(Payment).where(Payment.id == payment_id)
    if not IS_SQLITE:
        p_stmt = p_stmt.with_for_update()
    payment = db.scalar(p_stmt)
    if not payment or payment.status != "review" or decision not in ("approve", "reject"):
        raise HTTPException(404, "Nothing to check")
    t_stmt = select(Task).where(Task.id == payment.task_id)
    if not IS_SQLITE:
        t_stmt = t_stmt.with_for_update()
    task = db.scalar(t_stmt)
    if not task:
        raise HTTPException(404, "Task not found")
    if decision == "approve":
        if task.status not in PAYABLE:
            raise HTTPException(409, "This task is not in a payable state.")
        if payment.payment_type == "finder_fee" and (
            task.match_unlocked or _has_paid_finder_fee(db, task.id)
        ):
            raise HTTPException(409, "This match is already unlocked by another payment.")
    db.add(
        AdminAuditLog(
            admin_id=user.id,
            action=f"upi_{decision}",
            target_type="payment",
            target_id=payment.id,
        )
    )
    if decision == "approve":
        msg = (
            f"Your UPI finder's fee payment for '{task.title}' was confirmed"
            if payment.payment_type == "finder_fee"
            else f"Your UPI payment for '{task.title}' was confirmed"
        )
        notify(db, payment.payer_id, msg)
        mark_paid(db, payment, payment.razorpay_payment_id or "")
    else:
        payment.status = "rejected"
        # Free the UTR so a genuine one can be sent again after a mistake.
        payment.razorpay_payment_id = f"rejected_{payment.id}_{payment.razorpay_payment_id}"
        notify(
            db,
            payment.payer_id,
            f"We could not find your UPI payment for '{task.title}'. Check the UTR.",
        )
        db.commit()
    return go("/dashboard?saved=" + ("upi_ok" if decision == "approve" else "upi_no"))
