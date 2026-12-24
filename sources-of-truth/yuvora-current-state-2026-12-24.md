# Yuvora — Current App State and Leftover Work

- **Snapshot date:** December 24, 2026
- **Repository:** `varyan52/pitch`
- **Primary app:** `yuvora/`
- **Runtime:** FastAPI + Jinja2 + SQLAlchemy + SQLite
- **Brand status:** The product direction is Yuvora, but several runtime labels, database defaults, demo accounts, and API titles still use Taskora.
- **Prototype stage:** Local runnable marketplace MVP. It is suitable for demos and feature validation, not production launch.

## 1. What Is Implemented

### Application and persistence
- FastAPI app with server-rendered Jinja2 pages and JSON API routes.
- SQLAlchemy 2 models and SQLite default database at `yuvora/taskora.db`.
- Startup creates missing tables with `create_all`; no migration system is present.
- Health and readiness routes: `/health` and `/readyz`.
- Responsive role-based dashboards for students, businesses, and admins.
- Demo seed scripts:
  - `seed.py` creates legacy Taskora demo accounts and sample lifecycle data.
  - `demo_data.py` creates a separate Yuvora-named sample dataset and can remove it from local SQLite.

### Authentication and accounts
- Email/password signup and login.
- Argon2id password hashing through `pwdlib`.
- Signed JWT session cookies and CSRF cookies.
- Google OAuth sign-in, including account linking that requires the existing password.
- Account actions for changing display name and password.
- Admin accounts cannot be self-registered.

### Profiles and verification
- Student profile fields: college, degree, graduation year, skills, portfolio, and ID proof link.
- Business profile fields: legal/display name, address, tax/registration number, phone, and website.
- Admin verification workflow for student and business profiles.
- Profile edits reset verification to `pending`.
- Admin audit log entries for verification decisions.

### Marketplace workflow
- Businesses create, edit, and cancel tasks under role and state restrictions.
- Extra task details are stored in the task description: deliverables, skills, deadline, work mode, and category.
- Students browse/filter/search tasks and submit applications with a pitch.
- Unique constraint prevents duplicate applications per task/student.
- Businesses can accept, shortlist, or reject applications.
- Once `max_assignees` accepted students are reached, the task becomes `assigned` and remaining applicants are rejected.
- Students can withdraw applications while they are still pending.
- Students submit versioned work links and notes.
- Businesses accept work or request changes with feedback.
- Task completion occurs only after every accepted student has approved work.

### Payments and notifications
- Razorpay order creation and signature verification.
- Razorpay webhook handling with a configured webhook secret.
- Manual UPI QR and UTR workflow.
- UPI submissions require admin approval or rejection.
- Payment records, payment history, and admin notifications are present.
- Notifications are generated for applications, decisions, submissions, verification, and payments.

### API
- Interactive FastAPI `/docs` documentation.
- JSON routes exist for users, profiles, verification, tasks, applications, submissions, notifications, and payments.
- Several API routes use admin dependencies, but the browser flow has its own role checks and CSRF protection.

## 2. Current Product Surfaces

| Surface | State |
|---|---|
| Public home | Implemented, server-rendered |
| Task exploration/search/filter | Implemented |
| Task posting | Implemented for business users |
| Task detail and lifecycle | Implemented |
| Student dashboard | Implemented with applications, deadlines, recommendations, and checklist |
| Business dashboard | Implemented with tasks, applicants, hires, and payment status |
| Student talent directory | Implemented for verified profiles |
| Public/student profile | Implemented with visibility rules |
| Business profile | Implemented |
| Admin dashboard | Implemented for verification and audit visibility |
| Account settings | Implemented |
| Notifications | Implemented |
| Payments | Implemented with Razorpay and UPI alternatives |
| Google sign-in | Implemented behind environment configuration |
| JSON API | Implemented at `/docs` |

## 3. Known Naming Drift

The live app is substantially Yuvora-branded, but legacy Taskora references remain.

Examples:
- Default SQLite database: `taskora.db`
- Session and OAuth cookie names: `taskora_session`, `taskora_csrf`, `taskora_oauth`
- Session secret environment variable: `TASKORA_SECRET_KEY`
- Legacy demo emails: `@taskora.local`
- Legacy seed output and admin name still say Taskora
- README and source-of-truth history include both Taskora and Yuvora terminology

Work needed: decide whether to keep Taskora identifiers as backward-compatible internal names or rename them and provide migration instructions.

## 4. Payment Reality and Remaining Financial Work

The app has payment integration prototypes, but it is not escrow or settlement infrastructure.

Implemented:
- Full task budget is recorded as an integer paise amount.
- Razorpay can create, verify, and mark a payment as paid.
- Webhook verification is present.
- UPI QR generation uses a configured UPI ID and a 12-digit UTR.
- UPI payments enter `review` and require an admin decision.
- Payment amounts are checked against the task budget.

Not implemented:
- Real student payout or platform-to-student settlement.
- Razorpay Route/provider split settlement.
- Commission calculation and platform fee.
- A settlement ledger or recipient-level payout model.
- Refund or dispute workflow.
- Escrow custody or funds segregation.
- Idempotent reconciliation against provider statements.
- Webhook event idempotency and replay handling beyond database status checks.
- Production payment retries and failure handling.

