# Yuvora — Enterprise Readiness Review

**Review Date:** 2026-12-28  
**Scope:** `yuvora/` FastAPI application (`main.py`, `auth.py`, `security.py`, `database.py`, `models.py`, `payments.py`, `api.py`, `pages.py`, `actions.py`, `dashboard.py`, `web.py`, `geo.py`, `moderation.py`, `templates/`) and `render.yaml`  
**Overall Readiness Verdict:** **MVP / Pilot Ready — Not Yet Enterprise / High-Scale Production Ready**

Yuvora has a strong MVP security and product foundation: Argon2id password hashing, CSRF protection on web forms, HMAC-verified Razorpay non-escrow finder's-fee payments, hashed on-site OTP finalization, privacy-gated contact/UPI details, ~1.1 km student location rounding, business legal safeguards, and live + server-side Indian/Hinglish moderation. Moving from a college-town pilot to enterprise/production scale requires closing the **P0 security, database, compliance, and Render infrastructure gaps** detailed below.

---

## Executive Scorecard

| Domain | Status | Summary |
| :--- | :--- | :--- |
| **1. Authentication & Session Security** | 🟡 Partial | Argon2id + password strength + Google SSO ready; missing rate limiting, email verification, password reset, and server-side session revocation. |
| **2. Application & API Security** | 🔴 Needs Work | Web CSRF is solid, but no HTTP security headers, no rate limiting, public `/docs` enabled, and unauthenticated `POST /users` JSON endpoint. |
| **3. Payments & Financial Integrity** | 🟢 Strong MVP | Non-escrow model avoids RBI PA licensing; HMAC verification + webhook verification + `FOR UPDATE` on order creation; needs order idempotency & paid-tier uptime for webhooks. |
| **4. Database, Migrations & Scale** | 🔴 Needs Work | Postgres + SQLite fallback works, but ad-hoc `_MIGRATIONS`, missing composite indexes, no pool tuning, and unbounded Python-filtered queries. |
| **5. Privacy & Compliance (India DPDP)** | 🟡 Partial | Great PII gating on tasks/leaderboard and student coord rounding; missing ToS/Privacy consent, account deletion/export, and private ID-proof storage. |
| **6. Deployment & Infrastructure (Render)** | 🟡 Pilot Only | `render.yaml` uses `free` web & DB plans (DB expires in 30d, web sleeps after 15m idle); no explicit `ENV=production` or automated backups. |
| **7. Observability, Testing & CI/CD** | 🔴 Needs Work | `/health` and `/readyz` exist; missing structured logging, request IDs, Sentry alerting, permanent `tests/` suite, and GitHub Actions CI. |

---

## Detailed Findings & Remediation Plan

### P0 — Must Fix Before Public / Paid Launch

#### 1. Add Rate Limiting on Auth, OTP, Payments & Moderation
- **Files:** `yuvora/auth.py`, `yuvora/api.py`, `yuvora/actions.py`, `yuvora/payments.py`
- **Risk:** Brute-force attacks against `/login`, automated spam account creation on `/signup` and `POST /users`, distributed OTP guessing across tasks, and Razorpay order creation spam.
- **Fix:** Add `slowapi` (or an ASGI token-bucket middleware backed by Redis in prod, in-memory fallback in dev) with strict per-IP and per-account limits:
  - `/login`: 10/min per IP, 5/min per email
  - `/signup` & `POST /users`: 5/min per IP
  - `/tasks/{id}/otp/verify`: 5/min per user
  - `/tasks/{id}/create-payment-order`: 5/min per task
  - `/api/moderate` & `/location/update`: 30/min per user

