"""Users & staff, role management, password reset and the signed-in user's own account."""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from flask import abort, flash, g, redirect, render_template, request, session, url_for

from ..db import utcnow
from ..modules import emailer
from ..security import (ROLE_LABELS, ROLE_ORDER, audit, can_manage_role, clean_text, check_password_hash, client_ip, has_perm, hash_password,
                        limiter, password_problem, require_login, require_perm, valid_email)
from .admin import bp

RESET_MINUTES = 60


def _can_users():
    return has_perm(g.user, "users.manage") or has_perm(g.user, "staff.manage")


def _guard():
    if not g.user:
        return redirect(url_for("admin.login", next=request.path))
    if not _can_users():
        abort(403)


def _target(uid):
    u = g.db.one("SELECT * FROM users WHERE id=?", (uid,)) or abort(404)
    if not can_manage_role(g.user, u["role"]):
        abort(403)
    return u


def _hash_token(t):
    return hashlib.sha256(t.encode()).hexdigest()


def _issue_reset(user):
    """One-time link, valid for an hour. Earlier unused links are invalidated."""
    token = secrets.token_urlsafe(32)
    exp = (datetime.now(timezone.utc) + timedelta(minutes=RESET_MINUTES)).strftime("%Y-%m-%dT%H:%M:%SZ")
    g.db.execute("UPDATE password_resets SET used_at=? WHERE user_id=? AND used_at IS NULL", (utcnow(), user["id"]))
    g.db.execute("INSERT INTO password_resets (user_id,token_hash,expires_at,created_at) VALUES (?,?,?,?)", (user["id"], _hash_token(token), exp, utcnow()))
    link = f"{g.cfg.base_url}/admin/reset/{token}"
    emailer.queue_plain(g.db, user["email"], "Reset your Event Ministry admin password",
                        f"Hello {user['name']},\n\nUse this link within {RESET_MINUTES} minutes to choose a new password:\n{link}\n\n"
                        "If you did not ask for this, ignore this email - your password has not changed.\n")
    return link


@bp.get("/users")
def users():
    r = _guard()
    if r: return r
    rows = g.db.all("SELECT * FROM users ORDER BY active DESC, role, email")
    roles = [k for k in ROLE_ORDER if can_manage_role(g.user, k)]
    return render_template("admin/users.html", rows=rows, roles=roles, can_manage=lambda role: can_manage_role(g.user, role),
                           new_link=session.pop("reset_link", None), smtp=bool(g.cfg.smtp_host),
                           signup_on=bool(_signup_hash()), can_code=has_perm(g.user, "users.manage"),
                           waiting=sum(1 for r in rows if not r["approved"] and r["active"]))


@bp.post("/users")
def user_create():
    r = _guard()
    if r: return r
    f = request.form
    try:
        name = clean_text(f.get("name"), 80, True, "Name")
        email = clean_text(f.get("email"), 254, True, "Email").lower()
    except ValueError as e:
        flash(str(e)); return redirect(url_for("admin.users"))
    role = f.get("role", "")
    if role not in ROLE_LABELS or not can_manage_role(g.user, role):
        flash("You cannot create an account with that role."); return redirect(url_for("admin.users"))
    if not valid_email(email):
        flash("Enter a valid email address."); return redirect(url_for("admin.users"))
    pw = f.get("password", "")
    if password_problem(pw, email):
        flash(password_problem(pw, email)); return redirect(url_for("admin.users"))
    if g.db.one("SELECT 1 FROM users WHERE email=?", (email,)):
        flash("An account with that email already exists."); return redirect(url_for("admin.users"))
    with g.db.tx():
        uid = g.db.execute("INSERT INTO users (email,name,password_hash,role,created_at) VALUES (?,?,?,?,?)", (email, name, hash_password(pw), role, utcnow())).lastrowid
        audit("user.created", "user", uid, {"email": email, "role": role})
    flash(f"Account created for {email}.")
    return redirect(url_for("admin.users"))


