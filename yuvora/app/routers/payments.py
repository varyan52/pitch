"""Yuvora Escrow ("Enforce by Fear") payments via Razorpay Route and UPI fallback.

Businesses fund 100% of the task budget upfront into Yuvora Escrow when unlocking a match:
- 83.3% (100% - platform fee) is locked for the student.
- 16.7% (configurable via FINDER_FEE_PERCENT, min MIN_FINDER_FEE_PAISE) is Yuvora's platform fee.

Funds are held until verified completion (on-site OTP, business approval, or 48h remote
anti-ghosting auto-release) and freeze automatically if either party opens a dispute.
When RAZORPAY_ROUTE_ENABLED=true and the student has a linked Razorpay Route account,
transfers are placed on_hold=True at capture and released via transfer.edit(on_hold=False).
Otherwise Yuvora records simulated_route / upi_escrow holds with identical state transitions.
"""

import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
from datetime import UTC, datetime
from urllib.parse import quote, urlencode

import razorpay
import segno
from app.core.database import IS_SQLITE, get_db
from app.core.models import (
    AdminAuditLog,
    Application,
    Dispute,
    Payment,
    StudentProfile,
    Task,
    User,
)
from app.core.ratelimit import rate_limit
from app.core.web import check_csrf, go, need_role, notify, require_user, rupees
from app.services.leaderboard import invalidate_leaderboard_cache
from fastapi import APIRouter, Depends, Form, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)
router = APIRouter()
PAYABLE = ("assigned", "submitted", "completed")
DEFAULT_FINDER_FEE_PERCENT = 16.7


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


def is_razorpay_route_enabled() -> bool:
    return os.getenv("RAZORPAY_ROUTE_ENABLED", "false").strip().lower() in ("1", "true", "yes")


def get_escrow_auto_release_hours() -> int:
    raw = os.getenv("ESCROW_AUTO_RELEASE_HOURS", "48").strip()
    try:
        hours = int(raw)
    except ValueError:
        hours = 48
    return max(1, min(336, hours))


def get_finder_fee_percent() -> float:
    raw = os.getenv("FINDER_FEE_PERCENT", str(DEFAULT_FINDER_FEE_PERCENT)).strip()
    try:
        pct = float(raw)
    except ValueError:
        pct = DEFAULT_FINDER_FEE_PERCENT
    if not math.isfinite(pct) or pct <= 0:
        pct = DEFAULT_FINDER_FEE_PERCENT
    return min(50.0, pct)


def get_min_finder_fee_paise() -> int:
    raw = os.getenv("MIN_FINDER_FEE_PAISE", "100").strip()
    try:
        min_fee = int(raw)
    except ValueError:
        min_fee = 100
    return max(100, min_fee)


def format_fee_percent(pct: float | None = None) -> str:
    val = get_finder_fee_percent() if pct is None else float(pct)
    formatted = f"{val:.2f}".rstrip("0").rstrip(".")
    return formatted or "0"


# Backwards-compatible aliases
get_fee_percent = get_finder_fee_percent
get_min_fee_paise = get_min_finder_fee_paise


def finder_fee_paise(budget_paise: int) -> int:
    if budget_paise <= 0:
        return 0
    pct = get_finder_fee_percent()
    min_fee = get_min_finder_fee_paise()
    return min(budget_paise, max(min_fee, int(round(budget_paise * pct / 100.0))))


def student_payout_paise(budget_paise: int) -> int:
    return max(0, budget_paise - finder_fee_paise(budget_paise))


def escrow_breakdown(budget_paise: int) -> dict:
    pct = get_finder_fee_percent()
    fee = finder_fee_paise(budget_paise)
    payout = max(0, budget_paise - fee)
    return {
        "gross_paise": budget_paise,
        "platform_fee_paise": fee,
        "student_payout_paise": payout,
        "fee_percent": pct,
        "fee_percent_str": format_fee_percent(pct),
        "student_percent_str": format_fee_percent(round(100.0 - pct, 2)),
    }


