"""MODULE: administrative management (role-based). Every route declares the permission it needs."""
import csv
import io
import secrets
import time
from pathlib import Path

from flask import (Blueprint, Response, abort, flash, g, jsonify, redirect, render_template, request, send_file, session, url_for)
from PIL import Image

from .. import postprocess
from ..db import utcnow
from ..modules import emailer, orders as orders_mod, pdfgen, totp, verification
from ..modules.ticket_config import (ConfigError, category_state, get_event, save_category, save_event, sold_count,
                                     validate_category, validate_event)
from ..security import (ROLE_LABELS, require_login, attempt_login, audit, clean_text, csv_safe, has_perm, hash_password, password_problem,
                        rate_limit, require_perm, valid_email, limiter, client_ip, finish_login, security_event)
from ..util import fmt_money, utc_to_local_input

bp = Blueprint("admin", __name__)
PER_PAGE = 40


def _like(q):
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _page():
    try:
        p = max(1, int(request.args.get("page", 1)))
    except ValueError:
        p = 1
    return p, (p - 1) * PER_PAGE


# ------------------------------------------------------------------ auth
def _safe_next(nxt):
    return nxt if nxt.startswith("/admin") and not nxt.startswith("//") and "\\" not in nxt and "\n" not in nxt and "\r" not in nxt else url_for("admin.dashboard")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if not limiter.hit(f"login:{client_ip()}", 15, 600):                 # only sign-in attempts count, not page views
            security_event(g.db, "security.rate_limited", {"what": "login"}, actor="anonymous", notify_admins=False)
            return ("Too many sign-in attempts. Please wait a few minutes.", 429, {"Retry-After": "600"})
        user, err = attempt_login(g.db, request.form.get("email", ""), request.form.get("password", ""))
        if user:
            if user["totp_enabled"]:                                          # password is right: second factor next, nothing granted yet
                session.clear()
                session["p2"], session["p2t"], session["p2n"] = user["id"], int(time.time()), request.args.get("next", "")
                return redirect(url_for("admin.login_2fa"))
            finish_login(g.db, user)
            audit("admin.login", "user", user["id"])
            return redirect(_safe_next(request.args.get("next", "")))
        audit("admin.login_failed", "user", None, {"email": request.form.get("email", "")[:120]}, actor="anonymous")
        return render_template("admin/login.html", error=err), 401
    return render_template("admin/login.html", error=None)


@bp.route("/login/2fa", methods=["GET", "POST"])
def login_2fa():
    uid, started = session.get("p2"), session.get("p2t", 0)
    if not uid or time.time() - started > 300:                                # the password step expires after 5 minutes
        session.pop("p2", None)
        return redirect(url_for("admin.login"))
    user = g.db.one("SELECT * FROM users WHERE id=? AND active=1 AND totp_enabled=1", (uid,))
    if not user:
        session.clear(); return redirect(url_for("admin.login"))
    if request.method == "POST":
        if not limiter.hit(f"2fa:{uid}", 6, 600) or not limiter.hit(f"2fa-ip:{client_ip()}", 20, 600):
            security_event(g.db, "security.rate_limited", {"what": "2fa", "user": user["email"]}, actor="anonymous", notify_admins=False)
            return ("Too many attempts. Please wait a few minutes.", 429, {"Retry-After": "600"})
        step = totp.verify(totp.unseal(g.cfg.secret_key, user["totp_secret"]), request.form.get("code", ""), user["totp_last_step"])
        if step:
            g.db.execute("UPDATE users SET totp_last_step=? WHERE id=?", (step, uid))      # a code can be used only once
            nxt = session.get("p2n", "")
            finish_login(g.db, user)
            audit("admin.login", "user", user["id"], {"2fa": True})
            return redirect(_safe_next(nxt))
        security_event(g.db, "security.2fa_failed", {"user": user["email"]}, actor="anonymous", notify_admins=False)
        return render_template("admin/login_2fa.html", error="That code is not right. Codes change every 30 seconds."), 401
    return render_template("admin/login_2fa.html", error=None)


@bp.post("/logout")
def logout():
    if g.user:
        audit("admin.logout", "user", g.user["id"])
    session.clear()
    return redirect(url_for("admin.login"))


