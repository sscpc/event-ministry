"""End-to-end tests. Payment notifications are signed with a TEST merchant secret exactly as PayHere would sign
them, so the real verification code runs; there is no bypass in the application itself."""
import hashlib, hmac, io, json, os, re, shutil, sys, tempfile, threading, time, unittest, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix="em-test-")
os.environ.update(EM_INSTANCE_DIR=TMP + "/inst", EM_STORAGE_DIR=TMP + "/storage", EM_DB_PATH=TMP + "/t.db", EM_SECRET_KEY="test-secret-key",
                  EM_PAYMENT_GATEWAY="payhere", EM_PAYHERE_MERCHANT_ID="TESTMERCH", EM_PAYHERE_MERCHANT_SECRET="test-merchant-secret",
                  EM_BASE_URL="http://localhost:5000", EM_SMTP_HOST="")

from server import create_app, security                                   # noqa: E402
from server.db import DB, utcnow                                           # noqa: E402
from server.modules import numbering, orders as orders_mod, verification, selection, qrcodes  # noqa: E402
from server.payments.stripe import Stripe                                  # noqa: E402

MS = "test-merchant-secret"
_shared = {}


def md5u(s): return hashlib.md5(s.encode()).hexdigest().upper()


def sign_notify(merchant, order_id, amount, currency, code):
    return md5u(merchant + order_id + amount + currency + str(code) + md5u(MS))


def token(html):
    m = re.search(r'name="csrf_token" value="([^"]+)"', html) or re.search(r'name="csrf" content="([^"]+)"', html)
    return m.group(1)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if "app" not in _shared:
            _shared["app"] = create_app({"sync_postprocess": True})
        cls.app = _shared["app"]
        cls.cfg = cls.app.extensions["em_cfg"]
        db = DB(cls.cfg.db_path)
        for email, role in (("super@x.lk", "superadmin"), ("admin@x.lk", "admin"), ("fin@x.lk", "finance"), ("gate@x.lk", "gate")):
            db.execute("INSERT OR IGNORE INTO users (email,name,password_hash,role,created_at) VALUES (?,?,?,?,?)",
                       (email, role, security.hash_password("Passw0rd-long-1"), role, utcnow()))
        db.close()

    def setUp(self):
        security.limiter.reset()
        self.db = DB(self.cfg.db_path)

    def tearDown(self):
        self.db.close()

    def login(self, email, pw="Passw0rd-long-1"):
        c = self.app.test_client()
        t = token(c.get("/admin/login").get_data(as_text=True))
        r = c.post("/admin/login", data={"email": email, "password": pw, "csrf_token": t})
        self.assertEqual(r.status_code, 302, r.get_data(as_text=True)[:300])
        return c

    def post(self, c, url, data=None, page=None, **kw):
        t = token(c.get(page or url).get_data(as_text=True)) if page != "" else ""
        return c.post(url, data={**(data or {}), "csrf_token": t}, **kw)

    def make_event(self, name="Sample Night", date="2026-11-29", slug=None, qty=(100, 20), max_order=6, fee_pct="0", fee_fixed="0"):
        c = self.login("admin@x.lk")
        slug = slug or re.sub(r"\W+", "-", name.lower()) + date
        r = self.post(c, "/admin/events/new", dict(name=name, slug=slug, event_date=date, event_time="18:30", currency="LKR", venue="Test Hall",
                      max_tickets_per_order=max_order, fee_percent=fee_pct, fee_fixed=fee_fixed, fee_label="Service fee", brand_primary="#047A4A",
                      brand_accent="#12A66A", brand_bg="#080A09", published="1", ticketing_enabled="1", info="Gates 17:30"), page="/admin/events/new")
        self.assertEqual(r.status_code, 302, r.get_data(as_text=True)[:600])
        eid = int(r.headers["Location"].rsplit("/", 1)[1])
        cats = []
        for nm, price, q in (("General", "3500", qty[0]), ("VIP", "8500", qty[1])):
            r = self.post(c, f"/admin/events/{eid}/categories/new", dict(name=nm, price=price, quantity_total=q, max_per_order=min(6, max_order), status="active", require_attendee="1"),
                          page=f"/admin/events/{eid}/categories/new")
            self.assertEqual(r.status_code, 302, r.get_data(as_text=True)[:600])
        cats = {r["name"]: r["id"] for r in self.db.all("SELECT * FROM ticket_categories WHERE event_id=?", (eid,))}
        return eid, slug, cats

    def buy(self, slug, cats, picks, email="buyer@example.com", names=None, consent=True):
        """Run select -> checkout through the real routes. Returns (client, response of the checkout POST)."""
        c = self.app.test_client()
        t = token(c.get(f"/tickets/{slug}").get_data(as_text=True))
        r = c.post(f"/tickets/{slug}/select", data={"csrf_token": t, **{f"qty_{cats[n]}": q for n, q in picks.items()}})
        if r.status_code != 302:
            return c, r
        page = c.get(f"/tickets/{slug}/checkout").get_data(as_text=True)
        t = token(page)
        form = {"csrf_token": t, "buyer_name": "Nimal Silva", "buyer_email": email, "buyer_email2": email, "buyer_phone": "+94 77 123 4567", "confirm": "1"}
        if consent:
            form["consent"] = "1"
        for n, q in picks.items():
            for i in range(q):
                form[f"att_{cats[n]}_{i}_name"] = (names or {}).get((n, i), f"Guest {n} {i + 1}")
        return c, c.post(f"/tickets/{slug}/checkout", data=form)

    def gateway_fields(self, resp):
        html = resp.get_data(as_text=True)
        return dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)">', html))

    def notify(self, gateway_ref, amount, currency="LKR", code=2, pid="P1", merchant="TESTMERCH", sig=None):
        c = self.app.test_client()
        body = {"merchant_id": merchant, "order_id": gateway_ref, "payment_id": pid, "payhere_amount": amount, "payhere_currency": currency,
                "status_code": str(code), "md5sig": sig or sign_notify(merchant, gateway_ref, amount, currency, code), "method": "VISA", "card_no": "************1234"}
        return c.post("/webhooks/payhere", data=body)

    def order_of(self, fields):
        ref = fields["order_id"]
        return self.db.one("SELECT o.* FROM orders o JOIN payments p ON p.order_id=o.id WHERE p.gateway_ref=?", (ref,))


