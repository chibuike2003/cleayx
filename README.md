# Clearyx

Financial governance for organisations and their members: dues and levies, fines, donations, Paystack payments with
verifiable receipts, expense ledgers with dual-admin controls, and clearance-gated elections.

## Quick start (local)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # fill in Paystack test keys and Gmail app password as needed
flask --app app run             # migrations run automatically in development
```

Open http://localhost:5000. Create the platform-owner account at `/super/signup` using `SUPER_SETUP_KEY`.

## Tests

```bash
python -m pytest                                        # SQLite
TEST_DATABASE_URL=postgresql://user@localhost/clearyx_test python -m pytest   # PostgreSQL
python -m pyflakes clearyx tests app.py                 # lint
```

CI (`.github/workflows/ci.yml`) runs lint, applies every migration to PostgreSQL, checks the migrations match the
models, and runs the suite on SQLite and PostgreSQL.

## Project layout

```
app.py                     WSGI entry point (gunicorn app:app)
clearyx/
  __init__.py              create_app(): config, extensions, security hooks, blueprints
  config.py                settings read from the environment
  models.py                SQLAlchemy models (Money = exact NUMERIC(12,2) Decimals)
  security.py              sessions, CSRF/origin guard, security headers, helpers
  schema.py                `flask init-db`: migrates empty, legacy and current databases
  observability.py         request IDs, structured logs, optional Sentry
  blueprints/              public, auth, admin, members, payments, super
  services/                paystack, storage, email, audit (hash chain), finance, ratelimit, erasure
migrations/                Alembic migrations (Flask-Migrate)
templates/                 Jinja templates, all extending base.html
assets/, tailwind.config.js  Tailwind source → static/css/app.css (committed)
tests/                     pytest suite
```

## How the important parts work

- **Payments** — the server initialises every Paystack transaction (`/api/payments/initialize`), fixing the amount,
  platform fee (₦300) and settlement subaccount in a `PaymentIntent`. The browser only opens the checkout.
  Verification (browser callback or webhook) checks the transaction against that intent and issues one receipt.
- **Organisations** — organisation-wide data (name, settlement bank, settings) lives in `organizations`; admins and
  memberships reference it by `ref_code`.
- **Dual control** — expenses need a second admin to countersign; deleting a verified expense or a due needs a second
  admin to confirm. Bank-account changes need a co-admin's approval.
- **Audit trail** — each organisation's audit entries are SHA-256 hash-chained; the dashboard warns if the chain is broken.
- **Privacy** — the member directory only lists organisations that opt in and never shows bank details. Members can
  download their data and delete their account (personal data erased, payment records kept anonymised).
  Public clearance pages need a signed link. Proof documents are only visible to that organisation's admins.
- **Sessions** — changing or resetting a password signs out every other device.

## Deployment (Heroku / Render)

1. Provision PostgreSQL and set the environment variables from `.env.example`. `SECRET_KEY` is required.
2. Configure an S3-compatible bucket (`STORAGE_BUCKET` …) — platform disks are wiped on each deploy.
3. Optional: `REDIS_URL` for shared rate limits, `SENTRY_DSN` for error tracking.
4. Migrations: the `Procfile` release phase runs `flask --app app init-db`. On Render, set the pre-deploy command to
   the same. Databases created before migrations existed are upgraded automatically.
5. Paystack webhook URL: `https://<your-domain>/api/webhooks/paystack`.
6. Health check: `GET /healthz`.

## Front-end assets

Compiled CSS and vendor scripts are committed, so deploys need no Node. After changing templates:

```bash
npm install
npm run build        # rebuilds static/css/app.css and static/vendor/*
```
