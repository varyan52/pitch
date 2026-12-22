# Taskora — Feature Spec: Split-Budget Toggle for Multi-Assignee Tasks

## Status
Planned (Post-MVP / Future Iteration)

## Summary
Add a business-configurable toggle on tasks that support multiple assignees (`max_assignees > 1`) to choose between **split budget** (dividing `budget_paise` across accepted students) and **per-student budget** (paying the full `budget_paise` to each accepted student).

## Goals
- Give businesses explicit control over payout math before or at task creation time.
- Keep `max_assignees = 1` behavior unchanged with zero friction for single-student tasks.
- Ensure Razorpay order creation and payout accounting use the exact same calculation helper.

## Proposed Data Model Changes (`models.py`)
- `Task.max_assignees`: `int` (default `1`, already added to `models.py`).
- `Task.split_budget`: `bool` (default `True` when `max_assignees > 1`, or explicitly toggled in the task form).
- Optional audit field on `Payment` / payout ledger: `recipient_id` (nullable FK to `users.id`) for per-student settlements.

## Payout Rules
| Mode | Example (`budget_paise = 100000` / ₹1,000, 2 accepted students) | Notes |
|---|---|---|
| Split budget (`split_budget = true`) | ₹500 per student (handle remainder paise deterministically, e.g., first/last assignee or explicit rounding rule) | Total business spend stays capped at `budget_paise`. |
| Per-student budget (`split_budget = false`) | ₹1,000 per student (₹2,000 total) | Requires confirming total liability before Razorpay order creation. |

## UI & API Touchpoints
- `templates/index.html`: Add a `Split budget across assignees` checkbox/toggle next to `max_assignees` in the **Post a New Task** form.
- `templates/task_detail.html`: Show `Slots: accepted / max_assignees` and the active payout mode badge (`Split budget` vs. `Per-student budget`).
- `main.py`: Persist `split_budget` on `POST /tasks/new` and compute order/payout amounts in `create_payment_order` from the selected mode.

## Open Questions
- Should remainder paise on odd splits (e.g., ₹500 / 3) go to the primary assignee or stay in a platform rounding buffer?
- Should businesses be allowed to flip `split_budget` after applications are accepted, or lock it once the first student is assigned?