@bp.post("/users/<int:uid>/role")
def user_role(uid):
    r = _guard()
    if r: return r
    u = _target(uid)
    role = request.form.get("role", "")
    if role not in ROLE_LABELS or not can_manage_role(g.user, role):
        flash("You cannot assign that role."); return redirect(url_for("admin.users"))
    if u["id"] == g.user["id"]:
        flash("You cannot change your own role."); return redirect(url_for("admin.users"))
    if not u["approved"]:                           # first role for a self-registered account = approval
        with g.db.tx():
            g.db.execute("UPDATE users SET role=?, approved=1 WHERE id=?", (role, uid))
            audit("user.approved", "user", uid, {"email": u["email"], "role": role})
        flash(f"{u['email']} approved as {ROLE_LABELS[role]}. It applies on their next request.")
    elif role != u["role"]:
        with g.db.tx():
            g.db.execute("UPDATE users SET role=? WHERE id=?", (role, uid))
            audit("user.role_changed", "user", uid, {"email": u["email"], "from": u["role"], "to": role})
        flash("Role updated. It applies on their next request.")
    return redirect(url_for("admin.users"))


@bp.post("/users/<int:uid>/toggle")
def user_toggle(uid):
    r = _guard()
    if r: return r
    u = _target(uid)
    if u["id"] == g.user["id"]:
        flash("You cannot deactivate your own account."); return redirect(url_for("admin.users"))
    new = 0 if u["active"] else 1
    if not new and u["role"] == "superadmin" and g.db.scalar("SELECT COUNT(*) FROM users WHERE role='superadmin' AND active=1") <= 1:
        flash("At least one active super administrator is required."); return redirect(url_for("admin.users"))
    with g.db.tx():
        g.db.execute("UPDATE users SET active=? WHERE id=?", (new, uid))
        audit("user.activated" if new else "user.deactivated", "user", uid, {"email": u["email"]})
    flash("Account activated." if new else "Account deactivated. They are signed out immediately.")
    return redirect(url_for("admin.users"))


@bp.post("/users/<int:uid>/reset")
def user_reset(uid):
    """Admin-initiated reset: a one-time link is emailed (if SMTP is set) and shown once to the admin to pass on securely."""
    r = _guard()
    if r: return r
    u = _target(uid)
    with g.db.tx():
        link = _issue_reset(u)
        audit("user.reset_issued", "user", uid, {"email": u["email"]})
    session["reset_link"] = {"email": u["email"], "link": link}
    flash("Reset link created." + (" It was also queued by email." if g.cfg.smtp_host else " Email is not configured, so pass the link on yourself."))
    return redirect(url_for("admin.users"))


# ------------------------------------------------------------------ self-service reset (public)
@bp.route("/forgot", methods=["GET", "POST"])
def forgot():
    sent = False
    if request.method == "POST":
        if not limiter.hit(f"forgot:{client_ip()}", 5, 900):
            return ("Too many requests. Please wait a few minutes.", 429, {"Retry-After": "900"})
        u = g.db.one("SELECT * FROM users WHERE email=? AND active=1", (request.form.get("email", "").strip().lower(),))
        if u:
            with g.db.tx():
                _issue_reset(u)
                audit("user.reset_requested", "user", u["id"], actor="anonymous")
        sent = True                                  # identical answer whether or not the account exists
    return render_template("admin/forgot.html", sent=sent, smtp=bool(g.cfg.smtp_host))


def _valid_reset(token):
    return g.db.one("SELECT * FROM password_resets WHERE token_hash=? AND used_at IS NULL AND expires_at>?", (_hash_token(token), utcnow()))


@bp.route("/reset/<token>", methods=["GET", "POST"])
def reset(token):
    pr = _valid_reset(token)
    if not pr:
        return render_template("admin/reset.html", invalid=True), 404
    if request.method == "POST":
        pw = request.form.get("password", "")
        em = g.db.scalar("SELECT email FROM users WHERE id=?", (pr["user_id"],))
        if pw != request.form.get("confirm", ""):
            flash("The two passwords do not match.")
        elif password_problem(pw, em):
            flash(password_problem(pw, em))
        else:
            with g.db.tx():
                g.db.execute("UPDATE users SET password_hash=?, failed_logins=0, locked_until=NULL WHERE id=?", (hash_password(pw), pr["user_id"]))
                g.db.execute("UPDATE password_resets SET used_at=? WHERE user_id=? AND used_at IS NULL", (utcnow(), pr["user_id"]))
                audit("user.password_reset", "user", pr["user_id"], actor="reset-link")
            session.clear()
            flash("Password changed. Sign in with your new password.")
            return redirect(url_for("admin.login"))
    return render_template("admin/reset.html", invalid=False)


