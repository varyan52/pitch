"""Sample content so the site does not look empty while you build and demo it.

    python scripts/demo_data.py            add the samples
    python scripts/demo_data.py --remove   delete them again

Only for your own computer. Every sample account ends in @sample.yuvora.test and
uses the password demo1234, so never run this on a live site.
"""

import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app.core.database import DATABASE_URL, SessionLocal, ensure_schema
from app.core.models import (
    Application,
    BusinessProfile,
    GoogleIdentity,
    Notification,
    Payment,
    StudentProfile,
    Submission,
    Task,
    TaskOTP,
    User,
)
from app.core.security import hash_password
from sqlalchemy import delete, or_, select

DOMAIN = "@sample.yuvora.test"
SAMPLE_UPI_HANDLE = "aryan.vishrut@okhdfcbank"

# key, name, address_line, city, state, pincode, lat, lng, contact_phone
BUSINESSES = [
    ("freshbasket", "FreshBasket Retail", "24 FC Road, Shivajinagar", "Pune", "Maharashtra", "411004", 18.5204, 73.8567, "+91-9811000001"),
    ("verve", "Verve Health Studio", "18 Vijay Nagar Square", "Indore", "Madhya Pradesh", "452001", 22.7196, 75.8577, "+91-9811000002"),
    ("nava", "Nava Logistics", "42 MI Road, Panch Batti", "Jaipur", "Rajasthan", "302001", 26.9124, 75.7873, "+91-9811000003"),
    ("kitaab", "Kitaab Corner", "11 The Mall, Near Scandal Point", "Shimla", "Himachal Pradesh", "171001", 31.1048, 77.1734, "+91-9811000004"),
    ("greenroof", "GreenRoof Events", "35 Rajpur Road, Jakhan", "Dehradun", "Uttarakhand", "248001", 30.3165, 78.0322, "+91-9811000005"),
]
# key, name, college, course, skills, city, pincode, lat, lng, preferred_payment_method, payment_handle
STUDENTS = [
    ("ananya", "Ananya Iyer", "COEP Pune", "BBA", "Canva, Instagram, Copywriting",
     "Pune", "411005", 18.53, 73.86, "upi", SAMPLE_UPI_HANDLE),
    ("kabir", "Kabir Mehta", "IIT Mandi", "Computer Engineering", "Excel, Python, Data entry",
     "Mandi", "175005", 31.78, 76.99, "upi", SAMPLE_UPI_HANDLE),
    ("meera", "Meera Nair", "DAVV Indore", "Mass Media", "Video editing, Reels, Writing",
     "Indore", "452001", 22.69, 75.87, None, None),
    ("dev", "Dev Patel", "MNIT Jaipur", "B Tech", "Research, Excel, PowerPoint",
     "Jaipur", "302017", 26.86, 75.81, None, None),
    ("sara", "Sara Khan", "Graphic Era University", "Design", "Figma, Poster design, Canva",
     "Dehradun", "248002", 30.27, 77.99, "upi", SAMPLE_UPI_HANDLE),
]
# business, title, what to do, category, skills, rupees, days to deadline, mode, deliverables
TASKS = [
    (0, "Clean up a supplier price sheet", "Remove duplicates and fix formats in about 300 rows.", "Data Entry", "Excel, Data entry", 600, 4, "Remote", "One cleaned .xlsx file"),
    (0, "Write captions for a festive sale", "12 short Instagram captions in a friendly voice.", "Social Media", "Copywriting, Instagram", 500, 3, "Remote", "12 captions in a doc"),
    (0, "Count shelf stock on a Saturday", "Walk the store with our list and note what is running low.", "Business Operations", "Excel", 900, 6, "On-site", "Filled stock sheet"),
    (1, "Edit three workout reels", "Cut raw phone footage into 30 second reels with captions.", "Video Editing", "Video editing, Reels", 1800, 7, "Remote", "3 vertical MP4 files"),
    (1, "Design a class timetable poster", "A clean weekly timetable we can print and post online.", "Graphic Design", "Canva, Poster design", 700, 5, "Remote", "PDF and PNG"),
    (1, "Turn notes into a pitch deck", "Ten slides from our written notes, with simple charts.", "Presentation Design", "PowerPoint, Research", 1400, 9, "Remote", "Editable deck"),
    (2, "Compare courier rates in five cities", "Collect public rates and put them side by side.", "Research", "Research, Excel", 1500, 8, "Remote", "Comparison sheet with sources"),
    (2, "Draft answers for a help chatbot", "Write clear replies to 40 common delivery questions.", "AI Assistance", "Writing, Prompt writing", 1100, 10, "Remote", "Question and answer sheet"),
    (2, "Enter delivery slips into a sheet", "Type 150 scanned slips into our template.", "Data Entry", "Data entry, Excel", 450, 2, "Remote", "Completed sheet"),
    (3, "Write blurbs for twenty books", "Forty words each, no spoilers.", "Writing", "Writing, Copywriting", 800, 6, "Remote", "20 blurbs"),
    (3, "Plan a month of reading posts", "A calendar of post ideas for our bookshop page.", "Social Media", "Instagram, Canva", 750, 11, "Remote", "Content calendar"),
    (4, "Make a sponsor outreach list", "Find 50 local brands that sponsor college events.", "Marketing", "Research, Excel", 1200, 7, "Hybrid", "List with public contact pages"),
    (4, "Design a fest flyer", "Bright A5 flyer for a weekend music night.", "Graphic Design", "Figma, Poster design", 650, 3, "Remote", "Print-ready PDF"),
    (4, "Make an event recap video", "Turn our clips into a 60 second highlight.", "Video Editing", "Video editing", 2200, 14, "Hybrid", "One MP4 file"),
]


