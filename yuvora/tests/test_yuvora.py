"""End-to-end verification suite for Yuvora's PostgreSQL migration, non-escrow
Razorpay finder's-fee payment + match unlock, on-site Student OTP finalization,
student preferred payment method privacy gating, location matching, leaderboard,
password strength, motion/party isolation, direct student UPI QR & Cash fallback,
and seed/demo_data idempotency.

Runs completely against temporary SQLite databases so yuvora/taskora.db is untouched.
"""

import hashlib
import hmac
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

YUVORA_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = YUVORA_DIR.parent
REAL_DB = YUVORA_DIR / "yuvora.db"

# Use isolated temp DB before importing yuvora modules
TMP_DIR = Path(tempfile.mkdtemp(prefix="yuvora_test_"))
TEST_DB = TMP_DIR / "test_app.db"
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB.as_posix()}"
os.environ["ENV"] = "development"
os.environ["COOKIE_SECURE"] = "0"
os.environ["YUVORA_SECRET_KEY"] = "test-secret-key-for-verification-only-123456"
os.environ["RAZORPAY_KEY_ID"] = "rzp_test_mockkey123"
os.environ["RAZORPAY_KEY_SECRET"] = "mock_razorpay_secret_456"
os.environ["RAZORPAY_WEBHOOK_SECRET"] = "mock_webhook_secret_789"
os.environ["FINDER_FEE_PERCENT"] = "16.7"
os.environ["MIN_FINDER_FEE_PAISE"] = "100"
os.environ["OTP_TTL_MINUTES"] = "60"
os.environ["UPI_ID"] = "yuvora@upi"
os.environ["UPI_NAME"] = "Yuvora"

sys.path.insert(0, str(YUVORA_DIR))
os.chdir(str(YUVORA_DIR))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, inspect, select  # noqa: E402

import app.core.database as database  # noqa: E402
import app.core.models as models  # noqa: E402
import app.core.ratelimit as ratelimit  # noqa: E402
import app.core.security as security  # noqa: E402
import app.core.web as web  # noqa: E402
import app.routers.auth as app_auth  # noqa: E402
import app.routers.payments as payments  # noqa: E402
import app.services.geo as geo  # noqa: E402
import app.services.leaderboard as leaderboard_svc  # noqa: E402
import app.services.moderation as moderation  # noqa: E402
import main as app_main  # noqa: E402


def assert_eq(actual, expected, msg=""):
    if actual != expected:
        raise AssertionError(f"{msg}: expected {expected!r}, got {actual!r}")


def sign_rzp(secret: str, order_id: str, payment_id: str) -> str:
    return hmac.new(
        secret.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256
    ).hexdigest()


def sign_webhook(secret: str, raw_body: bytes) -> str:
    return hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()


def get_csrf(client: TestClient, path: str = "/login") -> str:
    r = client.get(path)
    assert_eq(r.status_code, 200, f"GET {path}")
    token = client.cookies.get(security.CSRF_COOKIE)
    assert token, f"Missing CSRF cookie after GET {path}"
    return token


def login(client: TestClient, email: str, password: str) -> str:
    csrf = get_csrf(client, "/login")
    r = client.post(
        "/login",
        data={"email": email, "password": password, "csrf_token": csrf},
        follow_redirects=False,
    )
    assert_eq(r.status_code, 303, f"Login failed for {email}: {r.text[:200]}")
    return client.cookies.get(security.CSRF_COOKIE) or csrf