# ------------------------------------------------------------------ dashboard / sales summary
@bp.get("/sales")
@require_perm("tickets.view")
def sales():
    rows = g.db.all("""
      SELECT e.*,
        (SELECT COALESCE(SUM(oi.quantity),0) FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE o.event_id=e.id AND o.status='paid') AS sold,
        (SELECT COALESCE(SUM(o.total_minor),0) FROM orders o WHERE o.event_id=e.id AND o.status='paid') AS revenue,
        (SELECT COUNT(*) FROM orders o WHERE o.event_id=e.id AND o.status='paid') AS paid_orders,
        (SELECT COUNT(*) FROM orders o WHERE o.event_id=e.id AND o.status='pending_payment' AND o.reserved_until > ?) AS pending_orders,
        (SELECT COUNT(*) FROM tickets t WHERE t.event_id=e.id AND t.status='redeemed') AS redeemed,
        (SELECT COALESCE(SUM(quantity_total),0) FROM ticket_categories c WHERE c.event_id=e.id) AS capacity
      FROM events e ORDER BY e.event_date DESC""", (utcnow(),))
    alerts = {
        "unfulfilled": g.db.scalar("SELECT COUNT(*) FROM orders WHERE status='paid_unfulfilled'"),
        "mismatch": g.db.scalar("SELECT COUNT(*) FROM payments WHERE status='amount_mismatch'"),
        "email_pending": g.db.scalar("SELECT COUNT(*) FROM email_outbox WHERE status!='sent'"),
    }
    return render_template("admin/sales.html", rows=rows, alerts=alerts, smtp=emailer.smtp_configured(g.cfg))


# ------------------------------------------------------------------ events & categories
def _event_form_defaults():
    return {"currency": g.cfg.default_currency, "max_tickets_per_order": 10, "fee_percent": "0", "fee_fixed": "0", "fee_label": "Service fee",
            "brand_primary": "#047A4A", "brand_accent": "#12A66A", "brand_bg": "#080A09", "event_time": "18:00"}


@bp.route("/events/new", methods=["GET", "POST"])
@require_perm("events.manage")
def event_new():
    if request.method == "POST":
        d, errs = validate_event(g.db, request.form)
        if not errs:
            with g.db.tx():
                eid = save_event(g.db, d)
                audit("event.created", "event", eid, {"name": d["name"], "slug": d["slug"]})
            flash("Event created. Now add ticket categories.")
            return redirect(url_for("admin.event_edit", event_id=eid))
        return render_template("admin/event_form.html", event=None, form=request.form, errors=errs, **_event_ctx()), 422
    return render_template("admin/event_form.html", event=None, form=_event_form_defaults(), errors=[], **_event_ctx())


def _event_ctx(e=None):
    """Extra data the event form needs: categories, and (for saved events) cover, gallery and picker choices."""
    ctx = {"categories": g.db.all("SELECT * FROM event_categories ORDER BY sort_order, name")}
    if e is not None:
        ctx["cover"] = g.db.one("SELECT * FROM media WHERE id=?", (e["cover_media_id"],)) if e["cover_media_id"] else None
        ctx["gallery"] = g.db.all("SELECT m.*, g.id gid FROM event_gallery g JOIN media m ON m.id=g.media_id WHERE g.event_id=? ORDER BY g.sort_order, g.id", (e["id"],))
        ctx["choices"] = g.db.all("SELECT id, original_name, alt FROM media WHERE kind='image' ORDER BY id DESC LIMIT 200")
        ctx["has_orders"] = g.db.scalar("SELECT COUNT(*) FROM orders WHERE event_id=?", (e["id"],))
    return ctx


def _event_to_form(e):
    f = dict(e)
    f["fee_percent"] = f"{e['fee_percent_bp'] / 100:g}"
    f["fee_fixed"] = f"{e['fee_fixed_minor'] / 100:.2f}"
    return f


