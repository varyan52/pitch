# Taskora MVP — Spec, Schema & Build Notes

## Direction & UI Notes
- **Core concept:** Simple campus/local micro-gig & student-task board built for non-coder/vibe-coding clarity.
- **Backend priority:** Python + **FastAPI** + **Jinja2** server-rendered HTML + plain CSS + minimal vanilla JS (legacy-browser safe).
- **Database path:** Prototype with **SQLite** + **SQLAlchemy 2.0**, then swap `DATABASE_URL` to **PostgreSQL**.
- **Component sourcing:** Use **Uiverse** (plain HTML/CSS snippets, adapted for legacy browser fallbacks); skip Tailwind v4/SPA complexity until later.
- **Naming fix:** Use **`submissions`** instead of `deliverables` so revision history (`v1`, `v2`, `changes_requested`, `accepted`) stays separate from `tasks`.

## Build Sequence
1. Light CRUD API (FastAPI + SQLAlchemy)
2. Light UI (Jinja2 + legacy-friendly HTML/CSS/JS)
3. Real DB + idempotent demo seed (`seed.py`)
4. Bug hunt
5. Base security check
6. Razorpay (platform-collected to your account first; webhook-verified INR paise)
7. Mock client walkthrough & legacy-device testing

## Schema (Point 1 Updates Included)

### Auth & Profiles
- `users`: `id`, `role` (`student` | `business` | `admin`), `name`, `email`, `password_hash`, `created_at`
- `student_profiles` (1-to-1 `users`): `user_id`, `college_name`, `degree_or_stream`, `graduation_year`, `skills_text`, `portfolio_url`, `id_proof_url` (private), `verification_status` (`pending` | `verified` | `rejected`), `verified_by_admin_id`, `verified_at`
- `business_profiles` (1-to-1 `users`): `user_id`, `legal_name`, `display_name`, `address_line`, `city`, `state`, `pincode`, `gst_or_reg_number`, `contact_phone`, `website_url`, `verification_status` (`pending` | `verified` | `rejected`)
- `admin_profiles` (1-to-1 `users`): `user_id`, `admin_code`, `permission_level` (`reviewer` | `super_admin`)
- `admin_audit_logs`: `id`, `admin_id`, `action`, `target_type`, `target_id`, `created_at`

### Marketplace & Payments
- `tasks`: `id`, `business_id`, `title`, `description`, `budget_paise`, `status` (`open` | `assigned` | `submitted` | `completed` | `cancelled`), `created_at`
- `applications`: `id`, `task_id`, `student_id`, `pitch`, `status` (`applied` | `shortlisted` | `accepted` | `rejected`), `created_at` *(unique on `task_id, student_id`)*
- `submissions`: `id`, `task_id`, `student_id`, `version`, `submission_url`, `notes`, `status` (`draft` | `accepted` | `changes_requested`), `submitted_at`
- `payments`: `id`, `task_id`, `payer_id`, `amount_paise`, `currency` (`INR`), `razorpay_order_id`, `razorpay_payment_id`, `status` (`created` | `paid` | `failed` | `refunded`), `created_at`
- `notifications`: `id`, `user_id`, `message`, `is_read`, `created_at`