"""Member portal: signup, login, dashboard, dues, support, elections, privacy controls."""
import json

from flask import (
    Blueprint, Response, current_app, flash, jsonify, redirect, render_template, request, url_for,
)
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from .. import config
from ..extensions import db
from ..models import (
    CENT, Donation, Due, Election, ElectionCandidate, ElectionVote, Expense, Fine, Member, Membership,
    OrgRep, Organization, Payment, SupportMessage, utcnow,
)
from ..security import (
    bump_session_version, client_ip, get_active_member, local_now, login_user, logout_user,
    parse_local_datetime, password_error, safe_next_url, to_int,
)
from ..services.email import Message, send_email, send_email_safe
from ..services.finance import (
    ZERO, build_org_analytics, compute_member_org_debt, get_payment_item_title,
    is_due_applicable_to_member, org_count_maps,
)
from ..services.ratelimit import check_rate_limit
from ..services.storage import remove_upload, save_upload

bp = Blueprint('members', __name__)


def _render_member_pay_dues(member, org_admin):
    ref_code = org_admin.ref_code

    membership = Membership.query.filter_by(member_id=member.id, ref_code=ref_code, status='ACTIVE').first()
    if not membership:
        flash("You must join this organization before accessing its dues page.", "warning")
        return redirect(url_for('members.member_dashboard'))

    all_dues = Due.query.filter_by(ref_code=ref_code).order_by(Due.created_at.desc()).all()
    dues = [d for d in all_dues if is_due_applicable_to_member(d, membership)]

    fines = Fine.query.filter(
        Fine.ref_code == ref_code,
        Fine.member_id == member.id,
        Fine.status == 'UNPAID'
    ).order_by(Fine.created_at.desc()).all()

    paid_payments = Payment.query.filter(
        Payment.member_id == member.id,
        Payment.ref_code == ref_code,
        Payment.status == 'SUCCESS'
    ).order_by(Payment.paid_at.desc()).all()

    due_paid_map = {}
    for p in paid_payments:
        if p.due_id is not None:
            due_paid_map[p.due_id] = due_paid_map.get(p.due_id, ZERO) + (p.amount_paid or ZERO)

    paid_due_ids = {
        d.id for d in dues
        if due_paid_map.get(d.id, ZERO) + CENT >= d.amount
    }

    total_paid = sum((p.amount_paid or ZERO) for p in paid_payments)
    unpaid_dues_sum = sum(
        max(ZERO, due.amount - due_paid_map.get(due.id, ZERO))
        for due in dues
    )
    unpaid_fines_sum = sum(fine.amount for fine in fines) if fines else ZERO
    total_owed = unpaid_dues_sum + unpaid_fines_sum

    payment_history = []
    for p in paid_payments:
        payment_history.append({
            'receipt_id': p.receipt_id,
            'paystack_ref': p.paystack_ref,
            'item_title': get_payment_item_title(p),
            'amount_paid': (p.amount_paid or ZERO),
            'service_fee': (p.service_fee or ZERO),
            'total_amount': (p.total_amount or ZERO),
            'paid_at': p.paid_at.strftime('%d %b %Y, %H:%M') if p.paid_at else '',
        })

    org_financial_summary = None
    if org_admin.share_financials_with_members:
        org_inflow, org_outflow, _ = build_org_analytics(ref_code)
        recent_verified_expenses = (
            Expense.query.filter_by(ref_code=ref_code, status='VERIFIED')
            .order_by(Expense.spent_at.desc())
            .limit(8)
            .all()
        )
        org_financial_summary = {
            'total_collected': org_inflow,
            'total_expenses': org_outflow,
            'net_balance': org_inflow - org_outflow,
            'recent_expenses': recent_verified_expenses
        }

    return render_template(
        'pay_dues.html',
        org=org_admin,
        member=member,
        membership=membership,
        dues=dues,
        fines=fines,
        paid_due_ids=paid_due_ids,
        due_paid_map=due_paid_map,
        total_paid=total_paid,
        total_owed=total_owed,
        payment_history=payment_history,
        org_financial_summary=org_financial_summary
    )


@bp.route('/members/pay-dues/<ref_code>')
def member_pay_dues(ref_code):
    member = get_active_member()
    if not member:
        flash("Please log in to access this page.", "warning")
        return redirect(url_for('members.member_login'))

    org_admin = OrgRep.query.filter_by(ref_code=ref_code.strip().upper()).first_or_404()
    return _render_member_pay_dues(member, org_admin)


