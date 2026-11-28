"""Organisation admin authentication: registration, login, invites, password reset."""
import secrets
from datetime import timedelta

from flask import Blueprint, current_app, jsonify, redirect, render_template, request, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .. import config
from ..extensions import db
from ..models import AdminInvite, Member, OrgRep, Organization, PasswordResetToken, utcnow
from ..security import (
    bump_session_version, get_active_rep, is_valid_nuban, login_user, logout_user, password_error,
    require_super_admin,
)
from ..services import paystack
from ..services.audit import audit
from ..services.email import Message, send_email_safe
from ..services.finance import generate_reference_code
from ..services.ratelimit import check_rate_limit

bp = Blueprint('auth', __name__)


@bp.route('/api/register', methods=['POST'])
def register_org_rep():
    if not check_rate_limit('register_org', max_requests=10, window_seconds=60):
        return jsonify({"error": "Too many registration attempts. Please wait a minute."}), 429

    data = request.get_json() or {}

    full_name = (data.get('full_name') or '').strip()
    email = (data.get('email') or '').strip().lower()
    org_name = (data.get('org_name') or '').strip()
    org_type = (data.get('org_type') or '').strip()
    position_held = (data.get('position_held') or '').strip()
    bank_name = (data.get('bank_name') or '').strip()
    account_number = (data.get('account_number') or '').strip()
    account_name = (data.get('account_name') or '').strip()
    phone_number = (data.get('phone_number') or '').strip()
    password = data.get('password') or ''

    if not all([full_name, email, org_name, org_type, position_held,
                bank_name, account_number, account_name, phone_number, password]):
        return jsonify({"error": "All organization, representative, and settlement bank fields are required."}), 400

    pw_err = password_error(password)
    if pw_err:
        return jsonify({"error": pw_err}), 400

    if not is_valid_nuban(account_number):
        return jsonify({"error": "Account number must be a valid 10-digit NUBAN."}), 400

    if '@' not in email or len(email) > 120:
        return jsonify({"error": "Enter a valid email address."}), 400

    if OrgRep.query.filter(db.func.lower(OrgRep.email) == email).first():
        return jsonify({"error": "Email is already registered."}), 400

    ref_code = generate_reference_code()
    hashed_pw = generate_password_hash(password)
    subaccount_code = paystack.create_or_update_subaccount(org_name, bank_name, account_number)

    organization = Organization(
        ref_code=ref_code,
        name=org_name,
        org_type=org_type,
        bank_name=bank_name,
        account_number=account_number,
        account_name=account_name,
        subaccount_code=subaccount_code,
    )
    new_rep = OrgRep(
        ref_code=ref_code,
        organization=organization,
        full_name=full_name,
        email=email,
        position_held=position_held,
        phone_number=phone_number,
        password_hash=hashed_pw,
        is_primary=True,
        is_active=True
    )

    db.session.add_all([organization, new_rep])
    db.session.commit()

    login_user('rep', new_rep)
    dashboard_url = url_for('admin.dashboard', _external=True)

    creator_msg = Message(
        subject=f"Welcome to Clearyx — {new_rep.org_name} Dashboard Created!",
        sender=current_app.config['MAIL_DEFAULT_SENDER'],
        recipients=[new_rep.email]
    )
    creator_msg.body = f"""Hello {new_rep.full_name},

Congratulations! Your organization dashboard for "{new_rep.org_name}" has been successfully created on Clearyx.

--- YOUR DASHBOARD DETAILS ---
Organization Reference Code: {ref_code}
Position Registered: {new_rep.position_held}
Organization Type: {new_rep.org_type}

--- VERIFIED SETTLEMENT BANK ACCOUNT ---
Bank Name: {new_rep.bank_name}
Account Number: {new_rep.account_number}
Account Name: {new_rep.account_name}

--- ACCESS YOUR DASHBOARD ---
You can access your organizational dashboard anytime at:
{dashboard_url}

You can use your Reference Code ({ref_code}) to invite other executives/admins from your organization settings page.

Thank you for choosing Clearyx!
The Clearyx Team
"""
    send_email_safe(creator_msg)

    admin_msg = Message(
        subject=f"[NEW ORG REGISTRATION] {new_rep.org_name} ({ref_code})",
        sender=current_app.config['MAIL_DEFAULT_SENDER'],
        recipients=[current_app.config['ADMIN_RECEIVER_EMAIL']]
    )
    admin_msg.body = f"""A new organization dashboard has been created on Clearyx!

Creator Full Name: {new_rep.full_name}
Creator Email: {new_rep.email}
Phone Number: {new_rep.phone_number}
Position Held: {new_rep.position_held}

Organization Name: {new_rep.org_name}
Organization Type: {new_rep.org_type}
Reference Code: {ref_code}

Settlement Details:
Bank: {new_rep.bank_name}
Account Number: {new_rep.account_number}
Account Name: {new_rep.account_name}
"""
    send_email_safe(admin_msg)

    return jsonify({
        "message": "Organization created successfully! Welcome to Clearyx.",
        "ref_code": ref_code,
        "redirect": "/dashboard",
        "email_sent": True,
    }), 201


