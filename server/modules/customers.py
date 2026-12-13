"""MODULE: visitor (ticket buyer) accounts.

Separate from staff `users` on purpose: a customer session key (`cid`) can never satisfy an admin check, and the two
tables share nothing. Guest checkout keeps working; an account only adds convenience (saved details, "my tickets").

Rules worth knowing:
* Past guest orders are linked to an account only after the account's email is VERIFIED, so nobody can read someone
  else's tickets by registering with their address.
* Verification / reset tokens are random, single-use, expire, and only their SHA-256 is stored.
* Sign-in failures give one generic message; 5 failures lock the account for 15 minutes.
"""
import hashlib
import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone

from flask import g, session
from werkzeug.security import check_password_hash

from ..db import utcnow
from ..security import audit, hash_password
from . import emailer, legal

IDLE_SECONDS = 2 * 3600                 # signed in, not remembered
REMEMBER_DAYS = 30
LOCK_AFTER, LOCK_SECONDS = 5, 900
VERIFY_HOURS, RESET_MINUTES = 48, 60
OTP_DIGITS, OTP_MINUTES, OTP_MAX_TRIES = 4, 10, 5


# ------------------------------------------------------------------ lookup / session
def by_id(db, cid):
    return db.one("SELECT * FROM customers WHERE id=? AND active=1", (cid,))


def by_email(db, email):
    return db.one("SELECT * FROM customers WHERE email=?", ((email or "").strip().lower(),))


def load():
    """Sets g.customer for this request (None when nobody is signed in or the session is no longer valid)."""
    g.customer = None
    cid = session.get("cid")
    if not cid:
        return
    c = by_id(g.db, cid)
    now = int(time.time())
    limit = REMEMBER_DAYS * 86400 if session.get("crem") else IDLE_SECONDS
    if c and session.get("cph") == c["password_hash"][-12:] and now - int(session.get("cseen", now)) <= limit:
        g.customer = c
        if now - int(session.get("cseen", 0)) >= 60:
            session["cseen"] = now
    else:
        _forget()


def _forget():
    for k in ("cid", "cph", "cseen", "crem"):
        session.pop(k, None)


def start_session(db, c, remember=False):
    """Only the customer keys are replaced, so a cart or recent orders in this browser survive signing in."""
    _forget()
    session["cid"] = c["id"]
    session["cph"] = c["password_hash"][-12:]
    session["cseen"] = int(time.time())
    if remember:
        session["crem"] = 1
    db.execute("UPDATE customers SET last_login_at=?, failed_logins=0, locked_until=NULL WHERE id=?", (utcnow(), c["id"]))
    g.customer = c


def session_remembered():
    return bool(session.get("crem"))


def end_session():
    _forget()
    g.customer = None


# ------------------------------------------------------------------ sign up / sign in
def create(db, name, email, password, consent=True, phone=""):
    now = utcnow()
    with db.tx():
        cid = db.execute("INSERT INTO customers (email,name,phone,password_hash,consent_at,consent_version,created_at) VALUES (?,?,?,?,?,?,?)",
                         (email, name, phone, hash_password(password), now if consent else None, legal.LEGAL_VERSION if consent else None, now)).lastrowid
        audit("customer.signed_up", "customer", cid, {"email": email}, actor=email, db=db)
    return db.one("SELECT * FROM customers WHERE id=?", (cid,))


