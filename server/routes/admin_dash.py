"""Dashboard home, notifications and global search. Visible sections depend on the signed-in role."""
from datetime import datetime, timedelta, timezone

from flask import flash, g, redirect, render_template, request, url_for

from .. import charts
from ..db import utcnow
from ..modules import backup, emailer, notify, settings as site_settings, stats
from ..modules.ticket_config import STATE_LABELS, category_state, visible_categories
from ..security import has_perm, require_login, require_perm
from ..util import fmt_money
from .admin import PER_PAGE, _like, _page, bp


def money_lines(d, default="LKR"):
    if not d:
        return [fmt_money(0, default)]
    return [fmt_money(v, c) for c, v in sorted(d.items())]


@bp.get("/")
@require_login
def dashboard():
    db, u = g.db, g.user
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    days = {"7": 7, "30": 30, "90": 90}.get(request.args.get("days", "30"), 30)
    s = site_settings.load(db)
    d = {"days": days, "today": today, "can": lambda p: has_perm(u, p)}
    d["events"] = stats.event_counts(db, today)
    if has_perm(u, "orders.view") or has_perm(u, "reports.view"):
        rev = stats.revenue(db)
        d["revenue"] = money_lines(rev, g.cfg.default_currency)
        d["revenue30"] = money_lines(stats.revenue(db, start=stats.sales_by_day(db, 30)[0][0]), g.cfg.default_currency)
        d["sold"] = stats.tickets_sold(db)
        d["bookings"] = stats.booking_counts(db)
        d["paid_bookings"] = d["bookings"].get("paid", 0)
        series = stats.sales_by_day(db, days)
        d["chart_sales"] = charts.area_chart([(x, q) for x, q, _ in series], "Tickets sold per day", title=f"Tickets sold per day, last {days} days")
        d["chart_rev"] = charts.area_chart([(x, r / 100) for x, _, r in series], "Revenue per day", fmt=lambda v: f"{v:,.0f}", title=f"Revenue per day, last {days} days")
        d["donut"] = charts.donut([(k.replace("_", " ").title(), v) for k, v in sorted(d["bookings"].items())], "bookings")
        d["recent_orders"] = db.all("SELECT o.*, e.name event_name FROM orders o JOIN events e ON e.id=o.event_id ORDER BY o.id DESC LIMIT 8")
        d["pending_orders"] = db.scalar("SELECT COUNT(*) FROM orders WHERE status='pending_payment' AND reserved_until>?", (utcnow(),))
    if has_perm(u, "tickets.view"):
        up = db.all("SELECT * FROM events WHERE event_date>=? ORDER BY event_date, event_time LIMIT 5", (today,))
        rows = []
        for e in up:
            cats = visible_categories(db, e)
            cap = db.scalar("SELECT COALESCE(SUM(quantity_total),0) FROM ticket_categories WHERE event_id=?", (e["id"],))
            sold = stats.tickets_sold(db, e["id"])
            rows.append({"e": e, "capacity": cap, "sold": sold, "pct": round(100 * sold / cap) if cap else 0, "states": [st["state"] for _, st in cats]})
        d["upcoming"] = rows
    if has_perm(u, "audit.view"):
        d["activity"] = db.all("SELECT * FROM audit_log ORDER BY id DESC LIMIT 8")
    alerts = []
    if has_perm(u, "staff.manage") or has_perm(u, "users.manage"):
        n = db.scalar("SELECT COUNT(*) FROM users WHERE approved=0 AND active=1")
        if n: alerts.append(("warn", f"{n} new sign-up(s) are waiting for you to choose their role.", "/admin/users"))
    if has_perm(u, "orders.view"):
        n = db.scalar("SELECT COUNT(*) FROM orders WHERE status='paid_unfulfilled'")
        if n: alerts.append(("error", f"{n} order(s) were paid after the tickets sold out. Refund them.", "/admin/orders?status=paid_unfulfilled"))
        n = db.scalar("SELECT COUNT(*) FROM payments WHERE status='amount_mismatch'")
        if n: alerts.append(("error", f"{n} payment(s) had an amount that did not match the order. No tickets were issued.", "/admin/payments?status=amount_mismatch"))
        n = db.scalar("SELECT COUNT(*) FROM email_outbox WHERE status!='sent'")
        if n: alerts.append(("warn", f"{n} email(s) not delivered yet" + ("" if emailer.smtp_configured(g.cfg) else " (SMTP is not configured)"), "/admin/sales"))
        from ..payments import active_gateway
        if not active_gateway(g.cfg): alerts.append(("warn", "No payment gateway is active: visitors cannot pay yet.", "/admin/system"))
    if has_perm(u, "tickets.view"):
        for ls in stats.low_stock(db, int(s.get("notify.low_stock") or 10))[:6]:
            alerts.append(("warn", f"{ls['event']}: {ls['category']} has {ls['left']} of {ls['total']} tickets left.", f"/admin/events/{ls['eid']}"))
    if has_perm(u, "content.manage"):
        n = db.scalar("SELECT COUNT(*) FROM site_content WHERE draft IS NOT NULL")
        if n: alerts.append(("info", f"{n} website content change(s) are saved as drafts and not published yet.", "/admin/content"))
    if s.get("site.maintenance") == "1":
        alerts.append(("warn", "Maintenance mode is ON: visitors see a 'back soon' page.", "/admin/settings"))
    if has_perm(u, "finance.view"):
        n = db.scalar("SELECT COUNT(*) FROM fin_entries WHERE status='verifying' AND archived_at IS NULL")
        if n: alerts.append(("warn", f"{n} finance record(s) are waiting for verification.", "/admin/finance/transactions?status=verifying"))
    if has_perm(u, "backups.manage"):
        last = backup.last_ok(db)
        if not last or last < (datetime.now(timezone.utc) - timedelta(hours=36)).strftime("%Y-%m-%dT%H:%M:%SZ"):
            alerts.append(("error" if not last else "warn", "No verified backup in the last 36 hours." if last else "No backup has been made yet.", "/admin/backups"))
    if has_perm(u, "security.view"):
        n = db.scalar("SELECT COUNT(*) FROM audit_log WHERE action IN ('security.login_failed','security.login_blocked','security.account_locked') AND ts>=?",
                      ((datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ"),))
        if n >= 10:
            alerts.append(("warn", f"{n} failed or blocked sign-in attempts in the last 24 hours.", "/admin/security?cat=signin"))
    if u["role"] in ("superadmin", "admin") and not u["totp_enabled"]:
        alerts.append(("warn", "Turn on two-step sign-in for your account.", "/admin/account/2fa"))
    d["alerts"] = alerts
    d["notifications"] = db.all("SELECT * FROM notifications ORDER BY id DESC LIMIT 6") if has_perm(u, "orders.view") or has_perm(u, "content.manage") else []
    return render_template("admin/dashboard.html", **d)


@bp.get("/notifications")
@require_login
def notifications():
    page, off = _page()
    only = request.args.get("unread") == "1"
    where = "WHERE read_at IS NULL" if only else ""
    total = g.db.scalar(f"SELECT COUNT(*) FROM notifications {where}")
    rows = g.db.all(f"SELECT * FROM notifications {where} ORDER BY id DESC LIMIT ? OFFSET ?", (PER_PAGE, off))
    return render_template("admin/notifications.html", rows=rows, total=total, page=page, pages=max(1, -(-total // PER_PAGE)), q=request.args)


@bp.post("/notifications/read")
@require_login
def notifications_read():
    g.db.execute("UPDATE notifications SET read_at=?, read_by=? WHERE read_at IS NULL", (utcnow(), g.user["email"]))
    flash("All notifications marked as read.")
    return redirect(request.form.get("next") if (request.form.get("next") or "").startswith("/admin") else url_for("admin.notifications"))


@bp.get("/search")
@require_login
def search():
    """One search box for the whole dashboard: orders, tickets/attendees, events (only what the role may see)."""
    q = request.args.get("q", "").strip()
    res = {"orders": [], "tickets": [], "events": []}
    if len(q) >= 2:
        like = _like(q)
        if has_perm(g.user, "orders.view"):
            res["orders"] = g.db.all("SELECT id, public_id, buyer_name, buyer_email, status FROM orders WHERE public_id LIKE ? ESCAPE '\\' OR buyer_email LIKE ? ESCAPE '\\' OR buyer_name LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT 15", (like, like, like))
        if has_perm(g.user, "tickets.view"):
            res["tickets"] = g.db.all("SELECT id, ticket_number, attendee_name, attendee_email, status FROM tickets WHERE ticket_number LIKE ? ESCAPE '\\' OR attendee_name LIKE ? ESCAPE '\\' OR attendee_email LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT 15", (like, like, like))
            res["events"] = g.db.all("SELECT id, name, event_date, published FROM events WHERE name LIKE ? ESCAPE '\\' OR slug LIKE ? ESCAPE '\\' OR venue LIKE ? ESCAPE '\\' ORDER BY event_date DESC LIMIT 10", (like, like, like))
    return render_template("admin/search.html", q=q, res=res)
