# Yuvora — Pitch Deck Sync & Reconciliation (v2)

- **Status:** Draft sync v2 (reconciling college-startup-pitch-micro-task-platform.pptx, CampusGig_Pitch_Deck.pptx, and the yuvora.ai.studio / Taskora mock prototype)
- **Working Brand:** **Yuvora** (retire Taskora and CampusGig from slides and demos; keep Yuvora AI only if scoped to a real helper)
- **Evidence Rule:** Prototype is UX inspiration only. Market-cap / TAM-SAM-SOM numbers in v2 are **explicitly marked as unverified placeholder estimates** to be replaced by real backend/analytics and primary survey data.

---

## 1. Partner-Rail Settlement vs. Bank-Grade Escrow Vault

Yes — your earlier understanding is mostly right on the *product intent*, with one crucial legal/compliance distinction:

- **What "holding funds until a task is done" means:** In marketplace terms, a client pays upfront, the money is held conditionally (via milestones, holds, or split settlement), and it only releases to the worker once the deliverable is approved or a review window expires.
- **Bank-grade escrow vault:** A regulated escrow arrangement (typically via a licensed bank/trustee structure under strict financial rules) where funds are legally segregated in an escrow account with formal custody, compliance, and audit guarantees. Building or claiming this as a college startup is heavy, slow, and triggers immediate "why would I trust a random platform with my money?" push-back.
- **Partner-rail settlement (recommended for Yuvora):** Using established payment rails (such as Razorpay / split-settlement flows like Razorpay Route where eligible, or Stripe where supported) so the platform does not act as an informal bank vault. Depending on the rail and RBI/gateway rules, this looks like milestone-triggered payouts, authorized captures, or post-approval disbursements rather than indefinite balance warehousing.
- **Mock escrow preview (Day 4+ spike):** If judges explicitly ask to see the UX, label any escrow/hold screen as a **UI/workflow simulation**, not live financial custody.

---

## 2. TAM, SAM, and SOM Explained (Illustrative Slider Model)

> **Hallucination / Audit Guardrail:** I do not have live, verified Indian MSME/freelance-spend datasets in this session, so no external market-cap figures are claimed as fact. The numbers below are **bottom-up illustrative assumptions** (derived from the ₹500–₹1,800 task range seen in the prototype and the 10–15% take-rate hypothesis) meant to be wired to interactive sliders and overwritten by backend telemetry.

| Metric | Meaning | Formula | Current Baseline (Illustrative) | Est. Revenue @ 12.5% | How to Use It in Yuvora's Pitch |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **TAM** | Broad ceiling for delegable micro-tasks across Indian SMBs, D2C brands, and startups | `buyers × tasks/yr × avg_ticket` | **₹3,600 Cr / yr** (`10L × 24 × ₹1,500`) | **₹450 Cr / yr** | Context only; tag as modeled until cited |
| **SAM** | Reachable digital/ops micro-task slice across metro & campus-adjacent buyers | `buyers × tasks/yr × avg_ticket` | **₹72 Cr / yr** (`50k × 12 × ₹1,200`) | **₹9.0 Cr / yr** | Anchor 12–36 month expansion story |
| **SOM** | Near-term pilot capture locked to the 8-week baseline | `tasks_8w × avg_ticket` | **₹1.20 L / 8 wks** (`100 × ₹1,200`) | **₹0.15 L / 8 wks** | Tie to pilot execution & repeat-hire rate |

### Slider Controls for Pitch / Demo Scaling
- **Active Buyers (`N`):** `10` (pilot) → `50,000` (SAM) → `1,000,000` (TAM)
- **Tasks per Buyer / Year (`F`):** `1` → `12` → `24` (or `100` fixed for SOM)
- **Average Ticket (`₹`):** `₹200` (future ultra-short tier) → `₹1,200` (current anchor) → `₹5,000`
- **Take Rate (`%`):** `0%` → `12.5%` (midpoint) → `20%`
- **Data Mode Toggle:** `Modeled / Slider` vs. `Verified Backend` (locks out unverified claims during Q&A)

---

## 3. Locked Decisions & Placeholder Policy

