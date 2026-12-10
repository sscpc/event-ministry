"""Website CMS (text, images, announcements, promotions), site settings and the read-only system view."""
import re
from datetime import datetime

from flask import abort, flash, g, make_response, redirect, render_template, request, url_for

from .. import seo
from ..db import utcnow
from ..modules import cms, settings as site_settings
from ..security import audit, clean_text, has_perm, require_perm
from .admin import bp

URL_OK = re.compile(r"^(https://[^\s<>\"']{3,}|/[A-Za-z0-9/_\-#?=&.]*)$")


# ------------------------------------------------------------------ page text & images
@bp.get("/content")
@require_perm("content.manage")
def content():
    html = seo._index_source(g.cfg)
    flds = cms.fields(html)
    live, draft = cms.values(g.db), cms.values(g.db, True)
    group = request.args.get("g", "home")
    if group not in dict(cms.GROUPS) and group != "images":
        group = "home"
    media = g.db.all("SELECT id,alt,original_name,stored_name FROM media WHERE kind='image' ORDER BY id DESC LIMIT 200")
    img_live = {s: live.get(f"img.{s}", "") for s, _, _ in cms.IMAGE_SLOTS}
    img_draft = {s: draft.get(f"img.{s}", "") for s, _, _ in cms.IMAGE_SLOTS}
    return render_template("admin/content.html", fields=[f for f in flds if f["group"] == group], group=group, groups=cms.GROUPS,
                           live=live, draft=draft, pending=cms.pending_count(g.db), slots=cms.IMAGE_SLOTS, media=media,
                           img_live=img_live, img_draft=img_draft, preview_view=group if group in cms.VIEW_OF_GROUP else "home")


@bp.post("/content")
@require_perm("content.manage")
def content_save():
    group = request.form.get("g", "home")
    errs, changed = cms.save_draft(g.db, seo._index_source(g.cfg), request.form, g.user["email"])
    if errs:
        for e in errs:
            flash(e)
    else:
        flash("Draft saved. Use Preview to check it, then Publish to make it live." if changed else "Nothing changed.")
    return redirect(url_for("admin.content", g=group))


@bp.post("/content/publish")
@require_perm("content.manage")
def content_publish():
    n = cms.publish(g.db, g.user["email"])
    flash((f"Published {n} change{'s' if n != 1 else ''} to the website." if n else "There is nothing to publish.")
          + (" Open Publish to website to send it to your live site." if n and g.cfg.publish_repo else ""))
    return redirect(url_for("admin.content", g=request.form.get("g", "home")))


@bp.post("/content/discard")
@require_perm("content.manage")
def content_discard():
    n = cms.discard(g.db)
    flash(f"Discarded {n} unpublished change{'s' if n != 1 else ''}.")
    return redirect(url_for("admin.content", g=request.form.get("g", "home")))


