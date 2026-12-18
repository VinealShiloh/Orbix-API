# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""OrbixAPI - Email Service (Resend)"""

import logging

from app.core.config import settings

log = logging.getLogger(__name__)


def send_verification_email(to_email: str, verification_token: str) -> bool:
    """Send an email verification link. Returns True on success, False on failure (never raises)."""
    if not settings.resend_api_key:
        log.warning("[email] RESEND_API_KEY not set — skipping verification email send")
        return False

    verify_url = f"{settings.app_url.rstrip('/')}/auth/verify-email?token={verification_token}"

    html_body = f"""
<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/></head>
<body style="margin:0;padding:0;background:#080b11;font-family:'Segoe UI',Helvetica,Arial,sans-serif;color:#e2e8f0;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#080b11;padding:40px 0;">
    <tr><td align="center">
      <table width="560" cellpadding="0" cellspacing="0" style="background:#0d1117;border:1px solid #1e2a3a;border-radius:16px;overflow:hidden;max-width:560px;">

        <!-- Header -->
        <tr><td style="padding:32px 40px 24px;border-bottom:1px solid #1e2a3a;">
          <table cellpadding="0" cellspacing="0"><tr>
            <td style="width:40px;height:40px;background:linear-gradient(135deg,#256af4,#7c3aed);border-radius:10px;text-align:center;vertical-align:middle;">
              <span style="font-size:20px;color:#fff;">⚡</span>
            </td>
            <td style="padding-left:12px;">
              <span style="font-size:20px;font-weight:700;color:#fff;letter-spacing:-0.5px;">OrbixAPI</span>
            </td>
          </tr></table>
        </td></tr>

        <!-- Body -->
        <tr><td style="padding:32px 40px;">
          <h1 style="margin:0 0 8px;font-size:22px;font-weight:700;color:#fff;">Confirm your email address</h1>
          <p style="margin:0 0 24px;font-size:14px;color:#94a3b8;line-height:1.6;">
            Thanks for signing up for OrbixAPI. Click the button below to verify your email address and activate your account.
            This link expires in&nbsp;<strong style="color:#e2e8f0;">24 hours</strong>.
          </p>

          <!-- CTA Button -->
          <table cellpadding="0" cellspacing="0" style="margin-bottom:28px;">
            <tr><td style="background:#256af4;border-radius:10px;">
              <a href="{verify_url}"
                 style="display:inline-block;padding:13px 32px;font-size:13px;font-weight:700;color:#fff;text-decoration:none;letter-spacing:0.08em;text-transform:uppercase;">
                Verify Email Address
              </a>
            </td></tr>
          </table>

          <p style="margin:0 0 8px;font-size:13px;color:#64748b;line-height:1.6;">
            If the button doesn't work, copy and paste this link into your browser:
          </p>
          <p style="margin:0 0 28px;font-size:12px;color:#256af4;word-break:break-all;">
            <a href="{verify_url}" style="color:#256af4;">{verify_url}</a>
          </p>

          <div style="border-top:1px solid #1e2a3a;padding-top:20px;">
            <p style="margin:0;font-size:12px;color:#475569;line-height:1.6;">
              If you didn't create an OrbixAPI account, you can safely ignore this email.
            </p>
          </div>
        </td></tr>

        <!-- Footer -->
        <tr><td style="padding:20px 40px;border-top:1px solid #1e2a3a;background:#080b11;">
          <p style="margin:0;font-size:11px;color:#334155;text-align:center;">
            OrbixAPI &mdash; Self-hosted analytics API layer &mdash; <a href="{settings.app_url}" style="color:#256af4;text-decoration:none;">{settings.app_url}</a>
          </p>
        </td></tr>

      </table>
    </td></tr>
  </table>
</body>
</html>
"""

    try:
        import resend
        resend.api_key = settings.resend_api_key

        resend.Emails.send({
            "from": f"OrbixAPI <{settings.from_email}>",   # noreply@ — no reply expected
            "to": [to_email],
            "subject": "Confirm your OrbixAPI email address",
            "html": html_body,
        })
        masked = to_email[:2] + "***@" + to_email.split("@")[-1] if "@" in to_email else "***"
        log.info(f"[email] Verification email sent to {masked}")
        return True

    except Exception as e:
        log.error(f"[email] Failed to send verification email: {type(e).__name__}: {e}")
        return False