@bp.route('/members/pay-dues')
def pay_dues():
    member = get_active_member()
    if not member:
        flash("Please log in to access this page.", "warning")
        return redirect(url_for('members.member_login'))

    ref_code = (request.args.get('ref_code') or '').strip().upper()
    org_id = request.args.get('org_id')

    org = None
    if ref_code:
        org = OrgRep.query.filter_by(ref_code=ref_code).first()
    elif org_id:
        try:
            org = db.session.get(OrgRep, int(org_id))
        except (ValueError, TypeError):
            org = OrgRep.query.filter_by(ref_code=org_id.strip().upper()).first()

    if not org:
        flash("Organization not found.", "error")
        return redirect(url_for('members.member_dashboard'))

    return _render_member_pay_dues(member, org)


@bp.route('/members/contact-admin', methods=['GET'])
def contact_admin_page():
    member = get_active_member()
    if not member:
        return redirect(url_for('members.member_login'))

    memberships = Membership.query.filter_by(
        member_id=member.id,
        status='ACTIVE'
    ).all()

    selected_ref = (request.args.get('ref_code') or '').strip().upper()
    active_membership = None
    for m in memberships:
        if m.ref_code == selected_ref:
            active_membership = m
            break
    if not active_membership and memberships:
        active_membership = memberships[0]

    org_name = active_membership.org_name if active_membership else 'Organisation'
    selected_ref_code = active_membership.ref_code if active_membership else ''

    messages = (
        SupportMessage.query
        .filter_by(member_id=member.id)
        .order_by(SupportMessage.created_at.desc())
        .all()
    )

    return render_template(
        'contact_admin.html',
        org_name=org_name,
        selected_ref_code=selected_ref_code,
        memberships=memberships,
        messages=messages
    )


@bp.route('/api/members/contact-admin', methods=['POST'])
def send_admin_message():
    member = get_active_member()
    if not member:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json() or {}
    req_ref_code = (data.get('ref_code') or '').strip().upper()

    if req_ref_code:
        membership = Membership.query.filter_by(member_id=member.id, ref_code=req_ref_code, status='ACTIVE').first()
    else:
        membership = Membership.query.filter_by(member_id=member.id, status='ACTIVE').first()

    if not membership:
        return jsonify({"success": False, "message": "No active organisation membership found."}), 400

    subject = (data.get('subject') or '').strip()
    message = (data.get('message') or '').strip()
    if not subject or not message:
        return jsonify({"success": False, "message": "Subject and message are required"}), 400

    new_msg = SupportMessage(
        ref_code=membership.ref_code,
        member_id=member.id,
        member_name=member.full_name,
        member_email=member.email,
        subject=subject,
        message=message,
        status='PENDING'
    )
    db.session.add(new_msg)
    db.session.commit()

    admin_emails = [
        r.email for r in OrgRep.query.filter_by(ref_code=membership.ref_code).all()
    ]
    if admin_emails:
        msg = Message(
            subject=f"New Member Issue: {subject} [{membership.org_name}]",
            sender=current_app.config['MAIL_DEFAULT_SENDER'],
            recipients=admin_emails,
            body=(
                f"Member {member.full_name} ({member.email}) submitted an issue:\n\n"
                f"{message}"
            )
        )
        send_email_safe(msg)

    return jsonify({"success": True, "message": "Message sent successfully"}), 200


@bp.route('/api/members/messages/reply', methods=['POST'])
def member_reply_support_message():
    """Allow a member to post a follow-up reply on an existing support ticket."""
    member = get_active_member()
    if not member:
        return jsonify({"success": False, "message": "Unauthorized"}), 401

    data = request.get_json() or {}
    msg_id = data.get('message_id')
    reply_text = (data.get('reply') or '').strip()
    if not msg_id or not reply_text:
        return jsonify({"success": False, "message": "Message ID and follow-up text are required."}), 400

    msg_obj = db.session.get(SupportMessage, int(msg_id))
    if not msg_obj or msg_obj.member_id != member.id:
        return jsonify({"success": False, "message": "Support ticket not found."}), 404

    stamp = utcnow().strftime('%d %b %Y %H:%M')
    msg_obj.message = f"{msg_obj.message}\n\n[Member Follow-up · {stamp}]:\n{reply_text}"
    msg_obj.status = 'PENDING'
    db.session.commit()

    admin_emails = [r.email for r in OrgRep.query.filter_by(ref_code=msg_obj.ref_code).all()]
    if admin_emails:
        email_msg = Message(
            subject=f"Follow-up Reply on Issue: {msg_obj.subject} [{msg_obj.ref_code}]",
            sender=current_app.config['MAIL_DEFAULT_SENDER'],
            recipients=admin_emails,
            body=f"Member {member.full_name} ({member.email}) posted a follow-up on '{msg_obj.subject}':\n\n{reply_text}"
        )
        send_email_safe(email_msg)

    return jsonify({"success": True, "message": "Follow-up reply sent to administrators."}), 200


