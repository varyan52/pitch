import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

Role = Literal["student", "business", "admin"]
VerificationStatus = Literal["pending", "verified", "rejected"]
TaskStatus = Literal["open", "assigned", "submitted", "completed", "finalized", "cancelled"]
PaymentType = Literal["escrow", "finder_fee", "legacy"]
EscrowStatus = Literal["none", "pending_funding", "held", "released", "disputed", "refunded"]
EscrowRail = Literal["razorpay_route", "simulated_route", "upi_escrow"]
DisputeReasonCategory = Literal[
    "non_delivery",
    "quality_mismatch",
    "no_show",
    "business_ghosting",
    "safety_conduct",
    "other",
]
DisputeStatus = Literal["open", "resolved_student", "resolved_business", "dismissed"]
DisputeResolutionStatus = Literal["resolved_student", "resolved_business", "dismissed"]
StudentPaymentMethod = Literal["upi", "bank_transfer", "cash", "other"]
ApplicationStatus = Literal["applied", "shortlisted", "accepted", "rejected"]
SubmissionStatus = Literal["draft", "accepted", "changes_requested"]


class UserCreate(BaseModel):
    role: Role
    name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("password")
    @classmethod
    def validate_password_strength(cls, value: str) -> str:
        if not 8 <= len(value) <= 128:
            raise ValueError("Password must be 8 to 128 characters.")
        missing = []
        if not any("A" <= ch <= "Z" for ch in value):
            missing.append("an uppercase letter")
        if not any("a" <= ch <= "z" for ch in value):
            missing.append("a lowercase letter")
        if not any("0" <= ch <= "9" for ch in value):
            missing.append("a number")
        if missing:
            if len(missing) == 1:
                detail = missing[0]
            elif len(missing) == 2:
                detail = f"{missing[0]} and {missing[1]}"
            else:
                detail = f"{missing[0]}, {missing[1]}, and {missing[2]}"
            raise ValueError(f"Password must include at least {detail}.")
        return value


class UserOut(BaseModel):
    id: int
    role: str
    name: str
    email: str
    created_at: datetime
    model_config = {"from_attributes": True}


class StudentProfileUpsert(BaseModel):
    college_name: str = Field(min_length=2, max_length=200)
    degree_or_stream: str = Field(min_length=2, max_length=120)
    graduation_year: int = Field(ge=1990, le=2035)
    skills_text: str = Field(min_length=2, max_length=2000)
    portfolio_url: str | None = None
    id_proof_url: str | None = None
    preferred_payment_method: StudentPaymentMethod | None = None
    payment_handle: str | None = Field(default=None, max_length=160)
    razorpay_account_id: str | None = Field(default=None, max_length=64)
    city: str = Field(min_length=2, max_length=100)
    pincode: str | None = Field(default=None, max_length=12)

    @field_validator("college_name", "degree_or_stream", "skills_text", "city", mode="before")
    @classmethod
    def strip_required_text(cls, value):
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("razorpay_account_id", mode="before")
    @classmethod
    def validate_razorpay_account_id(cls, value):
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("Razorpay account ID must be a string.")
        cleaned = value.strip()
        if not cleaned:
            return None
        if not re.fullmatch(r"acc_[A-Za-z0-9]{10,32}", cleaned):
            raise ValueError("Razorpay account ID must match format acc_<10-32 alphanumeric characters>.")
        return cleaned


class BusinessProfileUpsert(BaseModel):
    legal_name: str = Field(min_length=2, max_length=200)
    display_name: str = Field(min_length=2, max_length=120)
    address_line: str = Field(min_length=5, max_length=255)
    city: str = Field(min_length=2, max_length=100)
    state: str = Field(min_length=2, max_length=100)
    pincode: str = Field(pattern=r"^[1-9][0-9]{5}$")
    gst_or_reg_number: str | None = None
    contact_phone: str = Field(min_length=10, max_length=25)
    website_url: str | None = None

    @field_validator("legal_name", "display_name", "address_line", "city", "state", "pincode", mode="before")
    @classmethod
    def strip_business_fields(cls, value):
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("contact_phone")
    @classmethod
    def validate_contact_phone(cls, value: str) -> str:
        cleaned = value.strip()
        if not re.fullmatch(r"[+0-9()\s-]+", cleaned):
            raise ValueError("Contact phone may only contain digits, +, spaces, dashes, or parentheses.")
        digits = re.sub(r"[+\s()-]", "", cleaned)
        if not (10 <= len(digits) <= 15):
            raise ValueError("Contact phone must contain 10 to 15 digits.")
        if len(set(digits)) == 1 or len(set(digits[-10:])) == 1 or digits.startswith("000000"):
            raise ValueError("Please enter a valid business contact phone number.")
        return cleaned


