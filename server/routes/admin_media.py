"""Media library: upload (images are re-encoded and optimised), organise by event, replace, describe, delete."""
from flask import abort, flash, g, redirect, render_template, request, url_for

from ..db import utcnow
from ..modules import media as media_mod
from ..security import audit, clean_text, require_perm
from .admin import PER_PAGE, _like, _page, bp


def _back(default="admin.media"):
    nxt = request.form.get("next", "")
    return redirect(nxt if nxt.startswith("/admin/") else url_for(default))


@bp.get("/media")
@require_perm("media.manage")
def media():
    where, args = ["1=1"], []
    q = request.args.get("q", "").strip()
    if q:
        where.append("(m.alt LIKE ? ESCAPE '\\' OR m.original_name LIKE ? ESCAPE '\\' OR m.description LIKE ? ESCAPE '\\')"); args += [_like(q)] * 3
    if request.args.get("kind") in ("image", "video"):
        where.append("m.kind=?"); args.append(request.args["kind"])
    ev = request.args.get("event", "")
    if ev == "none":
        where.append("m.event_id IS NULL")
    elif ev.isdigit():
        where.append("m.event_id=?"); args.append(int(ev))
    page, off = _page()
    total = g.db.scalar(f"SELECT COUNT(*) FROM media m WHERE {' AND '.join(where)}", args)
    rows = g.db.all(f"SELECT m.*, e.name event_name FROM media m LEFT JOIN events e ON e.id=m.event_id WHERE {' AND '.join(where)} ORDER BY m.id DESC LIMIT ? OFFSET ?", (*args, 24, off))
    items = [{"m": m, "usage": media_mod.usage(g.db, m["id"])} for m in rows]
    used = g.db.scalar("SELECT COALESCE(SUM(size_bytes),0) FROM media")
    return render_template("admin/media.html", items=items, total=total, page=page, pages=max(1, -(-total // 24)), q=request.args,
                           events=g.db.all("SELECT id,name FROM events ORDER BY name"), used=used, media_url=media_mod.url)


@bp.post("/media/upload")
@require_perm("media.manage")
def media_upload():
    f = request.files.getlist("file")
    f = [x for x in f if x and x.filename]
    if not f:
        flash("Choose a file to upload."); return _back()
    try:
        alt = clean_text(request.form.get("alt"), 160, False, "Alt text")
        desc = clean_text(request.form.get("description"), 300, False, "Description")
    except ValueError as e:
        flash(str(e)); return _back()
    eid = request.form.get("event_id", "")
    eid = int(eid) if eid.isdigit() and g.db.one("SELECT 1 FROM events WHERE id=?", (int(eid),)) else None
    use_as = request.form.get("use_as")
    done, errs = [], []
    for up in f[:20]:
        try:
            data = up.read(media_mod.VIDEO_MAX + 1)
            with g.db.tx():
                mid = media_mod.create(g.db, g.cfg, data, up.filename, alt, desc, eid, g.user)
                audit("media.uploaded", "media", mid, {"name": up.filename, "event": eid})
                if use_as and eid:
                    m = g.db.one("SELECT kind FROM media WHERE id=?", (mid,))
                    if m["kind"] == "image" and use_as == "cover":
                        g.db.execute("UPDATE events SET cover_media_id=?, updated_at=? WHERE id=?", (mid, utcnow(), eid))
                    elif m["kind"] == "image" and use_as == "gallery":
                        n = g.db.scalar("SELECT COALESCE(MAX(sort_order),0)+1 FROM event_gallery WHERE event_id=?", (eid,))
                        g.db.execute("INSERT OR IGNORE INTO event_gallery (event_id,media_id,sort_order) VALUES (?,?,?)", (eid, mid, n))
            done.append(mid)
        except media_mod.MediaError as e:
            errs.append(f"{up.filename}: {e}")
    if done:
        flash(f"Uploaded {len(done)} file{'s' if len(done) != 1 else ''}." + (" Images were optimised and resized automatically." if done else ""))
    for e in errs:
        flash(e)
    return _back()


@bp.post("/media/<int:mid>")
@require_perm("media.manage")
def media_edit(mid):
    g.db.one("SELECT 1 FROM media WHERE id=?", (mid,)) or abort(404)
    try:
        alt = clean_text(request.form.get("alt"), 160, False, "Alt text")
        desc = clean_text(request.form.get("description"), 300, False, "Description")
    except ValueError as e:
        flash(str(e)); return _back()
    eid = request.form.get("event_id", "")
    eid = int(eid) if eid.isdigit() and g.db.one("SELECT 1 FROM events WHERE id=?", (int(eid),)) else None
    with g.db.tx():
        g.db.execute("UPDATE media SET alt=?, description=?, event_id=?, updated_at=? WHERE id=?", (alt, desc, eid, utcnow(), mid))
        audit("media.edited", "media", mid)
    flash("Media details saved.")
    return _back()


@bp.post("/media/<int:mid>/replace")
@require_perm("media.manage")
def media_replace(mid):
    g.db.one("SELECT 1 FROM media WHERE id=?", (mid,)) or abort(404)
    up = request.files.get("file")
    if not up or not up.filename:
        flash("Choose a replacement file."); return _back()
    try:
        with g.db.tx():
            media_mod.replace(g.db, g.cfg, mid, up.read(media_mod.VIDEO_MAX + 1), up.filename)
            audit("media.replaced", "media", mid, {"name": up.filename})
    except media_mod.MediaError as e:
        flash(str(e)); return _back()
    flash("File replaced everywhere it is used.")
    return _back()


@bp.post("/media/<int:mid>/delete")
@require_perm("media.manage")
def media_delete(mid):
    g.db.one("SELECT 1 FROM media WHERE id=?", (mid,)) or abort(404)
    try:
        with g.db.tx():
            media_mod.delete(g.db, g.cfg, mid)
            audit("media.deleted", "media", mid)
    except media_mod.MediaError as e:
        flash(str(e)); return _back()
    flash("Media deleted.")
    return _back()
