# Deploy MedVault to Render

Render hosts the **Flask app**. You still need a **cloud MySQL** database (Render does not include MySQL on the free plan).

After setup, your live URL will look like:

**`https://medvault-hospital.onrender.com`**

(exact name depends on what you choose in Render)

---

## Step 1 — Push code to GitHub

1. Create a new repo on [GitHub](https://github.com/new) (e.g. `hospital-medvault`).
2. In PowerShell, from your project folder:

```powershell
cd "C:\Users\Sai Supritha K S\Desktop\HOSPITAL"
git init
git add .
git commit -m "Prepare MedVault for Render deployment"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/YOUR_REPO.git
git push -u origin main
```

Replace `YOUR_USERNAME` and `YOUR_REPO` with your GitHub details.

---

## Step 2 — Free cloud MySQL

Use a free remote MySQL host (pick one):

| Service | Sign up |
|--------|---------|
| **FreeSQLDatabase** | https://www.freesqldatabase.com |
| **RemoteMySQL** | https://remotemysql.com |

1. Create a database (note **host**, **port**, **username**, **password**, **database name**).
2. Open their **phpMyAdmin** (or SQL console).
3. Run **`setup.sql`** (full file).
4. Run **`alter.sql`** to add login columns, payment tracking, notifications, and audit tables.

Keep those credentials — you will paste them into Render.

---

## Step 3 — Create Render Web Service

1. Go to [https://render.com](https://render.com) and sign up / log in.
2. Click **New +** → **Blueprint** (or **Web Service** if you prefer manual).
3. Connect your **GitHub** account and select your repo.
4. If using **Blueprint**, Render reads `render.yaml` automatically.
5. If using **Web Service** manually:
   - **Runtime:** Python 3
   - **Build command:** `pip install -r requirements.txt`
   - **Start command:** `gunicorn --bind 0.0.0.0:$PORT --workers 2 --timeout 120 app:app`

---

## Step 4 — Environment variables (Render Dashboard)

In your service → **Environment** → add:

| Key | Value |
|-----|--------|
| `SECRET_KEY` | Long random string (Render can generate one) |
| `FLASK_DEBUG` | `false` |
| `MYSQL_HOST` | From your MySQL provider |
| `MYSQL_PORT` | Usually `3306` |
| `MYSQL_USER` | From your MySQL provider |
| `MYSQL_PASSWORD` | From your MySQL provider |
| `MYSQL_DATABASE` | e.g. `hospital_db` or provider DB name |
| `MYSQL_SSL` | `false` (set `true` only if provider requires SSL) |
| `ADMIN_USERNAME` | Administrator sign-in name (default `admin`) |
| `ADMIN_PASSWORD` | Strong, unique administrator password |
| `RAZORPAY_KEY_ID` | Razorpay test key ID (`rzp_test_...`) |
| `RAZORPAY_KEY_SECRET` | Razorpay test key secret |
| `RAZORPAY_WEBHOOK_SECRET` | Secret configured for the Razorpay webhook |
| `AI_PROVIDER` | `mock` by default; configure external AI only after reviewing privacy terms |
| `AI_ALLOW_HEALTH_DATA_SHARING` | Keep `false` unless external sharing is explicitly approved |

Click **Save Changes** → **Manual Deploy** (or wait for auto deploy).

---

## Step 5 — Your deployed link

When deploy status is **Live**, open:

**https://&lt;your-service-name&gt;.onrender.com**

Example: `https://medvault-hospital.onrender.com`

### Initial account setup

Set `ADMIN_USERNAME` and a strong `ADMIN_PASSWORD` in the hosting dashboard. Do not
use shared demo passwords. Successful login with an existing legacy plaintext
password upgrades that password to a hash. New patient accounts are created through
registration. For seeded staff accounts, provision a password using a secure,
administrator-approved reset procedure; store only a Werkzeug password hash in the
account's `password` column, never the raw password.

---

### Payments and reminders

Razorpay test keys enable UPI/QR checkout. Enable those payment methods in your
Razorpay test account and set its webhook URL to
`https://<your-service-name>.onrender.com/api/payments/razorpay/webhook`, with the
`payment.captured` event enabled and the same webhook secret stored above. The app
validates the checkout signature and verifies the captured payment with Razorpay
before updating the bill.

The daily reminder task is `python send_reminders.py`. Run it once per day from an
external scheduler/cron service pointed at the same database. It creates in-app
notifications; patients see these after signing in.

## Troubleshooting

| Problem | Fix |
|--------|-----|
| **Deploy failed** | Check Render **Logs** tab for Python/pip errors |
| **502 / app crashes** | Wrong `MYSQL_*` env vars or DB not reachable |
| **Can't login** | Run `alter.sql`; confirm account emails/license numbers and passwords are configured |
| **Payment checkout unavailable** | Set Razorpay test key ID and secret; check the provider dashboard has UPI/QR test methods enabled |
| **Payment stays pending** | Confirm automatic capture and webhook configuration; verify provider-side transaction status |
| **Slow first load** | Free Render spins down after ~15 min idle — first request wakes it (~30–60s) |

---

## Local vs production

| | Local | Render |
|--|--------|--------|
| URL | http://127.0.0.1:5000 | https://your-app.onrender.com |
| DB | Local MySQL | Cloud MySQL env vars |
| Run | `python app.py` | Automatic via gunicorn |

Do **not** commit `.env` or real passwords to GitHub.
Use Razorpay test keys until production readiness, compliance, and live-account approval are confirmed.
