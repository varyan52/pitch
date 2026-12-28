"""Gemini-powered AI assistant with deterministic offline fallbacks for Yuvora.

Provides:
- GenAI Task Brief Builder (`generate_structured_task`) for Indian MSMEs.
- AI Student/College ID Pre-Check (`verify_student_id`) for students & admins.
"""

from __future__ import annotations

import base64
import json
import os
import re
from urllib.parse import urlparse

import httpx
from app.core.web import CATEGORY_LIST
from app.services.moderation import check_content

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
GEMINI_TIMEOUT_SECONDS = 12.0
MAX_ID_FILE_BYTES = 3 * 1024 * 1024  # 3 MB

VALID_CATEGORIES = tuple(CATEGORY_LIST)
VALID_WORK_MODES = ("Remote", "On-site", "Hybrid")
VALID_ID_STATUSES = ("likely_valid", "needs_review", "suspicious")

_PLACEHOLDER_COLLEGES = {"test", "na", "n/a", "none", "asdf", "abc", "xyz", "college", "student", "sample"}
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_QTY_RE = re.compile(r"\b(\d{1,3})\b")


def is_ai_configured() -> bool:
    """Return True when GEMINI_API_KEY is configured in the environment."""
    return bool(os.getenv("GEMINI_API_KEY", "").strip())


def _gemini_config() -> tuple[str, str]:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    model = os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
    return api_key, model


def _extract_json_dict(raw_text: str) -> dict | None:
    cleaned = _FENCE_RE.sub("", (raw_text or "").strip()).strip()
    if not cleaned:
        return None
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(cleaned[start : end + 1])
                return parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                return None
    return None