class TestPurchaseFlow(Base):
    def test_full_flow_and_no_tickets_before_verified_payment(self):
        eid, slug, cats = self.make_event()
        c, r = self.buy(slug, cats, {"General": 2, "VIP": 1}, names={("General", 0): "Kasun Perera"})
        self.assertEqual(r.status_code, 200)
        f = self.gateway_fields(r)                                    # hosted-checkout form handed to PayHere
        self.assertEqual(f["amount"], "15500.00")                     # 2*3500 + 8500, computed on the server
        self.assertEqual(f["hash"], md5u("TESTMERCH" + f["order_id"] + "15500.00" + "LKR" + md5u(MS)))
        self.assertNotIn("card", " ".join(f.keys()))
        order = self.order_of(f)
        self.assertEqual(order["status"], "pending_payment")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM tickets WHERE order_id=?", (order["id"],)), 0)
        # browser coming back from the gateway is NOT proof of payment
        page = c.get(f"/orders/{order['public_id']}?t={order['access_token']}&from=gateway").get_data(as_text=True)
        self.assertIn("Waiting for payment confirmation", page)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM tickets WHERE order_id=?", (order["id"],)), 0)
        self.assertEqual(c.get(f"/orders/{order['public_id']}/tickets.zip").status_code, 404)
        # forged / unsigned notifications
        self.assertEqual(self.notify(f["order_id"], "15500.00", sig="0" * 32).status_code, 400)
        self.assertEqual(self.app.test_client().post("/webhooks/payhere", data={"order_id": f["order_id"], "status_code": "2"}).status_code, 400)
        self.assertEqual(self.notify(f["order_id"], "15500.00", merchant="OTHER").status_code, 400)
        # signed but wrong amount -> flagged, no tickets
        self.assertEqual(self.notify(f["order_id"], "100.00", pid="PX").data, b"amount_mismatch")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM tickets WHERE order_id=?", (order["id"],)), 0)
        # genuine signed payment
        r = self.notify(f["order_id"], "15500.00", pid="P-OK")
        self.assertEqual((r.status_code, r.data), (200, b"paid"))
        nums = [t["ticket_number"] for t in self.db.all("SELECT * FROM tickets WHERE order_id=? ORDER BY id", (order["id"],))]
        self.assertEqual(nums, ["EM-SA-261129-0001", "EM-SA-261129-0002", "EM-SA-261129-0003"])
        # replay does nothing
        self.assertEqual(self.notify(f["order_id"], "15500.00", pid="P-OK").data, b"duplicate")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM tickets WHERE order_id=?", (order["id"],)), 3)
        o = self.db.one("SELECT * FROM orders WHERE id=?", (order["id"],)); self.assertEqual(o["status"], "paid")
        # email queued (SMTP not configured => stays pending, never 'sent')
        m = self.db.one("SELECT * FROM email_outbox WHERE order_id=?", (order["id"],))
        self.assertEqual(m["status"], "pending"); self.assertIn("EM-SA-261129-0001", m["body_text"]); self.assertIn(order["access_token"], m["body_text"])
        # confirmation page, individual PDFs and ZIP
        page = c.get(f"/orders/{order['public_id']}").get_data(as_text=True)
        self.assertIn("You’re going to", page); self.assertIn("Kasun Perera", page)
        pdf = c.get(f"/orders/{order['public_id']}/tickets/{nums[0]}.pdf")
        self.assertEqual((pdf.status_code, pdf.mimetype), (200, "application/pdf"))
        from pypdf import PdfReader
        text = PdfReader(io.BytesIO(pdf.data)).pages[0].extract_text()
        for s in ("Sample Night", nums[0], "Kasun Perera", "GENERAL", "Test Hall", "18:30", "SCAN AT ENTRY"):
            self.assertIn(s, text)
        z = zipfile.ZipFile(io.BytesIO(c.get(f"/orders/{order['public_id']}/tickets.zip").data))
        self.assertEqual(sorted(z.namelist()), [f"{n}.pdf" for n in nums])
        # strangers cannot fetch it; lookup works with number + email only
        other = self.app.test_client()
        self.assertEqual(other.get(f"/orders/{order['public_id']}").status_code, 404)
        self.assertEqual(other.get(f"/orders/{order['public_id']}?t=wrong").status_code, 404)
        t = token(other.get("/orders/lookup").get_data(as_text=True))
        self.assertEqual(other.post("/orders/lookup", data={"csrf_token": t, "order_id": order["public_id"], "email": "nobody@x.com"}).status_code, 404)
        self.assertEqual(other.post("/orders/lookup", data={"csrf_token": t, "order_id": order["public_id"], "email": "BUYER@example.com"}).status_code, 302)
        # each ticket has a distinct token; QR payload holds no personal data
        toks = [r["qr_token"] for r in self.db.all("SELECT qr_token FROM tickets WHERE order_id=?", (order["id"],))]
        self.assertEqual(len(set(toks)), 3)
        landing = self.app.test_client().get(f"/v/{toks[0]}").get_data(as_text=True)
        self.assertIn("Genuine ticket", landing); self.assertNotIn("Kasun", landing); self.assertNotIn("buyer@example.com", landing)
        self.assertIn("Invalid ticket", self.app.test_client().get("/v/not-a-real-token.abcd1234").get_data(as_text=True))
        # audit trail
        acts = {r["action"] for r in self.db.all("SELECT action FROM audit_log WHERE entity_id=?", (order["public_id"],))}
        self.assertTrue({"order.created", "payment.verified", "tickets.issued", "payment.amount_mismatch"} <= acts)

    def test_failed_then_retry_then_paid(self):
        eid, slug, cats = self.make_event("Beta Fest", "2026-12-12")
        c, r = self.buy(slug, cats, {"General": 1})
        f = self.gateway_fields(r); order = self.order_of(f)
        self.assertEqual(self.notify(f["order_id"], "3500.00", code=-2, pid="F1").data, b"failed")
        o = self.db.one("SELECT * FROM orders WHERE id=?", (order["id"],)); self.assertEqual(o["status"], "failed")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM tickets WHERE order_id=?", (order["id"],)), 0)
        page = c.get(f"/orders/{order['public_id']}?t={order['access_token']}").get_data(as_text=True)
        self.assertIn("No payment was taken", page)
        r = c.post(f"/orders/{order['public_id']}/pay", data={"csrf_token": token(page)})
        f2 = self.gateway_fields(r); self.assertNotEqual(f2["order_id"], f["order_id"])
        self.assertEqual(self.notify(f2["order_id"], "3500.00", pid="F2").data, b"paid")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM tickets WHERE order_id=?", (order["id"],)), 1)

    def test_cancelled_and_pending_status(self):
        eid, slug, cats = self.make_event("Gamma Gig", "2026-12-13")
        c, r = self.buy(slug, cats, {"VIP": 1}); f = self.gateway_fields(r); order = self.order_of(f)
        self.assertEqual(self.notify(f["order_id"], "8500.00", code=0, pid="W1").data, b"pending")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM tickets WHERE order_id=?", (order["id"],)), 0)
        self.assertEqual(self.notify(f["order_id"], "8500.00", code=-1, pid="W2").data, b"cancelled")
        self.assertEqual(self.db.one("SELECT status FROM orders WHERE id=?", (order["id"],))["status"], "cancelled")

    def test_late_payment_after_stock_gone_is_not_fulfilled(self):
        eid, slug, cats = self.make_event("Delta Do", "2026-12-14", qty=(2, 1))
        c, r = self.buy(slug, cats, {"General": 2}); f = self.gateway_fields(r); a = self.order_of(f)
        self.db.execute("UPDATE orders SET reserved_until='2000-01-01T00:00:00Z' WHERE id=?", (a["id"],))      # reservation lapsed
        c2, r2 = self.buy(slug, cats, {"General": 2}, email="two@example.com"); f2 = self.gateway_fields(r2)  # someone else takes the seats
        self.assertEqual(self.notify(f2["order_id"], "7000.00", pid="B1").data, b"paid")
        self.assertEqual(self.notify(f["order_id"], "7000.00", pid="A1").data, b"paid_unfulfilled")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM tickets WHERE order_id=?", (a["id"],)), 0)
        self.assertEqual(self.db.one("SELECT status FROM orders WHERE id=?", (a["id"],))["status"], "paid_unfulfilled")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM tickets WHERE event_id=?", (eid,)), 2)             # never oversold

    def test_availability_limits_and_server_side_pricing(self):
        eid, slug, cats = self.make_event("Echo Expo", "2026-12-15", qty=(3, 1), max_order=4, fee_pct="2.5", fee_fixed="100")
        c, r = self.buy(slug, cats, {"General": 5}); self.assertEqual(r.status_code, 422)           # > max per category/order
        c, r = self.buy(slug, cats, {"General": 2})
        f = self.gateway_fields(r); self.assertEqual(f["amount"], "7275.00")                          # 7000 + 2.5% (175) + 100
        c, r = self.buy(slug, cats, {"General": 2}, email="x@y.com")                                  # only 1 left, 2 held
        self.assertEqual(r.status_code, 422); self.assertIn("left", r.get_data(as_text=True))
        # tamper: client claims a price - the server ignores it
        c2 = self.app.test_client(); t = token(c2.get(f"/tickets/{slug}").get_data(as_text=True))
        c2.post(f"/tickets/{slug}/select", data={"csrf_token": t, f"qty_{cats['VIP']}": 1, "price": "1", f"price_{cats['VIP']}": "1"})
        q = selection.build_quote(self.db, self.db.one("SELECT * FROM events WHERE id=?", (eid,)), {cats["VIP"]: 1})
        self.assertEqual(q.subtotal_minor, 850000)
        # another event's category cannot be smuggled in
        eid2, slug2, cats2 = self.make_event("Foxtrot Fair", "2026-12-16")
        with self.assertRaises(selection.SelectionError):
            selection.build_quote(self.db, self.db.one("SELECT * FROM events WHERE id=?", (eid,)), {cats2["General"]: 1})
        # paused / sold out / closed windows
        admin = self.login("admin@x.lk")
        self.post(admin, f"/admin/events/{eid}/categories/{cats['VIP']}/status", {"status": "paused"}, page=f"/admin/events/{eid}")
        with self.assertRaises(selection.SelectionError):
            selection.build_quote(self.db, self.db.one("SELECT * FROM events WHERE id=?", (eid,)), {cats["VIP"]: 1})
        self.db.execute("UPDATE ticket_categories SET status='active', sales_end='2000-01-01T00:00:00Z' WHERE id=?", (cats["VIP"],))
        with self.assertRaises(selection.SelectionError):
            selection.build_quote(self.db, self.db.one("SELECT * FROM events WHERE id=?", (eid,)), {cats["VIP"]: 1})

    def test_idempotent_order_creation(self):
        eid, slug, cats = self.make_event("Hotel Hall", "2026-12-17")
        ev = self.db.one("SELECT * FROM events WHERE id=?", (eid,))
        q = selection.build_quote(self.db, ev, {cats["General"]: 1})
        buyer = {"name": "A", "email": "a@b.co", "phone": "0771234567"}
        o1, c1 = orders_mod.create_order(self.db, self.cfg, ev, q, buyer, {}, "same-key", "1.1.1.1")
        o2, c2 = orders_mod.create_order(self.db, self.cfg, ev, q, buyer, {}, "same-key", "1.1.1.1")
        self.assertEqual((c1, c2, o1["id"]), (True, False, o2["id"]))

    def test_ticket_code_collision_rejected(self):
        self.make_event("Sierra Show", "2026-12-18")
        c = self.login("admin@x.lk")
        r = self.post(c, "/admin/events/new", dict(name="Silver Soiree", slug="silver-soiree", event_date="2026-12-18", event_time="19:00", currency="LKR", venue="V",
                      max_tickets_per_order=4, fee_percent="0", fee_fixed="0", brand_primary="#047A4A", brand_accent="#12A66A", brand_bg="#080A09"), page="/admin/events/new")
        self.assertEqual(r.status_code, 422); self.assertIn("already uses ticket code SI", r.get_data(as_text=True))


