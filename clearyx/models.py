"""Database models.

* Money columns use `Money`: exact `Decimal` values in Python, NUMERIC(12, 2) in the database.
* An `Organization` row holds everything organisation-wide (name, settlement bank, settings).
  Admins (`OrgRep`) and memberships point at it by `ref_code`; convenience properties such as
  `rep.org_name` and `rep.bank_name` read through to it, so templates keep working.
"""
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.types import Numeric, TypeDecorator

from .extensions import db

CENT = Decimal('0.01')


def utcnow():
    """Current UTC time as a naive datetime (the convention used by every DateTime column)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_money(value):
    """Coerce numbers/strings to a 2dp Decimal (None stays None). Raises InvalidOperation on garbage."""
    if value is None or value == '':
        return None
    if isinstance(value, float):
        value = repr(value)
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


class Money(TypeDecorator):
    """NUMERIC(12, 2) that always round-trips as a quantised Decimal (also on SQLite)."""
    impl = Numeric(12, 2)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return to_money(value)

    def process_result_value(self, value, dialect):
        return to_money(value)


class Organization(db.Model):
    __tablename__ = 'organizations'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), unique=True, nullable=False, index=True)
    name = db.Column(db.String(150), nullable=False)
    org_type = db.Column(db.String(100), nullable=False)
    bank_name = db.Column(db.String(100), nullable=False)
    account_number = db.Column(db.String(20), nullable=False)
    account_name = db.Column(db.String(120), nullable=False)
    subaccount_code = db.Column(db.String(64), nullable=True)
    require_member_approval = db.Column(db.Boolean, default=False, nullable=False)
    share_financials_with_members = db.Column(db.Boolean, default=False, nullable=False)
    list_in_directory = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)

    admins = db.relationship('OrgRep', back_populates='organization', lazy=True)

    # Template-friendly aliases (older templates use org.org_name / org.ref_code on an OrgRep).
    @property
    def org_name(self):
        return self.name

    @property
    def primary_admin(self):
        return next((a for a in self.admins if a.is_primary), self.admins[0] if self.admins else None)


def _org_proxy(attr, org_attr=None):
    org_attr = org_attr or attr

    def getter(self):
        return getattr(self.organization, org_attr) if self.organization else None

    def setter(self, value):
        setattr(self.organization, org_attr, value)
    return property(getter, setter)


class OrgRep(db.Model):
    """An organisation executive/admin account."""
    __tablename__ = 'orgrep'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), db.ForeignKey('organizations.ref_code'), nullable=False, index=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    position_held = db.Column(db.String(100), nullable=True)
    phone_number = db.Column(db.String(20), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    is_primary = db.Column(db.Boolean, default=False)
    is_active = db.Column(db.Boolean, default=True)
    session_version = db.Column(db.Integer, default=0, nullable=False)
    last_login_ip = db.Column(db.String(64), nullable=True)

    organization = db.relationship('Organization', back_populates='admins')

    org_name = _org_proxy('org_name', 'name')
    org_type = _org_proxy('org_type')
    bank_name = _org_proxy('bank_name')
    account_number = _org_proxy('account_number')
    account_name = _org_proxy('account_name')
    subaccount_code = _org_proxy('subaccount_code')
    require_member_approval = _org_proxy('require_member_approval')
    share_financials_with_members = _org_proxy('share_financials_with_members')
    list_in_directory = _org_proxy('list_in_directory')


class AdminInvite(db.Model):
    __tablename__ = 'admin_invites'

    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.String(64), unique=True, nullable=False)
    ref_code = db.Column(db.String(20), db.ForeignKey('organizations.ref_code'), nullable=False, index=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), nullable=False)
    phone_number = db.Column(db.String(20), nullable=False)
    position_held = db.Column(db.String(100), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)
    is_used = db.Column(db.Boolean, default=False)

    organization = db.relationship('Organization')
    org_name = _org_proxy('org_name', 'name')
    org_type = _org_proxy('org_type')


class AccountChangeRequest(db.Model):
    __tablename__ = 'account_change_requests'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    requested_by_id = db.Column(db.Integer, db.ForeignKey('orgrep.id'), nullable=False)
    purpose_of_change = db.Column(db.Text, nullable=False)
    document_filename = db.Column(db.String(255), nullable=False)

    new_bank_name = db.Column(db.String(100), nullable=False)
    new_account_number = db.Column(db.String(20), nullable=False)
    new_account_name = db.Column(db.String(120), nullable=False)

    status = db.Column(db.String(20), default='PENDING')  # PENDING, APPROVED, REJECTED
    approved_by_id = db.Column(db.Integer, db.ForeignKey('orgrep.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    requested_by = db.relationship('OrgRep', foreign_keys=[requested_by_id])
    approved_by = db.relationship('OrgRep', foreign_keys=[approved_by_id])


class Expense(db.Model):
    """Organisation expenditure with dual-admin verification (and dual-admin deletion once verified)."""
    __tablename__ = 'expenses'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    recorded_by_id = db.Column(db.Integer, db.ForeignKey('orgrep.id'), nullable=False)
    approved_by_id = db.Column(db.Integer, db.ForeignKey('orgrep.id'), nullable=True)
    deletion_requested_by_id = db.Column(db.Integer, db.ForeignKey('orgrep.id'), nullable=True)
    title = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(80), default='General')
    description = db.Column(db.Text, nullable=True)
    amount = db.Column(Money, nullable=False)
    document_filename = db.Column(db.String(255), nullable=True)
    status = db.Column(db.String(30), default='VERIFIED')  # VERIFIED, PENDING_APPROVAL, PENDING_DELETION
    spent_at = db.Column(db.DateTime, default=utcnow)

    recorded_by = db.relationship('OrgRep', foreign_keys=[recorded_by_id])
    approved_by = db.relationship('OrgRep', foreign_keys=[approved_by_id])
    deletion_requested_by = db.relationship('OrgRep', foreign_keys=[deletion_requested_by_id])


class Member(db.Model):
    __tablename__ = 'members'

    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    phone_number = db.Column(db.String(20), unique=True, nullable=False)
    local_government = db.Column(db.String(120), nullable=False)
    state_of_origin = db.Column(db.String(120), nullable=False)
    residential_address = db.Column(db.Text, nullable=False)
    picture_filename = db.Column(db.String(255), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=utcnow)
    session_version = db.Column(db.Integer, default=0, nullable=False)
    last_login_ip = db.Column(db.String(64), nullable=True)

    memberships = db.relationship('Membership', back_populates='member', lazy=True)


class Membership(db.Model):
    """A member belonging to an organisation (via ref_code)."""
    __tablename__ = 'memberships'

    id = db.Column(db.Integer, primary_key=True)
    member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)
    ref_code = db.Column(db.String(20), db.ForeignKey('organizations.ref_code'), nullable=False, index=True)
    joined_at = db.Column(db.DateTime, default=utcnow)
    status = db.Column(db.String(20), default='ACTIVE')
    member_tier = db.Column(db.String(60), default='Full Member')
    org_role_title = db.Column(db.String(100), nullable=True)

    member = db.relationship('Member', back_populates='memberships')
    organization = db.relationship('Organization')
    org_name = _org_proxy('org_name', 'name')
    org_type = _org_proxy('org_type')

    __table_args__ = (
        db.UniqueConstraint('member_id', 'ref_code', name='uq_member_org'),
    )


class Due(db.Model):
    """Dues/levies for a whole organisation or a tier, with optional installments."""
    __tablename__ = 'dues'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text, nullable=False)
    message = db.Column(db.Text, nullable=True)
    due_date = db.Column(db.String(30), nullable=True)  # YYYY-MM-DD
    amount = db.Column(Money, nullable=False)
    allow_installments = db.Column(db.Boolean, default=False)
    min_installment_pct = db.Column(db.Integer, default=50)
    target_tier = db.Column(db.String(60), default='ALL')
    auto_fine_amount = db.Column(Money, default=Decimal('0.00'))
    deletion_requested_by_id = db.Column(db.Integer, db.ForeignKey('orgrep.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    payments = db.relationship('Payment', backref='due', lazy=True)
    deletion_requested_by = db.relationship('OrgRep', foreign_keys=[deletion_requested_by_id])


class Fine(db.Model):
    __tablename__ = 'fines'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)
    title = db.Column(db.String(150), nullable=False)
    reason = db.Column(db.Text, nullable=False)
    amount = db.Column(Money, nullable=False)
    status = db.Column(db.String(20), default='UNPAID')  # UNPAID, PAID
    created_at = db.Column(db.DateTime, default=utcnow)

    member = db.relationship('Member', backref='fines')
    payment = db.relationship('Payment', backref='fine', uselist=False)


class Donation(db.Model):
    __tablename__ = 'donations'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)
    member_name = db.Column(db.String(120), nullable=False)
    member_email = db.Column(db.String(120), nullable=False)
    amount = db.Column(Money, nullable=False)
    note = db.Column(db.Text, nullable=True)
    acknowledged = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=utcnow)

    member = db.relationship('Member', backref='donations')
    payment = db.relationship('Payment', backref='donation', uselist=False)


class PaymentIntent(db.Model):
    """A Paystack transaction initialised by the server.

    The server fixes the item, amount, fee and settlement subaccount here *before* the member pays,
    so verification never trusts anything the browser sends.
    """
    __tablename__ = 'payment_intents'

    id = db.Column(db.Integer, primary_key=True)
    reference = db.Column(db.String(100), unique=True, nullable=False, index=True)
    member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    item_type = db.Column(db.String(20), nullable=False)  # due | fine | donation
    due_id = db.Column(db.Integer, db.ForeignKey('dues.id'), nullable=True)
    fine_id = db.Column(db.Integer, db.ForeignKey('fines.id'), nullable=True)
    base_amount = db.Column(Money, nullable=False)
    service_fee = db.Column(Money, nullable=False)
    total_amount = db.Column(Money, nullable=False)
    subaccount_code = db.Column(db.String(64), nullable=True)
    note = db.Column(db.String(300), nullable=True)
    status = db.Column(db.String(20), default='PENDING', nullable=False)  # PENDING, COMPLETED, FAILED
    payment_id = db.Column(db.Integer, db.ForeignKey('payments.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    member = db.relationship('Member')
    due = db.relationship('Due')
    fine = db.relationship('Fine')


class Payment(db.Model):
    """A settled payment with a unique, publicly verifiable receipt ID."""
    __tablename__ = 'payments'

    id = db.Column(db.Integer, primary_key=True)
    receipt_id = db.Column(db.String(30), unique=True, nullable=False)  # e.g. CLX-REC-8F3A19
    paystack_ref = db.Column(db.String(100), unique=True, nullable=False)

    ref_code = db.Column(db.String(20), nullable=False, index=True)
    member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)

    due_id = db.Column(db.Integer, db.ForeignKey('dues.id'), nullable=True)
    fine_id = db.Column(db.Integer, db.ForeignKey('fines.id'), nullable=True)
    donation_id = db.Column(db.Integer, db.ForeignKey('donations.id'), nullable=True)

    amount_paid = db.Column(Money, nullable=False)
    service_fee = db.Column(Money, default=Decimal('300.00'))
    total_amount = db.Column(Money, nullable=False)

    status = db.Column(db.String(20), default='SUCCESS')
    paid_at = db.Column(db.DateTime, default=utcnow)

    member = db.relationship('Member', backref='payments')


class SupportMessage(db.Model):
    __tablename__ = 'support_messages'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)
    member_name = db.Column(db.String(120), nullable=False)
    member_email = db.Column(db.String(120), nullable=False)
    subject = db.Column(db.String(200), nullable=False)
    message = db.Column(db.Text, nullable=False)
    admin_reply = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(20), default='PENDING')  # PENDING / RESOLVED
    created_at = db.Column(db.DateTime, default=utcnow)
    resolved_at = db.Column(db.DateTime, nullable=True)

    member = db.relationship('Member', backref='support_messages')


class PasswordResetToken(db.Model):
    __tablename__ = 'password_reset_tokens'

    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.String(64), unique=True, nullable=False, index=True)
    user_type = db.Column(db.String(20), nullable=False)  # 'member' | 'admin'
    user_id = db.Column(db.Integer, nullable=False)
    email = db.Column(db.String(120), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)
    expires_at = db.Column(db.DateTime, nullable=False)
    is_used = db.Column(db.Boolean, default=False)


class SuperAdmin(db.Model):
    """Platform owner — sole operator of Clearyx."""
    __tablename__ = 'super_admins'

    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)
    last_login = db.Column(db.DateTime, nullable=True)
    session_version = db.Column(db.Integer, default=0, nullable=False)


class Election(db.Model):
    __tablename__ = 'elections'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text, nullable=True)
    require_financial_clearance = db.Column(db.Boolean, default=True)
    hide_live_results = db.Column(db.Boolean, default=False)
    starts_at = db.Column(db.String(40), nullable=True)  # datetime-local, platform timezone
    ends_at = db.Column(db.String(40), nullable=True)
    status = db.Column(db.String(20), default='ACTIVE')  # ACTIVE, CLOSED
    created_at = db.Column(db.DateTime, default=utcnow)

    candidates = db.relationship('ElectionCandidate', backref='election', cascade='all, delete-orphan', lazy=True)
    votes = db.relationship('ElectionVote', backref='election', cascade='all, delete-orphan', lazy=True)


class ElectionCandidate(db.Model):
    __tablename__ = 'election_candidates'

    id = db.Column(db.Integer, primary_key=True)
    election_id = db.Column(db.Integer, db.ForeignKey('elections.id'), nullable=False, index=True)
    position = db.Column(db.String(120), nullable=False)
    full_name = db.Column(db.String(120), nullable=False)
    manifesto = db.Column(db.Text, nullable=True)
    photo_filename = db.Column(db.String(255), nullable=True)


class ElectionVote(db.Model):
    __tablename__ = 'election_votes'

    id = db.Column(db.Integer, primary_key=True)
    election_id = db.Column(db.Integer, db.ForeignKey('elections.id'), nullable=False, index=True)
    candidate_id = db.Column(db.Integer, db.ForeignKey('election_candidates.id'), nullable=False)
    position = db.Column(db.String(120), nullable=False)
    member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)
    voted_at = db.Column(db.DateTime, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('election_id', 'position', 'member_id', name='uq_election_position_member'),
    )


class OfflinePaymentRequest(db.Model):
    """Manual bank-transfer reconciliation requiring co-admin approval."""
    __tablename__ = 'offline_payment_requests'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)
    due_id = db.Column(db.Integer, db.ForeignKey('dues.id'), nullable=True)
    fine_id = db.Column(db.Integer, db.ForeignKey('fines.id'), nullable=True)
    amount = db.Column(Money, nullable=False)
    bank_ref = db.Column(db.String(100), nullable=False)
    proof_filename = db.Column(db.String(255), nullable=True)
    recorded_by_id = db.Column(db.Integer, db.ForeignKey('orgrep.id'), nullable=False)
    approved_by_id = db.Column(db.Integer, db.ForeignKey('orgrep.id'), nullable=True)
    status = db.Column(db.String(20), default='PENDING')  # PENDING, APPROVED, REJECTED
    receipt_id = db.Column(db.String(30), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    member = db.relationship('Member', foreign_keys=[member_id])
    due = db.relationship('Due', foreign_keys=[due_id])
    fine = db.relationship('Fine', foreign_keys=[fine_id])
    recorded_by = db.relationship('OrgRep', foreign_keys=[recorded_by_id])
    approved_by = db.relationship('OrgRep', foreign_keys=[approved_by_id])


class AuditLog(db.Model):
    """Hash-chained executive audit trail (see services/audit.py)."""
    __tablename__ = 'audit_logs'

    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(20), nullable=False, index=True)
    actor_name = db.Column(db.String(120), nullable=False)
    actor_role = db.Column(db.String(100), nullable=True)
    action = db.Column(db.String(120), nullable=False)
    details = db.Column(db.Text, nullable=True)
    ip_address = db.Column(db.String(64), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)
    prev_hash = db.Column(db.String(64), nullable=True)
    entry_hash = db.Column(db.String(64), nullable=True)
