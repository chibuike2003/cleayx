# import os
# import secrets
# import traceback
# import requests
# import uuid
# from datetime import datetime, timedelta, timezone
# from flask import Flask, render_template, request, jsonify, redirect, url_for, session,flash
# from flask_sqlalchemy import SQLAlchemy
# from flask_mail import Mail, Message
# from werkzeug.utils import secure_filename
# from werkzeug.security import generate_password_hash, check_password_hash

# app = Flask(__name__)
# app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'clearyx-secure-secret-key-2026')
# app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///aero.db'
# app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# # File Upload Configuration for Pictorial/Documentary Proof
# UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), 'static', 'uploads')
# ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'pdf'}
# app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
# os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# # # Paystack Config
# # PAYSTACK_SECRET_KEY = os.environ.get('PAYSTACK_SECRET_KEY', '')
# # PAYSTACK_PUBLIC_KEY = os.environ.get('PAYSTACK_PUBLIC_KEY', '')

# # app.config['PAYSTACK_PUBLIC_KEY'] = PAYSTACK_PUBLIC_KEY

# # PAYSTACK_HEADERS = {
# #     "Authorization": f"Bearer {PAYSTACK_SECRET_KEY}",
# #     "Content-Type": "application/json"
# # }
# # Mail Config (Gmail App Password — spaces stripped for SMTP)
# app.config['MAIL_SERVER'] = 'smtp.gmail.com'
# app.config['MAIL_PORT'] = 587
# app.config['MAIL_USE_TLS'] = True
# app.config['MAIL_USE_SSL'] = False
# app.config['MAIL_USERNAME'] = os.environ.get('ADMIN_EMAIL', 'cetrakeep@gmail.com')
# _raw_mail_pw = os.environ.get('MAIL_PASSWORD', 'pzop wepr mytj zujd')
# app.config['MAIL_PASSWORD'] = (_raw_mail_pw or '').replace(' ', '')
# app.config['MAIL_DEFAULT_SENDER'] = app.config['MAIL_USERNAME']
# ADMIN_RECEIVER_EMAIL = 'cetrakeep@gmail.com'

# db = SQLAlchemy(app)
# mail = Mail(app)


# def send_email_safe(msg):
#     """Send email; return (ok: bool, error: str|None). Prints full traceback on failure."""
#     try:
#         mail.send(msg)
#         return True, None
#     except Exception as e:
#         tb = traceback.format_exc()
#         app.logger.error(f"EMAIL FAILED: {e}\n{tb}")
#         print(f"\n=== EMAIL FAILED ===\n{e}\n{tb}=== END ===\n")
#         return False, str(e)


# def allowed_file(filename):
#     return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS
# ALLOWED_IMAGE_EXTENSIONS = {'png', 'jpg', 'jpeg'}

# def allowed_image(filename):
#     return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_IMAGE_EXTENSIONS

# def generate_reference_code():
#     while True:
#         code = f"CLX-{secrets.token_hex(3).upper()}"
#         if not OrgRep.query.filter_by(ref_code=code).first():
#             return code

# # -------------------------------------------------------------
# # DATABASE MODELS
# # -------------------------------------------------------------
# class OrgRep(db.Model):
#     __tablename__ = 'orgrep'

#     id = db.Column(db.Integer, primary_key=True)
#     ref_code = db.Column(db.String(20), nullable=False)
#     full_name = db.Column(db.String(120), nullable=False)
#     email = db.Column(db.String(120), unique=True, nullable=False)
#     org_name = db.Column(db.String(150), nullable=False)
#     org_type = db.Column(db.String(100), nullable=False)
#     position_held = db.Column(db.String(100), nullable=True)
#     bank_name = db.Column(db.String(100), nullable=False)
#     account_number = db.Column(db.String(20), nullable=False)
#     account_name = db.Column(db.String(120), nullable=False)
#     phone_number = db.Column(db.String(20), nullable=False)
#     password_hash = db.Column(db.String(255), nullable=False)
#     is_primary = db.Column(db.Boolean, default=False)
#     is_active = db.Column(db.Boolean, default=True)   # ADD THIS


# class AdminInvite(db.Model):
#     __tablename__ = 'admin_invites'

#     id = db.Column(db.Integer, primary_key=True)
#     token = db.Column(db.String(64), unique=True, nullable=False)
#     ref_code = db.Column(db.String(20), nullable=False)
#     org_name = db.Column(db.String(150), nullable=False)
#     org_type = db.Column(db.String(100), nullable=False)
#     full_name = db.Column(db.String(120), nullable=False)
#     email = db.Column(db.String(120), nullable=False)
#     phone_number = db.Column(db.String(20), nullable=False)
#     position_held = db.Column(db.String(100), nullable=False)
#     bank_name = db.Column(db.String(100), nullable=False)
#     account_number = db.Column(db.String(20), nullable=False)
#     account_name = db.Column(db.String(120), nullable=False)
#     created_at = db.Column(db.DateTime, default=datetime.utcnow)
#     is_used = db.Column(db.Boolean, default=False)


# class AccountChangeRequest(db.Model):
#     __tablename__ = 'account_change_requests'

#     id = db.Column(db.Integer, primary_key=True)
#     ref_code = db.Column(db.String(20), nullable=False)
#     requested_by_id = db.Column(db.Integer, db.ForeignKey('orgrep.id'), nullable=False)
#     purpose_of_change = db.Column(db.Text, nullable=False)
#     document_filename = db.Column(db.String(255), nullable=False)

#     new_bank_name = db.Column(db.String(100), nullable=False)
#     new_account_number = db.Column(db.String(20), nullable=False)
#     new_account_name = db.Column(db.String(120), nullable=False)

#     status = db.Column(db.String(20), default='PENDING')
#     approved_by_id = db.Column(db.Integer, db.ForeignKey('orgrep.id'), nullable=True)
#     created_at = db.Column(db.DateTime, default=datetime.utcnow)

#     requested_by = db.relationship('OrgRep', foreign_keys=[requested_by_id])
#     approved_by = db.relationship('OrgRep', foreign_keys=[approved_by_id])


# class Member(db.Model):
#     __tablename__ = 'members'

#     id = db.Column(db.Integer, primary_key=True)
#     full_name = db.Column(db.String(120), nullable=False)
#     email = db.Column(db.String(120), unique=True, nullable=False)
#     phone_number = db.Column(db.String(20), unique=True, nullable=False)
#     local_government = db.Column(db.String(120), nullable=False)
#     state_of_origin = db.Column(db.String(120), nullable=False)
#     residential_address = db.Column(db.Text, nullable=False)
#     picture_filename = db.Column(db.String(255), nullable=False)
#     password_hash = db.Column(db.String(255), nullable=False)
#     is_active = db.Column(db.Boolean, default=True)   # ADD THIS
#     created_at = db.Column(db.DateTime, default=datetime.utcnow)

#     memberships = db.relationship('Membership', back_populates='member', lazy=True)


# class Membership(db.Model):
#     """A member belonging to an organization (via org ref_code)."""
#     __tablename__ = 'memberships'

#     id = db.Column(db.Integer, primary_key=True)
#     member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)
#     ref_code = db.Column(db.String(20), nullable=False)
#     org_name = db.Column(db.String(150), nullable=False)
#     org_type = db.Column(db.String(100), nullable=False)
#     joined_at = db.Column(db.DateTime, default=datetime.utcnow)
#     status = db.Column(db.String(20), default='ACTIVE')

#     member = db.relationship('Member', back_populates='memberships')

#     __table_args__ = (
#         db.UniqueConstraint('member_id', 'ref_code', name='uq_member_org'),
#     )





# class Due(db.Model):
#     """General dues/levies for an entire organization."""
#     __tablename__ = 'dues'

#     id = db.Column(db.Integer, primary_key=True)
#     ref_code = db.Column(db.String(20), db.ForeignKey('orgrep.ref_code'), nullable=False, index=True)
#     title = db.Column(db.String(150), nullable=False)
#     description = db.Column(db.Text, nullable=False)
#     message = db.Column(db.Text, nullable=True)  # Optional announcement/note
#     amount = db.Column(db.Numeric(10, 2), nullable=False)
#     created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

#     payments = db.relationship('Payment', backref='due', lazy=True)







# class Fine(db.Model):
#     """Specific fines targeted at one or more members."""
#     __tablename__ = 'fines'

#     id = db.Column(db.Integer, primary_key=True)
#     ref_code = db.Column(db.String(20), nullable=False)
#     member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)
#     title = db.Column(db.String(150), nullable=False)
#     reason = db.Column(db.Text, nullable=False)
#     amount = db.Column(db.Float, nullable=False)
#     status = db.Column(db.String(20), default='UNPAID') # UNPAID, PAID
#     created_at = db.Column(db.DateTime, default=datetime.utcnow)

#     member = db.relationship('Member', backref='fines')
#     payment = db.relationship('Payment', backref='fine', uselist=False)


# class Payment(db.Model):
#     """Tracked payments with Paystack subaccount split & unique verification ID."""
#     __tablename__ = 'payments'

#     id = db.Column(db.Integer, primary_key=True)
#     receipt_id = db.Column(db.String(30), unique=True, nullable=False) # e.g. CLX-REC-8F3A19
#     paystack_ref = db.Column(db.String(100), unique=True, nullable=False)
    
#     ref_code = db.Column(db.String(20), nullable=False)
#     member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)
    
#     due_id = db.Column(db.Integer, db.ForeignKey('dues.id'), nullable=True)
#     fine_id = db.Column(db.Integer, db.ForeignKey('fines.id'), nullable=True)
    
#     amount_paid = db.Column(db.Float, nullable=False) # Dues/Fine amount
#     service_fee = db.Column(db.Float, default=300.0)  # N300 Clearyx fee
#     total_amount = db.Column(db.Float, nullable=False)
    
#     status = db.Column(db.String(20), default='SUCCESS')
#     paid_at = db.Column(db.DateTime, default=datetime.utcnow)

#     member = db.relationship('Member', backref='payments')


# class SupportMessage(db.Model):
#     """Member → admin support / contact messages."""
#     __tablename__ = 'support_messages'

#     id = db.Column(db.Integer, primary_key=True)
#     ref_code = db.Column(db.String(20), nullable=False, index=True)   # organisation
#     member_id = db.Column(db.Integer, db.ForeignKey('members.id'), nullable=False)
#     member_name = db.Column(db.String(120), nullable=False)
#     member_email = db.Column(db.String(120), nullable=False)
#     subject = db.Column(db.String(200), nullable=False)
#     message = db.Column(db.Text, nullable=False)
#     status = db.Column(db.String(20), default='PENDING')  # PENDING / RESOLVED
#     created_at = db.Column(db.DateTime, default=datetime.utcnow)
#     resolved_at = db.Column(db.DateTime, nullable=True)

#     member = db.relationship('Member', backref='support_messages')