@bp.route('/members')
def members_home():
    if get_active_member():
        return redirect(url_for('members.member_dashboard'))
    return render_template('member_login.html')


@bp.route('/members/signup', methods=['GET', 'POST'])
def member_signup():
    if get_active_member():
        return redirect(url_for('members.member_dashboard'))

    if request.method == 'GET':
        return render_template('member_signup.html')

    if not check_rate_limit('member_signup', max_requests=10, window_seconds=60):
        return render_template('member_signup.html', error="Too many signup attempts. Please wait a minute.")

    full_name = (request.form.get('full_name') or '').strip()
    email = (request.form.get('email') or '').strip().lower()
    phone_number = (request.form.get('phone_number') or '').strip()
    local_government = (request.form.get('local_government') or '').strip()
    state_of_origin = (request.form.get('state_of_origin') or '').strip()
    residential_address = (request.form.get('residential_address') or '').strip()
    password = request.form.get('password') or ''
    confirm_password = request.form.get('confirm_password') or ''
    picture = request.files.get('picture')

    form_data = {
        'full_name': full_name,
        'email': email,
        'phone_number': phone_number,
        'local_government': local_government,
        'state_of_origin': state_of_origin,
        'residential_address': residential_address,
    }

    if not all([full_name, email, phone_number, local_government, state_of_origin,
                residential_address, password, confirm_password, picture and picture.filename]):
        return render_template('member_signup.html', error="All fields are required, including your photo.", form_data=form_data)

    if password != confirm_password:
        return render_template('member_signup.html', error="Passwords do not match.", form_data=form_data)

    pw_err = password_error(password)
    if pw_err:
        return render_template('member_signup.html', error=pw_err, form_data=form_data)

    if '@' not in email or len(email) > 120:
        return render_template('member_signup.html', error="Enter a valid email address.", form_data=form_data)

    if Member.query.filter(db.func.lower(Member.email) == email).first():
        return render_template('member_signup.html', error="Email is already registered.", form_data=form_data)

    if Member.query.filter_by(phone_number=phone_number).first():
        return render_template('member_signup.html', error="Phone number is already registered.", form_data=form_data)

    try:
        filename = save_upload(picture, 'member', config.ALLOWED_IMAGE_EXTENSIONS)
    except ValueError as exc:
        return render_template('member_signup.html', error=f"Photo: {exc}", form_data=form_data)

    member = Member(
        full_name=full_name,
        email=email,
        phone_number=phone_number,
        local_government=local_government,
        state_of_origin=state_of_origin,
        residential_address=residential_address,
        picture_filename=filename,
        password_hash=generate_password_hash(password),
        is_active=True
    )
    db.session.add(member)
    db.session.commit()

    login_user('member', member)
    dashboard_url = url_for('members.member_dashboard', _external=True)

    msg = Message(
        subject="Welcome to Clearyx Members",
        sender=current_app.config['MAIL_DEFAULT_SENDER'],
        recipients=[email]
    )
    msg.body = f"""Hello {full_name},

Your Clearyx member account has been created successfully.

--- YOUR DETAILS ---
Email: {email}
Phone: {phone_number}
Local Government: {local_government}
State of Origin: {state_of_origin}

--- ACCESS YOUR DASHBOARD ---
{dashboard_url}

You can log in with your email or phone number and password.
Browse organizations and join them using an organization reference code.

Thank you for joining Clearyx!
The Clearyx Team
"""
    send_email_safe(msg)

    admin_msg = Message(
        subject=f"[NEW MEMBER] {full_name}",
        sender=current_app.config['MAIL_DEFAULT_SENDER'],
        recipients=[current_app.config['ADMIN_RECEIVER_EMAIL']]
    )
    admin_msg.body = f"""New member signup on Clearyx.

Name: {full_name}
Email: {email}
Phone: {phone_number}
LGA: {local_government}
State: {state_of_origin}
Address: {residential_address}
"""
    send_email_safe(admin_msg)

    return redirect(url_for('members.member_dashboard'))


