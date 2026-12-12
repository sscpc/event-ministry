"""Event Ministry ticketing - Flask application factory.

Serves the existing static website (index.html, assets/) and adds the ticketing platform:
  /tickets, /orders, /v/<token>      public purchase + ticket access + QR check
  /webhooks/<gateway>                signed payment notifications
  /admin                             role-based administration
"""
import logging
import secrets
from datetime import timedelta
from pathlib import Path

from datetime import datetime, timezone
from flask import Flask, Response, abort, g, make_response, redirect, render_template, request, send_from_directory
from flask.sessions import SecureCookieSessionInterface
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from . import security
from .config import Config
from .db import DB, migrate
from .payments import active_gateway
from .util import fmt_money, nice_date, utc_to_local_text
from . import delivery, seo
from .modules.ticket_config import public_events
from .modules import customers as customers_mod

SITE_FILES = {"events.html", "design-system.html"}


def _lock_down_files(cfg):
    """Private data (database, signing key, backups, ticket PDFs) readable by the app's own user only."""
    import os
    for d in (cfg.instance_dir, cfg.storage_dir):
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
    for ext in ("", "-wal", "-shm"):
        f = str(cfg.db_path) + ext
        if os.path.exists(f):
            try:
                os.chmod(f, 0o600)
            except OSError:
                pass


class _Sessions(SecureCookieSessionInterface):
    """Visitors who tick "Keep me signed in" get a 30-day cookie; everyone else keeps the normal short one."""
    def get_expiration_time(self, app, session):
        if session.permanent and session.get("crem"):
            return datetime.now(timezone.utc) + timedelta(days=30)
        return super().get_expiration_time(app, session)


