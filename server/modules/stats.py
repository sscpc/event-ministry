"""MODULE: statistics & reporting queries. Everything is computed live from the real tables; nothing is cached or invented.

"Verified revenue" = orders whose payment was verified server-side (status 'paid', set only by the payment service after a signed,
amount-checked gateway event), minus partial refunds recorded against them. Fully refunded orders are excluded.
Dates are UTC calendar days (paid_at is stored in UTC).
"""
from datetime import datetime, timedelta, timezone

from ..db import utcnow


def _range(start, end):
    """Inclusive YYYY-MM-DD strings -> half-open UTC timestamp bounds usable in SQL."""
    lo = (start + "T00:00:00Z") if start else "0000"
    hi = ((datetime.strptime(end, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%dT00:00:00Z")) if end else "9999"
    return lo, hi


def parse_date(v):
    try:
        return datetime.strptime(v, "%Y-%m-%d").strftime("%Y-%m-%d") if v else None
    except ValueError:
        return None


def revenue(db, event_id=None, start=None, end=None):
    """{currency: verified_minor}"""
    lo, hi = _range(start, end)
    ev = " AND o.event_id=?" if event_id else ""
    args = [lo, hi] + ([event_id] if event_id else [])
    out = {}
    for r in db.all(f"SELECT o.currency c, SUM(o.total_minor) t FROM orders o WHERE o.status='paid' AND o.paid_at>=? AND o.paid_at<?{ev} GROUP BY o.currency", args):
        out[r["c"]] = r["t"]
    for r in db.all(f"""SELECT o.currency c, SUM(f.amount_minor) t FROM refunds f JOIN orders o ON o.id=f.order_id
                        WHERE f.kind='partial' AND o.status='paid' AND o.paid_at>=? AND o.paid_at<?{ev} GROUP BY o.currency""", args):
        out[r["c"]] = out.get(r["c"], 0) - r["t"]
    return out


def refunded_total(db, event_id=None, start=None, end=None):
    lo, hi = _range(start, end)
    ev = " AND o.event_id=?" if event_id else ""
    args = [lo, hi] + ([event_id] if event_id else [])
    out = {}
    for r in db.all(f"SELECT o.currency c, SUM(f.amount_minor) t FROM refunds f JOIN orders o ON o.id=f.order_id WHERE f.created_at>=? AND f.created_at<?{ev} GROUP BY o.currency", args):
        out[r["c"]] = r["t"]
    return out


def tickets_sold(db, event_id=None, start=None, end=None):
    lo, hi = _range(start, end)
    ev = " AND o.event_id=?" if event_id else ""
    return db.scalar(f"SELECT COALESCE(SUM(oi.quantity),0) FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE o.status='paid' AND o.paid_at>=? AND o.paid_at<?{ev}",
                     [lo, hi] + ([event_id] if event_id else []))


def booking_counts(db, event_id=None, start=None, end=None):
    lo, hi = _range(start, end)
    ev = " AND event_id=?" if event_id else ""
    rows = db.all(f"SELECT status, COUNT(*) n FROM orders WHERE created_at>=? AND created_at<?{ev} GROUP BY status", [lo, hi] + ([event_id] if event_id else []))
    return {r["status"]: r["n"] for r in rows}


def event_counts(db, today):
    total = db.scalar("SELECT COUNT(*) FROM events")
    pub = db.scalar("SELECT COUNT(*) FROM events WHERE published=1")
    upcoming = db.scalar("SELECT COUNT(*) FROM events WHERE event_date>=?", (today,))
    return {"total": total, "published": pub, "draft": total - pub, "upcoming": upcoming, "past": total - upcoming}


def sales_by_day(db, days=30, event_id=None, start=None, end=None):
    """[(date, tickets, revenue_minor)] for the last `days` days, or the given range; zero-filled."""
    if not start:
        end = end or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        start = (datetime.strptime(end, "%Y-%m-%d") - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    end = end or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    lo, hi = _range(start, end)
    ev = " AND o.event_id=?" if event_id else ""
    a = [lo, hi] + ([event_id] if event_id else [])
    by = {}
    for r in db.all(f"SELECT substr(o.paid_at,1,10) d, SUM(o.total_minor) rev FROM orders o WHERE o.status='paid' AND o.paid_at>=? AND o.paid_at<?{ev} GROUP BY d", a):
        by[r["d"]] = [0, r["rev"]]
    for r in db.all(f"SELECT substr(o.paid_at,1,10) d, SUM(oi.quantity) q FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE o.status='paid' AND o.paid_at>=? AND o.paid_at<?{ev} GROUP BY d", a):
        by.setdefault(r["d"], [0, 0])[0] = r["q"]
    out, d = [], datetime.strptime(start, "%Y-%m-%d")
    last = datetime.strptime(end, "%Y-%m-%d")
    while d <= last and len(out) < 400:
        k = d.strftime("%Y-%m-%d"); q, rev = by.get(k, [0, 0]); out.append((k, q, rev)); d += timedelta(days=1)
    return out


def event_performance(db, event_id=None, start=None, end=None):
    lo, hi = _range(start, end)
    ev = " AND e.id=?" if event_id else ""
    return db.all(f"""SELECT e.id, e.name, e.event_date, e.currency, e.published,
        (SELECT COALESCE(SUM(oi.quantity),0) FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE o.event_id=e.id AND o.status='paid' AND o.paid_at>=? AND o.paid_at<?) sold,
        (SELECT COALESCE(SUM(o.total_minor),0) FROM orders o WHERE o.event_id=e.id AND o.status='paid' AND o.paid_at>=? AND o.paid_at<?) gross,
        (SELECT COALESCE(SUM(f.amount_minor),0) FROM refunds f JOIN orders o ON o.id=f.order_id WHERE o.event_id=e.id AND f.kind='partial' AND o.status='paid' AND o.paid_at>=? AND o.paid_at<?) part_ref,
        (SELECT COUNT(*) FROM orders o WHERE o.event_id=e.id AND o.status='paid' AND o.paid_at>=? AND o.paid_at<?) orders_paid,
        (SELECT COALESCE(SUM(quantity_total),0) FROM ticket_categories c WHERE c.event_id=e.id) capacity,
        (SELECT COUNT(*) FROM tickets t WHERE t.event_id=e.id AND t.status!='void') issued,
        (SELECT COUNT(*) FROM tickets t WHERE t.event_id=e.id AND t.status='redeemed') checked_in
        FROM events e WHERE 1=1{ev} ORDER BY e.event_date DESC""", [lo, hi] * 4 + ([event_id] if event_id else []))


def category_performance(db, event_id=None, start=None, end=None):
    lo, hi = _range(start, end)
    ev = " AND c.event_id=?" if event_id else ""
    return db.all(f"""SELECT c.id, c.name, e.name event_name, e.currency, c.price_minor, c.quantity_total,
        (SELECT COALESCE(SUM(oi.quantity),0) FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE oi.category_id=c.id AND o.status='paid' AND o.paid_at>=? AND o.paid_at<?) sold,
        (SELECT COALESCE(SUM(oi.line_total_minor),0) FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE oi.category_id=c.id AND o.status='paid' AND o.paid_at>=? AND o.paid_at<?) revenue,
        (SELECT COUNT(*) FROM tickets t WHERE t.category_id=c.id AND t.status='redeemed') checked_in
        FROM ticket_categories c JOIN events e ON e.id=c.event_id WHERE 1=1{ev} ORDER BY e.event_date DESC, c.sort_order, c.id""", [lo, hi] * 2 + ([event_id] if event_id else []))


def checkin_stats(db, event_id=None, start=None, end=None):
    lo, hi = _range(start, end)
    ev = " AND t.event_id=?" if event_id else ""
    a = [lo, hi] + ([event_id] if event_id else [])
    issued = db.scalar(f"SELECT COUNT(*) FROM tickets t WHERE t.status!='void' AND t.issued_at>=? AND t.issued_at<?{ev}", a)
    redeemed = db.scalar(f"SELECT COUNT(*) FROM tickets t WHERE t.status='redeemed' AND t.issued_at>=? AND t.issued_at<?{ev}", a)
    scans = {r["result"]: r["n"] for r in db.all(
        f"SELECT s.result, COUNT(*) n FROM ticket_scans s LEFT JOIN tickets t ON t.id=s.ticket_id WHERE s.created_at>=? AND s.created_at<?{ev} GROUP BY s.result", a)}
    return {"issued": issued, "checked_in": redeemed, "scans": scans}


def low_stock(db, threshold, now=None):
    """Active categories on published events that are nearly or fully sold out (upcoming events only)."""
    from .ticket_config import taken_count
    now = now or utcnow()
    today = now[:10]
    out = []
    for c in db.all("""SELECT c.*, e.name event_name, e.id eid FROM ticket_categories c JOIN events e ON e.id=c.event_id
                       WHERE e.published=1 AND e.event_date>=? AND c.status='active' AND c.quantity_total>0""", (today,)):
        left = c["quantity_total"] - taken_count(db, c["id"], now)
        if left <= threshold:
            out.append({"event": c["event_name"], "eid": c["eid"], "category": c["name"], "left": max(0, left), "total": c["quantity_total"]})
    return out


def money_lines(d):
    return d or {}
