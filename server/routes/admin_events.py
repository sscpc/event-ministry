"""Event management beyond create/edit: list, publish, feature, preview, delete, cover, gallery and categories."""
import re
from datetime import datetime, timezone
from pathlib import Path

from flask import abort, flash, g, redirect, render_template, request, url_for

from ..db import utcnow
from ..modules import media as media_mod
from ..modules.ticket_config import get_event
from ..security import audit, clean_text, require_perm
from ..util import fmt_money
from .admin import PER_PAGE, _like, _page, bp


@bp.get("/events")
@require_perm("tickets.view")
def events():
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    q = request.args.get("q", "").strip()
    st = request.args.get("status", "")
    cat = request.args.get("category", "")
    sort = request.args.get("sort", "date_desc")
    where, args = ["1=1"], []
    if q:
        where.append("(e.name LIKE ? ESCAPE '\\' OR e.slug LIKE ? ESCAPE '\\' OR e.venue LIKE ? ESCAPE '\\')"); args += [_like(q)] * 3
    if st == "upcoming": where.append("e.event_date>=?"); args.append(today)
    elif st == "past": where.append("e.event_date<?"); args.append(today)
    elif st == "draft": where.append("e.published=0")
    elif st == "published": where.append("e.published=1")
    elif st == "featured": where.append("e.featured=1")
    if cat.isdigit(): where.append("e.category_id=?"); args.append(int(cat))
    order = {"date_asc": "e.event_date, e.event_time", "name": "e.name COLLATE NOCASE", "sold": "sold DESC"}.get(sort, "e.event_date DESC, e.event_time DESC")
    rows = g.db.all(f"""SELECT e.*, c.name AS category_name,
        (SELECT COALESCE(SUM(oi.quantity),0) FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE o.event_id=e.id AND o.status='paid') AS sold,
        (SELECT COALESCE(SUM(quantity_total),0) FROM ticket_categories k WHERE k.event_id=e.id) AS capacity
        FROM events e LEFT JOIN event_categories c ON c.id=e.category_id WHERE {' AND '.join(where)} ORDER BY {order}""", args)
    return render_template("admin/events.html", rows=rows, today=today, q=request.args, categories=g.db.all("SELECT * FROM event_categories ORDER BY sort_order, name"))


def _back(event_id):
    return redirect(url_for("admin.event_edit", event_id=event_id))


@bp.get("/events/<int:event_id>/preview")
@require_perm("tickets.view")
def event_preview(event_id):
    from .public import render_event_page
    e = get_event(g.db, event_id) or abort(404)
    resp = render_event_page(e, preview=True)
    return resp


@bp.post("/events/<int:event_id>/publish")
@require_perm("events.manage")
def event_publish(event_id):
    e = get_event(g.db, event_id) or abort(404)
    new = 0 if e["published"] else 1
    if new and not g.db.scalar("SELECT COUNT(*) FROM ticket_categories WHERE event_id=? AND status!='hidden'", (event_id,)):
        flash("Add at least one ticket category before publishing."); return _back(event_id)
    with g.db.tx():
        g.db.execute("UPDATE events SET published=?, updated_at=? WHERE id=?", (new, utcnow(), event_id))
        audit("event.published" if new else "event.unpublished", "event", event_id, {"name": e["name"]})
    flash("Event published. It is now visible on the public site." if new else "Event unpublished. It is no longer visible to visitors.")
    return _back(event_id)


@bp.post("/events/<int:event_id>/feature")
@require_perm("events.manage")
def event_feature(event_id):
    e = get_event(g.db, event_id) or abort(404)
    new = 0 if e["featured"] else 1
    g.db.execute("UPDATE events SET featured=?, updated_at=? WHERE id=?", (new, utcnow(), event_id))
    audit("event.featured" if new else "event.unfeatured", "event", event_id, {"name": e["name"]})
    flash("Event is now featured on the homepage." if new else "Event removed from the homepage feature.")
    return redirect(request.form.get("next") if (request.form.get("next") or "").startswith("/admin") else url_for("admin.events"))


@bp.post("/events/<int:event_id>/delete")
@require_perm("events.manage")
def event_delete(event_id):
    e = get_event(g.db, event_id) or abort(404)
    if g.db.scalar("SELECT COUNT(*) FROM orders WHERE event_id=?", (event_id,)):
        flash("This event has orders and cannot be deleted. Unpublish it instead."); return _back(event_id)
    if (request.form.get("confirm_name") or "").strip() != e["name"]:
        flash("The name you typed does not match, so nothing was deleted."); return _back(event_id)
    with g.db.tx():
        g.db.execute("DELETE FROM event_gallery WHERE event_id=?", (event_id,))
        g.db.execute("DELETE FROM ticket_categories WHERE event_id=?", (event_id,))
        g.db.execute("DELETE FROM ticket_sequences WHERE event_id=?", (event_id,))
        g.db.execute("DELETE FROM events WHERE id=?", (event_id,))
        audit("event.deleted", "event", event_id, {"name": e["name"], "slug": e["slug"], "date": e["event_date"]})
    if e["poster_path"]:
        stem = Path(e["poster_path"]).name[:-4]
        for f in list((Path(g.cfg.storage_dir) / "posters").glob(stem + "*")):
            f.unlink(missing_ok=True)
    flash(f"Event “{e['name']}” deleted.")
    return redirect(url_for("admin.events"))


