"""MODULE: administrator notifications. Stored in `notifications`; shown in the dashboard bell and notification page."""
from ..db import utcnow


def add(db, kind, title, body="", link=None):
    db.execute("INSERT INTO notifications (kind,title,body,link,created_at) VALUES (?,?,?,?,?)", (kind, title[:160], body[:400], link, utcnow()))


def unread(db):
    return db.scalar("SELECT COUNT(*) FROM notifications WHERE read_at IS NULL")


def booking_paid(db, cfg, order, settings):
    """Called inside the payment transaction when an order becomes paid."""
    from . import emailer
    from ..util import fmt_money
    add(db, "booking", f"New booking {order['public_id']}", f"{order['buyer_name']} - {fmt_money(order['total_minor'], order['currency'])}", f"/admin/orders/{order['id']}")
    if settings.get("notify.on_booking") == "1" and settings.get("notify.email"):
        text = (f"New paid booking {order['public_id']}\n{order['buyer_name']} <{order['buyer_email']}>\nTotal: {fmt_money(order['total_minor'], order['currency'])}\n"
                f"{cfg.base_url}/admin/orders/{order['id']}\n")
        emailer.queue_plain(db, settings["notify.email"], f"New booking {order['public_id']}", text, order["id"])