@bp.route("/events/<int:event_id>", methods=["GET", "POST"])
@require_perm("tickets.view")
def event_edit(event_id):
    e = get_event(g.db, event_id) or abort(404)
    errs = []
    if request.method == "POST":
        if not has_perm(g.user, "events.manage"):
            abort(403)
        d, errs = validate_event(g.db, request.form, event_id)
        if not errs:
            with g.db.tx():
                save_event(g.db, d, event_id)
                audit("event.updated", "event", event_id, {**{k: d[k] for k in ("name", "event_date", "event_time", "venue", "published", "featured", "ticketing_enabled", "max_tickets_per_order", "fee_percent_bp", "fee_fixed_minor")},
                      "changed": [k for k in ("name", "event_date", "event_time", "venue", "published", "featured", "ticketing_enabled", "fee_percent_bp", "fee_fixed_minor") if e[k] != d[k]]})
            flash("Event saved.")
            return redirect(url_for("admin.event_edit", event_id=event_id))
    cats = g.db.all("SELECT * FROM ticket_categories WHERE event_id=? ORDER BY sort_order, id", (event_id,))
    cat_rows = [(c, category_state(g.db, c, e), sold_count(g.db, c["id"])) for c in cats]
    return render_template("admin/event_form.html", event=e, form=request.form if errs else _event_to_form(e), errors=errs, cat_rows=cat_rows, **_event_ctx(e))


@bp.post("/events/<int:event_id>/poster")
@require_perm("events.manage")
def event_poster(event_id):
    e = get_event(g.db, event_id) or abort(404)
    f = request.files.get("poster")
    if not f or not f.filename:
        flash("Choose an image file."); return redirect(url_for("admin.event_edit", event_id=event_id))
    data = f.read(g.cfg.max_poster_bytes + 1)
    if len(data) > g.cfg.max_poster_bytes:
        flash("Poster must be 5 MB or smaller."); return redirect(url_for("admin.event_edit", event_id=event_id))
    try:
        Image.MAX_IMAGE_PIXELS = 40_000_000
        im = Image.open(io.BytesIO(data))
        if im.format not in ("JPEG", "PNG", "WEBP"):
            raise ValueError("format")
        im = im.convert("RGB")                                   # re-encode: drops metadata and any non-image payload
        im.thumbnail((2000, 2000))
    except Exception:
        flash("That file is not a valid JPEG, PNG or WebP image."); return redirect(url_for("admin.event_edit", event_id=event_id))
    name = f"{event_id}-{secrets.token_hex(6)}.jpg"
    folder = Path(g.cfg.storage_dir) / "posters"
    im.save(folder / name, "JPEG", quality=86, optimize=True, progressive=True)
    for w in (640, 1200):                                        # responsive variants: phones fetch ~60 KB instead of ~600 KB
        if im.width > w:
            v = im.copy(); v.thumbnail((w, w * 3)); v.save(folder / f"{name[:-4]}-{w}.jpg", "JPEG", quality=82, optimize=True, progressive=True)
            v.save(folder / f"{name[:-4]}-{w}.webp", "WEBP", quality=80, method=4)        # ~30% smaller; served via <picture>
    if im.width > 1200:
        im.save(folder / f"{name[:-4]}.webp", "WEBP", quality=80, method=4)
    if e["poster_path"]:
        old_stem = Path(e["poster_path"]).name[:-4]
        for f_ in list(folder.glob(old_stem + "*.jpg")) + list(folder.glob(old_stem + "*.webp")):
            f_.unlink(missing_ok=True)
    g.db.execute("UPDATE events SET poster_path=?, updated_at=? WHERE id=?", (name, utcnow(), event_id))
    audit("event.poster_changed", "event", event_id)
    flash("Poster updated. Tickets issued from now on use it; use 'Rebuild PDF' on older tickets to refresh them.")
    return redirect(url_for("admin.event_edit", event_id=event_id))


