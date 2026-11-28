import json

from conftest import register_org


def test_clearance_requires_signature(app, org, member):
    _, ref = org
    _, member_id = member
    anon = app.test_client()
    assert b'Mo Member' not in anon.get(f'/verify/clearance/{ref}/{member_id}').data
    from clearyx.security import clearance_signature
    with app.app_context():
        sig = clearance_signature(ref, member_id)
    assert b'Mo Member' in anon.get(f'/verify/clearance/{ref}/{member_id}?sig={sig}').data


def test_directory_hides_bank_details_and_unlisted_orgs(app, org, member):
    mc, _ = member
    register_org(app, email='hidden@example.com', org_name='Hidden Society', account_number='9999999999')
    page = mc.get('/members/dashboard').data
    assert b'0123456789' not in page and b'9999999999' not in page
    assert b'Hidden Society' not in page


def test_listed_org_appears_in_directory(app, org, member):
    admin, _ = org
    other_admin, _ = register_org(app, email='pub@example.com', org_name='Public Guild')
    assert other_admin.post('/api/admin/toggle-directory-listing').status_code == 200
    mc, _ = member
    assert b'Public Guild' in mc.get('/members/dashboard').data


def test_member_data_export(org, member):
    mc, _ = member
    r = mc.get('/members/data-export.json')
    assert r.status_code == 200 and 'attachment' in r.headers['Content-Disposition']
    data = json.loads(r.data)
    assert data['profile']['email'] == 'mo@example.com' and data['memberships']


def test_member_self_delete(app, org, member, m):
    mc, member_id = member
    assert mc.post('/api/members/delete-account', json={'password': 'wrongpass'}).status_code == 400
    assert mc.post('/api/members/delete-account', json={'password': 'memberpass1'}).status_code == 200
    with app.app_context():
        tomb = m.db.session.get(m.Member, member_id)
        assert tomb.email != 'mo@example.com' and tomb.full_name == 'Deleted member' and not tomb.is_active
        assert m.Membership.query.filter_by(member_id=member_id).count() == 0
    assert mc.get('/members/dashboard').status_code == 302
    assert app.test_client().post('/members/login', data={'identifier': 'mo@example.com', 'password': 'memberpass1'}).status_code == 200


def test_login_alert_only_from_new_ip(app, member):
    c = app.test_client()
    app.sent_emails.clear()
    c.post('/members/login', data={'identifier': 'mo@example.com', 'password': 'memberpass1'}, environ_base={'REMOTE_ADDR': '10.0.0.1'})
    first = len(app.sent_emails)
    c2 = app.test_client()
    c2.post('/members/login', data={'identifier': 'mo@example.com', 'password': 'memberpass1'}, environ_base={'REMOTE_ADDR': '10.0.0.1'})
    assert len(app.sent_emails) == first  # same IP → no new alert
    c3 = app.test_client()
    c3.post('/members/login', data={'identifier': 'mo@example.com', 'password': 'memberpass1'}, environ_base={'REMOTE_ADDR': '10.0.0.2'})
    assert len(app.sent_emails) == first + 1


def test_qr_only_for_own_site(client):
    assert client.get('/qr.svg?data=http://localhost/verify/X').status_code == 200
    assert client.get('/qr.svg?data=https://evil.example/x').status_code == 400
