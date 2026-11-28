def _super(app):
    c = app.test_client()
    r = c.post('/super/signup', data={'full_name': 'Owner', 'email': 'own@example.com', 'password': 'ownerpass1',
                                      'confirm_password': 'ownerpass1', 'setup_key': 'setup-key'})
    assert r.status_code == 302
    return c


def test_super_pages(app, org):
    s = _super(app)
    assert s.get('/super/dashboard').status_code == 200
    assert s.get('/super/users').status_code == 200


def test_super_delete_member_with_history(app, org, member, m):
    admin, ref = org
    _, member_id = member
    admin.post('/api/admin/fines/issue', json={'member_ids': [member_id], 'title': 'F', 'reason': 'r', 'amount': 10})
    s = _super(app)
    assert s.delete(f'/api/super/members/{member_id}').status_code == 200


def test_super_delete_admin_keeps_ledger(app, m):
    from test_admin import _two_admin_org
    admin, co, ref = _two_admin_org(app, m)
    admin.post('/api/admin/expenses/create', data={'title': 'Hall', 'amount': '1000'})
    s = _super(app)
    with app.app_context():
        primary_id = m.OrgRep.query.filter_by(email='ada@example.com').one().id
    assert s.delete(f'/api/super/admins/{primary_id}').status_code == 200
    with app.app_context():
        assert m.Expense.query.count() == 1
        assert m.OrgRep.query.filter_by(email='co@example.com').one().is_primary


def test_super_signup_locked_after_first(app):
    _super(app)
    r = app.test_client().get('/super/signup')
    assert r.status_code == 302
