"""Sample content so the site does not look empty while you build and demo it.

    python demo_data.py            add the samples
    python demo_data.py --remove   delete them again

Only for your own computer. Every sample account ends in @sample.yuvora.test and
uses the password demo1234, so never run this on a live site.
"""

import sys
from datetime import date, timedelta

from database import DATABASE_URL, Base, SessionLocal, engine
from models import (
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
from sqlalchemy import delete, or_, select

DOMAIN = "@sample.yuvora.test"

BUSINESSES = [
    ("freshbasket", "FreshBasket Retail", "Mumbai"),
    ("verve", "Verve Health Studio", "Pune"),
    ("nava", "Nava Logistics", "Bengaluru"),
    ("kitaab", "Kitaab Corner", "Delhi"),
    ("greenroof", "GreenRoof Events", "Mumbai"),
]
STUDENTS = [
    ("ananya", "Ananya Iyer", "NMIMS", "BBA", "Canva, Instagram, Copywriting"),
    ("kabir", "Kabir Mehta", "VJTI", "Computer Engineering", "Excel, Python, Data entry"),
    ("meera", "Meera Nair", "St. Xavier's", "Mass Media", "Video editing, Reels, Writing"),
    ("dev", "Dev Patel", "NMIMS", "B Tech", "Research, Excel, PowerPoint"),
    ("sara", "Sara Khan", "Sophia College", "Design", "Figma, Poster design, Canva"),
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

    def user(role, key, name):
        row = User(role=role, name=name, email=key + DOMAIN, password_hash=password)
        db.add(row)
        db.flush()
        return row

    businesses = []
    for key, name, city in BUSINESSES:
        u = user("business", key, name)
        businesses.append(u)
        db.add(BusinessProfile(user_id=u.id, legal_name=name, display_name=name, address_line="Sample address",
                               city=city, state="India", pincode="000000", contact_phone="000000",
                               verification_status="verified"))
    students = []
    for key, name, college, course, skills in STUDENTS:
        u = user("student", key, name)
        students.append(u)
        db.add(StudentProfile(user_id=u.id, college_name=college, degree_or_stream=course,
                              graduation_year=date.today().year + 2, skills_text=skills,
                              verification_status="verified"))
    tasks = []
    for b, title, text, cat, skills, rupees, days, mode, hand_over in TASKS:
        description = (f"{text}\n\nDeliverables: {hand_over}\nSkills: {skills}\n"
                       f"Deadline: {date.today() + timedelta(days=days)}\nWork mode: {mode}\nCategory: {cat}")
        task = Task(business_id=businesses[b].id, title=title, description=description,
                    budget_paise=rupees * 100, status="open", max_assignees=1)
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
    for t, s, task_status, sub_status in [(2, 3, "submitted", "draft"), (9, 0, "submitted", "draft"), (12, 4, "completed", "accepted")]:
        tasks[t].status = task_status
        db.add(Submission(task_id=tasks[t].id, student_id=students[s].id, version=1, status=sub_status,
                          submission_url="https://example.com/sample-work", notes="First version attached."))
    db.commit()
    print(f"Added {len(businesses)} businesses, {len(students)} students and {len(tasks)} tasks.")
    print(f"Log in as freshbasket{DOMAIN} or ananya{DOMAIN} with password demo1234")


def remove(db):
    ids = list(db.scalars(select(User.id).where(User.email.endswith(DOMAIN))))
    task_ids = list(db.scalars(select(Task.id).where(Task.business_id.in_(ids))))
    for model, who in ((Submission, Submission.student_id), (Application, Application.student_id),
                       (Payment, Payment.payer_id)):
        db.execute(delete(model).where(or_(model.task_id.in_(task_ids), who.in_(ids))))
    db.execute(delete(Task).where(Task.id.in_(task_ids)))
    for model, column in ((Notification, Notification.user_id), (StudentProfile, StudentProfile.user_id),
                          (BusinessProfile, BusinessProfile.user_id), (User, User.id)):
        db.execute(delete(model).where(column.in_(ids)))
    db.commit()
    print(f"Removed {len(ids)} sample accounts and {len(task_ids)} sample tasks.")


if __name__ == "__main__":
    if not DATABASE_URL.startswith("sqlite"):
        sys.exit("This only runs on a local SQLite database.")
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as session:
        (remove if "--remove" in sys.argv else add)(session)
