"""Visitor accounts: sign up, sign in, verify email, reset password, "my tickets". Thin: rules live in modules/customers.py."""
from urllib.parse import quote

from flask import Blueprint, flash, g, jsonify, redirect, render_template, request, url_for
from werkzeug.security import check_password_hash

from ..db import utcnow
from ..modules import customers
from ..security import audit, clean_text, client_ip, hash_password, limiter, password_problem, PHONE_RE, valid_email

bp = Blueprint("customer", __name__, url_prefix="/account")

CUSTOMER_MIN_PW = 8          # visitors: 8 (staff accounts keep 12)
PW_HINT = f"{CUSTOMER_MIN_PW}+ characters with upper and lower case letters and a number."


def safe_next(value, default="/account"):
    """Only same-site paths: blocks open redirects such as //evil.example or https://evil.example."""
    v = (value or "").strip()
    if v.startswith("/") and not v.startswith("//") and "\\" not in v and "\n" not in v and "\r" not in v:
        return v
    return default


def _too_many(minutes=15):
    if _wants_json():
        return jsonify(ok=False, error=f"Too many attempts. Please wait about {minutes} minutes and try again."), 429, {"Retry-After": str(minutes * 60)}
    return render_template("public/error.html", code=429, title="Too many attempts",
                           message=f"Please wait about {minutes} minutes and try again."), 429, {"Retry-After": str(minutes * 60)}


def _wants_json():
    """The sign-in/up page animates the button, then asks for JSON. Without JavaScript the same routes answer with normal pages."""
    return request.headers.get("X-Requested-With") == "fetch"


def _fail(mode, status, error, form=None):
    if _wants_json():
        return jsonify(ok=False, error=error), status
    return _render_auth(mode, status, error, form)


def _done(c, nxt):
    """Success: JSON for the animated page (name + where to go), a normal redirect otherwise."""
    dest = safe_next(nxt)
    if _wants_json():
        return jsonify(ok=True, name=c["name"], next=dest)
    return redirect(dest)


def _render_auth(mode, status=200, error=None, form=None):
    nxt = safe_next(request.values.get("next"), "")
    return render_template("public/account_auth.html", mode=mode, error=error, form=form or {}, next=nxt, PW_HINT=PW_HINT), status


# ------------------------------------------------------------------ sign in / sign up (one flipping card)
@bp.get("/login")
def login():
    if g.customer:
        return redirect(safe_next(request.args.get("next")))
    return _render_auth("login")


@bp.get("/signup")
def signup():
    if g.customer:
        return redirect(safe_next(request.args.get("next")))
    return _render_auth("signup")


@bp.post("/login")
def login_post():
    if not limiter.hit(f"clogin:{client_ip()}", 15, 900):
        return _too_many()
    f = request.form
    c, err = customers.attempt_login(g.db, f.get("email", ""), f.get("password", ""))
    if err:
        return _fail("login", 401, err, {"email": f.get("email", "")[:254]})
    customers.start_session(g.db, c, remember=bool(f.get("remember")))
    with g.db.tx():
        customers.link_orders(g.db, c)
    return _done(c, f.get("next"))


@bp.post("/signup")
def signup_post():
    if not limiter.hit(f"csignup:{client_ip()}", 8, 900):
        return _too_many()
    f = request.form
    form = {"name": f.get("name", "")[:100], "email": f.get("email", "")[:254], "phone": f.get("phone", "")[:30]}
    error = None
    try:
        name = clean_text(f.get("name"), 100, True, "Your name")
        email = clean_text(f.get("email"), 254, True, "Email").lower()
        phone = clean_text(f.get("phone"), 30, True, "Phone number")
    except ValueError as e:
        name = email = phone = ""
        error = str(e)
    pw = f.get("password", "")
    if not error:
        if not valid_email(email):
            error = "Enter a valid email address."
        elif not PHONE_RE.match(phone):
            error = "Enter a valid phone number, for example +94 77 123 4567."
        elif pw != f.get("confirm", ""):
            error = "The two passwords do not match."
        elif password_problem(pw, email, CUSTOMER_MIN_PW):
            error = password_problem(pw, email, CUSTOMER_MIN_PW)
        elif not f.get("agree"):
            error = "Please agree to the terms and privacy notice to create an account."
        elif customers.by_email(g.db, email):
            error = "An account with that email already exists. Try signing in."
    if error:
        return _fail("signup", 422, error, form)
    c = customers.create(g.db, name, email, pw, phone=phone)
    customers.send_verification(g.db, g.cfg, c)
    customers.start_session(g.db, c)
    nxt = safe_next(f.get("next"), "/account")
    if _wants_json():                                       # the animated page shows the code boxes inside the same card
        return jsonify(ok=True, step="verify", name=c["name"], email=c["email"], next=nxt)
    flash("Welcome! We emailed you a 4-digit code to confirm your email address.")
    return redirect("/account/verify-email" + (f"?next={quote(nxt)}" if nxt != "/account" else ""))


