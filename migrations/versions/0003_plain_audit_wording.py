"""Rewrite older record-of-actions entries in plain wording and reseal each organisation's chain.

Entries written before the wording change carried status codes ("[PENDING_APPROVAL]", "[Tier: ALL]"),
database ids ("#12"), email addresses and words such as "offline" and "settlement". This rewrites them
into the same sentences the app now writes, then recomputes every hash so the chain verifies again.
Entries written before hashing existed are sealed as well, so each chain now starts at its first entry.

Anything that does not match a known older format is left as it is. Downgrade is a no-op.

Revision ID: 0003_plain_audit_wording
Revises: 0002_platform_upgrade
"""
import hashlib
import json
import re

import sqlalchemy as sa
from alembic import op

revision = '0003_plain_audit_wording'
down_revision = '0002_platform_upgrade'
branch_labels = None
depends_on = None

GENESIS = '0' * 64


def _s(n):
    return '' if str(n) == '1' else 's'


# action -> [(pattern, replacement function)]; the first full match wins.
RULES = {
    'ADMIN_INVITED': [
        (r"Invited (?P<name>.+?) <[^<>]+> as (?P<pos>.+)",
         lambda m: f"Invited {m['name']} to join the executive as {m['pos']}"),
    ],
    'ADMIN_JOINED': [
        (r"(?P<name>.+) accepted the executive invitation",
         lambda m: f"{m['name']} accepted the invitation and joined the executive"),
    ],
    'APPROVAL_MODE_TOGGLED': [
        (r"Member approval gate (?P<v>enabled|disabled).*",
         lambda m: f"Turned {'on' if m['v'] == 'enabled' else 'off'} approval for new members"),
    ],
    'TRANSPARENCY_TOGGLED': [
        (r"Member financial transparency (?P<v>ENABLED|DISABLED).*",
         lambda m: "Allowed members to see the summary of accounts" if m['v'] == 'ENABLED'
         else "Stopped members from seeing the summary of accounts"),
        (r"Turned (?P<v>on|off) open books for members",
         lambda m: "Allowed members to see the summary of accounts" if m['v'] == 'on'
         else "Stopped members from seeing the summary of accounts"),
    ],
    'DIRECTORY_LISTING_TOGGLED': [
        (r"Organi[sz]ation (?P<v>listed in|hidden from) the member directory",
         lambda m: "Listed the organisation in the public directory" if m['v'] == 'listed in'
         else "Removed the organisation from the public directory"),
    ],
    'BANK_CHANGE_REQUESTED': [
        (r"Requested settlement change to (?P<bank>.+?) — (?P<no>\d+)(?: \(.*\))?",
         lambda m: f"Asked to change the bank account to {m['bank']} ({m['no']})"),
        (r"Asked to change the settlement account to (?P<rest>.+)",
         lambda m: f"Asked to change the bank account to {m['rest']}"),
    ],
    'BANK_CHANGE_APPROVED': [
        (r"Approved settlement change to (?P<bank>.+?) — (?P<no>\d+)",
         lambda m: f"Approved the new bank account: {m['bank']} ({m['no']})"),
        (r"Approved the new settlement account: (?P<rest>.+)",
         lambda m: f"Approved the new bank account: {m['rest']}"),
    ],
    'BANK_CHANGE_REJECTED': [
        (r"Bank change request #\d+ closed without applying|Closed the request to change the settlement account.*",
         lambda m: "Closed the request to change the bank account. The current account remains in use."),
    ],
    'EXPENSE_LOGGED': [
        (r"Logged expense '(?P<t>.+)' \((?P<amt>₦[\d,.]+)\) \[(?P<st>[A-Z_]+)\]",
         lambda m: f"Recorded the expense \"{m['t']}\" of {m['amt']}"
         + (" (awaiting a second signature)" if m['st'] == 'PENDING_APPROVAL' else "")),
        (r"Recorded expense (?P<rest>\".+)", lambda m: f"Recorded the expense {m['rest']}"),
    ],
    'EXPENSE_COUNTERSIGNED': [
        (r"Countersigned expense '(?P<t>.+)' \((?P<amt>₦[\d,.]+)\)",
         lambda m: f"Signed the expense \"{m['t']}\" of {m['amt']}"),
        (r"Countersigned expense (?P<rest>\".+)", lambda m: f"Signed the expense {m['rest']}"),
    ],
    'EXPENSE_DELETION_REQUESTED': [
        (r"Requested deletion of (?:verified )?expense '(?P<t>.+)' \((?P<amt>₦[\d,.]+)\)",
         lambda m: f"Asked for the expense \"{m['t']}\" ({m['amt']}) to be removed"),
        (r"Asked for expense (?P<rest>\".+)", lambda m: f"Asked for the expense {m['rest']}"),
    ],
    'EXPENSE_DELETION_CANCELLED': [
        (r"Kept expense '(?P<t>.+)' \(deletion request withdrawn\)",
         lambda m: f"Kept the expense \"{m['t']}\" (removal request withdrawn)"),
        (r"Kept expense (?P<rest>\".+)", lambda m: f"Kept the expense {m['rest']}"),
    ],
    'EXPENSE_DELETED': [
        (r"Deleted expense '(?P<t>.+)' \((?P<amt>₦[\d,.]+)\)",
         lambda m: f"Removed the expense \"{m['t']}\" of {m['amt']}"),
        (r"Removed expense (?P<rest>\".+)", lambda m: f"Removed the expense {m['rest']}"),
    ],
    'MEMBER_APPROVED': [
        (r"Approved membership for (?P<name>.+?) \(#\d+\)", lambda m: f"Approved {m['name']} as a member"),
    ],
    'MEMBER_UPDATED': [
        (r"Updated member #\d+ \((?P<name>.+)\) — Tier: (?P<tier>.+)",
         lambda m: f"Updated the record of {m['name']} (tier: {m['tier']})"),
    ],
    'MEMBER_REMOVED': [
        (r"Removed (?P<name>.+) from the organi[sz]ation", lambda m: f"Removed {m['name']} from the membership register"),
    ],
    'DUE_CREATED': [
        (r"Published due '(?P<t>.+)' \((?P<amt>₦[\d,.]+)\) \[Tier: (?P<tier>.+)\]",
         lambda m: f"Published the due \"{m['t']}\" of {m['amt']}"
         + (f" for {m['tier']} members" if m['tier'] != 'ALL' else "")),
    ],
    'DUE_UPDATED': [
        (r"Edited due '(?P<t>.+)' \((?P<amt>₦[\d,.]+)\)", lambda m: f"Edited the due \"{m['t']}\" (now {m['amt']})"),
    ],
    'DUE_DELETION_REQUESTED': [
        (r"Requested deletion of due '(?P<t>.+)'", lambda m: f"Asked for the due \"{m['t']}\" to be removed"),
    ],
    'DUE_DELETION_CANCELLED': [
        (r"Kept due '(?P<t>.+)' \(deletion request withdrawn\)",
         lambda m: f"Kept the due \"{m['t']}\" (removal request withdrawn)"),
    ],
    'DUE_DELETED': [
        (r"Deleted due '(?P<t>.+)'", lambda m: f"Removed the due \"{m['t']}\""),
    ],
    'DUE_REMINDERS_SENT': [
        (r"Sent reminders for '(?P<t>.+)' to (?P<n>\d+) member\(s\)",
         lambda m: f"Sent payment reminders for \"{m['t']}\" to {m['n']} member{_s(m['n'])}"),
    ],
    'LATE_FINES_APPLIED': [
        (r"Applied (?P<amt>₦[\d,.]+) late fine for '(?P<t>.+)' to (?P<n>\d+) member\(s\)",
         lambda m: f"Charged the {m['amt']} late fee for \"{m['t']}\" to {m['n']} member{_s(m['n'])}"),
    ],
    'FINES_ISSUED': [
        (r"Issued fine '(?P<t>.+)' \((?P<amt>₦[\d,.]+)\) to (?P<n>\d+) member\(s\)",
         lambda m: f"Fined {m['n']} member{_s(m['n'])} {m['amt']} for \"{m['t']}\""),
    ],
    'OFFLINE_PAYMENT_LOGGED': [
        (r"Logged (?:offline|bank) transfer (?P<amt>₦[\d,.]+) for (?P<name>.+?) \(Ref: .*\)",
         lambda m: f"Recorded a bank transfer of {m['amt']} from {m['name']}"),
    ],
    'OFFLINE_PAYMENT_APPROVED': [
        (r"Approved (?:offline|bank) payment (?P<rec>\S+) \((?P<amt>₦[\d,.]+)\)",
         lambda m: f"Confirmed a bank transfer of {m['amt']} and issued receipt {m['rec']}"),
    ],
    'OFFLINE_PAYMENT_REJECTED': [
        (r"Rejected offline payment request #\d+", lambda m: "Declined a recorded bank transfer"),
    ],
    'PRIMARY_TRANSFERRED': [
        (r"(?:Primary admin role transferred to|Handed over the primary executive role to) (?P<name>.+)",
         lambda m: f"Handed over the role of main executive to {m['name']}"),
    ],
    'ELECTION_CREATED': [
        (r"Created election '(?P<t>.+)'", lambda m: f"Opened the election \"{m['t']}\""),
    ],
    'CANDIDATE_ADDED': [
        (r"Added (?P<name>.+?) for (?P<pos>.+?) in '(?P<t>.+)'",
         lambda m: f"Added {m['name']} as a candidate for {m['pos']} in \"{m['t']}\""),
    ],
    'ELECTION_STATUS_CHANGED': [
        (r"Election '(?P<t>.+)' marked (?P<st>[A-Z]+)",
         lambda m: f"{'Reopened' if m['st'] == 'ACTIVE' else 'Closed'} voting for \"{m['t']}\""),
    ],
    'ELECTION_DELETED': [
        (r"Deleted election '(?P<t>.+)' and its votes", lambda m: f"Deleted the election \"{m['t']}\" and all its votes"),
    ],
}


