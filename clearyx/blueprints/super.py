"""Platform owner (super admin) console."""
import hmac
import os

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from ..extensions import db
from ..models import (
    AccountChangeRequest, AdminInvite, Due, Expense, Fine, Member, Membership, OfflinePaymentRequest,
    OrgRep, Organization, PasswordResetToken, Payment, SuperAdmin, SupportMessage, to_money, utcnow,
)
from ..security import login_user, logout_user, password_error, require_super_admin
from ..services.finance import org_count_maps
from ..services.ratelimit import check_rate_limit
from ..services.storage import remove_upload

bp = Blueprint('super', __name__)


@bp.route('/super/signup', methods=['GET', 'POST'])
def super_signup():
    """
    First-time platform owner setup.
    Only allowed when NO SuperAdmin exists yet (sole owner lock).
    """
    if SuperAdmin.query.first():
        flash("The platform owner account already exists. Kindly sign in.", "warning")
        return redirect(url_for('super.super_login'))

    if request.method == 'GET':
        return render_template('super_signup.html')

    if not check_rate_limit('super_signup', max_requests=5, window_seconds=300):
        return render_template('super_signup.html', error="Too many attempts. Kindly wait a few minutes and try again.")

    full_name = (request.form.get('full_name') or '').strip()
    email = (request.form.get('email') or '').strip().lower()
    password = request.form.get('password') or ''
    confirm = request.form.get('confirm_password') or ''
    setup_key = (request.form.get('setup_key') or '').strip()

    expected_key = (os.environ.get('SUPER_SETUP_KEY') or '').strip()
    if not expected_key:
        return render_template('super_signup.html', error="Setting up this account is not available on this server.")
    if not hmac.compare_digest(setup_key, expected_key):
        return render_template('super_signup.html', error="The setup key is not correct.")

    if not all([full_name, email, password, confirm]):
        return render_template('super_signup.html', error="Kindly fill in all the fields.")

    if password != confirm:
        return render_template('super_signup.html', error="The two passwords do not match.")

    if len(password) < 8:
        return render_template('super_signup.html', error="Your password must have at least 8 characters.")

    if SuperAdmin.query.filter_by(email=email).first():
        return render_template('super_signup.html', error="This email address is already registered.")

    admin = SuperAdmin(
        full_name=full_name,
        email=email,
        password_hash=generate_password_hash(password),
    )
    db.session.add(admin)
    db.session.commit()

    login_user('super', admin)
    flash("The platform owner account has been created.", "success")
    return redirect(url_for('super.super_dashboard'))


@bp.route('/super/login', methods=['GET', 'POST'])
def super_login():
    if require_super_admin():
        return redirect(url_for('super.super_dashboard'))

    if request.method == 'GET':
        return render_template('super_login.html')

    if not check_rate_limit('super_login', max_requests=10, window_seconds=60):
        return render_template('super_login.html', error="Too many login attempts. Kindly wait a minute and try again.")

    email = (request.form.get('email') or '').strip().lower()
    password = request.form.get('password') or ''

    if not email or not password:
        return render_template('super_login.html', error="Kindly enter your email address and password.")

    admin = SuperAdmin.query.filter(db.func.lower(SuperAdmin.email) == email).first()
    if not admin or not check_password_hash(admin.password_hash, password):
        return render_template('super_login.html', error="The email address or password is not correct.")

    admin.last_login = utcnow()
    db.session.commit()
    login_user('super', admin)
    return redirect(url_for('super.super_dashboard'))


@bp.route('/super/logout')
def super_logout():
    logout_user('super')
    return redirect(url_for('super.super_login'))


