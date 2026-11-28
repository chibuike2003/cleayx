"""Platform upgrade: organizations table, exact money, payment intents, session versions, audit hashes.

* Creates `organizations` and backfills one row per ref_code from existing admins (primary admin wins);
  orphaned memberships/invites get a placeholder organisation so foreign keys hold.
* Moves organisation-wide fields off `orgrep`, `admin_invites` and `memberships`.
* Converts money columns from FLOAT to NUMERIC(12, 2).
* Adds payment_intents, dual-control deletion columns, session versions, login IPs and audit hashes.

Revision ID: 0002_platform_upgrade
Revises: 0001_baseline
"""
from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = '0002_platform_upgrade'
down_revision = '0001_baseline'
branch_labels = None
depends_on = None

MONEY = sa.Numeric(12, 2)

# (table, column) pairs converted from FLOAT to NUMERIC(12, 2)
MONEY_COLUMNS = [
    ('expenses', 'amount'), ('dues', 'amount'), ('dues', 'auto_fine_amount'), ('fines', 'amount'),
    ('donations', 'amount'), ('payments', 'amount_paid'), ('payments', 'service_fee'),
    ('payments', 'total_amount'), ('offline_payment_requests', 'amount'),
]


def _columns(table):
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade():
    bind = op.get_bind()

    # 1. organizations -------------------------------------------------------------------------
    op.create_table(
        'organizations',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('ref_code', sa.String(20), nullable=False),
        sa.Column('name', sa.String(150), nullable=False),
        sa.Column('org_type', sa.String(100), nullable=False),
        sa.Column('bank_name', sa.String(100), nullable=False),
        sa.Column('account_number', sa.String(20), nullable=False),
        sa.Column('account_name', sa.String(120), nullable=False),
        sa.Column('subaccount_code', sa.String(64), nullable=True),
        sa.Column('require_member_approval', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('share_financials_with_members', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('list_in_directory', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('created_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_organizations_ref_code', 'organizations', ['ref_code'], unique=True)

    orgs = {}
    orgrep_cols = _columns('orgrep')
    rows = bind.execute(sa.text('SELECT * FROM orgrep ORDER BY is_primary DESC, id')).mappings().all()
    for r in rows:
        if r['ref_code'] in orgs:
            continue
        orgs[r['ref_code']] = dict(
            ref_code=r['ref_code'], name=r['org_name'], org_type=r['org_type'], bank_name=r['bank_name'],
            account_number=r['account_number'], account_name=r['account_name'],
            subaccount_code=r['subaccount_code'] if 'subaccount_code' in orgrep_cols else None,
            require_member_approval=bool(r['require_member_approval']) if 'require_member_approval' in orgrep_cols else False,
            share_financials_with_members=bool(r['share_financials_with_members']) if 'share_financials_with_members' in orgrep_cols else False,
            list_in_directory=True,  # existing orgs were already visible in the member directory
            created_at=datetime.utcnow(),
        )
    for table in ('memberships', 'admin_invites'):
        for r in bind.execute(sa.text(f'SELECT ref_code, org_name, org_type FROM {table}')).mappings().all():
            if r['ref_code'] not in orgs:
                orgs[r['ref_code']] = dict(
                    ref_code=r['ref_code'], name=r['org_name'] or r['ref_code'], org_type=r['org_type'] or 'Organization',
                    bank_name='', account_number='', account_name='', subaccount_code=None,
                    require_member_approval=False, share_financials_with_members=False, list_in_directory=False,
                    created_at=datetime.utcnow(),
                )
    if orgs:
        org_table = sa.table('organizations', *[sa.column(k) for k in next(iter(orgs.values()))])
        op.bulk_insert(org_table, list(orgs.values()))

    # 2. payment_intents -------------------------------------------------------------------------
    op.create_table(
        'payment_intents',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('reference', sa.String(100), nullable=False),
        sa.Column('member_id', sa.Integer(), sa.ForeignKey('members.id'), nullable=False),
        sa.Column('ref_code', sa.String(20), nullable=False),
        sa.Column('item_type', sa.String(20), nullable=False),
        sa.Column('due_id', sa.Integer(), sa.ForeignKey('dues.id'), nullable=True),
        sa.Column('fine_id', sa.Integer(), sa.ForeignKey('fines.id'), nullable=True),
        sa.Column('base_amount', MONEY, nullable=False),
        sa.Column('service_fee', MONEY, nullable=False),
        sa.Column('total_amount', MONEY, nullable=False),
        sa.Column('subaccount_code', sa.String(64), nullable=True),
        sa.Column('note', sa.String(300), nullable=True),
        sa.Column('status', sa.String(20), nullable=False, server_default='PENDING'),
        sa.Column('payment_id', sa.Integer(), sa.ForeignKey('payments.id'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_payment_intents_reference', 'payment_intents', ['reference'], unique=True)
    op.create_index('ix_payment_intents_ref_code', 'payment_intents', ['ref_code'])

    # 3. move org-wide fields off admins, invites and memberships ---------------------------------
    with op.batch_alter_table('orgrep') as b:
        for col in ('org_name', 'org_type', 'bank_name', 'account_number', 'account_name', 'subaccount_code',
                    'require_member_approval', 'share_financials_with_members'):
            if col in orgrep_cols:
                b.drop_column(col)
        b.add_column(sa.Column('session_version', sa.Integer(), nullable=False, server_default='0'))
        b.add_column(sa.Column('last_login_ip', sa.String(64), nullable=True))
        b.create_foreign_key('fk_orgrep_organization', 'organizations', ['ref_code'], ['ref_code'])

    with op.batch_alter_table('admin_invites') as b:
        for col in ('org_name', 'org_type', 'bank_name', 'account_number', 'account_name'):
            b.drop_column(col)
        b.create_foreign_key('fk_admin_invites_organization', 'organizations', ['ref_code'], ['ref_code'])

    with op.batch_alter_table('memberships') as b:
        b.drop_column('org_name')
        b.drop_column('org_type')
        b.create_foreign_key('fk_memberships_organization', 'organizations', ['ref_code'], ['ref_code'])

    # 4. sessions, login IPs ------------------------------------------------------------------------
    with op.batch_alter_table('members') as b:
        b.add_column(sa.Column('session_version', sa.Integer(), nullable=False, server_default='0'))
        b.add_column(sa.Column('last_login_ip', sa.String(64), nullable=True))
    with op.batch_alter_table('super_admins') as b:
        b.add_column(sa.Column('session_version', sa.Integer(), nullable=False, server_default='0'))

    # 5. dual-control deletion ------------------------------------------------------------------------
    with op.batch_alter_table('expenses') as b:
        b.add_column(sa.Column('deletion_requested_by_id', sa.Integer(), nullable=True))
        b.create_foreign_key('fk_expenses_deletion_requested_by', 'orgrep', ['deletion_requested_by_id'], ['id'])
    with op.batch_alter_table('dues') as b:
        b.add_column(sa.Column('deletion_requested_by_id', sa.Integer(), nullable=True))
        b.create_foreign_key('fk_dues_deletion_requested_by', 'orgrep', ['deletion_requested_by_id'], ['id'])

    # 6. audit hash chain ----------------------------------------------------------------------------
    with op.batch_alter_table('audit_logs') as b:
        b.add_column(sa.Column('prev_hash', sa.String(64), nullable=True))
        b.add_column(sa.Column('entry_hash', sa.String(64), nullable=True))

    # 7. exact money ---------------------------------------------------------------------------------
    for table, column in MONEY_COLUMNS:
        with op.batch_alter_table(table) as b:
            b.alter_column(column, existing_type=sa.Float(), type_=MONEY,
                           postgresql_using=f'ROUND({column}::numeric, 2)')


def downgrade():
    raise NotImplementedError(
        'Downgrading 0002 would discard organisation settings and money precision. Restore from a backup instead.'
    )