def active_escrow_payment(db: Session, task_id: int) -> Payment | None:
    """Return latest paid/refunded Payment for a task, preferring escrow over legacy rows."""
    rows = list(
        db.scalars(
            select(Payment)
            .where(
                Payment.task_id == task_id,
                Payment.status.in_(("paid", "refunded")),
            )
            .order_by(Payment.id.desc())
        )
    )
    for p in rows:
        if p.payment_type == "escrow":
            return p
    return rows[0] if rows else None


def has_open_dispute(db: Session, task_id: int) -> bool:
    return (
        db.scalar(
            select(Dispute.id).where(
                Dispute.task_id == task_id,
                Dispute.status == "open",
            )
        )
        is not None
    )


def upi_details(task: Task) -> dict | None:
    """The UPI link and its QR code for 100% upfront escrow deposit, built from UPI_ID."""
    upi_id, upi_name = get_upi_config()
    if not upi_id:
        return None
    amount_paise = task.budget_paise
    link = "upi://pay?" + urlencode(
        {
            "pa": upi_id,
            "pn": upi_name,
            "am": f"{amount_paise / 100:.2f}",
            "cu": "INR",
            "tn": f"Yuvora escrow task {task.id}",
        },
        quote_via=quote,
        safe="@",
    )
    qr = segno.make(link, error="m").svg_inline(border=4, dark="#000", light="#fff", omitsize=True)
    return {
        "id": upi_id,
        "name": upi_name,
        "link": link,
        "qr": qr,
        "amount_paise": amount_paise,
    }


def student_upi_details(task: Task, student_name: str, upi_id: str | None) -> dict | None:
    """Backwards-compatible helper building a student UPI link and SVG QR."""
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
    qr = segno.make(link, error="m").svg_inline(border=4, dark="#000", light="#fff", omitsize=True)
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
                Payment.payment_type.in_(("escrow", "finder_fee")),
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


def _accepted_student_ids(db: Session, task_id: int) -> list[int]:
    return list(
        db.scalars(
            select(Application.student_id)
            .where(Application.task_id == task_id, Application.status == "accepted")
            .order_by(Application.id.asc())
        )
    )


def _lock_active_payment(db: Session, task_id: int) -> Payment | None:
    stmt = (
        select(Payment)
        .where(Payment.task_id == task_id, Payment.status.in_(("paid", "refunded")))
        .order_by(Payment.id.desc())
    )
    if not IS_SQLITE:
        stmt = stmt.with_for_update()
    rows = list(db.scalars(stmt))
    for p in rows:
        if p.payment_type == "escrow":
            return p
    return rows[0] if rows else None


