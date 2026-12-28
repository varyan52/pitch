# Yuvora Implementation Progress

**Swarm:** Yuvora Escrow (Razorpay Route) & Disputes (Gemini Neon High)  
**Status:** Core build + 15 QA Polish items + Pre-Deploy Hardening + Legal & Compliance + Restructuring & Performance Optimizations + Responsive/Legacy UI + 16.7% Skim Rate + AI Task Brief Builder + AI College ID Pre-Verification + **Escrow ("Enforce by Fear") via Razorpay Route (`83.3%` student / `16.7%` platform), 48h Ghosting Guardrail & Admin Disputes Dashboard** (**19/19 test groups passing**, `sous-chef` high-risk audit clean) · Live at `https://yuvora-ton3.onrender.com`

---

## Completed Milestones
- [x] PostgreSQL + Razorpay Checkout + on-site Student OTP finalization
- [x] "Near me" location-closeness matching (31 Tier-2/3 + Pune presets) & public `/leaderboard`
- [x] Student-only Calm-default motion & Party Mode isolation, password strength meter, `AuthlibDeprecationWarning` filter, `pip` pin removal
- [x] 15 Pre-Deploy QA Polish items (full-height auth layout, zero `example.com`/`.env`/`Taskora` leaks, aligned badges, Google SSO, GPS fix, required Student Skills/City, separate Business city list, Business legal safeguards, `"Other"` category + live/server-side Indian/Hinglish moderation, admin verification hyperlinks, `enterprise_readiness_review.md`)
- [x] Pre-Deploy Hardening Pass (rate limiting, HTTP security headers + `X-Request-ID`, prod `/docs` & demo lockdown, `User.token_version` session revocation + role-scoped cookie `Max-Age`, 8+ composite DB indexes, Postgres pool tuning, Razorpay order idempotency & Postgres `FOR UPDATE` locks)
- [x] Legal & Compliance Pages (`/privacy`, `/terms`, `/refunds`, `/refund-policy`, `/contact`, site-wide footer + auth links, explicit signup consent stamped in `User.terms_accepted_at`)
- [x] Expanded Geo-Clustered Idempotent Seeder (`23` students, `12` businesses, `30` tasks across 8 India clusters, safe existing-admin reuse) & Uncropped Centered UPI QR (`segno omitsize=True` `viewBox` SVG + `.upi-panel`)
- [x] **Codebase Restructuring & Performance Optimizations:** `app/{core,services,routers}/`, `static/{css,js}/` (SHA-256 cache-busting + immutable headers), categorized `templates/`, `scripts/`, permanent `tests/test_yuvora.py`, `GZipMiddleware`, SQL `GROUP BY` + 30s TTL-cached leaderboard, and 18-per-page pagination on `/explore` & `/talent`
- [x] **Tablet, Phone & Legacy-Browser Responsive UI:** 3/2/1-column `.card-grid` with legacy flexbox fallbacks, solid CSS fallbacks before `color-mix()`/`min()`/`100dvh`, >=44px tap targets, ES5-safe JS
- [x] **16.7% Platform Commission / 83.3% Student Payout:** Default `FINDER_FEE_PERCENT=16.7` across `payments.py`, `render.yaml`, `.env.example`, `scripts/seed.py`, legal pages, and live checkout/post-task previews
- [x] **GenAI Task Brief Builder (`POST /api/ai/generate-task`)** & **AI Student/College ID Pre-Verification (`POST /students/id-check`, `POST /admin/students/{id}/ai-verify`)** via Gemini 2.5 Flash + resilient offline fallbacks
- [x] **Escrow ("Enforce by Fear") via Razorpay Route, 48h Ghosting Auto-Release & Admin Disputes Dashboard:**
  - 100% upfront escrow deposit (`amount_paise == task.budget_paise`) with `83.3%` held for student (`student_payout_paise`) and `16.7%` Yuvora commission (`platform_fee_paise`), backed by Razorpay Route `on_hold` transfers (`RAZORPAY_ROUTE_ENABLED`) with seamless Test Mode fallback and live-key fail-closed refunds.
  - Atomic escrow release on on-site 6-digit OTP verification, business submission approval (`POST /tasks/{id}/escrow/approve-release` & `accept_submission`), or **48-hour remote ghosting auto-release** (`auto_release_at`, paused on revision requests, hard-blocked on open disputes).
  - In-app **Raise a Dispute (Freeze Escrow)** (`POST /tasks/{id}/dispute`) and **Admin Disputes & Escrow Holds Dashboard** (`/dashboard#disputes`, `POST /admin/disputes/{id}/resolve` supporting `release_student`, `refund_business`, and `dismiss` with required notes + `AdminAuditLog`), plus optional student `razorpay_account_id` (`acc_...`), full escrow legal/UI rewrite across all templates, and idempotent seeded escrow & dispute rows (**19/19 verification groups passing**).

