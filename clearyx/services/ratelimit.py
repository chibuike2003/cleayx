"""Rate limiting.

Uses the `limits` library: in-process memory by default, or a shared Redis/Memcached store when
RATELIMIT_STORAGE_URI (or REDIS_URL) is set, so limits hold across all gunicorn workers and restarts.
"""
from flask import current_app
from limits import RateLimitItemPerSecond
from limits.storage import storage_from_string
from limits.strategies import MovingWindowRateLimiter

from ..security import client_ip

_state = {'uri': None, 'limiter': None}


def _limiter():
    uri = current_app.config.get('RATELIMIT_STORAGE_URI', 'memory://')
    if _state['limiter'] is None or _state['uri'] != uri:
        _state['uri'] = uri
        _state['limiter'] = MovingWindowRateLimiter(storage_from_string(uri))
    return _state['limiter']


def check_rate_limit(key_prefix, max_requests=15, window_seconds=60, per_ip=True):
    """Return True if the request is allowed, False if the limit for this key is exhausted.

    Fails open if the shared store is unreachable, so an outage never locks everyone out.
    """
    item = RateLimitItemPerSecond(max_requests, window_seconds)
    identity = [key_prefix, client_ip()] if per_ip else [key_prefix]
    try:
        return _limiter().hit(item, *identity)
    except Exception as exc:  # pragma: no cover - store outage
        current_app.logger.error(f"Rate limiter unavailable, allowing request: {exc}")
        return True


def reset():
    """Clear all counters (used by tests)."""
    if _state['limiter'] is not None:
        try:
            _state['limiter'].storage.reset()
        except Exception:
            pass
    _state['limiter'] = None
