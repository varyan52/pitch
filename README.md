# Yuvora

Yuvora is a student micro-task marketplace connecting college students (with a Tier-2/3 Indian college focus) with local businesses that need short, flexible projects. The runnable FastAPI application lives under `yuvora/` and is configured for Render Blueprint deployment via `render.yaml`.

> **Non-escrow model:** Yuvora does **not** hold or escrow student wages. Businesses pay Yuvora a small platform finder's fee (via Razorpay or optional UPI fallback) to unlock a matched student's direct contact and payment details, pay the student directly off-platform (student UPI QR or Cash on-site), and finalize the task using a 6-digit on-site Student OTP.

## Core features

- **Non-escrow finder's-fee unlock & direct student pay:** Razorpay checkout (with idempotent order reuse and PostgreSQL row locks) + optional Yuvora UPI QR fallback unlocks accepted student contact details and renders either the student's direct UPI QR/link or an explicit Cash on-site default.
- **On-site 6-digit Student OTP finalization:** Businesses generate a hashed, time-limited completion OTP only after match unlock; students enter the OTP on-site after being paid directly to mark the task finalized.
- **"Near me" location-closeness matching (`app/services/geo.py`):** Permission-first GPS (never auto-prompted) and city/campus presets (campuses + cities for students, cities only for businesses), ~1.1 km (`2dp`) coordinate rounding for student privacy, radius filters, and proximity ranking prioritizing nearby On-site/Hybrid tasks above Remote tasks.
- **Public PII-free Leaderboard (`/leaderboard`, `/api/leaderboard`):** Publicly accessible rankings for top students and businesses backed by SQL `GROUP BY` aggregations + 30s TTL in-memory cache (`app/services/leaderboard.py`) with `?verified=1` filtering and zero emails, phones, street addresses, or payment handles exposed.
- **Auth & account security:** Argon2id password hashing, password strength rules (8–128 chars, uppercase, lowercase, digit), Google SSO (`/auth/google/login`), CSRF tokens on all web forms, and `User.token_version` server-side session revocation on logout and password change (12h admin / 7d student & business cookie lifetime).
- **Live & server-side moderation (`app/services/moderation.py`):** Fast, zero-dependency English + Indian/Hinglish offensive-term and scam-bait moderation on `POST /api/moderate` and all task/application/submission/profile write endpoints.
- **Role-based dashboards & legal safeguards:** Student, business, and admin verification workflows, required student skills/city, business legal safeguards (legal name, full address, 6-digit Indian pincode, 10-digit phone) enforced before posting tasks, custom `"Other"` task categories, and paginated `/explore` & `/talent` browsing.
- **Pre-deploy security & performance hardening:** HTTP security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, conditional `Strict-Transport-Security`, `X-Request-ID`), `GZipMiddleware`, fingerprinted immutable `/static/` CSS/JS assets, sliding-window rate limiting (`app/core/ratelimit.py`), production lockdown (`/docs`, `/redoc`, `/openapi.json` disabled, demo hints hidden, `POST /users` admin-gated), 8 composite/filter DB indexes, and PostgreSQL connection pool tuning.

## Tech stack

- Python 3.11+
- FastAPI, Uvicorn, Starlette, Jinja2
- SQLAlchemy 2.x (SQLite locally via `yuvora/yuvora.db`, PostgreSQL via `DATABASE_URL` in production)
- Argon2id (`pwdlib`), PyJWT, Authlib (Google SSO)
- Razorpay Python SDK & `segno` (inline SVG UPI QR codes)

## Run locally

Open a terminal at the repository root, then:

```powershell
cd yuvora
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python seed.py
python scripts/demo_data.py
uvicorn main:app --reload
```

To run the end-to-end verification suite from `yuvora/`:

```powershell
python tests/test_yuvora.py
```

If PowerShell blocks virtual-environment activation, allow it for the current terminal with `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`, or invoke Uvicorn directly as `.\.venv\Scripts\uvicorn.exe main:app --reload`.

Then open:

- Marketplace: <http://127.0.0.1:8000/>
- Public leaderboard: <http://127.0.0.1:8000/leaderboard>
- Interactive API docs (development only): <http://127.0.0.1:8000/docs>
- Health & readiness checks: <http://127.0.0.1:8000/health> and <http://127.0.0.1:8000/readyz>

The app automatically creates tables, applies schema migrations, and builds indexes on startup. `python seed.py` seeds core demo accounts/tasks idempotently (via `scripts/seed.py`), and `python scripts/demo_data.py` adds additional sample users and tasks (`python scripts/demo_data.py --remove` removes them cleanly).

### Demo accounts

After running `seed.py` and `demo_data.py`, all demo accounts use password `demo1234`:

| Role | Email |
| --- | --- |
| Admin | `admin@yuvora.local` |
| Student (sample) | `ananya@sample.yuvora.test` |
| Business (sample) | `freshbasket@sample.yuvora.test` |

Core seeded accounts (`aarav@yuvora.local`, `meera@yuvora.local`, `rohan@yuvora.local`, `chai@yuvora.local`, `print@yuvora.local`) also use `demo1234`. These are local demo credentials only; demo login hints are automatically hidden when `ENV=production`.

## Configuration

Copy `yuvora/.env.example` to `yuvora/.env` for local development (never commit `.env` or `*.db`):

