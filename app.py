from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify, Response, stream_with_context, abort
import mysql.connector
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import functools
import base64
import csv
import hashlib
import hmac
import io
import os
import re
import json
import secrets
import urllib.error
import urllib.request
import uuid
from dotenv import load_dotenv
from werkzeug.security import check_password_hash, generate_password_hash
from ai_layer import get_ai_service, AIError, is_emergency, suggest_followups

load_dotenv()
app = Flask(__name__)
DEBUG = os.environ.get("FLASK_DEBUG", "true").lower() in ("1", "true", "yes")
app.secret_key = os.environ.get("SECRET_KEY") or "local-development-only-change-this"
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=not DEBUG,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)

if not DEBUG and not os.environ.get("SECRET_KEY"):
    raise RuntimeError("SECRET_KEY must be configured when FLASK_DEBUG is disabled.")


class PaymentGatewayError(Exception):
    pass


@app.context_processor
def inject_csrf_token():
    def csrf_token():
        if "_csrf_token" not in session:
            session["_csrf_token"] = secrets.token_urlsafe(32)
        return session["_csrf_token"]
    return {"csrf_token": csrf_token}


@app.before_request
def protect_state_changes():
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return
    if request.endpoint in {
        "api_chat", "api_chat_stream", "api_patient_chat", "api_patient_chat_stream",
        "razorpay_webhook",
    }:
        return
    expected = session.get("_csrf_token")
    supplied = request.form.get("csrf_token") or request.headers.get("X-CSRFToken")
    if not expected or not supplied or not hmac.compare_digest(expected, supplied):
        abort(400, description="The form expired or was invalid. Please reload and try again.")


