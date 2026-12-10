"""MODULE: payment processing.

The ONLY code path that turns an order into issued tickets. It runs after a gateway event has been
authenticated (signed webhook, or a server-to-server verification call) and cross-checked against the order:

  * signature valid                      * payment reference known and tied to this order
  * amount and currency equal the order  * replays ignored (payment_events unique key)
  * stock still available if the reservation lapsed (otherwise: paid_unfulfilled -> refund by hand)

Nothing in here (or anywhere else) trusts the browser's return from the gateway as proof of payment.
"""
from ..db import utcnow
from ..payments import REGISTRY, active_gateway
from ..payments.base import GatewayError
from ..security import audit
from ..util import random_id
from . import emailer, finance, notify, orders, settings as site_settings
from .ticket_config import taken_count


class PaymentError(RuntimeError):
    pass


def start_payment(db, cfg, order, event):
    """Create a payment attempt and ask the gateway for a hosted checkout. Returns a StartResult."""
    gw = active_gateway(cfg)
    if not gw:
        raise PaymentError("Online payment is not available yet.")
    with db.tx():
        orders.expire_stale(db)
        order = db.one("SELECT * FROM orders WHERE id=?", (order["id"],))
        if order["status"] in ("failed", "cancelled", "expired"):         # retry: re-reserve the seats if they are still free
            now = utcnow()
            for it in orders.order_items(db, order["id"]):
                cat = db.one("SELECT * FROM ticket_categories WHERE id=?", (it["category_id"],))
                if cat["status"] != "active" or cat["quantity_total"] - taken_count(db, it["category_id"], now) < it["quantity"]:
                    raise PaymentError("Those tickets are no longer available. Please start a new order.")
            db.execute("UPDATE orders SET status='pending_payment', reserved_until=? WHERE id=?", (orders._in_minutes(cfg.reservation_minutes), order["id"]))
            order = db.one("SELECT * FROM orders WHERE id=?", (order["id"],))
        if order["status"] != "pending_payment":
            raise PaymentError("This order can no longer be paid. Please start a new order.")
        ref = f"{order['public_id']}-{random_id(6)}"
        pid = db.execute("INSERT INTO payments (order_id,gateway,gateway_ref,status,amount_minor,currency,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                         (order["id"], gw.name, ref, "initiated", order["total_minor"], order["currency"], utcnow(), utcnow())).lastrowid
        payment = db.one("SELECT * FROM payments WHERE id=?", (pid,))
    token = order["access_token"]
    urls = {"return": f"{cfg.base_url}/orders/{order['public_id']}?t={token}&from=gateway",
            "cancel": f"{cfg.base_url}/orders/{order['public_id']}?t={token}&from=cancel",
            "notify": f"{cfg.base_url}/webhooks/{gw.name}"}
    try:
        result = gw.start(cfg, order, payment, event, urls)
    except GatewayError as e:
        db.execute("UPDATE payments SET status='failed', updated_at=? WHERE id=?", (utcnow(), pid))
        audit("payment.start_failed", "order", order["public_id"], {"gateway": gw.name, "error": str(e)}, actor="system", db=db)
        raise PaymentError("We could not reach the payment provider. Please try again in a moment.") from e
    if result.gateway_txn_id:
        db.execute("UPDATE payments SET gateway_txn_id=?, updated_at=? WHERE id=?", (result.gateway_txn_id, utcnow(), pid))
    audit("payment.started", "order", order["public_id"], {"gateway": gw.name, "ref": ref}, actor="system", db=db)
    return result


def _hour_ago():
    from ..security import datetime_ago
    return datetime_ago(3600)


def handle_webhook(db, cfg, gateway_name, headers, body: bytes):
    """Returns (http_status, text, order_id_or_None). 400 = rejected signature; 5xx lets the gateway retry."""
    gw = REGISTRY.get(gateway_name)
    if not gw or not gw.configured(cfg):
        return 404, "unknown gateway", None
    ev = gw.parse_webhook(cfg, headers, body)
    if not ev.signature_valid:
        with db.tx():
            db.execute("INSERT INTO payment_events (gateway,event_key,gateway_ref,signature_valid,outcome,summary,created_at) VALUES (?,?,?,?,?,?,?)",
                       (gw.name, "invalid:" + random_id(12), ev.gateway_ref, 0, "rejected_signature", ev.summary[:200], utcnow()))
        from ..security import security_event
        n = db.scalar("SELECT COUNT(*) FROM payment_events WHERE signature_valid=0 AND created_at>?", (_hour_ago(),))
        security_event(db, "security.webhook_rejected", {"gateway": gw.name, "reason": ev.summary[:80]}, actor="anonymous", notify_admins=n >= 10,
                       title="Many payment notifications with invalid signatures in the last hour", link="/admin/payments?log=1")
        return 400, "invalid signature", None
    outcome, order_id = apply_event(db, cfg, gw.name, ev)
    return 200, outcome, order_id if outcome == "paid" else None


def reconcile_order(db, cfg, order):
    """Server-side verification: ask the gateway about this order's open payment attempts."""
    gw = active_gateway(cfg)
    if not gw or order["status"] not in ("pending_payment", "failed", "cancelled", "expired"):
        return None
    for p in db.all("SELECT * FROM payments WHERE order_id=? AND gateway=? AND status IN ('initiated','pending') ORDER BY id DESC", (order["id"], gw.name)):
        ev = gw.verify(cfg, p)
        if ev and ev.signature_valid and ev.status in ("paid", "failed", "cancelled"):
            outcome, oid = apply_event(db, cfg, gw.name, ev)
            if outcome == "paid":
                return oid
    return None


def _others_active(db, order_id, payment_id):
    return db.scalar("SELECT COUNT(*) FROM payments WHERE order_id=? AND id!=? AND status IN ('initiated','pending','paid')", (order_id, payment_id))


def apply_event(db, cfg, gateway_name, ev):
    """Apply an authenticated gateway event. Returns (outcome, order_id). Afterwards the finance ledger is brought up to date
    (separately, so bookkeeping can never undo or block a payment)."""
    outcome, order_id = _apply_event(db, cfg, gateway_name, ev)
    if order_id:
        finance.safe_sync_order(db, order_id)
    return outcome, order_id


def _apply_event(db, cfg, gateway_name, ev):
    with db.tx():
        if db.one("SELECT 1 FROM payment_events WHERE gateway=? AND event_key=?", (gateway_name, ev.event_key)):
            return "duplicate", None
        pay = db.one("SELECT * FROM payments WHERE gateway=? AND gateway_ref=?", (gateway_name, ev.gateway_ref or ""))
        outcome, order_id = "unknown_reference", None
        if pay:
            order = db.one("SELECT * FROM orders WHERE id=?", (pay["order_id"],))
            order_id = order["id"]
            outcome = _apply(db, cfg, order, pay, ev)
        db.execute("INSERT INTO payment_events (gateway,event_key,gateway_ref,signature_valid,outcome,summary,created_at) VALUES (?,?,?,?,?,?,?)",
                   (gateway_name, ev.event_key, ev.gateway_ref, 1, outcome, ev.summary[:200], utcnow()))
        return outcome, order_id


def _set_payment(db, pay, status, txn=None):
    db.execute("UPDATE payments SET status=?, gateway_txn_id=COALESCE(?,gateway_txn_id), updated_at=? WHERE id=?", (status, txn, utcnow(), pay["id"]))


def _apply(db, cfg, order, pay, ev):
    ref = order["public_id"]
    if ev.status == "paid":
        if ev.amount_minor != pay["amount_minor"] or (ev.currency or "") != pay["currency"]:
            _set_payment(db, pay, "amount_mismatch")
            audit("payment.amount_mismatch", "order", ref, {"expected": pay["amount_minor"], "got": ev.amount_minor, "currency": ev.currency}, actor="system", db=db)
            notify.add(db, "payment_alert", f"Payment amount mismatch on {ref}", "No tickets were issued. Check the payment with your provider.", f"/admin/orders/{order['id']}")
            return "amount_mismatch"
        if ev.txn_id and db.one("SELECT 1 FROM payments WHERE gateway=? AND gateway_txn_id=? AND id!=?", (pay["gateway"], ev.txn_id, pay["id"])):
            audit("payment.txn_reuse", "order", ref, {"txn": ev.txn_id}, actor="system", db=db)
            return "txn_reuse"
        if pay["status"] == "paid":
            return "already_paid"
        _set_payment(db, pay, "paid", ev.txn_id)
        if order["status"] == "paid":                                   # a second, separate payment for an already-paid order
            audit("payment.duplicate_paid", "order", ref, {"payment_ref": pay["gateway_ref"]}, actor="system", db=db)
            return "duplicate_payment"
        now = utcnow()
        held = order["status"] == "pending_payment" and order["reserved_until"] > now
        if not held:                                                    # reservation lapsed: is the stock still there?
            for it in orders.order_items(db, order["id"]):
                cat = db.one("SELECT * FROM ticket_categories WHERE id=?", (it["category_id"],))
                if cat["quantity_total"] - taken_count(db, it["category_id"], now) < it["quantity"]:
                    db.execute("UPDATE orders SET status='paid_unfulfilled', paid_at=? WHERE id=?", (now, order["id"]))
                    audit("order.paid_unfulfilled", "order", ref, {"reason": "stock gone after reservation expired - refund required"}, actor="system", db=db)
                    notify.add(db, "payment_alert", f"Paid but sold out: {ref}", "Payment arrived after the reservation lapsed and the tickets sold out. Refund this order.", f"/admin/orders/{order['id']}")
                    return "paid_unfulfilled"
        db.execute("UPDATE orders SET status='paid', paid_at=? WHERE id=?", (now, order["id"]))
        paid_order = db.one("SELECT * FROM orders WHERE id=?", (order["id"],))
        audit("payment.verified", "order", ref, {"gateway": pay["gateway"], "payment_ref": pay["gateway_ref"]}, actor="system", db=db)
        orders.issue_tickets(db, cfg, paid_order)
        emailer.queue_confirmation(db, cfg, paid_order)
        notify.booking_paid(db, cfg, paid_order, site_settings.load(db))
        return "paid"
    if ev.status in ("failed", "cancelled"):
        if pay["status"] != "paid":
            _set_payment(db, pay, ev.status)
            if order["status"] == "pending_payment" and not _others_active(db, order["id"], pay["id"]):
                db.execute("UPDATE orders SET status=? WHERE id=?", (ev.status, order["id"]))
            audit("payment." + ev.status, "order", ref, {"payment_ref": pay["gateway_ref"]}, actor="system", db=db)
            notify.add(db, "payment", f"Payment {ev.status} for {ref}", "", f"/admin/orders/{order['id']}")
        return ev.status
    if ev.status == "pending":
        if pay["status"] not in ("paid", "refunded"):
            _set_payment(db, pay, "pending", ev.txn_id)
        return "pending"
    if ev.status == "refunded":
        _set_payment(db, pay, "refunded")
        if order["status"] == "paid":
            db.execute("UPDATE orders SET status='refunded' WHERE id=?", (order["id"],))
            db.execute("UPDATE tickets SET status='void' WHERE order_id=? AND status='valid'", (order["id"],))
            audit("order.refunded_by_gateway", "order", ref, {"payment_ref": pay["gateway_ref"]}, actor="system", db=db)
            notify.add(db, "payment_alert", f"Gateway refunded {ref}", "Tickets for this order were voided.", f"/admin/orders/{order['id']}")
        return "refunded"
    return "ignored"
