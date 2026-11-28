"""Organisation admin dashboard and governance APIs."""
import csv
import io
import secrets

from flask import Blueprint, Response, current_app, jsonify, redirect, render_template, request, url_for

from .. import config, notifications
from ..extensions import db
from ..models import (
    AccountChangeRequest, AdminInvite, AuditLog, CENT, Donation, Due, Election, ElectionCandidate,
    ElectionVote, Expense, Fine, Member, Membership, OfflinePaymentRequest, OrgRep, Payment,
    PaymentIntent, SupportMessage, utcnow,
)
from ..security import get_active_rep, is_valid_nuban, parse_local_datetime, to_int
from ..services import paystack
from ..services.audit import audit, log_audit, verify_chain
from ..services.finance import (
    ZERO, build_org_analytics, compute_member_org_debt, generate_receipt_id, get_dashboard_data,
    get_payment_item_title, is_due_applicable_to_member, parse_money,
)
from ..services.ratelimit import check_rate_limit
from ..services.storage import remove_upload, save_upload

bp = Blueprint('admin', __name__)


def _has_co_admins(rep):
    return OrgRep.query.filter_by(ref_code=rep.ref_code, is_active=True).count() > 1


@bp.route('/api/invite-admin', methods=['POST'])
def invite_admin():
    current_admin = get_active_rep()
    if not current_admin:
        return jsonify({"error": "Your session has ended. Kindly sign in again."}), 401

    data = request.get_json() or {}

    full_name = (data.get('full_name') or '').strip()
    email = (data.get('email') or '').strip().lower()
    phone_number = (data.get('phone_number') or '').strip()
    position_held = (data.get('position_held') or '').strip()

    if not all([full_name, email, phone_number, position_held]):
        return jsonify({"error": "Kindly fill in all the fields."}), 400

    if '@' not in email:
        return jsonify({"error": "Kindly enter a valid email address."}), 400

    if OrgRep.query.filter(db.func.lower(OrgRep.email) == email).first():
        return jsonify({"error": "An executive with this email address already exists."}), 400

    if AdminInvite.query.filter_by(email=email, ref_code=current_admin.ref_code, is_used=False).first():
        return jsonify({"error": "An invitation has already been sent to this email address."}), 400

    token = secrets.token_urlsafe(32)

    invite = AdminInvite(
        token=token,
        ref_code=current_admin.ref_code,
        full_name=full_name,
        email=email,
        phone_number=phone_number,
        position_held=position_held,
    )

    db.session.add(invite)
    db.session.commit()

    invite_url = url_for('auth.accept_invite', token=token, _external=True)

    notifications.executive_invited(email, full_name, position_held, current_admin, invite_url, config.INVITE_TTL_DAYS)
    audit(current_admin, 'ADMIN_INVITED', f"Invited {full_name} to join the executive as {position_held}")

    return jsonify({
        "message": "The invitation has been sent.",
        "email_sent": True,
        "invite_url": invite_url
    }), 200


@bp.route('/api/delete-invite/<int:invite_id>', methods=['POST', 'DELETE'])
def delete_invite(invite_id):
    """Cancel/delete a pending admin invite (same org only)."""
    current_admin = get_active_rep()
    if not current_admin:
        return jsonify({"error": "Your session has ended. Kindly sign in again."}), 401

    invite = db.session.get(AdminInvite, invite_id)
    if not invite:
        return jsonify({"error": "We could not find that invitation."}), 404

    if invite.ref_code != current_admin.ref_code:
        return jsonify({"error": "You are not allowed to do this."}), 403

    if invite.is_used:
        return jsonify({"error": "This invitation has already been accepted, so it cannot be withdrawn."}), 400

    invitee_email = invite.email
    invitee_name = invite.full_name
    org_name = invite.org_name

    db.session.delete(invite)
    db.session.commit()

    notifications.invitation_cancelled(invitee_email, invitee_name, org_name)

    return jsonify({
        "message": "The invitation has been withdrawn.",
        "email_sent": True,
    }), 200


@bp.route('/api/request-account-change', methods=['POST'])
def request_account_change():
    requester = get_active_rep()
    if not requester:
        return jsonify({"error": "Your session has ended. Kindly sign in again."}), 401

    existing_request = AccountChangeRequest.query.filter_by(
        ref_code=requester.ref_code,
        status='PENDING'
    ).first()
    if existing_request:
        return jsonify({"error": "There is already a request to change your organisation’s bank account waiting for approval."}), 400

    purpose = (request.form.get('purpose_of_change') or '').strip()
    new_bank = (request.form.get('new_bank_name') or '').strip()
    new_acc_no = (request.form.get('new_account_number') or '').strip()
    new_acc_name = (request.form.get('new_account_name') or '').strip()
    doc_file = request.files.get('document')

    if not all([purpose, new_bank, new_acc_no, new_acc_name, doc_file and doc_file.filename]):
        return jsonify({"error": "Kindly fill in all the fields and attach the supporting document."}), 400

    if not is_valid_nuban(new_acc_no):
        return jsonify({"error": "Kindly enter a valid 10-digit account number."}), 400

    try:
        filename = save_upload(doc_file, 'doc', config.ALLOWED_EXTENSIONS, private=True)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    change_request = AccountChangeRequest(
        ref_code=requester.ref_code,
        requested_by_id=requester.id,
        purpose_of_change=purpose,
        document_filename=filename,
        new_bank_name=new_bank,
        new_account_number=new_acc_no,
        new_account_name=new_acc_name
    )
    db.session.add(change_request)
    db.session.commit()
    audit(requester, 'BANK_CHANGE_REQUESTED', f"Asked to change the bank account to {new_bank} ({new_acc_no})")

    org_admins = OrgRep.query.filter_by(ref_code=requester.ref_code).all()
    dashboard_url = url_for('admin.dashboard', _external=True)

    notifications.bank_change_requested(requester, new_bank, new_acc_no, new_acc_name, purpose)

    for admin in org_admins:
        if admin.id != requester.id:
            notifications.bank_change_needs_approval(admin, requester, new_bank, new_acc_no, new_acc_name, purpose, dashboard_url)

    return jsonify({"message": "Your request has been recorded. The other executives have been notified by email."}), 201


@bp.route('/api/approve-account-change/<int:request_id>', methods=['POST'])
def approve_account_change(request_id):
    approver = get_active_rep()
    if not approver:
        return jsonify({"error": "Your session has ended. Kindly sign in again."}), 401

    change_req = db.session.get(AccountChangeRequest, request_id)
    if not change_req:
        return jsonify({"error": "We could not find that request."}), 404

    if change_req.ref_code != approver.ref_code:
        return jsonify({"error": "You are not allowed to do this."}), 403

    if change_req.requested_by_id == approver.id:
        return jsonify({"error": "You cannot approve a request you made yourself. Another executive must approve it."}), 400

    if change_req.status != 'PENDING':
        return jsonify({"error": "This request has already been attended to."}), 400

    change_req.status = 'APPROVED'
    change_req.approved_by_id = approver.id

    subaccount_code = paystack.create_or_update_subaccount(
        approver.org_name,
        change_req.new_bank_name,
        change_req.new_account_number,
        existing_code=approver.subaccount_code
    )

    all_org_admins = OrgRep.query.filter_by(ref_code=approver.ref_code).all()
    for admin in all_org_admins:
        admin.bank_name = change_req.new_bank_name
        admin.account_number = change_req.new_account_number
        admin.account_name = change_req.new_account_name
        if subaccount_code:
            admin.subaccount_code = subaccount_code

    db.session.commit()
    audit(approver, 'BANK_CHANGE_APPROVED', f"Approved the new bank account: {change_req.new_bank_name} ({change_req.new_account_number})")

    for admin in all_org_admins:
        notifications.bank_change_approved(admin, approver, change_req.new_bank_name, change_req.new_account_number, change_req.new_account_name)

    return jsonify({"message": "Approved. Payments will now go into the new bank account."}), 200