@bp.route('/members/login', methods=['GET', 'POST'])
def member_login():
    next_url = safe_next_url(request.args.get('next') or request.form.get('next'))
    if get_active_member():
        return redirect(next_url or url_for('members.member_dashboard'))

    if request.method == 'GET':
        return render_template('member_login.html', next_url=next_url)

    if not check_rate_limit('member_login', max_requests=12, window_seconds=60):
        return render_template('member_login.html', error="Too many login attempts. Please wait a minute.", next_url=next_url)

    identifier = (request.form.get('identifier') or '').strip()
    password = request.form.get('password') or ''

    if not identifier or not password:
        return render_template('member_login.html', error="Enter email or phone, and password.", next_url=next_url)

    member = Member.query.filter(
        (db.func.lower(Member.email) == identifier.lower()) | (Member.phone_number == identifier)
    ).first()

    if not member or not check_password_hash(member.password_hash, password):
        return render_template('member_login.html', error="Invalid email/phone or password.", next_url=next_url)

    if member.is_active is False:
        return render_template('member_login.html', error="Your member account has been deactivated. Contact platform support.", next_url=next_url)

    login_user('member', member)

    # Only alert on sign-ins from a new network, so routine logins don't flood the inbox.
    ip = client_ip()
    if member.last_login_ip and member.last_login_ip != ip:
        send_email(
            "Clearyx — New sign-in to your member account",
            [member.email],
            f"""Hello {member.full_name},

Your Clearyx member account was just signed in to from a new network (IP {ip}).

If this was you, no action is needed. If not, reset your password immediately:
{url_for('auth.forgot_password_page', _external=True)}

The Clearyx Team
""")
    member.last_login_ip = ip
    db.session.commit()

    return redirect(next_url or url_for('members.member_dashboard'))


@bp.route('/members/logout')
def member_logout():
    logout_user('member')
    return redirect(url_for('members.member_login'))


@bp.route('/members/dashboard')
def member_dashboard():
    member = get_active_member()
    if not member:
        return redirect(url_for('members.member_login'))

    memberships = Membership.query.filter_by(member_id=member.id).all()
    joined_codes = {m.ref_code for m in memberships if m.status == 'ACTIVE'}
    pending_codes = {m.ref_code for m in memberships if m.status == 'PENDING'}

    # Directory: organisations that opted in to being listed, plus any the member already belongs to.
    # Bank details are never exposed here.
    own_codes = joined_codes | pending_codes
    orgs_raw = (
        Organization.query
        .filter(db.or_(Organization.list_in_directory.is_(True), Organization.ref_code.in_(own_codes or {''})))
        .order_by(Organization.name)
        .all()
    )

    for m in memberships:
        m.owed = compute_member_org_debt(member.id, m.ref_code) if m.status == 'ACTIVE' else ZERO

    admin_counts, member_counts = org_count_maps()
    organizations = []
    for o in orgs_raw:
        organizations.append({
            'ref_code': o.ref_code,
            'org_name': o.name,
            'org_type': o.org_type,
            'admin_count': admin_counts.get(o.ref_code, 0),
            'member_count': member_counts.get(o.ref_code, 0),
            'joined': o.ref_code in joined_codes,
            'pending': o.ref_code in pending_codes,
        })

    prefill_join_ref = (request.args.get('join_ref') or '').strip().upper()
    prefill_org_name = ''
    if prefill_join_ref:
        target_org = Organization.query.filter_by(ref_code=prefill_join_ref).first()
        if target_org:
            prefill_org_name = target_org.name

    return render_template(
        'member_dashboard.html',
        member=member,
        organizations=organizations,
        memberships=memberships,
        prefill_join_ref=prefill_join_ref,
        prefill_org_name=prefill_org_name
    )


@bp.route('/members/join/<ref_code>')
def direct_member_join_link(ref_code):
    """Direct shareable/QR invite link for an organization."""
    clean_ref = (ref_code or '').strip().upper()
    if not get_active_member():
        flash(f"Sign in or create a member account to join organization {clean_ref}.", "info")
        return redirect(url_for('members.member_login', next=url_for('members.member_dashboard', join_ref=clean_ref)))
    return redirect(url_for('members.member_dashboard', join_ref=clean_ref))