class TestConcurrency(Base):
    def test_unique_sequences_under_parallel_allocation(self):
        eid, slug, cats = self.make_event("Tango Tour", "2026-12-19")
        ev = self.db.one("SELECT * FROM events WHERE id=?", (eid,))
        got, errs = [], []
        def work():
            d = DB(self.cfg.db_path)
            try:
                for _ in range(10):
                    with d.tx():
                        got.append(numbering.allocate(d, ev)[0])
            except Exception as e:
                errs.append(e)
            finally:
                d.close()
        th = [threading.Thread(target=work) for _ in range(8)]
        [t.start() for t in th]; [t.join() for t in th]
        self.assertFalse(errs, errs); self.assertEqual(len(got), 80); self.assertEqual(len(set(got)), 80)
        self.assertEqual(sorted(got)[0], "EM-TA-261219-0001"); self.assertEqual(sorted(got)[-1], "EM-TA-261219-0080")

    def test_double_scan_admits_exactly_once(self):
        eid, slug, cats = self.make_event("Uniform Unplugged", "2026-12-20")
        c, r = self.buy(slug, cats, {"General": 1}); f = self.gateway_fields(r); self.notify(f["order_id"], "3500.00", pid="U1")
        t = self.db.one("SELECT * FROM tickets WHERE event_id=?", (eid,))
        user = self.db.one("SELECT * FROM users WHERE email='gate@x.lk'")
        out = []
        def scan():
            d = DB(self.cfg.db_path)
            try:
                out.append(verification.redeem(d, self.cfg, qrcodes.token_url(self.cfg.base_url, t["qr_token"]), user, "G1")["result"])
            finally:
                d.close()
        th = [threading.Thread(target=scan) for _ in range(6)]
        [x.start() for x in th]; [x.join() for x in th]
        self.assertEqual(sorted(out), ["admitted"] + ["already_used"] * 5)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM ticket_scans WHERE ticket_id=?", (t["id"],)), 6)
        self.assertEqual(verification.redeem(self.db, self.cfg, "garbage", user)["result"], "invalid")
        self.assertEqual(verification.redeem(self.db, self.cfg, t["ticket_number"], user)["result"], "already_used")