def mark_paid(db: Session, payment: Payment, payment_id: str) -> None:
    if payment.status == "paid":
        return
    if payment.status not in ("created", "review"):
        raise HTTPException(409, "This payment can no longer be confirmed.")
    now = _utc_now()
    payment.status = "paid"
    payment.razorpay_payment_id = payment_id
    payment.escrow_status = "held"
    if payment.escrow_held_at is None:
        payment.escrow_held_at = now

    task = db.get(Task, payment.task_id)
    budget = payment.task_budget_paise or (task.budget_paise if task else payment.amount_paise)
    bd = escrow_breakdown(budget)
    if payment.task_budget_paise is None:
        payment.task_budget_paise = budget
    if payment.platform_fee_paise is None:
        payment.platform_fee_paise = bd["platform_fee_paise"]
    if payment.student_payout_paise is None:
        payment.student_payout_paise = bd["student_payout_paise"]

    accepted_student_ids = _accepted_student_ids(db, task.id) if task else []
    is_upi = bool((payment.razorpay_order_id or "").startswith("upi_"))

    if is_upi:
        payment.escrow_rail = "upi_escrow"
    elif payment.payment_type == "escrow":
        key_id, key_secret = get_razorpay_keys()
        linked_accounts: list[tuple[int, str]] = []
        if is_razorpay_route_enabled() and key_id and key_secret and accepted_student_ids and payment_id:
            profiles = list(
                db.scalars(
                    select(StudentProfile).where(StudentProfile.user_id.in_(accepted_student_ids))
                )
            )
            acct_map = {
                p.user_id: (p.razorpay_account_id or "").strip()
                for p in profiles
                if (p.razorpay_account_id or "").strip()
            }
            if len(acct_map) == len(accepted_student_ids):
                linked_accounts = [(sid, acct_map[sid]) for sid in accepted_student_ids]

        if linked_accounts and (payment.student_payout_paise or 0) > 0:
            total_payout = int(payment.student_payout_paise or 0)
            base_share, remainder = divmod(total_payout, len(linked_accounts))
            transfers = []
            for idx, (sid, acct_id) in enumerate(linked_accounts):
                share = base_share + (remainder if idx == 0 else 0)
                if share <= 0:
                    continue
                transfers.append(
                    {
                        "account": acct_id,
                        "amount": share,
                        "currency": payment.currency or "INR",
                        "on_hold": True,
                        "notes": {
                            "task_id": str(task.id) if task else str(payment.task_id),
                            "student_id": str(sid),
                        },
                    }
                )
            try:
                resp = razorpay.Client(auth=(key_id, key_secret)).payment.transfer(
                    payment_id, {"transfers": transfers}
                )
                items = resp.get("items") if isinstance(resp, dict) else None
                transfer_ids = [
                    str(item["id"])
                    for item in (items or [])
                    if isinstance(item, dict) and item.get("id")
                ]
                if not transfer_ids and isinstance(resp, dict) and resp.get("id"):
                    transfer_ids = [str(resp["id"])]
                payment.escrow_rail = "razorpay_route"
                if transfer_ids:
                    payment.razorpay_transfer_id = ",".join(transfer_ids)
            except Exception as exc:
                logger.warning(
                    "Razorpay Route on_hold transfer failed for payment %s (task %s): %s",
                    payment_id,
                    payment.task_id,
                    exc,
                )
                if key_id.startswith("rzp_test_"):
                    payment.escrow_rail = "simulated_route"
                else:
                    raise HTTPException(
                        502, "Could not place escrow transfer on hold via Razorpay Route."
                    ) from exc
        else:
            payment.escrow_rail = "simulated_route"
    else:
        payment.escrow_rail = payment.escrow_rail or "simulated_route"

    if task:
        task.match_unlocked = True
        if task.unlocked_at is None:
            task.unlocked_at = now
        hours = get_escrow_auto_release_hours()
        gross_str = rupees(budget)
        payout_str = rupees(payment.student_payout_paise or 0)
        fee_str = rupees(payment.platform_fee_paise or 0)
        notify(
            db,
            task.business_id,
            f"{gross_str} locked in Yuvora Escrow for '{task.title}' ({payout_str} / {bd['student_percent_str']}% held for student, {fee_str} / {bd['fee_percent_str']}% platform fee). Releases on OTP, approval, or {hours}h auto-release; freezes if disputed.",
        )
        for student_id in accepted_student_ids:
            notify(
                db,
                student_id,
                f"{gross_str} locked in Yuvora Escrow for '{task.title}'. Your {payout_str} ({bd['student_percent_str']}%) payout releases on verified completion (OTP / approval / {hours}h auto-release) and freezes if disputed.",
            )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        existing = db.get(Payment, payment.id)
        if existing and existing.status == "paid":
            return
        raise HTTPException(409, "That payment reference has already been recorded.") from exc
    invalidate_leaderboard_cache()