@bp.post("/logout")
def logout():
    customers.end_session()
    flash("You have been signed out.")
    return redirect("/")


# ------------------------------------------------------------------ email verification
@bp.get("/verify/<token>")
def verify(token):
    tok = customers.find_token(g.db, token, "verify")
    if not tok:
        return render_template("public/account_message.html", title="Link not valid",
                               message="This confirmation link has expired or was already used. Sign in and request a new one from your account page."), 404
    with g.db.tx():
        customers.use_token(g.db, tok)
        g.db.execute("UPDATE customers SET email_verified_at=COALESCE(email_verified_at,?) WHERE id=?", (utcnow(), tok["customer_id"]))
        c = g.db.one("SELECT * FROM customers WHERE id=?", (tok["customer_id"],))
        n = customers.link_orders(g.db, c)
        audit("customer.email_verified", "customer", c["id"], actor=c["email"], db=g.db)
    flash("Email confirmed." + (f" {n} earlier order{'s' if n != 1 else ''} added to your account." if n else ""))
    return redirect("/account" if g.customer else "/account/login")


@bp.route("/verify-email", methods=["GET", "POST"])
def verify_email():
    """Enter the 4-digit code from the email. The animated page posts here and gets JSON; without JavaScript this is a normal page."""
    if not g.customer:
        if _wants_json():
            return jsonify(ok=False, error="Your session has ended. Please sign in again."), 401
        return redirect(url_for("customer.login", next="/account/verify-email"))
    nxt = safe_next(request.values.get("next"), "/account")
    if g.customer["email_verified_at"]:
        return jsonify(ok=True, name=g.customer["name"], next=nxt) if _wants_json() else redirect(nxt)
    error = None
    if request.method == "POST":
        if not limiter.hit(f"cotp:{g.customer['id']}", 12, 900) or not limiter.hit(f"cotp-ip:{client_ip()}", 30, 900):
            return _too_many()
        ok, error = customers.check_otp(g.db, g.cfg, g.customer, request.form.get("code", ""))
        if ok:
            c = customers.by_id(g.db, g.customer["id"])
            with g.db.tx():
                n = customers.link_orders(g.db, c)
                audit("customer.email_verified", "customer", c["id"], actor=c["email"], db=g.db)
            if _wants_json():
                return jsonify(ok=True, name=c["name"], next=nxt, linked=n)
            flash("Email confirmed." + (f" {n} earlier order{'s' if n != 1 else ''} added to your account." if n else ""))
            return redirect(nxt)
        if _wants_json():
            return jsonify(ok=False, error=error), 422
    return render_template("public/account_verify.html", error=error, email=g.customer["email"], next=nxt), (422 if error else 200)


@bp.post("/verify/resend")
def resend_verification():
    if not g.customer:
        if _wants_json():
            return jsonify(ok=False, error="Your session has ended. Please sign in again."), 401
        return redirect(url_for("customer.login", next="/account"))
    sent, msg = False, None
    if g.customer["email_verified_at"]:
        msg = "Your email is already confirmed."
    elif not limiter.hit(f"cverify:{g.customer['id']}", 3, 3600):
        msg = "We already sent a few codes. Please check your inbox, or try again in an hour."
    else:
        customers.send_verification(g.db, g.cfg, g.customer)
        sent, msg = True, "A new code is on its way."
    if _wants_json():
        return jsonify(ok=sent, message=msg, error=None if sent else msg), (200 if sent else 429)
    flash(msg)
    return redirect("/account/verify-email")