# class PasswordResetToken(db.Model):
#     """One-time password reset tokens for members or org admins."""
#     __tablename__ = 'password_reset_tokens'

#     id = db.Column(db.Integer, primary_key=True)
#     token = db.Column(db.String(64), unique=True, nullable=False, index=True)
#     user_type = db.Column(db.String(20), nullable=False)  # 'member' | 'admin'
#     user_id = db.Column(db.Integer, nullable=False)
#     email = db.Column(db.String(120), nullable=False)
#     created_at = db.Column(db.DateTime, default=datetime.utcnow)
#     expires_at = db.Column(db.DateTime, nullable=False)
#     is_used = db.Column(db.Boolean, default=False)



# class SuperAdmin(db.Model):
#     """Platform owner — sole operator of Clearyx."""
#     __tablename__ = 'super_admins'

#     id = db.Column(db.Integer, primary_key=True)
#     full_name = db.Column(db.String(120), nullable=False)
#     email = db.Column(db.String(120), unique=True, nullable=False)
#     password_hash = db.Column(db.String(255), nullable=False)
#     created_at = db.Column(db.DateTime, default=datetime.utcnow)
#     last_login = db.Column(db.DateTime, nullable=True)


# # one-time in a shell / startup (optional)
# with app.app_context():
#     try:
#         db.session.execute(db.text('ALTER TABLE orgrep ADD COLUMN is_active BOOLEAN DEFAULT 1'))
#     except Exception:
#         pass
#     try:
#         db.session.execute(db.text('ALTER TABLE members ADD COLUMN is_active BOOLEAN DEFAULT 1'))
#     except Exception:
#         pass
#     db.session.commit()


# # -------------------------------------------------------------
# # HELPER FOR DASHBOARD RENDERING
# # -------------------------------------------------------------
# def get_dashboard_data(rep_id):
#     rep = OrgRep.query.get(rep_id)
#     if not rep:
#         return None, None, None, None
#     co_admins = OrgRep.query.filter_by(ref_code=rep.ref_code).all()
#     pending_invites = AdminInvite.query.filter_by(ref_code=rep.ref_code, is_used=False).all()
#     pending_account_request = AccountChangeRequest.query.filter_by(
#         ref_code=rep.ref_code,
#         status='PENDING'
#     ).first()
#     return rep, co_admins, pending_invites, pending_account_request



# # -------------------------------------------------------------
# # ROUTES & APIS
# # -------------------------------------------------------------
# @app.route('/')
# def home():
#     if session.get('rep_id'):
#         return redirect(url_for('dashboard'))
#     return render_template('index.html')



# @app.route('/api/lookup-bank', methods=['GET'])
# def lookup_bank():
#     acc_no = request.args.get('account_number', '')
#     if len(acc_no) != 10 or not acc_no.isdigit():
#         return jsonify({"matched_banks": []}), 400

#     try:
#         banks_resp = requests.get('https://api.paystack.co/bank?country=nigeria', headers=PAYSTACK_HEADERS)
#         if banks_resp.status_code != 200:
#             return jsonify({"matched_banks": []}), 500

#         banks = banks_resp.json().get('data', [])
#         top_bank_codes = ['058', '044', '011', '057', '033', '032', '214', '035', '50515', '50211']
#         matched_results = []

#         for bank in banks:
#             if bank['code'] in top_bank_codes:
#                 resolve_url = f"https://api.paystack.co/bank/resolve?account_number={acc_no}&bank_code={bank['code']}"
#                 res = requests.get(resolve_url, headers=PAYSTACK_HEADERS)
#                 if res.status_code == 200 and res.json().get('status'):
#                     matched_results.append({
#                         "bank_code": bank['code'],
#                         "bank_name": bank['name'],
#                         "account_name": res.json()['data']['account_name']
#                     })

#         return jsonify({"matched_banks": matched_results})
#     except Exception as e:
#         app.logger.error(f"Paystack verification error: {e}")
#         return jsonify({"matched_banks": []}), 500


# @app.route('/api/lookup-custom-bank', methods=['GET'])
# def lookup_custom_bank():
#     acc_no = request.args.get('account_number', '')
#     bank_name = request.args.get('bank_name', '').strip().lower()

#     if not acc_no or not bank_name:
#         return jsonify({"error": "Missing parameters"}), 400

#     try:
#         banks_resp = requests.get('https://api.paystack.co/bank?country=nigeria', headers=PAYSTACK_HEADERS)
#         if banks_resp.status_code != 200:
#             return jsonify({"error": "Failed to fetch bank list from Paystack"}), 500

#         banks = banks_resp.json().get('data', [])

#         target_bank_code = None
#         for b in banks:
#             if bank_name == b['name'].lower():
#                 target_bank_code = b['code']
#                 break

#         if not target_bank_code:
#             for b in banks:
#                 if bank_name in b['name'].lower():
#                     target_bank_code = b['code']
#                     break

#         if not target_bank_code:
#             return jsonify({"error": f"Bank matching '{bank_name}' not found"}), 404

#         resolve_url = f"https://api.paystack.co/bank/resolve?account_number={acc_no}&bank_code={target_bank_code}"
#         res = requests.get(resolve_url, headers=PAYSTACK_HEADERS)
#         res_data = res.json()

#         if res.status_code == 200 and res_data.get('status'):
#             return jsonify({"account_name": res_data['data']['account_name']})
#         else:
#             app.logger.warning(f"Paystack Resolve Failed: {res_data}")
#             return jsonify({"error": res_data.get('message', 'Account number could not be resolved with this bank')}), 400

#     except Exception as e:
#         app.logger.error(f"Paystack custom verification error: {e}")
#         return jsonify({"error": "Server error processing lookup"}), 500


# @app.route('/api/election/<election_id>/results', methods=['GET'])
# def get_election_results(election_id):
#     return jsonify({
#         "election_id": election_id,
#         "status": "active",
#         "results": []
#     }), 200


# @app.route('/api/register', methods=['POST'])
# def register_org_rep():
#     data = request.json

#     if OrgRep.query.filter_by(email=data.get('email')).first():
#         return jsonify({"error": "Email is already registered"}), 400

#     ref_code = generate_reference_code()
#     hashed_pw = generate_password_hash(data.get('password'))

#     new_rep = OrgRep(
#         ref_code=ref_code,
#         full_name=data.get('full_name'),
#         email=data.get('email'),
#         org_name=data.get('org_name'),
#         org_type=data.get('org_type'),
#         position_held=data.get('position_held'),
#         bank_name=data.get('bank_name'),
#         account_number=data.get('account_number'),
#         account_name=data.get('account_name'),
#         phone_number=data.get('phone_number'),
#         password_hash=hashed_pw,
#         is_primary=True
#     )

#     db.session.add(new_rep)
#     db.session.commit()

#     session['rep_id'] = new_rep.id
#     dashboard_url = url_for('dashboard', _external=True)

#     creator_msg = Message(
#         subject=f"Welcome to Clearyx — {new_rep.org_name} Dashboard Created!",
#         sender=app.config['MAIL_USERNAME'],
#         recipients=[new_rep.email]
#     )
#     creator_msg.body = f"""Hello {new_rep.full_name},

# Congratulations! Your organization dashboard for "{new_rep.org_name}" has been successfully created on Clearyx.

# --- YOUR DASHBOARD DETAILS ---
# Organization Reference Code: {ref_code}
# Position Registered: {new_rep.position_held}
# Organization Type: {new_rep.org_type}

# --- VERIFIED SETTLEMENT BANK ACCOUNT ---
# Bank Name: {new_rep.bank_name}
# Account Number: {new_rep.account_number}
# Account Name: {new_rep.account_name}

# --- ACCESS YOUR DASHBOARD ---
# You can access your organizational dashboard anytime at:
# {dashboard_url}

# You can use your Reference Code ({ref_code}) to invite other executives/admins from your organization settings page.

# Thank you for choosing Clearyx!
# The Clearyx Team
# """
#     ok_creator, err_creator = send_email_safe(creator_msg)

#     admin_msg = Message(
#         subject=f"[NEW ORG REGISTRATION] {new_rep.org_name} ({ref_code})",
#         sender=app.config['MAIL_USERNAME'],
#         recipients=[ADMIN_RECEIVER_EMAIL]
#     )
#     admin_msg.body = f"""A new organization dashboard has been created on Clearyx!

# Creator Full Name: {new_rep.full_name}
# Creator Email: {new_rep.email}
# Phone Number: {new_rep.phone_number}
# Position Held: {new_rep.position_held}

# Organization Name: {new_rep.org_name}
# Organization Type: {new_rep.org_type}
# Reference Code: {ref_code}

# Settlement Details:
# Bank: {new_rep.bank_name}
# Account Number: {new_rep.account_number}
# Account Name: {new_rep.account_name}
# """
#     ok_admin, err_admin = send_email_safe(admin_msg)

#     email_ok = ok_creator and ok_admin
#     msg = (
#         "Organization created successfully. Confirmation email sent!"
#         if email_ok
#         else "Organization created, but email could not be sent. Check server logs for EMAIL FAILED details."
#     )

#     return jsonify({
#         "message": msg,
#         "ref_code": ref_code,
#         "redirect": "/dashboard",
#         "email_sent": email_ok,
#         "email_errors": {"creator": err_creator, "admin": err_admin},
#     }), 201


# @app.route('/api/invite-admin', methods=['POST'])
# def invite_admin():
#     rep_id = session.get('rep_id')
#     if not rep_id:
#         return jsonify({"error": "Unauthorized"}), 401

#     current_admin = OrgRep.query.get(rep_id)
#     data = request.json

#     full_name = data.get('full_name')
#     email = data.get('email')
#     phone_number = data.get('phone_number')
#     position_held = data.get('position_held')

#     if not all([full_name, email, phone_number, position_held]):
#         return jsonify({"error": "All fields are required"}), 400

#     if OrgRep.query.filter_by(email=email).first():
#         return jsonify({"error": "An admin with this email already exists"}), 400

#     token = secrets.token_urlsafe(32)

#     invite = AdminInvite(
#         token=token,
#         ref_code=current_admin.ref_code,
#         org_name=current_admin.org_name,
#         org_type=current_admin.org_type,
#         full_name=full_name,
#         email=email,
#         phone_number=phone_number,
#         position_held=position_held,
#         bank_name=current_admin.bank_name,
#         account_number=current_admin.account_number,
#         account_name=current_admin.account_name
#     )

#     db.session.add(invite)
#     db.session.commit()

#     invite_url = url_for('accept_invite', token=token, _external=True)

#     msg = Message(
#         subject=f"Admin Invitation: Access Dashboard for {current_admin.org_name}",
#         sender=app.config['MAIL_USERNAME'],
#         recipients=[email]
#     )
#     msg.body = f"""Hello {full_name},

# You have been invited by {current_admin.full_name} ({current_admin.position_held}) to join as an Admin for {current_admin.org_name} on Clearyx.

# Position Assigned: {position_held}
# Organization Reference Code: {current_admin.ref_code}

