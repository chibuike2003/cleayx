"""Paystack payments.

Flow
----
1. POST /api/payments/initialize — the server works out what is owed, fixes the amount, platform fee and
   settlement subaccount, initialises the transaction with Paystack and stores a `PaymentIntent`.
   The browser only receives an access code to open the checkout; it cannot change the amount or payee.
2. The member pays in the Paystack popup.
3. POST /api/payments/verify (browser callback) and/or the Paystack webhook confirm the transaction
   against the stored intent and issue exactly one receipt.
"""
import hashlib
import hmac
import re
import secrets
import time

from flask import Blueprint, current_app, jsonify, request, url_for
from sqlalchemy.exc import IntegrityError

from .. import config
from ..extensions import db
from ..models import CENT, Donation, Due, Fine, Membership, OrgRep, Payment, PaymentIntent, utcnow
from ..security import get_active_member, to_int
from ..services import paystack
from ..services.email import send_email
from ..services.finance import (SERVICE_FEE, ZERO, generate_receipt_id, is_due_applicable_to_member,
                                org_by_ref, parse_money)
from ..services.ratelimit import check_rate_limit

bp = Blueprint('payments', __name__)

PAYSTACK_REF_RE = re.compile(r'^[A-Za-z0-9_.\-=]{6,100}$')
MIN_DONATION = parse_money('100')


class PaymentError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status


def _new_reference():
    return f"CLX_{int(time.time()):x}_{secrets.token_hex(8)}"


def _kobo(amount):
    return int((amount * 100).to_integral_value())


def _due_paid_so_far(member_id, due_id):
    total = ZERO
    for p in Payment.query.filter_by(member_id=member_id, due_id=due_id, status='SUCCESS').all():
        total += p.amount_paid or ZERO
    return total


def _quote(member, data):
    """Work out (organisation, item fields, base amount, note) for a payment request, server-side."""
    item_type = (data.get('type') or '').strip().lower()
    note = (data.get('note') or '').strip()[:300] or None

    if item_type == 'due':
        due = db.session.get(Due, to_int(data.get('due_id'))) if to_int(data.get('due_id')) else None
        if not due:
            raise PaymentError('Due not found.', 404)
        membership = Membership.query.filter_by(member_id=member.id, ref_code=due.ref_code, status='ACTIVE').first()
        if not membership or not is_due_applicable_to_member(due, membership):
            raise PaymentError('This due does not apply to you.', 403)
        remaining = max(ZERO, due.amount - _due_paid_so_far(member.id, due.id))
        if remaining <= CENT:
            raise PaymentError('This due is already fully paid.')
        base = remaining
        if data.get('installment_amount') not in (None, ''):
            if not due.allow_installments:
                raise PaymentError('This due must be paid in full.')
            try:
                requested = parse_money(data.get('installment_amount'))
            except ValueError as exc:
                raise PaymentError(str(exc))
            minimum = min(remaining, (due.amount * (due.min_installment_pct or 50) / 100).quantize(CENT))
            if requested < minimum or requested > remaining:
                raise PaymentError(f'Installment must be between ₦{minimum:,.2f} and ₦{remaining:,.2f}.')
            base = requested
        return due.ref_code, {'due_id': due.id}, base, None

    if item_type == 'fine':
        fine = db.session.get(Fine, to_int(data.get('fine_id'))) if to_int(data.get('fine_id')) else None
        if not fine or fine.member_id != member.id:
            raise PaymentError('Fine not found.', 404)
        if fine.status == 'PAID':
            raise PaymentError('This fine has already been paid.')
        return fine.ref_code, {'fine_id': fine.id}, fine.amount, None

    if item_type == 'donation':
        ref_code = (data.get('ref_code') or '').strip().upper()
        try:
            base = parse_money(data.get('amount'))
        except ValueError as exc:
            raise PaymentError(str(exc))
        if base < MIN_DONATION:
            raise PaymentError(f'Minimum donation amount is ₦{MIN_DONATION:,.0f}.')
        return ref_code, {}, base, note

    raise PaymentError('Choose a due, fine or donation to pay.')