@bp.route('/super/dashboard')
def super_dashboard():
    admin = require_super_admin()
    if not admin:
        return redirect(url_for('super.super_login'))

    total_orgs = Organization.query.count()
    total_admins = OrgRep.query.count()
    total_members = Member.query.count()
    total_memberships = Membership.query.filter_by(status='ACTIVE').count()
    total_dues = Due.query.count()
    total_fines = Fine.query.count()
    total_payments = Payment.query.filter_by(status='SUCCESS').count()
    total_revenue = db.session.query(
        db.func.coalesce(db.func.sum(Payment.amount_paid), 0)
    ).filter_by(status='SUCCESS').scalar() or 0
    total_fees = db.session.query(
        db.func.coalesce(db.func.sum(Payment.service_fee), 0)
    ).filter_by(status='SUCCESS').scalar() or 0
    pending_messages = SupportMessage.query.filter_by(status='PENDING').count()
    pending_invites = AdminInvite.query.filter_by(is_used=False).count()
    pending_bank_changes = AccountChangeRequest.query.filter_by(status='PENDING').count()

    orgs_raw = Organization.query.order_by(Organization.ref_code).all()

    admin_counts, member_counts = org_count_maps()
    collected_by_org = dict(
        db.session.query(Payment.ref_code, db.func.coalesce(db.func.sum(Payment.amount_paid), 0))
        .filter(Payment.status == 'SUCCESS')
        .group_by(Payment.ref_code).all()
    )
    organizations = []
    for o in orgs_raw:
        admin_count = admin_counts.get(o.ref_code, 0)
        member_count = member_counts.get(o.ref_code, 0)
        pay_sum = collected_by_org.get(o.ref_code, 0) or 0
        organizations.append({
            'ref_code': o.ref_code,
            'org_name': o.name,
            'org_type': o.org_type,
            'bank_name': o.bank_name,
            'account_number': o.account_number,
            'account_name': o.account_name,
            'admin_count': admin_count,
            'member_count': member_count,
            'collected': to_money(pay_sum),
        })

    recent_payments = (
        Payment.query.filter_by(status='SUCCESS')
        .order_by(Payment.paid_at.desc())
        .limit(15)
        .all()
    )
    recent_members = Member.query.order_by(Member.created_at.desc()).limit(10).all()

    return render_template(
        'super_dashboard.html',
        admin=admin,
        total_orgs=total_orgs,
        total_admins=total_admins,
        total_members=total_members,
        total_memberships=total_memberships,
        total_dues=total_dues,
        total_fines=total_fines,
        total_payments=total_payments,
        total_revenue=float(total_revenue),
        total_fees=float(total_fees),
        pending_messages=pending_messages,
        pending_invites=pending_invites,
        pending_bank_changes=pending_bank_changes,
        organizations=organizations,
        recent_payments=recent_payments,
        recent_members=recent_members,
    )


@bp.route('/api/super/members/<int:member_id>/toggle', methods=['POST'])
def super_toggle_member(member_id):
    if not require_super_admin():
        return jsonify({"error": "Your session has ended. Kindly sign in again."}), 401

    member = db.session.get(Member, member_id)
    if not member:
        return jsonify({"error": "We could not find that member."}), 404

    member.is_active = not bool(member.is_active)
    db.session.commit()
    status = "activated" if member.is_active else "deactivated"
    return jsonify({
        "message": f"{member.full_name}’s account has been {status}.",
        "is_active": member.is_active
    }), 200


@bp.route('/api/super/members/<int:member_id>', methods=['PUT'])
def super_edit_member(member_id):
    if not require_super_admin():
        return jsonify({"error": "Your session has ended. Kindly sign in again."}), 401

    member = db.session.get(Member, member_id)
    if not member:
        return jsonify({"error": "We could not find that member."}), 404

    data = request.get_json() or {}
    full_name = (data.get('full_name') or '').strip()
    email = (data.get('email') or '').strip().lower()
    phone = (data.get('phone_number') or '').strip()
    lga = (data.get('local_government') or '').strip()
    state = (data.get('state_of_origin') or '').strip()
    address = (data.get('residential_address') or '').strip()

    if not all([full_name, email, phone]):
        return jsonify({"error": "Kindly fill in the name, email address and phone number."}), 400

    other = Member.query.filter(Member.email == email, Member.id != member_id).first()
    if other:
        return jsonify({"error": "Another member is already using that email address."}), 400
    other = Member.query.filter(Member.phone_number == phone, Member.id != member_id).first()
    if other:
        return jsonify({"error": "Another member is already using that phone number."}), 400

    member.full_name = full_name
    member.email = email
    member.phone_number = phone
    if lga:
        member.local_government = lga
    if state:
        member.state_of_origin = state
    if address:
        member.residential_address = address

    new_pw = data.get('password') or ''
    if new_pw:
        pw_err = password_error(new_pw)
        if pw_err:
            return jsonify({"error": pw_err}), 400
        member.password_hash = generate_password_hash(new_pw)

    db.session.commit()
    return jsonify({"message": f"{member.full_name}’s details have been updated."}), 200


@bp.route('/api/super/members/<int:member_id>', methods=['DELETE'])
def super_delete_member(member_id):
    if not require_super_admin():
        return jsonify({"error": "Your session has ended. Kindly sign in again."}), 401

    member = db.session.get(Member, member_id)
    if not member:
        return jsonify({"error": "We could not find that member."}), 404

    name = member.full_name
    from ..services.erasure import erase_member
    erase_member(member, keep_financial_records=False)

    return jsonify({"message": f"{name}’s account has been deleted."}), 200