# Click the link below to set up your password and access your executive dashboard:
# {invite_url}

# If you did not expect this invite, please ignore this email.
# """
#     ok, err = send_email_safe(msg)

#     if not ok:
#         return jsonify({
#             "message": "Invitation saved, but email failed to send. Share the invite link manually or check server logs.",
#             "email_sent": False,
#             "email_error": err,
#             "invite_url": invite_url,
#         }), 200

#     return jsonify({"message": "Admin invitation sent successfully!", "email_sent": True}), 200




# @app.route('/api/delete-invite/<int:invite_id>', methods=['POST', 'DELETE'])
# def delete_invite(invite_id):
#     """Cancel/delete a pending admin invite (same org only)."""
#     rep_id = session.get('rep_id')
#     if not rep_id:
#         return jsonify({"error": "Unauthorized"}), 401

#     current_admin = OrgRep.query.get(rep_id)
#     if not current_admin:
#         return jsonify({"error": "Unauthorized"}), 401

#     invite = AdminInvite.query.get(invite_id)
#     if not invite:
#         return jsonify({"error": "Invite not found"}), 404

#     if invite.ref_code != current_admin.ref_code:
#         return jsonify({"error": "Unauthorized"}), 403

#     if invite.is_used:
#         return jsonify({"error": "This invite has already been accepted and cannot be deleted."}), 400

#     invitee_email = invite.email
#     invitee_name = invite.full_name
#     org_name = invite.org_name

#     db.session.delete(invite)
#     db.session.commit()

#     # Notify invitee that the invite was cancelled
#     msg = Message(
#         subject=f"Invitation cancelled — {org_name}",
#         sender=app.config['MAIL_USERNAME'],
#         recipients=[invitee_email]
#     )
#     msg.body = f"""Hello {invitee_name},

# The admin invitation you received for {org_name} on Clearyx has been cancelled by an organization administrator.

# If you believe this was a mistake, please contact your organization executives.

# The Clearyx Team
# """
#     ok, err = send_email_safe(msg)

#     return jsonify({
#         "message": "Invitation deleted successfully.",
#         "email_sent": ok,
#         "email_error": err,
#     }), 200




# @app.route('/api/request-account-change', methods=['POST'])
# def request_account_change():
#     rep_id = session.get('rep_id')
#     if not rep_id:
#         return jsonify({"error": "Unauthorized"}), 401

#     requester = OrgRep.query.get(rep_id)

#     existing_request = AccountChangeRequest.query.filter_by(
#         ref_code=requester.ref_code,
#         status='PENDING'
#     ).first()
#     if existing_request:
#         return jsonify({"error": "There is already a pending account change request for your organization."}), 400

#     purpose = request.form.get('purpose_of_change')
#     new_bank = request.form.get('new_bank_name')
#     new_acc_no = request.form.get('new_account_number')
#     new_acc_name = request.form.get('new_account_name')
#     doc_file = request.files.get('document')

#     if not all([purpose, new_bank, new_acc_no, new_acc_name, doc_file]):
#         return jsonify({"error": "All fields including proof document are required."}), 400

#     if not allowed_file(doc_file.filename):
#         return jsonify({"error": "Invalid file format. Upload PNG, JPG, JPEG, or PDF."}), 400

#     filename = secure_filename(f"{requester.ref_code}_{int(datetime.utcnow().timestamp())}_{doc_file.filename}")
#     doc_file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))

#     change_request = AccountChangeRequest(
#         ref_code=requester.ref_code,
#         requested_by_id=requester.id,
#         purpose_of_change=purpose,
#         document_filename=filename,
#         new_bank_name=new_bank,
#         new_account_number=new_acc_no,
#         new_account_name=new_acc_name
#     )
#     db.session.add(change_request)
#     db.session.commit()

#     org_admins = OrgRep.query.filter_by(ref_code=requester.ref_code).all()
#     dashboard_url = url_for('dashboard', _external=True)

#     email_errors = []

#     msg = Message(
#         subject=f"Account Change Request Submitted — {requester.org_name}",
#         sender=app.config['MAIL_USERNAME'],
#         recipients=[requester.email]
#     )
#     msg.body = f"""Hello {requester.full_name},

# Your request to update the bank settlement details for {requester.org_name} has been submitted successfully.

# Requested Settlement Details:
# Bank: {new_bank}
# Account Number: {new_acc_no}
# Account Name: {new_acc_name}

# Reason:
# "{purpose}"

# This request is now pending approval from another executive/admin of your organization.
# """
#     ok, err = send_email_safe(msg)
#     if not ok:
#         email_errors.append({"to": requester.email, "error": err})

#     for admin in org_admins:
#         if admin.id != requester.id:
#             msg = Message(
#                 subject=f"ACTION REQUIRED: Approve Bank Account Update for {requester.org_name}",
#                 sender=app.config['MAIL_USERNAME'],
#                 recipients=[admin.email]
#             )
#             msg.body = f"""Hello {admin.full_name},

# {requester.full_name} ({requester.position_held}) has requested to update the official bank settlement details for {requester.org_name}.

# --- PROPOSED NEW ACCOUNT DETAILS ---
# Bank: {new_bank}
# Account Number: {new_acc_no}
# Account Name: {new_acc_name}

# --- PURPOSE OF CHANGE ---
# "{purpose}"

# --- REQUIRED ACTION ---
# As a co-admin, your approval is required to apply these changes.
# Please log in to your dashboard to review the backing document and accept the changes:

# {dashboard_url}
# """
#             ok, err = send_email_safe(msg)
#             if not ok:
#                 email_errors.append({"to": admin.email, "error": err})

#     if email_errors:
#         return jsonify({
#             "message": "Account change request submitted, but some notification emails failed. Check server logs.",
#             "email_errors": email_errors,
#         }), 201

#     return jsonify({"message": "Account change request submitted! Co-admins have been notified via email."}), 201


# @app.route('/api/approve-account-change/<int:request_id>', methods=['POST'])
# def approve_account_change(request_id):
#     rep_id = session.get('rep_id')
#     if not rep_id:
#         return jsonify({"error": "Unauthorized"}), 401

#     approver = OrgRep.query.get(rep_id)
#     change_req = AccountChangeRequest.query.get_or_404(request_id)

#     if change_req.ref_code != approver.ref_code:
#         return jsonify({"error": "Unauthorized"}), 403

#     if change_req.requested_by_id == approver.id:
#         return jsonify({"error": "You cannot approve your own change request. Another co-admin must accept it."}), 400

#     if change_req.status != 'PENDING':
#         return jsonify({"error": "This request has already been processed."}), 400

#     change_req.status = 'APPROVED'
#     change_req.approved_by_id = approver.id

#     all_org_admins = OrgRep.query.filter_by(ref_code=approver.ref_code).all()
#     for admin in all_org_admins:
#         admin.bank_name = change_req.new_bank_name
#         admin.account_number = change_req.new_account_number
#         admin.account_name = change_req.new_account_name

#     db.session.commit()

#     email_errors = []
#     for admin in all_org_admins:
#         msg = Message(
#             subject=f"APPROVED: Bank Settlement Details Updated — {approver.org_name}",
#             sender=app.config['MAIL_USERNAME'],
#             recipients=[admin.email]
#         )
#         msg.body = f"""Hello {admin.full_name},

# The bank settlement details for {approver.org_name} have been updated following approval by {approver.full_name} ({approver.position_held}).

# --- NEW ACTIVE SETTLEMENT ACCOUNT ---
# Bank Name: {change_req.new_bank_name}
# Account Number: {change_req.new_account_number}
# Account Name: {change_req.new_account_name}

# All future membership dues and payments will now settle into this account.
# """
#         ok, err = send_email_safe(msg)
#         if not ok:
#             email_errors.append({"to": admin.email, "error": err})

#     if email_errors:
#         return jsonify({
#             "message": "Account change approved! Settlement details updated, but some emails failed.",
#             "email_errors": email_errors,
#         }), 200

#     return jsonify({"message": "Account change approved! Settlement details updated for all organization dashboards."}), 200


# @app.route('/accept-invite/<token>', methods=['GET', 'POST'])
# def accept_invite(token):
#     invite = AdminInvite.query.filter_by(token=token, is_used=False).first()
#     if not invite:
#         return render_template('login.html', error="Invalid or expired invitation link.")

#     if request.method == 'POST':
#         password = request.form.get('password')
#         confirm_password = request.form.get('confirm_password')

#         if not password or password != confirm_password:
#             return render_template('accept_invite.html', invite=invite, error="Passwords do not match.")

#         new_admin = OrgRep(
#             ref_code=invite.ref_code,
#             full_name=invite.full_name,
#             email=invite.email,
#             org_name=invite.org_name,
#             org_type=invite.org_type,
#             position_held=invite.position_held,
#             bank_name=invite.bank_name,
#             account_number=invite.account_number,
#             account_name=invite.account_name,
#             phone_number=invite.phone_number,
#             password_hash=generate_password_hash(password),
#             is_primary=False
#         )

#         invite.is_used = True
#         db.session.add(new_admin)
#         db.session.commit()

#         session['rep_id'] = new_admin.id
#         return redirect(url_for('dashboard'))

#     return render_template('accept_invite.html', invite=invite)


# @app.route('/login', methods=['GET', 'POST'])
# def login():
#     if request.method == 'POST':
#         email = request.form.get('email')
#         password = request.form.get('password')

#         rep = OrgRep.query.filter_by(email=email).first()

#         if rep and check_password_hash(rep.password_hash, password):
#             session['rep_id'] = rep.id
#             return redirect(url_for('dashboard'))
#         else:
#             return render_template('login.html', error="Invalid email or password.")

#     return render_template('login.html')


# @app.route('/logout')
# def logout():
#     session.pop('rep_id', None)
#     return redirect(url_for('login'))


# @app.route('/api/test-email', methods=['POST', 'GET'])
# def test_email():
#     """Quick check that Gmail SMTP works. GET ?to=you@email.com"""
#     to = request.args.get('to')
#     if not to and request.is_json:
#         to = (request.json or {}).get('to')
#     to = to or app.config['MAIL_USERNAME']
#     msg = Message(
#         subject="Clearyx test email",
#         sender=app.config['MAIL_USERNAME'],
#         recipients=[to]
#     )
#     msg.body = "If you received this, Flask-Mail + Gmail App Password are working."
#     ok, err = send_email_safe(msg)
#     if ok:
#         return jsonify({"ok": True, "message": f"Test email sent to {to}"}), 200
#     return jsonify({"ok": False, "error": err}), 500




# # ------------------------------------------------------------------
# # DASHBOARD & MEMBER MANAGEMENT ROUTES
# # ------------------------------------------------------------------



# @app.route('/dashboard')
# def dashboard():
#     rep_id = session.get('rep_id') or session.get('admin_id')
#     if not rep_id:
#         return redirect(url_for('login'))

