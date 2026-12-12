"""Security primitives: rate limiting, CSRF, audit trail, admin authentication, role-based access control,
input validation and CSV-safe export."""
import re
import secrets
import threading
import time
import json
from collections import defaultdict, deque
from functools import wraps

from flask import abort, current_app, g, jsonify, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .db import utcnow

# ---------------------------------------------------------------- client ip / rate limiting
def client_ip() -> str:
    return request.remote_addr or "0.0.0.0"


class RateLimiter:
    """Sliding-window limiter, in memory. Fine for one process; for several workers swap `hit` for Redis."""

    def __init__(self):
        self._hits = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window: int) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            if len(self._hits) > 20000:                      # bound memory
                for k in [k for k, v in self._hits.items() if not v][:5000]:
                    self._hits.pop(k, None)
            return True

    def reset(self):
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()


def log_throttled(action: str, details: dict = None, notify_title=None):
    """Security log entry from inside a request, at most 5 per IP per 5 minutes per kind (an attacker cannot fill the log)."""
    try:
        if limiter.hit(f"seclog:{action}:{client_ip()}", 5, 300):
            security_event(g.db, action, details, actor=(g.user["email"] if getattr(g, "user", None) else "anonymous"), notify_admins=bool(notify_title), title=notify_title)
    except Exception:
        pass


def rate_limit(name: str, limit: int, window: int):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if not limiter.hit(f"{name}:{client_ip()}", limit, window):
                log_throttled("security.rate_limited", {"what": name, "path": request.path[:120]})
                if request.accept_mimetypes.best == "application/json" or request.path.endswith(".json"):
                    return jsonify(error="Too many requests. Please wait a moment."), 429
                return ("Too many requests. Please wait a moment and try again.", 429, {"Retry-After": str(window)})
            return fn(*a, **kw)
        return wrapper
    return deco


# ---------------------------------------------------------------- CSRF
def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def check_csrf():
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
        good = session.get("csrf", "")
        if not good or not secrets.compare_digest(sent.encode(), good.encode()):
            log_throttled("security.csrf_failed", {"path": request.path[:120], "has_session": bool(good)})
            abort(400, "Your session expired or the form was invalid. Please go back and try again.")


# ---------------------------------------------------------------- audit
def audit(action: str, entity_type: str = None, entity_id=None, details: dict = None, actor: str = None, db=None, user=None):
    """Append-only audit record. Works inside or outside a request (pass `db`; `user` defaults to the signed-in admin).
    Never put card data or secrets in `details`."""
    from flask import has_app_context, has_request_context
    db = db or g.db
    if user is None and has_app_context():
        user = getattr(g, "user", None)
    if actor:
        a_type, a_id, a_label = ("system", None, "system") if actor == "system" else ("actor", None, actor)
    elif user is not None:
        a_type, a_id, a_label = "user", user["id"], user["email"]
    else:
        a_type, a_id, a_label = "system", None, "system"
    ip = client_ip() if has_request_context() else None
    db.execute(
        "INSERT INTO audit_log (ts,actor_type,actor_id,actor_label,action,entity_type,entity_id,details,ip) VALUES (?,?,?,?,?,?,?,?,?)",
        (utcnow(), a_type, a_id, a_label, action, entity_type, None if entity_id is None else str(entity_id),
         json.dumps(details, ensure_ascii=False, default=str) if details else None, ip))


# ---------------------------------------------------------------- roles & permissions
PERMISSIONS = {
    "superadmin": {"*"},
    "admin": {"events.manage", "tickets.view", "tickets.manage", "orders.view", "orders.manage", "refunds.manage", "payments.view", "exports",
              "reports.view", "scan", "checkins.view", "audit.view", "content.manage", "media.manage", "settings.manage", "staff.manage",
              "security.view", "privacy.manage", "finance.view", "finance.manage", "finance.export"},
    "event_manager": {"events.manage", "tickets.view", "media.manage", "reports.view", "checkins.view"},
    "ticketing_manager": {"tickets.view", "tickets.manage", "orders.view", "orders.manage", "refunds.manage", "payments.view", "exports",
                          "reports.view", "scan", "checkins.view"},
    "finance": {"tickets.view", "orders.view", "payments.view", "exports", "reports.view", "audit.view", "finance.view", "finance.manage", "finance.verify",
                "finance.refund", "finance.export"},
    "content_manager": {"content.manage", "media.manage"},
    "gate": {"scan", "checkins.view"},
}
ROLE_LABELS = {"superadmin": "Super administrator", "admin": "Administrator", "event_manager": "Event manager",
               "ticketing_manager": "Ticketing manager", "finance": "Finance officer", "content_manager": "Content manager",
               "gate": "Verification staff"}
ROLE_ORDER = ["superadmin", "admin", "event_manager", "ticketing_manager", "finance", "content_manager", "gate"]
# Roles an Administrator (who holds staff.manage but not users.manage) may create / change. Never admin or superadmin.
PENDING_LABEL = "Awaiting approval"
STAFF_ROLES = {"event_manager", "ticketing_manager", "finance", "content_manager", "gate"}


