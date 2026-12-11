"""Bookings, payments, check-in records, attendees and refunds."""
import csv
import io

from flask import Response, abort, flash, g, redirect, render_template, request, url_for

from ..db import utcnow
from ..modules import finance, notify, orders as orders_mod
from ..modules import stats
from ..security import audit, clean_text, csv_safe, has_perm, require_perm, valid_email
from ..util import fmt_money
from .admin import PER_PAGE, _csv, _like, _page, bp


# ------------------------------------------------------------------ order status management
@bp.post("/orders/<int:oid>/cancel")
@require_perm("orders.manage")
def order_cancel(oid):
    """Cancel an UNPAID order (frees the reserved tickets). Paid orders are refunded instead."""
    o = g.db.one("SELECT * FROM orders WHERE id=?", (oid,)) or abort(404)
    if o["status"] not in ("pending_payment", "failed", "expired"):
        flash("Only unpaid orders can be cancelled. For a paid order, record a refund."); return redirect(url_for("admin.order_detail", oid=oid))
    try:
        reason = clean_text(request.form.get("reason"), 200, True, "Reason")
    except ValueError as e:
        flash(str(e)); return redirect(url_for("admin.order_detail", oid=oid))
    with g.db.tx():
        g.db.execute("UPDATE orders SET status='cancelled' WHERE id=?", (oid,))
        g.db.execute("UPDATE payments SET status='cancelled', updated_at=? WHERE order_id=? AND status IN ('initiated','pending')", (utcnow(), oid))
        audit("order.cancelled", "order", o["public_id"], {"reason": reason, "was": o["status"]})
    flash("Order cancelled and its tickets released.")
    return redirect(url_for("admin.order_detail", oid=oid))


def _refunded_so_far(oid):
    return g.db.scalar("SELECT COALESCE(SUM(amount_minor),0) FROM refunds WHERE order_id=?", (oid,))


@bp.post("/orders/<int:oid>/refund")
@require_perm("refunds.manage")
def order_refund(oid):
    """Records a refund that was made in the payment provider's dashboard (this application never moves money).
    Full refund: voids unused tickets and marks the order refunded. Partial: records the amount; tickets stay valid."""
    o = g.db.one("SELECT * FROM orders WHERE id=?", (oid,)) or abort(404)
    back = redirect(url_for("admin.order_detail", oid=oid))
    if o["status"] not in ("paid", "paid_unfulfilled"):
        flash("Only paid orders can be refunded."); return back
    try:
        reason = clean_text(request.form.get("reason"), 200, True, "Reason")
        ref = clean_text(request.form.get("reference"), 80, False, "Provider reference")
    except ValueError as e:
        flash(str(e)); return back
    kind = request.form.get("kind", "full")
    left = o["total_minor"] - _refunded_so_far(oid)
    if kind == "full":
        amount = left
    elif kind == "partial":
        try:
            amount = round(float((request.form.get("amount") or "").replace(",", "")) * 100)
        except ValueError:
            flash("Enter the refunded amount, e.g. 1500.00."); return back
        if amount <= 0 or amount > left:
            flash(f"The amount must be more than 0 and at most {fmt_money(left, o['currency'])} (what is left to refund)."); return back
        if amount == left:
            kind = "full"
    else:
        abort(400)
    if amount <= 0:
        flash("Nothing left to refund."); return back
    with g.db.tx():
        g.db.execute("INSERT INTO refunds (order_id,kind,amount_minor,reason,reference,created_by,created_at) VALUES (?,?,?,?,?,?,?)",
                     (oid, kind, amount, reason, ref, g.user["email"], utcnow()))
        if kind == "full":
            g.db.execute("UPDATE orders SET status='refunded' WHERE id=?", (oid,))
            g.db.execute("UPDATE payments SET status='refunded', updated_at=? WHERE order_id=? AND status='paid'", (utcnow(), oid))
            g.db.execute("UPDATE tickets SET status='void' WHERE order_id=? AND status='valid'", (oid,))
        audit("order.refunded" if kind == "full" else "order.partial_refund", "order", o["public_id"], {"amount_minor": amount, "reason": reason, "reference": ref})
        notify.add(g.db, "refund", f"Refund recorded: {o['public_id']}", f"{fmt_money(amount, o['currency'])} ({kind}) by {g.user['email']}", f"/admin/orders/{oid}")
    finance.safe_sync_order(g.db, oid)           # Stage 12: the refund appears in the finance ledger straight away (errors are logged, never raised)
    flash("Refund recorded" + (" and the unused tickets were voided." if kind == "full" else ". The tickets stay valid.") +
          " Remember the money itself is returned in the payment provider's dashboard.")
    return back


