"""Publish the website: send what visitors should see to the static host (or download it)."""
import json
from datetime import datetime, timezone

from flask import flash, g, redirect, render_template, request, send_file, url_for
import io

from ..db import utcnow
from ..modules import cms, site_publish
from ..security import audit, rate_limit, require_perm
from .admin import bp


def _state():
    raw = g.db.scalar("SELECT value FROM app_secrets WHERE key='publish_state'")
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return {}


def _save_state(st):
    g.db.execute("INSERT INTO app_secrets (key,value,updated_at,updated_by) VALUES ('publish_state',?,?,?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
                 (json.dumps(st), utcnow(), g.user["email"]))


@bp.get("/publish")
@require_perm("content.manage")
def publish_page():
    files = site_publish.build(g.cfg, g.db)
    fp = site_publish.fingerprint(files)
    st = _state()
    return render_template("admin/publish.html", st=st, up_to_date=bool(st.get("hash") == fp), configured=site_publish.configured(g.cfg),
                           repo=g.cfg.publish_repo, branch=g.cfg.publish_branch, pending=cms.pending_count(g.db), count=len(files),
                           pages=[p for p in files if p.endswith(".html")], media_count=sum(1 for p in files if p.startswith("media/")))


@bp.post("/publish/run")
@require_perm("content.manage")
@rate_limit("publish", 6, 300)
def publish_run():
    if not site_publish.configured(g.cfg):
        flash("Publishing to a static host is not set up on this server. You can download the site instead."); return redirect(url_for("admin.publish_page"))
    files = site_publish.build(g.cfg, g.db)
    fp = site_publish.fingerprint(files)
    try:
        res = site_publish.push_to_github(g.cfg, files, f"Publish website from admin ({g.user['email']})")
    except site_publish.PublishError as e:
        audit("site.publish_failed", "settings", "site", {"error": str(e)[:200]})
        flash(f"Publishing failed: {e}"); return redirect(url_for("admin.publish_page"))
    with g.db.tx():
        _save_state({"hash": fp, "at": utcnow(), "by": g.user["email"], "commit": res["commit"], "url": res["url"], "changed": res["changed"]})
        audit("site.published", "settings", "site", {"files_changed": res["changed"], "commit": res["commit"][:12]})
    flash(f"Published. {res['changed']} file(s) updated; your site host will show it in about a minute." if res["changed"] else "Your live site already matches. Nothing to publish.")
    return redirect(url_for("admin.publish_page"))


@bp.get("/publish/export")
@require_perm("content.manage")
def publish_export():
    files = site_publish.build(g.cfg, g.db)
    audit("site.export_downloaded", "settings", "site", {"files": len(files)})
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    return send_file(io.BytesIO(site_publish.to_zip(files)), mimetype="application/zip", as_attachment=True, download_name=f"event-ministry-site-{stamp}.zip")
