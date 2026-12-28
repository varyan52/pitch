# Yuvora — Enterprise Readiness Review

**Review Date:** 2026-12-28 (Updated after Pre-Deploy Hardening & Architecture Optimization Pass)  
**Scope:** `yuvora/` FastAPI application (`main.py`, `app/core/*`, `app/services/*`, `app/routers/*`, `static/`, `templates/`, `scripts/`, `tests/`) and `render.yaml`  
**Overall Readiness Verdict:** **Hardened MVP / Pilot Ready for Render Deploy**

Yuvora now ships with a clean modular layout (`app/{core,services,routers}/`, fingerprinted `/static/` assets, categorized `templates/`, `scripts/`, `tests/`) and a hardened pre-deploy security & performance baseline: Argon2id password hashing, password strength rules, Google SSO, CSRF protection, sliding-window rate limiting across auth/OTP/payment/location/moderation endpoints, HTTP security headers with `X-Request-ID`, `GZipMiddleware`, immutable content-hashed static CSS/JS assets, production API & demo lockdown, `User.token_version` server-side session revocation with role-scoped cookie lifetimes, HMAC-verified idempotent non-escrow Razorpay finder's-fee payments with PostgreSQL `FOR UPDATE` row locks, hashed on-site OTP finalization, privacy-gated contact/UPI details, ~1.1 km student coordinate rounding, 8 composite/filter DB indexes, PostgreSQL pool tuning, SQL `GROUP BY` + 30s TTL-cached leaderboard, paginated `/explore` & `/talent` feeds, permanent `yuvora/tests/test_yuvora.py` E2E suite, business legal safeguards, and live + server-side Indian/Hinglish moderation. Moving beyond a Render pilot to live paid traffic and enterprise scale requires closing the remaining **Render paid-tier, Alembic migrations, DPDP compliance, email verification/reset, and observability/CI** items detailed below.

---

## Executive Scorecard

| Domain | Status | Summary |
| :--- | :--- | :--- |
| **1. Authentication & Session Security** | 🟢 Strong MVP | Argon2id + password strength + Google SSO + rate limiting + `User.token_version` revocation on logout/password change + 12h admin / 7d user cookie lifetime; email verification & password reset remain P1. |
| **2. Application & API Security** | 🟢 Strong MVP | Web CSRF, HTTP security headers (`nosniff`, `DENY`, `Referrer-Policy`, `Permissions-Policy`, HSTS, `X-Request-ID`), `GZipMiddleware`, fingerprinted immutable `/static/` CSS/JS extraction, sliding-window rate limiting, prod `/docs`/`/redoc`/`/openapi.json` disabled, `POST /users` admin-gated, demo hints hidden in prod; strict CSP header enforcement remains P2. |
| **3. Payments & Financial Integrity** | 🟢 Strong MVP | Non-escrow model avoids RBI PA licensing; HMAC verification + webhook verification + idempotent `create_order` order reuse + PostgreSQL `FOR UPDATE` locks in `create_order`/`verify`/`webhook`; upgrade Render to paid tier before live webhooks. |
| **4. Database, Migrations & Scale** | 🟡 Partial | 8 composite/filter indexes + PostgreSQL pool tuning (`pool_size=5`, `max_overflow=10`, `pool_recycle=1800`, `pool_timeout=30`) + SQL `GROUP BY` 30s TTL-cached leaderboard + `/explore` & `/talent` pagination completed; Alembic migrations and structured `Task` columns remain before multi-worker/high-volume scale. |
| **5. Privacy & Compliance (India DPDP)** | 🟡 Partial | Strong PII gating on tasks/leaderboard, 2dp student coord rounding, public `/privacy`, `/terms`, `/refunds` (`/refund-policy`), `/contact` pages, and explicit signup consent (`User.terms_accepted_at`); private presigned ID-proof object storage and self-service account deletion/export remain P1. |
| **6. Deployment & Infrastructure (Render)** | 🟡 Pilot Ready | `render.yaml` explicitly declares `ENV=production` and `COOKIE_SECURE=1`; moving web & Postgres from `free` to `starter` remains before live paid traffic for always-on webhooks and automated DB backups. |
| **7. Observability, Testing & CI/CD** | 🟡 Partial | `/health`, `/readyz`, `X-Request-ID`, and permanent `yuvora/tests/test_yuvora.py` E2E suite are in place; structured JSON logging, Sentry alerting, and GitHub Actions CI remain P1. |

