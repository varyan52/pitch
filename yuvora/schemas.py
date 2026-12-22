from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Role = Literal["student", "business", "admin"]
VerificationStatus = Literal["pending", "verified", "rejected"]
TaskStatus = Literal["open", "assigned", "submitted", "completed", "cancelled"]
ApplicationStatus = Literal["applied", "shortlisted", "accepted", "rejected"]
SubmissionStatus = Literal["draft", "accepted", "changes_requested"]

class UserCreate(BaseModel):
    role: Role
    name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=6, max_length=128)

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
    skills_text: str = ""
    portfolio_url: str | None = None
    id_proof_url: str | None = None

class BusinessProfileUpsert(BaseModel):
    legal_name: str = Field(min_length=2, max_length=200)
    display_name: str = Field(min_length=2, max_length=120)
    address_line: str = Field(min_length=3, max_length=255)
    city: str = Field(min_length=2, max_length=100)
    state: str = Field(min_length=2, max_length=100)
    pincode: str = Field(min_length=4, max_length=12)
    gst_or_reg_number: str | None = None
    contact_phone: str = Field(min_length=6, max_length=25)
    website_url: str | None = None

class VerificationUpdate(BaseModel):
    admin_id: int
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