def release_escrow(
    db: Session,
    task: Task,
    *,
    reason: str,
    admin_id: int | None = None,
    commit: bool = True,
) -> Payment | None:
    """Release held escrow funds to accepted student(s) (83.3%) and Yuvora (16.7%)."""
    payment = _lock_active_payment(db, task.id)
    if not payment:
        return None
    if payment.escrow_status == "released":
        task.auto_release_at = None
        if commit:
            db.commit()
        return payment
    if payment.escrow_status == "refunded" or payment.status == "refunded":
        raise HTTPException(409, "Escrow for this task has already been refunded.")
    if payment.escrow_status == "disputed" and admin_id is None:
        raise HTTPException(
            409, "Escrow is frozen due to an open dispute and requires admin resolution."
        )

    bd = escrow_breakdown(payment.task_budget_paise or task.budget_paise)
    if payment.platform_fee_paise is None:
        payment.platform_fee_paise = bd["platform_fee_paise"]
    if payment.student_payout_paise is None:
        payment.student_payout_paise = bd["student_payout_paise"]

    if (
        payment.escrow_rail == "razorpay_route"
        and payment.razorpay_transfer_id
        and is_razorpay_route_enabled()
    ):
        key_id, key_secret = get_razorpay_keys()
        if key_id and key_secret:
            client = razorpay.Client(auth=(key_id, key_secret))
            transfer_ids = [
                tid.strip() for tid in payment.razorpay_transfer_id.split(",") if tid.strip()
            ]
            for tid in transfer_ids:
                try:
                    client.transfer.edit(tid, {"on_hold": False})
                except Exception as exc:
                    logger.warning(
                        "Razorpay Route transfer release failed for %s (task %s): %s",
                        tid,
                        task.id,
                        exc,
                    )
                    if not key_id.startswith("rzp_test_"):
                        raise HTTPException(
                            502, "Could not release Razorpay Route transfer hold."
                        ) from exc

    now = _utc_now()
    payment.escrow_status = "released"
    payment.escrow_released_at = now
    task.auto_release_at = None

    payout_str = rupees(payment.student_payout_paise or 0)
    fee_str = rupees(payment.platform_fee_paise or 0)
    reason_labels = {
        "otp_verified": "completion OTP verified",
        "business_approved": "business approved work",
        "auto_release_timeout": "auto-release window elapsed",
        "admin_dispute_release": "admin dispute resolution",
    }
    why = reason_labels.get(reason, reason)
    notify(
        db,
        task.business_id,
        f"Escrow released for '{task.title}' ({why}): {payout_str} ({bd['student_percent_str']}%) to student, {fee_str} ({bd['fee_percent_str']}%) platform fee.",
    )
    for student_id in _accepted_student_ids(db, task.id):
        notify(
            db,
            student_id,
            f"Escrow released for '{task.title}' ({why}): {payout_str} ({bd['student_percent_str']}%) credited to you ({fee_str} / {bd['fee_percent_str']}% platform fee).",
        )

    if commit:
        db.commit()
        invalidate_leaderboard_cache()
    return payment


def refund_escrow(
    db: Session,
    task: Task,
    *,
    admin_id: int,
    reason: str = "dispute_refund",
    commit: bool = True,
) -> Payment | None:
    """Refund held or disputed escrow funds back to the business (admin-only)."""
    payment = _lock_active_payment(db, task.id)
    if not payment:
        return None
    if payment.escrow_status == "refunded" or payment.status == "refunded":
        task.auto_release_at = None
        if commit:
            db.commit()
        return payment
    if payment.escrow_status == "released":
        raise HTTPException(
            409, "Escrow for this task has already been released and cannot be refunded."
        )

    is_upi = bool((payment.razorpay_order_id or "").startswith("upi_"))
    pay_ref = (payment.razorpay_payment_id or "").strip()
    is_synthetic = pay_ref.startswith(("pay_seed_", "pay_demo_", "pay_sample_", "sim_"))
    key_id, key_secret = get_razorpay_keys()
    if key_id and key_secret and pay_ref and not is_upi and not is_synthetic:
        refund_payload: dict = {
            "amount": payment.amount_paise,
            "notes": {
                "reason": reason,
                "task_id": str(task.id),
                "admin_id": str(admin_id),
            },
        }
        has_real_route_transfer = any(
            tid.strip().startswith("trf_")
            for tid in (payment.razorpay_transfer_id or "").split(",")
            if tid.strip()
        )
        if has_real_route_transfer:
            refund_payload["reverse_all"] = 1
        try:
            resp = razorpay.Client(auth=(key_id, key_secret)).payment.refund(
                pay_ref, refund_payload
            )
            refund_id = resp.get("id") if isinstance(resp, dict) else None
            payment.razorpay_refund_id = str(refund_id) if refund_id else f"rfnd_{secrets.token_hex(8)}"
        except Exception as exc:
            logger.warning(
                "Razorpay refund failed for payment %s (task %s): %s",
                pay_ref,
                task.id,
                exc,
            )
            if key_id.startswith("rzp_test_"):
                payment.razorpay_refund_id = f"sim_rfnd_{secrets.token_hex(8)}"
            else:
                raise HTTPException(502, "Razorpay refund failed. Please retry.") from exc
    else:
        payment.razorpay_refund_id = payment.razorpay_refund_id or f"sim_rfnd_{secrets.token_hex(8)}"

    payment.escrow_status = "refunded"
    payment.status = "refunded"
    task.auto_release_at = None

    amount_str = rupees(payment.amount_paise)
    notify(
        db,
        task.business_id,
        f"Escrow refunded ({amount_str}) for '{task.title}' following admin review.",
    )
    for student_id in _accepted_student_ids(db, task.id):
        notify(
            db,
            student_id,
            f"Escrow ({amount_str}) for '{task.title}' was refunded to the business after admin dispute review.",
        )

    if commit:
        db.commit()
        invalidate_leaderboard_cache()
    return payment


