"""Outgoing email via Flask-Mail (Gmail SMTP), wrapped in a branded HTML template."""
import html as html_lib
import re
import threading
import traceback

from flask import current_app
from flask_mail import Message  # noqa: F401  (re-exported for blueprints)

from ..extensions import mail


_SECTION_RE = re.compile(r'^-{3,}\s*(.+?)\s*-{3,}$')
_RULE_RE = re.compile(r'^[-=_]{8,}$')
_KV_RE = re.compile(r'^([A-Z][A-Za-z0-9 /&().\'-]{1,32}):\s+(.+)$')
_URL_RE = re.compile(r'(https?://[^\s<]+)')

# Palette shared with the web app (static/css): paper, ink, evergreen.
_PAPER, _INK, _MUTED, _LINE, _ACCENT = '#F5F2EA', '#16150F', '#6B685E', '#E2DDD0', '#1E4D3B'
_SERIF = "Georgia,'Iowan Old Style','Times New Roman',serif"
_SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
_MONO = "'SFMono-Regular',Menlo,Consolas,monospace"


def _linkify(escaped_text):
    return _URL_RE.sub(lambda m: f'<a href="{m.group(1)}" style="color:{_ACCENT};text-decoration:underline;">{m.group(1)}</a>', escaped_text)


def _render_body(body_text):
    """Turn the plain-text bodies used across the app into structured, email-safe HTML."""
    blocks, para, rows = [], [], []
    button_used = False

    def flush_para():
        if para:
            blocks.append(f'<p style="margin:0 0 16px;font-size:15px;line-height:1.65;color:{_INK};">{"<br>".join(para)}</p>')
            para.clear()

    def flush_rows():
        if rows:
            trs = ''.join(
                f'<tr><td style="padding:10px 0;border-bottom:1px solid {_LINE};font-size:13px;color:{_MUTED};width:40%;vertical-align:top;">{k}</td>'
                f'<td style="padding:10px 0;border-bottom:1px solid {_LINE};font-size:14px;color:{_INK};text-align:right;vertical-align:top;">{v}</td></tr>'
                for k, v in rows)
            blocks.append(f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 20px;border-top:1px solid {_LINE};">{trs}</table>')
            rows.clear()

    for raw in (body_text or '').splitlines():
        line = raw.strip()
        if not line:
            flush_para(); flush_rows(); continue
        if _RULE_RE.match(line):
            flush_para(); flush_rows(); continue
        section = _SECTION_RE.match(line)
        if section:
            flush_para(); flush_rows()
            blocks.append(f'<p style="margin:24px 0 8px;font-size:11px;letter-spacing:0.14em;text-transform:uppercase;font-weight:600;color:{_MUTED};">{html_lib.escape(section.group(1).title())}</p>')
            continue
        escaped = html_lib.escape(line)
        if _URL_RE.fullmatch(line) and not button_used:
            flush_para(); flush_rows(); button_used = True
            blocks.append(
                f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:8px 0 24px;"><tr><td style="border-radius:6px;background:{_INK};">'
                f'<a href="{escaped}" style="display:inline-block;padding:13px 22px;font-family:{_SANS};font-size:14px;font-weight:600;color:#FBFAF6;text-decoration:none;">Open in Clearyx &rarr;</a>'
                f'</td></tr></table><p style="margin:-12px 0 20px;font-size:12px;color:{_MUTED};word-break:break-all;">{_linkify(escaped)}</p>')
            continue
        kv = _KV_RE.match(line)
        if kv and len(para) == 0:
            key = kv.group(1).capitalize() if kv.group(1).isupper() else kv.group(1)
            key, value = html_lib.escape(key), html_lib.escape(kv.group(2))
            if value.startswith('CLX-') or 'Ref' in key or 'Code' in key:
                value = f'<span style="font-family:{_MONO};font-size:13px;">{value}</span>'
            rows.append((key, _linkify(value)))
            continue
        flush_rows()
        para.append(_linkify(escaped))
    flush_para(); flush_rows()
    return ''.join(blocks)


def _build_branded_html_email(subject, body_text):
    """Wrap a plain-text email body in the Clearyx editorial template (paper, ink, evergreen)."""
    safe_subject = html_lib.escape(subject or 'Clearyx')
    preheader = html_lib.escape(next((l.strip() for l in (body_text or '').splitlines()
                                       if l.strip() and not l.strip().startswith('Hello')), ''))[:140]
    from datetime import date
    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light only"><meta name="supported-color-schemes" content="light only">
<title>{safe_subject}</title>
<style>
  :root {{ color-scheme: light only; supported-color-schemes: light only; }}
  body, .clx-bg {{ background:{_PAPER} !important; }}
  .clx-card {{ background:#FFFFFF !important; }}
  /* Outlook.com / Office dark mode: keep our light palette */
  [data-ogsc] .clx-ink {{ color:{_INK} !important; }}
  [data-ogsb] .clx-bg {{ background:{_PAPER} !important; }}
  [data-ogsb] .clx-card {{ background:#FFFFFF !important; }}
  @media (max-width: 600px) {{ .clx-pad {{ padding:24px 20px 8px !important; }} }}
</style></head>
<body class="clx-bg" bgcolor="{_PAPER}" style="margin:0;padding:0;background:{_PAPER};font-family:{_SANS};color:{_INK};-webkit-font-smoothing:antialiased;">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;">{preheader}</div>
<table role="presentation" class="clx-bg" width="100%" bgcolor="{_PAPER}" cellpadding="0" cellspacing="0" style="background:{_PAPER};">
<tr><td align="center" style="padding:32px 16px;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;">
    <tr><td style="padding:0 4px 20px;">
      <span style="display:inline-block;width:26px;height:26px;line-height:26px;border-radius:13px;background:{_INK};color:#FBFAF6;text-align:center;font-family:{_SERIF};font-style:italic;font-size:15px;vertical-align:middle;">c</span>
      <span style="font-family:{_SERIF};font-size:20px;color:{_INK};vertical-align:middle;margin-left:8px;">Clearyx</span>
    </td></tr>
    <tr><td class="clx-card" bgcolor="#FFFFFF" style="background:#FFFFFF;border:1px solid {_LINE};border-radius:12px;overflow:hidden;">
      <div style="height:4px;background:{_ACCENT};font-size:0;line-height:0;">&nbsp;</div>
      <div class="clx-pad" style="padding:32px 32px 16px;">
        <h1 class="clx-ink" style="margin:0 0 24px;font-family:{_SERIF};font-weight:normal;font-size:26px;line-height:1.2;color:{_INK};">{safe_subject}</h1>
        {_render_body(body_text)}
      </div>
    </td></tr>
    <tr><td style="padding:20px 4px;font-size:12px;line-height:1.6;color:{_MUTED};">
      You are receiving this email because you have an account on Clearyx. Online payments are handled by Paystack.<br>
      &copy; {date.today().year} Clearyx
    </td></tr>
  </table>
</td></tr>
</table>
</body>
</html>"""


def send_email_safe(msg, async_send=True):
    """Send email synchronously or asynchronously in a background thread with HTML branding."""
    if not getattr(msg, 'html', None) and getattr(msg, 'body', None):
        msg.html = _build_branded_html_email(getattr(msg, 'subject', ''), msg.body)

    if async_send and current_app.config.get('MAIL_ASYNC', True):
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
