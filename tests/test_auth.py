from conftest import ORG_BASE


def test_register_rejects_short_password(client):
    r = client.post('/api/register', json={**ORG_BASE, 'password': 'short'})
    assert r.status_code == 400 and '8' in r.get_json()['error']


def test_register_rejects_duplicate_email_case_insensitive(app, org):
    r = app.test_client().post('/api/register', json={**ORG_BASE, 'email': 'ADA@example.com'})
    assert r.status_code == 400


def test_admin_login_logout(app, org):
    c = app.test_client()
    r = c.post('/login', data={'email': 'ada@example.com', 'password': 'longenough1'})
    assert r.status_code == 302 and r.headers['Location'].endswith('/dashboard')
    c.get('/logout')
    assert c.get('/dashboard').status_code == 302


def test_cross_origin_post_blocked(org):
    admin, _ = org
    assert admin.post('/api/admin/toggle-financial-transparency', headers={'Origin': 'https://evil.example'}).status_code == 403
    assert admin.post('/api/admin/toggle-financial-transparency', headers={'Origin': 'http://localhost'}).status_code == 200


def test_open_redirect_blocked(app, member):
    c = app.test_client()
    r = c.post('/members/login?next=//evil.example', data={'identifier': 'mo@example.com', 'password': 'memberpass1'})
    assert r.status_code == 302 and 'evil' not in r.headers['Location']


def test_safe_next_honoured(app, member):
    c = app.test_client()
    r = c.post('/members/login', data={'identifier': 'mo@example.com', 'password': 'memberpass1',
                                       'next': '/members/dashboard?join_ref=CLX-ABC123'})
    assert r.headers['Location'].endswith('join_ref=CLX-ABC123')


def test_login_rate_limited(app, org):
    c = app.test_client()
    codes = [c.post('/login', data={'email': 'x@y.z', 'password': 'nope'}).data for _ in range(14)]
    assert b'Too many login attempts' in codes[-1]


def test_password_reset_flow(app, member, m):
    c = app.test_client()
    assert c.post('/api/forgot-password', json={'email': 'mo@example.com', 'user_type': 'member'}).status_code == 200
    with app.app_context():
        token = m.PasswordResetToken.query.first().token
    r = c.post('/api/reset-password', json={'token': token, 'password': 'brandnewpw1', 'confirm_password': 'brandnewpw1'})
    assert r.status_code == 200
    r = c.post('/members/login', data={'identifier': 'mo@example.com', 'password': 'brandnewpw1'})
    assert r.status_code == 302


def test_password_change_signs_out_other_sessions(app, member):
    mc, _ = member
    other = app.test_client()
    other.post('/members/login', data={'identifier': 'mo@example.com', 'password': 'memberpass1'})
    assert other.get('/members/dashboard').status_code == 200
    r = mc.post('/api/members/change-password', json={'current_password': 'memberpass1', 'new_password': 'anotherpw12'})
    assert r.status_code == 200
    assert other.get('/members/dashboard').status_code == 302  # old session revoked
    assert mc.get('/members/dashboard').status_code == 200    # current session kept


def test_invite_expires(app, org, m):
    admin, ref = org
    admin.post('/api/invite-admin', json={'full_name': 'Co', 'email': 'co@example.com', 'phone_number': '1', 'position_held': 'VP'})
    from datetime import timedelta
    from clearyx.models import utcnow
    with app.app_context():
        inv = m.AdminInvite.query.first()
        inv.created_at = utcnow() - timedelta(days=8)
        m.db.session.commit()
        token = inv.token
    r = app.test_client().get(f'/accept-invite/{token}')
    assert b'expired' in r.data
