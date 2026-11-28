import os
import re
import csv
import io
import html as html_lib
import hmac
import hashlib
import secrets
import threading
import time
import traceback
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from urllib.parse import urlparse
from flask import Flask, render_template, request, jsonify, redirect, url_for, session, flash, Response, send_from_directory, abort
from flask_sqlalchemy import SQLAlchemy
from flask_mail import Mail, Message
from sqlalchemy.exc import IntegrityError
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash

try:
    from zoneinfo import ZoneInfo
    APP_TZ = ZoneInfo(os.environ.get('APP_TIMEZONE', 'Africa/Lagos'))
except Exception:  # pragma: no cover - tzdata missing
    APP_TZ = None

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def _env_flag(name, default='false'):
    return (os.environ.get(name, default) or '').strip().lower() in ('true', '1', 'yes', 'on')


IS_PRODUCTION = (
    os.environ.get('FLASK_ENV') == 'production'
    or _env_flag('PRODUCTION')
    or bool(os.environ.get('DYNO') or os.environ.get('RENDER'))
)

app = Flask(__name__)
# Trust one reverse proxy hop (Heroku/Render/Nginx) so request.remote_addr, scheme and host are correct
# and url_for(..., _external=True) builds https:// links in outgoing emails.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

_secret_key = os.environ.get('SECRET_KEY')
if not _secret_key:
    if IS_PRODUCTION:
        raise RuntimeError('SECRET_KEY must be set in production (sessions and signed links depend on it).')
    _secret_key = secrets.token_hex(32)
    print('WARNING: SECRET_KEY not set — using an ephemeral key. Sessions will reset on every restart.')
app.config['SECRET_KEY'] = _secret_key
app.config['MAX_CONTENT_LENGTH'] = int(os.environ.get('MAX_CONTENT_LENGTH', 10 * 1024 * 1024))
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = _env_flag('SESSION_COOKIE_SECURE', 'true' if IS_PRODUCTION else 'false')
app.config['PREFERRED_URL_SCHEME'] = 'https' if IS_PRODUCTION else 'http'

MIN_PASSWORD_LENGTH = 8
SERVICE_FEE = 300.0
INVITE_TTL_DAYS = 7

# Support PostgreSQL URLs (Render/Heroku postgres:// -> postgresql://) or local SQLite
_raw_db_url = os.environ.get('DATABASE_URL', 'sqlite:///aero.db')
if _raw_db_url.startswith('postgres://'):
    _raw_db_url = _raw_db_url.replace('postgres://', 'postgresql://', 1)
app.config['SQLALCHEMY_DATABASE_URI'] = _raw_db_url
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {'pool_pre_ping': True}

# File uploads.
#  - Public images (member photos) live under static/uploads.
#  - Financial proof documents (bank-change evidence, expense receipts, offline-transfer proofs) live in a
#    private folder outside /static and are only served through the authorised /uploads/proof/ route.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'static', 'uploads')
PRIVATE_UPLOAD_FOLDER = os.environ.get('PRIVATE_UPLOAD_FOLDER') or os.path.join(BASE_DIR, 'instance', 'private_uploads')
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'pdf'}
ALLOWED_IMAGE_EXTENSIONS = {'png', 'jpg', 'jpeg'}
PRIVATE_FILE_PREFIXES = ('doc_', 'exp_', 'off_', 'CLX-')
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(PRIVATE_UPLOAD_FOLDER, exist_ok=True)

# Paystack Config
PAYSTACK_SECRET_KEY = os.environ.get('PAYSTACK_SECRET_KEY', '')
PAYSTACK_PUBLIC_KEY = os.environ.get('PAYSTACK_PUBLIC_KEY', '')
app.config['PAYSTACK_PUBLIC_KEY'] = PAYSTACK_PUBLIC_KEY

PAYSTACK_HEADERS = {
    "Authorization": f"Bearer {PAYSTACK_SECRET_KEY}",
    "Content-Type": "application/json"
}

# Mail Config (Gmail App Password — spaces stripped for SMTP)
app.config['MAIL_SERVER'] = os.environ.get('MAIL_SERVER', 'smtp.gmail.com')
app.config['MAIL_PORT'] = int(os.environ.get('MAIL_PORT', 587))
app.config['MAIL_USE_TLS'] = os.environ.get('MAIL_USE_TLS', 'true').lower() in ('true', '1', 'yes')
app.config['MAIL_USE_SSL'] = os.environ.get('MAIL_USE_SSL', 'false').lower() in ('true', '1', 'yes')
app.config['MAIL_USERNAME'] = os.environ.get('ADMIN_EMAIL', '')
_raw_mail_pw = os.environ.get('MAIL_PASSWORD', '')
app.config['MAIL_PASSWORD'] = (_raw_mail_pw or '').replace(' ', '')
app.config['MAIL_DEFAULT_SENDER'] = app.config['MAIL_USERNAME'] or 'noreply@clearyx.com'
ADMIN_RECEIVER_EMAIL = os.environ.get('ADMIN_RECEIVER_EMAIL') or app.config['MAIL_USERNAME']

db = SQLAlchemy(app)
mail = Mail(app)


@app.after_request
def set_security_headers(response):
    """Apply baseline security headers to every response."""
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=(), payment=(self "https://checkout.paystack.com")')
    if request.is_secure:
        response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
    # Authenticated pages and JSON should never be cached by shared proxies.
    if request.path.startswith(('/api/', '/admin', '/dashboard', '/members', '/super', '/uploads/')):
        response.headers.setdefault('Cache-Control', 'no-store')
    return response


# Endpoints that legitimately receive cross-site POSTs (server-to-server callbacks).
_CSRF_EXEMPT_PATHS = {'/api/webhooks/paystack'}


@app.before_request
def enforce_same_origin_for_unsafe_methods():
    """Defence-in-depth CSRF guard: state-changing requests must originate from this site.

    Browsers attach an Origin (or at least a Referer) header to cross-site POST/PUT/DELETE requests,
    so rejecting mismatches blocks forged form/fetch submissions without per-form tokens.
    """
    if request.method in ('GET', 'HEAD', 'OPTIONS') or request.path in _CSRF_EXEMPT_PATHS:
        return None
    source = request.headers.get('Origin') or request.headers.get('Referer')
    if not source:
        return None  # Non-browser clients (curl, tests) — session cookie still required for auth.
    parsed = urlparse(source)
    if parsed.netloc and parsed.netloc != request.host:
        if request.path.startswith('/api/'):
            return jsonify({'error': 'Cross-site request blocked.'}), 403
        abort(403)
    return None


@app.before_request
def block_public_access_to_private_uploads():
    """Legacy proof documents were saved under /static/uploads; never serve them publicly."""
    if request.path.startswith('/static/uploads/'):
        name = os.path.basename(request.path)
        if name.startswith(PRIVATE_FILE_PREFIXES):
            abort(404)
    return None


# -------------------------------------------------------------
# IN-MEMORY RATE LIMITER & CACHE
# -------------------------------------------------------------
_RATE_BUCKETS = {}
_RATE_LOCK = threading.Lock()
_BANK_LIST_CACHE = {'data': None, 'expires_at': 0}


def client_ip():
    """Client IP as resolved by ProxyFix (falls back to loopback outside a request)."""
    try:
        return request.remote_addr or '127.0.0.1'
    except RuntimeError:
        return '127.0.0.1'


def check_rate_limit(key_prefix, max_requests=15, window_seconds=60):
    """Lightweight per-process sliding-window rate limiter per IP + endpoint with bucket pruning."""
    bucket_key = f"{key_prefix}:{client_ip()}"
    now = time.time()

    with _RATE_LOCK:
        if len(_RATE_BUCKETS) > 1000:
            stale_keys = [
                k for k, ts in _RATE_BUCKETS.items()
                if not ts or (now - ts[-1] >= window_seconds)
            ]
            for k in stale_keys:
                _RATE_BUCKETS.pop(k, None)

        timestamps = [t for t in _RATE_BUCKETS.get(bucket_key, []) if now - t < window_seconds]
        if len(timestamps) >= max_requests:
            _RATE_BUCKETS[bucket_key] = timestamps
            return False
        timestamps.append(now)
        _RATE_BUCKETS[bucket_key] = timestamps
        return True


def password_error(password):
    """Return a user-facing error if the password is too weak, else None."""
    if len(password or '') < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    return None


def is_valid_nuban(value):
    return bool(value) and len(value) == 10 and value.isdigit()


def to_int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


_FILE_SIGNATURES = {
    'png': (b'\x89PNG\r\n\x1a\n',),
    'jpg': (b'\xff\xd8\xff',),
    'jpeg': (b'\xff\xd8\xff',),
    'pdf': (b'%PDF',),
}


def save_upload(file_storage, prefix, allowed_exts, private=False):
    """Validate extension + magic bytes, store under a random name, return the stored filename.

    Raises ValueError with a user-facing message on invalid input.
    """
    original = file_storage.filename or ''
    ext = original.rsplit('.', 1)[-1].lower() if '.' in original else ''
    if ext not in allowed_exts:
        raise ValueError(f"Invalid file format. Allowed: {', '.join(sorted(e.upper() for e in allowed_exts))}.")
    head = file_storage.stream.read(8)
    file_storage.stream.seek(0)
    if not any(head.startswith(sig) for sig in _FILE_SIGNATURES.get(ext, ())):
        raise ValueError("The uploaded file content does not match its extension.")
    filename = secure_filename(f"{prefix}_{secrets.token_hex(12)}.{ext}")
    folder = PRIVATE_UPLOAD_FOLDER if private else UPLOAD_FOLDER
    file_storage.save(os.path.join(folder, filename))
    return filename


def remove_upload(filename):
    """Best-effort deletion of a stored upload from either folder."""
    if not filename:
        return
    safe = os.path.basename(filename)
    for folder in (PRIVATE_UPLOAD_FOLDER, UPLOAD_FOLDER):
        path = os.path.join(folder, safe)
        if os.path.isfile(path):
            try:
                os.remove(path)
            except OSError:
                pass


def clearance_signature(ref_code, member_id):
    """Unforgeable token so public clearance pages cannot be enumerated by member ID."""
    msg = f"clearance:{(ref_code or '').upper()}:{int(member_id)}".encode()
    return hmac.new(app.config['SECRET_KEY'].encode(), msg, hashlib.sha256).hexdigest()[:24]


def safe_next_url(target):
    """Only allow same-site relative redirects (prevents open redirects)."""
    if not target or not target.startswith('/') or target.startswith('//') or '\\' in target:
        return None
    return target


def local_now():
    """Current wall-clock time in the platform timezone (naive), for comparing datetime-local inputs."""
    if APP_TZ is None:
        return datetime.utcnow() + timedelta(hours=1)
    return datetime.now(APP_TZ).replace(tzinfo=None)