@bp.route('/api/reject-account-change/<int:request_id>', methods=['POST'])
def reject_account_change(request_id):
    """Allow any org admin (including the requester cancelling or a co-admin declining) to reject a pending bank change."""
    actor = get_active_rep()
    if not actor:
        return jsonify({"error": "Your session has ended. Kindly sign in again."}), 401

    change_req = db.session.get(AccountChangeRequest, request_id)
    if not change_req:
        return jsonify({"error": "We could not find that request."}), 404
    if change_req.ref_code != actor.ref_code:
        return jsonify({"error": "You are not allowed to do this."}), 403

    if change_req.status != 'PENDING':
        return jsonify({"error": "This request has already been attended to."}), 400

    change_req.status = 'REJECTED'
    change_req.approved_by_id = actor.id
    db.session.commit()
    audit(actor, 'BANK_CHANGE_REJECTED', "Closed the request to change the bank account. The current account remains in use.")

    action_word = "cancelled" if change_req.requested_by_id == actor.id else f"declined by {actor.full_name}"
    for admin in OrgRep.query.filter_by(ref_code=actor.ref_code).all():
        notifications.bank_change_closed(admin, actor, change_req.requested_by_id == actor.id, change_req.new_bank_name, change_req.new_account_number)

    return jsonify({"message": f"The request to change the bank account has been {action_word}."}), 200


@bp.route('/api/admin/expenses/create', methods=['POST'])
def create_expense():
    rep = get_active_rep()
    if not rep:
        return jsonify({"error": "Your session has ended. Kindly sign in again."}), 401

    title = (request.form.get('title') or '').strip()
    category = (request.form.get('category') or 'General').strip()
    description = (request.form.get('description') or '').strip()
    amount_raw = request.form.get('amount')
    doc_file = request.files.get('document')

    if not title or not amount_raw:
        return jsonify({"error": "Kindly enter what the money was spent on and the amount."}), 400

    try:
        amount_val = parse_money(amount_raw)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    filename = None
    if doc_file and doc_file.filename:
        try:
            filename = save_upload(doc_file, 'exp', config.ALLOWED_EXTENSIONS, private=True)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    admin_count = OrgRep.query.filter_by(ref_code=rep.ref_code, is_active=True).count()
    initial_status = 'PENDING_APPROVAL' if admin_count > 1 else 'VERIFIED'

    expense = Expense(
        ref_code=rep.ref_code,
        recorded_by_id=rep.id,
        approved_by_id=rep.id if initial_status == 'VERIFIED' else None,
        title=title,
        category=category,
        description=description or None,
        amount=amount_val,
        document_filename=filename,
        status=initial_status
    )
    db.session.add(expense)
    db.session.commit()

    log_audit(rep.ref_code, rep.full_name, rep.position_held, 'EXPENSE_LOGGED', f"Recorded the expense \"{title}\" of ₦{amount_val:,.2f}" + (" (awaiting a second signature)" if initial_status == "PENDING_APPROVAL" else ""))
    msg = (
        "The expense has been recorded. Another executive must sign it before it is approved."
        if initial_status == 'PENDING_APPROVAL'
        else "The expense has been recorded."
    )
    return jsonify({"message": msg, "status": initial_status}), 201


@bp.route('/api/admin/expenses/verify/<int:expense_id>', methods=['POST'])
def verify_expense(expense_id):
    """Dual-admin countersignature for an organization expenditure."""
    rep = get_active_rep()
    if not rep:
        return jsonify({"error": "Your session has ended. Kindly sign in again."}), 401

    expense = Expense.query.filter_by(id=expense_id, ref_code=rep.ref_code).first()
    if not expense:
        return jsonify({"error": "We could not find that expense."}), 404

    if expense.status == 'VERIFIED':
        return jsonify({"error": "This expense has already been approved."}), 400

    admin_count = OrgRep.query.filter_by(ref_code=rep.ref_code, is_active=True).count()
    if admin_count > 1 and expense.recorded_by_id == rep.id:
        return jsonify({"error": "You cannot approve an expense you recorded yourself. Another executive must sign it."}), 400

    expense.status = 'VERIFIED'
    expense.approved_by_id = rep.id
    db.session.commit()
    log_audit(rep.ref_code, rep.full_name, rep.position_held, 'EXPENSE_COUNTERSIGNED', f"Signed the expense \"{expense.title}\" of ₦{expense.amount:,.2f}")
    return jsonify({"message": f"You have signed the expense “{expense.title}”. It is now approved."}), 200


