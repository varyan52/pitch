# Yuvora  — Complete Prototype Snapshot

- **Snapshot Date:** December 21, 2026
- **Live Host:** `https://yuvora.ai.studio/`
- **Page Title (all routes):** `Yuvora — Your time deserves to earn.`
- **Origin / Status:** AI Studio / Antigravity-generated clickable mock prototype (all state, metrics, tasks, and reviews are hardcoded client-side).
- **Routes Captured:** `/#/landing`, `/#/explore`, `/#/post-task`, `/#/business-dashboard`, `/#/student-dashboard`, `/#/about`, `/#/student-profile`

---

## 1. Brand, Naming & Positioning Conflicts

| Surface | Name Used | Key Claims / Notes |
| :--- | :--- | :--- |
| Host URL | `yuvora.ai.studio` | Hash-routed SPA |
| Site Header / Title / Footer | **Yuvora** | `© 2026 Yuvora. All rights reserved. Built for students and businesses across India.` |
| Embedded AI Assistant | **Yuvora AI** | *"Your personal student opportunity assistant."* |
| Pitch Deck 1 (`college-startup-pitch-micro-task-platform.pptx`) | Campus Micro-Task Marketplace | 10% commission fee; 84% demand, 68% peer vote, 15+ SMEs |
| Pitch Deck 2 (`CampusGig_Pitch_Deck.pptx`) | **CampusGig** | 15–20% commission on ₹200–₹2,000 tasks; `XX` validation placeholders; 8-week pilot goal (50 students · 10 businesses · 100 paid tasks) |

---

## 2. Shared Navigation & Footer

- **Header (Public Routes):** Logo (`Y Yuvora`) · `Explore Tasks` · `How It Works` · `For Students` · `For Businesses` · `About` · `Post a Task` · `Find Student Jobs`
  - *UI Bug noted on `/#/landing`:* Top-right CTA (`Find Student Jobs`) clips horizontally and triggers a bottom horizontal scrollbar.
- **Footer (Landing):**
  - Tagline: *"Making student ambition economically valuable. Flexible part-time tasks for students, smart talent for businesses."*
  - Platform: `Explore Tasks`, `For Students`, `For Businesses`
  - Company: `About`, `Contact`, `FAQs`
  - Legal: `Terms`, `Privacy Policy`
- **Floating Widget (All Routes):** `Yuvora AI` chat trigger (bottom-right purple button).

---

## 3. Route-by-Route Inventory

### 3.1 `/#/landing` — Marketing Home
- **Badge:** `Student Micro-Work Marketplace`
- **Hero:** *"Your time deserves to earn. Flexible work for students. Smart talent for businesses. One platform connecting opportunity with ambition."*
- **Hero CTAs:** `Find Student Jobs` · `Hire Student Talent`
- **Trust Anchors:** `College-verified students` · `2–10 hr flexible tasks` · `Escrow-protected INR payouts`
- **Floating Preview Cards (in DOM):**
  - Excel Data Entry — Remote · 2 hrs · **₹500**
  - Social Media Research — Remote · 3 hrs · **₹800**
  - Presentation Design — Remote · 4 hrs · **₹1,200**
  - Market Research — Remote · 5 hrs · **₹1,500**
- **Proof Banner (Placeholder):** *"Built for students. Designed for businesses. Powered by opportunity."* · **120+ Partner Campuses · 4.9/5 Avg Task Rating**
- **5-Step Workflows:**
  - **For Students (Free to Join):** (1) Create your free profile (college, skills, weekly hours) → (2) Discover flexible paid tasks → (3) Apply based on skills & schedule → (4) Complete the task & submit in workspace → (5) Get paid via bank/UPI & build rating. CTA: `Preview Student Dashboard`.
  - **For Businesses (Fast Turnaround):** (1) Post a task in plain language → (2) Set fixed INR budget & deadline → (3) Discover suitable students (profiles, portfolios, ratings) → (4) Assign work in one click → (5) Review delivery & pay. CTA: `Preview Business Dashboard`.