def signup(client: TestClient, role: str, name: str, email: str, password: str = "StrongPass1") -> str:
    csrf = get_csrf(client, "/signup")
    r = client.post(
        "/signup",
        data={
            "role": role,
            "name": name,
            "email": email,
            "password": password,
            "confirm_password": password,
            "accept_terms": "1",
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )
    assert_eq(r.status_code, 303, f"Signup failed for {email}: {r.text[:200]}")
    return client.cookies.get(security.CSRF_COOKIE) or csrf


def test_database_url_normalization():
    print("[1/13] Testing DATABASE_URL normalization & SQLite fallback...")
    assert_eq(
        database.normalize_database_url("postgres://u:p@host:5432/db"),
        "postgresql+psycopg2://u:p@host:5432/db",
        "postgres:// rewrite to psycopg2",
    )
    assert_eq(
        database.normalize_database_url("postgresql://u:p@host:5432/db"),
        "postgresql+psycopg2://u:p@host:5432/db",
        "postgresql:// rewrite to psycopg2",
    )
    assert_eq(
        database.normalize_database_url("postgresql+psycopg2://u:p@host:5432/db"),
        "postgresql+psycopg2://u:p@host:5432/db",
        "postgresql+psycopg2:// passthrough",
    )
    pg_eng = create_engine(database.normalize_database_url("postgres://u:p@localhost:5432/db"))
    assert_eq(pg_eng.dialect.driver, "psycopg2", "SQLAlchemy PG driver is psycopg2")
    pg_eng.dispose()
    assert_eq(
        database.normalize_database_url("  sqlite:///:memory:  "),
        "sqlite:///:memory:",
        "strip whitespace",
    )
    fallback = database.normalize_database_url("")
    assert fallback.startswith("sqlite:///") and fallback.endswith("yuvora.db"), fallback
    assert_eq(database.normalize_database_url(None), fallback, "None fallback")


def test_existing_db_migration():
    print("[2/13] Testing ensure_schema() on a copy of real yuvora/taskora.db...")
    copy_db = TMP_DIR / "copy_taskora.db"
    shutil.copy2(REAL_DB, copy_db)

    old_engine = database.engine
    old_url = database.DATABASE_URL
    try:
        copy_url = f"sqlite:///{copy_db.as_posix()}"
        database.engine = create_engine(copy_url, connect_args={"check_same_thread": False})
        database.ensure_schema()
        # Run a second time to verify idempotency
        database.ensure_schema()

        insp = inspect(database.engine)
        task_cols = {c["name"] for c in insp.get_columns("tasks")}
        pay_cols = {c["name"] for c in insp.get_columns("payments")}
        stu_cols = {c["name"] for c in insp.get_columns("student_profiles")}
        biz_cols = {c["name"] for c in insp.get_columns("business_profiles")}
        tables = set(insp.get_table_names())

        for col in ("match_unlocked", "unlocked_at", "finalized_at", "lat", "lng", "location_label", "radius_km"):
            assert col in task_cols, f"Missing tasks.{col}"
        for col in ("payment_type", "task_budget_paise", "fee_percent"):
            assert col in pay_cols, f"Missing payments.{col}"
        for col in ("preferred_payment_method", "payment_handle", "city", "pincode", "lat", "lng", "location_source", "location_updated_at"):
            assert col in stu_cols, f"Missing student_profiles.{col}"
        for col in ("lat", "lng", "location_source", "location_updated_at"):
            assert col in biz_cols, f"Missing business_profiles.{col}"
        assert "task_otps" in tables, "Missing task_otps table"

        conn = sqlite3.connect(str(copy_db))
        pay_types = [r[0] for r in conn.execute("SELECT payment_type FROM payments")]
        assert all(pt in ("legacy", "finder_fee", "escrow") for pt in pay_types), f"Unexpected payment_type rows: {pay_types}"
        unlocked_vals = [r[0] for r in conn.execute("SELECT match_unlocked FROM tasks")]
        assert all(v in (0, 1) for v in unlocked_vals), f"Unexpected match_unlocked vals: {unlocked_vals}"
        conn.close()
    finally:
        database.engine.dispose()
        database.engine = old_engine
        database.DATABASE_URL = old_url


def test_finder_fee_and_signature_helpers():
    print("[3/18] Testing finder fee calculation (16.7% default) & signature helpers...")
    assert_eq(payments.format_fee_percent(), "16.7", "Default formatted fee percent")
    assert_eq(payments.finder_fee_paise(100000), 16700, "16.7% of Rs 1000")
    assert_eq(payments.finder_fee_paise(50000), 8350, "16.7% of Rs 500")
    assert_eq(payments.finder_fee_paise(24000), 4008, "16.7% of Rs 240")
    assert_eq(payments.finder_fee_paise(120000), 20040, "16.7% of Rs 1200")
    assert_eq(payments.finder_fee_paise(500), 100, "min fee clamp Rs 1")
    assert_eq(payments.finder_fee_paise(100), 100, "min fee on Rs 1 task")

    sig = sign_rzp("secret", "order_1", "pay_1")
    assert payments.verify_razorpay_signature("secret", "order_1", "pay_1", sig)
    assert not payments.verify_razorpay_signature("secret", "order_1", "pay_1", "bad")
    assert not payments.verify_razorpay_signature("", "order_1", "pay_1", sig)
    assert not payments.verify_razorpay_signature("secret", "order_1", "pay_1", "")


def test_full_end_to_end_flows():
    print("[4/13] Testing app startup, health, readyz, OpenAPI, and profile privacy...")
    database.ensure_schema()
    with database.SessionLocal() as db:
        admin = models.User(
            role="admin",
            name="Admin Tester",
            email="admin@test.local",
            password_hash=security.hash_password("adminpass99"),
        )
        db.add(admin)
        db.commit()

    biz_client = TestClient(app_main.app)
    stu1_client = TestClient(app_main.app)
    stu2_client = TestClient(app_main.app)
    admin_client = TestClient(app_main.app)
    anon_client = TestClient(app_main.app)

    assert_eq(anon_client.get("/health").json(), {"status": "ok"})
    assert_eq(anon_client.get("/readyz").json(), {"status": "ready"})
    assert_eq(anon_client.get("/").status_code, 200)
    assert_eq(anon_client.get("/about").status_code, 200)
    assert_eq(anon_client.get("/faq").status_code, 200)
    assert_eq(anon_client.get("/explore").status_code, 200)

    openapi_paths = app_main.app.openapi()["paths"]
    assert "/tasks/{task_id}/create-payment-order" in openapi_paths, "Missing create-payment-order route"
    assert "/payments/verify" in openapi_paths, "Missing payments/verify route"
    assert "/payments/webhook" in openapi_paths, "Missing payments/webhook route"
    assert "/tasks/{task_id}/otp/generate" in openapi_paths, "Missing otp/generate route"
    assert "/tasks/{task_id}/otp/verify" in openapi_paths, "Missing otp/verify route"
    assert "/tasks/{task_id}/otp/status" in openapi_paths, "Missing otp/status route"
    assert "/tasks/{task_id}/payments" in openapi_paths, "Missing task payments route"
    assert_eq(sum(1 for r in app_main.app.routes if getattr(r, "path", "") == "/tasks/{task_id}/create-payment-order"), 0, "No top-level duplicate create-payment-order stub")
    assert_eq(sum(1 for r in app_main.app.routes if getattr(r, "path", "") == "/payments/verify"), 0, "No top-level duplicate verify stub")
    assert_eq(sum(1 for r in payments.router.routes if getattr(r, "path", "") == "/tasks/{task_id}/create-payment-order"), 1, "Single payments.router create-payment-order")
    assert_eq(sum(1 for r in payments.router.routes if getattr(r, "path", "") == "/payments/verify"), 1, "Single payments.router verify")

    biz_csrf = signup(biz_client, "business", "Acme Cafe", "biz@test.local")
    stu1_csrf = signup(stu1_client, "student", "Priya Student", "priya@test.local")
    stu2_csrf = signup(stu2_client, "student", "Rohan Student", "rohan@test.local")
    admin_csrf = login(admin_client, "admin@test.local", "adminpass99")

    r = biz_client.post(
        "/dashboard/business-profile",
        data={
            "legal_name": "Acme Cafe LLP",
            "display_name": "Acme Cafe",
            "address_line": "10 Mall Road",
            "city": "Mandi",
            "state": "HP",
            "pincode": "175001",
            "contact_phone": "+91-9876543210",
            "gst_or_reg_number": "",
            "website_url": "https://example.com",
            "csrf_token": biz_csrf,
        },
        follow_redirects=False,
    )
    assert_eq(r.status_code, 303, "Save business profile")

    r = stu1_client.post(
        "/dashboard/student-profile",
        data={
            "college_name": "IIT Mandi",
            "degree_or_stream": "B.Tech CSE",
            "graduation_year": "2027",
            "skills_text": "Excel, Canva",
            "city": "Mandi",
            "pincode": "175075",
            "portfolio_url": "",
            "id_proof_url": "https://yuvora.local/id",
            "preferred_payment_method": "upi",
            "payment_handle": "priya@okicici",
            "csrf_token": stu1_csrf,
        },
        follow_redirects=False,
    )
    assert_eq(r.status_code, 303, "Save student1 profile")

    with database.SessionLocal() as db:
        stu1_id = db.scalar(select(models.User.id).where(models.User.email == "priya@test.local"))
        stu2_id = db.scalar(select(models.User.id).where(models.User.email == "rohan@test.local"))
        biz_id = db.scalar(select(models.User.id).where(models.User.email == "biz@test.local"))

    r = admin_client.post(
        f"/dashboard/verify/student/{stu1_id}",
        data={"decision": "verified", "csrf_token": admin_csrf},
        follow_redirects=False,
    )
    assert_eq(r.status_code, 303, "Admin verify student 1")

    r = stu1_client.post(
        "/dashboard/student-profile",
        data={
            "college_name": "IIT Mandi",
            "degree_or_stream": "B.Tech CSE",
            "graduation_year": "2027",
            "skills_text": "Excel, Canva",
            "city": "Mandi",
            "pincode": "175075",
            "portfolio_url": "",
            "id_proof_url": "https://yuvora.local/id",
            "preferred_payment_method": "upi",
            "payment_handle": "priya.new@okicici",
            "csrf_token": stu1_csrf,
        },
        follow_redirects=False,
    )
    assert_eq(r.status_code, 303, "Update student1 payment handle")
    with database.SessionLocal() as db:
        sp = db.get(models.StudentProfile, stu1_id)
        assert_eq(sp.verification_status, "verified", "Payment method edit kept verified status")
        assert_eq(sp.payment_handle, "priya.new@okicici", "Payment handle persisted")

    assert "priya.new@okicici" in stu1_client.get(f"/students/{stu1_id}").text
    assert "priya.new@okicici" in admin_client.get(f"/students/{stu1_id}").text
    biz_profile_before = biz_client.get(f"/students/{stu1_id}").text
    assert "priya.new@okicici" not in biz_profile_before, "Leaked payment handle before unlock!"
    assert "priya@test.local" not in biz_profile_before, "Leaked student email before unlock!"
    assert "priya.new@okicici" not in biz_client.get("/talent").text, "Leaked handle on /talent!"

    print("[5/13] Testing task creation, accept, locked privacy, Razorpay finder's fee & unlock...")
    r = biz_client.post(
        "/tasks/new",
        data={
            "title": "On-site shelf stock count",
            "description": "Count inventory shelves on Saturday morning.",
            "budget_rupees": "1000",
            "max_assignees": "1",
            "category": "Business Operations",
            "skills": "Excel",
            "work_mode": "On-site",
            "deliverables": "Filled stock sheet",
            "csrf_token": biz_csrf,
        },
        follow_redirects=False,
    )
    assert_eq(r.status_code, 303, "Create task")
    task_id = int(r.headers["location"].split("/tasks/")[1].split("/")[0])

    r = stu1_client.post(
        f"/tasks/{task_id}/apply-form",
        data={"pitch": "Available Saturday morning!", "csrf_token": stu1_csrf},
        follow_redirects=False,
    )
    assert_eq(r.status_code, 303, "Apply to task")
    with database.SessionLocal() as db:
        app_id = db.scalar(select(models.Application.id).where(models.Application.task_id == task_id))
    r = biz_client.post(
        f"/tasks/{task_id}/applications/{app_id}/accept",
        data={"csrf_token": biz_csrf},
        follow_redirects=False,
    )
    assert_eq(r.status_code, 303, "Accept student 1")

    biz_view_locked = biz_client.get(f"/tasks/{task_id}/view").text
    stu_view_locked = stu1_client.get(f"/tasks/{task_id}/view").text
    assert "priya@test.local" not in biz_view_locked, "Student email leaked to business before unlock!"
    assert "priya.new@okicici" not in biz_view_locked, "Student payment handle leaked before unlock!"
    assert "biz@test.local" not in stu_view_locked, "Business email leaked to student before unlock!"
    assert "+91-9876543210" not in stu_view_locked, "Business phone leaked to student before unlock!"

    r = biz_client.post(
        f"/tasks/{task_id}/otp/generate",
        json={"student_id": stu1_id},
        headers={"Accept": "application/json", "X-CSRF-Token": biz_csrf},
    )
    assert_eq(r.status_code, 402, "OTP generate blocked while locked")

    pay_html = biz_client.get(f"/tasks/{task_id}/pay").text
    assert "₹1,000" in pay_html and "₹833" in pay_html and "₹167" in pay_html, "Pay page missing 100% escrow / 83.3% / 16.7% breakdown"
    assert "escrow" in pay_html.lower() and "83.3%" in pay_html and "16.7%" in pay_html, "Missing escrow split copy on /pay"

    fake_order_resp = {"id": "order_test_fee_001", "amount": 100000, "currency": "INR"}
    mock_client = MagicMock()
    mock_client.order.create.return_value = fake_order_resp

    with patch("app.routers.payments.razorpay.Client", return_value=mock_client):
        r = biz_client.post(
            f"/tasks/{task_id}/create-payment-order",
            headers={"X-CSRF-Token": biz_csrf},
        )
    assert_eq(r.status_code, 200, f"Create order failed: {r.text}")
    order_json = r.json()
    assert_eq(order_json["amount"], 100000, "Razorpay order amount must equal 100% upfront task budget")
    assert_eq(order_json["platform_fee_paise"], 16700)
    assert_eq(order_json["student_payout_paise"], 83300)
    assert_eq(order_json["task_budget_paise"], 100000)
    called_payload = mock_client.order.create.call_args[0][0]
    assert_eq(called_payload["amount"], 100000, "SDK called with 100% upfront escrow budget")
    assert_eq(called_payload["notes"]["purpose"], "escrow")

    r = biz_client.post(
        "/payments/verify",
        data={
            "razorpay_order_id": "order_test_fee_001",
            "razorpay_payment_id": "pay_test_001",
            "razorpay_signature": "deadbeefinvalid",
        },
        headers={"X-CSRF-Token": biz_csrf},
    )
    assert_eq(r.status_code, 400, "Invalid signature rejected")
    with database.SessionLocal() as db:
        assert_eq(db.get(models.Task, task_id).match_unlocked, False, "Task still locked after bad sig")

    valid_sig = sign_rzp("mock_razorpay_secret_456", "order_test_fee_001", "pay_test_001")
    r = biz_client.post(
        "/payments/verify",
        data={
            "razorpay_order_id": "order_test_fee_001",
            "razorpay_payment_id": "pay_test_001",
            "razorpay_signature": valid_sig,
        },
        headers={"X-CSRF-Token": biz_csrf},
    )
    assert_eq(r.status_code, 200, f"Valid signature verify failed: {r.text}")
    assert_eq(r.json()["match_unlocked"], True)

    r2 = biz_client.post(
        "/payments/verify",
        data={
            "razorpay_order_id": "order_test_fee_001",
            "razorpay_payment_id": "pay_test_001",
            "razorpay_signature": valid_sig,
        },
        headers={"X-CSRF-Token": biz_csrf},
    )
    assert_eq(r2.status_code, 200, "Idempotent verify")

    biz_view_unlocked = biz_client.get(f"/tasks/{task_id}/view").text
    stu_view_unlocked = stu1_client.get(f"/tasks/{task_id}/view").text
    assert "priya@test.local" in biz_view_unlocked, "Student email missing after unlock!"
    assert "Funds Locked in Escrow" in biz_view_unlocked, "Escrow held banner missing after unlock!"
    assert "biz@test.local" in stu_view_unlocked, "Business email missing after unlock!"
    assert "+91-9876543210" in stu_view_unlocked, "Business phone missing after unlock!"
    assert "priya.new@okicici" in biz_client.get(f"/students/{stu1_id}").text

    assert_eq(stu2_client.get(f"/tasks/{task_id}/payments").status_code, 403)
    assert_eq(stu2_client.get(f"/tasks/{task_id}/otp/status").status_code, 403)
    assert "priya.new@okicici" not in stu2_client.get(f"/students/{stu1_id}").text

    r = biz_client.post(f"/tasks/{task_id}/cancel", data={"csrf_token": biz_csrf})
    assert_eq(r.status_code, 409, "Cancel blocked (409) while escrow is held")
    r = biz_client.post(
        f"/tasks/{task_id}/edit",
        data={"title": "Edited", "description": "Edited desc", "budget_rupees": "500", "csrf_token": biz_csrf},
    )
    assert_eq(r.status_code, 400, "Edit blocked after unlock")

    biz_dash = biz_client.get("/dashboard")
    stu_dash = stu1_client.get("/dashboard")
    assert_eq(biz_dash.status_code, 200)
    assert_eq(stu_dash.status_code, 200)
    assert 'class="who" href="/dashboard#profile"' in biz_dash.text
    assert 'class="who" href="/dashboard#profile"' in stu_dash.text
    assert_eq(admin_client.get("/dashboard").status_code, 200)
    assert_eq(biz_client.get("/payments").status_code, 200)
    assert_eq(stu1_client.get("/payments").status_code, 200)
    assert_eq(admin_client.get("/payments").status_code, 200)

    print("[6/13] Testing on-site Student OTP generation, hashing, lockout, expiry & finalization...")
    r = stu1_client.post(
        f"/tasks/{task_id}/otp/generate",
        json={},
        headers={"Accept": "application/json", "X-CSRF-Token": stu1_csrf},
    )
    assert_eq(r.status_code, 403, "Student cannot generate OTP")

    r_html = biz_client.post(
        f"/tasks/{task_id}/otp/generate",
        data={"student_id": str(stu1_id), "csrf_token": biz_csrf},
    )
    assert_eq(r_html.status_code, 200, "HTML OTP generate failed")
    assert "otp-code" in r_html.text
    assert_eq(r_html.headers.get("cache-control"), "no-store", "HTML OTP response is no-store")

    r = biz_client.post(
        f"/tasks/{task_id}/otp/generate",
        json={"student_id": stu1_id},
        headers={"Accept": "application/json", "X-CSRF-Token": biz_csrf},
    )
    assert_eq(r.status_code, 200, f"JSON OTP generate failed: {r.text}")
    assert_eq(r.headers.get("cache-control"), "no-store", "JSON OTP response is no-store")
    otp_code = r.json()["otp"]
    assert len(otp_code) == 6 and otp_code.isdigit(), f"Bad OTP: {otp_code}"

    with database.SessionLocal() as db:
        otp_rows = db.scalars(select(models.TaskOTP).where(models.TaskOTP.task_id == task_id)).all()
        assert len(otp_rows) == 2 and otp_rows[0].is_active is False and otp_rows[1].is_active is True
        assert otp_rows[1].otp_hash != otp_code
        notifs = db.scalars(select(models.Notification).where(models.Notification.user_id == stu1_id)).all()
        assert all(otp_code not in n.message for n in notifs), "OTP leaked in notification!"
    status_resp = stu1_client.get(f"/tasks/{task_id}/otp/status").json()
    assert otp_code not in json.dumps(status_resp), "OTP leaked in status endpoint!"

    bad_code = "000000" if otp_code != "000000" else "999999"
    for attempt in range(5):
        r = stu1_client.post(
            f"/tasks/{task_id}/otp/verify",
            json={"otp": bad_code},
            headers={"Accept": "application/json", "X-CSRF-Token": stu1_csrf},
        )
        expected = 429 if attempt == 4 else 400
        assert_eq(r.status_code, expected, f"Wrong attempt {attempt + 1}")
    r = stu1_client.post(
        f"/tasks/{task_id}/otp/verify",
        json={"otp": otp_code},
        headers={"Accept": "application/json", "X-CSRF-Token": stu1_csrf},
    )
    assert_eq(r.status_code, 400, "Locked-out OTP rejected even with real code")

    r = biz_client.post(
        f"/tasks/{task_id}/otp/generate",
        json={"student_id": stu1_id},
        headers={"Accept": "application/json", "X-CSRF-Token": biz_csrf},
    )
    exp_code = r.json()["otp"]
    with database.SessionLocal() as db:
        row = db.scalars(
            select(models.TaskOTP).where(
                models.TaskOTP.task_id == task_id, models.TaskOTP.is_active.is_(True)
            )
        ).first()
        row.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
        db.commit()
    r = stu1_client.post(
        f"/tasks/{task_id}/otp/verify",
        json={"otp": exp_code},
        headers={"Accept": "application/json", "X-CSRF-Token": stu1_csrf},
    )
    assert_eq(r.status_code, 400, "Expired OTP rejected")

    r = biz_client.post(
        f"/tasks/{task_id}/otp/generate",
        json={"student_id": stu1_id},
        headers={"Accept": "application/json", "X-CSRF-Token": biz_csrf},
    )
    final_code = r.json()["otp"]
    r = stu1_client.post(
        f"/tasks/{task_id}/otp/verify",
        data={"otp": final_code, "csrf_token": stu1_csrf},
        follow_redirects=False,
    )
    assert_eq(r.status_code, 303, f"Student OTP verify redirect failed: {r.text[:200]}")
    assert "done=finalized" in r.headers["location"], r.headers["location"]

    task_api = anon_client.get(f"/tasks/{task_id}").json()
    assert_eq(task_api["status"], "finalized")
    assert_eq(task_api["match_unlocked"], True)
    assert_eq(task_api["finder_fee_paise"], 16700)
    assert task_api["finalized_at"] is not None

    r = stu1_client.post(
        f"/tasks/{task_id}/submit-form",
        data={"submission_url": "https://example.com", "notes": "late", "csrf_token": stu1_csrf},
    )
    assert_eq(r.status_code, 400, "Submit blocked after finalized")
    r = biz_client.post(
        f"/tasks/{task_id}/otp/generate",
        json={"student_id": stu1_id},
        headers={"Accept": "application/json", "X-CSRF-Token": biz_csrf},
    )
    assert_eq(r.status_code, 409, "OTP regen blocked after finalized")
    assert_eq(biz_client.get(f"/tasks/{task_id}/pay").status_code, 200, "/pay renders cleanly when finalized")

    print("[7/13] Testing webhook unlock & multi-assignee OTP finalization + UPI finder's fee...")
    r = biz_client.post(
        "/tasks/new",
        data={
            "title": "Campus survey team (2 students)",
            "description": "Collect 40 student responses on campus.",
            "budget_rupees": "2000",
            "max_assignees": "2",
            "category": "Research",
            "work_mode": "On-site",
            "csrf_token": biz_csrf,
        },
        follow_redirects=False,
    )
    task2_id = int(r.headers["location"].split("/tasks/")[1].split("/")[0])
    stu1_client.post(f"/tasks/{task2_id}/apply-form", data={"pitch": "In!", "csrf_token": stu1_csrf}, follow_redirects=False)
    stu2_client.post(f"/tasks/{task2_id}/apply-form", data={"pitch": "Me too!", "csrf_token": stu2_csrf}, follow_redirects=False)
    with database.SessionLocal() as db:
        apps = db.scalars(select(models.Application).where(models.Application.task_id == task2_id)).all()
    biz_client.post(f"/tasks/{task2_id}/applications/{apps[0].id}/accept", data={"csrf_token": biz_csrf}, follow_redirects=False)
    early_sub = stu1_client.post(
        f"/tasks/{task2_id}/submit-form",
        data={"submission_url": "https://example.com/early", "notes": "early", "csrf_token": stu1_csrf},
    )
    assert_eq(early_sub.status_code, 400, "Submit blocked while multi-assignee task still open")
    biz_client.post(f"/tasks/{task2_id}/applications/{apps[1].id}/accept", data={"csrf_token": biz_csrf}, follow_redirects=False)

    mock_client2 = MagicMock()
    mock_client2.order.create.return_value = {"id": "order_wh_002", "amount": 200000, "currency": "INR"}
    with patch("app.routers.payments.razorpay.Client", return_value=mock_client2):
        r = biz_client.post(f"/tasks/{task2_id}/create-payment-order", headers={"X-CSRF-Token": biz_csrf})
    assert_eq(r.status_code, 200)
    assert_eq(r.json()["amount"], 200000)

    wh_body = json.dumps({
        "event": "payment.captured",
        "payload": {"payment": {"entity": {"id": "pay_wh_002", "order_id": "order_wh_002", "amount": 200000}}},
    }).encode()
    assert_eq(
        anon_client.post("/payments/webhook", content=wh_body, headers={"x-razorpay-signature": "bad"}).status_code,
        400,
    )
    for bad_entity in (
        {"id": "pay_wh_wrong", "order_id": "order_wh_002", "amount": 100, "currency": "INR", "status": "captured"},
        {"id": "pay_wh_curr", "order_id": "order_wh_002", "amount": 200000, "currency": "USD", "status": "captured"},
        {"id": "pay_wh_auth", "order_id": "order_wh_002", "amount": 200000, "currency": "INR", "status": "authorized"},
    ):
        bad_body = json.dumps({"event": "payment.captured", "payload": {"payment": {"entity": bad_entity}}}).encode()
        anon_client.post(
            "/payments/webhook",
            content=bad_body,
            headers={"x-razorpay-signature": sign_webhook("mock_webhook_secret_789", bad_body)},
        )
    with database.SessionLocal() as db:
        assert_eq(db.get(models.Task, task2_id).match_unlocked, False, "Bad webhook entity must not unlock")

    r = anon_client.post(
        "/payments/webhook",
        content=wh_body,
        headers={"x-razorpay-signature": sign_webhook("mock_webhook_secret_789", wh_body)},
    )
    assert_eq(r.status_code, 200)
    with database.SessionLocal() as db:
        assert_eq(db.get(models.Task, task2_id).match_unlocked, True, "Webhook unlocked task")

    otp1 = biz_client.post(
        f"/tasks/{task2_id}/otp/generate",
        json={"student_id": stu1_id},
        headers={"Accept": "application/json", "X-CSRF-Token": biz_csrf},
    ).json()["otp"]
    v1 = stu1_client.post(
        f"/tasks/{task2_id}/otp/verify",
        json={"otp": otp1},
        headers={"Accept": "application/json", "X-CSRF-Token": stu1_csrf},
    ).json()
    assert_eq(v1["verified"], True)
    assert_eq(v1["task_status"], "assigned", "Should not finalize until both students verified")

    otp2 = biz_client.post(
        f"/tasks/{task2_id}/otp/generate",
        json={"student_id": stu2_id},
        headers={"Accept": "application/json", "X-CSRF-Token": biz_csrf},
    ).json()["otp"]
    v2 = stu2_client.post(
        f"/tasks/{task2_id}/otp/verify",
        json={"otp": otp2},
        headers={"Accept": "application/json", "X-CSRF-Token": stu2_csrf},
    ).json()
    assert_eq(v2["verified"], True)
    assert_eq(v2["task_status"], "finalized", "Finalized after both students verified")

    r = biz_client.post(
        "/tasks/new",
        data={
            "title": "UPI fee fallback check",
            "description": "Quick flyer design check task.",
            "budget_rupees": "500",
            "max_assignees": "1",
            "csrf_token": biz_csrf,
        },
        follow_redirects=False,
    )
    task3_id = int(r.headers["location"].split("/tasks/")[1].split("/")[0])
    stu1_client.post(f"/tasks/{task3_id}/apply-form", data={"pitch": "Sure", "csrf_token": stu1_csrf}, follow_redirects=False)
    with database.SessionLocal() as db:
        app3_id = db.scalar(select(models.Application.id).where(models.Application.task_id == task3_id))
    biz_client.post(f"/tasks/{task3_id}/applications/{app3_id}/accept", data={"csrf_token": biz_csrf}, follow_redirects=False)
    upi_info = payments.upi_details(database.SessionLocal().get(models.Task, task3_id))
    assert_eq(upi_info["amount_paise"], 50000, "UPI Escrow QR collects 100% upfront budget (Rs 500)")
    assert "am=500.00" in upi_info["link"], upi_info["link"]

    r = biz_client.post(
        f"/tasks/{task3_id}/upi-payment",
        data={"utr": "123456789012", "csrf_token": biz_csrf},
        follow_redirects=False,
    )
    assert_eq(r.status_code, 303)
    with database.SessionLocal() as db:
        upi_pay = db.scalar(select(models.Payment).where(models.Payment.task_id == task3_id))
        assert_eq(upi_pay.amount_paise, 50000, "UPI Escrow DB record holds 100% upfront budget")
        assert_eq(upi_pay.payment_type, "escrow")
        assert_eq(upi_pay.platform_fee_paise, 8350)
        assert_eq(upi_pay.student_payout_paise, 41650)
        upi_pay_id = upi_pay.id
    r = admin_client.post(
        f"/payments/upi/{upi_pay_id}/approve",
        data={"csrf_token": admin_csrf},
        follow_redirects=False,
    )
    assert_eq(r.status_code, 303)
    with database.SessionLocal() as db:
        assert_eq(db.get(models.Task, task3_id).match_unlocked, True, "Admin UPI approve unlocked match")

    r = admin_client.patch(
        f"/admin/verify/student/{stu1_id}",
        json={"admin_id": biz_id, "verification_status": "verified"},
    )
    assert_eq(r.status_code, 200)
    with database.SessionLocal() as db:
        admin_id_real = db.scalar(select(models.User.id).where(models.User.email == "admin@test.local"))
        assert_eq(db.get(models.StudentProfile, stu1_id).verified_by_admin_id, admin_id_real, "Admin audit uses real admin.id")

    assert_eq(stu2_client.post("/logout", data={}).status_code, 403, "Logout rejects missing CSRF")
    assert_eq(stu2_client.post("/logout", data={"csrf_token": stu2_csrf}, follow_redirects=False).status_code, 303, "Logout succeeds with CSRF")

    import subprocess
    env_prod = os.environ.copy()
    env_prod["DATABASE_URL"] = "postgresql://u:p@localhost:5432/db"
    env_prod["YUVORA_SECRET_KEY"] = "too-short"
    env_prod["TASKORA_SECRET_KEY"] = ""
    fail_res = subprocess.run(
        [sys.executable, "-c", "import app.core.security as security"],
        cwd=str(YUVORA_DIR), env=env_prod, capture_output=True, text=True,
    )
    assert fail_res.returncode != 0 and "YUVORA_SECRET_KEY" in fail_res.stderr, "Production secret fail-fast check"


def test_group_8_location_matching():
    print("[8/13] Testing location matching (geo.py, /location/update|clear, /explore, /talent, address gating)...")

    assert_eq(geo.haversine_km(31.7754, 76.9861, 31.7754, 76.9861), 0.0, "Zero distance")
    d_mandi = geo.haversine_km(31.7754, 76.9861, 31.7084, 76.9318)
    assert 7.0 < d_mandi < 12.0, f"Expected IIT Mandi -> Mandi ~9 km, got {d_mandi}"
    min_lat, max_lat, min_lng, max_lng = geo.bounding_box(31.1048, 77.1734, 10.0)
    assert min_lat < 31.1048 < max_lat and min_lng < 77.1734 < max_lng
    assert_eq(geo.round_coord(31.775412, 2), 31.78, "2dp rounding")
    assert_eq(geo.format_distance(0.4), "Within 1 km")
    assert_eq(geo.format_distance(8.2), "~8 km away")
    assert_eq(geo.format_distance(42.0), "25+ km away")
    assert_eq(geo.format_distance(None), "")

    near_score = geo.proximity_rank_score(2.0, 0.5, True, 1.0, False)
    far_score = geo.proximity_rank_score(40.0, 0.5, True, 1.0, False)
    assert near_score > far_score, "Closer on-site task must score higher"

    for q, expected_city in (
        ("iit_mandi", "Mandi"),
        ("Mandi", "Mandi"),
        ("NIT Hamirpur", "Hamirpur"),
        ("Shimla", "Shimla"),
        ("171001", "Shimla"),
        ("COEP Pune", "Pune"),
        ("Pune", "Pune"),
        ("Jaipur", "Jaipur"),
        ("Indore", "Indore"),
        ("Dehradun", "Dehradun"),
        ("trichy", "Tiruchirappalli"),
        ("mysore", "Mysuru"),
        ("vizag", "Visakhapatnam"),
    ):
        p = geo.resolve_location_preset(q)
        assert p is not None and p["city"] == expected_city, f"Preset resolve failed for {q}: {p}"
    assert geo.resolve_location_preset("NonexistentPlace999") is None

    biz_c = TestClient(app_main.app)
    stu_near_c = TestClient(app_main.app)
    stu_far_c = TestClient(app_main.app)
    admin_c = TestClient(app_main.app)

    biz_csrf = signup(biz_c, "business", "Shimla Bakery", "loc_biz@test.local")
    stu_near_csrf = signup(stu_near_c, "student", "Shimla Student", "loc_stu_near@test.local")
    stu_far_csrf = signup(stu_far_c, "student", "Pune Student", "loc_stu_far@test.local")
    admin_csrf = login(admin_c, "admin@test.local", "adminpass99")

    with database.SessionLocal() as db:
        stu_near_id = db.scalar(select(models.User.id).where(models.User.email == "loc_stu_near@test.local"))
        stu_far_id = db.scalar(select(models.User.id).where(models.User.email == "loc_stu_far@test.local"))
        biz_loc_id = db.scalar(select(models.User.id).where(models.User.email == "loc_biz@test.local"))

    r = biz_c.post(
        "/dashboard/business-profile",
        data={
            "legal_name": "Shimla Bakery LLP",
            "display_name": "Shimla Bakery",
            "address_line": "42 Secret Cedar Lane",
            "city": "Shimla",
            "state": "HP",
            "pincode": "171001",
            "contact_phone": "+91-9988776655",
            "csrf_token": biz_csrf,
        },
        follow_redirects=False,
    )
    assert_eq(r.status_code, 303)
    for sc, scsrf, col, cty in (
        (stu_near_c, stu_near_csrf, "HPU Shimla", "Shimla"),
        (stu_far_c, stu_far_csrf, "COEP Pune", "Pune"),
    ):
        r = sc.post(
            "/dashboard/student-profile",
            data={
                "college_name": col,
                "degree_or_stream": "B.Tech",
                "graduation_year": "2027",
                "skills_text": "Excel, Canva",
                "city": cty,
                "csrf_token": scsrf,
            },
            follow_redirects=False,
        )
        assert_eq(r.status_code, 303)
    for sid in (stu_near_id, stu_far_id):
        r = admin_c.post(
            f"/dashboard/verify/student/{sid}",
            data={"decision": "verified", "csrf_token": admin_csrf},
            follow_redirects=False,
        )
        assert_eq(r.status_code, 303)

    for bad_payload in (
        {"lat": "NaN", "lng": "77.17"},
        {"lat": "inf", "lng": "77.17"},
        {"lat": "-inf", "lng": "77.17"},
        {"lat": "91.0", "lng": "77.17"},
        {"lat": "-91.0", "lng": "77.17"},
        {"lat": "31.1", "lng": "181.0"},
        {"lat": "31.1", "lng": "-181.0"},
        {"lat": "31.1"},
        {"lng": "77.17"},
    ):
        r = stu_near_c.post(
            "/location/update",
            json=bad_payload,
            headers={"Accept": "application/json", "X-CSRF-Token": stu_near_csrf},
        )
        assert_eq(r.status_code, 400, f"Invalid coords must be rejected: {bad_payload}")

    r = stu_near_c.post(
        "/location/update",
        json={"lat": 31.77541, "lng": 76.98619, "source": "gps"},
        headers={"Accept": "application/json", "X-CSRF-Token": stu_near_csrf},
    )
    assert_eq(r.status_code, 200, f"GPS update failed: {r.text}")
    assert_eq(r.json()["lat"], 31.78, "Student lat rounded to 2dp")
    assert_eq(r.json()["lng"], 76.99, "Student lng rounded to 2dp")
    with database.SessionLocal() as db:
        sp = db.get(models.StudentProfile, stu_near_id)
        assert_eq(sp.lat, 31.78)
        assert_eq(sp.lng, 76.99)
        assert_eq(sp.verification_status, "verified", "GPS location update kept verified status")

    r = stu_near_c.post(
        "/location/update",
        json={"place": "Shimla"},
        headers={"Accept": "application/json", "X-CSRF-Token": stu_near_csrf},
    )
    assert_eq(r.status_code, 200)
    assert_eq(r.json()["lat"], 31.1, "Shimla preset rounded to 2dp")
    assert_eq(r.json()["lng"], 77.17, "Shimla preset rounded to 2dp")
    with database.SessionLocal() as db:
        assert_eq(db.get(models.StudentProfile, stu_near_id).verification_status, "verified")

    r = stu_far_c.post(
        "/location/update",
        json={"place": "COEP Pune"},
        headers={"Accept": "application/json", "X-CSRF-Token": stu_far_csrf},
    )
    assert_eq(r.status_code, 200)

    # #30 fix 1: Business preset update must NOT overwrite BusinessProfile.city or pincode
    # Also businesses only accept city presets (allow_campuses=False)
    r = biz_c.post(
        "/location/update",
        json={"place": "Pune"},
        headers={"Accept": "application/json", "X-CSRF-Token": biz_csrf},
    )
    assert_eq(r.status_code, 200)
    with database.SessionLocal() as db:
        bp = db.get(models.BusinessProfile, biz_loc_id)
        assert_eq(bp.city, "Shimla", "Business preset must not overwrite legal city")
        assert_eq(bp.pincode, "171001", "Business preset must not overwrite legal pincode")

    r = biz_c.post(
        "/location/update",
        json={"lat": 31.1048, "lng": 77.1734, "city": "Jaipur", "pincode": "302001", "source": "gps"},
        headers={"Accept": "application/json", "X-CSRF-Token": biz_csrf},
    )
    assert_eq(r.status_code, 200)
    with database.SessionLocal() as db:
        bp = db.get(models.BusinessProfile, biz_loc_id)
        assert_eq(bp.lat, 31.1048, "Business GPS keeps precision")
        assert_eq(bp.lng, 77.1734, "Business GPS keeps precision")
        assert_eq(bp.city, "Shimla", "Business GPS must not overwrite legal city")
        assert_eq(bp.pincode, "171001", "Business GPS must not overwrite legal pincode")

    r = stu_near_c.post(
        "/location/clear",
        json={},
        headers={"Accept": "application/json", "X-CSRF-Token": stu_near_csrf},
    )
    assert_eq(r.status_code, 200)
    with database.SessionLocal() as db:
        sp = db.get(models.StudentProfile, stu_near_id)
        assert sp.lat is None and sp.lng is None, "Location cleared in DB"
    r = stu_near_c.post(
        "/location/update",
        json={"place": "Shimla"},
        headers={"Accept": "application/json", "X-CSRF-Token": stu_near_csrf},
    )
    assert_eq(r.status_code, 200)

    def make_task(title, mode, lat="", lng="", label=""):
        resp = biz_c.post(
            "/tasks/new",
            data={
                "title": title,
                "description": f"Location test task: {title}",
                "budget_rupees": "800",
                "max_assignees": "1",
                "category": "Business Operations",
                "skills": "Excel",
                "work_mode": mode,
                "lat": lat,
                "lng": lng,
                "location_label": label,
                "csrf_token": biz_csrf,
            },
            follow_redirects=False,
        )
        assert_eq(resp.status_code, 303, f"Create task {title}")
        return int(resp.headers["location"].split("/tasks/")[1].split("/")[0])

    t_near_id = make_task("Shimla On-site Nearby Task", "On-site", "31.1048", "77.1734", "Mall Road, Shimla")
    make_task("Pune On-site Far Task", "On-site", "18.5204", "73.8567", "FC Road, Pune")
    # #30 fix 2: Remote task submitted with stale venue coords/label/radius must clear them all
    resp_remote = biz_c.post(
        "/tasks/new",
        data={
            "title": "Anytime Remote Location Task",
            "description": "Location test task: Remote with stale coords",
            "budget_rupees": "800",
            "max_assignees": "1",
            "category": "Business Operations",
            "skills": "Excel",
            "work_mode": "Remote",
            "lat": "31.1048",
            "lng": "77.1734",
            "location_label": "Stale Venue Label",
            "radius_km": "10",
            "csrf_token": biz_csrf,
        },
        follow_redirects=False,
    )
    assert_eq(resp_remote.status_code, 303, "Create Remote task with stale coords")
    t_remote_id = int(resp_remote.headers["location"].split("/tasks/")[1].split("/")[0])
    with database.SessionLocal() as db:
        rt = db.get(models.Task, t_remote_id)
        assert rt.lat is None and rt.lng is None, f"Remote task must clear lat/lng, got ({rt.lat}, {rt.lng})"
        assert rt.location_label is None, f"Remote task must clear location_label, got {rt.location_label!r}"
        assert rt.radius_km is None, f"Remote task must clear radius_km, got {rt.radius_km!r}"

    explore_html = stu_near_c.get("/explore?sort=near&radius=10").text
    assert "Shimla On-site Nearby Task" in explore_html, "Nearby On-site task missing"
    assert "Anytime Remote Location Task" in explore_html, "Remote task must be preserved with radius filter"
    assert "Pune On-site Far Task" not in explore_html, "Far On-site task should be filtered out by radius=10"
    assert explore_html.index("Shimla On-site Nearby Task") < explore_html.index("Anytime Remote Location Task"), (
        "Nearby On-site task should rank above Remote task in sort=near"
    )

    talent_html = biz_c.get("/talent?sort=near").text
    assert "Shimla Student" in talent_html and "Pune Student" in talent_html
    assert talent_html.index("Shimla Student") < talent_html.index("Pune Student"), (
        "Nearby student must rank above distant student on /talent?sort=near"
    )
    assert "Within 1 km" in talent_html or "km away" in talent_html, "Distance badge missing on /talent"

    view_open = stu_near_c.get(f"/tasks/{t_near_id}/view").text
    assert "Within 1 km" in view_open or "km away" in view_open, "Distance badge missing on /tasks/{id}/view"
    assert "42 Secret Cedar Lane" not in view_open, "Business street address leaked before accept/unlock!"

    r = stu_near_c.post(
        f"/tasks/{t_near_id}/apply-form",
        data={"pitch": "I am right here in Shimla!", "csrf_token": stu_near_csrf},
        follow_redirects=False,
    )
    assert_eq(r.status_code, 303)
    with database.SessionLocal() as db:
        near_app_id = db.scalar(select(models.Application.id).where(models.Application.task_id == t_near_id))
    r = biz_c.post(
        f"/tasks/{t_near_id}/applications/{near_app_id}/accept",
        data={"csrf_token": biz_csrf},
        follow_redirects=False,
    )
    assert_eq(r.status_code, 303)
    view_locked = stu_near_c.get(f"/tasks/{t_near_id}/view").text
    assert "42 Secret Cedar Lane" not in view_locked, "Business street address leaked while match locked!"

    mock_c = MagicMock()
    mock_c.order.create.return_value = {"id": "order_loc_unlock_1", "amount": 80000, "currency": "INR"}
    with patch("app.routers.payments.razorpay.Client", return_value=mock_c):
        assert_eq(
            biz_c.post(f"/tasks/{t_near_id}/create-payment-order", headers={"X-CSRF-Token": biz_csrf}).status_code,
            200,
        )
    sig = sign_rzp("mock_razorpay_secret_456", "order_loc_unlock_1", "pay_loc_unlock_1")
    assert_eq(
        biz_c.post(
            "/payments/verify",
            data={
                "razorpay_order_id": "order_loc_unlock_1",
                "razorpay_payment_id": "pay_loc_unlock_1",
                "razorpay_signature": sig,
            },
            headers={"X-CSRF-Token": biz_csrf},
        ).status_code,
        200,
    )
    view_unlocked = stu_near_c.get(f"/tasks/{t_near_id}/view").text
    assert "42 Secret Cedar Lane" in view_unlocked, "Business address missing after match unlock!"


def test_group_9_public_leaderboard():
    print("[9/13] Testing public leaderboard (/leaderboard, ?verified=1, /api/leaderboard, privacy)...")
    anon_c = TestClient(app_main.app)
    stu_c = TestClient(app_main.app)
    biz_c = TestClient(app_main.app)
    admin_c = TestClient(app_main.app)

    login(stu_c, "priya@test.local", "StrongPass1")
    login(biz_c, "biz@test.local", "StrongPass1")
    login(admin_c, "admin@test.local", "adminpass99")

    sensitive_strings = (
        "priya@test.local",
        "rohan@test.local",
        "biz@test.local",
        "loc_biz@test.local",
        "admin@test.local",
        "+91-9876543210",
        "+91-9988776655",
        "10 Mall Road",
        "42 Secret Cedar Lane",
        "priya.new@okicici",
        "aryan.vishrut@okhdfcbank",
    )

    for label, client in (("anon", anon_c), ("student", stu_c), ("business", biz_c), ("admin", admin_c)):
        r = client.get("/leaderboard")
        assert_eq(r.status_code, 200, f"/leaderboard failed for {label}")
        assert "Leaderboard" in r.text and "Priya Student" in r.text
        for secret in sensitive_strings:
            assert secret not in r.text, f"PII leak ({secret}) on /leaderboard for {label}!"

        r_ver = client.get("/leaderboard?verified=1")
        assert_eq(r_ver.status_code, 200, f"/leaderboard?verified=1 failed for {label}")
        assert "Priya Student" in r_ver.text
        assert "Rohan Student" not in r_ver.text, "Unverified student leaked in ?verified=1"

    api_all = anon_c.get("/api/leaderboard")
    assert_eq(api_all.status_code, 200)
    data_all = api_all.json()
    assert "summary" in data_all and "students" in data_all and "businesses" in data_all
    assert data_all["verified_only"] is False
    assert data_all["summary"]["total_finalized"] >= 2
    raw_json = json.dumps(data_all)
    for secret in sensitive_strings:
        assert secret not in raw_json, f"PII leak ({secret}) in /api/leaderboard!"
    for s in data_all["students"]:
        for forbidden_key in ("email", "payment_handle", "phone", "address", "id_proof_url"):
            assert forbidden_key not in s, f"Forbidden key {forbidden_key} in leaderboard student"
    for b in data_all["businesses"]:
        for forbidden_key in ("email", "contact_phone", "address_line", "gst_or_reg_number"):
            assert forbidden_key not in b, f"Forbidden key {forbidden_key} in leaderboard business"

    api_ver = anon_c.get("/api/leaderboard?verified=1")
    assert_eq(api_ver.status_code, 200)
    data_ver = api_ver.json()
    assert data_ver["verified_only"] is True
    assert all(s["verified"] is True for s in data_ver["students"])
    assert all(b["verified"] is True for b in data_ver["businesses"])


def test_group_10_password_strength():
    print("[10/15] Testing password strength enforcement & legacy demo1234 login compatibility...")
    ratelimit.limiter.clear()
    weak_passwords = ("12345678", "abcdefgh", "ABCDEFGH", "Short1", "alllower1")
    c = TestClient(app_main.app)
    csrf = get_csrf(c, "/signup")

    for idx, pw in enumerate(weak_passwords):
        ratelimit.limiter.clear()
        r = c.post(
            "/signup",
            data={
                "role": "student",
                "name": f"Weak Tester {idx}",
                "email": f"weak{idx}@test.local",
                "password": pw,
                "confirm_password": pw,
                "accept_terms": "1",
                "csrf_token": csrf,
            },
            follow_redirects=False,
        )
        assert_eq(r.status_code, 400, f"/signup must reject weak password {pw!r}")

    ratelimit.limiter.clear()
    strong_csrf = signup(c, "student", "Strong Tester", "strong_pw@test.local", password="StrongPass1")

    for pw in weak_passwords:
        ratelimit.limiter.clear()
        r = c.post(
            "/account/password",
            data={
                "current": "StrongPass1",
                "new": pw,
                "confirm": pw,
                "csrf_token": strong_csrf,
            },
            follow_redirects=False,
        )
        assert_eq(r.status_code, 400, f"/account/password must reject weak password {pw!r}")

    ratelimit.limiter.clear()
    r = c.post(
        "/account/password",
        data={
            "current": "StrongPass1",
            "new": "StrongPass2",
            "confirm": "StrongPass2",
            "csrf_token": strong_csrf,
        },
        follow_redirects=False,
    )
    assert_eq(r.status_code, 303, "Valid password change failed")
    c2 = TestClient(app_main.app)
    login(c2, "strong_pw@test.local", "StrongPass2")

    google_email = "google_password@test.local"
    google_csrf = signup(c, "student", "Google Password Tester", google_email)
    with database.SessionLocal() as db:
        google_user = db.scalar(select(models.User).where(models.User.email == google_email))
        db.add(models.GoogleIdentity(google_sub="google-password-test-sub", user_id=google_user.id))
        db.commit()
    google_account = c.get("/account")
    assert_eq(google_account.status_code, 200, "Google-linked account settings")
    assert 'name="current"' not in google_account.text, "Google-linked account must not ask for a current password"
    google_name = c.post(
        "/account/name",
        data={"name": "Updated Google Profile", "csrf_token": google_csrf},
        follow_redirects=False,
    )
    assert_eq(google_name.status_code, 303, "Google-linked account must be able to update profile details independently")
    ratelimit.limiter.clear()
    google_pw = c.post(
        "/account/password",
        data={
            "new": "GoogleSetPass1",
            "confirm": "GoogleSetPass1",
            "csrf_token": google_csrf,
        },
        follow_redirects=False,
    )
    assert_eq(google_pw.status_code, 303, "Google-linked account must be able to set a password without an old one")
    google_login = TestClient(app_main.app)
    login(google_login, google_email, "GoogleSetPass1")

    # POST /users is ADMIN-gated — authenticate as admin
    api_c = TestClient(app_main.app)
    login(api_c, "admin@test.local", "adminpass99")
    for idx, pw in enumerate(weak_passwords):
        r = api_c.post(
            "/users",
            json={
                "role": "student",
                "name": f"API Weak {idx}",
                "email": f"apiweak{idx}@test.local",
                "password": pw,
            },
        )
        assert_eq(r.status_code, 422, f"/users must reject weak password {pw!r}")

    r = api_c.post(
        "/users",
        json={
            "role": "student",
            "name": "API Strong",
            "email": "apistrong@test.local",
            "password": "StrongPass1",
        },
    )
    assert_eq(r.status_code, 201, f"/users must accept StrongPass1: {r.text}")

    with database.SessionLocal() as db:
        db.add(
            models.User(
                role="student",
                name="Legacy Demo User",
                email="legacy_demo@test.local",
                password_hash=security.hash_password("demo1234"),
            )
        )
        db.commit()
    legacy_c = TestClient(app_main.app)
    login(legacy_c, "legacy_demo@test.local", "demo1234")


def test_group_11_motion_and_party_isolation():
    print("[11/13] Testing Motion & Party Mode strict isolation to logged-in students...")
    anon_c = TestClient(app_main.app)
    stu_c = TestClient(app_main.app)
    biz_c = TestClient(app_main.app)
    admin_c = TestClient(app_main.app)

    login(stu_c, "priya@test.local", "StrongPass1")
    login(biz_c, "biz@test.local", "StrongPass1")
    login(admin_c, "admin@test.local", "adminpass99")

    with database.SessionLocal() as db:
        open_task_id = db.scalar(select(models.Task.id).where(models.Task.status == "open").limit(1))
    assert open_task_id is not None

    paths = [
        "/",
        "/explore",
        "/dashboard",
        "/post-task",
        f"/tasks/{open_task_id}/view",
        "/leaderboard",
        "/login",
        "/signup",
    ]
    forbidden_markers = ('id="motion"', 'id="party"', 'id="playground"', "Party mode", "data-party")

    for role_name, client in (("anonymous", anon_c), ("business", biz_c), ("admin", admin_c)):
        for path in paths:
            r = client.get(path, follow_redirects=True)
            body = r.text
            for marker in forbidden_markers:
                assert marker not in body, (
                    f"Motion/Party leak: {marker!r} found on {path} (final {r.url}) for {role_name}!"
                )

    for path in ("/", "/explore", "/dashboard", f"/tasks/{open_task_id}/view", "/leaderboard"):
        r = stu_c.get(path)
        assert_eq(r.status_code, 200, f"Student GET {path}")
        for marker in ('id="motion"', 'id="party"', "Party mode"):
            assert marker in r.text, f"Student missing expected marker {marker!r} on {path}"

    assert 'id="playground"' in stu_c.get("/").text, "Student missing id='playground' on /"
    assert "data-party" in stu_c.get(f"/tasks/{open_task_id}/view").text, "Student missing data-party on open task"


def test_group_12_direct_student_upi_qr_and_cash_fallback():
    print("[12/13] Testing direct student UPI QR & Cash fallback + pre-unlock UPI privacy...")
    biz_c = TestClient(app_main.app)
    stu_upi_c = TestClient(app_main.app)
    stu_cash_c = TestClient(app_main.app)

    biz_csrf = signup(biz_c, "business", "DirectPay Biz", "dp_biz@test.local")
    stu_upi_csrf = signup(stu_upi_c, "student", "UPI Student", "dp_upi@test.local")
    stu_cash_csrf = signup(stu_cash_c, "student", "Cash Student", "dp_cash@test.local")

    # Complete business legal profile (required safeguard before posting tasks)
    assert_eq(
        biz_c.post(
            "/dashboard/business-profile",
            data={
                "legal_name": "DirectPay Biz Pvt Ltd",
                "display_name": "DirectPay Biz",
                "address_line": "15 Ridge Road, Shimla",
                "city": "Shimla",
                "state": "Himachal Pradesh",
                "pincode": "171001",
                "contact_phone": "+91-9812345678",
                "csrf_token": biz_csrf,
            },
            follow_redirects=False,
        ).status_code,
        303,
    )

    assert_eq(
        stu_upi_c.post(
            "/dashboard/student-profile",
            data={
                "college_name": "IIT Mandi",
                "degree_or_stream": "B.Tech",
                "graduation_year": "2027",
                "skills_text": "Canva",
                "city": "Mandi",
                "preferred_payment_method": "upi",
                "payment_handle": "aryan.vishrut@okhdfcbank",
                "csrf_token": stu_upi_csrf,
            },
            follow_redirects=False,
        ).status_code,
        303,
    )
    assert_eq(
        stu_cash_c.post(
            "/dashboard/student-profile",
            data={
                "college_name": "HPU Shimla",
                "degree_or_stream": "B.Com",
                "graduation_year": "2027",
                "skills_text": "Excel",
                "city": "Shimla",
                "preferred_payment_method": "",
                "payment_handle": "",
                "csrf_token": stu_cash_csrf,
            },
            follow_redirects=False,
        ).status_code,
        303,
    )

    def create_and_accept(title, student_client, student_csrf):
        r = biz_c.post(
            "/tasks/new",
            data={
                "title": title,
                "description": f"Direct pay test for {title}",
                "budget_rupees": "700",
                "max_assignees": "1",
                "csrf_token": biz_csrf,
            },
            follow_redirects=False,
        )
        assert_eq(r.status_code, 303)
        tid = int(r.headers["location"].split("/tasks/")[1].split("/")[0])
        assert_eq(
            student_client.post(
                f"/tasks/{tid}/apply-form",
                data={"pitch": "Ready to help!", "csrf_token": student_csrf},
                follow_redirects=False,
            ).status_code,
            303,
        )
        with database.SessionLocal() as db:
            aid = db.scalar(select(models.Application.id).where(models.Application.task_id == tid))
        assert_eq(
            biz_c.post(
                f"/tasks/{tid}/applications/{aid}/accept",
                data={"csrf_token": biz_csrf},
                follow_redirects=False,
            ).status_code,
            303,
        )
        return tid

    t_upi_id = create_and_accept("Direct UPI QR Task", stu_upi_c, stu_upi_csrf)
    t_cash_id = create_and_accept("Direct Cash Fallback Task", stu_cash_c, stu_cash_csrf)

    pay_locked = biz_c.get(f"/tasks/{t_upi_id}/pay").text
    view_locked = biz_c.get(f"/tasks/{t_upi_id}/view").text
    assert "aryan.vishrut@okhdfcbank" not in pay_locked, "Student UPI leaked on locked /pay!"
    assert "aryan.vishrut@okhdfcbank" not in view_locked, "Student UPI leaked on locked /view!"
    # Locked /pay shows centered .upi-panel with uncropped viewBox SVG for 100% upfront UPI Escrow (Rs 700.00)
    import re
    assert 'class="upi-panel"' in pay_locked, ".upi-panel missing on locked /pay UPI Escrow fallback"
    assert "am=700.00" in pay_locked, "UPI Escrow QR on locked /pay should carry 100% budget (700.00)"
    locked_svgs = re.findall(r"<svg\b[^>]*>", pay_locked)
    assert locked_svgs and any('viewBox="' in tag and "width=" not in tag and "height=" not in tag for tag in locked_svgs), (
        f"Uncropped viewBox QR SVG missing on locked /pay: {locked_svgs}"
    )

    for idx, tid in enumerate((t_upi_id, t_cash_id), start=1):
        oid = f"order_dp_{idx}"
        pid = f"pay_dp_{idx}"
        mc = MagicMock()
        mc.order.create.return_value = {"id": oid, "amount": 70000, "currency": "INR"}
        with patch("app.routers.payments.razorpay.Client", return_value=mc):
            assert_eq(
                biz_c.post(f"/tasks/{tid}/create-payment-order", headers={"X-CSRF-Token": biz_csrf}).status_code,
                200,
            )
        sig = sign_rzp("mock_razorpay_secret_456", oid, pid)
        assert_eq(
            biz_c.post(
                "/payments/verify",
                data={"razorpay_order_id": oid, "razorpay_payment_id": pid, "razorpay_signature": sig},
                headers={"X-CSRF-Token": biz_csrf},
            ).status_code,
            200,
        )

    # Verify both upi_details() and backwards-compat student_upi_details() emit uncropped viewBox SVGs
    with database.SessionLocal() as db:
        t_upi_obj = db.get(models.Task, t_upi_id)
        plat_qr = payments.upi_details(t_upi_obj)["qr"]
        stu_qr = payments.student_upi_details(t_upi_obj, "UPI Student", "aryan.vishrut@okhdfcbank")["qr"]
    for qr_name, qr_svg in (("upi_details", plat_qr), ("student_upi_details", stu_qr)):
        m_svg = re.search(r"<svg\b[^>]*>", qr_svg)
        assert m_svg is not None, f"{qr_name} missing <svg> tag"
        svg_open = m_svg.group(0)
        assert 'viewBox="' in svg_open, f"{qr_name} SVG missing viewBox: {svg_open}"
        assert "width=" not in svg_open and "height=" not in svg_open, f"{qr_name} SVG must not have fixed width/height: {svg_open}"

    # AFTER unlock under 100% upfront escrow: both /pay and /view show held escrow status (NO off-platform direct UPI/cash pay prompts!)
    for tid in (t_upi_id, t_cash_id):
        pay_u = biz_c.get(f"/tasks/{tid}/pay").text
        view_u = biz_c.get(f"/tasks/{tid}/view").text
        assert "escrow" in pay_u.lower() and "83.3%" in pay_u, "Unlocked /pay missing escrow split copy"
        assert "Funds Locked in Escrow" in view_u, "Unlocked /view missing Funds Locked in Escrow banner"
        assert "Pay student directly" not in pay_u and "direct off-platform" not in view_u.lower(), "Stale off-platform pay copy found!"


def test_group_13_seed_and_demo_data():
    print("[13/16] Testing expanded geo-clustered seed.py (fresh + upgrade idempotency + Near me) & demo_data.py...")
    import re
    import subprocess

    # 13a. seed.py twice on a fresh temp DB
    seed_db = TMP_DIR / "test_seed.db"
    env_seed = os.environ.copy()
    env_seed["DATABASE_URL"] = f"sqlite:///{seed_db.as_posix()}"

    r1 = subprocess.run([sys.executable, "seed.py"], cwd=str(YUVORA_DIR), env=env_seed, capture_output=True, text=True)
    assert_eq(r1.returncode, 0, f"seed.py first run failed: {r1.stderr}")
    conn = sqlite3.connect(str(seed_db))
    counts_r1 = {
        tbl: conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
        for tbl in ("users", "student_profiles", "business_profiles", "tasks", "applications", "submissions", "payments", "task_otps", "admin_audit_logs", "notifications")
    }
    conn.close()

    r2 = subprocess.run([sys.executable, "seed.py"], cwd=str(YUVORA_DIR), env=env_seed, capture_output=True, text=True)
    assert_eq(r2.returncode, 0, f"seed.py second run failed: {r2.stderr}")

    conn = sqlite3.connect(str(seed_db))
    counts_r2 = {
        tbl: conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
        for tbl in ("users", "student_profiles", "business_profiles", "tasks", "applications", "submissions", "payments", "task_otps", "admin_audit_logs", "notifications")
    }
    assert_eq(counts_r2, counts_r1, f"seed.py must be 100% idempotent across all tables: r1={counts_r1}, r2={counts_r2}")
    assert counts_r1["student_profiles"] >= 20, f"Expected >=20 students, got {counts_r1['student_profiles']}"
    assert counts_r1["business_profiles"] >= 10, f"Expected >=10 businesses, got {counts_r1['business_profiles']}"
    assert counts_r1["tasks"] >= 24, f"Expected >=24 tasks, got {counts_r1['tasks']}"
    assert counts_r1["task_otps"] >= 1, "Expected at least 1 active TaskOTP"
    assert conn.execute("SELECT COUNT(*) FROM tasks WHERE match_unlocked = 1").fetchone()[0] >= 2, "Expected unlocked tasks"
    statuses = {r[0] for r in conn.execute("SELECT DISTINCT status FROM tasks")}
    for req_status in ("open", "assigned", "submitted", "completed", "finalized"):
        assert req_status in statuses, f"Missing lifecycle stage {req_status!r} in seeded tasks: {statuses}"

    null_terms = conn.execute("SELECT COUNT(*) FROM users WHERE terms_accepted_at IS NULL").fetchone()[0]
    assert_eq(null_terms, 0, "seed.py must populate terms_accepted_at for all seeded users")

    # Verify zero example.com or Taskora in seeded DB text
    for sql in (
        "SELECT email FROM users",
        "SELECT COALESCE(portfolio_url,'') FROM student_profiles",
        "SELECT COALESCE(website_url,'') FROM business_profiles",
        "SELECT COALESCE(submission_url,'') FROM submissions",
        "SELECT title || ' ' || description FROM tasks",
    ):
        for (val,) in conn.execute(sql).fetchall():
            low = (val or "").lower()
            assert "example.com" not in low, f"example.com found in seeded DB: {val}"
            assert "taskora" not in low, f"taskora found in seeded DB: {val}"

    # Verify 2dp rounded student coords & valid business pincodes/phones/addresses
    for lat, lng in conn.execute("SELECT lat, lng FROM student_profiles WHERE lat IS NOT NULL AND lng IS NOT NULL"):
        assert round(lat, 2) == lat and round(lng, 2) == lng, f"Student coords not 2dp rounded: ({lat}, {lng})"
    for addr, pin, phone in conn.execute("SELECT address_line, pincode, contact_phone FROM business_profiles"):
        assert addr and len(addr.strip()) >= 5, f"Invalid business address: {addr!r}"
        assert pin and re.fullmatch(r"[1-9][0-9]{5}", pin), f"Invalid business pincode: {pin!r}"
        digits = re.sub(r"\D", "", phone or "")
        assert 10 <= len(digits) <= 15 and digits != "0" * len(digits), f"Invalid business phone: {phone!r}"

    upi_rows = dict(
        conn.execute(
            "SELECT u.email, sp.payment_handle FROM users u JOIN student_profiles sp ON sp.user_id = u.id"
        ).fetchall()
    )
    assert_eq(upi_rows.get("aarav@yuvora.local"), "aryan.vishrut@okhdfcbank")
    assert_eq(upi_rows.get("meera@yuvora.local"), "aryan.vishrut@okhdfcbank")
    assert upi_rows.get("rohan@yuvora.local") is None, "Rohan should remain unset for Cash fallback"
    conn.close()

    # 13a-ii. Upgrade test: pre-existing custom real admin (ADM-001) + old partial seed -> new seed -> run twice
    custom_admin_db = TMP_DIR / "test_seed_custom_admin.db"
    env_ca = os.environ.copy()
    env_ca["DATABASE_URL"] = f"sqlite:///{custom_admin_db.as_posix()}"
    prep_script = """
from datetime import UTC, datetime
import app.core.database as database, app.core.models as models, app.core.security as security
database.ensure_schema()
now = datetime.now(UTC).replace(tzinfo=None)
with database.SessionLocal() as db:
    adm = models.User(
        role="admin",
        name="Real Admin",
        email="aryan.vishrut+admin@gmail.com",
        password_hash=security.hash_password("CustomStrongAdmin9"),
    )
    db.add(adm)
    db.flush()
    db.add(models.AdminProfile(user_id=adm.id, admin_code="ADM-001", permission_level="super_admin"))
    # Simulate old partial seed (business + 1 Shimla task)
    biz = models.User(role="business", name="Chai & Code Cafe", email="chai@yuvora.local", password_hash=security.hash_password("demo1234"), terms_accepted_at=now)
    db.add(biz)
    db.flush()
    db.add(models.BusinessProfile(
        user_id=biz.id, legal_name="Chai and Code Hospitality LLP", display_name="Chai & Code Cafe",
        address_line="14 Mall Road", city="Shimla", state="Himachal Pradesh", pincode="171001",
        lat=31.1048, lng=77.1734, location_source="manual", location_updated_at=now,
        contact_phone="+91-9876543210", verification_status="verified",
    ))
    db.add(models.Task(
        business_id=biz.id, title="Design a 1-page weekend menu poster",
        description="Old partial seed task.", budget_paise=75000, status="open",
        lat=31.1048, lng=77.1734, location_label="Mall Road, Shimla",
    ))
    db.commit()
"""
    p_res = subprocess.run([sys.executable, "-c", prep_script], cwd=str(YUVORA_DIR), env=env_ca, capture_output=True, text=True)
    assert_eq(p_res.returncode, 0, f"Custom admin prep failed: {p_res.stderr}")
    ca_r1 = subprocess.run([sys.executable, "seed.py"], cwd=str(YUVORA_DIR), env=env_ca, capture_output=True, text=True)
    assert_eq(ca_r1.returncode, 0, f"seed.py upgrade (1st run) failed: {ca_r1.stderr}")
    conn = sqlite3.connect(str(custom_admin_db))
    ca_counts_1 = {tbl: conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0] for tbl in ("users", "tasks", "applications", "payments")}
    conn.close()

    ca_r2 = subprocess.run([sys.executable, "seed.py"], cwd=str(YUVORA_DIR), env=env_ca, capture_output=True, text=True)
    assert_eq(ca_r2.returncode, 0, f"seed.py upgrade (2nd run) failed: {ca_r2.stderr}")

    conn = sqlite3.connect(str(custom_admin_db))
    ca_counts_2 = {tbl: conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0] for tbl in ("users", "tasks", "applications", "payments")}
    assert_eq(ca_counts_2, ca_counts_1, f"Upgrade seed must be idempotent: {ca_counts_1} vs {ca_counts_2}")
    admins = conn.execute("SELECT id, email, password_hash FROM users WHERE role='admin'").fetchall()
    assert_eq(len(admins), 1, f"Expected exactly 1 admin, got {admins}")
    assert_eq(admins[0][1], "aryan.vishrut+admin@gmail.com", "Must reuse custom admin and skip admin@yuvora.local")
    assert security.verify_password("CustomStrongAdmin9", admins[0][2]), "Custom admin password must remain untouched"
    assert_eq(conn.execute("SELECT COUNT(*) FROM admin_profiles").fetchone()[0], 1, "Single ADM-001 profile preserved")
    assert_eq(conn.execute("SELECT COUNT(*) FROM tasks WHERE title = 'Design a 1-page weekend menu poster'").fetchone()[0], 1, "Existing Shimla task must not be duplicated")
    assert conn.execute("SELECT COUNT(*) FROM student_profiles").fetchone()[0] >= 20
    assert conn.execute("SELECT COUNT(*) FROM business_profiles").fetchone()[0] >= 10
    assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] >= 24
    ver_ids = [r[0] for r in conn.execute("SELECT verified_by_admin_id FROM student_profiles WHERE verified_by_admin_id IS NOT NULL")]
    assert ver_ids and all(vid == admins[0][0] for vid in ver_ids), f"verified_by_admin_id must reference custom admin: {ver_ids}"
    audit_ids = [r[0] for r in conn.execute("SELECT admin_id FROM admin_audit_logs")]
    assert audit_ids and all(aid == admins[0][0] for aid in audit_ids), f"AdminAuditLog must reference custom admin: {audit_ids}"
    seeded_null_terms = conn.execute("SELECT COUNT(*) FROM users WHERE email != 'aryan.vishrut+admin@gmail.com' AND terms_accepted_at IS NULL").fetchone()[0]
    assert_eq(seeded_null_terms, 0, "All newly seeded users must have terms_accepted_at set")
    conn.close()

    # 13a-iii. "Near me" sorting on /explore visibly ranks local Pune cluster tasks ahead of Shimla/Coimbatore
    near_env = env_seed.copy()
    near_env["ENV"] = "development"
    near_env["COOKIE_SECURE"] = "0"
    near_env["YUVORA_SECRET_KEY"] = "test-secret-key-for-verification-only-123456"
    near_script = """
import app.core.database as database, app.core.models as models, app.core.security as security, main
from fastapi.testclient import TestClient
from sqlalchemy import select

with database.SessionLocal() as db:
    pune_stu = db.scalar(
        select(models.User)
        .join(models.StudentProfile, models.StudentProfile.user_id == models.User.id)
        .where(models.StudentProfile.city == "Pune")
        .limit(1)
    )
    assert pune_stu is not None, "Expected a seeded Pune student"
    pune_open = db.scalar(
        select(models.Task)
        .where(models.Task.status == "open", models.Task.location_label.ilike("%Pune%"))
        .limit(1)
    )
    far_open = db.scalar(
        select(models.Task)
        .where(models.Task.status == "open", (models.Task.location_label.ilike("%Shimla%") | models.Task.location_label.ilike("%Coimbatore%")))
        .limit(1)
    )
    assert pune_open is not None and far_open is not None, "Expected open Pune and Shimla/Coimbatore tasks"
    pune_email, pune_title, far_title = pune_stu.email, pune_open.title, far_open.title

c = TestClient(main.app)
c.get("/login")
csrf = c.cookies.get(security.CSRF_COOKIE)
r = c.post("/login", data={"email": pune_email, "password": "demo1234", "csrf_token": csrf}, follow_redirects=False)
assert r.status_code == 303, f"Login failed for {pune_email}"
html = c.get("/explore?sort=near").text
assert pune_title in html and far_title in html, "Both Pune and far tasks should appear on /explore?sort=near"
assert html.index(pune_title) < html.index(far_title), f"Pune task ({pune_title!r}) must rank ahead of far task ({far_title!r})"
print("NEAR_ME_CLUSTER_OK")
"""
    near_res = subprocess.run([sys.executable, "-c", near_script], cwd=str(YUVORA_DIR), env=near_env, capture_output=True, text=True)
    assert near_res.returncode == 0 and "NEAR_ME_CLUSTER_OK" in near_res.stdout, (
        f"Near-me cluster ranking check failed:\nSTDOUT:\n{near_res.stdout}\nSTDERR:\n{near_res.stderr}"
    )

    demo_db = TMP_DIR / "test_demo.db"
    env_demo = os.environ.copy()
    env_demo["DATABASE_URL"] = f"sqlite:///{demo_db.as_posix()}"

    d1 = subprocess.run([sys.executable, "scripts/demo_data.py"], cwd=str(YUVORA_DIR), env=env_demo, capture_output=True, text=True)
    assert_eq(d1.returncode, 0, f"demo_data.py add failed: {d1.stderr}")
    d2 = subprocess.run([sys.executable, "scripts/demo_data.py"], cwd=str(YUVORA_DIR), env=env_demo, capture_output=True, text=True)
    assert_eq(d2.returncode, 0, f"demo_data.py repeat add failed: {d2.stderr}")
    assert "already there" in d2.stdout.lower(), f"Expected already there, got: {d2.stdout}"

    conn = sqlite3.connect(str(demo_db))
    assert_eq(conn.execute("SELECT COUNT(*) FROM users WHERE email LIKE '%@sample.yuvora.test'").fetchone()[0], 10)
    assert_eq(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 14)
    demo_upis = dict(
        conn.execute(
            "SELECT u.email, sp.payment_handle FROM users u JOIN student_profiles sp ON sp.user_id = u.id"
        ).fetchall()
    )
    for email in ("ananya@sample.yuvora.test", "kabir@sample.yuvora.test", "sara@sample.yuvora.test"):
        assert_eq(demo_upis.get(email), "aryan.vishrut@okhdfcbank", f"Missing UPI on {email}")
    assert demo_upis.get("dev@sample.yuvora.test") is None, "Dev should remain unset for Cash fallback"
    conn.close()

    d3 = subprocess.run([sys.executable, "scripts/demo_data.py", "--remove"], cwd=str(YUVORA_DIR), env=env_demo, capture_output=True, text=True)
    assert_eq(d3.returncode, 0, f"demo_data.py --remove failed: {d3.stderr}")
    conn = sqlite3.connect(str(demo_db))
    assert_eq(conn.execute("SELECT COUNT(*) FROM users WHERE email LIKE '%@sample.yuvora.test'").fetchone()[0], 0)
    assert_eq(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 0)
    conn.close()


