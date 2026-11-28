import io

from conftest import PDF, register_org


def _due(app, admin, ref, m, amount='5000'):
    admin.post('/api/admin/dues/create', json={'title': 'Dues', 'description': 'd', 'amount': amount, 'min_installment_pct': 'abc'})
    with app.app_context():
        return m.Due.query.filter_by(ref_code=ref).order_by(m.Due.id.desc()).first().id


def test_cannot_settle_another_orgs_fine(app, org, member, m):
    admin, ref = org
    _, member_id = member
    other_admin, other_ref = register_org(app, email='bob@example.com', org_name='Other')
    mc, _ = member
    mc.post('/api/members/join-org', json={'ref_code': other_ref})
    other_admin.post('/api/admin/fines/issue', json={'member_ids': [member_id], 'title': 'Late', 'reason': 'x', 'amount': 1000})
    with app.app_context():
        fine_id = m.Fine.query.filter_by(ref_code=other_ref).one().id
    r = admin.post('/api/admin/offline-payments/create', data={'member_id': member_id, 'item_key': f'fine:{fine_id}', 'amount': '1000', 'bank_ref': 'T'})
    assert r.status_code == 404
    r = admin.post('/api/admin/offline-payments/create', data={'member_id': member_id, 'item_key': 'due:abc', 'amount': '1', 'bank_ref': 'x'})
    assert r.status_code == 400


def test_offline_payment_private_proof(app, org, member, m):
    admin, ref = org
    mc, member_id = member
    due_id = _due(app, admin, ref, m)
    r = admin.post('/api/admin/offline-payments/create',
                   data={'member_id': member_id, 'item_key': f'due:{due_id}', 'amount': '5000', 'bank_ref': 'TRF',
                         'proof': (io.BytesIO(PDF), 'proof.pdf')}, content_type='multipart/form-data')
    assert r.status_code == 200, r.get_json()
    receipt = r.get_json()['receipt_id']
    with app.app_context():
        proof = m.OfflinePaymentRequest.query.one().proof_filename
    assert app.test_client().get(f'/static/uploads/{proof}').status_code == 404
    assert admin.get(f'/uploads/proof/{proof}').status_code == 200
    other_admin, _ = register_org(app, email='bob@example.com', org_name='Other')
    assert other_admin.get(f'/uploads/proof/{proof}').status_code == 404
    assert mc.get(f'/uploads/proof/{proof}').status_code == 401
    assert b'Authentic Clearyx receipt' in app.test_client().get(f'/verify/{receipt}').data
    # cleared member now sees a signed clearance link
    page = mc.get(f'/members/pay-dues/{ref}').data
    assert b'?sig=' in page
    # receipt data handed to the PDF script must be JSON numbers (so amounts get thousands separators)
    assert b'"amount_paid": 5000.0' in page


def test_fake_upload_rejected(app, org):
    admin, _ = org
    r = admin.post('/api/admin/expenses/create', data={'title': 'X', 'amount': '10', 'document': (io.BytesIO(b'nope'), 'r.pdf')},
                   content_type='multipart/form-data')
    assert r.status_code == 400


def test_admin_cannot_change_member_credentials(org, member):
    admin, _ = org
    _, member_id = member
    assert admin.post('/api/admin/members/edit', json={'member_id': member_id, 'email': 'evil@example.com'}).status_code == 400
    assert admin.post('/api/admin/members/edit', json={'member_id': member_id, 'member_tier': 'Executive'}).status_code == 200


def _two_admin_org(app, m):
    admin, ref = register_org(app)
    admin.post('/api/invite-admin', json={'full_name': 'Co Admin', 'email': 'co@example.com', 'phone_number': '2', 'position_held': 'VP'})
    with app.app_context():
        token = m.AdminInvite.query.one().token
    co = app.test_client()
    r = co.post(f'/accept-invite/{token}', data={'password': 'copassword1', 'confirm_password': 'copassword1'})
    assert r.status_code == 302
    return admin, co, ref


def test_verified_expense_delete_needs_second_admin(app, m):
    admin, co, ref = _two_admin_org(app, m)
    admin.post('/api/admin/expenses/create', data={'title': 'Hall', 'amount': '1000'})
    with app.app_context():
        exp_id = m.Expense.query.one().id
    assert co.post(f'/api/admin/expenses/verify/{exp_id}').status_code == 200
    r = admin.post(f'/api/admin/expenses/delete/{exp_id}')
    assert r.status_code == 202  # deletion requested, not performed
    with app.app_context():
        assert m.db.session.get(m.Expense, exp_id).status == 'PENDING_DELETION'
    assert admin.post(f'/api/admin/expenses/delete/{exp_id}').status_code == 400  # requester can't confirm
    assert co.post(f'/api/admin/expenses/delete/{exp_id}').status_code == 200
    with app.app_context():
        assert m.db.session.get(m.Expense, exp_id) is None


def test_due_delete_needs_second_admin(app, m):
    admin, co, ref = _two_admin_org(app, m)
    due_id = _due(app, admin, ref, m)
    assert admin.post(f'/api/admin/dues/delete/{due_id}').status_code == 202
    assert co.post(f'/api/admin/dues/delete/{due_id}').status_code == 200
    with app.app_context():
        assert m.db.session.get(m.Due, due_id) is None


def test_single_admin_deletes_immediately(app, org, m):
    admin, ref = org
    due_id = _due(app, admin, ref, m)
    assert admin.post(f'/api/admin/dues/delete/{due_id}').status_code == 200


def test_audit_chain_detects_tampering(app, org, m):
    admin, ref = org
    admin.post('/api/admin/toggle-financial-transparency')
    admin.post('/api/admin/members/toggle-approval-mode')
    from clearyx.services.audit import verify_chain
    with app.app_context():
        assert verify_chain(ref) is None
        entry = m.AuditLog.query.filter_by(ref_code=ref).first()
        entry.details = 'rewritten history'
        m.db.session.commit()
        assert verify_chain(ref) == entry.id
    assert b'record of actions has been tampered with' in admin.get('/dashboard').data


def test_reminders_only_to_unpaid_applicable(app, org, member, m):
    admin, ref = org
    due_id = _due(app, admin, ref, m)
    app.sent_emails.clear()
    r = admin.post(f'/api/admin/dues/remind/{due_id}')
    assert r.status_code == 200 and '1 unpaid' in r.get_json()['message']
