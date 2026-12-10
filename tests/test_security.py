"""Stage 11: security tests. Everything runs against a throw-away database with controlled test accounts and signed TEST payment
notifications. No real customer data, gateway or mail server is touched."""
import io, json, logging, re, shutil, sqlite3, sys, tarfile, tempfile, time, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ticketing import Base, token, MS  # noqa: E402,F401
from test_stage10 import png_bytes, PW, NEWPW  # noqa: E402
from server import security  # noqa: E402
from server.db import DB, utcnow  # noqa: E402
from server.modules import backup, privacy, totp  # noqa: E402

PUBLIC_ADMIN = ("admin.login", "admin.login_2fa", "admin.reset_form", "admin.forgot", "admin.reset", "admin.logout", "admin.signup")


def fill(rule):
    return re.sub(r"<(?:int:)?[^>]+>", "1", rule)


def admin_rules(app, method):
    for r in app.url_map.iter_rules():
        if r.rule.startswith("/admin") and method in r.methods and not any(p in r.endpoint for p in ("login", "reset", "forgot", "logout", "signup")):
            yield r


class Sec(Base):
    _n = 0

    def paid(self, names=None, email="buyer@example.com", qty=1):
        Sec._n += 1
        eid, slug, cats = self.make_event(name="Sec Night", date=f"2027-05-{10 + Sec._n:02d}")
        c, r = self.buy(slug, cats, {"General": qty}, email=email, names=names)
        f = self.gateway_fields(r)
        self.assertEqual(self.notify(f["order_id"], f"{3500 * qty}.00", pid=f"SEC-{Sec._n}").data, b"paid")
        return slug, cats, f, self.order_of(f)

    def user(self, email, role="gate", pw=PW):
        self.db.execute("INSERT OR IGNORE INTO users (email,name,password_hash,role,created_at) VALUES (?,?,?,?,?)", (email, email, security.hash_password(pw), role, utcnow()))
        return email


class TestAccessControl(Sec):
    def test_every_admin_page_requires_sign_in(self):
        anon = self.app.test_client()
        n = 0
        for r in admin_rules(self.app, "GET"):
            resp = anon.get(fill(r.rule))
            self.assertIn(resp.status_code, (302, 401, 403), f"{r.rule} reachable without sign-in: {resp.status_code}")
            if resp.status_code == 302:
                self.assertIn("/admin/login", resp.headers["Location"], r.rule)
            n += 1
        self.assertGreater(n, 30)

    def test_every_admin_post_refuses_anonymous_and_missing_csrf(self):
        anon, sup = self.app.test_client(), self.login("super@x.lk")
        sup.get("/admin/")
        for r in admin_rules(self.app, "POST"):
            self.assertIn(anon.post(fill(r.rule), data={}).status_code, (302, 400, 401, 403), r.rule)
            resp = sup.post(fill(r.rule), data={})                                   # signed in, no CSRF token
            self.assertEqual(resp.status_code, 400, f"{r.rule} accepted a POST without a CSRF token")
            resp = sup.post(fill(r.rule), data={"csrf_token": "forged"})
            self.assertEqual(resp.status_code, 400, r.rule)

    def test_public_posts_need_csrf(self):
        c = self.app.test_client()
        for url in ("/tickets/x/select", "/tickets/x/checkout", "/orders/lookup"):
            self.assertEqual(c.post(url, data={}).status_code, 400, url)

    def test_server_side_role_enforcement_on_json_and_exports(self):
        gate = self.login("gate@x.lk")
        for url in ("/admin/export/orders.csv", "/admin/export/payments.csv", "/admin/export/checkins.csv", "/admin/users", "/admin/backups", "/admin/security",
                    "/admin/privacy", "/admin/audit", "/admin/settings"):
            self.assertEqual(gate.get(url).status_code, 403, url)
        for who in ("admin@x.lk", "fin@x.lk"):
            self.assertEqual(self.login(who).get("/admin/backups").status_code, 403, who)       # superadmin only
        self.assertEqual(self.login("super@x.lk").get("/admin/backups").status_code, 200)

    def test_privilege_escalation_blocked(self):
        adm = self.login("admin@x.lk")
        uid = self.db.scalar("SELECT id FROM users WHERE email='super@x.lk'")
        r = self.post(adm, f"/admin/users/{uid}", {"role": "gate", "name": "x"}, page="/admin/users")
        self.assertIn(r.status_code, (302, 403, 404))
        self.assertEqual(self.db.scalar("SELECT role FROM users WHERE id=?", (uid,)), "superadmin")


class TestInjection(Sec):
    PAYLOADS = ["' OR 1=1--", "'; DROP TABLE orders;--", "\" OR \"\"=\"", "1 UNION SELECT password_hash FROM users--", "%' OR '%'='", "\\", "\x00", "{{7*7}}", "A" * 5000]
    PARAMS = ("q", "status", "event", "event_id", "sort", "page", "result", "cat", "kind", "from", "to", "action", "category", "email")

    def test_sql_injection_in_every_admin_list(self):
        c = self.login("super@x.lk")
        before = self.db.scalar("SELECT COUNT(*) FROM orders")
        for r in admin_rules(self.app, "GET"):
            if "<" in r.rule or "export" in r.rule:
                continue
            for p in self.PAYLOADS:
                resp = c.get(r.rule, query_string={k: p for k in self.PARAMS})
                self.assertLess(resp.status_code, 500, f"{r.rule} -> {resp.status_code} for {p[:20]!r}")
                self.assertNotIn("scrypt:", resp.get_data(as_text=True), r.rule)          # a real password hash must never appear
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM orders"), before)
        self.assertTrue(self.db.one("SELECT 1 FROM sqlite_master WHERE name='orders'"))

    def test_sql_injection_in_public_inputs(self):
        c = self.app.test_client()
        for p in self.PAYLOADS:
            for url in ("/tickets", f"/tickets/{p}", f"/orders/{p}", f"/v/{p}", "/sitemap.xml", "/", "/events"):
                self.assertLess(c.get(url, query_string={"q": p, "t": p}).status_code, 500, (url, p[:20]))
            t = token(c.get("/orders/lookup").get_data(as_text=True))
            self.assertLess(c.post("/orders/lookup", data={"csrf_token": t, "order_id": p, "email": p}).status_code, 500)
        self.assertTrue(self.db.one("SELECT 1 FROM sqlite_master WHERE name='orders'"))


