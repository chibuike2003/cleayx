"""Baseline: the schema as it existed before migrations were introduced.

Revision ID: 0001_baseline
Revises: 
Create Date: 2026-11-28 12:05:08.683235

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0001_baseline'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    """Create the original schema. Tables that already exist (pre-migration databases) are left alone."""
    existing = set(sa.inspect(op.get_bind()).get_table_names())

    if 'admin_invites' not in existing:
        op.create_table('admin_invites',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('token', sa.String(length=64), nullable=False),
        sa.Column('ref_code', sa.String(length=20), nullable=False),
        sa.Column('org_name', sa.String(length=150), nullable=False),
        sa.Column('org_type', sa.String(length=100), nullable=False),
        sa.Column('full_name', sa.String(length=120), nullable=False),
        sa.Column('email', sa.String(length=120), nullable=False),
        sa.Column('phone_number', sa.String(length=20), nullable=False),
        sa.Column('position_held', sa.String(length=100), nullable=False),
        sa.Column('bank_name', sa.String(length=100), nullable=False),
        sa.Column('account_number', sa.String(length=20), nullable=False),
        sa.Column('account_name', sa.String(length=120), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('is_used', sa.Boolean(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('token')
        )
        with op.batch_alter_table('admin_invites', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_admin_invites_ref_code'), ['ref_code'], unique=False)

    if 'audit_logs' not in existing:
        op.create_table('audit_logs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('ref_code', sa.String(length=20), nullable=False),
        sa.Column('actor_name', sa.String(length=120), nullable=False),
        sa.Column('actor_role', sa.String(length=100), nullable=True),
        sa.Column('action', sa.String(length=120), nullable=False),
        sa.Column('details', sa.Text(), nullable=True),
        sa.Column('ip_address', sa.String(length=64), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id')
        )
        with op.batch_alter_table('audit_logs', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_audit_logs_ref_code'), ['ref_code'], unique=False)

    if 'dues' not in existing:
        op.create_table('dues',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('ref_code', sa.String(length=20), nullable=False),
        sa.Column('title', sa.String(length=150), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('message', sa.Text(), nullable=True),
        sa.Column('due_date', sa.String(length=30), nullable=True),
        sa.Column('amount', sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column('allow_installments', sa.Boolean(), nullable=True),
        sa.Column('min_installment_pct', sa.Integer(), nullable=True),
        sa.Column('target_tier', sa.String(length=60), nullable=True),
        sa.Column('auto_fine_amount', sa.Float(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id')
        )
        with op.batch_alter_table('dues', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_dues_ref_code'), ['ref_code'], unique=False)

    if 'elections' not in existing:
        op.create_table('elections',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('ref_code', sa.String(length=20), nullable=False),
        sa.Column('title', sa.String(length=150), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('require_financial_clearance', sa.Boolean(), nullable=True),
        sa.Column('hide_live_results', sa.Boolean(), nullable=True),
        sa.Column('starts_at', sa.String(length=40), nullable=True),
        sa.Column('ends_at', sa.String(length=40), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id')
        )
        with op.batch_alter_table('elections', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_elections_ref_code'), ['ref_code'], unique=False)

    if 'members' not in existing:
        op.create_table('members',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('full_name', sa.String(length=120), nullable=False),
        sa.Column('email', sa.String(length=120), nullable=False),
        sa.Column('phone_number', sa.String(length=20), nullable=False),
        sa.Column('local_government', sa.String(length=120), nullable=False),
        sa.Column('state_of_origin', sa.String(length=120), nullable=False),
        sa.Column('residential_address', sa.Text(), nullable=False),
        sa.Column('picture_filename', sa.String(length=255), nullable=False),
        sa.Column('password_hash', sa.String(length=255), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('email'),
        sa.UniqueConstraint('phone_number')
        )
    if 'orgrep' not in existing:
        op.create_table('orgrep',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('ref_code', sa.String(length=20), nullable=False),
        sa.Column('full_name', sa.String(length=120), nullable=False),
        sa.Column('email', sa.String(length=120), nullable=False),
        sa.Column('org_name', sa.String(length=150), nullable=False),
        sa.Column('org_type', sa.String(length=100), nullable=False),
        sa.Column('position_held', sa.String(length=100), nullable=True),
        sa.Column('bank_name', sa.String(length=100), nullable=False),
        sa.Column('account_number', sa.String(length=20), nullable=False),
        sa.Column('account_name', sa.String(length=120), nullable=False),
        sa.Column('subaccount_code', sa.String(length=64), nullable=True),
        sa.Column('phone_number', sa.String(length=20), nullable=False),
        sa.Column('password_hash', sa.String(length=255), nullable=False),
        sa.Column('is_primary', sa.Boolean(), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=True),
        sa.Column('require_member_approval', sa.Boolean(), nullable=True),
        sa.Column('share_financials_with_members', sa.Boolean(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('email')
        )
        with op.batch_alter_table('orgrep', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_orgrep_ref_code'), ['ref_code'], unique=False)

    if 'password_reset_tokens' not in existing:
        op.create_table('password_reset_tokens',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('token', sa.String(length=64), nullable=False),
        sa.Column('user_type', sa.String(length=20), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('email', sa.String(length=120), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('is_used', sa.Boolean(), nullable=True),
        sa.PrimaryKeyConstraint('id')
        )
        with op.batch_alter_table('password_reset_tokens', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_password_reset_tokens_token'), ['token'], unique=True)

    if 'super_admins' not in existing:
        op.create_table('super_admins',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('full_name', sa.String(length=120), nullable=False),
        sa.Column('email', sa.String(length=120), nullable=False),
        sa.Column('password_hash', sa.String(length=255), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('last_login', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('email')
        )
    if 'account_change_requests' not in existing:
        op.create_table('account_change_requests',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('ref_code', sa.String(length=20), nullable=False),
        sa.Column('requested_by_id', sa.Integer(), nullable=False),
        sa.Column('purpose_of_change', sa.Text(), nullable=False),
        sa.Column('document_filename', sa.String(length=255), nullable=False),
        sa.Column('new_bank_name', sa.String(length=100), nullable=False),
        sa.Column('new_account_number', sa.String(length=20), nullable=False),
        sa.Column('new_account_name', sa.String(length=120), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=True),
        sa.Column('approved_by_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['approved_by_id'], ['orgrep.id'], ),
        sa.ForeignKeyConstraint(['requested_by_id'], ['orgrep.id'], ),
        sa.PrimaryKeyConstraint('id')
        )
        with op.batch_alter_table('account_change_requests', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_account_change_requests_ref_code'), ['ref_code'], unique=False)

    if 'donations' not in existing:
        op.create_table('donations',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('ref_code', sa.String(length=20), nullable=False),
        sa.Column('member_id', sa.Integer(), nullable=False),
        sa.Column('member_name', sa.String(length=120), nullable=False),
        sa.Column('member_email', sa.String(length=120), nullable=False),
        sa.Column('amount', sa.Float(), nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('acknowledged', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['member_id'], ['members.id'], ),
        sa.PrimaryKeyConstraint('id')
        )
        with op.batch_alter_table('donations', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_donations_ref_code'), ['ref_code'], unique=False)

    if 'election_candidates' not in existing:
        op.create_table('election_candidates',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('election_id', sa.Integer(), nullable=False),
        sa.Column('position', sa.String(length=120), nullable=False),
        sa.Column('full_name', sa.String(length=120), nullable=False),
        sa.Column('manifesto', sa.Text(), nullable=True),
        sa.Column('photo_filename', sa.String(length=255), nullable=True),
        sa.ForeignKeyConstraint(['election_id'], ['elections.id'], ),
        sa.PrimaryKeyConstraint('id')
        )
        with op.batch_alter_table('election_candidates', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_election_candidates_election_id'), ['election_id'], unique=False)

    if 'expenses' not in existing:
        op.create_table('expenses',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('ref_code', sa.String(length=20), nullable=False),
        sa.Column('recorded_by_id', sa.Integer(), nullable=False),
        sa.Column('approved_by_id', sa.Integer(), nullable=True),
        sa.Column('title', sa.String(length=150), nullable=False),
        sa.Column('category', sa.String(length=80), nullable=True),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('amount', sa.Float(), nullable=False),
        sa.Column('document_filename', sa.String(length=255), nullable=True),
        sa.Column('status', sa.String(length=30), nullable=True),
        sa.Column('spent_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['approved_by_id'], ['orgrep.id'], ),
        sa.ForeignKeyConstraint(['recorded_by_id'], ['orgrep.id'], ),
        sa.PrimaryKeyConstraint('id')
        )
        with op.batch_alter_table('expenses', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_expenses_ref_code'), ['ref_code'], unique=False)

    if 'fines' not in existing:
        op.create_table('fines',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('ref_code', sa.String(length=20), nullable=False),
        sa.Column('member_id', sa.Integer(), nullable=False),
        sa.Column('title', sa.String(length=150), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('amount', sa.Float(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['member_id'], ['members.id'], ),
        sa.PrimaryKeyConstraint('id')
        )
        with op.batch_alter_table('fines', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_fines_ref_code'), ['ref_code'], unique=False)

    if 'memberships' not in existing:
        op.create_table('memberships',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('member_id', sa.Integer(), nullable=False),
        sa.Column('ref_code', sa.String(length=20), nullable=False),
        sa.Column('org_name', sa.String(length=150), nullable=False),
        sa.Column('org_type', sa.String(length=100), nullable=False),
        sa.Column('joined_at', sa.DateTime(), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=True),
        sa.Column('member_tier', sa.String(length=60), nullable=True),
        sa.Column('org_role_title', sa.String(length=100), nullable=True),
        sa.ForeignKeyConstraint(['member_id'], ['members.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('member_id', 'ref_code', name='uq_member_org')
        )
        with op.batch_alter_table('memberships', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_memberships_ref_code'), ['ref_code'], unique=False)

    if 'support_messages' not in existing:
        op.create_table('support_messages',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('ref_code', sa.String(length=20), nullable=False),
        sa.Column('member_id', sa.Integer(), nullable=False),
        sa.Column('member_name', sa.String(length=120), nullable=False),
        sa.Column('member_email', sa.String(length=120), nullable=False),
        sa.Column('subject', sa.String(length=200), nullable=False),
        sa.Column('message', sa.Text(), nullable=False),
        sa.Column('admin_reply', sa.Text(), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('resolved_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['member_id'], ['members.id'], ),
        sa.PrimaryKeyConstraint('id')
        )
        with op.batch_alter_table('support_messages', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_support_messages_ref_code'), ['ref_code'], unique=False)

    if 'election_votes' not in existing:
        op.create_table('election_votes',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('election_id', sa.Integer(), nullable=False),
        sa.Column('candidate_id', sa.Integer(), nullable=False),
        sa.Column('position', sa.String(length=120), nullable=False),
        sa.Column('member_id', sa.Integer(), nullable=False),
        sa.Column('voted_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['candidate_id'], ['election_candidates.id'], ),
        sa.ForeignKeyConstraint(['election_id'], ['elections.id'], ),
        sa.ForeignKeyConstraint(['member_id'], ['members.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('election_id', 'position', 'member_id', name='uq_election_position_member')
        )
        with op.batch_alter_table('election_votes', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_election_votes_election_id'), ['election_id'], unique=False)

    if 'offline_payment_requests' not in existing:
        op.create_table('offline_payment_requests',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('ref_code', sa.String(length=20), nullable=False),
        sa.Column('member_id', sa.Integer(), nullable=False),
        sa.Column('due_id', sa.Integer(), nullable=True),
        sa.Column('fine_id', sa.Integer(), nullable=True),
        sa.Column('amount', sa.Float(), nullable=False),
        sa.Column('bank_ref', sa.String(length=100), nullable=False),
        sa.Column('proof_filename', sa.String(length=255), nullable=True),
        sa.Column('recorded_by_id', sa.Integer(), nullable=False),
        sa.Column('approved_by_id', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=True),
        sa.Column('receipt_id', sa.String(length=30), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['approved_by_id'], ['orgrep.id'], ),
        sa.ForeignKeyConstraint(['due_id'], ['dues.id'], ),
        sa.ForeignKeyConstraint(['fine_id'], ['fines.id'], ),
        sa.ForeignKeyConstraint(['member_id'], ['members.id'], ),
        sa.ForeignKeyConstraint(['recorded_by_id'], ['orgrep.id'], ),
        sa.PrimaryKeyConstraint('id')
        )
        with op.batch_alter_table('offline_payment_requests', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_offline_payment_requests_ref_code'), ['ref_code'], unique=False)

    if 'payments' not in existing:
        op.create_table('payments',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('receipt_id', sa.String(length=30), nullable=False),
        sa.Column('paystack_ref', sa.String(length=100), nullable=False),
        sa.Column('ref_code', sa.String(length=20), nullable=False),
        sa.Column('member_id', sa.Integer(), nullable=False),
        sa.Column('due_id', sa.Integer(), nullable=True),
        sa.Column('fine_id', sa.Integer(), nullable=True),
        sa.Column('donation_id', sa.Integer(), nullable=True),
        sa.Column('amount_paid', sa.Float(), nullable=False),
        sa.Column('service_fee', sa.Float(), nullable=True),
        sa.Column('total_amount', sa.Float(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=True),
        sa.Column('paid_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['donation_id'], ['donations.id'], ),
        sa.ForeignKeyConstraint(['due_id'], ['dues.id'], ),
        sa.ForeignKeyConstraint(['fine_id'], ['fines.id'], ),
        sa.ForeignKeyConstraint(['member_id'], ['members.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('paystack_ref'),
        sa.UniqueConstraint('receipt_id')
        )
        with op.batch_alter_table('payments', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_payments_ref_code'), ['ref_code'], unique=False)


def downgrade():
    # ### commands auto generated by Alembic - please adjust! ###
    with op.batch_alter_table('payments', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_payments_ref_code'))

    op.drop_table('payments')
    with op.batch_alter_table('offline_payment_requests', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_offline_payment_requests_ref_code'))

    op.drop_table('offline_payment_requests')
    with op.batch_alter_table('election_votes', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_election_votes_election_id'))

    op.drop_table('election_votes')
    with op.batch_alter_table('support_messages', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_support_messages_ref_code'))

    op.drop_table('support_messages')
    with op.batch_alter_table('memberships', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_memberships_ref_code'))

    op.drop_table('memberships')
    with op.batch_alter_table('fines', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_fines_ref_code'))

    op.drop_table('fines')
    with op.batch_alter_table('expenses', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_expenses_ref_code'))

    op.drop_table('expenses')
    with op.batch_alter_table('election_candidates', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_election_candidates_election_id'))

    op.drop_table('election_candidates')
    with op.batch_alter_table('donations', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_donations_ref_code'))

    op.drop_table('donations')
    with op.batch_alter_table('account_change_requests', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_account_change_requests_ref_code'))

    op.drop_table('account_change_requests')
    op.drop_table('super_admins')
    with op.batch_alter_table('password_reset_tokens', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_password_reset_tokens_token'))

    op.drop_table('password_reset_tokens')
    with op.batch_alter_table('orgrep', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_orgrep_ref_code'))

    op.drop_table('orgrep')
    op.drop_table('members')
    with op.batch_alter_table('elections', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_elections_ref_code'))

    op.drop_table('elections')
    with op.batch_alter_table('dues', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_dues_ref_code'))

    op.drop_table('dues')
    with op.batch_alter_table('audit_logs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_audit_logs_ref_code'))

    op.drop_table('audit_logs')
    with op.batch_alter_table('admin_invites', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_admin_invites_ref_code'))

    op.drop_table('admin_invites')
    # ### end Alembic commands ###