#     rep, co_admins, pending_invites, pending_account_request = get_dashboard_data(rep_id)
#     if not rep:
#         session.pop('rep_id', None)
#         session.pop('admin_id', None)
#         return redirect(url_for('login'))

#     analytics_data = {
#         'weekly': {
#             'labels': ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],
#             'inflow': [120000, 150000, 80000, 220000, 190000, 310000, 250000],
#             'outflow': [30000, 45000, 20000, 60000, 50000, 80000, 40000]
#         },
#         'monthly': {
#             'labels': ['Week 1', 'Week 2', 'Week 3', 'Week 4'],
#             'inflow': [1200000, 1850000, 1400000, 2100000],
#             'outflow': [400000, 350000, 500000, 450000]
#         },
#         'quarterly': {
#             'labels': ['Q1', 'Q2', 'Q3', 'Q4'],
#             'inflow': [5400000, 6200000, 7100000, 8300000],
#             'outflow': [1800000, 2100000, 1900000, 2400000]
#         },
#         'halfYearly': {
#             'labels': ['H1', 'H2'],
#             'inflow': [11600000, 15400000],
#             'outflow': [3900000, 4300000]
#         },
#         'yearly': {
#             'labels': ['2023', '2024', '2025', '2026'],
#             'inflow': [18500000, 24000000, 29500000, 35000000],
#             'outflow': [6200000, 7800000, 8900000, 10200000]
#         }
#     }

#     return render_template(
#         'index_2.html',
#         rep=rep,
#         co_admins=co_admins,
#         pending_invites=pending_invites,
#         pending_account_request=pending_account_request,
#         analytics_data=analytics_data
#     )






# # ------------------------------------------------------------------
# # DASHBOARD & MEMBER MANAGEMENT ROUTES
# # ------------------------------------------------------------------
# @app.route('/admin/members', methods=['GET'])
# def admin_members():
#     rep_id = session.get('rep_id') or session.get('admin_id')
#     if not rep_id:
#         return redirect(url_for('login'))

#     # Fetch representative details
#     rep = OrgRep.query.get(rep_id)
#     if not rep:
#         return redirect(url_for('login'))

#     # Fetch all memberships for this org's ref_code
#     memberships = Membership.query.filter_by(ref_code=rep.ref_code, status='ACTIVE').all()
#     members = [m.member for m in memberships if m.member]

#     # Pass org=rep so template references to org.org_name continue to work
#     return render_template('admin_members.html', members=members, rep=rep, org=rep)
# # ------------------------------------------------------------------
# # MEMBER MANAGEMENT API ENDPOINTS
# # ------------------------------------------------------------------

# # ROUTE 1: API to fetch member details for the edit modal
# @app.route('/api/admin/members/<int:member_id>', methods=['GET'])
# def get_member_details(member_id):
#     rep_id = session.get('rep_id') or session.get('admin_id')
#     if not rep_id:
#         return jsonify({'error': 'Unauthorized'}), 401

#     rep = OrgRep.query.get(rep_id)
#     if not rep:
#         return jsonify({'error': 'Unauthorized'}), 401

#     # Verify the member actually belongs to the admin's organization
#     membership = Membership.query.filter_by(member_id=member_id, ref_code=rep.ref_code).first()
#     if not membership:
#         return jsonify({'error': 'Member not found in your organization'}), 404

#     member = Member.query.get(member_id)
#     if not member:
#         return jsonify({'error': 'Member not found'}), 404

#     return jsonify({
#         'id': member.id,
#         'full_name': member.full_name,
#         'email': member.email,
#         'phone_number': member.phone_number,
#         'local_government': member.local_government,
#         'state_of_origin': member.state_of_origin
#     })


# # ROUTE 2: API to edit member details
# @app.route('/api/admin/members/edit', methods=['POST'])
# def edit_organization_member():
#     rep_id = session.get('rep_id') or session.get('admin_id')
#     if not rep_id:
#         return jsonify({'error': 'Unauthorized'}), 401

#     rep = OrgRep.query.get(rep_id)
#     if not rep:
#         return jsonify({'error': 'Unauthorized'}), 401

#     data = request.get_json() or {}
#     member_id = data.get('member_id')
    
#     # Ensure the member belongs to this admin's organization
#     membership = Membership.query.filter_by(member_id=member_id, ref_code=rep.ref_code).first()
#     if not membership:
#         return jsonify({'error': 'Member not found in your organization'}), 404

#     member = Member.query.get(member_id)
#     if not member:
#         return jsonify({'error': 'Member not found'}), 404

#     # Update member profile fields
#     member.full_name = data.get('full_name', member.full_name)
#     member.email = data.get('email', member.email)
#     member.phone_number = data.get('phone_number', member.phone_number)
#     member.local_government = data.get('local_government', member.local_government)
#     member.state_of_origin = data.get('state_of_origin', member.state_of_origin)

#     try:
#         db.session.commit()
#         return jsonify({'message': 'Member details updated successfully!'})
#     except Exception as e:
#         db.session.rollback()
#         return jsonify({'error': 'Failed to update member details.'}), 500


# # ROUTE 3: API to remove/delete member from organization
# @app.route('/api/admin/members/delete', methods=['POST'])
# def delete_organization_member():
#     rep_id = session.get('rep_id') or session.get('admin_id')
#     if not rep_id:
#         return jsonify({'error': 'Unauthorized'}), 401

#     rep = OrgRep.query.get(rep_id)
#     if not rep:
#         return jsonify({'error': 'Unauthorized'}), 401

#     data = request.get_json() or {}
#     member_id = data.get('member_id')

#     if not member_id:
#         return jsonify({'error': 'Missing member ID'}), 400

#     # Locate the membership association record using member_id and the admin's org ref_code
#     membership = Membership.query.filter_by(member_id=member_id, ref_code=rep.ref_code).first()
#     if not membership:
#         return jsonify({'error': 'Membership record not found in your organization'}), 404

#     try:
#         db.session.delete(membership)
#         db.session.commit()
#         return jsonify({'message': 'Member removed from organization successfully!'})
#     except Exception as e:
#         db.session.rollback()
#         return jsonify({'error': 'Failed to delete member.'}), 500


# # ------------------------------------------------------------------
# # ADMIN DUES & FINES MANAGEMENT
# # ------------------------------------------------------------------

# @app.route('/admin/dues', methods=['GET'])
# def admin_dues():
#     rep_id = session.get('rep_id') or session.get('admin_id')
#     if not rep_id:
#         return redirect(url_for('login'))

#     rep = OrgRep.query.get(rep_id)
#     if not rep:
#         return redirect(url_for('login'))

#     dues = Due.query.filter_by(ref_code=rep.ref_code).order_by(Due.created_at.desc()).all()
#     fines = Fine.query.filter_by(ref_code=rep.ref_code).order_by(Fine.created_at.desc()).all()
    
#     # Active organization members to issue fines to
#     memberships = Membership.query.filter_by(ref_code=rep.ref_code, status='ACTIVE').all()
#     members = [m.member for m in memberships if m.member]

#     # Recent payments for receipt tracking
#     payments = Payment.query.filter_by(ref_code=rep.ref_code).order_by(Payment.paid_at.desc()).all()

#     return render_template(
#         'admin_dues.html', 
#         rep=rep, 
#         dues=dues, 
#         fines=fines, 
#         members=members,
#         payments=payments
#     )




# @app.route('/api/admin/dues/create', methods=['POST'])
# def create_due():
#     rep_id = session.get('rep_id') or session.get('admin_id')
#     if not rep_id:
#         return jsonify({'error': 'Unauthorized'}), 401

#     rep = OrgRep.query.get(rep_id)
#     if not rep:
#         return jsonify({'error': 'Representative not found'}), 404

#     data = request.json or {}

#     title = data.get('title')
#     description = data.get('description')
#     message = data.get('message', '').strip() if isinstance(data.get('message'), str) else None
#     amount = data.get('amount')

#     if not title or not description or amount is None:
#         return jsonify({'error': 'Title, description, and amount are required.'}), 400

#     try:
#         amount_val = float(amount)
#         if amount_val < 0:
#             return jsonify({'error': 'Amount must be a non-negative number.'}), 400
#     except (ValueError, TypeError):
#         return jsonify({'error': 'Invalid amount value.'}), 400

#     try:
#         new_due = Due(
#             ref_code=rep.ref_code,
#             title=title,
#             description=description,
#             message=message if message else None,
#             amount=amount_val
#         )
#         db.session.add(new_due)
#         db.session.commit()
#         return jsonify({'message': 'Due created successfully!'}), 201

#     except Exception as e:
#         db.session.rollback()
#         app.logger.error(f"Error creating due: {e}")
#         return jsonify({'error': 'Failed to create due due to a server error.'}), 500




# @app.route('/api/admin/dues/edit/<int:due_id>', methods=['POST'])
# def edit_due(due_id):
#     rep_id = session.get('rep_id') or session.get('admin_id')
#     if not rep_id:
#         return jsonify({'error': 'Unauthorized'}), 401

#     rep = OrgRep.query.get(rep_id)
#     due = Due.query.filter_by(id=due_id, ref_code=rep.ref_code).first()
#     if not due:
#         return jsonify({'error': 'Due record not found'}), 404

#     data = request.json or {}
#     due.title = data.get('title', due.title)
#     due.description = data.get('description', due.description)
#     due.message = data.get('message', due.message)
#     due.amount = float(data.get('amount', due.amount))

#     db.session.commit()
#     return jsonify({'message': 'Due updated successfully!'})


# @app.route('/api/admin/dues/delete/<int:due_id>', methods=['POST'])
# def delete_due(due_id):
#     rep_id = session.get('rep_id') or session.get('admin_id')
#     if not rep_id:
#         return jsonify({'error': 'Unauthorized'}), 401

#     rep = OrgRep.query.get(rep_id)
#     due = Due.query.filter_by(id=due_id, ref_code=rep.ref_code).first()
#     if not due:
#         return jsonify({'error': 'Due record not found'}), 404

#     db.session.delete(due)
#     db.session.commit()
#     return jsonify({'message': 'Due deleted successfully!'})


# @app.route('/api/admin/fines/issue', methods=['POST'])
# def issue_fines():
#     """Issue a fine to one or multiple selected members."""
#     rep_id = session.get('rep_id') or session.get('admin_id')
#     if not rep_id:
#         return jsonify({'error': 'Unauthorized'}), 401

#     rep = OrgRep.query.get(rep_id)
#     data = request.json or {}

#     member_ids = data.get('member_ids', []) # List of member IDs
#     title = data.get('title')
#     reason = data.get('reason')
#     amount = data.get('amount')

#     if not member_ids or not title or not reason or not amount:
#         return jsonify({'error': 'Please select members and fill all fine details.'}), 400

#     created_fines = []
#     for m_id in member_ids:
#         fine = Fine(
#             ref_code=rep.ref_code,
#             member_id=m_id,
#             title=title,
#             reason=reason,
#             amount=float(amount)
#         )
#         db.session.add(fine)
#         created_fines.append(fine)