def process_due_auto_releases(db: Session, *, task_id: int | None = None) -> int:
    """Auto-release overdue submitted tasks whose 48h business review window elapsed without dispute."""
    now = _utc_now()
    stmt = select(Task.id).where(
        Task.status == "submitted",
        Task.match_unlocked.is_(True),
        Task.auto_release_at.is_not(None),
        Task.auto_release_at <= now,
    )
    if task_id is not None:
        stmt = stmt.where(Task.id == task_id)
    due_ids = list(db.scalars(stmt))
    released = 0
    for tid in due_ids:
        t_stmt = select(Task).where(Task.id == tid)
        if not IS_SQLITE:
            t_stmt = t_stmt.with_for_update()
        task = db.scalar(t_stmt)
        if (
            not task
            or task.status != "submitted"
            or not task.match_unlocked
            or task.auto_release_at is None
            or task.auto_release_at > now
        ):
            continue
        if has_open_dispute(db, task.id):
            continue
        pay = active_escrow_payment(db, task.id)
        if not pay or pay.escrow_status != "held":
            continue
        task.status = "finalized"
        task.finalized_at = now
        task.auto_release_at = None
        release_escrow(db, task, reason="auto_release_timeout", commit=False)
        db.commit()
        released += 1
    if released:
        invalidate_leaderboard_cache()
    return released