def parse_local_datetime(value):
    if not value:
        return None
    for fmt in ('%Y-%m-%dT%H:%M', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
    return None


@app.context_processor
def inject_template_helpers():
    return {
        'clearance_signature': clearance_signature,
        'min_password_length': MIN_PASSWORD_LENGTH,
        'service_fee': SERVICE_FEE,
    }


def get_paystack_banks():
    """Fetch and cache Nigerian bank list from Paystack for 1 hour."""
    now = time.time()
    if _BANK_LIST_CACHE['data'] and now < _BANK_LIST_CACHE['expires_at']:
        return _BANK_LIST_CACHE['data']
    if not PAYSTACK_SECRET_KEY:
        return []
    try:
        resp = requests.get('https://api.paystack.co/bank?country=nigeria', headers=PAYSTACK_HEADERS, timeout=10)
        if resp.status_code == 200:
            banks = resp.json().get('data', [])
            _BANK_LIST_CACHE['data'] = banks
            _BANK_LIST_CACHE['expires_at'] = now + 3600
            return banks
    except Exception as e:
        app.logger.error(f"Failed to fetch Paystack banks: {e}")
    return []


def resolve_bank_code(bank_name):
    """Find Paystack bank code matching bank_name."""
    if not bank_name:
        return None
    target = bank_name.strip().lower()
    banks = get_paystack_banks()
    for b in banks:
        if b.get('name', '').lower() == target:
            return b.get('code')
    for b in banks:
        if target in b.get('name', '').lower() or b.get('name', '').lower() in target:
            return b.get('code')
    return None


def create_or_update_paystack_subaccount(org_name, bank_name, account_number, existing_code=None):
    """Create or update a Paystack Subaccount for direct split settlement."""
    if not PAYSTACK_SECRET_KEY:
        return existing_code
    bank_code = resolve_bank_code(bank_name)
    if not bank_code:
        return existing_code
    payload = {
        "business_name": org_name,
        "settlement_bank": bank_code,
        "account_number": account_number,
        "percentage_charge": 0.0,
        "description": f"Clearyx Settlement Subaccount for {org_name}"
    }
    try:
        if existing_code:
            resp = requests.put(
                f"https://api.paystack.co/subaccount/{existing_code}",
                json=payload,
                headers=PAYSTACK_HEADERS,
                timeout=10
            )
        else:
            resp = requests.post(
                "https://api.paystack.co/subaccount",
                json=payload,
                headers=PAYSTACK_HEADERS,
                timeout=10
            )
        if resp.status_code in (200, 201):
            data = resp.json().get('data', {})
            return data.get('subaccount_code') or existing_code
    except Exception as e:
        app.logger.warning(f"Paystack subaccount sync warning: {e}")
    return existing_code


def _build_branded_html_email(subject, body_text):
    """Wrap plain-text email body in a responsive Clearyx dark/emerald HTML template."""
    escaped = html_lib.escape(body_text or '').replace('\n', '<br>')
    safe_subject = html_lib.escape(subject or 'Clearyx Notification')
    return f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"></head>
<body style="margin:0;padding:24px;background-color:#020617;font-family:Inter,-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#e2e8f0;">
  <div style="max-width:560px;margin:0 auto;background-color:#0f172a;border:1px solid #1e293b;border-radius:16px;overflow:hidden;">
    <div style="padding:18px 24px;background-color:#020617;border-bottom:1px solid #1e293b;">
      <span style="display:inline-block;width:28px;height:28px;line-height:28px;text-align:center;border-radius:8px;background-color:rgba(16,185,129,0.2);border:1px solid rgba(16,185,129,0.4);color:#34d399;font-weight:800;margin-right:8px;">C</span>
      <span style="font-weight:800;color:#ffffff;font-size:16px;vertical-align:middle;">Clearyx</span>
    </div>
    <div style="padding:24px;">
      <h2 style="margin:0 0 16px 0;font-size:16px;color:#34d399;font-weight:700;">{safe_subject}</h2>
      <div style="font-size:13px;line-height:1.65;color:#cbd5e1;font-family:'JetBrains Mono',ui-monospace,monospace;">{escaped}</div>
    </div>
    <div style="padding:14px 24px;background-color:#020617;border-top:1px solid #1e293b;font-size:11px;color:#64748b;text-align:center;">
      © 2026 Clearyx Financial Governance Platform · Automated Executive Notification
    </div>
  </div>
</body>
</html>"""


def send_email_safe(msg, async_send=True):
    """Send email synchronously or asynchronously in a background thread with HTML branding."""
    if not getattr(msg, 'html', None) and getattr(msg, 'body', None):
        msg.html = _build_branded_html_email(getattr(msg, 'subject', ''), msg.body)

    if async_send:
        def _worker(app_obj, message_obj):
            with app_obj.app_context():
                try:
                    mail.send(message_obj)
                except Exception as exc:
                    tb = traceback.format_exc()
                    app_obj.logger.error(f"ASYNC EMAIL FAILED: {exc}\n{tb}")
        t = threading.Thread(target=_worker, args=(app, msg), daemon=True)
        t.start()
        return True, None

    try:
        mail.send(msg)
        return True, None
    except Exception as e:
        tb = traceback.format_exc()
        app.logger.error(f"EMAIL FAILED: {e}\n{tb}")
        return False, str(e)


def generate_reference_code():
    while True:
        code = f"CLX-{secrets.token_hex(3).upper()}"
        if not OrgRep.query.filter_by(ref_code=code).first():
            return code


# -------------------------------------------------------------
# DATABASE MODELS
# -------------------------------------------------------------
class OrgRep(db.Model):
    __tablename__ = 'orgrep'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    org_name = db.Column(db.String(150), nullable=False)
    org_type = db.Column(db.String(100), nullable=False)
    position_held = db.Column(db.String(100), nullable=True)
    bank_name = db.Column(db.String(100), nullable=False)
    account_number = db.Column(db.String(20), nullable=False)
    account_name = db.Column(db.String(120), nullable=False)
    subaccount_code = db.Column(db.String(64), nullable=True)
    phone_number = db.Column(db.String(20), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    is_primary = db.Column(db.Boolean, default=False)
    is_active = db.Column(db.Boolean, default=True)
    require_member_approval = db.Column(db.Boolean, default=False)
    share_financials_with_members = db.Column(db.Boolean, default=False)


class AdminInvite(db.Model):
    __tablename__ = 'admin_invites'

    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.String(64), unique=True, nullable=False)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    org_name = db.Column(db.String(150), nullable=False)
    org_type = db.Column(db.String(100), nullable=False)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), nullable=False)
    phone_number = db.Column(db.String(20), nullable=False)
    position_held = db.Column(db.String(100), nullable=False)
    bank_name = db.Column(db.String(100), nullable=False)
    account_number = db.Column(db.String(20), nullable=False)
    account_name = db.Column(db.String(120), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    is_used = db.Column(db.Boolean, default=False)


class AccountChangeRequest(db.Model):
    __tablename__ = 'account_change_requests'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    requested_by_id = db.Column(db.Integer, db.ForeignKey('orgrep.id'), nullable=False)
    purpose_of_change = db.Column(db.Text, nullable=False)
    document_filename = db.Column(db.String(255), nullable=False)

    new_bank_name = db.Column(db.String(100), nullable=False)
    new_account_number = db.Column(db.String(20), nullable=False)
    new_account_name = db.Column(db.String(120), nullable=False)

    status = db.Column(db.String(20), default='PENDING')  # PENDING, APPROVED, REJECTED
    approved_by_id = db.Column(db.Integer, db.ForeignKey('orgrep.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    requested_by = db.relationship('OrgRep', foreign_keys=[requested_by_id])
    approved_by = db.relationship('OrgRep', foreign_keys=[approved_by_id])


class Expense(db.Model):
    """Organization expenditures / outflows logged by executives with dual-admin verification."""
    __tablename__ = 'expenses'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    recorded_by_id = db.Column(db.Integer, db.ForeignKey('orgrep.id'), nullable=False)
    approved_by_id = db.Column(db.Integer, db.ForeignKey('orgrep.id'), nullable=True)
    title = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(80), default='General')
    description = db.Column(db.Text, nullable=True)
    amount = db.Column(db.Float, nullable=False)
    document_filename = db.Column(db.String(255), nullable=True)
    status = db.Column(db.String(30), default='VERIFIED')  # VERIFIED, PENDING_APPROVAL
    spent_at = db.Column(db.DateTime, default=datetime.utcnow)

    recorded_by = db.relationship('OrgRep', foreign_keys=[recorded_by_id])
    approved_by = db.relationship('OrgRep', foreign_keys=[approved_by_id])


class Member(db.Model):
    __tablename__ = 'members'

    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    phone_number = db.Column(db.String(20), unique=True, nullable=False)
    local_government = db.Column(db.String(120), nullable=False)
    state_of_origin = db.Column(db.String(120), nullable=False)
    residential_address = db.Column(db.Text, nullable=False)
    picture_filename = db.Column(db.String(255), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    memberships = db.relationship('Membership', back_populates='member', lazy=True)


class Membership(db.Model):
    """A member belonging to an organization (via org ref_code)."""
    __tablename__ = 'memberships'

    id = db.Column(db.Integer, primary_key=True)
    member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    org_name = db.Column(db.String(150), nullable=False)
    org_type = db.Column(db.String(100), nullable=False)
    joined_at = db.Column(db.DateTime, default=datetime.utcnow)
    status = db.Column(db.String(20), default='ACTIVE')
    member_tier = db.Column(db.String(60), default='Full Member')
    org_role_title = db.Column(db.String(100), nullable=True)

    member = db.relationship('Member', back_populates='memberships')

    __table_args__ = (
        db.UniqueConstraint('member_id', 'ref_code', name='uq_member_org'),
    )


class Due(db.Model):
    """General dues/levies for an entire organization or specific tier, with optional installments."""
    __tablename__ = 'dues'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text, nullable=False)
    message = db.Column(db.Text, nullable=True)  # Optional announcement/note
    due_date = db.Column(db.String(30), nullable=True)  # Optional YYYY-MM-DD deadline
    amount = db.Column(db.Numeric(10, 2), nullable=False)
    allow_installments = db.Column(db.Boolean, default=False)
    min_installment_pct = db.Column(db.Integer, default=50)
    target_tier = db.Column(db.String(60), default='ALL')
    auto_fine_amount = db.Column(db.Float, default=0.0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    payments = db.relationship('Payment', backref='due', lazy=True)


class Fine(db.Model):
    """Specific fines targeted at one or more members."""
    __tablename__ = 'fines'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)
    title = db.Column(db.String(150), nullable=False)
    reason = db.Column(db.Text, nullable=False)
    amount = db.Column(db.Float, nullable=False)
    status = db.Column(db.String(20), default='UNPAID')  # UNPAID, PAID
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    member = db.relationship('Member', backref='fines')
    payment = db.relationship('Payment', backref='fine', uselist=False)


class Donation(db.Model):
    """Freewill donations made by members to an organization."""
    __tablename__ = 'donations'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)
    member_name = db.Column(db.String(120), nullable=False)
    member_email = db.Column(db.String(120), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    note = db.Column(db.Text, nullable=True)
    acknowledged = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    member = db.relationship('Member', backref='donations')
    payment = db.relationship('Payment', backref='donation', uselist=False)


class Payment(db.Model):
    """Tracked payments with Paystack subaccount split & unique verification ID."""
    __tablename__ = 'payments'

    id = db.Column(db.Integer, primary_key=True)
    receipt_id = db.Column(db.String(30), unique=True, nullable=False)  # e.g. CLX-REC-8F3A19
    paystack_ref = db.Column(db.String(100), unique=True, nullable=False)

    ref_code = db.Column(db.String(20), nullable=False, index=True)
    member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)

    due_id = db.Column(db.Integer, db.ForeignKey('dues.id'), nullable=True)
    fine_id = db.Column(db.Integer, db.ForeignKey('fines.id'), nullable=True)
    donation_id = db.Column(db.Integer, db.ForeignKey('donations.id'), nullable=True)

    amount_paid = db.Column(db.Float, nullable=False)  # Dues/Fine/Donation amount
    service_fee = db.Column(db.Float, default=300.0)   # N300 Clearyx fee
    total_amount = db.Column(db.Float, nullable=False)

    status = db.Column(db.String(20), default='SUCCESS')
    paid_at = db.Column(db.DateTime, default=datetime.utcnow)

    member = db.relationship('Member', backref='payments')


class SupportMessage(db.Model):
    """Member → admin support / contact messages."""
    __tablename__ = 'support_messages'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)   # organisation
    member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)
    member_name = db.Column(db.String(120), nullable=False)
    member_email = db.Column(db.String(120), nullable=False)
    subject = db.Column(db.String(200), nullable=False)
    message = db.Column(db.Text, nullable=False)
    admin_reply = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(20), default='PENDING')  # PENDING / RESOLVED
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    resolved_at = db.Column(db.DateTime, nullable=True)

    member = db.relationship('Member', backref='support_messages')


class PasswordResetToken(db.Model):
    """One-time password reset tokens for members or org admins."""
    __tablename__ = 'password_reset_tokens'

    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.String(64), unique=True, nullable=False, index=True)
    user_type = db.Column(db.String(20), nullable=False)  # 'member' | 'admin'
    user_id = db.Column(db.Integer, nullable=False)
    email = db.Column(db.String(120), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    expires_at = db.Column(db.DateTime, nullable=False)
    is_used = db.Column(db.Boolean, default=False)


class SuperAdmin(db.Model):
    """Platform owner — sole operator of Clearyx."""
    __tablename__ = 'super_admins'

    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_login = db.Column(db.DateTime, nullable=True)


class Election(db.Model):
    """Organizational elections with optional ₦0.00 financial clearance gating and secret ballot mode."""
    __tablename__ = 'elections'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text, nullable=True)
    require_financial_clearance = db.Column(db.Boolean, default=True)
    hide_live_results = db.Column(db.Boolean, default=False)
    starts_at = db.Column(db.String(40), nullable=True)
    ends_at = db.Column(db.String(40), nullable=True)
    status = db.Column(db.String(20), default='ACTIVE')  # ACTIVE, CLOSED
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    candidates = db.relationship('ElectionCandidate', backref='election', cascade='all, delete-orphan', lazy=True)
    votes = db.relationship('ElectionVote', backref='election', cascade='all, delete-orphan', lazy=True)


class ElectionCandidate(db.Model):
    """Candidate running for a specific position in an Election."""
    __tablename__ = 'election_candidates'

    id = db.Column(db.Integer, primary_key=True)
    election_id = db.Column(db.Integer, db.ForeignKey('elections.id'), nullable=False, index=True)
    position = db.Column(db.String(120), nullable=False)
    full_name = db.Column(db.String(120), nullable=False)
    manifesto = db.Column(db.Text, nullable=True)
    photo_filename = db.Column(db.String(255), nullable=True)


class ElectionVote(db.Model):
    """Tamper-evident single vote per member per position in an Election."""
    __tablename__ = 'election_votes'

    id = db.Column(db.Integer, primary_key=True)
    election_id = db.Column(db.Integer, db.ForeignKey('elections.id'), nullable=False, index=True)
    candidate_id = db.Column(db.Integer, db.ForeignKey('election_candidates.id'), nullable=False)
    position = db.Column(db.String(120), nullable=False)
    member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)
    voted_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('election_id', 'position', 'member_id', name='uq_election_position_member'),
    )


class OfflinePaymentRequest(db.Model):
    """Manual bank-transfer payment reconciliation requiring co-admin approval."""
    __tablename__ = 'offline_payment_requests'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)
    due_id = db.Column(db.Integer, db.ForeignKey('dues.id'), nullable=True)
    fine_id = db.Column(db.Integer, db.ForeignKey('fines.id'), nullable=True)
    amount = db.Column(db.Float, nullable=False)
    bank_ref = db.Column(db.String(100), nullable=False)
    proof_filename = db.Column(db.String(255), nullable=True)
    recorded_by_id = db.Column(db.Integer, db.ForeignKey('orgrep.id'), nullable=False)
    approved_by_id = db.Column(db.Integer, db.ForeignKey('orgrep.id'), nullable=True)
    status = db.Column(db.String(20), default='PENDING')  # PENDING, APPROVED, REJECTED
    receipt_id = db.Column(db.String(30), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    member = db.relationship('Member', foreign_keys=[member_id])
    due = db.relationship('Due', foreign_keys=[due_id])
    fine = db.relationship('Fine', foreign_keys=[fine_id])
    recorded_by = db.relationship('OrgRep', foreign_keys=[recorded_by_id])
    approved_by = db.relationship('OrgRep', foreign_keys=[approved_by_id])


class AuditLog(db.Model):
    """Immutable executive audit trail for sensitive organization governance actions."""
    __tablename__ = 'audit_logs'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    actor_name = db.Column(db.String(120), nullable=False)
    actor_role = db.Column(db.String(100), nullable=True)
    action = db.Column(db.String(120), nullable=False)
    details = db.Column(db.Text, nullable=True)
    ip_address = db.Column(db.String(64), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


def log_audit(ref_code, actor_name, actor_role, action, details=''):
    """Record an executive audit trail event."""
    try:
        entry = AuditLog(
            ref_code=ref_code,
            actor_name=actor_name,
            actor_role=actor_role or 'Admin',
            action=action,
            details=details,
            ip_address=client_ip()
        )
        db.session.add(entry)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        app.logger.warning(f"Audit log write warning: {e}")


def audit(rep, action, details=''):
    """Shorthand for logging an action performed by an org admin."""
    log_audit(rep.ref_code, rep.full_name, rep.position_held, action, details)


# Additive, idempotent schema upgrades for databases created by earlier versions.
# (table, column, DDL type/default) — portable across SQLite and PostgreSQL.
_ADDITIVE_COLUMNS = (
    ('orgrep', 'is_active', 'BOOLEAN DEFAULT TRUE'),
    ('orgrep', 'subaccount_code', 'VARCHAR(64)'),
    ('orgrep', 'require_member_approval', 'BOOLEAN DEFAULT FALSE'),
    ('orgrep', 'share_financials_with_members', 'BOOLEAN DEFAULT FALSE'),
    ('expenses', 'approved_by_id', 'INTEGER REFERENCES orgrep(id)'),
    ('expenses', 'status', "VARCHAR(30) DEFAULT 'VERIFIED'"),
    ('members', 'is_active', 'BOOLEAN DEFAULT TRUE'),
    ('memberships', 'member_tier', "VARCHAR(60) DEFAULT 'Full Member'"),
    ('memberships', 'org_role_title', 'VARCHAR(100)'),
    ('dues', 'due_date', 'VARCHAR(30)'),
    ('dues', 'allow_installments', 'BOOLEAN DEFAULT FALSE'),
    ('dues', 'min_installment_pct', 'INTEGER DEFAULT 50'),
    ('dues', 'target_tier', "VARCHAR(60) DEFAULT 'ALL'"),
    ('dues', 'auto_fine_amount', 'FLOAT DEFAULT 0.0'),
    ('payments', 'donation_id', 'INTEGER REFERENCES donations(id)'),
    ('support_messages', 'admin_reply', 'TEXT'),
    ('elections', 'hide_live_results', 'BOOLEAN DEFAULT FALSE'),
    ('elections', 'starts_at', 'VARCHAR(40)'),
    ('elections', 'ends_at', 'VARCHAR(40)'),
    ('election_candidates', 'photo_filename', 'VARCHAR(255)'),
)


def ensure_schema():
    """Create tables and add any missing columns. Each ALTER runs in its own transaction so one
    failure cannot poison the rest (PostgreSQL aborts the whole transaction on error)."""
    db.create_all()
    inspector = db.inspect(db.engine)
    existing_tables = set(inspector.get_table_names())
    for table, column, ddl in _ADDITIVE_COLUMNS:
        if table not in existing_tables:
            continue
        current = {c['name'] for c in inspector.get_columns(table)}
        if column in current:
            continue
        try:
            with db.engine.begin() as conn:
                conn.execute(db.text(f'ALTER TABLE {table} ADD COLUMN {column} {ddl}'))
        except Exception as exc:
            app.logger.warning(f"Schema upgrade skipped for {table}.{column}: {exc}")


with app.app_context():
    ensure_schema()


# -------------------------------------------------------------
# AUTHENTICATION & DASHBOARD HELPERS
# -------------------------------------------------------------
def get_active_rep():
    """Return active logged-in OrgRep or None (clears session if missing/inactive)."""
    rep_id = session.get('rep_id') or session.get('admin_id')
    if not rep_id:
        return None
    rep = db.session.get(OrgRep, rep_id)
    if not rep or rep.is_active is False:
        session.pop('rep_id', None)
        session.pop('admin_id', None)
        return None
    return rep


def get_active_member():
    """Return active logged-in Member or None (clears session if missing/inactive)."""
    member_id = session.get('member_id')
    if not member_id:
        return None
    member = db.session.get(Member, member_id)
    if not member or member.is_active is False:
        session.pop('member_id', None)
        return None
    return member


def get_dashboard_data(rep_id):
    rep = db.session.get(OrgRep, rep_id)
    if not rep or rep.is_active is False:
        return None, None, None, None
    co_admins = OrgRep.query.filter_by(ref_code=rep.ref_code).order_by(OrgRep.id).all()
    pending_invites = AdminInvite.query.filter_by(ref_code=rep.ref_code, is_used=False).all()
    pending_account_request = AccountChangeRequest.query.filter_by(
        ref_code=rep.ref_code,
        status='PENDING'
    ).first()
    return rep, co_admins, pending_invites, pending_account_request


def build_org_analytics(ref_code):
    """Build real analytics data from organization payments (inflow) and expenses (outflow)."""
    now = datetime.utcnow()
    payments = Payment.query.filter_by(ref_code=ref_code, status='SUCCESS').all()
    expenses = Expense.query.filter_by(ref_code=ref_code).all()

    total_collected = sum(float(p.amount_paid or 0) for p in payments)
    total_expenses = sum(float(e.amount or 0) for e in expenses)

    # Weekly (Mon..Sun of current week)
    start_of_week = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    weekly_labels = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
    weekly_inflow = [0.0] * 7
    weekly_outflow = [0.0] * 7
    for p in payments:
        if p.paid_at and p.paid_at >= start_of_week:
            idx = p.paid_at.weekday()
            if 0 <= idx < 7:
                weekly_inflow[idx] += float(p.amount_paid or 0)
    for e in expenses:
        if e.spent_at and e.spent_at >= start_of_week:
            idx = e.spent_at.weekday()
            if 0 <= idx < 7:
                weekly_outflow[idx] += float(e.amount or 0)

    # Monthly (Week 1..4 of current month)
    monthly_labels = ['Week 1', 'Week 2', 'Week 3', 'Week 4']
    monthly_inflow = [0.0] * 4
    monthly_outflow = [0.0] * 4
    for p in payments:
        if p.paid_at and p.paid_at.year == now.year and p.paid_at.month == now.month:
            wk = min((p.paid_at.day - 1) // 7, 3)
            monthly_inflow[wk] += float(p.amount_paid or 0)
    for e in expenses:
        if e.spent_at and e.spent_at.year == now.year and e.spent_at.month == now.month:
            wk = min((e.spent_at.day - 1) // 7, 3)
            monthly_outflow[wk] += float(e.amount or 0)

    # Quarterly (Q1..Q4 of current year)
    quarterly_labels = ['Q1 (Jan-Mar)', 'Q2 (Apr-Jun)', 'Q3 (Jul-Sep)', 'Q4 (Oct-Dec)']
    quarterly_inflow = [0.0] * 4
    quarterly_outflow = [0.0] * 4
    for p in payments:
        if p.paid_at and p.paid_at.year == now.year:
            q = (p.paid_at.month - 1) // 3
            quarterly_inflow[q] += float(p.amount_paid or 0)
    for e in expenses:
        if e.spent_at and e.spent_at.year == now.year:
            q = (e.spent_at.month - 1) // 3
            quarterly_outflow[q] += float(e.amount or 0)

    # Half-Yearly (H1, H2 of current year)
    half_labels = ['H1 (Jan - Jun)', 'H2 (Jul - Dec)']
    half_inflow = [
        quarterly_inflow[0] + quarterly_inflow[1],
        quarterly_inflow[2] + quarterly_inflow[3],
    ]
    half_outflow = [
        quarterly_outflow[0] + quarterly_outflow[1],
        quarterly_outflow[2] + quarterly_outflow[3],
    ]

    # Yearly (last 4 years)
    years = [now.year - 3, now.year - 2, now.year - 1, now.year]
    yearly_labels = [str(y) for y in years]
    yearly_inflow = [0.0] * 4
    yearly_outflow = [0.0] * 4
    for p in payments:
        if p.paid_at and p.paid_at.year in years:
            yearly_inflow[years.index(p.paid_at.year)] += float(p.amount_paid or 0)
    for e in expenses:
        if e.spent_at and e.spent_at.year in years:
            yearly_outflow[years.index(e.spent_at.year)] += float(e.amount or 0)

    analytics_data = {
        'weekly': {
            'labels': weekly_labels,
            'inflow': weekly_inflow,
            'outflow': weekly_outflow
        },
        'monthly': {
            'labels': monthly_labels,
            'inflow': monthly_inflow,
            'outflow': monthly_outflow
        },
        'quarterly': {
            'labels': quarterly_labels,
            'inflow': quarterly_inflow,
            'outflow': quarterly_outflow
        },
        'halfYearly': {
            'labels': half_labels,
            'inflow': half_inflow,
            'outflow': half_outflow
        },
        'yearly': {
            'labels': yearly_labels,
            'inflow': yearly_inflow,
            'outflow': yearly_outflow
        }
    }
    return total_collected, total_expenses, analytics_data


def org_count_maps():
    """Admin and active-member counts per org ref_code in two grouped queries (avoids N+1)."""
    admin_counts = dict(
        db.session.query(OrgRep.ref_code, db.func.count(OrgRep.id)).group_by(OrgRep.ref_code).all()
    )
    member_counts = dict(
        db.session.query(Membership.ref_code, db.func.count(Membership.id))
        .filter(Membership.status == 'ACTIVE')
        .group_by(Membership.ref_code).all()
    )
    return admin_counts, member_counts


def get_payment_item_title(payment):
    if payment.due:
        return f"Due: {payment.due.title}"
    if payment.fine:
        return f"Fine: {payment.fine.title}"
    if payment.donation:
        return f"Freewill Donation ({payment.donation.note or 'General'})"
    return "Organization Payment"


# -------------------------------------------------------------
# PUBLIC ROUTES & BANK LOOKUP APIS
# -------------------------------------------------------------
@app.route('/')
def home():
    if get_active_rep():
        return redirect(url_for('dashboard'))
    return render_template('index.html')


@app.route('/verify/<receipt_id>')
def public_verify_receipt(receipt_id):
    """Publicly scannable/shareable receipt verification page."""
    clean_id = (receipt_id or '').strip().upper()
    payment = Payment.query.filter_by(receipt_id=clean_id).first()
    org = OrgRep.query.filter_by(ref_code=payment.ref_code).first() if payment else None
    item_title = get_payment_item_title(payment) if payment else None
    return render_template(
        'verify_receipt.html',
        receipt_id=clean_id,
        payment=payment,
        org=org,
        item_title=item_title
    )


@app.route('/verify/clearance/<ref_code>/<int:member_id>')
def public_verify_clearance(ref_code, member_id):
    """Publicly scannable Member Digital ID & Financial Clearance verification page.

    Requires a signed `sig` so the registry cannot be enumerated by walking member IDs."""
    clean_ref = (ref_code or '').strip().upper()
    sig = (request.args.get('sig') or '').strip()
    signature_ok = bool(sig) and hmac.compare_digest(sig, clearance_signature(clean_ref, member_id))

    org = member = membership = owed = None
    if signature_ok:
        org = OrgRep.query.filter_by(ref_code=clean_ref).first()
        member = db.session.get(Member, member_id)
        if org and member:
            membership = Membership.query.filter_by(member_id=member_id, ref_code=clean_ref, status='ACTIVE').first()
        owed = compute_member_org_debt(member_id, clean_ref) if membership else None
    is_cleared = (owed is not None and owed <= 0.01)
    return render_template(
        'verify_receipt.html',
        receipt_id=f"CLR-{clean_ref}-{member_id}",
        payment=None,
        org=org,
        clearance_mode=True,
        member=member,
        membership=membership,
        total_owed=owed,
        is_cleared=is_cleared
    )


def _proof_document_ref_code(safe_name):
    """Return the organisation ref_code that owns a proof document, or None if unknown."""
    rec = AccountChangeRequest.query.filter_by(document_filename=safe_name).first()
    if rec:
        return rec.ref_code
    rec = Expense.query.filter_by(document_filename=safe_name).first()
    if rec:
        return rec.ref_code
    rec = OfflinePaymentRequest.query.filter_by(proof_filename=safe_name).first()
    if rec:
        return rec.ref_code
    return None


@app.route('/uploads/proof/<path:filename>')
def serve_protected_proof(filename):
    """Financial proof documents — visible only to that organisation's admins or the platform owner."""
    rep = get_active_rep()
    super_admin = require_super_admin()
    if not (rep or super_admin):
        return jsonify({"error": "Authentication required to view proof documents"}), 401

    safe_name = os.path.basename(filename)
    owner_ref = _proof_document_ref_code(safe_name)
    if owner_ref is None or (not super_admin and owner_ref != rep.ref_code):
        abort(404)

    for folder in (PRIVATE_UPLOAD_FOLDER, UPLOAD_FOLDER):  # UPLOAD_FOLDER = legacy location
        if os.path.isfile(os.path.join(folder, safe_name)):
            return send_from_directory(folder, safe_name)
    abort(404)


@app.route('/api/lookup-bank', methods=['GET'])
def lookup_bank():
    if not check_rate_limit('lookup_bank', max_requests=20, window_seconds=60):
        return jsonify({"matched_banks": [], "error": "Rate limit exceeded. Try again in a moment."}), 429

    acc_no = (request.args.get('account_number') or '').strip()
    if len(acc_no) != 10 or not acc_no.isdigit():
        return jsonify({"matched_banks": []}), 400

    if not PAYSTACK_SECRET_KEY:
        return jsonify({"matched_banks": [], "warning": "PAYSTACK_SECRET_KEY not configured"}), 200

    try:
        banks = get_paystack_banks()
        if not banks:
            return jsonify({"matched_banks": []}), 500

        top_bank_codes = ['058', '044', '011', '057', '033', '032', '214', '035', '50515', '50211']
        candidate_banks = [b for b in banks if b.get('code') in top_bank_codes]
        matched_results = []

        def _resolve_single_bank(bank):
            try:
                res = requests.get(
                    "https://api.paystack.co/bank/resolve",
                    params={"account_number": acc_no, "bank_code": bank['code']},
                    headers=PAYSTACK_HEADERS,
                    timeout=5,
                )
                if res.status_code == 200 and res.json().get('status'):
                    return {
                        "bank_code": bank['code'],
                        "bank_name": bank['name'],
                        "account_name": res.json()['data']['account_name']
                    }
            except Exception:
                pass
            return None

        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = [executor.submit(_resolve_single_bank, b) for b in candidate_banks]
            for fut in as_completed(futures):
                result = fut.result()
                if result:
                    matched_results.append(result)

        return jsonify({"matched_banks": matched_results})
    except Exception as e:
        app.logger.error(f"Paystack verification error: {e}")
        return jsonify({"matched_banks": []}), 500


@app.route('/api/lookup-custom-bank', methods=['GET'])
def lookup_custom_bank():
    if not check_rate_limit('lookup_custom_bank', max_requests=25, window_seconds=60):
        return jsonify({"error": "Rate limit exceeded. Try again in a moment."}), 429

    acc_no = (request.args.get('account_number') or '').strip()
    bank_name = (request.args.get('bank_name') or '').strip().lower()

    if not bank_name or not is_valid_nuban(acc_no):
        return jsonify({"error": "A 10-digit account number and bank name are required."}), 400

    if not PAYSTACK_SECRET_KEY:
        return jsonify({"error": "Paystack API key not configured; enter account name manually"}), 400

    try:
        target_bank_code = resolve_bank_code(bank_name)
        if not target_bank_code:
            return jsonify({"error": "No bank matching that name was found."}), 404

        res = requests.get(
            "https://api.paystack.co/bank/resolve",
            params={"account_number": acc_no, "bank_code": target_bank_code},
            headers=PAYSTACK_HEADERS,
            timeout=8,
        )
        res_data = res.json()

        if res.status_code == 200 and res_data.get('status'):
            return jsonify({"account_name": res_data['data']['account_name']})
        else:
            app.logger.warning(f"Paystack Resolve Failed: {res_data}")
            return jsonify({"error": res_data.get('message', 'Account number could not be resolved with this bank')}), 400

    except Exception as e:
        app.logger.error(f"Paystack custom verification error: {e}")
        return jsonify({"error": "Server error processing lookup"}), 500


@app.route('/api/election/<int:election_id>/results', methods=['GET'])
def get_election_results(election_id):
    election = db.session.get(Election, election_id)
    if not election:
        return jsonify({"error": "Election not found"}), 404

    rep = get_active_rep()
    member = get_active_member()
    super_admin = require_super_admin()

    is_executive = bool(super_admin) or bool(rep and rep.ref_code == election.ref_code)
    is_member = bool(
        member and Membership.query.filter_by(member_id=member.id, ref_code=election.ref_code, status='ACTIVE').first()
    )
    if not (is_executive or is_member):
        return jsonify({"error": "Unauthorized"}), 401

    # Secret-ballot mode: members only see tallies once the election is closed.
    sealed = bool(election.hide_live_results) and election.status == 'ACTIVE' and not is_executive

    vote_counts = dict(
        db.session.query(ElectionVote.candidate_id, db.func.count(ElectionVote.id))
        .filter_by(election_id=election.id)
        .group_by(ElectionVote.candidate_id)
        .all()
    )
    results = []
    for cand in election.candidates:
        results.append({
            "candidate_id": cand.id,
            "position": cand.position,
            "full_name": cand.full_name,
            "manifesto": cand.manifesto,
            "votes": None if sealed else vote_counts.get(cand.id, 0)
        })
    return jsonify({
        "election_id": election.id,
        "title": election.title,
        "status": election.status,
        "require_financial_clearance": election.require_financial_clearance,
        "results_sealed": sealed,
        "total_votes": None if sealed else sum(vote_counts.values()),
        "results": results
    }), 200


@app.route('/api/register', methods=['POST'])
def register_org_rep():
    if not check_rate_limit('register_org', max_requests=10, window_seconds=60):
        return jsonify({"error": "Too many registration attempts. Please wait a minute."}), 429

    data = request.get_json() or {}

    full_name = (data.get('full_name') or '').strip()
    email = (data.get('email') or '').strip().lower()
    org_name = (data.get('org_name') or '').strip()
    org_type = (data.get('org_type') or '').strip()
    position_held = (data.get('position_held') or '').strip()
    bank_name = (data.get('bank_name') or '').strip()
    account_number = (data.get('account_number') or '').strip()
    account_name = (data.get('account_name') or '').strip()
    phone_number = (data.get('phone_number') or '').strip()
    password = data.get('password') or ''

    if not all([full_name, email, org_name, org_type, position_held,
                bank_name, account_number, account_name, phone_number, password]):
        return jsonify({"error": "All organization, representative, and settlement bank fields are required."}), 400

    pw_err = password_error(password)
    if pw_err:
        return jsonify({"error": pw_err}), 400

    if not is_valid_nuban(account_number):
        return jsonify({"error": "Account number must be a valid 10-digit NUBAN."}), 400

    if '@' not in email or len(email) > 120:
        return jsonify({"error": "Enter a valid email address."}), 400

    if OrgRep.query.filter(db.func.lower(OrgRep.email) == email).first():
        return jsonify({"error": "Email is already registered."}), 400

    ref_code = generate_reference_code()
    hashed_pw = generate_password_hash(password)
    subaccount_code = create_or_update_paystack_subaccount(org_name, bank_name, account_number)

    new_rep = OrgRep(
        ref_code=ref_code,
        full_name=full_name,
        email=email,
        org_name=org_name,
        org_type=org_type,
        position_held=position_held,
        bank_name=bank_name,
        account_number=account_number,
        account_name=account_name,
        subaccount_code=subaccount_code,
        phone_number=phone_number,
        password_hash=hashed_pw,
        is_primary=True,
        is_active=True
    )

    db.session.add(new_rep)
    db.session.commit()

    session['rep_id'] = new_rep.id
    dashboard_url = url_for('dashboard', _external=True)

    creator_msg = Message(
        subject=f"Welcome to Clearyx — {new_rep.org_name} Dashboard Created!",
        sender=app.config['MAIL_USERNAME'],
        recipients=[new_rep.email]
    )
    creator_msg.body = f"""Hello {new_rep.full_name},

Congratulations! Your organization dashboard for "{new_rep.org_name}" has been successfully created on Clearyx.

--- YOUR DASHBOARD DETAILS ---
Organization Reference Code: {ref_code}
Position Registered: {new_rep.position_held}
Organization Type: {new_rep.org_type}

--- VERIFIED SETTLEMENT BANK ACCOUNT ---
Bank Name: {new_rep.bank_name}
Account Number: {new_rep.account_number}
Account Name: {new_rep.account_name}

--- ACCESS YOUR DASHBOARD ---
You can access your organizational dashboard anytime at:
{dashboard_url}

You can use your Reference Code ({ref_code}) to invite other executives/admins from your organization settings page.

Thank you for choosing Clearyx!
The Clearyx Team
"""
    send_email_safe(creator_msg)

    admin_msg = Message(
        subject=f"[NEW ORG REGISTRATION] {new_rep.org_name} ({ref_code})",
        sender=app.config['MAIL_USERNAME'],
        recipients=[ADMIN_RECEIVER_EMAIL]
    )
    admin_msg.body = f"""A new organization dashboard has been created on Clearyx!

Creator Full Name: {new_rep.full_name}
Creator Email: {new_rep.email}
Phone Number: {new_rep.phone_number}
Position Held: {new_rep.position_held}

Organization Name: {new_rep.org_name}
Organization Type: {new_rep.org_type}
Reference Code: {ref_code}

Settlement Details:
Bank: {new_rep.bank_name}
Account Number: {new_rep.account_number}
Account Name: {new_rep.account_name}
"""
    send_email_safe(admin_msg)

    return jsonify({
        "message": "Organization created successfully! Welcome to Clearyx.",
        "ref_code": ref_code,
        "redirect": "/dashboard",
        "email_sent": True,
    }), 201


@app.route('/api/invite-admin', methods=['POST'])
def invite_admin():
    current_admin = get_active_rep()
    if not current_admin:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json() or {}

    full_name = (data.get('full_name') or '').strip()
    email = (data.get('email') or '').strip().lower()
    phone_number = (data.get('phone_number') or '').strip()
    position_held = (data.get('position_held') or '').strip()

    if not all([full_name, email, phone_number, position_held]):
        return jsonify({"error": "All fields are required"}), 400

    if '@' not in email:
        return jsonify({"error": "Enter a valid email address"}), 400

    if OrgRep.query.filter(db.func.lower(OrgRep.email) == email).first():
        return jsonify({"error": "An admin with this email already exists"}), 400

    if AdminInvite.query.filter_by(email=email, ref_code=current_admin.ref_code, is_used=False).first():
        return jsonify({"error": "A pending invitation already exists for this email"}), 400

    token = secrets.token_urlsafe(32)

    invite = AdminInvite(
        token=token,
        ref_code=current_admin.ref_code,
        org_name=current_admin.org_name,
        org_type=current_admin.org_type,
        full_name=full_name,
        email=email,
        phone_number=phone_number,
        position_held=position_held,
        bank_name=current_admin.bank_name,
        account_number=current_admin.account_number,
        account_name=current_admin.account_name
    )

    db.session.add(invite)
    db.session.commit()

    invite_url = url_for('accept_invite', token=token, _external=True)

    msg = Message(
        subject=f"Admin Invitation: Access Dashboard for {current_admin.org_name}",
        sender=app.config['MAIL_USERNAME'],
        recipients=[email]
    )
    msg.body = f"""Hello {full_name},

You have been invited by {current_admin.full_name} ({current_admin.position_held}) to join as an Admin for {current_admin.org_name} on Clearyx.

Position Assigned: {position_held}
Organization Reference Code: {current_admin.ref_code}

Click the link below to set up your password and access your executive dashboard:
{invite_url}

This invitation link expires in {INVITE_TTL_DAYS} days.

If you did not expect this invite, please ignore this email.
"""
    send_email_safe(msg)
    audit(current_admin, 'ADMIN_INVITED', f"Invited {full_name} <{email}> as {position_held}")

    return jsonify({
        "message": "Admin invitation sent successfully!",
        "email_sent": True,
        "invite_url": invite_url
    }), 200


@app.route('/api/delete-invite/<int:invite_id>', methods=['POST', 'DELETE'])
def delete_invite(invite_id):
    """Cancel/delete a pending admin invite (same org only)."""
    current_admin = get_active_rep()
    if not current_admin:
        return jsonify({"error": "Unauthorized"}), 401

    invite = db.session.get(AdminInvite, invite_id)
    if not invite:
        return jsonify({"error": "Invite not found"}), 404

    if invite.ref_code != current_admin.ref_code:
        return jsonify({"error": "Unauthorized"}), 403

    if invite.is_used:
        return jsonify({"error": "This invite has already been accepted and cannot be deleted."}), 400

    invitee_email = invite.email
    invitee_name = invite.full_name
    org_name = invite.org_name

    db.session.delete(invite)
    db.session.commit()

    msg = Message(
        subject=f"Invitation cancelled — {org_name}",
        sender=app.config['MAIL_USERNAME'],
        recipients=[invitee_email]
    )
    msg.body = f"""Hello {invitee_name},

The admin invitation you received for {org_name} on Clearyx has been cancelled by an organization administrator.

If you believe this was a mistake, please contact your organization executives.

The Clearyx Team
"""
    send_email_safe(msg)

    return jsonify({
        "message": "Invitation deleted successfully.",
        "email_sent": True,
    }), 200


@app.route('/api/request-account-change', methods=['POST'])
def request_account_change():
    requester = get_active_rep()
    if not requester:
        return jsonify({"error": "Unauthorized"}), 401

    existing_request = AccountChangeRequest.query.filter_by(
        ref_code=requester.ref_code,
        status='PENDING'
    ).first()
    if existing_request:
        return jsonify({"error": "There is already a pending account change request for your organization."}), 400

    purpose = (request.form.get('purpose_of_change') or '').strip()
    new_bank = (request.form.get('new_bank_name') or '').strip()
    new_acc_no = (request.form.get('new_account_number') or '').strip()
    new_acc_name = (request.form.get('new_account_name') or '').strip()
    doc_file = request.files.get('document')

    if not all([purpose, new_bank, new_acc_no, new_acc_name, doc_file and doc_file.filename]):
        return jsonify({"error": "All fields including proof document are required."}), 400

    if not is_valid_nuban(new_acc_no):
        return jsonify({"error": "Account number must be a valid 10-digit NUBAN."}), 400

    try:
        filename = save_upload(doc_file, 'doc', ALLOWED_EXTENSIONS, private=True)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    change_request = AccountChangeRequest(
        ref_code=requester.ref_code,
        requested_by_id=requester.id,
        purpose_of_change=purpose,
        document_filename=filename,
        new_bank_name=new_bank,
        new_account_number=new_acc_no,
        new_account_name=new_acc_name
    )
    db.session.add(change_request)
    db.session.commit()
    audit(requester, 'BANK_CHANGE_REQUESTED', f"Requested settlement change to {new_bank} — {new_acc_no} ({new_acc_name})")

    org_admins = OrgRep.query.filter_by(ref_code=requester.ref_code).all()
    dashboard_url = url_for('dashboard', _external=True)

    msg = Message(
        subject=f"Account Change Request Submitted — {requester.org_name}",
        sender=app.config['MAIL_USERNAME'],
        recipients=[requester.email]
    )
    msg.body = f"""Hello {requester.full_name},

Your request to update the bank settlement details for {requester.org_name} has been submitted successfully.

Requested Settlement Details:
Bank: {new_bank}
Account Number: {new_acc_no}
Account Name: {new_acc_name}

Reason:
"{purpose}"

This request is now pending approval from another executive/admin of your organization.
"""
    send_email_safe(msg)

    for admin in org_admins:
        if admin.id != requester.id:
            co_msg = Message(
                subject=f"ACTION REQUIRED: Approve Bank Account Update for {requester.org_name}",
                sender=app.config['MAIL_USERNAME'],
                recipients=[admin.email]
            )
            co_msg.body = f"""Hello {admin.full_name},

{requester.full_name} ({requester.position_held}) has requested to update the official bank settlement details for {requester.org_name}.

--- PROPOSED NEW ACCOUNT DETAILS ---
Bank: {new_bank}
Account Number: {new_acc_no}
Account Name: {new_acc_name}

--- PURPOSE OF CHANGE ---
"{purpose}"

--- REQUIRED ACTION ---
As a co-admin, your approval is required to apply these changes.
Please log in to your dashboard to review the backing document and accept or reject the changes:

{dashboard_url}
"""
            send_email_safe(co_msg)

    return jsonify({"message": "Account change request submitted! Co-admins have been notified via email."}), 201


@app.route('/api/approve-account-change/<int:request_id>', methods=['POST'])
def approve_account_change(request_id):
    approver = get_active_rep()
    if not approver:
        return jsonify({"error": "Unauthorized"}), 401

    change_req = db.session.get(AccountChangeRequest, request_id)
    if not change_req:
        return jsonify({"error": "Request not found"}), 404

    if change_req.ref_code != approver.ref_code:
        return jsonify({"error": "Unauthorized"}), 403

    if change_req.requested_by_id == approver.id:
        return jsonify({"error": "You cannot approve your own change request. Another co-admin must accept it."}), 400

    if change_req.status != 'PENDING':
        return jsonify({"error": "This request has already been processed."}), 400

    change_req.status = 'APPROVED'
    change_req.approved_by_id = approver.id

    subaccount_code = create_or_update_paystack_subaccount(
        approver.org_name,
        change_req.new_bank_name,
        change_req.new_account_number,
        existing_code=approver.subaccount_code
    )

    all_org_admins = OrgRep.query.filter_by(ref_code=approver.ref_code).all()
    for admin in all_org_admins:
        admin.bank_name = change_req.new_bank_name
        admin.account_number = change_req.new_account_number
        admin.account_name = change_req.new_account_name
        if subaccount_code:
            admin.subaccount_code = subaccount_code

    db.session.commit()
    audit(approver, 'BANK_CHANGE_APPROVED', f"Approved settlement change to {change_req.new_bank_name} — {change_req.new_account_number}")

    for admin in all_org_admins:
        msg = Message(
            subject=f"APPROVED: Bank Settlement Details Updated — {approver.org_name}",
            sender=app.config['MAIL_USERNAME'],
            recipients=[admin.email]
        )
        msg.body = f"""Hello {admin.full_name},

The bank settlement details for {approver.org_name} have been updated following approval by {approver.full_name} ({approver.position_held}).

--- NEW ACTIVE SETTLEMENT ACCOUNT ---
Bank Name: {change_req.new_bank_name}
Account Number: {change_req.new_account_number}
Account Name: {change_req.new_account_name}

All future membership dues and payments will now settle into this account.
"""
        send_email_safe(msg)

    return jsonify({"message": "Account change approved! Settlement details updated for all organization dashboards."}), 200


@app.route('/api/reject-account-change/<int:request_id>', methods=['POST'])
def reject_account_change(request_id):
    """Allow any org admin (including the requester cancelling or a co-admin declining) to reject a pending bank change."""
    actor = get_active_rep()
    if not actor:
        return jsonify({"error": "Unauthorized"}), 401

    change_req = db.session.get(AccountChangeRequest, request_id)
    if not change_req:
        return jsonify({"error": "Request not found"}), 404
    if change_req.ref_code != actor.ref_code:
        return jsonify({"error": "Unauthorized"}), 403

    if change_req.status != 'PENDING':
        return jsonify({"error": "This request has already been processed."}), 400

    change_req.status = 'REJECTED'
    change_req.approved_by_id = actor.id
    db.session.commit()
    audit(actor, 'BANK_CHANGE_REJECTED', f"Bank change request #{change_req.id} closed without applying")

    action_word = "cancelled" if change_req.requested_by_id == actor.id else f"declined by {actor.full_name}"
    for admin in OrgRep.query.filter_by(ref_code=actor.ref_code).all():
        msg = Message(
            subject=f"Bank Account Change Request {action_word.capitalize()} — {actor.org_name}",
            sender=app.config['MAIL_USERNAME'],
            recipients=[admin.email]
        )
        msg.body = f"""Hello {admin.full_name},

The pending bank settlement change request ({change_req.new_bank_name} — {change_req.new_account_number}) for {actor.org_name} has been {action_word}.

Your current active settlement account ({actor.bank_name} — {actor.account_number}) remains unchanged.
"""
        send_email_safe(msg)

    return jsonify({"message": f"Bank account change request {action_word}."}), 200


# ------------------------------------------------------------------
# ORGANIZATION EXPENSES / OUTFLOW LEDGER APIS
# ------------------------------------------------------------------
@app.route('/api/admin/expenses/create', methods=['POST'])
def create_expense():
    rep = get_active_rep()
    if not rep:
        return jsonify({"error": "Unauthorized"}), 401

    title = (request.form.get('title') or '').strip()
    category = (request.form.get('category') or 'General').strip()
    description = (request.form.get('description') or '').strip()
    amount_raw = request.form.get('amount')
    doc_file = request.files.get('document')

    if not title or not amount_raw:
        return jsonify({"error": "Expense title and amount are required."}), 400

    try:
        amount_val = float(amount_raw)
        if amount_val <= 0:
            return jsonify({"error": "Expense amount must be greater than zero."}), 400
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid expense amount."}), 400

    filename = None
    if doc_file and doc_file.filename:
        try:
            filename = save_upload(doc_file, 'exp', ALLOWED_EXTENSIONS, private=True)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    admin_count = OrgRep.query.filter_by(ref_code=rep.ref_code, is_active=True).count()
    initial_status = 'PENDING_APPROVAL' if admin_count > 1 else 'VERIFIED'

    expense = Expense(
        ref_code=rep.ref_code,
        recorded_by_id=rep.id,
        approved_by_id=rep.id if initial_status == 'VERIFIED' else None,
        title=title,
        category=category,
        description=description or None,
        amount=amount_val,
        document_filename=filename,
        status=initial_status
    )
    db.session.add(expense)
    db.session.commit()

    log_audit(rep.ref_code, rep.full_name, rep.position_held, 'EXPENSE_LOGGED', f"Logged expense '{title}' (₦{amount_val:,.2f}) [{initial_status}]")
    msg = (
        "Expense logged! Awaiting co-admin countersignature."
        if initial_status == 'PENDING_APPROVAL'
        else "Expense recorded and verified on organization statement!"
    )
    return jsonify({"message": msg, "status": initial_status}), 201


@app.route('/api/admin/expenses/verify/<int:expense_id>', methods=['POST'])
def verify_expense(expense_id):
    """Dual-admin countersignature for an organization expenditure."""
    rep = get_active_rep()
    if not rep:
        return jsonify({"error": "Unauthorized"}), 401

    expense = Expense.query.filter_by(id=expense_id, ref_code=rep.ref_code).first()
    if not expense:
        return jsonify({"error": "Expense record not found"}), 404

    if expense.status == 'VERIFIED':
        return jsonify({"error": "This expense has already been verified."}), 400

    admin_count = OrgRep.query.filter_by(ref_code=rep.ref_code, is_active=True).count()
    if admin_count > 1 and expense.recorded_by_id == rep.id:
        return jsonify({"error": "Dual-admin governance: Another co-admin must countersign an expense you logged."}), 400

    expense.status = 'VERIFIED'
    expense.approved_by_id = rep.id
    db.session.commit()
    log_audit(rep.ref_code, rep.full_name, rep.position_held, 'EXPENSE_COUNTERSIGNED', f"Countersigned expense '{expense.title}' (₦{expense.amount:,.2f})")
    return jsonify({"message": f"Expense '{expense.title}' countersigned and verified!"}), 200


@app.route('/api/admin/expenses/delete/<int:expense_id>', methods=['POST', 'DELETE'])
def delete_expense(expense_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({"error": "Unauthorized"}), 401

    expense = Expense.query.filter_by(id=expense_id, ref_code=rep.ref_code).first()
    if not expense:
        return jsonify({"error": "Expense record not found"}), 404

    exp_title = expense.title
    exp_amt = expense.amount
    doc_name = expense.document_filename

    db.session.delete(expense)
    db.session.commit()
    remove_upload(doc_name)
    log_audit(rep.ref_code, rep.full_name, rep.position_held, 'EXPENSE_DELETED', f"Deleted expense '{exp_title}' (₦{exp_amt:,.2f})")
    return jsonify({"message": "Expense deleted from statement."}), 200


@app.route('/accept-invite/<token>', methods=['GET', 'POST'])
def accept_invite(token):
    invite = AdminInvite.query.filter_by(token=token, is_used=False).first()
    if invite and invite.created_at and invite.created_at < datetime.utcnow() - timedelta(days=INVITE_TTL_DAYS):
        invite = None
    if not invite:
        return render_template('login.html', error="Invalid or expired invitation link. Ask an organization admin to send a new invite.")

    if request.method == 'POST':
        password = request.form.get('password') or ''
        confirm_password = request.form.get('confirm_password') or ''

        if not password or password != confirm_password:
            return render_template('accept_invite.html', invite=invite, error="Passwords do not match.")

        pw_err = password_error(password)
        if pw_err:
            return render_template('accept_invite.html', invite=invite, error=pw_err)

        email_clean = invite.email.strip().lower()
        if OrgRep.query.filter(db.func.lower(OrgRep.email) == email_clean).first():
            invite.is_used = True
            db.session.commit()
            return render_template('login.html', error="An account with this email already exists. Please sign in.")

        primary_or_rep = OrgRep.query.filter_by(ref_code=invite.ref_code).first()

        new_admin = OrgRep(
            ref_code=invite.ref_code,
            full_name=invite.full_name,
            email=email_clean,
            org_name=primary_or_rep.org_name if primary_or_rep else invite.org_name,
            org_type=primary_or_rep.org_type if primary_or_rep else invite.org_type,
            position_held=invite.position_held,
            bank_name=primary_or_rep.bank_name if primary_or_rep else invite.bank_name,
            account_number=primary_or_rep.account_number if primary_or_rep else invite.account_number,
            account_name=primary_or_rep.account_name if primary_or_rep else invite.account_name,
            subaccount_code=primary_or_rep.subaccount_code if primary_or_rep else None,
            phone_number=invite.phone_number,
            password_hash=generate_password_hash(password),
            is_primary=False,
            is_active=True,
            require_member_approval=bool(primary_or_rep.require_member_approval) if primary_or_rep else False
        )

        invite.is_used = True
        db.session.add(new_admin)
        db.session.commit()
        audit(new_admin, 'ADMIN_JOINED', f"{new_admin.full_name} accepted the executive invitation")

        session['rep_id'] = new_admin.id
        return redirect(url_for('dashboard'))

    return render_template('accept_invite.html', invite=invite)


@app.route('/login', methods=['GET', 'POST'])
def login():
    if get_active_rep():
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        if not check_rate_limit('admin_login', max_requests=12, window_seconds=60):
            return render_template('login.html', error="Too many login attempts. Please wait a minute.")

        email = (request.form.get('email') or '').strip().lower()
        password = request.form.get('password') or ''

        rep = OrgRep.query.filter(db.func.lower(OrgRep.email) == email).first()

        if rep and check_password_hash(rep.password_hash, password):
            if rep.is_active is False:
                return render_template('login.html', error="Your administrator account has been deactivated. Contact platform support.")
            session['rep_id'] = rep.id
            return redirect(url_for('dashboard'))
        else:
            return render_template('login.html', error="Invalid email or password.")

    return render_template('login.html')


@app.route('/logout')
def logout():
    session.pop('rep_id', None)
    session.pop('admin_id', None)
    return redirect(url_for('login'))


@app.route('/api/test-email', methods=['POST', 'GET'])
def test_email():
    """Quick check that SMTP works. Org admins can only send to themselves; the platform owner to anyone."""
    rep = get_active_rep()
    super_admin = require_super_admin()
    if not (rep or super_admin):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    if super_admin:
        to = request.args.get('to')
        if not to and request.is_json:
            to = (request.get_json(silent=True) or {}).get('to')
        to = to or app.config['MAIL_USERNAME']
    else:
        to = rep.email
    msg = Message(
        subject="Clearyx test email",
        sender=app.config['MAIL_USERNAME'],
        recipients=[to]
    )
    msg.body = "If you received this, Flask-Mail + Gmail App Password are working."
    ok, err = send_email_safe(msg, async_send=False)
    if ok:
        return jsonify({"ok": True, "message": f"Test email sent to {to}"}), 200
    return jsonify({"ok": False, "error": err}), 500


# ------------------------------------------------------------------
# DASHBOARD & MEMBER MANAGEMENT ROUTES
# ------------------------------------------------------------------
@app.route('/dashboard')
@app.route('/admin/dashboard')
def dashboard():
    rep = get_active_rep()
    if not rep:
        return redirect(url_for('login'))

    rep, co_admins, pending_invites, pending_account_request = get_dashboard_data(rep.id)
    if not rep:
        return redirect(url_for('login'))

    total_collected, total_expenses, analytics_data = build_org_analytics(rep.ref_code)
    expenses = Expense.query.filter_by(ref_code=rep.ref_code).order_by(Expense.spent_at.desc()).limit(25).all()
    audit_logs = AuditLog.query.filter_by(ref_code=rep.ref_code).order_by(AuditLog.created_at.desc()).limit(20).all()
    member_count = Membership.query.filter_by(ref_code=rep.ref_code, status='ACTIVE').count()
    pending_members_count = Membership.query.filter_by(ref_code=rep.ref_code, status='PENDING').count()
    pending_messages_count = SupportMessage.query.filter_by(ref_code=rep.ref_code, status='PENDING').count()

    return render_template(
        'index_2.html',
        rep=rep,
        co_admins=co_admins,
        pending_invites=pending_invites,
        pending_account_request=pending_account_request,
        analytics_data=analytics_data,
        total_collected=total_collected,
        total_expenses=total_expenses,
        net_balance=total_collected - total_expenses,
        expenses=expenses,
        audit_logs=audit_logs,
        member_count=member_count,
        pending_members_count=pending_members_count,
        pending_messages_count=pending_messages_count
    )


@app.route('/api/admin/toggle-financial-transparency', methods=['POST'])
def toggle_financial_transparency():
    """Toggle read-only financial summary visibility for active members of the organization."""
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    new_val = not bool(rep.share_financials_with_members)
    OrgRep.query.filter_by(ref_code=rep.ref_code).update({'share_financials_with_members': new_val})
    db.session.commit()
    state_str = "ENABLED (active members can view read-only treasury summary)" if new_val else "DISABLED (treasury summary hidden from members)"
    audit(rep, 'TRANSPARENCY_TOGGLED', f"Member financial transparency {state_str}")
    return jsonify({
        'message': f'Member financial transparency {state_str}.',
        'share_financials_with_members': new_val
    }), 200


@app.route('/admin/export/payments.csv')
def export_payments_csv():
    rep = get_active_rep()
    if not rep:
        return redirect(url_for('login'))

    payments = Payment.query.filter_by(ref_code=rep.ref_code, status='SUCCESS').order_by(Payment.paid_at.desc()).all()
    si = io.StringIO()
    cw = csv.writer(si)
    cw.writerow(['Receipt ID', 'Paystack Reference', 'Member Name', 'Member Email', 'Item Paid', 'Base Amount (NGN)', 'Service Fee (NGN)', 'Total Settled (NGN)', 'Paid At (UTC)'])
    for p in payments:
        cw.writerow([
            p.receipt_id,
            p.paystack_ref,
            p.member.full_name if p.member else 'Member',
            p.member.email if p.member else '',
            get_payment_item_title(p),
            f"{float(p.amount_paid or 0):.2f}",
            f"{float(p.service_fee or 0):.2f}",
            f"{float(p.total_amount or 0):.2f}",
            p.paid_at.strftime('%Y-%m-%d %H:%M:%S') if p.paid_at else ''
        ])
    output = si.getvalue()
    return Response(
        output,
        mimetype='text/csv',
        headers={'Content-Disposition': f'attachment;filename={rep.ref_code}_Payments_Ledger.csv'}
    )


@app.route('/admin/export/expenses.csv')
def export_expenses_csv():
    rep = get_active_rep()
    if not rep:
        return redirect(url_for('login'))

    expenses = Expense.query.filter_by(ref_code=rep.ref_code).order_by(Expense.spent_at.desc()).all()
    si = io.StringIO()
    cw = csv.writer(si)
    cw.writerow(['Expense ID', 'Date', 'Title', 'Category', 'Description', 'Amount (NGN)', 'Status', 'Logged By', 'Countersigned By'])
    for e in expenses:
        cw.writerow([
            e.id,
            e.spent_at.strftime('%Y-%m-%d %H:%M:%S') if e.spent_at else '',
            e.title,
            e.category,
            e.description or '',
            f"{float(e.amount or 0):.2f}",
            e.status or 'VERIFIED',
            e.recorded_by.full_name if e.recorded_by else 'Admin',
            e.approved_by.full_name if e.approved_by else '—'
        ])
    output = si.getvalue()
    return Response(
        output,
        mimetype='text/csv',
        headers={'Content-Disposition': f'attachment;filename={rep.ref_code}_Expenditure_Ledger.csv'}
    )


@app.route('/admin/export/members-standing.csv')
def export_members_standing_csv():
    rep = get_active_rep()
    if not rep:
        return redirect(url_for('login'))

    memberships = Membership.query.filter_by(ref_code=rep.ref_code, status='ACTIVE').all()
    payments = Payment.query.filter_by(ref_code=rep.ref_code, status='SUCCESS').all()
    paid_by_member = {}
    for p in payments:
        paid_by_member[p.member_id] = paid_by_member.get(p.member_id, 0.0) + float(p.amount_paid or 0)

    si = io.StringIO()
    cw = csv.writer(si)
    cw.writerow(['Member ID', 'Full Name', 'Email', 'Phone', 'Tier', 'Org Role', 'State / LGA', 'Total Paid (NGN)', 'Total Owed (NGN)', 'Clearance Status'])
    for mship in memberships:
        m = mship.member
        if not m:
            continue
        paid = paid_by_member.get(m.id, 0.0)
        owed = compute_member_org_debt(m.id, rep.ref_code)
        cw.writerow([
            m.id,
            m.full_name,
            m.email,
            m.phone_number,
            mship.member_tier or 'Full Member',
            mship.org_role_title or '',
            f"{m.local_government}, {m.state_of_origin}",
            f"{paid:.2f}",
            f"{owed:.2f}",
            'CLEARED' if owed <= 0.01 else 'OWING'
        ])
    output = si.getvalue()
    return Response(
        output,
        mimetype='text/csv',
        headers={'Content-Disposition': f'attachment;filename={rep.ref_code}_Members_Financial_Standing.csv'}
    )


@app.route('/admin/members', methods=['GET'])
def admin_members():
    rep = get_active_rep()
    if not rep:
        return redirect(url_for('login'))

    active_memberships = (
        Membership.query
        .filter_by(ref_code=rep.ref_code, status='ACTIVE')
        .order_by(Membership.joined_at.desc())
        .all()
    )
    members = []
    for mship in active_memberships:
        if mship.member:
            mship.member.joined_at = mship.joined_at
            mship.member.member_tier = mship.member_tier or 'Full Member'
            mship.member.org_role_title = mship.org_role_title or ''
            members.append(mship.member)

    pending_memberships = (
        Membership.query
        .filter_by(ref_code=rep.ref_code, status='PENDING')
        .order_by(Membership.joined_at.desc())
        .all()
    )
    pending_members = []
    for mship in pending_memberships:
        if mship.member:
            mship.member.joined_at = mship.joined_at
            pending_members.append(mship.member)

    return render_template(
        'admin_members.html',
        members=members,
        pending_members=pending_members,
        rep=rep,
        org=rep
    )


@app.route('/api/admin/members/toggle-approval-mode', methods=['POST'])
def toggle_member_approval_mode():
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    new_mode = not bool(rep.require_member_approval)
    for admin in OrgRep.query.filter_by(ref_code=rep.ref_code).all():
        admin.require_member_approval = new_mode
    db.session.commit()

    mode_str = "enabled (new members require admin approval)" if new_mode else "disabled (members join immediately with Ref Code)"
    audit(rep, 'APPROVAL_MODE_TOGGLED', f"Member approval gate {mode_str}")
    return jsonify({
        'message': f'Member approval gate {mode_str}.',
        'require_member_approval': new_mode
    }), 200


@app.route('/api/admin/members/approve/<int:member_id>', methods=['POST'])
def approve_pending_member(member_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    membership = Membership.query.filter_by(member_id=member_id, ref_code=rep.ref_code).first()
    if not membership:
        return jsonify({'error': 'Membership request not found'}), 404
    if membership.status == 'ACTIVE':
        return jsonify({'message': 'Member is already active.'}), 200

    membership.status = 'ACTIVE'
    membership.joined_at = datetime.utcnow()
    db.session.commit()
    if membership.member:
        audit(rep, 'MEMBER_APPROVED', f"Approved membership for {membership.member.full_name} (#{member_id})")

    if membership.member:
        msg = Message(
            subject=f"Membership Approved — {rep.org_name}",
            sender=app.config['MAIL_USERNAME'],
            recipients=[membership.member.email]
        )
        msg.body = f"""Hello {membership.member.full_name},

Your request to join {rep.org_name} ({rep.ref_code}) has been approved by an organization administrator!

You can now access your dues, receipts, and elections portal at:
{url_for('member_dashboard', _external=True)}

The Clearyx Team
"""
        send_email_safe(msg)

    return jsonify({'message': 'Member approved and activated!'}), 200


# ------------------------------------------------------------------
# MEMBER MANAGEMENT API ENDPOINTS
# ------------------------------------------------------------------
@app.route('/api/admin/members/<int:member_id>', methods=['GET'])
def get_member_details(member_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    membership = Membership.query.filter_by(member_id=member_id, ref_code=rep.ref_code).first()
    if not membership:
        return jsonify({'error': 'Member not found in your organization'}), 404

    member = db.session.get(Member, member_id)
    if not member:
        return jsonify({'error': 'Member not found'}), 404

    return jsonify({
        'id': member.id,
        'full_name': member.full_name,
        'email': member.email,
        'phone_number': member.phone_number,
        'local_government': member.local_government,
        'state_of_origin': member.state_of_origin,
        'member_tier': membership.member_tier or 'Full Member',
        'org_role_title': membership.org_role_title or ''
    })


@app.route('/api/admin/members/edit', methods=['POST'])
def edit_organization_member():
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json() or {}
    try:
        member_id = int(data.get('member_id'))
    except (TypeError, ValueError):
        return jsonify({'error': 'Missing member ID'}), 400

    membership = Membership.query.filter_by(member_id=member_id, ref_code=rep.ref_code).first()
    if not membership:
        return jsonify({'error': 'Member not found in your organization'}), 404

    member = db.session.get(Member, member_id)
    if not member:
        return jsonify({'error': 'Member not found'}), 404

    new_name = (data.get('full_name') or member.full_name).strip()
    new_email = (data.get('email') or member.email).strip().lower()
    new_phone = (data.get('phone_number') or member.phone_number).strip()
    new_lga = (data.get('local_government') or member.local_government).strip()
    new_state = (data.get('state_of_origin') or member.state_of_origin).strip()
    new_tier = (data.get('member_tier') or membership.member_tier or 'Full Member').strip()
    new_role_title = (data.get('org_role_title') or '').strip()

    # Email and phone are login credentials (and the password-reset channel). Letting an org admin
    # change them would allow an account takeover, so only the member or the platform owner can.
    if new_email != (member.email or '').lower() or new_phone != (member.phone_number or ''):
        return jsonify({'error': 'Email and phone number are login credentials and can only be changed by the member from their own profile.'}), 400

    # Organization-specific membership fields are always updated safely
    membership.member_tier = new_tier
    membership.org_role_title = new_role_title or None

    # Only mutate global Member profile fields if the member belongs solely to this organization
    other_org_count = Membership.query.filter(Membership.member_id == member.id, Membership.ref_code != rep.ref_code).count()
    if other_org_count == 0:
        member.full_name = new_name
        member.local_government = new_lga
        member.state_of_origin = new_state

    try:
        db.session.commit()
        audit(rep, 'MEMBER_UPDATED', f"Updated member #{member.id} ({member.full_name}) — Tier: {new_tier}")
        return jsonify({'message': 'Member details and organization tier updated successfully!'})
    except Exception as e:
        db.session.rollback()
        app.logger.error(f"Error updating member: {e}")
        return jsonify({'error': 'Failed to update member details.'}), 500


@app.route('/api/admin/members/delete', methods=['POST'])
def delete_organization_member():
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json() or {}
    member_id = data.get('member_id')

    if not member_id:
        return jsonify({'error': 'Missing member ID'}), 400

    membership = Membership.query.filter_by(member_id=member_id, ref_code=rep.ref_code).first()
    if not membership:
        return jsonify({'error': 'Membership record not found in your organization'}), 404

    member_name = membership.member.full_name if membership.member else f"#{member_id}"
    try:
        db.session.delete(membership)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        app.logger.error(f"Error removing member: {e}")
        return jsonify({'error': 'Failed to delete member.'}), 500
    audit(rep, 'MEMBER_REMOVED', f"Removed {member_name} from the organization")
    return jsonify({'message': 'Member removed from organization successfully!'})


# ------------------------------------------------------------------
# ADMIN DUES, FINES & DONATIONS MANAGEMENT
# ------------------------------------------------------------------
def is_due_applicable_to_member(due, membership):
    """Check if a due applies to a member's tier (or ALL)."""
    target = (due.target_tier or 'ALL').strip()
    if not target or target.upper() == 'ALL':
        return True
    m_tier = ((membership.member_tier if membership else None) or 'Full Member').strip()
    return target.lower() == m_tier.lower()


@app.route('/admin/dues', methods=['GET'])
def admin_dues():
    rep = get_active_rep()
    if not rep:
        return redirect(url_for('login'))

    dues = Due.query.filter_by(ref_code=rep.ref_code).order_by(Due.created_at.desc()).all()
    fines = Fine.query.filter_by(ref_code=rep.ref_code).order_by(Fine.created_at.desc()).all()
    donations = Donation.query.filter_by(ref_code=rep.ref_code).order_by(Donation.created_at.desc()).all()
    offline_requests = OfflinePaymentRequest.query.filter_by(ref_code=rep.ref_code).order_by(OfflinePaymentRequest.created_at.desc()).limit(30).all()
    co_admin_count = OrgRep.query.filter_by(ref_code=rep.ref_code, is_active=True).count()

    memberships = Membership.query.filter_by(ref_code=rep.ref_code, status='ACTIVE').all()
    payments = Payment.query.filter_by(ref_code=rep.ref_code, status='SUCCESS').order_by(Payment.paid_at.desc()).all()

    paid_dues_by_member = {}
    paid_amount_by_member_due = {}
    for p in payments:
        if p.due_id is not None:
            paid_dues_by_member.setdefault(p.member_id, set()).add(p.due_id)
            key = (p.member_id, p.due_id)
            paid_amount_by_member_due[key] = paid_amount_by_member_due.get(key, 0.0) + float(p.amount_paid or 0)

    members = []
    for mship in memberships:
        if mship.member:
            mship.member.paid_due_ids = paid_dues_by_member.get(mship.member.id, set())
            mship.member.due_paid_amounts = {
                d.id: paid_amount_by_member_due.get((mship.member.id, d.id), 0.0)
                for d in dues
            }
            mship.member.member_tier = mship.member_tier or 'Full Member'
            members.append(mship.member)

    return render_template(
        'admin_dues.html',
        rep=rep,
        dues=dues,
        fines=fines,
        donations=donations,
        offline_requests=offline_requests,
        co_admin_count=co_admin_count,
        members=members,
        payments=payments
    )


@app.route('/api/admin/donations/send-acknowledgement', methods=['POST'])
def send_donation_acknowledgement():
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json() or {}
    donation_id = data.get('donation_id')
    donation = db.session.get(Donation, donation_id) if donation_id else None

    if not donation or donation.ref_code != rep.ref_code:
        return jsonify({'error': 'Donation record not found'}), 404

    msg = Message(
        subject=f"Thank You for Your Donation to {rep.org_name}!",
        sender=app.config['MAIL_USERNAME'],
        recipients=[donation.member_email]
    )
    note_line = f'\nNote / Purpose: "{donation.note}"\n' if donation.note else '\n'
    msg.body = f"""Hello {donation.member_name},

On behalf of the executive team at {rep.org_name}, thank you for your generous freewill donation of ₦{donation.amount:,.2f}.{note_line}
Your support and commitment to {rep.org_name} are deeply appreciated.

Warm regards,
{rep.full_name} ({rep.position_held})
{rep.org_name} Executive Team
"""
    send_email_safe(msg)

    donation.acknowledged = True
    db.session.commit()
    return jsonify({'message': 'Automated thank-you email dispatched!'}), 200


@app.route('/api/admin/dues/create', methods=['POST'])
def create_due():
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json() or {}

    title = (data.get('title') or '').strip()
    description = (data.get('description') or '').strip()
    message = data.get('message', '').strip() if isinstance(data.get('message'), str) else None
    due_date = (data.get('due_date') or '').strip() or None
    amount = data.get('amount')
    allow_installments = bool(data.get('allow_installments', False))
    min_installment_pct = max(10, min(90, to_int(data.get('min_installment_pct'), 50) or 50))
    target_tier = (data.get('target_tier') or 'ALL').strip() or 'ALL'
    try:
        auto_fine_amount = max(0.0, float(data.get('auto_fine_amount') or 0.0))
    except (ValueError, TypeError):
        auto_fine_amount = 0.0

    if not title or not description or amount is None:
        return jsonify({'error': 'Title, description, and amount are required.'}), 400

    try:
        amount_val = float(amount)
        if amount_val <= 0:
            return jsonify({'error': 'Amount must be greater than zero.'}), 400
    except (ValueError, TypeError):
        return jsonify({'error': 'Invalid amount value.'}), 400

    try:
        new_due = Due(
            ref_code=rep.ref_code,
            title=title,
            description=description,
            message=message if message else None,
            due_date=due_date,
            amount=amount_val,
            allow_installments=allow_installments,
            min_installment_pct=min_installment_pct,
            target_tier=target_tier,
            auto_fine_amount=auto_fine_amount
        )
        db.session.add(new_due)
        db.session.commit()
        log_audit(rep.ref_code, rep.full_name, rep.position_held, 'DUE_CREATED', f"Published due '{title}' (₦{amount_val:,.2f}) [Tier: {target_tier}]")
        return jsonify({'message': 'Due created successfully!'}), 201

    except Exception as e:
        db.session.rollback()
        app.logger.error(f"Error creating due: {e}")
        return jsonify({'error': 'Failed to create due due to a server error.'}), 500


@app.route('/api/admin/dues/edit/<int:due_id>', methods=['POST'])
def edit_due(due_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    due = Due.query.filter_by(id=due_id, ref_code=rep.ref_code).first()
    if not due:
        return jsonify({'error': 'Due record not found'}), 404

    data = request.get_json() or {}
    title = (data.get('title') or due.title).strip()
    description = (data.get('description') or due.description).strip()
    message = data.get('message', due.message)
    if isinstance(message, str):
        message = message.strip() or None
    due_date = data.get('due_date', due.due_date)
    if isinstance(due_date, str):
        due_date = due_date.strip() or None

    try:
        amount_val = float(data.get('amount', due.amount))
        if amount_val <= 0:
            return jsonify({'error': 'Amount must be greater than zero.'}), 400
    except (ValueError, TypeError):
        return jsonify({'error': 'Invalid amount value.'}), 400

    due.title = title
    due.description = description
    due.message = message
    due.due_date = due_date
    due.amount = amount_val
    if 'allow_installments' in data:
        due.allow_installments = bool(data.get('allow_installments'))
    if 'min_installment_pct' in data:
        due.min_installment_pct = max(10, min(90, to_int(data.get('min_installment_pct'), 50) or 50))
    if 'target_tier' in data:
        due.target_tier = (data.get('target_tier') or 'ALL').strip() or 'ALL'
    if 'auto_fine_amount' in data:
        try:
            due.auto_fine_amount = max(0.0, float(data.get('auto_fine_amount') or 0.0))
        except (ValueError, TypeError):
            pass

    db.session.commit()
    log_audit(rep.ref_code, rep.full_name, rep.position_held, 'DUE_UPDATED', f"Edited due '{due.title}' (₦{amount_val:,.2f})")
    return jsonify({'message': 'Due updated successfully!'})


@app.route('/api/admin/dues/apply-late-fines/<int:due_id>', methods=['POST'])
def apply_late_fines(due_id):
    """Issue automated late-payment penalties to applicable active members who still owe on this due."""
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    due = Due.query.filter_by(id=due_id, ref_code=rep.ref_code).first()
    if not due:
        return jsonify({'error': 'Due record not found'}), 404

    penalty = float(due.auto_fine_amount or 0.0)
    if penalty <= 0:
        return jsonify({'error': 'No late-payment auto-fine amount is configured on this due. Edit the due to set a penalty amount.'}), 400

    memberships = Membership.query.filter_by(ref_code=rep.ref_code, status='ACTIVE').all()
    payments = Payment.query.filter_by(ref_code=rep.ref_code, due_id=due.id, status='SUCCESS').all()
    paid_map = {}
    for p in payments:
        paid_map[p.member_id] = paid_map.get(p.member_id, 0.0) + float(p.amount_paid or 0)

    fine_title = f"Late Payment Penalty: {due.title}"
    issued_count = 0
    for mship in memberships:
        if not mship.member or not is_due_applicable_to_member(due, mship):
            continue
        if paid_map.get(mship.member_id, 0.0) + 0.01 >= float(due.amount):
            continue
        existing_fine = Fine.query.filter_by(
            ref_code=rep.ref_code,
            member_id=mship.member_id,
            title=fine_title
        ).first()
        if existing_fine:
            continue
        db.session.add(Fine(
            ref_code=rep.ref_code,
            member_id=mship.member_id,
            title=fine_title,
            reason=f"Automated late penalty for overdue levy '{due.title}' (Deadline: {due.due_date or 'Past Due'})",
            amount=penalty
        ))
        issued_count += 1

    db.session.commit()
    log_audit(rep.ref_code, rep.full_name, rep.position_held, 'LATE_FINES_APPLIED', f"Applied ₦{penalty:,.2f} late fine for '{due.title}' to {issued_count} member(s)")
    return jsonify({'message': f'Late penalty (₦{penalty:,.2f}) issued to {issued_count} defaulting member(s)!'}), 200


@app.route('/api/admin/offline-payments/create', methods=['POST'])
def create_offline_payment():
    """Log an offline / direct bank transfer payment for co-admin verification."""
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    member_id = request.form.get('member_id')
    item_key = (request.form.get('item_key') or '').strip()  # e.g. 'due:3' or 'fine:5'
    amount_raw = request.form.get('amount')
    bank_ref = (request.form.get('bank_ref') or '').strip()
    proof_file = request.files.get('proof')

    if not member_id or not item_key or not amount_raw or not bank_ref:
        return jsonify({'error': 'Member, item, amount, and bank transfer reference are required.'}), 400

    try:
        m_id = int(member_id)
        amount_val = float(amount_raw)
        if amount_val <= 0:
            return jsonify({'error': 'Amount must be greater than zero.'}), 400
    except (ValueError, TypeError):
        return jsonify({'error': 'Invalid member or amount.'}), 400

    membership = Membership.query.filter_by(member_id=m_id, ref_code=rep.ref_code, status='ACTIVE').first()
    if not membership or not membership.member:
        return jsonify({'error': 'Selected member is not active in your organization.'}), 404

    due_id = None
    fine_id = None
    kind, _, raw_id = item_key.partition(':')
    item_id = to_int(raw_id)
    if kind == 'due' and item_id:
        due = Due.query.filter_by(id=item_id, ref_code=rep.ref_code).first()
        if not due:
            return jsonify({'error': 'Selected due does not belong to your organization.'}), 404
        due_id = due.id
    elif kind == 'fine' and item_id:
        fine = Fine.query.filter_by(id=item_id, ref_code=rep.ref_code, member_id=m_id).first()
        if not fine:
            return jsonify({'error': 'Selected fine was not issued to this member in your organization.'}), 404
        if fine.status == 'PAID':
            return jsonify({'error': 'This fine has already been paid.'}), 400
        fine_id = fine.id
    else:
        return jsonify({'error': 'Select a valid due or fine.'}), 400

    filename = None
    if proof_file and proof_file.filename:
        try:
            filename = save_upload(proof_file, 'off', ALLOWED_EXTENSIONS, private=True)
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 400

    admin_count = OrgRep.query.filter_by(ref_code=rep.ref_code, is_active=True).count()
    off_req = OfflinePaymentRequest(
        ref_code=rep.ref_code,
        member_id=m_id,
        due_id=due_id,
        fine_id=fine_id,
        amount=amount_val,
        bank_ref=bank_ref,
        proof_filename=filename,
        recorded_by_id=rep.id,
        status='PENDING'
    )
    db.session.add(off_req)
    db.session.commit()

    if admin_count == 1:
        # Single-admin org: auto-approve and generate official receipt immediately
        return _finalize_offline_payment_approval(off_req, rep)

    log_audit(rep.ref_code, rep.full_name, rep.position_held, 'OFFLINE_PAYMENT_LOGGED', f"Logged offline transfer ₦{amount_val:,.2f} for {membership.member.full_name} (Ref: {bank_ref})")
    return jsonify({'message': 'Offline transfer logged! A co-admin must approve it to issue an official receipt.'}), 201


def generate_receipt_id():
    while True:
        rid = f"CLX-REC-{secrets.token_hex(4).upper()}"
        if not Payment.query.filter_by(receipt_id=rid).first():
            return rid


def _finalize_offline_payment_approval(off_req, approver):
    unique_receipt_id = generate_receipt_id()
    off_paystack_ref = f"OFFLINE-{off_req.id}-{secrets.token_hex(4).upper()}"
    payment = Payment(
        receipt_id=unique_receipt_id,
        paystack_ref=off_paystack_ref,
        ref_code=off_req.ref_code,
        member_id=off_req.member_id,
        due_id=off_req.due_id,
        fine_id=off_req.fine_id,
        amount_paid=off_req.amount,
        service_fee=0.0,
        total_amount=off_req.amount,
        status='SUCCESS'
    )
    if off_req.fine:
        if off_req.fine.status == 'PAID':
            off_req.status = 'REJECTED'
            off_req.approved_by_id = approver.id
            db.session.commit()
            return jsonify({'error': 'This fine was already settled; the duplicate transfer record has been closed.'}), 400
        off_req.fine.status = 'PAID'

    off_req.status = 'APPROVED'
    off_req.approved_by_id = approver.id
    off_req.receipt_id = unique_receipt_id
    db.session.add(payment)
    db.session.commit()

    log_audit(approver.ref_code, approver.full_name, approver.position_held, 'OFFLINE_PAYMENT_APPROVED', f"Approved offline payment {unique_receipt_id} (₦{off_req.amount:,.2f})")

    if off_req.member:
        verify_link = url_for('public_verify_receipt', receipt_id=unique_receipt_id, _external=True)
        item_title = get_payment_item_title(payment)
        msg = Message(
            subject=f"Official Receipt [{unique_receipt_id}] — Offline Transfer Verified ({approver.org_name})",
            sender=app.config['MAIL_USERNAME'],
            recipients=[off_req.member.email]
        )
        msg.body = f"""Hello {off_req.member.full_name},

Your bank transfer (Ref: {off_req.bank_ref}) has been verified and approved by {approver.org_name} executives.

RECEIPT ID: {unique_receipt_id}
Item Paid: {item_title}
Amount Credited: ₦{off_req.amount:,.2f}
Verify Online: {verify_link}

The Clearyx Team
"""
        send_email_safe(msg)

    return jsonify({
        'message': f'Offline payment verified! Official Receipt {unique_receipt_id} generated and emailed to member.',
        'receipt_id': unique_receipt_id
    }), 200


@app.route('/api/admin/offline-payments/approve/<int:req_id>', methods=['POST'])
def approve_offline_payment(req_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    off_req = OfflinePaymentRequest.query.filter_by(id=req_id, ref_code=rep.ref_code).first()
    if not off_req:
        return jsonify({'error': 'Offline payment request not found'}), 404
    if off_req.status != 'PENDING':
        return jsonify({'error': 'This request has already been processed.'}), 400

    admin_count = OrgRep.query.filter_by(ref_code=rep.ref_code, is_active=True).count()
    if admin_count > 1 and off_req.recorded_by_id == rep.id:
        return jsonify({'error': 'Dual-admin governance: Another co-admin must approve an offline payment you logged.'}), 400

    return _finalize_offline_payment_approval(off_req, rep)


@app.route('/api/admin/offline-payments/reject/<int:req_id>', methods=['POST'])
def reject_offline_payment(req_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    off_req = OfflinePaymentRequest.query.filter_by(id=req_id, ref_code=rep.ref_code).first()
    if not off_req or off_req.status != 'PENDING':
        return jsonify({'error': 'Pending request not found'}), 404

    off_req.status = 'REJECTED'
    off_req.approved_by_id = rep.id
    db.session.commit()
    audit(rep, 'OFFLINE_PAYMENT_REJECTED', f"Rejected offline payment request #{off_req.id}")
    return jsonify({'message': 'Offline payment request declined.'}), 200


@app.route('/api/admin/dues/delete/<int:due_id>', methods=['POST'])
def delete_due(due_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    due = Due.query.filter_by(id=due_id, ref_code=rep.ref_code).first()
    if not due:
        return jsonify({'error': 'Due record not found'}), 404

    due_title = due.title
    # Detach historical records so receipts survive and FK constraints hold on PostgreSQL.
    Payment.query.filter_by(due_id=due.id).update({'due_id': None})
    OfflinePaymentRequest.query.filter_by(due_id=due.id).update({'due_id': None})
    db.session.delete(due)
    db.session.commit()
    audit(rep, 'DUE_DELETED', f"Deleted due '{due_title}'")
    return jsonify({'message': 'Due deleted successfully!'})


@app.route('/api/admin/dues/remind/<int:due_id>', methods=['POST'])
def send_due_reminders(due_id):
    """Send automated payment reminders to all active org members who haven't paid this due."""
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    due = Due.query.filter_by(id=due_id, ref_code=rep.ref_code).first()
    if not due:
        return jsonify({'error': 'Due record not found'}), 404

    if not check_rate_limit(f'due_remind_{due.id}', max_requests=3, window_seconds=3600):
        return jsonify({'error': 'Reminders for this due were sent recently. Please wait before sending again.'}), 429

    memberships = Membership.query.filter_by(ref_code=rep.ref_code, status='ACTIVE').all()
    paid_map = {}
    for p in Payment.query.filter_by(ref_code=rep.ref_code, due_id=due.id, status='SUCCESS').all():
        paid_map[p.member_id] = paid_map.get(p.member_id, 0.0) + float(p.amount_paid or 0)

    # Remind members the due applies to (tier-aware) who have not paid it in full (installment-aware).
    unpaid_members = [
        m.member for m in memberships
        if m.member
        and is_due_applicable_to_member(due, m)
        and paid_map.get(m.member_id, 0.0) + 0.01 < float(due.amount)
    ]
    if not unpaid_members:
        return jsonify({'message': 'All applicable members have already paid this due in full!'}), 200

    pay_url = url_for('member_pay_dues', ref_code=rep.ref_code, _external=True)
    deadline_str = f"\nDue Date: {due.due_date}" if due.due_date else ""

    for member in unpaid_members:
        outstanding = max(0.0, float(due.amount) - paid_map.get(member.id, 0.0))
        msg = Message(
            subject=f"Payment Reminder: {due.title} — {rep.org_name}",
            sender=app.config['MAIL_USERNAME'],
            recipients=[member.email]
        )
        msg.body = f"""Hello {member.full_name},

This is a friendly reminder from the executive team of {rep.org_name} regarding an outstanding organization levy:

Title: {due.title}
Amount: ₦{float(due.amount):,.2f}
Outstanding Balance: ₦{outstanding:,.2f}{deadline_str}
Description: {due.description}
{f'Announcement: {due.message}' if due.message else ''}

You can complete your payment securely and download your official receipt here:
{pay_url}

Best regards,
{rep.org_name} Executive Team
"""
        send_email_safe(msg)

    audit(rep, 'DUE_REMINDERS_SENT', f"Sent reminders for '{due.title}' to {len(unpaid_members)} member(s)")
    return jsonify({'message': f'Payment reminders dispatched to {len(unpaid_members)} unpaid member(s)!'}), 200


@app.route('/api/admin/fines/issue', methods=['POST'])
def issue_fines():
    """Issue a fine to one or multiple selected members."""
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json() or {}

    member_ids = data.get('member_ids') or []
    if not isinstance(member_ids, list):
        member_ids = [member_ids]
    title = (data.get('title') or '').strip()
    reason = (data.get('reason') or '').strip()
    amount = data.get('amount')

    if not member_ids or not title or not reason or amount is None:
        return jsonify({'error': 'Please select members and fill all fine details.'}), 400

    try:
        amount_val = float(amount)
        if amount_val <= 0:
            return jsonify({'error': 'Fine amount must be greater than zero.'}), 400
    except (ValueError, TypeError):
        return jsonify({'error': 'Invalid fine amount.'}), 400

    created_fines = []
    for m_id in member_ids:
        try:
            m_id_int = int(m_id)
        except (ValueError, TypeError):
            continue
        membership = Membership.query.filter_by(member_id=m_id_int, ref_code=rep.ref_code, status='ACTIVE').first()
        if not membership:
            continue
        fine = Fine(
            ref_code=rep.ref_code,
            member_id=m_id_int,
            title=title,
            reason=reason,
            amount=amount_val
        )
        db.session.add(fine)
        created_fines.append(fine)

    if not created_fines:
        return jsonify({'error': 'None of the selected members belong to your organization.'}), 400

    db.session.commit()
    audit(rep, 'FINES_ISSUED', f"Issued fine '{title}' (₦{amount_val:,.2f}) to {len(created_fines)} member(s)")
    return jsonify({'message': f'Fine issued to {len(created_fines)} member(s) successfully!'}), 201


@app.route('/api/admin/verify-receipt/<receipt_id>', methods=['GET'])
def verify_receipt(receipt_id):
    """Endpoint for admins to track/verify receipt authenticity."""
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    payment = Payment.query.filter_by(receipt_id=receipt_id.strip().upper(), ref_code=rep.ref_code).first()

    if not payment:
        return jsonify({'valid': False, 'message': 'Invalid or unverified receipt ID for your organization.'}), 404

    item_name = get_payment_item_title(payment)

    return jsonify({
        'valid': True,
        'receipt_id': payment.receipt_id,
        'member_name': payment.member.full_name if payment.member else 'Member',
        'member_email': payment.member.email if payment.member else 'N/A',
        'item_paid': item_name,
        'amount': payment.amount_paid,
        'service_fee': payment.service_fee,
        'total': payment.total_amount,
        'paid_at': payment.paid_at.strftime('%Y-%m-%d %H:%M:%S') if payment.paid_at else '',
        'paystack_ref': payment.paystack_ref
    })


# ------------------------------------------------------------------
# MEMBER DUES, PAYMENTS & WEBHOOKS
# ------------------------------------------------------------------
def _render_member_pay_dues(member, org_admin):
    ref_code = org_admin.ref_code

    membership = Membership.query.filter_by(member_id=member.id, ref_code=ref_code, status='ACTIVE').first()
    if not membership:
        flash("You must join this organization before accessing its dues page.", "warning")
        return redirect(url_for('member_dashboard'))

    all_dues = Due.query.filter_by(ref_code=ref_code).order_by(Due.created_at.desc()).all()
    dues = [d for d in all_dues if is_due_applicable_to_member(d, membership)]

    fines = Fine.query.filter(
        Fine.ref_code == ref_code,
        Fine.member_id == member.id,
        Fine.status == 'UNPAID'
    ).order_by(Fine.created_at.desc()).all()

    paid_payments = Payment.query.filter(
        Payment.member_id == member.id,
        Payment.ref_code == ref_code,
        Payment.status == 'SUCCESS'
    ).order_by(Payment.paid_at.desc()).all()

    due_paid_map = {}
    for p in paid_payments:
        if p.due_id is not None:
            due_paid_map[p.due_id] = due_paid_map.get(p.due_id, 0.0) + float(p.amount_paid or 0)

    paid_due_ids = {
        d.id for d in dues
        if due_paid_map.get(d.id, 0.0) + 0.01 >= float(d.amount)
    }

    total_paid = sum(float(p.amount_paid or 0) for p in paid_payments)
    unpaid_dues_sum = sum(
        max(0.0, float(due.amount) - due_paid_map.get(due.id, 0.0))
        for due in dues
    )
    unpaid_fines_sum = sum(float(fine.amount) for fine in fines) if fines else 0.0
    total_owed = unpaid_dues_sum + unpaid_fines_sum

    payment_history = []
    for p in paid_payments:
        payment_history.append({
            'receipt_id': p.receipt_id,
            'paystack_ref': p.paystack_ref,
            'item_title': get_payment_item_title(p),
            'amount_paid': float(p.amount_paid or 0),
            'service_fee': float(p.service_fee or 0),
            'total_amount': float(p.total_amount or 0),
            'paid_at': p.paid_at.strftime('%d %b %Y, %H:%M') if p.paid_at else '',
        })

    org_financial_summary = None
    if org_admin.share_financials_with_members:
        org_inflow, org_outflow, _ = build_org_analytics(ref_code)
        recent_verified_expenses = (
            Expense.query.filter_by(ref_code=ref_code, status='VERIFIED')
            .order_by(Expense.spent_at.desc())
            .limit(8)
            .all()
        )
        org_financial_summary = {
            'total_collected': org_inflow,
            'total_expenses': org_outflow,
            'net_balance': org_inflow - org_outflow,
            'recent_expenses': recent_verified_expenses
        }

    return render_template(
        'pay_dues.html',
        org=org_admin,
        member=member,
        membership=membership,
        dues=dues,
        fines=fines,
        paid_due_ids=paid_due_ids,
        due_paid_map=due_paid_map,
        total_paid=total_paid,
        total_owed=total_owed,
        payment_history=payment_history,
        org_financial_summary=org_financial_summary
    )


@app.route('/members/pay-dues/<ref_code>')
def member_pay_dues(ref_code):
    member = get_active_member()
    if not member:
        flash("Please log in to access this page.", "warning")
        return redirect(url_for('member_login'))

    org_admin = OrgRep.query.filter_by(ref_code=ref_code.strip().upper()).first_or_404()
    return _render_member_pay_dues(member, org_admin)


@app.route('/members/pay-dues')
def pay_dues():
    member = get_active_member()
    if not member:
        flash("Please log in to access this page.", "warning")
        return redirect(url_for('member_login'))

    ref_code = (request.args.get('ref_code') or '').strip().upper()
    org_id = request.args.get('org_id')

    org = None
    if ref_code:
        org = OrgRep.query.filter_by(ref_code=ref_code).first()
    elif org_id:
        try:
            org = db.session.get(OrgRep, int(org_id))
        except (ValueError, TypeError):
            org = OrgRep.query.filter_by(ref_code=org_id.strip().upper()).first()

    if not org:
        flash("Organization not found.", "error")
        return redirect(url_for('member_dashboard'))

    return _render_member_pay_dues(member, org)


PAYSTACK_REF_RE = re.compile(r'^[A-Za-z0-9_.\-=]{6,100}$')


def _tx_subaccount_code(tx_data):
    sub = (tx_data or {}).get('subaccount') or {}
    if isinstance(sub, dict):
        return (sub.get('subaccount_code') or '').strip() or None
    if isinstance(sub, str):
        return sub.strip() or None
    return None


def _record_verified_payment(member, paystack_ref, paystack_amount, payment_type, due_id=None, fine_id=None, donation_amount=None, donation_note='', req_ref_code='', installment_amount=None, tx_data=None):
    """Idempotently record a verified Paystack transaction (including partial due installments) and dispatch receipt emails."""
    existing = Payment.query.filter_by(paystack_ref=paystack_ref).first()
    if existing:
        return existing, None

    tx_data = tx_data or {}
    currency = (tx_data.get('currency') or 'NGN').upper()
    if currency != 'NGN':
        return None, (f'Unsupported currency {currency}', 400)

    due = db.session.get(Due, to_int(due_id)) if to_int(due_id) else None
    fine = db.session.get(Fine, to_int(fine_id)) if to_int(fine_id) else None
    donation = None
    donation_note = (donation_note or '')[:300]

    if due:
        ref_code = due.ref_code
        prev_paid = sum(
            float(p.amount_paid or 0)
            for p in Payment.query.filter_by(member_id=member.id, due_id=due.id, status='SUCCESS').all()
        )
        remaining_due = max(0.0, float(due.amount) - prev_paid)
        if remaining_due <= 0.01:
            last_payment = Payment.query.filter_by(member_id=member.id, due_id=due.id, status='SUCCESS').order_by(Payment.paid_at.desc()).first()
            return last_payment, None

        if due.allow_installments and installment_amount is not None:
            try:
                req_inst = float(installment_amount)
            except (ValueError, TypeError):
                return None, ('Invalid installment amount', 400)
            min_allowed = min(remaining_due, float(due.amount) * (float(due.min_installment_pct or 50) / 100.0))
            if req_inst + 0.01 < min_allowed or req_inst - 0.01 > remaining_due:
                return None, (f'Installment must be between ₦{min_allowed:,.2f} and ₦{remaining_due:,.2f}', 400)
            base_amount = req_inst
            item_title = f"{due.title} (Installment)" if req_inst + 0.01 < remaining_due else due.title
        else:
            base_amount = remaining_due
            item_title = due.title
    elif fine:
        if fine.member_id != member.id:
            return None, ('Unauthorized fine payment', 403)
        if fine.status == 'PAID':
            already_paid = Payment.query.filter_by(member_id=member.id, fine_id=fine.id, status='SUCCESS').first()
            if already_paid:
                return already_paid, None
        ref_code = fine.ref_code
        base_amount = float(fine.amount)
        item_title = fine.title
    elif payment_type == 'donation' and donation_amount:
        try:
            base_amount = float(donation_amount)
        except (ValueError, TypeError):
            return None, ('Invalid donation amount', 400)
        if base_amount < 100:
            return None, ('Minimum donation amount is ₦100', 400)
        if not req_ref_code:
            active_mships = Membership.query.filter_by(member_id=member.id, status='ACTIVE').all()
            if len(active_mships) == 1:
                req_ref_code = active_mships[0].ref_code
            else:
                return None, ('Organization reference code is required for donation', 400)
        ref_code = req_ref_code
        item_title = f"Freewill Donation ({donation_note})" if donation_note else "Freewill Donation"
    else:
        return None, ('Invalid payment item', 400)

    if not Membership.query.filter_by(member_id=member.id, ref_code=ref_code, status='ACTIVE').first():
        return None, ('You must be an active member of this organization to make payments', 403)

    org_admin = OrgRep.query.filter_by(ref_code=ref_code).first()
    if not org_admin:
        return None, ('Organization not found', 404)

    # The split destination is chosen client-side, so confirm the money actually settled to THIS
    # organisation's subaccount (prevents paying a cheap org and claiming another org's levy).
    if org_admin.subaccount_code:
        tx_sub = _tx_subaccount_code(tx_data)
        if tx_sub != org_admin.subaccount_code:
            app.logger.warning(f"Subaccount mismatch on {paystack_ref}: expected {org_admin.subaccount_code}, got {tx_sub}")
            return None, ('This transaction was not settled to the organization\'s account. Contact support with your Paystack reference.', 400)

    expected_total = base_amount + SERVICE_FEE
    if paystack_amount + 0.01 < expected_total:
        return None, (f'Amount mismatch: expected ₦{expected_total:,.2f}, paid ₦{paystack_amount:,.2f}', 400)

    if payment_type == 'donation' and not due and not fine:
        donation = Donation(
            ref_code=ref_code,
            member_id=member.id,
            member_name=member.full_name,
            member_email=member.email,
            amount=base_amount,
            note=donation_note or None
        )
        db.session.add(donation)
        db.session.flush()

    unique_receipt_id = generate_receipt_id()

    payment = Payment(
        receipt_id=unique_receipt_id,
        paystack_ref=paystack_ref,
        ref_code=ref_code,
        member_id=member.id,
        due_id=due.id if due else None,
        fine_id=fine.id if fine else None,
        donation_id=donation.id if donation else None,
        amount_paid=base_amount,
        service_fee=SERVICE_FEE,
        total_amount=paystack_amount,
        status='SUCCESS'
    )

    if fine:
        fine.status = 'PAID'

    db.session.add(payment)
    try:
        db.session.commit()
    except IntegrityError:
        # The webhook and the browser callback raced; the other one already recorded it.
        db.session.rollback()
        existing = Payment.query.filter_by(paystack_ref=paystack_ref).first()
        if existing:
            return existing, None
        raise

    verify_link = url_for('public_verify_receipt', receipt_id=unique_receipt_id, _external=True)

    member_email_msg = Message(
        subject=f"Receipt [{unique_receipt_id}] — Payment Successful to {org_admin.org_name}",
        sender=app.config['MAIL_USERNAME'],
        recipients=[member.email]
    )
    member_email_msg.body = f"""Hello {member.full_name},

Thank you for your payment. Here is your official payment receipt:

--------------------------------------------------
RECEIPT ID: {unique_receipt_id}
Organization: {org_admin.org_name}
Item: {item_title}
Amount Paid: ₦{base_amount:,.2f}
Service Fee: ₦{SERVICE_FEE:,.2f}
Total Paid: ₦{paystack_amount:,.2f}
Date: {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')}
Paystack Ref: {paystack_ref}
Verify Online: {verify_link}
--------------------------------------------------

Keep this Unique Receipt ID for your records.

Best regards,
Clearyx Team
"""
    send_email_safe(member_email_msg)

    for admin in OrgRep.query.filter_by(ref_code=ref_code).all():
        admin_email_msg = Message(
            subject=f"[NEW PAYMENT RECEIPT] {member.full_name} paid {item_title}",
            sender=app.config['MAIL_USERNAME'],
            recipients=[admin.email]
        )
        admin_email_msg.body = f"""Hello {admin.full_name},

A member has completed a payment to your organization.

--------------------------------------------------
RECEIPT ID: {unique_receipt_id}
Member Name: {member.full_name}
Member Email: {member.email}
Item: {item_title}
Base Amount Received: ₦{base_amount:,.2f}
Payment Status: VERIFIED & SETTLED
--------------------------------------------------

You can verify this receipt in your Clearyx Admin Dashboard using Receipt ID: {unique_receipt_id}.
"""
        send_email_safe(admin_email_msg)

    return payment, None


@app.route('/api/payments/verify', methods=['POST'])
def verify_payment():
    """Verify Paystack transaction, process splitting, generate unique receipt, and send emails."""
    member = get_active_member()
    if not member:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json() or {}
    paystack_ref = (data.get('reference') or '').strip()
    payment_type = (data.get('type') or '').strip().lower()
    due_id = data.get('due_id')
    fine_id = data.get('fine_id')
    donation_amount = data.get('donation_amount')
    installment_amount = data.get('installment_amount')
    donation_note = (data.get('note') or '').strip()
    req_ref_code = (data.get('ref_code') or '').strip().upper()

    if not paystack_ref or not PAYSTACK_REF_RE.match(paystack_ref):
        return jsonify({'error': 'Missing or invalid Paystack reference'}), 400

    existing = Payment.query.filter_by(paystack_ref=paystack_ref).first()
    if existing:
        if existing.member_id != member.id:
            return jsonify({'error': 'This payment reference belongs to another account.'}), 403
        return jsonify({
            'message': 'Payment already verified!',
            'receipt_id': existing.receipt_id
        }), 200

    if not PAYSTACK_SECRET_KEY:
        return jsonify({'error': 'Payment verification is not configured on the server.'}), 503

    try:
        res = requests.get(
            f"https://api.paystack.co/transaction/verify/{paystack_ref}",
            headers=PAYSTACK_HEADERS,
            timeout=12,
        )
        res_data = res.json()
    except Exception as e:
        app.logger.error(f"Paystack verify request failed: {e}")
        return jsonify({'error': 'Could not reach payment provider for verification'}), 502

    tx_data = res_data.get('data') or {}
    if not (res.status_code == 200 and tx_data.get('status') == 'success'):
        return jsonify({'error': 'Payment verification failed with Paystack'}), 400

    tx_meta = tx_data.get('metadata') or {}
    if isinstance(tx_meta, dict) and tx_meta.get('member_id') and to_int(tx_meta.get('member_id')) != member.id:
        return jsonify({'error': 'This transaction was initiated by a different member.'}), 403

    paystack_amount = float(tx_data.get('amount') or 0) / 100.0

    payment, err = _record_verified_payment(
        member=member,
        paystack_ref=paystack_ref,
        paystack_amount=paystack_amount,
        payment_type=payment_type,
        due_id=due_id,
        fine_id=fine_id,
        donation_amount=donation_amount,
        donation_note=donation_note,
        req_ref_code=req_ref_code,
        installment_amount=installment_amount,
        tx_data=tx_data
    )
    if err:
        return jsonify({'error': err[0]}), err[1]

    return jsonify({
        'message': 'Payment successful and receipt generated!',
        'receipt_id': payment.receipt_id
    }), 200


@app.route('/api/webhooks/paystack', methods=['POST'])
def paystack_webhook():
    """Server-to-server Paystack webhook for resilient payment reconciliation."""
    if not PAYSTACK_SECRET_KEY:
        return jsonify({'status': 'ignored'}), 200

    signature = request.headers.get('x-paystack-signature', '')
    raw_body = request.get_data()
    expected_sig = hmac.new(
        PAYSTACK_SECRET_KEY.encode('utf-8'),
        raw_body,
        hashlib.sha512
    ).hexdigest()

    if not hmac.compare_digest(signature, expected_sig):
        return jsonify({'error': 'Invalid signature'}), 401

    payload = request.get_json() or {}
    if payload.get('event') != 'charge.success':
        return jsonify({'status': 'ignored'}), 200

    tx_data = payload.get('data') or {}
    paystack_ref = (tx_data.get('reference') or '').strip()
    if not paystack_ref or Payment.query.filter_by(paystack_ref=paystack_ref).first():
        return jsonify({'status': 'already_recorded'}), 200

    metadata = tx_data.get('metadata') or {}
    if not isinstance(metadata, dict):
        metadata = {}
    member_id = to_int(metadata.get('member_id'))
    customer_email = ((tx_data.get('customer') or {}).get('email') or '').strip().lower()

    member = db.session.get(Member, member_id) if member_id else None
    if not member and customer_email:
        member = Member.query.filter(db.func.lower(Member.email) == customer_email).first()

    if not member:
        return jsonify({'status': 'member_not_found'}), 200

    paystack_amount = float(tx_data.get('amount') or 0) / 100.0
    _, err = _record_verified_payment(
        member=member,
        paystack_ref=paystack_ref,
        paystack_amount=paystack_amount,
        payment_type=(metadata.get('type') or '').lower(),
        due_id=metadata.get('due_id'),
        fine_id=metadata.get('fine_id'),
        donation_amount=metadata.get('donation_amount'),
        donation_note=metadata.get('note') or '',
        req_ref_code=(metadata.get('ref_code') or '').upper(),
        installment_amount=metadata.get('installment_amount'),
        tx_data=tx_data
    )
    if err:
        app.logger.warning(f"Webhook could not record {paystack_ref}: {err[0]}")
        return jsonify({'status': 'rejected', 'reason': err[0]}), 200
    return jsonify({'status': 'processed'}), 200


# -------------------------------------------------------------
# CONTACT / SUPPORT ROUTES
# -------------------------------------------------------------
@app.route('/members/contact-admin', methods=['GET'])
def contact_admin_page():
    member = get_active_member()
    if not member:
        return redirect(url_for('member_login'))

    memberships = Membership.query.filter_by(
        member_id=member.id,
        status='ACTIVE'
    ).all()

    selected_ref = (request.args.get('ref_code') or '').strip().upper()
    active_membership = None
    for m in memberships:
        if m.ref_code == selected_ref:
            active_membership = m
            break
    if not active_membership and memberships:
        active_membership = memberships[0]

    org_name = active_membership.org_name if active_membership else 'Organisation'
    selected_ref_code = active_membership.ref_code if active_membership else ''

    messages = (
        SupportMessage.query
        .filter_by(member_id=member.id)
        .order_by(SupportMessage.created_at.desc())
        .all()
    )

    return render_template(
        'contact_admin.html',
        org_name=org_name,
        selected_ref_code=selected_ref_code,
        memberships=memberships,
        messages=messages
    )


@app.route('/api/members/contact-admin', methods=['POST'])
def send_admin_message():
    member = get_active_member()
    if not member:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json() or {}
    req_ref_code = (data.get('ref_code') or '').strip().upper()

    if req_ref_code:
        membership = Membership.query.filter_by(member_id=member.id, ref_code=req_ref_code, status='ACTIVE').first()
    else:
        membership = Membership.query.filter_by(member_id=member.id, status='ACTIVE').first()

    if not membership:
        return jsonify({"success": False, "message": "No active organisation membership found."}), 400

    subject = (data.get('subject') or '').strip()
    message = (data.get('message') or '').strip()
    if not subject or not message:
        return jsonify({"success": False, "message": "Subject and message are required"}), 400

    new_msg = SupportMessage(
        ref_code=membership.ref_code,
        member_id=member.id,
        member_name=member.full_name,
        member_email=member.email,
        subject=subject,
        message=message,
        status='PENDING'
    )
    db.session.add(new_msg)
    db.session.commit()

    admin_emails = [
        r.email for r in OrgRep.query.filter_by(ref_code=membership.ref_code).all()
    ]
    if admin_emails:
        msg = Message(
            subject=f"New Member Issue: {subject} [{membership.org_name}]",
            sender=app.config['MAIL_USERNAME'],
            recipients=admin_emails,
            body=(
                f"Member {member.full_name} ({member.email}) submitted an issue:\n\n"
                f"{message}"
            )
        )
        send_email_safe(msg)

    return jsonify({"success": True, "message": "Message sent successfully"}), 200


@app.route('/admin/messages', methods=['GET'])
def admin_messages_page():
    rep = get_active_rep()
    if not rep:
        return redirect(url_for('login'))

    messages = (
        SupportMessage.query
        .filter_by(ref_code=rep.ref_code)
        .order_by(SupportMessage.created_at.desc())
        .all()
    )

    pending_count = sum(1 for m in messages if m.status == 'PENDING')

    return render_template(
        'admin_messages.html',
        rep=rep,
        messages=messages,
        pending_count=pending_count
    )


@app.route('/api/admin/messages/reply', methods=['POST'])
def reply_to_member():
    rep = get_active_rep()
    if not rep:
        return jsonify({"success": False, "message": "Unauthorized"}), 401

    data = request.get_json() or {}
    msg_id = data.get('message_id')
    response_text = (data.get('response') or '').strip()

    if not msg_id or not response_text:
        return jsonify({"success": False, "message": "Missing required fields"}), 400

    msg_obj = db.session.get(SupportMessage, msg_id)
    if not msg_obj or msg_obj.ref_code != rep.ref_code:
        return jsonify({"success": False, "message": "Message not found in your organization"}), 404

    msg_obj.status = 'RESOLVED'
    msg_obj.admin_reply = response_text
    msg_obj.resolved_at = datetime.utcnow()
    db.session.commit()

    email_msg = Message(
        subject=f"Response to your inquiry regarding {msg_obj.subject}",
        sender=app.config['MAIL_USERNAME'],
        recipients=[msg_obj.member_email],
        body=(
            f"Hello {msg_obj.member_name},\n\n"
            f"An administrator from {rep.org_name} has responded to your issue:\n\n"
            f"\"{response_text}\"\n\n"
            f"Best regards,\n"
            f"{rep.org_name} Admin Team"
        )
    )
    send_email_safe(email_msg)

    return jsonify({
        "success": True,
        "message": "Response sent and marked resolved."
    }), 200


@app.route('/api/members/messages/reply', methods=['POST'])
def member_reply_support_message():
    """Allow a member to post a follow-up reply on an existing support ticket."""
    member = get_active_member()
    if not member:
        return jsonify({"success": False, "message": "Unauthorized"}), 401

    data = request.get_json() or {}
    msg_id = data.get('message_id')
    reply_text = (data.get('reply') or '').strip()
    if not msg_id or not reply_text:
        return jsonify({"success": False, "message": "Message ID and follow-up text are required."}), 400

    msg_obj = db.session.get(SupportMessage, int(msg_id))
    if not msg_obj or msg_obj.member_id != member.id:
        return jsonify({"success": False, "message": "Support ticket not found."}), 404

    stamp = datetime.utcnow().strftime('%d %b %Y %H:%M')
    msg_obj.message = f"{msg_obj.message}\n\n[Member Follow-up · {stamp}]:\n{reply_text}"
    msg_obj.status = 'PENDING'
    db.session.commit()

    admin_emails = [r.email for r in OrgRep.query.filter_by(ref_code=msg_obj.ref_code).all()]
    if admin_emails:
        email_msg = Message(
            subject=f"Follow-up Reply on Issue: {msg_obj.subject} [{msg_obj.ref_code}]",
            sender=app.config['MAIL_USERNAME'],
            recipients=admin_emails,
            body=f"Member {member.full_name} ({member.email}) posted a follow-up on '{msg_obj.subject}':\n\n{reply_text}"
        )
        send_email_safe(email_msg)

    return jsonify({"success": True, "message": "Follow-up reply sent to administrators."}), 200


# -------------------------------------------------------------
# FORGOT / RESET PASSWORD
# -------------------------------------------------------------
def _create_reset_token(user_type, user_id, email, hours=1):
    PasswordResetToken.query.filter_by(
        user_type=user_type,
        user_id=user_id,
        is_used=False
    ).update({'is_used': True})
    db.session.commit()

    token = secrets.token_urlsafe(32)
    prt = PasswordResetToken(
        token=token,
        user_type=user_type,
        user_id=user_id,
        email=email,
        expires_at=datetime.utcnow() + timedelta(hours=hours),
        is_used=False
    )
    db.session.add(prt)
    db.session.commit()
    return token


@app.route('/forgot-password', methods=['GET'])
def forgot_password_page():
    """Shared page: user chooses Member or Admin and enters email."""
    return render_template('forgot_password.html')


@app.route('/api/forgot-password', methods=['POST'])
def api_forgot_password():
    if not check_rate_limit('forgot_password', max_requests=8, window_seconds=60):
        return jsonify({"success": False, "message": "Too many reset requests. Please wait a minute."}), 429

    data = request.get_json() or {}
    email = (data.get('email') or '').strip().lower()
    user_type = (data.get('user_type') or '').strip().lower()  # 'member' | 'admin'

    if not email or user_type not in ('member', 'admin'):
        return jsonify({"success": False, "message": "Email and account type are required."}), 400

    generic_ok = {
        "success": True,
        "message": "If an account exists with that email, a reset link has been sent."
    }

    if user_type == 'member':
        user = Member.query.filter(db.func.lower(Member.email) == email).first()
        if not user:
            return jsonify(generic_ok), 200
        token = _create_reset_token('member', user.id, user.email)
        reset_url = url_for('reset_password_page', token=token, _external=True)
        name = user.full_name
    else:
        user = OrgRep.query.filter(db.func.lower(OrgRep.email) == email).first()
        if not user:
            return jsonify(generic_ok), 200
        token = _create_reset_token('admin', user.id, user.email)
        reset_url = url_for('reset_password_page', token=token, _external=True)
        name = user.full_name

    msg = Message(
        subject="Clearyx — Password Reset",
        sender=app.config['MAIL_USERNAME'],
        recipients=[user.email]
    )
    msg.body = f"""Hello {name},

You requested a password reset for your Clearyx {'member' if user_type == 'member' else 'admin'} account.

Click the link below to set a new password (valid for 1 hour):
{reset_url}

If you did not request this, ignore this email. Your password will not change.

The Clearyx Team
"""
    send_email_safe(msg)

    return jsonify(generic_ok), 200


@app.route('/reset-password/<token>', methods=['GET'])
def reset_password_page(token):
    prt = PasswordResetToken.query.filter_by(token=token, is_used=False).first()
    if not prt or prt.expires_at < datetime.utcnow():
        return render_template(
            'reset_password.html',
            valid=False,
            error="This reset link is invalid or has expired. Please request a new one."
        )
    return render_template(
        'reset_password.html',
        valid=True,
        token=token,
        email=prt.email,
        user_type=prt.user_type
    )


@app.route('/api/reset-password', methods=['POST'])
def api_reset_password():
    data = request.get_json() or {}
    token = (data.get('token') or '').strip()
    password = data.get('password') or ''
    confirm = data.get('confirm_password') or ''

    if not token or not password or not confirm:
        return jsonify({"success": False, "message": "All fields are required."}), 400

    if password != confirm:
        return jsonify({"success": False, "message": "Passwords do not match."}), 400

    pw_err = password_error(password)
    if pw_err:
        return jsonify({"success": False, "message": pw_err}), 400

    prt = PasswordResetToken.query.filter_by(token=token, is_used=False).first()
    if not prt or prt.expires_at < datetime.utcnow():
        return jsonify({"success": False, "message": "Invalid or expired reset link."}), 400

    if prt.user_type == 'member':
        user = db.session.get(Member, prt.user_id)
        login_url = url_for('member_login', _external=True)
        redirect_path = '/members/login'
    else:
        user = db.session.get(OrgRep, prt.user_id)
        login_url = url_for('login', _external=True)
        redirect_path = '/login'

    if not user:
        return jsonify({"success": False, "message": "Account not found."}), 404

    user.password_hash = generate_password_hash(password)
    prt.is_used = True
    db.session.commit()

    msg = Message(
        subject="Clearyx — Password changed",
        sender=app.config['MAIL_USERNAME'],
        recipients=[user.email]
    )
    msg.body = f"""Hello {user.full_name},

Your Clearyx password was changed successfully.

If you did not make this change, contact support immediately.

Sign in: {login_url}

The Clearyx Team
"""
    send_email_safe(msg)

    return jsonify({
        "success": True,
        "message": "Password updated successfully. You can now log in.",
        "redirect": redirect_path
    }), 200


@app.route('/api/admin/transfer-primary', methods=['POST'])
def transfer_primary():
    current = get_active_rep()
    if not current:
        return jsonify({"error": "Unauthorized"}), 401

    if not current.is_primary:
        return jsonify({"error": "Only the primary admin can transfer ownership"}), 403

    data = request.get_json() or {}
    target_id = data.get('admin_id')
    if not target_id:
        return jsonify({"error": "admin_id is required"}), 400

    target = db.session.get(OrgRep, target_id)
    if not target or target.ref_code != current.ref_code:
        return jsonify({"error": "Target admin not found in this organisation"}), 404

    if target.id == current.id:
        return jsonify({"error": "You are already the primary admin"}), 400

    current.is_primary = False
    target.is_primary = True
    db.session.commit()
    audit(current, 'PRIMARY_TRANSFERRED', f"Primary admin role transferred to {target.full_name}")

    for admin, note in (
        (current, "You have stepped down as primary admin"),
        (target, "You are now the primary admin"),
    ):
        msg = Message(
            subject=f"Primary admin updated — {current.org_name}",
            sender=app.config['MAIL_USERNAME'],
            recipients=[admin.email]
        )
        msg.body = f"""Hello {admin.full_name},

{note} for {current.org_name} on Clearyx.

New primary: {target.full_name}
Organisation Reference Code: {current.ref_code}

The Clearyx Team
"""
        send_email_safe(msg)

    return jsonify({
        "message": f"Primary admin role transferred to {target.full_name}.",
        "new_primary_id": target.id,
        "new_primary_name": target.full_name
    }), 200


@app.route('/terms')
def terms_page():
    return render_template('terms.html')


@app.route('/privacy')
def privacy_page():
    return render_template('privacy.html')


# -------------------------------------------------------------
# MEMBER ROUTES
# -------------------------------------------------------------
@app.route('/members')
def members_home():
    if get_active_member():
        return redirect(url_for('member_dashboard'))
    return render_template('member_login.html')


@app.route('/members/signup', methods=['GET', 'POST'])
def member_signup():
    if get_active_member():
        return redirect(url_for('member_dashboard'))

    if request.method == 'GET':
        return render_template('member_signup.html')

    if not check_rate_limit('member_signup', max_requests=10, window_seconds=60):
        return render_template('member_signup.html', error="Too many signup attempts. Please wait a minute.")

    full_name = (request.form.get('full_name') or '').strip()
    email = (request.form.get('email') or '').strip().lower()
    phone_number = (request.form.get('phone_number') or '').strip()
    local_government = (request.form.get('local_government') or '').strip()
    state_of_origin = (request.form.get('state_of_origin') or '').strip()
    residential_address = (request.form.get('residential_address') or '').strip()
    password = request.form.get('password') or ''
    confirm_password = request.form.get('confirm_password') or ''
    picture = request.files.get('picture')

    form_data = {
        'full_name': full_name,
        'email': email,
        'phone_number': phone_number,
        'local_government': local_government,
        'state_of_origin': state_of_origin,
        'residential_address': residential_address,
    }

    if not all([full_name, email, phone_number, local_government, state_of_origin,
                residential_address, password, confirm_password, picture and picture.filename]):
        return render_template('member_signup.html', error="All fields are required, including your photo.", form_data=form_data)

    if password != confirm_password:
        return render_template('member_signup.html', error="Passwords do not match.", form_data=form_data)

    pw_err = password_error(password)
    if pw_err:
        return render_template('member_signup.html', error=pw_err, form_data=form_data)

    if '@' not in email or len(email) > 120:
        return render_template('member_signup.html', error="Enter a valid email address.", form_data=form_data)

    if Member.query.filter(db.func.lower(Member.email) == email).first():
        return render_template('member_signup.html', error="Email is already registered.", form_data=form_data)

    if Member.query.filter_by(phone_number=phone_number).first():
        return render_template('member_signup.html', error="Phone number is already registered.", form_data=form_data)

    try:
        filename = save_upload(picture, 'member', ALLOWED_IMAGE_EXTENSIONS)
    except ValueError as exc:
        return render_template('member_signup.html', error=f"Photo: {exc}", form_data=form_data)

    member = Member(
        full_name=full_name,
        email=email,
        phone_number=phone_number,
        local_government=local_government,
        state_of_origin=state_of_origin,
        residential_address=residential_address,
        picture_filename=filename,
        password_hash=generate_password_hash(password),
        is_active=True
    )
    db.session.add(member)
    db.session.commit()

    session['member_id'] = member.id
    dashboard_url = url_for('member_dashboard', _external=True)

    msg = Message(
        subject="Welcome to Clearyx Members",
        sender=app.config['MAIL_USERNAME'],
        recipients=[email]
    )
    msg.body = f"""Hello {full_name},

Your Clearyx member account has been created successfully.

--- YOUR DETAILS ---
Email: {email}
Phone: {phone_number}
Local Government: {local_government}
State of Origin: {state_of_origin}

--- ACCESS YOUR DASHBOARD ---
{dashboard_url}

You can log in with your email or phone number and password.
Browse organizations and join them using an organization reference code.

Thank you for joining Clearyx!
The Clearyx Team
"""
    send_email_safe(msg)

    admin_msg = Message(
        subject=f"[NEW MEMBER] {full_name}",
        sender=app.config['MAIL_USERNAME'],
        recipients=[ADMIN_RECEIVER_EMAIL]
    )
    admin_msg.body = f"""New member signup on Clearyx.

Name: {full_name}
Email: {email}
Phone: {phone_number}
LGA: {local_government}
State: {state_of_origin}
Address: {residential_address}
"""
    send_email_safe(admin_msg)

    return redirect(url_for('member_dashboard'))


@app.route('/members/login', methods=['GET', 'POST'])
def member_login():
    next_url = safe_next_url(request.args.get('next') or request.form.get('next'))
    if get_active_member():
        return redirect(next_url or url_for('member_dashboard'))

    if request.method == 'GET':
        return render_template('member_login.html', next_url=next_url)

    if not check_rate_limit('member_login', max_requests=12, window_seconds=60):
        return render_template('member_login.html', error="Too many login attempts. Please wait a minute.", next_url=next_url)

    identifier = (request.form.get('identifier') or '').strip()
    password = request.form.get('password') or ''

    if not identifier or not password:
        return render_template('member_login.html', error="Enter email or phone, and password.", next_url=next_url)

    member = Member.query.filter(
        (db.func.lower(Member.email) == identifier.lower()) | (Member.phone_number == identifier)
    ).first()

    if not member or not check_password_hash(member.password_hash, password):
        return render_template('member_login.html', error="Invalid email/phone or password.", next_url=next_url)

    if member.is_active is False:
        return render_template('member_login.html', error="Your member account has been deactivated. Contact platform support.", next_url=next_url)

    session['member_id'] = member.id

    msg = Message(
        subject="Clearyx Members — Login notification",
        sender=app.config['MAIL_USERNAME'],
        recipients=[member.email]
    )
    msg.body = f"""Hello {member.full_name},

You just signed in to your Clearyx member dashboard.

If this was not you, please reset your password or contact support immediately.

Dashboard: {url_for('member_dashboard', _external=True)}

The Clearyx Team
"""
    send_email_safe(msg)

    return redirect(next_url or url_for('member_dashboard'))


@app.route('/members/logout')
def member_logout():
    session.pop('member_id', None)
    return redirect(url_for('member_login'))


@app.route('/members/dashboard')
def member_dashboard():
    member = get_active_member()
    if not member:
        return redirect(url_for('member_login'))

    orgs_raw = db.session.query(
        OrgRep.ref_code,
        OrgRep.org_name,
        OrgRep.org_type,
        OrgRep.bank_name,
        OrgRep.account_number,
        OrgRep.account_name,
    ).group_by(
        OrgRep.ref_code,
        OrgRep.org_name,
        OrgRep.org_type,
        OrgRep.bank_name,
        OrgRep.account_number,
        OrgRep.account_name,
    ).all()

    memberships = Membership.query.filter_by(member_id=member.id).all()
    joined_codes = {m.ref_code for m in memberships if m.status == 'ACTIVE'}
    pending_codes = {m.ref_code for m in memberships if m.status == 'PENDING'}

    for m in memberships:
        m.owed = compute_member_org_debt(member.id, m.ref_code) if m.status == 'ACTIVE' else 0.0

    admin_counts, member_counts = org_count_maps()
    organizations = []
    for o in orgs_raw:
        organizations.append({
            'ref_code': o.ref_code,
            'org_name': o.org_name,
            'org_type': o.org_type,
            'bank_name': o.bank_name,
            'account_number': o.account_number,
            'account_name': o.account_name,
            'admin_count': admin_counts.get(o.ref_code, 0),
            'member_count': member_counts.get(o.ref_code, 0),
            'joined': o.ref_code in joined_codes,
            'pending': o.ref_code in pending_codes,
        })

    prefill_join_ref = (request.args.get('join_ref') or '').strip().upper()
    prefill_org_name = ''
    if prefill_join_ref:
        target_org = OrgRep.query.filter_by(ref_code=prefill_join_ref).first()
        if target_org:
            prefill_org_name = target_org.org_name

    return render_template(
        'member_dashboard.html',
        member=member,
        organizations=organizations,
        memberships=memberships,
        prefill_join_ref=prefill_join_ref,
        prefill_org_name=prefill_org_name
    )


@app.route('/members/join/<ref_code>')
def direct_member_join_link(ref_code):
    """Direct shareable/QR invite link for an organization."""
    clean_ref = (ref_code or '').strip().upper()
    if not get_active_member():
        flash(f"Sign in or create a member account to join organization {clean_ref}.", "info")
        return redirect(url_for('member_login', next=url_for('member_dashboard', join_ref=clean_ref)))
    return redirect(url_for('member_dashboard', join_ref=clean_ref))


@app.route('/api/members/profile', methods=['POST'])
def update_member_self_profile():
    """Allow an authenticated member to update their own profile details & photo."""
    member = get_active_member()
    if not member:
        return jsonify({'error': 'Unauthorized'}), 401

    full_name = (request.form.get('full_name') or member.full_name).strip()
    phone = (request.form.get('phone_number') or member.phone_number).strip()
    lga = (request.form.get('local_government') or member.local_government).strip()
    state = (request.form.get('state_of_origin') or member.state_of_origin).strip()
    address = (request.form.get('residential_address') or member.residential_address).strip()
    picture = request.files.get('picture')

    if Member.query.filter(Member.phone_number == phone, Member.id != member.id).first():
        return jsonify({'error': 'That phone number is already registered to another member.'}), 400

    old_picture = None
    if picture and picture.filename:
        try:
            filename = save_upload(picture, 'member', ALLOWED_IMAGE_EXTENSIONS)
        except ValueError as exc:
            return jsonify({'error': f'Photo: {exc}'}), 400
        old_picture = member.picture_filename
        member.picture_filename = filename

    member.full_name = full_name
    member.phone_number = phone
    member.local_government = lga
    member.state_of_origin = state
    member.residential_address = address
    db.session.commit()
    if old_picture and old_picture != member.picture_filename:
        remove_upload(old_picture)
    return jsonify({'message': 'Your profile has been updated!'}), 200


@app.route('/api/members/change-password', methods=['POST'])
def change_member_self_password():
    """Allow an authenticated member to change their password."""
    member = get_active_member()
    if not member:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json() or {}
    current_pw = data.get('current_password') or ''
    new_pw = data.get('new_password') or ''
    if not check_password_hash(member.password_hash, current_pw):
        return jsonify({'error': 'Current password is incorrect.'}), 400
    pw_err = password_error(new_pw)
    if pw_err:
        return jsonify({'error': pw_err}), 400
    if check_password_hash(member.password_hash, new_pw):
        return jsonify({'error': 'New password must be different from the current one.'}), 400

    member.password_hash = generate_password_hash(new_pw)
    db.session.commit()
    return jsonify({'message': 'Password updated successfully!'}), 200


@app.route('/api/members/join-org', methods=['POST'])
def member_join_org():
    member = get_active_member()
    if not member:
        return jsonify({"error": "Unauthorized. Please log in."}), 401

    data = request.get_json() or {}
    ref_code = (data.get('ref_code') or '').strip().upper()
    expected_org_name = (data.get('org_name') or '').strip()

    if not ref_code:
        return jsonify({"error": "Organization reference code is required."}), 400

    org_admin = OrgRep.query.filter_by(ref_code=ref_code).first()
    if not org_admin:
        return jsonify({"error": "No organization found with that reference code."}), 404

    if expected_org_name and org_admin.org_name.strip().lower() != expected_org_name.lower():
        return jsonify({"error": "Reference code does not match the selected organization. Check and try again."}), 400

    existing = Membership.query.filter_by(member_id=member.id, ref_code=ref_code).first()
    if existing:
        if existing.status == 'PENDING':
            return jsonify({"error": "Your membership request is already pending admin approval."}), 400
        return jsonify({"error": "You are already a member of this organization."}), 400

    initial_status = 'PENDING' if org_admin.require_member_approval else 'ACTIVE'

    membership = Membership(
        member_id=member.id,
        ref_code=ref_code,
        org_name=org_admin.org_name,
        org_type=org_admin.org_type,
        status=initial_status,
    )
    db.session.add(membership)
    db.session.commit()

    dashboard_url = url_for('member_dashboard', _external=True)

    status_line = (
        "Your membership request has been submitted and is awaiting administrator approval."
        if initial_status == 'PENDING'
        else "You have successfully joined the organization:"
    )

    msg = Message(
        subject=f"{'Membership Requested' if initial_status == 'PENDING' else 'Joined'} — {org_admin.org_name} on Clearyx",
        sender=app.config['MAIL_USERNAME'],
        recipients=[member.email]
    )
    msg.body = f"""Hello {member.full_name},

{status_line}

Organization: {org_admin.org_name}
Type: {org_admin.org_type}
Reference Code: {ref_code}
Status: {initial_status}

Dashboard: {dashboard_url}

The Clearyx Team
"""
    send_email_safe(msg)

    for admin in OrgRep.query.filter_by(ref_code=ref_code).all():
        a_msg = Message(
            subject=f"{'Approval Required: ' if initial_status == 'PENDING' else ''}New member joined {org_admin.org_name}",
            sender=app.config['MAIL_USERNAME'],
            recipients=[admin.email]
        )
        a_msg.body = f"""Hello {admin.full_name},

A member has {'requested to join' if initial_status == 'PENDING' else 'joined'} {org_admin.org_name} on Clearyx.

Member: {member.full_name}
Email: {member.email}
Phone: {member.phone_number}
LGA: {member.local_government}
State: {member.state_of_origin}
Status: {initial_status}

Reference Code: {ref_code}

The Clearyx Team
"""
        send_email_safe(a_msg)

    user_msg = (
        f"Membership request sent to {org_admin.org_name}! An administrator will review and approve your request."
        if initial_status == 'PENDING'
        else f"Successfully joined {org_admin.org_name}!"
    )

    return jsonify({
        "message": user_msg,
        "org_name": org_admin.org_name,
        "ref_code": ref_code,
        "status": initial_status
    }), 201


# ------------------------------------------------------------------
# FINANCIAL-CLEARANCE-GATED ELECTIONS MODULE (ADMIN & MEMBER)
# ------------------------------------------------------------------
def compute_member_org_debt(member_id, ref_code):
    """Return total unpaid dues (accounting for tier & installments) + unpaid fines for a member in an org."""
    membership = Membership.query.filter_by(member_id=member_id, ref_code=ref_code).first()
    all_dues = Due.query.filter_by(ref_code=ref_code).all()
    dues = [d for d in all_dues if is_due_applicable_to_member(d, membership)]
    fines = Fine.query.filter_by(ref_code=ref_code, member_id=member_id, status='UNPAID').all()

    payments = Payment.query.filter(
        Payment.member_id == member_id,
        Payment.ref_code == ref_code,
        Payment.due_id.isnot(None),
        Payment.status == 'SUCCESS'
    ).all()
    due_paid_map = {}
    for p in payments:
        due_paid_map[p.due_id] = due_paid_map.get(p.due_id, 0.0) + float(p.amount_paid or 0)

    unpaid_dues = sum(max(0.0, float(d.amount) - due_paid_map.get(d.id, 0.0)) for d in dues)
    unpaid_fines = sum(float(f.amount) for f in fines)
    return unpaid_dues + unpaid_fines


@app.route('/admin/elections', methods=['GET'])
def admin_elections_page():
    rep = get_active_rep()
    if not rep:
        return redirect(url_for('login'))

    elections = Election.query.filter_by(ref_code=rep.ref_code).order_by(Election.created_at.desc()).all()
    election_views = []
    for el in elections:
        vote_counts = dict(
            db.session.query(ElectionVote.candidate_id, db.func.count(ElectionVote.id))
            .filter_by(election_id=el.id)
            .group_by(ElectionVote.candidate_id)
            .all()
        )
        positions = {}
        for cand in el.candidates:
            positions.setdefault(cand.position, []).append({
                'id': cand.id,
                'full_name': cand.full_name,
                'manifesto': cand.manifesto,
                'votes': vote_counts.get(cand.id, 0)
            })
        election_views.append({
            'election': el,
            'positions': positions,
            'total_votes': sum(vote_counts.values())
        })

    return render_template('admin_elections.html', rep=rep, election_views=election_views)


@app.route('/api/admin/elections/create', methods=['POST'])
def create_election():
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json() or {}
    title = (data.get('title') or '').strip()
    description = (data.get('description') or '').strip()
    require_clearance = bool(data.get('require_financial_clearance', True))
    hide_live_results = bool(data.get('hide_live_results', False))
    starts_at = (data.get('starts_at') or '').strip() or None
    ends_at = (data.get('ends_at') or '').strip() or None

    if not title:
        return jsonify({'error': 'Election title is required.'}), 400

    start_dt, end_dt = parse_local_datetime(starts_at), parse_local_datetime(ends_at)
    if (starts_at and not start_dt) or (ends_at and not end_dt):
        return jsonify({'error': 'Invalid voting window date/time.'}), 400
    if start_dt and end_dt and end_dt <= start_dt:
        return jsonify({'error': 'Voting must end after it starts.'}), 400

    el = Election(
        ref_code=rep.ref_code,
        title=title,
        description=description or None,
        require_financial_clearance=require_clearance,
        hide_live_results=hide_live_results,
        starts_at=starts_at,
        ends_at=ends_at,
        status='ACTIVE'
    )
    db.session.add(el)
    db.session.commit()
    log_audit(rep.ref_code, rep.full_name, rep.position_held, 'ELECTION_CREATED', f"Created election '{title}'")
    return jsonify({'message': 'Election created! You can now add candidates.'}), 201


@app.route('/api/admin/elections/<int:election_id>/candidate', methods=['POST'])
def add_election_candidate(election_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    el = Election.query.filter_by(id=election_id, ref_code=rep.ref_code).first()
    if not el:
        return jsonify({'error': 'Election not found'}), 404

    data = request.get_json() or {}
    position = (data.get('position') or '').strip()
    full_name = (data.get('full_name') or '').strip()
    manifesto = (data.get('manifesto') or '').strip()

    if not position or not full_name:
        return jsonify({'error': 'Position and candidate name are required.'}), 400

    cand = ElectionCandidate(
        election_id=el.id,
        position=position,
        full_name=full_name,
        manifesto=manifesto or None
    )
    db.session.add(cand)
    db.session.commit()
    audit(rep, 'CANDIDATE_ADDED', f"Added {full_name} for {position} in '{el.title}'")
    return jsonify({'message': f'Candidate {full_name} added for {position}!'}), 201


@app.route('/api/admin/elections/<int:election_id>/toggle', methods=['POST'])
def toggle_election_status(election_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    el = Election.query.filter_by(id=election_id, ref_code=rep.ref_code).first()
    if not el:
        return jsonify({'error': 'Election not found'}), 404

    el.status = 'CLOSED' if el.status == 'ACTIVE' else 'ACTIVE'
    db.session.commit()
    audit(rep, 'ELECTION_STATUS_CHANGED', f"Election '{el.title}' marked {el.status}")
    return jsonify({'message': f'Election marked {el.status}.'}), 200


@app.route('/api/admin/elections/<int:election_id>/delete', methods=['POST'])
def delete_election(election_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Unauthorized'}), 401

    el = Election.query.filter_by(id=election_id, ref_code=rep.ref_code).first()
    if not el:
        return jsonify({'error': 'Election not found'}), 404

    el_title = el.title
    db.session.delete(el)
    db.session.commit()
    audit(rep, 'ELECTION_DELETED', f"Deleted election '{el_title}' and its votes")
    return jsonify({'message': 'Election deleted.'}), 200


@app.route('/members/elections/<ref_code>', methods=['GET'])
def member_elections_page(ref_code):
    member = get_active_member()
    if not member:
        return redirect(url_for('member_login'))

    clean_ref = ref_code.strip().upper()
    membership = Membership.query.filter_by(member_id=member.id, ref_code=clean_ref, status='ACTIVE').first()
    if not membership:
        flash("You must be an active member of this organization to view its elections.", "warning")
        return redirect(url_for('member_dashboard'))

    org = OrgRep.query.filter_by(ref_code=clean_ref).first_or_404()
    total_owed = compute_member_org_debt(member.id, clean_ref)
    is_cleared = (total_owed <= 0.01)

    elections = Election.query.filter_by(ref_code=clean_ref).order_by(Election.created_at.desc()).all()
    election_views = []
    for el in elections:
        vote_counts = dict(
            db.session.query(ElectionVote.candidate_id, db.func.count(ElectionVote.id))
            .filter_by(election_id=el.id)
            .group_by(ElectionVote.candidate_id)
            .all()
        )
        my_votes = {
            v.position: v.candidate_id
            for v in ElectionVote.query.filter_by(election_id=el.id, member_id=member.id).all()
        }
        sealed = bool(el.hide_live_results) and el.status == 'ACTIVE'
        positions = {}
        for cand in el.candidates:
            positions.setdefault(cand.position, []).append({
                'id': cand.id,
                'full_name': cand.full_name,
                'manifesto': cand.manifesto,
                'votes': 0 if sealed else vote_counts.get(cand.id, 0)
            })
        election_views.append({
            'election': el,
            'positions': positions,
            'my_votes': my_votes,
            'total_votes': 0 if sealed else sum(vote_counts.values())
        })

    return render_template(
        'member_elections.html',
        org=org,
        member=member,
        total_owed=total_owed,
        is_cleared=is_cleared,
        election_views=election_views
    )


@app.route('/api/members/elections/vote', methods=['POST'])
def cast_election_vote():
    member = get_active_member()
    if not member:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json() or {}
    election_id = data.get('election_id')
    candidate_id = data.get('candidate_id')

    el = db.session.get(Election, to_int(election_id)) if to_int(election_id) else None
    cand = db.session.get(ElectionCandidate, to_int(candidate_id)) if to_int(candidate_id) else None

    if not el or not cand or cand.election_id != el.id:
        return jsonify({'error': 'Invalid election or candidate.'}), 400

    if el.status != 'ACTIVE':
        return jsonify({'error': 'Voting for this election is closed.'}), 400

    now = local_now()
    opens_at, closes_at = parse_local_datetime(el.starts_at), parse_local_datetime(el.ends_at)
    if opens_at and now < opens_at:
        return jsonify({'error': f'Voting has not started yet. It opens at {el.starts_at.replace("T", " ")}.'}), 400
    if closes_at and now > closes_at:
        return jsonify({'error': 'The voting window for this election has ended.'}), 400

    membership = Membership.query.filter_by(member_id=member.id, ref_code=el.ref_code, status='ACTIVE').first()
    if not membership:
        return jsonify({'error': 'Only active organization members can vote.'}), 403

    if el.require_financial_clearance:
        owed = compute_member_org_debt(member.id, el.ref_code)
        if owed > 0.01:
            return jsonify({
                'error': f'Financial clearance required: You have ₦{owed:,.2f} in unpaid dues/fines. Settle your balance to unlock voting.'
            }), 403

    existing = ElectionVote.query.filter_by(
        election_id=el.id,
        position=cand.position,
        member_id=member.id
    ).first()
    if existing:
        return jsonify({'error': f'You have already cast your vote for {cand.position}.'}), 400

    vote = ElectionVote(
        election_id=el.id,
        candidate_id=cand.id,
        position=cand.position,
        member_id=member.id
    )
    db.session.add(vote)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'error': f'You have already cast your vote for {cand.position}.'}), 400

    return jsonify({'message': f'Vote recorded for {cand.full_name} ({cand.position})!'}), 201


# -------------------------------------------------------------
# SUPER ADMIN (PLATFORM OWNER)
# -------------------------------------------------------------
def require_super_admin():
    """Return SuperAdmin or None; clears bad session."""
    sid = session.get('super_admin_id')
    if not sid:
        return None
    admin = db.session.get(SuperAdmin, sid)
    if not admin:
        session.pop('super_admin_id', None)
        return None
    return admin


@app.route('/super/signup', methods=['GET', 'POST'])
def super_signup():
    """
    First-time platform owner setup.
    Only allowed when NO SuperAdmin exists yet (sole owner lock).
    """
    if SuperAdmin.query.first():
        flash("Super admin already exists. Please log in.", "warning")
        return redirect(url_for('super_login'))

    if request.method == 'GET':
        return render_template('super_signup.html')

    if not check_rate_limit('super_signup', max_requests=5, window_seconds=300):
        return render_template('super_signup.html', error="Too many attempts. Please wait a few minutes.")

    full_name = (request.form.get('full_name') or '').strip()
    email = (request.form.get('email') or '').strip().lower()
    password = request.form.get('password') or ''
    confirm = request.form.get('confirm_password') or ''
    setup_key = (request.form.get('setup_key') or '').strip()

    expected_key = (os.environ.get('SUPER_SETUP_KEY') or '').strip()
    if not expected_key:
        return render_template('super_signup.html', error="SUPER_SETUP_KEY is not configured on the server.")
    if not hmac.compare_digest(setup_key, expected_key):
        return render_template('super_signup.html', error="Invalid setup key.")

    if not all([full_name, email, password, confirm]):
        return render_template('super_signup.html', error="All fields are required.")

    if password != confirm:
        return render_template('super_signup.html', error="Passwords do not match.")

    if len(password) < 8:
        return render_template('super_signup.html', error="Password must be at least 8 characters.")

    if SuperAdmin.query.filter_by(email=email).first():
        return render_template('super_signup.html', error="Email already registered.")

    admin = SuperAdmin(
        full_name=full_name,
        email=email,
        password_hash=generate_password_hash(password),
    )
    db.session.add(admin)
    db.session.commit()

    session['super_admin_id'] = admin.id
    flash("Platform owner account created.", "success")
    return redirect(url_for('super_dashboard'))


@app.route('/super/login', methods=['GET', 'POST'])
def super_login():
    if require_super_admin():
        return redirect(url_for('super_dashboard'))

    if request.method == 'GET':
        return render_template('super_login.html')

    if not check_rate_limit('super_login', max_requests=10, window_seconds=60):
        return render_template('super_login.html', error="Too many login attempts. Please wait a minute.")

    email = (request.form.get('email') or '').strip().lower()
    password = request.form.get('password') or ''

    if not email or not password:
        return render_template('super_login.html', error="Email and password required.")

    admin = SuperAdmin.query.filter(db.func.lower(SuperAdmin.email) == email).first()
    if not admin or not check_password_hash(admin.password_hash, password):
        return render_template('super_login.html', error="Invalid email or password.")

    admin.last_login = datetime.utcnow()
    db.session.commit()
    session['super_admin_id'] = admin.id
    return redirect(url_for('super_dashboard'))


@app.route('/super/logout')
def super_logout():
    session.pop('super_admin_id', None)
    return redirect(url_for('super_login'))


@app.route('/super/dashboard')
def super_dashboard():
    admin = require_super_admin()
    if not admin:
        return redirect(url_for('super_login'))

    total_orgs = db.session.query(OrgRep.ref_code).distinct().count()
    total_admins = OrgRep.query.count()
    total_members = Member.query.count()
    total_memberships = Membership.query.filter_by(status='ACTIVE').count()
    total_dues = Due.query.count()
    total_fines = Fine.query.count()
    total_payments = Payment.query.filter_by(status='SUCCESS').count()
    total_revenue = db.session.query(
        db.func.coalesce(db.func.sum(Payment.amount_paid), 0)
    ).filter_by(status='SUCCESS').scalar() or 0
    total_fees = db.session.query(
        db.func.coalesce(db.func.sum(Payment.service_fee), 0)
    ).filter_by(status='SUCCESS').scalar() or 0
    pending_messages = SupportMessage.query.filter_by(status='PENDING').count()
    pending_invites = AdminInvite.query.filter_by(is_used=False).count()
    pending_bank_changes = AccountChangeRequest.query.filter_by(status='PENDING').count()

    orgs_raw = db.session.query(
        OrgRep.ref_code,
        OrgRep.org_name,
        OrgRep.org_type,
        OrgRep.bank_name,
        OrgRep.account_number,
        OrgRep.account_name,
    ).group_by(
        OrgRep.ref_code,
        OrgRep.org_name,
        OrgRep.org_type,
        OrgRep.bank_name,
        OrgRep.account_number,
        OrgRep.account_name,
    ).order_by(OrgRep.ref_code).all()

    admin_counts, member_counts = org_count_maps()
    collected_by_org = dict(
        db.session.query(Payment.ref_code, db.func.coalesce(db.func.sum(Payment.amount_paid), 0))
        .filter(Payment.status == 'SUCCESS')
        .group_by(Payment.ref_code).all()
    )
    organizations = []
    for o in orgs_raw:
        admin_count = admin_counts.get(o.ref_code, 0)
        member_count = member_counts.get(o.ref_code, 0)
        pay_sum = collected_by_org.get(o.ref_code, 0) or 0
        organizations.append({
            'ref_code': o.ref_code,
            'org_name': o.org_name,
            'org_type': o.org_type,
            'bank_name': o.bank_name,
            'account_number': o.account_number,
            'account_name': o.account_name,
            'admin_count': admin_count,
            'member_count': member_count,
            'collected': float(pay_sum),
        })

    recent_payments = (
        Payment.query.filter_by(status='SUCCESS')
        .order_by(Payment.paid_at.desc())
        .limit(15)
        .all()
    )
    recent_members = Member.query.order_by(Member.created_at.desc()).limit(10).all()

    return render_template(
        'super_dashboard.html',
        admin=admin,
        total_orgs=total_orgs,
        total_admins=total_admins,
        total_members=total_members,
        total_memberships=total_memberships,
        total_dues=total_dues,
        total_fines=total_fines,
        total_payments=total_payments,
        total_revenue=float(total_revenue),
        total_fees=float(total_fees),
        pending_messages=pending_messages,
        pending_invites=pending_invites,
        pending_bank_changes=pending_bank_changes,
        organizations=organizations,
        recent_payments=recent_payments,
        recent_members=recent_members,
    )


# -------------------------------------------------------------
# SUPER ADMIN — MANAGE USERS (MEMBERS & ORG ADMINS)
# -------------------------------------------------------------
@app.route('/api/super/members/<int:member_id>/toggle', methods=['POST'])
def super_toggle_member(member_id):
    if not require_super_admin():
        return jsonify({"error": "Unauthorized"}), 401

    member = db.session.get(Member, member_id)
    if not member:
        return jsonify({"error": "Member not found"}), 404

    member.is_active = not bool(member.is_active)
    db.session.commit()
    status = "activated" if member.is_active else "deactivated"
    return jsonify({
        "message": f"Member {member.full_name} {status}.",
        "is_active": member.is_active
    }), 200


@app.route('/api/super/members/<int:member_id>', methods=['PUT'])
def super_edit_member(member_id):
    if not require_super_admin():
        return jsonify({"error": "Unauthorized"}), 401

    member = db.session.get(Member, member_id)
    if not member:
        return jsonify({"error": "Member not found"}), 404

    data = request.get_json() or {}
    full_name = (data.get('full_name') or '').strip()
    email = (data.get('email') or '').strip().lower()
    phone = (data.get('phone_number') or '').strip()
    lga = (data.get('local_government') or '').strip()
    state = (data.get('state_of_origin') or '').strip()
    address = (data.get('residential_address') or '').strip()

    if not all([full_name, email, phone]):
        return jsonify({"error": "Name, email and phone are required"}), 400

    other = Member.query.filter(Member.email == email, Member.id != member_id).first()
    if other:
        return jsonify({"error": "Email already in use by another member"}), 400
    other = Member.query.filter(Member.phone_number == phone, Member.id != member_id).first()
    if other:
        return jsonify({"error": "Phone already in use by another member"}), 400

    member.full_name = full_name
    member.email = email
    member.phone_number = phone
    if lga:
        member.local_government = lga
    if state:
        member.state_of_origin = state
    if address:
        member.residential_address = address

    new_pw = data.get('password') or ''
    if new_pw:
        pw_err = password_error(new_pw)
        if pw_err:
            return jsonify({"error": pw_err}), 400
        member.password_hash = generate_password_hash(new_pw)

    db.session.commit()
    return jsonify({"message": f"Member {member.full_name} updated."}), 200


@app.route('/api/super/members/<int:member_id>', methods=['DELETE'])
def super_delete_member(member_id):
    if not require_super_admin():
        return jsonify({"error": "Unauthorized"}), 401

    member = db.session.get(Member, member_id)
    if not member:
        return jsonify({"error": "Member not found"}), 404

    name = member.full_name
    pic_file = member.picture_filename

    # Delete children before parents so FK constraints hold on PostgreSQL:
    # payments reference fines/donations; offline requests reference fines.
    offline_proofs = [r.proof_filename for r in OfflinePaymentRequest.query.filter_by(member_id=member_id).all()]
    OfflinePaymentRequest.query.filter_by(member_id=member_id).delete()
    Payment.query.filter_by(member_id=member_id).delete()
    ElectionVote.query.filter_by(member_id=member_id).delete()
    Membership.query.filter_by(member_id=member_id).delete()
    Fine.query.filter_by(member_id=member_id).delete()
    Donation.query.filter_by(member_id=member_id).delete()
    SupportMessage.query.filter_by(member_id=member_id).delete()
    PasswordResetToken.query.filter_by(user_type='member', user_id=member_id).delete()

    db.session.delete(member)
    db.session.commit()

    remove_upload(pic_file)
    for proof in offline_proofs:
        remove_upload(proof)

    return jsonify({"message": f"Member {name} permanently deleted."}), 200


@app.route('/api/super/admins/<int:admin_id>/toggle', methods=['POST'])
def super_toggle_admin(admin_id):
    if not require_super_admin():
        return jsonify({"error": "Unauthorized"}), 401

    rep = db.session.get(OrgRep, admin_id)
    if not rep:
        return jsonify({"error": "Admin not found"}), 404

    rep.is_active = not bool(rep.is_active)
    db.session.commit()
    status = "activated" if rep.is_active else "deactivated"
    return jsonify({
        "message": f"Admin {rep.full_name} ({rep.ref_code}) {status}.",
        "is_active": rep.is_active
    }), 200


@app.route('/api/super/admins/<int:admin_id>', methods=['PUT'])
def super_edit_admin(admin_id):
    if not require_super_admin():
        return jsonify({"error": "Unauthorized"}), 401

    rep = db.session.get(OrgRep, admin_id)
    if not rep:
        return jsonify({"error": "Admin not found"}), 404

    data = request.get_json() or {}
    full_name = (data.get('full_name') or '').strip()
    email = (data.get('email') or '').strip().lower()
    phone = (data.get('phone_number') or '').strip()
    position = (data.get('position_held') or '').strip()
    org_name = (data.get('org_name') or '').strip()
    org_type = (data.get('org_type') or '').strip()

    if not all([full_name, email, phone]):
        return jsonify({"error": "Name, email and phone are required"}), 400

    other = OrgRep.query.filter(OrgRep.email == email, OrgRep.id != admin_id).first()
    if other:
        return jsonify({"error": "Email already in use by another admin"}), 400

    rep.full_name = full_name
    rep.email = email
    rep.phone_number = phone
    if position:
        rep.position_held = position

    if org_name or org_type:
        new_org_name = org_name or rep.org_name
        new_org_type = org_type or rep.org_type
        OrgRep.query.filter_by(ref_code=rep.ref_code).update({
            'org_name': new_org_name,
            'org_type': new_org_type
        })
        Membership.query.filter_by(ref_code=rep.ref_code).update({
            'org_name': new_org_name,
            'org_type': new_org_type
        })
        AdminInvite.query.filter_by(ref_code=rep.ref_code).update({
            'org_name': new_org_name,
            'org_type': new_org_type
        })

    new_pw = data.get('password') or ''
    if new_pw:
        pw_err = password_error(new_pw)
        if pw_err:
            return jsonify({"error": pw_err}), 400
        rep.password_hash = generate_password_hash(new_pw)

    db.session.commit()
    return jsonify({"message": f"Admin {rep.full_name} updated."}), 200


@app.route('/api/super/admins/<int:admin_id>', methods=['DELETE'])
def super_delete_admin(admin_id):
    if not require_super_admin():
        return jsonify({"error": "Unauthorized"}), 401

    rep = db.session.get(OrgRep, admin_id)
    if not rep:
        return jsonify({"error": "Admin not found"}), 404

    name = rep.full_name
    ref = rep.ref_code
    was_primary = bool(rep.is_primary)

    successor = (
        OrgRep.query.filter(OrgRep.ref_code == ref, OrgRep.id != admin_id)
        .order_by(OrgRep.is_primary.desc(), OrgRep.id)
        .first()
    )

    if successor:
        # Preserve the organisation's financial ledger: hand authored records to a remaining admin.
        Expense.query.filter_by(recorded_by_id=admin_id).update({'recorded_by_id': successor.id})
        OfflinePaymentRequest.query.filter_by(recorded_by_id=admin_id).update({'recorded_by_id': successor.id})
        AccountChangeRequest.query.filter_by(requested_by_id=admin_id).update({'requested_by_id': successor.id})
        if was_primary:
            successor.is_primary = True
    else:
        # Last admin of the org: their authored records cannot be reassigned.
        for exp in Expense.query.filter_by(recorded_by_id=admin_id).all():
            remove_upload(exp.document_filename)
        Expense.query.filter_by(recorded_by_id=admin_id).delete()
        OfflinePaymentRequest.query.filter_by(recorded_by_id=admin_id).delete()
        AccountChangeRequest.query.filter_by(requested_by_id=admin_id).delete()

    Expense.query.filter_by(approved_by_id=admin_id).update({'approved_by_id': None})
    OfflinePaymentRequest.query.filter_by(approved_by_id=admin_id).update({'approved_by_id': None})
    AccountChangeRequest.query.filter_by(approved_by_id=admin_id).update({'approved_by_id': None})
    PasswordResetToken.query.filter_by(user_type='admin', user_id=admin_id).delete()

    db.session.delete(rep)
    db.session.commit()

    extra = ""
    if not successor:
        extra = f" (No admins left for {ref} — the organization has no executives.)"
    elif was_primary:
        extra = f" Primary role passed to {successor.full_name}."

    return jsonify({"message": f"Admin {name} deleted.{extra}"}), 200


@app.route('/super/users')
def super_users_page():
    """Full member + admin management page."""
    admin = require_super_admin()
    if not admin:
        return redirect(url_for('super_login'))

    members = Member.query.order_by(Member.created_at.desc()).all()
    org_admins = OrgRep.query.order_by(OrgRep.ref_code, OrgRep.id).all()

    return render_template(
        'super_users.html',
        admin=admin,
        members=members,
        org_admins=org_admins,
    )


if __name__ == '__main__':
    app.run(debug=os.environ.get('FLASK_DEBUG', 'false').lower() in ('true', '1', 'yes'))
