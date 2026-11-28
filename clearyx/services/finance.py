"""Financial calculations and lookups shared across blueprints. All money is `Decimal`."""
import secrets
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from ..extensions import db
from ..models import (
    AccountChangeRequest, AdminInvite, Due, Expense, Fine, Membership, Organization, OrgRep, Payment,
    to_money, utcnow,
)

ZERO = Decimal('0.00')
SERVICE_FEE = Decimal('300.00')  # Clearyx platform fee per online payment
MAX_AMOUNT = Decimal('9999999999.99')


def parse_money(value, allow_zero=False):
    """Parse user input into a positive 2dp Decimal. Raises ValueError with a friendly message."""
    try:
        amount = to_money(value)
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError('Kindly enter a valid amount.')
    if amount is None or not amount.is_finite():
        raise ValueError('Kindly enter a valid amount.')
    if amount < ZERO or (amount == ZERO and not allow_zero):
        raise ValueError('The amount must be more than zero.')
    if amount > MAX_AMOUNT:
        raise ValueError('That amount is too large.')
    return amount


def org_by_ref(ref_code):
    return Organization.query.filter_by(ref_code=(ref_code or '').strip().upper()).first()


def generate_reference_code():
    while True:
        code = f"CLX-{secrets.token_hex(3).upper()}"
        if not OrgRep.query.filter_by(ref_code=code).first():
            return code


def generate_receipt_id():
    while True:
        rid = f"CLX-REC-{secrets.token_hex(4).upper()}"
        if not Payment.query.filter_by(receipt_id=rid).first():
            return rid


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
    now = utcnow()
    payments = Payment.query.filter_by(ref_code=ref_code, status='SUCCESS').all()
    expenses = Expense.query.filter_by(ref_code=ref_code).all()

    total_collected = sum(((p.amount_paid or ZERO) for p in payments), ZERO)
    total_expenses = sum(((e.amount or ZERO) for e in expenses), ZERO)

    # Weekly (Mon..Sun of current week)
    start_of_week = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    weekly_labels = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
    weekly_inflow = [ZERO] * 7
    weekly_outflow = [ZERO] * 7
    for p in payments:
        if p.paid_at and p.paid_at >= start_of_week:
            idx = p.paid_at.weekday()
            if 0 <= idx < 7:
                weekly_inflow[idx] += (p.amount_paid or ZERO)
    for e in expenses:
        if e.spent_at and e.spent_at >= start_of_week:
            idx = e.spent_at.weekday()
            if 0 <= idx < 7:
                weekly_outflow[idx] += (e.amount or ZERO)

    # Monthly (Week 1..4 of current month)
    monthly_labels = ['Week 1', 'Week 2', 'Week 3', 'Week 4']
    monthly_inflow = [ZERO] * 4
    monthly_outflow = [ZERO] * 4
    for p in payments:
        if p.paid_at and p.paid_at.year == now.year and p.paid_at.month == now.month:
            wk = min((p.paid_at.day - 1) // 7, 3)
            monthly_inflow[wk] += (p.amount_paid or ZERO)
    for e in expenses:
        if e.spent_at and e.spent_at.year == now.year and e.spent_at.month == now.month:
            wk = min((e.spent_at.day - 1) // 7, 3)
            monthly_outflow[wk] += (e.amount or ZERO)

    # Quarterly (Q1..Q4 of current year)
    quarterly_labels = ['Q1 (Jan-Mar)', 'Q2 (Apr-Jun)', 'Q3 (Jul-Sep)', 'Q4 (Oct-Dec)']
    quarterly_inflow = [ZERO] * 4
    quarterly_outflow = [ZERO] * 4
    for p in payments:
        if p.paid_at and p.paid_at.year == now.year:
            q = (p.paid_at.month - 1) // 3
            quarterly_inflow[q] += (p.amount_paid or ZERO)
    for e in expenses:
        if e.spent_at and e.spent_at.year == now.year:
            q = (e.spent_at.month - 1) // 3
            quarterly_outflow[q] += (e.amount or ZERO)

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
    yearly_inflow = [ZERO] * 4
    yearly_outflow = [ZERO] * 4
    for p in payments:
        if p.paid_at and p.paid_at.year in years:
            yearly_inflow[years.index(p.paid_at.year)] += (p.amount_paid or ZERO)
    for e in expenses:
        if e.spent_at and e.spent_at.year in years:
            yearly_outflow[years.index(e.spent_at.year)] += (e.amount or ZERO)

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
    # Chart.js needs plain numbers; totals stay exact Decimals.
    for series in analytics_data.values():
        series['inflow'] = [float(v) for v in series['inflow']]
        series['outflow'] = [float(v) for v in series['outflow']]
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
        return (f"Freewill donation ({payment.donation.note})" if payment.donation.note else "Freewill donation")
    return "Payment to the organisation"


def is_due_applicable_to_member(due, membership):
    """Check if a due applies to a member's tier (or ALL)."""
    target = (due.target_tier or 'ALL').strip()
    if not target or target.upper() == 'ALL':
        return True
    m_tier = ((membership.member_tier if membership else None) or 'Full Member').strip()
    return target.lower() == m_tier.lower()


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
        due_paid_map[p.due_id] = due_paid_map.get(p.due_id, ZERO) + (p.amount_paid or ZERO)

    unpaid_dues = sum((max(ZERO, d.amount - due_paid_map.get(d.id, ZERO)) for d in dues), ZERO)
    unpaid_fines = sum((f.amount for f in fines), ZERO)
    return unpaid_dues + unpaid_fines

