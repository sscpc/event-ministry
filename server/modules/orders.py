"""MODULE: order management.

Orders and tickets are separate records. An order is created *pending* with a time-limited stock reservation;
tickets are only ever created by `issue_tickets`, which the payment service calls after a verified payment.
"""
import secrets

from ..db import utcnow
from ..security import audit
from ..util import random_id
from . import legal, numbering, qrcodes
from .ticket_config import taken_count
from datetime import datetime, timedelta, timezone


class OrderError(ValueError):
    pass


def _in_minutes(m):
    return (datetime.now(timezone.utc) + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")


def expire_stale(db):
    """Release reservations whose payment window passed without a verified payment."""
    db.execute("UPDATE orders SET status='expired' WHERE status='pending_payment' AND reserved_until <= ?", (utcnow(),))


def create_order(db, cfg, event, quote, buyer: dict, attendees: dict, idem_key: str, ip: str):
    """Atomically re-check stock and create a pending order. `attendees` = {category_id: [(name, email), ...]}.
    Re-submitting the same idempotency key returns the existing order instead of creating a duplicate."""
    existing = db.one("SELECT * FROM orders WHERE idempotency_key=?", (idem_key,))
    if existing:
        return existing, False
    with db.tx():
        existing = db.one("SELECT * FROM orders WHERE idempotency_key=?", (idem_key,))
        if existing:
            return existing, False
        expire_stale(db)
        now = utcnow()
        for ln in quote.lines:                                         # authoritative stock check under the write lock
            cat = db.one("SELECT * FROM ticket_categories WHERE id=?", (ln.category_id,))
            if cat["status"] != "active" or cat["price_minor"] != ln.unit_price_minor:
                raise OrderError(f"{ln.name} changed while you were checking out. Please review your selection.")
            if cat["quantity_total"] - taken_count(db, ln.category_id, now) < ln.quantity:
                raise OrderError(f"Sorry, {ln.name} just sold out or has fewer tickets left than you selected.")
        public_id = "EMO-" + random_id(8)
        oid = db.execute(
            """INSERT INTO orders (public_id,event_id,buyer_name,buyer_email,buyer_phone,status,currency,subtotal_minor,fee_minor,
               total_minor,access_token,idempotency_key,reserved_until,created_at,ip,consent_at,consent_version,customer_id) VALUES (?,?,?,?,?,'pending_payment',?,?,?,?,?,?,?,?,?,?,?,?)""",
            (public_id, event["id"], buyer["name"], buyer["email"], buyer["phone"], quote.currency, quote.subtotal_minor,
             quote.fee_minor, quote.total_minor, secrets.token_urlsafe(24), idem_key,
             _in_minutes(cfg.reservation_minutes), now, ip,
             now if buyer.get("consent") else None, legal.LEGAL_VERSION if buyer.get("consent") else None, buyer.get("customer_id"))).lastrowid
        for ln in quote.lines:
            iid = db.execute("INSERT INTO order_items (order_id,category_id,category_name,unit_price_minor,quantity,line_total_minor) VALUES (?,?,?,?,?,?)",
                             (oid, ln.category_id, ln.name, ln.unit_price_minor, ln.quantity, ln.line_total_minor)).lastrowid
            people = attendees.get(ln.category_id, [])
            for pos in range(ln.quantity):
                name, email = people[pos] if pos < len(people) else (buyer["name"], None)
                db.execute("INSERT INTO order_attendees (order_item_id,position,name,email) VALUES (?,?,?,?)", (iid, pos + 1, name, email))
        audit("order.created", "order", public_id, {"total_minor": quote.total_minor, "tickets": quote.ticket_count}, actor="buyer", db=db)
    return db.one("SELECT * FROM orders WHERE id=?", (oid,)), True


def issue_tickets(db, cfg, order):
    """Create one ticket per purchased seat. Runs only inside the payment service's transaction, after the
    payment has been verified. Idempotent: an order that already has tickets gets none added."""
    if not db._depth:
        raise OrderError("issue_tickets() must run inside a transaction")
    if db.scalar("SELECT COUNT(*) FROM tickets WHERE order_id=?", (order["id"],)):
        return []
    event = db.one("SELECT * FROM events WHERE id=?", (order["event_id"],))
    issued = []
    for item in db.all("SELECT * FROM order_items WHERE order_id=? ORDER BY id", (order["id"],)):
        for att in db.all("SELECT * FROM order_attendees WHERE order_item_id=? ORDER BY position", (item["id"],)):
            number, yymmdd, seq = numbering.allocate(db, event)
            tid = db.execute(
                """INSERT INTO tickets (ticket_number,order_id,order_item_id,event_id,category_id,category_name,attendee_name,attendee_email,
                   qr_token,number_date,seq,issued_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (number, order["id"], item["id"], event["id"], item["category_id"], item["category_name"], att["name"], att["email"],
                 qrcodes.new_token(cfg.secret_key), yymmdd, seq, utcnow())).lastrowid
            issued.append(number)
    audit("tickets.issued", "order", order["public_id"], {"count": len(issued), "numbers": issued}, actor="system", db=db)
    return issued


# ------------------------------------------------------------------ queries
def get_by_public_id(db, public_id):
    return db.one("SELECT * FROM orders WHERE public_id=?", (public_id,))


def order_items(db, order_id):
    return db.all("SELECT * FROM order_items WHERE order_id=? ORDER BY id", (order_id,))


def order_tickets(db, order_id):
    return db.all("SELECT * FROM tickets WHERE order_id=? ORDER BY ticket_number", (order_id,))


def order_payments(db, order_id):
    return db.all("SELECT * FROM payments WHERE order_id=? ORDER BY id", (order_id,))


def lookup(db, public_id: str, email: str):
    o = db.one("SELECT * FROM orders WHERE public_id=? AND lower(buyer_email)=lower(?)", ((public_id or "").strip().upper(), (email or "").strip()))
    return o