def test_group_14_qa_polish():
    print("[14/14] Testing all 13 QA Polish Pass items (layout, calm default, nav badge, pay hygiene, SSO, GPS/city split, safeguards, Other cat, moderation, branding)...")
    import subprocess

    anon_c = TestClient(app_main.app)
    stu_c = TestClient(app_main.app)
    biz_c = TestClient(app_main.app)
    admin_c = TestClient(app_main.app)
    inc_biz_c = TestClient(app_main.app)

    stu_csrf = login(stu_c, "priya@test.local", "StrongPass1")
    biz_csrf = login(biz_c, "biz@test.local", "StrongPass1")
    admin_csrf = login(admin_c, "admin@test.local", "adminpass99")
    inc_biz_csrf = signup(inc_biz_c, "business", "Incomplete Biz", "inc_biz@test.local")

    # 14a. Full-height flex layout & .authpage on /login, /signup + aligned .nav a.link & .count in externalized CSS
    css_resp = anon_c.get("/static/css/yuvora.css")
    assert_eq(css_resp.status_code, 200, "GET /static/css/yuvora.css")
    css_text = css_resp.text
    assert "min-height: 100dvh" in css_text and "display: flex; flex-direction: column" in css_text, "Full-height layout missing in yuvora.css"
    assert "flex: 1 0 auto" in css_text, "main.wrap flex missing in yuvora.css"
    assert ".nav a.link { display: inline-flex; align-items: center" in css_text, "Nav link flex alignment missing in yuvora.css"
    assert ".count { display: inline-flex; align-items: center; justify-content: center" in css_text, "Count badge alignment missing in yuvora.css"
    for auth_path in ("/login", "/signup"):
        html = anon_c.get(auth_path).text
        assert "/static/css/yuvora.css?v=" in html, f"Cache-busted yuvora.css link missing on {auth_path}"
        assert "authpage" in html, f".authpage missing on {auth_path}"

    # 14b. Logged-in student defaults to Calm motion (motion || "off")
    stu_home = stu_c.get("/").text
    assert 'document.documentElement.dataset.motion = motion || "off"' in stu_home, "Student must default to Calm motion"

    # 14c. Zero .env / dev placeholder text on /tasks/{id}/pay (even when Razorpay/UPI unconfigured)
    r_t = biz_c.post(
        "/tasks/new",
        data={
            "title": "Pay hygiene check task",
            "description": "Verify no dev placeholders appear on checkout.",
            "budget_rupees": "600",
            "max_assignees": "1",
            "csrf_token": biz_csrf,
        },
        follow_redirects=False,
    )
    assert_eq(r_t.status_code, 303)
    pay_tid = int(r_t.headers["location"].split("/tasks/")[1].split("/")[0])
    stu_c.post(f"/tasks/{pay_tid}/apply-form", data={"pitch": "Ready!", "csrf_token": stu_csrf}, follow_redirects=False)
    with database.SessionLocal() as db:
        pay_aid = db.scalar(select(models.Application.id).where(models.Application.task_id == pay_tid))
    biz_c.post(f"/tasks/{pay_tid}/applications/{pay_aid}/accept", data={"csrf_token": biz_csrf}, follow_redirects=False)

    with patch("app.routers.payments.get_razorpay_keys", return_value=("", "")), patch("app.routers.payments.get_upi_config", return_value=("", "Yuvora")):
        pay_unconf = biz_c.get(f"/tasks/{pay_tid}/pay").text
        assert "temporarily unavailable" in pay_unconf.lower(), "Expected clean unavailable message"
        for bad_txt in (".env", "Not set up yet", "restart the server"):
            assert bad_txt not in pay_unconf, f"Dev placeholder {bad_txt!r} leaked on /pay!"

    with patch("app.routers.payments.get_upi_config", return_value=("", "Yuvora")):
        pay_rzp_only = biz_c.get(f"/tasks/{pay_tid}/pay").text
        assert "upi-payment" not in pay_rzp_only, "Unconfigured UPI escrow panel should be omitted"
        assert "panel w4" in pay_rzp_only, "Razorpay panel should expand to w4 when UPI unconfigured"

    # 14d. Google SSO routes & status check
    openapi_paths = app_main.app.openapi()["paths"]
    assert "/auth/google/login" in openapi_paths and "/auth/google/callback" in openapi_paths and "/auth/google/finish" in openapi_paths
    if not app_auth.GOOGLE_ENABLED:
        assert_eq(anon_c.get("/auth/google/login").status_code, 503, "Google login returns 503 when unconfigured")

    # 14e. GPS POST /location/update JSON response + readable label + allow_campuses=False for businesses
    r_gps = stu_c.post(
        "/location/update",
        json={"lat": 31.1048, "lng": 77.1734, "source": "gps"},
        headers={"Accept": "application/json", "X-CSRF-Token": stu_csrf},
    )
    assert_eq(r_gps.status_code, 200)
    gps_data = r_gps.json()
    assert gps_data["ok"] is True and "Shimla" in gps_data["label"], f"Expected readable Shimla label, got {gps_data}"

    # Business MUST be rejected when trying to pick a campus preset (allow_campuses=False)
    r_biz_campus = biz_c.post(
        "/location/update",
        json={"place": "iit_mandi"},
        headers={"Accept": "application/json", "X-CSRF-Token": biz_csrf},
    )
    assert_eq(r_biz_campus.status_code, 400, "Business must not be allowed campus preset")
    r_biz_city = biz_c.post(
        "/location/update",
        json={"place": "Shimla"},
        headers={"Accept": "application/json", "X-CSRF-Token": biz_csrf},
    )
    assert_eq(r_biz_city.status_code, 200, "Business city preset must succeed")

    # 14f. Business /talent & /dashboard dropdowns contain ZERO campuses (CITY_PRESETS only)
    import re
    assert len(geo.CITY_PRESETS) > 0 and all(p["source"] == "manual" for p in geo.CITY_PRESETS.values())
    campus_labels = ("IIT Mandi (Kamand)", "NIT Hamirpur", "COEP Pune", "HPU Shimla", "MNIT Jaipur")
    for biz_page in ("/talent", "/dashboard"):
        b_html = biz_c.get(biz_page).text
        opt_texts = re.findall(r"<option[^>]*>([^<]+)</option>", b_html)
        joined_opts = " | ".join(opt_texts)
        assert "Shimla" in joined_opts and "Pune" in joined_opts, f"Cities missing on business {biz_page} dropdown"
        for clabel in campus_labels:
            assert clabel not in joined_opts, f"Campus {clabel!r} leaked into business {biz_page} dropdown!"
    assert "IIT Mandi (Kamand)" in stu_c.get("/explore").text, "Student /explore should still have campus presets"

    # 14g. Required Student skills_text & city validation
    r_no_skills = stu_c.post(
        "/dashboard/student-profile",
        data={"college_name": "IIT Mandi", "degree_or_stream": "B.Tech", "graduation_year": "2027", "skills_text": " ", "city": "Mandi", "csrf_token": stu_csrf},
        follow_redirects=False,
    )
    assert_eq(r_no_skills.status_code, 400, "Empty student skills_text must fail 400")
    r_no_city = stu_c.post(
        "/dashboard/student-profile",
        data={"college_name": "IIT Mandi", "degree_or_stream": "B.Tech", "graduation_year": "2027", "skills_text": "Python", "city": " ", "csrf_token": stu_csrf},
        follow_redirects=False,
    )
    assert_eq(r_no_city.status_code, 400, "Empty student city must fail 400")

    # 14h. Required Business legal safeguards + POST /tasks/new blocked without complete profile
    post_task_inc = inc_biz_c.get("/post-task").text
    assert "/dashboard#profile" in post_task_inc, "Incomplete business must see warning banner on /post-task"
    r_blocked_task = inc_biz_c.post(
        "/tasks/new",
        data={"title": "Blocked task", "description": "Should fail before profile complete.", "budget_rupees": "500", "csrf_token": inc_biz_csrf},
        follow_redirects=False,
    )
    assert_eq(r_blocked_task.status_code, 400, "Incomplete business must be blocked from posting tasks")

    # Invalid business legal fields rejected
    for bad_field, bad_val in (("pincode", "000000"), ("pincode", "12345"), ("contact_phone", "000000"), ("address_line", "123")):
        form_data = {
            "legal_name": "Valid Legal LLP",
            "display_name": "Valid Biz",
            "address_line": "10 Main Street, Shimla",
            "city": "Shimla",
            "state": "Himachal Pradesh",
            "pincode": "171001",
            "contact_phone": "+91-9811223344",
            "csrf_token": inc_biz_csrf,
        }
        form_data[bad_field] = bad_val
        r_bad_bp = inc_biz_c.post("/dashboard/business-profile", data=form_data, follow_redirects=False)
        assert_eq(r_bad_bp.status_code, 400, f"Invalid business {bad_field}={bad_val!r} must be rejected")

    # Saving valid legal profile unblocks task creation
    assert_eq(
        inc_biz_c.post(
            "/dashboard/business-profile",
            data={
                "legal_name": "Valid Legal LLP",
                "display_name": "Valid Biz",
                "address_line": "10 Main Street, Shimla",
                "city": "Shimla",
                "state": "Himachal Pradesh",
                "pincode": "171001",
                "contact_phone": "+91-9811223344",
                "csrf_token": inc_biz_csrf,
            },
            follow_redirects=False,
        ).status_code,
        303,
    )
    assert_eq(
        inc_biz_c.post(
            "/tasks/new",
            data={"title": "Allowed after legal profile", "description": "Now allowed cleanly.", "budget_rupees": "500", "csrf_token": inc_biz_csrf},
            follow_redirects=False,
        ).status_code,
        303,
    )

    # 14i. Task "Other" category + 40-char cap + /api/moderate & server-side offensive-term blocking + zero false positives
    r_other = biz_c.post(
        "/tasks/new",
        data={
            "title": "Campus fest photography",
            "description": "Shoot candid photos during the weekend fest.",
            "budget_rupees": "900",
            "category": "Other",
            "custom_category": "Event Photography",
            "csrf_token": biz_csrf,
        },
        follow_redirects=False,
    )
    assert_eq(r_other.status_code, 303, "Other category task creation failed")
    other_tid = int(r_other.headers["location"].split("/tasks/")[1].split("/")[0])
    assert "Other — Event Photography" in stu_c.get(f"/tasks/{other_tid}/view").text, "Custom Other category not rendered"
    assert "Campus fest photography" in stu_c.get("/explore?cat=Other").text, "Other category filter missing task"

    # >40 chars custom category rejected
    r_other_long = biz_c.post(
        "/tasks/new",
        data={
            "title": "Too long custom category",
            "description": "Testing 40-char cap on custom category.",
            "budget_rupees": "500",
            "category": "Other",
            "custom_category": "X" * 41,
            "csrf_token": biz_csrf,
        },
        follow_redirects=False,
    )
    assert_eq(r_other_long.status_code, 400, "Custom category >40 chars must be rejected")

    # Moderation unit & API checks (zero false positives + English & Indian/Hinglish detection)
    for safe_word in ("Shimla", "Kochi", "assessment", "class", "analytics", "assistant", "Bookkeeping in Shimla class assessment"):
        assert moderation.check_content(safe_word) is None, f"False positive on {safe_word!r}!"
        rm = stu_c.post(
            "/api/moderate",
            json={"text": safe_word},
            headers={"X-CSRF-Token": stu_csrf},
        )
        assert_eq(rm.status_code, 200)
        assert_eq(rm.json()["ok"], True, f"/api/moderate false positive on {safe_word!r}")

    for bad_text in ("This task is fucking terrible", "bullsh1t offer", "tu chutiya hai", "bhenchod", "m@darchod", "please pay registration fee"):
        assert moderation.check_content(bad_text) is not None, f"Missed offensive text {bad_text!r}!"
        rm = stu_c.post(
            "/api/moderate",
            json={"text": bad_text},
            headers={"X-CSRF-Token": stu_csrf},
        )
        assert_eq(rm.status_code, 200)
        assert_eq(rm.json()["ok"], False, f"/api/moderate missed {bad_text!r}")

    # Server-side blocking on /tasks/new, /apply-form, /users
    assert_eq(
        biz_c.post(
            "/tasks/new",
            data={"title": "Clean title", "description": "This is bullshit task text", "budget_rupees": "500", "csrf_token": biz_csrf},
            follow_redirects=False,
        ).status_code,
        400,
        "Server-side moderation must block offensive /tasks/new",
    )
    assert_eq(
        stu_c.post(
            f"/tasks/{other_tid}/apply-form",
            data={"pitch": "chutiya pitch", "csrf_token": stu_csrf},
            follow_redirects=False,
        ).status_code,
        400,
        "Server-side moderation must block offensive /apply-form",
    )

    # 14j. yuvora_session / yuvora_csrf / yuvora_oauth cookies + YUVORA_SECRET_KEY & legacy TASKORA_SECRET_KEY fallback
    assert_eq(security.SESSION_COOKIE, "yuvora_session")
    assert_eq(security.CSRF_COOKIE, "yuvora_csrf")
    assert "yuvora_session" in stu_c.cookies and "yuvora_csrf" in stu_c.cookies
    assert "taskora_session" not in stu_c.cookies and "taskora_csrf" not in stu_c.cookies
    session_mw = [m for m in app_main.app.user_middleware if "SessionMiddleware" in str(m.cls)]
    assert session_mw and session_mw[0].kwargs.get("session_cookie") == "yuvora_oauth", f"Bad oauth cookie: {session_mw}"

    env_base = os.environ.copy()
    env_base["DATABASE_URL"] = "postgresql://u:p@localhost:5432/db"
    env_base.pop("YUVORA_SECRET_KEY", None)
    env_base.pop("TASKORA_SECRET_KEY", None)
    env_new = env_base.copy()
    env_new["YUVORA_SECRET_KEY"] = "a-very-strong-yuvora-production-secret-key-123456"
    ok_new = subprocess.run([sys.executable, "-c", "import app.core.security as security; print(security.SECRET_KEY)"], cwd=str(YUVORA_DIR), env=env_new, capture_output=True, text=True)
    assert_eq(ok_new.returncode, 0, f"YUVORA_SECRET_KEY failed: {ok_new.stderr}")
    env_legacy = env_base.copy()
    env_legacy["TASKORA_SECRET_KEY"] = "a-very-strong-legacy-production-secret-key-123456"
    ok_leg = subprocess.run([sys.executable, "-c", "import app.core.security as security; print(security.SECRET_KEY)"], cwd=str(YUVORA_DIR), env=env_legacy, capture_output=True, text=True)
    assert_eq(ok_leg.returncode, 0, f"Legacy TASKORA_SECRET_KEY fallback failed: {ok_leg.stderr}")


