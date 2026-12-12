"""MODULE: personal data handling - subject access export, erasure/anonymisation, retention.

Principles: collect only what the sale needs (name, email, phone, attendee names); keep the *financial* record of a paid
order for the retention period, but remove the person from it on request or when the period ends; never touch rows that are
needed to honour a ticket that is still valid and unpaid reservations still open.
Nothing here is legal advice - the periods are configuration (see README "Privacy & legal readiness")."""
import hashlib
import json
from datetime import datetime, timedelta, timezone

from ..db import utcnow


def _ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def email_hash(email):
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()[:16]


def find_orders(db, email):
    email = email.strip().lower()
    return db.all("""SELECT DISTINCT o.* FROM orders o LEFT JOIN tickets t ON t.order_id=o.id
                     WHERE lower(o.buyer_email)=? OR lower(t.attendee_email)=? ORDER BY o.id""", (email, email))


def export_subject(db, email):
    """Everything we hold about an email address, as plain data (no secrets, no tokens, no gateway internals)."""
    email = email.strip().lower()
    out = {"subject": email, "generated_at": utcnow(), "orders": [], "queued_emails": []}
    for o in find_orders(db, email):
        ev = db.one("SELECT name,event_date FROM events WHERE id=?", (o["event_id"],))
        out["orders"].append({
            "order": o["public_id"], "event": ev["name"], "event_date": ev["event_date"], "status": o["status"], "created_at": o["created_at"], "paid_at": o["paid_at"],
            "total": f"{o['total_minor'] / 100:.2f} {o['currency']}", "buyer_name": o["buyer_name"], "buyer_email": o["buyer_email"], "buyer_phone": o["buyer_phone"],
            "consent_at": o["consent_at"], "consent_version": o["consent_version"], "anonymised_at": o["anonymised_at"],
            "tickets": [{"number": t["ticket_number"], "category": t["category_name"], "attendee_name": t["attendee_name"], "attendee_email": t["attendee_email"],
                         "status": t["status"], "checked_in_at": t["redeemed_at"]} for t in db.all("SELECT * FROM tickets WHERE order_id=? ORDER BY id", (o["id"],))]})
    for r in db.all("SELECT kind,subject,status,created_at,sent_at FROM email_outbox WHERE lower(to_email)=? ORDER BY id", (email,)):
        out["queued_emails"].append(dict(r))
    acct = db.one("SELECT name,email,phone,email_verified_at,consent_at,consent_version,created_at,last_login_at FROM customers WHERE lower(email)=?", (email,))
    out["customer_account"] = dict(acct) if acct else None
    out["inquiries"] = [dict(r) for r in db.all("SELECT * FROM inquiries WHERE lower(email)=? ORDER BY id", (email,))]
    return out


def export_json(db, email):
    return json.dumps(export_subject(db, email), indent=2, ensure_ascii=False)


def _anonymise_order(db, o):
    placeholder = f"erased-{o['id']}@erased.invalid"
    db.execute("UPDATE orders SET buyer_name='Erased', buyer_email=?, buyer_phone='', ip=NULL, access_token=?, anonymised_at=? WHERE id=?",
               (placeholder, hashlib.sha256(f"{o['access_token']}{utcnow()}".encode()).hexdigest()[:40], utcnow(), o["id"]))
    n = db.execute("UPDATE tickets SET attendee_name='Erased', attendee_email=NULL, pdf_path=NULL, pdf_sha256=NULL WHERE order_id=?", (o["id"],)).rowcount
    db.execute("UPDATE email_outbox SET to_email=?, subject='(erased)', body_text='', body_html='' WHERE order_id=?", (placeholder, o["id"]))
    return n


def erase_subject(db, email, by="system"):
    """Anonymise every order connected to this email. Open (unpaid, still reserved) orders are skipped and reported.
    Financial amounts, ticket numbers and check-in times stay so the books and gate records remain consistent."""
    from .. import security
    email = email.strip().lower()
    done, skipped, tickets = [], [], 0
    with db.tx():
        db.execute("DELETE FROM inquiries WHERE lower(email)=?", (email,))
        db.execute("DELETE FROM customers WHERE lower(email)=?", (email,))           # visitor account (orders keep only the anonymised record)
        for o in find_orders(db, email):
            if o["anonymised_at"]:
                continue
            if o["status"] == "pending_payment" and (o["reserved_until"] or "") > utcnow():
                skipped.append(o["public_id"]); continue
            tickets += _anonymise_order(db, o); done.append(o["public_id"])
        db.execute("UPDATE email_outbox SET to_email='erased@erased.invalid', subject='(erased)', body_text='', body_html='' WHERE lower(to_email)=?", (email,))
        security.audit("privacy.erased", "privacy", email_hash(email), {"orders": done, "skipped_open": skipped, "tickets": tickets, "by": by}, db=db, actor=by)
    return {"orders": done, "skipped_open": skipped, "tickets": tickets}


def apply_retention(db, cfg, dry_run=False):
    """Apply the retention policy. Returns counts. Safe to run daily."""
    cut_unpaid, cut_paid = _ago(cfg.retain_unpaid_days), _ago(cfg.retain_paid_days)
    unpaid = db.all("""SELECT * FROM orders WHERE anonymised_at IS NULL AND created_at<? AND
                       (status IN ('failed','cancelled','expired') OR (status='pending_payment' AND reserved_until<?))""", (cut_unpaid, utcnow()))
    paid = db.all("""SELECT o.* FROM orders o JOIN events e ON e.id=o.event_id WHERE o.anonymised_at IS NULL AND o.status IN ('paid','refunded','paid_unfulfilled')
                     AND e.event_date<? AND o.created_at<?""", (cut_paid[:10], cut_paid))
    res = {"unpaid_orders": len(unpaid), "paid_orders": len(paid)}
    res["emails"] = db.scalar("SELECT COUNT(*) FROM email_outbox WHERE status='sent' AND sent_at<? AND body_text!=''", (_ago(cfg.retain_email_days),))
    res["scans"] = db.scalar("SELECT COUNT(*) FROM ticket_scans WHERE created_at<? AND presented!='-'", (_ago(cfg.retain_scan_days),))
    res["password_resets"] = db.scalar("SELECT COUNT(*) FROM password_resets WHERE created_at<?", (_ago(7),))
    res["notifications"] = db.scalar("SELECT COUNT(*) FROM notifications WHERE read_at IS NOT NULL AND created_at<?", (_ago(90),))
    if dry_run:
        return res
    from .. import security
    with db.tx():
        for o in unpaid + paid:
            _anonymise_order(db, o)
        db.execute("UPDATE email_outbox SET body_text='', body_html='', subject='(expired)' WHERE status='sent' AND sent_at<? AND body_text!=''", (_ago(cfg.retain_email_days),))
        db.execute("UPDATE ticket_scans SET presented='-' WHERE created_at<? AND presented!='-'", (_ago(cfg.retain_scan_days),))
        db.execute("DELETE FROM password_resets WHERE created_at<?", (_ago(7),))
        db.execute("DELETE FROM notifications WHERE read_at IS NOT NULL AND created_at<?", (_ago(90),))
        security.audit("privacy.retention_run", "privacy", None, res, db=db, actor="system")
    return res