@bp.route('/api/members/profile', methods=['POST'])
def update_member_self_profile():
    """Allow an authenticated member to update their own profile details & photo."""
    member = get_active_member()
    if not member:
        return jsonify({'error': 'Unauthorized'}), 401

    full_name = (request.form.get('full_name') or member.full_name).strip()
    phone = (request.form.get('phone_number') or member.phone_number).strip()
    lga = (request.form.get('local_government') or member.local_government).strip()
    state = (request.form.get('state_of_origin') or member.state_of_origin).strip()
    address = (request.form.get('residential_address') or member.residential_address).strip()
    picture = request.files.get('picture')

    if Member.query.filter(Member.phone_number == phone, Member.id != member.id).first():
        return jsonify({'error': 'That phone number is already registered to another member.'}), 400

    old_picture = None
    if picture and picture.filename:
        try:
            filename = save_upload(picture, 'member', config.ALLOWED_IMAGE_EXTENSIONS)
        except ValueError as exc:
            return jsonify({'error': f'Photo: {exc}'}), 400
        old_picture = member.picture_filename
        member.picture_filename = filename

    member.full_name = full_name
    member.phone_number = phone
    member.local_government = lga
    member.state_of_origin = state
    member.residential_address = address
    db.session.commit()
    if old_picture and old_picture != member.picture_filename:
        remove_upload(old_picture)
    return jsonify({'message': 'Your profile has been updated!'}), 200


@bp.route('/api/members/change-password', methods=['POST'])
def change_member_self_password():
    """Allow an authenticated member to change their password."""
    member = get_active_member()
    if not member:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json() or {}
    current_pw = data.get('current_password') or ''
    new_pw = data.get('new_password') or ''
    if not check_password_hash(member.password_hash, current_pw):
        return jsonify({'error': 'Current password is incorrect.'}), 400
    pw_err = password_error(new_pw)
    if pw_err:
        return jsonify({'error': pw_err}), 400
    if check_password_hash(member.password_hash, new_pw):
        return jsonify({'error': 'New password must be different from the current one.'}), 400

    member.password_hash = generate_password_hash(new_pw)
    bump_session_version(member, keep_current_kind='member')  # sign out every other device
    db.session.commit()
    return jsonify({'message': 'Password updated. Other devices have been signed out.'}), 200


@bp.route('/members/data-export.json')
def member_data_export():
    """NDPR right of access: everything Clearyx holds about the signed-in member, as a JSON download."""
    member = get_active_member()
    if not member:
        return redirect(url_for('members.member_login'))

    def iso(dt):
        return dt.isoformat() if dt else None

    data = {
        'generated_at': utcnow().isoformat() + 'Z',
        'profile': {
            'full_name': member.full_name, 'email': member.email, 'phone_number': member.phone_number,
            'local_government': member.local_government, 'state_of_origin': member.state_of_origin,
            'residential_address': member.residential_address, 'created_at': iso(member.created_at),
            'photo_url': url_for('public.media', filename=member.picture_filename, _external=True),
        },
        'memberships': [
            {'organization': m.org_name, 'ref_code': m.ref_code, 'status': m.status, 'tier': m.member_tier,
             'role': m.org_role_title, 'joined_at': iso(m.joined_at)}
            for m in member.memberships
        ],
        'payments': [
            {'receipt_id': p.receipt_id, 'ref_code': p.ref_code, 'item': get_payment_item_title(p),
             'amount': str(p.amount_paid), 'service_fee': str(p.service_fee), 'total': str(p.total_amount),
             'paystack_reference': p.paystack_ref, 'paid_at': iso(p.paid_at)}
            for p in Payment.query.filter_by(member_id=member.id).order_by(Payment.paid_at).all()
        ],
        'fines': [
            {'ref_code': f.ref_code, 'title': f.title, 'reason': f.reason, 'amount': str(f.amount),
             'status': f.status, 'issued_at': iso(f.created_at)}
            for f in Fine.query.filter_by(member_id=member.id).all()
        ],
        'donations': [
            {'ref_code': d.ref_code, 'amount': str(d.amount), 'note': d.note, 'at': iso(d.created_at)}
            for d in Donation.query.filter_by(member_id=member.id).all()
        ],
        'support_messages': [
            {'ref_code': s.ref_code, 'subject': s.subject, 'message': s.message, 'admin_reply': s.admin_reply,
             'status': s.status, 'created_at': iso(s.created_at)}
            for s in SupportMessage.query.filter_by(member_id=member.id).all()
        ],
        'votes_cast': ElectionVote.query.filter_by(member_id=member.id).count(),
    }
    return Response(
        json.dumps(data, indent=2, ensure_ascii=False),
        mimetype='application/json',
        headers={'Content-Disposition': 'attachment; filename=clearyx-my-data.json'},
    )