def attempt_login(db, email, password):
    """(customer|None, error|None). Same message for unknown account and wrong password; timing kept similar."""
    email = (email or "").strip().lower()[:254]
    password = (password or "")[:1024]
    c = db.one("SELECT * FROM customers WHERE email=?", (email,))
    if not c:
        check_password_hash("scrypt:32768:8:1$x$" + "0" * 128, password)
        return None, "Incorrect email or password."
    if c["locked_until"] and c["locked_until"] > utcnow():
        return None, "Too many attempts. Try again in a few minutes."
    if not c["active"] or not check_password_hash(c["password_hash"], password):
        fails, lock = c["failed_logins"] + 1, None
        if fails >= LOCK_AFTER:
            lock = datetime.fromtimestamp(time.time() + LOCK_SECONDS, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            fails = 0
            audit("customer.locked", "customer", c["id"], {"email": email}, actor="system", db=db)
        db.execute("UPDATE customers SET failed_logins=?, locked_until=? WHERE id=?", (fails, lock, c["id"]))
        return None, "Incorrect email or password."
    return c, None


# ------------------------------------------------------------------ one-time links
def _h(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def issue_token(db, cid, purpose, minutes):
    raw = secrets.token_urlsafe(32)
    exp = (datetime.now(timezone.utc) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.tx():
        db.execute("UPDATE customer_tokens SET used_at=? WHERE customer_id=? AND purpose=? AND used_at IS NULL", (utcnow(), cid, purpose))
        db.execute("INSERT INTO customer_tokens (customer_id,purpose,token_hash,expires_at,created_at) VALUES (?,?,?,?,?)",
                   (cid, purpose, _h(raw), exp, utcnow()))
    return raw


def find_token(db, raw, purpose):
    return db.one("SELECT * FROM customer_tokens WHERE token_hash=? AND purpose=? AND used_at IS NULL AND expires_at>?",
                  (_h(raw or ""), purpose, utcnow()))


def use_token(db, tok):
    db.execute("UPDATE customer_tokens SET used_at=? WHERE id=?", (utcnow(), tok["id"]))


def _otp_hash(cfg, cid, code):
    return hmac.new(cfg.secret_key.encode() if isinstance(cfg.secret_key, str) else cfg.secret_key, f"otp:{cid}:{code}".encode(), hashlib.sha256).hexdigest()


def issue_otp(db, cfg, cid):
    """New 6-digit code for this customer; older unused codes stop working. Returns the code (to be emailed, never stored)."""
    code = f"{secrets.randbelow(10 ** OTP_DIGITS):0{OTP_DIGITS}d}"
    exp = (datetime.now(timezone.utc) + timedelta(minutes=OTP_MINUTES)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.tx():
        db.execute("UPDATE customer_otps SET used_at=? WHERE customer_id=? AND used_at IS NULL", (utcnow(), cid))
        db.execute("INSERT INTO customer_otps (customer_id,code_hash,expires_at,created_at) VALUES (?,?,?,?)", (cid, _otp_hash(cfg, cid, code), exp, utcnow()))
    return code


def check_otp(db, cfg, c, code):
    """Returns (ok, message). A code allows OTP_MAX_TRIES wrong guesses, then a new one must be requested."""
    code = "".join(ch for ch in (code or "") if ch.isdigit())
    row = db.one("SELECT * FROM customer_otps WHERE customer_id=? AND used_at IS NULL AND expires_at>? ORDER BY id DESC LIMIT 1", (c["id"], utcnow()))
    if not row:
        return False, "That code has expired. Request a new one."
    if row["attempts"] >= OTP_MAX_TRIES:
        return False, "Too many wrong tries for this code. Request a new one."
    if len(code) != OTP_DIGITS or not hmac.compare_digest(row["code_hash"], _otp_hash(cfg, c["id"], code)):
        db.execute("UPDATE customer_otps SET attempts=attempts+1 WHERE id=?", (row["id"],))
        return False, "That code is not correct."
    with db.tx():
        db.execute("UPDATE customer_otps SET used_at=? WHERE id=?", (utcnow(), row["id"]))
        db.execute("UPDATE customers SET email_verified_at=COALESCE(email_verified_at,?) WHERE id=?", (utcnow(), c["id"]))
        db.execute("UPDATE customer_tokens SET used_at=? WHERE customer_id=? AND purpose='verify' AND used_at IS NULL", (utcnow(), c["id"]))
    return True, None


def send_verification(db, cfg, c):
    raw = issue_token(db, c["id"], "verify", VERIFY_HOURS * 60)
    code = issue_otp(db, cfg, c["id"])
    link = f"{cfg.base_url}/account/verify/{raw}"
    emailer.queue_plain(db, c["email"], f"{code} is your Event Ministry confirmation code",
                        f"Hi {c['name']},\n\nYour confirmation code is:\n\n    {code}\n\n"
                        f"Enter it on the confirmation page. It expires in {OTP_MINUTES} minutes. Never share it with anyone.\n\n"
                        f"Or confirm with one tap:\n{link}\n(The link works once and expires in {VERIFY_HOURS} hours.)\n\n"
                        "If you did not create an account, ignore this message.\n\n- Event Ministry\n",
                        kind="customer_verify")


def send_reset(db, cfg, c):
    raw = issue_token(db, c["id"], "reset", RESET_MINUTES)
    link = f"{cfg.base_url}/account/reset/{raw}"
    emailer.queue_plain(db, c["email"], "Reset your password - Event Ministry",
                        f"Hi {c['name']},\n\nUse this link to choose a new password:\n{link}\n\n"
                        f"It works once and expires in {RESET_MINUTES} minutes. If you did not ask for this, you can ignore it; your password has not changed.\n\n- Event Ministry\n",
                        kind="customer_reset")


# ------------------------------------------------------------------ orders
def link_orders(db, c):
    """Attach earlier guest orders made with this (verified) email. Returns how many were linked."""
    if not c["email_verified_at"]:
        return 0
    n = db.execute("UPDATE orders SET customer_id=? WHERE customer_id IS NULL AND anonymised_at IS NULL AND lower(buyer_email)=lower(?)",
                   (c["id"], c["email"])).rowcount
    if n:
        audit("customer.orders_linked", "customer", c["id"], {"orders": n}, actor=c["email"], db=db)
    return n


def my_orders(db, cid):
    return db.all("""SELECT o.public_id, o.status, o.total_minor, o.currency, o.created_at, o.access_token,
                            e.name AS event_name, e.slug AS event_slug, e.event_date, e.event_time, e.venue,
                            (SELECT COUNT(*) FROM tickets t WHERE t.order_id=o.id AND t.status!='void') AS ticket_count
                     FROM orders o JOIN events e ON e.id=o.event_id WHERE o.customer_id=? ORDER BY o.created_at DESC""", (cid,))
