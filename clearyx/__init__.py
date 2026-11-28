"""Clearyx — financial governance platform for organisations and their members."""
import os
import warnings

from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

from . import config
from .config import BASE_DIR, Config
from .extensions import db, mail, migrate

# SQLite stores NUMERIC as floating point; values are re-quantised to 2dp by the Money type.
warnings.filterwarnings('ignore', message='.*does \\*not\\* support Decimal objects natively.*')


def create_app(config_object=Config):
    app = Flask(
        __name__,
        template_folder=os.path.join(BASE_DIR, 'templates'),
        static_folder=os.path.join(BASE_DIR, 'static'),
        instance_path=os.path.join(BASE_DIR, 'instance'),
    )
    app.config.from_object(config_object)

    # Trust one reverse proxy hop (Heroku/Render/Nginx) so client IP, scheme and host are correct
    # and url_for(..., _external=True) builds https:// links in outgoing emails.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    from .observability import init_observability
    init_observability(app)

    db.init_app(app)
    mail.init_app(app)
    migrate.init_app(app, db, directory=os.path.join(BASE_DIR, 'migrations'))

    from .services.storage import ensure_local_folders
    os.makedirs(app.instance_path, exist_ok=True)
    ensure_local_folders(app)

    from . import security
    app.before_request(security.enforce_same_origin_for_unsafe_methods)
    app.before_request(security.block_public_access_to_private_uploads)
    app.after_request(security.set_security_headers)

    asset_version = _asset_version()

    from .services.audit import action_label
    app.add_template_filter(action_label, 'action_label')

    @app.template_filter('plural')
    def plural(count, singular, plural_form=None):
        """{{ 3|plural('payment') }} -> '3 payments'; {{ 1|plural('payment') }} -> '1 payment'."""
        word = singular if count == 1 else (plural_form or singular + 's')
        return f"{count} {word}"

    @app.template_filter('long_date')
    def long_date(value):
        """'2027-03-31' -> '31 March 2027' (anything unparseable is shown as it is)."""
        from datetime import date
        try:
            d = date.fromisoformat(str(value)[:10])
        except (TypeError, ValueError):
            return value
        return f"{d.day} {d.strftime('%B %Y')}"

    @app.template_filter('subject_label')
    def subject_label(value):
        return _MESSAGE_SUBJECTS.get(value, value)

    @app.template_filter('naira')
    def naira(value):
        """Format money as ₦1,234.56 (negative values as -₦1,234.56)."""
        from decimal import Decimal
        amount = Decimal(str(value or 0))
        return f"{'-' if amount < 0 else ''}₦{abs(amount):,.2f}"

    @app.context_processor
    def inject_template_helpers():
        from .services.finance import SERVICE_FEE
        from datetime import date
        return {
            'admin_nav': _admin_nav,
            'now_year': date.today().year,
            'asset_version': asset_version,
            'clearance_signature': security.clearance_signature,
            'min_password_length': config.MIN_PASSWORD_LENGTH,
            'service_fee': SERVICE_FEE,
        }

    from .blueprints import admin, auth, members, payments, public, super as super_bp
    for module in (public, auth, admin, members, payments, super_bp):
        app.register_blueprint(module.bp)

    _register_error_pages(app)

    from .schema import init_database
    init_database(app)
    return app


def _asset_version():
    """Short hash of the built assets, appended to static URLs so browsers fetch new versions after deploys."""
    import hashlib
    digest = hashlib.sha256()
    for rel in ('static/css/app.css', 'static/clearyx.js'):
        try:
            with open(os.path.join(BASE_DIR, rel), 'rb') as fh:
                digest.update(fh.read())
        except OSError:
            pass
    return digest.hexdigest()[:10]


def _admin_nav():
    """Sidebar context for admin pages: the signed-in admin plus counts that need attention."""
    from types import SimpleNamespace
    from .models import Membership, OfflinePaymentRequest, SupportMessage
    from .security import get_active_rep
    rep = get_active_rep()
    if not rep:
        return SimpleNamespace(rep=None, pending_members=0, pending_messages=0, pending_offline=0)
    return SimpleNamespace(
        rep=rep,
        pending_members=Membership.query.filter_by(ref_code=rep.ref_code, status='PENDING').count(),
        pending_messages=SupportMessage.query.filter_by(ref_code=rep.ref_code, status='PENDING').count(),
        pending_offline=OfflinePaymentRequest.query.filter_by(ref_code=rep.ref_code, status='PENDING').count(),
    )


_ERROR_COPY = {
    400: ('Sorry, we could not understand that request.', 'Something in the request was not right. Kindly go back and try again.'),
    403: ('Sorry, you cannot do that here.', 'This page or action is not available to your account. If you think this is a mistake, kindly contact your executives.'),
    404: ('We could not find that page.', 'The link may have been typed wrongly, or the page has been moved. To check a receipt, start from the home page.'),
    405: ('That action is not allowed.', 'This page cannot be used in that way. Kindly go back and use the buttons on the page.'),
    413: ('That file is too large.', 'Uploads can be up to 10 MB. Kindly reduce the size of the photo or document and try again.'),
    429: ('Please slow down a little.', 'There have been too many attempts in a short time. Kindly wait a minute and try again.'),
    500: ('Sorry, something went wrong on our side.', 'The problem has been noted and we are looking into it. You were not charged twice. Kindly try again shortly.'),
}


_MESSAGE_SUBJECTS = {
    'Payment Discrepancy': 'A payment or a receipt',
    'Fine Dispute': 'A fine',
    'Account Information Update': 'My details',
    'General Inquiry': 'Something else',
}


def _register_error_pages(app):
    """Branded HTML error pages for browsers; JSON for API callers."""
    from flask import g, jsonify, render_template, request
    from werkzeug.exceptions import HTTPException

    def render_error(code):
        heading, message = _ERROR_COPY.get(code, _ERROR_COPY[500])
        if request.path.startswith('/api/') or request.accept_mimetypes.best == 'application/json':
            return jsonify({'error': heading.rstrip('.')}), code
        try:
            return render_template('errors/error.html', code=code, heading=heading, message=message,
                                   request_id=getattr(g, 'request_id', None)), code
        except Exception:  # never let the error page itself fail
            return f'{code} — {heading}', code

    for code in _ERROR_COPY:
        if code != 500:
            app.register_error_handler(code, lambda e, c=code: render_error(c))

    @app.errorhandler(Exception)
    def handle_unexpected(e):
        if isinstance(e, HTTPException):
            return render_error(e.code) if e.code in _ERROR_COPY else e
        from .extensions import db
        db.session.rollback()
        app.logger.exception('Unhandled error')
        return render_error(500)
