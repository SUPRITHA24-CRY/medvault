import unittest

from ai_layer import (
    AIConfig,
    AIError,
    HospitalAI,
    MockProvider,
    OpenAICompatibleProvider,
    build_provider,
    is_emergency,
)


class TestHospitalAI(unittest.TestCase):

    def setUp(self):
        self.ai = HospitalAI(MockProvider())

    def test_summarize_medical_record_returns_text(self):
        out = self.ai.summarize_medical_record("Flu", "Rest", "Paracetamol", "Mild fever")
        self.assertIn("MOCK AI", out)
        self.assertIn("Flu", out)

    def test_explain_for_patient_handles_missing_fields(self):
        out = self.ai.explain_for_patient("Cold")
        self.assertIn("N/A", out)

    def test_summarize_appointments_empty(self):
        self.assertEqual(self.ai.summarize_appointments([]), "No appointments to summarize.")

    def test_summarize_appointments_with_rows(self):
        rows = [{"appt_date": "2026-01-01", "appt_time": "10:00:00",
                 "patient": "A", "doctor": "Dr. X", "status": "Scheduled"}]
        out = self.ai.summarize_appointments(rows)
        self.assertIn("Dr. X", out)

    def test_disclaimer_appended(self):
        self.assertIn("clinician", self.ai.with_disclaimer("hi"))


class TestConfigAndProviders(unittest.TestCase):

    def test_default_config_is_mock(self):
        cfg = AIConfig()
        self.assertIsInstance(build_provider(cfg), MockProvider)

    def test_openai_requires_key(self):
        with self.assertRaises(AIError):
            build_provider(AIConfig(provider="openai", api_key=""))

    def test_unknown_provider_raises(self):
        with self.assertRaises(AIError):
            build_provider(AIConfig(provider="nope"))

    def test_openai_provider_unreachable_raises_ai_error(self):
        provider = OpenAICompatibleProvider(
            api_key="x", base_url="http://127.0.0.1:1", model="m", timeout=2)
        with self.assertRaises(AIError):
            provider.complete("sys", "user")


class TestPatientAssistant(unittest.TestCase):

    def setUp(self):
        self.ai = HospitalAI(MockProvider())
        self.ctx = {
            "name": "Test",
            "upcoming": [{"appt_date": "2026-02-01", "appt_time": "10:00:00",
                          "doctor": "Dr. X", "specialization": "Cardiology", "status": "Scheduled"}],
            "records": [{"record_date": "2026-01-01", "diagnosis": "Flu", "prescription": "Rest"}],
            "unpaid_count": 2,
            "unpaid_total": 1500.0,
        }

    def test_emergency_detected(self):
        self.assertTrue(is_emergency("I have chest pain right now"))

    def test_emergency_returns_safety_text(self):
        out = self.ai.patient_assistant("I think I'm having a heart attack", {})
        self.assertIn("112", out)

    def test_normal_message_not_emergency(self):
        self.assertFalse(is_emergency("How do I book an appointment?"))

    def test_offline_appointments_answer_uses_patient_data(self):
        out = self.ai.patient_assistant("show my appointments", self.ctx)
        self.assertIn("Dr. X", out)

    def test_offline_bills_answer_uses_patient_data(self):
        out = self.ai.patient_assistant("do I owe any bills?", self.ctx)
        self.assertIn("2 unpaid", out)

    def test_offline_records_answer_uses_patient_data(self):
        out = self.ai.patient_assistant("show my medical records", self.ctx)
        self.assertIn("Flu", out)


class TestOfflinePortalChat(unittest.TestCase):

    def setUp(self):
        self.ai = HospitalAI(MockProvider())

    def test_chat_gives_role_specific_patient_guidance(self):
        out = self.ai.chat("How do I book an appointment?", role="patient")
        self.assertIn("Book Appointment", out)

    def test_chat_gives_role_specific_doctor_guidance(self):
        out = self.ai.chat("Where are my appointments?", role="doctor")
        self.assertIn("My Appointments", out)

    def test_chat_gives_role_specific_admin_guidance(self):
        out = self.ai.chat("How do I add a patient?", role="admin")
        self.assertIn("add a patient", out)

    def test_chat_discloses_offline_mode_for_unmatched_questions(self):
        out = self.ai.chat("Can you explain this?", role="patient")
        self.assertIn("offline mode", out)
        self.assertIn("AI_API_KEY", out)


if __name__ == "__main__":
    unittest.main()
