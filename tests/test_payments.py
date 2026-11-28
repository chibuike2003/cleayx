"""Server-initialised Paystack payments: the server sets amount, subaccount and item; the browser can't."""
from decimal import Decimal

import pytest


class FakeResp:
    def __init__(self, data, status=200):
        self.status_code, self._data = status, data

    def json(self):
        return self._data


@pytest.fixture
def paystack(monkeypatch):
    """Stub Paystack: records initialize calls, answers verify with whatever `state` says."""
    state = {'init_calls': [], 'verify': {}}

    def fake_post(url, json=None, headers=None, timeout=None):
        assert 'transaction/initialize' in url
        state['init_calls'].append(json)
        return FakeResp({'status': True, 'data': {'access_code': 'AC_' + json['reference'], 'reference': json['reference']}})

    def fake_get(url, headers=None, timeout=None, params=None):
        ref = url.rsplit('/', 1)[-1]
        init = next(c for c in state['init_calls'] if c['reference'] == ref)
        tx = {'status': 'success', 'amount': init['amount'], 'currency': 'NGN', 'reference': ref,
              'subaccount': {'subaccount_code': init.get('subaccount')} if init.get('subaccount') else {},
              'metadata': init['metadata']}
        tx.update(state['verify'].get(ref, {}))
        return FakeResp({'status': True, 'data': tx})

    monkeypatch.setattr('clearyx.services.paystack.requests.post', fake_post)
    monkeypatch.setattr('clearyx.services.paystack.requests.get', fake_get)
    return state


@pytest.fixture
def due_id(app, org, m):
    admin, ref = org
    r = admin.post('/api/admin/dues/create', json={'title': 'Annual Dues', 'description': 'Yearly', 'amount': '5000.10',
                                                   'allow_installments': True, 'min_installment_pct': 50})
    assert r.status_code == 201
    with app.app_context():
        return m.Due.query.filter_by(ref_code=ref).first().id


def test_initialize_sets_server_side_amount(member, due_id, paystack):
    mc, _ = member
    r = mc.post('/api/payments/initialize', json={'type': 'due', 'due_id': due_id, 'amount': 1})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['access_code'].startswith('AC_')
    # Full balance (client "amount" ignored) + ₦300 fee, in kobo
    assert paystack['init_calls'][0]['amount'] == 530010


def test_full_flow_issues_receipt_once(app, member, due_id, paystack, m):
    mc, member_id = member
    ref = mc.post('/api/payments/initialize', json={'type': 'due', 'due_id': due_id}).get_json()['reference']
    r = mc.post('/api/payments/verify', json={'reference': ref})
    assert r.status_code == 200 and r.get_json()['receipt_id'].startswith('CLX-REC-')
    again = mc.post('/api/payments/verify', json={'reference': ref})
    assert again.get_json()['receipt_id'] == r.get_json()['receipt_id']
    with app.app_context():
        p = m.Payment.query.one()
        assert p.amount_paid == Decimal('5000.10') and isinstance(p.amount_paid, Decimal)
        assert p.service_fee == Decimal('300.00')


def test_installment_bounds_enforced(member, due_id, paystack):
    mc, _ = member
    r = mc.post('/api/payments/initialize', json={'type': 'due', 'due_id': due_id, 'installment_amount': '100'})
    assert r.status_code == 400
    r = mc.post('/api/payments/initialize', json={'type': 'due', 'due_id': due_id, 'installment_amount': '2600'})
    assert r.status_code == 200
    assert paystack['init_calls'][-1]['amount'] == 290000


def test_underpaid_transaction_rejected(member, due_id, paystack):
    mc, _ = member
    ref = mc.post('/api/payments/initialize', json={'type': 'due', 'due_id': due_id}).get_json()['reference']
    paystack['verify'][ref] = {'amount': 1000}
    assert mc.post('/api/payments/verify', json={'reference': ref}).status_code == 400


def test_wrong_subaccount_rejected(app, member, due_id, paystack, m, org):
    _, ref_code = org
    with app.app_context():
        o = m.Organization.query.filter_by(ref_code=ref_code).one()
        o.subaccount_code = 'ACCT_good'
        m.db.session.commit()
    mc, _ = member
    ref = mc.post('/api/payments/initialize', json={'type': 'due', 'due_id': due_id}).get_json()['reference']
    paystack['verify'][ref] = {'subaccount': {'subaccount_code': 'ACCT_evil'}}
    assert mc.post('/api/payments/verify', json={'reference': ref}).status_code == 400


def test_cannot_verify_someone_elses_reference(app, member, due_id, paystack):
    from conftest import signup_member
    mc, _ = member
    ref = mc.post('/api/payments/initialize', json={'type': 'due', 'due_id': due_id}).get_json()['reference']
    other, _ = signup_member(app, email='x@example.com', phone_number='0809')
    assert other.post('/api/payments/verify', json={'reference': ref}).status_code == 404


def test_unknown_or_malformed_reference(member, paystack):
    mc, _ = member
    assert mc.post('/api/payments/verify', json={'reference': '../../bank'}).status_code == 400
    assert mc.post('/api/payments/verify', json={'reference': 'CLX_unknown_ref'}).status_code == 404


def test_donation_minimum(member, paystack, org):
    mc, _ = member
    _, ref_code = org
    assert mc.post('/api/payments/initialize', json={'type': 'donation', 'ref_code': ref_code, 'amount': '50'}).status_code == 400
    assert mc.post('/api/payments/initialize', json={'type': 'donation', 'ref_code': ref_code, 'amount': '500', 'note': 'Hall'}).status_code == 200


def test_webhook_records_payment(app, member, due_id, paystack, m):
    import hashlib, hmac, json
    mc, _ = member
    ref = mc.post('/api/payments/initialize', json={'type': 'due', 'due_id': due_id}).get_json()['reference']
    init = paystack['init_calls'][-1]
    payload = json.dumps({'event': 'charge.success', 'data': {'reference': ref, 'status': 'success', 'amount': init['amount'],
                                                              'currency': 'NGN', 'subaccount': {}, 'metadata': init['metadata']}}).encode()
    sig = hmac.new(b'sk_test_dummy', payload, hashlib.sha512).hexdigest()
    c = app.test_client()
    assert c.post('/api/webhooks/paystack', data=payload, headers={'x-paystack-signature': 'bad', 'Content-Type': 'application/json'}).status_code == 401
    r = c.post('/api/webhooks/paystack', data=payload, headers={'x-paystack-signature': sig, 'Content-Type': 'application/json'})
    assert r.get_json()['status'] == 'processed'
    with app.app_context():
        assert m.Payment.query.count() == 1