- **Featured Tasks (3 cards):** Excel Data Entry & GST Cleanup (FreshBasket Retail, ₹500, Apply), Seed Investor Pitch Deck Formatting (Verve Health, ₹1,200, Apply), Competitor Pricing & Market Research (Nava Logistics, ₹1,500, Applied).
- **Bottom CTA:** *"Ready to turn spare hours into real income?"* (`Find Student Jobs` / `Hire Student Talent`)
- **Overlay Modals Present:**
  - **Quick Application Modal:** Pre-loaded for *Excel Data Entry & GST Cleanup* (FreshBasket Retail · ₹500 · Remote · Due in 2 days) with optional *Short pitch* textarea, `Cancel`, `Send Application`.
  - **Yuvora AI Drawer:** Clear button, close button, prompt chips: *"Find beginner-friendly tasks"*, *"How does Yuvora work?"*, *"What skills should I learn?"*, *"Help me build my student profile"*.

---

### 3.2 `/#/explore` — Task Marketplace
- **Heading:** `Explore Opportunities` — *"Showing 9 tasks"*
- **Filters:**
  - Search input: *"Search by title, skill, or company..."*
  - Budget dropdown: `Any budget`, `Up to ₹800`, `₹800 – ₹1,500`, `₹1,500+`
  - Deadline dropdown: `Any deadline`, `Within 48 hours`, `This week`
  - Work type dropdown: `Remote & On-site`, `Remote only`, `On-site only`
- **Category Pills (10):** `All Categories`, `Data Entry`, `Research`, `Graphic Design`, `Social Media`, `Presentation Design`, `Video Editing`, `Marketing`, `AI Assistance`, `Business Operations`

| # | Title | Company | Category | Mode | Budget | Deadline | Skills | State |
| :- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | Excel Data Entry & GST Cleanup | FreshBasket Retail | Data Entry | Remote | ₹500 | Due in 2 days | Excel · Google Sheets | `Apply` |
| 2 | Competitor Pricing & Market Research | Nava Logistics | Research | Remote | ₹1,500 | Due in 5 days | Market Research · Notion | `Applied` |
| 3 | Instagram Carousel Graphics (5 Posts) | Kala Studio | Graphic Design | Remote | ₹900 | Due in 3 days | Canva · Figma | `Applied` |
| 4 | Social Media Trend & Hashtag Audit | BrewCraft Coffee | Social Media | Remote | ₹800 | Due in 2 days | Instagram · Analytics | `Apply` |
| 5 | Seed Investor Pitch Deck Formatting | Verve Health | Presentation Design | Remote | ₹1,200 | Due in 4 days | PowerPoint · Figma | `Apply` |
| 6 | 30-Sec Product Reel Editing | UrbanStride Gear | Video Editing | Remote | ₹1,100 | Due in 3 days | CapCut · Premiere Pro | `Apply` |
| 7 | Campus Launch Ambassador Outreach | FinLit India | Marketing | On-site | ₹1,800 | Due in 6 days | Outreach · Communication | `Apply` |
| 8 | AI Prompt Testing for Support FAQ | DeskFlow SaaS | AI Assistance | Remote | ₹1,000 | Due in 2 days | Prompting · QA Testing | `Applied` |
| 9 | Vendor Onboarding Sheet & Follow-ups | CraftMandi Co. | Business Operations | On-site | ₹1,400 | Due in 5 days | Operations · Sheets | `Apply` |

*Scope notes:* Deduplicate 450 supplier rows + GST (1); pricing/feature comparison of 8 D2C couriers (2); 5 warm-palette carousels (3); audit 15 coffee accounts (4); 12 investor slides (5); two 30-sec captioned reels (6); 3 college finance clubs + 20-min orientation (7); score 50 FAQ prompts (8); verify photos/GST for 25 Pune & Mumbai artisan vendors (9).

---

