"""The 0003 migration turns older record-of-actions wording into the plain sentences the app writes today."""
import importlib.util
import pathlib

import pytest

_path = pathlib.Path(__file__).resolve().parents[1] / 'migrations' / 'versions' / '0003_plain_audit_wording.py'
_spec = importlib.util.spec_from_file_location('mig0003', _path)
mig = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mig)

CASES = [
    ('ADMIN_INVITED', 'Invited Ngozi Eze <ngozi@example.com> as General Secretary',
     'Invited Ngozi Eze to join the executive as General Secretary'),
    ('ADMIN_JOINED', 'Tunde Bakare accepted the executive invitation',
     'Tunde Bakare accepted the invitation and joined the executive'),
    ('APPROVAL_MODE_TOGGLED', 'Member approval gate enabled (new members require admin approval)',
     'Turned on approval for new members'),
    ('TRANSPARENCY_TOGGLED', 'Member financial transparency DISABLED (treasury summary hidden from members)',
     'Stopped members from seeing the summary of accounts'),
    ('DIRECTORY_LISTING_TOGGLED', 'Organization listed in the member directory',
     'Listed the organisation in the public directory'),
    ('BANK_CHANGE_REQUESTED', 'Requested settlement change to Access Bank — 0987654321 (LAGOS ALUMNI)',
     'Asked to change the bank account to Access Bank (0987654321)'),
    ('BANK_CHANGE_APPROVED', 'Approved settlement change to Access Bank — 0987654321',
     'Approved the new bank account: Access Bank (0987654321)'),
    ('BANK_CHANGE_REJECTED', 'Bank change request #4 closed without applying',
     'Closed the request to change the bank account. The current account remains in use.'),
    ('EXPENSE_LOGGED', "Logged expense 'Chairs' (₦45,000.00) [PENDING_APPROVAL]",
     'Recorded the expense "Chairs" of ₦45,000.00 (awaiting a second signature)'),
    ('EXPENSE_LOGGED', "Logged expense 'Hosting' (₦36,000.00) [VERIFIED]", 'Recorded the expense "Hosting" of ₦36,000.00'),
    ('EXPENSE_COUNTERSIGNED', "Countersigned expense 'Chairs' (₦45,000.00)", 'Signed the expense "Chairs" of ₦45,000.00'),
    ('EXPENSE_DELETION_REQUESTED', "Requested deletion of verified expense 'Chairs' (₦45,000.00)",
     'Asked for the expense "Chairs" (₦45,000.00) to be removed'),
    ('EXPENSE_DELETION_CANCELLED', "Kept expense 'Chairs' (deletion request withdrawn)",
     'Kept the expense "Chairs" (removal request withdrawn)'),
    ('EXPENSE_DELETED', "Deleted expense 'Chairs' (₦45,000.00)", 'Removed the expense "Chairs" of ₦45,000.00'),
    ('MEMBER_APPROVED', 'Approved membership for Chiamaka Obi (#7)', 'Approved Chiamaka Obi as a member'),
    ('MEMBER_UPDATED', 'Updated member #7 (Chiamaka Obi) — Tier: Full Member',
     'Updated the record of Chiamaka Obi (tier: Full Member)'),
    ('MEMBER_REMOVED', 'Removed Chiamaka Obi from the organization', 'Removed Chiamaka Obi from the membership register'),
    ('DUE_CREATED', "Published due 'Annual dues' (₦25,000.00) [Tier: ALL]", 'Published the due "Annual dues" of ₦25,000.00'),
    ('DUE_CREATED', "Published due 'Levy' (₦5,000.00) [Tier: Full Member]",
     'Published the due "Levy" of ₦5,000.00 for Full Member members'),
    ('DUE_UPDATED', "Edited due 'Levy' (₦6,000.00)", 'Edited the due "Levy" (now ₦6,000.00)'),
    ('DUE_DELETION_REQUESTED', "Requested deletion of due 'Levy'", 'Asked for the due "Levy" to be removed'),
    ('DUE_DELETION_CANCELLED', "Kept due 'Levy' (deletion request withdrawn)", 'Kept the due "Levy" (removal request withdrawn)'),
    ('DUE_DELETED', "Deleted due 'Levy'", 'Removed the due "Levy"'),
    ('DUE_REMINDERS_SENT', "Sent reminders for 'Levy' to 1 member(s)", 'Sent payment reminders for "Levy" to 1 member'),
    ('LATE_FINES_APPLIED', "Applied ₦2,000.00 late fine for 'Levy' to 3 member(s)",
     'Charged the ₦2,000.00 late fee for "Levy" to 3 members'),
    ('FINES_ISSUED', "Issued fine 'Lateness' (₦500.00) to 2 member(s)", 'Fined 2 members ₦500.00 for "Lateness"'),
    ('OFFLINE_PAYMENT_LOGGED', 'Logged offline transfer ₦12,500.00 for Chiamaka Obi (Ref: NIP-777)',
     'Recorded a bank transfer of ₦12,500.00 from Chiamaka Obi'),
    ('OFFLINE_PAYMENT_APPROVED', 'Approved offline payment CLX-REC-F6D521B7 (₦10,000.00)',
     'Confirmed a bank transfer of ₦10,000.00 and issued receipt CLX-REC-F6D521B7'),
    ('OFFLINE_PAYMENT_REJECTED', 'Rejected offline payment request #3', 'Declined a recorded bank transfer'),
    ('PRIMARY_TRANSFERRED', 'Primary admin role transferred to Tunde Bakare',
     'Handed over the role of main executive to Tunde Bakare'),
    ('ELECTION_CREATED', "Created election 'Council'", 'Opened the election "Council"'),
    ('CANDIDATE_ADDED', "Added Kemi Lawal for Welfare Officer in 'Council'",
     'Added Kemi Lawal as a candidate for Welfare Officer in "Council"'),
    ('ELECTION_STATUS_CHANGED', "Election 'Council' marked CLOSED", 'Closed voting for "Council"'),
    ('ELECTION_DELETED', "Deleted election 'Council' and its votes", 'Deleted the election "Council" and all its votes'),
]


@pytest.mark.parametrize('action,old,new', CASES)
def test_older_wording_is_rewritten(action, old, new):
    assert mig.plain_wording(action, old) == new


@pytest.mark.parametrize('action,_old,new', CASES)
def test_current_wording_is_left_alone(action, _old, new):
    assert mig.plain_wording(action, new) == new


def test_digest_matches_the_app():
    from datetime import datetime
    from types import SimpleNamespace
    from clearyx.services.audit import _digest
    row = dict(ref_code='CLX-1', actor_name='Ada', actor_role='Treasurer', action='DUE_CREATED',
               details='Published the due "Levy" of ₦5,000.00', ip_address='127.0.0.1',
               created_at=datetime(2026, 11, 28, 9, 30, 5))
    assert mig._digest('0' * 64, row) == _digest('0' * 64, SimpleNamespace(**row))