def _record_audit(cur, action, resource_type, resource_id, details=None):
    user = session.get("user", {})
    cur.execute(
        """INSERT INTO audit_logs (actor_role, actor_id, action, resource_type, resource_id, details)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (user.get("role", "system"), user.get("id"), action, resource_type,
         str(resource_id), json.dumps(details or {}, ensure_ascii=False)),
    )


def _notify_patient(cur, patient_id, category, message, appointment_id=None):
    cur.execute(
        """INSERT INTO notifications (patient_id, category, message, appointment_id)
           VALUES (%s, %s, %s, %s)""",
        (patient_id, category, message, appointment_id),
    )


def _password_matches(stored, supplied):
    if not stored:
        return False, False
    if stored.startswith(("scrypt:", "pbkdf2:")):
        try:
            return check_password_hash(stored, supplied), False
        except ValueError:
            return False, False
    return hmac.compare_digest(str(stored).encode("utf-8"), supplied.encode("utf-8")), True


def _doctor_available_on(available_days, appointment_date):
    day_numbers = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
    schedule = (available_days or "Mon-Fri").lower().replace("–", "-")
    for part in schedule.split(","):
        days = [value.strip()[:3] for value in part.split("-")]
        if len(days) == 1:
            if day_numbers.get(days[0]) == appointment_date.weekday():
                return True
        elif len(days) == 2 and days[0] in day_numbers and days[1] in day_numbers:
            start_day, end_day = day_numbers[days[0]], day_numbers[days[1]]
            if start_day <= end_day and start_day <= appointment_date.weekday() <= end_day:
                return True
            if start_day > end_day and (appointment_date.weekday() >= start_day or appointment_date.weekday() <= end_day):
                return True
    return False


def _parse_appointment_slot(date_value, time_value):
    try:
        appt_date = date.fromisoformat(date_value)
        appt_time = time.fromisoformat(time_value)
    except (TypeError, ValueError):
        raise ValueError("Choose a valid appointment date and time.")
    if appt_date < date.today():
        raise ValueError("Appointments must be booked for today or a future date.")
    if appt_date == date.today() and appt_time <= datetime.now().time():
        raise ValueError("Choose a future time for today's appointment.")
    if appt_time.minute not in (0, 30) or appt_time.second or appt_time.microsecond:
        raise ValueError("Choose a 30-minute time slot.")
    if appt_time < time(9, 0) or appt_time > time(16, 30):
        raise ValueError("Appointments are available between 9:00 AM and 5:00 PM.")
    return appt_date, appt_time


def _coerce_database_time(value):
    if isinstance(value, timedelta):
        seconds = int(value.total_seconds()) % (24 * 60 * 60)
        return time(seconds // 3600, (seconds % 3600) // 60, seconds % 60)
    if isinstance(value, str):
        return time.fromisoformat(value)
    return value


def _razorpay_request(method, path, payload=None):
    key_id = os.environ.get("RAZORPAY_KEY_ID")
    key_secret = os.environ.get("RAZORPAY_KEY_SECRET")
    if not key_id or not key_secret:
        raise PaymentGatewayError("Online payments are not configured. Please contact the hospital.")
    if not key_id.startswith("rzp_test_"):
        raise PaymentGatewayError("This deployment only accepts Razorpay test-mode keys.")
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    credentials = base64.b64encode(f"{key_id}:{key_secret}".encode("utf-8")).decode("ascii")
    req = urllib.request.Request(
        "https://api.razorpay.com/v1/" + path.lstrip("/"),
        data=data,
        headers={"Authorization": "Basic " + credentials, "Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError) as exc:
        app.logger.error("Razorpay request failed: %s", exc)
        raise PaymentGatewayError("Could not confirm payment with the provider. Please try again.") from exc


def _verify_razorpay_signature(order_id, payment_id, signature):
    secret = os.environ.get("RAZORPAY_KEY_SECRET")
    if not secret or not all(isinstance(value, str) and value for value in (order_id, payment_id, signature)):
        return False
    expected = hmac.new(
        secret.encode("utf-8"),
        f"{order_id}|{payment_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


def _ai_data_sharing_allowed():
    if os.environ.get("AI_PROVIDER", "mock").strip().lower() == "mock":
        return True
    return os.environ.get("AI_ALLOW_HEALTH_DATA_SHARING", "").lower() in ("1", "true", "yes")


def get_db_config():
    config = {
        "host": os.environ.get("MYSQL_HOST", "localhost"),
        "user": os.environ.get("MYSQL_USER", "root"),
        "password": os.environ.get("MYSQL_PASSWORD", ""),
        "database": os.environ.get("MYSQL_DATABASE", "hospital_db"),
    }
    port = os.environ.get("MYSQL_PORT")
    if port:
        config["port"] = int(port)
    if os.environ.get("MYSQL_SSL", "").lower() in ("1", "true", "yes"):
        config["ssl_disabled"] = False
    return config


def db():
    return mysql.connector.connect(**get_db_config())

# ── AUTH DECORATORS ───────────────────────────────────
def login_required(role=None):
    def decorator(f):
        @functools.wraps(f)
        def wrapped(*args, **kwargs):
            if "user" not in session:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Please login first."}), 401
                flash("Please login first.", "error")
                return redirect(url_for("login"))
            if role and session["user"]["role"] != role:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Access denied."}), 403
                flash("Access denied.", "error")
                return redirect(url_for("login"))
            return f(*args, **kwargs)
        return wrapped
    return decorator

# ── LOGIN / LOGOUT ────────────────────────────────────
@app.route("/", methods=["GET","POST"])
def login():
    if "user" in session:
        role = session["user"]["role"]
        if role == "admin":   return redirect(url_for("admin_home"))
        if role == "doctor":  return redirect(url_for("doctor_home"))
        if role == "patient": return redirect(url_for("patient_home"))

    if request.method == "POST":
        role = request.form.get("role", "")
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = None

        if role == "admin":
            admin_password = os.environ.get("ADMIN_PASSWORD")
            if (admin_password and
                    hmac.compare_digest(username.encode("utf-8"), os.environ.get("ADMIN_USERNAME", "admin").encode("utf-8")) and
                    hmac.compare_digest(password.encode("utf-8"), admin_password.encode("utf-8"))):
                user = {"role": "admin", "name": "Administrator", "id": 0}
        elif role in ("doctor", "patient"):
            conn = db()
            cur = conn.cursor(dictionary=True)
            table, key_column, key_value = (
                ("doctors", "license_number", username) if role == "doctor"
                else ("patients", "email", username)
            )
            cur.execute(
                f"SELECT * FROM {table} WHERE {key_column}=%s",
                (key_value,),
            )
            account = cur.fetchone()
            if account:
                matched, legacy_password = _password_matches(account.get("password"), password)
                if matched:
                    user = {
                        "role": role,
                        "name": account["name"],
                        "id": account["doctor_id"] if role == "doctor" else account["patient_id"],
                    }
                    if legacy_password:
                        cur.execute(
                            f"UPDATE {table} SET password=%s WHERE {key_column}=%s",
                            (generate_password_hash(password), key_value),
                        )
                        conn.commit()
            cur.close()
            conn.close()

        if user:
            session.clear()
            session["user"] = user
            session.permanent = True
            endpoint = {"admin": "admin_home", "doctor": "doctor_home", "patient": "patient_home"}[role]
            return redirect(url_for(endpoint))
        flash("Invalid credentials or administrator login is not configured.", "error")
    return render_template("login.html")

@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))

# ══════════════════════════════════════════════════════
#  ADMIN ROUTES
# ══════════════════════════════════════════════════════
@app.route("/admin")
@login_required("admin")
def admin_home():
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute("SELECT COUNT(*) AS c FROM patients"); pc = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) AS c FROM doctors");  dc = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) AS c FROM appointments WHERE status='Scheduled'"); ac = cur.fetchone()["c"]
    cur.execute("SELECT SUM(amount) AS t FROM billing WHERE paid=FALSE"); up = cur.fetchone()["t"] or 0
    cur.close(); conn.close()
    return render_template("admin/home.html", patients_count=pc, doctors_count=dc, appt_count=ac, unpaid=up)

@app.route("/admin/patients")
@login_required("admin")
def admin_patients():
    conn = db(); cur = conn.cursor(dictionary=True)
    search = request.args.get("search","").strip()
    if search:
        cur.execute("SELECT * FROM patients WHERE name LIKE %s OR patient_id=%s ORDER BY patient_id DESC",
                    (f"%{search}%", search if search.isdigit() else -1))
    else:
        cur.execute("SELECT * FROM patients ORDER BY patient_id DESC")
    rows = cur.fetchall()
    _record_audit(cur, "view_list", "patients", "list", {"count": len(rows)})
    conn.commit()
    cur.close(); conn.close()
    return render_template("admin/patients.html", patients=rows, search=search)

@app.route("/admin/patients/add", methods=["GET","POST"])
@login_required("admin")
def admin_add_patient():
    if request.method == "POST":
        password = request.form.get("password", "")
        if len(password) < 8:
            flash("Temporary passwords must be at least 8 characters.", "error")
            return redirect(url_for("admin_add_patient"))
        conn = db(); cur = conn.cursor()
        cur.execute("INSERT INTO patients (name,age,gender,phone,address,blood_group,email,password,admitted_on) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (request.form["name"], request.form["age"], request.form["gender"],
             request.form["phone"], request.form.get("address",""),
             request.form.get("blood_group",""), request.form.get("email",""),
             generate_password_hash(password), date.today()))
        _record_audit(cur, "create", "patient", cur.lastrowid)
        conn.commit(); cur.close(); conn.close()
        flash("Patient added!", "success")
        return redirect(url_for("admin_patients"))
    return render_template("admin/add_patient.html")

@app.route("/admin/patients/delete/<int:pid>", methods=["POST"])
@login_required("admin")
def admin_delete_patient(pid):
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute("SELECT patient_id FROM patients WHERE patient_id=%s", (pid,))
    patient = cur.fetchone()
    if not patient:
        cur.close(); conn.close()
        flash("Patient was not found.", "error")
        return redirect(url_for("admin_patients"))
    cur.execute("INSERT INTO audit_logs (actor_role, actor_id, action, resource_type, resource_id, details) VALUES (%s,%s,%s,%s,%s,%s)",
                ("admin", session["user"]["id"], "delete", "patient", str(pid), "{}"))
    cur.execute("DELETE FROM patients WHERE patient_id=%s", (pid,))
    conn.commit(); cur.close(); conn.close()
    flash("Patient deleted.", "info")
    return redirect(url_for("admin_patients"))

@app.route("/admin/doctors")
@login_required("admin")
def admin_doctors():
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute("SELECT d.*, dept.dept_name FROM doctors d LEFT JOIN departments dept ON d.dept_id=dept.dept_id ORDER BY d.doctor_id")
    rows = cur.fetchall()
    cur.close(); conn.close()
    return render_template("admin/doctors.html", doctors=rows)

@app.route("/admin/doctors/add", methods=["GET","POST"])
@login_required("admin")
def admin_add_doctor():
    conn = db(); cur = conn.cursor(dictionary=True)
    if request.method == "POST":
        password = request.form.get("password", "")
        if len(password) < 8:
            cur.close(); conn.close()
            flash("Temporary passwords must be at least 8 characters.", "error")
            return redirect(url_for("admin_add_doctor"))
        cur2 = conn.cursor()
        cur2.execute("INSERT INTO doctors (name,specialization,phone,email,dept_id,available_days,license_number,password) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (request.form["name"], request.form["specialization"],
             request.form.get("phone",""), request.form.get("email",""),
             request.form["dept_id"], request.form.get("available_days","Mon-Fri"),
             request.form["license_number"], generate_password_hash(password)))
        _record_audit(cur2, "create", "doctor", cur2.lastrowid)
        conn.commit(); cur2.close(); cur.close(); conn.close()
        flash("Doctor added!", "success")
        return redirect(url_for("admin_doctors"))
    cur.execute("SELECT * FROM departments ORDER BY dept_name")
    depts = cur.fetchall()
    cur.close(); conn.close()
    return render_template("admin/add_doctor.html", depts=depts)

@app.route("/admin/appointments")
@login_required("admin")
def admin_appointments():
    conn = db(); cur = conn.cursor(dictionary=True)
    status = request.args.get("status","")
    if status:
        cur.execute("SELECT a.*,p.name AS patient,d.name AS doctor,d.specialization FROM appointments a JOIN patients p ON a.patient_id=p.patient_id JOIN doctors d ON a.doctor_id=d.doctor_id WHERE a.status=%s ORDER BY a.appt_date DESC", (status,))
    else:
        cur.execute("SELECT a.*,p.name AS patient,d.name AS doctor,d.specialization FROM appointments a JOIN patients p ON a.patient_id=p.patient_id JOIN doctors d ON a.doctor_id=d.doctor_id ORDER BY a.appt_date DESC")
    rows = cur.fetchall()
    cur.close(); conn.close()
    return render_template("admin/appointments.html", appts=rows, status=status)

@app.route("/admin/appointments/update/<int:aid>/<status>", methods=["POST"])
@login_required("admin")
def admin_update_appt(aid, status):
    if status not in ("Completed", "Cancelled"):
        abort(400)
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute("SELECT patient_id FROM appointments WHERE appointment_id=%s AND status='Scheduled'", (aid,))
    appointment = cur.fetchone()
    if not appointment:
        cur.close(); conn.close()
        flash("Appointment was not found or is no longer scheduled.", "error")
        return redirect(url_for("admin_appointments"))
    cur.execute("UPDATE appointments SET status=%s WHERE appointment_id=%s AND status='Scheduled'", (status, aid))
    if cur.rowcount != 1:
        conn.rollback(); cur.close(); conn.close()
        flash("Appointment was not found or is no longer scheduled.", "error")
        return redirect(url_for("admin_appointments"))
    _record_audit(cur, "update_status", "appointment", aid, {"status": status})
    if status == "Cancelled":
        _notify_patient(cur, appointment["patient_id"], "appointment", f"Appointment #{aid} was cancelled.", aid)
    conn.commit(); cur.close(); conn.close()
    flash(f"Appointment marked as {status}.", "info")
    return redirect(url_for("admin_appointments"))

@app.route("/admin/billing")
@login_required("admin")
def admin_billing():
    conn = db(); cur = conn.cursor(dictionary=True)
    paid = request.args.get("paid","")
    if paid == "0":
        cur.execute("SELECT b.*,p.name AS patient FROM billing b JOIN patients p ON b.patient_id=p.patient_id WHERE b.paid=FALSE ORDER BY b.bill_date DESC")
    elif paid == "1":
        cur.execute("SELECT b.*,p.name AS patient FROM billing b JOIN patients p ON b.patient_id=p.patient_id WHERE b.paid=TRUE ORDER BY b.bill_date DESC")
    else:
        cur.execute("SELECT b.*,p.name AS patient FROM billing b JOIN patients p ON b.patient_id=p.patient_id ORDER BY b.bill_date DESC")
    rows = cur.fetchall()
    cur.execute("SELECT SUM(amount) AS t FROM billing"); total = cur.fetchone()["t"] or 0
    cur.execute("SELECT SUM(amount) AS t FROM billing WHERE paid=TRUE"); collected = cur.fetchone()["t"] or 0
    cur.execute("SELECT SUM(amount) AS t FROM billing WHERE paid=FALSE"); pending = cur.fetchone()["t"] or 0
    cur.close(); conn.close()
    return render_template("admin/billing.html", bills=rows, total=total, collected=collected, pending=pending, paid=paid)

@app.route("/admin/billing/pay/<int:bid>", methods=["POST"])
@login_required("admin")
def admin_pay_bill(bid):
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute("SELECT patient_id, paid FROM billing WHERE bill_id=%s", (bid,))
    bill = cur.fetchone()
    if not bill or bill["paid"]:
        cur.close(); conn.close()
        flash("Bill was not found or is already paid.", "error")
        return redirect(url_for("admin_billing"))
    cur.execute("UPDATE billing SET paid=TRUE WHERE bill_id=%s AND paid=FALSE", (bid,))
    if cur.rowcount != 1:
        conn.rollback(); cur.close(); conn.close()
        flash("Bill has already changed.", "error")
        return redirect(url_for("admin_billing"))
    _record_audit(cur, "record_offline_payment", "bill", bid, {"method": "offline"})
    _notify_patient(cur, bill["patient_id"], "billing", f"Bill #{bid} was recorded as paid offline.")
    conn.commit(); cur.close(); conn.close()
    flash("Offline payment recorded.", "success")
    return redirect(url_for("admin_billing"))

@app.route("/admin/billing/add", methods=["GET","POST"])
@login_required("admin")
def admin_add_bill():
    conn = db(); cur = conn.cursor(dictionary=True)
    if request.method == "POST":
        try:
            amount = Decimal(request.form.get("amount", "")).quantize(Decimal("0.01"))
            patient_id = int(request.form.get("patient_id", ""))
        except (InvalidOperation, ValueError):
            cur.close(); conn.close()
            flash("Enter a valid patient and billing amount.", "error")
            return redirect(url_for("admin_add_bill"))
        if not amount.is_finite() or amount <= 0 or amount > Decimal("99999999.99"):
            cur.close(); conn.close()
            flash("Enter a valid amount between ₹0.01 and ₹99,999,999.99.", "error")
            return redirect(url_for("admin_add_bill"))
        cur.execute("SELECT patient_id FROM patients WHERE patient_id=%s", (patient_id,))
        if not cur.fetchone():
            cur.close(); conn.close()
            flash("Select an existing patient.", "error")
            return redirect(url_for("admin_add_bill"))
        cur2 = conn.cursor()
        cur2.execute("INSERT INTO billing (patient_id,amount,bill_date) VALUES (%s,%s,%s)",
            (patient_id, amount, date.today()))
        bill_id = cur2.lastrowid
        _notify_patient(cur2, patient_id, "billing", f"A new bill #{bill_id} for ₹{amount:.2f} is available.")
        _record_audit(cur2, "create", "bill", bill_id, {"patient_id": patient_id, "amount": str(amount)})
        conn.commit(); cur2.close(); cur.close(); conn.close()
        flash("Bill added!", "success")
        return redirect(url_for("admin_billing"))
    cur.execute("SELECT patient_id,name FROM patients ORDER BY name")
    patients = cur.fetchall()
    cur.close(); conn.close()
    return render_template("admin/add_bill.html", patients=patients)

@app.route("/admin/reports")
@login_required("admin")
def admin_reports():
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute("SELECT blood_group, COUNT(*) AS total FROM patients GROUP BY blood_group ORDER BY total DESC")
    blood_groups = cur.fetchall()
    cur.execute("SELECT d.name AS doctor, COUNT(a.appointment_id) AS total FROM doctors d LEFT JOIN appointments a ON d.doctor_id=a.doctor_id GROUP BY d.doctor_id ORDER BY total DESC")
    doctor_stats = cur.fetchall()
    cur.execute("SELECT status, COUNT(*) AS total FROM appointments GROUP BY status")
    appt_stats = cur.fetchall()
    cur.execute("SELECT SUM(amount) AS total, SUM(CASE WHEN paid THEN amount ELSE 0 END) AS collected, SUM(CASE WHEN NOT paid THEN amount ELSE 0 END) AS pending FROM billing")
    revenue = cur.fetchone()
    cur.close(); conn.close()
    return render_template("admin/reports.html", blood_groups=blood_groups, doctor_stats=doctor_stats, appt_stats=appt_stats, revenue=revenue)


@app.route("/admin/reports/export")
@login_required("admin")
def admin_reports_export():
    report = request.args.get("report", "")
    date_from = request.args.get("from", "")
    date_to = request.args.get("to", "")
    if report not in ("appointments", "billing"):
        abort(400, description="Choose appointments or billing to export.")
    try:
        start = date.fromisoformat(date_from) if date_from else None
        end = date.fromisoformat(date_to) if date_to else None
    except ValueError:
        abort(400, description="Use valid YYYY-MM-DD dates.")
    if start and end and start > end:
        abort(400, description="The start date must be on or before the end date.")

    conn = db(); cur = conn.cursor(dictionary=True)
    if report == "appointments":
        sql = """SELECT a.appointment_id, p.name AS patient, d.name AS doctor,
                        a.appt_date, a.appt_time, a.status
                 FROM appointments a
                 JOIN patients p ON p.patient_id=a.patient_id
                 JOIN doctors d ON d.doctor_id=a.doctor_id
                 WHERE (%s IS NULL OR a.appt_date >= %s)
                   AND (%s IS NULL OR a.appt_date <= %s)
                 ORDER BY a.appt_date, a.appt_time"""
        cur.execute(sql, (start, start, end, end))
        headers = ["appointment_id", "patient", "doctor", "appt_date", "appt_time", "status"]
        filename = "appointments.csv"
    else:
        sql = """SELECT b.bill_id, p.name AS patient, b.amount, b.paid, b.bill_date
                 FROM billing b JOIN patients p ON p.patient_id=b.patient_id
                 WHERE (%s IS NULL OR b.bill_date >= %s)
                   AND (%s IS NULL OR b.bill_date <= %s)
                 ORDER BY b.bill_date, b.bill_id"""
        cur.execute(sql, (start, start, end, end))
        headers = ["bill_id", "patient", "amount", "paid", "bill_date"]
        filename = "billing.csv"
    rows = cur.fetchall()
    cur.close(); conn.close()
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=headers, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        values = {}
        for key in headers:
            value = str(row.get(key) if row.get(key) is not None else "")
            if value.startswith(("=", "+", "-", "@", "\t", "\r")):
                value = "'" + value
            values[key] = value
        writer.writerow(values)
    return Response(
        output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.route("/admin/audit")
@login_required("admin")
def admin_audit_log():
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute(
        """SELECT audit_log_id, actor_role, actor_id, action, resource_type,
                  resource_id, details, created_at
           FROM audit_logs ORDER BY created_at DESC, audit_log_id DESC LIMIT 200"""
    )
    entries = cur.fetchall()
    cur.close(); conn.close()
    return render_template("admin/audit.html", entries=entries)

# ══════════════════════════════════════════════════════
#  DOCTOR ROUTES
# ══════════════════════════════════════════════════════
@app.route("/doctor")
@login_required("doctor")
def doctor_home():
    did = session["user"]["id"]
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute("SELECT d.*, dept.dept_name FROM doctors d LEFT JOIN departments dept ON d.dept_id=dept.dept_id WHERE d.doctor_id=%s", (did,))
    doctor = cur.fetchone()
    cur.execute("SELECT COUNT(*) AS c FROM appointments WHERE doctor_id=%s AND status='Scheduled'", (did,)); scheduled = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) AS c FROM appointments WHERE doctor_id=%s AND status='Completed'", (did,)); completed = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) AS c FROM appointments WHERE doctor_id=%s AND appt_date=CURDATE()", (did,)); today = cur.fetchone()["c"]
    cur.execute("""SELECT a.*, p.name AS patient, p.age, p.blood_group FROM appointments a
                   JOIN patients p ON a.patient_id=p.patient_id
                   WHERE a.doctor_id=%s AND a.appt_date=CURDATE() ORDER BY a.appt_time""", (did,))
    today_appts = cur.fetchall()
    cur.close(); conn.close()
    return render_template("doctor/home.html", doctor=doctor, scheduled=scheduled, completed=completed, today=today, today_appts=today_appts)

@app.route("/doctor/appointments")
@login_required("doctor")
def doctor_appointments():
    did = session["user"]["id"]
    conn = db(); cur = conn.cursor(dictionary=True)
    status = request.args.get("status","")
    if status:
        cur.execute("""SELECT a.*,p.name AS patient,p.age,p.blood_group,p.phone,
                              EXISTS(SELECT 1 FROM medical_records r WHERE r.appointment_id=a.appointment_id) AS has_record
                       FROM appointments a JOIN patients p ON a.patient_id=p.patient_id
                       WHERE a.doctor_id=%s AND a.status=%s ORDER BY a.appt_date DESC""", (did, status))
    else:
        cur.execute("""SELECT a.*,p.name AS patient,p.age,p.blood_group,p.phone,
                              EXISTS(SELECT 1 FROM medical_records r WHERE r.appointment_id=a.appointment_id) AS has_record
                       FROM appointments a JOIN patients p ON a.patient_id=p.patient_id
                       WHERE a.doctor_id=%s ORDER BY a.appt_date DESC""", (did,))
    appts = cur.fetchall()
    _record_audit(cur, "view_list", "doctor_appointments", did, {"count": len(appts)})
    conn.commit()
    cur.close(); conn.close()
    return render_template("doctor/appointments.html", appts=appts, status=status)


@app.route("/doctor/appointments/<int:aid>/record", methods=["GET", "POST"])
@login_required("doctor")
def doctor_add_record(aid):
    doctor_id = session["user"]["id"]
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute(
        """SELECT a.appointment_id, a.patient_id, a.appt_date, p.name AS patient
           FROM appointments a JOIN patients p ON p.patient_id=a.patient_id
           WHERE a.appointment_id=%s AND a.doctor_id=%s AND a.status='Completed'""",
        (aid, doctor_id),
    )
    appointment = cur.fetchone()
    if not appointment:
        cur.close(); conn.close()
        abort(404)
    cur.execute("SELECT record_id FROM medical_records WHERE appointment_id=%s", (aid,))
    existing = cur.fetchone()
    if existing:
        cur.close(); conn.close()
        flash("A medical record has already been saved for this appointment.", "info")
        return redirect(url_for("doctor_appointments"))
    _record_audit(cur, "view", "patient", appointment["patient_id"], {"appointment_id": aid})
    conn.commit()
    if request.method == "POST":
        diagnosis = request.form.get("diagnosis", "").strip()
        treatment = request.form.get("treatment", "").strip()
        prescription = request.form.get("prescription", "").strip()
        if not diagnosis:
            cur.close(); conn.close()
            flash("Enter a diagnosis or clinical note before saving.", "error")
            return redirect(url_for("doctor_add_record", aid=aid))
        cur.execute(
            """INSERT INTO medical_records
               (patient_id, doctor_id, appointment_id, diagnosis, treatment, prescription, record_date)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (appointment["patient_id"], doctor_id, aid, diagnosis, treatment, prescription, date.today()),
        )
        record_id = cur.lastrowid
        _record_audit(cur, "create", "medical_record", record_id, {"appointment_id": aid})
        _notify_patient(cur, appointment["patient_id"], "record", "A new medical record is available.")
        conn.commit(); cur.close(); conn.close()
        flash("Medical record saved.", "success")
        return redirect(url_for("doctor_appointments"))
    cur.close(); conn.close()
    return render_template("doctor/add_record.html", appointment=appointment)


