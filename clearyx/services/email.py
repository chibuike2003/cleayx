"""Outgoing email via Flask-Mail (Gmail SMTP), wrapped in a branded HTML template."""
import html as html_lib
import threading
import traceback

from flask import current_app
from flask_mail import Message  # noqa: F401  (re-exported for blueprints)

from ..extensions import mail


def _build_branded_html_email(subject, body_text):
    """Wrap plain-text email body in a responsive Clearyx dark/emerald HTML template."""
    escaped = html_lib.escape(body_text or '').replace('\n', '<br>')
    safe_subject = html_lib.escape(subject or 'Clearyx Notification')
    return f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"></head>
<body style="margin:0;padding:24px;background-color:#020617;font-family:Inter,-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#e2e8f0;">
  <div style="max-width:560px;margin:0 auto;background-color:#0f172a;border:1px solid #1e293b;border-radius:16px;overflow:hidden;">
    <div style="padding:18px 24px;background-color:#020617;border-bottom:1px solid #1e293b;">
      <span style="display:inline-block;width:28px;height:28px;line-height:28px;text-align:center;border-radius:8px;background-color:rgba(16,185,129,0.2);border:1px solid rgba(16,185,129,0.4);color:#34d399;font-weight:800;margin-right:8px;">C</span>
      <span style="font-weight:800;color:#ffffff;font-size:16px;vertical-align:middle;">Clearyx</span>
    </div>
    <div style="padding:24px;">
      <h2 style="margin:0 0 16px 0;font-size:16px;color:#34d399;font-weight:700;">{safe_subject}</h2>
      <div style="font-size:13px;line-height:1.65;color:#cbd5e1;font-family:'JetBrains Mono',ui-monospace,monospace;">{escaped}</div>
    </div>
    <div style="padding:14px 24px;background-color:#020617;border-top:1px solid #1e293b;font-size:11px;color:#64748b;text-align:center;">
      © 2026 Clearyx Financial Governance Platform · Automated Executive Notification
    </div>
  </div>
</body>
</html>"""


def send_email_safe(msg, async_send=True):
    """Send email synchronously or asynchronously in a background thread with HTML branding."""
    if not getattr(msg, 'html', None) and getattr(msg, 'body', None):
        msg.html = _build_branded_html_email(getattr(msg, 'subject', ''), msg.body)

    if async_send:
        def _worker(app_obj, message_obj):
            with app_obj.app_context():
                try:
                    mail.send(message_obj)
                except Exception as exc:
                    tb = traceback.format_exc()
                    app_obj.logger.error(f"ASYNC EMAIL FAILED: {exc}\n{tb}")
        t = threading.Thread(target=_worker, args=(current_app._get_current_object(), msg), daemon=True)
        t.start()
        return True, None

    try:
        mail.send(msg)
        return True, None
    except Exception as e:
        tb = traceback.format_exc()
        current_app.logger.error(f"EMAIL FAILED: {e}\n{tb}")
        return False, str(e)


def send_email(subject, recipients, body, async_send=True):
    """Convenience wrapper: build and send a plain-text (auto-branded) email."""
    recipients = [r for r in (recipients or []) if r]
    if not recipients:
        return False, 'No recipients'
    msg = Message(subject=subject, sender=current_app.config.get('MAIL_DEFAULT_SENDER'), recipients=recipients)
    msg.body = body
    return send_email_safe(msg, async_send=async_send)
