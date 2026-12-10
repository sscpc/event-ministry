"""Self sign-up with a shared code: new accounts have no access until an administrator approves them with a role."""
import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ticketing import Base, token  # noqa: E402
from server import security  # noqa: E402
from server.db import DB  # noqa: E402

CODE = "Shared-Code-2027"
PW = "Sturdy-Pass-Word-9"


class TestSignup(Base):
    def setUp(self):
        super().setUp()
        db = DB(self.cfg.db_path)
        db.execute("DELETE FROM app_secrets"); db.execute("DELETE FROM users WHERE email LIKE 'new%@x.lk'"); db.close()

    def set_code(self, code=CODE):
        su = self.login("super@x.lk")
        t = token(su.get("/admin/users").get_data(as_text=True))
        r = su.post("/admin/users/signup-code", data={"csrf_token": t, "code": code}, follow_redirects=True)
        return su, r

    def signup(self, email="new1@x.lk", code=CODE, pw=PW, confirm=None, name="New Person"):
        c = self.app.test_client()
        t = token(c.get("/admin/signup").get_data(as_text=True))
        r = c.post("/admin/signup", data={"csrf_token": t, "code": code, "name": name, "email": email, "password": pw, "confirm": pw if confirm is None else confirm})
        return c, r

    def row(self, email):
        db = DB(self.cfg.db_path); r = db.one("SELECT * FROM users WHERE email=?", (email,)); db.close(); return r

    def test_closed_until_a_code_is_set(self):
        c = self.app.test_client()
        self.assertIn("closed", c.get("/admin/signup").get_data(as_text=True).lower())
        _, r = self.signup()
        self.assertIsNone(self.row("new1@x.lk"))

    def test_only_super_admin_sets_code_and_it_is_stored_hashed(self):
        ad = self.login("admin@x.lk")
        t = token(ad.get("/admin/").get_data(as_text=True))
        self.assertEqual(ad.post("/admin/users/signup-code", data={"csrf_token": t, "code": CODE}).status_code, 403)
        self.set_code()
        db = DB(self.cfg.db_path); v = db.scalar("SELECT value FROM app_secrets WHERE key='signup_code'"); db.close()
        self.assertTrue(v and CODE not in v)
        su, r = self.set_code("short"); self.assertIn("8 to 100", r.get_data(as_text=True))

    def test_wrong_code_and_bad_input_create_nothing(self):
        self.set_code()
        for kw in (dict(code="wrong-code-123"), dict(pw="short1A"), dict(confirm="Different-Pass-9"), dict(email="not-an-email"), dict(pw="password12345")):
            self.signup(**kw)
        self.assertIsNone(self.row("new1@x.lk")); self.assertIsNone(self.row("not-an-email"))

    def test_signup_creates_an_account_with_no_access(self):
        self.set_code()
        _, r = self.signup()
        self.assertEqual(r.status_code, 302)
        u = self.row("new1@x.lk"); self.assertEqual(u["approved"], 0)
        c = self.login("new1@x.lk", PW)
        r = c.get("/admin", follow_redirects=False); self.assertEqual(r.status_code, 302); self.assertTrue(r.headers["Location"].endswith("/admin/pending"))
        self.assertIn("waiting for approval", c.get("/admin/pending").get_data(as_text=True))
        for url in ("/admin", "/admin/orders", "/admin/events", "/admin/finance", "/admin/users", "/admin/reports", "/admin/account", "/admin/media", "/admin/security"):
            r = c.get(url, follow_redirects=False)
            self.assertIn(r.status_code, (302, 403), url)
            if r.status_code == 302: self.assertTrue(r.headers["Location"].endswith("/admin/pending"), url)
        t = token(c.get("/admin/pending").get_data(as_text=True))
        self.assertEqual(c.post("/admin/logout", data={"csrf_token": t}).status_code, 302)

    def test_duplicate_email_is_refused(self):
        self.set_code(); self.signup()
        _, r = self.signup()
        self.assertIn("already exists", r.get_data(as_text=True)); self.assertIn("already exists", self.signup(email="super@x.lk")[1].get_data(as_text=True))

    def test_admin_approves_with_a_role_and_access_follows(self):
        self.set_code(); self.signup(email="new2@x.lk")
        u = self.row("new2@x.lk")
        ad = self.login("admin@x.lk")
        self.assertIn("waiting for you", ad.get("/admin/").get_data(as_text=True))
        t = token(ad.get("/admin/users").get_data(as_text=True))
        self.assertIn("Choose a role to approve", ad.get("/admin/users").get_data(as_text=True))
        # an Administrator cannot hand out the Administrator role
        ad.post(f"/admin/users/{u['id']}/role", data={"csrf_token": t, "role": "admin"})
        self.assertEqual(self.row("new2@x.lk")["approved"], 0)
        ad.post(f"/admin/users/{u['id']}/role", data={"csrf_token": t, "role": "gate"})
        self.assertEqual((self.row("new2@x.lk")["approved"], self.row("new2@x.lk")["role"]), (1, "gate"))
        c = self.login("new2@x.lk", PW)
        self.assertEqual(c.get("/admin/finance").status_code, 403)          # verification staff: no finance
        self.assertNotEqual(c.get("/admin/pending").status_code, 200)
        db = DB(self.cfg.db_path)
        self.assertTrue(db.one("SELECT 1 FROM audit_log WHERE action='user.approved'")); self.assertTrue(db.one("SELECT 1 FROM audit_log WHERE action='user.signed_up'")); db.close()

    def test_pending_user_cannot_be_made_into_a_role_they_pick(self):
        self.set_code(); c, _ = self.signup(email="new3@x.lk")
        c = self.login("new3@x.lk", PW); t = token(c.get("/admin/pending").get_data(as_text=True))
        u = self.row("new3@x.lk")
        self.assertIn(c.post(f"/admin/users/{u['id']}/role", data={"csrf_token": t, "role": "superadmin"}).status_code, (302, 403))
        self.assertEqual(self.row("new3@x.lk")["approved"], 0)

    def test_code_can_be_closed_and_attempts_are_limited(self):
        su, _ = self.set_code()
        t = token(su.get("/admin/users").get_data(as_text=True))
        su.post("/admin/users/signup-code", data={"csrf_token": t, "clear": "1"})
        self.assertIn("closed", self.app.test_client().get("/admin/signup").get_data(as_text=True).lower())
        self.set_code(); codes = []
        for i in range(8): codes.append(self.signup(email=f"new9{i}@x.lk", code="wrong-code-xx")[1].status_code)
        self.assertIn(429, codes)


if __name__ == "__main__":
    unittest.main()