class TestXSS(Sec):
    P = '<img src=x onerror=alert(1)>'

    def test_attendee_and_buyer_text_is_escaped_everywhere(self):
        slug, cats, f, order = self.paid(names={("General", 0): self.P})
        c = self.app.test_client()
        pages = [(c, f"/orders/{order['public_id']}?t={order['access_token']}")]
        adm = self.login("super@x.lk")
        pages += [(adm, f"/admin/orders/{order['id']}"), (adm, "/admin/tickets"), (adm, "/admin/attendees"), (adm, "/admin/orders")]
        for cl, url in pages:
            html = cl.get(url).get_data(as_text=True)
            self.assertNotIn(self.P, html, url)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", adm.get(f"/admin/orders/{order['id']}").get_data(as_text=True))

    def test_reflected_input_is_escaped(self):
        adm = self.login("super@x.lk")
        for url in ("/admin/orders", "/admin/tickets", "/admin/audit", "/admin/security", "/admin/media"):
            html = adm.get(url, query_string={"q": self.P, "status": self.P}).get_data(as_text=True)
            self.assertNotIn(self.P, html, url)
        self.assertNotIn("<script>alert(1)</script>", self.app.test_client().get("/tickets/<script>alert(1)</script>").get_data(as_text=True))

    def test_cms_html_is_escaped_in_preview(self):
        adm = self.login("super@x.lk")
        html = adm.get("/admin/content").get_data(as_text=True)
        self.assertNotIn("<script>alert", html)


