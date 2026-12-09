"""Security centre: security log, two-step sign-in, backups, personal-data requests."""
import io
import json
from datetime import datetime, timedelta, timezone

from flask import Response, abort, flash, g, redirect, render_template, request, session, url_for

from ..db import utcnow
from ..modules import backup as backup_mod, posture, privacy, qrcodes, totp
from ..security import (audit, can_manage_role, check_password_hash, clean_text, has_perm, limiter, client_ip, password_problem, require_login,
                        require_perm, security_event, valid_email, datetime_ago)
from .admin import PER_PAGE, _like, _page, bp
from markupsafe import Markup

CATEGORIES = {
    "signin": ("Sign-ins", ("admin.login", "admin.login_failed", "admin.logout", "security.login", "security.account_locked", "security.2fa", "security.session")),
    "accounts": ("Accounts & permissions", ("user.", "security.permission_denied", "account.")),
    "payments": ("Payment verification", ("payment.", "security.webhook", "order.refund", "order.partial")),
    "requests": ("Suspicious requests", ("security.rate_limited", "security.csrf_failed", "security.permission_denied")),
    "data": ("Data access & privacy", ("export.", "privacy.", "ticket.attendee")),
    "backups": ("Backups", ("backup.",)),
}


# ------------------------------------------------------------------ security log
@bp.get("/security")
@require_perm("security.view")
def security():
    where, args = ["1=1"], []
    cat = request.args.get("cat", "")
    if cat in CATEGORIES:
        where.append("(" + " OR ".join("action LIKE ?" for _ in CATEGORIES[cat][1]) + ")"); args += [p + "%" for p in CATEGORIES[cat][1]]
    else:
        allp = sorted({p for _, ps in CATEGORIES.values() for p in ps})
        where.append("(" + " OR ".join("action LIKE ?" for _ in allp) + ")"); args += [p + "%" for p in allp]
    q = request.args.get("q", "").strip()
    if q:
        where.append("(action LIKE ? ESCAPE '\\' OR actor_label LIKE ? ESCAPE '\\' OR details LIKE ? ESCAPE '\\' OR ip LIKE ? ESCAPE '\\')"); args += [_like(q)] * 4
    from ..modules import stats
    lo, hi = stats._range(stats.parse_date(request.args.get("from")), stats.parse_date(request.args.get("to")))
    where.append("ts>=? AND ts<?"); args += [lo, hi]
    w = " AND ".join(where)
    page, off = _page()
    total = g.db.scalar(f"SELECT COUNT(*) FROM audit_log WHERE {w}", args)
    rows = g.db.all(f"SELECT * FROM audit_log WHERE {w} ORDER BY id DESC LIMIT ? OFFSET ?", (*args, PER_PAGE, off))
    day = datetime_ago(86400)

    def n(prefix, since=day):
        return g.db.scalar("SELECT COUNT(*) FROM audit_log WHERE action LIKE ? AND ts>?", (prefix + "%", since))
    summary = [("Failed sign-ins (24 h)", n("security.login_failed") + n("security.login_blocked")), ("Accounts locked (24 h)", n("security.account_locked")),
               ("Rate-limited requests (24 h)", n("security.rate_limited")), ("Blocked form posts (24 h)", n("security.csrf_failed")),
               ("Permission denials (24 h)", n("security.permission_denied")),
               ("Rejected payment notices (24 h)", g.db.scalar("SELECT COUNT(*) FROM payment_events WHERE signature_valid=0 AND created_at>?", (day,)))]
    return render_template("admin/security.html", rows=rows, total=total, page=page, pages=max(1, -(-total // PER_PAGE)), q=request.args, cats=CATEGORIES,
                           summary=summary, checks=posture.checks(g.cfg, g.db))


# ------------------------------------------------------------------ my account: two-step sign-in
@bp.route("/account/2fa", methods=["GET", "POST"])
@require_login
def account_2fa():
    u = g.user
    if request.method == "POST":
        act = request.form.get("action")
        if not limiter.hit(f"2fa-setup:{u['id']}", 10, 600):
            return ("Too many attempts. Please wait a few minutes.", 429)
        if act == "start":
            session["totp_new"] = totp.new_secret()
        elif act == "enable":
            secret = session.get("totp_new")
            step = totp.verify(secret, request.form.get("code", "")) if secret else None
            if step:
                with g.db.tx():
                    g.db.execute("UPDATE users SET totp_secret=?, totp_enabled=1, totp_last_step=? WHERE id=?", (totp.seal(g.cfg.secret_key, secret), step, u["id"]))
                    audit("account.2fa_enabled", "user", u["id"])
                session.pop("totp_new", None); flash("Two-step sign-in is now on.")
            else:
                flash("That code did not match. Check the time on your phone and try again.")
        elif act == "disable":
            if u["role"] in ("superadmin", "admin") and g.cfg.require_2fa:
                flash("Two-step sign-in is required for your role on this site."); return redirect(url_for("admin.account_2fa"))
            ok_pw = check_password_hash(u["password_hash"], request.form.get("password", ""))
            step = totp.verify(totp.unseal(g.cfg.secret_key, u["totp_secret"]), request.form.get("code", ""), u["totp_last_step"]) if u["totp_enabled"] else None
            if ok_pw and step:
                with g.db.tx():
                    g.db.execute("UPDATE users SET totp_secret=NULL, totp_enabled=0, totp_last_step=0 WHERE id=?", (u["id"],))
                    audit("account.2fa_disabled", "user", u["id"])
                flash("Two-step sign-in turned off.")
            else:
                flash("Password or code incorrect.")
        return redirect(url_for("admin.account_2fa"))
    secret = session.get("totp_new")
    qr = Markup(qrcodes.svg(totp.uri(secret, u["email"]))) if secret and not u["totp_enabled"] else None
    return render_template("admin/account_2fa.html", enabled=bool(u["totp_enabled"]), secret=secret, qr=qr, required=g.cfg.require_2fa and u["role"] in ("superadmin", "admin"))


@bp.post("/users/<int:uid>/reset-2fa")
@require_login
def user_reset_2fa(uid):
    u = g.db.one("SELECT * FROM users WHERE id=?", (uid,)) or abort(404)
    if not (has_perm(g.user, "users.manage") or has_perm(g.user, "staff.manage")) or not can_manage_role(g.user, u["role"]) or u["id"] == g.user["id"]:
        abort(403)
    with g.db.tx():
        g.db.execute("UPDATE users SET totp_secret=NULL, totp_enabled=0, totp_last_step=0 WHERE id=?", (uid,))
        audit("user.2fa_reset", "user", uid, {"email": u["email"]})
    flash(f"Two-step sign-in removed for {u['email']}. They should set it up again.")
    return redirect(url_for("admin.users"))


# ------------------------------------------------------------------ backups (Super administrator only)
@bp.get("/backups")
@require_perm("backups.manage")
def backups():
    files = {p.name: p for p in backup_mod.list_files(g.cfg)}
    rows = g.db.all("SELECT * FROM backups ORDER BY id DESC LIMIT 60")
    return render_template("admin/backups.html", rows=rows, present=set(files), encrypted=bool(g.cfg.backup_passphrase), keep=(g.cfg.backup_keep_daily, g.cfg.backup_keep_weekly, g.cfg.backup_keep_monthly),
                           last=backup_mod.last_ok(g.db), location=str(g.cfg.backup_dir))


@bp.post("/backups/run")
@require_perm("backups.manage")
def backup_run():
    if not limiter.hit("backup-run", 4, 3600):
        flash("Backups can be started 4 times an hour."); return redirect(url_for("admin.backups"))
    try:
        r = backup_mod.create(g.cfg, g.db, g.user["email"])
        removed = backup_mod.prune(g.cfg, g.db)
        audit("backup.created", "backup", r["filename"], {"size": r["size"], "encrypted": r["encrypted"], "pruned": len(removed)})
        flash(f"Backup created and verified: {r['filename']}." + ("" if r["encrypted"] else " It is NOT encrypted - set EM_BACKUP_PASSPHRASE."))
    except backup_mod.BackupError as e:
        security_event(g.db, "backup.failed", {"error": str(e)[:200]}, notify_admins=True, title="A backup failed", link="/admin/backups")
        flash(f"Backup failed: {e}")
    return redirect(url_for("admin.backups"))


@bp.post("/backups/<int:bid>/verify")
@require_perm("backups.manage")
def backup_verify(bid):
    row = g.db.one("SELECT * FROM backups WHERE id=?", (bid,)) or abort(404)
    path = backup_mod.backup_dir(g.cfg) / row["filename"]
    rep = backup_mod.verify_file(g.cfg, path) if path.is_file() else {"ok": False, "problems": ["file is missing from the backup folder"]}
    g.db.execute("UPDATE backups SET verified_at=?, verify_ok=? WHERE id=?", (utcnow(), int(rep["ok"]), bid))
    audit("backup.verified", "backup", row["filename"], {"ok": rep["ok"], "problems": rep["problems"][:3]})
    flash("Restore test passed: the backup restores to a healthy database." if rep["ok"] else "Restore test FAILED: " + "; ".join(rep["problems"]))
    return redirect(url_for("admin.backups"))


# ------------------------------------------------------------------ privacy requests & retention
@bp.get("/privacy")
@require_perm("privacy.manage")
def privacy_page():
    rows = g.db.all("SELECT * FROM privacy_requests ORDER BY status='open' DESC, id DESC LIMIT 100")
    c = g.cfg
    return render_template("admin/privacy.html", rows=rows, today=utcnow(), policy=[
        ("Unpaid / abandoned orders (name, email, phone, IP)", f"{c.retain_unpaid_days} days"), ("Paid orders (financial record)", f"{c.retain_paid_days // 365} years after the event, then anonymised"),
        ("Sent emails (they contain ticket links)", f"{c.retain_email_days} days, then the body is cleared"), ("Gate scan strings", f"{c.retain_scan_days} days, then cleared"),
        ("Password-reset tokens", "7 days"), ("Read notifications", "90 days"), ("Security / audit log", "kept (append-only)")], preview=request.args.get("preview"),
        retention=privacy.apply_retention(g.db, c, dry_run=True) if request.args.get("preview") else None)


@bp.post("/privacy")
@require_perm("privacy.manage")
def privacy_new():
    try:
        email = clean_text(request.form.get("email"), 254, True, "Email").lower()
        details = clean_text(request.form.get("details"), 1000)
    except ValueError as e:
        flash(str(e)); return redirect(url_for("admin.privacy_page"))
    kind = request.form.get("kind")
    if kind not in ("access", "erase", "correct", "object", "other") or not valid_email(email):
        flash("Enter a valid email address and choose a request type."); return redirect(url_for("admin.privacy_page"))
    due = (datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with g.db.tx():
        rid = g.db.execute("INSERT INTO privacy_requests (kind,subject_email,details,received_at,due_at,handled_by) VALUES (?,?,?,?,?,?)", (kind, email, details, utcnow(), due, g.user["email"])).lastrowid
        audit("privacy.request_logged", "privacy", rid, {"kind": kind, "subject": privacy.email_hash(email)})
    flash("Request logged. Target response time: 30 days.")
    return redirect(url_for("admin.privacy_page"))


@bp.get("/privacy/<int:rid>/export.json")
@require_perm("privacy.manage")
def privacy_export(rid):
    r = g.db.one("SELECT * FROM privacy_requests WHERE id=?", (rid,)) or abort(404)
    data = privacy.export_json(g.db, r["subject_email"])
    audit("privacy.exported", "privacy", rid, {"subject": privacy.email_hash(r["subject_email"])})
    return Response(data, mimetype="application/json", headers={"Content-Disposition": f'attachment; filename="personal-data-request-{rid}.json"', "Cache-Control": "no-store"})


@bp.post("/privacy/<int:rid>/erase")
@require_perm("privacy.manage")
def privacy_erase(rid):
    r = g.db.one("SELECT * FROM privacy_requests WHERE id=?", (rid,)) or abort(404)
    if request.form.get("confirm_email", "").strip().lower() != r["subject_email"]:
        flash("Type the person's email address exactly to confirm."); return redirect(url_for("admin.privacy_page"))
    res = privacy.erase_subject(g.db, r["subject_email"], g.user["email"])
    note = f"Anonymised {len(res['orders'])} order(s) and {res['tickets']} ticket(s)." + (f" Skipped open reservations: {', '.join(res['skipped_open'])}." if res["skipped_open"] else "")
    g.db.execute("UPDATE privacy_requests SET status='done', completed_at=?, handled_by=?, outcome=? WHERE id=?", (utcnow(), g.user["email"], note, rid))
    flash(note)
    return redirect(url_for("admin.privacy_page"))


@bp.post("/privacy/<int:rid>/close")
@require_perm("privacy.manage")
def privacy_close(rid):
    g.db.one("SELECT 1 FROM privacy_requests WHERE id=?", (rid,)) or abort(404)
    status = "rejected" if request.form.get("status") == "rejected" else "done"
    try:
        outcome = clean_text(request.form.get("outcome"), 500, True, "Outcome")
    except ValueError as e:
        flash(str(e)); return redirect(url_for("admin.privacy_page"))
    g.db.execute("UPDATE privacy_requests SET status=?, completed_at=?, handled_by=?, outcome=? WHERE id=?", (status, utcnow(), g.user["email"], outcome, rid))
    audit("privacy.request_closed", "privacy", rid, {"status": status})
    return redirect(url_for("admin.privacy_page"))


@bp.post("/privacy/retention")
@require_perm("privacy.manage")
def privacy_retention():
    res = privacy.apply_retention(g.db, g.cfg)
    flash("Retention applied: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in res.items()))
    return redirect(url_for("admin.privacy_page"))
