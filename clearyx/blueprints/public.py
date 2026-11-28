"""Public pages: landing, receipt/clearance verification, media, bank lookups, legal pages."""
import hmac
import io
import os
from concurrent.futures import ThreadPoolExecutor, as_completed

from flask import (
    Blueprint, Response, abort, current_app, jsonify, redirect, render_template, request, url_for,
)

from .. import config
from ..extensions import db
from ..models import (
    AccountChangeRequest, Election, ElectionVote, Expense, Member, Membership, OfflinePaymentRequest,
    OrgRep, Payment,
)
from ..security import (
    clearance_signature, get_active_member, get_active_rep, is_valid_nuban, require_super_admin,
)
from ..services import paystack
from ..services.finance import compute_member_org_debt, get_payment_item_title
from ..services.ratelimit import check_rate_limit
from ..services.storage import serve_upload

bp = Blueprint('public', __name__)


@bp.route('/')
def home():
    if get_active_rep():
        return redirect(url_for('admin.dashboard'))
    return render_template('index.html')


@bp.route('/verify/<receipt_id>')
def public_verify_receipt(receipt_id):
    """Publicly scannable/shareable receipt verification page."""
    clean_id = (receipt_id or '').strip().upper()
    payment = Payment.query.filter_by(receipt_id=clean_id).first()
    org = OrgRep.query.filter_by(ref_code=payment.ref_code).first() if payment else None
    item_title = get_payment_item_title(payment) if payment else None
    return render_template(
        'verify_receipt.html',
        receipt_id=clean_id,
        payment=payment,
        org=org,
        item_title=item_title
    )


@bp.route('/verify/clearance/<ref_code>/<int:member_id>')
def public_verify_clearance(ref_code, member_id):
    """Publicly scannable Member Digital ID & Financial Clearance verification page.

    Requires a signed `sig` so the registry cannot be enumerated by walking member IDs."""
    clean_ref = (ref_code or '').strip().upper()
    sig = (request.args.get('sig') or '').strip()
    signature_ok = bool(sig) and hmac.compare_digest(sig, clearance_signature(clean_ref, member_id))

    org = member = membership = owed = None
    if signature_ok:
        org = OrgRep.query.filter_by(ref_code=clean_ref).first()
        member = db.session.get(Member, member_id)
        if org and member:
            membership = Membership.query.filter_by(member_id=member_id, ref_code=clean_ref, status='ACTIVE').first()
        owed = compute_member_org_debt(member_id, clean_ref) if membership else None
    is_cleared = (owed is not None and owed <= 0.01)
    return render_template(
        'verify_receipt.html',
        receipt_id=f"CLR-{clean_ref}-{member_id}",
        payment=None,
        org=org,
        clearance_mode=True,
        member=member,
        membership=membership,
        total_owed=owed,
        is_cleared=is_cleared
    )


def _proof_document_ref_code(safe_name):
    """Return the organisation ref_code that owns a proof document, or None if unknown."""
    rec = AccountChangeRequest.query.filter_by(document_filename=safe_name).first()
    if rec:
        return rec.ref_code
    rec = Expense.query.filter_by(document_filename=safe_name).first()
    if rec:
        return rec.ref_code
    rec = OfflinePaymentRequest.query.filter_by(proof_filename=safe_name).first()
    if rec:
        return rec.ref_code
    return None


@bp.route('/uploads/proof/<path:filename>')
def serve_protected_proof(filename):
    """Financial proof documents — visible only to that organisation's admins or the platform owner."""
    rep = get_active_rep()
    super_admin = require_super_admin()
    if not (rep or super_admin):
        return jsonify({"error": "Kindly sign in as an executive to view this document."}), 401

    safe_name = os.path.basename(filename)
    owner_ref = _proof_document_ref_code(safe_name)
    if owner_ref is None or (not super_admin and owner_ref != rep.ref_code):
        abort(404)

    return serve_upload(safe_name, private=True)


@bp.route('/media/<path:filename>')
def media(filename):
    """Public images (member photos). Served via the app so the storage bucket can stay private."""
    safe_name = os.path.basename(filename)
    if safe_name.startswith(config.PRIVATE_FILE_PREFIXES):
        abort(404)
    return serve_upload(safe_name, private=False)


@bp.route('/qr.svg')
def qr_code():
    """QR code for one of this site's own URLs, rendered locally (no third-party QR service sees receipts)."""
    import segno
    data = (request.args.get('data') or '').strip()
    if not data.startswith(request.host_url) or len(data) > 500:
        return jsonify({'error': 'That link cannot be used here.'}), 400
    buf = io.BytesIO()
    segno.make(data, error='m').save(buf, kind='svg', scale=6, border=2, dark='#0f172a', light='#ffffff')
    return Response(buf.getvalue(), mimetype='image/svg+xml',
                    headers={'Cache-Control': 'public, max-age=86400'})