@app.route("/doctor/appointments/update/<int:aid>/<status>", methods=["POST"])
@login_required("doctor")
def doctor_update_appt(aid, status):
    if status not in ("Completed", "Cancelled"):
        abort(400)
    conn = db(); cur = conn.cursor(dictionary=True)
    did = session["user"]["id"]
    cur.execute("SELECT patient_id FROM appointments WHERE appointment_id=%s AND doctor_id=%s AND status='Scheduled'",
                (aid, did))
    appointment = cur.fetchone()
    if not appointment:
        cur.close(); conn.close()
        flash("Appointment was not found or is no longer scheduled.", "error")
        return redirect(url_for("doctor_appointments"))
    cur.execute("UPDATE appointments SET status=%s WHERE appointment_id=%s AND doctor_id=%s AND status='Scheduled'",
                (status, aid, did))
    if cur.rowcount != 1:
        conn.rollback(); cur.close(); conn.close()
        flash("Appointment has already changed.", "error")
        return redirect(url_for("doctor_appointments"))
    _record_audit(cur, "update_status", "appointment", aid, {"status": status})
    if status == "Cancelled":
        _notify_patient(cur, appointment["patient_id"], "appointment", f"Appointment #{aid} was cancelled.", aid)
    conn.commit(); cur.close(); conn.close()
    flash(f"Appointment marked as {status}.", "info")
    return redirect(url_for("doctor_appointments"))