@bp.post("/events/<int:event_id>/cover")
@require_perm("events.manage")
def event_cover(event_id):
    get_event(g.db, event_id) or abort(404)
    mid = (request.form.get("media_id") or "").strip()
    if mid:
        if not mid.isdigit() or not g.db.one("SELECT 1 FROM media WHERE id=? AND kind='image'", (int(mid),)):
            flash("Choose an image from the media library."); return _back(event_id)
    g.db.execute("UPDATE events SET cover_media_id=?, updated_at=? WHERE id=?", (int(mid) if mid else None, utcnow(), event_id))
    audit("event.cover_changed", "event", event_id, {"media": mid or None})
    flash("Cover image updated." if mid else "Cover image removed.")
    return _back(event_id)


@bp.post("/events/<int:event_id>/gallery")
@require_perm("events.manage")
def event_gallery(event_id):
    get_event(g.db, event_id) or abort(404)
    action = request.form.get("action")
    mid = request.form.get("media_id", "")
    if not mid.isdigit() or not g.db.one("SELECT 1 FROM media WHERE id=?", (int(mid),)):
        flash("Choose an item from the media library."); return _back(event_id)
    mid = int(mid)
    with g.db.tx():
        if action == "add":
            nxt = (g.db.scalar("SELECT COALESCE(MAX(sort_order),0)+1 FROM event_gallery WHERE event_id=?", (event_id,)))
            g.db.execute("INSERT OR IGNORE INTO event_gallery (event_id,media_id,sort_order) VALUES (?,?,?)", (event_id, mid, nxt))
        elif action == "remove":
            g.db.execute("DELETE FROM event_gallery WHERE event_id=? AND media_id=?", (event_id, mid))
        elif action in ("up", "down"):
            rows = [r["media_id"] for r in g.db.all("SELECT media_id FROM event_gallery WHERE event_id=? ORDER BY sort_order, id", (event_id,))]
            if mid in rows:
                i = rows.index(mid); j = i - 1 if action == "up" else i + 1
                if 0 <= j < len(rows):
                    rows[i], rows[j] = rows[j], rows[i]
                for n, m in enumerate(rows):
                    g.db.execute("UPDATE event_gallery SET sort_order=? WHERE event_id=? AND media_id=?", (n, event_id, m))
        else:
            abort(400)
        audit("event.gallery_changed", "event", event_id, {"action": action, "media": mid})
    return _back(event_id)


# ------------------------------------------------------------------ event categories
@bp.route("/event-categories", methods=["GET", "POST"])
@require_perm("events.manage")
def event_categories():
    if request.method == "POST":
        try:
            name = clean_text(request.form.get("name"), 40, True, "Category name")
        except ValueError as e:
            flash(str(e)); return redirect(url_for("admin.event_categories"))
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "category"
        if g.db.one("SELECT 1 FROM event_categories WHERE lower(name)=lower(?) OR slug=?", (name, slug)):
            flash("A category with that name already exists.")
        else:
            cid = g.db.execute("INSERT INTO event_categories (name,slug,sort_order,created_at) VALUES (?,?,?,?)",
                               (name, slug, (g.db.scalar("SELECT COALESCE(MAX(sort_order),0)+1 FROM event_categories")), utcnow())).lastrowid
            audit("event_category.created", "event_category", cid, {"name": name})
            flash("Category added.")
        return redirect(url_for("admin.event_categories"))
    rows = g.db.all("SELECT c.*, (SELECT COUNT(*) FROM events e WHERE e.category_id=c.id) AS n FROM event_categories c ORDER BY sort_order, name")
    return render_template("admin/event_categories.html", rows=rows)


@bp.post("/event-categories/<int:cid>")
@require_perm("events.manage")
def event_category_update(cid):
    c = g.db.one("SELECT * FROM event_categories WHERE id=?", (cid,)) or abort(404)
    if request.form.get("action") == "delete":
        with g.db.tx():
            g.db.execute("UPDATE events SET category_id=NULL WHERE category_id=?", (cid,))
            g.db.execute("DELETE FROM event_categories WHERE id=?", (cid,))
            audit("event_category.deleted", "event_category", cid, {"name": c["name"]})
        flash("Category deleted. Events that used it now have no category.")
    else:
        try:
            name = clean_text(request.form.get("name"), 40, True, "Category name")
        except ValueError as e:
            flash(str(e)); return redirect(url_for("admin.event_categories"))
        if g.db.one("SELECT 1 FROM event_categories WHERE lower(name)=lower(?) AND id!=?", (name, cid)):
            flash("A category with that name already exists.")
        else:
            g.db.execute("UPDATE event_categories SET name=? WHERE id=?", (name, cid))
            audit("event_category.renamed", "event_category", cid, {"from": c["name"], "to": name})
            flash("Category renamed.")
    return redirect(url_for("admin.event_categories"))


@bp.route("/events/<int:event_id>/portfolio", methods=["GET", "POST"])
@require_perm("events.manage")
def event_portfolio(event_id):
    e = get_event(g.db, event_id) or abort(404)
    keys = ("overview", "highlights", "stats", "sponsors", "coverage")
    if request.method == "POST":
        vals = [(request.form.get(k) or "").replace("\r\n", "\n").strip()[:4000] for k in keys]
        g.db.execute("INSERT OR REPLACE INTO event_portfolio (event_id,overview,highlights,stats,sponsors,coverage,stats_verified) VALUES (?,?,?,?,?,?,?)",
                     (event_id, *vals, 1 if request.form.get("stats_verified") else 0))
        audit("event.portfolio_saved", "event", event_id)
        flash("Portfolio saved.", "ok")
        return redirect(url_for(".event_portfolio", event_id=event_id))
    row = g.db.one("SELECT * FROM event_portfolio WHERE event_id=?", (event_id,))
    return render_template("admin/portfolio.html", event=e, p=dict(row) if row else {})
