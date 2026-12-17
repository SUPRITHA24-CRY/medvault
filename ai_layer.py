"""
HOSPITAL — AI Layer
═══════════════════════════════════════════════════════
  Provider-agnostic AI service used by app.py and hospital_dbms.py.

  Providers
    • openai  — any OpenAI-compatible Chat Completions endpoint
                (OpenAI, Azure OpenAI proxy, Ollama, LM Studio, vLLM, ...)
    • mock    — intelligent database-grounded local assistant (default; no API key required)

  Configuration (environment variables)
    AI_PROVIDER   : "mock" (default) or "openai"
    AI_API_KEY    : API key (required for "openai")
    AI_BASE_URL   : default "https://api.openai.com/v1"
    AI_MODEL      : default "gpt-4o-mini"
    AI_TIMEOUT    : request timeout in seconds, default 30

  Only the Python standard library is used — no new dependencies.

  NOTE: AI output is decision SUPPORT only. Clinicians must review it.
"""

import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, Generator, List, Optional, Sequence


# ─── ERRORS ───────────────────────────────────────────
class AIError(Exception):
    """Raised when the AI provider is misconfigured or fails."""


# ─── CONFIG ───────────────────────────────────────────
@dataclass
class AIConfig:
    provider: str = "mock"
    api_key: str = ""
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    timeout: int = 30

    @classmethod
    def from_env(cls):
        return cls(
            provider=os.environ.get("AI_PROVIDER", "mock").strip().lower(),
            api_key=os.environ.get("AI_API_KEY", ""),
            base_url=os.environ.get("AI_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            model=os.environ.get("AI_MODEL", "gpt-4o-mini"),
            timeout=int(os.environ.get("AI_TIMEOUT", "30")),
        )


# ─── PROVIDERS ────────────────────────────────────────
class AIProvider(ABC):
    """Base interface every provider must implement."""

    @abstractmethod
    def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Return the model's text reply."""

    def complete_messages(self, system_prompt: str, messages: list[dict]) -> str:
        """Multi-turn completion helper; defaults to folding into complete()."""
        user_parts = [m.get("content", "") for m in messages if m.get("role") == "user"]
        return self.complete(system_prompt, user_parts[-1] if user_parts else "")

    def stream_complete(self, system_prompt: str, user_prompt: str) -> Generator[str, None, None]:
        """Stream the reply in chunks (default: yield whole text at once)."""
        yield self.complete(system_prompt, user_prompt)

    def stream_messages(self, system_prompt: str, messages: list[dict]) -> Generator[str, None, None]:
        """Stream multi-turn completion; defaults to folding into stream_complete()."""
        user_parts = [m.get("content", "") for m in messages if m.get("role") == "user"]
        yield from self.stream_complete(system_prompt, user_parts[-1] if user_parts else "")


class MockProvider(AIProvider):
    """Offline provider that returns a deterministic, readable reply."""

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        lines = [ln.strip() for ln in user_prompt.splitlines() if ln.strip()]
        preview = " | ".join(lines[:6])
        return f"[MOCK AI] Offline mode, so no live answer is generated. Input received: {preview}"

    def stream_complete(self, system_prompt: str, user_prompt: str) -> Generator[str, None, None]:
        """Simulate streaming by yielding whole text (mock is instant)."""
        yield self.complete(system_prompt, user_prompt)


class OpenAICompatibleProvider(AIProvider):
    """Calls POST {base_url}/chat/completions using urllib (no SDK needed)."""

    def __init__(self, api_key: str, base_url: str, model: str, timeout: int = 30):
        if not api_key:
            raise AIError("AI_API_KEY is not set for the 'openai' provider.")
        self.api_key = api_key
        self.base_url = base_url
        self.model = model
        self.timeout = timeout

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        return self.complete_messages(
            system_prompt, [{"role": "user", "content": user_prompt}]
        )

    def complete_messages(self, system_prompt: str, messages: list[dict]) -> str:
        clean_messages = [{"role": "system", "content": system_prompt}]
        for msg in messages[-10:]:
            role = msg.get("role")
            content = (msg.get("content") or "").strip()
            if role in ("user", "assistant") and content:
                clean_messages.append({"role": role, "content": content})

        payload = {
            "model": self.model,
            "temperature": 0.25,
            "messages": clean_messages,
        }
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise AIError(f"AI provider HTTP {e.code}: {e.reason}") from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise AIError(f"AI provider unreachable: {e}") from e
        except json.JSONDecodeError as e:
            raise AIError("AI provider returned invalid JSON.") from e

        try:
            return body["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError, TypeError) as e:
            raise AIError(f"Unexpected AI response shape: {body}") from e

    def stream_messages(self, system_prompt: str, messages: list[dict]) -> Generator[str, None, None]:
        """Stream via OpenAI-compatible SSE endpoint."""
        clean_messages = [{"role": "system", "content": system_prompt}]
        for msg in messages[-10:]:
            role = msg.get("role")
            content = (msg.get("content") or "").strip()
            if role in ("user", "assistant") and content:
                clean_messages.append({"role": role, "content": content})

        payload = {
            "model": self.model,
            "temperature": 0.25,
            "messages": clean_messages,
            "stream": True,
        }
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
                "Accept": "text/event-stream",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    try:
                        delta = chunk["choices"][0]["delta"].get("content", "")
                    except (KeyError, IndexError, TypeError):
                        continue
                    if delta:
                        yield delta
        except urllib.error.HTTPError as e:
            raise AIError(f"AI provider HTTP {e.code}: {e.reason}") from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise AIError(f"AI provider unreachable: {e}") from e
        except json.JSONDecodeError as e:
            raise AIError(f"AI provider returned invalid JSON: {e}") from e


def build_provider(config: AIConfig) -> AIProvider:
    if config.provider == "mock":
        return MockProvider()
    if config.provider == "openai":
        return OpenAICompatibleProvider(
            api_key=config.api_key,
            base_url=config.base_url,
            model=config.model,
            timeout=config.timeout,
        )
    raise AIError(f"Unknown AI_PROVIDER '{config.provider}'. Use 'mock' or 'openai'.")


# ─── HOSPITAL AI SERVICE ──────────────────────────────
DISCLAIMER = "AI-generated text. Must be reviewed by a qualified clinician."

_BASE_SYSTEM = (
    "You are a clinical documentation assistant inside a hospital management system. "
    "Be concise, factual, and do not invent information that is not in the input. "
    "If information is missing, say so. Do not diagnose, recommend treatment, or change medication "
    "dosages; direct clinical questions to a qualified clinician and urgent emergencies to local services."
)

EMERGENCY_TEXT = (
    "This sounds like it could be a medical emergency. Please call your local emergency "
    "number (112 in India) or go to the nearest emergency room now. Do not wait for a chat reply."
)

_EMERGENCY_KEYWORDS = (
    "chest pain", "can't breathe", "cant breathe", "cannot breathe", "difficulty breathing",
    "unconscious", "not breathing", "heart attack", "stroke", "seizure", "severe bleeding",
    "suicide", "kill myself", "overdose", "fainted", "choking", "paralysis",
)

_BLOOD_GROUPS = ("AB+", "AB-", "A+", "A-", "B+", "B-", "O+", "O-")

_COMMON_TERM_GLOSSARY = {
    "hypertension": "Hypertension means elevated blood pressure against your artery walls. Lifestyle habits and prescribed medication help keep it in a healthy range.",
    "blood pressure": "Normal blood pressure is typically around 120/80 mmHg. Consistent readings above target should be discussed with your doctor.",
    "amlodipine": "Amlodipine is a blood-pressure medicine (calcium channel blocker) that relaxes blood vessels so the heart doesn't have to pump as hard.",
    "migraine": "Migraine is a recurring type of headache often paired with throbbing pain, light/sound sensitivity, or nausea.",
    "topiramate": "Topiramate is commonly prescribed to help prevent frequent migraines.",
    "osteoarthritis": "Osteoarthritis is wear-and-tear stiffness or pain in joints caused by cartilage wearing down over time.",
    "diclofenac": "Diclofenac is an anti-inflammatory pain reliever (NSAID) used to reduce joint or muscle pain and swelling.",
    "paracetamol": "Paracetamol (acetaminophen) helps reduce fever and mild-to-moderate pain.",
    "ibuprofen": "Ibuprofen is an anti-inflammatory pain reliever (NSAID) used for pain, swelling, and fever.",
    "metformin": "Metformin helps manage blood sugar levels in type 2 diabetes.",
    "amoxicillin": "Amoxicillin is an antibiotic used to treat bacterial infections; always complete the full prescribed course.",
    "diabetes": "Diabetes affects how your body regulates blood sugar (glucose).",
    "cholesterol": "Cholesterol refers to blood lipids; keeping LDL balanced protects heart health.",
    "ecg": "An ECG (electrocardiogram) is a quick, painless test that checks the electrical activity of your heart.",
    "stress test": "A cardiac stress test measures how your heart performs during controlled physical exertion.",
}


def _doc_label(name: str) -> str:
    n = (name or "Doctor").strip()
    return n if n.lower().startswith("dr.") else f"Dr. {n}"


def is_emergency(message: str) -> bool:
    """Cheap safety check that runs before any AI call."""
    text = message.lower()
    return any(k in text for k in _EMERGENCY_KEYWORDS)


def _has_word(text: str, words: tuple[str, ...]) -> bool:
    return any(re.search(rf"\b{re.escape(w)}\b", text) for w in words)


def _extract_blood_group(message: str) -> str | None:
    upper = message.upper()
    for bg in _BLOOD_GROUPS:
        if re.search(rf"(?<![A-Z0-9]){re.escape(bg)}(?![A-Z0-9])", upper):
            return bg
    return None


def _format_patient_appointments(appts: list[dict], title: str) -> str:
    lines = [f"**{title}:**"]
    for a in appts:
        spec = f" ({a['specialization']})" if a.get("specialization") else ""
        status = f" — *{a['status']}*" if a.get("status") else ""
        note = f" | Note: {a['notes']}" if a.get("notes") else ""
        lines.append(f"- **{a['appt_date']}** at **{a['appt_time']}** with **{a['doctor']}**{spec}{status}{note}")
    return "\n".join(lines)


def _offline_patient_answer(message: str, ctx: dict, history: list[dict] | None = None) -> str:
    """Intelligent rule-based answers from the patient's live hospital data."""
    m = message.lower().strip()
    name = ctx.get("name", "there")
    profile = ctx.get("profile") or {}
    upcoming = ctx.get("upcoming", [])
    all_appts = ctx.get("appointments", []) or upcoming
    records = ctx.get("records", [])
    bills = ctx.get("bills", [])
    doctors = ctx.get("doctors", [])
    unpaid_count = int(ctx.get("unpaid_count", 0))
    unpaid_total = float(ctx.get("unpaid_total", 0.0))

    # 1. Greetings & capabilities
    if _has_word(m, ("hi", "hello", "hey", "good morning", "good evening", "good afternoon")) and len(m.split()) <= 5:
        parts = [f"Hi **{name}**! I'm your **MedVault Assistant**."]
        parts.append(
            f"Right now you have **{len(upcoming)}** upcoming appointment(s), "
            f"**{len(records)}** medical record(s), and **{unpaid_count}** unpaid bill(s)."
        )
        parts.append("Ask me about your appointments, bills, prescriptions, blood group, or available doctors!")
        return "\n\n".join(parts)

    if any(p in m for p in ("what can you do", "help me", "how to use", "capabilities", "options")):
        return (
            "Here is what I can answer for you right now:\n"
            "- **Appointments:** Check upcoming or past visits, times, doctors, and how to book.\n"
            "- **Doctors & Departments:** Find specialists (Cardiology, Neurology, Orthopedics, Pediatrics, General Medicine) and their available days.\n"
            "- **Medical Records:** View your diagnoses, treatments, prescriptions, and simple explanations of medical terms.\n"
            "- **Billing:** See unpaid dues, paid invoices, and invoice history.\n"
            "- **My Profile:** Check your Patient ID, blood group, contact details, and admission date."
        )

    # 2. How to book / portal instructions
    if any(p in m for p in ("how to book", "how do i book", "book an appointment", "schedule a visit", "make an appointment")):
        doc_count = len(doctors)
        doc_note = f"We currently have **{doc_count} doctors** available." if doc_count else ""
        return (
            f"To book a new appointment: {doc_note}\n"
            "1. Open **Book Appointment** (`/patient/book`) from the sidebar.\n"
            "2. Select your preferred doctor card.\n"
            "3. Pick a date and time slot, add optional symptoms/notes, and click **Confirm Appointment**."
        )

    # 3. Patient profile / personal info / blood group
    if any(w in m for w in ("blood group", "blood type", "my profile", "my details", "my info", "patient id", "admitted", "my age", "my phone", "my email")):
        if not profile:
            return f"You are signed in as **{name}**. Visit **Profile** (`/patient/profile`) to review your personal details."
        return (
            f"**Your Patient Profile (#{profile.get('patient_id', '—')}):**\n"
            f"- **Name:** {profile.get('name', name)}\n"
            f"- **Age / Gender:** {profile.get('age', '—')} yrs, {profile.get('gender', '—')}\n"
            f"- **Blood Group:** {profile.get('blood_group') or 'Not recorded'}\n"
            f"- **Phone:** {profile.get('phone') or '—'}\n"
            f"- **Email:** {profile.get('email') or '—'}\n"
            f"- **Admitted On:** {profile.get('admitted_on') or '—'}"
        )

    # 4. Doctors & departments lookup (including specific doctor by name)
    matched_docs = [
        d for d in doctors
        if any(len(part) >= 4 and part in m for part in (d.get("name") or "").lower().replace("dr.", "").split())
    ] if doctors else []
    if matched_docs:
        lines = ["**Doctor Details:**"]
        for d in matched_docs:
            dept = f" · {d['dept_name']}" if d.get("dept_name") else ""
            phone = f" · Phone: {d['phone']}" if d.get("phone") else ""
            lines.append(f"- **{_doc_label(d['name'])}** — {d.get('specialization', 'Specialist')}{dept} (Available: {d.get('available_days') or 'Mon-Fri'}{phone})")
        lines.append("\nYou can book with them from **Book Appointment** (`/patient/book`).")
        return "\n".join(lines)

    if any(w in m for w in ("available doctor", "which doctor", "find a doctor", "specialist", "cardio", "neuro", "ortho", "pediatr", "general medicine", "department", "list doctor")):
        if not doctors:
            return "You can browse all available doctors and their schedules on the **Book Appointment** page (`/patient/book`)."
        filtered = doctors
        for kw, spec_match in (
            ("cardio", "cardio"), ("heart", "cardio"),
            ("neuro", "neuro"), ("migraine", "neuro"), ("brain", "neuro"),
            ("ortho", "ortho"), ("bone", "ortho"), ("knee", "ortho"), ("joint", "ortho"),
            ("pediatr", "pediatr"), ("child", "pediatr"), ("kid", "pediatr"),
            ("general", "general"), ("fever", "general"),
        ):
            if kw in m:
                matches = [
                    d for d in doctors
                    if spec_match in (d.get("specialization") or "").lower()
                    or spec_match in (d.get("dept_name") or "").lower()
                ]
                if matches:
                    filtered = matches
                break
        lines = ["**Available Doctors:**"]
        for d in filtered:
            dept = f" · {d['dept_name']}" if d.get("dept_name") else ""
            days = d.get("available_days") or "Mon-Fri"
            lines.append(f"- **{_doc_label(d['name'])}** — {d.get('specialization', 'Specialist')}{dept} (Available: {days})")
        lines.append("\nYou can book with any of them on the **Book Appointment** page.")
        return "\n".join(lines)

    # 5. Appointments (upcoming, past, cancelled, completed)
    if any(w in m for w in ("appointment", "visit", "booking", "schedule", "doctor", "when is my")):
        if any(w in m for w in ("past", "history", "previous", "completed", "cancelled", "all")):
            if not all_appts:
                return "You have no appointments on record yet. Visit **Book Appointment** to schedule your first visit."
            return _format_patient_appointments(all_appts, "Your Appointments")
        if not upcoming:
            if all_appts:
                latest = all_appts[0]
                return (
                    "You have **no upcoming scheduled appointments** right now.\n\n"
                    f"Your most recent appointment was on **{latest['appt_date']}** with **{latest['doctor']}** "
                    f"(Status: **{latest.get('status', 'N/A')}**). You can book a new visit from **Book Appointment**."
                )
            return "You have no upcoming appointments. You can book one from the Book Appointment page."
        return _format_patient_appointments(upcoming, "Your upcoming appointments")

    # 6. Billing & invoices
    if any(w in m for w in ("bill", "pay", "invoice", "due", "owe", "fee", "payment", "paid", "pending", "cost")):
        want_paid = "paid" in m and "unpaid" not in m
        if want_paid and bills:
            paid_bills = [b for b in bills if b.get("paid")]
            if not paid_bills:
                return "You don't have any paid invoices on record yet."
            lines = ["**Your Paid Invoices:**"]
            for b in paid_bills[:6]:
                lines.append(f"- **Bill #{b['bill_id']}** — ₹{float(b['amount']):.2f} on {b['bill_date']} (Paid)")
            return "\n".join(lines)

        if unpaid_count == 0:
            if bills:
                return f"You have no unpaid bills. Well done! (You have {len(bills)} settled invoice(s) on record.)"
            return "You have no unpaid bills. Well done!"

        lines = [
            f"You have {unpaid_count} unpaid bill(s) totalling **₹{unpaid_total:.2f}**."
        ]
        unpaid_list = [b for b in bills if not b.get("paid")]
        for b in unpaid_list[:5]:
            lines.append(f"- **Bill #{b['bill_id']}** — ₹{float(b['amount']):.2f} (Issued {b['bill_date']})")
        lines.append("\nPlease visit the **Billing** page (`/patient/billing`) or contact the hospital front desk to settle your dues.")
        return "\n".join(lines)

    # 7. Medical records, diagnoses, prescriptions, and medical term explanations
    if any(w in m for w in ("record", "diagnos", "prescri", "medicine", "medication", "report", "treatment", "tablet", "drug", "explain")):
        # Check if user asks to explain a specific medical term
        for term, explanation in _COMMON_TERM_GLOSSARY.items():
            if term in m:
                extra = ""
                matching_rec = next(
                    (r for r in records if term in (r.get("diagnosis") or "").lower() or term in (r.get("prescription") or "").lower()),
                    None,
                )
                if matching_rec:
                    extra = f"\n\nFrom your record (**{matching_rec['record_date']}**): Diagnosis **{matching_rec['diagnosis']}**, Prescription **{matching_rec.get('prescription') or 'none'}**."
                return f"{explanation}{extra}\n\nPlease consult your doctor before changing any medication or dosage."

        if not records:
            return "No medical records are on file yet. Records are added after your doctor consultations."

        lines = ["**Your recent medical records:**"]
        for r in records:
            doc = f" by **{r['doctor']}**" if r.get("doctor") else ""
            tx = f" | Treatment: {r['treatment']}" if r.get("treatment") else ""
            lines.append(
                f"- **{r['record_date']}**{doc}: **{r['diagnosis']}**{tx} "
                f"(prescription: {r.get('prescription') or 'none'})"
            )
        lines.append("\nAsk your doctor before changing any medicine. You can also ask me to explain a specific term like *hypertension* or *amlodipine*.")
        return "\n".join(lines)

    # 8. Glossary check even if "explain" wasn't used
    for term, explanation in _COMMON_TERM_GLOSSARY.items():
        if term in m:
            return f"{explanation}\n\nPlease confirm any treatment questions directly with your doctor."

    # 9. Non-emergency symptom / health question fallback
    if any(w in m for w in ("pain", "fever", "headache", "cough", "cold", "dizzy", "nausea", "symptom", "sick", "hurt", "rash", "tired")):
        return (
            "I'm an informational portal assistant and cannot diagnose symptoms or prescribe treatment. "
            "If your symptoms feel severe or sudden, please call **112** or visit the nearest emergency room.\n\n"
            "For non-urgent symptoms, please **Book an Appointment** (`/patient/book`) with a **General Physician** or relevant specialist so a doctor can evaluate you properly."
        )

    # 10. General helpful fallback
    return (
        f"I can help you with your **appointments** ({len(upcoming)} upcoming), **medical records** ({len(records)} on file), "
        f"**bills** ({unpaid_count} unpaid), **profile details**, and **available doctors**.\n\n"
        "Try asking:\n"
        "- *\"What are my upcoming appointments?\"*\n"
        "- *\"Do I have any unpaid bills?\"*\n"
        "- *\"Show my medical records\"*\n"
        "- *\"Which cardiologists are available?\"*"
    )


def _format_admin_patient_card(p: dict) -> str:
    """Format a rich patient summary for Admin answers."""
    lines = [
        f"**Patient #{p['patient_id']} — {p['name']}**",
        f"- **Demographics:** {p.get('age', '—')} yrs, {p.get('gender', '—')} | Blood Group: **{p.get('blood_group') or '—'}**",
        f"- **Contact:** {p.get('phone') or '—'} | {p.get('email') or 'No email'}",
        f"- **Admitted On:** {p.get('admitted_on') or '—'}",
    ]
    if p.get("address"):
        lines.append(f"- **Address:** {p['address']}")
    if "appt_count" in p:
        lines.append(f"- **Appointments:** {p['appt_count']} total ({p.get('scheduled_count', 0)} scheduled)")
    if p.get("latest_diagnosis"):
        lines.append(f"- **Latest Record:** {p['latest_diagnosis']} (Rx: {p.get('latest_prescription') or 'none'})")
    if "unpaid_total" in p:
        unpaid = float(p.get("unpaid_total") or 0)
        lines.append(f"- **Billing:** ₹{unpaid:.2f} pending" if unpaid > 0 else "- **Billing:** All bills settled (₹0.00 pending)")
    return "\n".join(lines)


def _offline_staff_answer(message: str, role: str, ctx: dict) -> str:
    """Intelligent, live-database-grounded answers for Admin and Doctor portals."""
    m = message.lower().strip()
    stats = ctx.get("stats") or {}

    if role == "doctor":
        doc = ctx.get("doctor") or {}
        doc_label = _doc_label(doc.get("name", "Doctor"))
        today_appts = ctx.get("today_appts", [])
        upcoming = ctx.get("upcoming_appts", [])
        patients = ctx.get("patients", [])
        matched = ctx.get("matched_patients", [])

        if _has_word(m, ("hi", "hello", "hey")) and len(m.split()) <= 4:
            return (
                f"Hello **{doc_label}**! You have **{len(today_appts)}** appointment(s) today "
                f"and **{stats.get('scheduled', 0)}** scheduled overall.\n\n"
                "Ask me about **today's schedule**, **upcoming appointments**, **your patients**, or search a patient by name."
            )

        if matched:
            return "\n\n".join(_format_admin_patient_card(p) for p in matched[:4])

        if any(w in m for w in ("today", "queue", "schedule")):
            if not today_appts:
                return "You have no appointments scheduled for today."
            lines = [f"**Today's Schedule ({len(today_appts)}):**"]
            for a in today_appts:
                lines.append(f"- **{a['appt_time']}** — {a['patient']} ({a.get('age', '—')} yrs, {a.get('blood_group') or '—'}) · *{a['status']}*")
            return "\n".join(lines)

        if any(w in m for w in ("appointment", "upcoming", "visit")):
            if not upcoming:
                return f"You have **{stats.get('scheduled', 0)}** scheduled and **{stats.get('completed', 0)}** completed appointments."
            lines = ["**Your Upcoming Appointments:**"]
            for a in upcoming[:8]:
                lines.append(f"- **{a['appt_date']}** at **{a['appt_time']}** — {a['patient']} (*{a['status']}*)")
            return "\n".join(lines)

        if any(w in m for w in ("patient", "who")):
            if not patients:
                return "No patients have booked appointments with you yet."
            lines = [f"**Your Consulted Patients ({len(patients)}):**"]
            for p in patients[:10]:
                lines.append(f"- **#{p['patient_id']} {p['name']}** — {p.get('age', '—')} yrs, {p.get('gender', '—')}, Blood: {p.get('blood_group') or '—'}")
            return "\n".join(lines)

        if any(w in m for w in ("profile", "department", "license", "available")):
            return (
                f"**{doc_label}** — {doc.get('specialization', 'Specialist')} ({doc.get('dept_name', 'General Medicine')})\n"
                f"- **License:** {doc.get('license_number') or '—'}\n"
                f"- **Available Days:** {doc.get('available_days') or 'Mon-Fri'}\n"
                f"- **Stats:** {stats.get('scheduled', 0)} scheduled, {stats.get('completed', 0)} completed"
            )

        return (
            f"I can help you check **today's schedule** ({len(today_appts)} today), **upcoming appointments**, "
            f"**your patients** ({len(patients)}), or look up a specific patient by name."
        )

    # ── ADMIN ASSISTANT ─────────────────────────────────
    matched_patients = ctx.get("matched_patients", [])
    recent_patients = ctx.get("recent_patients", [])
    doctors = ctx.get("doctors", [])
    today_appts = ctx.get("today_appts", [])
    recent_appts = ctx.get("recent_appts", [])
    unpaid_bills = ctx.get("unpaid_bills", [])
    blood_groups = ctx.get("blood_groups", [])

    if _has_word(m, ("hi", "hello", "hey")) and len(m.split()) <= 5:
        return (
            "Hello **Administrator**! I have live access to MedVault hospital records.\n\n"
            f"**Quick Snapshot:** {stats.get('patients_count', 0)} patients · {stats.get('doctors_count', 0)} doctors · "
            f"{stats.get('scheduled_appts', 0)} scheduled appointments · ₹{float(stats.get('pending_revenue', 0)):.2f} pending dues.\n\n"
            "Try asking: *\"Find patient Arjun\"*, *\"Who has unpaid bills?\"*, *\"Blood group O+ patients\"*, or *\"Today's appointments\"*."
        )

    if any(p in m for p in ("what can you do", "help", "capabilities")):
        return (
            "As the **MedVault Admin Assistant**, I can answer live questions using your hospital database:\n"
            "- **Patient Lookup:** *\"Find patient Arjun\"*, *\"Patient #3\"*, *\"Recent patients\"*\n"
            "- **Blood Groups:** *\"Who has O+ blood?\"*, *\"Blood group summary\"*\n"
            "- **Billing & Revenue:** *\"Unpaid bills\"*, *\"Revenue summary\"*, *\"Who owes money?\"*\n"
            "- **Appointments:** *\"Today's appointments\"*, *\"Scheduled appointments\"*, *\"Cancelled visits\"*\n"
            "- **Doctors & Workload:** *\"List all doctors\"*, *\"Cardiology doctors\"*, *\"Doctor workload\"*\n"
            "- **Hospital Overview:** *\"Give me a hospital summary\"*"
        )

    # 1. Blood group specific or breakdown query
    bg = _extract_blood_group(message)
    if bg or "blood" in m:
        if bg:
            matches = ctx.get("blood_group_patients") or [
                p for p in recent_patients if (p.get("blood_group") or "").upper() == bg
            ]
            if not matches:
                return f"No patients with blood group **{bg}** were found in the database."
            lines = [f"**Patients with Blood Group {bg} ({len(matches)}):**"]
            for p in matches:
                lines.append(f"- **#{p['patient_id']} {p['name']}** — {p.get('age', '—')} yrs, {p.get('gender', '—')} | Phone: {p.get('phone') or '—'}")
            return "\n".join(lines)
        if blood_groups:
            lines = ["**Patients by Blood Group:**"]
            for b in blood_groups:
                lines.append(f"- **{b['blood_group'] or 'Unknown'}:** {b['total']} patient(s)")
            return "\n".join(lines)

    # 2. Specific patient match (from SQL lookup in app.py)
    is_aggregate_query = any(
        w in m for w in (
            "all patient", "how many patient", "total patient", "list patient", "recent patient",
            "summary", "overview", "unpaid", "pending", "revenue", "collected", "invoices",
            "all bill", "which patient", "who has", "who owe", "today's appointment",
            "all appointment", "doctor workload", "list doctor", "all doctor",
        )
    )
    if matched_patients and not is_aggregate_query:
        cards = [_format_admin_patient_card(p) for p in matched_patients[:4]]
        return "\n\n".join(cards)

    # 3. Unpaid bills / billing / revenue queries
    if any(w in m for w in ("unpaid", "pending", "owe", "due", "bill", "revenue", "collected", "invoice", "payment")):
        total_rev = float(stats.get("total_revenue", 0))
        collected = float(stats.get("collected_revenue", 0))
        pending = float(stats.get("pending_revenue", 0))
        lines = [
            f"**Billing & Revenue Summary:** Total Billed **₹{total_rev:.2f}** · Collected **₹{collected:.2f}** · Pending **₹{pending:.2f}**."
        ]
        if unpaid_bills:
            lines.append(f"\n**Unpaid Invoices ({len(unpaid_bills)}):**")
            for b in unpaid_bills[:10]:
                lines.append(f"- **Bill #{b['bill_id']}** — **{b['patient']}** (#{b['patient_id']}): **₹{float(b['amount']):.2f}** (Date: {b['bill_date']})")
        else:
            lines.append("\nAll invoices are currently **paid**!")
        return "\n".join(lines)

    # 4. Appointments queries
    if any(w in m for w in ("appointment", "schedule", "today", "cancelled", "completed", "visit")):
        if "today" in m:
            if not today_appts:
                return f"There are **0 appointments** scheduled for today. Overall scheduled appointments: **{stats.get('scheduled_appts', 0)}**."
            lines = [f"**Today's Appointments ({len(today_appts)}):**"]
            for a in today_appts:
                lines.append(f"- **{a['appt_time']}** — {a['patient']} with {a['doctor']} ({a.get('specialization', '')}) · *{a['status']}*")
            return "\n".join(lines)

        want_status = None
        if "scheduled" in m:
            want_status = "Scheduled"
        elif "completed" in m:
            want_status = "Completed"
        elif "cancel" in m:
            want_status = "Cancelled"

        filtered_appts = [a for a in recent_appts if not want_status or a.get("status") == want_status]
        header = f"**{want_status or 'Recent'} Appointments ({len(filtered_appts)}):**"
        lines = [
            f"**Appointment Counts:** {stats.get('scheduled_appts', 0)} Scheduled · "
            f"{stats.get('completed_appts', 0)} Completed · {stats.get('cancelled_appts', 0)} Cancelled."
        ]
        if filtered_appts:
            lines.append(f"\n{header}")
            for a in filtered_appts[:8]:
                lines.append(f"- **#{a['appointment_id']}** {a['appt_date']} {a['appt_time']} — {a['patient']} with {a['doctor']} (*{a['status']}*)")
        return "\n".join(lines)

    # 5. Doctors & workload
    if any(w in m for w in ("doctor", "workload", "cardiolog", "neurolog", "orthoped", "pediatr", "department")):
        if not doctors:
            return "No doctors are currently registered."
        filtered_docs = doctors
        for kw in ("cardio", "neuro", "ortho", "pediatr", "general"):
            if kw in m:
                sub = [d for d in doctors if kw in (d.get("specialization") or "").lower() or kw in (d.get("dept_name") or "").lower()]
                if sub:
                    filtered_docs = sub
                break
        lines = [f"**Doctors Directory ({len(filtered_docs)}):**"]
        for d in filtered_docs:
            appts = d.get("total_appts", 0)
            lines.append(
                f"- **{d['name']}** ({d.get('specialization', 'Specialist')}, {d.get('dept_name', 'General')}) "
                f"— {d.get('available_days', 'Mon-Fri')} · **{appts}** appt(s)"
            )
        return "\n".join(lines)

    # 6. Patients count / list / demographics / search miss
    if any(w in m for w in ("patient", "admitted", "find", "search", "lookup", "who is", "tell me about", "details")):
        if matched_patients:
            return "\n\n".join(_format_admin_patient_card(p) for p in matched_patients[:4])
        if any(w in m for w in ("find", "search", "lookup", "who is", "tell me about")) and not any(w in m for w in ("all", "list", "recent", "total", "how many")):
            return (
                "I couldn't find a patient matching that query. "
                "Try searching by **full/partial name** (e.g. *\"Find patient Arjun\"*), **Patient ID** (e.g. *\"Patient #1\"*), or **blood group** (e.g. *\"O+ patients\"*)."
            )
        lines = [
            f"**Patients Overview:** There are currently **{stats.get('patients_count', 0)}** registered patient(s)."
        ]
        if stats.get("avg_age"):
            lines[0] += f" Average age: **{stats['avg_age']} yrs**."
        if recent_patients:
            lines.append("\n**Recent Patients:**")
            for p in recent_patients[:8]:
                lines.append(
                    f"- **#{p['patient_id']} {p['name']}** — {p.get('age', '—')} yrs, {p.get('gender', '—')}, "
                    f"Blood: {p.get('blood_group') or '—'} | Admitted: {p.get('admitted_on') or '—'}"
                )
        return "\n".join(lines)

    # 7. Hospital summary / report
    if any(w in m for w in ("summary", "overview", "report", "stat", "dashboard", "kpi")):
        return (
            "**MedVault Hospital Summary:**\n"
            f"- **Patients:** {stats.get('patients_count', 0)} registered\n"
            f"- **Doctors:** {stats.get('doctors_count', 0)} active\n"
            f"- **Appointments:** {stats.get('scheduled_appts', 0)} scheduled, {stats.get('completed_appts', 0)} completed, {stats.get('cancelled_appts', 0)} cancelled\n"
            f"- **Revenue:** ₹{float(stats.get('total_revenue', 0)):.2f} billed (₹{float(stats.get('collected_revenue', 0)):.2f} collected, ₹{float(stats.get('pending_revenue', 0)):.2f} pending)"
        )

    # 8. If nothing matched, check if matched_patients wasn't empty
    if matched_patients:
        return "\n\n".join(_format_admin_patient_card(p) for p in matched_patients[:4])

    return (
        "I can answer questions about **patients**, **doctors**, **appointments**, **unpaid bills**, and **hospital reports**.\n\n"
        "Try asking:\n"
        "- *\"Find patient Arjun\"* or *\"Patient #1\"*\n"
        "- *\"Which patients have unpaid bills?\"*\n"
        "- *\"Show blood group breakdown\"*\n"
        "- *\"Give me a hospital summary\"*"
    )


def suggest_followups(role: str, message: str, ctx: dict | None = None) -> list[str]:
    """Return 3 context-relevant follow-up prompt suggestions."""
    m = message.lower()
    if role == "patient":
        if "bill" in m or "pay" in m:
            return ["What are my upcoming appointments?", "Show my medical records", "How do I book a visit?"]
        if "record" in m or "diagnos" in m or "prescri" in m:
            return ["What are my upcoming appointments?", "Do I have any unpaid bills?", "Which doctors are available?"]
        if "doctor" in m or "book" in m:
            return ["What are my upcoming appointments?", "Show my medical records", "What is my blood group?"]
        return ["Show my upcoming appointments", "Do I have unpaid bills?", "Summarise my medical records"]
    if role == "doctor":
        return ["Show today's schedule", "List my consulted patients", "Show my upcoming appointments"]
    if role == "admin":
        if "bill" in m or "unpaid" in m or "revenue" in m:
            return ["Give me a hospital summary", "Show recent patients", "Today's appointments"]
        if "patient" in m or "blood" in m:
            return ["Who has unpaid bills?", "Show blood group breakdown", "Doctor workload summary"]
        return ["Show recent patients", "Who has unpaid bills?", "Give me a hospital summary"]
    return ["How do I login?", "What features does MedVault offer?"]


class HospitalAI:
    """High-level, hospital-specific AI operations built on a provider."""

    def __init__(self, provider: AIProvider):
        self.provider = provider

    def _ask(self, system_extra: str, user_prompt: str) -> str:
        return self.provider.complete(f"{_BASE_SYSTEM} {system_extra}".strip(), user_prompt)

    def patient_assistant(self, message: str, ctx: dict, history: list[dict] | None = None) -> str:
        """Answer a patient's question using only that patient's own data as context."""
        if is_emergency(message):
            return EMERGENCY_TEXT
        if isinstance(self.provider, MockProvider):
            return _offline_patient_answer(message, ctx, history=history)

        profile = ctx.get("profile") or {}
        upcoming = "\n".join(
            f"- {a['appt_date']} {a['appt_time']} with {a['doctor']} ({a['specialization']}), status {a['status']}"
            for a in ctx.get("upcoming", [])) or "- none"
        all_appts = "\n".join(
            f"- {a['appt_date']} {a['appt_time']} with {a['doctor']} ({a.get('specialization', '')}), status {a.get('status', '')}"
            for a in ctx.get("appointments", [])) or "- none"
        records = "\n".join(
            f"- {r['record_date']} ({r.get('doctor', 'Doctor')}): diagnosis {r['diagnosis']}; "
            f"treatment {r.get('treatment') or 'none'}; prescription {r.get('prescription') or 'none'}"
            for r in ctx.get("records", [])) or "- none"
        bills = "\n".join(
            f"- Bill #{b['bill_id']}: ₹{float(b['amount']):.2f} on {b['bill_date']} ({'Paid' if b.get('paid') else 'Unpaid'})"
            for b in ctx.get("bills", [])) or "- none"
        doctors = "\n".join(
            f"- {d['name']} ({d.get('specialization', '')}, {d.get('dept_name', '')}), days: {d.get('available_days', 'Mon-Fri')}"
            for d in ctx.get("doctors", [])) or "- none"

        system = (
            "You are MedVault Assistant, a patient-facing assistant for a hospital portal. "
            f"Patient name: {ctx.get('name', 'Patient')}. "
            "Use ONLY the data below when talking about this patient or hospital doctors. Never invent appointments, "
            "results, or bills. Explain medical terms simply. Never change or recommend dosages. "
            "For symptoms, diagnosis, or medicine questions, advise contacting their doctor. "
            "Keep answers concise, well-formatted with bullet points where helpful, and friendly.\n\n"
            f"PATIENT PROFILE:\nID #{profile.get('patient_id', 'N/A')}, Age {profile.get('age', 'N/A')}, "
            f"Gender {profile.get('gender', 'N/A')}, Blood Group {profile.get('blood_group', 'N/A')}, "
            f"Phone {profile.get('phone', 'N/A')}, Admitted {profile.get('admitted_on', 'N/A')}\n\n"
            f"UPCOMING APPOINTMENTS:\n{upcoming}\n\n"
            f"ALL RECENT APPOINTMENTS:\n{all_appts}\n\n"
            f"RECENT MEDICAL RECORDS:\n{records}\n\n"
            f"UNPAID BILLS: {ctx.get('unpaid_count', 0)} totalling ₹{ctx.get('unpaid_total', 0):.2f}\n"
            f"RECENT BILLS:\n{bills}\n\n"
            f"AVAILABLE HOSPITAL DOCTORS:\n{doctors}"
        )
        messages = list(history or []) + [{"role": "user", "content": message}]
        return self.provider.complete_messages(system, messages)

    def stream_patient_assistant(self, message: str, ctx: dict, history: list[dict] | None = None) -> Generator[str, None, None]:
        """Stream a patient assistant reply, chunk by chunk."""
        if is_emergency(message):
            yield EMERGENCY_TEXT
            return
        if isinstance(self.provider, MockProvider):
            # Simulate streaming by yielding words with a tiny delay
            full = _offline_patient_answer(message, ctx, history=history)
            for word in full.split(" "):
                yield word + " "
                time.sleep(0.015)
            return

        profile = ctx.get("profile") or {}
        upcoming = "\n".join(
            f"- {a['appt_date']} {a['appt_time']} with {a['doctor']} ({a['specialization']}), status {a['status']}"
            for a in ctx.get("upcoming", [])) or "- none"
        all_appts = "\n".join(
            f"- {a['appt_date']} {a['appt_time']} with {a['doctor']} ({a.get('specialization', '')}), status {a.get('status', '')}"
            for a in ctx.get("appointments", [])) or "- none"
        records = "\n".join(
            f"- {r['record_date']} ({r.get('doctor', 'Doctor')}): diagnosis {r['diagnosis']}; "
            f"treatment {r.get('treatment') or 'none'}; prescription {r.get('prescription') or 'none'}"
            for r in ctx.get("records", [])) or "- none"
        bills = "\n".join(
            f"- Bill #{b['bill_id']}: ₹{float(b['amount']):.2f} on {b['bill_date']} ({'Paid' if b.get('paid') else 'Unpaid'})"
            for b in ctx.get("bills", [])) or "- none"
        doctors = "\n".join(
            f"- {d['name']} ({d.get('specialization', '')}, {d.get('dept_name', '')}), days: {d.get('available_days', 'Mon-Fri')}"
            for d in ctx.get("doctors", [])) or "- none"

        system = (
            "You are MedVault Assistant, a patient-facing assistant for a hospital portal. "
            f"Patient name: {ctx.get('name', 'Patient')}. "
            "Use ONLY the data below when talking about this patient or hospital doctors. Never invent appointments, "
            "results, or bills. Explain medical terms simply. Never change or recommend dosages. "
            "For symptoms, diagnosis, or medicine questions, advise contacting their doctor. "
            "Keep answers concise, well-formatted with bullet points where helpful, and friendly.\n\n"
            f"PATIENT PROFILE:\nID #{profile.get('patient_id', 'N/A')}, Age {profile.get('age', 'N/A')}, "
            f"Gender {profile.get('gender', 'N/A')}, Blood Group {profile.get('blood_group', 'N/A')}, "
            f"Phone {profile.get('phone', 'N/A')}, Admitted {profile.get('admitted_on', 'N/A')}\n\n"
            f"UPCOMING APPOINTMENTS:\n{upcoming}\n\n"
            f"ALL RECENT APPOINTMENTS:\n{all_appts}\n\n"
            f"RECENT MEDICAL RECORDS:\n{records}\n\n"
            f"UNPAID BILLS: {ctx.get('unpaid_count', 0)} totalling ₹{ctx.get('unpaid_total', 0):.2f}\n"
            f"RECENT BILLS:\n{bills}\n\n"
            f"AVAILABLE HOSPITAL DOCTORS:\n{doctors}"
        )
        messages = list(history or []) + [{"role": "user", "content": message}]
        yield from self.provider.stream_messages(system, messages)

    def staff_assistant(self, message: str, role: str, ctx: dict, history: list[dict] | None = None) -> str:
        """Answer an Admin or Doctor question grounded in live hospital database context."""
        if isinstance(self.provider, MockProvider):
            return _offline_staff_answer(message, role, ctx)

        context_json = json.dumps(ctx, default=str, ensure_ascii=False)
        system = (
            f"You are MedVault Clinical & Operations Assistant helping a logged-in {role}. "
            "Answer accurately using ONLY the live hospital database context provided below. "
            "Never invent patient IDs, names, diagnoses, or financial numbers. "
            "Do not diagnose, prescribe, change medication dosages, or recommend treatment; "
            "support documentation and operations only, and refer clinical decisions to a qualified clinician. "
            "Format clearly with short bullet points and bold labels.\n\n"
            f"LIVE DATABASE CONTEXT:\n{context_json[:12000]}"
        )
        messages = list(history or []) + [{"role": "user", "content": message}]
        return self.provider.complete_messages(system, messages)

    def stream_staff_assistant(self, message: str, role: str, ctx: dict, history: list[dict] | None = None) -> Generator[str, None, None]:
        """Stream a staff assistant reply, chunk by chunk."""
        if isinstance(self.provider, MockProvider):
            full = _offline_staff_answer(message, role, ctx)
            for word in full.split(" "):
                yield word + " "
                time.sleep(0.015)
            return

        context_json = json.dumps(ctx, default=str, ensure_ascii=False)
        system = (
            f"You are MedVault Clinical & Operations Assistant helping a logged-in {role}. "
            "Answer accurately using ONLY the live hospital database context provided below. "
            "Never invent patient IDs, names, diagnoses, or financial numbers. "
            "Do not diagnose, prescribe, change medication dosages, or recommend treatment; "
            "support documentation and operations only, and refer clinical decisions to a qualified clinician. "
            "Format clearly with short bullet points and bold labels.\n\n"
            f"LIVE DATABASE CONTEXT:\n{context_json[:12000]}"
        )
        messages = list(history or []) + [{"role": "user", "content": message}]
        yield from self.provider.stream_messages(system, messages)

    def stream_chat(self, message: str, role: str = "guest", ctx: dict | None = None, history: list[dict] | None = None) -> Generator[str, None, None]:
        """Stream a general hospital assistant reply, chunk by chunk."""
        if ctx is not None and role in ("admin", "doctor"):
            yield from self.stream_staff_assistant(message, role=role, ctx=ctx, history=history)
            return
        if ctx is not None and role == "patient":
            yield from self.stream_patient_assistant(message, ctx=ctx, history=history)
            return

        if isinstance(self.provider, MockProvider):
            full = _offline_staff_answer(message, role, ctx or {})
            for word in full.split(" "):
                yield word + " "
                time.sleep(0.015)
            return

        system = (
            "You are MedVault Assistant, a helpful assistant for a hospital management portal. "
            f"The user is a {role}. Help with using the portal, booking appointments, "
            "understanding bills and records, and general health information. "
            "For medical decisions, advise contacting a doctor. Keep answers short."
        )
        messages = list(history or []) + [{"role": "user", "content": message}]
        yield from self.provider.stream_messages(system, messages)

    def summarize_medical_record(self, diagnosis: str, treatment: str = "",
                                 prescription: str = "", notes: str = "") -> str:
        """Short clinical summary of a medical record for staff."""
        prompt = (
            f"Diagnosis: {diagnosis or 'N/A'}\n"
            f"Treatment: {treatment or 'N/A'}\n"
            f"Prescription: {prescription or 'N/A'}\n"
            f"Notes: {notes or 'N/A'}\n\n"
            "Write a 3-sentence clinical summary for the treating team."
        )
        return self._ask("Summarize medical records for clinical staff.", prompt)

    def explain_for_patient(self, diagnosis: str, prescription: str = "") -> str:
        """Plain-language explanation of a diagnosis and prescription for a patient."""
        prompt = (
            f"Diagnosis: {diagnosis or 'N/A'}\n"
            f"Prescription: {prescription or 'N/A'}\n\n"
            "Explain this in simple, reassuring language a non-medical patient can "
            "understand. Do not change dosages. Advise contacting the doctor with questions."
        )
        return self._ask("Explain medical information in plain language for patients.", prompt)

    def summarize_appointments(self, rows: list) -> str:
        """Overview of a list of appointment rows (dicts) for the front desk."""
        if not rows:
            return "No appointments to summarize."
        lines = []
        for r in rows:
            lines.append(
                f"- {r.get('appt_date')} {r.get('appt_time')} | "
                f"patient: {r.get('patient')} | doctor: {r.get('doctor')} | "
                f"status: {r.get('status', 'N/A')}"
            )
        prompt = "\n".join(lines) + "\n\nGive a short overview: counts by status and any conflicts."
        return self._ask("Summarize appointment schedules for the front desk.", prompt)

    def chat(self, message: str, role: str = "guest", ctx: dict | None = None, history: list[dict] | None = None) -> str:
        """General hospital assistant chat for a logged-in user."""
        if ctx is not None and role in ("admin", "doctor"):
            return self.staff_assistant(message, role=role, ctx=ctx, history=history)
        if ctx is not None and role == "patient":
            return self.patient_assistant(message, ctx=ctx, history=history)

        if isinstance(self.provider, MockProvider):
            return _offline_staff_answer(message, role, ctx or {})

        system = (
            "You are MedVault Assistant, a helpful assistant for a hospital management portal. "
            f"The user is a {role}. Help with using the portal, booking appointments, "
            "understanding bills and records, and general health information. "
            "For medical decisions, advise contacting a doctor. Keep answers short."
        )
        messages = list(history or []) + [{"role": "user", "content": message}]
        return self.provider.complete_messages(system, messages)

    def with_disclaimer(self, text: str) -> str:
        return f"{text}\n\n({DISCLAIMER})"


# ─── FACTORY ──────────────────────────────────────────
_service = None


def get_ai_service() -> HospitalAI:
    """Return a shared HospitalAI instance configured from environment variables."""
    global _service
    if _service is None:
        _service = HospitalAI(build_provider(AIConfig.from_env()))
    return _service