@bp.route('/api/payments/initialize', methods=['POST'])
def initialize_payment():
    member = get_active_member()
    if not member:
        return jsonify({'error': 'Unauthorized'}), 401
    if not paystack.is_configured() or not config.PAYSTACK_PUBLIC_KEY:
        return jsonify({'error': 'Online payments are not configured yet. Please contact your organization administrators.'}), 503
    if not check_rate_limit('payment_init', max_requests=20, window_seconds=300):
        return jsonify({'error': 'Too many payment attempts. Please wait a few minutes.'}), 429

    data = request.get_json(silent=True) or {}
    try:
        ref_code, item, base, note = _quote(member, data)
    except PaymentError as exc:
        return jsonify({'error': exc.message}), exc.status

    org = org_by_ref(ref_code)
    if not org:
        return jsonify({'error': 'Organization not found.'}), 404
    if not Membership.query.filter_by(member_id=member.id, ref_code=org.ref_code, status='ACTIVE').first():
        return jsonify({'error': 'You must be an active member of this organization to make payments.'}), 403

    item_type = (data.get('type') or '').strip().lower()
    reference = _new_reference()
    total = base + SERVICE_FEE
    payload = {
        'email': member.email,
        'amount': _kobo(total),
        'currency': 'NGN',
        'reference': reference,
        'metadata': {
            'member_id': member.id,
            'ref_code': org.ref_code,
            'type': item_type,
            'due_id': item.get('due_id'),
            'fine_id': item.get('fine_id'),
        },
    }
    if org.subaccount_code:
        # Split settlement: the organisation's subaccount receives the base amount; Clearyx keeps the fee.
        payload.update(subaccount=org.subaccount_code, transaction_charge=_kobo(SERVICE_FEE), bearer='subaccount')

    tx, err = paystack.initialize_transaction(payload)
    if err:
        return jsonify({'error': err}), 502

    db.session.add(PaymentIntent(
        reference=reference, member_id=member.id, ref_code=org.ref_code, item_type=item_type,
        due_id=item.get('due_id'), fine_id=item.get('fine_id'), base_amount=base, service_fee=SERVICE_FEE,
        total_amount=total, subaccount_code=org.subaccount_code, note=note,
    ))
    db.session.commit()
    return jsonify({
        'reference': reference,
        'access_code': tx['access_code'],
        'amount': str(total),
        'public_key': config.PAYSTACK_PUBLIC_KEY,
    }), 200


def _item_title(intent):
    if intent.item_type == 'due' and intent.due:
        return intent.due.title
    if intent.item_type == 'fine' and intent.fine:
        return f"Fine: {intent.fine.title}"
    return f"Freewill Donation ({intent.note})" if intent.note else "Freewill Donation"


def _complete_intent(intent, tx):
    """Record a confirmed transaction exactly once. Returns the Payment; raises PaymentError on mismatch."""
    existing = Payment.query.filter_by(paystack_ref=intent.reference).first()
    if existing:
        return existing

    if (tx.get('currency') or 'NGN').upper() != 'NGN':
        raise PaymentError('Unsupported currency.')
    paid_kobo = to_int(tx.get('amount'), 0)
    if paid_kobo < _kobo(intent.total_amount):
        raise PaymentError(f'Amount mismatch: expected ₦{intent.total_amount:,.2f}, paid ₦{paid_kobo / 100:,.2f}.')
    if intent.subaccount_code and paystack.tx_subaccount_code(tx) != intent.subaccount_code:
        current_app.logger.warning(f"Subaccount mismatch on {intent.reference}")
        raise PaymentError("This transaction was not settled to the organization's account. Contact support with your reference.")

    donation = None
    if intent.item_type == 'donation':
        donation = Donation(ref_code=intent.ref_code, member_id=intent.member_id, member_name=intent.member.full_name,
                            member_email=intent.member.email, amount=intent.base_amount, note=intent.note)
        db.session.add(donation)
        db.session.flush()
    if intent.item_type == 'fine' and intent.fine:
        intent.fine.status = 'PAID'

    payment = Payment(
        receipt_id=generate_receipt_id(),
        paystack_ref=intent.reference,
        ref_code=intent.ref_code,
        member_id=intent.member_id,
        due_id=intent.due_id,
        fine_id=intent.fine_id,
        donation_id=donation.id if donation else None,
        amount_paid=intent.base_amount,
        service_fee=intent.service_fee,
        total_amount=intent.total_amount,
        status='SUCCESS',
    )
    db.session.add(payment)
    db.session.flush()
    intent.status = 'COMPLETED'
    intent.payment_id = payment.id
    try:
        db.session.commit()
    except IntegrityError:
        # The webhook and the browser callback raced; the other one already recorded it.
        db.session.rollback()
        existing = Payment.query.filter_by(paystack_ref=intent.reference).first()
        if existing:
            return existing
        raise

    _send_receipt_emails(intent, payment)
    return payment


