"""Application configuration, read once from the environment."""
import os
import secrets

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # pragma: no cover
    pass


def env_flag(name, default='false'):
    return (os.environ.get(name, default) or '').strip().lower() in ('true', '1', 'yes', 'on')


BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

IS_PRODUCTION = (
    os.environ.get('FLASK_ENV') == 'production'
    or env_flag('PRODUCTION')
    or bool(os.environ.get('DYNO') or os.environ.get('RENDER'))
)

# Business rules
MIN_PASSWORD_LENGTH = 8
INVITE_TTL_DAYS = 7
APP_TIMEZONE = os.environ.get('APP_TIMEZONE', 'Africa/Lagos')

# Uploads
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'pdf'}
ALLOWED_IMAGE_EXTENSIONS = {'png', 'jpg', 'jpeg'}
PRIVATE_FILE_PREFIXES = ('doc_', 'exp_', 'off_', 'CLX-')

# Paystack
PAYSTACK_SECRET_KEY = os.environ.get('PAYSTACK_SECRET_KEY', '')
PAYSTACK_PUBLIC_KEY = os.environ.get('PAYSTACK_PUBLIC_KEY', '')


def _database_url():
    url = os.environ.get('DATABASE_URL', 'sqlite:///aero.db')
    if url.startswith('postgres://'):  # Heroku/Render legacy scheme
        url = url.replace('postgres://', 'postgresql://', 1)
    return url


def _secret_key():
    key = os.environ.get('SECRET_KEY')
    if key:
        return key
    if IS_PRODUCTION:
        raise RuntimeError('SECRET_KEY must be set in production (sessions and signed links depend on it).')
    print('WARNING: SECRET_KEY not set — using an ephemeral key. Sessions will reset on every restart.')
    return secrets.token_hex(32)


class Config:
    SECRET_KEY = _secret_key()
    MAX_CONTENT_LENGTH = int(os.environ.get('MAX_CONTENT_LENGTH', 10 * 1024 * 1024))

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = env_flag('SESSION_COOKIE_SECURE', 'true' if IS_PRODUCTION else 'false')
    PREFERRED_URL_SCHEME = 'https' if IS_PRODUCTION else 'http'

    SQLALCHEMY_DATABASE_URI = _database_url()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {'pool_pre_ping': True}

    PAYSTACK_PUBLIC_KEY = PAYSTACK_PUBLIC_KEY

    # Mail (Gmail App Password — spaces stripped for SMTP)
    MAIL_SERVER = os.environ.get('MAIL_SERVER', 'smtp.gmail.com')
    MAIL_PORT = int(os.environ.get('MAIL_PORT', 587))
    MAIL_USE_TLS = env_flag('MAIL_USE_TLS', 'true')
    MAIL_USE_SSL = env_flag('MAIL_USE_SSL', 'false')
    MAIL_USERNAME = os.environ.get('ADMIN_EMAIL', '')
    MAIL_PASSWORD = (os.environ.get('MAIL_PASSWORD', '') or '').replace(' ', '')
    MAIL_DEFAULT_SENDER = os.environ.get('ADMIN_EMAIL', '') or 'noreply@clearyx.com'
    ADMIN_RECEIVER_EMAIL = os.environ.get('ADMIN_RECEIVER_EMAIL') or os.environ.get('ADMIN_EMAIL', '')

    # Uploads: local folders by default; S3-compatible bucket when STORAGE_BUCKET is set.
    PUBLIC_UPLOAD_FOLDER = os.environ.get('PUBLIC_UPLOAD_FOLDER') or os.path.join(BASE_DIR, 'static', 'uploads')
    PRIVATE_UPLOAD_FOLDER = os.environ.get('PRIVATE_UPLOAD_FOLDER') or os.path.join(BASE_DIR, 'instance', 'private_uploads')

    # Rate limiting backend (memory:// per process, or redis://... shared across workers)
    RATELIMIT_STORAGE_URI = os.environ.get('RATELIMIT_STORAGE_URI') or os.environ.get('REDIS_URL') or 'memory://'
