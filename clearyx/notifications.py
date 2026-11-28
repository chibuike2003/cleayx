"""Every email Clearyx sends, in one place.

Voice: plain, courteous Nigerian English, the way a well-run association writes to its members.
Open with "Dear <first name>,", put the facts in a "Label: value" table (rendered as a two-column
table by services/email.py), give at most one link on its own line (rendered as a button), and close
with "Warm regards, The Clearyx Team". Subjects say what happened, without brackets, capitals or
exclamation marks. British spelling throughout.
"""
from flask import current_app

from .services.email import send_email


def _naira(value):
    return f"₦{float(value or 0):,.2f}"


def _first(name):
    return (name or '').split(' ')[0] or 'Sir/Madam'


def _send(to, subject, body):
    recipients = [to] if isinstance(to, str) else list(to)
    return send_email(subject, recipients, body.strip() + "\n")


SIGN_OFF = "Warm regards,\nThe Clearyx Team"


# ----------------------------------------------------------------------------- organisations
def org_created(rep, dashboard_url):
    _send(rep.email, f"{rep.org_name} has been registered on Clearyx", f"""
Dear {_first(rep.full_name)},

Congratulations. {rep.org_name} has been registered on Clearyx and your dashboard is ready. Kindly share the reference code below with your members so that they can join, and invite your fellow executives from the dashboard.

Organisation: {rep.org_name}
Reference code: {rep.ref_code}
Your office: {rep.position_held}
Bank: {rep.bank_name}
Account: {rep.account_number}, {rep.account_name}

{dashboard_url}

Payments made by members will be paid straight into this bank account through Paystack.

{SIGN_OFF}
""")


def platform_new_org(rep):
    to = current_app.config.get('ADMIN_RECEIVER_EMAIL')
    if not to:
        return
    _send(to, f"New organisation registered: {rep.org_name}", f"""
A new organisation has registered on Clearyx.

Organisation: {rep.org_name}
Type: {rep.org_type}
Reference code: {rep.ref_code}
Registered by: {rep.full_name} ({rep.position_held})
Email: {rep.email}
Phone: {rep.phone_number}
Bank: {rep.bank_name}, {rep.account_number}
""")


def executive_invited(email, full_name, position, inviter, invite_url, ttl_days):
    _send(email, f"Invitation to join the executives of {inviter.org_name}", f"""
Dear {_first(full_name)},

{inviter.full_name}, the {inviter.position_held} of {inviter.org_name}, has invited you to join the executives of the organisation on Clearyx.

Your office: {position}
Organisation: {inviter.org_name}

{invite_url}

Kindly open the link above and choose a password to accept the invitation. The link will expire in {ttl_days} days. If you were not expecting this invitation, you may simply ignore this email.

{SIGN_OFF}
""")


def invitation_cancelled(email, full_name, org_name):
    _send(email, f"Your invitation to {org_name} has been withdrawn", f"""
Dear {_first(full_name)},

Please note that the invitation you received to join the executives of {org_name} has been withdrawn, so the link will no longer work.

If you believe this was done in error, kindly contact the organisation directly.

{SIGN_OFF}
""")


def primary_transferred(recipient, org_name, new_primary_name, is_new_primary):
    line = ("You are now the main executive" if is_new_primary
            else f"You have handed over the role of main executive to {new_primary_name}")
    _send(recipient.email, f"Change of main executive at {org_name}", f"""
Dear {_first(recipient.full_name)},

{line} for {org_name}.

Main executive: {new_primary_name}

{SIGN_OFF}
""")


# ----------------------------------------------------------------------------- bank account
def bank_change_requested(requester, new_bank, new_number, new_name, purpose):
    _send(requester.email, "Your request to change the bank account is awaiting approval", f"""
Dear {_first(requester.full_name)},

Your request to change the bank account of {requester.org_name} has been recorded. Another executive must approve it before it takes effect.

New bank: {new_bank}
Account number: {new_number}
Account name: {new_name}
Reason: {purpose}

{SIGN_OFF}
""")


def bank_change_needs_approval(executive, requester, new_bank, new_number, new_name, purpose, dashboard_url):
    _send(executive.email, f"Approval needed to change the bank account of {requester.org_name}", f"""
Dear {_first(executive.full_name)},

{requester.full_name}, the {requester.position_held}, has asked to change the bank account into which {requester.org_name} receives its money. This change needs the approval of a second executive.

New bank: {new_bank}
Account number: {new_number}
Account name: {new_name}
Reason: {purpose}

{dashboard_url}

Kindly look at the supporting document on your dashboard before you approve.

{SIGN_OFF}
""")