class TestAdminSecurity(Base):
    def test_access_control_and_csrf(self):
        anon = self.app.test_client()
        for u in ("/admin/", "/admin/orders", "/admin/tickets", "/admin/export/orders.csv", "/admin/users", "/admin/scan"):
            r = anon.get(u); self.assertEqual(r.status_code, 302); self.assertIn("/admin/login", r.headers["Location"])
        gate = self.login("gate@x.lk")
        self.assertEqual(gate.get("/admin/scan").status_code, 200)
        for u in ("/admin/orders", "/admin/tickets", "/admin/events", "/admin/users", "/admin/audit", "/admin/export/tickets.csv"):
            self.assertEqual(gate.get(u).status_code, 403, u)
        fin = self.login("fin@x.lk")
        self.assertEqual(fin.get("/admin/orders").status_code, 200); self.assertEqual(fin.get("/admin/export/orders.csv").status_code, 200)
        self.assertEqual(fin.get("/admin/events/new").status_code, 403); self.assertEqual(fin.get("/admin/users").status_code, 403)
        self.assertEqual(fin.get("/admin/scan").status_code, 403)
        adm = self.login("admin@x.lk"); self.assertEqual(adm.get("/admin/users").status_code, 200)   # Stage 10: administrators manage event staff
        sup = self.login("super@x.lk"); self.assertEqual(sup.get("/admin/users").status_code, 200)
        self.assertEqual(adm.post("/admin/events/new", data={"name": "x"}).status_code, 400)               # no CSRF token
        self.assertEqual(self.app.test_client().post("/orders/lookup", data={"order_id": "x", "email": "y"}).status_code, 400)

    def test_login_rate_limit_and_lockout(self):
        c = self.app.test_client(); t = token(c.get("/admin/login").get_data(as_text=True))
        codes = [c.post("/admin/login", data={"email": "fin@x.lk", "password": "nope", "csrf_token": t}).status_code for _ in range(7)]
        self.assertEqual(codes[:5], [401] * 5)
        r = c.post("/admin/login", data={"email": "fin@x.lk", "password": "Passw0rd-long-1", "csrf_token": t})
        self.assertEqual(r.status_code, 401)                                                                 # locked even with right password
        self.db.execute("UPDATE users SET locked_until=NULL, failed_logins=0 WHERE email='fin@x.lk'")
        security.limiter.reset()

    def test_scanner_endpoint_and_csv_injection(self):
        eid, slug, cats = self.make_event("Victor Vibes", "2026-12-21")
        c, r = self.buy(slug, cats, {"General": 1}, names={("General", 0): "=HYPERLINK(\"http://evil\")"})
        f = self.gateway_fields(r); self.notify(f["order_id"], "3500.00", pid="V1")
        t = self.db.one("SELECT * FROM tickets WHERE event_id=?", (eid,))
        gate = self.login("gate@x.lk")
        tok = token(gate.get("/admin/scan").get_data(as_text=True))
        r = gate.post("/admin/scan/verify", data={"code": t["ticket_number"], "mode": "admit"}, headers={"X-CSRF-Token": tok}); self.assertEqual(r.json["result"], "admitted")
        r = gate.post("/admin/scan/verify", data={"code": t["ticket_number"], "mode": "admit"}, headers={"X-CSRF-Token": tok}); self.assertEqual(r.json["result"], "already_used")
        fin = self.login("fin@x.lk")
        csv_text = fin.get(f"/admin/export/tickets.csv?event={eid}").get_data(as_text=True)
        self.assertIn("'=HYPERLINK", csv_text); self.assertNotIn(",=HYPERLINK", csv_text)
        found = fin.get(f"/admin/tickets?q={t['ticket_number']}").get_data(as_text=True); self.assertIn(t["ticket_number"], found)
        found = fin.get(f"/admin/orders?q={t['ticket_number']}").get_data(as_text=True); self.assertIn("EMO-", found)

    def test_void_blocks_entry_and_audit_is_append_only(self):
        eid, slug, cats = self.make_event("Whisky Walk", "2026-12-22")
        c, r = self.buy(slug, cats, {"General": 1}); f = self.gateway_fields(r); self.notify(f["order_id"], "3500.00", pid="W9")
        t = self.db.one("SELECT * FROM tickets WHERE event_id=?", (eid,))
        adm = self.login("admin@x.lk")
        self.post(adm, f"/admin/tickets/{t['id']}/void", {"reason": "duplicate purchase"}, page=f"/admin/tickets/{t['id']}")
        self.assertEqual(self.db.one("SELECT status FROM tickets WHERE id=?", (t["id"],))["status"], "void")
        user = self.db.one("SELECT * FROM users WHERE email='gate@x.lk'")
        self.assertEqual(verification.redeem(self.db, self.cfg, t["ticket_number"], user)["result"], "void")
        self.assertEqual(c.get(f"/orders/{self.db.one('SELECT public_id FROM orders WHERE id=?', (t['order_id'],))['public_id']}/tickets/{t['ticket_number']}.pdf").status_code, 404)
        import sqlite3
        with self.assertRaises(sqlite3.DatabaseError): self.db.execute("UPDATE audit_log SET action='x'")
        with self.assertRaises(sqlite3.DatabaseError): self.db.execute("DELETE FROM audit_log")

    def test_poster_upload_validation_and_ticket_uses_it(self):
        from PIL import Image
        eid, slug, cats = self.make_event("Xray Xmas", "2026-12-23")
        adm = self.login("admin@x.lk"); tok = token(adm.get(f"/admin/events/{eid}").get_data(as_text=True))
        r = adm.post(f"/admin/events/{eid}/poster", data={"csrf_token": tok, "poster": (io.BytesIO(b"<?php evil ?>"), "x.jpg")}, content_type="multipart/form-data")
        self.assertIsNone(self.db.one("SELECT poster_path FROM events WHERE id=?", (eid,))["poster_path"])
        buf = io.BytesIO(); Image.new("RGB", (800, 1200), (200, 30, 90)).save(buf, "PNG"); buf.seek(0)
        adm.post(f"/admin/events/{eid}/poster", data={"csrf_token": tok, "poster": (buf, "p.png")}, content_type="multipart/form-data")
        pp = self.db.one("SELECT poster_path FROM events WHERE id=?", (eid,))["poster_path"]; self.assertTrue(pp.endswith(".jpg"))
        self.assertEqual(self.app.test_client().get(f"/media/posters/{pp}").status_code, 200)
        self.assertEqual(self.app.test_client().get("/media/posters/..%2F..%2Fsecret.key").status_code, 404)


