import os
import shutil
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

BASE_DIR = Path(__file__).resolve().parent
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
    engine_kwargs["pool_pre_ping"] = True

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
    "tasks": (
        ("match_unlocked", "BOOLEAN NOT NULL DEFAULT FALSE", "BOOLEAN NOT NULL DEFAULT 0"),
        ("unlocked_at", "TIMESTAMP NULL", "DATETIME NULL"),
        ("finalized_at", "TIMESTAMP NULL", "DATETIME NULL"),
        ("lat", "DOUBLE PRECISION NULL", "FLOAT NULL"),
        ("lng", "DOUBLE PRECISION NULL", "FLOAT NULL"),
        ("location_label", "VARCHAR(120) NULL", "VARCHAR(120) NULL"),
        ("radius_km", "INTEGER NULL", "INTEGER NULL"),
    ),
    "payments": (
        ("payment_type", "VARCHAR(20) NOT NULL DEFAULT 'legacy'", "VARCHAR(20) NOT NULL DEFAULT 'legacy'"),
        ("task_budget_paise", "INTEGER NULL", "INTEGER NULL"),
        ("fee_percent", "INTEGER NULL", "INTEGER NULL"),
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
    ),
    "business_profiles": (
        ("lat", "DOUBLE PRECISION NULL", "FLOAT NULL"),
        ("lng", "DOUBLE PRECISION NULL", "FLOAT NULL"),
        ("location_source", "VARCHAR(20) NULL", "VARCHAR(20) NULL"),
        ("location_updated_at", "TIMESTAMP NULL", "DATETIME NULL"),
    ),
}


def ensure_schema() -> None:
    import models  # noqa: F401 — ensure metadata is populated when called standalone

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