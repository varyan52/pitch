import os
import shutil
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env", override=False)
load_dotenv(BASE_DIR.parent / ".env", override=False)


DEFAULT_SQLITE_PATH = BASE_DIR / "yuvora.db"
LEGACY_SQLITE_PATH = BASE_DIR / "taskora.db"
DEFAULT_SQLITE_URL = f"sqlite:///{DEFAULT_SQLITE_PATH.as_posix()}"


def normalize_database_url(raw: str | None) -> str:
    cleaned = (raw or "").strip()
    if not cleaned:
        return DEFAULT_SQLITE_URL
    if cleaned.startswith("postgres://"):
        return cleaned.replace("postgres://", "postgresql+psycopg2://", 1)
    if cleaned.startswith("postgresql://"):
        return cleaned.replace("postgresql://", "postgresql+psycopg2://", 1)
    return cleaned


DATABASE_URL = normalize_database_url(os.getenv("DATABASE_URL"))
IS_SQLITE = DATABASE_URL.startswith("sqlite")

if DATABASE_URL == DEFAULT_SQLITE_URL and not DEFAULT_SQLITE_PATH.exists() and LEGACY_SQLITE_PATH.exists():
    shutil.copy2(LEGACY_SQLITE_PATH, DEFAULT_SQLITE_PATH)

engine_kwargs: dict = {}
if IS_SQLITE:
    engine_kwargs["connect_args"] = {"check_same_thread": False}
else:
    engine_kwargs.update(
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        pool_recycle=1800,
        pool_timeout=30,
    )

engine = create_engine(DATABASE_URL, **engine_kwargs)
SessionLocal = sessionmaker(bind=engine, autoflush=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


if IS_SQLITE:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_conn, _):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


_MIGRATIONS = {
    "users": (
        ("token_version", "INTEGER NOT NULL DEFAULT 1", "INTEGER NOT NULL DEFAULT 1"),
        ("terms_accepted_at", "TIMESTAMP NULL", "DATETIME NULL"),
    ),
    "tasks": (
        ("match_unlocked", "BOOLEAN NOT NULL DEFAULT FALSE", "BOOLEAN NOT NULL DEFAULT 0"),
        ("unlocked_at", "TIMESTAMP NULL", "DATETIME NULL"),
        ("finalized_at", "TIMESTAMP NULL", "DATETIME NULL"),
        ("auto_release_at", "TIMESTAMP NULL", "DATETIME NULL"),
        ("lat", "DOUBLE PRECISION NULL", "FLOAT NULL"),
        ("lng", "DOUBLE PRECISION NULL", "FLOAT NULL"),
        ("location_label", "VARCHAR(120) NULL", "VARCHAR(120) NULL"),
        ("radius_km", "INTEGER NULL", "INTEGER NULL"),
    ),
    "payments": (
        ("payment_type", "VARCHAR(20) NOT NULL DEFAULT 'legacy'", "VARCHAR(20) NOT NULL DEFAULT 'legacy'"),
        ("task_budget_paise", "INTEGER NULL", "INTEGER NULL"),
        ("fee_percent", "INTEGER NULL", "INTEGER NULL"),
        ("platform_fee_paise", "INTEGER NULL", "INTEGER NULL"),
        ("student_payout_paise", "INTEGER NULL", "INTEGER NULL"),
        ("escrow_status", "VARCHAR(24) NOT NULL DEFAULT 'none'", "VARCHAR(24) NOT NULL DEFAULT 'none'"),
        ("escrow_rail", "VARCHAR(24) NULL", "VARCHAR(24) NULL"),
        ("razorpay_transfer_id", "TEXT NULL", "TEXT NULL"),
        ("razorpay_refund_id", "VARCHAR(100) NULL", "VARCHAR(100) NULL"),
        ("escrow_held_at", "TIMESTAMP NULL", "DATETIME NULL"),
        ("escrow_released_at", "TIMESTAMP NULL", "DATETIME NULL"),
    ),
    "student_profiles": (
        ("preferred_payment_method", "VARCHAR(40) NULL", "VARCHAR(40) NULL"),
        ("payment_handle", "VARCHAR(160) NULL", "VARCHAR(160) NULL"),
        ("city", "VARCHAR(100) NULL", "VARCHAR(100) NULL"),
        ("pincode", "VARCHAR(12) NULL", "VARCHAR(12) NULL"),
        ("lat", "DOUBLE PRECISION NULL", "FLOAT NULL"),
        ("lng", "DOUBLE PRECISION NULL", "FLOAT NULL"),
        ("location_source", "VARCHAR(20) NULL", "VARCHAR(20) NULL"),
        ("location_updated_at", "TIMESTAMP NULL", "DATETIME NULL"),
        ("ai_id_status", "VARCHAR(30) NULL", "VARCHAR(30) NULL"),
        ("ai_id_confidence", "INTEGER NULL", "INTEGER NULL"),
        ("ai_id_notes", "TEXT NULL", "TEXT NULL"),
        ("ai_id_checked_at", "TIMESTAMP NULL", "DATETIME NULL"),
        ("razorpay_account_id", "VARCHAR(64) NULL", "VARCHAR(64) NULL"),
    ),
    "business_profiles": (
        ("lat", "DOUBLE PRECISION NULL", "FLOAT NULL"),
        ("lng", "DOUBLE PRECISION NULL", "FLOAT NULL"),
        ("location_source", "VARCHAR(20) NULL", "VARCHAR(20) NULL"),
        ("location_updated_at", "TIMESTAMP NULL", "DATETIME NULL"),
    ),
}

_INDEXES = (
    ("ix_tasks_status_created", "tasks", "status, created_at"),
    ("ix_tasks_lat_lng", "tasks", "lat, lng"),
    ("ix_applications_task_status", "applications", "task_id, status"),
    ("ix_payments_task_status_type", "payments", "task_id, status, payment_type"),
    ("ix_task_otps_task_student_active", "task_otps", "task_id, student_id, is_active"),
    ("ix_notifications_user_read", "notifications", "user_id, is_read"),
    ("ix_student_profiles_verification", "student_profiles", "verification_status"),
    ("ix_business_profiles_verification", "business_profiles", "verification_status"),
    ("ix_disputes_status_created", "disputes", "status, created_at"),
    ("ix_disputes_task_status", "disputes", "task_id, status"),
)


def ensure_schema() -> None:
    import app.core.models  # noqa: F401 — ensure metadata is populated when called standalone

    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        inspector = inspect(conn)
        existing_tables = set(inspector.get_table_names())
        is_pg = conn.dialect.name == "postgresql"
        for table_name, columns in _MIGRATIONS.items():
            if table_name not in existing_tables:
                continue
            existing_cols = {col["name"] for col in inspector.get_columns(table_name)}
            for col_name, pg_ddl, sqlite_ddl in columns:
                if col_name not in existing_cols:
                    col_ddl = pg_ddl if is_pg else sqlite_ddl
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl}"))
        if is_pg and "payments" in existing_tables:
            pay_cols = {col["name"]: col for col in inspector.get_columns("payments")}
            trf_col = pay_cols.get("razorpay_transfer_id")
            if trf_col is not None and str(trf_col["type"]).upper() != "TEXT":
                conn.execute(text("ALTER TABLE payments ALTER COLUMN razorpay_transfer_id TYPE TEXT"))
        for idx_name, table_name, cols_sql in _INDEXES:
            if table_name in existing_tables:
                conn.execute(text(f"CREATE INDEX IF NOT EXISTS {idx_name} ON {table_name} ({cols_sql})"))