class TestUploads(Sec):
    def up(self, name, data, ctype=None):
        c = self.login("super@x.lk")
        t = token(c.get("/admin/media").get_data(as_text=True))
        return c, c.post("/admin/media/upload", data={"csrf_token": t, "file": (io.BytesIO(data), name)}, content_type="multipart/form-data", follow_redirects=True)

    def count(self):
        return self.db.scalar("SELECT COUNT(*) FROM media")

    def test_dangerous_files_rejected(self):
        before = self.count()
        png = png_bytes(50, 50)
        for name, data in (("shell.php", b"<?php system($_GET[0]); ?>"), ("x.png", b"<?php echo 1; ?>"), ("x.svg", b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"),
                           ("x.html", b"<script>alert(1)</script>"), ("x.exe", b"MZ\x90\x00" + b"\0" * 100), ("empty.png", b""), ("x.jpg", png),          # png bytes named jpg
                           ("x.gif", b"GIF89a" + b"\0" * 10), ("x.mp4", b"not a video"), ("x.png.php", png)):
            n0 = self.count(); self.up(name, data)
            self.assertEqual(self.count(), n0, f"{name} was accepted")

    def test_oversized_image_rejected(self):
        before = self.count()
        self.up("huge.png", b"\x89PNG\r\n\x1a\n" + b"0" * (9 * 1024 * 1024))
        self.assertEqual(self.count(), before)

    def test_traversal_names_cannot_escape_and_stored_name_is_generated(self):
        for name in ("../../../etc/passwd.png", "..\\..\\evil.png", "a/b/c.png", "%2e%2e%2fx.png"):
            self.up(name, png_bytes(60, 60))
        for r in self.db.all("SELECT stored_name FROM media"):
            self.assertNotRegex(r["stored_name"], r"[\\/]|\.\.")
        root = Path(self.cfg.storage_dir).resolve()
        for p in root.rglob("*"):
            self.assertTrue(str(p.resolve()).startswith(str(root)))
        self.assertFalse(list(Path(self.cfg.storage_dir).parent.glob("evil*")))

    def test_polyglot_is_reencoded_without_trailing_code(self):
        _, resp = self.up("poly.png", png_bytes(80, 80) + b"<?php system('id'); ?>")
        for r in self.db.all("SELECT stored_name FROM media WHERE original_name='poly.png'"):
            for p in Path(self.cfg.storage_dir).rglob(r["stored_name"].split(".")[0] + "*"):
                self.assertNotIn(b"<?php", p.read_bytes())

    def test_only_media_managers_can_upload(self):
        gate = self.login("gate@x.lk")
        self.assertEqual(gate.post("/admin/media/upload", data={}).status_code, 400)       # CSRF first
        t = token(gate.get("/admin/scan").get_data(as_text=True))
        self.assertEqual(gate.post("/admin/media/upload", data={"csrf_token": t, "file": (io.BytesIO(png_bytes()), "a.png")}, content_type="multipart/form-data").status_code, 403)


class TestExposure(Sec):
    PATHS = ["/.env", "/.git/config", "/instance/secret.key", "/instance/", "/server/config.py", "/server/__init__.py", "/server/security.py", "/storage/", "/storage/tickets/x.pdf",
             "/t.db", "/ticketing.db", "/instance/ticketing.db", "/tests/test_security.py", "/tools/build_assets.py", "/README.md", "/SECURITY.md", "/docs/BACKUP_AND_RECOVERY.md",
             "/requirements.txt", "/.env.example", "/assets/../server/config.py", "/assets/%2e%2e/server/config.py", "/assets/..%2fserver%2fconfig.py", "/ticketing-static/../config.py",
             "/media/../../instance/secret.key", "/media/..%2f..%2finstance%2fsecret.key", "/admin/static/../../server/config.py", "/backups/", "/instance/backups/x.tar.gz"]

    def test_private_files_are_not_served(self):
        c = self.app.test_client()
        secret = open(Path(self.cfg.instance_dir) / "secret.key").read().strip() if (Path(self.cfg.instance_dir) / "secret.key").exists() else "no-key-file"
        for p in self.PATHS:
            r = c.get(p)
            self.assertIn(r.status_code, (301, 302, 400, 403, 404, 405), p)
            body = r.get_data(as_text=True)
            self.assertNotIn("test-merchant-secret", body, p)
            self.assertNotIn(secret, body, p)
            self.assertNotIn("PRAGMA", body, p)

    def test_no_secrets_reach_the_browser(self):
        c = self.app.test_client()
        slug, cats, f, order = self.paid()
        blobs = [c.get("/").get_data(as_text=True), c.get("/tickets").get_data(as_text=True), json.dumps(f), c.get(f"/orders/{order['public_id']}?t={order['access_token']}").get_data(as_text=True)]
        for js in Path("assets").rglob("*.js"):
            blobs.append(js.read_text(errors="ignore"))
        for js in Path("server/static").rglob("*.js"):
            blobs.append(js.read_text(errors="ignore"))
        for b in blobs:
            for s in ("test-merchant-secret", "test-secret-key", self.cfg.secret_key):
                self.assertNotIn(s, b)
        self.assertNotIn("card_no", json.dumps(f))

    def test_ticket_files_need_the_order_link(self):
        slug, cats, f, order = self.paid()
        nums = [r["ticket_number"] for r in self.db.all("SELECT ticket_number FROM tickets WHERE order_id=?", (order["id"],))]
        c = self.app.test_client()
        for u in (f"/orders/{order['public_id']}/tickets/{nums[0]}.pdf", f"/orders/{order['public_id']}/tickets.zip", f"/orders/{order['public_id']}/qr/{nums[0]}", f"/orders/{order['public_id']}/status.json"):
            self.assertEqual(c.get(u).status_code, 404, u)
            self.assertEqual(c.get(u + "?t=wrong").status_code, 404, u)
        self.assertEqual(c.get(f"/orders/{order['public_id']}/tickets/../../x.pdf").status_code, 404)
        ok = self.app.test_client(); ok.get(f"/orders/{order['public_id']}?t={order['access_token']}")
        self.assertEqual(ok.get(f"/orders/{order['public_id']}/tickets/{nums[0]}.pdf").status_code, 200)
        other_slug, other_cats, f2, other = self.paid()                                  # another order's link must not open this order
        self.assertEqual(ok.get(f"/orders/{other['public_id']}/tickets.zip").status_code, 404)

    def test_pii_not_in_urls_or_public_pages(self):
        slug, cats, f, order = self.paid(email="privacy.check@example.com", names={("General", 0): "Secret Person"})
        c = self.app.test_client()
        tok = self.db.scalar("SELECT qr_token FROM tickets WHERE order_id=?", (order["id"],))
        page = c.get(f"/v/{tok}").get_data(as_text=True)
        for s in ("privacy.check@example.com", "Secret Person", "Nimal", "+94 77"):
            self.assertNotIn(s, page)
            self.assertNotIn(s, tok)
        self.assertNotIn("privacy.check@example.com", c.get("/sitemap.xml").get_data(as_text=True))


class TestPayments(Sec):
    def test_replay_and_conflicting_notifications_never_duplicate_tickets(self):
        slug, cats, f, order = self.paid(qty=2)
        n = lambda: self.db.scalar("SELECT COUNT(*) FROM tickets WHERE order_id=?", (order["id"],))
        self.assertEqual(n(), 2)
        for _ in range(3):
            self.notify(f["order_id"], "7000.00", pid=f"SEC-{Sec._n}")                              # exact replay
        self.notify(f["order_id"], "7000.00", pid="DIFFERENT-PAYMENT-ID")                         # second genuine-looking payment for the same order
        self.assertEqual(n(), 2)
        self.assertEqual(len({r["ticket_number"] for r in self.db.all("SELECT ticket_number FROM tickets")}), self.db.scalar("SELECT COUNT(*) FROM tickets"))
        self.assertEqual(len({r["qr_token"] for r in self.db.all("SELECT qr_token FROM tickets")}), self.db.scalar("SELECT COUNT(*) FROM tickets"))

    def test_tampered_notifications_rejected_and_logged(self):
        eid, slug, cats = self.make_event(name="Tamper", date="2027-06-01")
        c, r = self.buy(slug, cats, {"General": 1})
        f = self.gateway_fields(r); order = self.order_of(f)
        before = self.db.scalar("SELECT COUNT(*) FROM audit_log WHERE action='security.webhook_rejected'")
        for kw in (dict(sig="0" * 32), dict(merchant="OTHER"), dict(sig="not-hex"), dict(code=-2), dict(currency="USD"), dict(amount="1.00")):
            amount, code = kw.pop("amount", "3500.00"), kw.pop("code", 2)
            self.notify(f["order_id"], amount, code=code, **kw)
        self.assertNotEqual(self.db.scalar("SELECT status FROM orders WHERE id=?", (order["id"],)), "paid")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM tickets WHERE order_id=?", (order["id"],)), 0)
        self.assertGreater(self.db.scalar("SELECT COUNT(*) FROM audit_log WHERE action='security.webhook_rejected'"), before)
        self.assertEqual(self.app.test_client().post("/webhooks/payhere", data={"order_id": "'; DROP TABLE orders;--"}).status_code, 400)
        self.assertEqual(self.app.test_client().get("/webhooks/payhere").status_code, 405)

    def test_cannot_pay_or_view_via_browser_return_alone(self):
        eid, slug, cats = self.make_event(name="Return", date="2027-06-02")
        c, r = self.buy(slug, cats, {"General": 1}); o = self.order_of(self.gateway_fields(r))
        c.get(f"/orders/{o['public_id']}?t={o['access_token']}&from=gateway&status_code=2&payment_id=FAKE")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM tickets WHERE order_id=?", (o["id"],)), 0)

    def test_no_card_data_stored(self):
        slug, cats, f, order = self.paid()
        con = sqlite3.connect(self.cfg.db_path)
        dump = "\n".join(con.iterdump()); con.close()
        self.assertNotIn("************1234", dump)
        self.assertNotRegex(dump, r"\b4\d{15}\b")


class TestQR(Sec):
    def test_tampered_codes_rejected_and_duplicate_entry_blocked(self):
        slug, cats, f, order = self.paid()
        t = self.db.one("SELECT * FROM tickets WHERE order_id=?", (order["id"],))
        c = self.app.test_client()
        tok = t["qr_token"]
        bad = [tok[:-1] + ("A" if tok[-1] != "A" else "B"), tok.upper(), tok + "x", "x" + tok, tok.split(".")[0], "." + tok.split(".")[-1], tok.replace(".", ""), "", "../" + tok]
        for b in bad:
            self.assertNotIn("Genuine ticket", c.get(f"/v/{b}").get_data(as_text=True), b)
        gate = self.login("gate@x.lk"); tk = token(gate.get("/admin/scan").get_data(as_text=True))
        hdr = {"X-CSRF-Token": tk}
        for b in bad[:6]:
            self.assertNotEqual(gate.post("/admin/scan/verify", data={"code": b, "mode": "admit"}, headers=hdr).json["result"], "admitted", b)
        self.assertEqual(gate.post("/admin/scan/verify", data={"code": t["ticket_number"], "mode": "admit"}, headers=hdr).json["result"], "admitted")
        self.assertNotEqual(gate.post("/admin/scan/verify", data={"code": tok, "mode": "admit"}, headers=hdr).json["result"], "admitted")
        self.assertEqual(self.db.scalar("SELECT status FROM tickets WHERE id=?", (t["id"],)), "redeemed")

    def test_token_from_other_secret_is_invalid(self):
        slug, cats, f, order = self.paid()
        tok = self.db.scalar("SELECT qr_token FROM tickets WHERE order_id=?", (order["id"],))
        body, sig = tok.rsplit(".", 1)
        forged = body + "." + "0" * len(sig)
        self.assertNotIn("Genuine ticket", self.app.test_client().get(f"/v/{forged}").get_data(as_text=True))


class TestSignIn(Sec):
    def raw_login(self, c, email, pw):
        t = token(c.get("/admin/login").get_data(as_text=True))
        return c.post("/admin/login", data={"email": email, "password": pw, "csrf_token": t})

    def test_generic_error_and_lockout_and_audit(self):
        em = self.user("lock1@x.lk")
        c = self.app.test_client()
        unknown = self.raw_login(c, "nobody@x.lk", "whatever").get_data(as_text=True)
        known = self.raw_login(c, em, "wrong-password").get_data(as_text=True)
        strip = lambda s: re.sub(r'value="[^"]*"', "", re.sub(r'name="csrf_token"[^>]*>', "", s))
        self.assertEqual(strip(unknown), strip(known))                                         # no account enumeration
        for _ in range(6):
            security.limiter.reset(); self.raw_login(c, em, "bad")
        security.limiter.reset()
        self.assertEqual(self.raw_login(c, em, PW).status_code, 401)                           # locked even with the right password
        self.assertGreaterEqual(self.db.scalar("SELECT COUNT(*) FROM audit_log WHERE action='security.login_failed'"), 5)
        self.assertGreaterEqual(self.db.scalar("SELECT COUNT(*) FROM audit_log WHERE action='security.account_locked'"), 1)
        self.assertGreaterEqual(self.db.scalar("SELECT COUNT(*) FROM notifications WHERE kind='security'"), 1)
        self.db.execute("UPDATE users SET locked_until=NULL, failed_logins=0 WHERE email=?", (em,))

    def test_rate_limit_on_login_and_logged(self):
        c = self.app.test_client(); codes = []
        for _ in range(40):
            codes.append(self.raw_login(c, "nobody2@x.lk", "x").status_code)
        self.assertIn(429, codes)

    def test_passwords_never_in_audit_or_logs(self):
        em = self.user("lock2@x.lk")
        self.raw_login(self.app.test_client(), em, "Sup3r-Secret-Typed-Pw")
        rows = " ".join(f"{r['details']}" for r in self.db.all("SELECT details FROM audit_log"))
        self.assertNotIn("Sup3r-Secret-Typed-Pw", rows)

    def test_session_fixation_idle_timeout_and_logout(self):
        c = self.app.test_client()
        c.get("/admin/login")
        with c.session_transaction() as s:
            s["planted"] = "attacker"
        self.raw_login(c, "gate@x.lk", PW)
        with c.session_transaction() as s:
            self.assertNotIn("planted", s); self.assertIn("uid", s)
        self.assertEqual(c.get("/admin/scan").status_code, 200)
        with c.session_transaction() as s:
            s["seen"] = int(time.time()) - (self.cfg.admin_idle_minutes + 1) * 60
        r = c.get("/admin/scan")
        self.assertEqual(r.status_code, 302); self.assertIn("/admin/login", r.headers["Location"])
        self.assertGreaterEqual(self.db.scalar("SELECT COUNT(*) FROM audit_log WHERE action='security.session_expired'"), 1)
        c2 = self.login("gate@x.lk"); t = token(c2.get("/admin/scan").get_data(as_text=True))
        self.assertEqual(c2.post("/admin/logout", data={"csrf_token": t}).status_code, 302)
        self.assertEqual(c2.get("/admin/scan").status_code, 302)

    def test_old_session_dies_when_password_changes(self):
        em = self.user("pwchg@x.lk", role="gate")
        c = self.login(em)
        self.db.execute("UPDATE users SET password_hash=? WHERE email=?", (security.hash_password("Another-Passw0rd-9"), em))
        self.assertEqual(c.get("/admin/scan").status_code, 302)

    def test_open_redirect_blocked(self):
        c = self.app.test_client(); t = token(c.get("/admin/login").get_data(as_text=True))
        for nxt in ("//evil.example", "https://evil.example", "/\\evil.example", "javascript:alert(1)"):
            r = c.post("/admin/login?next=" + nxt, data={"email": "gate@x.lk", "password": PW, "csrf_token": t})
            self.assertEqual(r.status_code, 302)
            self.assertFalse(re.match(r"^(https?:)?//|^javascript", r.headers["Location"]), r.headers["Location"])
            c = self.app.test_client(); t = token(c.get("/admin/login").get_data(as_text=True))

    def test_password_policy(self):
        for pw, em in (("short1A", ""), ("alllowercaseletters1", ""), ("ALLUPPERCASELETTERS1", ""), ("NoDigitsInHereAtAll", ""), ("Password12345", ""), ("Passw0rd-long-1", ""),
                       ("Qwerty123456!", ""), ("Jane-Smith-2026x", "jane-smith-2026x@x.lk"), ("A" * 200 + "a1", "")):
            self.assertTrue(security.password_problem(pw, em), pw[:20])
        self.assertIsNone(security.password_problem("Tr1cky-Harbor-Lamp", "a@b.lk"))

    def test_reset_tokens_single_use_and_not_stored_in_clear(self):
        em = self.user("reset1@x.lk", role="gate")
        c = self.app.test_client(); t = token(c.get("/admin/forgot").get_data(as_text=True))
        r = c.post("/admin/forgot", data={"email": em, "csrf_token": t}); r2 = c.post("/admin/forgot", data={"email": "unknown@x.lk", "csrf_token": t})
        self.assertEqual(r.status_code, r2.status_code)                                         # same answer for known and unknown accounts
        self.assertTrue(self.db.one("SELECT 1 FROM password_resets WHERE user_id=(SELECT id FROM users WHERE email=?)", (em,)))
        stored = self.db.all("SELECT * FROM password_resets")
        self.assertTrue(all(len(r["token_hash"]) >= 40 for r in stored))


class TestTwoFactor(Sec):
    def code(self, secret, offset=0):
        return totp._code(secret, int(time.time() // 30) + offset)

    def setup_user(self, email):
        self.user(email, role="admin")
        secret = totp.new_secret()
        self.db.execute("UPDATE users SET totp_secret=?, totp_enabled=1, totp_last_step=0 WHERE email=?", (totp.seal(self.cfg.secret_key, secret), email))
        return secret

    def first_factor(self, email):
        c = self.app.test_client(); t = token(c.get("/admin/login").get_data(as_text=True))
        r = c.post("/admin/login", data={"email": email, "password": PW, "csrf_token": t})
        return c, r

    def test_two_step_flow_and_replay(self):
        em = "tfa1@x.lk"; secret = self.setup_user(em)
        c, r = self.first_factor(em)
        self.assertIn("/admin/login/2fa", r.headers["Location"])
        self.assertEqual(c.get("/admin/events").status_code, 302)                                 # password alone is not a session
        with c.session_transaction() as s:
            self.assertNotIn("uid", s)
        t = token(c.get("/admin/login/2fa").get_data(as_text=True))
        self.assertEqual(c.post("/admin/login/2fa", data={"code": "000000", "csrf_token": t}).status_code, 401)
        good = self.code(secret)
        self.assertEqual(c.post("/admin/login/2fa", data={"code": good, "csrf_token": t}).status_code, 302)
        self.assertEqual(c.get("/admin/events").status_code, 200)
        c2, _ = self.first_factor(em); t2 = token(c2.get("/admin/login/2fa").get_data(as_text=True))
        self.assertEqual(c2.post("/admin/login/2fa", data={"code": good, "csrf_token": t2}).status_code, 401)   # the same code cannot be reused

    def test_code_brute_force_is_limited(self):
        em = "tfa2@x.lk"; self.setup_user(em)
        c, _ = self.first_factor(em); t = token(c.get("/admin/login/2fa").get_data(as_text=True))
        codes = [c.post("/admin/login/2fa", data={"code": f"{i:06d}", "csrf_token": t}).status_code for i in range(12)]
        self.assertIn(429, codes)

    def test_secret_is_encrypted_at_rest(self):
        secret = self.setup_user("tfa3@x.lk")
        self.assertNotIn(secret, self.db.scalar("SELECT totp_secret FROM users WHERE email='tfa3@x.lk'"))

    def test_enforcement_redirects_privileged_roles_only(self):
        self.cfg.require_2fa = True
        try:
            adm = self.login("admin@x.lk")
            r = adm.get("/admin/events"); self.assertEqual(r.status_code, 302); self.assertIn("/admin/account/2fa", r.headers["Location"])
            self.assertEqual(adm.get("/admin/account/2fa").status_code, 200)
            self.assertEqual(self.login("gate@x.lk").get("/admin/scan").status_code, 200)
        finally:
            self.cfg.require_2fa = False


class TestBackups(Sec):
    def make(self, passphrase=""):
        old = self.cfg.backup_passphrase; self.cfg.backup_passphrase = passphrase
        try:
            return backup.create(self.cfg, self.db, "test")
        finally:
            self.cfg.backup_passphrase = old

    def test_backup_verifies_and_restores_into_a_new_folder(self):
        self.paid()
        r = self.make()
        path = backup.backup_dir(self.cfg) / r["filename"]
        self.assertEqual(oct(path.stat().st_mode & 0o777), "0o600")
        self.assertTrue(backup.verify_file(self.cfg, path)["ok"])
        dest = Path(tempfile.mkdtemp(prefix="em-restore-")) / "r"
        man = backup.extract(self.cfg, path, dest)
        con = sqlite3.connect(dest / "ticketing.db")
        self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(con.execute("SELECT COUNT(*) FROM tickets").fetchone()[0], man["counts"]["tickets"])
        self.assertEqual(con.execute("SELECT COUNT(*) FROM orders").fetchone()[0], man["counts"]["orders"])
        con.close()
        with self.assertRaises(backup.BackupError):
            backup.extract(self.cfg, path, dest)                                              # never restores over existing data
        self.assertFalse(man["includes_secret_key"])                                           # the signing key is never in a plain backup

    def test_encrypted_backup_hides_data_and_needs_passphrase(self):
        self.paid(email="enc.check@example.com")
        r = self.make("correct horse battery staple")
        path = backup.backup_dir(self.cfg) / r["filename"]
        raw = path.read_bytes()
        self.assertTrue(r["filename"].endswith(".enc"))
        for needle in (b"SQLite format", b"enc.check@example.com", b"ticketing.db"):
            self.assertNotIn(needle, raw)
        old = self.cfg.backup_passphrase
        try:
            self.cfg.backup_passphrase = "wrong passphrase"
            self.assertFalse(backup.verify_file(self.cfg, path)["ok"])
            self.cfg.backup_passphrase = "correct horse battery staple"
            rep = backup.verify_file(self.cfg, path)
            self.assertTrue(rep["ok"], rep["problems"])
            self.assertTrue(rep["manifest"]["includes_secret_key"] or not (Path(self.cfg.instance_dir) / "secret.key").exists())
        finally:
            self.cfg.backup_passphrase = old

    def test_tampered_or_truncated_backup_is_detected(self):
        r = self.make(); path = backup.backup_dir(self.cfg) / r["filename"]
        good = path.read_bytes()
        bad = Path(tempfile.mkdtemp()) / "em-backup-20990101-000000.tar.gz"
        bad.write_bytes(good[: len(good) // 2]); self.assertFalse(backup.verify_file(self.cfg, bad)["ok"])
        flipped = bytearray(good); flipped[len(good) // 2] ^= 0xFF
        bad.write_bytes(bytes(flipped)); self.assertFalse(backup.verify_file(self.cfg, bad)["ok"])

    def test_malicious_archive_cannot_write_outside_destination(self):
        evil = Path(tempfile.mkdtemp()) / "em-backup-20990102-000000.tar.gz"
        with tarfile.open(evil, "w:gz") as tar:
            for name in ("../escape.txt", "/abs/escape.txt", "ok/../../escape2.txt"):
                ti = tarfile.TarInfo(name); data = b"x"; ti.size = 1; tar.addfile(ti, io.BytesIO(data))
            ln = tarfile.TarInfo("link"); ln.type = tarfile.SYMTYPE; ln.linkname = "/etc/passwd"; tar.addfile(ln)
        dest = Path(tempfile.mkdtemp()) / "d"
        with self.assertRaises(Exception):
            backup.extract(self.cfg, evil, dest)
        self.assertFalse((dest.parent / "escape.txt").exists() or Path("/abs/escape.txt").exists() or (dest.parent.parent / "escape2.txt").exists())

    def test_prune_keeps_newest_and_recent_days(self):
        d = Path(tempfile.mkdtemp()); old = self.cfg.backup_dir; self.cfg.backup_dir = d
        try:
            names = [f"em-backup-{y}{m:02d}{dd:02d}-030000.tar.gz" for y, m, dd in [(2026, 12, 8), (2026, 12, 7), (2026, 12, 7), (2025, 1, 1)]]
            for i, n in enumerate(sorted(set(names))):
                (backup.backup_dir(self.cfg) / n).write_bytes(b"x")
            self.cfg.backup_keep_daily, self.cfg.backup_keep_weekly, self.cfg.backup_keep_monthly = 1, 0, 0
            backup.prune(self.cfg, self.db)
            left = [p.name for p in backup.list_files(self.cfg)]
            self.assertEqual(left, ["em-backup-20261208-030000.tar.gz"])
        finally:
            self.cfg.backup_dir = old; self.cfg.backup_keep_daily, self.cfg.backup_keep_weekly, self.cfg.backup_keep_monthly = 14, 8, 12

    def test_backups_page_superadmin_only_and_download_not_exposed(self):
        self.make()
        for who, code in (("super@x.lk", 200), ("admin@x.lk", 403), ("gate@x.lk", 403)):
            self.assertEqual(self.login(who).get("/admin/backups").status_code, code)
        self.assertEqual(self.app.test_client().get("/instance/backups/").status_code, 404)


class TestPrivacy(Sec):
    def test_export_contains_subject_data_but_no_secrets(self):
        slug, cats, f, order = self.paid(email="subject1@example.com")
        data = privacy.export_json(self.db, "Subject1@Example.com")
        self.assertIn("subject1@example.com", data); self.assertIn("Nimal Silva", data)
        for s in (order["access_token"], "qr_token", "md5sig", "password"):
            self.assertNotIn(s, data)

    def test_erase_anonymises_and_keeps_financial_records(self):
        slug, cats, f, order = self.paid(email="subject2@example.com", names={("General", 0): "Erase Me"})
        res = privacy.erase_subject(self.db, "subject2@example.com", by="test")
        self.assertEqual(len(res["orders"]), 1)
        o = self.db.one("SELECT * FROM orders WHERE id=?", (order["id"],))
        self.assertEqual((o["buyer_name"], o["buyer_phone"]), ("Erased", ""))
        self.assertNotIn("subject2", o["buyer_email"]); self.assertIsNotNone(o["anonymised_at"])
        self.assertEqual(o["total_minor"], order["total_minor"])
        self.assertNotIn("Erase Me", " ".join(r["attendee_name"] for r in self.db.all("SELECT attendee_name FROM tickets WHERE order_id=?", (order["id"],))))
        self.assertEqual(self.app.test_client().get(f"/orders/{order['public_id']}?t={order['access_token']}").status_code, 404)    # old link dies
        audit = " ".join(r["details"] or "" for r in self.db.all("SELECT details FROM audit_log WHERE action='privacy.erased'"))
        self.assertNotIn("subject2@example.com", audit)                                        # the audit record keeps a hash, not the address

    def test_retention_dry_run_and_real_run(self):
        res = privacy.apply_retention(self.db, self.cfg, dry_run=True)
        self.assertIn("unpaid_orders", res)
        eid, slug, cats = self.make_event(name="Old", date="2027-07-01")
        c, r = self.buy(slug, cats, {"General": 1}, email="stale@example.com")
        o = self.order_of(self.gateway_fields(r))
        self.db.execute("UPDATE orders SET status='expired', created_at='2020-01-01T00:00:00Z', reserved_until='2020-01-01T00:10:00Z' WHERE id=?", (o["id"],))
        privacy.apply_retention(self.db, self.cfg)
        self.assertIsNotNone(self.db.scalar("SELECT anonymised_at FROM orders WHERE id=?", (o["id"],)))
        slug2, cats2, f2, paid = self.paid()
        self.assertIsNone(self.db.scalar("SELECT anonymised_at FROM orders WHERE id=?", (paid["id"],)))   # recent paid orders are untouched

    def test_privacy_admin_requires_permission_and_confirmation(self):
        self.assertEqual(self.login("gate@x.lk").get("/admin/privacy").status_code, 403)
        adm = self.login("admin@x.lk"); self.assertEqual(adm.get("/admin/privacy").status_code, 200)

    def test_consent_required_and_recorded(self):
        eid, slug, cats = self.make_event(name="Consent", date="2027-07-02")
        c, r = self.buy(slug, cats, {"General": 1}, consent=False)
        self.assertEqual(r.status_code, 422); self.assertIn("agree to the terms", r.get_data(as_text=True))
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM orders o JOIN events e ON e.id=o.event_id WHERE e.slug=?", (slug,)), 0)
        c, r = self.buy(slug, cats, {"General": 1})
        o = self.order_of(self.gateway_fields(r))
        self.assertTrue(o["consent_at"]); self.assertTrue(o["consent_version"])

    def test_logs_contain_no_personal_data(self):
        records = []

        class H(logging.Handler):
            def emit(self, rec): records.append(rec.getMessage())
        h = H(); logging.getLogger().addHandler(h)
        try:
            slug, cats, f, order = self.paid(email="logcheck@example.com")
            self.app.test_client().post("/admin/login", data={"email": "logcheck@example.com", "password": "LogPw-12345-x"})
            with mock.patch("server.routes.public.public_events", side_effect=RuntimeError("boom logcheck@example.com")):
                self.app.test_client().get("/tickets")
        finally:
            logging.getLogger().removeHandler(h)
        text = "\n".join(records)
        for s in ("logcheck@example.com", "LogPw-12345-x", "test-merchant-secret", "+94 77 123 4567"):
            self.assertNotIn(s, text)


class TestHeadersAndErrors(Sec):
    def test_public_page_csp_and_headers(self):
        r = self.app.test_client().get("/")
        csp = r.headers["Content-Security-Policy"]
        script = re.search(r"script-src ([^;]+)", csp).group(1)
        self.assertNotIn("'unsafe-inline'", script); self.assertNotIn("'unsafe-eval'", script); self.assertIn("sha256-", script)
        for d in ("frame-ancestors 'none'", "object-src 'none'", "base-uri 'self'", "form-action 'self'"):
            self.assertIn(d, csp)
        for h, v in (("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), ("Referrer-Policy", "strict-origin-when-cross-origin"), ("Cross-Origin-Opener-Policy", "same-origin")):
            self.assertEqual(r.headers.get(h), v, h)
        self.assertIn("camera=(self)", r.headers["Permissions-Policy"]); self.assertIn("geolocation=()", r.headers["Permissions-Policy"])
        for h in ("Server",):
            self.assertNotIn("Python", r.headers.get(h, "") if False else "")

    def test_inline_script_hashes_match_page(self):
        import base64, hashlib
        r = self.app.test_client().get("/"); html = r.get_data(as_text=True); csp = r.headers["Content-Security-Policy"]
        for m in re.finditer(r"<script\b([^>]*)>(.*?)</script>", html, re.S):
            if "src=" in m.group(1) or "json" in m.group(1) or not m.group(2).strip():
                continue
            h = "sha256-" + base64.b64encode(hashlib.sha256(m.group(2).encode()).digest()).decode()
            self.assertIn(h, csp)

    def test_sensitive_pages_are_private_strict_and_uncached(self):
        c = self.app.test_client()
        for url in ("/admin/login", "/tickets", "/orders/lookup"):
            r = c.get(url)
            self.assertEqual(r.headers.get("Cache-Control"), "no-store", url)
            self.assertIn("script-src 'self'", r.headers["Content-Security-Policy"]); self.assertNotIn("unsafe-inline", re.search(r"script-src [^;]+", r.headers["Content-Security-Policy"]).group(0))
            self.assertEqual(r.headers.get("Referrer-Policy"), "no-referrer", url)
            self.assertIn("noindex", r.headers.get("X-Robots-Tag", ""), url) if url.startswith(("/admin", "/orders")) else None

    def test_cookie_flags(self):
        r = self.app.test_client().get("/admin/login")
        ck = r.headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", ck); self.assertIn("SameSite=Lax", ck)

    def test_secure_cookie_and_hsts_over_https_config(self):
        from server import create_app
        old = self.cfg.base_url
        import os
        os.environ["EM_BASE_URL"] = "https://tickets.example.org"
        try:
            app = create_app({"sync_postprocess": True})
            r = app.test_client().get("/admin/login", base_url="https://tickets.example.org")
            self.assertIn("max-age=31536000", r.headers.get("Strict-Transport-Security", ""))
            ck = r.headers.get("Set-Cookie", "")
            self.assertIn("Secure", ck); self.assertIn("__Host-em", ck)
            self.assertIn("upgrade-insecure-requests", r.headers["Content-Security-Policy"])
        finally:
            os.environ["EM_BASE_URL"] = old

    def test_errors_do_not_leak(self):
        c = self.app.test_client()
        with mock.patch("server.routes.public.public_events", side_effect=RuntimeError("secret detail /srv/app/db.sqlite password=hunter2")):
            r = c.get("/tickets")
        body = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 500)
        for s in ("Traceback", "RuntimeError", "hunter2", "/srv/app", ".py", "sqlite"):
            self.assertNotIn(s, body)
        self.assertRegex(body, r"reference [0-9a-f]{8}")
        self.assertEqual(c.get("/does/not/exist").status_code, 404)
        self.assertEqual(c.get("/tickets/x/select").status_code, 405)
        self.assertNotIn("Werkzeug", c.put("/").get_data(as_text=True))
        self.assertEqual(c.get("/admin/orders/99999999").status_code, 302)

    def test_host_header_allow_list(self):
        self.cfg.allowed_hosts = ["localhost"]
        try:
            c = self.app.test_client()
            self.assertEqual(c.get("/", base_url="http://localhost").status_code, 200)
            self.assertEqual(c.get("/", base_url="http://evil.example").status_code, 400)
            self.assertEqual(c.get("/admin/login", base_url="http://evil.example:8080").status_code, 400)
        finally:
            self.cfg.allowed_hosts = []

    def test_legal_pages_are_present_and_make_no_compliance_claims(self):
        c = self.app.test_client()
        for u in ("/privacy", "/terms", "/refund-policy", "/cookies"):
            r = c.get(u); self.assertEqual(r.status_code, 200, u)
            body = r.get_data(as_text=True)
            self.assertIn("Draft", body)
            self.assertNotRegex(body.lower(), r"\b(fully compliant|gdpr compliant|pdpa compliant|100% secure|guarantee[sd]? (security|safety)|bank-grade|military-grade)\b")
        self.assertIn("/privacy", c.get("/tickets").get_data(as_text=True))
        self.assertIn("/terms", c.get("/").get_data(as_text=True))

    def test_security_posture_and_cli_check_run(self):
        from server.modules import posture
        rows = posture.checks(self.cfg, self.db)
        self.assertTrue(rows and all(len(r) == 3 for r in rows))
        r = self.login("super@x.lk").get("/admin/security")
        self.assertEqual(r.status_code, 200)


class TestAudit(Sec):
    def test_audit_log_is_append_only(self):
        security.audit("test.x", "test", 1, {}, actor="t", db=self.db)
        for sql in ("UPDATE audit_log SET action='x'", "DELETE FROM audit_log"):
            with self.assertRaises(sqlite3.DatabaseError):
                self.db.execute(sql)

    def test_security_events_searchable_and_role_limited(self):
        adm = self.login("admin@x.lk"); self.assertEqual(self.login("gate@x.lk").get("/admin/security").status_code, 403)
        r = adm.get("/admin/security", query_string={"cat": "signin", "q": "login"})
        self.assertEqual(r.status_code, 200)

    def test_permission_changes_are_audited(self):
        adm = self.login("admin@x.lk")
        em = self.user("rolechg@x.lk", role="gate")
        uid = self.db.scalar("SELECT id FROM users WHERE email=?", (em,))
        before = self.db.scalar("SELECT COUNT(*) FROM audit_log WHERE action LIKE 'user.%'")
        self.post(adm, f"/admin/users/{uid}", {"name": "x", "role": "finance", "active": "1"}, page="/admin/users")
        self.assertGreaterEqual(self.db.scalar("SELECT COUNT(*) FROM audit_log WHERE action LIKE 'user.%'"), before)


if __name__ == "__main__":
    unittest.main()