# ------------------------------------------------------------------ attendees
@bp.get("/attendees")
@require_perm("tickets.view")
def attendees():
    where, args = ["t.status!='void'" if request.args.get("void") != "1" else "1=1"], []
    q = request.args.get("q", "").strip()
    if q:
        where.append("(t.attendee_name LIKE ? ESCAPE '\\' OR t.attendee_email LIKE ? ESCAPE '\\' OR t.ticket_number LIKE ? ESCAPE '\\' OR o.buyer_email LIKE ? ESCAPE '\\')"); args += [_like(q)] * 4
    for f, col in (("event", "t.event_id"), ("category", "t.category_id")):
        if request.args.get(f): where.append(f"{col}=?"); args.append(request.args[f])
    if request.args.get("checked") in ("yes", "no"):
        where.append("t.status='redeemed'" if request.args["checked"] == "yes" else "t.status='valid'")
    page, off = _page()
    base = f"FROM tickets t JOIN orders o ON o.id=t.order_id JOIN events e ON e.id=t.event_id WHERE {' AND '.join(where)}"
    total = g.db.scalar(f"SELECT COUNT(*) {base}", args)
    rows = g.db.all(f"SELECT t.*, o.public_id order_public, o.id order_id, o.buyer_name, e.name event_name {base} ORDER BY t.attendee_name COLLATE NOCASE, t.id LIMIT ? OFFSET ?", (*args, PER_PAGE, off))
    return render_template("admin/attendees.html", rows=rows, total=total, page=page, pages=max(1, -(-total // PER_PAGE)), q=request.args,
                           events=g.db.all("SELECT id,name FROM events ORDER BY name"))


@bp.post("/tickets/<int:tid>/attendee")
@require_perm("tickets.manage")
def ticket_attendee(tid):
    """Correct a misspelt attendee name/email. The PDF is rebuilt so the printed ticket matches."""
    from ..modules import pdfgen
    t = g.db.one("SELECT * FROM tickets WHERE id=?", (tid,)) or abort(404)
    try:
        name = clean_text(request.form.get("name"), 80, True, "Attendee name")
        email = clean_text(request.form.get("email"), 254, False, "Email")
    except ValueError as e:
        flash(str(e)); return redirect(url_for("admin.ticket_detail", tid=tid))
    if email and not valid_email(email):
        flash("Enter a valid email address or leave it blank."); return redirect(url_for("admin.ticket_detail", tid=tid))
    with g.db.tx():
        g.db.execute("UPDATE tickets SET attendee_name=?, attendee_email=? WHERE id=?", (name, email or None, tid))
        audit("ticket.attendee_changed", "ticket", t["ticket_number"], {"from": t["attendee_name"], "to": name})
    pdfgen.ensure_pdf(g.db, g.cfg, g.db.one("SELECT * FROM tickets WHERE id=?", (tid,)), force=True)
    flash("Attendee details updated and the PDF rebuilt.")
    return redirect(url_for("admin.ticket_detail", tid=tid))


# ------------------------------------------------------------------ payments
def _payment_filters():
    where, args = ["1=1"], []
    q = request.args.get("q", "").strip()
    if q:
        where.append("(p.gateway_ref LIKE ? ESCAPE '\\' OR p.gateway_txn_id LIKE ? ESCAPE '\\' OR o.public_id LIKE ? ESCAPE '\\' OR o.buyer_email LIKE ? ESCAPE '\\')"); args += [_like(q)] * 4
    for f, col in (("status", "p.status"), ("gateway", "p.gateway"), ("event", "o.event_id")):
        if request.args.get(f): where.append(f"{col}=?"); args.append(request.args[f])
    s, e = stats.parse_date(request.args.get("from")), stats.parse_date(request.args.get("to"))
    lo, hi = stats._range(s, e)
    where.append("p.created_at>=? AND p.created_at<?"); args += [lo, hi]
    return " AND ".join(where), args


@bp.get("/payments")
@require_perm("payments.view")
def payments():
    where, args = _payment_filters()
    page, off = _page()
    base = f"FROM payments p JOIN orders o ON o.id=p.order_id JOIN events e ON e.id=o.event_id WHERE {where}"
    total = g.db.scalar(f"SELECT COUNT(*) {base}", args)
    rows = g.db.all(f"SELECT p.*, o.public_id, o.id order_id, o.buyer_name, o.buyer_email, o.status order_status, e.name event_name {base} ORDER BY p.id DESC LIMIT ? OFFSET ?", (*args, PER_PAGE, off))
    sums = {r["status"]: (r["n"], r["t"]) for r in g.db.all(f"SELECT p.status, COUNT(*) n, SUM(p.amount_minor) t {base} GROUP BY p.status", args)}
    rev = stats.revenue(g.db)
    refunds = stats.refunded_total(g.db)
    events = g.db.all("SELECT id,name FROM events ORDER BY name")
    gateways = [r[0] for r in g.db.all("SELECT DISTINCT gateway FROM payments")]
    events_log = g.db.all("SELECT * FROM payment_events ORDER BY id DESC LIMIT 15") if request.args.get("log") == "1" else []
    return render_template("admin/payments.html", rows=rows, total=total, page=page, pages=max(1, -(-total // PER_PAGE)), q=request.args, sums=sums,
                           revenue=rev, refunds=refunds, events=events, gateways=gateways, events_log=events_log, default_currency=g.cfg.default_currency)


@bp.get("/export/payments.csv")
@require_perm("exports")
def export_payments():
    if not has_perm(g.user, "payments.view"):
        abort(403)
    where, args = _payment_filters()
    rows = g.db.all(f"""SELECT p.created_at, p.updated_at, o.public_id, e.name, p.gateway, p.gateway_ref, COALESCE(p.gateway_txn_id,''), p.status, p.currency, p.amount_minor/100.0,
        o.buyer_name, o.buyer_email FROM payments p JOIN orders o ON o.id=p.order_id JOIN events e ON e.id=o.event_id WHERE {where} ORDER BY p.id""", args)
    audit("export.payments", "export", "payments.csv", {"rows": len(rows)})
    return _csv("payments.csv", ["Created (UTC)", "Updated (UTC)", "Order", "Event", "Gateway", "Reference", "Gateway txn", "Status", "Currency", "Amount", "Buyer", "Buyer email"], rows)


# ------------------------------------------------------------------ check-in records
def _checkin_filters():
    where, args = ["1=1"], []
    q = request.args.get("q", "").strip()
    if q:
        where.append("(s.presented LIKE ? ESCAPE '\\' OR t.attendee_name LIKE ? ESCAPE '\\' OR t.ticket_number LIKE ? ESCAPE '\\')"); args += [_like(q)] * 3
    for f, col in (("result", "s.result"), ("event", "t.event_id"), ("staff", "s.user_id")):
        if request.args.get(f): where.append(f"{col}=?"); args.append(request.args[f])
    lo, hi = stats._range(stats.parse_date(request.args.get("from")), stats.parse_date(request.args.get("to")))
    where.append("s.created_at>=? AND s.created_at<?"); args += [lo, hi]
    return " AND ".join(where), args


@bp.get("/checkins")
@require_perm("checkins.view")
def checkins():
    where, args = _checkin_filters()
    page, off = _page()
    base = f"FROM ticket_scans s LEFT JOIN tickets t ON t.id=s.ticket_id LEFT JOIN events e ON e.id=t.event_id LEFT JOIN users u ON u.id=s.user_id WHERE {where}"
    total = g.db.scalar(f"SELECT COUNT(*) {base}", args)
    rows = g.db.all(f"SELECT s.*, t.attendee_name, t.category_name, t.id tid, e.name event_name, u.email staff_email {base} ORDER BY s.id DESC LIMIT ? OFFSET ?", (*args, PER_PAGE, off))
    summary = {r["result"]: r["n"] for r in g.db.all(f"SELECT s.result, COUNT(*) n {base} GROUP BY s.result", args)}
    return render_template("admin/checkins.html", rows=rows, total=total, page=page, pages=max(1, -(-total // PER_PAGE)), q=request.args, summary=summary,
                           events=g.db.all("SELECT id,name FROM events ORDER BY name"), staff=g.db.all("SELECT id,email FROM users WHERE role IN ('gate','admin','superadmin','ticketing_manager') ORDER BY email"))


@bp.get("/export/checkins.csv")
@require_perm("exports")
def export_checkins():
    where, args = _checkin_filters()
    rows = g.db.all(f"""SELECT s.created_at, s.result, s.presented, COALESCE(e.name,''), COALESCE(t.category_name,''), COALESCE(t.attendee_name,''), COALESCE(u.email,''), COALESCE(s.gate,'')
        FROM ticket_scans s LEFT JOIN tickets t ON t.id=s.ticket_id LEFT JOIN events e ON e.id=t.event_id LEFT JOIN users u ON u.id=s.user_id WHERE {where} ORDER BY s.id""", args)
    audit("export.checkins", "export", "checkins.csv", {"rows": len(rows)})
    return _csv("checkins.csv", ["When (UTC)", "Result", "Ticket", "Event", "Category", "Attendee", "Staff", "Gate"], rows)