@bp.route('/api/admin/expenses/delete/<int:expense_id>', methods=['POST', 'DELETE'])
def delete_expense(expense_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({"error": "Your session has ended. Kindly sign in again."}), 401

    expense = Expense.query.filter_by(id=expense_id, ref_code=rep.ref_code).first()
    if not expense:
        return jsonify({"error": "We could not find that expense."}), 404

    # Dual control: once an expense is verified, removing it from the books needs a second admin.
    if _has_co_admins(rep) and expense.status in ('VERIFIED', 'PENDING_DELETION'):
        if expense.status == 'VERIFIED':
            expense.status = 'PENDING_DELETION'
            expense.deletion_requested_by_id = rep.id
            db.session.commit()
            audit(rep, 'EXPENSE_DELETION_REQUESTED', f"Asked for the expense \"{expense.title}\" (₦{expense.amount:,.2f}) to be removed")
            return jsonify({"message": "Your request has been recorded. Another executive must agree before the expense is removed."}), 202
        if expense.deletion_requested_by_id == rep.id:
            return jsonify({"error": "You asked for this to be removed, so another executive must agree to it."}), 400

    exp_title = expense.title
    exp_amt = expense.amount
    doc_name = expense.document_filename

    db.session.delete(expense)
    db.session.commit()
    remove_upload(doc_name)
    log_audit(rep.ref_code, rep.full_name, rep.position_held, 'EXPENSE_DELETED', f"Removed the expense \"{exp_title}\" of ₦{exp_amt:,.2f}")
    return jsonify({"message": "The expense has been removed."}), 200


@bp.route('/dashboard')
@bp.route('/admin/dashboard')
def dashboard():
    rep = get_active_rep()
    if not rep:
        return redirect(url_for('auth.login'))

    rep, co_admins, pending_invites, pending_account_request = get_dashboard_data(rep.id)
    if not rep:
        return redirect(url_for('auth.login'))

    total_collected, total_expenses, analytics_data = build_org_analytics(rep.ref_code)
    expenses = Expense.query.filter_by(ref_code=rep.ref_code).order_by(Expense.spent_at.desc()).limit(25).all()
    audit_logs = AuditLog.query.filter_by(ref_code=rep.ref_code).order_by(AuditLog.created_at.desc()).limit(20).all()
    member_count = Membership.query.filter_by(ref_code=rep.ref_code, status='ACTIVE').count()
    pending_members_count = Membership.query.filter_by(ref_code=rep.ref_code, status='PENDING').count()
    pending_messages_count = SupportMessage.query.filter_by(ref_code=rep.ref_code, status='PENDING').count()

    return render_template(
        'index_2.html',
        rep=rep,
        co_admins=co_admins,
        pending_invites=pending_invites,
        pending_account_request=pending_account_request,
        analytics_data=analytics_data,
        total_collected=total_collected,
        total_expenses=total_expenses,
        net_balance=total_collected - total_expenses,
        expenses=expenses,
        audit_logs=audit_logs,
        member_count=member_count,
        pending_members_count=pending_members_count,
        pending_messages_count=pending_messages_count,
        audit_chain_broken_at=verify_chain(rep.ref_code),
    )


@bp.route('/api/admin/toggle-financial-transparency', methods=['POST'])
def toggle_financial_transparency():
    """Toggle read-only financial summary visibility for active members of the organization."""
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    new_val = not bool(rep.share_financials_with_members)
    rep.organization.share_financials_with_members = new_val
    db.session.commit()
    state_str = "Members can now see a summary of the accounts" if new_val else "Members can no longer see the summary of accounts"
    audit(rep, 'TRANSPARENCY_TOGGLED', ("Allowed members to see the summary of accounts" if new_val else "Stopped members from seeing the summary of accounts"))
    return jsonify({
        'message': f'{state_str}.',
        'share_financials_with_members': new_val
    }), 200


@bp.route('/admin/export/payments.csv')
def export_payments_csv():
    rep = get_active_rep()
    if not rep:
        return redirect(url_for('auth.login'))

    payments = Payment.query.filter_by(ref_code=rep.ref_code, status='SUCCESS').order_by(Payment.paid_at.desc()).all()
    si = io.StringIO()
    cw = csv.writer(si)
    cw.writerow(['Receipt number', 'Payment reference', 'Member', 'Email', 'Purpose', 'Amount (NGN)', 'Service charge (NGN)', 'Total paid (NGN)', 'Date paid (UTC)'])
    for p in payments:
        cw.writerow([
            p.receipt_id,
            'Bank transfer' if (p.paystack_ref or '').startswith('OFFLINE-') else p.paystack_ref,
            p.member.full_name if p.member else 'Member',
            p.member.email if p.member else '',
            get_payment_item_title(p),
            f"{(p.amount_paid or ZERO):.2f}",
            f"{(p.service_fee or ZERO):.2f}",
            f"{(p.total_amount or ZERO):.2f}",
            p.paid_at.strftime('%Y-%m-%d %H:%M:%S') if p.paid_at else ''
        ])
    output = si.getvalue()
    return Response(
        output,
        mimetype='text/csv',
        headers={'Content-Disposition': f'attachment;filename={rep.ref_code}_Payments.csv'}
    )


@bp.route('/admin/export/expenses.csv')
def export_expenses_csv():
    rep = get_active_rep()
    if not rep:
        return redirect(url_for('auth.login'))

    expenses = Expense.query.filter_by(ref_code=rep.ref_code).order_by(Expense.spent_at.desc()).all()
    si = io.StringIO()
    cw = csv.writer(si)
    cw.writerow(['Date', 'Spent on', 'Category', 'Description', 'Amount (NGN)', 'Status', 'Recorded by', 'Signed by'])
    for e in expenses:
        cw.writerow([
            e.spent_at.strftime('%Y-%m-%d %H:%M:%S') if e.spent_at else '',
            e.title,
            e.category,
            e.description or '',
            f"{(e.amount or ZERO):.2f}",
            {'PENDING_APPROVAL': 'Awaiting second signature', 'PENDING_DELETION': 'Removal requested'}.get(e.status, 'Approved'),
            e.recorded_by.full_name if e.recorded_by else 'An executive',
            e.approved_by.full_name if e.approved_by else ''
        ])
    output = si.getvalue()
    return Response(
        output,
        mimetype='text/csv',
        headers={'Content-Disposition': f'attachment;filename={rep.ref_code}_Expenses.csv'}
    )


@bp.route('/admin/export/members-standing.csv')
def export_members_standing_csv():
    rep = get_active_rep()
    if not rep:
        return redirect(url_for('auth.login'))

    memberships = Membership.query.filter_by(ref_code=rep.ref_code, status='ACTIVE').all()
    payments = Payment.query.filter_by(ref_code=rep.ref_code, status='SUCCESS').all()
    paid_by_member = {}
    for p in payments:
        paid_by_member[p.member_id] = paid_by_member.get(p.member_id, ZERO) + (p.amount_paid or ZERO)

    si = io.StringIO()
    cw = csv.writer(si)
    cw.writerow(['Full name', 'Email', 'Phone', 'Membership', 'Office held', 'LGA, State', 'Total paid (NGN)', 'Amount owing (NGN)', 'Standing'])
    for mship in memberships:
        m = mship.member
        if not m:
            continue
        paid = paid_by_member.get(m.id, ZERO)
        owed = compute_member_org_debt(m.id, rep.ref_code)
        cw.writerow([
            m.full_name,
            m.email,
            m.phone_number,
            mship.member_tier or 'Full Member',
            mship.org_role_title or '',
            f"{m.local_government}, {m.state_of_origin}",
            f"{paid:.2f}",
            f"{owed:.2f}",
            'Financial member' if owed <= CENT else 'Owing'
        ])
    output = si.getvalue()
    return Response(
        output,
        mimetype='text/csv',
        headers={'Content-Disposition': f'attachment;filename={rep.ref_code}_Members_Financial_Standing.csv'}
    )


@bp.route('/admin/members', methods=['GET'])
def admin_members():
    rep = get_active_rep()
    if not rep:
        return redirect(url_for('auth.login'))

    active_memberships = (
        Membership.query
        .filter_by(ref_code=rep.ref_code, status='ACTIVE')
        .order_by(Membership.joined_at.desc())
        .all()
    )
    members = []
    for mship in active_memberships:
        if mship.member:
            mship.member.joined_at = mship.joined_at
            mship.member.member_tier = mship.member_tier or 'Full Member'
            mship.member.org_role_title = mship.org_role_title or ''
            members.append(mship.member)

    pending_memberships = (
        Membership.query
        .filter_by(ref_code=rep.ref_code, status='PENDING')
        .order_by(Membership.joined_at.desc())
        .all()
    )
    pending_members = []
    for mship in pending_memberships:
        if mship.member:
            mship.member.joined_at = mship.joined_at
            pending_members.append(mship.member)

    return render_template(
        'admin_members.html',
        members=members,
        pending_members=pending_members,
        rep=rep,
        org=rep
    )


@bp.route('/api/admin/members/toggle-approval-mode', methods=['POST'])
def toggle_member_approval_mode():
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    new_mode = not bool(rep.require_member_approval)
    for admin in OrgRep.query.filter_by(ref_code=rep.ref_code).all():
        admin.require_member_approval = new_mode
    db.session.commit()

    mode_str = "New members will now wait for an executive to approve them" if new_mode else "New members can now join straight away with the reference code"
    audit(rep, 'APPROVAL_MODE_TOGGLED', f"Turned {'on' if new_mode else 'off'} approval for new members")
    return jsonify({
        'message': f'{mode_str}.',
        'require_member_approval': new_mode
    }), 200


@bp.route('/api/admin/members/approve/<int:member_id>', methods=['POST'])
def approve_pending_member(member_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    membership = Membership.query.filter_by(member_id=member_id, ref_code=rep.ref_code).first()
    if not membership:
        return jsonify({'error': 'We could not find that request.'}), 404
    if membership.status == 'ACTIVE':
        return jsonify({'message': 'This member is already active.'}), 200

    membership.status = 'ACTIVE'
    membership.joined_at = utcnow()
    db.session.commit()
    if membership.member:
        audit(rep, 'MEMBER_APPROVED', f"Approved {membership.member.full_name} as a member")

    if membership.member:
        notifications.membership_approved(membership.member, rep, url_for('members.member_dashboard', _external=True))

    return jsonify({'message': 'The member has been approved.'}), 200


@bp.route('/api/admin/members/<int:member_id>', methods=['GET'])
def get_member_details(member_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    membership = Membership.query.filter_by(member_id=member_id, ref_code=rep.ref_code).first()
    if not membership:
        return jsonify({'error': 'We could not find that member in your organisation.'}), 404

    member = db.session.get(Member, member_id)
    if not member:
        return jsonify({'error': 'We could not find that member.'}), 404

    return jsonify({
        'id': member.id,
        'full_name': member.full_name,
        'email': member.email,
        'phone_number': member.phone_number,
        'local_government': member.local_government,
        'state_of_origin': member.state_of_origin,
        'member_tier': membership.member_tier or 'Full Member',
        'org_role_title': membership.org_role_title or ''
    })


@bp.route('/api/admin/members/edit', methods=['POST'])
def edit_organization_member():
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    data = request.get_json() or {}
    try:
        member_id = int(data.get('member_id'))
    except (TypeError, ValueError):
        return jsonify({'error': 'Kindly choose a member.'}), 400

    membership = Membership.query.filter_by(member_id=member_id, ref_code=rep.ref_code).first()
    if not membership:
        return jsonify({'error': 'We could not find that member in your organisation.'}), 404

    member = db.session.get(Member, member_id)
    if not member:
        return jsonify({'error': 'We could not find that member.'}), 404

    new_name = (data.get('full_name') or member.full_name).strip()
    new_email = (data.get('email') or member.email).strip().lower()
    new_phone = (data.get('phone_number') or member.phone_number).strip()
    new_lga = (data.get('local_government') or member.local_government).strip()
    new_state = (data.get('state_of_origin') or member.state_of_origin).strip()
    new_tier = (data.get('member_tier') or membership.member_tier or 'Full Member').strip()
    new_role_title = (data.get('org_role_title') or '').strip()

    # Email and phone are login credentials (and the password-reset channel). Letting an org admin
    # change them would allow an account takeover, so only the member or the platform owner can.
    if new_email != (member.email or '').lower() or new_phone != (member.phone_number or ''):
        return jsonify({'error': 'Members sign in with their email and phone number, so only the member can change them from their own profile.'}), 400

    # Organization-specific membership fields are always updated safely
    membership.member_tier = new_tier
    membership.org_role_title = new_role_title or None

    # Only mutate global Member profile fields if the member belongs solely to this organization
    other_org_count = Membership.query.filter(Membership.member_id == member.id, Membership.ref_code != rep.ref_code).count()
    if other_org_count == 0:
        member.full_name = new_name
        member.local_government = new_lga
        member.state_of_origin = new_state

    try:
        db.session.commit()
        audit(rep, 'MEMBER_UPDATED', f"Updated the record of {member.full_name} (tier: {new_tier})")
        return jsonify({'message': 'The member’s details have been updated.'})
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error updating member: {e}")
        return jsonify({'error': 'Sorry, the member’s details could not be updated. Kindly try again.'}), 500


@bp.route('/api/admin/members/delete', methods=['POST'])
def delete_organization_member():
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    data = request.get_json() or {}
    member_id = data.get('member_id')

    if not member_id:
        return jsonify({'error': 'Kindly choose a member.'}), 400

    membership = Membership.query.filter_by(member_id=member_id, ref_code=rep.ref_code).first()
    if not membership:
        return jsonify({'error': 'We could not find that member in your organisation.'}), 404

    member_name = membership.member.full_name if membership.member else f"#{member_id}"
    try:
        db.session.delete(membership)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error removing member: {e}")
        return jsonify({'error': 'Sorry, the member could not be removed. Kindly try again.'}), 500
    audit(rep, 'MEMBER_REMOVED', f"Removed {member_name} from the membership register")
    return jsonify({'message': 'The member has been removed from the organisation.'})


@bp.route('/admin/dues', methods=['GET'])
def admin_dues():
    rep = get_active_rep()
    if not rep:
        return redirect(url_for('auth.login'))

    dues = Due.query.filter_by(ref_code=rep.ref_code).order_by(Due.created_at.desc()).all()
    fines = Fine.query.filter_by(ref_code=rep.ref_code).order_by(Fine.created_at.desc()).all()
    donations = Donation.query.filter_by(ref_code=rep.ref_code).order_by(Donation.created_at.desc()).all()
    offline_requests = OfflinePaymentRequest.query.filter_by(ref_code=rep.ref_code).order_by(OfflinePaymentRequest.created_at.desc()).limit(30).all()
    co_admin_count = OrgRep.query.filter_by(ref_code=rep.ref_code, is_active=True).count()

    memberships = Membership.query.filter_by(ref_code=rep.ref_code, status='ACTIVE').all()
    payments = Payment.query.filter_by(ref_code=rep.ref_code, status='SUCCESS').order_by(Payment.paid_at.desc()).all()

    paid_dues_by_member = {}
    paid_amount_by_member_due = {}
    for p in payments:
        if p.due_id is not None:
            paid_dues_by_member.setdefault(p.member_id, set()).add(p.due_id)
            key = (p.member_id, p.due_id)
            paid_amount_by_member_due[key] = paid_amount_by_member_due.get(key, ZERO) + (p.amount_paid or ZERO)

    members = []
    for mship in memberships:
        if mship.member:
            mship.member.paid_due_ids = paid_dues_by_member.get(mship.member.id, set())
            mship.member.due_paid_amounts = {
                d.id: paid_amount_by_member_due.get((mship.member.id, d.id), ZERO)
                for d in dues
            }
            mship.member.member_tier = mship.member_tier or 'Full Member'
            members.append(mship.member)

    return render_template(
        'admin_dues.html',
        rep=rep,
        dues=dues,
        fines=fines,
        donations=donations,
        offline_requests=offline_requests,
        co_admin_count=co_admin_count,
        members=members,
        payments=payments
    )


@bp.route('/api/admin/donations/send-acknowledgement', methods=['POST'])
def send_donation_acknowledgement():
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    data = request.get_json() or {}
    donation_id = data.get('donation_id')
    donation = db.session.get(Donation, donation_id) if donation_id else None

    if not donation or donation.ref_code != rep.ref_code:
        return jsonify({'error': 'We could not find that donation.'}), 404

    notifications.donation_thanks(donation, rep)

    donation.acknowledged = True
    db.session.commit()
    return jsonify({'message': 'A thank-you email has been sent.'}), 200


@bp.route('/api/admin/dues/create', methods=['POST'])
def create_due():
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    data = request.get_json() or {}

    title = (data.get('title') or '').strip()
    description = (data.get('description') or '').strip()
    message = data.get('message', '').strip() if isinstance(data.get('message'), str) else None
    due_date = (data.get('due_date') or '').strip() or None
    amount = data.get('amount')
    allow_installments = bool(data.get('allow_installments', False))
    min_installment_pct = max(10, min(90, to_int(data.get('min_installment_pct'), 50) or 50))
    target_tier = (data.get('target_tier') or 'ALL').strip() or 'ALL'
    try:
        auto_fine_amount = parse_money(data.get('auto_fine_amount') or 0, allow_zero=True)
    except ValueError:
        auto_fine_amount = ZERO

    if not title or not description or amount is None:
        return jsonify({'error': 'Kindly fill in the title, description and amount.'}), 400

    try:
        amount_val = parse_money(amount)
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400

    try:
        new_due = Due(
            ref_code=rep.ref_code,
            title=title,
            description=description,
            message=message if message else None,
            due_date=due_date,
            amount=amount_val,
            allow_installments=allow_installments,
            min_installment_pct=min_installment_pct,
            target_tier=target_tier,
            auto_fine_amount=auto_fine_amount
        )
        db.session.add(new_due)
        db.session.commit()
        log_audit(rep.ref_code, rep.full_name, rep.position_held, 'DUE_CREATED', f"Published the due \"{title}\" of ₦{amount_val:,.2f}" + (f" for {target_tier} members" if target_tier != "ALL" else ""))
        return jsonify({'message': 'The due has been published.'}), 201

    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error creating due: {e}")
        return jsonify({'error': 'Sorry, the due could not be published. Kindly try again.'}), 500


@bp.route('/api/admin/dues/edit/<int:due_id>', methods=['POST'])
def edit_due(due_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    due = Due.query.filter_by(id=due_id, ref_code=rep.ref_code).first()
    if not due:
        return jsonify({'error': 'We could not find that due.'}), 404

    data = request.get_json() or {}
    title = (data.get('title') or due.title).strip()
    description = (data.get('description') or due.description).strip()
    message = data.get('message', due.message)
    if isinstance(message, str):
        message = message.strip() or None
    due_date = data.get('due_date', due.due_date)
    if isinstance(due_date, str):
        due_date = due_date.strip() or None

    try:
        amount_val = parse_money(data.get('amount', due.amount))
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400

    due.title = title
    due.description = description
    due.message = message
    due.due_date = due_date
    due.amount = amount_val
    if 'allow_installments' in data:
        due.allow_installments = bool(data.get('allow_installments'))
    if 'min_installment_pct' in data:
        due.min_installment_pct = max(10, min(90, to_int(data.get('min_installment_pct'), 50) or 50))
    if 'target_tier' in data:
        due.target_tier = (data.get('target_tier') or 'ALL').strip() or 'ALL'
    if 'auto_fine_amount' in data:
        try:
            due.auto_fine_amount = parse_money(data.get('auto_fine_amount') or 0, allow_zero=True)
        except ValueError:
            pass

    db.session.commit()
    log_audit(rep.ref_code, rep.full_name, rep.position_held, 'DUE_UPDATED', f"Edited the due \"{due.title}\" (now ₦{amount_val:,.2f})")
    return jsonify({'message': 'The due has been updated.'})


@bp.route('/api/admin/dues/apply-late-fines/<int:due_id>', methods=['POST'])
def apply_late_fines(due_id):
    """Issue automated late-payment penalties to applicable active members who still owe on this due."""
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    due = Due.query.filter_by(id=due_id, ref_code=rep.ref_code).first()
    if not due:
        return jsonify({'error': 'We could not find that due.'}), 404

    penalty = (due.auto_fine_amount or ZERO)
    if penalty <= 0:
        return jsonify({'error': 'No late fee has been set for this due. Kindly edit the due and enter one.'}), 400

    memberships = Membership.query.filter_by(ref_code=rep.ref_code, status='ACTIVE').all()
    payments = Payment.query.filter_by(ref_code=rep.ref_code, due_id=due.id, status='SUCCESS').all()
    paid_map = {}
    for p in payments:
        paid_map[p.member_id] = paid_map.get(p.member_id, ZERO) + (p.amount_paid or ZERO)

    fine_title = f"Late Payment Penalty: {due.title}"
    issued_count = 0
    for mship in memberships:
        if not mship.member or not is_due_applicable_to_member(due, mship):
            continue
        if paid_map.get(mship.member_id, ZERO) + CENT >= due.amount:
            continue
        existing_fine = Fine.query.filter_by(
            ref_code=rep.ref_code,
            member_id=mship.member_id,
            title=fine_title
        ).first()
        if existing_fine:
            continue
        db.session.add(Fine(
            ref_code=rep.ref_code,
            member_id=mship.member_id,
            title=fine_title,
            reason=f"Automated late penalty for overdue levy '{due.title}' (Deadline: {due.due_date or 'Past Due'})",
            amount=penalty
        ))
        issued_count += 1

    db.session.commit()
    log_audit(rep.ref_code, rep.full_name, rep.position_held, 'LATE_FINES_APPLIED', f"Charged the ₦{penalty:,.2f} late fee for \"{due.title}\" to {issued_count} member" + ("" if issued_count == 1 else "s"))
    return jsonify({'message': f'A late fee of ₦{penalty:,.2f} has been charged to {issued_count} member{"" if issued_count == 1 else "s"} who did not pay on time.'}), 200


@bp.route('/api/admin/offline-payments/create', methods=['POST'])
def create_offline_payment():
    """Log an offline / direct bank transfer payment for co-admin verification."""
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    member_id = request.form.get('member_id')
    item_key = (request.form.get('item_key') or '').strip()  # e.g. 'due:3' or 'fine:5'
    amount_raw = request.form.get('amount')
    bank_ref = (request.form.get('bank_ref') or '').strip()
    proof_file = request.files.get('proof')

    if not member_id or not item_key or not amount_raw or not bank_ref:
        return jsonify({'error': 'Kindly choose the member and what was paid for, and enter the amount and the bank reference.'}), 400

    m_id = to_int(member_id)
    if not m_id:
        return jsonify({'error': 'We could not find that member.'}), 400
    try:
        amount_val = parse_money(amount_raw)
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400

    membership = Membership.query.filter_by(member_id=m_id, ref_code=rep.ref_code, status='ACTIVE').first()
    if not membership or not membership.member:
        return jsonify({'error': 'That member is not active in your organisation.'}), 404

    due_id = None
    fine_id = None
    kind, _, raw_id = item_key.partition(':')
    item_id = to_int(raw_id)
    if kind == 'due' and item_id:
        due = Due.query.filter_by(id=item_id, ref_code=rep.ref_code).first()
        if not due:
            return jsonify({'error': 'That due does not belong to your organisation.'}), 404
        due_id = due.id
    elif kind == 'fine' and item_id:
        fine = Fine.query.filter_by(id=item_id, ref_code=rep.ref_code, member_id=m_id).first()
        if not fine:
            return jsonify({'error': 'That fine was not charged to this member.'}), 404
        if fine.status == 'PAID':
            return jsonify({'error': 'This fine has already been paid.'}), 400
        fine_id = fine.id
    else:
        return jsonify({'error': 'Kindly choose a due or a fine.'}), 400

    filename = None
    if proof_file and proof_file.filename:
        try:
            filename = save_upload(proof_file, 'off', config.ALLOWED_EXTENSIONS, private=True)
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 400

    admin_count = OrgRep.query.filter_by(ref_code=rep.ref_code, is_active=True).count()
    off_req = OfflinePaymentRequest(
        ref_code=rep.ref_code,
        member_id=m_id,
        due_id=due_id,
        fine_id=fine_id,
        amount=amount_val,
        bank_ref=bank_ref,
        proof_filename=filename,
        recorded_by_id=rep.id,
        status='PENDING'
    )
    db.session.add(off_req)
    db.session.commit()

    if admin_count == 1:
        # Single-admin org: auto-approve and generate official receipt immediately
        return _finalize_offline_payment_approval(off_req, rep)

    log_audit(rep.ref_code, rep.full_name, rep.position_held, 'OFFLINE_PAYMENT_LOGGED', f"Recorded a bank transfer of ₦{amount_val:,.2f} from {membership.member.full_name}")
    return jsonify({'message': 'The transfer has been recorded. Another executive must confirm it before a receipt is issued.'}), 201


def _finalize_offline_payment_approval(off_req, approver):
    unique_receipt_id = generate_receipt_id()
    off_paystack_ref = f"OFFLINE-{off_req.id}-{secrets.token_hex(4).upper()}"
    payment = Payment(
        receipt_id=unique_receipt_id,
        paystack_ref=off_paystack_ref,
        ref_code=off_req.ref_code,
        member_id=off_req.member_id,
        due_id=off_req.due_id,
        fine_id=off_req.fine_id,
        amount_paid=off_req.amount,
        service_fee=ZERO,
        total_amount=off_req.amount,
        status='SUCCESS'
    )
    if off_req.fine:
        if off_req.fine.status == 'PAID':
            off_req.status = 'REJECTED'
            off_req.approved_by_id = approver.id
            db.session.commit()
            return jsonify({'error': 'This fine had already been paid, so this second record has been closed.'}), 400
        off_req.fine.status = 'PAID'

    off_req.status = 'APPROVED'
    off_req.approved_by_id = approver.id
    off_req.receipt_id = unique_receipt_id
    db.session.add(payment)
    db.session.commit()

    log_audit(approver.ref_code, approver.full_name, approver.position_held, 'OFFLINE_PAYMENT_APPROVED', f"Confirmed a bank transfer of ₦{off_req.amount:,.2f} and issued receipt {unique_receipt_id}")

    if off_req.member:
        verify_link = url_for('public.public_verify_receipt', receipt_id=unique_receipt_id, _external=True)
        item_title = get_payment_item_title(payment)
        notifications.transfer_receipt(off_req.member, approver.org_name, unique_receipt_id, item_title, off_req.amount, off_req.bank_ref, verify_link)

    return jsonify({
        'message': f'The transfer has been confirmed. Receipt {unique_receipt_id} has been sent to the member by email.',
        'receipt_id': unique_receipt_id
    }), 200


@bp.route('/api/admin/offline-payments/approve/<int:req_id>', methods=['POST'])
def approve_offline_payment(req_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    off_req = OfflinePaymentRequest.query.filter_by(id=req_id, ref_code=rep.ref_code).first()
    if not off_req:
        return jsonify({'error': 'We could not find that transfer.'}), 404
    if off_req.status != 'PENDING':
        return jsonify({'error': 'This request has already been attended to.'}), 400

    admin_count = OrgRep.query.filter_by(ref_code=rep.ref_code, is_active=True).count()
    if admin_count > 1 and off_req.recorded_by_id == rep.id:
        return jsonify({'error': 'You cannot confirm a transfer you recorded yourself. Another executive must confirm it.'}), 400

    return _finalize_offline_payment_approval(off_req, rep)


@bp.route('/api/admin/offline-payments/reject/<int:req_id>', methods=['POST'])
def reject_offline_payment(req_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    off_req = OfflinePaymentRequest.query.filter_by(id=req_id, ref_code=rep.ref_code).first()
    if not off_req or off_req.status != 'PENDING':
        return jsonify({'error': 'We could not find that transfer.'}), 404

    off_req.status = 'REJECTED'
    off_req.approved_by_id = rep.id
    db.session.commit()
    audit(rep, 'OFFLINE_PAYMENT_REJECTED', f"Declined a recorded bank transfer of ₦{off_req.amount:,.2f}")
    return jsonify({'message': 'The transfer has been declined.'}), 200


@bp.route('/api/admin/dues/delete/<int:due_id>', methods=['POST'])
def delete_due(due_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    due = Due.query.filter_by(id=due_id, ref_code=rep.ref_code).first()
    if not due:
        return jsonify({'error': 'We could not find that due.'}), 404

    # Dual control: deleting a levy rewrites every member's balance, so a second admin must confirm.
    if _has_co_admins(rep):
        if not due.deletion_requested_by_id:
            due.deletion_requested_by_id = rep.id
            db.session.commit()
            audit(rep, 'DUE_DELETION_REQUESTED', f"Asked for the due \"{due.title}\" to be removed")
            return jsonify({'message': 'Your request has been recorded. Another executive must agree before the due is removed.'}), 202
        if due.deletion_requested_by_id == rep.id:
            return jsonify({'error': 'You asked for this to be removed, so another executive must agree to it.'}), 400

    due_title = due.title
    # Detach historical records so receipts survive and FK constraints hold on PostgreSQL.
    Payment.query.filter_by(due_id=due.id).update({'due_id': None})
    OfflinePaymentRequest.query.filter_by(due_id=due.id).update({'due_id': None})
    PaymentIntent.query.filter_by(due_id=due.id).update({'due_id': None})
    db.session.delete(due)
    db.session.commit()
    audit(rep, 'DUE_DELETED', f"Removed the due \"{due_title}\"")
    return jsonify({'message': 'The due has been removed.'})


@bp.route('/api/admin/dues/cancel-deletion/<int:due_id>', methods=['POST'])
def cancel_due_deletion(due_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401
    due = Due.query.filter_by(id=due_id, ref_code=rep.ref_code).first()
    if not due or not due.deletion_requested_by_id:
        return jsonify({'error': 'Nobody has asked for this due to be removed.'}), 404
    due.deletion_requested_by_id = None
    db.session.commit()
    audit(rep, 'DUE_DELETION_CANCELLED', f"Kept the due \"{due.title}\" (removal request withdrawn)")
    return jsonify({'message': 'The request has been withdrawn. The due remains.'}), 200


@bp.route('/api/admin/expenses/cancel-deletion/<int:expense_id>', methods=['POST'])
def cancel_expense_deletion(expense_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401
    expense = Expense.query.filter_by(id=expense_id, ref_code=rep.ref_code, status='PENDING_DELETION').first()
    if not expense:
        return jsonify({'error': 'Nobody has asked for this expense to be removed.'}), 404
    expense.status = 'VERIFIED'
    expense.deletion_requested_by_id = None
    db.session.commit()
    audit(rep, 'EXPENSE_DELETION_CANCELLED', f"Kept the expense \"{expense.title}\" (removal request withdrawn)")
    return jsonify({'message': 'The request has been withdrawn. The expense remains.'}), 200


@bp.route('/api/admin/toggle-directory-listing', methods=['POST'])
def toggle_directory_listing():
    """Opt the organisation in or out of the member-facing directory (bank details are never listed)."""
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401
    rep.organization.list_in_directory = not bool(rep.organization.list_in_directory)
    db.session.commit()
    state = 'now listed in' if rep.organization.list_in_directory else 'no longer listed in'
    audit(rep, 'DIRECTORY_LISTING_TOGGLED', f"{'Listed' if rep.organization.list_in_directory else 'Removed'} the organisation {'in' if rep.organization.list_in_directory else 'from'} the public directory")
    return jsonify({'message': f'Your organisation is {state} the public directory.',
                    'list_in_directory': rep.organization.list_in_directory}), 200


@bp.route('/api/admin/dues/remind/<int:due_id>', methods=['POST'])
def send_due_reminders(due_id):
    """Send automated payment reminders to all active org members who haven't paid this due."""
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    due = Due.query.filter_by(id=due_id, ref_code=rep.ref_code).first()
    if not due:
        return jsonify({'error': 'We could not find that due.'}), 404

    if not check_rate_limit(f'due_remind_{due.id}', max_requests=3, window_seconds=3600):
        return jsonify({'error': 'Reminders for this due were sent not long ago. Kindly wait a while before sending again.'}), 429

    memberships = Membership.query.filter_by(ref_code=rep.ref_code, status='ACTIVE').all()
    paid_map = {}
    for p in Payment.query.filter_by(ref_code=rep.ref_code, due_id=due.id, status='SUCCESS').all():
        paid_map[p.member_id] = paid_map.get(p.member_id, ZERO) + (p.amount_paid or ZERO)

    # Remind members the due applies to (tier-aware) who have not paid it in full (installment-aware).
    unpaid_members = [
        m.member for m in memberships
        if m.member
        and is_due_applicable_to_member(due, m)
        and paid_map.get(m.member_id, ZERO) + CENT < due.amount
    ]
    if not unpaid_members:
        return jsonify({'message': 'Everybody has paid this due in full. Nobody is owing.'}), 200

    pay_url = url_for('members.member_pay_dues', ref_code=rep.ref_code, _external=True)

    for member in unpaid_members:
        outstanding = max(ZERO, due.amount - paid_map.get(member.id, ZERO))
        notifications.due_reminder(member, rep.org_name, due, outstanding, pay_url)

    audit(rep, 'DUE_REMINDERS_SENT', f"Sent payment reminders for \"{due.title}\" to {len(unpaid_members)} member" + ("" if len(unpaid_members) == 1 else "s"))
    return jsonify({'message': f'Reminders have been sent to {len(unpaid_members)} unpaid member{"" if len(unpaid_members) == 1 else "s"}.'}), 200


@bp.route('/api/admin/fines/issue', methods=['POST'])
def issue_fines():
    """Issue a fine to one or multiple selected members."""
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    data = request.get_json() or {}

    member_ids = data.get('member_ids') or []
    if not isinstance(member_ids, list):
        member_ids = [member_ids]
    title = (data.get('title') or '').strip()
    reason = (data.get('reason') or '').strip()
    amount = data.get('amount')

    if not member_ids or not title or not reason or amount is None:
        return jsonify({'error': 'Kindly choose the members and fill in the details of the fine.'}), 400

    try:
        amount_val = parse_money(amount)
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400

    created_fines = []
    for m_id in member_ids:
        try:
            m_id_int = int(m_id)
        except (ValueError, TypeError):
            continue
        membership = Membership.query.filter_by(member_id=m_id_int, ref_code=rep.ref_code, status='ACTIVE').first()
        if not membership:
            continue
        fine = Fine(
            ref_code=rep.ref_code,
            member_id=m_id_int,
            title=title,
            reason=reason,
            amount=amount_val
        )
        db.session.add(fine)
        created_fines.append(fine)

    if not created_fines:
        return jsonify({'error': 'None of the members you chose belong to your organisation.'}), 400

    db.session.commit()
    audit(rep, 'FINES_ISSUED', f"Fined {len(created_fines)} member" + ("" if len(created_fines) == 1 else "s") + f" ₦{amount_val:,.2f} for \"{title}\"")
    return jsonify({'message': f'The fine has been charged to {len(created_fines)} member{"" if len(created_fines) == 1 else "s"}.'}), 201


@bp.route('/api/admin/verify-receipt/<receipt_id>', methods=['GET'])
def verify_receipt(receipt_id):
    """Endpoint for admins to track/verify receipt authenticity."""
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    payment = Payment.query.filter_by(receipt_id=receipt_id.strip().upper(), ref_code=rep.ref_code).first()

    if not payment:
        return jsonify({'valid': False, 'message': 'We could not find a confirmed payment with that receipt number in your organisation.'}), 404

    item_name = get_payment_item_title(payment)

    return jsonify({
        'valid': True,
        'receipt_id': payment.receipt_id,
        'member_name': payment.member.full_name if payment.member else 'Member',
        'member_email': payment.member.email if payment.member else 'N/A',
        'item_paid': item_name,
        'amount': payment.amount_paid,
        'service_fee': payment.service_fee,
        'total': payment.total_amount,
        'paid_at': payment.paid_at.strftime('%Y-%m-%d %H:%M:%S') if payment.paid_at else '',
        'paystack_ref': payment.paystack_ref
    })


@bp.route('/admin/messages', methods=['GET'])
def admin_messages_page():
    rep = get_active_rep()
    if not rep:
        return redirect(url_for('auth.login'))

    messages = (
        SupportMessage.query
        .filter_by(ref_code=rep.ref_code)
        .order_by(SupportMessage.created_at.desc())
        .all()
    )

    pending_count = sum(1 for m in messages if m.status == 'PENDING')

    return render_template(
        'admin_messages.html',
        rep=rep,
        messages=messages,
        pending_count=pending_count
    )


@bp.route('/api/admin/messages/reply', methods=['POST'])
def reply_to_member():
    rep = get_active_rep()
    if not rep:
        return jsonify({"success": False, "message": "Your session has ended. Kindly sign in again."}), 401

    data = request.get_json() or {}
    msg_id = data.get('message_id')
    response_text = (data.get('response') or '').strip()

    if not msg_id or not response_text:
        return jsonify({"success": False, "message": "Kindly write a reply before sending."}), 400

    msg_obj = db.session.get(SupportMessage, msg_id)
    if not msg_obj or msg_obj.ref_code != rep.ref_code:
        return jsonify({"success": False, "message": "We could not find that message."}), 404

    msg_obj.status = 'RESOLVED'
    msg_obj.admin_reply = response_text
    msg_obj.resolved_at = utcnow()
    db.session.commit()

    notifications.member_reply(msg_obj.member_email, msg_obj.member_name, rep.org_name, msg_obj.subject, response_text, url_for('members.contact_admin_page', _external=True))

    return jsonify({
        "success": True,
        "message": "Your reply has been sent."
    }), 200


@bp.route('/api/admin/transfer-primary', methods=['POST'])
def transfer_primary():
    current = get_active_rep()
    if not current:
        return jsonify({"error": "Your session has ended. Kindly sign in again."}), 401

    if not current.is_primary:
        return jsonify({"error": "Only the main executive can hand over this role."}), 403

    data = request.get_json() or {}
    target_id = data.get('admin_id')
    if not target_id:
        return jsonify({"error": "Kindly choose an executive."}), 400

    target = db.session.get(OrgRep, target_id)
    if not target or target.ref_code != current.ref_code:
        return jsonify({"error": "We could not find that executive in your organisation."}), 404

    if target.id == current.id:
        return jsonify({"error": "You are already the main executive."}), 400

    current.is_primary = False
    target.is_primary = True
    db.session.commit()
    audit(current, 'PRIMARY_TRANSFERRED', f"Handed over the role of main executive to {target.full_name}")

    for admin, note in (
        (current, "You have stepped down as primary admin"),
        (target, "You are now the primary admin"),
    ):
        notifications.primary_transferred(admin, current.org_name, target.full_name, admin.id == target.id)

    return jsonify({
        "message": f"{target.full_name} is now the main executive.",
        "new_primary_id": target.id,
        "new_primary_name": target.full_name
    }), 200


@bp.route('/admin/elections', methods=['GET'])
def admin_elections_page():
    rep = get_active_rep()
    if not rep:
        return redirect(url_for('auth.login'))

    elections = Election.query.filter_by(ref_code=rep.ref_code).order_by(Election.created_at.desc()).all()
    election_views = []
    for el in elections:
        vote_counts = dict(
            db.session.query(ElectionVote.candidate_id, db.func.count(ElectionVote.id))
            .filter_by(election_id=el.id)
            .group_by(ElectionVote.candidate_id)
            .all()
        )
        positions = {}
        for cand in el.candidates:
            positions.setdefault(cand.position, []).append({
                'id': cand.id,
                'full_name': cand.full_name,
                'manifesto': cand.manifesto,
                'votes': vote_counts.get(cand.id, 0)
            })
        election_views.append({
            'election': el,
            'positions': positions,
            'total_votes': sum(vote_counts.values())
        })

    return render_template('admin_elections.html', rep=rep, election_views=election_views)


@bp.route('/api/admin/elections/create', methods=['POST'])
def create_election():
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    data = request.get_json() or {}
    title = (data.get('title') or '').strip()
    description = (data.get('description') or '').strip()
    require_clearance = bool(data.get('require_financial_clearance', True))
    hide_live_results = bool(data.get('hide_live_results', False))
    starts_at = (data.get('starts_at') or '').strip() or None
    ends_at = (data.get('ends_at') or '').strip() or None

    if not title:
        return jsonify({'error': 'Kindly enter a title for the election.'}), 400

    start_dt, end_dt = parse_local_datetime(starts_at), parse_local_datetime(ends_at)
    if (starts_at and not start_dt) or (ends_at and not end_dt):
        return jsonify({'error': 'Kindly enter valid dates and times for voting.'}), 400
    if start_dt and end_dt and end_dt <= start_dt:
        return jsonify({'error': 'The closing time must be after the opening time.'}), 400

    el = Election(
        ref_code=rep.ref_code,
        title=title,
        description=description or None,
        require_financial_clearance=require_clearance,
        hide_live_results=hide_live_results,
        starts_at=starts_at,
        ends_at=ends_at,
        status='ACTIVE'
    )
    db.session.add(el)
    db.session.commit()
    log_audit(rep.ref_code, rep.full_name, rep.position_held, 'ELECTION_CREATED', f"Opened the election \"{title}\"")
    return jsonify({'message': 'The election has been created. You can now add candidates.'}), 201


@bp.route('/api/admin/elections/<int:election_id>/candidate', methods=['POST'])
def add_election_candidate(election_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    el = Election.query.filter_by(id=election_id, ref_code=rep.ref_code).first()
    if not el:
        return jsonify({'error': 'We could not find that election.'}), 404

    data = request.get_json() or {}
    position = (data.get('position') or '').strip()
    full_name = (data.get('full_name') or '').strip()
    manifesto = (data.get('manifesto') or '').strip()

    if not position or not full_name:
        return jsonify({'error': 'Kindly enter the office and the candidate’s name.'}), 400

    cand = ElectionCandidate(
        election_id=el.id,
        position=position,
        full_name=full_name,
        manifesto=manifesto or None
    )
    db.session.add(cand)
    db.session.commit()
    audit(rep, 'CANDIDATE_ADDED', f"Added {full_name} as a candidate for {position} in \"{el.title}\"")
    return jsonify({'message': f'{full_name} has been added as a candidate for {position}.'}), 201


@bp.route('/api/admin/elections/<int:election_id>/toggle', methods=['POST'])
def toggle_election_status(election_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    el = Election.query.filter_by(id=election_id, ref_code=rep.ref_code).first()
    if not el:
        return jsonify({'error': 'We could not find that election.'}), 404

    el.status = 'CLOSED' if el.status == 'ACTIVE' else 'ACTIVE'
    db.session.commit()
    audit(rep, 'ELECTION_STATUS_CHANGED', f"{'Reopened' if el.status == 'ACTIVE' else 'Closed'} voting for \"{el.title}\"")
    return jsonify({'message': f'Voting is now {"open" if el.status == "ACTIVE" else "closed"}.'}), 200


@bp.route('/api/admin/elections/<int:election_id>/delete', methods=['POST'])
def delete_election(election_id):
    rep = get_active_rep()
    if not rep:
        return jsonify({'error': 'Your session has ended. Kindly sign in again.'}), 401

    el = Election.query.filter_by(id=election_id, ref_code=rep.ref_code).first()
    if not el:
        return jsonify({'error': 'We could not find that election.'}), 404

    el_title = el.title
    db.session.delete(el)
    db.session.commit()
    audit(rep, 'ELECTION_DELETED', f"Deleted the election \"{el_title}\" and all its votes")
    return jsonify({'message': 'The election has been deleted.'}), 200

