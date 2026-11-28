"""Database bootstrap and migrations.

* Schema changes are managed by Alembic (Flask-Migrate) in /migrations.
* Databases created before migrations existed are detected and given the old additive columns; the
  baseline migration only creates tables that are missing, so it is safe on both fresh and legacy DBs.
* Run `flask --app app init-db` on deploy (Procfile release phase). In development it runs at startup.
"""
import os

import click
from flask_migrate import upgrade

from . import config
from .extensions import db

_ADDITIVE_COLUMNS = (
    ('orgrep', 'is_active', 'BOOLEAN DEFAULT TRUE'),
    ('orgrep', 'subaccount_code', 'VARCHAR(64)'),
    ('orgrep', 'require_member_approval', 'BOOLEAN DEFAULT FALSE'),
    ('orgrep', 'share_financials_with_members', 'BOOLEAN DEFAULT FALSE'),
    ('expenses', 'approved_by_id', 'INTEGER REFERENCES orgrep(id)'),
    ('expenses', 'status', "VARCHAR(30) DEFAULT 'VERIFIED'"),
    ('members', 'is_active', 'BOOLEAN DEFAULT TRUE'),
    ('memberships', 'member_tier', "VARCHAR(60) DEFAULT 'Full Member'"),
    ('memberships', 'org_role_title', 'VARCHAR(100)'),
    ('dues', 'due_date', 'VARCHAR(30)'),
    ('dues', 'allow_installments', 'BOOLEAN DEFAULT FALSE'),
    ('dues', 'min_installment_pct', 'INTEGER DEFAULT 50'),
    ('dues', 'target_tier', "VARCHAR(60) DEFAULT 'ALL'"),
    ('dues', 'auto_fine_amount', 'FLOAT DEFAULT 0.0'),
    ('payments', 'donation_id', 'INTEGER REFERENCES donations(id)'),
    ('support_messages', 'admin_reply', 'TEXT'),
    ('elections', 'hide_live_results', 'BOOLEAN DEFAULT FALSE'),
    ('elections', 'starts_at', 'VARCHAR(40)'),
    ('elections', 'ends_at', 'VARCHAR(40)'),
    ('election_candidates', 'photo_filename', 'VARCHAR(255)'),
)


def _apply_legacy_additive_columns(app):
    inspector = db.inspect(db.engine)
    existing_tables = set(inspector.get_table_names())
    for table, column, ddl in _ADDITIVE_COLUMNS:
        if table not in existing_tables:
            continue
        if column in {c['name'] for c in inspector.get_columns(table)}:
            continue
        try:
            with db.engine.begin() as conn:
                conn.execute(db.text(f'ALTER TABLE {table} ADD COLUMN {column} {ddl}'))
        except Exception as exc:
            app.logger.warning(f"Legacy schema upgrade skipped for {table}.{column}: {exc}")


def migrate_database(app):
    """Bring any database (empty, legacy or migrated) to the latest schema revision."""
    with app.app_context():
        tables = set(db.inspect(db.engine).get_table_names())
        if 'alembic_version' not in tables and 'orgrep' in tables:
            app.logger.info('Legacy database detected: applying baseline columns before migrating.')
            _apply_legacy_additive_columns(app)
        upgrade()


def init_database(app):
    @app.cli.command('init-db')
    def init_db_command():
        """Create or upgrade the database schema to the latest migration."""
        migrate_database(app)
        click.echo('Database is up to date.')

    if os.environ.get('CLEARYX_SKIP_DB_INIT'):
        return
    auto = os.environ.get('AUTO_MIGRATE', 'false' if config.IS_PRODUCTION else 'true').lower() in ('1', 'true', 'yes')
    if auto:
        migrate_database(app)
