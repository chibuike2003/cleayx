"""Authentication, request guards and small security helpers."""
import hashlib
import hmac
import os
from datetime import datetime, timedelta
from urllib.parse import urlparse

from flask import abort, current_app, jsonify, request, session

from . import config
from .extensions import db
from .models import utcnow

try:
    from zoneinfo import ZoneInfo
    APP_TZ = ZoneInfo(config.APP_TIMEZONE)
except Exception:  # pragma: no cover - tzdata missing
    APP_TZ = None


# -------------------------------------------------------------
# Generic helpers
# -------------------------------------------------------------
def client_ip():
    """Client IP as resolved by ProxyFix (falls back to loopback outside a request)."""
    try:
        return request.remote_addr or '127.0.0.1'
    except RuntimeError:
        return '127.0.0.1'


def password_error(password):
    """Return a user-facing error if the password is too weak, else None."""
    if len(password or '') < config.MIN_PASSWORD_LENGTH:
        return f"Your password must have at least {config.MIN_PASSWORD_LENGTH} characters."
    return None


def is_valid_nuban(value):
    return bool(value) and len(value) == 10 and value.isdigit()


def to_int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def clearance_signature(ref_code, member_id):
    """Unforgeable token so public clearance pages cannot be enumerated by member ID."""
    msg = f"clearance:{(ref_code or '').upper()}:{int(member_id)}".encode()
    return hmac.new(current_app.config['SECRET_KEY'].encode(), msg, hashlib.sha256).hexdigest()[:24]


def safe_next_url(target):
    """Only allow same-site relative redirects (prevents open redirects)."""
    if not target or not target.startswith('/') or target.startswith('//') or '\\' in target:
        return None
    return target


def local_now():
    """Current wall-clock time in the platform timezone (naive), for comparing datetime-local inputs."""
    if APP_TZ is None:
        return utcnow() + timedelta(hours=1)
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


# -------------------------------------------------------------
# Sessions
# Each account has a session_version; changing a password bumps it, which signs out every other
# browser holding an old cookie (cookie sessions can't otherwise be revoked).
# -------------------------------------------------------------
_SESSION_KEYS = {
    'rep': ('rep_id', 'rep_sv'),
    'member': ('member_id', 'member_sv'),
    'super': ('super_admin_id', 'super_sv'),
}


def login_user(kind, user):
    id_key, ver_key = _SESSION_KEYS[kind]
    session[id_key] = user.id
    session[ver_key] = user.session_version or 0


def logout_user(kind):
    for key in _SESSION_KEYS[kind]:
        session.pop(key, None)
    if kind == 'rep':
        session.pop('admin_id', None)  # legacy key


def _load(kind, model, extra_ok=lambda u: True):
    id_key, ver_key = _SESSION_KEYS[kind]
    user_id = session.get(id_key) or (session.get('admin_id') if kind == 'rep' else None)
    if not user_id:
        return None
    user = db.session.get(model, user_id)
    if not user or not extra_ok(user) or (session.get(ver_key) or 0) != (user.session_version or 0):
        logout_user(kind)
        return None
    return user


def get_active_rep():
    """Return the logged-in, active OrgRep or None."""
    from .models import OrgRep
    return _load('rep', OrgRep, lambda u: u.is_active is not False)


def get_active_member():
    """Return the logged-in, active Member or None."""
    from .models import Member
    return _load('member', Member, lambda u: u.is_active is not False)


def require_super_admin():
    """Return the logged-in SuperAdmin or None."""
    from .models import SuperAdmin
    return _load('super', SuperAdmin)


def bump_session_version(user, keep_current_kind=None):
    """Invalidate all other sessions for `user`; optionally keep the current browser signed in."""
    user.session_version = (user.session_version or 0) + 1
    if keep_current_kind:
        session[_SESSION_KEYS[keep_current_kind][1]] = user.session_version


# -------------------------------------------------------------
# Request guards (registered in create_app)
# -------------------------------------------------------------
CSRF_EXEMPT_PATHS = {'/api/webhooks/paystack'}


def enforce_same_origin_for_unsafe_methods():
    """Defence-in-depth CSRF guard: state-changing requests must originate from this site.

    Browsers attach an Origin (or at least a Referer) header to cross-site POST/PUT/DELETE requests,
    so rejecting mismatches blocks forged form/fetch submissions without per-form tokens.
    """
    if request.method in ('GET', 'HEAD', 'OPTIONS') or request.path in CSRF_EXEMPT_PATHS:
        return None
    source = request.headers.get('Origin') or request.headers.get('Referer')
    if not source:
        return None  # Non-browser clients (curl, tests) — session cookie still required for auth.
    parsed = urlparse(source)
    if parsed.netloc and parsed.netloc != request.host:
        if request.path.startswith('/api/'):
            return jsonify({'error': 'This request could not be completed. Kindly refresh the page and try again.'}), 403
        abort(403)
    return None


def block_public_access_to_private_uploads():
    """Legacy proof documents were saved under /static/uploads; never serve them publicly."""
    if request.path.startswith('/static/uploads/'):
        if os.path.basename(request.path).startswith(config.PRIVATE_FILE_PREFIXES):
            abort(404)
    return None


CONTENT_SECURITY_POLICY = "; ".join([
    "default-src 'self'",
    # Inline handlers are still used by templates, so 'unsafe-inline' is required for now; sources stay pinned.
    "script-src 'self' 'unsafe-inline' https://js.paystack.co",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src 'self' data: https://fonts.gstatic.com",
    "img-src 'self' data: blob: https:",
    "connect-src 'self' https://api.paystack.co",
    "frame-src https://checkout.paystack.com https://js.paystack.co",
    "form-action 'self'",
    "base-uri 'self'",
    "object-src 'none'",
    "frame-ancestors 'self'",
])


def set_security_headers(response):
    """Apply baseline security headers to every response."""
    h = response.headers
    h.setdefault('X-Content-Type-Options', 'nosniff')
    h.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    h.setdefault('X-Frame-Options', 'SAMEORIGIN')
    h.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=(), payment=(self "https://checkout.paystack.com")')
    if response.mimetype == 'text/html':
        h.setdefault('Content-Security-Policy', CONTENT_SECURITY_POLICY)
    if request.is_secure:
        h.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
    if request.path.startswith(('/api/', '/admin', '/dashboard', '/members', '/super', '/uploads/')):
        h.setdefault('Cache-Control', 'no-store')
    return response
