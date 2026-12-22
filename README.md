# Yuvora

Yuvora is a student micro-task marketplace concept connecting college students with businesses that need short, flexible projects. This repository includes a runnable FastAPI MVP under `yuvora/`; that implementation still uses the **Taskora** name in its UI and API title.

> **Prototype status:** This is an MVP for local demos and development, not a production marketplace. The payment flow is an integration prototype, not an escrow or settlement service. The separate `sources-of-truth/` notes document product and prototype context; they are not additional runnable apps.

## What’s included

- Server-rendered task marketplace and login pages using FastAPI and Jinja2
- API endpoints for users, profiles, tasks, applications, submissions, and notifications
- Student, business, and admin roles, with profile verification workflows
- Task assignment, submission review, and change-request flows
- SQLAlchemy persistence with SQLite by default
- Razorpay order creation and payment-signature verification
- Interactive API documentation at `/docs`

## Tech stack

- Python 3.11+
- FastAPI, Uvicorn, Jinja2
- SQLAlchemy
- SQLite by default
- Razorpay Python SDK

## Run locally

Open a terminal at the repository root, then:

```powershell
cd yuvora
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python seed.py
uvicorn main:app --reload
```

If PowerShell blocks virtual-environment activation, either allow it for the current terminal with `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`, or invoke Uvicorn directly as `.\.venv\Scripts\uvicorn.exe main:app --reload`.

Then open:

- Marketplace: <http://127.0.0.1:8000/>
- API docs: <http://127.0.0.1:8000/docs>
- Health check: <http://127.0.0.1:8000/health>

The app creates its database tables on startup. `python seed.py` adds demo users and marketplace data; it skips creating duplicate sample tasks if tasks already exist.

### Demo accounts

After seeding, use the password `demo1234`:

| Role | Email |
| --- | --- |
| Business | `chai@taskora.local` |
| Student | `aarav@taskora.local` |
| Admin | `admin@taskora.local` |

These are local demo credentials only. Do not reuse them outside a disposable development environment.

## Configuration

Set environment variables before starting the app:

| Variable | Purpose | Default |
| --- | --- | --- |
| `DATABASE_URL` | SQLAlchemy database connection URL | `sqlite:///./taskora.db` |
| `TASKORA_SECRET_KEY` | Signs session tokens | Development-only key |
| `RAZORPAY_KEY_ID` | Razorpay key ID, needed to create payment orders | Unset |
| `RAZORPAY_KEY_SECRET` | Razorpay secret, needed for payment verification | Unset |

For local development, the default SQLite database is created in the `yuvora/` directory. Set `TASKORA_SECRET_KEY` to a strong, private value and use Razorpay **test** credentials if you want to explore payments. Never commit real secrets or use the development secret in a deployed environment.

## Project layout

```text
.
├── README.md
├── sources-of-truth/       # Product and prototype reference notes
└── yuvora/
    ├── main.py              # FastAPI app, web routes, and API endpoints
    ├── models.py            # SQLAlchemy models
    ├── schemas.py           # Request/response validation
    ├── database.py          # Database connection and sessions
    ├── security.py          # Password hashing, sessions, and CSRF tokens
    ├── seed.py              # Demo data
    ├── requirements.txt
    └── templates/           # Jinja2 HTML pages
```

## Current limitations

- The web UI and demo seed data use the legacy **Taskora** name.
- The database uses `create_all` at startup; there is no migration workflow yet.
- Set up production-grade authentication, authorization, secrets management, database migrations, monitoring, and payment-provider requirements before deploying.
- The payment integration does not make this app a regulated escrow or funds-holding service.

## License

No license has been specified yet. All rights reserved unless a license is added to this repository.