@bp.route('/healthz')
def healthz():
    """Liveness/readiness probe: verifies the database answers."""
    try:
        db.session.execute(db.text('SELECT 1'))
        return jsonify({'status': 'ok'}), 200
    except Exception as exc:
        current_app.logger.error(f"Health check failed: {exc}")
        return jsonify({'status': 'error'}), 503


@bp.route('/api/lookup-bank', methods=['GET'])
def lookup_bank():
    if not check_rate_limit('lookup_bank', max_requests=20, window_seconds=60):
        return jsonify({"matched_banks": [], "error": "Too many requests. Kindly wait a moment and try again."}), 429

    acc_no = (request.args.get('account_number') or '').strip()
    if not is_valid_nuban(acc_no):
        return jsonify({"matched_banks": []}), 400

    if not paystack.is_configured():
        return jsonify({"matched_banks": [], "warning": "Bank lookup is not configured"}), 200

    banks = paystack.get_banks()
    if not banks:
        return jsonify({"matched_banks": []}), 502

    top_bank_codes = ['058', '044', '011', '057', '033', '032', '214', '035', '50515', '50211']
    candidate_banks = [b for b in banks if b.get('code') in top_bank_codes]

    def _resolve_single_bank(bank):
        try:
            name, _ = paystack.resolve_account(acc_no, bank['code'], timeout=5)
            if name:
                return {"bank_code": bank['code'], "bank_name": bank['name'], "account_name": name}
        except Exception:
            pass
        return None

    matched_results = []
    with ThreadPoolExecutor(max_workers=5) as executor:
        for fut in as_completed([executor.submit(_resolve_single_bank, b) for b in candidate_banks]):
            if fut.result():
                matched_results.append(fut.result())
    return jsonify({"matched_banks": matched_results})


@bp.route('/api/lookup-custom-bank', methods=['GET'])
def lookup_custom_bank():
    if not check_rate_limit('lookup_custom_bank', max_requests=25, window_seconds=60):
        return jsonify({"error": "Too many requests. Kindly wait a moment and try again."}), 429

    acc_no = (request.args.get('account_number') or '').strip()
    bank_name = (request.args.get('bank_name') or '').strip().lower()
    if not bank_name or not is_valid_nuban(acc_no):
        return jsonify({"error": "Kindly enter the 10-digit account number and choose the bank."}), 400
    if not paystack.is_configured():
        return jsonify({"error": "We could not confirm the account name automatically. Kindly type it in yourself."}), 400

    try:
        bank_code = paystack.resolve_bank_code(bank_name)
        if not bank_code:
            return jsonify({"error": "We could not find that bank. Kindly choose it from the list."}), 404
        name, err = paystack.resolve_account(acc_no, bank_code)
        if name:
            return jsonify({"account_name": name})
        return jsonify({"error": err}), 400
    except Exception as e:
        current_app.logger.error(f"Paystack custom verification error: {e}")
        return jsonify({"error": "We could not confirm the account name just now. Kindly type it in yourself."}), 500


@bp.route('/api/election/<int:election_id>/results', methods=['GET'])
def get_election_results(election_id):
    election = db.session.get(Election, election_id)
    if not election:
        return jsonify({"error": "We could not find that election."}), 404

    rep = get_active_rep()
    member = get_active_member()
    super_admin = require_super_admin()

    is_executive = bool(super_admin) or bool(rep and rep.ref_code == election.ref_code)
    is_member = bool(
        member and Membership.query.filter_by(member_id=member.id, ref_code=election.ref_code, status='ACTIVE').first()
    )
    if not (is_executive or is_member):
        return jsonify({"error": "Your session has ended. Kindly sign in again."}), 401

    # Secret-ballot mode: members only see tallies once the election is closed.
    sealed = bool(election.hide_live_results) and election.status == 'ACTIVE' and not is_executive

    vote_counts = dict(
        db.session.query(ElectionVote.candidate_id, db.func.count(ElectionVote.id))
        .filter_by(election_id=election.id)
        .group_by(ElectionVote.candidate_id)
        .all()
    )
    results = []
    for cand in election.candidates:
        results.append({
            "candidate_id": cand.id,
            "position": cand.position,
            "full_name": cand.full_name,
            "manifesto": cand.manifesto,
            "votes": None if sealed else vote_counts.get(cand.id, 0)
        })
    return jsonify({
        "election_id": election.id,
        "title": election.title,
        "status": election.status,
        "require_financial_clearance": election.require_financial_clearance,
        "results_sealed": sealed,
        "total_votes": None if sealed else sum(vote_counts.values()),
        "results": results
    }), 200


@bp.route('/terms')
def terms_page():
    return render_template('terms.html')


@bp.route('/privacy')
def privacy_page():
    return render_template('privacy.html')