def _send_receipt_emails(intent, payment):
    org = org_by_ref(intent.ref_code)
    member = intent.member
    item_title = _item_title(intent)
    verify_link = url_for('public.public_verify_receipt', receipt_id=payment.receipt_id, _external=True)
    send_email(
        f"Receipt [{payment.receipt_id}] — Payment Successful to {org.name}",
        [member.email],
        f"""Hello {member.full_name},

Thank you for your payment. Here is your official payment receipt:

--------------------------------------------------
RECEIPT ID: {payment.receipt_id}
Organization: {org.name}
Item: {item_title}
Amount Paid: ₦{payment.amount_paid:,.2f}
Service Fee: ₦{payment.service_fee:,.2f}
Total Paid: ₦{payment.total_amount:,.2f}
Date: {utcnow().strftime('%Y-%m-%d %H:%M:%S')} UTC
Paystack Ref: {payment.paystack_ref}
Verify Online: {verify_link}
--------------------------------------------------

Keep this Unique Receipt ID for your records.

Best regards,
Clearyx Team
""")
    admins = OrgRep.query.filter_by(ref_code=intent.ref_code).all()
    for admin in admins:
        send_email(
            f"[NEW PAYMENT RECEIPT] {member.full_name} paid {item_title}",
            [admin.email],
            f"""Hello {admin.full_name},

A member has completed a payment to your organization.

--------------------------------------------------
RECEIPT ID: {payment.receipt_id}
Member Name: {member.full_name}
Member Email: {member.email}
Item: {item_title}
Base Amount Received: ₦{payment.amount_paid:,.2f}
Payment Status: VERIFIED & SETTLED
--------------------------------------------------

You can verify this receipt in your Clearyx Admin Dashboard using Receipt ID: {payment.receipt_id}.
""")


@bp.route('/api/payments/verify', methods=['POST'])
def verify_payment():
    """Browser callback after the Paystack popup closes successfully."""
    member = get_active_member()
    if not member:
        return jsonify({'error': 'Unauthorized'}), 401

    reference = ((request.get_json(silent=True) or {}).get('reference') or '').strip()
    if not PAYSTACK_REF_RE.match(reference):
        return jsonify({'error': 'Missing or invalid payment reference'}), 400

    intent = PaymentIntent.query.filter_by(reference=reference, member_id=member.id).first()
    if not intent:
        return jsonify({'error': 'Payment reference not found.'}), 404

    if intent.status == 'COMPLETED' and intent.payment_id:
        payment = db.session.get(Payment, intent.payment_id)
        return jsonify({'message': 'Payment already verified!', 'receipt_id': payment.receipt_id}), 200

    tx, err = paystack.verify_transaction(reference)
    if err:
        return jsonify({'error': err[0]}), err[1]
    try:
        payment = _complete_intent(intent, tx)
    except PaymentError as exc:
        intent.status = 'FAILED'
        db.session.commit()
        return jsonify({'error': exc.message}), exc.status
    return jsonify({'message': 'Payment successful and receipt generated!', 'receipt_id': payment.receipt_id}), 200


@bp.route('/api/webhooks/paystack', methods=['POST'])
def paystack_webhook():
    """Server-to-server reconciliation, so payments are recorded even if the browser closes early."""
    if not paystack.is_configured():
        return jsonify({'status': 'ignored'}), 200

    raw_body = request.get_data()
    expected = hmac.new(config.PAYSTACK_SECRET_KEY.encode('utf-8'), raw_body, hashlib.sha512).hexdigest()
    if not hmac.compare_digest(request.headers.get('x-paystack-signature', ''), expected):
        return jsonify({'error': 'Invalid signature'}), 401

    payload = request.get_json(silent=True) or {}
    if payload.get('event') != 'charge.success':
        return jsonify({'status': 'ignored'}), 200

    tx = payload.get('data') or {}
    reference = (tx.get('reference') or '').strip()
    intent = PaymentIntent.query.filter_by(reference=reference).first() if PAYSTACK_REF_RE.match(reference) else None
    if not intent:
        current_app.logger.warning(f"Webhook for unknown reference {reference!r}")
        return jsonify({'status': 'unknown_reference'}), 200
    try:
        _complete_intent(intent, tx)
    except PaymentError as exc:
        current_app.logger.warning(f"Webhook could not record {reference}: {exc.message}")
        intent.status = 'FAILED'
        db.session.commit()
        return jsonify({'status': 'rejected', 'reason': exc.message}), 200
    return jsonify({'status': 'processed'}), 200