@bp.route("/events/<int:event_id>/categories/new", methods=["GET", "POST"])
@bp.route("/events/<int:event_id>/categories/<int:cid>", methods=["GET", "POST"])
@require_perm("events.manage")
def category_edit(event_id, cid=None):
    e = get_event(g.db, event_id) or abort(404)
    cat = g.db.one("SELECT * FROM ticket_categories WHERE id=? AND event_id=?", (cid, event_id)) if cid else None
    if cid and not cat:
        abort(404)
    errs = []
    if request.method == "POST":
        d, errs = validate_category(g.db, e, request.form, cid, g.cfg.timezone)
        if not errs:
            with g.db.tx():
                details = {"event": event_id, "name": d["name"], "price_minor": d["price_minor"], "quantity": d["quantity_total"], "status": d["status"]}
                if cat:                                   # price/availability changes keep the before-and-after for the activity log
                    for k, new in (("price_minor", d["price_minor"]), ("quantity_total", d["quantity_total"]), ("status", d["status"])):
                        if cat[k] != new:
                            details[f"{k}_was"] = cat[k]
                new_id = save_category(g.db, event_id, d, cid)
                audit("category.updated" if cid else "category.created", "category", new_id, details)
            flash("Ticket category saved.")
            return redirect(url_for("admin.event_edit", event_id=event_id))
    if request.method == "POST":
        form = request.form
    elif cat:
        form = {**dict(cat), "price": f"{cat['price_minor'] / 100:.2f}", "sales_start": utc_to_local_input(cat["sales_start"], g.cfg.timezone),
                "sales_end": utc_to_local_input(cat["sales_end"], g.cfg.timezone)}
    else:
        form = {"max_per_order": min(10, e["max_tickets_per_order"]), "quantity_total": 100, "status": "active", "require_attendee": 1}
    return render_template("admin/category_form.html", event=e, cat=cat, form=form, errors=errs)


@bp.post("/events/<int:event_id>/categories/<int:cid>/status")
@require_perm("events.manage")
def category_status(event_id, cid):
    status = request.form.get("status")
    cat = g.db.one("SELECT * FROM ticket_categories WHERE id=? AND event_id=?", (cid, event_id)) or abort(404)
    if status not in ("active", "paused", "hidden"):
        abort(400)
    g.db.execute("UPDATE ticket_categories SET status=?, updated_at=? WHERE id=?", (status, utcnow(), cid))
    audit("category.status", "category", cid, {"from": cat["status"], "to": status})
    return redirect(url_for("admin.event_edit", event_id=event_id))


@bp.post("/events/<int:event_id>/categories/<int:cid>/delete")
@require_perm("events.manage")
def category_delete(event_id, cid):
    if g.db.scalar("SELECT COUNT(*) FROM order_items WHERE category_id=?", (cid,)):
        flash("This category already has orders, so it cannot be deleted. Hide it instead.")
    else:
        g.db.execute("DELETE FROM ticket_categories WHERE id=? AND event_id=?", (cid, event_id))
        audit("category.deleted", "category", cid)
    return redirect(url_for("admin.event_edit", event_id=event_id))


# ------------------------------------------------------------------ tickets
def _ticket_filters():
    where, args = ["1=1"], []
    q = request.args.get("q", "").strip()
    if q:
        where.append("(t.ticket_number LIKE ? ESCAPE '\\' OR o.public_id LIKE ? ESCAPE '\\' OR o.buyer_email LIKE ? ESCAPE '\\' "
                     "OR o.buyer_name LIKE ? ESCAPE '\\' OR t.attendee_name LIKE ? ESCAPE '\\')")
        args += [_like(q)] * 5
    for field, col in (("event", "t.event_id"), ("status", "t.status"), ("category", "t.category_id")):
        v = request.args.get(field, "")
        if v:
            where.append(f"{col}=?"); args.append(v)
    return " AND ".join(where), args


