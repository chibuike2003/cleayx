"""Member erasure (NDPR right to be forgotten)."""
import secrets

from werkzeug.security import generate_password_hash

from ..extensions import db
from ..models import (Donation, ElectionVote, Fine, Membership, OfflinePaymentRequest, PasswordResetToken,
                      Payment, PaymentIntent, SupportMessage)
from .storage import remove_upload


def erase_member(member, keep_financial_records=True):
    """Remove a member's personal data.

    keep_financial_records=True (member self-service): the member row becomes an anonymous tombstone so
    organisations keep an intact payment/fine ledger, but no personal data remains.
    keep_financial_records=False (platform owner): every row belonging to the member is deleted.
    """
    member_id = member.id
    files = [member.picture_filename]

    SupportMessage.query.filter_by(member_id=member_id).delete()
    Membership.query.filter_by(member_id=member_id).delete()
    PasswordResetToken.query.filter_by(user_type='member', user_id=member_id).delete()
    PaymentIntent.query.filter_by(member_id=member_id, status='PENDING').delete()

    if keep_financial_records:
        Donation.query.filter_by(member_id=member_id).update({'member_name': 'Deleted member', 'member_email': ''})
        member.full_name = 'Deleted member'
        member.email = f'deleted-{member_id}-{secrets.token_hex(4)}@deleted.invalid'
        member.phone_number = f'deleted-{member_id}-{secrets.token_hex(4)}'
        member.local_government = ''
        member.state_of_origin = ''
        member.residential_address = ''
        member.picture_filename = ''
        member.last_login_ip = None
        member.password_hash = generate_password_hash(secrets.token_urlsafe(32))
        member.is_active = False
        member.session_version = (member.session_version or 0) + 1
    else:
        # Children before parents so foreign keys hold on PostgreSQL.
        files += [r.proof_filename for r in OfflinePaymentRequest.query.filter_by(member_id=member_id).all()]
        OfflinePaymentRequest.query.filter_by(member_id=member_id).delete()
        PaymentIntent.query.filter_by(member_id=member_id).delete()
        Payment.query.filter_by(member_id=member_id).delete()
        ElectionVote.query.filter_by(member_id=member_id).delete()
        Fine.query.filter_by(member_id=member_id).delete()
        Donation.query.filter_by(member_id=member_id).delete()
        db.session.delete(member)

    db.session.commit()
    for name in files:
        remove_upload(name)