| Topic | Decision | Rationale / Watchout |
| :--- | :--- | :--- |
| **Brand Name** | **Yuvora** | Unifies URL/assistant naming; audit all slides and UI labels before presenting. |
| **Payouts & Trust** | Partner rails (Razorpay / Route-style split; Stripe where applicable) instead of custom escrow | Avoids "random platform holding my money" objection; defer any mock escrow UI to Day 4+ if judges ask for a preview. |
| **Pricing & Anchoring** | Hourly anchoring with a **INR 500 floor** for pilot; add ultra-short task tiers later | INR 500 minimum skews tier-1/metro; document ultra-short micro-tasks as a future expansion. |
| **Validation & Sizing** | Local Google Form (10 Qs, 20–30 responses) + **placeholder TAM/SAM/SOM** tagged for backend replacement | Never present unverified market-cap figures as audited facts; separate local survey proof from modeled estimates. |
| **Pilot Target** | **100 completed tasks in 8 weeks** (baseline) | Replaces conflicting multi-college claims and XX deck placeholders. |
| **Automation** | Manual/concierge first; automate only after repeatable volume | Prevents over-engineering intake and matching before liquidity exists. |
| **System Maturity** | Data-gated roadmap; mock UI is strictly a preview | Explicitly tag prototype stats as Demo / Mock during Q&A. |

---

## 4. Contradictions Resolved

- **Naming drift:** Previous decks used Campus Micro-Task Marketplace and CampusGig, while the mock UI used Taskora alongside Yuvora AI. Standardize on **Yuvora**.
- **Commission conflict:** Deck 1 cited 10% and Deck 2 cited 15–20% on INR 200–2,000 tasks. State a single hypothesis (e.g., testing 10–15% or a rail-adjusted fee during pilot) rather than locking un-validated take rates.
- **Traction vs. stage:** Deck 2 had XX placeholders and the mock landing page showed large campus/rating figures. Replace both in the narrative with the 8-week / 100-task pilot plan, raw survey counts (n = 20–30 once collected), and clearly flagged placeholder market-sizing slots.

---

## 5. Slide-by-Slide Sync Outline

1. **Title & Hook:** Yuvora — flexible student micro-tasks for time-strapped businesses; note live screens are an interactive concept preview.
2. **Problem:** Students have spare hours between classes; founders/SMEs need short deliverables (sheets, decks, research, edits) without hiring overhead.
3. **Market Sizing (Placeholder TAM / SAM / SOM):** Present modeled market-cap figures strictly as **PLACEHOLDER — REPLACE WITH BACKEND/SOURCE DATA** alongside a clear formula/assumption note.
4. **Validation Plan:** 10-question Google Form (n = 20–30 target) + short SME calls; show real response summaries once collected instead of XX slots.
5. **Solution & UX Inspiration:** 5-step student/business loop inspired by the prototype (explore, post, preview, assign, deliver); keep mock escrow out of the core pitch unless prompted.
6. **Payments & Risk Model:** Route funds through partner rails (Razorpay / Stripe-class flows) with milestones and dispute rules; treat Day 4+ mock escrow strictly as a UX spike.
7. **Pricing & Unit Economics:** Anchor pilot tasks at an INR 500 minimum (acknowledging tier-1 bias), note future ultra-short task tiers, and frame commission as a pilot hypothesis.
8. **Go-To-Market & Pilot:** Concierge/WhatsApp-assisted intake first; **8-week baseline of 100 tasks**; unlock automation only after repeat demand proves out.

---

## 6. Placeholder Market-Sizing & Telemetry Schema (Backend-Ready)

Use these tagged slots in slides and mock API responses until real data exists:

- `tam_inr_placeholder`: `[PLACEHOLDER_ESTIMATE]` — source citation pending; replace via analytics/research ingestion job.
- `sam_inr_placeholder`: `[PLACEHOLDER_ESTIMATE]` — filter by Indian SMB/startup digital micro-tasks.
- `som_inr_placeholder`: `[PLACEHOLDER_ESTIMATE]` — derive from `completed_tasks * avg_ticket_inr * take_rate` once pilot runs.
- `survey_n_target`: `20–30` (10-question Google Form; label `is_verified: false` until exported).

---

## 7. Pre-Pitch Checklist

- [ ] Replace Taskora / CampusGig strings in decks with **Yuvora** (or add a one-line legacy note).
- [ ] Mark all prototype numbers (120+ campuses, 4.9/5, balances) as Mock UI.
- [ ] Tag every TAM/SAM/SOM slide figure as a placeholder pending backend/sourced numbers.
- [ ] Confirm payment-rail wording matches Indian settlement/compliance reality (no custom escrow vault claims).
