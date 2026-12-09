"""MODULE: email delivery.

Emails are written to `email_outbox` in the same transaction that issues the tickets, then delivered by SMTP.
If SMTP is not configured they stay 'pending' (never reported as sent) and go out once it is; the admin
dashboard shows the queue and can retry.
"""
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from html import escape

from ..db import utcnow
from ..util import fmt_money, nice_date


def order_url(cfg, order, path=""):
    return f"{cfg.base_url}/orders/{order['public_id']}{path}?t={order['access_token']}"


def queue_confirmation(db, cfg, order):
    ev = db.one("SELECT * FROM events WHERE id=?", (order["event_id"],))
    tickets = db.all("SELECT * FROM tickets WHERE order_id=? ORDER BY ticket_number", (order["id"],))
    page = order_url(cfg, order)
    zip_url = order_url(cfg, order, "/tickets.zip")
    lines_txt, lines_html = [], []
    for t in tickets:
        u = f"{cfg.base_url}/orders/{order['public_id']}/tickets/{t['ticket_number']}.pdf?t={order['access_token']}"
        who = f" - {t['attendee_name']}" if t["attendee_name"] else ""
        lines_txt.append(f"  {t['ticket_number']} ({t['category_name']}){who}\n  {u}")
        lines_html.append(f'<li style="margin:0 0 10px"><b>{escape(t["ticket_number"])}</b> &middot; {escape(t["category_name"])}{escape(who)}<br>'
                          f'<a href="{escape(u)}">Download PDF ticket</a></li>')
    when = f"{nice_date(ev['event_date'])}, {ev['event_time']}"
    subject = f"Your tickets for {ev['name']} (order {order['public_id']})"
    text = (f"Hi {order['buyer_name']},\n\nThank you - your payment of {fmt_money(order['total_minor'], order['currency'])} was received.\n\n"
            f"Event: {ev['name']}\nWhen: {when}\nVenue: {ev['venue']}\nOrder: {order['public_id']}\n\n"
            f"Your tickets:\n" + "\n\n".join(lines_txt) +
            (f"\n\nAll tickets in one ZIP: {zip_url}" if len(tickets) > 1 else "") +
            f"\n\nView your order any time: {page}\n\nEach QR code works for one entry only. Do not share your ticket links publicly.\n\n- Event Ministry\n")
    html = (f'<div style="font-family:Arial,sans-serif;color:#111;max-width:560px"><h2 style="margin:0 0 8px">You are going to {escape(ev["name"])}</h2>'
            f'<p>Hi {escape(order["buyer_name"])}, your payment of <b>{escape(fmt_money(order["total_minor"], order["currency"]))}</b> was received.</p>'
            f'<p><b>{escape(when)}</b><br>{escape(ev["venue"])}<br>Order {escape(order["public_id"])}</p>'
            f'<h3>Your tickets</h3><ul style="padding-left:18px">{"".join(lines_html)}</ul>'
            + (f'<p><a href="{escape(zip_url)}">Download all tickets (ZIP)</a></p>' if len(tickets) > 1 else "")
            + f'<p><a href="{escape(page)}">View your order</a></p>'
            '<p style="color:#555;font-size:13px">Each QR code works for one entry only. Do not share your ticket links publicly.</p></div>')
    db.execute("INSERT INTO email_outbox (order_id,kind,to_email,subject,body_text,body_html,created_at) VALUES (?,?,?,?,?,?,?)",
               (order["id"], "order_confirmation", order["buyer_email"], subject, text, html, utcnow()))


def smtp_configured(cfg):
    return bool(cfg.smtp_host)


def _send(cfg, row):
    msg = EmailMessage()
    msg["From"] = cfg.mail_from
    msg["To"] = row["to_email"]
    msg["Subject"] = row["subject"]
    msg.set_content(row["body_text"])
    msg.add_alternative(row["body_html"], subtype="html")
    if cfg.smtp_security == "ssl":
        s = smtplib.SMTP_SSL(cfg.smtp_host, cfg.smtp_port, timeout=15, context=ssl.create_default_context())
    else:
        s = smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=15)
        if cfg.smtp_security == "starttls":
            s.starttls(context=ssl.create_default_context())
    try:
        if cfg.smtp_user:
            s.login(cfg.smtp_user, cfg.smtp_password)
        s.send_message(msg, from_addr=parseaddr(cfg.mail_from)[1])
    finally:
        try:
            s.quit()
        except Exception:
            pass


def deliver_pending(db, cfg, limit=20):
    """Try to send queued mail. Returns (sent, failed, skipped_no_smtp)."""
    rows = db.all("SELECT * FROM email_outbox WHERE status='pending' AND attempts < 5 ORDER BY id LIMIT ?", (limit,))
    if not rows:
        return 0, 0, 0
    if not smtp_configured(cfg):
        return 0, 0, len(rows)
    sent = failed = 0
    for r in rows:
        try:
            _send(cfg, r)
            db.execute("UPDATE email_outbox SET status='sent', sent_at=?, attempts=attempts+1, last_error=NULL WHERE id=?", (utcnow(), r["id"]))
            sent += 1
        except Exception as e:
            attempts = r["attempts"] + 1
            db.execute("UPDATE email_outbox SET attempts=?, last_error=?, status=? WHERE id=?",
                       (attempts, f"{type(e).__name__}: {e}"[:300], "failed" if attempts >= 5 else "pending", r["id"]))
            failed += 1
    return sent, failed, 0


def queue_plain(db, to_email, subject, text, order_id=None, kind="admin_notice"):
    """Plain-text email (admin alerts, password resets). Sent by the same outbox worker; stays 'pending' without SMTP."""
    from html import escape as _e
    db.execute("INSERT INTO email_outbox (order_id,kind,to_email,subject,body_text,body_html,created_at) VALUES (?,?,?,?,?,?,?)",
               (order_id, kind, to_email, subject, text, "<pre style=\"font-family:Arial,sans-serif;white-space:pre-wrap\">" + _e(text) + "</pre>", utcnow()))