class TestStage08(Base):
    _n = 0

    def _paid(self):
        TestStage08._n += 1
        eid, slug, cats = self.make_event(name="Resp Night", date=f"2026-12-{10 + TestStage08._n:02d}")
        c, r = self.buy(slug, cats, {"General": 2})
        f = self.gateway_fields(r)
        self.assertEqual(self.notify(f["order_id"], "7000.00", pid=f"P-R8-{TestStage08._n}").data, b"paid")
        o = self.order_of(f)
        nums = [t["ticket_number"] for t in self.db.all("SELECT * FROM tickets WHERE order_id=? ORDER BY id", (o["id"],))]
        return c, o, nums

    def test_on_screen_qr_ticket(self):
        c, o, nums = self._paid()
        r = c.get(f"/orders/{o['public_id']}/qr/{nums[0]}?t={o['access_token']}")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("<svg", html); self.assertIn(nums[0], html); self.assertIn("viewport", html)
        self.assertNotIn("buyer@example.com", html)
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        # strangers / wrong token / unknown ticket / unpaid order get nothing
        self.assertEqual(self.app.test_client().get(f"/orders/{o['public_id']}/qr/{nums[0]}").status_code, 404)
        self.assertEqual(self.app.test_client().get(f"/orders/{o['public_id']}/qr/{nums[0]}?t=bad").status_code, 404)
        self.assertEqual(c.get(f"/orders/{o['public_id']}/qr/EM-XX-000000-0001?t={o['access_token']}").status_code, 404)

    def test_confirmation_page_has_mobile_actions(self):
        c, o, nums = self._paid()
        page = c.get(f"/orders/{o['public_id']}").get_data(as_text=True)
        self.assertIn("Show QR", page); self.assertIn("Download PDF", page); self.assertIn("(ZIP)", page)

    def test_asset_delivery_headers(self):
        c = self.app.test_client()
        r = c.get("/assets/css/site.min.css", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(r.status_code, 200)
        r2 = c.get("/assets/css/site.min.css?v=abc", headers={"Accept-Encoding": "gzip"})
        self.assertIn("immutable", r2.headers.get("Cache-Control", ""))
        self.assertEqual(r2.headers.get("Content-Encoding"), "gzip")
        self.assertEqual(c.get("/tickets").headers["Cache-Control"], "no-store")


class TestStage09SEO(Base):
    _n = 0

    def _event(self, name, date, venue="Test Hall", desc="", noindex=False, published=True):
        c = self.login("admin@x.lk")
        TestStage09SEO._n += 1
        slug = f"seo-{TestStage09SEO._n}-" + re.sub(r"\W+", "-", name.lower())
        form = dict(name=name, slug=slug, event_date=date, event_time="19:00", currency="LKR", venue=venue, venue_address="12 Galle Road, Colombo",
                    max_tickets_per_order=6, fee_percent="0", fee_fixed="0", fee_label="Fee", brand_primary="#047A4A", brand_accent="#12A66A",
                    brand_bg="#080A09", ticketing_enabled="1", info="", description=desc, ticket_prefix=chr(65 + TestStage09SEO._n) + "Z")
        if published: form["published"] = "1"
        if noindex: form["seo_noindex"] = "1"
        r = self.post(c, "/admin/events/new", form, page="/admin/events/new")
        self.assertEqual(r.status_code, 302, r.get_data(as_text=True)[:400])
        eid = int(r.headers["Location"].rsplit("/", 1)[1])
        self.post(c, f"/admin/events/{eid}/categories/new", dict(name="General", price="3500", quantity_total=50, max_per_order=6, status="active",
                  require_attendee="1"), page=f"/admin/events/{eid}/categories/new")
        return slug

    @staticmethod
    def ldjson(html):
        return [json.loads(x) for x in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)]

    def test_marketing_pages_have_unique_seo(self):
        c = self.app.test_client()
        seen = set()
        for path in ("/", "/about", "/events", "/services", "/contact"):
            r = c.get(path); h = r.get_data(as_text=True)
            self.assertEqual(r.status_code, 200); self.assertNotIn("Set-Cookie", r.headers)
            title = re.search(r"<title>(.*?)</title>", h).group(1); desc = re.search(r'name="description" content="([^"]+)', h).group(1)
            self.assertNotIn(title, seen); seen.add(title); self.assertLessEqual(len(desc), 175)
            self.assertIn(f'<link rel="canonical" href="http://localhost:5000{path}">', h)
            self.assertIn('property="og:image" content="http://localhost:5000/assets/img/og-default.jpg"', h)
            self.assertEqual(len(re.findall(r"<h1[ >]", h)), 1, path)
            self.assertEqual(len(re.findall(r'<section\b[^>]*\bhidden\b[^>]*data-view="home"', h)), 0 if path == "/" else 8)  # hero + 7 homepage sections (incl. numbers, categories, ticket feature)
            self.assertNotRegex(h, r'href="#(?!main|i-)')
        self.assertEqual(c.get("/index.html").status_code, 301)
        self.assertEqual(c.get("/about/").status_code, 301)
        self.assertEqual(c.get("/events.html").headers["X-Robots-Tag"], "noindex, nofollow")
        h = c.get("/").get_data(as_text=True)
        types = {o["@type"] for o in self.ldjson(h)}
        self.assertEqual(types, {"Organization", "WebSite"})
        self.assertIn("BreadcrumbList", {o["@type"] for o in self.ldjson(c.get("/about").get_data(as_text=True))})

    def test_robots_and_sitemap(self):
        c = self.app.test_client()
        rb = c.get("/robots.txt"); self.assertEqual(rb.mimetype, "text/plain")
        txt = rb.get_data(as_text=True)
        for d in ("Disallow: /admin", "Disallow: /orders", "Disallow: /v/", "Disallow: /webhooks/", "Sitemap: http://localhost:5000/sitemap.xml"): self.assertIn(d, txt)
        pub = self._event("Sitemap Show", "2027-04-04"); hid = self._event("Sitemap Hidden", "2027-04-05", noindex=True); dra = self._event("Sitemap Draft", "2027-04-06", published=False)
        sm = c.get("/sitemap.xml"); self.assertEqual(sm.mimetype, "application/xml"); x = sm.get_data(as_text=True)
        import xml.dom.minidom; xml.dom.minidom.parseString(x)
        self.assertIn(f"/tickets/{pub}</loc>", x); self.assertNotIn(hid, x); self.assertNotIn(dra, x)
        for p in ("/about</loc>", "/tickets</loc>", "/contact</loc>"): self.assertIn(p, x)
        for private in ("/admin", "/orders", "/webhooks", "/v/"): self.assertNotIn(private, x)

    def test_event_page_metadata_and_event_schema_from_database(self):
        slug = self._event("Schema Night", "2027-05-05", desc="An evening of live music at the harbour.")
        c = self.app.test_client(); h = c.get(f"/tickets/{slug}").get_data(as_text=True)
        self.assertIn("<title>Schema Night Tickets — ", h); self.assertIn('content="An evening of live music at the harbour."', h)
        self.assertIn(f'<link rel="canonical" href="http://localhost:5000/tickets/{slug}">', h)
        self.assertIn('content="index,follow,max-image-preview:large"', h)
        ld = {o["@type"]: o for o in self.ldjson(h)}
        ev = ld["Event"]
        self.assertEqual((ev["name"], ev["startDate"]), ("Schema Night", "2027-05-05T19:00:00+05:30"))
        self.assertEqual(ev["location"], {"@type": "Place", "name": "Test Hall", "address": "12 Galle Road, Colombo"})
        self.assertEqual(ev["organizer"]["name"], "Event Ministry")
        o = ev["offers"][0]; self.assertEqual((o["price"], o["priceCurrency"], o["availability"]), ("3500.00", "LKR", "https://schema.org/InStock"))
        self.assertEqual([i["name"] for i in ld["BreadcrumbList"]["itemListElement"]], ["Home", "Tickets", "Schema Night"])
        self.assertEqual(self.db.scalar("SELECT price_minor FROM ticket_categories WHERE name='General' AND event_id=(SELECT id FROM events WHERE slug=?)", (slug,)), 350000)

    def test_past_tba_hidden_and_draft_events(self):
        c = self.app.test_client()
        past = self._event("Old Gala", "2024-01-01"); h = c.get(f"/tickets/{past}").get_data(as_text=True)
        ev = [o for o in self.ldjson(h) if o["@type"] == "Event"][0]; self.assertNotIn("offers", ev)       # nothing to buy for a past event
        tba = self._event("Mystery Show", "2027-09-09", venue="Venue to be announced"); h = c.get(f"/tickets/{tba}").get_data(as_text=True)
        self.assertNotIn("Event", {o["@type"] for o in self.ldjson(h)})                                 # no invented location
        self.assertIn("index,follow", h)
        hid = self._event("Quiet Show", "2027-09-10", noindex=True); h = c.get(f"/tickets/{hid}").get_data(as_text=True)
        self.assertIn('name="robots" content="noindex,follow"', h); self.assertNotIn("canonical", h); self.assertEqual(self.ldjson(h), [])
        dra = self._event("Draft Show", "2027-09-11", published=False); self.assertEqual(c.get(f"/tickets/{dra}").status_code, 404)
        lst = c.get("/tickets").get_data(as_text=True); self.assertIn("ItemList", lst); self.assertNotIn(hid, lst.split("</head>")[0])

    def test_private_pages_are_not_indexable(self):
        c = self.app.test_client(); eid, slug, cats = self.make_event(name="Private Test", date="2027-10-10")
        for path in ("/admin/login", "/orders/lookup", "/v/anything", f"/tickets/{slug}/checkout", "/orders/EMO-XXXX"):
            r = c.get(path); self.assertIn("noindex", r.headers.get("X-Robots-Tag", ""), path)
        self.assertIn('name="robots" content="noindex"', c.get("/orders/lookup").get_data(as_text=True))
        self.assertNotIn("X-Robots-Tag", c.get("/tickets").headers); self.assertNotIn("X-Robots-Tag", c.get(f"/tickets/{slug}").headers)

    def test_verification_tags_only_when_configured(self):
        self.assertNotIn("google-site-verification", self.app.test_client().get("/").get_data(as_text=True))
        old = (self.cfg.google_verification, self.cfg.bing_verification)
        self.cfg.google_verification, self.cfg.bing_verification = "g-abc", "b-def"
        try:
            h = self.app.test_client().get("/").get_data(as_text=True)
            self.assertIn('name="google-site-verification" content="g-abc"', h); self.assertIn('name="msvalidate.01" content="b-def"', h)
        finally:
            self.cfg.google_verification, self.cfg.bing_verification = old

    def test_photo_slots_degrade_and_upgrade(self):
        folder = ROOT / "assets/img/photos"
        h = self.app.test_client().get("/about").get_data(as_text=True)
        self.assertNotIn("photos/about.jpg", h); self.assertIn("is-empty", h)                           # no 404-ing <img> for a missing photo
        from PIL import Image
        Image.new("RGB", (2000, 1600), (30, 120, 90)).save(folder / "about.jpg")
        try:
            import subprocess; subprocess.run([sys.executable, str(ROOT / "tools/optimize_images.py")], check=True, capture_output=True)
            h = self.app.test_client().get("/about").get_data(as_text=True)
            self.assertIn('<source type="image/webp" srcset="/assets/img/photos/about-480.webp 480w', h)
        finally:
            for f in folder.glob("about*"): f.unlink()