---

## Render Deployment Checklist
- [x] **Step 1:** Push branch to GitHub
- [x] **Step 2:** Create/Apply Blueprint on Render (`https://yuvora-ton3.onrender.com` live)
- [x] **Step 3:** Fill in Render secrets (`RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, etc.) — *optional: add `GEMINI_API_KEY` for live Gemini Vision OCR & LLM brief generation*
- [x] **Step 4:** Wire external callbacks (Razorpay Webhook `/payments/webhook` + Google SSO callback `/auth/google/callback`)
- [x] **Step 5:** Create real admin account & seed demo data into Render Postgres via External Database URL
- [x] **Step 6:** Push prior commit, verify `FINDER_FEE_PERCENT` in Render Environment, re-run `seed.py`, and run live smoke test on `https://yuvora-ton3.onrender.com`
- [x] **Step 7 — Escrow ("Enforce by Fear") Architecture & India Compliance Spec:**
  - Locked in **Razorpay Route (`on_hold` linked-account transfers)** on Razorpay's RBI-regulated nodal account (with Test Mode / `simulated_route` fallback when `RAZORPAY_ROUTE_ENABLED=false`).
  - Locked in **100% upfront deposit (`83.3%` student payout / `16.7%` Yuvora commission)**, **48h remote submission auto-release guardrail** (`ESCROW_AUTO_RELEASE_HOURS=48`), and **Dispute Freeze + Admin Arbitration**.
- [x] **Step 8 — Backend Escrow Engine, Release Gates & Dispute Freeze (`models.py`, `database.py`, `schemas.py`, `payments.py`, `actions.py`, `api.py`, `pages.py`, `dashboard.py`, `scripts/seed.py`):**
  - Implemented `Dispute` model, escrow columns + dialect-safe Postgres/SQLite migrations (`ensure_schema()`), `escrow_breakdown()`, `release_escrow()`, `refund_escrow()` (live-key fail-closed), `process_due_auto_releases()`, `POST /tasks/{id}/escrow/approve-release`, `POST /tasks/{id}/dispute`, `POST /admin/disputes/{id}/resolve`, `POST /admin/escrow/process-auto-releases`, `refund.processed`/`transfer.processed` webhooks, and updated idempotent escrow + disputes seeding.
  - Audited by `sous-chef` (high-risk financial/concurrency/RBAC audit) with all 6 findings resolved.
- [x] **Step 9 — UI Escrow States, Admin Disputes Dashboard & Legal Policy Rewrite:**
  - Updated `pay.html`, `task_detail.html`, `post_task.html`, `payments.html`, `admin_dashboard.html` (Disputes & Escrow Holds Dashboard `#disputes`), `student_dashboard.html` (escrow badges + optional `razorpay_account_id`), `business_dashboard.html`, `dash.html`, `_faq.html`, `about.html`, `index.html`, `legal/{terms,refunds,privacy,contact}.html`, and `yuvora.css` — zero stale non-escrow / off-platform payment copy remaining.
- [ ] **Step 10 — Escrow Test Suite, DB Migration & Render Redeploy:**
  - [x] Expanded `yuvora/tests/test_yuvora.py` to **19 verification groups** (covering 100% upfront escrow, 83.3%/16.7% math, OTP & approval release, 48h auto-release, dispute freeze & RBAC, all 3 admin dispute resolutions, Razorpay Route mocking, live-key refund fail-closed, webhook replay idempotency, schema migrations, 2x seed idempotency, and UI/legal hygiene) — **ALL 19/19 GROUPS PASSING** + `py_compile` clean across all 27 Python files.
  - [ ] Push latest commit (including `progress.md` and Escrow/Disputes code) to GitHub, confirm `RAZORPAY_ROUTE_ENABLED=false` & `ESCROW_AUTO_RELEASE_HOURS=48` in Render Environment, add `refund.processed` and `transfer.processed` to Razorpay Webhook events, re-run `seed.py` against Render Postgres, and smoke-test escrow + `#disputes` live on `https://yuvora-ton3.onrender.com`.

---

## To-Do Roadmap (Merged from Deck #1, Revised Deck #2 & Enterprise Audit)

### Track A — Months 0–3: Prove the Need & Close Safety/PRD Gaps *(Deck #2 Slides 2, 3, 5, 12, 13)*
- [ ] **Field Discovery & Concierge Proof (Non-Code)** *(Deck #2 Slides 2, 13)*: Interview **30 business owners + 30 students** in Chhatrapati Sambhajinagar and get **10 business owners to pay for real test tasks** before scaling features.
- [ ] **Hard Verification Gate Before Posting or Applying** *(Deck #2 Slide 3)*: Require `verification_status == "verified"` before businesses can publish tasks or students can apply (with an admin config toggle for smooth pilot onboarding).
- [ ] **Explicit 18+ Eligibility Check** *(Deck #1 Slides 1–3, Deck #2 Slide 3)*: Add an explicit 18+ age & active-student attestation checkbox + `age_18_confirmed_at` timestamp on student signup.
- [ ] **Two-Sided Ratings, Reviews & Safety Prompts** *(Deck #2 Slides 3, 11, 12)*:
  - [x] In-app **Dispute Freeze & Admin Disputes Dashboard** (`POST /tasks/{id}/dispute`, `/dashboard#disputes`, `POST /admin/disputes/{id}/resolve`, `AdminAuditLog`).
  - [ ] Mutual 1–5 star ratings + short reviews after task closure, admin account-block button on dispute cards, and public-place/remote safety prompt on on-site task briefs.
- [x] **Remote Task Closure Flow (Beyond On-Site 6-Digit OTP)** *(Deck #2 Slides 5 & 12 + Step 8 Escrow)*: Implemented online closure rail for `Remote` tasks (Student submits deliverable → Business clicks Approve & Release Escrow OR 48h ghosting auto-release triggers if no dispute is raised).
- [ ] **Chhatrapati Sambhajinagar Pilot Corridor** *(Deck #1 & Deck #2 footer/Slides 2, 11, 13)*: Add Chhatrapati Sambhajinagar city & local campuses (GECA, MIT Aurangabad, MGM, BAMU, PES) to `app/services/geo.py` and `scripts/seed.py`.
- [ ] **Private Student ID Storage & Online Task Deliverable Uploads (Cloudflare R2 / S3)** *(Deck #2 Slides 3, 6, 8 + User Todo)*: Direct browser-to-R2 presigned `PUT`/`GET` uploads (10 GB free, $0 egress, 15 MB cap, MIME allowlist, 30-day expiry) so neither ID proofs nor deliverables bloat Postgres or sit on public URLs.
- [ ] **Email Verification & Password Reset** *(Deck #2 Slides 3, 6, 8 + P1 #8)*: Transactional email provider (Resend / Postmark / SES) with short-lived single-use verification & reset tokens.
- [ ] **Legal, CA & India DPDP Act Review** *(Deck #2 Slides 12, 13)*: Complete lawyer & CA review (including Razorpay Route KYC activation) well ahead of live paid scale and full **DPDP Act compliance (May 2027)**; add self-service account deletion/export in `/account`.

### Track B — Months 4–9: Pilot Liquidity, Retention & Anti-Bypass *(Deck #1 Slides 1, 4, 6, 8 + Deck #2 Slides 9–13)*
- [ ] **Student Supply Cap / Waitlist Gate** *(Deck #2 Slides 11, 12)*: Admin toggle (`MAX_ACTIVE_STUDENTS` / waitlist mode) to *"cap student sign-ups; sell to businesses first"* so students don't join an empty task board and churn.
- [ ] **1-Click "Re-Hire Same Student" & Replacement Student Escrow Carryover** *(Deck #2 Slides 11, 12)*:
  - 30-day repeat shortcut letting a business re-book a previously completed student in 1 click.
  - Admin **"Assign replacement student (escrow carried over)"** flow when a funded task fails, paired with written refund rules.
- [ ] **Monthly Subscription Plan Experiment (Month 4+)** *(Deck #2 Slides 9, 12, 13)*: Flat monthly plan for repeat MSMEs (e.g., reduced commission / bundled boosts) to drive retention and make ₹200–₹500 tasks unit-economically strong.
- [ ] **Structured 2-Round Revision Cap & ₹240–₹500 Quick-Pick Brief Templates** *(Deck #1 Slides 2, 4, 6 + Deck #2 Slide 9)*: Quick-pick MSME task templates (anchored around ₹240–₹500+ to improve contribution margin) with explicit 2-round structured edit limits.
- [ ] **Admin Pilot KPI & Unit-Economics Dashboard** *(Deck #1 Slides 7, 8 + Deck #2 Slides 3, 10, 11)*: Live admin metrics tracking:
  - 30-day repeat MSME rate *(target: >=40%)*
  - On-time task delivery rate *(target: >=85%)*
  - Completed paid tasks/week *(8-week pilot goal: 100+)*
  - Measured CAC *(target: <=₹250)*, average task ticket *(push toward ₹500+)*, and dispute/refund rate.
- [ ] **Shareable Verified Student Commercial Portfolio & Logged-In Leaderboard Links** *(Deck #1 Slide 3 + User QA)*: Printable/shareable proof-of-work portfolio for students + hyperlink verified profiles on `/leaderboard` for logged-in users.
- [ ] **Campus Ambassador & Walk-In MSME Referral Tracking** *(Deck #1 Slide 8 + Deck #2 Slide 11)*: Lightweight `?ref=` tracking on signup to measure real CAC per channel.

### Track C — Months 10–24+: Scale, Automation & Production Hardening *(Deck #1 Slides 4, 6 + Deck #2 Slides 8, 13)*
- [ ] **Before Real Money — Alembic Migrations, CI & Paid Hosting** *(Deck #2 Slide 8 + P0 Partial)*: Versioned Alembic migrations (`preDeployCommand`), GitHub Actions CI running `yuvora/tests/test_yuvora.py` + `pip-audit`, and Render Starter upgrade for web + Postgres (always-on webhooks + automated daily backups).
- [ ] **Observability & Alerting** *(Deck #2 Slides 6, 8 + P1 #12)*: Structured JSON logs with `X-Request-ID` + Sentry alerting on 5xx and payment/webhook errors.
- [ ] **Phase 2+ Payments & Add-Ons** *(Deck #1 Slides 4, 6)*: 24h Express Boosts, prepaid monthly MSME bundles, and instant-payout add-ons on top of the Step 7–10 Razorpay Route escrow rail.
- [ ] **Scale Stack (10k+ Users)** *(Deck #2 Slide 8 + P2)*: Redis-backed distributed rate limits & caching, background job queue for reminders/emails, strict CSP, and PostGIS spatial queries.

---

## Deck #2 Pre-Presentation Fixes to Make (Minor Mistakes Spotted)
- [ ] **Align Slides 4, 5 & 9 to the new Escrow / Razorpay Route model:** Slide 4's *"Razorpay Route split-settlement"* is now back in sync with the live product (still fix Slide 4's visual header/footer theme to match Deck #2!), while **Slides 5 & 9** now need to be updated from *"direct off-platform payout"* to **100% upfront escrow (`83.3%` student / `16.7%` platform) + 48h auto-release & Admin Disputes Dashboard**.
- [ ] **Resolve `10%` vs `16.7%` fee mismatch:** Slides 5, 9, and 10 of Deck #2 calculate with **`10%`** (`₹20` on `₹200` → red `2.9x` LTV:CAC), whereas Deck #1 and the live app default use **`16.7%`** (`₹33.40` on `₹200` → `6.1x` LTV:CAC, or `₹40` on `₹240`). Pick one number so your slides and live demo match!
- [ ] **Update Slides 6 & 8 with newly built capabilities:** Add `ai_assistant`, `leaderboard` cache, and Escrow/Disputes engine to Slide 6's Shared Services, and note on Slide 8 that permanent tests (`tests/test_yuvora.py`, **19 groups**), pagination, and Admin Disputes Dashboard are already built.
