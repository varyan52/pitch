from datetime import datetime

from app.core.database import Base
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(20))  # student | business | admin
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    token_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    terms_accepted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class GoogleIdentity(Base):
    """Links a Google account to a user. A new table, so no migration is needed."""
    __tablename__ = "google_identities"
    google_sub: Mapped[str] = mapped_column(String(255), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)


class StudentProfile(Base):
    __tablename__ = "student_profiles"
    __table_args__ = (Index("ix_student_profiles_verification", "verification_status"),)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    college_name: Mapped[str] = mapped_column(String(200))
    degree_or_stream: Mapped[str] = mapped_column(String(120))
    graduation_year: Mapped[int] = mapped_column(Integer)
    skills_text: Mapped[str] = mapped_column(Text, default="")
    portfolio_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    id_proof_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    preferred_payment_method: Mapped[str | None] = mapped_column(String(40), nullable=True)
    payment_handle: Mapped[str | None] = mapped_column(String(160), nullable=True)
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    pincode: Mapped[str | None] = mapped_column(String(12), nullable=True)
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    location_source: Mapped[str | None] = mapped_column(String(20), nullable=True)
    location_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    verification_status: Mapped[str] = mapped_column(String(20), default="pending")
    verified_by_admin_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ai_id_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    ai_id_confidence: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ai_id_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_id_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    razorpay_account_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class BusinessProfile(Base):
    __tablename__ = "business_profiles"
    __table_args__ = (Index("ix_business_profiles_verification", "verification_status"),)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    legal_name: Mapped[str] = mapped_column(String(200))
    display_name: Mapped[str] = mapped_column(String(120))
    address_line: Mapped[str] = mapped_column(String(255))
    city: Mapped[str] = mapped_column(String(100))
    state: Mapped[str] = mapped_column(String(100))
    pincode: Mapped[str] = mapped_column(String(12))
    gst_or_reg_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    contact_phone: Mapped[str] = mapped_column(String(25))
    website_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    location_source: Mapped[str | None] = mapped_column(String(20), nullable=True)
    location_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    verification_status: Mapped[str] = mapped_column(String(20), default="pending")


class AdminProfile(Base):
    __tablename__ = "admin_profiles"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    admin_code: Mapped[str] = mapped_column(String(40), unique=True)
    permission_level: Mapped[str] = mapped_column(String(20), default="reviewer")


class AdminAuditLog(Base):
    __tablename__ = "admin_audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    admin_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(80))
    target_type: Mapped[str] = mapped_column(String(40))
    target_id: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        Index("ix_tasks_status_created", "status", "created_at"),
        Index("ix_tasks_lat_lng", "lat", "lng"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text)
    budget_paise: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    max_assignees: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    match_unlocked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    unlocked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    auto_release_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    location_label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    radius_km: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Application(Base):
    __tablename__ = "applications"
    __table_args__ = (
        UniqueConstraint("task_id", "student_id", name="uq_task_student"),
        Index("ix_applications_task_status", "task_id", "status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), index=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    pitch: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="applied")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Submission(Base):
    __tablename__ = "submissions"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), index=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    submission_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="draft")
    submitted_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    feedback: Mapped[str | None] = mapped_column(Text, nullable=True)


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (Index("ix_payments_task_status_type", "task_id", "status", "payment_type"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), index=True)
    payer_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    amount_paise: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    payment_type: Mapped[str] = mapped_column(String(20), default="escrow", nullable=False)  # escrow | finder_fee | legacy
    task_budget_paise: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fee_percent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    platform_fee_paise: Mapped[int | None] = mapped_column(Integer, nullable=True)
    student_payout_paise: Mapped[int | None] = mapped_column(Integer, nullable=True)
    escrow_status: Mapped[str] = mapped_column(String(24), default="none", nullable=False)  # none | pending_funding | held | released | disputed | refunded
    escrow_rail: Mapped[str | None] = mapped_column(String(24), nullable=True)  # razorpay_route | simulated_route | upi_escrow
    razorpay_order_id: Mapped[str | None] = mapped_column(String(100), unique=True, nullable=True)
    razorpay_payment_id: Mapped[str | None] = mapped_column(String(100), unique=True, nullable=True)
    razorpay_transfer_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    razorpay_refund_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    escrow_held_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    escrow_released_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="created")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Dispute(Base):
    __tablename__ = "disputes"
    __table_args__ = (
        Index("ix_disputes_status_created", "status", "created_at"),
        Index("ix_disputes_task_status", "task_id", "status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), index=True)
    payment_id: Mapped[int | None] = mapped_column(ForeignKey("payments.id"), nullable=True, index=True)
    opened_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    opened_by_role: Mapped[str] = mapped_column(String(20))  # student | business
    reason_category: Mapped[str] = mapped_column(String(40))  # non_delivery | quality_mismatch | no_show | business_ghosting | safety_conduct | other
    description: Mapped[str] = mapped_column(Text)
    evidence_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="open", nullable=False)  # open | resolved_student | resolved_business | dismissed
    resolution_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by_admin_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class TaskOTP(Base):
    __tablename__ = "task_otps"
    __table_args__ = (Index("ix_task_otps_task_student_active", "task_id", "student_id", "is_active"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), index=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    otp_hash: Mapped[str] = mapped_column(String(255))
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_user_read", "user_id", "is_read"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    message: Mapped[str] = mapped_column(String(300))
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