def add(db):
    if db.scalar(select(User.id).where(User.email.endswith(DOMAIN))):
        print("Samples are already there. Use --remove first to add them again.")
        return
    password = hash_password("demo1234")
    now = datetime.now(UTC).replace(tzinfo=None)

    def user(role, key, name):
        row = User(role=role, name=name, email=key + DOMAIN, password_hash=password)
        db.add(row)
        db.flush()
        return row

    businesses = []
    for key, name, address_line, city, state, pincode, lat, lng, contact_phone in BUSINESSES:
        u = user("business", key, name)
        businesses.append(u)
        db.add(BusinessProfile(user_id=u.id, legal_name=name, display_name=name, address_line=address_line,
                               city=city, state=state, pincode=pincode, lat=lat, lng=lng,
                               location_source="manual", location_updated_at=now,
                               contact_phone=contact_phone, verification_status="verified"))
    students = []
    for key, name, college, course, skills, city, pincode, lat, lng, pay_method, pay_handle in STUDENTS:
        u = user("student", key, name)
        students.append(u)
        db.add(StudentProfile(user_id=u.id, college_name=college, degree_or_stream=course,
                              graduation_year=date.today().year + 2, skills_text=skills,
                              city=city, pincode=pincode, lat=lat, lng=lng,
                              location_source="campus", location_updated_at=now,
                              preferred_payment_method=pay_method, payment_handle=pay_handle,
                              verification_status="verified"))
    tasks = []
    for b, title, text, cat, skills, rupees, days, mode, hand_over in TASKS:
        description = (f"{text}\n\nDeliverables: {hand_over}\nSkills: {skills}\n"
                       f"Deadline: {date.today() + timedelta(days=days)}\nWork mode: {mode}\nCategory: {cat}")
        _, _, _, biz_city, _, _, biz_lat, biz_lng, _ = BUSINESSES[b]
        is_local = mode in ("On-site", "Hybrid")
        task = Task(business_id=businesses[b].id, title=title, description=description,
                    budget_paise=rupees * 100, status="open", max_assignees=1,
                    lat=biz_lat if is_local else None,
                    lng=biz_lng if is_local else None,
                    location_label=biz_city if is_local else None)
        db.add(task)
        db.flush()
        tasks.append(task)

    # A few tasks at different stages, so every screen has something on it
    for t, s, status in [(0, 1, "accepted"), (0, 3, "rejected"), (2, 3, "accepted"), (1, 0, "applied"), (3, 2, "applied"),
                         (6, 3, "accepted"), (9, 0, "accepted"), (12, 4, "accepted"), (4, 4, "applied")]:
        db.add(Application(task_id=tasks[t].id, student_id=students[s].id, status=status,
                           pitch="I have done similar work and can start this week."))
    tasks[0].status = "assigned"
    tasks[6].status = "assigned"
    for t, s, task_status, sub_status, sub_notes in [
        (2, 3, "submitted", "draft", "Completed Saturday shelf-stock inventory sheet with all low-stock aisles flagged."),
        (9, 0, "submitted", "draft", "Delivered 20 spoiler-free 40-word book blurbs formatted for store display cards."),
        (12, 4, "finalized", "accepted", "Print-ready CMYK A5 fest flyer PDF approved and handed over to the events team."),
    ]:
        tasks[t].status = task_status
        db.add(Submission(task_id=tasks[t].id, student_id=students[s].id, version=1, status=sub_status,
                          submission_url=None, notes=sub_notes))

    # Unlock task 2 (Dev Patel, no UPI -> Cash fallback) and finalize + unlock task 12 (Sara Khan, UPI QR)
    tasks[2].match_unlocked = True
    tasks[2].unlocked_at = now
    tasks[12].match_unlocked = True
    tasks[12].unlocked_at = now
    tasks[12].finalized_at = now
    for idx in (2, 12):
        task = tasks[idx]
        fee_paise = max(100, (task.budget_paise * 10 + 50) // 100)
        db.add(
            Payment(
                task_id=task.id,
                payer_id=task.business_id,
                amount_paise=fee_paise,
                currency="INR",
                payment_type="finder_fee",
                task_budget_paise=task.budget_paise,
                fee_percent=10,
                razorpay_order_id=f"order_sample_demo_{task.id}",
                razorpay_payment_id=f"pay_sample_demo_{task.id}",
                status="paid",
            )
        )

    db.commit()
    print(f"Added {len(businesses)} businesses, {len(students)} students and {len(tasks)} tasks.")
    print(f"Log in as freshbasket{DOMAIN} or ananya{DOMAIN} with password demo1234")


def remove(db):
    ids = list(db.scalars(select(User.id).where(User.email.endswith(DOMAIN))))
    if not ids:
        print("No sample accounts found to remove.")
        return
    task_ids = list(db.scalars(select(Task.id).where(Task.business_id.in_(ids))))
    for model, who in ((TaskOTP, TaskOTP.student_id), (Submission, Submission.student_id),
                       (Application, Application.student_id), (Payment, Payment.payer_id)):
        db.execute(delete(model).where(or_(model.task_id.in_(task_ids), who.in_(ids))))
    db.execute(delete(Task).where(Task.id.in_(task_ids)))
    for model, column in ((GoogleIdentity, GoogleIdentity.user_id), (Notification, Notification.user_id),
                          (StudentProfile, StudentProfile.user_id), (BusinessProfile, BusinessProfile.user_id),
                          (User, User.id)):
        db.execute(delete(model).where(column.in_(ids)))
    db.commit()
    print(f"Removed {len(ids)} sample accounts and {len(task_ids)} sample tasks.")


if __name__ == "__main__":
    if not DATABASE_URL.startswith("sqlite"):
        sys.exit("This only runs on a local SQLite database.")
    ensure_schema()
    with SessionLocal() as session:
        (remove if "--remove" in sys.argv else add)(session)