def _call_gemini_json(parts: list[dict], *, system_instruction: str) -> dict | None:
    api_key, model = _gemini_config()
    if not api_key:
        return None
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "systemInstruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.2,
        },
    }
    try:
        resp = httpx.post(
            url,
            headers={
                "x-goog-api-key": api_key,
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=GEMINI_TIMEOUT_SECONDS,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
    except (httpx.HTTPError, ValueError):
        return None

    candidates = data.get("candidates") or []
    if not candidates or not isinstance(candidates, list):
        return None
    content = candidates[0].get("content") or {}
    resp_parts = content.get("parts") or []
    text_chunks = [p.get("text", "") for p in resp_parts if isinstance(p, dict) and p.get("text")]
    return _extract_json_dict("\n".join(text_chunks))


# ---------------------------------------------------------------------------
# GenAI Task Brief Builder
# ---------------------------------------------------------------------------

def _format_task_description(
    *,
    summary_line: str,
    deliverables: list[str],
    required_skills: list[str],
    acceptance_criteria: list[str],
    city: str = "",
    business_name: str = "",
) -> str:
    header_parts = [summary_line.strip()]
    context_bits = []
    if business_name.strip():
        context_bits.append(f"Business: {business_name.strip()}")
    if city.strip():
        context_bits.append(f"Location: {city.strip()}")
    if context_bits:
        header_parts.append(" | ".join(context_bits))

    lines = ["\n".join(header_parts), "", "Deliverables:"]
    for item in deliverables:
        lines.append(f"- {item}")
    lines.extend(
        [
            "",
            "Revision Limit: Up to 2 rounds of reasonable revisions included.",
            f"Required Skills: {', '.join(required_skills)}",
            "",
            "Acceptance Criteria:",
        ]
    )
    for crit in acceptance_criteria:
        lines.append(f"- {crit}")
    return "\n".join(lines).strip()


def _detect_deadline_days(lower: str, default_days: int = 4) -> int:
    if any(w in lower for w in ("today", "tonight", "asap", "within 24")):
        return 1
    if "tomorrow" in lower:
        return 2
    if any(w in lower for w in ("friday", "saturday", "sunday", "weekend", "urgent", "2 days", "3 days")):
        return 3
    if any(w in lower for w in ("2 weeks", "two weeks", "fortnight")):
        return 14
    if any(w in lower for w in ("week", "7 days")):
        return 7
    return default_days


def _detect_work_mode(lower: str, default_mode: str = "Remote") -> str:
    if any(w in lower for w in ("hybrid", "shoot and edit", "visit and design", "partial on-site")):
        return "Hybrid"
    if any(
        w in lower
        for w in (
            "on-site",
            "onsite",
            "in-person",
            "in person",
            "at shop",
            "at store",
            "at clinic",
            "at stall",
            "event desk",
            "registration desk",
            "counter",
            "photography",
            "photo shoot",
            "photoshoot",
            "shelf stock",
            "stock count",
            "visit my",
        )
    ):
        return "On-site"
    if "remote" in lower or "online" in lower:
        return "Remote"
    return default_mode


def _extract_quantity(lower: str) -> int | None:
    for match in _QTY_RE.finditer(lower):
        val = int(match.group(1))
        if 1 <= val <= 500:
            return val
    return None


def _deterministic_task_brief(raw_prompt: str, city: str = "", business_name: str = "") -> dict:
    clean_prompt = " ".join((raw_prompt or "").split())[:500]
    lower = clean_prompt.lower()
    qty = _extract_quantity(lower)

    category = "Business Operations"
    custom_category = ""
    work_mode = "Remote"
    budget_inr = 400
    deadline_days = _detect_deadline_days(lower, 4)
    required_skills = ["Communication", "Time Management", "Attention to Detail"]
    deliverables = [
        "Completed task output matching the agreed scope and checklist",
        "Final files or summary shared before the agreed deadline",
    ]
    acceptance_criteria = [
        "All requested items are accurate, complete, and ready for immediate business use",
        "Delivered within the agreed timeline with up to 2 revision rounds resolved",
    ]
    title = "Support Local Business Micro-Task"
    summary_line = f"Structured brief based on business request: {clean_prompt}" if clean_prompt else (
        "Complete a focused micro-task for a local business with clear deliverables."
    )

    if any(w in lower for w in ("website", "landing page", "shopify", "wordpress", "web page", "qr menu", "html")):
        category = "Other"
        custom_category = "Web & Digital Setup"
        title = "Build & Polish Mobile-Friendly Business Web Page"
        budget_inr = 1200
        deadline_days = _detect_deadline_days(lower, 6)
        required_skills = ["HTML/CSS", "Responsive Design", "Web Setup"]
        deliverables = [
            "Responsive mobile-first page layout with business info, pricing/services, and WhatsApp/contact CTA",
            "Source files or live staging link tested on mobile and desktop browsers",
        ]
        acceptance_criteria = [
            "Loads cleanly on mobile phones without horizontal scroll or broken links",
            "Includes verified business name, services, and clear call-to-action",
        ]
    elif any(w in lower for w in ("reel", "reels", "video", "youtube", "short", "shorts", "promo clip", "edit video")):
        category = "Video Editing"
        count = qty if qty and qty <= 15 else 2
        title = f"Edit {count} Short Promotional Reel{'s' if count > 1 else ''} for Social Media"
        budget_inr = 500 if count <= 2 else min(1500, 250 * count)
        deadline_days = _detect_deadline_days(lower, 4)
        work_mode = _detect_work_mode(lower, "Remote")
        required_skills = ["Video Editing", "Reels/Shorts", "Captions & Audio Sync"]
        deliverables = [
            f"{count} vertical 9:16 MP4 video{'s' if count > 1 else ''} (15–45s) with crisp cuts, subtitles, and background music",
            "Cover frame / thumbnail ready for Instagram Reels and WhatsApp Status",
        ]
        acceptance_criteria = [
            "1080x1920 HD export with readable Hindi/English captions and balanced audio",
            "No watermarked stock clips and branding matches business identity",
        ]
    elif any(
        w in lower
        for w in ("poster", "flyer", "banner", "canva", "logo", "menu", "pamphlet", "brochure", "thumbnail", "catalogue", "catalog", "creative")
    ):
        category = "Graphic Design"
        count = qty if qty and qty <= 20 else 3
        noun = "Menu" if "menu" in lower else "Flyer" if "flyer" in lower else "Catalogue" if "catalog" in lower else "Poster"
        title = f"Design {count} High-Impact {noun}{'s' if count > 1 and noun != 'Menu' else ''} in Canva"
        budget_inr = 350 if count <= 3 else min(1200, 120 * count)
        deadline_days = _detect_deadline_days(lower, 3)
        required_skills = ["Canva", "Graphic Design", "Typography & Layout"]
        deliverables = [
            f"{count} print-ready and WhatsApp/Instagram-ready design{'s' if count > 1 else ''} (PNG + PDF)",
            "Editable Canva share link so the business can update dates or offers later",
        ]
        acceptance_criteria = [
            "Zero spelling mistakes in phone numbers, pricing, dates, and address",
            "Clean hierarchy readable on small phone screens and A4/A5 printouts",
        ]
    elif any(w in lower for w in ("excel", "sheet", "sheets", "spreadsheet", "csv", "data entry", "inventory", "invoice", "billing", "ledger", "cleanup", "list")):
        category = "Data Entry"
        title = "Clean, Structure & Verify Business Excel / Google Sheet"
        budget_inr = 350 if not qty or qty <= 100 else 600
        deadline_days = _detect_deadline_days(lower, 3)
        required_skills = ["Excel", "Google Sheets", "Data Cleanup"]
        deliverables = [
            "Cleaned Excel (.xlsx) and Google Sheet with consistent columns, formatting, and summary totals",
            "Duplicate/error log noting any missing or corrected entries",
        ]
        acceptance_criteria = [
            "Zero duplicate rows and 100% accurate numeric/contact columns checked against source",
            "Formulas work dynamically without #REF! or #VALUE! errors",
        ]
    elif any(w in lower for w in ("instagram", "social media", "caption", "captions", "hashtag", "content calendar", "posts")):
        category = "Social Media"
        count = qty if qty and qty <= 30 else 5
        title = f"Create {count} Local Social Media Posts & Captions"
        budget_inr = 400 if count <= 5 else 800
        deadline_days = _detect_deadline_days(lower, 4)
        required_skills = ["Social Media", "Copywriting", "Canva"]
        deliverables = [
            f"{count} Instagram/Facebook post captions with local city hashtags and clear CTAs",
            "Simple posting schedule sheet covering dates, themes, and WhatsApp status copy",
        ]
        acceptance_criteria = [
            "Tone fits local Indian customers with crisp, error-free copy",
            "All offers, timings, and contact links match business guidelines",
        ]
    elif any(w in lower for w in ("ppt", "pitch deck", "deck", "slides", "presentation")):
        category = "Presentation Design"
        count = qty if qty and qty <= 30 else 10
        title = f"Design a Clean {count}-Slide Business Presentation"
        budget_inr = 600 if count <= 12 else 1000
        deadline_days = _detect_deadline_days(lower, 4)
        required_skills = ["PowerPoint", "Canva", "Visual Storytelling"]
        deliverables = [
            f"{count}-slide editable deck (.pptx / Google Slides) plus PDF export",
            "Consistent brand colour palette, clean charts/icons, and concise bullet points",
        ]
        acceptance_criteria = [
            "Every slide is uncluttered, legible on projectors/laptops, and free of typos",
            "Data points and brand logo are placed accurately across all slides",
        ]
    elif any(w in lower for w in ("research", "survey", "competitor", "audit", "market", "leads", "pricing")):
        category = "Research"
        title = "Local Market & Competitor Research Summary"
        budget_inr = 500
        deadline_days = _detect_deadline_days(lower, 5)
        required_skills = ["Online Research", "Google Sheets", "Analysis"]
        deliverables = [
            "Structured comparison sheet covering pricing, offerings, ratings, and contact/location notes",
            "1-page actionable summary highlighting top 3 takeaways for the business",
        ]
        acceptance_criteria = [
            "Every entry includes verifiable public source links or Google Maps references",
            "Findings are tailored to the business's target city and customer segment",
        ]
    elif any(w in lower for w in ("write", "writing", "blog", "article", "copy", "description", "brochure text", "whatsapp")):
        category = "Writing"
        title = "Write Crisp Promotional Copy & Business Descriptions"
        budget_inr = 300
        deadline_days = _detect_deadline_days(lower, 3)
        required_skills = ["Content Writing", "Copywriting", "Editing"]
        deliverables = [
            "Polished copy document (Google Doc / Word) with headline options and WhatsApp-ready snippets",
            "Proofread final draft tailored to local customer language and tone",
        ]
        acceptance_criteria = [
            "100% original, grammatically clean text with clear call-to-action",
            "Matches word-count and formatting requirements specified by the business",
        ]
    elif any(w in lower for w in ("marketing", "outreach", "promote", "campaign", "google maps", "reviews", "campus")):
        category = "Marketing"
        title = "Plan & Execute Local Outreach / Campus Promotion"
        budget_inr = 500
        deadline_days = _detect_deadline_days(lower, 5)
        work_mode = _detect_work_mode(lower, "Hybrid")
        required_skills = ["Local Marketing", "Outreach", "Communication"]
        deliverables = [
            "Actionable local promotion plan + outreach tracker with status updates",
            "Proof of execution (shared flyers, group posts, or store/campus feedback notes)",
        ]
        acceptance_criteria = [
            "Targets relevant local student/customer groups without spam",
            "Provides measurable completion summary before task sign-off",
        ]
    elif any(w in lower for w in ("ai", "prompt", "chatgpt", "chatbot", "automation")):
        category = "AI Assistance"
        title = "Set Up Practical AI Workflow & Prompt Templates"
        budget_inr = 600
        deadline_days = _detect_deadline_days(lower, 4)
        required_skills = ["AI Tools", "Prompt Engineering", "Process Documentation"]
        deliverables = [
            "Tested prompt library or workflow setup document tailored to daily business tasks",
            "Short how-to guide so staff can reuse the setup independently",
        ]
        acceptance_criteria = [
            "Demonstrated with 3 real business examples showing accurate outputs",
            "Simple enough for non-technical team members to run in under 5 minutes",
        ]
    elif any(w in lower for w in ("event", "desk", "stall", "booth", "shop", "store", "stock", "counter", "clinic", "coaching", "photography", "shoot")):
        category = "Business Operations"
        work_mode = _detect_work_mode(lower, "On-site")
        title = "On-Site Event / Store Operations Support"
        budget_inr = 500
        deadline_days = _detect_deadline_days(lower, 3)
        required_skills = ["Operations Support", "Customer Handling", "Punctuality"]
        deliverables = [
            "On-time on-site support covering assigned shift duties and customer/visitor assistance",
            "End-of-shift checklist handover with the business coordinator",
        ]
        acceptance_criteria = [
            "Punctual attendance and polite, reliable coordination during agreed hours",
            "All assigned checklist items completed and confirmed via on-site OTP",
        ]
    else:
        work_mode = _detect_work_mode(lower, "Remote")
        budget_inr = 350
        if clean_prompt:
            short_title = clean_prompt.rstrip(".!?")
            if len(short_title) > 72:
                short_title = short_title[:69].rsplit(" ", 1)[0] + "..."
            title = short_title[0].upper() + short_title[1:] if len(short_title) >= 3 else title

    # Respect explicit work-mode cues across all categories
    work_mode = _detect_work_mode(lower, work_mode)
    if city.strip() and work_mode in ("On-site", "Hybrid") and city.strip().lower() not in title.lower():
        if len(title) + len(city.strip()) + 4 <= 120:
            title = f"{title} ({city.strip()})"

    description = _format_task_description(
        summary_line=summary_line,
        deliverables=deliverables,
        required_skills=required_skills,
        acceptance_criteria=acceptance_criteria,
        city=city,
        business_name=business_name,
    )
    return {
        "title": title[:160],
        "category": category if category in VALID_CATEGORIES else "Other",
        "custom_category": custom_category[:40] if category == "Other" else "",
        "work_mode": work_mode if work_mode in VALID_WORK_MODES else "Remote",
        "budget_inr": max(200, int(budget_inr)),
        "deadline_days": max(1, min(30, int(deadline_days))),
        "required_skills": required_skills,
        "deliverables": deliverables,
        "description": description,
        "ai_powered": False,
    }


def _clean_str_list(val, fallback: list[str], *, max_items: int = 6, max_len: int = 120) -> list[str]:
    if not isinstance(val, list):
        return list(fallback)
    out: list[str] = []
    for item in val:
        s = " ".join(str(item or "").split())[:max_len]
        if s and s not in out:
            out.append(s)
        if len(out) >= max_items:
            break
    return out or list(fallback)


def _normalize_task_brief(candidate: dict, fallback: dict, *, ai_powered: bool) -> dict:
    title = " ".join(str(candidate.get("title") or "").split())[:160]
    if len(title) < 3:
        title = fallback["title"]

    category = str(candidate.get("category") or "").strip()
    if category not in VALID_CATEGORIES:
        category = fallback["category"]

    custom_category = ""
    if category == "Other":
        custom_category = " ".join(str(candidate.get("custom_category") or "").split())[:40]
        if not custom_category:
            custom_category = fallback["custom_category"]

    work_mode = str(candidate.get("work_mode") or "").strip()
    if work_mode not in VALID_WORK_MODES:
        work_mode = fallback["work_mode"]

    try:
        budget_inr = int(round(float(candidate.get("budget_inr"))))
    except (TypeError, ValueError):
        budget_inr = fallback["budget_inr"]
    budget_inr = max(200, min(100000, budget_inr))

    try:
        deadline_days = int(round(float(candidate.get("deadline_days"))))
    except (TypeError, ValueError):
        deadline_days = fallback["deadline_days"]
    deadline_days = max(1, min(30, deadline_days))

    required_skills = _clean_str_list(candidate.get("required_skills"), fallback["required_skills"], max_len=40)
    deliverables = _clean_str_list(candidate.get("deliverables"), fallback["deliverables"], max_len=160)

    description = str(candidate.get("description") or "").strip()
    if len(description) < 20:
        description = fallback["description"]
    elif "revision" not in description.lower():
        description = f"{description}\n\nRevision Limit: Up to 2 rounds of reasonable revisions included."

    return {
        "title": title,
        "category": category,
        "custom_category": custom_category,
        "work_mode": work_mode,
        "budget_inr": budget_inr,
        "deadline_days": deadline_days,
        "required_skills": required_skills,
        "deliverables": deliverables,
        "description": description[:3000],
        "ai_powered": ai_powered,
    }


def _brief_is_clean(brief: dict) -> bool:
    return (
        check_content(
            brief.get("title"),
            brief.get("custom_category"),
            brief.get("description"),
            ", ".join(brief.get("required_skills") or []),
            "\n".join(brief.get("deliverables") or []),
        )
        is None
    )


def generate_structured_task(raw_prompt: str, city: str = "", business_name: str = "") -> dict:
    """Turn a 1-line MSME need into a structured Yuvora task brief via Gemini or smart fallback."""
    clean_prompt = " ".join((raw_prompt or "").split())[:500]
    fallback = _deterministic_task_brief(clean_prompt, city=city, business_name=business_name)

    if is_ai_configured() and clean_prompt:
        system_instruction = (
            "You are a concise task-brief assistant for Yuvora, an Indian college-student micro-internship "
            "marketplace for local MSMEs (shops, coaching centres, cafes, clinics, startups). "
            "Convert the user's plain-language need into a practical, fair, structured micro-task JSON object. "
            f"Valid categories are strictly: {', '.join(VALID_CATEGORIES)}. "
            "Valid work_mode values are strictly: Remote, On-site, Hybrid. "
            "Budget must be realistic in INR (>= 200, typically 240 to 1500 for student micro-tasks). "
            "Description MUST clearly list Deliverables, a 2-round Revision Limit, Required Skills, and Acceptance Criteria. "
            "Return ONLY valid JSON with keys: title, category, custom_category, work_mode, budget_inr, "
            "deadline_days, required_skills (array of strings), deliverables (array of strings), description."
        )
        user_text = (
            f"Business need: {clean_prompt}\n"
            f"Business name: {business_name.strip() or 'Local Business'}\n"
            f"City: {city.strip() or 'India'}"
        )
        raw_json = _call_gemini_json([{"text": user_text}], system_instruction=system_instruction)
        if raw_json:
            normalized = _normalize_task_brief(raw_json, fallback, ai_powered=True)
            if _brief_is_clean(normalized):
                return normalized

    if _brief_is_clean(fallback):
        return fallback

    # Safe sanitized fallback if raw prompt itself caused moderation hit
    return _deterministic_task_brief("", city=city, business_name=business_name)


# ---------------------------------------------------------------------------
# AI Student / College ID Verification Pre-Check
# ---------------------------------------------------------------------------

def _detect_magic_mime(file_bytes: bytes) -> str | None:
    if len(file_bytes) >= 3 and file_bytes[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if len(file_bytes) >= 8 and file_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if len(file_bytes) >= 12 and file_bytes[:4] == b"RIFF" and file_bytes[8:12] == b"WEBP":
        return "image/webp"
    if len(file_bytes) >= 5 and file_bytes[:5] == b"%PDF-":
        return "application/pdf"
    return None


def _is_valid_http_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc) and "." in parsed.netloc


def _heuristic_student_id_check(
    *,
    student_name: str,
    college_name: str,
    graduation_year: int | None,
    city: str,
    id_proof_url: str | None = None,
    file_bytes: bytes | None = None,
    detected_mime: str | None = None,
    mime_mismatch: bool = False,
) -> dict:
    clean_name = " ".join((student_name or "").split())
    clean_college = " ".join((college_name or "").split())
    clean_city = " ".join((city or "").split())
    clean_url = (id_proof_url or "").strip()

    checks: list[str] = []
    score = 0
    suspicious_flags = 0

    # 1. Document / proof validation
    has_valid_file = False
    has_valid_url = False
    if file_bytes is not None:
        if len(file_bytes) == 0:
            checks.append("Uploaded document is empty.")
            suspicious_flags += 2
        elif len(file_bytes) > MAX_ID_FILE_BYTES:
            checks.append("Uploaded document exceeds the 3 MB size limit.")
            suspicious_flags += 1
        elif detected_mime is None:
            checks.append("Uploaded file does not match a valid JPEG, PNG, WebP, or PDF signature.")
            suspicious_flags += 2
        else:
            has_valid_file = True
            checks.append(f"Valid {detected_mime} file format detected ({len(file_bytes):,} bytes).")
            score += 35
            if mime_mismatch:
                checks.append("Declared file type differed from file header; verified via file signature.")
                score -= 5
            if len(file_bytes) < 512:
                checks.append("File size is unusually small; manual visual check recommended.")
                score -= 15
    elif clean_url:
        if clean_url.startswith("uploaded://"):
            checks.append("Previously uploaded ID reference is recorded on profile; manual review recommended.")
            score += 20
        elif _is_valid_http_url(clean_url):
            if "example.com" in urlparse(clean_url).netloc.lower():
                checks.append("ID proof URL points to a placeholder domain.")
                suspicious_flags += 2
            else:
                has_valid_url = True
                checks.append("Valid HTTPS/HTTP ID proof link provided.")
                score += 25
        else:
            checks.append("ID proof link uses an invalid or unsupported URL format.")
            suspicious_flags += 2
    else:
        checks.append("No ID document file or proof link provided yet.")

    # 2. Student name & college plausibility
    if len(clean_name) >= 2:
        checks.append("Student name is present on profile.")
        score += 10
    else:
        checks.append("Student name is missing or too short.")
        suspicious_flags += 1

    if len(clean_college) >= 3 and clean_college.lower() not in _PLACEHOLDER_COLLEGES:
        checks.append("College or institution name looks plausible.")
        score += 20
    else:
        checks.append("College name appears incomplete or placeholder-like.")
        suspicious_flags += 1

    # 3. Graduation year plausibility (2024..2033)
    if graduation_year is not None:
        if 2024 <= int(graduation_year) <= 2033:
            checks.append(f"Graduation year ({graduation_year}) is within active student range (2024–2033).")
            score += 15
        else:
            checks.append(f"Graduation year ({graduation_year}) is outside typical active college range (2024–2033).")
            score -= 5
    else:
        checks.append("Graduation year is not specified.")

    # 4. City presence
    if len(clean_city) >= 2:
        checks.append(f"City recorded ({clean_city}).")
        score += 5
    else:
        checks.append("City is missing on profile.")

    confidence = max(5, min(95, score))

    if suspicious_flags >= 2:
        status = "suspicious"
        confidence = min(confidence, 25)
        summary = "Pre-check flagged potential document or profile issues; manual admin inspection required."
    elif has_valid_file and suspicious_flags == 0 and confidence >= 70:
        status = "likely_valid"
        summary = "Document format and student profile metadata passed automated pre-checks; ready for final admin approval."
    elif has_valid_url and suspicious_flags == 0 and confidence >= 65:
        status = "needs_review"
        summary = "Profile metadata and ID link look consistent; upload an ID image/PDF or complete manual admin review."
    else:
        status = "needs_review"
        summary = "Automated pre-check completed with partial signals; manual admin review recommended."

    return {
        "status": status,
        "confidence": confidence,
        "extracted_name": clean_name,
        "extracted_college": clean_college,
        "checks": checks,
        "summary": summary,
        "ai_powered": False,
    }


def verify_student_id(
    *,
    student_name: str,
    college_name: str,
    graduation_year: int | None,
    city: str,
    id_proof_url: str | None = None,
    file_bytes: bytes | None = None,
    mime_type: str | None = None,
) -> dict:
    """Run multimodal Gemini ID verification when configured, with deterministic heuristic fallback."""
    detected_mime: str | None = None
    mime_mismatch = False
    if file_bytes is not None:
        detected_mime = _detect_magic_mime(file_bytes)
        declared = (mime_type or "").split(";")[0].strip().lower()
        if declared and detected_mime and declared != detected_mime:
            # Allow image/jpg alias for image/jpeg
            if not (declared == "image/jpg" and detected_mime == "image/jpeg"):
                mime_mismatch = True

    fallback = _heuristic_student_id_check(
        student_name=student_name,
        college_name=college_name,
        graduation_year=graduation_year,
        city=city,
        id_proof_url=id_proof_url,
        file_bytes=file_bytes,
        detected_mime=detected_mime,
        mime_mismatch=mime_mismatch,
    )

    # Reject clearly broken / oversized / invalid binary uploads immediately without hitting API
    if file_bytes is not None and (
        len(file_bytes) == 0 or len(file_bytes) > MAX_ID_FILE_BYTES or detected_mime is None
    ):
        return fallback

    has_document = file_bytes is not None or bool((id_proof_url or "").strip())
    if is_ai_configured() and has_document:
        system_instruction = (
            "You are a student ID pre-verification assistant for Yuvora (an Indian college-student marketplace). "
            "Assess whether the submitted college ID document (or profile metadata) is consistent with the student's "
            "claimed name, college/university, graduation year, and city. "
            "Return ONLY valid JSON with keys: "
            "status ('likely_valid' | 'needs_review' | 'suspicious'), "
            "confidence (integer 0 to 100), "
            "extracted_name (string), "
            "extracted_college (string), "
            "checks (array of concise verification bullet strings), "
            "summary (1-2 sentence objective admin-facing summary). "
            "Be conservative: if image text is unreadable or only metadata/URL is available without an image, use 'needs_review'."
        )
        profile_text = (
            f"Claimed student name: {student_name}\n"
            f"Claimed college: {college_name}\n"
            f"Claimed graduation year: {graduation_year if graduation_year is not None else 'Not provided'}\n"
            f"Claimed city: {city or 'Not provided'}\n"
        )
        if file_bytes is None and id_proof_url:
            profile_text += f"ID proof reference: {id_proof_url}\n"

        parts: list[dict] = [{"text": profile_text}]
        if file_bytes is not None and detected_mime is not None:
            parts.append(
                {
                    "inlineData": {
                        "mimeType": detected_mime,
                        "data": base64.b64encode(file_bytes).decode("ascii"),
                    }
                }
            )

        raw_json = _call_gemini_json(parts, system_instruction=system_instruction)
        if raw_json:
            status = str(raw_json.get("status") or "").strip()
            if status not in VALID_ID_STATUSES:
                status = fallback["status"]
            try:
                confidence = int(round(float(raw_json.get("confidence"))))
            except (TypeError, ValueError):
                confidence = fallback["confidence"]
            confidence = max(0, min(100, confidence))
            extracted_name = " ".join(str(raw_json.get("extracted_name") or "").split())[:120] or fallback["extracted_name"]
            extracted_college = " ".join(str(raw_json.get("extracted_college") or "").split())[:200] or fallback["extracted_college"]
            checks = _clean_str_list(raw_json.get("checks"), fallback["checks"], max_items=6, max_len=160)
            summary = " ".join(str(raw_json.get("summary") or "").split())[:400] or fallback["summary"]
            return {
                "status": status,
                "confidence": confidence,
                "extracted_name": extracted_name,
                "extracted_college": extracted_college,
                "checks": checks,
                "summary": summary,
                "ai_powered": True,
            }

    return fallback
