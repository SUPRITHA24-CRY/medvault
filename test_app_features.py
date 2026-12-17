import hashlib
import hmac
import os
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from werkzeug.security import generate_password_hash

import app as hospital_app


class TestAccountAndSchedulingHelpers(unittest.TestCase):
    def test_passwords_upgrade_legacy_values_and_verify_hashes(self):
        self.assertEqual(hospital_app._password_matches("legacy-pass", "legacy-pass"), (True, True))
        stored = generate_password_hash("strong-password")
        self.assertEqual(hospital_app._password_matches(stored, "strong-password"), (True, False))
        self.assertEqual(hospital_app._password_matches(stored, "wrong-password"), (False, False))

    def test_doctor_weekday_schedule_is_respected(self):
        days_until_monday = (7 - date.today().weekday()) % 7 or 7
        monday = date.today() + timedelta(days=days_until_monday)
        saturday = monday + timedelta(days=5)
        self.assertTrue(hospital_app._doctor_available_on("Mon-Fri", monday))
        self.assertFalse(hospital_app._doctor_available_on("Mon-Fri", saturday))
        self.assertTrue(hospital_app._doctor_available_on("Tue- Sat", saturday))

    def test_appointment_slot_validation(self):
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        parsed_date, parsed_time = hospital_app._parse_appointment_slot(tomorrow, "10:30")
        self.assertEqual(parsed_date.isoformat(), tomorrow)
        self.assertEqual(parsed_time.strftime("%H:%M"), "10:30")
        with self.assertRaises(ValueError):
            hospital_app._parse_appointment_slot(tomorrow, "10:15")
        with self.assertRaises(ValueError):
            hospital_app._parse_appointment_slot("2000-01-01", "10:00")
        self.assertEqual(
            hospital_app._coerce_database_time(timedelta(hours=10, minutes=30)),
            hospital_app.time(10, 30),
        )

    def test_razorpay_signature_is_checked_with_constant_time_digest(self):
        secret = "test-secret"
        order_id, payment_id = "order_test123", "pay_test123"
        signature = hmac.new(
            secret.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256
        ).hexdigest()
        with patch.dict(os.environ, {"RAZORPAY_KEY_SECRET": secret}):
            self.assertTrue(hospital_app._verify_razorpay_signature(order_id, payment_id, signature))
            self.assertFalse(hospital_app._verify_razorpay_signature(order_id, payment_id, "bad"))

    def test_live_razorpay_keys_are_rejected_in_test_mode(self):
        with patch.dict(os.environ, {
            "RAZORPAY_KEY_ID": "rzp_live_example",
            "RAZORPAY_KEY_SECRET": "not-a-real-secret",
        }):
            with self.assertRaises(hospital_app.PaymentGatewayError):
                hospital_app._razorpay_request("POST", "/orders", {})

    def test_authorized_but_uncaptured_payment_cannot_settle_a_bill(self):
        with patch.object(hospital_app, "db") as database:
            paid, message = hospital_app._settle_captured_payment(
                "order_example", "pay_example", 1500, "INR", "authorized"
            )
        self.assertFalse(paid)
        self.assertIn("not been captured", message)
        database.assert_not_called()

    def test_form_posts_require_csrf_token(self):
        client = hospital_app.app.test_client()
        response = client.post("/register", data={"name": "Test"})
        self.assertEqual(response.status_code, 400)

    def test_external_ai_data_sharing_is_opt_in(self):
        with patch.dict(os.environ, {"AI_PROVIDER": "openai"}, clear=False):
            os.environ.pop("AI_ALLOW_HEALTH_DATA_SHARING", None)
            self.assertFalse(hospital_app._ai_data_sharing_allowed())
            with patch.dict(os.environ, {"AI_ALLOW_HEALTH_DATA_SHARING": "true"}):
                self.assertTrue(hospital_app._ai_data_sharing_allowed())


if __name__ == "__main__":
    unittest.main()