class VerificationUpdate(BaseModel):
    admin_id: int | None = None
    verification_status: VerificationStatus


class TaskCreate(BaseModel):
    business_id: int
    title: str = Field(min_length=3, max_length=160)
    description: str = Field(min_length=5)
    budget_paise: int = Field(gt=0)


class TaskPatch(BaseModel):
    title: str | None = None
    description: str | None = None
    budget_paise: int | None = Field(default=None, gt=0)
    status: TaskStatus | None = None


class ApplicationCreate(BaseModel):
    student_id: int
    pitch: str = Field(min_length=3)


class ApplicationPatch(BaseModel):
    status: ApplicationStatus


class SubmissionCreate(BaseModel):
    student_id: int
    submission_url: str | None = None
    notes: str = ""


class SubmissionPatch(BaseModel):
    status: SubmissionStatus


class TaskOut(BaseModel):
    id: int
    business_id: int
    title: str
    description: str
    budget_paise: int
    finder_fee_paise: int | None = None
    status: str
    max_assignees: int = 1
    match_unlocked: bool = False
    unlocked_at: datetime | None = None
    finalized_at: datetime | None = None
    auto_release_at: datetime | None = None
    created_at: datetime
    model_config = {"from_attributes": True}


class PaymentOut(BaseModel):
    id: int
    task_id: int
    payer_id: int
    amount_paise: int
    currency: str = "INR"
    payment_type: str = "escrow"
    task_budget_paise: int | None = None
    fee_percent: int | None = None
    platform_fee_paise: int | None = None
    student_payout_paise: int | None = None
    escrow_status: str = "none"
    escrow_rail: str | None = None
    razorpay_order_id: str | None = None
    razorpay_payment_id: str | None = None
    razorpay_transfer_id: str | None = None
    razorpay_refund_id: str | None = None
    escrow_held_at: datetime | None = None
    escrow_released_at: datetime | None = None
    status: str
    created_at: datetime
    model_config = {"from_attributes": True}


class DisputeCreate(BaseModel):
    reason_category: DisputeReasonCategory
    description: str = Field(min_length=10, max_length=2000)
    evidence_url: str | None = Field(default=None, max_length=500)

    @field_validator("description", mode="before")
    @classmethod
    def strip_description(cls, value):
        if isinstance(value, str):
            return value.strip()
        return value


class DisputeResolve(BaseModel):
    status: DisputeResolutionStatus
    resolution_notes: str = Field(min_length=3, max_length=2000)

    @field_validator("resolution_notes", mode="before")
    @classmethod
    def strip_resolution_notes(cls, value):
        if isinstance(value, str):
            return value.strip()
        return value


class DisputeOut(BaseModel):
    id: int
    task_id: int
    payment_id: int | None = None
    opened_by_id: int
    opened_by_role: str
    reason_category: str
    description: str
    evidence_url: str | None = None
    status: str
    resolution_notes: str | None = None
    resolved_by_admin_id: int | None = None
    created_at: datetime
    resolved_at: datetime | None = None
    model_config = {"from_attributes": True}


class OTPGenerateRequest(BaseModel):
    student_id: int | None = None


class OTPVerifyRequest(BaseModel):
    otp: str = Field(min_length=6, max_length=6, pattern=r"^[0-9]{6}$")


LocationSource = Literal["gps", "manual", "campus"]


class LocationUpdateRequest(BaseModel):
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    place: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=100)
    pincode: str | None = Field(default=None, max_length=12)
    source: LocationSource = "manual"