def plain_wording(action, details):
    for pattern, build in RULES.get(action, ()):
        match = re.fullmatch(pattern, details or '')
        if match:
            return build(match)
    return details


def _digest(prev_hash, row):
    # Must stay identical to clearyx/services/audit.py::_digest.
    payload = json.dumps({
        'ref_code': row['ref_code'],
        'actor_name': row['actor_name'],
        'actor_role': row['actor_role'],
        'action': row['action'],
        'details': row['details'] or '',
        'ip_address': row['ip_address'] or '',
        'created_at': row['created_at'].isoformat(timespec='seconds') if row['created_at'] else '',
    }, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256((prev_hash + payload).encode('utf-8')).hexdigest()


audit_logs = sa.table(
    'audit_logs',
    sa.column('id', sa.Integer), sa.column('ref_code', sa.String), sa.column('actor_name', sa.String),
    sa.column('actor_role', sa.String), sa.column('action', sa.String), sa.column('details', sa.Text),
    sa.column('ip_address', sa.String), sa.column('created_at', sa.DateTime),
    sa.column('prev_hash', sa.String), sa.column('entry_hash', sa.String),
)


def upgrade():
    bind = op.get_bind()
    rows = [dict(r._mapping) for r in bind.execute(sa.select(audit_logs).order_by(audit_logs.c.id))]
    last_hash = {}
    for row in rows:
        row['details'] = plain_wording(row['action'], row['details'])
        prev = last_hash.get(row['ref_code'], GENESIS)
        entry_hash = _digest(prev, row)
        last_hash[row['ref_code']] = entry_hash
        bind.execute(audit_logs.update().where(audit_logs.c.id == row['id'])
                     .values(details=row['details'], prev_hash=prev, entry_hash=entry_hash))


def downgrade():
    pass
