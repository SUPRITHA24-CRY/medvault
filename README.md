# MedVault Hospital Management

MedVault is a Flask and MySQL hospital-management web app with separate admin,
doctor, and patient portals.

## Features

- Patient, doctor, appointment, medical-record, billing, and report workflows
- Doctor schedule checks, 30-minute appointment slots, and double-booking prevention
- Patient cancellation, in-app notifications, and a daily appointment-reminder job
- Razorpay Checkout for UPI/QR payments, with server-side signature and capture checks
- CSV exports for appointment and billing reports
- AI assistants with emergency guidance and clinician-referral safeguards
- CSRF-protected form actions, hashed account passwords, an admin audit-log viewer, and role checks

## Local setup

1. Install Python 3.11+ and MySQL 8.
2. Create and activate a virtual environment, then install dependencies:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

3. Create the database and tables by running `setup.sql`, then run `alter.sql` to
   add login identifiers and workflow tables. For an existing database, run only
   `alter.sql` after taking a backup.
4. Copy `.env.example` to `.env` and set your local database credentials,
   `SECRET_KEY`, and `ADMIN_PASSWORD`. Never commit `.env`.
5. Start the server:

   ```powershell
   python app.py
   ```

The app is available at `http://127.0.0.1:5000`.

The seeded doctor accounts have license IDs, but no shared default passwords.
Provision passwords for existing staff accounts through an administrator-approved
reset procedure. Generate a Werkzeug password hash with
`python -c "from werkzeug.security import generate_password_hash; print(generate_password_hash('YOUR_NEW_PASSWORD'))"`
and store the hash—not the raw password—in the account's `password` column.
Existing legacy plaintext passwords will be hashed automatically after successful login.

## Payments

Add Razorpay **test-mode** credentials to `.env` (`RAZORPAY_KEY_ID` and
`RAZORPAY_KEY_SECRET`). Checkout uses the bill amount read from the database;
the browser cannot set the amount or mark a bill paid. The server verifies the
checkout signature and confirms the captured payment with Razorpay before updating
the bill. Configure the Razorpay account to offer UPI/QR methods and set a webhook
to `/api/payments/razorpay/webhook` using the same `RAZORPAY_WEBHOOK_SECRET`.

Test-mode payments are not real charges. Do not switch to live keys until the
account and production deployment are reviewed and approved.

## Reminders

The reminder job creates one in-app notification for each scheduled appointment
occurring tomorrow:

```powershell
python send_reminders.py
```

Schedule this command once per day using Windows Task Scheduler or your hosting
provider's cron facility. It is safe to rerun; an appointment is only reminded once.

## AI privacy

The default provider is `mock`. If configuring an external AI provider, health and
hospital data sharing remains blocked unless `AI_ALLOW_HEALTH_DATA_SHARING=true` is
explicitly set after reviewing the provider's privacy terms.

## Tests and deployment

Run the test suite with:

```powershell
.\.venv\Scripts\python.exe -m unittest -v
```

See [DEPLOY.md](./DEPLOY.md) for Render configuration and database migration steps.