def test_group_15_pre_deploy_hardening():
    print("[15/15] Testing Pre-Deploy Hardening (headers, rate limits, prod lockdown, session revocation, DB indexes, payment idempotency)...")
    import subprocess

    ratelimit.limiter.clear()
    anon_c = TestClient(app_main.app)

    # 15a. Security headers on normal AND error responses + X-Request-ID + HSTS when SECURE_COOKIES=True
    def check_sec_headers(resp, expect_hsts=False):
        assert_eq(resp.headers.get("x-content-type-options"), "nosniff", "X-Content-Type-Options")
        assert_eq(resp.headers.get("x-frame-options"), "DENY", "X-Frame-Options")
        assert_eq(resp.headers.get("referrer-policy"), "strict-origin-when-cross-origin", "Referrer-Policy")
        assert "geolocation=(self)" in (resp.headers.get("permissions-policy") or ""), "Permissions-Policy"
        assert resp.headers.get("x-request-id"), "Missing X-Request-ID"
        if expect_hsts:
            assert "max-age=31536000" in (resp.headers.get("strict-transport-security") or ""), "Missing HSTS"

    r_ok = anon_c.get("/health", headers={"X-Request-ID": "req-safe_1.2"})
    assert_eq(r_ok.status_code, 200)
    assert_eq(r_ok.headers.get("x-request-id"), "req-safe_1.2")
    check_sec_headers(r_ok)

    r_bad_id = anon_c.get("/health", headers={"X-Request-ID": "bad id!!/..\\"})
    assert r_bad_id.headers.get("x-request-id") != "bad id!!/..\\" and len(r_bad_id.headers.get("x-request-id", "")) == 16

    r_404 = anon_c.get("/definitely-not-a-real-route", headers={"Accept": "text/html"})
    assert_eq(r_404.status_code, 404)
    check_sec_headers(r_404)

    with patch.object(app_main, "SECURE_COOKIES", True):
        r_hsts = anon_c.get("/health")
        check_sec_headers(r_hsts, expect_hsts=True)

    # 15b. Rate limiting on /login (JSON & HTML 429 + Retry-After) + limiter.clear() + OTP verify 429
    ratelimit.limiter.clear()
    csrf_rl = get_csrf(anon_c, "/login")
    hit_429 = None
    for _ in range(20):
        resp = anon_c.post(
            "/login",
            data={"email": "rl_target@test.local", "password": "WrongPassword1", "csrf_token": csrf_rl},
            follow_redirects=False,
        )
        if resp.status_code == 429:
            hit_429 = resp
            break
    assert hit_429 is not None, "Expected 429 rate limit on repeated /login"
    assert int(hit_429.headers.get("retry-after", "0")) >= 1, f"Missing Retry-After on JSON 429: {hit_429.headers}"
    check_sec_headers(hit_429)

    # HTML Accept path also preserves 429 + Retry-After + security headers
    hit_429_html = anon_c.post(
        "/login",
        data={"email": "rl_target@test.local", "password": "WrongPassword1", "csrf_token": csrf_rl},
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert_eq(hit_429_html.status_code, 429, "HTML /login 429")
    assert int(hit_429_html.headers.get("retry-after", "0")) >= 1, "Missing Retry-After on HTML 429"
    check_sec_headers(hit_429_html)

    # limiter.clear() resets cleanly
    ratelimit.limiter.clear()
    r_after_clear = anon_c.post(
        "/login",
        data={"email": "rl_target@test.local", "password": "WrongPassword1", "csrf_token": csrf_rl},
        follow_redirects=False,
    )
    assert_eq(r_after_clear.status_code, 401, "After limiter.clear(), /login should return 401 not 429")

    # OTP verify rate limit (10/60s per user:task)
    ratelimit.limiter.clear()
    biz_c = TestClient(app_main.app)
    stu_c = TestClient(app_main.app)
    biz_csrf = login(biz_c, "biz@test.local", "StrongPass1")
    stu_csrf = login(stu_c, "priya@test.local", "StrongPass1")

    r_nt = biz_c.post(
        "/tasks/new",
        data={"title": "Hardening Idempotency & OTP Task", "description": "Testing order idempotency and OTP rate limit.", "budget_rupees": "1000", "max_assignees": "1", "csrf_token": biz_csrf},
        follow_redirects=False,
    )
    assert_eq(r_nt.status_code, 303)
    h_tid = int(r_nt.headers["location"].split("/tasks/")[1].split("/")[0])
    assert_eq(stu_c.post(f"/tasks/{h_tid}/apply-form", data={"pitch": "Ready!", "csrf_token": stu_csrf}, follow_redirects=False).status_code, 303)
    with database.SessionLocal() as db:
        h_aid = db.scalar(select(models.Application.id).where(models.Application.task_id == h_tid))
    assert_eq(biz_c.post(f"/tasks/{h_tid}/applications/{h_aid}/accept", data={"csrf_token": biz_csrf}, follow_redirects=False).status_code, 303)

    # 15f. Payment order idempotency: two create-payment-order calls invoke Razorpay order.create ONCE & return same order_id
    mock_idem = MagicMock()
    mock_idem.order.create.return_value = {"id": "order_idem_unique_1", "amount": 100000, "currency": "INR"}
    with patch("app.routers.payments.razorpay.Client", return_value=mock_idem):
        r_ord1 = biz_c.post(f"/tasks/{h_tid}/create-payment-order", headers={"X-CSRF-Token": biz_csrf})
        r_ord2 = biz_c.post(f"/tasks/{h_tid}/create-payment-order", headers={"X-CSRF-Token": biz_csrf})
    assert_eq(r_ord1.status_code, 200, f"First create-payment-order failed: {r_ord1.text}")
    assert_eq(r_ord2.status_code, 200, f"Second idempotent create-payment-order failed: {r_ord2.text}")
    assert_eq(r_ord1.json()["order_id"], "order_idem_unique_1")
    assert_eq(r_ord2.json()["order_id"], "order_idem_unique_1")
    assert_eq(mock_idem.order.create.call_count, 1, "Razorpay order.create must only be called ONCE for idempotent requests")

    # Unlock task so we can hit OTP verify rate limit (10/60s -> 11th returns 429)
    sig_h = sign_rzp("mock_razorpay_secret_456", "order_idem_unique_1", "pay_idem_1")
    assert_eq(
        biz_c.post(
            "/payments/verify",
            data={"razorpay_order_id": "order_idem_unique_1", "razorpay_payment_id": "pay_idem_1", "razorpay_signature": sig_h},
            headers={"X-CSRF-Token": biz_csrf},
        ).status_code,
        200,
    )
    ratelimit.limiter.clear()
    otp_429 = None
    for _ in range(15):
        r_ov = stu_c.post(
            f"/tasks/{h_tid}/otp/verify",
            json={"otp": "123456"},
            headers={"Accept": "application/json", "X-CSRF-Token": stu_csrf},
        )
        if r_ov.status_code == 429:
            otp_429 = r_ov
            break
    assert otp_429 is not None, "Expected 429 rate limit on repeated OTP verify"
    assert int(otp_429.headers.get("retry-after", "0")) >= 1
    ratelimit.limiter.clear()

    # 15c. Production lockdown (subprocess with ENV=production, COOKIE_SECURE=1, 32-char YUVORA_SECRET_KEY)
    prod_db = TMP_DIR / "test_prod_lockdown.db"
    env_prod = os.environ.copy()
    env_prod["DATABASE_URL"] = f"sqlite:///{prod_db.as_posix()}"
    env_prod["ENV"] = "production"
    env_prod["COOKIE_SECURE"] = "1"
    env_prod["YUVORA_SECRET_KEY"] = "prod-lockdown-super-secret-key-verification-987654321"
    prod_script = """
import app.core.database as database, app.core.models as models, app.core.security as security, main
from fastapi.testclient import TestClient

database.ensure_schema()
with database.SessionLocal() as db:
    db.add(models.User(role="admin", name="Prod Admin", email="admin@yuvora.local", password_hash=security.hash_password("StrongAdmin1")))
    db.add(models.User(role="student", name="Prod Student", email="stu@yuvora.local", password_hash=security.hash_password("StrongStu1")))
    db.commit()

c = TestClient(main.app, base_url="https://testserver")
assert c.get("/docs").status_code == 404, "/docs must be 404 in production"
assert c.get("/redoc").status_code == 404, "/redoc must be 404 in production"
assert c.get("/openapi.json").status_code == 404, "/openapi.json must be 404 in production"

r_health = c.get("/health")
assert r_health.status_code == 200
assert "max-age=31536000" in (r_health.headers.get("strict-transport-security") or ""), "Missing HSTS in prod"

r_login_page = c.get("/login")
assert r_login_page.status_code == 200
assert "data-demo=" not in r_login_page.text and "Try a sample account" not in r_login_page.text and "admin@yuvora.local" not in r_login_page.text, "Demo accounts must be hidden in prod"

# POST /users auth matrix: anon -> 401, student -> 403, admin -> 201
payload = {"role": "student", "name": "Created User", "email": "created@yuvora.local", "password": "StrongPass1"}
assert c.post("/users", json=payload).status_code == 401, "Unauthenticated POST /users must return 401"

csrf_s = c.cookies.get(security.CSRF_COOKIE)
assert c.post("/login", data={"email": "stu@yuvora.local", "password": "StrongStu1", "csrf_token": csrf_s}, follow_redirects=False).status_code == 303
assert c.post("/users", json=payload).status_code == 403, "Student POST /users must return 403"

c_adm = TestClient(main.app, base_url="https://testserver")
c_adm.get("/login")
csrf_a = c_adm.cookies.get(security.CSRF_COOKIE)
assert c_adm.post("/login", data={"email": "admin@yuvora.local", "password": "StrongAdmin1", "csrf_token": csrf_a}, follow_redirects=False).status_code == 303
assert c_adm.post("/users", json=payload).status_code == 201, "Admin POST /users must return 201"
print("PROD_LOCKDOWN_OK")
"""
    prod_res = subprocess.run([sys.executable, "-c", prod_script], cwd=str(YUVORA_DIR), env=env_prod, capture_output=True, text=True)
    assert prod_res.returncode == 0 and "PROD_LOCKDOWN_OK" in prod_res.stdout, (
        f"Production lockdown subprocess failed:\nSTDOUT:\n{prod_res.stdout}\nSTDERR:\n{prod_res.stderr}"
    )

    # 15d. Session revocation (logout + password change) & role Max-Age (student=604800, admin=43200)
    ratelimit.limiter.clear()
    rev_c = TestClient(app_main.app)
    rev_csrf = signup(rev_c, "student", "Revoke Student", "rev_stu@test.local", password="StrongPass1")

    # Verify student login cookie has Max-Age=604800
    rev_login_c = TestClient(app_main.app)
    l_csrf = get_csrf(rev_login_c, "/login")
    r_stu_login = rev_login_c.post(
        "/login",
        data={"email": "rev_stu@test.local", "password": "StrongPass1", "csrf_token": l_csrf},
        follow_redirects=False,
    )
    assert_eq(r_stu_login.status_code, 303)
    stu_set_cookies = " | ".join(r_stu_login.headers.get_list("set-cookie"))
    assert "Max-Age=604800" in stu_set_cookies, f"Student cookie must have Max-Age=604800: {stu_set_cookies}"

    old_jwt = rev_login_c.cookies.get(security.SESSION_COOKIE)
    assert old_jwt, "Missing student session JWT"
    assert_eq(rev_login_c.get("/dashboard").status_code, 200)

    # Logout increments token_version -> captured old_jwt MUST be immediately rejected
    rev_csrf2 = rev_login_c.cookies.get(security.CSRF_COOKIE) or l_csrf
    assert_eq(rev_login_c.post("/logout", data={"csrf_token": rev_csrf2}, follow_redirects=False).status_code, 303)
    replay_c = TestClient(app_main.app)
    replay_c.cookies.set(security.SESSION_COOKIE, old_jwt)
    r_replay_dash = replay_c.get("/dashboard", follow_redirects=False)
    assert_eq(r_replay_dash.status_code, 303, "Replayed JWT after logout must redirect /dashboard")
    assert "/login" in r_replay_dash.headers.get("location", ""), r_replay_dash.headers
    assert_eq(replay_c.post("/api/moderate", json={"text": "hello"}).status_code, 401, "Replayed JWT after logout must return 401 on API")

    # Password change keeps active client logged in while revoking captured old JWT!
    ratelimit.limiter.clear()
    pw_c = TestClient(app_main.app)
    pw_csrf = login(pw_c, "rev_stu@test.local", "StrongPass1")
    jwt_before_pw = pw_c.cookies.get(security.SESSION_COOKIE)
    r_pw = pw_c.post(
        "/account/password",
        data={"current": "StrongPass1", "new": "StrongPass9", "confirm": "StrongPass9", "csrf_token": pw_csrf},
        follow_redirects=False,
    )
    assert_eq(r_pw.status_code, 303, "Password change redirect")
    assert pw_c.cookies.get(security.SESSION_COOKIE) != jwt_before_pw, "Active client must receive rotated JWT"
    assert_eq(pw_c.get("/dashboard").status_code, 200, "Active client must remain logged in after password change")

    stolen_c = TestClient(app_main.app)
    stolen_c.cookies.set(security.SESSION_COOKIE, jwt_before_pw)
    r_stolen = stolen_c.get("/dashboard", follow_redirects=False)
    assert_eq(r_stolen.status_code, 303, "Old JWT must be revoked after password change")
    assert "/login" in r_stolen.headers.get("location", "")

    # Admin cookie has Max-Age=43200 (12h)
    ratelimit.limiter.clear()
    adm_login_c = TestClient(app_main.app)
    a_csrf = get_csrf(adm_login_c, "/login")
    r_adm_login = adm_login_c.post(
        "/login",
        data={"email": "admin@test.local", "password": "adminpass99", "csrf_token": a_csrf},
        follow_redirects=False,
    )
    assert_eq(r_adm_login.status_code, 303)
    adm_set_cookies = " | ".join(r_adm_login.headers.get_list("set-cookie"))
    assert "Max-Age=43200" in adm_set_cookies, f"Admin cookie must have Max-Age=43200: {adm_set_cookies}"

    # 15e. DB schema: 8 indexes + users.token_version + render.yaml ENV=production & COOKIE_SECURE=1
    conn = sqlite3.connect(str(TEST_DB))
    user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    assert "token_version" in user_cols, "Missing users.token_version"
    idxs = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    expected_idxs = {
        "ix_tasks_status_created",
        "ix_tasks_lat_lng",
        "ix_applications_task_status",
        "ix_payments_task_status_type",
        "ix_task_otps_task_student_active",
        "ix_notifications_user_read",
        "ix_student_profiles_verification",
        "ix_business_profiles_verification",
    }
    missing = expected_idxs - idxs
    assert not missing, f"Missing expected DB indexes: {missing}"
    conn.close()

    render_yaml = (YUVORA_DIR.parent / "render.yaml").read_text(encoding="utf-8")
    assert "key: ENV" in render_yaml and 'value: "production"' in render_yaml, "render.yaml missing ENV=production"
    assert "key: COOKIE_SECURE" in render_yaml and 'value: "1"' in render_yaml, "render.yaml missing COOKIE_SECURE=1"


def test_group_16_legal_and_consent():
    print("[16/16] Testing Legal & Compliance Pages (/privacy, /terms, /refunds, /refund-policy, /contact), Footer Links & Signup Consent...")
    ratelimit.limiter.clear()
    anon_c = TestClient(app_main.app)
    stu_c = TestClient(app_main.app)
    login(stu_c, "priya@test.local", "StrongPass1")

    legal_paths = ("/privacy", "/terms", "/refunds", "/refund-policy", "/contact")
    for role_label, client in (("logged-out", anon_c), ("logged-in", stu_c)):
        for lp in legal_paths:
            r = client.get(lp)
            assert_eq(r.status_code, 200, f"GET {lp} failed for {role_label}")
            low = r.text.lower()
            assert "taskora" not in low, f"Taskora leaked on {lp} ({role_label})"
            assert "example.com" not in low, f"example.com leaked on {lp} ({role_label})"
            assert ".env" not in low and "not set up yet" not in low, f"Dev placeholder leaked on {lp} ({role_label})"

    # SUPPORT_PHONE unset -> Support Phone row hidden; set -> Support Phone row rendered
    with patch.dict(os.environ, {"SUPPORT_PHONE": ""}, clear=False):
        contact_no_phone = anon_c.get("/contact").text
        assert "Support Phone" not in contact_no_phone, "Support Phone row must be hidden when SUPPORT_PHONE is empty"
    with patch.dict(os.environ, {"SUPPORT_PHONE": "+91-9811223344"}, clear=False):
        contact_with_phone = anon_c.get("/contact").text
        assert "Support Phone" in contact_with_phone and "+91-9811223344" in contact_with_phone, "Support Phone row missing when SUPPORT_PHONE is set"

    # Footer links to /privacy, /terms, /refunds, /contact render on /, /login, /signup, /leaderboard
    for page_path in ("/", "/login", "/signup", "/leaderboard"):
        html = anon_c.get(page_path).text
        for href in ('href="/privacy"', 'href="/terms"', 'href="/refunds"', 'href="/contact"'):
            assert href in html, f"Footer legal link {href} missing on {page_path}"

    # POST /signup without accept_terms -> 400 & user NOT created
    ratelimit.limiter.clear()
    c_consent = TestClient(app_main.app)
    csrf_c = get_csrf(c_consent, "/signup")
    r_no_consent = c_consent.post(
        "/signup",
        data={
            "role": "student",
            "name": "No Consent User",
            "email": "noconsent@test.local",
            "password": "StrongPass1",
            "confirm_password": "StrongPass1",
            "csrf_token": csrf_c,
        },
        follow_redirects=False,
    )
    assert_eq(r_no_consent.status_code, 400, "Signup without accept_terms must return 400")
    assert "Please accept the Terms of Service and Privacy Policy" in r_no_consent.text
    with database.SessionLocal() as db:
        assert db.scalar(select(models.User).where(models.User.email == "noconsent@test.local")) is None, (
            "User must NOT be created when accept_terms is missing"
        )

    # POST /signup with accept_terms="1" -> 303 & User.terms_accepted_at persisted
    ratelimit.limiter.clear()
    r_yes_consent = c_consent.post(
        "/signup",
        data={
            "role": "student",
            "name": "Consent User",
            "email": "consent@test.local",
            "password": "StrongPass1",
            "confirm_password": "StrongPass1",
            "accept_terms": "1",
            "csrf_token": csrf_c,
        },
        follow_redirects=False,
    )
    assert_eq(r_yes_consent.status_code, 303, "Signup with accept_terms=1 must succeed")
    with database.SessionLocal() as db:
        u_cons = db.scalar(select(models.User).where(models.User.email == "consent@test.local"))
        assert u_cons is not None and u_cons.terms_accepted_at is not None, "User.terms_accepted_at must be populated"

    # ensure_schema() cleanly migrates a temp SQLite DB missing users.terms_accepted_at
    legacy_db = TMP_DIR / "test_missing_terms_accepted_at.db"
    conn = sqlite3.connect(str(legacy_db))
    conn.execute(
        "CREATE TABLE users ("
        "id INTEGER PRIMARY KEY, role VARCHAR(20) NOT NULL, name VARCHAR(120) NOT NULL, "
        "email VARCHAR(255) NOT NULL UNIQUE, password_hash VARCHAR(255) NOT NULL, "
        "token_version INTEGER NOT NULL DEFAULT 1, created_at DATETIME)"
    )
    conn.execute(
        "INSERT INTO users (id, role, name, email, password_hash, token_version) "
        "VALUES (1, 'student', 'Old User', 'old@test.local', 'hash', 1)"
    )
    conn.commit()
    conn.close()

    old_engine = database.engine
    try:
        database.engine = create_engine(f"sqlite:///{legacy_db.as_posix()}", connect_args={"check_same_thread": False})
        database.ensure_schema()
        database.ensure_schema()
        insp = inspect(database.engine)
        u_cols = {col["name"] for col in insp.get_columns("users")}
        assert "terms_accepted_at" in u_cols, "ensure_schema() did not add users.terms_accepted_at"
    finally:
        database.engine.dispose()
        database.engine = old_engine


def test_group_17_restructuring_and_optimizations():
    print("[17/17] Testing Restructuring, Static Assets, GZip, Cache-Busting, Leaderboard Cache & Pagination...")
    import subprocess
    from jinja2 import Environment, FileSystemLoader

    # 17a. Clean package layout: only main.py & seed.py at yuvora/*.py, zero flat templates/*.html, all 33 subfolder templates parse
    root_pys = sorted(p.name for p in YUVORA_DIR.glob("*.py"))
    assert_eq(root_pys, ["main.py", "seed.py"], f"Unexpected root .py files in yuvora/: {root_pys}")
    flat_htmls = list((YUVORA_DIR / "templates").glob("*.html"))
    assert_eq(flat_htmls, [], f"Found stray flat templates in yuvora/templates/: {flat_htmls}")
    sub_htmls = sorted((YUVORA_DIR / "templates").glob("*/*.html"))
    assert len(sub_htmls) >= 33, f"Expected >=33 subfolder templates, got {len(sub_htmls)}"
    for tpl in sub_htmls:
        rel = tpl.relative_to(YUVORA_DIR / "templates").as_posix()
        web.templates.env.parse(tpl.read_text(encoding="utf-8"))
        assert web.templates.env.get_template(rel) is not None

    # 17b. Static assets: versioned -> immutable + security headers + gzip; unversioned -> max-age=3600
    anon_c = TestClient(app_main.app)
    for asset_rel in ("css/yuvora.css", "css/motion.css", "js/motion.js"):
        versioned = web.asset_url(asset_rel)
        assert versioned.startswith(f"/static/{asset_rel}?v=") and len(versioned.split("?v=")[1]) == 8, f"Bad asset_url: {versioned}"
        r_ver = anon_c.get(versioned, headers={"Accept-Encoding": "gzip"})
        assert_eq(r_ver.status_code, 200, f"GET {versioned}")
        assert_eq(r_ver.headers.get("cache-control"), "public, max-age=31536000, immutable", f"Immutable header on {versioned}")
        assert_eq(r_ver.headers.get("content-encoding"), "gzip", f"GZip missing on {versioned}")
        assert_eq(r_ver.headers.get("x-content-type-options"), "nosniff", f"Security header missing on {versioned}")
        assert_eq(r_ver.headers.get("x-frame-options"), "DENY", f"X-Frame-Options missing on {versioned}")
        assert r_ver.headers.get("x-request-id"), f"X-Request-ID missing on {versioned}"

    r_unver = anon_c.get("/static/css/yuvora.css")
    assert_eq(r_unver.status_code, 200)
    assert_eq(r_unver.headers.get("cache-control"), "public, max-age=3600", "Unversioned static should use max-age=3600")

    # 17c. asset_url() rejects path traversal (../.env)
    trav = web.asset_url("../.env")
    assert "?v=" not in trav, f"asset_url must reject traversal without hashing: {trav}"
    assert_eq(anon_c.get("/static/../.env").status_code, 404, "Traversal over /static must not serve .env")

    # 17d. Static motion.css / motion.js isolation: absent for anon & business, present + Calm default for student
    stu_c = TestClient(app_main.app)
    biz_c = TestClient(app_main.app)
    login(stu_c, "priya@test.local", "StrongPass1")
    login(biz_c, "biz@test.local", "StrongPass1")

    for role_lbl, client, path in (("anon", anon_c, "/"), ("anon-login", anon_c, "/login"), ("business", biz_c, "/dashboard"), ("business-talent", biz_c, "/talent")):
        body = client.get(path).text
        assert "motion.css" not in body and "motion.js" not in body, f"motion assets leaked to {role_lbl} on {path}!"

    stu_home = stu_c.get("/").text
    assert "/static/css/motion.css?v=" in stu_home, "Student page missing versioned motion.css"
    assert "/static/js/motion.js?v=" in stu_home, "Student page missing versioned motion.js"
    assert 'document.documentElement.dataset.motion = motion || "off"' in stu_home, "Student must default to Calm mode"

    # 17e. Leaderboard TTL cache hits on repeat read & refreshes immediately on invalidate / task finalization
    leaderboard_svc.invalidate_leaderboard_cache()
    with database.SessionLocal() as db:
        snap1 = leaderboard_svc.build_leaderboard_data(db, verified_only=False)
        assert len(leaderboard_svc._CACHE) >= 1, "Leaderboard cache should be populated"
        biz_uid = db.scalar(select(models.User.id).where(models.User.email == "biz@test.local"))
        t_cache = models.Task(business_id=biz_uid, title="Cache Test Finalized Task", description="Testing TTL cache hit/invalidation.", budget_paise=50000, status="finalized")
        db.add(t_cache)
        db.commit()
        snap_cached = leaderboard_svc.build_leaderboard_data(db, verified_only=False)
        assert_eq(snap_cached["summary"]["total_finalized"], snap1["summary"]["total_finalized"], "Repeat read should return cached leaderboard snapshot")
        leaderboard_svc.invalidate_leaderboard_cache()
        snap_fresh = leaderboard_svc.build_leaderboard_data(db, verified_only=False)
        assert_eq(snap_fresh["summary"]["total_finalized"], snap1["summary"]["total_finalized"] + 1, "Cache invalidation must refresh leaderboard immediately")

    # 17f. /explore pagination (30 seeded tasks > 24/page -> page=1, page=2, query-param preservation & out-of-range clamping)
    pag_db = TMP_DIR / "test_pagination.db"
    env_pag = os.environ.copy()
    env_pag["DATABASE_URL"] = f"sqlite:///{pag_db.as_posix()}"
    env_pag["ENV"] = "development"
    env_pag["COOKIE_SECURE"] = "0"
    env_pag["YUVORA_SECRET_KEY"] = "test-secret-key-for-verification-only-123456"
    s_res = subprocess.run([sys.executable, "seed.py"], cwd=str(YUVORA_DIR), env=env_pag, capture_output=True, text=True)
    assert_eq(s_res.returncode, 0, f"seed.py for pagination failed: {s_res.stderr}")
    pag_script = """
import main
from fastapi.testclient import TestClient

c = TestClient(main.app)
r1 = c.get("/explore?status=all&sort=pay&page=1")
assert r1.status_code == 200
assert "Page 1 of 2" in r1.text, "Expected Page 1 of 2 on /explore?status=all&sort=pay&page=1"
assert "status=all" in r1.text and "sort=pay" in r1.text and "page=2" in r1.text, "Next link must preserve query params"

r2 = c.get("/explore?status=all&sort=pay&page=2")
assert r2.status_code == 200
assert "Page 2 of 2" in r2.text, "Expected Page 2 of 2"
assert "page=1" in r2.text, "Prev link missing on page 2"

r_hi = c.get("/explore?status=all&page=99")
assert r_hi.status_code == 200 and "Page 2 of 2" in r_hi.text, "page=99 must clamp to last page"
r_lo = c.get("/explore?status=all&page=0")
assert r_lo.status_code == 200 and "Page 1 of 2" in r_lo.text, "page=0 must clamp to page 1"
print("PAGINATION_OK")
"""
    pag_res = subprocess.run([sys.executable, "-c", pag_script], cwd=str(YUVORA_DIR), env=env_pag, capture_output=True, text=True)
    assert pag_res.returncode == 0 and "PAGINATION_OK" in pag_res.stdout, (
        f"Pagination verification failed:\nSTDOUT:\n{pag_res.stdout}\nSTDERR:\n{pag_res.stderr}"
    )


def test_group_18_skim_rate_ai_and_responsive():
    print("[18/18] Testing 16.7% Skim Rate, GenAI Task Brief Builder, AI College ID Verification & Responsive/Legacy UI...")
    import app.services.ai_assistant as ai_assistant

    ratelimit.limiter.clear()
    anon_c = TestClient(app_main.app)
    stu_c = TestClient(app_main.app)
    biz_c = TestClient(app_main.app)
    admin_c = TestClient(app_main.app)

    stu_csrf = login(stu_c, "priya@test.local", "StrongPass1")
    biz_csrf = login(biz_c, "biz@test.local", "StrongPass1")
    admin_csrf = login(admin_c, "admin@test.local", "adminpass99")

    with database.SessionLocal() as db:
        stu_id = db.scalar(select(models.User.id).where(models.User.email == "priya@test.local"))

    # 18a. 16.7% skim rate math + legal/terms & legal/refunds copy (no stale 10%)
    assert_eq(payments.finder_fee_paise(24000), 4008, "16.7% of Rs 240 = 4008 paise")
    assert_eq(payments.finder_fee_paise(120000), 20040, "16.7% of Rs 1200 = 20040 paise")
    assert_eq(payments.format_fee_percent(), "16.7", "format_fee_percent default 16.7")
    for legal_path in ("/terms", "/refunds", "/refund-policy"):
        lhtml = anon_c.get(legal_path).text
        assert "16.7%" in lhtml, f"{legal_path} missing 16.7% finder's fee copy"
        assert "10%" not in lhtml, f"Stale 10% copy still present on {legal_path}"

    # 18b. POST /api/ai/generate-task (auth, RBAC, CSRF, moderation, structured output)
    # Unauthenticated -> 401
    assert_eq(
        anon_c.post("/api/ai/generate-task", json={"prompt": "Need 3 Instagram posters for our cafe"}).status_code,
        401,
        "Unauthenticated /api/ai/generate-task must return 401",
    )
    # Student -> 403
    assert_eq(
        stu_c.post(
            "/api/ai/generate-task",
            json={"prompt": "Need 3 Instagram posters for our cafe", "csrf_token": stu_csrf},
            headers={"X-CSRF-Token": stu_csrf},
        ).status_code,
        403,
        "Student /api/ai/generate-task must return 403",
    )
    # Business missing CSRF -> 403
    assert_eq(
        biz_c.post(
            "/api/ai/generate-task",
            json={"prompt": "Need 3 Instagram posters for our cafe"},
        ).status_code,
        403,
        "Missing CSRF on /api/ai/generate-task must return 403",
    )
    # Abusive prompt -> 400
    assert_eq(
        biz_c.post(
            "/api/ai/generate-task",
            json={"prompt": "Create a fucking bullshit poster for chutiya sale", "csrf_token": biz_csrf},
            headers={"X-CSRF-Token": biz_csrf},
        ).status_code,
        400,
        "Abusive prompt on /api/ai/generate-task must return 400",
    )
    # Valid business prompt (deterministic fallback tested with empty GEMINI_API_KEY)
    with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False):
        r_ai = biz_c.post(
            "/api/ai/generate-task",
            json={"prompt": "Need 3 batch admission posters for my coaching centre by Friday", "csrf_token": biz_csrf},
            headers={"X-CSRF-Token": biz_csrf},
        )
    assert_eq(r_ai.status_code, 200, f"Business /api/ai/generate-task failed: {r_ai.text}")
    ai_json = r_ai.json()
    assert ai_json.get("ok") is True and isinstance(ai_json.get("brief"), dict)
    brief = ai_json["brief"]
    for key in ("title", "category", "work_mode", "budget_inr", "deadline_days", "description", "required_skills", "deliverables"):
        assert key in brief, f"Missing key {key!r} in generated brief"
    assert brief["title"] and len(brief["title"]) >= 5
    assert brief["work_mode"] in ("Remote", "On-site", "Hybrid")
    assert isinstance(brief["budget_inr"], int) and brief["budget_inr"] >= 200
    assert 1 <= int(brief["deadline_days"]) <= 30

    # 18c. POST /students/id-check (bad magic bytes / oversized rejected 400; valid PNG & PDF succeed, no raw blob stored)
    with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False):
        # Bad magic bytes -> 400
        r_bad_magic = stu_c.post(
            "/students/id-check",
            data={"csrf_token": stu_csrf},
            files={"id_file": ("fake.png", b"NOT_A_REAL_PNG_CONTENT", "image/png")},
            headers={"Accept": "application/json"},
        )
        assert_eq(r_bad_magic.status_code, 400, f"Bad magic bytes must return 400, got {r_bad_magic.status_code}")

        # Oversized (> 3 MB) -> 400
        big_pdf = b"%PDF-1.4\n" + (b"A" * (3 * 1024 * 1024 + 64))
        r_big = stu_c.post(
            "/students/id-check",
            data={"csrf_token": stu_csrf},
            files={"id_file": ("huge.pdf", big_pdf, "application/pdf")},
            headers={"Accept": "application/json"},
        )
        assert_eq(r_big.status_code, 400, f"Oversized upload must return 400, got {r_big.status_code}")

        # Clear existing id_proof_url first so we verify uploaded:// marker is written
        with database.SessionLocal() as db:
            sp0 = db.get(models.StudentProfile, stu_id)
            sp0.id_proof_url = None
            db.commit()

        # Valid minimal PNG upload
        minimal_png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00"
            b"\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        r_png = stu_c.post(
            "/students/id-check",
            data={"csrf_token": stu_csrf},
            files={"id_file": ("college id.png", minimal_png, "image/png")},
            headers={"Accept": "application/json"},
        )
        assert_eq(r_png.status_code, 200, f"Valid PNG id-check failed: {r_png.text}")
        with database.SessionLocal() as db:
            sp_after = db.get(models.StudentProfile, stu_id)
            assert sp_after.ai_id_status in ("likely_valid", "needs_review", "suspicious")
            assert sp_after.ai_id_confidence is not None and 0 <= sp_after.ai_id_confidence <= 100
            assert sp_after.ai_id_notes and ".env" not in sp_after.ai_id_notes.lower()
            assert sp_after.ai_id_checked_at is not None
            assert sp_after.id_proof_url and sp_after.id_proof_url.startswith("uploaded://"), (
                f"Expected uploaded:// marker, got {sp_after.id_proof_url!r}"
            )
            assert len(sp_after.id_proof_url) < 200, "Must NOT store raw binary blob in DB"

        # Valid minimal PDF upload also succeeds
        minimal_pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
        r_pdf = stu_c.post(
            "/students/id-check",
            data={"csrf_token": stu_csrf},
            files={"id_file": ("student_card.pdf", minimal_pdf, "application/pdf")},
            headers={"Accept": "application/json"},
        )
        assert_eq(r_pdf.status_code, 200, f"Valid PDF id-check failed: {r_pdf.text}")

    # 18d. POST /admin/students/{id}/ai-verify (non-admin -> 403, admin -> 200 + persists ai_id_* + AdminAuditLog)
    assert_eq(
        stu_c.post(f"/admin/students/{stu_id}/ai-verify", data={"csrf_token": stu_csrf}, headers={"Accept": "application/json"}).status_code,
        403,
        "Student cannot call admin ai-verify",
    )
    assert_eq(
        biz_c.post(f"/admin/students/{stu_id}/ai-verify", data={"csrf_token": biz_csrf}, headers={"Accept": "application/json"}).status_code,
        403,
        "Business cannot call admin ai-verify",
    )
    with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False):
        r_adm_ai = admin_c.post(
            f"/admin/students/{stu_id}/ai-verify",
            data={"csrf_token": admin_csrf},
            headers={"Accept": "application/json"},
        )
    assert_eq(r_adm_ai.status_code, 200, f"Admin ai-verify failed: {r_adm_ai.text}")
    with database.SessionLocal() as db:
        sp_adm = db.get(models.StudentProfile, stu_id)
        assert sp_adm.ai_id_status in ("likely_valid", "needs_review", "suspicious")
        assert sp_adm.ai_id_checked_at is not None
        audit_row = db.scalars(
            select(models.AdminAuditLog).where(
                models.AdminAuditLog.action == "ai_id_precheck",
                models.AdminAuditLog.target_id == stu_id,
            )
        ).first()
        assert audit_row is not None, "AdminAuditLog(action='ai_id_precheck') missing!"

    # 18e. ensure_schema() cleanly migrates a temp SQLite DB missing student_profiles.ai_id_* columns
    mig_db = TMP_DIR / "test_missing_ai_id_cols.db"
    conn = sqlite3.connect(str(mig_db))
    conn.execute(
        "CREATE TABLE student_profiles ("
        "user_id INTEGER PRIMARY KEY, college_name VARCHAR(160) NOT NULL, "
        "degree_or_stream VARCHAR(120) NOT NULL, graduation_year INTEGER NOT NULL, "
        "skills_text TEXT NOT NULL, verification_status VARCHAR(20) NOT NULL DEFAULT 'pending')"
    )
    conn.commit()
    conn.close()
    old_eng = database.engine
    try:
        database.engine = create_engine(f"sqlite:///{mig_db.as_posix()}", connect_args={"check_same_thread": False})
        database.ensure_schema()
        database.ensure_schema()
        sp_cols = {c["name"] for c in inspect(database.engine).get_columns("student_profiles")}
        for col in ("ai_id_status", "ai_id_confidence", "ai_id_notes", "ai_id_checked_at"):
            assert col in sp_cols, f"ensure_schema() missing student_profiles.{col}"
    finally:
        database.engine.dispose()
        database.engine = old_eng

    # 18f. Responsive .card-grid CSS + legacy browser fallbacks + template rendering
    css_text = (YUVORA_DIR / "static" / "css" / "yuvora.css").read_text(encoding="utf-8")
    assert ".card-grid" in css_text, "Missing .card-grid in yuvora.css"
    assert ("1023px" in css_text or "1024px" in css_text) and ("639px" in css_text or "640px" in css_text), (
        "Missing 3/2/1-col responsive breakpoints (1023px/1024px, 639px/640px)"
    )
    assert "@supports (display: grid)" in css_text, "Missing @supports (display: grid) progressive enhancement"
    assert css_text.index("display: flex") < css_text.index("@supports (display: grid)"), "Flexbox fallback must precede @supports (display: grid)"
    assert css_text.index("min-height: 100vh") < css_text.index("min-height: 100dvh"), "100vh fallback must precede 100dvh"

    assert 'class="card-grid"' in stu_c.get("/explore").text, "/explore missing .card-grid"
    assert 'class="card-grid"' in biz_c.get("/talent").text, "/talent missing .card-grid"
    post_html = biz_c.get("/post-task").text
    assert "/api/ai/generate-task" in post_html and "16.7" in post_html, "/post-task missing AI Task Brief Builder or 16.7% fee"
    assert "/students/id-check" in stu_c.get("/dashboard").text, "Student dashboard missing AI College ID Pre-Check form"
    assert "ai-verify" in admin_c.get("/dashboard").text or "Run AI Check" in admin_c.get("/dashboard").text or "AI:" in admin_c.get(f"/students/{stu_id}").text, "Admin AI check UI missing"