### Remaining Items At-a-Glance

**Open P0 (Partial — Before Multi-Worker / Live Paid Traffic)**
- [ ] **#5 — Alembic migrations:** Replace startup `_MIGRATIONS` in `database.py` with versioned Alembic migrations run in Render's `preDeployCommand` (8 composite indexes + Postgres pool tuning are done).
- [ ] **#6 — Render Starter upgrade & readiness monitoring:** Move `yuvora` web service and `yuvora-db` Postgres from `plan: free` to `plan: starter` for always-on Razorpay webhook reliability and automated daily DB backups, and wire external uptime monitoring to `/readyz` (explicit `ENV=production` & `COOKIE_SECURE=1` are done).

**Open P1 (Early Growth & Trust)**
- [ ] **#8 — Email verification & password reset:** Add transactional email delivery (Resend / Postmark / SES) with short-lived, single-use signed tokens.
- [ ] **#9 — India DPDP Act 2023 Compliance (Partial):** Move `StudentProfile.id_proof_url` to private object storage (R2 / S3 / GCS) with 5-min audited presigned admin URLs, and add self-service account deletion / data export (`/privacy`, `/terms`, `/refunds` / `/refund-policy`, `/contact`, and explicit signup consent via `User.terms_accepted_at` are done).
- [ ] **#10 — Structured `Task` columns & remaining pagination (Partial):** Promote `category`, `custom_category`, `work_mode`, and `deadline_date` to indexed columns and paginate admin tabs / `/api/tasks` (`/explore` & `/talent` pagination, scoped ID batch queries, and SQL `GROUP BY` + 30s TTL-cached `/leaderboard` are done).
- [ ] **#11 — GitHub Actions CI & lockfile separation (Partial):** Add GitHub Actions CI (`ruff`, `py_compile`, `pytest`, `pip-audit`) and separate direct deps (`requirements.in` / `pyproject.toml`) from pinned lockfiles (permanent `yuvora/tests/test_yuvora.py` suite is done).
- [ ] **#12 — Observability & alerting:** Add structured JSON access/error logs (with `X-Request-ID`, no PII), Sentry (`sentry-sdk[fastapi]`) alerting on 5xx & payment/webhook errors, and `ip_address`/`reason` fields on `AdminAuditLog`.

**Open P2 (Scale — 10k+ Users)**
- [ ] **Strict CSP enforcement (Partial):** Static CSS/JS extraction (`yuvora/static/css/yuvora.css`, `motion.css`, `js/motion.js`) with content-hash cache-busting (`asset_url`, immutable `Cache-Control`) and `GZipMiddleware` are done; extract remaining page-specific inline scripts and add strict `Content-Security-Policy` headers.
- [ ] **Spatial indexing (PostGIS):** Enable PostgreSQL `earthdistance`+`cube` or PostGIS GiST index for sub-millisecond radius queries.
- [ ] **Redis & async workers (Partial):** In-memory 30s TTL `/leaderboard` cache with mutation invalidation is live (`app/services/leaderboard.py`); back rate limits and leaderboard caching with Redis at multi-instance scale and offload email/WhatsApp notifications to background workers (`arq` / `dramatiq`).
- [ ] **JSON API auth separation:** Separate Bearer JWT / API-key auth from browser session cookies on `app/routers/api.py` if external/mobile clients will consume it.

---

## Detailed Findings & Remediation Status

### P0 — Pre-Deploy Hardening Checklist

