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

    def test_offline_profile_and_blood_group(self):
        ctx = {
            **self.ctx,
            "profile": {"patient_id": 1, "name": "Test", "age": 30, "gender": "Female", "blood_group": "O+"},
        }
        out = self.ai.patient_assistant("what is my blood group?", ctx)
        self.assertIn("O+", out)

    def test_offline_doctor_specialty_lookup(self):
        ctx = {
            **self.ctx,
            "doctors": [
                {"name": "Dr. Ramesh Iyer", "specialization": "Cardiologist", "dept_name": "Cardiology", "available_days": "Mon-Sat"},
                {"name": "Dr. Priya Sharma", "specialization": "Neurologist", "dept_name": "Neurology", "available_days": "Mon-Fri"},
            ],
        }
        out = self.ai.patient_assistant("which cardiologist is available?", ctx)
        self.assertIn("Dr. Ramesh Iyer", out)
        self.assertNotIn("Dr. Priya Sharma", out)


class TestStaffAssistant(unittest.TestCase):

    def setUp(self):
        self.ai = HospitalAI(MockProvider())
        self.admin_ctx = {
            "stats": {
                "patients_count": 2,
                "avg_age": 31.0,
                "doctors_count": 1,
                "scheduled_appts": 1,
                "completed_appts": 1,
                "cancelled_appts": 0,
                "total_revenue": 2500.0,
                "collected_revenue": 1000.0,
                "pending_revenue": 1500.0,
            },
            "blood_groups": [{"blood_group": "O+", "total": 1}, {"blood_group": "A+", "total": 1}],
            "blood_group_patients": [{"patient_id": 1, "name": "Arjun Kumar", "age": 34, "gender": "Male", "phone": "9123456780"}],
            "recent_patients": [
                {"patient_id": 1, "name": "Arjun Kumar", "age": 34, "gender": "Male", "blood_group": "O+", "admitted_on": "2024-01-10"}
            ],
            "matched_patients": [
                {
                    "patient_id": 1, "name": "Arjun Kumar", "age": 34, "gender": "Male",
                    "blood_group": "O+", "phone": "9123456780", "email": "arjun@email.com",
                    "admitted_on": "2024-01-10", "appt_count": 2, "scheduled_count": 1,
                    "latest_diagnosis": "Hypertension", "latest_prescription": "Amlodipine 5mg",
                    "unpaid_total": 1500.0,
                }
            ],
            "doctors": [{"name": "Dr. Ramesh Iyer", "specialization": "Cardiologist", "dept_name": "Cardiology", "available_days": "Mon-Sat", "total_appts": 3}],
            "today_appts": [],
            "recent_appts": [],
            "unpaid_bills": [{"bill_id": 10, "patient_id": 1, "patient": "Arjun Kumar", "amount": 1500.0, "bill_date": "2024-05-01"}],
        }

    def test_admin_patient_lookup(self):
        out = self.ai.chat("Find patient Arjun", role="admin", ctx=self.admin_ctx)
        self.assertIn("Arjun Kumar", out)
        self.assertIn("Hypertension", out)
        self.assertIn("1500.00", out)

    def test_admin_unpaid_bills(self):
        out = self.ai.chat("Who has unpaid bills?", role="admin", ctx=self.admin_ctx)
        self.assertIn("Bill #10", out)
        self.assertIn("Arjun Kumar", out)

    def test_admin_blood_group_query(self):
        out = self.ai.chat("Who has O+ blood?", role="admin", ctx=self.admin_ctx)
        self.assertIn("Arjun Kumar", out)

    def test_admin_summary_query(self):
        out = self.ai.chat("Give me a hospital summary", role="admin", ctx=self.admin_ctx)
        self.assertIn("Patients:", out)
        self.assertIn("1500.00", out)