def can_manage_role(actor, role: str) -> bool:
    """Super administrators manage everyone; administrators manage staff roles only."""
    return has_perm(actor, "users.manage") or (has_perm(actor, "staff.manage") and role in STAFF_ROLES)


def has_perm(user, perm: str) -> bool:
    if not user:
        return False
    p = PERMISSIONS.get(user["role"], set())
    return "*" in p or perm in p


def load_user():
    """Signed-in staff member for this request. A session ends when it is idle for `admin_idle_minutes`, when the account is
    deactivated, or when the password changes (the session is bound to the password hash)."""
    g.user = None
    uid = session.get("uid")
    if uid:
        idle = getattr(g.cfg, "admin_idle_minutes", 30) * 60
        now = int(time.time())
        u = g.db.one("SELECT * FROM users WHERE id=? AND active=1", (uid,))
        if u and session.get("ph") == u["password_hash"][-12:] and now - int(session.get("seen", now)) <= idle:
            g.user = u if u["approved"] else {**dict(u), "role": "pending"}      # self-registered and not yet approved: no permissions at all
            if now - int(session.get("seen", 0)) >= 30:          # refresh at most every 30 s (keeps the cookie stable)
                session["seen"] = now
        else:
            expired = bool(u) and session.get("ph") == u["password_hash"][-12:]
            session.pop("uid", None); session.pop("seen", None)
            if expired:
                security_event(g.db, "security.session_expired", {"user": u["email"]}, notify_admins=False, actor=u["email"])


def require_perm(perm: str):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if not g.user:
                return redirect(url_for("admin.login", next=request.full_path if request.method == "GET" else None))
            if not has_perm(g.user, perm):
                log_throttled("security.permission_denied", {"path": request.path[:120], "needs": perm, "role": g.user["role"]})
                abort(403)
            return fn(*a, **kw)
        return wrapper
    return deco