#### 1. Rate Limiting on Auth, OTP, Payments, Location & Moderation — ✅ Completed
- **Files:** `yuvora/ratelimit.py`, `yuvora/auth.py`, `yuvora/api.py`, `yuvora/actions.py`, `yuvora/payments.py`, `yuvora/dashboard.py`
- **Status:** **✅ Completed.** Added zero-dependency thread-safe `SlidingWindowRateLimiter` with periodic stale-bucket pruning, `429` + `Retry-After` headers (forwarded on HTML error pages), and `DISABLE_RATE_LIMIT` test bypass across:
  - `/login` (15/min IP, 8/min email) and `/signup` (8/min IP)
  - `/account/password` (8/min user)
  - `/tasks/{id}/otp/generate` (10/min user:task) and `/tasks/{id}/otp/verify` (10/min user:task, 20/min IP)
  - `/tasks/{id}/create-payment-order` (10/min user:task, 20/min IP) and `/tasks/{id}/upi-payment` (10/min user:task)
  - `/location/update` (30/min user), `/api/moderate` (60/min user), and `/api/leaderboard` (60/min IP)
- **Scale note:** In-memory sliding-window storage is live and sufficient for single-instance Render pilots; back `ratelimit.py` with Redis when scaling horizontally across multiple web instances (P2).

#### 2. HTTP Security Headers Middleware & Request IDs — ✅ Completed
- **File:** `yuvora/main.py`
- **Status:** **✅ Completed.** Added HTTP middleware setting on all responses (including error responses):
  - `X-Request-ID` (validating incoming `^[A-Za-z0-9._-]{1,64}$` or generating a fresh hex ID)
  - `X-Content-Type-Options: nosniff`
  - `X-Frame-Options: DENY`
  - `Referrer-Policy: strict-origin-when-cross-origin`
  - `Permissions-Policy: geolocation=(self), camera=(), microphone=()`
  - `Strict-Transport-Security: max-age=31536000; includeSubDomains` (when `SECURE_COOKIES=True`)
- **Follow-up:** Strict `Content-Security-Policy` enforcement remains P2 after extracting inline scripts/styles into `/static/` assets.

#### 3. Production API Surface & Demo Lockdown — ✅ Completed
- **Files:** `yuvora/main.py`, `yuvora/api.py`, `yuvora/auth.py`
- **Status:** **✅ Completed.**
  - `/docs`, `/redoc`, and `/openapi.json` are disabled (`None`) when `IS_PRODUCTION` is `True`.
  - `POST /users` in `api.py` is locked behind `dependencies=ADMIN` (matching all other mutating API routes).
  - `login_page()` in `auth.py` passes `demos=[]` when `IS_PRODUCTION` is `True`, hiding demo account hints.

#### 4. Session Revocation & Cookie Lifetime Hygiene — ✅ Completed
- **Files:** `yuvora/models.py`, `yuvora/database.py`, `yuvora/security.py`, `yuvora/web.py`, `yuvora/auth.py`, `yuvora/dashboard.py`
- **Status:** **✅ Completed.**
  - Added `User.token_version` (default `1`, non-null) embedded as `"tv"` in session JWTs and verified on every request in `web.current_user()`.
  - `POST /logout` increments `user.token_version` and commits before clearing the cookie, immediately revoking the prior JWT server-side.
  - `POST /account/password` increments `user.token_version` and issues a refreshed `SESSION_COOKIE`, keeping the active user signed in while immediately revoking all other sessions.
  - Added `session_max_age(role)` setting explicit `Max-Age` and JWT `exp` to **12 hours** for admins and **7 days** for students/businesses.

#### 5. Database Migrations, Composite Indexes & Pool Tuning — 🟡 Partial
- **Files:** `yuvora/database.py`, `yuvora/models.py`
- **Completed:**
  - **✅ 8 composite/filter indexes** added in `models.py` and dialect-safe `CREATE INDEX IF NOT EXISTS` in `database.ensure_schema()`:
    - `tasks(status, created_at)` and `tasks(lat, lng)`
    - `applications(task_id, status)`
    - `payments(task_id, status, payment_type)`
    - `task_otps(task_id, student_id, is_active)`
    - `notifications(user_id, is_read)`
    - `student_profiles(verification_status)` and `business_profiles(verification_status)`
  - **✅ PostgreSQL connection pool tuning** configured in `database.py` (`pool_pre_ping=True`, `pool_size=5`, `max_overflow=10`, `pool_recycle=1800`, `pool_timeout=30`).