### 3.3 `/#/post-task` — Business Task Creation
- **Header:** `Back to Dashboard` · `Post a New Task`
- **Form Fields & Default Values:**
  - Task title: `Competitor Pricing & Feature Audit`
  - Task description: `Compare pricing plans, onboarding steps, and key features across 6 Indian D2C logistics tools in a clean Google Sheet.`
  - Category: `Research` (dropdown of all 9 categories)
  - Required skills: `Market Research, Google Sheets, Notion`
  - Budget (INR): `1500`
  - Deadline: `5 days`
  - Estimated workload: `4–5 hours`
  - Work mode: `Remote` (or `On-site`)
  - Students needed: `1`
  - Deliverables: `1 formatted Google Sheet + 1-page summary PDF`
  - Footer label: `Escrow-backed fixed INR listing` + `Submit Task` button
- **Right Column (`Live Student Preview`):** Mirrors form live; displays company as `Verve Health · 1 student needed`, ₹1,500, deliverables, `Due in 5 days · 4–5 hours`, `Apply` button. *(Note: No commission/platform fee line or total payable calculation shown.)*

---

### 3.4 `/#/student-dashboard` — Student Workspace
- **Top Bar:** Hamburger menu · `Student Workspace` · `Switch to Business View` · `Explore Tasks`
- **Greeting:** `Welcome back, Aarav` — 2 active deliverables due this week, 3 new matching tasks. CTAs: `Browse New Tasks`, `View Public Profile`.
- **Profile Completion:** `99%` (*"Add 1 more portfolio sample or skill tag to unlock priority invites from verified startups."*)
- **KPI Cards:**
  - Total Earned: **₹14,800** (`+₹2,400 this month`)
  - Pending Payout: **₹2,000** (`2 active milestones`)
  - Completed Projects: **9** (`4.9 ★ avg rating`)
  - Applied Tasks: **3** (`1 shortlisted`)
- **Your Tasks & Projects Tabs:** `Active (2)` · `Applied (3)` · `Completed (9)`
  - *Seed Investor Pitch Deck Formatting* — Verve Health · Due in 2 days · `In Progress` · ₹1,200 · `[Submit Draft]`
  - *Social Media Trend & Hashtag Audit* — BrewCraft Coffee · Due tomorrow · `Draft Ready` · ₹800
- **Recommended for You (`See all`):**
  - *Product Demo Slide Polish* — ZestPay · Remote · 4 days left · Presentation Design · **₹1,400** · `[Quick Apply]`
  - *EdTech Campus Survey Summary* — LearnLoop · Remote · 3 days left · Research · **₹950** · `[Quick Apply]`
- **Skill Profile:** Presentation Design · Figma · PowerPoint · Social Media · Market Research · Canva · Weekly capacity `15 hrs/wk` · `Edit skills & availability →`
- **Notifications (3 recent):**
  1. `check_circle`: Nava Logistics shortlisted your application (`2 hours ago`).
  2. `payments`: ₹1,500 payout cleared from MetricFlow Labs (`Yesterday`).
  3. `schedule`: BrewCraft Coffee audit due tomorrow at 6 PM (`Reminder`).
- **Active Overlay Modal (`Payout & Account Settings`):**
  - Covers center of dashboard on viewport load.
  - Field: `Verified UPI ID for payouts` → `aarav.mehta@okicici`
  - Actions: `Reset workspace data` (destructive text button, misplaced inside payout modal) · `Save`

---

### 3.5 `/#/business-dashboard` — Business Workspace
- **Top Bar:** Close icon · `Business Dashboard` · `Switch to Student View` · `Post a New Task`
- **Sub-nav:** `Overview` · `Post a New Task` · `Applications` · `Student Talent`
- **KPI Cards:**
  - Active Tasks: **3** (`2 in progress`)
  - Applications Received: **12** (`2 shortlisted`)
  - Completed Tasks: **8** (`100% on-time`)
  - Total Spending: **₹9,400** (`Avg ₹1,175 / task`)