def require_login(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not g.user:
            return redirect(url_for("admin.login", next=request.full_path if request.method == "GET" else None))
        return fn(*a, **kw)
    return wrapper


def hash_password(pw: str) -> str:
    return generate_password_hash(pw, method="scrypt")


COMMON_PASSWORDS = {w for w in """password passw0rd p@ssw0rd welcome qwerty letmein admin123 administrator iloveyou monkey dragon football baseball
abc123 123456 12345678 123456789 1234567890 qwertyuiop eventministry eventministry1 changeme trustno1 sunshine princess""".split()}


def password_problem(pw: str, email: str = "", min_len: int = 12):
    """Length matters more than complexity (NIST SP 800-63B): 12+ characters, not a well-known password, not the email."""
    if len(pw) < min_len:
        return f"Use at least {min_len} characters."
    if len(pw) > 128:
        return "Use at most 128 characters."
    if pw.lower() == pw or pw.upper() == pw or not re.search(r"\d", pw):
        return "Mix upper and lower case letters and include a number."
    low = re.sub(r"[^a-z0-9]", "", pw.lower())
    base = re.sub(r"[^a-z]", "", pw.lower().translate(str.maketrans("0134@$5", "oleaass")))      # P@ssw0rd -> password
    if (any(low.startswith(w) or base.startswith(w) for w in COMMON_PASSWORDS if len(w) >= 6 and not w.isdigit()) or low in COMMON_PASSWORDS
            or len(set(pw)) < 5):
        return "That password is too easy to guess. Choose something less common."
    if email and email.split("@")[0].lower() in pw.lower() and len(email.split("@")[0]) >= 4:
        return "Do not include your email name in your password."
    return None


LOCK_AFTER, LOCK_SECONDS = 5, 900


def attempt_login(db, email: str, password: str):
    """Returns (user|None, error|None). Locks the account for 15 minutes after 5 failures. The visitor always sees the same
    message whether the account exists or not; the real reason goes to the security log."""
    from datetime import datetime, timezone
    email = email.strip().lower()[:254]
    password = password[:1024]                                  # never hash megabytes
    u = db.one("SELECT * FROM users WHERE email=?", (email,))
    dummy = "scrypt:32768:8:1$x$" + "0" * 128
    if not u:
        check_password_hash(dummy, password)               # keep timing similar
        security_event(db, "security.login_failed", {"reason": "unknown_account", "email": email[:120]}, actor="anonymous", notify_admins=False)
        return None, "Incorrect email or password."
    if u["locked_until"] and u["locked_until"] > utcnow():
        security_event(db, "security.login_blocked", {"reason": "account_locked", "email": email}, actor="anonymous", notify_admins=False)
        return None, "Too many attempts. Try again in a few minutes."
    if not u["active"] or not check_password_hash(u["password_hash"], password):
        fails = u["failed_logins"] + 1
        lock = None
        if fails >= LOCK_AFTER:
            lock = datetime.fromtimestamp(time.time() + LOCK_SECONDS, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            fails = 0
        db.execute("UPDATE users SET failed_logins=?, locked_until=? WHERE id=?", (fails, lock, u["id"]))
        security_event(db, "security.login_failed", {"reason": "inactive" if not u["active"] else "bad_password", "email": email}, actor="anonymous", notify_admins=False)
        if lock:
            security_event(db, "security.account_locked", {"email": email, "minutes": LOCK_SECONDS // 60}, actor="system",
                           notify_admins=True, title=f"Account locked after repeated failed sign-ins: {email}", link="/admin/security")
        return None, "Incorrect email or password."
    db.execute("UPDATE users SET failed_logins=0, locked_until=NULL WHERE id=?", (u["id"],))
    return u, None


def finish_login(db, user):
    """Called once every factor has passed: fresh session (prevents fixation), activity stamps."""
    session.clear()
    session["uid"] = user["id"]
    session["ph"] = user["password_hash"][-12:]
    session["seen"] = int(time.time())
    db.execute("UPDATE users SET last_login_at=? WHERE id=?", (utcnow(), user["id"]))
    g.user = user


# ---------------------------------------------------------------- security events
def security_event(db, action: str, details: dict = None, actor: str = None, notify_admins=False, title=None, link=None, throttle_seconds=3600):
    """Write a security record (searchable at Admin > Security) and, for important ones, raise ONE admin notification per
    `throttle_seconds` for the same title so an attack cannot flood the bell. Never pass secrets or card data."""
    try:
        audit(action, "security", None, details, actor=actor, db=db)
        if notify_admins and title:
            from .modules import notify
            since = datetime_ago(throttle_seconds)
            if not db.one("SELECT 1 FROM notifications WHERE kind='security' AND title=? AND created_at>?", (title, since)):
                notify.add(db, "security", title, "See Admin > Security for details.", link or "/admin/security")
    except Exception:                                    # logging must never break the request
        pass


def datetime_ago(seconds: int) -> str:
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- validation
EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")
PHONE_RE = re.compile(r"^\+?[0-9][0-9 ()\-]{6,18}[0-9]$")
HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def clean_text(v, max_len: int, required=False, label="Field"):
    v = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", (v or "")).strip()
    if required and not v:
        raise ValueError(f"{label} is required.")
    if len(v) > max_len:
        raise ValueError(f"{label} must be at most {max_len} characters.")
    return v


def valid_email(v: str) -> bool:
    return bool(v) and len(v) <= 254 and bool(EMAIL_RE.match(v))


def csv_safe(v):
    """Neutralise spreadsheet formula injection in exported cells."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


# ---------------------------------------------------------------- headers
# Never to be indexed (also Disallowed in robots.txt). /tickets and /tickets/<slug> are public and indexable;
# only the cart/checkout steps below them are private.
PRIVATE_RE = re.compile(r"^/(admin|account|orders|v/|webhooks|tickets/[^/]+/(select|checkout))")
SENSITIVE_PREFIXES = ("/tickets", "/orders", "/account", "/admin", "/v/", "/webhooks")       # never cached: carry carts, order links, staff data
STRICT_CSP_PREFIXES = SENSITIVE_PREFIXES + ("/privacy", "/terms", "/refund-policy", "/cookies")   # pages built from our own templates: no inline script at all
PERMISSIONS_POLICY = "camera=(self), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()"   # camera: the gate scanner


def public_csp(hashes=(), secure=False) -> str:
    """CSP for the marketing pages. They keep three tiny inline snippets (class switch, import map, font-loader), so those are
    allowed by SHA-256 hash - any other inline or injected script is refused by the browser."""
    h = " ".join(f"'{x}'" for x in hashes)
    return ("default-src 'self'; script-src 'self' https://cdn.jsdelivr.net " + h + (" 'unsafe-hashes'" if h else "") + "; "
            "style-src 'self' https://fonts.googleapis.com; style-src-attr 'unsafe-inline'; font-src https://fonts.gstatic.com; "
            "img-src 'self' data: blob:; connect-src 'self' https://cdn.jsdelivr.net blob: data:; media-src 'self'; frame-ancestors 'none'; base-uri 'self'; "
            "form-action 'self'; object-src 'none'" + ("; upgrade-insecure-requests" if secure else ""))


def apply_headers(resp):
    cfg = getattr(g, "cfg", None) or current_app.extensions.get("em_cfg")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Permissions-Policy", PERMISSIONS_POLICY)
    resp.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    resp.headers.pop("Server", None)
    if cfg and cfg.cookie_secure:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    path = request.path
    if path.startswith(SENSITIVE_PREFIXES):
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    else:
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if PRIVATE_RE.match(path):
        resp.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    if path.startswith(SENSITIVE_PREFIXES):
        resp.headers["Cache-Control"] = "no-store"
    if path.startswith(STRICT_CSP_PREFIXES):
        resp.headers.setdefault("Content-Security-Policy", (
            "default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; style-src-attr 'unsafe-inline'; "
            "font-src https://fonts.gstatic.com; img-src 'self' data: blob:; media-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
            "form-action 'self' https://www.payhere.lk https://sandbox.payhere.lk; object-src 'none'" + ("; upgrade-insecure-requests" if cfg and cfg.cookie_secure else "")))
    return resp