@bp.route('/api/super/admins/<int:admin_id>/toggle', methods=['POST'])
def super_toggle_admin(admin_id):
    if not require_super_admin():
        return jsonify({"error": "Your session has ended. Kindly sign in again."}), 401

    rep = db.session.get(OrgRep, admin_id)
    if not rep:
        return jsonify({"error": "We could not find that executive."}), 404

    rep.is_active = not bool(rep.is_active)
    db.session.commit()
    status = "activated" if rep.is_active else "deactivated"
    return jsonify({
        "message": f"{rep.full_name}’s account has been {status}.",
        "is_active": rep.is_active
    }), 200


@bp.route('/api/super/admins/<int:admin_id>', methods=['PUT'])
def super_edit_admin(admin_id):
    if not require_super_admin():
        return jsonify({"error": "Your session has ended. Kindly sign in again."}), 401

    rep = db.session.get(OrgRep, admin_id)
    if not rep:
        return jsonify({"error": "We could not find that executive."}), 404

    data = request.get_json() or {}
    full_name = (data.get('full_name') or '').strip()
    email = (data.get('email') or '').strip().lower()
    phone = (data.get('phone_number') or '').strip()
    position = (data.get('position_held') or '').strip()
    org_name = (data.get('org_name') or '').strip()
    org_type = (data.get('org_type') or '').strip()

    if not all([full_name, email, phone]):
        return jsonify({"error": "Kindly fill in the name, email address and phone number."}), 400

    other = OrgRep.query.filter(OrgRep.email == email, OrgRep.id != admin_id).first()
    if other:
        return jsonify({"error": "Another executive is already using that email address."}), 400

    rep.full_name = full_name
    rep.email = email
    rep.phone_number = phone
    if position:
        rep.position_held = position

    if rep.organization and (org_name or org_type):
        rep.organization.name = org_name or rep.organization.name
        rep.organization.org_type = org_type or rep.organization.org_type

    new_pw = data.get('password') or ''
    if new_pw:
        pw_err = password_error(new_pw)
        if pw_err:
            return jsonify({"error": pw_err}), 400
        rep.password_hash = generate_password_hash(new_pw)

    db.session.commit()
    return jsonify({"message": f"{rep.full_name}’s details have been updated."}), 200


@bp.route('/api/super/admins/<int:admin_id>', methods=['DELETE'])
def super_delete_admin(admin_id):
    if not require_super_admin():
        return jsonify({"error": "Your session has ended. Kindly sign in again."}), 401

    rep = db.session.get(OrgRep, admin_id)
    if not rep:
        return jsonify({"error": "We could not find that executive."}), 404

    name = rep.full_name
    ref = rep.ref_code
    was_primary = bool(rep.is_primary)

    successor = (
        OrgRep.query.filter(OrgRep.ref_code == ref, OrgRep.id != admin_id)
        .order_by(OrgRep.is_primary.desc(), OrgRep.id)
        .first()
    )

    if successor:
        # Preserve the organisation's financial ledger: hand authored records to a remaining admin.
        Expense.query.filter_by(recorded_by_id=admin_id).update({'recorded_by_id': successor.id})
        OfflinePaymentRequest.query.filter_by(recorded_by_id=admin_id).update({'recorded_by_id': successor.id})
        AccountChangeRequest.query.filter_by(requested_by_id=admin_id).update({'requested_by_id': successor.id})
        if was_primary:
            successor.is_primary = True
    else:
        # Last admin of the org: their authored records cannot be reassigned.
        for exp in Expense.query.filter_by(recorded_by_id=admin_id).all():
            remove_upload(exp.document_filename)
        Expense.query.filter_by(recorded_by_id=admin_id).delete()
        OfflinePaymentRequest.query.filter_by(recorded_by_id=admin_id).delete()
        AccountChangeRequest.query.filter_by(requested_by_id=admin_id).delete()

    Expense.query.filter_by(approved_by_id=admin_id).update({'approved_by_id': None})
    OfflinePaymentRequest.query.filter_by(approved_by_id=admin_id).update({'approved_by_id': None})
    AccountChangeRequest.query.filter_by(approved_by_id=admin_id).update({'approved_by_id': None})
    PasswordResetToken.query.filter_by(user_type='admin', user_id=admin_id).delete()

    db.session.delete(rep)
    db.session.commit()

    extra = ""
    if not successor:
        extra = f" Please note that the organisation ({ref}) now has no executives."
    elif was_primary:
        extra = f" {successor.full_name} is now the main executive."

    return jsonify({"message": f"{name}’s account has been deleted.{extra}"}), 200


@bp.route('/super/users')
def super_users_page():
    """Full member + admin management page."""
    admin = require_super_admin()
    if not admin:
        return redirect(url_for('super.super_login'))

    members = Member.query.order_by(Member.created_at.desc()).all()
    org_admins = OrgRep.query.order_by(OrgRep.ref_code, OrgRep.id).all()

    return render_template(
        'super_users.html',
        admin=admin,
        members=members,
        org_admins=org_admins,
    )