#     db.session.commit()
#     return jsonify({'message': f'Fine issued to {len(created_fines)} member(s) successfully!'}), 201


# @app.route('/api/admin/verify-receipt/<receipt_id>', methods=['GET'])
# def verify_receipt(receipt_id):
#     """Endpoint for admins to track/verify receipt authenticity."""
#     rep_id = session.get('rep_id') or session.get('admin_id')
#     if not rep_id:
#         return jsonify({'error': 'Unauthorized'}), 401

#     rep = OrgRep.query.get(rep_id)
#     payment = Payment.query.filter_by(receipt_id=receipt_id.strip().upper(), ref_code=rep.ref_code).first()

#     if not payment:
#         return jsonify({'valid': False, 'message': 'Invalid or unverified receipt ID for your organization.'}), 404

#     item_name = payment.due.title if payment.due else payment.fine.title
    
#     return jsonify({
#         'valid': True,
#         'receipt_id': payment.receipt_id,
#         'member_name': payment.member.full_name,
#         'member_email': payment.member.email,
#         'item_paid': item_name,
#         'amount': payment.amount_paid,
#         'service_fee': payment.service_fee,
#         'total': payment.total_amount,
#         'paid_at': payment.paid_at.strftime('%Y-%m-%d %H:%M:%S'),
#         'paystack_ref': payment.paystack_ref
#     })



# # ------------------------------------------------------------------
# # MEMBER DUES & PAYMENTS
# # ------------------------------------------------------------------



# @app.route('/members/pay-dues/<ref_code>')
# def member_pay_dues(ref_code):
#     member_id = session.get('member_id')
#     if not member_id:
#         flash("Please log in to access this page.", "warning")
#         return redirect(url_for('member_login'))

#     member = Member.query.get_or_404(member_id)
#     org_admin = OrgRep.query.filter_by(ref_code=ref_code).first_or_404()

#     # Get active organization dues
#     dues = Due.query.filter_by(ref_code=ref_code).order_by(Due.created_at.desc()).all()

#     # Get unpaid fines specific to this member
#     fines = Fine.query.filter_by(
#         ref_code=ref_code, 
#         member_id=member.id, 
#         status='UNPAID'
#     ).order_by(Fine.created_at.desc()).all()

#     # Get set of paid due IDs for fast lookups
#     paid_payments = Payment.query.with_entities(Payment.due_id).filter(
#         Payment.member_id == member.id,
#         Payment.ref_code == ref_code,
#         Payment.due_id.isnot(None),
#         Payment.status == 'SUCCESS'  # Only count completed payments
#     ).all()
    
#     paid_due_ids = {p.due_id for p in paid_payments}

#     # Calculate financial metrics cleanly (casting Decimal to float)
#     total_paid = sum(float(due.amount) for due in dues if due.id in paid_due_ids)
#     unpaid_dues_sum = sum(float(due.amount) for due in dues if due.id not in paid_due_ids)
#     unpaid_fines_sum = sum(float(fine.amount) for fine in fines) if fines else 0.0

#     total_owed = unpaid_dues_sum + unpaid_fines_sum

#     return render_template(
#         'pay_dues.html', 
#         org=org_admin, 
#         member=member, 
#         dues=dues, 
#         fines=fines, 
#         paid_due_ids=paid_due_ids,
#         total_paid=total_paid,
#         total_owed=total_owed
#     )


# @app.route('/api/payments/verify', methods=['POST'])
# def verify_payment():
#     """Verify Paystack transaction, process splitting, generate unique receipt, and send emails."""
#     member_id = session.get('member_id')
#     if not member_id:
#         return jsonify({'error': 'Unauthorized'}), 401

#     member = Member.query.get(member_id)
#     data = request.json or {}
#     paystack_ref = data.get('reference')
#     due_id = data.get('due_id')
#     fine_id = data.get('fine_id')

#     if not paystack_ref:
#         return jsonify({'error': 'Missing Paystack reference'}), 400

#     # Verify transaction with Paystack API
#     verify_url = f"https://api.paystack.co/transaction/verify/{paystack_ref}"
#     res = requests.get(verify_url, headers=PAYSTACK_HEADERS)
#     res_data = res.json()

#     if not (res.status_code == 200 and res_data.get('data', {}).get('status') == 'success'):
#         return jsonify({'error': 'Payment verification failed'}), 400

#     paystack_amount = res_data['data']['amount'] / 100 # In Naira

#     # Determine item paid
#     due = Due.query.get(due_id) if due_id else None
#     fine = Fine.query.get(fine_id) if fine_id else None

#     if not due and not fine:
#         return jsonify({'error': 'Invalid payment item'}), 400

#     item = due or fine
#     ref_code = item.ref_code
#     org_admin = OrgRep.query.filter_by(ref_code=ref_code).first()

#     # Unique Receipt ID Generation (e.g. CLX-REC-F8A3B2)
#     unique_receipt_id = f"CLX-REC-{secrets.token_hex(4).upper()}"

#     # Record Payment
#     payment = Payment(
#         receipt_id=unique_receipt_id,
#         paystack_ref=paystack_ref,
#         ref_code=ref_code,
#         member_id=member.id,
#         due_id=due.id if due else None,
#         fine_id=fine.id if fine else None,
#         amount_paid=item.amount,
#         service_fee=300.0,
#         total_amount=paystack_amount,
#         status='SUCCESS'
#     )

#     if fine:
#         fine.status = 'PAID'

#     db.session.add(payment)
#     db.session.commit()

#     # Send Receipt Email to Member
#     member_email_msg = Message(
#         subject=f"Receipt [{unique_receipt_id}] — Payment Successful to {org_admin.org_name}",
#         sender=app.config['MAIL_USERNAME'],
#         recipients=[member.email]
#     )
#     member_email_msg.body = f"""Hello {member.full_name},

# Thank you for your payment. Here is your official payment receipt:

# --------------------------------------------------
# RECEIPT ID: {unique_receipt_id}
# Organization: {org_admin.org_name}
# Item: {item.title}
# Amount Paid: ₦{item.amount:,.2f}
# Service Fee: ₦300.00
# Total Paid: ₦{paystack_amount:,.2f}
# Date: {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')}
# Paystack Ref: {paystack_ref}
# --------------------------------------------------

# Keep this Unique Receipt ID for your records. The organization admin can verify its authenticity anytime using this ID.

# Best regards,
# Clearyx Team
# """
#     send_email_safe(member_email_msg)

#     # Send Receipt Notification Email to Org Admins
#     for admin in OrgRep.query.filter_by(ref_code=ref_code).all():
#         admin_email_msg = Message(
#             subject=f"[NEW PAYMENT RECEIPT] {member.full_name} paid {item.title}",
#             sender=app.config['MAIL_USERNAME'],
#             recipients=[admin.email]
#         )
#         admin_email_msg.body = f"""Hello {admin.full_name},

# A member has completed a payment to your organization.

# --------------------------------------------------
# RECEIPT ID: {unique_receipt_id}
# Member Name: {member.full_name}
# Member Email: {member.email}
# Item: {item.title}
# Base Amount Received: ₦{item.amount:,.2f}
# Payment Status: VERIFIED & SETTLED
# --------------------------------------------------

# You can verify this receipt in your Clearyx Admin Dashboard using Receipt ID: {unique_receipt_id}.
# """
#         send_email_safe(admin_email_msg)

#     return jsonify({
#         'message': 'Payment successful and receipt generated!',
#         'receipt_id': unique_receipt_id
#     }), 200





# # -------------------------------------------------------------
# # CONTACT / SUPPORT ROUTES
# # -------------------------------------------------------------
# @app.route('/members/contact-admin', methods=['GET'])
# def contact_admin_page():
#     member_id = session.get('member_id')
#     if not member_id:
#         return redirect(url_for('member_login'))

#     member = Member.query.get(member_id)
#     if not member:
#         session.pop('member_id', None)
#         return redirect(url_for('member_login'))

#     membership = Membership.query.filter_by(
#         member_id=member.id,
#         status='ACTIVE'
#     ).first()
#     org_name = membership.org_name if membership else 'Organisation'

#     # Member's previous messages (newest first)
#     messages = (
#         SupportMessage.query
#         .filter_by(member_id=member.id)
#         .order_by(SupportMessage.created_at.desc())
#         .all()
#     )

#     return render_template(
#         'contact_admin.html',
#         org_name=org_name,
#         messages=messages
#     )

# @app.route('/api/members/contact-admin', methods=['POST'])
# def send_admin_message():
#     data = request.get_json() or {}
#     member_id = session.get('member_id')
#     if not member_id:
#         return jsonify({'error': 'Unauthorized'}), 401
#     member = Member.query.get(member_id)

#     membership = Membership.query.filter_by(member_id=member.id, status='ACTIVE').first()
#     if not membership:
#         return jsonify({"success": False, "message": "No active organisation membership"}), 400

#     subject = (data.get('subject') or '').strip()
#     message = (data.get('message') or '').strip()
#     if not subject or not message:
#         return jsonify({"success": False, "message": "Subject and message are required"}), 400

#     new_msg = SupportMessage(
#         ref_code=membership.ref_code,
#         member_id=member.id,
#         member_name=member.full_name,
#         member_email=member.email,
#         subject=subject,
#         message=message,
#         status='PENDING'
#     )
#     db.session.add(new_msg)
#     db.session.commit()

#     # Notify all OrgReps for this organisation
#     admin_emails = [
#         r.email for r in OrgRep.query.filter_by(ref_code=membership.ref_code).all()
#     ]
#     if admin_emails:
#         msg = Message(
#             subject=f"New Member Issue: {subject} [{membership.org_name}]",
#             recipients=admin_emails,
#             body=(
#                 f"Member {member.full_name} ({member.email}) submitted an issue:\n\n"
#                 f"{message}"
#             )
#         )
#         mail.send(msg)

#     return jsonify({"success": True, "message": "Message sent successfully"}), 200





# @app.route('/admin/messages', methods=['GET'])
# def admin_messages_page():
#     rep_id = session.get('rep_id')  # adjust to your session key
#     if not rep_id:
#         return redirect(url_for('admin_login'))

#     rep = OrgRep.query.get(rep_id)
#     if not rep:
#         session.pop('rep_id', None)
#         return redirect(url_for('admin_login'))

#     messages = (
#         SupportMessage.query
#         .filter_by(ref_code=rep.ref_code)
#         .order_by(SupportMessage.created_at.desc())
#         .all()
#     )

#     pending_count = sum(1 for m in messages if m.status == 'PENDING')

#     return render_template(
#         'admin_messages.html',
#         rep=rep,
#         messages=messages,
#         pending_count=pending_count
#     )




# @app.route('/api/admin/messages/reply', methods=['POST'])
# def reply_to_member():
#     data = request.get_json() or {}
#     msg_id = data.get('message_id')
#     recipient_email = data.get('email')
#     response_text = (data.get('response') or '').strip()

