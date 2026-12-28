import hashlib
from datetime import UTC, datetime

from database import SessionLocal, ensure_schema
from models import (
    AdminAuditLog,
    AdminProfile,
    Application,
    BusinessProfile,
    Notification,
    Payment,
    StudentProfile,
    Submission,
    Task,
    User,
)
from security import hash_password
from sqlalchemy import select


def _dev_hash(password: str) -> str:
    # Step 1/3 placeholder; Step 5 swaps this to bcrypt/argon2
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

        # 2. Businesses
        biz1 = get_or_create_user(
            db, "business", "Chai & Code Cafe", "chai@yuvora.local", terms_accepted_at=now
        )
        if not db.get(BusinessProfile, biz1.id):
            db.add(
                BusinessProfile(
                    user_id=biz1.id,
                    legal_name="Chai and Code Hospitality LLP",
                    display_name="Chai & Code Cafe",
                    address_line="14 Mall Road",
                    city="Shimla",
                    state="Himachal Pradesh",
                    pincode="171001",
                    lat=31.1048,
                    lng=77.1734,
                    location_source="manual",
                    location_updated_at=now,
                    gst_or_reg_number="02ABCDE1234F1Z5",
                    contact_phone="+91-9876543210",
                    website_url=None,
                    verification_status="verified",
                )
            )

        biz2 = get_or_create_user(
            db, "business", "Hillcrest Print Studio", "print@yuvora.local", terms_accepted_at=now
        )
        if not db.get(BusinessProfile, biz2.id):
            db.add(
                BusinessProfile(
                    user_id=biz2.id,
                    legal_name="Hillcrest Print Studio",
                    display_name="Hillcrest Prints",
                    address_line="88 Lower Bazaar",
                    city="Shimla",
                    state="Himachal Pradesh",
                    pincode="171001",
                    lat=31.1036,
                    lng=77.1715,
                    location_source="manual",
                    location_updated_at=now,
                    gst_or_reg_number=None,
                    contact_phone="+91-9876500011",
                    website_url=None,
                    verification_status="pending",
                )
            )

        # 3. Students
        stu1 = get_or_create_user(
            db, "student", "Aarav Sharma", "aarav@yuvora.local", terms_accepted_at=now
        )
        if not db.get(StudentProfile, stu1.id):
            db.add(
                StudentProfile(
                    user_id=stu1.id,
                    college_name="NIT Hamirpur",
                    degree_or_stream="B.Tech CSE",
                    graduation_year=2027,
                    skills_text="Canva, Figma, HTML/CSS, Copywriting",
                    portfolio_url=None,
                    id_proof_url="private://ids/aarav.pdf",
                    preferred_payment_method="upi",
                    payment_handle="aryan.vishrut@okhdfcbank",
                    city="Hamirpur",
                    pincode="177005",
                    lat=31.71,
                    lng=76.53,
                    location_source="campus",
                    location_updated_at=now,
                    verification_status="verified",
                    verified_by_admin_id=admin.id,
                    verified_at=now,
                )
            )

        stu2 = get_or_create_user(
            db, "student", "Meera Nair", "meera@yuvora.local", terms_accepted_at=now
        )
        if not db.get(StudentProfile, stu2.id):
            db.add(
                StudentProfile(
                    user_id=stu2.id,
                    college_name="HPU Shimla",
                    degree_or_stream="BCA",
                    graduation_year=2026,
                    skills_text="Excel, Data Entry, Social Media Reels",
                    portfolio_url=None,
                    id_proof_url="private://ids/meera.pdf",
                    preferred_payment_method="upi",
                    payment_handle="aryan.vishrut@okhdfcbank",
                    city="Shimla",
                    pincode="171005",
                    lat=31.10,
                    lng=77.17,
                    location_source="campus",
                    location_updated_at=now,
                    verification_status="verified",
                    verified_by_admin_id=admin.id,
                    verified_at=now,
                )
            )

        stu3 = get_or_create_user(
            db, "student", "Rohan Verma", "rohan@yuvora.local", terms_accepted_at=now
        )
        if not db.get(StudentProfile, stu3.id):
            db.add(
                StudentProfile(
                    user_id=stu3.id,
                    college_name="St. Bede's College",
                    degree_or_stream="B.Com",
                    graduation_year=2028,
                    skills_text="Bookkeeping, Flyers, Errands",
                    portfolio_url=None,
                    id_proof_url="private://ids/rohan.pdf",
                    city="Shimla",
                    pincode="171002",
                    lat=31.10,
                    lng=77.17,
                    location_source="campus",
                    location_updated_at=now,
                    verification_status="pending",
                )
            )

        db.flush()

        # Skip tasks/downstream seed if already seeded
        existing_task = db.scalar(select(Task).limit(1))
        if existing_task:
            db.commit()
            print("Database already seeded. Nothing duplicated.")
            return

        # 4. Tasks (budget_paise: ₹100 = 10000 paise)
        t_open = Task(
            business_id=biz1.id,
            title="Design a 1-page weekend menu poster",
            description="A4 printable PDF + Instagram story size. Warm minimalist vibe.",
            budget_paise=75000,  # ₹750.00
            status="open",
            lat=31.1048,
            lng=77.1734,
            location_label="Mall Road, Shimla",
        )
        t_assigned = Task(
            business_id=biz1.id,
            title="Clean up 120 supplier rows in Excel",
            description="Remove duplicates, standardize phone numbers, and sort by city.",
            budget_paise=50000,  # ₹500.00
            status="assigned",
            lat=31.1048,
            lng=77.1734,
            location_label="Mall Road, Shimla",
        )
        t_submitted = Task(
            business_id=biz2.id,
            title="Write 5 product blurbs for sticker packs",
            description="Short, punchy 2-sentence descriptions for college fest shoppers.",
            budget_paise=40000,  # ₹400.00
            status="submitted",
            lat=31.1036,
            lng=77.1715,
            location_label="Lower Bazaar, Shimla",
        )
        t_completed = Task(
            business_id=biz1.id,
            title="Create QR table-tent cards (PDF)",
            description="Print-ready front/back table tent linking to Wi-Fi and menu.",
            budget_paise=120000,  # ₹1,200.00
            status="finalized",
            match_unlocked=True,
            unlocked_at=now,
            finalized_at=now,
            lat=31.1048,
            lng=77.1734,
            location_label="Mall Road, Shimla",
        )
        t_cancelled = Task(
            business_id=biz2.id,
            title="Photograph 30 old sample mugs",
            description="Cancelled after moving catalog online.",
            budget_paise=90000,  # ₹900.00
            status="cancelled",
            lat=31.1036,
            lng=77.1715,
            location_label="Lower Bazaar, Shimla",
        )
        db.add_all([t_open, t_assigned, t_submitted, t_completed, t_cancelled])
        db.flush()

        # 5. Applications
        db.add_all([
            Application(task_id=t_open.id, student_id=stu1.id, pitch="Can deliver both A4 and story size tonight.", status="applied"),
            Application(task_id=t_open.id, student_id=stu3.id, pitch="Happy to help with drafts!", status="applied"),
            Application(task_id=t_assigned.id, student_id=stu2.id, pitch="I work with Excel daily, done in 3 hours.", status="accepted"),
            Application(task_id=t_submitted.id, student_id=stu1.id, pitch="I write crisp ad copy for campus clubs.", status="accepted"),
            Application(task_id=t_completed.id, student_id=stu1.id, pitch="Print-ready CMYK PDF included.", status="accepted"),
        ])

        # 6. Submissions (v1 -> changes_requested, v2 -> draft/accepted)
        db.add_all([
            Submission(
                task_id=t_submitted.id,
                student_id=stu1.id,
                version=1,
                submission_url=None,
                notes="First draft with 5 playful college-fest product blurbs ready for review.",
                status="changes_requested",
            ),
            Submission(
                task_id=t_submitted.id,
                student_id=stu1.id,
                version=2,
                submission_url=None,
                notes="Shortened all 5 blurbs to punchy 2-sentence lines per feedback.",
                status="draft",
            ),
            Submission(
                task_id=t_completed.id,
                student_id=stu1.id,
                version=1,
                submission_url=None,
                notes="CMYK print-ready front/back QR table-tent PDF handed over to store team.",
                status="accepted",
            ),
        ])

        # 7. Payment (1 completed finder's fee sample row)
        db.add(
            Payment(
                task_id=t_completed.id,
                payer_id=biz1.id,
                amount_paise=12000,
                payment_type="finder_fee",
                task_budget_paise=120000,
                fee_percent=10,
                currency="INR",
                razorpay_order_id="order_demo_0001",
                razorpay_payment_id="pay_demo_0001",
                status="paid",
            )
        )

        # 8. Audit log & Notifications
        db.add(
            AdminAuditLog(
                admin_id=admin.id,
                action="student_verified",
                target_type="student_profile",
                target_id=stu1.id,
            )
        )
        db.add_all([
            Notification(user_id=biz1.id, message="New application on 'Design a 1-page weekend menu poster'"),
            Notification(user_id=stu1.id, message="Submission v1 marked: accepted"),
        ])

        db.commit()
        print("Seeded Yuvora demo data successfully.")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

if __name__ == "__main__":
    seed()