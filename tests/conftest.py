"""Shared pytest fixtures: an isolated app + SQLite database per test, with email and Paystack stubbed."""
import io
import os
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP = tempfile.mkdtemp(prefix='clearyx-tests-')
os.environ.update({
    # Set TEST_DATABASE_URL to run the suite against PostgreSQL (CI does); defaults to SQLite.
    'DATABASE_URL': os.environ.get('TEST_DATABASE_URL') or f"sqlite:///{_TMP}/test.db",
    'SECRET_KEY': 'test-secret',
    'PAYSTACK_SECRET_KEY': 'sk_test_dummy',
    'PAYSTACK_PUBLIC_KEY': 'pk_test_dummy',
    'PRIVATE_UPLOAD_FOLDER': os.path.join(_TMP, 'private'),
    'PUBLIC_UPLOAD_FOLDER': os.path.join(_TMP, 'public'),
    'SUPER_SETUP_KEY': 'setup-key',
    'FLASK_ENV': 'development',
    'RATELIMIT_STORAGE_URI': 'memory://',
    'CLEARYX_SKIP_DB_INIT': '1',
})
for var in ('DYNO', 'RENDER', 'PRODUCTION', 'SENTRY_DSN', 'STORAGE_BUCKET', 'REDIS_URL'):
    os.environ.pop(var, None)

from app import app as flask_app  # noqa: E402
from clearyx.extensions import db  # noqa: E402
from clearyx import models  # noqa: E402

PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 64
PDF = b'%PDF-1.4 test document'


@pytest.fixture(autouse=True)
def app(monkeypatch):
    # Cheap password hashing keeps the suite fast; production uses Werkzeug's default (scrypt).
    import functools
    import werkzeug.security
    fast = functools.partial(werkzeug.security.generate_password_hash, method='pbkdf2:sha256:1000')
    for mod in ('auth', 'members', 'super'):
        monkeypatch.setattr(f'clearyx.blueprints.{mod}.generate_password_hash', fast, raising=False)
    monkeypatch.setattr('clearyx.services.erasure.generate_password_hash', fast)
    sent = []
    monkeypatch.setattr('clearyx.services.email.mail.send', lambda msg: sent.append(msg))
    flask_app.config.update(TESTING=True, MAIL_ASYNC=False)
    flask_app.sent_emails = sent
    from clearyx.services import ratelimit
    ratelimit.reset()
    with flask_app.app_context():
        db.drop_all()
        db.create_all()
    yield flask_app
    with flask_app.app_context():
        db.session.remove()


@pytest.fixture
def m():
    """The models module (Member, OrgRep, Payment, ...)."""
    return models


@pytest.fixture
def client(app):
    return app.test_client()


def make_client(app):
    return app.test_client()


ORG_BASE = dict(full_name='Ada Admin', email='ada@example.com', org_name='Test Union', org_type='Association',
                position_held='President', bank_name='Access Bank', account_number='0123456789',
                account_name='TEST UNION', phone_number='08030000000', password='longenough1')


def register_org(app, **overrides):
    c = app.test_client()
    r = c.post('/api/register', json={**ORG_BASE, **overrides})
    assert r.status_code == 201, r.get_data(as_text=True)
    return c, r.get_json()['ref_code']


MEMBER_BASE = dict(full_name='Mo Member', email='mo@example.com', phone_number='08031111111', local_government='Ikeja',
                   state_of_origin='Lagos', residential_address='1 Road', password='memberpass1',
                   confirm_password='memberpass1')


def signup_member(app, **overrides):
    c = app.test_client()
    data = {**MEMBER_BASE, **overrides, 'picture': (io.BytesIO(PNG), 'me.png')}
    r = c.post('/members/signup', data=data, content_type='multipart/form-data')
    assert r.status_code == 302, r.get_data(as_text=True)[:300]
    with app.app_context():
        member = models.Member.query.filter_by(email=data['email']).first()
        return c, member.id


@pytest.fixture
def org(app):
    return register_org(app)


@pytest.fixture
def member(app, org):
    admin_client, ref_code = org
    c, member_id = signup_member(app)
    r = c.post('/api/members/join-org', json={'ref_code': ref_code})
    assert r.status_code == 201
    return c, member_id
