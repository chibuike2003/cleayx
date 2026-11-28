"""Logging, request IDs and optional Sentry error tracking."""
import logging
import os
import sys
import time
import uuid

from flask import g, request


class _RequestContextFilter(logging.Filter):
    def filter(self, record):
        try:
            record.request_id = getattr(g, 'request_id', '-')
            record.path = request.path
        except RuntimeError:
            record.request_id, record.path = '-', '-'
        return True


def init_observability(app):
    # One structured line per log record, tagged with the request id for correlation.
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(
        '%(asctime)s level=%(levelname)s request_id=%(request_id)s path=%(path)s %(message)s'))
    handler.addFilter(_RequestContextFilter())
    app.logger.handlers[:] = [handler]
    app.logger.setLevel(os.environ.get('LOG_LEVEL', 'INFO').upper())

    dsn = os.environ.get('SENTRY_DSN')
    if dsn:
        import sentry_sdk
        from sentry_sdk.integrations.flask import FlaskIntegration
        sentry_sdk.init(
            dsn=dsn,
            integrations=[FlaskIntegration()],
            traces_sample_rate=float(os.environ.get('SENTRY_TRACES_SAMPLE_RATE', '0.1')),
            environment=os.environ.get('SENTRY_ENVIRONMENT', 'production'),
            send_default_pii=False,
        )

    @app.before_request
    def _start_request():
        g.request_id = request.headers.get('X-Request-ID') or uuid.uuid4().hex[:16]
        g.request_started = time.perf_counter()

    @app.after_request
    def _finish_request(response):
        response.headers['X-Request-ID'] = getattr(g, 'request_id', '')
        started = getattr(g, 'request_started', None)
        if started is not None and not request.path.startswith('/static/'):
            app.logger.info(f'method={request.method} status={response.status_code} '
                            f'duration_ms={(time.perf_counter() - started) * 1000:.1f}')
        return response