@app.route("/doctor/patients")
@login_required("doctor")
def doctor_patients():
    did = session["user"]["id"]
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute("""SELECT DISTINCT p.* FROM patients p
                   JOIN appointments a ON p.patient_id=a.patient_id
                   WHERE a.doctor_id=%s ORDER BY p.name""", (did,))
    patients = cur.fetchall()
    for patient in patients:
        _record_audit(cur, "view", "patient", patient["patient_id"])
    conn.commit()
    cur.close(); conn.close()
    return render_template("doctor/patients.html", patients=patients)

@app.route("/doctor/profile")
@login_required("doctor")
def doctor_profile():
    did = session["user"]["id"]
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute("SELECT d.*, dept.dept_name FROM doctors d LEFT JOIN departments dept ON d.dept_id=dept.dept_id WHERE d.doctor_id=%s", (did,))
    doctor = cur.fetchone()
    cur.close(); conn.close()
    return render_template("doctor/profile.html", doctor=doctor)

# ══════════════════════════════════════════════════════
#  PATIENT ROUTES
# ══════════════════════════════════════════════════════
@app.route("/patient")
@login_required("patient")
def patient_home():
    pid = session["user"]["id"]
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute("SELECT * FROM patients WHERE patient_id=%s", (pid,))
    patient = cur.fetchone()
    cur.execute("SELECT COUNT(*) AS c FROM appointments WHERE patient_id=%s AND status='Scheduled'", (pid,)); scheduled = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) AS c FROM medical_records WHERE patient_id=%s", (pid,)); records = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) AS c FROM billing WHERE patient_id=%s AND paid=FALSE", (pid,)); unpaid = cur.fetchone()["c"]
    cur.execute("""SELECT a.*, d.name AS doctor, d.specialization FROM appointments a
                   JOIN doctors d ON a.doctor_id=d.doctor_id
                   WHERE a.patient_id=%s ORDER BY a.appt_date DESC LIMIT 5""", (pid,))
    recent_appts = cur.fetchall()
    cur.execute("""SELECT notification_id, category, message, created_at
                   FROM notifications WHERE patient_id=%s AND read_at IS NULL
                   ORDER BY created_at DESC LIMIT 5""", (pid,))
    notifications = cur.fetchall()
    cur.close(); conn.close()
    return render_template("patient/home.html", patient=patient, scheduled=scheduled, records=records, unpaid=unpaid, recent_appts=recent_appts, notifications=notifications)

@app.route("/patient/appointments")
@login_required("patient")
def patient_appointments():
    pid = session["user"]["id"]
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute("""SELECT a.*, d.name AS doctor, d.specialization, d.phone AS doc_phone
                   FROM appointments a JOIN doctors d ON a.doctor_id=d.doctor_id
                   WHERE a.patient_id=%s ORDER BY a.appt_date DESC""", (pid,))
    appts = cur.fetchall()
    cur.close(); conn.close()
    return render_template("patient/appointments.html", appts=appts, today=date.today())


@app.route("/patient/appointments/cancel/<int:aid>", methods=["POST"])
@login_required("patient")
def patient_cancel_appointment(aid):
    pid = session["user"]["id"]
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute(
        """SELECT appointment_id, appt_date, appt_time FROM appointments
           WHERE appointment_id=%s AND patient_id=%s AND status='Scheduled'""",
        (aid, pid),
    )
    appointment = cur.fetchone()
    if appointment:
        appt_date = appointment["appt_date"]
        appt_time = appointment["appt_time"]
        if isinstance(appt_date, str):
            appt_date = date.fromisoformat(appt_date)
        appt_time = _coerce_database_time(appt_time)
        is_past = appt_date < date.today() or (
            appt_date == date.today() and appt_time <= datetime.now().time()
        )
    else:
        is_past = True
    if not appointment or is_past:
        cur.close(); conn.close()
        flash("This appointment cannot be cancelled.", "error")
        return redirect(url_for("patient_appointments"))
    cur.execute(
        """UPDATE appointments SET status='Cancelled'
           WHERE appointment_id=%s AND patient_id=%s AND status='Scheduled'""",
        (aid, pid),
    )
    if cur.rowcount != 1:
        conn.rollback(); cur.close(); conn.close()
        flash("Appointment has already changed.", "error")
        return redirect(url_for("patient_appointments"))
    _record_audit(cur, "cancel", "appointment", aid)
    _notify_patient(cur, pid, "appointment", f"Appointment #{aid} was cancelled.", aid)
    conn.commit(); cur.close(); conn.close()
    flash("Appointment cancelled.", "success")
    return redirect(url_for("patient_appointments"))


@app.route("/patient/notifications/read", methods=["POST"])
@login_required("patient")
def patient_mark_notifications_read():
    conn = db(); cur = conn.cursor()
    cur.execute(
        "UPDATE notifications SET read_at=NOW() WHERE patient_id=%s AND read_at IS NULL",
        (session["user"]["id"],),
    )
    conn.commit(); cur.close(); conn.close()
    flash("Notifications marked as read.", "success")
    return redirect(url_for("patient_home"))

@app.route("/patient/records")
@login_required("patient")
def patient_records():
    pid = session["user"]["id"]
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute("""SELECT r.*, d.name AS doctor, d.specialization FROM medical_records r
                   JOIN doctors d ON r.doctor_id=d.doctor_id
                   WHERE r.patient_id=%s ORDER BY r.record_date DESC""", (pid,))
    records = cur.fetchall()
    _record_audit(cur, "view", "medical_records", pid, {"count": len(records)})
    conn.commit()
    cur.close(); conn.close()
    return render_template("patient/records.html", records=records)