@bp.route('/api/members/delete-account', methods=['POST'])
def member_delete_account():
    """NDPR right to erasure. Personal data is removed; payment records are kept but anonymised,
    because organisations need an intact financial ledger."""
    member = get_active_member()
    if not member:
        return jsonify({'error': 'Unauthorized'}), 401
    data = request.get_json(silent=True) or {}
    if not check_password_hash(member.password_hash, data.get('password') or ''):
        return jsonify({'error': 'Password is incorrect.'}), 400

    from ..services.erasure import erase_member
    erase_member(member, keep_financial_records=True)
    logout_user('member')
    return jsonify({'message': 'Your account and personal data have been deleted.', 'redirect': '/members/login'}), 200


@bp.route('/api/members/join-org', methods=['POST'])
def member_join_org():
    member = get_active_member()
    if not member:
        return jsonify({"error": "Unauthorized. Please log in."}), 401

    data = request.get_json() or {}
    ref_code = (data.get('ref_code') or '').strip().upper()
    expected_org_name = (data.get('org_name') or '').strip()

    if not ref_code:
        return jsonify({"error": "Organization reference code is required."}), 400

    # The directory is private, so reference codes act as invitations — stop them being guessed.
    if not check_rate_limit('join_org', max_requests=10, window_seconds=300):
        return jsonify({"error": "Too many attempts. Please wait a few minutes and try again."}), 429

    org_admin = OrgRep.query.filter_by(ref_code=ref_code).first()
    if not org_admin:
        return jsonify({"error": "No organization found with that reference code."}), 404

    if expected_org_name and org_admin.org_name.strip().lower() != expected_org_name.lower():
        return jsonify({"error": "Reference code does not match the selected organization. Check and try again."}), 400

    existing = Membership.query.filter_by(member_id=member.id, ref_code=ref_code).first()
    if existing:
        if existing.status == 'PENDING':
            return jsonify({"error": "Your membership request is already pending admin approval."}), 400
        return jsonify({"error": "You are already a member of this organization."}), 400

    initial_status = 'PENDING' if org_admin.require_member_approval else 'ACTIVE'

    membership = Membership(
        member_id=member.id,
        ref_code=ref_code,
        status=initial_status,
    )
    db.session.add(membership)
    db.session.commit()

    dashboard_url = url_for('members.member_dashboard', _external=True)

    status_line = (
        "Your membership request has been submitted and is awaiting administrator approval."
        if initial_status == 'PENDING'
        else "You have successfully joined the organization:"
    )

    msg = Message(
        subject=f"{'Membership Requested' if initial_status == 'PENDING' else 'Joined'} — {org_admin.org_name} on Clearyx",
        sender=current_app.config['MAIL_DEFAULT_SENDER'],
        recipients=[member.email]
    )
    msg.body = f"""Hello {member.full_name},

{status_line}

Organization: {org_admin.org_name}
Type: {org_admin.org_type}
Reference Code: {ref_code}
Status: {initial_status}

Dashboard: {dashboard_url}

The Clearyx Team
"""
    send_email_safe(msg)

    for admin in OrgRep.query.filter_by(ref_code=ref_code).all():
        a_msg = Message(
            subject=f"{'Approval Required: ' if initial_status == 'PENDING' else ''}New member joined {org_admin.org_name}",
            sender=current_app.config['MAIL_DEFAULT_SENDER'],
            recipients=[admin.email]
        )
        a_msg.body = f"""Hello {admin.full_name},

A member has {'requested to join' if initial_status == 'PENDING' else 'joined'} {org_admin.org_name} on Clearyx.

Member: {member.full_name}
Email: {member.email}
Phone: {member.phone_number}
LGA: {member.local_government}
State: {member.state_of_origin}
Status: {initial_status}

Reference Code: {ref_code}

The Clearyx Team
"""
        send_email_safe(a_msg)

    user_msg = (
        f"Membership request sent to {org_admin.org_name}! An administrator will review and approve your request."
        if initial_status == 'PENDING'
        else f"Successfully joined {org_admin.org_name}!"
    )

    return jsonify({
        "message": user_msg,
        "org_name": org_admin.org_name,
        "ref_code": ref_code,
        "status": initial_status
    }), 201


