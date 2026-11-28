"""Every email renders cleanly in the branded template, with the new copy."""
import inspect
import re
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from clearyx import notifications


def _fixtures():
    rep = NS(full_name='Adaeze Okonkwo', email='ada@example.com', org_name='Lagos Alumni Association',
             org_type='Alumni Association', ref_code='CLX-ABC123', position_held='Financial Secretary',
             bank_name='GTBank', account_number='0123456789', account_name='LAGOS ALUMNI', phone_number='0803')
    member = NS(full_name='Chiamaka Obi', email='chi@example.com', phone_number='0805', local_government='Ikeja',
                state_of_origin='Lagos')
    payment = NS(receipt_id='CLX-REC-8F3A19C2', amount_paid=Decimal('25000.00'), service_fee=Decimal('300.00'),
                 total_amount=Decimal('25300.00'), paystack_ref='CLX_abc')
    due = NS(title='2027 Annual dues', amount=Decimal('25000'), due_date='2027-03-31', message='Early payment appreciated.')
    donation = NS(member_email='chi@example.com', member_name='Chiamaka Obi', amount=Decimal('5000'), note='Building fund')
    url = 'https://clearyx.example/x'
    return {
        'org_created': (rep, url), 'platform_new_org': (rep,),
        'executive_invited': ('t@example.com', 'Tunde Bakare', 'Treasurer', rep, url, 7),
        'invitation_cancelled': ('t@example.com', 'Tunde Bakare', 'Lagos Alumni Association'),
        'primary_transferred': (rep, 'Lagos Alumni Association', 'Tunde Bakare', False),
        'bank_change_requested': (rep, 'Access Bank', '1234567890', 'LAGOS ALUMNI', 'New board'),
        'bank_change_needs_approval': (rep, rep, 'Access Bank', '1234567890', 'LAGOS ALUMNI', 'New board', url),
        'bank_change_approved': (rep, rep, 'Access Bank', '1234567890', 'LAGOS ALUMNI'),
        'bank_change_closed': (rep, rep, True, 'Access Bank', '1234567890'),
        'member_welcome': (member, url), 'platform_new_member': (member,), 'new_sign_in': (member, '10.0.0.2', url),
        'membership_started': (member, rep, True, url), 'executives_new_member': (rep, member, rep, False, url),
        'membership_approved': (member, rep, url),
        'payment_receipt': (member, 'Lagos Alumni Association', payment, '2027 Annual dues', url),
        'executives_payment_received': (rep, member, '2027 Annual dues', payment, 'Lagos Alumni Association'),
        'transfer_receipt': (member, 'Lagos Alumni Association', 'CLX-REC-1', 'Reunion levy', Decimal('10000'), 'NIP-1', url),
        'due_reminder': (member, 'Lagos Alumni Association', due, Decimal('12500'), url),
        'donation_thanks': (donation, rep),
        'executives_new_message': (['ada@example.com'], member, 'Lagos Alumni Association', 'Receipt query', 'Where is my receipt?', url),
        'executives_follow_up': (['ada@example.com'], member, 'Receipt query', 'Any update?', url),
        'member_reply': ('chi@example.com', 'Chiamaka Obi', 'Lagos Alumni Association', 'Receipt query', 'Sent again.', url),
        'password_reset': ('chi@example.com', 'Chiamaka Obi', url), 'password_changed': (member, url),
        'smtp_test': ('ada@example.com',),
    }


def test_every_notification_is_covered():
    public = {n for n, f in inspect.getmembers(notifications, inspect.isfunction)
              if not n.startswith('_') and f.__module__ == notifications.__name__}
    assert public == set(_fixtures()), public ^ set(_fixtures())


@pytest.mark.parametrize('name', sorted(_fixtures()))
def test_notification_renders(app, name):
    app.config['ADMIN_RECEIVER_EMAIL'] = 'owner@example.com'
    with app.test_request_context():
        app.sent_emails.clear()
        getattr(notifications, name)(*_fixtures()[name])
    assert len(app.sent_emails) == 1
    msg = app.sent_emails[0]
    assert not re.search(r'[\[\]!]|ACTION REQUIRED|NEW ', msg.subject), msg.subject   # calm subjects
    for text in (msg.subject, msg.body, msg.html):
        assert 'None' not in text and not re.search(r'\{[a-z_][\w.]*\}', text)            # no unfilled placeholders
    assert '#F5F2EA' in msg.html and 'Clearyx' in msg.html                            # branded template
    assert 'color-scheme" content="light only"' in msg.html                           # dark-mode safe