# ------------------------------------------------------------------ forgot / reset password
@bp.route("/forgot", methods=["GET", "POST"])
def forgot():
    sent = False
    if request.method == "POST":
        if not limiter.hit(f"cforgot:{client_ip()}", 5, 900):
            return _too_many()
        c = g.db.one("SELECT * FROM customers WHERE email=? AND active=1", (request.form.get("email", "").strip().lower(),))
        if c and limiter.hit(f"cforgot-acct:{c['id']}", 3, 3600):
            customers.send_reset(g.db, g.cfg, c)
            audit("customer.reset_requested", "customer", c["id"], actor="anonymous", db=g.db)
        sent = True                                        # identical answer whether or not the account exists
    return render_template("public/account_forgot.html", sent=sent)


@bp.route("/reset/<token>", methods=["GET", "POST"])
def reset(token):
    tok = customers.find_token(g.db, token, "reset")
    if not tok:
        return render_template("public/account_message.html", title="Link not valid",
                               message="This reset link has expired or was already used. Ask for a new one."), 404
    error = None
    if request.method == "POST":
        c = g.db.one("SELECT * FROM customers WHERE id=?", (tok["customer_id"],))
        pw = request.form.get("password", "")
        if pw != request.form.get("confirm", ""):
            error = "The two passwords do not match."
        else:
            error = password_problem(pw, c["email"], CUSTOMER_MIN_PW)
        if not error:
            with g.db.tx():
                g.db.execute("UPDATE customers SET password_hash=?, failed_logins=0, locked_until=NULL WHERE id=?", (hash_password(pw), c["id"]))
                customers.use_token(g.db, tok)
                audit("customer.password_reset", "customer", c["id"], actor="reset-link", db=g.db)
            customers.end_session()
            flash("Password changed. Sign in with your new password.")
            return redirect("/account/login")
    return render_template("public/account_reset.html", error=error, PW_HINT=PW_HINT)


# ------------------------------------------------------------------ my account
@bp.get("")
def home():
    if not g.customer:
        return redirect(url_for("customer.login", next="/account"))
    with g.db.tx():
        customers.link_orders(g.db, g.customer)
    return render_template("public/account.html", c=g.customer, orders=customers.my_orders(g.db, g.customer["id"]), PW_HINT=PW_HINT)


@bp.post("/profile")
def profile():
    if not g.customer:
        return redirect(url_for("customer.login", next="/account"))
    try:
        name = clean_text(request.form.get("name"), 100, True, "Your name")
    except ValueError as e:
        flash(str(e)); return redirect("/account")
    phone = (request.form.get("phone") or "").strip()
    if phone and not PHONE_RE.match(phone):
        flash("Enter a valid phone number, or leave it empty."); return redirect("/account")
    g.db.execute("UPDATE customers SET name=?, phone=? WHERE id=?", (name, phone, g.customer["id"]))
    flash("Details saved.")
    return redirect("/account")


@bp.post("/password")
def password():
    if not g.customer:
        return redirect(url_for("customer.login", next="/account"))
    c, f = g.customer, request.form
    new = f.get("password", "")
    if not limiter.hit(f"cpw:{c['id']}", 6, 900):
        flash("Too many attempts. Please wait a few minutes.")
    elif not check_password_hash(c["password_hash"], f.get("current", "")):
        flash("Your current password is not correct.")
    elif new != f.get("confirm", ""):
        flash("The two new passwords do not match.")
    elif password_problem(new, c["email"], CUSTOMER_MIN_PW):
        flash(password_problem(new, c["email"], CUSTOMER_MIN_PW))
    else:
        g.db.execute("UPDATE customers SET password_hash=? WHERE id=?", (hash_password(new), c["id"]))
        audit("customer.password_changed", "customer", c["id"], actor=c["email"], db=g.db)
        fresh = g.db.one("SELECT * FROM customers WHERE id=?", (c["id"],))
        customers.start_session(g.db, fresh, remember=bool(customers.session_remembered()))
        flash("Password changed.")
    return redirect("/account")