@bp.route('/accept-invite/<token>', methods=['GET', 'POST'])
def accept_invite(token):
    invite = AdminInvite.query.filter_by(token=token, is_used=False).first()
    if invite and invite.created_at and invite.created_at < utcnow() - timedelta(days=config.INVITE_TTL_DAYS):
        invite = None
    if not invite:
        return render_template('login.html', error="Invalid or expired invitation link. Ask an organization admin to send a new invite.")

    if request.method == 'POST':
        password = request.form.get('password') or ''
        confirm_password = request.form.get('confirm_password') or ''

        if not password or password != confirm_password:
            return render_template('accept_invite.html', invite=invite, error="Passwords do not match.")

        pw_err = password_error(password)
        if pw_err:
            return render_template('accept_invite.html', invite=invite, error=pw_err)

        email_clean = invite.email.strip().lower()
        if OrgRep.query.filter(db.func.lower(OrgRep.email) == email_clean).first():
            invite.is_used = True
            db.session.commit()
            return render_template('login.html', error="An account with this email already exists. Please sign in.")

        new_admin = OrgRep(
            ref_code=invite.ref_code,
            full_name=invite.full_name,
            email=email_clean,
            position_held=invite.position_held,
            phone_number=invite.phone_number,
            password_hash=generate_password_hash(password),
            is_primary=False,
            is_active=True,
        )

        invite.is_used = True
        db.session.add(new_admin)
        db.session.commit()
        audit(new_admin, 'ADMIN_JOINED', f"{new_admin.full_name} accepted the executive invitation")

        login_user('rep', new_admin)
        return redirect(url_for('admin.dashboard'))

    return render_template('accept_invite.html', invite=invite)


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if get_active_rep():
        return redirect(url_for('admin.dashboard'))

    if request.method == 'POST':
        if not check_rate_limit('admin_login', max_requests=12, window_seconds=60):
            return render_template('login.html', error="Too many login attempts. Please wait a minute.")

        email = (request.form.get('email') or '').strip().lower()
        password = request.form.get('password') or ''

        rep = OrgRep.query.filter(db.func.lower(OrgRep.email) == email).first()

        if rep and check_password_hash(rep.password_hash, password):
            if rep.is_active is False:
                return render_template('login.html', error="Your administrator account has been deactivated. Contact platform support.")
            login_user('rep', rep)
            return redirect(url_for('admin.dashboard'))
        else:
            return render_template('login.html', error="Invalid email or password.")

    return render_template('login.html')


@bp.route('/logout')
def logout():
    logout_user('rep')
    return redirect(url_for('auth.login'))


@bp.route('/api/test-email', methods=['POST', 'GET'])
def test_email():
    """Quick check that SMTP works. Org admins can only send to themselves; the platform owner to anyone."""
    rep = get_active_rep()
    super_admin = require_super_admin()
    if not (rep or super_admin):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    if super_admin:
        to = request.args.get('to')
        if not to and request.is_json:
            to = (request.get_json(silent=True) or {}).get('to')
        to = to or current_app.config['MAIL_USERNAME']
    else:
        to = rep.email
    msg = Message(
        subject="Clearyx test email",
        sender=current_app.config['MAIL_DEFAULT_SENDER'],
        recipients=[to]
    )
    msg.body = "If you received this, Flask-Mail + Gmail App Password are working."
    ok, err = send_email_safe(msg, async_send=False)
    if ok:
        return jsonify({"ok": True, "message": f"Test email sent to {to}"}), 200
    return jsonify({"ok": False, "error": err}), 500


def _create_reset_token(user_type, user_id, email, hours=1):
    PasswordResetToken.query.filter_by(
        user_type=user_type,
        user_id=user_id,
        is_used=False
    ).update({'is_used': True})
    db.session.commit()

    token = secrets.token_urlsafe(32)
    prt = PasswordResetToken(
        token=token,
        user_type=user_type,
        user_id=user_id,
        email=email,
        expires_at=utcnow() + timedelta(hours=hours),
        is_used=False
    )
    db.session.add(prt)
    db.session.commit()
    return token