- **Remaining (before multi-worker / paid scale):**
  - Initialize **Alembic** (`alembic init`) and run `alembic upgrade head` in Render's `preDeployCommand` instead of startup `_MIGRATIONS` so multi-worker deployments cannot race on DDL and rollbacks/constraints are version-controlled.

#### 6. Render Deployment Configuration — 🟡 Partial
- **File:** `render.yaml`
- **Completed:**
  - **✅ Explicit production flags** added: `ENV: "production"` and `COOKIE_SECURE: "1"` under `envVars`, with inline upgrade comments.
- **Remaining (before live paid traffic):**
  - Upgrade both `yuvora` web service and `yuvora-db` PostgreSQL database from `plan: free` to at least `plan: starter` for always-on Razorpay webhook reliability (no 15-min idle spin-down) and automated daily DB backups / PITR (free Postgres expires after 30 days).
  - Wire external uptime monitoring to `/readyz` alongside Render's `/health` liveness check.

---

### P1 — Required for Early Growth & Trust

#### 7. Payment Order Idempotency & Concurrency Locking — ✅ Completed
- **File:** `yuvora/payments.py`
- **Status:** **✅ Completed.**
  - `create_order()` reuses an existing `"created"` `finder_fee` Razorpay `Payment` row matching `(task_id, payer_id, amount_paise)` (ignoring `upi_*` rows) instead of creating duplicate Razorpay orders on repeated clicks.
  - Added PostgreSQL `with_for_update()` row locking (guarded by `if not IS_SQLITE:`) in both `verify()` and `webhook()` before calling `mark_paid()`, closing the verify/webhook race window.

#### 8. Email Verification & Password Reset Flow — ⬜ Remaining
- **Files:** `yuvora/auth.py`, `yuvora/dashboard.py`
- **Risk:** Users can register with typos or someone else's email address, and users who forget their password have no self-service recovery.
- **Fix:** Integrate a transactional email provider (Resend / Postmark / AWS SES) with time-limited signed verification & reset tokens (15–30 min TTL, single-use via `token_version` or token hash table).

#### 9. India DPDP Act 2023 Compliance & Private ID-Proof Storage — 🟡 Partial
- **Files:** `yuvora/models.py`, `yuvora/auth.py`, `yuvora/pages.py`, `yuvora/templates/legal_*.html`, `yuvora/templates/signup.html`, `yuvora/templates/admin_dashboard.html`
- **Completed:**
  - **✅ Public legal & compliance pages** implemented at `/privacy`, `/terms`, `/refunds` (and `/refund-policy`), and `/contact` (covering Google OAuth data usage, Razorpay India refunds, non-escrow marketplace terms, and India DPDP / IT Rules Grievance Officer details).
  - **✅ Explicit signup consent** enforced on `/signup` and recorded as `User.terms_accepted_at` (also stamped on Google SSO user creation).
- **Remaining:**
  - `StudentProfile.id_proof_url` stores a plain external URL; move ID-proof uploads to private object storage (Cloudflare R2 / S3 / GCS) and serve admins short-lived presigned URLs (5-min expiry) logged in `AdminAuditLog`.
  - Add a self-service account deletion / anonymization and data export workflow in `/account`.

#### 10. Pagination, Leaderboard Aggregation & Structured Task Columns — 🟡 Partial
- **Files:** `yuvora/app/routers/pages.py`, `yuvora/app/services/leaderboard.py`, `yuvora/app/routers/api.py`, `yuvora/app/core/web.py`
- **Completed:**
  - **✅ `/explore` & `/talent` pagination** (`per_page=24`, clamped `[1, total_pages]`, query-preserving `partials/_pagination.html`) plus ID-scoped batch queries for `business_names` and `applicant_counts`.
  - **✅ SQL `GROUP BY` leaderboard aggregation + 30s TTL in-memory cache** (`app/services/leaderboard.py`) with automatic mutation invalidation.
- **Remaining:**
  - Promote `category`, `custom_category`, `work_mode`, and `deadline_date` to real indexed columns on `Task`, and paginate admin tabs / `/tasks` API.