def send_password_reset_email(to_email: str, reset_token: str, otp_code: str = "") -> bool:
    """
    Send a password reset email via Resend.
    otp_code: optional 6-digit code shown in the email as an alternative to clicking the link.
    Returns True on success, False on any failure (never raises).
    """
    if not settings.resend_api_key:
        log.warning("[email] RESEND_API_KEY not set — skipping email send")
        return False

    reset_url = f"{settings.app_url.rstrip('/')}/auth/reset-password?token={reset_token}"
    otp_block = ""
    if otp_code:
        digits = "".join(f'<span style="display:inline-block;width:44px;height:52px;line-height:52px;text-align:center;background:#0d1117;border:1px solid #1e2a3a;border-radius:10px;font-size:26px;font-weight:700;color:#fff;letter-spacing:0;margin:0 3px;">{d}</span>' for d in otp_code)
        otp_block = f"""
          <div style="margin:0 0 28px;padding:20px;background:#080b11;border:1px solid #1e2a3a;border-radius:12px;text-align:center;">
            <p style="margin:0 0 12px;font-size:11px;font-weight:700;color:#64748b;text-transform:uppercase;letter-spacing:0.12em;">Or enter this code manually</p>
            <div style="display:inline-block;">{digits}</div>
            <p style="margin:12px 0 0;font-size:11px;color:#475569;">Enter this code at the reset password page if the button above doesn't work.</p>
          </div>"""

    html_body = f"""
<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/></head>
<body style="margin:0;padding:0;background:#080b11;font-family:'Segoe UI',Helvetica,Arial,sans-serif;color:#e2e8f0;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#080b11;padding:40px 0;">
    <tr><td align="center">
      <table width="560" cellpadding="0" cellspacing="0" style="background:#0d1117;border:1px solid #1e2a3a;border-radius:16px;overflow:hidden;max-width:560px;">

        <!-- Header -->
        <tr><td style="padding:32px 40px 24px;border-bottom:1px solid #1e2a3a;">
          <table cellpadding="0" cellspacing="0"><tr>
            <td style="width:40px;height:40px;background:linear-gradient(135deg,#256af4,#7c3aed);border-radius:10px;text-align:center;vertical-align:middle;">
              <span style="font-size:20px;color:#fff;">⚡</span>
            </td>
            <td style="padding-left:12px;">
              <span style="font-size:20px;font-weight:700;color:#fff;letter-spacing:-0.5px;">OrbixAPI</span>
            </td>
          </tr></table>
        </td></tr>

        <!-- Body -->
        <tr><td style="padding:32px 40px;">
          <h1 style="margin:0 0 8px;font-size:22px;font-weight:700;color:#fff;">Reset your password</h1>
          <p style="margin:0 0 24px;font-size:14px;color:#94a3b8;line-height:1.6;">
            We received a request to reset the password for your OrbixAPI account.
            Click the button below to choose a new password. This link expires in&nbsp;<strong style="color:#e2e8f0;">24 hours</strong>.
          </p>

          <!-- CTA Button -->
          <table cellpadding="0" cellspacing="0" style="margin-bottom:20px;">
            <tr><td style="background:#256af4;border-radius:10px;">
              <a href="{reset_url}"
                 style="display:inline-block;padding:13px 32px;font-size:13px;font-weight:700;color:#fff;text-decoration:none;letter-spacing:0.08em;text-transform:uppercase;">
                Reset Password
              </a>
            </td></tr>
          </table>

          {otp_block}

          <p style="margin:0 0 8px;font-size:13px;color:#64748b;line-height:1.6;">
            If the button doesn't work, copy and paste this link into your browser:
          </p>
          <p style="margin:0 0 28px;font-size:12px;color:#256af4;word-break:break-all;">
            <a href="{reset_url}" style="color:#256af4;">{reset_url}</a>
          </p>

          <div style="border-top:1px solid #1e2a3a;padding-top:20px;">
            <p style="margin:0;font-size:12px;color:#475569;line-height:1.6;">
              If you didn't request a password reset, you can safely ignore this email.
              Your password will not change.
            </p>
          </div>
        </td></tr>

        <!-- Footer -->
        <tr><td style="padding:20px 40px;border-top:1px solid #1e2a3a;background:#080b11;">
          <p style="margin:0;font-size:11px;color:#334155;text-align:center;">
            OrbixAPI &mdash; Self-hosted analytics API layer &mdash; <a href="{settings.app_url}" style="color:#256af4;text-decoration:none;">{settings.app_url}</a>
          </p>
        </td></tr>

      </table>
    </td></tr>
  </table>
</body>
</html>
"""

    try:
        import resend
        resend.api_key = settings.resend_api_key

        resend.Emails.send({
            "from": f"OrbixAPI <{settings.from_email}>",
            "to": [to_email],
            "subject": "Reset your OrbixAPI password",
            "html": html_body,
        })
        masked = to_email[:2] + "***@" + to_email.split("@")[-1] if "@" in to_email else "***"
        log.info(f"[email] Password reset email sent to {masked}")
        return True

    except Exception as e:
        log.error(f"[email] Failed to send password reset email: {type(e).__name__}: {e}")
        return False