#     if not msg_id or not recipient_email or not response_text:
#         return jsonify({"success": False, "message": "Missing required fields"}), 400

#     msg_obj = SupportMessage.query.get(msg_id)
#     if not msg_obj:
#         return jsonify({"success": False, "message": "Message not found"}), 404

#     msg_obj.status = 'RESOLVED'
#     msg_obj.resolved_at = datetime.utcnow()
#     db.session.commit()

#     # Look up org name for the signature
#     org_rep = OrgRep.query.filter_by(ref_code=msg_obj.ref_code).first()
#     org_name = org_rep.org_name if org_rep else 'Organisation'

#     email_msg = Message(
#         subject=f"Response to your inquiry regarding {msg_obj.subject}",
#         recipients=[recipient_email],
#         body=(
#             f"Hello,\n\n"
#             f"An administrator from your organisation has responded to your issue:\n\n"
#             f"\"{response_text}\"\n\n"
#             f"Best regards,\n"
#             f"{org_name} Admin Team"
#         )
#     )
#     mail.send(email_msg)

#     return jsonify({"success": True, "message": "Response sent"}), 200







# # -------------------------------------------------------------
# # FORGOT / RESET PASSWORD
# # -------------------------------------------------------------

# def _create_reset_token(user_type, user_id, email, hours=1):
#     # Invalidate any existing unused tokens for this user
#     PasswordResetToken.query.filter_by(
#         user_type=user_type,
#         user_id=user_id,
#         is_used=False
#     ).update({'is_used': True})
#     db.session.commit()

#     token = secrets.token_urlsafe(32)
#     prt = PasswordResetToken(
#         token=token,
#         user_type=user_type,
#         user_id=user_id,
#         email=email,
#         expires_at=datetime.utcnow() + timedelta(hours=hours),
#         is_used=False
#     )
#     db.session.add(prt)
#     db.session.commit()
#     return token


# @app.route('/forgot-password', methods=['GET'])
# def forgot_password_page():
#     """Shared page: user chooses Member or Admin and enters email."""
#     return render_template('forgot_password.html')


# @app.route('/api/forgot-password', methods=['POST'])
# def api_forgot_password():
#     data = request.get_json() or {}
#     email = (data.get('email') or '').strip().lower()
#     user_type = (data.get('user_type') or '').strip().lower()  # 'member' | 'admin'

#     if not email or user_type not in ('member', 'admin'):
#         return jsonify({"success": False, "message": "Email and account type are required."}), 400

#     # Always return a generic success message (don't leak whether email exists)
#     generic_ok = {
#         "success": True,
#         "message": "If an account exists with that email, a reset link has been sent."
#     }

#     if user_type == 'member':
#         user = Member.query.filter_by(email=email).first()
#         if not user:
#             return jsonify(generic_ok), 200
#         token = _create_reset_token('member', user.id, email)
#         reset_url = url_for('reset_password_page', token=token, _external=True)
#         name = user.full_name
#     else:
#         user = OrgRep.query.filter_by(email=email).first()
#         if not user:
#             return jsonify(generic_ok), 200
#         token = _create_reset_token('admin', user.id, email)
#         reset_url = url_for('reset_password_page', token=token, _external=True)
#         name = user.full_name

#     msg = Message(
#         subject="Clearyx — Password Reset",
#         sender=app.config['MAIL_USERNAME'],
#         recipients=[email]
#     )
#     msg.body = f"""Hello {name},

# You requested a password reset for your Clearyx {'member' if user_type == 'member' else 'admin'} account.

# Click the link below to set a new password (valid for 1 hour):
# {reset_url}

# If you did not request this, ignore this email. Your password will not change.

# The Clearyx Team
# """
#     ok, err = send_email_safe(msg)
#     if not ok:
#         app.logger.error(f"Password reset email failed: {err}")
#         # Still return generic success to the client

#     return jsonify(generic_ok), 200


# @app.route('/reset-password/<token>', methods=['GET'])
# def reset_password_page(token):
#     prt = PasswordResetToken.query.filter_by(token=token, is_used=False).first()
#     if not prt or prt.expires_at < datetime.utcnow():
#         return render_template(
#             'reset_password.html',
#             valid=False,
#             error="This reset link is invalid or has expired. Please request a new one."
#         )
#     return render_template(
#         'reset_password.html',
#         valid=True,
#         token=token,
#         email=prt.email,
#         user_type=prt.user_type
#     )


# @app.route('/api/reset-password', methods=['POST'])
# def api_reset_password():
#     data = request.get_json() or {}
#     token = (data.get('token') or '').strip()
#     password = data.get('password') or ''
#     confirm = data.get('confirm_password') or ''

#     if not token or not password or not confirm:
#         return jsonify({"success": False, "message": "All fields are required."}), 400

#     if password != confirm:
#         return jsonify({"success": False, "message": "Passwords do not match."}), 400

#     if len(password) < 6:
#         return jsonify({"success": False, "message": "Password must be at least 6 characters."}), 400

#     prt = PasswordResetToken.query.filter_by(token=token, is_used=False).first()
#     if not prt or prt.expires_at < datetime.utcnow():
#         return jsonify({"success": False, "message": "Invalid or expired reset link."}), 400

#     if prt.user_type == 'member':
#         user = Member.query.get(prt.user_id)
#         login_url = url_for('member_login', _external=True)
#     else:
#         user = OrgRep.query.get(prt.user_id)
#         login_url = url_for('home', _external=True)  # or your admin login route

#     if not user:
#         return jsonify({"success": False, "message": "Account not found."}), 404

#     user.password_hash = generate_password_hash(password)
#     prt.is_used = True
#     db.session.commit()

#     # Notify user
#     msg = Message(
#         subject="Clearyx — Password changed",
#         sender=app.config['MAIL_USERNAME'],
#         recipients=[user.email]
#     )
#     msg.body = f"""Hello {user.full_name},

# Your Clearyx password was changed successfully.

# If you did not make this change, contact support immediately.

# Sign in: {login_url}

# The Clearyx Team
# """
#     send_email_safe(msg)

#     return jsonify({
#         "success": True,
#         "message": "Password updated successfully. You can now log in.",
#         "redirect": '/members/login' if prt.user_type == 'member' else '/'
#     }), 200


# @app.route('/api/admin/transfer-primary', methods=['POST'])
# def transfer_primary():
#     rep_id = session.get('rep_id')
#     if not rep_id:
#         return jsonify({"error": "Unauthorized"}), 401

#     current = OrgRep.query.get(rep_id)
#     if not current:
#         return jsonify({"error": "Unauthorized"}), 401

#     if not current.is_primary:
#         return jsonify({"error": "Only the primary admin can transfer ownership"}), 403

#     data = request.get_json() or {}
#     target_id = data.get('admin_id')
#     if not target_id:
#         return jsonify({"error": "admin_id is required"}), 400

#     target = OrgRep.query.get(target_id)
#     if not target or target.ref_code != current.ref_code:
#         return jsonify({"error": "Target admin not found in this organisation"}), 404

#     if target.id == current.id:
#         return jsonify({"error": "You are already the primary admin"}), 400

#     current.is_primary = False
#     target.is_primary = True
#     db.session.commit()

#     for admin, note in (
#         (current, "You have stepped down as primary admin"),
#         (target, "You are now the primary admin"),
#     ):
#         msg = Message(
#             subject=f"Primary admin updated — {current.org_name}",
#             sender=app.config['MAIL_USERNAME'],
#             recipients=[admin.email]
#         )
#         msg.body = f"""Hello {admin.full_name},

# {note} for {current.org_name} on Clearyx.

# New primary: {target.full_name}
# Organisation Reference Code: {current.ref_code}

# The Clearyx Team
# """
#         send_email_safe(msg)

#     return jsonify({
#         "message": f"Primary admin role transferred to {target.full_name}.",
#         "new_primary_id": target.id,
#         "new_primary_name": target.full_name
#     }), 200




# @app.route('/terms')
# def terms_page():
#     return render_template('terms.html')

# @app.route('/privacy')
# def privacy_page():
#     return render_template('privacy.html')


# # -------------------------------------------------------------
# # MEMBER ROUTES
# # -------------------------------------------------------------
# @app.route('/members')
# def members_home():
#     if session.get('member_id'):
#         return redirect(url_for('member_dashboard'))
#     return render_template('member_login.html')


# @app.route('/members/signup', methods=['GET', 'POST'])
# def member_signup():
#     if session.get('member_id'):
#         return redirect(url_for('member_dashboard'))

#     if request.method == 'GET':
#         return render_template('member_signup.html')

#     full_name = (request.form.get('full_name') or '').strip()
#     email = (request.form.get('email') or '').strip().lower()
#     phone_number = (request.form.get('phone_number') or '').strip()
#     local_government = (request.form.get('local_government') or '').strip()
#     state_of_origin = (request.form.get('state_of_origin') or '').strip()
#     residential_address = (request.form.get('residential_address') or '').strip()
#     password = request.form.get('password') or ''
#     confirm_password = request.form.get('confirm_password') or ''
#     picture = request.files.get('picture')

#     if not all([full_name, email, phone_number, local_government, state_of_origin,
#                 residential_address, password, confirm_password, picture and picture.filename]):
#         return render_template('member_signup.html', error="All fields are required, including your photo.")

#     if password != confirm_password:
#         return render_template('member_signup.html', error="Passwords do not match.")

#     if len(password) < 6:
#         return render_template('member_signup.html', error="Password must be at least 6 characters.")

#     if not allowed_image(picture.filename):
#         return render_template('member_signup.html', error="Photo must be PNG, JPG, or JPEG only.")

#     if Member.query.filter_by(email=email).first():
#         return render_template('member_signup.html', error="Email is already registered.")

#     if Member.query.filter_by(phone_number=phone_number).first():
#         return render_template('member_signup.html', error="Phone number is already registered.")

#     filename = secure_filename(f"member_{secrets.token_hex(6)}_{picture.filename}")
#     picture.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))

#     member = Member(
#         full_name=full_name,
#         email=email,
#         phone_number=phone_number,
#         local_government=local_government,
#         state_of_origin=state_of_origin,
#         residential_address=residential_address,
#         picture_filename=filename,
#         password_hash=generate_password_hash(password),
#     )
#     db.session.add(member)
#     db.session.commit()

#     session['member_id'] = member.id
#     dashboard_url = url_for('member_dashboard', _external=True)

#     msg = Message(
#         subject="Welcome to Clearyx Members",
#         sender=app.config['MAIL_USERNAME'],
#         recipients=[email]
#     )
#     msg.body = f"""Hello {full_name},

# Your Clearyx member account has been created successfully.

# --- YOUR DETAILS ---
# Email: {email}
# Phone: {phone_number}
# Local Government: {local_government}
# State of Origin: {state_of_origin}

# --- ACCESS YOUR DASHBOARD ---
# {dashboard_url}

