"""Low-stock / near-expiry email alerts (SMTP).

Configure with environment variables: SMTP_HOST, SMTP_PORT (default 587; 465 = SSL), SMTP_USER,
SMTP_PASSWORD, SMTP_FROM, ALERT_TO.  Send from the dashboard button or via cron:  python alerts.py
"""
import os
import smtplib
from email.message import EmailMessage
import reports
from utils import ValidationError


def build_message(db, today=None):
    low, exp = reports.low_stock(db), reports.expiring(db, today)
    if low.empty and exp.empty:
        return None
    lines = ["GreenLeaf Grocers - stock alert", "", f"LOW STOCK ({len(low)})"]
    lines += [f"  - {r.name}: {r.stock_qty} left (reorder at {r.reorder_level})" for r in low.itertuples()]
    lines += ["", f"EXPIRING WITHIN 15 DAYS ({len(exp)})"]
    lines += [f"  - {r.name}: {r.expiry_date} ({'EXPIRED' if r.days_left < 0 else f'{r.days_left} days left'})"
              for r in exp.itertuples()]
    return "\n".join(lines)


def send_alert(db, today=None, smtp_cls=None):
    host, to = os.environ.get("SMTP_HOST"), os.environ.get("ALERT_TO")
    if not host or not to:
        raise ValidationError("Email is not configured. Set the SMTP_HOST and ALERT_TO environment variables.")
    body = build_message(db, today)
    if body is None:
        return "No low-stock or expiring items, so no email was sent."
    port, user = int(os.environ.get("SMTP_PORT", 587)), os.environ.get("SMTP_USER")
    msg = EmailMessage()
    msg["Subject"], msg["To"] = "GreenLeaf Grocers: stock alert", to
    msg["From"] = os.environ.get("SMTP_FROM", user or "alerts@greenleaf.local")
    msg.set_content(body)
    ssl_mode = port == 465
    with (smtp_cls or (smtplib.SMTP_SSL if ssl_mode else smtplib.SMTP))(host, port, timeout=15) as s:
        if not ssl_mode:
            s.starttls()
        if user:
            s.login(user, os.environ.get("SMTP_PASSWORD", ""))
        s.send_message(msg)
    return f"Alert email sent to {to}."


if __name__ == "__main__":
    from database import connect
    base = os.path.dirname(os.path.abspath(__file__))
    print(send_alert(connect(os.environ.get("DATABASE", os.path.join(base, "greenleaf.db")))))
