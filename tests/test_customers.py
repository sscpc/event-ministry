"""Visitor accounts: sign up, sign in, verification, reset, order linking, checkout pre-fill."""
import re, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ticketing import Base, token  # noqa: E402
from server.db import DB, utcnow  # noqa: E402
from server.modules import customers  # noqa: E402

PW = "Sturdy-Pass-Word-9"


class TestCustomers(Base):
    def setUp(self):
        super().setUp()
        self.db.execute("DELETE FROM customers WHERE email LIKE 'cust%@x.lk'")
        self.db.execute("DELETE FROM email_outbox WHERE to_email LIKE 'cust%@x.lk'")

    def signup(self, email="cust1@x.lk", pw=PW, confirm=None, agree="1", nxt=""):
        c = self.app.test_client()
        t = token(c.get("/account/signup").get_data(as_text=True))
        d = {"csrf_token": t, "name": "Cust One", "email": email, "phone": "+94 77 123 4567", "password": pw, "confirm": pw if confirm is None else confirm, "next": nxt}
        if agree: d["agree"] = agree
        return c, c.post("/account/signup", data=d)

    def cust_login(self, c, email="cust1@x.lk", pw=PW, remember=""):
        t = token(c.get("/account/login").get_data(as_text=True))
        return c.post("/account/login", data={"csrf_token": t, "email": email, "password": pw, "remember": remember})

    def test_pages_render_both_faces(self):
        h = self.app.test_client().get("/account/login").get_data(as_text=True)
        self.assertIn("Welcome", h); self.assertIn("Create", h)

    def test_signup_logs_in_and_queues_verification(self):
        c, r = self.signup()
        self.assertEqual(r.status_code, 302)
        self.assertIn("Cust One", c.get("/account").get_data(as_text=True))
        row = self.db.one("SELECT * FROM email_outbox WHERE to_email='cust1@x.lk'")
        self.assertIn("/account/verify/", row["body_text"])

    def test_signup_validation(self):
        self.assertEqual(self.signup(pw="Short1a")[1].status_code, 422)          # 7 characters
        self.assertEqual(self.signup(email="cust2@x.lk", pw="Ab1cdefg")[1].status_code, 302)   # exactly 8 is accepted
        self.assertEqual(self.signup(confirm="Different-Pass-9x")[1].status_code, 422)
        self.assertEqual(self.signup(agree="")[1].status_code, 422)
        self.assertIsNone(customers.by_email(self.db, "cust1@x.lk"))
        self.signup()
        self.assertEqual(self.signup()[1].status_code, 422)            # duplicate

    def test_login_logout_and_generic_errors(self):
        self.signup()
        c = self.app.test_client()
        bad = self.cust_login(c, pw="Wrong-Pass-123x"); unknown = self.cust_login(c, email="cust9@x.lk")
        self.assertEqual((bad.status_code, unknown.status_code), (401, 401))
        self.assertEqual(re.findall(r"Incorrect email or password\.", bad.get_data(as_text=True)), re.findall(r"Incorrect email or password\.", unknown.get_data(as_text=True)))
        self.assertEqual(self.cust_login(c).status_code, 302)
        self.assertEqual(c.get("/account").status_code, 200)
        t = token(c.get("/account").get_data(as_text=True))
        c.post("/account/logout", data={"csrf_token": t})
        self.assertEqual(c.get("/account").status_code, 302)

    def test_animated_page_gets_json(self):
        H = {"X-Requested-With": "fetch"}
        c = self.app.test_client(); t = token(c.get("/account/signup").get_data(as_text=True))
        d = {"csrf_token": t, "name": "Maya Perera", "email": "cust3@x.lk", "phone": "0771234567", "password": PW, "confirm": PW, "agree": "1", "next": "https://evil.example"}
        r = c.post("/account/signup", data=d, headers=H)
        self.assertEqual((r.status_code, r.get_json()), (200, {"ok": True, "step": "verify", "name": "Maya Perera", "email": "cust3@x.lk", "next": "/account"}))   # off-site next ignored; new accounts land on the code page
        r = c.post("/account/signup", data=d, headers=H)                                                        # duplicate
        self.assertEqual((r.status_code, r.get_json()["ok"]), (422, False))
        c2 = self.app.test_client(); t = token(c2.get("/account/login").get_data(as_text=True))
        bad = c2.post("/account/login", data={"csrf_token": t, "email": "cust3@x.lk", "password": "Nope-Nope-1"}, headers=H)
        self.assertEqual((bad.status_code, bad.get_json()["error"]), (401, "Incorrect email or password."))
        ok = c2.post("/account/login", data={"csrf_token": t, "email": "cust3@x.lk", "phone": "0771234567", "password": PW, "next": "/tickets"}, headers=H)
        self.assertEqual(ok.get_json(), {"ok": True, "name": "Maya Perera", "next": "/tickets"})

    def test_lockout_after_five_failures(self):
        self.signup()
        c = self.app.test_client()
        for _ in range(5): self.cust_login(c, pw="Wrong-Pass-123x")
        self.assertEqual(self.cust_login(c).status_code, 401)               # right password, still locked

    def test_next_is_same_site_only(self):
        self.signup()
        for evil in ("https://evil.example", "//evil.example", "/\\evil.example"):
            c = self.app.test_client(); t = token(c.get("/account/login").get_data(as_text=True))
            r = c.post("/account/login", data={"csrf_token": t, "email": "cust1@x.lk", "password": PW, "next": evil})
            self.assertEqual(r.headers["Location"], "/account", evil)
        c = self.app.test_client(); t = token(c.get("/account/login").get_data(as_text=True))
        r = c.post("/account/login", data={"csrf_token": t, "email": "cust1@x.lk", "password": PW, "next": "/tickets"})
        self.assertEqual(r.headers["Location"], "/tickets")

    def test_customer_cannot_reach_admin(self):
        c, _ = self.signup()
        self.assertIn(c.get("/admin/").status_code, (302, 401, 403))
        self.assertNotIn("Dashboard", c.get("/admin/", follow_redirects=True).get_data(as_text=True)[:3000])

    def _otp(self, email="cust1@x.lk"):
        row = self.db.one("SELECT body_text FROM email_outbox WHERE to_email=? ORDER BY id DESC", (email,))
        return re.search(r"\n\s+(\d{4})\n", row["body_text"]).group(1)

    def test_email_code_verifies_the_account(self):
        c, _ = self.signup()
        self.assertIn("4-digit", c.get("/account/verify-email").get_data(as_text=True))
        code = self._otp()
        t = token(c.get("/account/verify-email").get_data(as_text=True))
        r = c.post("/account/verify-email", data={"csrf_token": t, "code": code})
        self.assertEqual(r.status_code, 302)
        self.assertIsNotNone(self.db.one("SELECT email_verified_at FROM customers WHERE email='cust1@x.lk'")["email_verified_at"])
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM customer_otps WHERE used_at IS NULL")["n"], 0)

    def test_wrong_codes_are_limited_and_a_new_code_replaces_the_old(self):
        c, _ = self.signup()
        old = self._otp()
        t = token(c.get("/account/verify-email").get_data(as_text=True))
        bad = "0000" if old != "0000" else "1111"
        for _ in range(5):
            self.assertEqual(c.post("/account/verify-email", data={"csrf_token": t, "code": bad}).status_code, 422)
        r = c.post("/account/verify-email", data={"csrf_token": t, "code": old})      # right code, but the code is burned
        self.assertEqual(r.status_code, 422); self.assertIn("Too many", r.get_data(as_text=True))
        c.post("/account/verify/resend", data={"csrf_token": t})
        new = self._otp()
        self.assertEqual(c.post("/account/verify-email", data={"csrf_token": t, "code": new}).status_code, 302)

    def test_expired_code_is_refused(self):
        c, _ = self.signup()
        code = self._otp()
        self.db.execute("UPDATE customer_otps SET expires_at='2000-01-01T00:00:00Z'")
        t = token(c.get("/account/verify-email").get_data(as_text=True))
        r = c.post("/account/verify-email", data={"csrf_token": t, "code": code})
        self.assertEqual(r.status_code, 422); self.assertIn("expired", r.get_data(as_text=True))

    def test_verify_links_guest_orders_only_after_verification(self):
        ev = self.db.one("SELECT id FROM events LIMIT 1")
        if not ev: self.skipTest("no event seeded")
        self.db.execute("""INSERT OR IGNORE INTO orders (public_id,event_id,buyer_name,buyer_email,buyer_phone,status,currency,subtotal_minor,fee_minor,total_minor,access_token,idempotency_key,created_at)
                           VALUES ('EMO-CUSTLINK',?,'G','cust1@x.lk','0771234567','paid','LKR',100,0,100,'tok-cl','idem-cl',?)""", (ev["id"], utcnow()))
        c, _ = self.signup()
        self.assertNotIn("EMO-CUSTLINK", c.get("/account").get_data(as_text=True))     # unverified: not shown
        raw = re.search(r"/account/verify/(\S+)", self.db.one("SELECT body_text FROM email_outbox WHERE to_email='cust1@x.lk'")["body_text"]).group(1)
        self.assertEqual(self.app.test_client().get("/account/verify/" + raw).status_code, 302)
        self.assertIn("EMO-CUSTLINK", c.get("/account").get_data(as_text=True))
        self.assertEqual(c.get("/orders/EMO-CUSTLINK").status_code, 200)               # owner can open it without the link token
        self.assertEqual(self.app.test_client().get("/account/verify/" + raw).status_code, 404)   # single use
        self.assertEqual(self.app.test_client().get("/orders/EMO-CUSTLINK").status_code, 404)    # others cannot

    def test_password_reset_flow(self):
        self.signup()
        c = self.app.test_client(); t = token(c.get("/account/forgot").get_data(as_text=True))
        a = c.post("/account/forgot", data={"csrf_token": t, "email": "cust1@x.lk"}).get_data(as_text=True)
        b = c.post("/account/forgot", data={"csrf_token": t, "email": "nobody@x.lk"}).get_data(as_text=True)
        self.assertEqual(a.count("we have sent"), b.count("we have sent"))
        raw = re.search(r"/account/reset/(\S+)", self.db.one("SELECT body_text FROM email_outbox WHERE subject LIKE 'Reset%' AND to_email='cust1@x.lk'")["body_text"]).group(1)
        t = token(c.get("/account/reset/" + raw).get_data(as_text=True))
        new = "Brand-New-Pass-77"
        self.assertEqual(c.post("/account/reset/" + raw, data={"csrf_token": t, "password": new, "confirm": new}).status_code, 302)
        self.assertEqual(self.cust_login(self.app.test_client(), pw=new).status_code, 302)
        self.assertEqual(c.get("/account/reset/" + raw).status_code, 404)

    def test_checkout_prefill_and_order_attached_to_account(self):
        eid, slug, cats = self.make_event(name="Acct Night", slug="acct-night-test")
        self.assertIn("Sign in", self.app.test_client().get("/tickets").get_data(as_text=True))
        c, _ = self.signup()
        self.assertIn("My account", c.get("/tickets").get_data(as_text=True))
        t = token(c.get(f"/tickets/{slug}").get_data(as_text=True))
        c.post(f"/tickets/{slug}/select", data={"csrf_token": t, f"qty_{cats['General']}": 1})
        page = c.get(f"/tickets/{slug}/checkout").get_data(as_text=True)
        self.assertIn('value="cust1@x.lk"', page); self.assertIn('value="Cust One"', page)
        guest = self.app.test_client()
        t = token(guest.get(f"/tickets/{slug}").get_data(as_text=True))
        guest.post(f"/tickets/{slug}/select", data={"csrf_token": t, f"qty_{cats['General']}": 1})
        self.assertIn("continue as a guest", guest.get(f"/tickets/{slug}/checkout").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()

    def test_phone_is_required_and_saved_and_json_flow_returns_the_verify_step(self):
        c = self.app.test_client(); t = token(c.get("/account/signup").get_data(as_text=True)); H = {"X-Requested-With": "fetch"}
        d = {"csrf_token": t, "name": "Ravindu Silva", "email": "cust5@x.lk", "password": PW, "confirm": PW, "agree": "1"}
        r = c.post("/account/signup", data=d, headers=H)
        self.assertEqual(r.status_code, 422); self.assertIn("Phone", r.get_json()["error"])
        r = c.post("/account/signup", data={**d, "phone": "abc"}, headers=H); self.assertEqual(r.status_code, 422)
        r = c.post("/account/signup", data={**d, "phone": "+94 77 123 4567"}, headers=H)
        self.assertEqual(r.get_json(), {"ok": True, "step": "verify", "name": "Ravindu Silva", "email": "cust5@x.lk", "next": "/account"})
        self.assertEqual(self.db.one("SELECT phone FROM customers WHERE email='cust5@x.lk'")["phone"], "+94 77 123 4567")
        code = self._otp("cust5@x.lk")
        bad = c.post("/account/verify-email", data={"csrf_token": t, "code": "0000" if code != "0000" else "1111"}, headers=H)
        self.assertEqual((bad.status_code, bad.get_json()["ok"]), (422, False))
        ok = c.post("/account/verify-email", data={"csrf_token": t, "code": code, "next": "/tickets"}, headers=H)
        self.assertEqual((ok.get_json()["ok"], ok.get_json()["name"], ok.get_json()["next"]), (True, "Ravindu Silva", "/tickets"))