@app.route("/patient/billing")
@login_required("patient")
def patient_billing():
    pid = session["user"]["id"]
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute("SELECT * FROM billing WHERE patient_id=%s ORDER BY bill_date DESC", (pid,))
    bills = cur.fetchall()
    cur.execute("SELECT SUM(amount) AS t FROM billing WHERE patient_id=%s AND paid=FALSE", (pid,))
    pending = cur.fetchone()["t"] or 0
    cur.close(); conn.close()
    return render_template("patient/billing.html", bills=bills, pending=pending)


@app.route("/api/payments/razorpay/order", methods=["POST"])
@login_required("patient")
def razorpay_create_order():
    data = request.get_json(silent=True) or {}
    try:
        bill_id = int(data.get("bill_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "A valid bill is required."}), 400

    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute(
        """SELECT b.amount, b.paid, p.name AS patient_name, p.email, p.phone
           FROM billing b JOIN patients p ON p.patient_id=b.patient_id
           WHERE b.bill_id=%s AND b.patient_id=%s""",
        (bill_id, session["user"]["id"]),
    )
    bill = cur.fetchone()
    cur.close(); conn.close()
    if not bill:
        return jsonify({"error": "Bill not found."}), 404
    if bill["paid"]:
        return jsonify({"error": "This bill is already paid."}), 409
    amount_paise = int((Decimal(str(bill["amount"])) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if amount_paise < 100:
        return jsonify({"error": "Online payment requires a bill of at least ₹1.00."}), 400

    receipt = f"bill{bill_id}_{uuid.uuid4().hex[:16]}"
    try:
        order = _razorpay_request("POST", "/orders", {
            "amount": amount_paise,
            "currency": "INR",
            "receipt": receipt,
            "notes": {"bill_id": str(bill_id)},
        })
    except PaymentGatewayError as exc:
        return jsonify({"error": str(exc)}), 503

    conn = db(); cur = conn.cursor()
    cur.execute(
        "SELECT paid, amount FROM billing WHERE bill_id=%s AND patient_id=%s",
        (bill_id, session["user"]["id"]),
    )
    current_bill = cur.fetchone()
    current_amount_paise = (
        int((Decimal(str(current_bill[1])) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        if current_bill else None
    )
    if not current_bill or current_bill[0] or current_amount_paise != amount_paise:
        conn.rollback(); cur.close(); conn.close()
        return jsonify({"error": "This bill changed while checkout was starting. Reload and try again."}), 409
    cur.execute(
        """INSERT INTO payment_transactions
           (bill_id, patient_id, razorpay_order_id, amount_paise, status)
           VALUES (%s, %s, %s, %s, 'Pending')""",
        (bill_id, session["user"]["id"], order["id"], amount_paise),
    )
    _record_audit(cur, "payment_order_created", "bill", bill_id, {"order_id": order["id"]})
    conn.commit(); cur.close(); conn.close()
    return jsonify({
        "key_id": os.environ.get("RAZORPAY_KEY_ID"),
        "order_id": order["id"],
        "amount": amount_paise,
        "currency": "INR",
        "bill_id": bill_id,
        "prefill": {
            "name": bill["patient_name"],
            "email": bill["email"] or "",
            "contact": bill["phone"] or "",
        },
    })


def _settle_captured_payment(order_id, payment_id, amount, currency, status):
    if status != "captured" or currency != "INR":
        return False, "Payment has not been captured."
    try:
        received_amount = int(amount)
    except (TypeError, ValueError):
        return False, "Payment amount could not be verified."

    conn = db(); cur = conn.cursor(dictionary=True)
    try:
        cur.execute(
            """SELECT payment_transaction_id, bill_id, patient_id, amount_paise, status
               FROM payment_transactions WHERE razorpay_order_id=%s FOR UPDATE""",
            (order_id,),
        )
        attempt = cur.fetchone()
        if not attempt:
            conn.rollback()
            return False, "Payment order was not found."
        if attempt["status"] == "Captured":
            conn.commit()
            return True, "Payment already confirmed."
        if received_amount != int(attempt["amount_paise"]):
            conn.rollback()
            return False, "The captured amount does not match the bill."
        cur.execute("SELECT paid, amount FROM billing WHERE bill_id=%s FOR UPDATE", (attempt["bill_id"],))
        bill = cur.fetchone()
        if not bill or bill["paid"]:
            conn.rollback()
            return False, "This bill has already been settled or is no longer available."
        bill_amount_paise = int(
            (Decimal(str(bill["amount"])) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        )
        if bill_amount_paise != int(attempt["amount_paise"]):
            conn.rollback()
            return False, "The bill amount changed after checkout started. Please create a new payment."
        cur.execute(
            """UPDATE payment_transactions
               SET razorpay_payment_id=%s, status='Captured', updated_at=NOW()
               WHERE payment_transaction_id=%s AND status='Pending'""",
            (payment_id, attempt["payment_transaction_id"]),
        )
        cur.execute(
            "UPDATE billing SET paid=TRUE WHERE bill_id=%s AND paid=FALSE",
            (attempt["bill_id"],),
        )
        if cur.rowcount != 1:
            conn.rollback()
            return False, "Bill payment could not be recorded. Please contact the hospital."
        _notify_patient(
            cur, attempt["patient_id"], "payment",
            f"Payment for bill #{attempt['bill_id']} was received successfully.",
        )
        _record_audit(
            cur, "payment_captured", "bill", attempt["bill_id"],
            {"payment_id": payment_id, "order_id": order_id, "amount_paise": received_amount},
        )
        conn.commit()
        return True, "Payment verified."
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


@app.route("/api/payments/razorpay/verify", methods=["POST"])
@login_required("patient")
def razorpay_verify_payment():
    data = request.get_json(silent=True) or {}
    order_id = data.get("razorpay_order_id")
    payment_id = data.get("razorpay_payment_id")
    signature = data.get("razorpay_signature")
    if (not all(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_]+", value)
                for value in (order_id, payment_id, signature)) or
            not _verify_razorpay_signature(order_id, payment_id, signature)):
        return jsonify({"error": "Payment verification failed."}), 400

    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute(
        """SELECT payment_transaction_id FROM payment_transactions
           WHERE razorpay_order_id=%s AND patient_id=%s""",
        (order_id, session["user"]["id"]),
    )
    attempt = cur.fetchone()
    cur.close(); conn.close()
    if not attempt:
        return jsonify({"error": "Payment order not found."}), 404
    try:
        payment = _razorpay_request("GET", "/payments/" + payment_id)
    except PaymentGatewayError as exc:
        return jsonify({"error": str(exc)}), 503
    if payment.get("order_id") != order_id:
        return jsonify({"error": "Payment does not belong to this order."}), 400
    success, message = _settle_captured_payment(
        order_id, payment_id, payment.get("amount"), payment.get("currency"), payment.get("status")
    )
    if not success:
        return jsonify({"error": message}), 409
    return jsonify({"message": message, "paid": True})


@app.route("/api/payments/razorpay/webhook", methods=["POST"])
def razorpay_webhook():
    secret = os.environ.get("RAZORPAY_WEBHOOK_SECRET")
    signature = request.headers.get("X-Razorpay-Signature", "")
    body = request.get_data()
    if not secret:
        app.logger.error("Razorpay webhook received without RAZORPAY_WEBHOOK_SECRET configured.")
        return jsonify({"error": "Webhook is not configured."}), 503
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(expected, signature):
        return jsonify({"error": "Invalid webhook signature."}), 400
    try:
        event = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return jsonify({"error": "Invalid webhook body."}), 400
    if event.get("event") != "payment.captured":
        return jsonify({"received": True})
    payment = (event.get("payload") or {}).get("payment", {}).get("entity", {})
    if not payment.get("id") or not payment.get("order_id"):
        return jsonify({"error": "Payment details are missing."}), 400
    success, message = _settle_captured_payment(
        payment.get("order_id"), payment.get("id"), payment.get("amount"),
        payment.get("currency"), payment.get("status"),
    )
    if not success:
        app.logger.error("Razorpay webhook could not settle order %s: %s", payment.get("order_id"), message)
        return jsonify({"error": message}), 409
    return jsonify({"received": True})

@app.route("/patient/profile")
@login_required("patient")
def patient_profile():
    pid = session["user"]["id"]
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute("SELECT * FROM patients WHERE patient_id=%s", (pid,))
    patient = cur.fetchone()
    cur.close(); conn.close()
    return render_template("patient/profile.html", patient=patient)


# ── REGISTER (New Patient) ────────────────────────────
@app.route("/register", methods=["GET","POST"])
def register():
    if request.method == "POST":
        name     = request.form.get("name", "").strip()
        age      = request.form.get("age", "")
        gender   = request.form.get("gender", "")
        phone    = request.form.get("phone", "").strip()
        email    = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        blood    = request.form.get("blood_group","")
        if len(password) < 8:
            flash("Password must be at least 8 characters.", "error")
            return redirect(url_for("register"))
        try:
            age = int(age)
        except ValueError:
            flash("Enter a valid age.", "error")
            return redirect(url_for("register"))
        if not name or not 1 <= age <= 120 or gender not in ("Male", "Female", "Other"):
            flash("Enter a name, age from 1 to 120, and a valid gender.", "error")
            return redirect(url_for("register"))
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            flash("Enter a valid email address.", "error")
            return redirect(url_for("register"))

        conn = db(); cur = conn.cursor(dictionary=True)
        # Check if email already exists
        cur.execute("SELECT * FROM patients WHERE email=%s", (email,))
        existing = cur.fetchone()
        if existing:
            cur.close(); conn.close()
            flash("Email already registered! Please login.", "error")
            return redirect(url_for("register"))

        cur2 = conn.cursor()
        cur2.execute("INSERT INTO patients (name,age,gender,phone,blood_group,email,password,admitted_on) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (name, age, gender, phone, blood, email, generate_password_hash(password), date.today()))
        conn.commit()
        patient_id = cur2.lastrowid
        cur2.close(); cur.close(); conn.close()

        # Auto login after register
        session.clear()
        session["user"] = {"role":"patient","name":name,"id":patient_id}
        session.permanent = True
        flash("Registration successful! Welcome to MediCare!", "success")
        return redirect(url_for("patient_home"))
    return render_template("register.html")

# ── PATIENT BOOK APPOINTMENT ──────────────────────────
@app.route("/patient/book", methods=["GET","POST"])
@login_required("patient")
def patient_book():
    pid = session["user"]["id"]
    if request.method == "POST":
        try:
            doctor_id = int(request.form.get("doctor_id", ""))
            appt_date, appt_time = _parse_appointment_slot(
                request.form.get("appt_date"), request.form.get("appt_time")
            )
        except ValueError as exc:
            flash(str(exc), "error")
            return redirect(url_for("patient_book"))
        conn = db(); cur = conn.cursor(dictionary=True)
        cur.execute("SELECT available_days FROM doctors WHERE doctor_id=%s FOR UPDATE", (doctor_id,))
        doctor = cur.fetchone()
        if not doctor:
            conn.rollback(); cur.close(); conn.close()
            flash("That doctor is not available.", "error")
            return redirect(url_for("patient_book"))
        if not _doctor_available_on(doctor.get("available_days"), appt_date):
            conn.rollback(); cur.close(); conn.close()
            flash("That doctor is not available on the selected day.", "error")
            return redirect(url_for("patient_book"))
        cur.execute(
            """SELECT appointment_id FROM appointments
               WHERE (doctor_id=%s OR patient_id=%s)
                 AND appt_date=%s AND appt_time=%s AND status='Scheduled'
               LIMIT 1""",
            (doctor_id, pid, appt_date, appt_time),
        )
        if cur.fetchone():
            conn.rollback(); cur.close(); conn.close()
            flash("That time slot was just booked. Please choose another time.", "error")
            return redirect(url_for("patient_book"))
        cur.execute(
            """INSERT INTO appointments (patient_id,doctor_id,appt_date,appt_time,notes)
               VALUES (%s,%s,%s,%s,%s)""",
            (pid, doctor_id, appt_date, appt_time, request.form.get("notes", "").strip()),
        )
        appt_id = cur.lastrowid
        _record_audit(cur, "book", "appointment", appt_id, {"doctor_id": doctor_id})
        _notify_patient(
            cur, pid, "appointment",
            f"Appointment #{appt_id} is confirmed for {appt_date} at {appt_time.strftime('%I:%M %p')}.",
            appt_id,
        )
        conn.commit(); cur.close(); conn.close()
        flash("Appointment booked successfully!", "success")
        return redirect(url_for("patient_appointments"))
    conn = db(); cur = conn.cursor(dictionary=True)
    cur.execute("SELECT d.*, dept.dept_name FROM doctors d LEFT JOIN departments dept ON d.dept_id=dept.dept_id ORDER BY dept.dept_name")
    doctors = cur.fetchall()
    cur.close(); conn.close()
    return render_template("patient/book.html", doctors=doctors)

# ── AI CONTEXT BUILDERS & ASSISTANTS ──────────────────
_SEARCH_STOPWORDS = {
    "a", "about", "all", "an", "and", "are", "bill", "bills", "blood", "check", "count",
    "detail", "details", "do", "doctor", "doctors", "find", "for", "from", "give", "group",
    "has", "have", "how", "i", "id", "in", "info", "information", "is", "list", "look",
    "lookup", "many", "me", "my", "of", "on", "patient", "patients", "pending", "recent",
    "record", "records", "search", "show", "stat", "stats", "summary", "tell", "the", "this",
    "to", "total", "unpaid", "what", "which", "who", "with",
}


def _sanitize_history(raw_history):
    if not isinstance(raw_history, list):
        return []
    cleaned = []
    for item in raw_history[-8:]:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = str(item.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            cleaned.append({"role": role, "content": content[:1000]})
    return cleaned


def _extract_patient_search_tokens(message: str):
    id_matches = [int(x) for x in re.findall(r"(?:#|\bid\s*)(\d+)\b", message.lower())]
    words = [
        w for w in re.findall(r"[a-zA-Z0-9@.+-]+", message)
        if len(w) >= 3 and w.lower() not in _SEARCH_STOPWORDS
    ]
    return id_matches, words[:4]


def _enrich_patient_rows(cur, patients: list[dict]) -> list[dict]:
    enriched = []
    for p in patients:
        pid = p["patient_id"]
        row = {
            **p,
            "admitted_on": str(p.get("admitted_on") or ""),
        }
        cur.execute(
            """SELECT COUNT(*) AS total,
                      SUM(CASE WHEN status='Scheduled' THEN 1 ELSE 0 END) AS scheduled
               FROM appointments WHERE patient_id=%s""",
            (pid,),
        )
        ap = cur.fetchone() or {}
        row["appt_count"] = int(ap.get("total") or 0)
        row["scheduled_count"] = int(ap.get("scheduled") or 0)

        cur.execute(
            """SELECT diagnosis, prescription, record_date
               FROM medical_records WHERE patient_id=%s
               ORDER BY record_date DESC, record_id DESC LIMIT 1""",
            (pid,),
        )
        rec = cur.fetchone()
        if rec:
            row["latest_diagnosis"] = rec.get("diagnosis")
            row["latest_prescription"] = rec.get("prescription")
            row["latest_record_date"] = str(rec.get("record_date") or "")

        cur.execute(
            "SELECT COALESCE(SUM(amount), 0) AS t FROM billing WHERE patient_id=%s AND paid=FALSE",
            (pid,),
        )
        b = cur.fetchone() or {}
        row["unpaid_total"] = float(b.get("t") or 0)
        enriched.append(row)
    return enriched


def build_patient_context(cur, pid):
    cur.execute(
        """SELECT patient_id, name, age, gender, phone, email, blood_group, address, admitted_on
           FROM patients WHERE patient_id=%s""",
        (pid,),
    )
    row = cur.fetchone() or {}
    profile = {**row, "admitted_on": str(row.get("admitted_on") or "")} if row else {}

    cur.execute(
        """SELECT a.appointment_id, a.appt_date, a.appt_time, a.status, a.notes,
                  d.name AS doctor, d.specialization, d.phone AS doc_phone
           FROM appointments a JOIN doctors d ON a.doctor_id=d.doctor_id
           WHERE a.patient_id=%s AND a.status='Scheduled' AND a.appt_date >= CURDATE()
           ORDER BY a.appt_date, a.appt_time LIMIT 5""",
        (pid,),
    )
    upcoming = [{**r, "appt_date": str(r["appt_date"]), "appt_time": str(r["appt_time"])} for r in cur.fetchall()]

    cur.execute(
        """SELECT a.appointment_id, a.appt_date, a.appt_time, a.status, a.notes,
                  d.name AS doctor, d.specialization
           FROM appointments a JOIN doctors d ON a.doctor_id=d.doctor_id
           WHERE a.patient_id=%s
           ORDER BY a.appt_date DESC, a.appt_time DESC LIMIT 10""",
        (pid,),
    )
    appointments = [{**r, "appt_date": str(r["appt_date"]), "appt_time": str(r["appt_time"])} for r in cur.fetchall()]

    cur.execute(
        """SELECT r.record_date, r.diagnosis, r.treatment, r.prescription,
                  d.name AS doctor, d.specialization
           FROM medical_records r JOIN doctors d ON r.doctor_id=d.doctor_id
           WHERE r.patient_id=%s
           ORDER BY r.record_date DESC, r.record_id DESC LIMIT 6""",
        (pid,),
    )
    records = [{**r, "record_date": str(r["record_date"])} for r in cur.fetchall()]

    cur.execute(
        """SELECT bill_id, amount, paid, bill_date
           FROM billing WHERE patient_id=%s
           ORDER BY bill_date DESC, bill_id DESC LIMIT 10""",
        (pid,),
    )
    bills = [
        {**r, "amount": float(r["amount"]), "paid": bool(r["paid"]), "bill_date": str(r["bill_date"])}
        for r in cur.fetchall()
    ]

    cur.execute("SELECT COUNT(*) AS c, COALESCE(SUM(amount),0) AS t FROM billing WHERE patient_id=%s AND paid=FALSE", (pid,))
    b = cur.fetchone() or {"c": 0, "t": 0}
    cur.execute("SELECT COALESCE(SUM(amount),0) AS t FROM billing WHERE patient_id=%s AND paid=TRUE", (pid,))
    p = cur.fetchone() or {"t": 0}

    cur.execute(
        """SELECT d.doctor_id, d.name, d.specialization, d.available_days, d.phone, dept.dept_name
           FROM doctors d LEFT JOIN departments dept ON d.dept_id=dept.dept_id
           ORDER BY dept.dept_name, d.name LIMIT 20"""
    )
    doctors = cur.fetchall()

    return {
        "name": row.get("name", "Patient"),
        "profile": profile,
        "upcoming": upcoming,
        "appointments": appointments,
        "records": records,
        "bills": bills,
        "unpaid_count": int(b["c"]),
        "unpaid_total": float(b["t"]),
        "paid_total": float(p["t"]),
        "doctors": doctors,
    }


def build_admin_context(cur, message: str = ""):
    cur.execute("SELECT COUNT(*) AS c, ROUND(AVG(age), 1) AS avg_age FROM patients")
    p_agg = cur.fetchone() or {}
    cur.execute("SELECT COUNT(*) AS c FROM doctors")
    dc = (cur.fetchone() or {}).get("c", 0)
    cur.execute(
        """SELECT
             SUM(CASE WHEN status='Scheduled' THEN 1 ELSE 0 END) AS scheduled,
             SUM(CASE WHEN status='Completed' THEN 1 ELSE 0 END) AS completed,
             SUM(CASE WHEN status='Cancelled' THEN 1 ELSE 0 END) AS cancelled
           FROM appointments"""
    )
    ap_agg = cur.fetchone() or {}
    cur.execute(
        """SELECT
             COALESCE(SUM(amount), 0) AS total,
             COALESCE(SUM(CASE WHEN paid THEN amount ELSE 0 END), 0) AS collected,
             COALESCE(SUM(CASE WHEN NOT paid THEN amount ELSE 0 END), 0) AS pending
           FROM billing"""
    )
    rev = cur.fetchone() or {}

    cur.execute("SELECT blood_group, COUNT(*) AS total FROM patients GROUP BY blood_group ORDER BY total DESC")
    blood_groups = cur.fetchall()

    cur.execute(
        """SELECT p.patient_id, p.name, p.age, p.gender, p.phone, p.email, p.blood_group, p.address, p.admitted_on
           FROM patients p ORDER BY p.patient_id DESC LIMIT 15"""
    )
    recent_patients = [
        {**r, "admitted_on": str(r.get("admitted_on") or "")}
        for r in cur.fetchall()
    ]

    # Targeted search based on the user's message
    id_matches, tokens = _extract_patient_search_tokens(message)
    matched_raw = []
    seen_pids = set()
    for pid in id_matches[:3]:
        cur.execute("SELECT * FROM patients WHERE patient_id=%s", (pid,))
        for r in cur.fetchall():
            if r["patient_id"] not in seen_pids:
                seen_pids.add(r["patient_id"])
                matched_raw.append(r)

    for tok in tokens:
        like = f"%{tok}%"
        cur.execute(
            """SELECT * FROM patients
               WHERE name LIKE %s OR email LIKE %s OR phone LIKE %s
               ORDER BY patient_id DESC LIMIT 5""",
            (like, like, like),
        )
        for r in cur.fetchall():
            if r["patient_id"] not in seen_pids:
                seen_pids.add(r["patient_id"])
                matched_raw.append(r)

    matched_patients = _enrich_patient_rows(cur, matched_raw[:5]) if matched_raw else []

    # Blood group specific lookup if mentioned
    blood_group_patients = []
    upper_msg = message.upper()
    for bg in ("AB+", "AB-", "A+", "A-", "B+", "B-", "O+", "O-"):
        if re.search(rf"(?<![A-Z0-9]){re.escape(bg)}(?![A-Z0-9])", upper_msg):
            cur.execute(
                """SELECT patient_id, name, age, gender, phone, blood_group, admitted_on
                   FROM patients WHERE UPPER(blood_group)=%s ORDER BY name""",
                (bg,),
            )
            blood_group_patients = [
                {**r, "admitted_on": str(r.get("admitted_on") or "")} for r in cur.fetchall()
            ]
            break

    cur.execute(
        """SELECT d.doctor_id, d.name, d.specialization, d.available_days, dept.dept_name,
                  COUNT(a.appointment_id) AS total_appts
           FROM doctors d
           LEFT JOIN departments dept ON d.dept_id=dept.dept_id
           LEFT JOIN appointments a ON d.doctor_id=a.doctor_id
           GROUP BY d.doctor_id ORDER BY total_appts DESC, d.name"""
    )
    doctors = cur.fetchall()

    cur.execute(
        """SELECT a.appointment_id, a.appt_date, a.appt_time, a.status,
                  p.name AS patient, d.name AS doctor, d.specialization
           FROM appointments a
           JOIN patients p ON a.patient_id=p.patient_id
           JOIN doctors d ON a.doctor_id=d.doctor_id
           WHERE a.appt_date = CURDATE()
           ORDER BY a.appt_time"""
    )
    today_appts = [{**r, "appt_date": str(r["appt_date"]), "appt_time": str(r["appt_time"])} for r in cur.fetchall()]

    cur.execute(
        """SELECT a.appointment_id, a.appt_date, a.appt_time, a.status,
                  p.name AS patient, d.name AS doctor, d.specialization
           FROM appointments a
           JOIN patients p ON a.patient_id=p.patient_id
           JOIN doctors d ON a.doctor_id=d.doctor_id
           ORDER BY a.appt_date DESC, a.appt_time DESC LIMIT 15"""
    )
    recent_appts = [{**r, "appt_date": str(r["appt_date"]), "appt_time": str(r["appt_time"])} for r in cur.fetchall()]

    cur.execute(
        """SELECT b.bill_id, b.patient_id, b.amount, b.bill_date, p.name AS patient
           FROM billing b JOIN patients p ON b.patient_id=p.patient_id
           WHERE b.paid=FALSE ORDER BY b.bill_date DESC LIMIT 15"""
    )
    unpaid_bills = [
        {**r, "amount": float(r["amount"]), "bill_date": str(r["bill_date"])}
        for r in cur.fetchall()
    ]

    return {
        "stats": {
            "patients_count": int(p_agg.get("c") or 0),
            "avg_age": float(p_agg.get("avg_age") or 0),
            "doctors_count": int(dc or 0),
            "scheduled_appts": int(ap_agg.get("scheduled") or 0),
            "completed_appts": int(ap_agg.get("completed") or 0),
            "cancelled_appts": int(ap_agg.get("cancelled") or 0),
            "total_revenue": float(rev.get("total") or 0),
            "collected_revenue": float(rev.get("collected") or 0),
            "pending_revenue": float(rev.get("pending") or 0),
        },
        "blood_groups": blood_groups,
        "blood_group_patients": blood_group_patients,
        "recent_patients": recent_patients,
        "matched_patients": matched_patients,
        "doctors": doctors,
        "today_appts": today_appts,
        "recent_appts": recent_appts,
        "unpaid_bills": unpaid_bills,
    }


def build_doctor_context(cur, did, message: str = ""):
    cur.execute(
        """SELECT d.*, dept.dept_name
           FROM doctors d LEFT JOIN departments dept ON d.dept_id=dept.dept_id
           WHERE d.doctor_id=%s""",
        (did,),
    )
    doctor = cur.fetchone() or {}
    cur.execute("SELECT COUNT(*) AS c FROM appointments WHERE doctor_id=%s AND status='Scheduled'", (did,))
    scheduled = int((cur.fetchone() or {}).get("c") or 0)
    cur.execute("SELECT COUNT(*) AS c FROM appointments WHERE doctor_id=%s AND status='Completed'", (did,))
    completed = int((cur.fetchone() or {}).get("c") or 0)

    cur.execute(
        """SELECT a.appointment_id, a.appt_date, a.appt_time, a.status, a.notes,
                  p.name AS patient, p.age, p.blood_group
           FROM appointments a JOIN patients p ON a.patient_id=p.patient_id
           WHERE a.doctor_id=%s AND a.appt_date=CURDATE() ORDER BY a.appt_time""",
        (did,),
    )
    today_appts = [{**r, "appt_date": str(r["appt_date"]), "appt_time": str(r["appt_time"])} for r in cur.fetchall()]

    cur.execute(
        """SELECT a.appointment_id, a.appt_date, a.appt_time, a.status,
                  p.name AS patient, p.age, p.blood_group
           FROM appointments a JOIN patients p ON a.patient_id=p.patient_id
           WHERE a.doctor_id=%s AND a.status='Scheduled'
           ORDER BY a.appt_date, a.appt_time LIMIT 10""",
        (did,),
    )
    upcoming_appts = [{**r, "appt_date": str(r["appt_date"]), "appt_time": str(r["appt_time"])} for r in cur.fetchall()]

    cur.execute(
        """SELECT DISTINCT p.patient_id, p.name, p.age, p.gender, p.blood_group, p.phone, p.email, p.admitted_on
           FROM patients p JOIN appointments a ON p.patient_id=a.patient_id
           WHERE a.doctor_id=%s ORDER BY p.name LIMIT 20""",
        (did,),
    )
    patients = [{**r, "admitted_on": str(r.get("admitted_on") or "")} for r in cur.fetchall()]

    _, tokens = _extract_patient_search_tokens(message)
    matched_raw = []
    if tokens:
        for p in patients:
            if any(t.lower() in (p.get("name") or "").lower() for t in tokens):
                matched_raw.append(p)
    matched_patients = _enrich_patient_rows(cur, matched_raw[:4]) if matched_raw else []

    return {
        "doctor": doctor,
        "stats": {"scheduled": scheduled, "completed": completed},
        "today_appts": today_appts,
        "upcoming_appts": upcoming_appts,
        "patients": patients,
        "matched_patients": matched_patients,
    }


@app.route("/patient/assistant")
@login_required("patient")
def patient_assistant_page():
    pid = session["user"]["id"]
    conn = db(); cur = conn.cursor(dictionary=True)
    try:
        ctx = build_patient_context(cur, pid)
    finally:
        cur.close(); conn.close()
    return render_template("patient/assistant.html", ctx=ctx)


@app.route("/admin/assistant")
@login_required("admin")
def admin_assistant_page():
    conn = db(); cur = conn.cursor(dictionary=True)
    try:
        ctx = build_admin_context(cur)
    finally:
        cur.close(); conn.close()
    return render_template("admin/assistant.html", stats=ctx["stats"])


@app.route("/api/patient/chat", methods=["POST"])
@login_required("patient")
def api_patient_chat():
    data = request.get_json(silent=True) or {}
    message = (data.get("message") or "").strip()
    if not message:
        return jsonify({"error": "Message is required."}), 400
    if len(message) > 1000:
        return jsonify({"error": "Message is too long (max 1000 characters)."}), 400
    if is_emergency(message):
        return jsonify({
            "reply": get_ai_service().patient_assistant(message, {}),
            "emergency": True,
            "suggestions": ["Book an urgent visit", "Show my profile"],
        })
    if not _ai_data_sharing_allowed():
        return jsonify({
            "error": "External AI is disabled for patient data. Set AI_ALLOW_HEALTH_DATA_SHARING only after reviewing your provider's privacy terms.",
        }), 503
    history = _sanitize_history(data.get("history"))
    conn = db(); cur = conn.cursor(dictionary=True)
    try:
        ctx = build_patient_context(cur, session["user"]["id"])
    finally:
        cur.close(); conn.close()
    try:
        reply = get_ai_service().patient_assistant(message, ctx, history=history)
    except AIError as e:
        return jsonify({"error": str(e)}), 502
    return jsonify({
        "reply": reply,
        "emergency": False,
        "suggestions": suggest_followups("patient", message, ctx),
    })


# ── AI CHAT API (Admin / Doctor / Patient) ────────────
@app.route("/api/chat", methods=["POST"])
def api_chat():
    if "user" not in session:
        return jsonify({"error": "Please login first."}), 401
    data = request.get_json(silent=True) or {}
    message = (data.get("message") or "").strip()
    if not message:
        return jsonify({"error": "Message is required."}), 400
    if len(message) > 1000:
        return jsonify({"error": "Message is too long (max 1000 characters)."}), 400

    role = session["user"]["role"]
    history = _sanitize_history(data.get("history"))

    if role == "patient" and is_emergency(message):
        return jsonify({
            "reply": get_ai_service().patient_assistant(message, {}),
            "emergency": True,
            "suggestions": ["Book an urgent visit", "Show my profile"],
        })
    if not _ai_data_sharing_allowed():
        return jsonify({
            "error": "External AI is disabled for hospital data. Set AI_ALLOW_HEALTH_DATA_SHARING only after reviewing your provider's privacy terms.",
        }), 503

    conn = db(); cur = conn.cursor(dictionary=True)
    try:
        if role == "admin":
            ctx = build_admin_context(cur, message)
        elif role == "doctor":
            ctx = build_doctor_context(cur, session["user"]["id"], message)
        elif role == "patient":
            ctx = build_patient_context(cur, session["user"]["id"])
        else:
            ctx = {}
    finally:
        cur.close(); conn.close()

    try:
        reply = get_ai_service().chat(message, role=role, ctx=ctx, history=history)
    except AIError as e:
        return jsonify({"error": str(e)}), 502

    return jsonify({
        "reply": reply,
        "emergency": False,
        "suggestions": suggest_followups(role, message, ctx),
    })


# ── STREAMING AI CHAT (SSE) ─────────────────────────────
@app.route("/api/patient/chat/stream", methods=["POST"])
@login_required("patient")
def api_patient_chat_stream():
    data = request.get_json(silent=True) or {}
    message = (data.get("message") or "").strip()
    if not message:
        return jsonify({"error": "Message is required."}), 400
    if len(message) > 1000:
        return jsonify({"error": "Message is too long (max 1000 characters)."}), 400

    history = _sanitize_history(data.get("history"))
    if is_emergency(message):
        def gen_emergency():
            yield f"data: {json.dumps({'type': 'emergency', 'text': get_ai_service().patient_assistant(message, {})})}\n\n"
            yield f"data: {json.dumps({'type': 'suggestions', 'text': ['Book an urgent visit', 'Show my profile']})}\n\n"
        return Response(stream_with_context(gen_emergency()), mimetype="text/event-stream")
    if not _ai_data_sharing_allowed():
        return jsonify({
            "error": "External AI is disabled for patient data. Set AI_ALLOW_HEALTH_DATA_SHARING only after reviewing your provider's privacy terms.",
        }), 503

    conn = db(); cur = conn.cursor(dictionary=True)
    try:
        ctx = build_patient_context(cur, session["user"]["id"])
    finally:
        cur.close(); conn.close()

    def gen():
        try:
            for chunk in get_ai_service().stream_patient_assistant(message, ctx, history=history):
                yield f"data: {json.dumps({'type': 'token', 'text': chunk})}\n\n"
            yield f"data: {json.dumps({'type': 'suggestions', 'text': suggest_followups('patient', message, ctx)})}\n\n"
        except AIError as e:
            yield f"data: {json.dumps({'type': 'error', 'text': str(e)})}\n\n"

    return Response(stream_with_context(gen()), mimetype="text/event-stream")


@app.route("/api/chat/stream", methods=["POST"])
def api_chat_stream():
    if "user" not in session:
        return jsonify({"error": "Please login first."}), 401
    data = request.get_json(silent=True) or {}
    message = (data.get("message") or "").strip()
    if not message:
        return jsonify({"error": "Message is required."}), 400
    if len(message) > 1000:
        return jsonify({"error": "Message is too long (max 1000 characters)."}), 400

    role = session["user"]["role"]
    history = _sanitize_history(data.get("history"))

    if role == "patient" and is_emergency(message):
        def gen_emergency():
            yield f"data: {json.dumps({'type': 'emergency', 'text': get_ai_service().patient_assistant(message, {})})}\n\n"
            yield f"data: {json.dumps({'type': 'suggestions', 'text': ['Book an urgent visit', 'Show my profile']})}\n\n"
        return Response(stream_with_context(gen_emergency()), mimetype="text/event-stream")
    if not _ai_data_sharing_allowed():
        return jsonify({
            "error": "External AI is disabled for hospital data. Set AI_ALLOW_HEALTH_DATA_SHARING only after reviewing your provider's privacy terms.",
        }), 503

    conn = db(); cur = conn.cursor(dictionary=True)
    try:
        if role == "admin":
            ctx = build_admin_context(cur, message)
        elif role == "doctor":
            ctx = build_doctor_context(cur, session["user"]["id"], message)
        elif role == "patient":
            ctx = build_patient_context(cur, session["user"]["id"])
        else:
            ctx = {}
    finally:
        cur.close(); conn.close()

    def gen():
        try:
            for chunk in get_ai_service().stream_chat(message, role=role, ctx=ctx, history=history):
                yield f"data: {json.dumps({'type': 'token', 'text': chunk})}\n\n"
            yield f"data: {json.dumps({'type': 'suggestions', 'text': suggest_followups(role, message, ctx)})}\n\n"
        except AIError as e:
            yield f"data: {json.dumps({'type': 'error', 'text': str(e)})}\n\n"

    return Response(stream_with_context(gen()), mimetype="text/event-stream")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_DEBUG", "true").lower() in ("1", "true", "yes")
    app.run(host="127.0.0.1", port=port, debug=debug)
