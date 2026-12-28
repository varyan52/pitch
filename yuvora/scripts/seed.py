"""Idempotent seed script for Yuvora demo and pilot environments.

Creates a rich, geo-clustered dataset across India's Tier-2/3 college towns and Pune
(23 students, 12 businesses, 28 tasks across every lifecycle stage) while safely
reusing any existing admin user without overwriting credentials or colliding on ADM-001.

    python scripts/seed.py
"""

import hashlib
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app.core.database import SessionLocal, ensure_schema
from app.core.models import (
    AdminAuditLog,
    AdminProfile,
    Application,
    BusinessProfile,
    Dispute,
    Notification,
    Payment,
    StudentProfile,
    Submission,
    Task,
    TaskOTP,
    User,
)
from app.core.security import hash_password
from app.routers.actions import hash_otp
from sqlalchemy import select

DEMO_UPI_HANDLE = "aryan.vishrut@okhdfcbank"


def _dev_hash(password: str) -> str:
    # Legacy helper kept for backwards compatibility
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def get_or_create_user(
    db,
    role: str,
    name: str,
    email: str,
    password: str = "demo1234",
    terms_accepted_at: datetime | None = None,
):
    user = db.scalar(select(User).where(User.email == email))
    if user:
        return user

    user = User(
        role=role,
        name=name,
        email=email,
        password_hash=hash_password(password),
        terms_accepted_at=terms_accepted_at or datetime.now(UTC).replace(tzinfo=None),
    )
    db.add(user)
    db.flush()
    return user


def _task_desc(
    summary: str,
    deliverables: str,
    skills: str,
    deadline_days: int,
    work_mode: str,
    category: str,
) -> str:
    deadline = date.today() + timedelta(days=deadline_days)
    return (
        f"{summary}\n\n"
        f"Deliverables: {deliverables}\n"
        f"Skills: {skills}\n"
        f"Deadline: {deadline}\n"
        f"Work mode: {work_mode}\n"
        f"Category: {category}"
    )


def _get_or_create_task(db, business_id: int, title: str, **fields) -> tuple[Task, bool]:
    existing = db.scalar(
        select(Task).where(Task.business_id == business_id, Task.title == title)
    )
    if existing:
        return existing, False
    task = Task(business_id=business_id, title=title, **fields)
    db.add(task)
    db.flush()
    return task, True


def _ensure_application(db, task_id: int, student_id: int, pitch: str, status: str) -> bool:
    existing = db.scalar(
        select(Application).where(
            Application.task_id == task_id,
            Application.student_id == student_id,
        )
    )
    if existing:
        return False
    db.add(Application(task_id=task_id, student_id=student_id, pitch=pitch, status=status))
    return True


def _ensure_submission(
    db, task_id: int, student_id: int, version: int, notes: str, status: str, feedback: str | None = None
) -> bool:
    existing = db.scalar(
        select(Submission).where(
            Submission.task_id == task_id,
            Submission.student_id == student_id,
            Submission.version == version,
        )
    )
    if existing:
        return False
    db.add(
        Submission(
            task_id=task_id,
            student_id=student_id,
            version=version,
            submission_url=None,
            notes=notes,
            status=status,
            feedback=feedback,
        )
    )
    return True


def _ensure_payment(
    db,
    task_id: int,
    payer_id: int,
    budget_paise: int,
    order_id: str,
    payment_id: str | None,
    status: str,
    *,
    escrow_status: str = "held",
    escrow_rail: str = "simulated_route",
    escrow_held_at: datetime | None = None,
    escrow_released_at: datetime | None = None,
    fee_percent: float = 16.7,
) -> Payment:
    fee_paise = min(budget_paise, max(100, int(round(budget_paise * fee_percent / 100.0))))
    payout_paise = max(0, budget_paise - fee_paise)
    fee_pct_int = int(round(fee_percent))

    existing = db.scalar(select(Payment).where(Payment.razorpay_order_id == order_id))
    if not existing and payment_id:
        existing = db.scalar(select(Payment).where(Payment.razorpay_payment_id == payment_id))
    if existing:
        # Cleanly upgrade legacy finder_fee seed rows to escrow metadata without duplicating
        if existing.payment_type == "finder_fee" or existing.escrow_status == "none":
            existing.payment_type = "escrow"
            existing.amount_paise = budget_paise
            existing.task_budget_paise = budget_paise
            existing.fee_percent = fee_pct_int
            existing.platform_fee_paise = fee_paise
            existing.student_payout_paise = payout_paise
            existing.escrow_status = escrow_status
            existing.escrow_rail = escrow_rail
            if escrow_held_at and existing.escrow_held_at is None:
                existing.escrow_held_at = escrow_held_at
            if escrow_released_at and existing.escrow_released_at is None:
                existing.escrow_released_at = escrow_released_at
            db.flush()
        return existing

    row = Payment(
        task_id=task_id,
        payer_id=payer_id,
        amount_paise=budget_paise,
        currency="INR",
        payment_type="escrow",
        task_budget_paise=budget_paise,
        fee_percent=fee_pct_int,
        platform_fee_paise=fee_paise,
        student_payout_paise=payout_paise,
        escrow_status=escrow_status,
        escrow_rail=escrow_rail,
        escrow_held_at=escrow_held_at,
        escrow_released_at=escrow_released_at,
        razorpay_order_id=order_id,
        razorpay_payment_id=payment_id,
        status=status,
    )
    db.add(row)
    db.flush()
    return row


def _ensure_dispute(
    db,
    *,
    task_id: int,
    payment_id: int | None,
    opened_by_id: int,
    opened_by_role: str,
    reason_category: str,
    description: str,
    status: str = "open",
    evidence_url: str | None = None,
    resolution_notes: str | None = None,
    resolved_by_admin_id: int | None = None,
    resolved_at: datetime | None = None,
) -> bool:
    existing = db.scalar(
        select(Dispute.id).where(
            Dispute.task_id == task_id,
            Dispute.opened_by_id == opened_by_id,
            Dispute.reason_category == reason_category,
        )
    )
    if existing:
        return False
    db.add(
        Dispute(
            task_id=task_id,
            payment_id=payment_id,
            opened_by_id=opened_by_id,
            opened_by_role=opened_by_role,
            reason_category=reason_category,
            description=description,
            evidence_url=evidence_url,
            status=status,
            resolution_notes=resolution_notes,
            resolved_by_admin_id=resolved_by_admin_id,
            resolved_at=resolved_at,
        )
    )
    return True


def _ensure_active_otp(db, task_id: int, student_id: int, code: str, expires_at: datetime) -> bool:
    expected_hash = hash_otp(task_id, student_id, code)
    existing = db.scalar(
        select(TaskOTP).where(
            TaskOTP.task_id == task_id,
            TaskOTP.student_id == student_id,
            TaskOTP.is_active.is_(True),
        )
    )
    if existing:
        if existing.otp_hash != expected_hash and existing.verified_at is None:
            existing.otp_hash = expected_hash
        return False
    db.add(
        TaskOTP(
            task_id=task_id,
            student_id=student_id,
            otp_hash=expected_hash,
            expires_at=expires_at,
            attempts=0,
            is_active=True,
        )
    )
    return True