def bank_change_approved(executive, approver, new_bank, new_number, new_name):
    _send(executive.email, f"The bank account of {approver.org_name} has been changed", f"""
Dear {_first(executive.full_name)},

{approver.full_name} has approved the change. From now on, payments made by members will go into the new bank account.

Bank: {new_bank}
Account number: {new_number}
Account name: {new_name}

If nobody among the executives was expecting this change, kindly contact Clearyx support at once.

{SIGN_OFF}
""")


def bank_change_closed(executive, actor, withdrawn, new_bank, new_number):
    verb = 'withdrawn' if withdrawn else f'declined by {actor.full_name}'
    _send(executive.email, f"Request to change the bank account of {actor.org_name} {('withdrawn' if withdrawn else 'declined')}", f"""
Dear {_first(executive.full_name)},

The request to change the bank account of {actor.org_name} to {new_bank} ({new_number}) has been {verb}. Nothing has changed.

Current bank: {actor.bank_name}
Account number: {actor.account_number}

{SIGN_OFF}
""")


# ----------------------------------------------------------------------------- members
def member_welcome(member, dashboard_url):
    _send(member.email, "Welcome to Clearyx", f"""
Dear {_first(member.full_name)},

You are welcome. Your member account is ready. Kindly join your organisation with the reference code your executives gave you. After that, you can pay your dues and keep all your receipts in one place.

Email: {member.email}
Phone: {member.phone_number}

{dashboard_url}

You can sign in with either your email address or your phone number.

{SIGN_OFF}
""")


def platform_new_member(member):
    to = current_app.config.get('ADMIN_RECEIVER_EMAIL')
    if not to:
        return
    _send(to, f"New member account: {member.full_name}", f"""
A new member account has been created on Clearyx.

Name: {member.full_name}
Email: {member.email}
Phone: {member.phone_number}
Location: {member.local_government}, {member.state_of_origin}
""")


def new_sign_in(member, ip, reset_url):
    _send(member.email, "New sign-in to your Clearyx account", f"""
Dear {_first(member.full_name)},

Somebody has just signed in to your account from a network we have not seen before.

Network address: {ip}

If it was you, there is nothing more to do. If it was not you, kindly change your password at once.

{reset_url}

{SIGN_OFF}
""")


def membership_started(member, org, pending, dashboard_url):
    subject = (f"Your request to join {org.org_name} has been received" if pending
               else f"You are now a member of {org.org_name}")
    line = ("One of the executives will look at your request shortly. We will send you an email once it is approved." if pending
            else "You can now pay your dues, download your receipts and vote in its elections.")
    _send(member.email, subject, f"""
Dear {_first(member.full_name)},

{line}

Organisation: {org.org_name}
Reference code: {org.ref_code}

{dashboard_url}

{SIGN_OFF}
""")


def executives_new_member(executive, member, org, pending, members_url):
    subject = (f"{member.full_name} has asked to join {org.org_name}" if pending
               else f"{member.full_name} has joined {org.org_name}")
    line = ("The request is waiting for an executive to approve it." if pending
            else "The member joined with your reference code.")
    _send(executive.email, subject, f"""
Dear {_first(executive.full_name)},

{line}

Name: {member.full_name}
Email: {member.email}
Phone: {member.phone_number}
Location: {member.local_government}, {member.state_of_origin}

{members_url}

{SIGN_OFF}
""")


def membership_approved(member, org, dashboard_url):
    _send(member.email, f"Your membership of {org.org_name} has been approved", f"""
Dear {_first(member.full_name)},

We are pleased to inform you that the executives of {org.org_name} have approved your membership. You can now pay your dues, download your receipts and vote.

{dashboard_url}

{SIGN_OFF}
""")


# ----------------------------------------------------------------------------- money
def payment_receipt(member, org_name, payment, item_title, verify_url):
    _send(member.email, f"Your receipt from {org_name}, {payment.receipt_id}", f"""
Dear {_first(member.full_name)},

Thank you. Your payment has been received, and this email serves as your receipt.

Receipt number: {payment.receipt_id}
Paid to: {org_name}
Purpose: {item_title}
Amount: {_naira(payment.amount_paid)}
Service charge: {_naira(payment.service_fee)}
Total paid: {_naira(payment.total_amount)}
Payment reference: {payment.paystack_ref}

{verify_url}

Anybody can confirm that this receipt is genuine by opening the link above.

{SIGN_OFF}
""")