- **Tasks & Applications Tabs:** `In Progress (2)` · `Shortlisted (2)` · `Completed (8)`
  - *Seed Investor Pitch Deck Formatting* — Assigned to Aarav Mehta · Due in 2 days · `In Progress` · ₹1,200
  - *Clinic Lead Sheet Cleanup* — Assigned to Rohan Kulkarni · Due in 3 days · `Draft Submitted` · `[Review & Pay]`
- **Discover Student Talent (`Browse profiles`):**
  - **Aarav Mehta** (`AM`) — B.Des · IIT Bombay · 3rd Yr · Presentation Design, Figma, PowerPoint · `4.9 ★ (9 tasks)`
  - **Ananya Sharma** (`AS`) — B.Com (H) · SRCC · 2nd Yr · Market Research, Excel, Financial Modeling · `5.0 ★ (6 tasks)`
  - **Priya Nair** (`PN`) — BBA · Christ Univ · 3rd Yr · Social Media, Canva, Content Calendars · `4.8 ★ (11 tasks)`

---

### 3.6 `/#/student-profile` — Public Student Directory & Profile
- **Directory Switcher:** `Aarav Mehta` · `Ananya Sharma` · `Priya Nair` (`Back to Talent`)
- **Active Profile — Aarav Mehta:**
  - Availability: `Available · 15 hrs/wk` · Response time: `Under 2 hours`
  - Education: IDC School of Design, IIT Bombay · B.Des, 3rd Year
  - Verification & Location: `4.9 ★ (9 completed tasks)` · `College ID Verified` · `Mumbai · Remote & Hybrid`
  - Actions: `Invite to Task` · `Contact`
  - Core Skills: Presentation Design · Figma · PowerPoint · Social Media · Market Research · Canva
  - Schedule: Evenings after 5 PM on weekdays; full-day Sat & Sun.
  - Portfolio Samples: *SaaS Seed Pitch Deck* (14 slides · Figma & PowerPoint) · *D2C Social Launch Kit* (10 carousels · Canva & Analytics)
  - Previous Completed Tasks:
    - *Q3 Sales Spreadsheet Cleanup* — MetricFlow Labs · Completed Nov 2026 · **₹1,500**
    - *Investor One-Pager Redesign* — FinLit India · Completed Oct 2026 · **₹1,200**
  - Ratings & Reviews:
    - **Ritu Kapoor · MetricFlow Labs (5.0 ★):** *"Aarav delivered our cleaned dataset 12 hours ahead of schedule and flagged duplicate entries we hadn't noticed."*
    - **Siddharth Verma · FinLit India (4.9 ★):** *"Super clean slide layout and very responsive to feedback between his classes."*

---

### 3.7 `/#/about` — Our Story
- **Headline:** `Making student ambition economically valuable.`
- **Mission:** Make earning accessible to every college student without full-time commitments or prior experience via clear, paid micro-projects.
- **Vision:** Connect every campus to real economic opportunity and let small businesses delegate high-leverage tasks in minutes with trust.
- **Origin Narrative:** Students looking for flexible pocket money vs. local founders stuck with 3-hour tasks (spreadsheets, decks, research), with traditional job boards only offering rigid 6-month internships.

---

## 4. Known Gaps, Bugs & Reconciliation Checklist
- [ ] Lock one commission model (10% vs. 15–20%) and surface it on `/#/post-task` and FAQs[cite: 1, 2].
- [ ] Replace `120+ Partner Campuses` / `4.9/5` and deck `XX` slots with verified pilot metrics or explicitly label as *Demo Data*[cite: 2].
- [ ] Fix `/#/landing` header overflow (`Find Student Jobs` clipping + horizontal scrollbar) and populate empty hero preview area.
- [ ] Move `Reset workspace data` out of the UPI payout modal and add basic auth/role separation.
- [ ] Define dispute resolution, revision caps, and escrow auto-release rules before pilot launch.