def _email_header() -> str:
    return """
        <tr><td style="padding:32px 40px 24px;border-bottom:1px solid #1e2a3a;">
          <table cellpadding="0" cellspacing="0"><tr>
            <td style="width:40px;height:40px;background:linear-gradient(135deg,#256af4,#7c3aed);border-radius:10px;text-align:center;vertical-align:middle;">
              <span style="font-size:20px;color:#fff;">⚡</span>
            </td>
            <td style="padding-left:12px;">
              <span style="font-size:20px;font-weight:700;color:#fff;letter-spacing:-0.5px;">OrbixAPI</span>
            </td>
          </tr></table>
        </td></tr>"""


def _email_footer(app_url: str) -> str:
    return f"""
        <tr><td style="padding:20px 40px;border-top:1px solid #1e2a3a;background:#080b11;">
          <p style="margin:0;font-size:11px;color:#334155;text-align:center;">
            OrbixAPI &mdash; Self-hosted analytics API layer &mdash;
            <a href="{app_url}" style="color:#256af4;text-decoration:none;">{app_url}</a>
          </p>
        </td></tr>"""


def _send(to_email: str, subject: str, html_body: str, label: str, sender: str = "") -> bool:
    """Internal send helper. Returns True on success, False on failure (never raises).
    sender: full "Name <address>" string. Defaults to noreply@ if not specified.
    """
    if not settings.resend_api_key:
        log.warning(f"[email] RESEND_API_KEY not set — skipping {label}")
        return False
    try:
        import resend
        resend.api_key = settings.resend_api_key
        from_addr = sender or f"OrbixAPI <{settings.from_email}>"
        resend.Emails.send({"from": from_addr, "to": [to_email], "subject": subject, "html": html_body})
        masked = to_email[:2] + "***@" + to_email.split("@")[-1] if "@" in to_email else "***"
        log.info(f"[email] {label} sent to {masked}")
        return True
    except Exception as e:
        log.error(f"[email] Failed to send {label}: {type(e).__name__}: {e}")
        return False


