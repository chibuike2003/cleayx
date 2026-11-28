"""Tamper-evident audit trail.

Each organisation's entries form a hash chain: entry_hash = SHA-256(prev_hash + canonical fields).
Editing or deleting any past entry breaks every later hash, which verify_chain() detects.
"""
import hashlib
import json

from flask import current_app

from ..extensions import db
from ..security import client_ip

GENESIS = '0' * 64


def _digest(prev_hash, entry):
    payload = json.dumps({
        'ref_code': entry.ref_code,
        'actor_name': entry.actor_name,
        'actor_role': entry.actor_role,
        'action': entry.action,
        'details': entry.details or '',
        'ip_address': entry.ip_address or '',
        'created_at': entry.created_at.isoformat(timespec='seconds') if entry.created_at else '',
    }, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256((prev_hash + payload).encode('utf-8')).hexdigest()


def log_audit(ref_code, actor_name, actor_role, action, details=''):
    """Append an audit entry to the organisation's hash chain."""
    from ..models import AuditLog, utcnow
    try:
        last = (AuditLog.query.filter_by(ref_code=ref_code)
                .order_by(AuditLog.id.desc()).with_for_update().first())
        entry = AuditLog(
            ref_code=ref_code,
            actor_name=actor_name,
            actor_role=actor_role or 'Admin',
            action=action,
            details=details,
            ip_address=client_ip(),
            created_at=utcnow().replace(microsecond=0),
        )
        entry.prev_hash = (last.entry_hash if last and last.entry_hash else GENESIS)
        entry.entry_hash = _digest(entry.prev_hash, entry)
        db.session.add(entry)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.warning(f"Audit log write warning: {e}")


def audit(rep, action, details=''):
    """Shorthand for logging an action performed by an org admin."""
    log_audit(rep.ref_code, rep.full_name, rep.position_held, action, details)


def verify_chain(ref_code):
    """Return None if the organisation's chain is intact, else the id of the first broken entry.

    Entries written before hashing existed (entry_hash NULL) are skipped; the chain starts at the first hashed one.
    """
    from ..models import AuditLog
    prev = None
    for entry in AuditLog.query.filter_by(ref_code=ref_code).order_by(AuditLog.id).all():
        if not entry.entry_hash:
            continue
        expected_prev = prev if prev is not None else (entry.prev_hash or GENESIS)
        if entry.prev_hash != expected_prev or _digest(entry.prev_hash, entry) != entry.entry_hash:
            return entry.id
        prev = entry.entry_hash
    return None


# Plain-English names for audit actions, shown to executives instead of the internal codes.
ACTION_LABELS = {
    'ADMIN_INVITED': 'Executive invited', 'ADMIN_JOINED': 'Executive joined',
    'PRIMARY_TRANSFERRED': 'Main executive changed',
    'BANK_CHANGE_REQUESTED': 'Bank account change requested', 'BANK_CHANGE_APPROVED': 'Bank account changed',
    'BANK_CHANGE_REJECTED': 'Bank account change closed',
    'EXPENSE_LOGGED': 'Expense recorded', 'EXPENSE_COUNTERSIGNED': 'Expense signed',
    'EXPENSE_DELETION_REQUESTED': 'Expense removal requested', 'EXPENSE_DELETION_CANCELLED': 'Expense kept',
    'EXPENSE_DELETED': 'Expense removed',
    'DUE_CREATED': 'Due published', 'DUE_UPDATED': 'Due edited', 'DUE_DELETION_REQUESTED': 'Due removal requested',
    'DUE_DELETION_CANCELLED': 'Due kept', 'DUE_DELETED': 'Due removed', 'DUE_REMINDERS_SENT': 'Reminders sent',
    'LATE_FINES_APPLIED': 'Late fees charged', 'FINES_ISSUED': 'Fine issued',
    'OFFLINE_PAYMENT_LOGGED': 'Transfer recorded', 'OFFLINE_PAYMENT_APPROVED': 'Transfer confirmed',
    'OFFLINE_PAYMENT_REJECTED': 'Transfer declined',
    'MEMBER_APPROVED': 'Member approved', 'MEMBER_UPDATED': 'Member updated', 'MEMBER_REMOVED': 'Member removed',
    'APPROVAL_MODE_TOGGLED': 'Approval setting changed', 'TRANSPARENCY_TOGGLED': 'Members’ view of accounts changed',
    'DIRECTORY_LISTING_TOGGLED': 'Directory listing changed',
    'ELECTION_CREATED': 'Election opened', 'CANDIDATE_ADDED': 'Candidate added',
    'ELECTION_STATUS_CHANGED': 'Voting opened or closed', 'ELECTION_DELETED': 'Election deleted',
}


def action_label(code):
    return ACTION_LABELS.get(code, (code or '').replace('_', ' ').capitalize())