@bp.get("/tickets")
@require_perm("tickets.view")
def tickets():
    where, args = _ticket_filters()
    page, off = _page()
    base = f"FROM tickets t JOIN orders o ON o.id=t.order_id JOIN events e ON e.id=t.event_id WHERE {where}"
    total = g.db.scalar(f"SELECT COUNT(*) {base}", args)
    rows = g.db.all(f"SELECT t.*, o.public_id AS order_public, o.buyer_name, o.buyer_email, e.name AS event_name {base} ORDER BY t.id DESC LIMIT ? OFFSET ?",
                    (*args, PER_PAGE, off))
    return render_template("admin/tickets.html", rows=rows, total=total, page=page, pages=max(1, -(-total // PER_PAGE)),
                           events=g.db.all("SELECT id,name FROM events ORDER BY name"), q=request.args)


@bp.get("/tickets/<int:tid>")
@require_perm("tickets.view")
def ticket_detail(tid):
    t = g.db.one("SELECT * FROM tickets WHERE id=?", (tid,)) or abort(404)
    return render_template("admin/ticket.html", t=t, order=g.db.one("SELECT * FROM orders WHERE id=?", (t["order_id"],)),
                           event=get_event(g.db, t["event_id"]),
                           scans=g.db.all("SELECT s.*, u.email AS user_email FROM ticket_scans s LEFT JOIN users u ON u.id=s.user_id WHERE s.ticket_id=? ORDER BY s.id DESC", (tid,)))


@bp.get("/tickets/<int:tid>/pdf")
@require_perm("tickets.view")
def ticket_pdf(tid):
    t = g.db.one("SELECT * FROM tickets WHERE id=?", (tid,)) or abort(404)
    audit("ticket.pdf_downloaded", "ticket", t["ticket_number"])
    return send_file(pdfgen.ensure_pdf(g.db, g.cfg, t), mimetype="application/pdf", as_attachment=True, download_name=f"{t['ticket_number']}.pdf")


@bp.post("/tickets/<int:tid>/rebuild")
@require_perm("tickets.manage")
def ticket_rebuild(tid):
    t = g.db.one("SELECT * FROM tickets WHERE id=?", (tid,)) or abort(404)
    pdfgen.ensure_pdf(g.db, g.cfg, t, force=True)
    audit("ticket.pdf_rebuilt", "ticket", t["ticket_number"])
    flash("PDF rebuilt.")
    return redirect(url_for("admin.ticket_detail", tid=tid))


@bp.post("/tickets/<int:tid>/void")
@require_perm("tickets.manage")
def ticket_void(tid):
    t = g.db.one("SELECT * FROM tickets WHERE id=?", (tid,)) or abort(404)
    try:
        reason = clean_text(request.form.get("reason"), 200, True, "Reason")
    except ValueError as e:
        flash(str(e)); return redirect(url_for("admin.ticket_detail", tid=tid))
    if t["status"] == "redeemed":
        flash("This ticket has already been used for entry and cannot be voided.")
    else:
        g.db.execute("UPDATE tickets SET status='void' WHERE id=? AND status='valid'", (tid,))
        audit("ticket.voided", "ticket", t["ticket_number"], {"reason": reason})
        flash("Ticket voided. Its QR code will be refused at the gate.")
    return redirect(url_for("admin.ticket_detail", tid=tid))


# ------------------------------------------------------------------ orders & payments
@bp.get("/orders")
@require_perm("orders.view")
def orders():
    where, args = ["1=1"], []
    q = request.args.get("q", "").strip()
    if q:
        where.append("(o.public_id LIKE ? ESCAPE '\\' OR o.buyer_email LIKE ? ESCAPE '\\' OR o.buyer_name LIKE ? ESCAPE '\\' "
                     "OR EXISTS (SELECT 1 FROM tickets t WHERE t.order_id=o.id AND t.ticket_number LIKE ? ESCAPE '\\'))")
        args += [_like(q)] * 4
    for field, col in (("event", "o.event_id"), ("status", "o.status")):
        v = request.args.get(field, "")
        if v:
            where.append(f"{col}=?"); args.append(v)
    pay = request.args.get("payment", "")
    if pay:
        where.append("(SELECT status FROM payments p WHERE p.order_id=o.id ORDER BY p.id DESC LIMIT 1)=?"); args.append(pay)
    page, off = _page()
    base = f"FROM orders o JOIN events e ON e.id=o.event_id WHERE {' AND '.join(where)}"
    total = g.db.scalar(f"SELECT COUNT(*) {base}", args)
    rows = g.db.all(f"""SELECT o.*, e.name AS event_name,
        (SELECT status FROM payments p WHERE p.order_id=o.id ORDER BY p.id DESC LIMIT 1) AS payment_status,
        (SELECT COALESCE(SUM(quantity),0) FROM order_items WHERE order_id=o.id) AS qty {base} ORDER BY o.id DESC LIMIT ? OFFSET ?""", (*args, PER_PAGE, off))
    return render_template("admin/orders.html", rows=rows, total=total, page=page, pages=max(1, -(-total // PER_PAGE)),
                           events=g.db.all("SELECT id,name FROM events ORDER BY name"), q=request.args)


@bp.get("/orders/<int:oid>")
@require_perm("orders.view")
def order_detail(oid):
    o = g.db.one("SELECT * FROM orders WHERE id=?", (oid,)) or abort(404)
    refunds = g.db.all("SELECT * FROM refunds WHERE order_id=? ORDER BY id", (oid,))
    left = o["total_minor"] - sum(r["amount_minor"] for r in refunds)
    return render_template("admin/order.html", o=o, event=get_event(g.db, o["event_id"]), refunds=refunds, left=left, items=orders_mod.order_items(g.db, oid),
                           tickets=orders_mod.order_tickets(g.db, oid), payments=orders_mod.order_payments(g.db, oid),
                           emails=g.db.all("SELECT id,kind,to_email,status,attempts,last_error,created_at,sent_at FROM email_outbox WHERE order_id=? ORDER BY id DESC", (oid,)),
                           log=g.db.all("SELECT * FROM audit_log WHERE entity_type='order' AND entity_id=? ORDER BY id DESC", (o["public_id"],)))


@bp.post("/orders/<int:oid>/resend")
@require_perm("orders.manage")
def order_resend(oid):
    o = g.db.one("SELECT * FROM orders WHERE id=?", (oid,)) or abort(404)
    if o["status"] != "paid":
        abort(400, "Only paid orders have tickets to send.")
    with g.db.tx():
        emailer.queue_confirmation(g.db, g.cfg, o)
        audit("order.email_requeued", "order", o["public_id"])
    postprocess.spawn(g.cfg, oid)
    flash("Confirmation email queued." if emailer.smtp_configured(g.cfg) else "Queued, but SMTP is not configured so it has not been sent yet.")
    return redirect(url_for("admin.order_detail", oid=oid))


@bp.post("/emails/retry")
@require_perm("orders.manage")
def emails_retry():
    g.db.execute("UPDATE email_outbox SET status='pending', attempts=0 WHERE status='failed'")
    sent, failed, skipped = emailer.deliver_pending(g.db, g.cfg, 50)
    audit("email.retry", None, None, {"sent": sent, "failed": failed, "skipped_no_smtp": skipped})
    flash(f"Sent {sent}, failed {failed}" + (f", {skipped} waiting because SMTP is not configured." if skipped else "."))
    return redirect(url_for("admin.dashboard"))


# ------------------------------------------------------------------ distribution + exports
@bp.get("/distribution")
@require_perm("tickets.view")
def distribution():
    event_id = request.args.get("event", type=int)
    events_ = g.db.all("SELECT id,name FROM events ORDER BY event_date DESC")
    event_id = event_id or (events_[0]["id"] if events_ else None)
    rows = []
    if event_id:
        ev = get_event(g.db, event_id) or abort(404)
        for c in g.db.all("SELECT * FROM ticket_categories WHERE event_id=? ORDER BY sort_order,id", (event_id,)):
            st = category_state(g.db, c, ev)
            red = g.db.scalar("SELECT COUNT(*) FROM tickets WHERE category_id=? AND status='redeemed'", (c["id"],))
            rev = g.db.scalar("SELECT COALESCE(SUM(oi.line_total_minor),0) FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE oi.category_id=? AND o.status='paid'", (c["id"],))
            rows.append({"cat": c, "state": st, "sold": sold_count(g.db, c["id"]), "redeemed": red, "revenue": rev})
        event = ev
    else:
        event = None
    return render_template("admin/distribution.html", rows=rows, event=event, events=events_)


def _csv(name, header, rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    for r in rows:
        w.writerow([csv_safe(c) for c in r])
    audit("export.csv", None, None, {"file": name, "rows": len(rows)})
    return Response("﻿" + buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@bp.get("/export/tickets.csv")
@require_perm("exports")
def export_tickets():
    where, args = _ticket_filters()
    rows = g.db.all(f"""SELECT t.ticket_number, e.name, t.category_name, t.attendee_name, t.attendee_email, t.status, o.public_id, o.buyer_name,
        o.buyer_email, o.buyer_phone, t.issued_at, t.redeemed_at FROM tickets t JOIN orders o ON o.id=t.order_id JOIN events e ON e.id=t.event_id
        WHERE {where} ORDER BY t.ticket_number""", args)
    return _csv("tickets.csv", ["Ticket number", "Event", "Category", "Attendee", "Attendee email", "Status", "Order", "Buyer", "Buyer email", "Buyer phone", "Issued (UTC)", "Redeemed (UTC)"], [list(r) for r in rows])


@bp.get("/export/orders.csv")
@require_perm("exports")
def export_orders():
    where, args = ["1=1"], []
    for field, col in (("event", "o.event_id"), ("status", "o.status")):
        v = request.args.get(field, "")
        if v:
            where.append(f"{col}=?"); args.append(v)
    rows = g.db.all(f"""SELECT o.public_id, e.name, o.status, (SELECT status FROM payments p WHERE p.order_id=o.id ORDER BY p.id DESC LIMIT 1),
        o.currency, o.subtotal_minor/100.0, o.fee_minor/100.0, o.total_minor/100.0, o.buyer_name, o.buyer_email, o.buyer_phone,
        (SELECT COALESCE(SUM(quantity),0) FROM order_items WHERE order_id=o.id), o.created_at, o.paid_at
        FROM orders o JOIN events e ON e.id=o.event_id WHERE {' AND '.join(where)} ORDER BY o.id""", args)
    return _csv("orders.csv", ["Order", "Event", "Order status", "Payment status", "Currency", "Subtotal", "Fees", "Total", "Buyer", "Buyer email", "Buyer phone", "Tickets", "Created (UTC)", "Paid (UTC)"], [list(r) for r in rows])


# ------------------------------------------------------------------ gate scanner
@bp.get("/scan")
@require_perm("scan")
def scan():
    return render_template("admin/scan.html", events=g.db.all("SELECT id,name,event_date FROM events ORDER BY event_date DESC"))


@bp.post("/scan/verify")
@require_perm("scan")
@rate_limit("scan", 240, 60)
def scan_verify():
    code = (request.form.get("code") or "")[:300]
    mode = request.form.get("mode", "admit")
    event_id = request.form.get("event", type=int)
    gate = clean_text(request.form.get("gate"), 40)
    if mode == "check":
        res = verification.check(g.db, g.cfg, code, g.user, gate)
    else:
        res = verification.redeem(g.db, g.cfg, code, g.user, gate, event_id)
    return jsonify(res)


# ------------------------------------------------------------------ audit
@bp.get("/audit")
@require_perm("audit.view")
def audit_log():
    page, off = _page()
    where, args = ["1=1"], []
    q = request.args.get("q", "").strip()
    if q:
        where.append("(action LIKE ? ESCAPE '\\' OR entity_id LIKE ? ESCAPE '\\' OR actor_label LIKE ? ESCAPE '\\' OR details LIKE ? ESCAPE '\\')"); args += [_like(q)] * 4
    if request.args.get("entity"): where.append("entity_type=?"); args.append(request.args["entity"])
    if request.args.get("actor"): where.append("actor_label=?"); args.append(request.args["actor"])
    from ..modules import stats as _st
    lo, hi = _st._range(_st.parse_date(request.args.get("from")), _st.parse_date(request.args.get("to")))
    where.append("ts>=? AND ts<?"); args += [lo, hi]
    w = " AND ".join(where)
    total = g.db.scalar(f"SELECT COUNT(*) FROM audit_log WHERE {w}", args)
    rows = g.db.all(f"SELECT * FROM audit_log WHERE {w} ORDER BY id DESC LIMIT ? OFFSET ?", (*args, PER_PAGE, off))
    return render_template("admin/audit.html", rows=rows, total=total, page=page, pages=max(1, -(-total // PER_PAGE)), q=request.args,
                           entities=[r[0] for r in g.db.all("SELECT DISTINCT entity_type FROM audit_log WHERE entity_type IS NOT NULL ORDER BY 1")],
                           actors=[r[0] for r in g.db.all("SELECT DISTINCT actor_label FROM audit_log WHERE actor_label IS NOT NULL ORDER BY 1")])


# Stage 10: the rest of the dashboard lives in sibling modules that register on this same blueprint.
from . import admin_security, admin_dash, admin_events, admin_orders, admin_content, admin_media, admin_people, admin_reports, admin_finance, admin_publish  # noqa: E402,F401