def _ensure_audit_log(db, admin_id: int, action: str, target_type: str, target_id: int) -> bool:
    existing = db.scalar(
        select(AdminAuditLog.id).where(
            AdminAuditLog.admin_id == admin_id,
            AdminAuditLog.action == action,
            AdminAuditLog.target_type == target_type,
            AdminAuditLog.target_id == target_id,
        )
    )
    if existing:
        return False
    db.add(
        AdminAuditLog(
            admin_id=admin_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
        )
    )
    return True


def _ensure_notification(db, user_id: int, message: str) -> bool:
    existing = db.scalar(
        select(Notification.id).where(
            Notification.user_id == user_id,
            Notification.message == message,
        )
    )
    if existing:
        return False
    db.add(Notification(user_id=user_id, message=message))
    return True


def seed():
    ensure_schema()
    db = SessionLocal()
    try:
        now = datetime.now(UTC).replace(tzinfo=None)

        # 1. Admin — reuse any existing admin without creating admin@yuvora.local or touching ADM-001
        admin = db.scalar(select(User).where(User.role == "admin").order_by(User.id.asc()))
        if not admin:
            admin = get_or_create_user(
                db, "admin", "Yuvora Reviewer", "admin@yuvora.local", terms_accepted_at=now
            )
            if not db.get(AdminProfile, admin.id) and not db.scalar(
                select(AdminProfile).where(AdminProfile.admin_code == "ADM-001")
            ):
                db.add(AdminProfile(user_id=admin.id, admin_code="ADM-001", permission_level="super_admin"))

        # 2. Businesses (12 total across Tier-2/3 college towns & Pune: 10 verified, 2 pending)
        business_specs = [
            {
                "key": "chai",
                "name": "Chai & Code Cafe",
                "email": "chai@yuvora.local",
                "legal_name": "Chai and Code Hospitality LLP",
                "display_name": "Chai & Code Cafe",
                "address_line": "14 Mall Road",
                "city": "Shimla",
                "state": "Himachal Pradesh",
                "pincode": "171001",
                "lat": 31.1048,
                "lng": 77.1734,
                "gst": "02ABCDE1234F1Z5",
                "phone": "+91-9876543210",
                "status": "verified",
            },
            {
                "key": "print",
                "name": "Hillcrest Print Studio",
                "email": "print@yuvora.local",
                "legal_name": "Hillcrest Print Studio",
                "display_name": "Hillcrest Prints",
                "address_line": "88 Lower Bazaar",
                "city": "Shimla",
                "state": "Himachal Pradesh",
                "pincode": "171001",
                "lat": 31.1036,
                "lng": 77.1715,
                "gst": None,
                "phone": "+91-9876500011",
                "status": "pending",
            },
            {
                "key": "beas",
                "name": "Beas Valley Roasters",
                "email": "beas@yuvora.local",
                "legal_name": "Beas Valley Roasters Pvt Ltd",
                "display_name": "Beas Roasters",
                "address_line": "22 Seri Bazaar, Indira Market",
                "city": "Mandi",
                "state": "Himachal Pradesh",
                "pincode": "175001",
                "lat": 31.7088,
                "lng": 76.9320,
                "gst": "02AABCB4512K1Z8",
                "phone": "+91-9816204101",
                "status": "verified",
            },
            {
                "key": "shivalik",
                "name": "Shivalik Book House",
                "email": "shivalik@yuvora.local",
                "legal_name": "Shivalik Book House & Stationers",
                "display_name": "Shivalik Books",
                "address_line": "19 Gandhi Chowk, Main Market",
                "city": "Hamirpur",
                "state": "Himachal Pradesh",
                "pincode": "177001",
                "lat": 31.6862,
                "lng": 76.5213,
                "gst": "02AAECS7821M1Z2",
                "phone": "+91-9816204102",
                "status": "verified",
            },
            {
                "key": "deccan",
                "name": "Deccan Brew & Bakery",
                "email": "deccan@yuvora.local",
                "legal_name": "Deccan Brew and Bakery LLP",
                "display_name": "Deccan Brews",
                "address_line": "104 Fergusson College Road, Shivajinagar",
                "city": "Pune",
                "state": "Maharashtra",
                "pincode": "411004",
                "lat": 18.5204,
                "lng": 73.8567,
                "gst": "27AABCD8934E1Z1",
                "phone": "+91-9822305103",
                "status": "verified",
            },
            {
                "key": "sahyadri",
                "name": "Sahyadri Fitness Studio",
                "email": "sahyadri@yuvora.local",
                "legal_name": "Sahyadri Fitness Collective Pvt Ltd",
                "display_name": "Sahyadri Studio",
                "address_line": "47 Paud Road, Kothrud",
                "city": "Pune",
                "state": "Maharashtra",
                "pincode": "411038",
                "lat": 18.5074,
                "lng": 73.8077,
                "gst": "27AAECS3310P1Z9",
                "phone": "+91-9822305104",
                "status": "verified",
            },
            {
                "key": "malwa",
                "name": "Malwa Organic Mart",
                "email": "malwa@yuvora.local",
                "legal_name": "Malwa Organic Foods Pvt Ltd",
                "display_name": "Malwa Organics",
                "address_line": "18 Vijay Nagar Square, AB Road",
                "city": "Indore",
                "state": "Madhya Pradesh",
                "pincode": "452001",
                "lat": 22.7196,
                "lng": 75.8577,
                "gst": "23AABCM6409R1Z4",
                "phone": "+91-9826406105",
                "status": "verified",
            },
            {
                "key": "pinkcity",
                "name": "PinkCity Handloom Studio",
                "email": "pinkcity@yuvora.local",
                "legal_name": "PinkCity Handloom Exports LLP",
                "display_name": "PinkCity Looms",
                "address_line": "42 Mirza Ismail Road, Panch Batti",
                "city": "Jaipur",
                "state": "Rajasthan",
                "pincode": "302001",
                "lat": 26.9124,
                "lng": 75.7873,
                "gst": "08AAECP2917D1Z7",
                "phone": "+91-9829507106",
                "status": "verified",
            },
            {
                "key": "doon",
                "name": "Doon Trail Outfitters",
                "email": "doon@yuvora.local",
                "legal_name": "Doon Trail Outdoor Gear LLP",
                "display_name": "Doon Trails",
                "address_line": "35 Rajpur Road, Jakhan",
                "city": "Dehradun",
                "state": "Uttarakhand",
                "pincode": "248001",
                "lat": 30.3165,
                "lng": 78.0322,
                "gst": "05AABCD7190L1Z3",
                "phone": "+91-9837608107",
                "status": "verified",
            },
            {
                "key": "vidarbha",
                "name": "Vidarbha Tech Supplies",
                "email": "vidarbha@yuvora.local",
                "legal_name": "Vidarbha Tech Supplies Pvt Ltd",
                "display_name": "Vidarbha Tech",
                "address_line": "61 West High Court Road, Dharampeth",
                "city": "Nagpur",
                "state": "Maharashtra",
                "pincode": "440010",
                "lat": 21.1458,
                "lng": 79.0882,
                "gst": "27AABCV5528N1Z6",
                "phone": "+91-9823709108",
                "status": "verified",
            },
            {
                "key": "kovai",
                "name": "Kovai Textile Works",
                "email": "kovai@yuvora.local",
                "legal_name": "Kovai Textile Works Pvt Ltd",
                "display_name": "Kovai Looms",
                "address_line": "128 Avinashi Road, Peelamedu",
                "city": "Coimbatore",
                "state": "Tamil Nadu",
                "pincode": "641004",
                "lat": 11.0168,
                "lng": 76.9558,
                "gst": "33AABCK8041Q1Z5",
                "phone": "+91-9842810109",
                "status": "verified",
            },
            {
                "key": "coastal",
                "name": "Coastal Bean Roastery",
                "email": "coastal@yuvora.local",
                "legal_name": "Coastal Bean Coffee Roasters",
                "display_name": "Coastal Beans",
                "address_line": "9 Tiger Circle, Vidyaratna Nagar",
                "city": "Manipal",
                "state": "Karnataka",
                "pincode": "576104",
                "lat": 13.3525,
                "lng": 74.7928,
                "gst": None,
                "phone": "+91-9845911110",
                "status": "pending",
            },
        ]

        biz_users: dict[str, User] = {}
        biz_meta: dict[str, dict] = {}
        for spec in business_specs:
            u = get_or_create_user(
                db, "business", spec["name"], spec["email"], terms_accepted_at=now
            )
            biz_users[spec["key"]] = u
            biz_meta[spec["key"]] = spec
            if not db.get(BusinessProfile, u.id):
                db.add(
                    BusinessProfile(
                        user_id=u.id,
                        legal_name=spec["legal_name"],
                        display_name=spec["display_name"],
                        address_line=spec["address_line"],
                        city=spec["city"],
                        state=spec["state"],
                        pincode=spec["pincode"],
                        lat=spec["lat"],
                        lng=spec["lng"],
                        location_source="manual",
                        location_updated_at=now,
                        gst_or_reg_number=spec["gst"],
                        contact_phone=spec["phone"],
                        website_url=None,
                        verification_status=spec["status"],
                    )
                )

        # 3. Students (23 total across 8 clusters: 18 verified, 4 pending, 1 rejected; 2dp rounded coords)
        student_specs = [
            # Mandi / Hamirpur / Shimla cluster
            ("aarav", "Aarav Sharma", "aarav@yuvora.local", "NIT Hamirpur", "B.Tech CSE", 2027,
             "Canva, Figma, HTML/CSS, Copywriting", "Hamirpur", "177005", 31.71, 76.53,
             "upi", DEMO_UPI_HANDLE, "verified"),
            ("meera", "Meera Nair", "meera@yuvora.local", "HPU Shimla", "BCA", 2026,
             "Excel, Data Entry, Social Media Reels", "Shimla", "171005", 31.10, 77.17,
             "upi", DEMO_UPI_HANDLE, "verified"),
            ("rohan", "Rohan Verma", "rohan@yuvora.local", "St. Bede's College", "B.Com", 2028,
             "Bookkeeping, Flyers, Errands", "Shimla", "171002", 31.10, 77.17,
             None, None, "pending"),
            ("vishrut", "Vishrut Aryan", "aryan.vishrut@gmail.com", "IIT Mandi", "B.Tech CSE", 2027,
             "Python, FastAPI, Web Dev, Prompt Engineering", "Mandi", "175075", 31.78, 76.99,
             "upi", DEMO_UPI_HANDLE, "pending"),
            ("suhani", "Suhani Jain", "suhanijain100821@gmail.com", "IIT Mandi", "B.Tech Data Science", 2027,
             "Data Analysis, Excel, Research, Presentation Design", "Mandi", "175075", 31.78, 76.99,
             "upi", DEMO_UPI_HANDLE, "pending"),
            ("ishaan", "Ishaan Thakur", "ishaan.mandi@yuvora.local", "IIT Mandi", "B.Tech Electrical", 2026,
             "Video Editing, Reels, Figma, Photography", "Mandi", "175075", 31.78, 76.99,
             "upi", DEMO_UPI_HANDLE, "verified"),
            ("kavya", "Kavya Chauhan", "kavya.hamirpur@yuvora.local", "NIT Hamirpur", "B.Arch", 2027,
             "Poster Design, Canva, Print Layout, Illustration", "Hamirpur", "177005", 31.71, 76.53,
             "cash", None, "verified"),
            # Pune cluster
            ("ananya", "Ananya Deshmukh", "ananya.pune@yuvora.local", "COEP Pune", "B.Tech Computer Engineering", 2026,
             "Figma, Canva, Copywriting, Instagram Strategy", "Pune", "411005", 18.53, 73.86,
             "upi", DEMO_UPI_HANDLE, "verified"),
            ("siddharth", "Siddharth Kulkarni", "siddharth.pune@yuvora.local", "VIT Pune", "B.Tech IT", 2027,
             "Excel, Python, Data Entry, Automation", "Pune", "411037", 18.46, 73.87,
             "upi", DEMO_UPI_HANDLE, "verified"),
            ("tanvi", "Tanvi Joshi", "tanvi.pune@yuvora.local", "Symbiosis Pune", "BBA Marketing", 2026,
             "Social Media, Reels, Event Operations, Outreach", "Pune", "411004", 18.52, 73.83,
             "cash", None, "verified"),
            ("omkar", "Omkar Patil", "omkar.pune@yuvora.local", "COEP Pune", "B.Tech Mechanical", 2028,
             "Research, Inventory Audits, PowerPoint", "Pune", "411005", 18.53, 73.86,
             None, None, "pending"),
            # Indore cluster
            ("diya", "Diya Agrawal", "diya.indore@yuvora.local", "IIT Indore", "B.Tech CSE", 2026,
             "Prompt Writing, AI Workflows, Python, Excel", "Indore", "453552", 22.52, 75.92,
             "upi", DEMO_UPI_HANDLE, "verified"),
            ("harsh", "Harshvardhan Tiwari", "harsh.indore@yuvora.local", "SGSITS Indore", "B.Tech ECE", 2027,
             "Business Operations, Excel, Vendor Follow-up", "Indore", "452003", 22.72, 75.87,
             None, None, "verified"),
            # Jaipur cluster
            ("priya", "Priya Shekhawat", "priya.jaipur@yuvora.local", "MNIT Jaipur", "B.Tech Civil", 2026,
             "Catalog Writing, Canva, Presentation Design", "Jaipur", "302017", 26.86, 75.81,
             "upi", DEMO_UPI_HANDLE, "verified"),
            ("kunal", "Kunal Rathore", "kunal.jaipur@yuvora.local", "MNIT Jaipur", "MBA", 2027,
             "Market Research, Competitor Audits, Pitch Decks", "Jaipur", "302017", 26.86, 75.81,
             "cash", None, "verified"),
            # Dehradun cluster
            ("naina", "Naina Rawat", "naina.dehradun@yuvora.local", "UPES Dehradun", "B.Des Communication", 2026,
             "Graphic Design, Posters, Brand Kits, Figma", "Dehradun", "248007", 30.40, 77.97,
             "upi", DEMO_UPI_HANDLE, "verified"),
            ("aditya", "Aditya Bisht", "aditya.dehradun@yuvora.local", "Graphic Era University", "B.Tech CSE", 2027,
             "Video Editing, Reels, Content Writing, SEO", "Dehradun", "248002", 30.27, 77.99,
             "upi", DEMO_UPI_HANDLE, "verified"),
            # Nagpur cluster
            ("sneha", "Sneha Deshpande", "sneha.nagpur@yuvora.local", "VNIT Nagpur", "B.Tech CSE", 2026,
             "Excel, Data Cleanup, Prompt Writing, Documentation", "Nagpur", "440010", 21.12, 79.05,
             "upi", DEMO_UPI_HANDLE, "verified"),
            ("pranav", "Pranav Meshram", "pranav.nagpur@yuvora.local", "VNIT Nagpur", "B.Tech Chemical", 2028,
             "Field Surveys, Data Entry, Event Support", "Nagpur", "440010", 21.12, 79.05,
             None, None, "rejected"),
            # Coimbatore cluster
            ("karthik", "Karthik Subramanian", "karthik.kovai@yuvora.local", "PSG Tech Coimbatore", "B.E. CSE", 2026,
             "Pitch Decks, Research, Excel Dashboards, Copywriting", "Coimbatore", "641004", 11.02, 77.00,
             "upi", DEMO_UPI_HANDLE, "verified"),
            ("lakshmi", "Lakshmi Narayanan", "lakshmi.kovai@yuvora.local", "PSG Tech Coimbatore", "B.Sc Visual Comm", 2027,
             "Graphic Design, Instagram Reels, Product Styling", "Coimbatore", "641004", 11.02, 77.00,
             None, None, "verified"),
            # Manipal cluster
            ("riya", "Riya Shetty", "riya.manipal@yuvora.local", "MIT Manipal", "B.Tech Data Science", 2026,
             "Analytics, Excel, Research, AI Assistance", "Manipal", "576104", 13.35, 74.79,
             "upi", DEMO_UPI_HANDLE, "verified"),
            ("vikram", "Vikram Pai", "vikram.manipal@yuvora.local", "MIT Manipal", "B.Tech Media Tech", 2027,
             "Video Editing, Reels, Audio Cleanup, Canva", "Manipal", "576104", 13.35, 74.79,
             "upi", DEMO_UPI_HANDLE, "verified"),
        ]

        stu_users: dict[str, User] = {}
        for (
            key, name, email, college, degree, grad_year, skills,
            city, pincode, lat, lng, pay_method, pay_handle, ver_status,
        ) in student_specs:
            u = get_or_create_user(db, "student", name, email, terms_accepted_at=now)
            stu_users[key] = u
            if not db.get(StudentProfile, u.id):
                db.add(
                    StudentProfile(
                        user_id=u.id,
                        college_name=college,
                        degree_or_stream=degree,
                        graduation_year=grad_year,
                        skills_text=skills,
                        portfolio_url=None,
                        id_proof_url=f"private://ids/{key}.pdf",
                        preferred_payment_method=pay_method,
                        payment_handle=pay_handle,
                        city=city,
                        pincode=pincode,
                        lat=lat,
                        lng=lng,
                        location_source="campus",
                        location_updated_at=now,
                        verification_status=ver_status,
                        verified_by_admin_id=admin.id if ver_status == "verified" else None,
                        verified_at=now if ver_status == "verified" else None,
                    )
                )

        db.flush()

        # 4. Tasks (28 tasks across all clusters & lifecycle stages; idempotent by (business_id, title))
        task_specs = [
            # --- Original 5 Shimla tasks (titles preserved for seamless upgrade) ---
            {
                "key": "shimla_open",
                "biz": "chai",
                "title": "Design a 1-page weekend menu poster",
                "description": "A4 printable PDF + Instagram story size. Warm minimalist vibe.",
                "budget_paise": 75000,
                "status": "open",
                "lat": 31.1048,
                "lng": 77.1734,
                "location_label": "Mall Road, Shimla",
                "radius_km": 15,
            },
            {
                "key": "shimla_assigned",
                "biz": "chai",
                "title": "Clean up 120 supplier rows in Excel",
                "description": "Remove duplicates, standardize phone numbers, and sort by city.",
                "budget_paise": 50000,
                "status": "assigned",
                "lat": 31.1048,
                "lng": 77.1734,
                "location_label": "Mall Road, Shimla",
                "radius_km": 15,
            },
            {
                "key": "shimla_submitted",
                "biz": "print",
                "title": "Write 5 product blurbs for sticker packs",
                "description": "Short, punchy 2-sentence descriptions for college fest shoppers.",
                "budget_paise": 40000,
                "status": "submitted",
                "lat": 31.1036,
                "lng": 77.1715,
                "location_label": "Lower Bazaar, Shimla",
                "radius_km": 15,
            },
            {
                "key": "shimla_finalized",
                "biz": "chai",
                "title": "Create QR table-tent cards (PDF)",
                "description": "Print-ready front/back table tent linking to Wi-Fi and menu.",
                "budget_paise": 120000,
                "status": "finalized",
                "match_unlocked": True,
                "unlocked_at": now - timedelta(days=5),
                "finalized_at": now - timedelta(days=4),
                "lat": 31.1048,
                "lng": 77.1734,
                "location_label": "Mall Road, Shimla",
                "radius_km": 15,
            },
            {
                "key": "shimla_cancelled",
                "biz": "print",
                "title": "Photograph 30 old sample mugs",
                "description": "Cancelled after moving catalog online.",
                "budget_paise": 90000,
                "status": "cancelled",
                "lat": 31.1036,
                "lng": 77.1715,
                "location_label": "Lower Bazaar, Shimla",
                "radius_km": 15,
            },
            # --- Mandi & Hamirpur cluster ---
            {
                "key": "mandi_open_apps",
                "biz": "beas",
                "title": "Shoot 3 short coffee pour-over reels at cafe",
                "description": _task_desc(
                    "Capture and edit three 25-second vertical reels featuring our Himachali roast bar.",
                    "3 vertical MP4 reels with clean captions",
                    "Video Editing, Reels, Photography",
                    6, "On-site", "Video Editing",
                ),
                "budget_paise": 160000,
                "status": "open",
                "lat": 31.7088,
                "lng": 76.9320,
                "location_label": "Indira Market, Mandi",
                "radius_km": 20,
            },
            {
                "key": "mandi_open_fresh",
                "biz": "beas",
                "title": "Map 25 local homestays for wholesale coffee pitch",
                "description": _task_desc(
                    "Compile a verified sheet of boutique homestays around Mandi and Parashar road.",
                    "Structured Excel sheet with public contact details",
                    "Research, Excel",
                    8, "Hybrid", "Research",
                ),
                "budget_paise": 95000,
                "status": "open",
                "lat": 31.7088,
                "lng": 76.9320,
                "location_label": "Mandi",
                "radius_km": 25,
            },
            {
                "key": "mandi_unlocked_otp",
                "biz": "beas",
                "title": "Design kraft pouch labels for winter roast",
                "description": _task_desc(
                    "Create front and back 250g coffee pouch labels ready for local offset printing.",
                    "CMYK print-ready PDF and editable Canva/Figma link",
                    "Figma, Graphic Design, Print Layout",
                    4, "Hybrid", "Graphic Design",
                ),
                "budget_paise": 110000,
                "status": "submitted",
                "match_unlocked": True,
                "unlocked_at": now - timedelta(days=1),
                "auto_release_at": now + timedelta(hours=36),
                "lat": 31.7088,
                "lng": 76.9320,
                "location_label": "Indira Market, Mandi",
                "radius_km": 20,
            },
            {
                "key": "hamirpur_finalized",
                "biz": "shivalik",
                "title": "Digitize 400 semester textbook SKUs into inventory sheet",
                "description": _task_desc(
                    "Enter ISBN, publisher, semester tag, and shelf aisle for engineering textbooks.",
                    "Cleaned .xlsx inventory file sorted by branch",
                    "Data Entry, Excel",
                    5, "On-site", "Data Entry",
                ),
                "budget_paise": 85000,
                "status": "finalized",
                "match_unlocked": True,
                "unlocked_at": now - timedelta(days=7),
                "finalized_at": now - timedelta(days=6),
                "lat": 31.6862,
                "lng": 76.5213,
                "location_label": "Gandhi Chowk, Hamirpur",
                "radius_km": 15,
            },
            {
                "key": "hamirpur_open_fresh",
                "biz": "shivalik",
                "title": "Design exam-season discount standee banner",
                "description": _task_desc(
                    "Bold 6x2 ft roll-up standee highlighting stationery combos for NIT students.",
                    "High-resolution CMYK PDF for local flex printing",
                    "Canva, Poster Design, Graphic Design",
                    5, "Hybrid", "Graphic Design",
                ),
                "budget_paise": 70000,
                "status": "open",
                "lat": 31.6862,
                "lng": 76.5213,
                "location_label": "Hamirpur",
                "radius_km": 15,
            },
            # --- Pune cluster ---
            {
                "key": "pune_open_apps",
                "biz": "deccan",
                "title": "Plan 15 Instagram posts for monsoon bakery menu",
                "description": _task_desc(
                    "Create a 3-week visual content calendar with catchy Pune student-friendly captions.",
                    "Content calendar doc + 5 starter Canva templates",
                    "Social Media, Copywriting, Canva",
                    7, "Hybrid", "Social Media",
                ),
                "budget_paise": 130000,
                "status": "open",
                "lat": 18.5204,
                "lng": 73.8567,
                "location_label": "FC Road, Pune",
                "radius_km": 15,
            },
            {
                "key": "pune_open_fresh",
                "biz": "sahyadri",
                "title": "Run a weekend membership feedback desk at studio",
                "description": _task_desc(
                    "Collect structured 2-minute member surveys on Saturday morning and summarize trends.",
                    "Summary sheet + top 5 improvement recommendations",
                    "Business Operations, Research, Excel",
                    6, "On-site", "Business Operations",
                ),
                "budget_paise": 100000,
                "status": "open",
                "lat": 18.5074,
                "lng": 73.8077,
                "location_label": "Kothrud, Pune",
                "radius_km": 12,
            },
            {
                "key": "pune_assigned_locked",
                "biz": "sahyadri",
                "title": "Build an automated class attendance tracker in Excel",
                "description": _task_desc(
                    "Create a clean workbook with attendance percentages and renewal alerts for 200 members.",
                    "Formula-driven .xlsx template + 1-page usage guide",
                    "Excel, Python, Data Entry",
                    5, "Remote", "Data Entry",
                ),
                "budget_paise": 140000,
                "status": "assigned",
                "lat": None,
                "lng": None,
                "location_label": None,
                "radius_km": None,
            },
            {
                "key": "pune_unlocked_upi_otp",
                "biz": "deccan",
                "title": "Redesign cafe table loyalty punch-cards",
                "description": _task_desc(
                    "Modern double-sided loyalty card with stamp grid and QR code for weekend specials.",
                    "Print-ready front/back PDF with bleed marks",
                    "Figma, Canva, Graphic Design",
                    3, "On-site", "Graphic Design",
                ),
                "budget_paise": 90000,
                "status": "assigned",
                "match_unlocked": True,
                "unlocked_at": now - timedelta(hours=18),
                "lat": 18.5204,
                "lng": 73.8567,
                "location_label": "FC Road, Pune",
                "radius_km": 15,
            },
            {
                "key": "pune_unlocked_cash",
                "biz": "sahyadri",
                "title": "Audit Saturday batch check-in sheet and trainer schedule",
                "description": _task_desc(
                    "Cross-check weekend studio sign-in logs against trainer hours and highlight clashes.",
                    "Reconciled weekend operations report",
                    "Business Operations, Event Operations, Excel",
                    2, "On-site", "Business Operations",
                ),
                "budget_paise": 80000,
                "status": "submitted",
                "match_unlocked": True,
                "unlocked_at": now - timedelta(days=1),
                "lat": 18.5074,
                "lng": 73.8077,
                "location_label": "Kothrud, Pune",
                "radius_km": 12,
            },
            {
                "key": "pune_finalized_1",
                "biz": "deccan",
                "title": "Write website copy for artisanal sourdough line",
                "description": _task_desc(
                    "Crisp product stories and allergen callouts for 10 newly launched loaves.",
                    "Structured copy document for web and menu boards",
                    "Copywriting, Writing",
                    4, "Remote", "Writing",
                ),
                "budget_paise": 115000,
                "status": "finalized",
                "match_unlocked": True,
                "unlocked_at": now - timedelta(days=10),
                "finalized_at": now - timedelta(days=9),
                "lat": None,
                "lng": None,
                "location_label": None,
                "radius_km": None,
            },
            {
                "key": "pune_finalized_2",
                "biz": "deccan",
                "title": "Design campus fest pop-up stall menu board",
                "description": _task_desc(
                    "High-contrast A2 foam-board menu for our COEP cultural fest pop-up counter.",
                    "Print-ready PDF + Instagram story teaser",
                    "Figma, Graphic Design",
                    3, "On-site", "Graphic Design",
                ),
                "budget_paise": 125000,
                "status": "finalized",
                "match_unlocked": True,
                "unlocked_at": now - timedelta(days=4),
                "finalized_at": now - timedelta(days=3),
                "lat": 18.5204,
                "lng": 73.8567,
                "location_label": "FC Road, Pune",
                "radius_km": 15,
            },
            # --- Indore cluster ---
            {
                "key": "indore_open_apps",
                "biz": "malwa",
                "title": "Draft 35 WhatsApp chatbot FAQ replies for grocery orders",
                "description": _task_desc(
                    "Write clear, friendly bilingual-ready responses covering delivery slots and returns.",
                    "Categorized Q&A spreadsheet ready for WhatsApp Business",
                    "AI Assistance, Prompt Writing, Writing",
                    6, "Remote", "AI Assistance",
                ),
                "budget_paise": 105000,
                "status": "open",
                "lat": None,
                "lng": None,
                "location_label": None,
                "radius_km": None,
            },
            {
                "key": "indore_open_fresh",
                "biz": "malwa",
                "title": "Audit cold-pressed oil shelf tags across store aisles",
                "description": _task_desc(
                    "Verify MRP, batch dates, and barcode labels for 90 organic pantry SKUs on-site.",
                    "Signed-off shelf audit checklist",
                    "Business Operations, Excel",
                    5, "On-site", "Business Operations",
                ),
                "budget_paise": 75000,
                "status": "open",
                "lat": 22.7196,
                "lng": 75.8577,
                "location_label": "Vijay Nagar, Indore",
                "radius_km": 15,
            },
            {
                "key": "indore_completed",
                "biz": "malwa",
                "title": "Build weekly produce wastage summary dashboard",
                "description": _task_desc(
                    "Turn 8 weeks of store purchase CSVs into a clear category-wise wastage summary.",
                    "Interactive Excel dashboard with weekly charts",
                    "Excel, Python, Research",
                    4, "Hybrid", "Data Entry",
                ),
                "budget_paise": 150000,
                "status": "completed",
                "match_unlocked": True,
                "unlocked_at": now - timedelta(days=3),
                "lat": 22.7196,
                "lng": 75.8577,
                "location_label": "Vijay Nagar, Indore",
                "radius_km": 20,
            },
            # --- Jaipur cluster ---
            {
                "key": "jaipur_assigned_locked",
                "biz": "pinkcity",
                "title": "Create a 12-slide wholesale lookbook pitch deck",
                "description": _task_desc(
                    "Arrange our block-print cushion photos and MOQ pricing into a crisp buyer deck.",
                    "Editable PowerPoint/Canva deck + export PDF",
                    "Presentation Design, Canva, Catalog Writing",
                    7, "Hybrid", "Presentation Design",
                ),
                "budget_paise": 180000,
                "status": "assigned",
                "lat": 26.9124,
                "lng": 75.7873,
                "location_label": "MI Road, Jaipur",
                "radius_km": 15,
            },
            {
                "key": "jaipur_finalized",
                "biz": "pinkcity",
                "title": "Compare D2C courier tariffs for 6 Indian metro corridors",
                "description": _task_desc(
                    "Benchmark volumetric weights, COD fees, and pickup SLAs across 4 courier partners.",
                    "Side-by-side comparison workbook with source notes",
                    "Research, Market Research, Excel",
                    5, "Remote", "Research",
                ),
                "budget_paise": 135000,
                "status": "finalized",
                "match_unlocked": True,
                "unlocked_at": now - timedelta(days=8),
                "finalized_at": now - timedelta(days=6),
                "lat": None,
                "lng": None,
                "location_label": None,
                "radius_km": None,
            },
            # --- Dehradun cluster ---
            {
                "key": "dehradun_open_apps",
                "biz": "doon",
                "title": "Edit a 60-second Nag Tibba weekend trek recap video",
                "description": _task_desc(
                    "Cut raw GoPro clips into a punchy highlight reel with upbeat pacing and title cards.",
                    "One 1080p MP4 + one vertical 9:16 reel cut",
                    "Video Editing, Reels",
                    8, "Hybrid", "Video Editing",
                ),
                "budget_paise": 190000,
                "status": "open",
                "lat": 30.3165,
                "lng": 78.0322,
                "location_label": "Rajpur Road, Dehradun",
                "radius_km": 20,
            },
            {
                "key": "dehradun_finalized",
                "biz": "doon",
                "title": "Design trail-safety pocket cards for rental gear kits",
                "description": _task_desc(
                    "Illustrated A6 checklist card tucked into every rented tent and sleeping bag.",
                    "Print-ready front/back PDF + icon sheet",
                    "Graphic Design, Figma, Posters",
                    4, "On-site", "Graphic Design",
                ),
                "budget_paise": 95000,
                "status": "finalized",
                "match_unlocked": True,
                "unlocked_at": now - timedelta(days=6),
                "finalized_at": now - timedelta(days=5),
                "lat": 30.3165,
                "lng": 78.0322,
                "location_label": "Rajpur Road, Dehradun",
                "radius_km": 20,
            },
            # --- Nagpur cluster ---
            {
                "key": "nagpur_open_fresh",
                "biz": "vidarbha",
                "title": "Compile 40 engineering college lab coordinator contacts",
                "description": _task_desc(
                    "Build a public outreach directory of electronics lab departments across Vidarbha.",
                    "Verified Excel outreach tracker",
                    "Marketing, Research, Excel",
                    9, "Remote", "Marketing",
                ),
                "budget_paise": 110000,
                "status": "open",
                "lat": None,
                "lng": None,
                "location_label": None,
                "radius_km": None,
            },
            {
                "key": "nagpur_assigned_locked",
                "biz": "vidarbha",
                "title": "Standardize 250 electronic component spec sheets",
                "description": _task_desc(
                    "Normalize voltage ratings, SKU codes, and HSN tags across our B2B price list.",
                    "Cleaned CSV and formatted PDF catalog sheet",
                    "Data Entry, Excel, Documentation",
                    5, "Hybrid", "Data Entry",
                ),
                "budget_paise": 120000,
                "status": "assigned",
                "lat": 21.1458,
                "lng": 79.0882,
                "location_label": "Dharampeth, Nagpur",
                "radius_km": 15,
            },
            # --- Coimbatore cluster ---
            {
                "key": "kovai_open_apps",
                "biz": "kovai",
                "title": "Design 6 festive cotton kurta social carousel posts",
                "description": _task_desc(
                    "Clean editorial carousel graphics highlighting handloom weave details and care tips.",
                    "6 multi-slide PNG sets + editable Canva links",
                    "Graphic Design, Social Media, Canva",
                    6, "Hybrid", "Graphic Design",
                ),
                "budget_paise": 140000,
                "status": "open",
                "lat": 11.0168,
                "lng": 76.9558,
                "location_label": "Peelamedu, Coimbatore",
                "radius_km": 15,
            },
            {
                "key": "kovai_finalized",
                "biz": "kovai",
                "title": "Prepare export buyer presentation for organic cotton line",
                "description": _task_desc(
                    "14-slide presentation summarizing mill certifications, lead times, and weave specs.",
                    "Editable slide deck + executive PDF",
                    "Presentation Design, Research, Copywriting",
                    5, "Remote", "Presentation Design",
                ),
                "budget_paise": 175000,
                "status": "finalized",
                "match_unlocked": True,
                "unlocked_at": now - timedelta(days=9),
                "finalized_at": now - timedelta(days=7),
                "lat": None,
                "lng": None,
                "location_label": None,
                "radius_km": None,
            },
            # --- Manipal cluster ---
            {
                "key": "manipal_open_fresh",
                "biz": "coastal",
                "title": "Produce 2 cold-brew launch reels around Tiger Circle",
                "description": _task_desc(
                    "Film quick student taste-test clips and edit two crisp 20-second launch reels.",
                    "2 vertical MP4 reels with captions and music pacing",
                    "Video Editing, Reels, Canva",
                    7, "On-site", "Video Editing",
                ),
                "budget_paise": 130000,
                "status": "open",
                "lat": 13.3525,
                "lng": 74.7928,
                "location_label": "Tiger Circle, Manipal",
                "radius_km": 10,
            },
            {
                "key": "manipal_completed",
                "biz": "coastal",
                "title": "Analyze 60 days of cafe POS sales for combo pricing",
                "description": _task_desc(
                    "Identify peak student hours and top pastry-coffee pairings from exported POS logs.",
                    "Insights workbook + 1-page pricing recommendation",
                    "Analytics, Excel, Research",
                    4, "Hybrid", "Research",
                ),
                "budget_paise": 145000,
                "status": "completed",
                "match_unlocked": True,
                "unlocked_at": now - timedelta(days=2),
                "lat": 13.3525,
                "lng": 74.7928,
                "location_label": "Tiger Circle, Manipal",
                "radius_km": 10,
            },
        ]

        tasks: dict[str, Task] = {}
        new_task_count = 0
        for spec in task_specs:
            task, created = _get_or_create_task(
                db,
                business_id=biz_users[spec["biz"]].id,
                title=spec["title"],
                description=spec["description"],
                budget_paise=spec["budget_paise"],
                status=spec["status"],
                match_unlocked=spec.get("match_unlocked", False),
                unlocked_at=spec.get("unlocked_at"),
                finalized_at=spec.get("finalized_at"),
                auto_release_at=spec.get("auto_release_at"),
                lat=spec.get("lat"),
                lng=spec.get("lng"),
                location_label=spec.get("location_label"),
                radius_km=spec.get("radius_km"),
            )
            if (
                not created
                and spec.get("auto_release_at") is not None
                and task.status == "submitted"
                and task.match_unlocked
                and task.auto_release_at is None
            ):
                task.auto_release_at = spec["auto_release_at"]
            tasks[spec["key"]] = task
            if created:
                new_task_count += 1

        # 5. Applications (natural key: (task_id, student_id))
        app_specs = [
            # Original Shimla tasks
            ("shimla_open", "aarav", "Can deliver both A4 and story size tonight.", "applied"),
            ("shimla_open", "rohan", "Happy to help with drafts!", "applied"),
            ("shimla_open", "meera", "I can also format matching Instagram carousel slices.", "applied"),
            ("shimla_assigned", "meera", "I work with Excel daily, done in 3 hours.", "accepted"),
            ("shimla_submitted", "aarav", "I write crisp ad copy for campus clubs.", "accepted"),
            ("shimla_finalized", "aarav", "Print-ready CMYK PDF included.", "accepted"),
            # Mandi & Hamirpur
            ("mandi_open_apps", "ishaan", "I shoot campus reels with a gimbal and can visit Indira Market tomorrow.", "applied"),
            ("mandi_open_apps", "aarav", "Can handle color grading and crisp subtitle styling.", "applied"),
            ("mandi_open_apps", "kavya", "Experienced with café visual branding and storyboarding.", "applied"),
            ("mandi_unlocked_otp", "ishaan", "I have designed print packaging for IIT Mandi fests before.", "accepted"),
            ("mandi_unlocked_otp", "kavya", "Happy to assist with die-cut layout alternatives.", "rejected"),
            ("hamirpur_finalized", "aarav", "Based at NIT Hamirpur — can complete the on-site SKU entry this weekend.", "accepted"),
            # Pune
            ("pune_open_apps", "ananya", "Run COEP club Instagram handles and can share a full 15-post plan.", "applied"),
            ("pune_open_apps", "tanvi", "Marketing major at Symbiosis right next to FC Road — ready to start.", "applied"),
            ("pune_open_apps", "siddharth", "Can automate scheduling and analytics tracking alongside captions.", "applied"),
            ("pune_assigned_locked", "siddharth", "Built automated Excel trackers with conditional alerts for VIT clubs.", "accepted"),
            ("pune_unlocked_upi_otp", "ananya", "Walkable from COEP — can deliver print-ready loyalty cards in 24 hours.", "accepted"),
            ("pune_unlocked_cash", "tanvi", "Available on-site in Kothrud this Saturday to reconcile studio check-ins.", "accepted"),
            ("pune_finalized_1", "ananya", "Food copywriting is my niche — crisp menu descriptions guaranteed.", "accepted"),
            ("pune_finalized_2", "ananya", "Designed our fest stall signages in Figma; print-ready PDF included.", "accepted"),
            # Indore
            ("indore_open_apps", "diya", "Designed WhatsApp support prompt flows for campus projects at IIT Indore.", "applied"),
            ("indore_open_apps", "harsh", "Familiar with local grocery delivery FAQs and clean response templates.", "applied"),
            ("indore_completed", "diya", "Can automate weekly wastage charts cleanly in Excel and Python.", "accepted"),
            # Jaipur
            ("jaipur_assigned_locked", "priya", "Created lookbook pitch decks for Jaipur craft collectives before.", "accepted"),
            ("jaipur_assigned_locked", "kunal", "Can add pricing margin tables to the buyer deck.", "rejected"),
            ("jaipur_finalized", "kunal", "MBA student at MNIT Jaipur — strong on logistics benchmarking.", "accepted"),
            # Dehradun
            ("dehradun_open_apps", "aditya", "Edit travel reels regularly for Dehradun trekking clubs.", "applied"),
            ("dehradun_open_apps", "naina", "Can design clean motion title cards and color-grade footage.", "applied"),
            ("dehradun_finalized", "naina", "Communication design student at UPES — love outdoor safety graphics.", "accepted"),
            # Nagpur
            ("nagpur_assigned_locked", "sneha", "Detail-oriented with technical component sheets and HSN formatting.", "accepted"),
            # Coimbatore
            ("kovai_open_apps", "lakshmi", "Visual Comm student at PSG Tech right on Avinashi Road.", "applied"),
            ("kovai_open_apps", "karthik", "Can pair strong product copy with clean carousel layouts.", "applied"),
            ("kovai_finalized", "karthik", "Prepared export pitch decks and textile research briefs at PSG Tech.", "accepted"),
            # Manipal
            ("manipal_completed", "riya", "Data Science student at MIT Manipal — happy to analyze POS CSVs.", "accepted"),
            ("manipal_completed", "vikram", "Can help visualize the combo pricing slides too.", "rejected"),
        ]
        for task_key, stu_key, pitch, status in app_specs:
            _ensure_application(db, tasks[task_key].id, stu_users[stu_key].id, pitch, status)

        # 6. Submissions (natural key: (task_id, student_id, version); no placeholder URLs)
        sub_specs = [
            ("shimla_submitted", "aarav", 1,
             "First draft with 5 playful college-fest product blurbs ready for review.",
             "changes_requested", "Make lines even shorter for sticker backs."),
            ("shimla_submitted", "aarav", 2,
             "Shortened all 5 blurbs to punchy 2-sentence lines per feedback.",
             "draft", None),
            ("shimla_finalized", "aarav", 1,
             "CMYK print-ready front/back QR table-tent PDF handed over to store team.",
             "accepted", None),
            ("mandi_unlocked_otp", "ishaan", 1,
             "Uploaded CMYK front/back 250g winter roast pouch labels with 3mm bleed and barcode zone.",
             "draft", None),
            ("hamirpur_finalized", "aarav", 1,
             "Completed 400 textbook SKUs with ISBN, branch tags, and aisle codes verified at store.",
             "accepted", None),
            ("pune_unlocked_cash", "tanvi", 1,
             "Reconciled Saturday morning check-in log across 4 batches; flagged 2 overlapping trainer slots.",
             "draft", None),
            ("pune_finalized_1", "ananya", 1,
             "Delivered crisp sourdough menu copy with allergen notes for all 10 loaves.",
             "accepted", None),
            ("pune_finalized_2", "ananya", 1,
             "Handed over A2 foam-board print PDF and Instagram story teaser for COEP fest pop-up.",
             "accepted", None),
            ("indore_completed", "diya", 1,
             "Delivered 8-week produce wastage workbook with automated category pivot charts.",
             "accepted", None),
            ("jaipur_finalized", "kunal", 1,
             "Completed 4-courier tariff comparison across 6 metro corridors with COD fee breakdowns.",
             "accepted", None),
            ("dehradun_finalized", "naina", 1,
             "Handed over illustrated A6 Nag Tibba trail-safety pocket card PDFs ready for duplex print.",
             "accepted", None),
            ("kovai_finalized", "karthik", 1,
             "Delivered 14-slide organic cotton buyer presentation covering certifications and MOQs.",
             "accepted", None),
            ("manipal_completed", "riya", 1,
             "Delivered 60-day POS peak-hour analysis and top 5 student combo pricing recommendations.",
             "accepted", None),
        ]
        for task_key, stu_key, version, notes, status, feedback in sub_specs:
            _ensure_submission(
                db, tasks[task_key].id, stu_users[stu_key].id, version, notes, status, feedback
            )

        # 7. Escrow Payments (100% upfront gross budget: 83.3% student / 16.7% platform)
        payment_specs = [
            # Preserve original order_demo_0001 / pay_demo_0001 on shimla_finalized
            ("shimla_finalized", "chai", "order_demo_0001", "pay_demo_0001", "paid",
             "released", "simulated_route", now - timedelta(days=5), now - timedelta(days=4)),
            ("mandi_unlocked_otp", "beas", "order_seed_0002", "pay_seed_0002", "paid",
             "held", "simulated_route", now - timedelta(days=1), None),
            ("hamirpur_finalized", "shivalik", "order_seed_0003", "pay_seed_0003", "paid",
             "released", "simulated_route", now - timedelta(days=7), now - timedelta(days=6)),
            ("pune_unlocked_upi_otp", "deccan", "order_seed_0004", "pay_seed_0004", "paid",
             "held", "simulated_route", now - timedelta(hours=18), None),
            # Disputed active unlocked task (freezes escrow pending admin resolution)
            ("pune_unlocked_cash", "sahyadri", "order_seed_0005", "pay_seed_0005", "paid",
             "disputed", "simulated_route", now - timedelta(days=1), None),
            ("pune_finalized_1", "deccan", "order_seed_0006", "pay_seed_0006", "paid",
             "released", "simulated_route", now - timedelta(days=10), now - timedelta(days=9)),
            ("pune_finalized_2", "deccan", "order_seed_0007", "pay_seed_0007", "paid",
             "released", "simulated_route", now - timedelta(days=4), now - timedelta(days=3)),
            ("indore_completed", "malwa", "order_seed_0008", "pay_seed_0008", "paid",
             "held", "simulated_route", now - timedelta(days=3), None),
            ("jaipur_finalized", "pinkcity", "order_seed_0009", "pay_seed_0009", "paid",
             "released", "simulated_route", now - timedelta(days=8), now - timedelta(days=6)),
            ("dehradun_finalized", "doon", "order_seed_0010", "pay_seed_0010", "paid",
             "released", "simulated_route", now - timedelta(days=6), now - timedelta(days=5)),
            ("kovai_finalized", "kovai", "order_seed_0011", "pay_seed_0011", "paid",
             "released", "simulated_route", now - timedelta(days=9), now - timedelta(days=7)),
            ("manipal_completed", "coastal", "order_seed_0012", "pay_seed_0012", "paid",
             "held", "simulated_route", now - timedelta(days=2), None),
            # Pending Razorpay checkout order (status='created') & pending UPI UTR review (status='review')
            ("pune_assigned_locked", "sahyadri", "order_seed_0013", None, "created",
             "pending_funding", "simulated_route", None, None),
            ("shimla_submitted", "print", "upi_seed_review_01", "419820345612", "review",
             "pending_funding", "upi_escrow", None, None),
        ]
        payments_by_task: dict[str, Payment] = {}
        for (
            task_key, biz_key, order_id, payment_id, status,
            escrow_status, escrow_rail, held_at, released_at,
        ) in payment_specs:
            task = tasks[task_key]
            payments_by_task[task_key] = _ensure_payment(
                db,
                task.id,
                biz_users[biz_key].id,
                task.budget_paise,
                order_id,
                payment_id,
                status,
                escrow_status=escrow_status,
                escrow_rail=escrow_rail,
                escrow_held_at=held_at,
                escrow_released_at=released_at,
            )

        # 7b. Disputes (1 open dispute freezing escrow + 1 historical resolved_student dispute)
        _ensure_dispute(
            db,
            task_id=tasks["pune_unlocked_cash"].id,
            payment_id=payments_by_task["pune_unlocked_cash"].id,
            opened_by_id=biz_users["sahyadri"].id,
            opened_by_role="business",
            reason_category="quality_mismatch",
            description=(
                "Weekend check-in sheet is missing the Sunday morning yoga batch entries "
                "and trainer sign-off totals; requesting admin review before escrow release."
            ),
            status="open",
        )
        _ensure_dispute(
            db,
            task_id=tasks["hamirpur_finalized"].id,
            payment_id=payments_by_task["hamirpur_finalized"].id,
            opened_by_id=stu_users["aarav"].id,
            opened_by_role="student",
            reason_category="business_ghosting",
            description=(
                "Completed all 400 semester textbook SKUs on-site and submitted the verified sheet, "
                "waiting over 48 hours without store sign-off."
            ),
            status="resolved_student",
            resolution_notes=(
                "Verified completed 400-SKU workbook against store inventory; released 83.3% escrow payout to student."
            ),
            resolved_by_admin_id=admin.id,
            resolved_at=now - timedelta(days=6),
        )

        # 8. Active TaskOTPs on unlocked in-progress tasks (ready for on-site OTP finalization demo)
        otp_expiry = now + timedelta(hours=24)
        _ensure_active_otp(db, tasks["pune_unlocked_upi_otp"].id, stu_users["ananya"].id, "482913", otp_expiry)
        _ensure_active_otp(db, tasks["mandi_unlocked_otp"].id, stu_users["ishaan"].id, "739154", otp_expiry)

        # 9. Audit logs & Notifications (using resolved admin.id — never hardcoded)
        audit_specs = [
            ("student_verified", "student_profile", stu_users["aarav"].id),
            ("student_verified", "student_profile", stu_users["ananya"].id),
            ("student_verified", "student_profile", stu_users["ishaan"].id),
            ("student_verified", "student_profile", stu_users["karthik"].id),
            ("student_rejected", "student_profile", stu_users["pranav"].id),
            ("business_verified", "business_profile", biz_users["deccan"].id),
            ("business_verified", "business_profile", biz_users["beas"].id),
        ]
        for action, target_type, target_id in audit_specs:
            _ensure_audit_log(db, admin.id, action, target_type, target_id)

        notif_specs = [
            (biz_users["chai"].id, "New application on 'Design a 1-page weekend menu poster'"),
            (stu_users["aarav"].id, "Submission v1 marked: accepted"),
            (biz_users["deccan"].id, "Escrow funded for 'Redesign cafe table loyalty punch-cards' — funds release upon verified completion OTP or approval."),
            (stu_users["ananya"].id, "Escrow locked for 'Redesign cafe table loyalty punch-cards' (83.3% secured for you). Share completion OTP once work is handed over."),
            (biz_users["beas"].id, "Submission v1 received on 'Design kraft pouch labels for winter roast' — review within 48h before escrow auto-releases."),
            (stu_users["ishaan"].id, "Escrow locked for 'Design kraft pouch labels for winter roast' — 48h anti-ghosting timer and OTP are active."),
            (admin.id, "Open escrow dispute on 'Audit Saturday batch check-in sheet and trainer schedule' — funds frozen pending review."),
            (admin.id, "Check a UPI escrow deposit for 'Write 5 product blurbs for sticker packs'"),
        ]
        for uid, msg in notif_specs:
            _ensure_notification(db, uid, msg)

        db.commit()
        if new_task_count:
            print(
                f"Seeded Yuvora demo data successfully "
                f"({len(biz_users)} businesses, {len(stu_users)} students, {len(tasks)} tasks; "
                f"{new_task_count} new tasks added)."
            )
        else:
            print("Database already seeded. Nothing duplicated.")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    seed()