Do not claim escrow, custody, or bank-grade protection in the UI or pitch. Use “payment protection simulation,” “partner-rail settlement,” or another approved phrase until the financial rail and legal terms are implemented.

## 5. Leftover Product and Engineering Work

### High priority
- [ ] Set one pricing and fee policy; the repository has historical 10% and 15–20% commission hypotheses.
- [ ] Decide whether the commission is platform-funded, business-funded, or split, and expose it clearly before payment.
- [ ] Define disputes, revision limits, deadline behavior, cancellation rules, and payout release timing.
- [ ] Add real settlement logic and a recipient ledger before treating payments as production-ready.
- [ ] Replace or retire legacy Taskora naming across code, database names, cookies, demo data, and documentation.
- [ ] Add database migrations; `create_all` is not an upgrade strategy.
- [ ] Add automated tests for auth, role checks, task transitions, submission review, and payment verification.
- [ ] Add CI for tests and linting.
- [ ] Replace development secrets and make production environment configuration mandatory.
- [ ] Add deployment documentation, production database configuration, logging, monitoring, and backups.

### Security and authorization
- [ ] Review all routes for role, ownership, and state-transition completeness.
- [ ] Protect session signing and CSRF configuration in deployed environments.
- [ ] Tighten API authentication; browser JWT/session behavior and JSON API authorization are not the same security model.
- [ ] Remove or isolate demo accounts and demo payment behavior outside local development.
- [ ] Add account recovery, rate limiting, lockout/abuse controls, and OAuth state/error hardening.
- [ ] Decide how ID proof URLs are stored and ensure private documents are never public.
- [ ] Add file upload support or stronger document validation instead of accepting arbitrary private-link strings.
- [ ] Verify that sensitive business/student fields cannot leak through public task or profile routes.

### Marketplace behavior
- [ ] Validate actual deadline dates rather than storing the deadline only as descriptive text.
- [ ] Move category, skills, deliverables, work mode, and deadline into structured columns or a separate schema.
- [ ] Add split-budget/per-student-budget support for multi-assignee tasks.
- [ ] Lock payout math once assignments or payments begin.
- [ ] Add deterministic paise rounding for any future multi-recipient settlement.
- [ ] Add revision/version limits and reviewer response deadlines.
- [ ] Add withdrawal, reassignment, deadline extension, and dispute states if needed.
- [ ] Prevent or clearly handle payments when a task is assigned to more than one student.

### UX and demo cleanup
- [ ] Mark every seed value and dashboard metric as demo data outside a real pilot.
- [ ] Replace placeholder companies and example URLs with realistic or explicitly labeled sample content.
- [ ] Audit the UI for stale Taskora strings and inconsistent currencies/number formats.
- [ ] Improve mobile and accessibility behavior across the templates.
- [ ] Add explicit empty, loading, error, and permission-denied states where absent.

## 6. Split-Budget Future Work

The repository already has `Task.max_assignees`, but there is no split-budget toggle or per-student settlement field.

See [taskora-split-budget-toggle.md](/D:/IITMandi/pitch/sources-of-truth/taskora-split-budget-toggle.md) for the original future-work proposal.

Before implementing it, resolve:
- Split the task budget across accepted students or charge each student the full task budget.
- Rounding behavior for remainder paise.
- Whether mode can change after acceptance.
- Whether a separate recipient payment record is required.
- How mixed partial approvals and payouts interact.

## 7. Data and Schema Status

Core tables currently include:
- `users`
- `google_identities`
- `student_profiles`
- `business_profiles`
- `admin_profiles`
- `admin_audit_logs`
- `tasks`
- `applications`
- `submissions`
- `payments`
- `notifications`

Important schema cautions:
- The description field doubles as a structured-details store.
- `max_assignees` exists on tasks, but task budget calculation does not yet understand split or per-student modes.
- Payment records do not have recipient or platform-fee fields.
- Student and business profile verification is available, but identity document storage is only represented by URL strings.
- SQLite is appropriate for local validation; production concurrency and migration needs require a planned database upgrade.

## 8. Validation Status

Confirmed from repository inspection:
- FastAPI and SQLAlchemy application files are present.
- Seed and demo scripts are present.
- Razorpay and UPI code is present.
- Google OAuth code is present.
- No test directory or test-runner configuration was found in the initial snapshot.
- No local lint/build runner configuration was found beyond a historical Ruff ignore setting.
- The only currently reported worktree modifications are generated Python bytecode cache files under `yuvora/__pycache__/`.

This snapshot does not claim that the application has passed end-to-end browser, payment, or security testing.

## 9. Recommended Next Session

1. Choose and document the Yuvora brand/Taskora compatibility rename.
2. Add a focused test suite for login, role checks, application acceptance, submission review, and payment verification.
3. Decide and implement the pilot commission model.
4. Define a provider settlement and dispute model before adding real production funds.
5. Introduce migrations and deployment configuration.
6. Replace seeded/demo metrics with explicit “demo data” labels in every public view.
