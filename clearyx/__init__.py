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

    @app.template_filter('naira')
    def naira(value):
        """Format money as ₦1,234.56 (negative values as -₦1,234.56)."""
        from decimal import Decimal
        amount = Decimal(str(value or 0))
        return f"{'-' if amount < 0 else ''}₦{abs(amount):,.2f}"

    @app.context_processor
    def inject_template_helpers():
        from .services.finance import SERVICE_FEE
        return {
            'asset_version': asset_version,
            'clearance_signature': security.clearance_signature,
            'min_password_length': config.MIN_PASSWORD_LENGTH,
            'service_fee': SERVICE_FEE,
        }

    from .blueprints import admin, auth, members, payments, public, super as super_bp
    for module in (public, auth, admin, members, payments, super_bp):
        app.register_blueprint(module.bp)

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