def create_app(overrides: dict = None):
    cfg = Config()
    for k, v in (overrides or {}).items():
        setattr(cfg, k, v)
    cfg.instance_dir.mkdir(parents=True, exist_ok=True)
    (cfg.storage_dir / "tickets").mkdir(parents=True, exist_ok=True)
    (cfg.storage_dir / "posters").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO)
    _lock_down_files(cfg)

    app = Flask(__name__, static_folder=str(Path(__file__).parent / "static"), static_url_path="/ticketing-static",
                template_folder=str(Path(__file__).parent / "templates"))
    app.config.update(SECRET_KEY=cfg.secret_key, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      SESSION_COOKIE_SECURE=cfg.cookie_secure, SESSION_COOKIE_NAME="__Host-em" if cfg.cookie_secure else "em_session", PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
                      MAX_CONTENT_LENGTH=cfg.max_poster_bytes + 512 * 1024, TEMPLATES_AUTO_RELOAD=False)
    if cfg.trust_proxy:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    app.session_interface = _Sessions()
    app.extensions["em_cfg"] = cfg

    init = DB(cfg.db_path)
    migrate(init)
    init.close()
    _lock_down_files(cfg)

    @app.before_request
    def _open():
        g.cfg = cfg
        if cfg.allowed_hosts and request.host.split(":")[0].lower() not in cfg.allowed_hosts:
            abort(400)                                    # Host-header attacks (poisoned links in emails / reset pages)
        g.db = DB(cfg.db_path)
        if (request.endpoint or "").startswith("site_") or request.endpoint in ("robots", "sitemap"):
            g.user = None                      # marketing pages, sitemap, robots: no cookie, no "Vary: Cookie" -> CDN/browser cacheable
            g.customer = None
        else:
            security.load_user()
            customers_mod.load()
            session_permanent()
        if request.path.startswith("/admin/finance"):
            request.max_content_length = 10 * 1024 * 1024         # receipts and invoices (8 MB per file)
        if request.path.startswith("/admin/media"):
            request.max_content_length = 60 * 1024 * 1024          # video uploads; everything else keeps the small default
        if not request.path.startswith("/webhooks/"):
            security.check_csrf()
        blocked = _maintenance()
        if blocked:
            return blocked
        waiting = _pending_only()
        if waiting:
            return waiting
        need = _needs_2fa()
        if need:
            return need

    PENDING_OPEN = ("/admin/pending", "/admin/logout", "/admin/login", "/admin/signup", "/ticketing-static/", "/assets/")

    def _pending_only():
        """A self-registered account that nobody has approved yet can sign in, but it can only see the 'waiting' page."""
        u = g.get("user")
        if u and u["role"] == "pending" and request.path.startswith("/admin") and not request.path.startswith(PENDING_OPEN):
            return redirect("/admin/pending")
        return None

    TWOFA_OPEN = ("/admin/account/2fa", "/admin/logout", "/admin/login", "/admin/menu", "/ticketing-static/", "/assets/")

    def _needs_2fa():
        """EM_REQUIRE_2FA=1: Super administrators and Administrators must switch two-step sign-in on before using the rest of admin."""
        u = g.get("user")
        if not cfg.require_2fa or not u or not request.path.startswith("/admin") or request.path.startswith(TWOFA_OPEN):
            return None
        if u["role"] in ("superadmin", "admin") and not u["totp_enabled"]:
            return redirect("/admin/account/2fa")
        return None

    MAINT_OPEN = ("/admin", "/webhooks", "/orders", "/account", "/v/", "/assets/", "/ticketing-static/", "/media/", "/robots.txt")

    def _maintenance():
        """Maintenance mode: visitors get a 503 'back soon' page. Admin, payment webhooks, existing orders, ticket checks and files stay up."""
        if request.path.startswith(MAINT_OPEN):
            return None
        from .modules import settings as site_settings
        s = site_settings.load(g.db)
        if s.get("site.maintenance") != "1":
            return None
        from flask import session as _s
        if _s.get("uid"):                                   # signed-in staff can still browse the site
            return None
        resp = make_response(render_template("public/maintenance.html", message=s.get("site.maintenance_message", "")), 503)
        resp.headers["Retry-After"] = "3600"
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Robots-Tag"] = "noindex"
        return resp

    def session_permanent():
        from flask import session
        session.permanent = True

    @app.teardown_request
    def _close(exc):
        db = g.pop("db", None)
        if db:
            db.close()

    app.after_request(security.apply_headers)
    app.after_request(delivery.cache_and_compress)

    @app.context_processor
    def _ctx():
        gw = active_gateway(cfg)
        return dict(csrf_token=security.csrf_token, money=fmt_money, nice_date=nice_date, has_perm=security.has_perm,
                    local_time=lambda s: utc_to_local_text(s, cfg.timezone), payments_enabled=bool(gw),
                    gateway_label=gw.label if gw else None, ROLE_LABELS=security.ROLE_LABELS, cfg=cfg, unread_count=lambda: (g.db.scalar('SELECT COUNT(*) FROM notifications WHERE read_at IS NULL') if getattr(g, 'user', None) else 0),
                    asset=lambda p: delivery.asset_url(cfg, p), poster_img=delivery.poster_img)

    # ---- the existing static site -----------------------------------------------------------------
    def _html(body, status=200, cache="no-cache", csp=True):
        resp = make_response(body, status)
        resp.mimetype = "text/html"
        if csp and cfg.public_csp != "off":
            policy = security.public_csp(seo.inline_script_hashes(body), cfg.cookie_secure)
            resp.headers["Content-Security-Policy-Report-Only" if cfg.public_csp == "report" else "Content-Security-Policy"] = policy
        resp.headers["Cache-Control"] = cache
        resp.add_etag()
        return resp.make_conditional(request)

    def _make_view(view):
        def handler():
            return _html(seo.render_site_page(cfg, view, g.db))
        handler.__name__ = f"site_{view}"
        return handler

    for _view, (_path, _t, _d) in seo.VIEWS.items():       # /, /about, /events, /services, /contact: real URLs for every tab
        app.add_url_rule(_path, f"site_{_view}", _make_view(_view), methods=["GET"])
        if _path != "/":
            app.add_url_rule(_path + "/", f"site_{_view}_slash", lambda p=_path: redirect(p, 301), methods=["GET"])

    @app.get("/index.html")
    def site_index_redirect():
        return redirect("/", 301)                           # one canonical URL for the home page

    @app.get("/<name>.html")
    def site_page(name):
        if f"{name}.html" not in SITE_FILES:
            abort(404)
        # internal preview pages: reachable, but never indexed
        resp = send_from_directory(cfg.root, f"{name}.html")
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        return resp

    @app.get("/robots.txt")
    def robots():
        return Response(seo.robots_txt(cfg), mimetype="text/plain", headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/sitemap.xml")
    def sitemap():
        events = [e for e in public_events(g.db) if seo.event_indexable(e)]
        posters = {}
        for e in events:
            p = delivery.poster_urls(cfg, e)
            if p:
                posters[e["id"]] = p["url"]
        return Response(seo.sitemap_xml(cfg, events, posters), mimetype="application/xml", headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/assets/<path:p>")
    def site_assets(p):
        return send_from_directory(cfg.root / "assets", p)

    from .routes import admin, customer, public, webhooks
    app.register_blueprint(public.bp)
    app.register_blueprint(customer.bp)
    app.register_blueprint(webhooks.bp)
    app.register_blueprint(admin.bp, url_prefix="/admin")

    @app.errorhandler(404)
    def _404(e):
        return render_template("public/error.html", code=404, title="Page not found", message="That page does not exist."), 404

    @app.errorhandler(403)
    def _403(e):
        return render_template("public/error.html", code=403, title="Not allowed", message="You do not have permission to do that."), 403

    @app.errorhandler(400)
    def _400(e):
        return render_template("public/error.html", code=400, title="Something went wrong", message=getattr(e, "description", "Bad request.")), 400

    @app.errorhandler(413)
    def _413(e):
        return render_template("public/error.html", code=413, title="File too large", message="That upload is too large."), 413

    @app.errorhandler(405)
    def _405(e):
        return render_template("public/error.html", code=405, title="Not allowed", message="That action is not available here."), 405

    @app.errorhandler(429)
    def _429(e):
        return render_template("public/error.html", code=429, title="Too many requests", message="Please wait a moment and try again."), 429

    @app.errorhandler(Exception)
    def _500(e):
        """Anything unexpected: log the detail with a short reference, show the visitor only the reference - never a trace, path or query."""
        if isinstance(e, HTTPException):
            return e
        ref = secrets.token_hex(4)
        app.logger.error("unhandled error ref=%s %s %s: %s", ref, request.method, request.path, type(e).__name__, exc_info=e)
        try:
            return render_template("public/error.html", code=500, title="Something went wrong",
                                   message=f"We hit a problem on our side. If it keeps happening, quote reference {ref}."), 500
        except Exception:
            return f"Something went wrong. Reference {ref}", 500

    from . import cli
    cli.register(app)
    return app
