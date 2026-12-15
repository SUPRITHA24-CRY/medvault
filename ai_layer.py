"""
HOSPITAL — AI Layer
═══════════════════════════════════════════════════════
  Provider-agnostic AI service used by app.py and hospital_dbms.py.

  Providers
    • openai  — any OpenAI-compatible Chat Completions endpoint
                (OpenAI, Azure OpenAI proxy, Ollama, LM Studio, vLLM, ...)
    • mock    — deterministic offline responses (default; for dev/tests)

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
import os
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass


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


class MockProvider(AIProvider):
    """Offline provider that returns a deterministic, readable reply."""

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        lines = [ln.strip() for ln in user_prompt.splitlines() if ln.strip()]
        preview = " | ".join(lines[:6])
        return f"[MOCK AI] Offline mode, so no live answer is generated. Input received: {preview}"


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
        payload = {
            "model": self.model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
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
    "If information is missing, say so."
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


def is_emergency(message: str) -> bool:
    """Cheap safety check that runs before any AI call."""
    text = message.lower()
    return any(k in text for k in _EMERGENCY_KEYWORDS)


def _offline_patient_answer(message: str, ctx: dict) -> str:
    """Rule-based answers from the patient's own data, used when no AI provider is configured."""
    m = message.lower()
    if any(w in m for w in ("appointment", "visit", "doctor", "booking", "book")):
        appts = ctx.get("upcoming", [])
        if not appts:
            return "You have no upcoming appointments. You can book one from the Book Appointment page."
        lines = [f"- {a['appt_date']} at {a['appt_time']} with {a['doctor']} ({a['specialization']})"
                 for a in appts]
        return "Your upcoming appointments:\n" + "\n".join(lines)
    if any(w in m for w in ("bill", "pay", "invoice", "due", "owe", "fee")):
        if ctx.get("unpaid_count", 0) == 0:
            return "You have no unpaid bills. Well done!"
        return (f"You have {ctx['unpaid_count']} unpaid bill(s) totalling ₹{ctx['unpaid_total']:.2f}. "
                "Please visit the Billing page or contact the hospital front desk to pay.")
    if any(w in m for w in ("record", "diagnos", "prescri", "medicine", "medication", "report")):
        recs = ctx.get("records", [])
        if not recs:
            return "No medical records are on file yet."
        lines = [f"- {r['record_date']}: {r['diagnosis']} (prescription: {r['prescription'] or 'none'})"
                 for r in recs]
        return "Your recent records:\n" + "\n".join(lines) + "\n\nAsk your doctor before changing any medicine."
    return ("I can help with your appointments, bills, and medical records. "
            "For anything medical, please contact your doctor. (AI chat is in offline mode; "
            "set AI_PROVIDER=openai for full answers.)")


def _offline_portal_answer(message: str, role: str) -> str:
    """Give role-aware portal guidance when a live language model is not configured."""
    m = message.lower()
    if is_emergency(message):
        return EMERGENCY_TEXT
    if any(w in m for w in ("appointment", "schedule", "booking", "book", "visit")):
        if role == "patient":
            return "Open Book Appointment to choose a doctor and request a visit. Track it under Appointments."
        if role == "doctor":
            return "Open My Appointments to review your schedule and update appointment status."
        return "Open Appointments in the admin sidebar to review and manage scheduled visits."
    if any(w in m for w in ("bill", "billing", "payment", "invoice", "fee")):
        if role == "patient":
            return "Open Billing in your patient portal to review your bills and payment status."
        return "Open Billing in the admin sidebar to review charges and payment status."
    if any(w in m for w in ("record", "diagnos", "prescri", "medical history")):
        if role == "patient":
            return "Open My Records to view the medical records shared with your account. Contact your doctor about medical questions."
        if role == "doctor":
            return "Open My Patients, select a patient, and use the record actions to review or add clinical notes."
        return "Open Patients and select a patient to review their available records."
    if "patient" in m:
        if role == "admin":
            return "Open Patients in the admin sidebar to search records or add a patient."
        if role == "doctor":
            return "Open My Patients to review the patients assigned to your care."
        return "Your personal information is available from Profile in the patient sidebar."
    if "doctor" in m or "physician" in m:
        if role == "admin":
            return "Open Doctors in the admin sidebar to review the directory or add a doctor."
        if role == "doctor":
            return "Open Profile to review your professional details."
        return "Open Book Appointment to browse doctors and request an appointment."
    if "report" in m or "analytics" in m:
        return "Open Reports in the admin sidebar for hospital summaries and billing analytics."
    if any(w in m for w in ("symptom", "medicine", "medication", "diagnosis", "treatment", "health")):
        return "I can’t assess symptoms or recommend treatment. Please contact your doctor; call 112 for an emergency."
    return (
        "The portal assistant is active in offline mode. I can guide you through appointments, "
        "patients, records, and billing. For open-ended AI answers, configure AI_PROVIDER and "
        "AI_API_KEY in your local .env file."
    )


class HospitalAI:
    """High-level, hospital-specific AI operations built on a provider."""

    def patient_assistant(self, message: str, ctx: dict) -> str:
        """Answer a patient's question using only that patient's own data as context."""
        if is_emergency(message):
            return EMERGENCY_TEXT
        if isinstance(self.provider, MockProvider):
            return _offline_patient_answer(message, ctx)
        upcoming = "\n".join(
            f"- {a['appt_date']} {a['appt_time']} with {a['doctor']} ({a['specialization']}), status {a['status']}"
            for a in ctx.get("upcoming", [])) or "- none"
        records = "\n".join(
            f"- {r['record_date']}: diagnosis {r['diagnosis']}; prescription {r['prescription'] or 'none'}"
            for r in ctx.get("records", [])) or "- none"
        system = (
            "You are MedVault Assistant, a patient-facing assistant for a hospital portal. "
            f"Patient name: {ctx.get('name', 'Patient')}. "
            "Use ONLY the data below when talking about this patient. Never invent appointments, "
            "results, or bills. Explain medical terms simply. Never change or recommend dosages. "
            "For symptoms, diagnosis, or medicine questions, advise contacting their doctor. "
            "Keep answers short and friendly.\n\n"
            f"UPCOMING APPOINTMENTS:\n{upcoming}\n\n"
            f"RECENT MEDICAL RECORDS:\n{records}\n\n"
            f"UNPAID BILLS: {ctx.get('unpaid_count', 0)} totalling ₹{ctx.get('unpaid_total', 0):.2f}"
        )
        return self.provider.complete(system, message)

    def __init__(self, provider: AIProvider):
        self.provider = provider

    def _ask(self, system_extra: str, user_prompt: str) -> str:
        return self.provider.complete(f"{_BASE_SYSTEM} {system_extra}".strip(), user_prompt)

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

    def chat(self, message: str, role: str = "guest") -> str:
        """General hospital assistant chat for a logged-in user."""
        if isinstance(self.provider, MockProvider):
            return _offline_portal_answer(message, role)
        system = (
            "You are MedVault Assistant, a helpful assistant for a hospital management portal. "
            f"The user is a {role}. Help with using the portal, booking appointments, "
            "understanding bills and records, and general health information. "
            "For medical decisions, advise contacting a doctor. Keep answers short."
        )
        return self.provider.complete(system, message)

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