@bp.get("/content/preview/<view>")
@require_perm("content.manage")
def content_preview(view):
    if view not in seo.VIEWS:
        abort(404)
    resp = make_response(seo.render_site_page(g.cfg, view, g.db, draft=True))
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    # The marketing page uses a few inline scripts that the admin CSP forbids. This preview only ever contains the page's own
    # markup plus text that was HTML-escaped on output, cannot submit forms elsewhere and cannot be framed.
    resp.headers["Content-Security-Policy"] = ("default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                                               "font-src https://fonts.gstatic.com; img-src 'self' data: blob:; connect-src 'self' https://cdn.jsdelivr.net; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; object-src 'none'")
    return resp


# ------------------------------------------------------------------ announcements
def _dt(v, label):
    v = (v or "").strip()
    if not v:
        return None
    try:
        return datetime.strptime(v, "%Y-%m-%dT%H:%M").strftime("%Y-%m-%dT%H:%M:00Z")
    except ValueError:
        raise ValueError(f"{label}: enter a valid date and time.")


def _link(label, url):
    label = clean_text(label, 40, False, "Link text")
    url = (url or "").strip()
    if url and not URL_OK.match(url):
        raise ValueError("Link address must start with https:// or be a page on this site such as /tickets.")
    return label, url


@bp.get("/announcements")
@require_perm("content.manage")
def announcements():
    return render_template("admin/announcements.html", rows=g.db.all("SELECT * FROM announcements ORDER BY id DESC"),
                           master=site_settings.load(g.db).get("site.announcements") != "0")


@bp.post("/announcements")
@bp.post("/announcements/<int:aid>")
@require_perm("content.manage")
def announcement_save(aid=None):
    f = request.form
    try:
        msg = clean_text(f.get("message"), 200, True, "Message")
        label, url = _link(f.get("link_label"), f.get("link_url"))
        s, e = _dt(f.get("starts_at"), "Start"), _dt(f.get("ends_at"), "End")
        if s and e and e <= s:
            raise ValueError("The end must be after the start.")
    except ValueError as ex:
        flash(str(ex)); return redirect(url_for("admin.announcements"))
    now = utcnow()
    with g.db.tx():
        if aid:
            g.db.one("SELECT 1 FROM announcements WHERE id=?", (aid,)) or abort(404)
            g.db.execute("UPDATE announcements SET message=?,link_label=?,link_url=?,starts_at=?,ends_at=?,active=?,updated_at=? WHERE id=?",
                         (msg, label, url, s, e, 1 if f.get("active") else 0, now, aid))
        else:
            aid = g.db.execute("INSERT INTO announcements (message,link_label,link_url,starts_at,ends_at,active,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                               (msg, label, url, s, e, 1 if f.get("active", "1") else 0, now, now)).lastrowid
        audit("announcement.saved", "announcement", aid, {"message": msg[:80]})
    flash("Announcement saved.")
    return redirect(url_for("admin.announcements"))


@bp.post("/announcements/<int:aid>/delete")
@require_perm("content.manage")
def announcement_delete(aid):
    with g.db.tx():
        g.db.execute("DELETE FROM announcements WHERE id=?", (aid,))
        audit("announcement.deleted", "announcement", aid)
    flash("Announcement deleted.")
    return redirect(url_for("admin.announcements"))


# ------------------------------------------------------------------ promotions
@bp.get("/promos")
@require_perm("content.manage")
def promos():
    return render_template("admin/promos.html", rows=g.db.all("SELECT * FROM promos ORDER BY sort_order, id"),
                           media=g.db.all("SELECT id,alt,original_name FROM media WHERE kind='image' ORDER BY id DESC LIMIT 200"))


@bp.post("/promos")
@bp.post("/promos/<int:pid>")
@require_perm("content.manage")
def promo_save(pid=None):
    f = request.form
    try:
        title = clean_text(f.get("title"), 80, True, "Title")
        body = clean_text(f.get("body"), 300, False, "Text")
        label, url = _link(f.get("button_label"), f.get("button_url"))
        mid = f.get("media_id", "")
        if mid and (not mid.isdigit() or not g.db.one("SELECT 1 FROM media WHERE id=? AND kind='image'", (int(mid),))):
            raise ValueError("Choose an image from the media library.")
        order = int(f.get("sort_order") or 0)
        if not 0 <= order <= 999:
            raise ValueError("Order must be between 0 and 999.")
    except ValueError as ex:
        flash(str(ex)); return redirect(url_for("admin.promos"))
    now = utcnow()
    with g.db.tx():
        if pid:
            g.db.one("SELECT 1 FROM promos WHERE id=?", (pid,)) or abort(404)
            g.db.execute("UPDATE promos SET title=?,body=?,button_label=?,button_url=?,media_id=?,active=?,sort_order=?,updated_at=? WHERE id=?",
                         (title, body, label, url, int(mid) if mid else None, 1 if f.get("active") else 0, order, now, pid))
        else:
            pid = g.db.execute("INSERT INTO promos (title,body,button_label,button_url,media_id,active,sort_order,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                               (title, body, label, url, int(mid) if mid else None, 1 if f.get("active", "1") else 0, order, now, now)).lastrowid
        audit("promo.saved", "promo", pid, {"title": title})
    flash("Promotion saved.")
    return redirect(url_for("admin.promos"))


@bp.post("/promos/<int:pid>/delete")
@require_perm("content.manage")
def promo_delete(pid):
    with g.db.tx():
        g.db.execute("DELETE FROM promos WHERE id=?", (pid,))
        audit("promo.deleted", "promo", pid)
    flash("Promotion deleted.")
    return redirect(url_for("admin.promos"))


# ------------------------------------------------------------------ homepage partners (only verified ones are ever shown)
HTTPS_URL = re.compile(r"^https://[^\s<>\"']{3,}$")


@bp.get("/partners")
@require_perm("content.manage")
def partners():
    return render_template("admin/partners.html", rows=g.db.all("SELECT * FROM partners ORDER BY sort_order, name COLLATE NOCASE, id"),
                           media=g.db.all("SELECT id,alt,original_name FROM media WHERE kind='image' ORDER BY id DESC LIMIT 200"))


@bp.post("/partners")
@bp.post("/partners/<int:pid>")
@require_perm("content.manage")
def partner_save(pid=None):
    f = request.form
    try:
        name = clean_text(f.get("name"), 80, True, "Name")
        url = (f.get("website_url") or "").strip()
        if url and (len(url) > 300 or not HTTPS_URL.match(url)):
            raise ValueError("Website must start with https://")
        mid = f.get("media_id", "")
        if mid and (not mid.isdigit() or not g.db.one("SELECT 1 FROM media WHERE id=? AND kind='image'", (int(mid),))):
            raise ValueError("Choose a logo from the media library.")
        order = int(f.get("sort_order") or 0)
        if not 0 <= order <= 999:
            raise ValueError("Order must be between 0 and 999.")
        note = clean_text(f.get("verification_note"), 200, False, "Verification note")
        verified = 1 if f.get("verified") else 0
        if verified and not note:
            raise ValueError("Add a verification note (for example where the agreement to be listed is recorded) before marking a partner as verified.")
    except ValueError as ex:
        flash(str(ex)); return redirect(url_for("admin.partners"))
    now, who = utcnow(), g.user["email"]
    active = 1 if f.get("active") else 0
    with g.db.tx():
        if pid:
            row = g.db.one("SELECT * FROM partners WHERE id=?", (pid,)) or abort(404)
            v_by, v_at = (row["verified_by"], row["verified_at"]) if (verified and row["verified"]) else ((who, now) if verified else (None, None))
            g.db.execute("UPDATE partners SET name=?,website_url=?,media_id=?,verified=?,verified_by=?,verified_at=?,verification_note=?,active=?,sort_order=?,updated_at=? WHERE id=?",
                         (name, url, int(mid) if mid else None, verified, v_by, v_at, note, active, order, now, pid))
            changed = verified != row["verified"]
        else:
            pid = g.db.execute("INSERT INTO partners (name,website_url,media_id,verified,verified_by,verified_at,verification_note,active,sort_order,created_at,updated_at) "
                               "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (name, url, int(mid) if mid else None, verified, who if verified else None,
                                                                 now if verified else None, note, active, order, now, now)).lastrowid
            changed = bool(verified)
        audit("partner.saved", "partner", pid, {"name": name, "verified": verified, "active": active})
        if changed:
            audit("partner.verified" if verified else "partner.unverified", "partner", pid, {"name": name})
    flash("Partner saved." + ("" if verified else " It stays off the website until it is marked as verified."))
    return redirect(url_for("admin.partners"))


@bp.post("/partners/<int:pid>/delete")
@require_perm("content.manage")
def partner_delete(pid):
    with g.db.tx():
        g.db.execute("DELETE FROM partners WHERE id=?", (pid,))
        audit("partner.deleted", "partner", pid)
    flash("Partner deleted.")
    return redirect(url_for("admin.partners"))


# ------------------------------------------------------------------ settings
@bp.get("/settings")
@require_perm("settings.manage")
def settings():
    s = site_settings.load(g.db)
    media = g.db.all("SELECT id,alt,original_name FROM media WHERE kind='image' ORDER BY id DESC LIMIT 200")
    return render_template("admin/settings.html", s=s, groups=site_settings.GROUPS, fields=site_settings.FIELDS, media=media,
                           seo_fields=list(site_settings.seo_override_fields()), form=None)


@bp.post("/settings/<group>")
@require_perm("settings.manage")
def settings_save(group):
    if group not in dict(site_settings.GROUPS):
        abort(404)
    errs = site_settings.save(g.db, request.form, g.user["email"], {group})
    if errs:
        for e in errs:
            flash(e)
    else:
        flash("Settings saved. The public website now reflects them.")
    return redirect(url_for("admin.settings") + f"#g-{group}")


# ------------------------------------------------------------------ essential system configuration (read-only; secrets never shown)
def _set(v):
    return "Configured" if v else "Not set"


@bp.get("/system")
@require_perm("settings.manage")
def system():
    c = g.cfg
    rows = [
        ("Website address", c.base_url, "EM_BASE_URL"),
        ("HTTPS", "Yes" if c.cookie_secure else "No - set EM_BASE_URL to your https:// domain before launch", "EM_BASE_URL"),
        ("Time zone", c.timezone, "EM_TZ"),
        ("Default currency", c.default_currency, "EM_DEFAULT_CURRENCY"),
        ("Ticket reservation (minutes)", str(c.reservation_minutes), "EM_RESERVATION_MINUTES"),
        ("Payment gateway", c.gateway_name or "Not set (checkout disabled)", "EM_PAYMENT_GATEWAY"),
        ("PayHere merchant", _set(c.payhere_merchant_id and c.payhere_merchant_secret), "EM_PAYHERE_*"),
        ("Stripe", _set(c.stripe_secret_key and c.stripe_webhook_secret), "EM_STRIPE_*"),
        ("Email (SMTP)", _set(c.smtp_host), "EM_SMTP_*"),
        ("Sender address", c.mail_from, "EM_MAIL_FROM"),
        ("Database schema version", str(g.db.scalar("SELECT MAX(version) FROM schema_version")), ""),
    ]
    queue = {r["status"]: r["n"] for r in g.db.all("SELECT status, COUNT(*) n FROM email_outbox GROUP BY status")}
    return render_template("admin/system.html", rows=rows, queue=queue)