| Variable | Purpose | Local default |
| --- | --- | --- |
| `ENV` | Runtime environment (`development` or `production`) | `development` |
| `COOKIE_SECURE` | Require HTTPS-only cookies and HSTS (`1` in prod, `0` locally) | `0` (`1` in prod) |
| `DATABASE_URL` | SQLAlchemy DB URL (PostgreSQL in prod, SQLite fallback locally) | `sqlite:///.../yuvora/yuvora.db` |
| `YUVORA_SECRET_KEY` | Signs JWT sessions (required, 32+ chars in production) | Development-only key |
| `RAZORPAY_KEY_ID` | Razorpay API key ID (`rzp_test_...` for test mode) | Unset |
| `RAZORPAY_KEY_SECRET` | Razorpay API key secret | Unset |
| `RAZORPAY_WEBHOOK_SECRET` | Verifies Razorpay `/payments/webhook` signatures | Unset |
| `FINDER_FEE_PERCENT` | Platform finder's fee percentage (`1`–`100`) | `10` |
| `MIN_FINDER_FEE_PAISE` | Minimum finder's fee in paise | `100` |
| `OTP_TTL_MINUTES` | On-site completion OTP lifetime in minutes (`1`–`1440`) | `60` |
| `UPI_ID` / `UPI_NAME` | Optional Yuvora UPI fallback for finder's-fee QR | Unset / `Yuvora` |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | Enables "Continue with Google" SSO when both are set | Unset |
| `DISABLE_RATE_LIMIT` | Set `1` to bypass in-memory rate limits during automated tests | `0` |

## Deploy on Render

This repository includes a Render Blueprint at [`render.yaml`](render.yaml) defining the `yuvora` Python web service and `yuvora-db` PostgreSQL database with `ENV=production`, `COOKIE_SECURE=1`, and auto-generated `YUVORA_SECRET_KEY`.

1. Connect the repository in Render (**New → Blueprint**) and select `render.yaml`.
2. Fill in the secret environment variables (`RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`, and optionally `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `UPI_ID`).
3. Configure your Razorpay webhook URL to `https://<your-render-domain>/payments/webhook` and Google OAuth redirect URI to `https://<your-render-domain>/auth/google/callback`.
4. Before accepting live paid traffic, upgrade `yuvora` and `yuvora-db` in `render.yaml` from `plan: free` to at least `plan: starter` for always-on webhook uptime and automated database backups.

## Project layout

```text
.
├── README.md
├── enterprise_readiness_review.md
├── render.yaml                      # Render Blueprint (web service + PostgreSQL)
├── sources-of-truth/                # Product and prototype reference notes
└── yuvora/
    ├── main.py                      # FastAPI entrypoint, lifespan, GZip, security headers, /static
    ├── seed.py                      # Backwards-compatible entrypoint delegating to scripts/seed.py
    ├── requirements.txt             # Pinned Python dependencies
    ├── .env.example                 # Documented environment variable template
    ├── app/
    │   ├── core/
    │   │   ├── database.py          # DB engine (SQLite/PostgreSQL), pool tuning, schema migrations
    │   │   ├── models.py            # SQLAlchemy ORM models & composite/filter indexes
    │   │   ├── schemas.py           # Pydantic request/response validation & legal safeguards
    │   │   ├── security.py          # Argon2id hashing, password strength, JWT sessions & CSRF
    │   │   ├── ratelimit.py         # Thread-safe sliding-window rate limiter
    │   │   └── web.py               # Template env, content-hash asset_url, auth/CSRF deps, categories
    │   ├── services/
    │   │   ├── geo.py               # Haversine math, 2dp privacy rounding, proximity ranking, presets
    │   │   ├── moderation.py        # Zero-dependency English + Indian/Hinglish content moderation
    │   │   └── leaderboard.py       # SQL GROUP BY leaderboard aggregation + 30s TTL cache
    │   └── routers/
    │       ├── auth.py              # Email/password login, signup, logout revocation, Google SSO
    │       ├── pages.py             # Server-rendered pages (home, explore, talent, task, leaderboard)
    │       ├── actions.py           # Task lifecycle, location update/clear, on-site OTP generate/verify
    │       ├── dashboard.py         # Student, business, and admin dashboards & account settings
    │       ├── payments.py          # Non-escrow Razorpay finder's fee, webhooks, UPI QR helpers
    │       └── api.py               # Admin JSON API, public /api/leaderboard, live /api/moderate
    ├── static/
    │   ├── css/                     # Fingerprinted stylesheets (yuvora.css, motion.css)
    │   └── js/                      # Student-only motion script (motion.js)
    ├── templates/
    │   ├── layouts/                 # Shared base layout (base.html)
    │   ├── partials/                # Reusable macros, FAQ, updates, motion, pagination
    │   ├── auth/                    # Login, signup, Google SSO finish
    │   ├── legal/                   # Privacy, terms, refunds, contact
    │   ├── dashboard/               # Role dashboards, account settings, notifications
    │   ├── tasks/                   # Explore, post task, task detail, checkout & payment history
    │   └── public/                  # Landing, about, FAQ, leaderboard, talent, profiles, error
    ├── scripts/
    │   ├── seed.py                  # Idempotent Tier-2/3 + Pune demo data seeder
    │   └── demo_data.py             # Extended sample dataset (--remove supported)
    └── tests/
        └── test_yuvora.py           # Permanent E2E verification suite
```

## License

No license has been specified yet. All rights reserved unless a license is added to this repository.