#### 11. Permanent Test Suite, Dependency Auditing & CI — 🟡 Partial
- **Files:** `yuvora/tests/test_yuvora.py`, `yuvora/requirements.txt`, repo root
- **Completed:**
  - **✅ Permanent E2E suite** established in `yuvora/tests/test_yuvora.py`.
- **Remaining:**
  - Add `.github/workflows/ci.yml` running `ruff`, `py_compile`, `pytest`, and `pip-audit` on every pull request.
  - Separate direct dependencies (`requirements.in` or `pyproject.toml`) from pinned lockfiles for clean security patching.

#### 12. Observability, Structured JSON Logging & Alerting — ⬜ Remaining
- **Files:** `yuvora/main.py`, `yuvora/app/routers/payments.py`
- **Fix:**
  - Emit structured JSON access/error logs incorporating `X-Request-ID`, `user_id` (no PII), route, status code, and latency.
  - Wire **Sentry** (`sentry-sdk[fastapi]`) for immediate alerts on 5xx errors, Razorpay API failures, and webhook signature mismatches.
  - Expand `AdminAuditLog` with `ip_address` and optional `reason` text for compliance audits.

---

### P2 — Scale & Hardening (10k+ Users)

1. **Static Asset Extraction & Strict CSP (🟡 Partial):** Core CSS/JS (`yuvora/static/css/yuvora.css`, `motion.css`, `js/motion.js`) are extracted with content-hash cache-busting (`asset_url`, immutable `Cache-Control`) and `GZipMiddleware(minimum_size=500)`; remaining work is extracting page-specific inline scripts and enabling a strict `Content-Security-Policy` header.
2. **Spatial Indexing (PostGIS):** Enable PostgreSQL `earthdistance` + `cube` (or PostGIS `GEOGRAPHY(Point, 4326)` with a GiST index) for sub-millisecond radius queries without paid Maps API fees.
3. **Redis Rate Limiting, Caching & Background Workers (🟡 Partial):** In-memory 30s TTL `/leaderboard` caching is live; back `app/core/ratelimit.py` and `app/services/leaderboard.py` with Redis for multi-instance consistency, and offload transactional emails/WhatsApp notifications to an async worker (`arq` / `dramatiq`).
4. **CSRF/Token Auth Separation for JSON API:** If external/mobile clients consume `app/routers/api.py`, separate browser cookie auth from Bearer JWT/API-key auth so JSON API routes do not rely on cookie auth.

---

## Updated Execution Roadmap

1. **Completed — Pre-Deploy Hardening & Architecture Optimizations (Done ✅):** P0 #1 (Rate Limiting), P0 #2 (Security Headers + `X-Request-ID`), P0 #3 (Production `/docs`, `POST /users`, and demo lockdown), P0 #4 (`User.token_version` revocation + role `Max-Age`), P0 #5 partial (8 composite/filter indexes + Postgres pool tuning), P0 #6 partial (`render.yaml` explicit `ENV=production` & `COOKIE_SECURE=1`), P1 #7 (Razorpay order idempotency & `FOR UPDATE` row locks), modular `app/{core,services,routers}/` package layout, fingerprinted immutable `/static/` CSS/JS extraction + `GZipMiddleware`, SQL `GROUP BY` + 30s TTL-cached leaderboard, `/explore` & `/talent` pagination, and permanent `yuvora/tests/test_yuvora.py`.
2. **Before Live Paid Traffic (1–2 days):** Remaining P0 #5 (Alembic migrations in Render `preDeployCommand`) and remaining P0 #6 (upgrade Render web + Postgres from `free` to `starter` for always-on webhooks & daily backups).
3. **Public Launch Polish (1 week):** P1 #8 (Email verification/reset), P1 #9 (India DPDP Privacy/Terms + private ID-proof storage), P1 #10 (Pagination + structured columns), P1 #11 (`yuvora/tests/` `pytest` + CI), and P1 #12 (Structured JSON logs + Sentry).
4. **Scale (10k+ Users):** P2 static extraction + strict CSP, PostGIS spatial index, Redis rate limits/caching/workers, and Bearer API auth separation.