def send_login_notification_email(to_email: str, username: str, ip: str, user_agent: str, timestamp: str) -> bool:
    """Security notification: new sign-in detected."""
    html_body = f"""
<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/></head>
<body style="margin:0;padding:0;background:#080b11;font-family:'Segoe UI',Helvetica,Arial,sans-serif;color:#e2e8f0;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#080b11;padding:40px 0;">
    <tr><td align="center">
      <table width="560" cellpadding="0" cellspacing="0" style="background:#0d1117;border:1px solid #1e2a3a;border-radius:16px;overflow:hidden;max-width:560px;">
        {_email_header()}
        <tr><td style="padding:32px 40px;">
          <h1 style="margin:0 0 8px;font-size:22px;font-weight:700;color:#fff;">New sign-in to your account</h1>
          <p style="margin:0 0 24px;font-size:14px;color:#94a3b8;line-height:1.6;">
            Hi <strong style="color:#e2e8f0;">{username}</strong>, we detected a new sign-in to your OrbixAPI account.
          </p>
          <table cellpadding="0" cellspacing="0" width="100%" style="margin-bottom:24px;background:#080b11;border:1px solid #1e2a3a;border-radius:12px;overflow:hidden;">
            <tr>
              <td style="padding:14px 20px;border-bottom:1px solid #1e2a3a;">
                <span style="font-size:11px;font-weight:700;color:#475569;text-transform:uppercase;letter-spacing:0.1em;">Time</span><br/>
                <span style="font-size:14px;color:#e2e8f0;">{timestamp}</span>
              </td>
            </tr>
            <tr>
              <td style="padding:14px 20px;border-bottom:1px solid #1e2a3a;">
                <span style="font-size:11px;font-weight:700;color:#475569;text-transform:uppercase;letter-spacing:0.1em;">IP Address</span><br/>
                <span style="font-size:14px;color:#e2e8f0;">{ip}</span>
              </td>
            </tr>
            <tr>
              <td style="padding:14px 20px;">
                <span style="font-size:11px;font-weight:700;color:#475569;text-transform:uppercase;letter-spacing:0.1em;">Device / Browser</span><br/>
                <span style="font-size:13px;color:#94a3b8;">{user_agent[:120] if user_agent else "Unknown"}</span>
              </td>
            </tr>
          </table>
          <div style="background:#7c1d1d22;border:1px solid #991b1b44;border-radius:12px;padding:16px 20px;margin-bottom:24px;">
            <p style="margin:0;font-size:13px;color:#fca5a5;line-height:1.6;">
              <strong>Not you?</strong> Change your password immediately and contact support.
              Someone may have access to your account.
            </p>
          </div>
          <table cellpadding="0" cellspacing="0">
            <tr><td style="background:#256af4;border-radius:10px;">
              <a href="{settings.app_url.rstrip('/')}/auth/forgot-password"
                 style="display:inline-block;padding:13px 32px;font-size:13px;font-weight:700;color:#fff;text-decoration:none;letter-spacing:0.08em;text-transform:uppercase;">
                Secure My Account
              </a>
            </td></tr>
          </table>
        </td></tr>
        {_email_footer(settings.app_url)}
      </table>
    </td></tr>
  </table>
</body>
</html>"""
    return _send(to_email, "New sign-in to your OrbixAPI account", html_body, "login notification",
                 sender=f"OrbixAPI <{settings.from_email}>")