class TestGatewaySignatures(unittest.TestCase):
    def test_stripe_webhook_signature(self):
        class C: stripe_webhook_secret = "whsec_test"; stripe_secret_key = "sk_test"
        g = Stripe()
        body = json.dumps({"id": "evt_1", "type": "checkout.session.completed", "data": {"object": {"id": "cs_1", "client_reference_id": "EMO-AAA-1", "payment_status": "paid", "amount_total": 350000, "currency": "lkr"}}}).encode()
        ts = str(int(time.time()))
        sig = hmac.new(b"whsec_test", ts.encode() + b"." + body, hashlib.sha256).hexdigest()
        ev = g.parse_webhook(C, {"Stripe-Signature": f"t={ts},v1={sig}"}, body)
        self.assertTrue(ev.signature_valid); self.assertEqual((ev.status, ev.amount_minor, ev.currency, ev.gateway_ref), ("paid", 350000, "LKR", "EMO-AAA-1"))
        self.assertFalse(g.parse_webhook(C, {"Stripe-Signature": f"t={ts},v1={'0' * 64}"}, body).signature_valid)
        self.assertFalse(g.parse_webhook(C, {"Stripe-Signature": f"t={ts},v1={sig}"}, body + b" ").signature_valid)
        old = str(int(time.time()) - 4000); sig2 = hmac.new(b"whsec_test", old.encode() + b"." + body, hashlib.sha256).hexdigest()
        self.assertFalse(g.parse_webhook(C, {"Stripe-Signature": f"t={old},v1={sig2}"}, body).signature_valid)
        self.assertFalse(g.parse_webhook(C, {}, body).signature_valid)

    def test_qr_token_integrity(self):
        t = qrcodes.new_token("k"); self.assertTrue(qrcodes.token_well_formed("k", t)); self.assertFalse(qrcodes.token_well_formed("other", t))
        self.assertFalse(qrcodes.token_well_formed("k", t[:-1] + ("0" if t[-1] != "0" else "1")))
        self.assertEqual(qrcodes.extract_token("http://x/v/" + t + "?a=1"), t)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