# You can log in with your email or phone number and password.
# Browse organizations and join them using an organization reference code.

# Thank you for joining Clearyx!
# The Clearyx Team
# """
#     send_email_safe(msg)

#     admin_msg = Message(
#         subject=f"[NEW MEMBER] {full_name}",
#         sender=app.config['MAIL_USERNAME'],
#         recipients=[ADMIN_RECEIVER_EMAIL]
#     )
#     admin_msg.body = f"""New member signup on Clearyx.

# Name: {full_name}
# Email: {email}
# Phone: {phone_number}
# LGA: {local_government}
# State: {state_of_origin}
# Address: {residential_address}
# """
#     send_email_safe(admin_msg)

#     return redirect(url_for('member_dashboard'))


# @app.route('/members/login', methods=['GET', 'POST'])
# def member_login():
#     if session.get('member_id'):
#         return redirect(url_for('member_dashboard'))

#     if request.method == 'GET':
#         return render_template('member_login.html')

#     identifier = (request.form.get('identifier') or '').strip()
#     password = request.form.get('password') or ''

#     if not identifier or not password:
#         return render_template('member_login.html', error="Enter email or phone, and password.")

#     member = Member.query.filter(
#         (Member.email == identifier.lower()) | (Member.phone_number == identifier)
#     ).first()

#     if not member or not check_password_hash(member.password_hash, password):
#         return render_template('member_login.html', error="Invalid email/phone or password.")

#     session['member_id'] = member.id

#     msg = Message(
#         subject="Clearyx Members — Login notification",
#         sender=app.config['MAIL_USERNAME'],
#         recipients=[member.email]
#     )
#     msg.body = f"""Hello {member.full_name},

# You just signed in to your Clearyx member dashboard.

# If this was not you, please reset your password or contact support immediately.

# Dashboard: {url_for('member_dashboard', _external=True)}

# The Clearyx Team
# """
#     send_email_safe(msg)

#     return redirect(url_for('member_dashboard'))


# @app.route('/members/logout')
# def member_logout():
#     session.pop('member_id', None)
#     return redirect(url_for('member_login'))


# @app.route('/members/dashboard')
# def member_dashboard():
#     member_id = session.get('member_id')
#     if not member_id:
#         return redirect(url_for('member_login'))

#     member = Member.query.get(member_id)
#     if not member:
#         session.pop('member_id', None)
#         return redirect(url_for('member_login'))

#     orgs_raw = db.session.query(
#         OrgRep.ref_code,
#         OrgRep.org_name,
#         OrgRep.org_type,
#         OrgRep.bank_name,
#         OrgRep.account_number,
#         OrgRep.account_name,
#     ).group_by(
#         OrgRep.ref_code,
#         OrgRep.org_name,
#         OrgRep.org_type,
#         OrgRep.bank_name,
#         OrgRep.account_number,
#         OrgRep.account_name,
#     ).all()

#     memberships = Membership.query.filter_by(member_id=member.id, status='ACTIVE').all()
#     joined_codes = {m.ref_code for m in memberships}

#     organizations = []
#     for o in orgs_raw:
#         admin_count = OrgRep.query.filter_by(ref_code=o.ref_code).count()
#         member_count = Membership.query.filter_by(ref_code=o.ref_code, status='ACTIVE').count()
#         organizations.append({
#             'ref_code': o.ref_code,
#             'org_name': o.org_name,
#             'org_type': o.org_type,
#             'bank_name': o.bank_name,
#             'account_number': o.account_number,
#             'account_name': o.account_name,
#             'admin_count': admin_count,
#             'member_count': member_count,
#             'joined': o.ref_code in joined_codes,
#         })

#     return render_template(
#         'member_dashboard.html',
#         member=member,
#         organizations=organizations,
#         memberships=memberships,
#     )


# @app.route('/api/members/join-org', methods=['POST'])
# def member_join_org():
#     member_id = session.get('member_id')
#     if not member_id:
#         return jsonify({"error": "Unauthorized. Please log in."}), 401

#     member = Member.query.get(member_id)
#     if not member:
#         return jsonify({"error": "Unauthorized"}), 401

#     data = request.json or {}
#     ref_code = (data.get('ref_code') or '').strip().upper()

#     if not ref_code:
#         return jsonify({"error": "Organization reference code is required."}), 400

#     org_admin = OrgRep.query.filter_by(ref_code=ref_code).first()
#     if not org_admin:
#         return jsonify({"error": "No organization found with that reference code."}), 404

#     existing = Membership.query.filter_by(member_id=member.id, ref_code=ref_code).first()
#     if existing:
#         return jsonify({"error": "You are already a member of this organization."}), 400

#     membership = Membership(
#         member_id=member.id,
#         ref_code=ref_code,
#         org_name=org_admin.org_name,
#         org_type=org_admin.org_type,
#         status='ACTIVE',
#     )
#     db.session.add(membership)
#     db.session.commit()

#     dashboard_url = url_for('member_dashboard', _external=True)

#     msg = Message(
#         subject=f"Joined {org_admin.org_name} on Clearyx",
#         sender=app.config['MAIL_USERNAME'],
#         recipients=[member.email]
#     )
#     msg.body = f"""Hello {member.full_name},

# You have successfully joined the organization:

# Organization: {org_admin.org_name}
# Type: {org_admin.org_type}
# Reference Code: {ref_code}

# Settlement account (for dues):
# Bank: {org_admin.bank_name}
# Account Number: {org_admin.account_number}
# Account Name: {org_admin.account_name}

# Dashboard: {dashboard_url}

# The Clearyx Team
# """
#     ok_m, err_m = send_email_safe(msg)

#     email_errors = []
#     if not ok_m:
#         email_errors.append({"to": member.email, "error": err_m})

#     for admin in OrgRep.query.filter_by(ref_code=ref_code).all():
#         a_msg = Message(
#             subject=f"New member joined {org_admin.org_name}",
#             sender=app.config['MAIL_USERNAME'],
#             recipients=[admin.email]
#         )
#         a_msg.body = f"""Hello {admin.full_name},

# A new member has joined {org_admin.org_name} on Clearyx.

# Member: {member.full_name}
# Email: {member.email}
# Phone: {member.phone_number}
# LGA: {member.local_government}
# State: {member.state_of_origin}

# Reference Code: {ref_code}

# The Clearyx Team
# """
#         ok, err = send_email_safe(a_msg)
#         if not ok:
#             email_errors.append({"to": admin.email, "error": err})

#     return jsonify({
#         "message": f"Successfully joined {org_admin.org_name}!",
#         "org_name": org_admin.org_name,
#         "ref_code": ref_code,
#         "email_errors": email_errors or None,
#     }), 201



# @app.route('/members/pay-dues')
# def pay_dues():
#     member_id = session.get('member_id')
#     if not member_id:
#         flash("Please log in to access this page.", "warning")
#         return redirect(url_for('member_login'))

#     org_id = request.args.get('org_id')
#     if not org_id:
#         flash("Organization ID is required.", "error")
#         return redirect(url_for('member_dashboard'))

#     org = OrgRep.query.get(org_id)
#     if not org:
#         flash("Organization not found.", "error")
#         return redirect(url_for('member_dashboard'))

#     member = Member.query.get_or_404(member_id)

#     dues = Due.query.filter_by(ref_code=org.ref_code).order_by(Due.created_at.desc()).all()

#     fines = Fine.query.filter_by(
#         ref_code=org.ref_code, 
#         member_id=member.id, 
#         status='UNPAID'
#     ).order_by(Fine.created_at.desc()).all()

#     paid_payments = Payment.query.with_entities(Payment.due_id).filter(
#         Payment.member_id == member.id,
#         Payment.ref_code == org.ref_code,
#         Payment.due_id.isnot(None),
#         Payment.status == 'SUCCESS'
#     ).all()
    
#     paid_due_ids = {p.due_id for p in paid_payments}

#     return render_template(
#         'pay_dues.html', 
#         org=org, 
#         member=member,
#         dues=dues, 
#         fines=fines, 
#         paid_due_ids=paid_due_ids
#     )



















# # -------------------------------------------------------------
# # SUPER ADMIN (PLATFORM OWNER)
# # -------------------------------------------------------------

# def require_super_admin():
#     """Return SuperAdmin or None; clears bad session."""
#     sid = session.get('super_admin_id')
#     if not sid:
#         return None
#     admin = SuperAdmin.query.get(sid)
#     if not admin:
#         session.pop('super_admin_id', None)
#         return None
#     return admin


# @app.route('/super/signup', methods=['GET', 'POST'])
# def super_signup():
#     """
#     First-time platform owner setup.
#     Only allowed when NO SuperAdmin exists yet (sole owner lock).
#     """
#     if SuperAdmin.query.first():
#         flash("Super admin already exists. Please log in.", "warning")
#         return redirect(url_for('super_login'))

#     if request.method == 'GET':
#         return render_template('super_signup.html')

#     full_name = (request.form.get('full_name') or '').strip()
#     email = (request.form.get('email') or '').strip().lower()
#     password = request.form.get('password') or ''
#     confirm = request.form.get('confirm_password') or ''
#     setup_key = (request.form.get('setup_key') or '').strip()

#     # Optional: set SUPER_SETUP_KEY in env to lock first signup
#     expected_key = os.environ.get('SUPER_SETUP_KEY', 'clearyx-owner-2026')
#     if setup_key != expected_key:
#         return render_template('super_signup.html', error="Invalid setup key.")

#     if not all([full_name, email, password, confirm]):
#         return render_template('super_signup.html', error="All fields are required.")

#     if password != confirm:
#         return render_template('super_signup.html', error="Passwords do not match.")

#     if len(password) < 8:
#         return render_template('super_signup.html', error="Password must be at least 8 characters.")

#     if SuperAdmin.query.filter_by(email=email).first():
#         return render_template('super_signup.html', error="Email already registered.")

#     admin = SuperAdmin(
#         full_name=full_name,
#         email=email,
#         password_hash=generate_password_hash(password),
#     )
#     db.session.add(admin)
#     db.session.commit()

#     session['super_admin_id'] = admin.id
#     flash("Platform owner account created.", "success")
#     return redirect(url_for('super_dashboard'))


# @app.route('/super/login', methods=['GET', 'POST'])
# def super_login():
#     if session.get('super_admin_id'):
#         return redirect(url_for('super_dashboard'))

#     if request.method == 'GET':
#         return render_template('super_login.html')

#     email = (request.form.get('email') or '').strip().lower()
#     password = request.form.get('password') or ''

#     if not email or not password:
#         return render_template('super_login.html', error="Email and password required.")

#     admin = SuperAdmin.query.filter_by(email=email).first()
#     if not admin or not check_password_hash(admin.password_hash, password):
#         return render_template('super_login.html', error="Invalid email or password.")

#     admin.last_login = datetime.utcnow()
#     db.session.commit()
#     session['super_admin_id'] = admin.id
#     return redirect(url_for('super_dashboard'))