def executives_payment_received(executive, member, item_title, payment, org_name):
    _send(executive.email, f"{member.full_name} has paid {_naira(payment.amount_paid)} for {item_title}", f"""
Dear {_first(executive.full_name)},

A payment to {org_name} has been confirmed.

Member: {member.full_name}
Purpose: {item_title}
Amount to the organisation: {_naira(payment.amount_paid)}
Receipt number: {payment.receipt_id}

{SIGN_OFF}
""")


def transfer_receipt(member, org_name, receipt_id, item_title, amount, bank_ref, verify_url):
    _send(member.email, f"Your bank transfer to {org_name} has been confirmed, {receipt_id}", f"""
Dear {_first(member.full_name)},

The executives of {org_name} have confirmed your bank transfer and recorded it against your name. This email serves as your receipt.

Receipt number: {receipt_id}
Purpose: {item_title}
Amount: {_naira(amount)}
Bank reference: {bank_ref}

{verify_url}

{SIGN_OFF}
""")


def due_reminder(member, org_name, due, outstanding, pay_url):
    deadline = f"\nPay on or before: {due.due_date}" if due.due_date else ""
    note = f"\n{due.message}\n" if due.message else ""
    _send(member.email, f"Reminder: {due.title}, {org_name}", f"""
Dear {_first(member.full_name)},

This is a gentle reminder from the executives of {org_name} about a due you have not finished paying.

Due: {due.title}
Amount: {_naira(due.amount)}
Balance to pay: {_naira(outstanding)}{deadline}
{note}
{pay_url}

If you have already paid by bank transfer, kindly reply to your executives with the bank reference so that it can be recorded.

{SIGN_OFF}
""")


def donation_thanks(donation, rep):
    purpose = f"\nPurpose: {donation.note}" if donation.note else ""
    _send(donation.member_email, f"Thank you from {rep.org_name}", f"""
Dear {_first(donation.member_name)},

On behalf of the executives and members of {rep.org_name}, I write to thank you most sincerely for your donation. It is truly appreciated.

Amount: {_naira(donation.amount)}{purpose}

God bless you.

Yours faithfully,
{rep.full_name}
{rep.position_held}, {rep.org_name}
""")


# ----------------------------------------------------------------------------- messages
def executives_new_message(executive_emails, member, org_name, subject, message, inbox_url):
    _send(executive_emails, f"New message from {member.full_name}: {subject}", f"""
{member.full_name} has written to the executives of {org_name}.

“{message}”

From: {member.full_name}
Email: {member.email}

{inbox_url}

Kindly reply from your Messages page so that the conversation is kept on record.
""")


def executives_follow_up(executive_emails, member, subject, reply_text, inbox_url):
    _send(executive_emails, f"{member.full_name} has replied: {subject}", f"""
{member.full_name} has added to the message titled “{subject}”.

“{reply_text}”

{inbox_url}
""")


def member_reply(member_email, member_name, org_name, subject, response_text, messages_url):
    _send(member_email, f"Reply from {org_name}: {subject}", f"""
Dear {_first(member_name)},

The executives of {org_name} have replied to your message.

“{response_text}”

{messages_url}

You can respond from your messages page.

{SIGN_OFF}
""")


# ----------------------------------------------------------------------------- account security
def password_reset(email, name, reset_url):
    _send(email, "Reset your Clearyx password", f"""
Dear {_first(name)},

We received a request to reset the password of your Clearyx account. If you made this request, kindly choose a new password with the link below.

{reset_url}

The link can only be used once and will expire in one hour. If you did not make this request, kindly ignore this email. Your password will remain the same.

{SIGN_OFF}
""")


def password_changed(user, login_url):
    _send(user.email, "Your Clearyx password has been changed", f"""
Dear {_first(user.full_name)},

This is to let you know that your password has just been changed, and every other device has been signed out.

{login_url}

If you did not do this, kindly reset your password at once and inform the executives of your organisation.

{SIGN_OFF}
""")


def smtp_test(email):
    return send_email("Clearyx test email", [email], f"""
This is a test message from Clearyx.

If you are reading this, it means emails are going out as they should.

{SIGN_OFF}
""", async_send=False)