class TestFlaskTemplatesAndAPIs(unittest.TestCase):

    def setUp(self):
        import app as hospital_app
        self.hospital_app = hospital_app
        self.orig_db = hospital_app.db

        class FakeCursor:
            def __init__(self):
                self._last_sql = ""

            def execute(self, sql, params=None):
                self._last_sql = " ".join(sql.split()).lower()

            def fetchone(self):
                s = self._last_sql
                if "avg(age)" in s:
                    return {"c": 2, "avg_age": 31.0}
                if "count(*) as total" in s and "scheduled" in s:
                    return {"total": 1, "scheduled": 1}
                if "count(*) as c, coalesce(sum(amount)" in s:
                    return {"c": 1, "t": 1500.0}
                if "count(*) as c" in s:
                    return {"c": 2}
                if "sum(case when status='scheduled'" in s:
                    return {"scheduled": 1, "completed": 1, "cancelled": 0}
                if "sum(case when paid then amount" in s:
                    return {"total": 2500.0, "collected": 1000.0, "pending": 1500.0}
                if "sum(amount) as t" in s:
                    return {"t": 1500.0}
                if "from doctors" in s:
                    return {
                        "doctor_id": 1, "name": "Ramesh Iyer", "specialization": "Cardiologist",
                        "dept_name": "Cardiology", "license_number": "LIC-CARD-001",
                        "phone": "9876543210", "email": "ramesh@hospital.com", "available_days": "Mon-Sat",
                    }
                if "from patients" in s:
                    return {
                        "patient_id": 1, "name": "Arjun Kumar", "age": 34, "gender": "Male",
                        "blood_group": "O+", "phone": "9123456780", "email": "arjun@email.com",
                        "address": "Bengaluru", "admitted_on": "2024-01-10",
                    }
                if "from medical_records" in s:
                    return {"diagnosis": "Hypertension", "prescription": "Amlodipine 5mg", "record_date": "2024-05-01"}
                return {}

            def fetchall(self):
                s = self._last_sql
                if "group by blood_group" in s:
                    return [{"blood_group": "O+", "total": 2}]
                if "group by status" in s:
                    return [{"status": "Scheduled", "total": 1}]
                if "from departments" in s and "doctors" not in s:
                    return [{"dept_id": 1, "dept_name": "Cardiology", "location": "Block A"}]
                if "from doctors d" in s:
                    return [{
                        "doctor_id": 1, "doctor": "Ramesh Iyer", "name": "Ramesh Iyer",
                        "specialization": "Cardiologist", "dept_name": "Cardiology",
                        "license_number": "LIC-CARD-001", "phone": "9876543210",
                        "email": "ramesh@hospital.com", "available_days": "Mon-Sat", "total": 1, "total_appts": 1,
                    }]
                if "from medical_records" in s:
                    return [{
                        "record_id": 1, "record_date": "2024-05-01", "diagnosis": "Hypertension",
                        "treatment": "Lifestyle", "prescription": "Amlodipine 5mg",
                        "doctor": "Ramesh Iyer", "specialization": "Cardiologist",
                    }]
                if "from billing" in s:
                    return [{
                        "bill_id": 1, "patient_id": 1, "patient": "Arjun Kumar",
                        "amount": 1500.0, "paid": False, "bill_date": "2024-05-01",
                    }]
                if "from appointments" in s:
                    return [{
                        "appointment_id": 1, "appt_date": "2026-12-20", "appt_time": "10:00:00",
                        "status": "Scheduled", "notes": "Checkup", "patient": "Arjun Kumar",
                        "age": 34, "blood_group": "O+", "phone": "9123456780",
                        "doctor": "Ramesh Iyer", "specialization": "Cardiologist", "doc_phone": "9876543210",
                    }]
                if "from patients" in s:
                    return [{
                        "patient_id": 1, "name": "Arjun Kumar", "age": 34, "gender": "Male",
                        "blood_group": "O+", "phone": "9123456780", "email": "arjun@email.com",
                        "address": "Bengaluru", "admitted_on": "2024-01-10",
                    }]
                return []

            def close(self):
                pass

        class FakeConn:
            def cursor(self, dictionary=False):
                return FakeCursor()

            def commit(self):
                pass

            def close(self):
                pass

        hospital_app.db = lambda: FakeConn()
        hospital_app.app.testing = True
        self.client = hospital_app.app.test_client()

    def tearDown(self):
        self.hospital_app.db = self.orig_db

    def test_public_and_portal_pages_render(self):
        for route in ("/", "/register"):
            res = self.client.get(route)
            self.assertEqual(res.status_code, 200, f"Failed {route}")

        with self.client.session_transaction() as sess:
            sess["user"] = {"role": "admin", "name": "Administrator", "id": 0}
        for route in (
            "/admin", "/admin/patients", "/admin/patients/add", "/admin/doctors",
            "/admin/doctors/add", "/admin/appointments", "/admin/billing",
            "/admin/billing/add", "/admin/reports", "/admin/assistant",
            "/admin/audit",
        ):
            res = self.client.get(route)
            self.assertEqual(res.status_code, 200, f"Failed {route}")

        with self.client.session_transaction() as sess:
            sess["user"] = {"role": "doctor", "name": "Ramesh Iyer", "id": 1}
        for route in ("/doctor", "/doctor/appointments", "/doctor/patients", "/doctor/profile"):
            res = self.client.get(route)
            self.assertEqual(res.status_code, 200, f"Failed {route}")

        with self.client.session_transaction() as sess:
            sess["user"] = {"role": "patient", "name": "Arjun Kumar", "id": 1}
        for route in (
            "/patient", "/patient/book", "/patient/appointments",
            "/patient/records", "/patient/billing", "/patient/profile", "/patient/assistant",
        ):
            res = self.client.get(route)
            self.assertEqual(res.status_code, 200, f"Failed {route}")

    def test_chat_apis_admin_and_patient(self):
        unauth = self.client.post("/api/chat", json={"message": "hi"})
        self.assertEqual(unauth.status_code, 401)

        with self.client.session_transaction() as sess:
            sess["user"] = {"role": "admin", "name": "Administrator", "id": 0}
        res = self.client.post("/api/chat", json={"message": "Find patient Arjun"})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertIn("Arjun Kumar", data["reply"])
        self.assertTrue(len(data.get("suggestions", [])) > 0)

        with self.client.session_transaction() as sess:
            sess["user"] = {"role": "patient", "name": "Arjun Kumar", "id": 1}
        res_p = self.client.post("/api/patient/chat", json={"message": "What is my blood group?"})
        self.assertEqual(res_p.status_code, 200)
        self.assertIn("O+", res_p.get_json()["reply"])


if __name__ == "__main__":
    unittest.main()