@bp.route('/members/elections/<ref_code>', methods=['GET'])
def member_elections_page(ref_code):
    member = get_active_member()
    if not member:
        return redirect(url_for('members.member_login'))

    clean_ref = ref_code.strip().upper()
    membership = Membership.query.filter_by(member_id=member.id, ref_code=clean_ref, status='ACTIVE').first()
    if not membership:
        flash("You must be an active member of this organization to view its elections.", "warning")
        return redirect(url_for('members.member_dashboard'))

    org = OrgRep.query.filter_by(ref_code=clean_ref).first_or_404()
    total_owed = compute_member_org_debt(member.id, clean_ref)
    is_cleared = (total_owed <= CENT)

    elections = Election.query.filter_by(ref_code=clean_ref).order_by(Election.created_at.desc()).all()
    election_views = []
    for el in elections:
        vote_counts = dict(
            db.session.query(ElectionVote.candidate_id, db.func.count(ElectionVote.id))
            .filter_by(election_id=el.id)
            .group_by(ElectionVote.candidate_id)
            .all()
        )
        my_votes = {
            v.position: v.candidate_id
            for v in ElectionVote.query.filter_by(election_id=el.id, member_id=member.id).all()
        }
        sealed = bool(el.hide_live_results) and el.status == 'ACTIVE'
        positions = {}
        for cand in el.candidates:
            positions.setdefault(cand.position, []).append({
                'id': cand.id,
                'full_name': cand.full_name,
                'manifesto': cand.manifesto,
                'votes': 0 if sealed else vote_counts.get(cand.id, 0)
            })
        election_views.append({
            'election': el,
            'positions': positions,
            'my_votes': my_votes,
            'total_votes': 0 if sealed else sum(vote_counts.values())
        })

    return render_template(
        'member_elections.html',
        org=org,
        member=member,
        total_owed=total_owed,
        is_cleared=is_cleared,
        election_views=election_views
    )


@bp.route('/api/members/elections/vote', methods=['POST'])
def cast_election_vote():
    member = get_active_member()
    if not member:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json() or {}
    election_id = data.get('election_id')
    candidate_id = data.get('candidate_id')

    el = db.session.get(Election, to_int(election_id)) if to_int(election_id) else None
    cand = db.session.get(ElectionCandidate, to_int(candidate_id)) if to_int(candidate_id) else None

    if not el or not cand or cand.election_id != el.id:
        return jsonify({'error': 'Invalid election or candidate.'}), 400

    if el.status != 'ACTIVE':
        return jsonify({'error': 'Voting for this election is closed.'}), 400

    now = local_now()
    opens_at, closes_at = parse_local_datetime(el.starts_at), parse_local_datetime(el.ends_at)
    if opens_at and now < opens_at:
        return jsonify({'error': f'Voting has not started yet. It opens at {el.starts_at.replace("T", " ")}.'}), 400
    if closes_at and now > closes_at:
        return jsonify({'error': 'The voting window for this election has ended.'}), 400

    membership = Membership.query.filter_by(member_id=member.id, ref_code=el.ref_code, status='ACTIVE').first()
    if not membership:
        return jsonify({'error': 'Only active organization members can vote.'}), 403

    if el.require_financial_clearance:
        owed = compute_member_org_debt(member.id, el.ref_code)
        if owed > CENT:
            return jsonify({
                'error': f'Financial clearance required: You have ₦{owed:,.2f} in unpaid dues/fines. Settle your balance to unlock voting.'
            }), 403

    existing = ElectionVote.query.filter_by(
        election_id=el.id,
        position=cand.position,
        member_id=member.id
    ).first()
    if existing:
        return jsonify({'error': f'You have already cast your vote for {cand.position}.'}), 400

    vote = ElectionVote(
        election_id=el.id,
        candidate_id=cand.id,
        position=cand.position,
        member_id=member.id
    )
    db.session.add(vote)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'error': f'You have already cast your vote for {cand.position}.'}), 400

    return jsonify({'message': f'Vote recorded for {cand.full_name} ({cand.position})!'}), 201