def send_welcome_email(to_email: str, username: str) -> bool:
    """Welcome email sent after email address is verified."""
    dashboard_url = f"{settings.app_url.rstrip('/')}/dashboard"
    docs_url = f"{settings.app_url.rstrip('/')}/docs"
    html_body = f"""
<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/></head>
<body style="margin:0;padding:0;background:#080b11;font-family:'Segoe UI',Helvetica,Arial,sans-serif;color:#e2e8f0;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#080b11;padding:40px 0;">
    <tr><td align="center">
      <table width="560" cellpadding="0" cellspacing="0" style="background:#0d1117;border:1px solid #1e2a3a;border-radius:16px;overflow:hidden;max-width:560px;">
        {_email_header()}
        <tr><td style="padding:32px 40px;">
          <h1 style="margin:0 0 8px;font-size:22px;font-weight:700;color:#fff;">Welcome to OrbixAPI, {username}!</h1>
          <p style="margin:0 0 24px;font-size:14px;color:#94a3b8;line-height:1.6;">
            Your account is verified and ready. Turn any SQL database into a queryable REST API in under a minute.
          </p>
          <table cellpadding="0" cellspacing="0" width="100%" style="margin-bottom:24px;">
            {"".join(f'''<tr><td style="padding:12px 0;border-bottom:1px solid #1e2a3a;">
              <table cellpadding="0" cellspacing="0"><tr>
                <td style="width:36px;height:36px;background:{bg};border-radius:8px;text-align:center;vertical-align:middle;font-size:16px;">{icon}</td>
                <td style="padding-left:14px;">
                  <span style="font-size:13px;font-weight:600;color:#e2e8f0;">{title}</span><br/>
                  <span style="font-size:12px;color:#64748b;">{desc}</span>
                </td>
              </tr></table>
            </td></tr>''' for icon, bg, title, desc in [
              ("🔗", "#1e3a5f", "Connect a database", "PostgreSQL, MySQL, or SQL Server"),
              ("⚡", "#1e2a3a", "Generate an API", "Pick a table — get a REST endpoint instantly"),
              ("📦", "#1a2e1a", "Export as JSON, CSV, or Parquet", "Our Parquet export is a key differentiator"),
            ])}
          </table>
          <table cellpadding="0" cellspacing="0" style="margin-bottom:12px;">
            <tr><td style="background:#256af4;border-radius:10px;">
              <a href="{dashboard_url}"
                 style="display:inline-block;padding:13px 32px;font-size:13px;font-weight:700;color:#fff;text-decoration:none;letter-spacing:0.08em;text-transform:uppercase;">
                Go to Dashboard
              </a>
            </td></tr>
          </table>
          <p style="margin:16px 0 0;font-size:12px;color:#475569;">
            Need help? Read the <a href="{docs_url}" style="color:#256af4;">documentation</a> or reply to this email.
          </p>
        </td></tr>
        {_email_footer(settings.app_url)}
      </table>
    </td></tr>
  </table>
</body>
</html>"""
    return _send(to_email, "Welcome to OrbixAPI — you're all set!", html_body, "welcome email",
                 sender=f"OrbixAPI <{settings.from_email}>")


def send_password_changed_email(to_email: str, username: str, ip: str, timestamp: str) -> bool:
    """Security notification: password was successfully changed."""
    html_body = f"""
<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/></head>
<body style="margin:0;padding:0;background:#080b11;font-family:'Segoe UI',Helvetica,Arial,sans-serif;color:#e2e8f0;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#080b11;padding:40px 0;">
    <tr><td align="center">
      <table width="560" cellpadding="0" cellspacing="0" style="background:#0d1117;border:1px solid #1e2a3a;border-radius:16px;overflow:hidden;max-width:560px;">
        {_email_header()}
        <tr><td style="padding:32px 40px;">
          <h1 style="margin:0 0 8px;font-size:22px;font-weight:700;color:#fff;">Your password was changed</h1>
          <p style="margin:0 0 24px;font-size:14px;color:#94a3b8;line-height:1.6;">
            Hi <strong style="color:#e2e8f0;">{username}</strong>, the password for your OrbixAPI account was successfully changed.
          </p>
          <table cellpadding="0" cellspacing="0" width="100%" style="margin-bottom:24px;background:#080b11;border:1px solid #1e2a3a;border-radius:12px;overflow:hidden;">
            <tr>
              <td style="padding:14px 20px;border-bottom:1px solid #1e2a3a;">
                <span style="font-size:11px;font-weight:700;color:#475569;text-transform:uppercase;letter-spacing:0.1em;">Time</span><br/>
                <span style="font-size:14px;color:#e2e8f0;">{timestamp}</span>
              </td>
            </tr>
            <tr>
              <td style="padding:14px 20px;">
                <span style="font-size:11px;font-weight:700;color:#475569;text-transform:uppercase;letter-spacing:0.1em;">IP Address</span><br/>
                <span style="font-size:14px;color:#e2e8f0;">{ip}</span>
              </td>
            </tr>
          </table>
          <div style="background:#7c1d1d22;border:1px solid #991b1b44;border-radius:12px;padding:16px 20px;margin-bottom:24px;">
            <p style="margin:0;font-size:13px;color:#fca5a5;line-height:1.6;">
              <strong>Didn't do this?</strong> Your account may be compromised. Contact support immediately.
            </p>
          </div>
          <table cellpadding="0" cellspacing="0">
            <tr><td style="background:#256af4;border-radius:10px;">
              <a href="{settings.app_url.rstrip('/')}/auth/login"
                 style="display:inline-block;padding:13px 32px;font-size:13px;font-weight:700;color:#fff;text-decoration:none;letter-spacing:0.08em;text-transform:uppercase;">
                Sign In to OrbixAPI
              </a>
            </td></tr>
          </table>
        </td></tr>
        {_email_footer(settings.app_url)}
      </table>
    </td></tr>
  </table>
</body>
</html>"""
    return _send(to_email, "Your OrbixAPI password was changed", html_body, "password changed notification",
                 sender=f"OrbixAPI <{settings.from_email}>")