# @app.route('/super/logout')
# def super_logout():
#     session.pop('super_admin_id', None)
#     return redirect(url_for('super_login'))


# @app.route('/super/dashboard')
# def super_dashboard():
#     admin = require_super_admin()
#     if not admin:
#         return redirect(url_for('super_login'))

#     # Platform-wide stats
#     total_orgs = db.session.query(OrgRep.ref_code).distinct().count()
#     total_admins = OrgRep.query.count()
#     total_members = Member.query.count()
#     total_memberships = Membership.query.filter_by(status='ACTIVE').count()
#     total_dues = Due.query.count()
#     total_fines = Fine.query.count()
#     total_payments = Payment.query.filter_by(status='SUCCESS').count()
#     total_revenue = db.session.query(
#         db.func.coalesce(db.func.sum(Payment.amount_paid), 0)
#     ).filter_by(status='SUCCESS').scalar() or 0
#     total_fees = db.session.query(
#         db.func.coalesce(db.func.sum(Payment.service_fee), 0)
#     ).filter_by(status='SUCCESS').scalar() or 0
#     pending_messages = SupportMessage.query.filter_by(status='PENDING').count()
#     pending_invites = AdminInvite.query.filter_by(is_used=False).count()
#     pending_bank_changes = AccountChangeRequest.query.filter_by(status='PENDING').count()

#     # Recent organizations (by latest OrgRep id per ref is approximate — list unique orgs)
#     orgs_raw = db.session.query(
#         OrgRep.ref_code,
#         OrgRep.org_name,
#         OrgRep.org_type,
#         OrgRep.bank_name,
#         OrgRep.account_number,
#         OrgRep.account_name,
#     ).group_by(
#         OrgRep.ref_code,
#         OrgRep.org_name,
#         OrgRep.org_type,
#         OrgRep.bank_name,
#         OrgRep.account_number,
#         OrgRep.account_name,
#     ).order_by(OrgRep.ref_code).all()

#     organizations = []
#     for o in orgs_raw:
#         admin_count = OrgRep.query.filter_by(ref_code=o.ref_code).count()
#         member_count = Membership.query.filter_by(ref_code=o.ref_code, status='ACTIVE').count()
#         pay_sum = db.session.query(
#             db.func.coalesce(db.func.sum(Payment.amount_paid), 0)
#         ).filter_by(ref_code=o.ref_code, status='SUCCESS').scalar() or 0
#         organizations.append({
#             'ref_code': o.ref_code,
#             'org_name': o.org_name,
#             'org_type': o.org_type,
#             'bank_name': o.bank_name,
#             'account_number': o.account_number,
#             'account_name': o.account_name,
#             'admin_count': admin_count,
#             'member_count': member_count,
#             'collected': float(pay_sum),
#         })

#     recent_payments = (
#         Payment.query.filter_by(status='SUCCESS')
#         .order_by(Payment.paid_at.desc())
#         .limit(15)
#         .all()
#     )
#     recent_members = Member.query.order_by(Member.created_at.desc()).limit(10).all()

#     return render_template(
#         'super_dashboard.html',
#         admin=admin,
#         total_orgs=total_orgs,
#         total_admins=total_admins,
#         total_members=total_members,
#         total_memberships=total_memberships,
#         total_dues=total_dues,
#         total_fines=total_fines,
#         total_payments=total_payments,
#         total_revenue=float(total_revenue),
#         total_fees=float(total_fees),
#         pending_messages=pending_messages,
#         pending_invites=pending_invites,
#         pending_bank_changes=pending_bank_changes,
#         organizations=organizations,
#         recent_payments=recent_payments,
#         recent_members=recent_members,
#     )



# # -------------------------------------------------------------
# # SUPER ADMIN — MANAGE USERS (MEMBERS & ORG ADMINS)
# # -------------------------------------------------------------

# @app.route('/api/super/members/<int:member_id>/toggle', methods=['POST'])
# def super_toggle_member():
#     if not require_super_admin():
#         return jsonify({"error": "Unauthorized"}), 401

#     member = Member.query.get(member_id)
#     if not member:
#         return jsonify({"error": "Member not found"}), 404

#     member.is_active = not bool(member.is_active)
#     db.session.commit()
#     status = "activated" if member.is_active else "deactivated"
#     return jsonify({
#         "message": f"Member {member.full_name} {status}.",
#         "is_active": member.is_active
#     }), 200


# @app.route('/api/super/members/<int:member_id>', methods=['PUT'])
# def super_edit_member(member_id):
#     if not require_super_admin():
#         return jsonify({"error": "Unauthorized"}), 401

#     member = Member.query.get(member_id)
#     if not member:
#         return jsonify({"error": "Member not found"}), 404

#     data = request.get_json() or {}
#     full_name = (data.get('full_name') or '').strip()
#     email = (data.get('email') or '').strip().lower()
#     phone = (data.get('phone_number') or '').strip()
#     lga = (data.get('local_government') or '').strip()
#     state = (data.get('state_of_origin') or '').strip()
#     address = (data.get('residential_address') or '').strip()

#     if not all([full_name, email, phone]):
#         return jsonify({"error": "Name, email and phone are required"}), 400

#     # uniqueness checks
#     other = Member.query.filter(Member.email == email, Member.id != member_id).first()
#     if other:
#         return jsonify({"error": "Email already in use by another member"}), 400
#     other = Member.query.filter(Member.phone_number == phone, Member.id != member_id).first()
#     if other:
#         return jsonify({"error": "Phone already in use by another member"}), 400

#     member.full_name = full_name
#     member.email = email
#     member.phone_number = phone
#     if lga:
#         member.local_government = lga
#     if state:
#         member.state_of_origin = state
#     if address:
#         member.residential_address = address

#     # optional password reset by super admin
#     new_pw = data.get('password') or ''
#     if new_pw:
#         if len(new_pw) < 6:
#             return jsonify({"error": "Password must be at least 6 characters"}), 400
#         member.password_hash = generate_password_hash(new_pw)

#     db.session.commit()
#     return jsonify({"message": f"Member {member.full_name} updated."}), 200


# @app.route('/api/super/members/<int:member_id>', methods=['DELETE'])
# def super_delete_member(member_id):
#     if not require_super_admin():
#         return jsonify({"error": "Unauthorized"}), 401

#     member = Member.query.get(member_id)
#     if not member:
#         return jsonify({"error": "Member not found"}), 404

#     name = member.full_name

#     # Clean related rows (adjust if you prefer soft-delete only)
#     Membership.query.filter_by(member_id=member_id).delete()
#     Fine.query.filter_by(member_id=member_id).delete()
#     SupportMessage.query.filter_by(member_id=member_id).delete()
#     Payment.query.filter_by(member_id=member_id).delete()
#     # Password reset tokens for this member
#     PasswordResetToken.query.filter_by(user_type='member', user_id=member_id).delete()

#     db.session.delete(member)
#     db.session.commit()
#     return jsonify({"message": f"Member {name} permanently deleted."}), 200


# @app.route('/api/super/admins/<int:admin_id>/toggle', methods=['POST'])
# def super_toggle_admin(admin_id):
#     if not require_super_admin():
#         return jsonify({"error": "Unauthorized"}), 401

#     rep = OrgRep.query.get(admin_id)
#     if not rep:
#         return jsonify({"error": "Admin not found"}), 404

#     # Safety: do not deactivate the only active primary of an org without warning
#     # (still allow — super owns the platform)
#     rep.is_active = not bool(rep.is_active)
#     db.session.commit()
#     status = "activated" if rep.is_active else "deactivated"
#     return jsonify({
#         "message": f"Admin {rep.full_name} ({rep.ref_code}) {status}.",
#         "is_active": rep.is_active
#     }), 200


# @app.route('/api/super/admins/<int:admin_id>', methods=['PUT'])
# def super_edit_admin(admin_id):
#     if not require_super_admin():
#         return jsonify({"error": "Unauthorized"}), 401

#     rep = OrgRep.query.get(admin_id)
#     if not rep:
#         return jsonify({"error": "Admin not found"}), 404

#     data = request.get_json() or {}
#     full_name = (data.get('full_name') or '').strip()
#     email = (data.get('email') or '').strip().lower()
#     phone = (data.get('phone_number') or '').strip()
#     position = (data.get('position_held') or '').strip()
#     org_name = (data.get('org_name') or '').strip()
#     org_type = (data.get('org_type') or '').strip()

#     if not all([full_name, email, phone]):
#         return jsonify({"error": "Name, email and phone are required"}), 400

#     other = OrgRep.query.filter(OrgRep.email == email, OrgRep.id != admin_id).first()
#     if other:
#         return jsonify({"error": "Email already in use by another admin"}), 400

#     rep.full_name = full_name
#     rep.email = email
#     rep.phone_number = phone
#     if position:
#         rep.position_held = position
#     if org_name:
#         rep.org_name = org_name
#     if org_type:
#         rep.org_type = org_type

#     new_pw = data.get('password') or ''
#     if new_pw:
#         if len(new_pw) < 6:
#             return jsonify({"error": "Password must be at least 6 characters"}), 400
#         rep.password_hash = generate_password_hash(new_pw)

#     db.session.commit()
#     return jsonify({"message": f"Admin {rep.full_name} updated."}), 200


# @app.route('/api/super/admins/<int:admin_id>', methods=['DELETE'])
# def super_delete_admin(admin_id):
#     if not require_super_admin():
#         return jsonify({"error": "Unauthorized"}), 401

#     rep = OrgRep.query.get(admin_id)
#     if not rep:
#         return jsonify({"error": "Admin not found"}), 404

#     name = rep.full_name
#     ref = rep.ref_code

#     # If this is the last admin for the org, warn via message but still allow super delete
#     remaining = OrgRep.query.filter(OrgRep.ref_code == ref, OrgRep.id != admin_id).count()

#     # Account change requests by this admin
#     AccountChangeRequest.query.filter_by(requested_by_id=admin_id).delete()
#     AccountChangeRequest.query.filter_by(approved_by_id=admin_id).update({'approved_by_id': None})
#     PasswordResetToken.query.filter_by(user_type='admin', user_id=admin_id).delete()

#     db.session.delete(rep)
#     db.session.commit()

#     extra = ""
#     if remaining == 0:
#         extra = f" (No admins left for {ref} — org may need a new primary.)"

#     return jsonify({"message": f"Admin {name} deleted.{extra}"}), 200


# @app.route('/super/users')
# def super_users_page():
#     """Full member + admin management page."""
#     admin = require_super_admin()
#     if not admin:
#         return redirect(url_for('super_login'))

#     members = Member.query.order_by(Member.created_at.desc()).all()
#     org_admins = OrgRep.query.order_by(OrgRep.ref_code, OrgRep.id).all()

#     return render_template(
#         'super_users.html',
#         admin=admin,
#         members=members,
#         org_admins=org_admins,
#     )











# if __name__ == '__main__':
#     app.run(debug=True)