def test_group_19_escrow_route_disputes():
    print("[19/19] Testing Escrow ('Enforce by Fear'), Razorpay Route, 48h Ghosting Auto-Release, Disputes & Admin Disputes Dashboard...")
    import subprocess

    ratelimit.limiter.clear()
    anon_c = TestClient(app_main.app)
    biz_c = TestClient(app_main.app)
    stu_c = TestClient(app_main.app)
    outsider_c = TestClient(app_main.app)
    admin_c = TestClient(app_main.app)

    biz_csrf = login(biz_c, "biz@test.local", "StrongPass1")
    stu_csrf = login(stu_c, "priya@test.local", "StrongPass1")
    outsider_csrf = signup(outsider_c, "student", "Outsider Student", "outsider19@test.local")
    admin_csrf = login(admin_c, "admin@test.local", "adminpass99")

    with database.SessionLocal() as db:
        stu_id = db.scalar(select(models.User.id).where(models.User.email == "priya@test.local"))

    # 19a. escrow_breakdown(24000) exact math
    bd = payments.escrow_breakdown(24000)
    assert_eq(bd["gross_paise"], 24000)
    assert_eq(bd["platform_fee_paise"], 4008)
    assert_eq(bd["student_payout_paise"], 19992)
    assert_eq(bd["fee_percent_str"], "16.7")
    assert_eq(bd["student_percent_str"], "83.3")

    def create_accept_and_fund(title, budget_rupees=1000, work_mode="Remote", order_tag="e19"):
        ratelimit.limiter.clear()
        r = biz_c.post(
            "/tasks/new",
            data={
                "title": title,
                "description": f"Escrow verification task: {title}",
                "budget_rupees": str(budget_rupees),
                "max_assignees": "1",
                "work_mode": work_mode,
                "csrf_token": biz_csrf,
            },
            follow_redirects=False,
        )
        assert_eq(r.status_code, 303, f"Create task {title}")
        tid = int(r.headers["location"].split("/tasks/")[1].split("/")[0])
        assert_eq(
            stu_c.post(f"/tasks/{tid}/apply-form", data={"pitch": "Ready!", "csrf_token": stu_csrf}, follow_redirects=False).status_code,
            303,
        )
        with database.SessionLocal() as db:
            aid = db.scalar(select(models.Application.id).where(models.Application.task_id == tid))
        assert_eq(
            biz_c.post(f"/tasks/{tid}/applications/{aid}/accept", data={"csrf_token": biz_csrf}, follow_redirects=False).status_code,
            303,
        )
        budget_p = int(round(budget_rupees * 100))
        oid = f"order_{order_tag}_{tid}"
        pid = f"pay_{order_tag}_{tid}"
        mc = MagicMock()
        mc.order.create.return_value = {"id": oid, "amount": budget_p, "currency": "INR"}
        with patch("app.routers.payments.razorpay.Client", return_value=mc):
            r_ord = biz_c.post(f"/tasks/{tid}/create-payment-order", headers={"X-CSRF-Token": biz_csrf})
        assert_eq(r_ord.status_code, 200, f"create-payment-order failed: {r_ord.text}")
        assert_eq(r_ord.json()["amount"], budget_p)
        with database.SessionLocal() as db:
            p_pre = db.scalar(select(models.Payment).where(models.Payment.razorpay_order_id == oid))
            assert_eq(p_pre.payment_type, "escrow")
            assert_eq(p_pre.escrow_status, "pending_funding")
        sig = sign_rzp("mock_razorpay_secret_456", oid, pid)
        r_ver = biz_c.post(
            "/payments/verify",
            data={"razorpay_order_id": oid, "razorpay_payment_id": pid, "razorpay_signature": sig},
            headers={"X-CSRF-Token": biz_csrf},
        )
        assert_eq(r_ver.status_code, 200, f"verify failed: {r_ver.text}")
        with database.SessionLocal() as db:
            t_obj = db.get(models.Task, tid)
            p_obj = db.scalar(select(models.Payment).where(models.Payment.razorpay_order_id == oid))
            assert_eq(t_obj.match_unlocked, True)
            assert_eq(p_obj.escrow_status, "held")
            assert p_obj.escrow_held_at is not None
        return tid, oid, pid

    # 19b. 100% upfront escrow + cancel blocked (409) + OTP atomic release
    t_otp, _, _ = create_accept_and_fund("Escrow OTP Atomic Release", 1000, "On-site", "otp")
    assert_eq(biz_c.post(f"/tasks/{t_otp}/cancel", data={"csrf_token": biz_csrf}).status_code, 409, "Cancel blocked while held")
    otp_code = biz_c.post(
        f"/tasks/{t_otp}/otp/generate",
        json={"student_id": stu_id},
        headers={"Accept": "application/json", "X-CSRF-Token": biz_csrf},
    ).json()["otp"]
    r_ov = stu_c.post(
        f"/tasks/{t_otp}/otp/verify",
        json={"otp": otp_code},
        headers={"Accept": "application/json", "X-CSRF-Token": stu_csrf},
    )
    assert_eq(r_ov.status_code, 200)
    with database.SessionLocal() as db:
        t_after = db.get(models.Task, t_otp)
        p_after = payments.active_escrow_payment(db, t_otp)
        assert_eq(t_after.status, "finalized")
        assert_eq(p_after.escrow_status, "released", "OTP finalization must atomically release escrow")
        assert p_after.escrow_released_at is not None

    # 19c. Remote submission + 48h Ghosting Auto-Release (submit -> set timer -> request_changes -> clear -> resubmit -> backdate -> admin trigger)
    t_auto, _, _ = create_accept_and_fund("Remote 48h Auto-Release Task", 600, "Remote", "auto")
    assert_eq(
        stu_c.post(
            f"/tasks/{t_auto}/submit-form",
            data={"submission_url": "https://github.com/yuvora/deliverable-v1", "notes": "First draft", "csrf_token": stu_csrf},
            follow_redirects=False,
        ).status_code,
        303,
    )
    with database.SessionLocal() as db:
        t_sub = db.get(models.Task, t_auto)
        assert t_sub.auto_release_at is not None, "Remote submission must set auto_release_at"
        sub1_id = db.scalar(select(models.Submission.id).where(models.Submission.task_id == t_auto))
    # Request changes clears auto_release_at
    assert_eq(
        biz_c.post(
            f"/tasks/{t_auto}/submissions/{sub1_id}/request-changes",
            data={"feedback": "Please adjust margins", "csrf_token": biz_csrf},
            follow_redirects=False,
        ).status_code,
        303,
    )
    with database.SessionLocal() as db:
        assert db.get(models.Task, t_auto).auto_release_at is None, "request_changes must pause auto_release_at"
    # Re-submit re-arms timer; backdate past now & call POST /admin/escrow/process-auto-releases
    assert_eq(
        stu_c.post(
            f"/tasks/{t_auto}/submit-form",
            data={"submission_url": "https://github.com/yuvora/deliverable-v2", "notes": "Fixed margins", "csrf_token": stu_csrf},
            follow_redirects=False,
        ).status_code,
        303,
    )
    with database.SessionLocal() as db:
        t_resub = db.get(models.Task, t_auto)
        assert t_resub.auto_release_at is not None
        t_resub.auto_release_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)
        db.commit()
    r_ar = admin_c.post(
        "/admin/escrow/process-auto-releases",
        data={"csrf_token": admin_csrf},
        headers={"Accept": "application/json"},
    )
    assert_eq(r_ar.status_code, 200, f"Admin process-auto-releases failed: {r_ar.text}")
    assert r_ar.json().get("released_count", 0) >= 1
    with database.SessionLocal() as db:
        t_done = db.get(models.Task, t_auto)
        p_done = payments.active_escrow_payment(db, t_auto)
        assert_eq(t_done.status, "finalized")
        assert t_done.auto_release_at is None
        assert_eq(p_done.escrow_status, "released")

    # 19d. Business Approve & Release (POST /tasks/{id}/escrow/approve-release)
    t_appr, _, _ = create_accept_and_fund("Business Approve Release Task", 800, "Remote", "appr")
    r_apr = biz_c.post(
        f"/tasks/{t_appr}/escrow/approve-release",
        data={"csrf_token": biz_csrf},
        headers={"Accept": "application/json"},
    )
    assert_eq(r_apr.status_code, 200, f"approve-release failed: {r_apr.text}")
    with database.SessionLocal() as db:
        assert_eq(db.get(models.Task, t_appr).status, "finalized")
        assert_eq(payments.active_escrow_payment(db, t_appr).escrow_status, "released")

    # 19e. Dispute Freeze, RBAC, XSS evidence check, duplicate block, hard blocks, and Admin Arbitration (dismiss, release_student, refund_business)
    t_disp, _, _ = create_accept_and_fund("Dispute Freeze & Dismiss/Release Task", 900, "Remote", "disp")
    # Submit work so auto_release_at is armed before dispute freezes it
    assert_eq(
        stu_c.post(
            f"/tasks/{t_disp}/submit-form",
            data={"submission_url": "https://github.com/yuvora/work", "notes": "Delivered", "csrf_token": stu_csrf},
            follow_redirects=False,
        ).status_code,
        303,
    )
    # Uninvolved user -> 403
    assert_eq(
        outsider_c.post(
            f"/tasks/{t_disp}/dispute",
            data={"reason_category": "non_delivery", "description": "I am not involved in this task at all.", "csrf_token": outsider_csrf},
            headers={"Accept": "application/json"},
        ).status_code,
        403,
        "Uninvolved user cannot open dispute",
    )
    # javascript: evidence URL -> 400
    assert_eq(
        biz_c.post(
            f"/tasks/{t_disp}/dispute",
            data={"reason_category": "quality_mismatch", "description": "Deliverable does not match requirements.", "evidence_url": "javascript:alert(1)", "csrf_token": biz_csrf},
            headers={"Accept": "application/json"},
        ).status_code,
        400,
        "javascript: evidence URL must be rejected",
    )
    # Business opens dispute -> freezes escrow, clears auto_release_at
    r_dopen = biz_c.post(
        f"/tasks/{t_disp}/dispute",
        data={"reason_category": "quality_mismatch", "description": "Missing two pages of the agreed flyer.", "evidence_url": "https://github.com/yuvora/evidence", "csrf_token": biz_csrf},
        headers={"Accept": "application/json"},
    )
    assert_eq(r_dopen.status_code, 200, f"Open dispute failed: {r_dopen.text}")
    dispute1_id = r_dopen.json()["dispute_id"]
    with database.SessionLocal() as db:
        t_d = db.get(models.Task, t_disp)
        p_d = payments.active_escrow_payment(db, t_disp)
        assert_eq(p_d.escrow_status, "disputed")
        assert t_d.auto_release_at is None, "Opening dispute must clear auto_release_at"

    # Duplicate open dispute -> 409
    assert_eq(
        stu_c.post(
            f"/tasks/{t_disp}/dispute",
            data={"reason_category": "business_ghosting", "description": "Trying to open a duplicate dispute.", "csrf_token": stu_csrf},
            headers={"Accept": "application/json"},
        ).status_code,
        409,
        "Duplicate open dispute must return 409",
    )

    # All release/cancel actions MUST be hard-blocked while dispute is open!
    assert_eq(biz_c.post(f"/tasks/{t_disp}/otp/generate", json={"student_id": stu_id}, headers={"Accept": "application/json", "X-CSRF-Token": biz_csrf}).status_code, 409)
    assert_eq(stu_c.post(f"/tasks/{t_disp}/otp/verify", json={"otp": "123456"}, headers={"Accept": "application/json", "X-CSRF-Token": stu_csrf}).status_code, 409)
    assert_eq(biz_c.post(f"/tasks/{t_disp}/escrow/approve-release", data={"csrf_token": biz_csrf}, headers={"Accept": "application/json"}).status_code, 409)
    assert_eq(biz_c.post(f"/tasks/{t_disp}/cancel", data={"csrf_token": biz_csrf}).status_code, 409)
    with database.SessionLocal() as db:
        # Even if auto_release_at were manually forced in the past, open dispute blocks auto-release!
        t_force = db.get(models.Task, t_disp)
        t_force.auto_release_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=2)
        db.commit()
        assert_eq(payments.process_due_auto_releases(db, task_id=t_disp), 0, "Open dispute must block auto-release")

    # Non-admin cannot resolve dispute (403)
    assert_eq(
        biz_c.post(
            f"/admin/disputes/{dispute1_id}/resolve",
            data={"decision": "refund_business", "resolution_notes": "Business trying to self-resolve.", "csrf_token": biz_csrf},
            headers={"Accept": "application/json"},
        ).status_code,
        403,
    )

    # Admin dashboard renders #disputes with open dispute!
    adm_dash_html = admin_c.get("/dashboard").text
    assert 'id="disputes"' in adm_dash_html and "Dispute Freeze &amp; Dismiss/Release Task" in adm_dash_html, "Admin #disputes missing open dispute"

    # Admin decision 1: dismiss -> restores escrow_status == "held"
    r_dism = admin_c.post(
        f"/admin/disputes/{dispute1_id}/resolve",
        data={"decision": "dismiss", "resolution_notes": "Insufficient evidence; resuming normal escrow.", "csrf_token": admin_csrf},
        headers={"Accept": "application/json"},
    )
    assert_eq(r_dism.status_code, 200, f"Admin dismiss failed: {r_dism.text}")
    with database.SessionLocal() as db:
        assert_eq(payments.active_escrow_payment(db, t_disp).escrow_status, "held")
        assert_eq(db.get(models.Dispute, dispute1_id).status, "dismissed")
        assert db.scalars(select(models.AdminAuditLog).where(models.AdminAuditLog.action == "dispute_dismiss", models.AdminAuditLog.target_id == dispute1_id)).first() is not None

    # Re-open dispute by student & Admin decision 2: release_student -> finalizes + releases escrow
    r_dopen2 = stu_c.post(
        f"/tasks/{t_disp}/dispute",
        data={"reason_category": "business_ghosting", "description": "Business stopped responding after receiving full work.", "csrf_token": stu_csrf},
        headers={"Accept": "application/json"},
    )
    assert_eq(r_dopen2.status_code, 200)
    dispute2_id = r_dopen2.json()["dispute_id"]
    r_rel = admin_c.post(
        f"/admin/disputes/{dispute2_id}/resolve",
        data={"decision": "release_student", "resolution_notes": "Work verified complete; releasing 83.3% to student.", "csrf_token": admin_csrf},
        headers={"Accept": "application/json"},
    )
    assert_eq(r_rel.status_code, 200)
    with database.SessionLocal() as db:
        assert_eq(db.get(models.Task, t_disp).status, "finalized")
        assert_eq(payments.active_escrow_payment(db, t_disp).escrow_status, "released")
        assert_eq(db.get(models.Dispute, dispute2_id).status, "resolved_student")
        assert db.scalars(select(models.AdminAuditLog).where(models.AdminAuditLog.action == "dispute_release_student", models.AdminAuditLog.target_id == dispute2_id)).first() is not None

    # Admin decision 3: refund_business -> cancels task + refunds escrow
    t_ref, _, _ = create_accept_and_fund("Dispute Refund Business Task", 500, "On-site", "ref")
    r_dref = biz_c.post(
        f"/tasks/{t_ref}/dispute",
        data={"reason_category": "no_show", "description": "Student did not show up at the scheduled on-site slot.", "csrf_token": biz_csrf},
        headers={"Accept": "application/json"},
    )
    assert_eq(r_dref.status_code, 200)
    dispute3_id = r_dref.json()["dispute_id"]
    mock_ref_client = MagicMock()
    mock_ref_client.payment.refund.return_value = {"id": "rfnd_test_dispute_1"}
    with patch("app.routers.payments.razorpay.Client", return_value=mock_ref_client):
        r_refund = admin_c.post(
            f"/admin/disputes/{dispute3_id}/resolve",
            data={"decision": "refund_business", "resolution_notes": "Confirmed student no-show; refunding business 100%.", "csrf_token": admin_csrf},
            headers={"Accept": "application/json"},
        )
    assert_eq(r_refund.status_code, 200)
    assert mock_ref_client.payment.refund.call_count == 1, "Razorpay payment.refund must be called even when RAZORPAY_ROUTE_ENABLED=false"
    with database.SessionLocal() as db:
        p_ref = payments.active_escrow_payment(db, t_ref)
        assert_eq(db.get(models.Task, t_ref).status, "cancelled")
        assert_eq(p_ref.escrow_status, "refunded")
        assert_eq(p_ref.status, "refunded")
        assert_eq(p_ref.razorpay_refund_id, "rfnd_test_dispute_1")
        assert_eq(db.get(models.Dispute, dispute3_id).status, "resolved_business")
        assert db.scalars(select(models.AdminAuditLog).where(models.AdminAuditLog.action == "dispute_refund_business", models.AdminAuditLog.target_id == dispute3_id)).first() is not None

    # Live-key refund_escrow MUST fail closed with 502 on Razorpay API error (never silent sim_rfnd_)
    t_live_fail, _, _ = create_accept_and_fund("Live Key Refund Fail-Closed Task", 300, "Remote", "livefail")
    r_dlf = biz_c.post(
        f"/tasks/{t_live_fail}/dispute",
        data={"reason_category": "non_delivery", "description": "Testing live-key refund 502 fail-closed behavior.", "csrf_token": biz_csrf},
        headers={"Accept": "application/json"},
    )
    assert_eq(r_dlf.status_code, 200)
    dlf_id = r_dlf.json()["dispute_id"]
    mock_fail_client = MagicMock()
    mock_fail_client.payment.refund.side_effect = RuntimeError("Razorpay gateway error")
    with patch.dict(os.environ, {"RAZORPAY_KEY_ID": "rzp_live_mockkey123", "RAZORPAY_ROUTE_ENABLED": "false"}, clear=False), patch(
        "app.routers.payments.razorpay.Client", return_value=mock_fail_client
    ):
        r_502 = admin_c.post(
            f"/admin/disputes/{dlf_id}/resolve",
            data={"decision": "refund_business", "resolution_notes": "Attempt live refund when gateway fails.", "csrf_token": admin_csrf},
            headers={"Accept": "application/json"},
        )
    assert_eq(r_502.status_code, 502, f"Live-key refund error must fail closed with 502, got {r_502.status_code}")
    with database.SessionLocal() as db:
        assert_eq(payments.active_escrow_payment(db, t_live_fail).escrow_status, "disputed", "Escrow must stay disputed on live 502")

    # Resolved disputes appear in admin dashboard history
    adm_dash_after = admin_c.get("/dashboard").text
    assert "Confirmed student no-show" in adm_dash_after, "Resolved dispute history missing from admin dashboard"

    # 19f. Razorpay Route Linked Account validation + mocked Route on_hold=True / transfer.edit(on_hold=False) + refund.processed webhook
    # Invalid razorpay_account_id -> 400
    assert_eq(
        stu_c.post(
            "/dashboard/student-profile",
            data={"college_name": "IIT Mandi", "degree_or_stream": "B.Tech CSE", "graduation_year": "2027", "skills_text": "Excel, Canva", "city": "Mandi", "razorpay_account_id": "invalid_acc", "csrf_token": stu_csrf},
            follow_redirects=False,
        ).status_code,
        400,
        "Invalid razorpay_account_id must return 400",
    )
    # Valid acc_... -> 303 & saved
    assert_eq(
        stu_c.post(
            "/dashboard/student-profile",
            data={"college_name": "IIT Mandi", "degree_or_stream": "B.Tech CSE", "graduation_year": "2027", "skills_text": "Excel, Canva", "city": "Mandi", "razorpay_account_id": "acc_RouteTest123456", "csrf_token": stu_csrf},
            follow_redirects=False,
        ).status_code,
        303,
        "Valid razorpay_account_id should succeed",
    )
    with database.SessionLocal() as db:
        assert_eq(db.get(models.StudentProfile, stu_id).razorpay_account_id, "acc_RouteTest123456")

    # Mocked Route on_hold=True on verify + transfer.edit(on_hold=False) on approve-release when RAZORPAY_ROUTE_ENABLED=true
    ratelimit.limiter.clear()
    r_rt = biz_c.post("/tasks/new", data={"title": "Live Route Hold/Release Task", "description": "Testing Route transfer on_hold.", "budget_rupees": "1000", "max_assignees": "1", "work_mode": "Remote", "csrf_token": biz_csrf}, follow_redirects=False)
    t_route = int(r_rt.headers["location"].split("/tasks/")[1].split("/")[0])
    stu_c.post(f"/tasks/{t_route}/apply-form", data={"pitch": "Route ready!", "csrf_token": stu_csrf}, follow_redirects=False)
    with database.SessionLocal() as db:
        aid_rt = db.scalar(select(models.Application.id).where(models.Application.task_id == t_route))
    biz_c.post(f"/tasks/{t_route}/applications/{aid_rt}/accept", data={"csrf_token": biz_csrf}, follow_redirects=False)

    mock_route_client = MagicMock()
    mock_route_client.order.create.return_value = {"id": "order_route_live_1", "amount": 100000, "currency": "INR"}
    mock_route_client.payment.transfer.return_value = {"items": [{"id": "trf_route_live_001"}]}
    mock_route_client.transfer.edit.return_value = {"id": "trf_route_live_001", "on_hold": False}
    with patch.dict(os.environ, {"RAZORPAY_ROUTE_ENABLED": "true"}, clear=False), patch("app.routers.payments.razorpay.Client", return_value=mock_route_client):
        assert_eq(biz_c.post(f"/tasks/{t_route}/create-payment-order", headers={"X-CSRF-Token": biz_csrf}).status_code, 200)
        sig_rt = sign_rzp("mock_razorpay_secret_456", "order_route_live_1", "pay_route_live_1")
        assert_eq(
            biz_c.post(
                "/payments/verify",
                data={"razorpay_order_id": "order_route_live_1", "razorpay_payment_id": "pay_route_live_1", "razorpay_signature": sig_rt},
                headers={"X-CSRF-Token": biz_csrf},
            ).status_code,
            200,
        )
        assert mock_route_client.payment.transfer.call_count == 1, "Route payment.transfer must be called"
        trf_args = mock_route_client.payment.transfer.call_args[0][1]["transfers"][0]
        assert_eq(trf_args["account"], "acc_RouteTest123456")
        assert_eq(trf_args["amount"], 83300)
        assert_eq(trf_args["on_hold"], True)
        with database.SessionLocal() as db:
            p_rt = payments.active_escrow_payment(db, t_route)
            assert_eq(p_rt.escrow_rail, "razorpay_route")
            assert_eq(p_rt.razorpay_transfer_id, "trf_route_live_001")

        # Release calls transfer.edit(tid, {"on_hold": False})
        assert_eq(
            biz_c.post(f"/tasks/{t_route}/escrow/approve-release", data={"csrf_token": biz_csrf}, headers={"Accept": "application/json"}).status_code,
            200,
        )
        mock_route_client.transfer.edit.assert_called_once_with("trf_route_live_001", {"on_hold": False})

    # refund.processed webhook idempotently marks refunded
    t_wh_ref, _, pid_wh_ref = create_accept_and_fund("Webhook Refund Task", 400, "Remote", "whref")
    wh_ref_body = json.dumps({
        "event": "refund.processed",
        "payload": {"refund": {"entity": {"id": "rfnd_wh_999", "payment_id": pid_wh_ref, "amount": 40000}}},
    }).encode()
    for _ in range(2):
        r_whr = anon_c.post(
            "/payments/webhook",
            content=wh_ref_body,
            headers={"x-razorpay-signature": sign_webhook("mock_webhook_secret_789", wh_ref_body)},
        )
        assert_eq(r_whr.status_code, 200)
    with database.SessionLocal() as db:
        p_whr = payments.active_escrow_payment(db, t_wh_ref)
        assert_eq(p_whr.escrow_status, "refunded")
        assert_eq(p_whr.status, "refunded")
        assert_eq(p_whr.razorpay_refund_id, "rfnd_wh_999")

    # 19g. Legacy DB migration for escrow columns + disputes table & indexes + seed.py escrow/disputes idempotency
    mig_esc_db = TMP_DIR / "test_missing_escrow_disputes.db"
    conn = sqlite3.connect(str(mig_esc_db))
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, role VARCHAR(20) NOT NULL, name VARCHAR(120) NOT NULL, email VARCHAR(255) NOT NULL UNIQUE, password_hash VARCHAR(255) NOT NULL)")
    conn.execute("CREATE TABLE student_profiles (user_id INTEGER PRIMARY KEY, college_name VARCHAR(160) NOT NULL, degree_or_stream VARCHAR(120) NOT NULL, graduation_year INTEGER NOT NULL, skills_text TEXT NOT NULL, verification_status VARCHAR(20) NOT NULL DEFAULT 'pending')")
    conn.execute("CREATE TABLE tasks (id INTEGER PRIMARY KEY, business_id INTEGER NOT NULL, title VARCHAR(160) NOT NULL, description TEXT NOT NULL, budget_paise INTEGER NOT NULL, status VARCHAR(20) NOT NULL DEFAULT 'open', max_assignees INTEGER NOT NULL DEFAULT 1, created_at DATETIME)")
    conn.execute("CREATE TABLE payments (id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL, payer_id INTEGER NOT NULL, amount_paise INTEGER NOT NULL, currency VARCHAR(10) NOT NULL DEFAULT 'INR', status VARCHAR(20) NOT NULL DEFAULT 'created')")
    conn.commit()
    conn.close()
    old_eng = database.engine
    try:
        database.engine = create_engine(f"sqlite:///{mig_esc_db.as_posix()}", connect_args={"check_same_thread": False})
        database.ensure_schema()
        database.ensure_schema()
        insp = inspect(database.engine)
        assert "razorpay_account_id" in {c["name"] for c in insp.get_columns("student_profiles")}
        assert "auto_release_at" in {c["name"] for c in insp.get_columns("tasks")}
        pay_cols = {c["name"] for c in insp.get_columns("payments")}
        for col in ("platform_fee_paise", "student_payout_paise", "escrow_status", "escrow_rail", "razorpay_transfer_id", "razorpay_refund_id", "escrow_held_at", "escrow_released_at"):
            assert col in pay_cols, f"Missing payments.{col} after migration"
        assert "disputes" in set(insp.get_table_names()), "Missing disputes table after migration"
    finally:
        database.engine.dispose()
        database.engine = old_eng

    # Seed idempotency check for escrow payments & seeded open + resolved disputes
    seed_esc_db = TMP_DIR / "test_seed_escrow.db"
    env_se = os.environ.copy()
    env_se["DATABASE_URL"] = f"sqlite:///{seed_esc_db.as_posix()}"
    assert_eq(subprocess.run([sys.executable, "seed.py"], cwd=str(YUVORA_DIR), env=env_se, capture_output=True, text=True).returncode, 0)
    assert_eq(subprocess.run([sys.executable, "seed.py"], cwd=str(YUVORA_DIR), env=env_se, capture_output=True, text=True).returncode, 0)
    conn = sqlite3.connect(str(seed_esc_db))
    assert conn.execute("SELECT COUNT(*) FROM payments WHERE payment_type='escrow'").fetchone()[0] >= 5
    assert conn.execute("SELECT COUNT(*) FROM disputes WHERE status='open'").fetchone()[0] >= 1
    assert conn.execute("SELECT COUNT(*) FROM disputes WHERE status='resolved_student'").fetchone()[0] >= 1
    conn.close()

    # 19h. UI & Legal copy hygiene: 83.3% / 16.7% escrow copy, ZERO stale non-escrow / direct-off-platform contradictions
    stale_phrases = (
        "non-escrow",
        "does not act as an escrow",
        "direct off-platform",
        "directly off-platform",
        "does not hold task payments",
    )
    for label, client, path in (
        ("home", anon_c, "/"),
        ("about", anon_c, "/about"),
        ("payments", biz_c, "/payments"),
        ("post-task", biz_c, "/post-task"),
        ("pay", biz_c, f"/tasks/{t_otp}/pay"),
        ("task-view", biz_c, f"/tasks/{t_otp}/view"),
        ("terms", anon_c, "/terms"),
        ("refunds", anon_c, "/refunds"),
        ("privacy", anon_c, "/privacy"),
        ("contact", anon_c, "/contact"),
    ):
        r_pg = client.get(path)
        assert_eq(r_pg.status_code, 200, f"GET {path} ({label})")
        html = r_pg.text
        low = html.lower()
        assert "escrow" in low, f"Escrow copy missing on {label}"
        if label in ("post-task", "pay", "task-view", "terms", "refunds", "payments"):
            assert "83.3%" in html and "16.7%" in html, f"83.3% / 16.7% split missing on {label}"
        for stale in stale_phrases:
            assert stale not in low, f"Stale non-escrow phrase {stale!r} found on {label}!"


if __name__ == "__main__":
    try:
        for fn in (
            test_database_url_normalization,
            test_existing_db_migration,
            test_finder_fee_and_signature_helpers,
            test_full_end_to_end_flows,
            test_group_8_location_matching,
            test_group_9_public_leaderboard,
            test_group_10_password_strength,
            test_group_11_motion_and_party_isolation,
            test_group_12_direct_student_upi_qr_and_cash_fallback,
            test_group_13_seed_and_demo_data,
            test_group_14_qa_polish,
            test_group_15_pre_deploy_hardening,
            test_group_16_legal_and_consent,
            test_group_17_restructuring_and_optimizations,
            test_group_18_skim_rate_ai_and_responsive,
            test_group_19_escrow_route_disputes,
        ):
            ratelimit.limiter.clear()
            leaderboard_svc.invalidate_leaderboard_cache()
            fn()
        print("\nALL 19 VERIFICATION GROUPS PASSED!")
    finally:
        database.engine.dispose()
        shutil.rmtree(TMP_DIR, ignore_errors=True)