# ------------------------------------------------------------------ my account
@bp.route("/account", methods=["GET", "POST"])
@require_login
def account():
    if request.method == "POST":
        u = g.user
        new = request.form.get("password", "")
        if not check_password_hash(u["password_hash"], request.form.get("current", "")):
            flash("Your current password is not correct.")
        elif new != request.form.get("confirm", ""):
            flash("The two new passwords do not match.")
        elif password_problem(new, u["email"]):
            flash(password_problem(new, u["email"]))
        else:
            h = hash_password(new)
            with g.db.tx():
                g.db.execute("UPDATE users SET password_hash=? WHERE id=?", (h, u["id"]))
                audit("user.password_changed", "user", u["id"])
            session["ph"] = h[-12:]                  # keep this session, every other one is signed out
            flash("Password changed. Other devices were signed out.")
            return redirect(url_for("admin.account"))
    return render_template("admin/account.html")


# ------------------------------------------------------------------ self sign-up (public) with a shared access code
def _signup_hash():
    return g.db.scalar("SELECT value FROM app_secrets WHERE key='signup_code'")


@bp.post("/users/signup-code")
def signup_code():
    """Super administrators set (or clear) the shared sign-up code. Only a hash is stored; the code itself is never shown again."""
    if not g.user:
        return redirect(url_for("admin.login", next=request.path))
    if not has_perm(g.user, "users.manage"):
        abort(403)
    code = request.form.get("code", "").strip()
    if request.form.get("clear"):
        with g.db.tx():
            g.db.execute("DELETE FROM app_secrets WHERE key='signup_code'")
            audit("signup.code_cleared", "settings", "signup")
        flash("Sign-up is switched off. Nobody can register until you set a code again.")
    elif len(code) < 8 or len(code) > 100:
        flash("The sign-up code must be 8 to 100 characters.")
    else:
        with g.db.tx():
            g.db.execute("INSERT INTO app_secrets (key,value,updated_at,updated_by) VALUES ('signup_code',?,?,?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
                         (hash_password(code), utcnow(), g.user["email"]))
            audit("signup.code_set", "settings", "signup")
        flash("Sign-up code saved. Give it only to the people you want to allow to register.")
    return redirect(url_for("admin.users"))


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    """Anyone with the shared code can create an account. The account has NO permissions until an administrator approves it with a role."""
    enabled = bool(_signup_hash())
    error = None
    if request.method == "POST":
        if not limiter.hit(f"signup:{client_ip()}", 6, 900):
            return ("Too many attempts. Please wait a few minutes.", 429, {"Retry-After": "900"})
        f = request.form
        h = _signup_hash()
        if not h or not check_password_hash(h, f.get("code", "")):
            error = "The sign-up code is not correct." if h else "Sign-up is not open."
            audit("user.signup_refused", "user", None, {"email": f.get("email", "")[:120]}, actor="anonymous")
        else:
            try:
                name = clean_text(f.get("name"), 80, True, "Name")
                email = clean_text(f.get("email"), 254, True, "Email").lower()
            except ValueError as e:
                name = email = ""; error = str(e)
            if not error:
                pw = f.get("password", "")
                if not valid_email(email):
                    error = "Enter a valid email address."
                elif pw != f.get("confirm", ""):
                    error = "The two passwords do not match."
                elif password_problem(pw, email):
                    error = password_problem(pw, email)
                elif g.db.one("SELECT 1 FROM users WHERE email=?", (email,)):
                    error = "An account with that email already exists. Try signing in."
            if not error:
                with g.db.tx():
                    uid = g.db.execute("INSERT INTO users (email,name,password_hash,role,approved,created_at,signed_up_at) VALUES (?,?,?,?,0,?,?)",
                                       (email, name, hash_password(pw), "gate", utcnow(), utcnow())).lastrowid   # 'gate' is only a placeholder: approved=0 means no access
                    audit("user.signed_up", "user", uid, {"email": email}, actor=email)
                    from ..modules import notify
                    notify.add(g.db, "security", f"New sign-up waiting for approval: {name}", email, "/admin/users")
                flash("Account created. Sign in. An administrator will give you access.")
                return redirect(url_for("admin.login"))
    return render_template("admin/signup.html", enabled=enabled, error=error, form=request.form)


@bp.get("/pending")
def pending():
    if not g.user:
        return redirect(url_for("admin.login"))
    if g.user["role"] != "pending":
        return redirect("/admin")
    return render_template("admin/pending.html")