#### 2. Add HTTP Security Headers Middleware
- **File:** `yuvora/main.py`
- **Risk:** No `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, `Strict-Transport-Security`, or `Content-Security-Policy` headers are returned.
- **Fix:** Add a Starlette middleware in `main.py` setting:
  - `X-Content-Type-Options: nosniff`
  - `X-Frame-Options: DENY`
  - `Referrer-Policy: strict-origin-when-cross-origin`
  - `Permissions-Policy: geolocation=(self), camera=(), microphone=()`
  - `Strict-Transport-Security: max-age=31536000; includeSubDomains` (when `SECURE_COOKIES=True`)
  - Phase in `Content-Security-Policy` (Report-Only first, then enforce after moving inline scripts/styles out of `base.html` and `_motion.html`).

#### 3. Lock Down Production API Surface & Demo Accounts
- **Files:** `yuvora/main.py:48`, `yuvora/api.py:67-86`, `yuvora/auth.py:228-232`
- **Findings:**
  1. `FastAPI(title="Yuvora API")` exposes `/docs`, `/redoc`, and `/openapi.json` publicly in production.
  2. `POST /users` in `api.py` is unauthenticated, has no CSRF check, and bypasses web signup UX — allowing bots to register accounts directly.
  3. `login_page()` in `auth.py` surfaces demo account quick-login hints whenever seeded demo emails exist in the DB.
- **Fix:**
  - Set `docs_url=None, redoc_url=None, openapi_url=None` when `IS_PRODUCTION` is `True`.
  - Gate `POST /users` behind `ADMIN` (matching the rest of `api.py`) or require CSRF + rate limiting.
  - Only pass `demos` in `auth.py:login_page()` when `not IS_PRODUCTION`.

#### 4. Session Revocation & Cookie Lifetime Hygiene
- **Files:** `yuvora/security.py:66-85`, `yuvora/auth.py:62-71`, `yuvora/auth.py:249-255`, `yuvora/models.py:18-24`
- **Risk:** Session cookies are set without `max_age` (browser session cookie), while the JWT inside is valid for 7 days and stateless. Calling `/logout` or changing a password does **not** invalidate a previously captured JWT.
- **Fix:**
  - Add `token_version: Mapped[int]` (default `1`) to `User`, embed `"tv": user.token_version` in the JWT payload, and verify `payload["tv"] == user.token_version` in `web.current_user()`.
  - Increment `user.token_version` on password change, forced logout, or admin suspension.
  - Set explicit `max_age=7 * 86400` on `SESSION_COOKIE` (or shorter idle timeout for `admin` accounts, e.g. 12 hours).

#### 5. Replace Ad-Hoc `_MIGRATIONS` with Alembic & Add Composite Indexes
- **Files:** `yuvora/database.py:66-115`, `yuvora/models.py`
- **Risk:**
  1. `ensure_schema()` runs `Base.metadata.create_all()` + raw `ALTER TABLE` on app startup with no distributed lock — multi-worker deployments can race on startup, and column type changes/constraints/rollbacks are unsupported.
  2. Missing composite indexes cause full table scans on `/explore`, `/leaderboard`, `/dashboard`, and payment/OTP checks.
- **Fix:**
  - Initialize **Alembic** (`alembic init`) and run `alembic upgrade head` in Render's `preDeployCommand` / release step instead of mutating schema inside app lifespan.
  - Add composite indexes:
    - `tasks(status, created_at)` and `tasks(lat, lng)`
    - `applications(task_id, status)`
    - `payments(task_id, status, payment_type)`
    - `task_otps(task_id, student_id, is_active)`
    - `notifications(user_id, is_read)`
    - `student_profiles(verification_status)` and `business_profiles(verification_status)`
  - Configure Postgres pool settings in `database.py` (`pool_size=5`, `max_overflow=10`, `pool_recycle=1800`, `pool_timeout=30`).

#### 6. Upgrade Render Deployment Config Beyond Free Tier for Live Traffic
- **File:** `render.yaml`
- **Findings:**
  - `yuvora-db` is `plan: free` — Render free Postgres databases expire after 30 days and have **no automated backups or point-in-time recovery (PITR)**.
  - `yuvora` web service is `plan: free` — spins down after 15 minutes of inactivity (30–60s cold start), which can cause **Razorpay webhooks (`/payments/webhook`) to time out** and miss payment captures.
  - `ENV=production` and `COOKIE_SECURE=1` are not explicitly declared in `render.yaml` (currently relying on Render's implicit `RENDER` env var).
- **Fix:**
  - Explicitly add `ENV: production` and `COOKIE_SECURE: "1"` in `render.yaml`.
  - Keep `/health` for Render liveness and wire external uptime monitoring to `/readyz`.
  - Before accepting real money (live Razorpay keys), move both `yuvora` and `yuvora-db` to at least Render **Starter** (`plan: starter`) for always-on webhook reliability and automated daily DB backups.

---

### P1 — Required for Early Growth & Trust

#### 7. Payment Order Idempotency & Concurrency Hardening
- **File:** `yuvora/payments.py:210-306`
- **Findings:**
  - `create_order` creates a brand-new Razorpay order on every click even if an unpaid `"created"` order already exists for the same task and amount.
  - `verify()` does not lock the `Payment`/`Task` row with `with_for_update()` (Postgres), leaving a narrow race window if `/payments/verify` and `/payments/webhook` arrive simultaneously.
- **Fix:**
  - Reuse an existing `"created"` `finder_fee` order if its `amount_paise` matches `finder_fee_paise(task.budget_paise)` (or cancel/expire stale ones).
  - Use `with_for_update()` on `Payment` inside `verify()` and `webhook()` before calling `mark_paid()`.

#### 8. Email Verification & Password Reset Flow
- **Files:** `yuvora/auth.py`, `yuvora/dashboard.py`
- **Risk:** Users can register with typos or someone else's email address (blocking that person from signing up), and users who forget their password have no self-service recovery.
- **Fix:** Integrate a transactional email provider (Resend / Postmark / AWS SES) with time-limited signed verification & reset tokens (15–30 min TTL, single-use via `token_version` or token hash table).

#### 9. India DPDP Act 2023 Compliance & Private ID-Proof Storage
- **Files:** `yuvora/models.py:39`, `yuvora/templates/signup.html`, `yuvora/templates/admin_dashboard.html`
- **Findings:**
  - `StudentProfile.id_proof_url` stores a plain external URL; student ID documents should not sit on public unauthenticated links.
  - No Terms of Service / Privacy Policy pages or recorded consent timestamp on signup.
  - No self-service account deletion / data export workflow.
- **Fix:**
  - Upload ID proofs to private object storage (Cloudflare R2 / S3 / GCS) and serve admins short-lived presigned URLs (5-min expiry) logged in `AdminAuditLog`.
  - Add `/privacy` and `/terms` pages, require explicit consent on `/signup` (storing `terms_accepted_at`), and add an account deletion / anonymization flow in `/account`.

#### 10. Pagination & Structured Task Columns
- **Files:** `yuvora/pages.py`, `yuvora/api.py`, `yuvora/web.py`
- **Risk:** `GET /explore`, `GET /talent`, `GET /tasks`, `GET /leaderboard`, and admin `/dashboard` fetch all rows and filter/parse `Category:`, `Work mode:`, `Deadline:` from `Task.description` in Python. Performance will degrade linearly past ~1,000 tasks.
- **Fix:**
  - Promote `category`, `custom_category`, `work_mode`, and `deadline_date` to real indexed columns on `Task`.
  - Add pagination (`page`, `per_page`, max 50) to `/explore`, `/talent`, `/tasks`, `/leaderboard`, and admin tabs.

#### 11. Permanent Test Suite, Dependency Auditing & CI
- **Files:** `yuvora/requirements.txt`, repo root
- **Fix:**
  - Move the 14-group verification suite (`verify_yuvora.py`) into `yuvora/tests/` using `pytest`.
  - Add `.github/workflows/ci.yml` running `ruff`, `py_compile`, `pytest`, and `pip-audit` on every pull request.
  - Separate direct dependencies (`requirements.in` or `pyproject.toml`) from pinned lockfiles so security updates are clean.

#### 12. Observability, Structured Logging & Alerting
- **File:** `yuvora/main.py`, `yuvora/payments.py`
- **Fix:**
  - Emit structured JSON logs with `request_id`, `user_id` (no PII), route, status code, and latency.
  - Wire **Sentry** (`sentry-sdk[fastapi]`) for immediate alerts on 5xx errors, Razorpay API failures, and webhook signature mismatches.
  - Expand `AdminAuditLog` with `ip_address` and optional `reason` text for compliance audits.

---

### P2 — Scale & Hardening (10k+ Users)

1. **Static Asset Extraction & Strict CSP:** Move inline CSS/JS out of `base.html` and `_motion.html` into fingerprinted `/static/` files (`app.css`, `student-fx.js`, `geo.js`, `moderation.js`) to cut HTML payload by ~25 KB/request and unlock strict CSP.
2. **Spatial Indexing:** Enable PostgreSQL `earthdistance` + `cube` (or PostGIS `GEOGRAPHY(Point, 4326)` with a GiST index) for sub-millisecond radius queries without paid Maps API fees.
3. **Redis Caching & Background Workers:** Cache `/leaderboard` & `/api/leaderboard` for 60s, back rate limits with Redis, and offload transactional emails/WhatsApp notifications to an async worker (`arq` / `dramatiq`).
4. **CSRF/Token Auth Separation for JSON API:** If external/mobile clients will consume `api.py`, separate browser cookie auth from Bearer JWT/API-key auth so JSON API routes don't rely on cookie auth.

---

## Recommended Execution Order

1. **Pre-Deploy Hardening (1–2 days):** P0 items #2 (Security Headers), #3 (Hide `/docs` + lock `POST /users` + hide demo logins in prod), #4 (`token_version` revocation), and #6 (`render.yaml` explicit `ENV=production` & `COOKIE_SECURE=1`).
2. **Pre-Paid-Launch (2–3 days):** P0 items #1 (Rate Limiting), #5 (Alembic + composite indexes + Postgres pool tuning), and P1 #7 (Razorpay order idempotency & row locks).
3. **Public Launch Polish (1 week):** P1 items #8 (Email verification/reset), #9 (DPDP Privacy/Terms + private ID-proof storage), #10 (Pagination + structured columns), #11 (`yuvora/tests/` + CI), and #12 (Structured logs + Sentry).