def send_signup_attempted_email(to_email: str) -> bool:
    """
    Notify the owner of an existing email that someone attempted to sign up
    using their address. Sent in lieu of returning "email already exists" to
    the form — so the signup endpoint is identical for new vs. existing emails
    (no enumeration oracle), and the real owner still learns about it via mail.
    """
    login_url  = f"{settings.app_url.rstrip('/')}/auth/login"
    reset_url  = f"{settings.app_url.rstrip('/')}/auth/forgot-password"
    html_body = f"""
<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/></head>
<body style="margin:0;padding:0;background:#080b11;font-family:'Segoe UI',Helvetica,Arial,sans-serif;color:#e2e8f0;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#080b11;padding:40px 0;">
    <tr><td align="center">
      <table width="560" cellpadding="0" cellspacing="0" style="background:#0d1117;border:1px solid #1e2a3a;border-radius:16px;overflow:hidden;max-width:560px;">
        {_email_header()}
        <tr><td style="padding:32px 40px;">
          <h1 style="margin:0 0 8px;font-size:22px;font-weight:700;color:#fff;">Someone tried to sign up with your email</h1>
          <p style="margin:0 0 24px;font-size:14px;color:#94a3b8;line-height:1.6;">
            We received a sign-up attempt for an OrbixAPI account using
            <strong style="color:#e2e8f0;">{to_email}</strong>, but an account with this
            email already exists.
          </p>

          <p style="margin:0 0 16px;font-size:14px;color:#94a3b8;line-height:1.6;">
            <strong style="color:#e2e8f0;">If this was you</strong> — you already have an account.
            Just sign in below; no further action needed.
          </p>

          <table cellpadding="0" cellspacing="0" style="margin-bottom:20px;">
            <tr><td style="background:#256af4;border-radius:10px;">
              <a href="{login_url}"
                 style="display:inline-block;padding:13px 32px;font-size:13px;font-weight:700;color:#fff;text-decoration:none;letter-spacing:0.08em;text-transform:uppercase;">
                Sign In
              </a>
            </td></tr>
          </table>

          <p style="margin:24px 0 12px;font-size:14px;color:#94a3b8;line-height:1.6;">
            <strong style="color:#e2e8f0;">If this wasn't you</strong> — someone may be
            checking whether you have an OrbixAPI account. Your account is safe (no one
            was let in), but as a precaution we recommend resetting your password:
          </p>

          <table cellpadding="0" cellspacing="0">
            <tr><td style="border:1px solid #1e2a3a;border-radius:10px;">
              <a href="{reset_url}"
                 style="display:inline-block;padding:12px 28px;font-size:13px;font-weight:600;color:#94a3b8;text-decoration:none;letter-spacing:0.08em;text-transform:uppercase;">
                Reset Password
              </a>
            </td></tr>
          </table>

          <div style="border-top:1px solid #1e2a3a;padding-top:20px;margin-top:28px;">
            <p style="margin:0;font-size:12px;color:#475569;line-height:1.6;">
              You're receiving this because there's an OrbixAPI account tied to {to_email}.
              We don't share which addresses have accounts publicly — this email is the only place that information appears.
            </p>
          </div>
        </td></tr>
        {_email_footer(settings.app_url)}
      </table>
    </td></tr>
  </table>
</body>
</html>"""
    return _send(to_email, "Sign-up attempt on your OrbixAPI account", html_body,
                 "signup-attempted notification",
                 sender=f"OrbixAPI <{settings.from_email}>")