@router.post("/admin/escrow/process-auto-releases")
def admin_process_auto_releases(
    request: Request,
    csrf_token: str = Form(""),
    x_csrf_token: str = Header(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    need_role(user, "admin")
    check_csrf(request, csrf_token or x_csrf_token)
    count = process_due_auto_releases(db)
    if "application/json" in request.headers.get("accept", "").lower():
        return {"ok": True, "released_count": count}
    return go("/dashboard?saved=auto_released#disputes")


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
        raise HTTPException(400, "Accept a student before funding escrow.")
    if task.match_unlocked or _has_paid_finder_fee(db, task_id):
        raise HTTPException(409, "Escrow for this task is already funded.")
    if pending_upi(db, task_id):
        raise HTTPException(409, "A UPI escrow payment for this task is waiting to be checked.")
    key_id, key_secret = get_razorpay_keys()
    if not key_id or not key_secret:
        raise HTTPException(503, "Online payments are temporarily unavailable. Please try again shortly.")

    bd = escrow_breakdown(task.budget_paise)
    gross_paise = bd["gross_paise"]
    fee_paise = bd["platform_fee_paise"]
    payout_paise = bd["student_payout_paise"]
    fee_pct = bd["fee_percent"]
    fee_pct_int = int(round(fee_pct))
    rail = "razorpay_route" if is_razorpay_route_enabled() else "simulated_route"

    existing = db.scalar(
        select(Payment)
        .where(
            Payment.task_id == task.id,
            Payment.payer_id == user.id,
            Payment.status == "created",
            Payment.payment_type == "escrow",
            Payment.amount_paise == gross_paise,
            Payment.razorpay_order_id.is_not(None),
        )
        .order_by(Payment.id.desc())
    )
    if existing and existing.razorpay_order_id and not existing.razorpay_order_id.startswith("upi_"):
        return {
            "order_id": existing.razorpay_order_id,
            "amount": existing.amount_paise,
            "gross_paise": existing.amount_paise,
            "platform_fee_paise": (
                existing.platform_fee_paise if existing.platform_fee_paise is not None else fee_paise
            ),
            "finder_fee_paise": (
                existing.platform_fee_paise if existing.platform_fee_paise is not None else fee_paise
            ),
            "student_payout_paise": (
                existing.student_payout_paise
                if existing.student_payout_paise is not None
                else payout_paise
            ),
            "task_budget_paise": (
                existing.task_budget_paise
                if existing.task_budget_paise is not None
                else task.budget_paise
            ),
            "fee_percent": fee_pct,
            "currency": existing.currency,
            "key_id": key_id,
            "name": user.name,
            "email": user.email,
            "escrow_rail": existing.escrow_rail or rail,
        }

    receipt = f"esc_{task.id}_{secrets.token_hex(4)}"
    try:
        order = razorpay.Client(auth=(key_id, key_secret)).order.create(
            {
                "amount": gross_paise,
                "currency": "INR",
                "receipt": receipt,
                "notes": {
                    "purpose": "escrow",
                    "task_id": str(task.id),
                    "platform_fee_paise": str(fee_paise),
                    "student_payout_paise": str(payout_paise),
                },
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
            amount_paise=gross_paise,
            currency="INR",
            razorpay_order_id=order_id,
            status="created",
            payment_type="escrow",
            task_budget_paise=task.budget_paise,
            fee_percent=fee_pct_int,
            platform_fee_paise=fee_paise,
            student_payout_paise=payout_paise,
            escrow_status="pending_funding",
            escrow_rail=rail,
        )
    )
    db.commit()
    return {
        "order_id": order_id,
        "amount": gross_paise,
        "gross_paise": gross_paise,
        "platform_fee_paise": fee_paise,
        "finder_fee_paise": fee_paise,
        "student_payout_paise": payout_paise,
        "task_budget_paise": task.budget_paise,
        "fee_percent": fee_pct,
        "currency": "INR",
        "key_id": key_id,
        "name": user.name,
        "email": user.email,
        "escrow_rail": rail,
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
        "escrow_status": payment.escrow_status,
        "escrow_rail": payment.escrow_rail,
        "match_unlocked": bool(task and task.match_unlocked),
        "task_id": payment.task_id,
        "amount": payment.amount_paise,
    }


@router.post("/payments/webhook")
async def webhook(request: Request, db: Session = Depends(get_db)):
    """Razorpay calls this for payment capture, refund processing, and Route transfer events."""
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

    event = data.get("event")
    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}

    if event in ("payment.captured", "order.paid"):
        payment_wrapper = payload.get("payment")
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

    elif event == "refund.processed":
        refund_wrapper = payload.get("refund")
        entity = refund_wrapper.get("entity") if isinstance(refund_wrapper, dict) else None
        if isinstance(entity, dict):
            refund_id = entity.get("id")
            payment_id = entity.get("payment_id")
            if isinstance(payment_id, str) and payment_id:
                p_stmt = select(Payment).where(Payment.razorpay_payment_id == payment_id)
                if not IS_SQLITE:
                    p_stmt = p_stmt.with_for_update()
                payment = db.scalar(p_stmt)
                if payment and payment.escrow_status != "released":
                    payment.escrow_status = "refunded"
                    payment.status = "refunded"
                    if isinstance(refund_id, str) and refund_id:
                        payment.razorpay_refund_id = refund_id[:100]
                    task = db.get(Task, payment.task_id)
                    if task:
                        task.auto_release_at = None
                    db.commit()
                    invalidate_leaderboard_cache()

    elif event == "transfer.processed":
        transfer_wrapper = payload.get("transfer")
        entity = transfer_wrapper.get("entity") if isinstance(transfer_wrapper, dict) else None
        if isinstance(entity, dict):
            transfer_id = entity.get("id")
            source_payment_id = entity.get("source")
            if (
                isinstance(transfer_id, str)
                and transfer_id
                and isinstance(source_payment_id, str)
                and source_payment_id
            ):
                p_stmt = select(Payment).where(Payment.razorpay_payment_id == source_payment_id)
                if not IS_SQLITE:
                    p_stmt = p_stmt.with_for_update()
                payment = db.scalar(p_stmt)
                if payment:
                    existing_ids = [
                        x.strip()
                        for x in (payment.razorpay_transfer_id or "").split(",")
                        if x.strip()
                    ]
                    if transfer_id not in existing_ids:
                        existing_ids.append(transfer_id)
                        payment.razorpay_transfer_id = ",".join(existing_ids)
                    payment.escrow_rail = "razorpay_route"
                    db.commit()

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
        raise HTTPException(503, "UPI escrow payments are currently unavailable. Please use Razorpay.")
    if task.status == "finalized":
        raise HTTPException(409, "This task is already finalized.")
    if task.status not in PAYABLE:
        raise HTTPException(400, "Accept a student before funding escrow.")
    if task.match_unlocked or _has_paid_finder_fee(db, task_id):
        raise HTTPException(409, "Escrow for this task is already funded.")
    if pending_upi(db, task_id):
        raise HTTPException(409, "You already sent a UTR. Wait for it to be checked.")
    utr = utr.replace(" ", "")
    if not re.fullmatch(r"[0-9]{12}", utr):
        raise HTTPException(400, "The UTR is the 12-digit number shown in your UPI app after paying.")
    if db.scalar(select(Payment.id).where(Payment.razorpay_payment_id == utr)):
        raise HTTPException(409, "That UTR has already been used.")

    bd = escrow_breakdown(task.budget_paise)
    db.add(
        Payment(
            task_id=task.id,
            payer_id=user.id,
            amount_paise=bd["gross_paise"],
            currency="INR",
            razorpay_order_id=f"upi_{secrets.token_hex(8)}",
            razorpay_payment_id=utr,
            status="review",
            payment_type="escrow",
            task_budget_paise=task.budget_paise,
            fee_percent=int(round(bd["fee_percent"])),
            platform_fee_paise=bd["platform_fee_paise"],
            student_payout_paise=bd["student_payout_paise"],
            escrow_status="pending_funding",
            escrow_rail="upi_escrow",
        )
    )
    for admin_id in db.scalars(select(User.id).where(User.role == "admin")):
        notify(
            db,
            admin_id,
            f"Check a UPI escrow deposit ({rupees(task.budget_paise)}) for '{task.title}'",
        )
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
        if payment.payment_type in ("escrow", "finder_fee") and (
            task.match_unlocked or _has_paid_finder_fee(db, task.id)
        ):
            raise HTTPException(409, "Escrow for this task is already funded by another payment.")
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
            f"Your UPI escrow deposit for '{task.title}' was confirmed"
            if payment.payment_type == "escrow"
            else f"Your UPI payment for '{task.title}' was confirmed"
        )
        notify(db, payment.payer_id, msg)
        mark_paid(db, payment, payment.razorpay_payment_id or "")
    else:
        payment.status = "rejected"
        payment.escrow_status = "none"
        # Free the UTR so a genuine one can be sent again after a mistake.
        payment.razorpay_payment_id = f"rejected_{payment.id}_{payment.razorpay_payment_id}"
        notify(
            db,
            payment.payer_id,
            f"We could not find your UPI escrow payment for '{task.title}'. Check the UTR.",
        )
        db.commit()
    return go("/dashboard?saved=" + ("upi_ok" if decision == "approve" else "upi_no"))