@bp.route('/forgot-password', methods=['GET'])
def forgot_password_page():
    """Shared page: user chooses Member or Admin and enters email."""
    return render_template('forgot_password.html')


@bp.route('/api/forgot-password', methods=['POST'])
def api_forgot_password():
    if not check_rate_limit('forgot_password', max_requests=8, window_seconds=60):
        return jsonify({"success": False, "message": "Too many reset requests. Please wait a minute."}), 429

    data = request.get_json() or {}
    email = (data.get('email') or '').strip().lower()
    user_type = (data.get('user_type') or '').strip().lower()  # 'member' | 'admin'

    if not email or user_type not in ('member', 'admin'):
        return jsonify({"success": False, "message": "Email and account type are required."}), 400

    generic_ok = {
        "success": True,
        "message": "If an account exists with that email, a reset link has been sent."
    }

    if user_type == 'member':
        user = Member.query.filter(db.func.lower(Member.email) == email).first()
        if not user:
            return jsonify(generic_ok), 200
        token = _create_reset_token('member', user.id, user.email)
        reset_url = url_for('auth.reset_password_page', token=token, _external=True)
        name = user.full_name
    else:
        user = OrgRep.query.filter(db.func.lower(OrgRep.email) == email).first()
        if not user:
            return jsonify(generic_ok), 200
        token = _create_reset_token('admin', user.id, user.email)
        reset_url = url_for('auth.reset_password_page', token=token, _external=True)
        name = user.full_name

    msg = Message(
        subject="Clearyx — Password Reset",
        sender=current_app.config['MAIL_DEFAULT_SENDER'],
        recipients=[user.email]
    )
    msg.body = f"""Hello {name},

You requested a password reset for your Clearyx {'member' if user_type == 'member' else 'admin'} account.

Click the link below to set a new password (valid for 1 hour):
{reset_url}

If you did not request this, ignore this email. Your password will not change.

The Clearyx Team
"""
    send_email_safe(msg)

    return jsonify(generic_ok), 200


@bp.route('/reset-password/<token>', methods=['GET'])
def reset_password_page(token):
    prt = PasswordResetToken.query.filter_by(token=token, is_used=False).first()
    if not prt or prt.expires_at < utcnow():
        return render_template(
            'reset_password.html',
            valid=False,
            error="This reset link is invalid or has expired. Please request a new one."
        )
    return render_template(
        'reset_password.html',
        valid=True,
        token=token,
        email=prt.email,
        user_type=prt.user_type
    )


@bp.route('/api/reset-password', methods=['POST'])
def api_reset_password():
    data = request.get_json() or {}
    token = (data.get('token') or '').strip()
    password = data.get('password') or ''
    confirm = data.get('confirm_password') or ''

    if not token or not password or not confirm:
        return jsonify({"success": False, "message": "All fields are required."}), 400

    if password != confirm:
        return jsonify({"success": False, "message": "Passwords do not match."}), 400

    pw_err = password_error(password)
    if pw_err:
        return jsonify({"success": False, "message": pw_err}), 400

    prt = PasswordResetToken.query.filter_by(token=token, is_used=False).first()
    if not prt or prt.expires_at < utcnow():
        return jsonify({"success": False, "message": "Invalid or expired reset link."}), 400

    if prt.user_type == 'member':
        user = db.session.get(Member, prt.user_id)
        login_url = url_for('members.member_login', _external=True)
        redirect_path = '/members/login'
    else:
        user = db.session.get(OrgRep, prt.user_id)
        login_url = url_for('auth.login', _external=True)
        redirect_path = '/login'

    if not user:
        return jsonify({"success": False, "message": "Account not found."}), 404

    user.password_hash = generate_password_hash(password)
    bump_session_version(user)  # a reset signs out every existing session
    prt.is_used = True
    db.session.commit()

    msg = Message(
        subject="Clearyx — Password changed",
        sender=current_app.config['MAIL_DEFAULT_SENDER'],
        recipients=[user.email]
    )
    msg.body = f"""Hello {user.full_name},

Your Clearyx password was changed successfully.

If you did not make this change, contact support immediately.

Sign in: {login_url}

The Clearyx Team
"""
    send_email_safe(msg)

    return jsonify({
        "success": True,
        "message": "Password updated successfully. You can now log in.",
        "redirect": redirect_path
    }), 200

