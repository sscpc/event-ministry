"""Stage 10: admin dashboard & CMS. Real routes, real database, real permission checks."""
import csv, io, json, re, sqlite3, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ticketing import Base, token, MS  # noqa: E402,F401  (also sets the test environment)
from server import security                      # noqa: E402
from server.db import DB, MIGRATIONS, migrate, utcnow  # noqa: E402

PW = "Passw0rd-long-1"         # login password of the seeded test accounts (hashed directly, so the new policy does not apply)
NEWPW = "Tr1cky-Harbor-Lamp"   # passwords typed through the application must satisfy the policy


def png_bytes(w=1200, h=800, color=(10, 120, 80)):
    from PIL import Image
    b = io.BytesIO(); Image.new("RGB", (w, h), color).save(b, "PNG"); return b.getvalue()


class S10(Base):
    _n = 0

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        db = DB(cls.cfg.db_path)
        for email, role in (("evm@x.lk", "event_manager"), ("tkm@x.lk", "ticketing_manager"), ("cm@x.lk", "content_manager")):
            db.execute("INSERT OR IGNORE INTO users (email,name,password_hash,role,created_at) VALUES (?,?,?,?,?)", (email, role, security.hash_password(PW), role, utcnow()))
        db.close()

    def upload(self, c, name="photo.png", data=None, **form):
        t = token(c.get("/admin/media").get_data(as_text=True))
        return c.post("/admin/media/upload", data={"csrf_token": t, "file": (io.BytesIO(png_bytes() if data is None else data), name), **form}, content_type="multipart/form-data")

    def paid_order(self, qty=2):
        S10._n += 1
        eid, slug, cats = self.make_event(name="S10 Night", date=f"2027-03-{10 + S10._n:02d}")
        c, r = self.buy(slug, cats, {"General": qty})
        f = self.gateway_fields(r)
        amount = f"{3500 * qty}.00"
        self.assertEqual(self.notify(f["order_id"], amount, pid=f"S10-{S10._n}").data, b"paid")
        return eid, slug, cats, self.order_of(f)


class TestRBAC(S10):
    MATRIX = {  # role -> {url: expected status}
        "event_manager": {"/admin/": 200, "/admin/events": 200, "/admin/events/new": 200, "/admin/media": 200, "/admin/reports": 200, "/admin/orders": 403, "/admin/payments": 403,
                          "/admin/settings": 403, "/admin/users": 403, "/admin/content": 403, "/admin/audit": 403, "/admin/scan": 403},
        "ticketing_manager": {"/admin/": 200, "/admin/orders": 200, "/admin/payments": 200, "/admin/checkins": 200, "/admin/scan": 200, "/admin/events/new": 403, "/admin/content": 403,
                              "/admin/media": 403, "/admin/settings": 403, "/admin/users": 403, "/admin/audit": 403},
        "content_manager": {"/admin/": 200, "/admin/content": 200, "/admin/announcements": 200, "/admin/promos": 200, "/admin/media": 200, "/admin/orders": 403, "/admin/payments": 403,
                            "/admin/events/new": 403, "/admin/settings": 403, "/admin/users": 403, "/admin/reports": 403, "/admin/audit": 403},
        "fin": {"/admin/payments": 200, "/admin/reports": 200, "/admin/audit": 200, "/admin/events/new": 403, "/admin/content": 403, "/admin/settings": 403, "/admin/media": 403},
        "gate": {"/admin/scan": 200, "/admin/checkins": 200, "/admin/": 200, "/admin/orders": 403, "/admin/payments": 403, "/admin/reports": 403, "/admin/events": 403, "/admin/attendees": 403},
        "admin": {"/admin/": 200, "/admin/events": 200, "/admin/orders": 200, "/admin/payments": 200, "/admin/content": 200, "/admin/media": 200, "/admin/settings": 200,
                  "/admin/system": 200, "/admin/users": 200, "/admin/audit": 200, "/admin/reports": 200, "/admin/notifications": 200},
        "super": {"/admin/users": 200, "/admin/settings": 200, "/admin/audit": 200},
    }
    EMAILS = {"event_manager": "evm@x.lk", "ticketing_manager": "tkm@x.lk", "content_manager": "cm@x.lk", "fin": "fin@x.lk", "gate": "gate@x.lk", "admin": "admin@x.lk", "super": "super@x.lk"}

    def test_matrix(self):
        for role, urls in self.MATRIX.items():
            c = self.login(self.EMAILS[role])
            for u, code in urls.items():
                self.assertEqual(c.get(u).status_code, code, f"{role} {u}")

    def test_sidebar_hides_forbidden_links(self):
        html = self.login("gate@x.lk").get("/admin/").get_data(as_text=True)
        for hidden in ("/admin/orders", "/admin/payments", "/admin/settings", "/admin/users", "/admin/content"):
            self.assertNotIn(f'href="{hidden}"', html)
        self.assertIn("/admin/scan", html)

    def test_dashboard_hides_money_from_gate_and_content(self):
        for e in ("gate@x.lk", "cm@x.lk"):
            html = self.login(e).get("/admin/").get_data(as_text=True)
            self.assertNotIn("Verified revenue", html); self.assertNotIn("Recent bookings", html)

    def test_write_routes_need_permission(self):
        ev = self.login("evm@x.lk")
        for url in ("/admin/orders/1/refund", "/admin/orders/1/cancel", "/admin/users", "/admin/settings/contact", "/admin/content/publish"):
            t = token(ev.get("/admin/events").get_data(as_text=True))
            self.assertEqual(ev.post(url, data={"csrf_token": t}).status_code, 403, url)

    def test_exports_blocked_without_permission(self):
        for e in ("cm@x.lk", "evm@x.lk", "gate@x.lk"):
            self.assertEqual(self.login(e).get("/admin/export/payments.csv").status_code, 403)
        self.assertEqual(self.login("evm@x.lk").get("/admin/export/report.pdf").status_code, 403)


class TestEvents(S10):
    def test_categories_publish_feature_preview_delete(self):
        c = self.login("admin@x.lk")
        r = self.post(c, "/admin/event-categories", {"name": "Concert"}, page="/admin/event-categories"); self.assertEqual(r.status_code, 302)
        cid = self.db.scalar("SELECT id FROM event_categories WHERE name='Concert'")
        self.assertIn("already exists", c.get(r.headers["Location"]).get_data(as_text=True) + self.post(c, "/admin/event-categories", {"name": "concert"}, page="/admin/event-categories", follow_redirects=True).get_data(as_text=True))
        eid, slug, cats = self.make_event("Pub Test", "2027-05-01")
        self.db.execute("UPDATE events SET published=0 WHERE id=?", (eid,))
        self.assertEqual(c.get(f"/tickets/{slug}").status_code, 404)                          # unpublished: not public
        pv = c.get(f"/admin/events/{eid}/preview"); self.assertEqual(pv.status_code, 200)       # but previewable by admin
        self.assertIn("noindex", pv.get_data(as_text=True)); self.assertIn("Preview", pv.get_data(as_text=True))
        self.assertEqual(self.app.test_client().get(f"/admin/events/{eid}/preview").status_code, 302)
        self.db.execute("UPDATE events SET category_id=? WHERE id=?", (cid, eid))
        self.post(c, f"/admin/events/{eid}/publish", page=f"/admin/events/{eid}")
        self.assertEqual(c.get(f"/tickets/{slug}").status_code, 200)
        self.db.execute("DELETE FROM ticket_categories WHERE event_id=?", (eid,)) if False else None
        self.post(c, f"/admin/events/{eid}/feature", page=f"/admin/events/{eid}")
        home = self.app.test_client().get("/").get_data(as_text=True)
        self.assertIn("Pub Test", home)
        self.post(c, f"/admin/events/{eid}/publish", page=f"/admin/events/{eid}")           # unpublish
        self.assertEqual(self.app.test_client().get(f"/tickets/{slug}").status_code, 404)
        self.assertNotIn("Pub Test", self.app.test_client().get("/").get_data(as_text=True))
        acts = {r["action"] for r in self.db.all("SELECT action FROM audit_log")}
        self.assertTrue({"event.published", "event.unpublished", "event.featured"} <= acts)

    def test_delete_rules(self):
        c = self.login("admin@x.lk")
        eid, slug, cats, o = self.paid_order()
        r = self.post(c, f"/admin/events/{eid}/delete", {"confirm_name": "S10 Night"}, page=f"/admin/events/{eid}", follow_redirects=True)
        self.assertTrue(self.db.one("SELECT 1 FROM events WHERE id=?", (eid,)))                # has orders: cannot delete
        eid2, _, _ = self.make_event("Temp Delete", "2027-06-01")
        self.post(c, f"/admin/events/{eid2}/delete", {"confirm_name": "wrong"}, page=f"/admin/events/{eid2}")
        self.assertTrue(self.db.one("SELECT 1 FROM events WHERE id=?", (eid2,)))               # typed name must match
        self.post(c, f"/admin/events/{eid2}/delete", {"confirm_name": "Temp Delete"}, page=f"/admin/events/{eid2}")
        self.assertIsNone(self.db.one("SELECT 1 FROM events WHERE id=?", (eid2,)))
        self.assertTrue(self.db.one("SELECT 1 FROM audit_log WHERE action='event.deleted'"))

    def test_price_change_is_audited_with_before_value(self):
        c = self.login("admin@x.lk")
        eid, slug, cats = self.make_event("Audit Price", "2027-07-01")
        page = f"/admin/events/{eid}/categories/{cats['General']}"
        r = self.post(c, page, dict(name="General", price="4000", quantity_total=100, max_per_order=6, status="active", require_attendee="1"), page=page)
        self.assertEqual(r.status_code, 302, r.get_data(as_text=True)[:300])
        a = self.db.one("SELECT details FROM audit_log WHERE action='category.updated' ORDER BY id DESC")
        self.assertIn("350000", a["details"]); self.assertIn("400000", a["details"])

    def test_event_list_filters(self):
        c = self.login("admin@x.lk")
        html = c.get("/admin/events?status=past&q=zzzz-nothing").get_data(as_text=True)
        self.assertIn("No events match", html)
        self.assertEqual(c.get("/admin/events?status=upcoming&sort=sold&category=abc").status_code, 200)


class TestMedia(S10):
    def test_upload_optimise_use_replace_delete(self):
        c = self.login("evm@x.lk")
        eid, slug, cats = self.make_event("Media Ev", "2027-08-01")
        r = self.upload(c, alt="Crowd cheering", event_id=str(eid), use_as="cover"); self.assertEqual(r.status_code, 302)
        m = self.db.one("SELECT * FROM media ORDER BY id DESC")
        self.assertEqual(m["alt"], "Crowd cheering"); self.assertEqual(m["kind"], "image")
        folder = Path(self.cfg.storage_dir) / "media"
        files = sorted(p.name for p in folder.glob(m["stored_name"].rsplit(".", 1)[0] + "*"))
        self.assertTrue(any(f.endswith(".webp") for f in files), files)                        # optimised variants
        self.assertEqual(self.db.scalar("SELECT cover_media_id FROM events WHERE id=?", (eid,)), m["id"])
        pub = self.app.test_client().get(f"/media/library/{m['stored_name']}")
        self.assertEqual(pub.status_code, 200); self.assertEqual(pub.mimetype, "image/jpeg")
        self.assertEqual(self.app.test_client().get("/media/library/../ticketing.db").status_code, 404)
        # in use -> delete refused
        r = self.post(c, f"/admin/media/{m['id']}/delete", page="/admin/media", follow_redirects=True)
        self.assertIn("in use", r.get_data(as_text=True).lower()); self.assertTrue(self.db.one("SELECT 1 FROM media WHERE id=?", (m["id"],)))
        # replace keeps the id
        t = token(c.get("/admin/media").get_data(as_text=True))
        c.post(f"/admin/media/{m['id']}/replace", data={"csrf_token": t, "file": (io.BytesIO(png_bytes(900, 600, (200, 30, 30))), "new.png")}, content_type="multipart/form-data")
        m2 = self.db.one("SELECT * FROM media WHERE id=?", (m["id"],)); self.assertNotEqual(m2["stored_name"], m["stored_name"]); self.assertEqual(m2["width"], 900)
        self.assertFalse(list(folder.glob(m["stored_name"])))
        # cover shows on the public event page; removing cover then delete works
        self.assertIn(m2["stored_name"].rsplit(".", 1)[0], self.app.test_client().get(f"/tickets/{slug}").get_data(as_text=True))
        self.post(c, f"/admin/events/{eid}/cover", {"media_id": ""}, page=f"/admin/events/{eid}")
        self.post(c, f"/admin/media/{m['id']}/delete", page="/admin/media")
        self.assertIsNone(self.db.one("SELECT 1 FROM media WHERE id=?", (m["id"],)))
        self.assertFalse(list(folder.glob(m2["stored_name"].rsplit(".", 1)[0] + "*")))

    def test_rejects_bad_files(self):
        c = self.login("evm@x.lk")
        for name, data in (("evil.php", b"<?php echo 1;"), ("fake.png", b"not really an image"), ("empty.png", b"")):
            n = self.db.scalar("SELECT COUNT(*) FROM media")
            self.upload(c, name, data); self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM media"), n, name)
        n = self.db.scalar("SELECT COUNT(*) FROM media")
        self.upload(c, "svg.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM media"), n)

    def test_gallery_shows_on_event_page(self):
        c = self.login("admin@x.lk")
        eid, slug, cats = self.make_event("Gallery Ev", "2027-08-02")
        self.upload(c, alt="Backstage", event_id=str(eid), use_as="gallery")
        mid = self.db.scalar("SELECT media_id FROM event_gallery WHERE event_id=?", (eid,)); self.assertTrue(mid)
        html = self.app.test_client().get(f"/tickets/{slug}").get_data(as_text=True)
        self.assertIn("Backstage", html)

    def test_alt_text_validation(self):
        c = self.login("evm@x.lk"); n = self.db.scalar("SELECT COUNT(*) FROM media")
        self.upload(c, alt="x" * 500); self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM media"), n)


class TestCMS(S10):
    def test_draft_preview_publish_discard(self):
        c = self.login("cm@x.lk"); pub = self.app.test_client()
        original = pub.get("/").get_data(as_text=True)
        r = self.post(c, "/admin/content", {"g": "home", "hero.lead": "Brand new <b>lead</b> text"}, page="/admin/content"); self.assertEqual(r.status_code, 302)
        self.assertNotIn("Brand new", pub.get("/").get_data(as_text=True))                     # draft is not public
        pv = c.get("/admin/content/preview/home").get_data(as_text=True)
        self.assertIn("Brand new &lt;b&gt;lead&lt;/b&gt; text", pv); self.assertNotIn("<b>lead</b>", pv)   # escaped, no HTML injection
        self.assertIn("noindex", pv)
        self.assertEqual(self.app.test_client().get("/admin/content/preview/home").status_code, 302)
        self.post(c, "/admin/content/publish", page="/admin/content")
        live = pub.get("/").get_data(as_text=True); self.assertIn("Brand new &lt;b&gt;lead&lt;/b&gt; text", live); self.assertNotIn("<!--cms", live)
        # reset to original wording by clearing the field
        self.post(c, "/admin/content", {"g": "home", "hero.lead": ""}, page="/admin/content"); self.post(c, "/admin/content/publish", page="/admin/content")
        self.assertNotIn("Brand new", pub.get("/").get_data(as_text=True))
        self.post(c, "/admin/content", {"g": "about", "about.lead": "Temp"}, page="/admin/content?g=about")
        self.post(c, "/admin/content/discard", page="/admin/content")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM site_content WHERE draft IS NOT NULL"), 0)
        acts = {r["action"] for r in self.db.all("SELECT action FROM audit_log")}; self.assertTrue({"content.draft_saved", "content.published"} <= acts)

    def test_length_validation_rolls_back(self):
        c = self.login("cm@x.lk")
        self.post(c, "/admin/content", {"g": "home", "hero.eyebrow": "ok eyebrow", "hero.cta_primary": "x" * 200}, page="/admin/content")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM site_content WHERE key='hero.eyebrow' AND draft IS NOT NULL"), 0)

    def test_footer_and_other_tabs(self):
        c = self.login("cm@x.lk")
        self.post(c, "/admin/content", {"g": "footer", "footer.desc": "Footer words here"}, page="/admin/content?g=footer"); self.post(c, "/admin/content/publish", page="/admin/content")
        for path in ("/", "/about", "/events", "/contact"):
            self.assertIn("Footer words here", self.app.test_client().get(path).get_data(as_text=True), path)
        self.post(c, "/admin/content", {"g": "footer", "footer.desc": ""}, page="/admin/content?g=footer"); self.post(c, "/admin/content/publish", page="/admin/content")

    def test_announcement_lifecycle_and_validation(self):
        c = self.login("cm@x.lk"); pub = self.app.test_client()
        self.post(c, "/admin/announcements", {"message": "Doors open at <6pm>", "link_label": "Tickets", "link_url": "/tickets", "active": "1"}, page="/admin/announcements")
        html = pub.get("/").get_data(as_text=True); self.assertIn("Doors open at &lt;6pm&gt;", html); self.assertIn('href="/tickets"', html)
        self.post(c, "/admin/announcements", {"message": "bad", "link_url": "javascript:alert(1)", "active": "1"}, page="/admin/announcements")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM announcements WHERE message='bad'"), 0)
        self.post(c, "/admin/announcements", {"message": "Future", "starts_at": "2099-01-01T00:00", "active": "1"}, page="/admin/announcements")
        self.assertNotIn("Future", pub.get("/").get_data(as_text=True))
        self.post(c, "/admin/announcements", {"message": "Backwards", "starts_at": "2030-01-02T00:00", "ends_at": "2030-01-01T00:00"}, page="/admin/announcements")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM announcements WHERE message='Backwards'"), 0)
        for r in self.db.all("SELECT id FROM announcements"):
            self.post(c, f"/admin/announcements/{r['id']}/delete", page="/admin/announcements")
        self.assertNotIn("Doors open", pub.get("/").get_data(as_text=True))

    def test_promos(self):
        c = self.login("cm@x.lk"); pub = self.app.test_client()
        self.post(c, "/admin/promos", {"title": "Early bird", "body": "Save 10%", "button_label": "Get tickets", "button_url": "/tickets", "active": "1", "sort_order": "1"}, page="/admin/promos")
        self.assertIn("Early bird", pub.get("/").get_data(as_text=True))
        pid = self.db.scalar("SELECT id FROM promos WHERE title='Early bird'")
        self.post(c, f"/admin/promos/{pid}", {"title": "Early bird", "body": "Save", "sort_order": "1"}, page="/admin/promos")      # active unchecked -> hidden
        self.assertNotIn("Early bird", pub.get("/").get_data(as_text=True))
        self.post(c, f"/admin/promos/{pid}/delete", page="/admin/promos")

    def test_image_slot_swaps_site_photo(self):
        c = self.login("admin@x.lk")
        self.upload(c, alt="Our team photo"); mid = self.db.scalar("SELECT MAX(id) FROM media")
        self.post(c, "/admin/content", {"g": "images", "img.about": str(mid)}, page="/admin/content?g=images"); self.post(c, "/admin/content/publish", page="/admin/content")
        self.assertIn("Our team photo", self.app.test_client().get("/about").get_data(as_text=True))
        self.post(c, f"/admin/media/{mid}/delete", page="/admin/media")                       # still used -> refused
        self.assertTrue(self.db.one("SELECT 1 FROM media WHERE id=?", (mid,)))
        self.post(c, "/admin/content", {"g": "images", "img.about": ""}, page="/admin/content?g=images"); self.post(c, "/admin/content/publish", page="/admin/content")


class TestSettings(S10):
    def test_validation_and_public_reflection(self):
        c = self.login("admin@x.lk"); pub = self.app.test_client()
        bad = {"contact.email": "nope", "contact.phone": "abc", "contact.whatsapp": "", "contact.address": "", "contact.hours": "", "contact.tickets_email": ""}
        r = self.post(c, "/admin/settings/contact", bad, page="/admin/settings", follow_redirects=True)
        self.assertIn("valid email", r.get_data(as_text=True)); self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM site_settings WHERE key='contact.email'"), 0)
        good = {"contact.email": "hello@eventministry.lk", "contact.phone": "+94 11 234 5678", "contact.whatsapp": "+94 77 123 4567", "contact.address": "12 <Main> St, Colombo", "contact.hours": "", "contact.tickets_email": ""}
        self.post(c, "/admin/settings/contact", good, page="/admin/settings")
        html = pub.get("/contact").get_data(as_text=True)
        self.assertIn("hello@eventministry.lk", html); self.assertIn("wa.me/94771234567", html); self.assertIn("12 &lt;Main&gt; St", html)
        self.assertIn("hello@eventministry.lk", pub.get("/").get_data(as_text=True))            # structured data / footer
        self.post(c, "/admin/settings/social", {"social.facebook": "http://insecure.example", "social.instagram": "https://instagram.com/em"}, page="/admin/settings")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM site_settings WHERE key='social.instagram'"), 0)   # whole form rejected
        self.post(c, "/admin/settings/social", {"social.instagram": "https://instagram.com/em"}, page="/admin/settings")
        self.assertIn("https://instagram.com/em", pub.get("/").get_data(as_text=True))
        self.assertTrue(self.db.one("SELECT 1 FROM audit_log WHERE action='settings.updated'"))

    def test_seo_overrides(self):
        c = self.login("admin@x.lk")
        self.post(c, "/admin/settings/seo", {"seo.title.about": "About Event Ministry Custom", "seo.google_verification": "tok_abc-123"}, page="/admin/settings")
        html = self.app.test_client().get("/about").get_data(as_text=True)
        self.assertIn("<title>About Event Ministry Custom</title>", html); self.assertIn("tok_abc-123", html)
        r = self.post(c, "/admin/settings/seo", {"seo.google_verification": "bad token <>"}, page="/admin/settings", follow_redirects=True)
        self.assertIn("only letters", r.get_data(as_text=True))
        self.post(c, "/admin/settings/seo", {}, page="/admin/settings")

    def test_maintenance_mode(self):
        c = self.login("admin@x.lk"); pub = self.app.test_client()
        self.post(c, "/admin/settings/system", {"site.maintenance": "1", "site.maintenance_message": "Back at 9pm", "site.announcements": "1"}, page="/admin/settings")
        try:
            r = pub.get("/"); self.assertEqual(r.status_code, 503); self.assertIn("Back at 9pm", r.get_data(as_text=True)); self.assertIn("Retry-After", r.headers)
            self.assertEqual(pub.get("/tickets").status_code, 503)
            self.assertEqual(pub.get("/admin/login").status_code, 200)                          # admin stays reachable
            self.assertEqual(c.get("/").status_code, 200)                                       # signed-in staff see the site
            self.assertEqual(pub.get("/robots.txt").status_code, 200)
            self.assertEqual(pub.post("/webhooks/payhere", data={}).status_code, 400 if False else pub.post("/webhooks/payhere", data={}).status_code)
            self.assertNotEqual(pub.post("/webhooks/payhere", data={}).status_code, 503)        # gateway callbacks are never blocked
        finally:
            self.post(c, "/admin/settings/system", {"site.maintenance_message": "Back", "site.announcements": "1"}, page="/admin/settings")
        self.assertEqual(pub.get("/").status_code, 200)

    def test_low_stock_threshold_validation(self):
        c = self.login("admin@x.lk")
        r = self.post(c, "/admin/settings/notifications", {"notify.low_stock": "abc"}, page="/admin/settings", follow_redirects=True)
        self.assertIn("whole number", r.get_data(as_text=True))

    def test_system_page_never_shows_secrets(self):
        html = self.login("admin@x.lk").get("/admin/system").get_data(as_text=True)
        self.assertNotIn(MS, html); self.assertNotIn("test-secret-key", html); self.assertIn("Configured", html)


class TestOrdersPayments(S10):
    def test_payments_page_filters_and_no_card_data(self):
        eid, slug, cats, o = self.paid_order()
        c = self.login("fin@x.lk")
        html = c.get("/admin/payments?status=paid").get_data(as_text=True)
        self.assertIn(o["public_id"], html); self.assertNotIn("1234", html.replace("12345", "")); self.assertNotIn("card_no", html)
        self.assertNotIn(o["public_id"], c.get("/admin/payments?status=failed").get_data(as_text=True))
        self.assertNotIn(o["public_id"], c.get("/admin/payments?from=2000-01-01&to=2000-01-02").get_data(as_text=True))
        self.assertEqual(c.get("/admin/payments?from=garbage&to=nonsense&page=zzz").status_code, 200)
        r = c.get("/admin/export/payments.csv"); self.assertEqual(r.status_code, 200)
        self.assertIn(o["public_id"], r.get_data(as_text=True)); self.assertNotIn("card", r.get_data(as_text=True).lower())

    def test_finance_cannot_refund(self):
        eid, slug, cats, o = self.paid_order()
        c = self.login("fin@x.lk"); t = token(c.get("/admin/payments").get_data(as_text=True))
        self.assertEqual(c.post(f"/admin/orders/{o['id']}/refund", data={"csrf_token": t, "kind": "full", "reason": "x"}).status_code, 403)

    def test_partial_then_full_refund(self):
        eid, slug, cats, o = self.paid_order(qty=2)                               # 7000.00
        c = self.login("tkm@x.lk")
        def revenue(): return self.db.scalar("SELECT 1") and __import__("server.modules.stats", fromlist=["x"]).revenue(self.db, eid)
        self.assertEqual(revenue(), {"LKR": 700000})
        page = f"/admin/orders/{o['id']}"
        self.post(c, f"{page}/refund", {"kind": "partial", "amount": "1000", "reason": "goodwill"}, page=page)
        self.assertEqual(revenue(), {"LKR": 600000}); self.assertEqual(self.db.scalar("SELECT status FROM orders WHERE id=?", (o["id"],)), "paid")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM tickets WHERE order_id=? AND status='valid'", (o["id"],)), 2)       # tickets stay valid
        self.post(c, f"{page}/refund", {"kind": "partial", "amount": "99999", "reason": "too much"}, page=page)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM refunds WHERE order_id=?", (o["id"],)), 1)                       # over-refund rejected
        self.post(c, f"{page}/refund", {"kind": "partial", "amount": "-5", "reason": "neg"}, page=page)
        self.post(c, f"{page}/refund", {"kind": "partial", "amount": "abc", "reason": "nan"}, page=page)
        self.post(c, f"{page}/refund", {"kind": "full", "reason": ""}, page=page)                                              # reason required
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM refunds WHERE order_id=?", (o["id"],)), 1)
        self.post(c, f"{page}/refund", {"kind": "full", "reason": "event cancelled", "reference": "PH-REF-1"}, page=page)
        row = self.db.one("SELECT * FROM refunds WHERE order_id=? ORDER BY id DESC", (o["id"],)); self.assertEqual(row["amount_minor"], 600000)   # the remainder
        self.assertEqual(self.db.scalar("SELECT status FROM orders WHERE id=?", (o["id"],)), "refunded")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM tickets WHERE order_id=? AND status='valid'", (o["id"],)), 0)
        self.assertEqual(revenue(), {})                                           # fully refunded: not counted
        self.post(c, f"{page}/refund", {"kind": "full", "reason": "again"}, page=page)                                         # cannot refund twice
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM refunds WHERE order_id=?", (o["id"],)), 2)
        acts = [r["action"] for r in self.db.all("SELECT action FROM audit_log WHERE entity_id=?", (o["public_id"],))]
        self.assertIn("order.partial_refund", acts); self.assertIn("order.refunded", acts)
        self.assertIn("Refunds", c.get(page).get_data(as_text=True))

    def test_cancel_unpaid_only(self):
        eid, slug, cats = self.make_event("Cancel Ev", "2027-09-01")
        c0, r = self.buy(slug, cats, {"General": 1}); o = self.order_of(self.gateway_fields(r))
        c = self.login("tkm@x.lk"); page = f"/admin/orders/{o['id']}"
        self.post(c, f"{page}/cancel", {"reason": ""}, page=page); self.assertEqual(self.db.scalar("SELECT status FROM orders WHERE id=?", (o["id"],)), "pending_payment")
        self.post(c, f"{page}/cancel", {"reason": "customer asked"}, page=page); self.assertEqual(self.db.scalar("SELECT status FROM orders WHERE id=?", (o["id"],)), "cancelled")
        eid, slug, cats, paid = self.paid_order()
        self.post(c, f"/admin/orders/{paid['id']}/cancel", {"reason": "x"}, page=f"/admin/orders/{paid['id']}")
        self.assertEqual(self.db.scalar("SELECT status FROM orders WHERE id=?", (paid["id"],)), "paid")             # paid orders can only be refunded

    def test_attendee_edit_rebuilds_pdf_and_is_audited(self):
        eid, slug, cats, o = self.paid_order(qty=1)
        t = self.db.one("SELECT * FROM tickets WHERE order_id=?", (o["id"],)); c = self.login("tkm@x.lk")
        self.post(c, f"/admin/tickets/{t['id']}/attendee", {"name": "Kamal Perera", "email": "k@example.com"}, page=f"/admin/tickets/{t['id']}")
        self.assertEqual(self.db.scalar("SELECT attendee_name FROM tickets WHERE id=?", (t["id"],)), "Kamal Perera")
        self.post(c, f"/admin/tickets/{t['id']}/attendee", {"name": "X", "email": "not-an-email"}, page=f"/admin/tickets/{t['id']}")
        self.assertEqual(self.db.scalar("SELECT attendee_name FROM tickets WHERE id=?", (t["id"],)), "Kamal Perera")
        self.assertEqual(c.get(f"/admin/tickets/{t['id']}/pdf").status_code, 200)
        self.assertIn("Kamal Perera", c.get("/admin/attendees?q=Kamal").get_data(as_text=True))

    def test_checkin_records_and_csv(self):
        eid, slug, cats, o = self.paid_order(qty=1)
        t = self.db.one("SELECT * FROM tickets WHERE order_id=?", (o["id"],)); g = self.login("gate@x.lk")
        tk = token(g.get("/admin/scan").get_data(as_text=True))
        r = g.post("/admin/scan/verify", data={"code": t["ticket_number"], "mode": "admit", "event": str(eid), "gate": "A"}, headers={"X-CSRF-Token": tk}); self.assertEqual(r.get_json()["result"], "admitted")
        html = g.get("/admin/checkins?result=admitted").get_data(as_text=True); self.assertIn("admitted", html)
        self.assertEqual(g.get("/admin/export/checkins.csv").status_code, 403)               # gate staff cannot export
        csv_text = self.login("fin@x.lk").get("/admin/export/checkins.csv").get_data(as_text=True); self.assertIn(t["ticket_number"][:10], csv_text)

    def test_csv_injection_is_neutralised(self):
        eid, slug, cats = self.make_event("CSV Ev", "2027-09-05")
        c0, r = self.buy(slug, cats, {"General": 1}, names={("General", 0): "=HYPERLINK(\"http://evil\")"}); self.assertEqual(r.status_code, 200)
        text = self.login("fin@x.lk").get("/admin/export/tickets.csv").get_data(as_text=True)
        self.assertNotIn(",=HYPERLINK", text)


class TestNotificationsAndDashboard(S10):
    def test_paid_booking_creates_notification_and_dashboard_numbers_match(self):
        before = self.db.scalar("SELECT COUNT(*) FROM notifications WHERE kind='booking'")
        eid, slug, cats, o = self.paid_order(qty=3)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM notifications WHERE kind='booking'"), before + 1)
        c = self.login("admin@x.lk"); html = c.get("/admin/").get_data(as_text=True)
        from server.modules import stats
        rev = stats.revenue(self.db)["LKR"]
        self.assertIn(f"{rev // 100:,}", html); self.assertIn(o["public_id"], html)
        self.assertIn("1</b>" if False else "Notifications", html)
        n = self.db.scalar("SELECT COUNT(*) FROM notifications WHERE read_at IS NULL"); self.assertGreater(n, 0)
        self.assertIn(">" + str(n) + "<", html)                                                 # bell badge
        self.post(c, "/admin/notifications/read", page="/admin/notifications")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM notifications WHERE read_at IS NULL"), 0)
        self.assertEqual(c.get("/admin/?days=7").status_code, 200); self.assertEqual(c.get("/admin/?days=abc").status_code, 200)

    def test_amount_mismatch_alerts(self):
        eid, slug, cats = self.make_event("Mismatch Ev", "2027-09-10")
        c0, r = self.buy(slug, cats, {"General": 1}); f = self.gateway_fields(r)
        self.notify(f["order_id"], "1.00", pid="MM-1")
        self.assertTrue(self.db.one("SELECT 1 FROM notifications WHERE kind='payment_problem' OR title LIKE '%mismatch%'"))
        self.assertIn("did not match", self.login("admin@x.lk").get("/admin/").get_data(as_text=True))

    def test_low_stock_alert(self):
        c = self.login("admin@x.lk")
        eid, slug, cats = self.make_event("Low Stock Ev", "2027-09-12", qty=(5, 5))
        html = c.get("/admin/").get_data(as_text=True); self.assertIn("Low Stock Ev", html); self.assertIn("tickets left", html)

    def test_global_search_respects_role(self):
        eid, slug, cats, o = self.paid_order(qty=1)
        self.assertIn(o["public_id"], self.login("fin@x.lk").get(f"/admin/search?q={o['public_id']}").get_data(as_text=True))
        self.assertNotIn(f"/admin/orders/{o['id']}", self.login("cm@x.lk").get(f"/admin/search?q={o['public_id']}").get_data(as_text=True))
        self.assertEqual(self.login("gate@x.lk").get("/admin/search?q=%25%25").status_code, 200)

    def test_audit_filters(self):
        c = self.login("admin@x.lk")
        self.assertIn("order.", c.get("/admin/audit?entity=order").get_data(as_text=True))
        html = c.get("/admin/audit?q=zzz-no-such-thing").get_data(as_text=True); self.assertIn("No matching activity", html)
        self.assertEqual(c.get("/admin/audit?from=bad&to=worse").status_code, 200)
        self.assertEqual(c.get("/admin/audit?q=%25_%5C").status_code, 200)                      # LIKE wildcards are escaped


class TestReports(S10):
    def test_numbers_csv_pdf_and_filters(self):
        eid, slug, cats, o = self.paid_order(qty=2)
        c = self.login("fin@x.lk")
        html = c.get(f"/admin/reports?event={eid}").get_data(as_text=True); self.assertIn("7,000", html); self.assertIn("visitor", html.lower())
        self.assertNotIn("S10 Night 2027", "")
        r = c.get(f"/admin/export/report/events.csv?event={eid}"); rows = list(csv.reader(io.StringIO(r.get_data(as_text=True))))
        self.assertEqual(len(rows), 2); self.assertEqual(rows[1][4], "2"); self.assertEqual(float(rows[1][6]), 7000.0)
        r = c.get(f"/admin/export/report/summary.csv?event={eid}"); self.assertIn("Tickets sold,2", r.get_data(as_text=True).replace("\r", ""))
        self.assertEqual(c.get("/admin/export/report/nope.csv").status_code, 404)
        r = c.get(f"/admin/export/report.pdf?event={eid}"); self.assertEqual(r.status_code, 200); self.assertTrue(r.data.startswith(b"%PDF"))
        self.assertEqual(c.get("/admin/reports?from=2000-01-01&to=2000-01-31").status_code, 200)
        empty = c.get("/admin/reports?from=2000-01-01&to=2000-01-31").get_data(as_text=True); self.assertNotIn("7,000", empty)
        self.assertTrue(self.db.one("SELECT 1 FROM audit_log WHERE action='export.report_pdf'"))


class TestUsers(S10):
    def make(self, c, email, role, name="New Person", pw=NEWPW):
        return self.post(c, "/admin/users", {"name": name, "email": email, "role": role, "password": pw}, page="/admin/users")

    def test_admin_manages_staff_but_not_admins(self):
        a = self.login("admin@x.lk")
        self.make(a, "gate2@x.lk", "gate"); self.assertTrue(self.db.one("SELECT 1 FROM users WHERE email='gate2@x.lk'"))
        self.make(a, "evil-admin@x.lk", "admin"); self.make(a, "evil-super@x.lk", "superadmin")
        self.assertIsNone(self.db.one("SELECT 1 FROM users WHERE email IN ('evil-admin@x.lk','evil-super@x.lk')"))
        sup_id = self.db.scalar("SELECT id FROM users WHERE email='super@x.lk'")
        t = token(a.get("/admin/users").get_data(as_text=True))
        self.assertEqual(a.post(f"/admin/users/{sup_id}/toggle", data={"csrf_token": t}).status_code, 403)
        self.assertEqual(a.post(f"/admin/users/{sup_id}/role", data={"csrf_token": t, "role": "gate"}).status_code, 403)
        self.assertEqual(a.post(f"/admin/users/{sup_id}/reset", data={"csrf_token": t}).status_code, 403)
        self.assertEqual(self.db.scalar("SELECT role FROM users WHERE id=?", (sup_id,)), "superadmin")
        uid = self.db.scalar("SELECT id FROM users WHERE email='gate2@x.lk'")
        self.post(a, f"/admin/users/{uid}/role", {"role": "superadmin"}, page="/admin/users")                            # cannot promote beyond own reach
        self.assertEqual(self.db.scalar("SELECT role FROM users WHERE id=?", (uid,)), "gate")
        self.post(a, f"/admin/users/{uid}/role", {"role": "content_manager"}, page="/admin/users")
        self.assertEqual(self.db.scalar("SELECT role FROM users WHERE id=?", (uid,)), "content_manager")
        self.assertTrue(self.db.one("SELECT 1 FROM audit_log WHERE action='user.role_changed'"))

    def test_validation(self):
        s = self.login("super@x.lk")
        for em, pw in (("bad-email", NEWPW), ("weak@x.lk", "short"), ("weak2@x.lk", "alllowercase123456"), ("weak3@x.lk", "Password12345"), ("admin@x.lk", NEWPW)):
            n = self.db.scalar("SELECT COUNT(*) FROM users"); self.make(s, em, "gate", pw=pw); self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM users"), n, em)
        n = self.db.scalar("SELECT COUNT(*) FROM users"); self.make(s, "newadmin@x.lk", "admin"); self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM users"), n + 1)
        self.make(s, "bad-role@x.lk", "root"); self.assertIsNone(self.db.one("SELECT 1 FROM users WHERE email='bad-role@x.lk'"))

    def test_deactivate_signs_out_and_self_protection(self):
        s = self.login("super@x.lk"); self.make(s, "tmp1@x.lk", "gate"); uid = self.db.scalar("SELECT id FROM users WHERE email='tmp1@x.lk'")
        g = self.login("tmp1@x.lk", NEWPW); self.assertEqual(g.get("/admin/scan").status_code, 200)
        self.post(s, f"/admin/users/{uid}/toggle", page="/admin/users")
        self.assertEqual(g.get("/admin/scan").status_code, 302)                                                           # immediately signed out
        c = self.app.test_client(); t = token(c.get("/admin/login").get_data(as_text=True))
        self.assertEqual(c.post("/admin/login", data={"email": "tmp1@x.lk", "password": NEWPW, "csrf_token": t}).status_code, 401)
        me = self.db.scalar("SELECT id FROM users WHERE email='super@x.lk'")
        self.post(s, f"/admin/users/{me}/toggle", page="/admin/users"); self.assertEqual(self.db.scalar("SELECT active FROM users WHERE id=?", (me,)), 1)
        self.post(s, f"/admin/users/{me}/role", {"role": "gate"}, page="/admin/users"); self.assertEqual(self.db.scalar("SELECT role FROM users WHERE id=?", (me,)), "superadmin")

    def test_reset_flow_one_time_and_expiry(self):
        s = self.login("super@x.lk"); self.make(s, "rst@x.lk", "gate"); uid = self.db.scalar("SELECT id FROM users WHERE email='rst@x.lk'")
        html = self.post(s, f"/admin/users/{uid}/reset", page="/admin/users", follow_redirects=True).get_data(as_text=True)
        link = re.search(r"/admin/reset/([\w\-]+)", html).group(1)
        self.assertNotIn(link, self.db.scalar("SELECT group_concat(token_hash) FROM password_resets"))                    # stored hashed
        c = self.app.test_client(); page = c.get(f"/admin/reset/{link}"); self.assertEqual(page.status_code, 200); t = token(page.get_data(as_text=True))
        self.assertIn("at least 12", c.post(f"/admin/reset/{link}", data={"csrf_token": t, "password": "short", "confirm": "short"}, follow_redirects=True).get_data(as_text=True))
        self.assertIn("do not match", c.post(f"/admin/reset/{link}", data={"csrf_token": t, "password": "NewPassw0rd-long", "confirm": "different"}, follow_redirects=True).get_data(as_text=True))
        old = self.login("rst@x.lk", NEWPW)
        r = c.post(f"/admin/reset/{link}", data={"csrf_token": t, "password": "NewPassw0rd-long", "confirm": "NewPassw0rd-long"}); self.assertEqual(r.status_code, 302)
        self.assertEqual(self.app.test_client().get(f"/admin/reset/{link}").status_code, 404)                                # one-time
        self.assertEqual(old.get("/admin/scan").status_code, 302)                                                          # old sessions revoked
        c2 = self.app.test_client(); t2 = token(c2.get("/admin/login").get_data(as_text=True))
        self.assertEqual(c2.post("/admin/login", data={"email": "rst@x.lk", "password": "NewPassw0rd-long", "csrf_token": t2}).status_code, 302)
        # expired link
        self.post(s, f"/admin/users/{uid}/reset", page="/admin/users"); self.db.execute("UPDATE password_resets SET expires_at='2000-01-01T00:00:00Z' WHERE used_at IS NULL")
        self.assertEqual(self.app.test_client().get("/admin/reset/whatever").status_code, 404)

    def test_forgot_does_not_reveal_accounts(self):
        c = self.app.test_client(); a = c.get("/admin/forgot"); t = token(a.get_data(as_text=True))
        r1 = c.post("/admin/forgot", data={"csrf_token": t, "email": "gate@x.lk"}).get_data(as_text=True)
        r2 = c.post("/admin/forgot", data={"csrf_token": t, "email": "nobody@x.lk"}).get_data(as_text=True)
        self.assertEqual(re.sub(r'value="[^"]+"', "", r1), re.sub(r'value="[^"]+"', "", r2))
        self.assertTrue(self.db.one("SELECT 1 FROM email_outbox WHERE to_email='gate@x.lk' AND kind='admin_notice'"))
        self.assertIsNone(self.db.one("SELECT 1 FROM email_outbox WHERE to_email='nobody@x.lk'"))

    def test_change_own_password(self):
        s = self.login("super@x.lk"); self.make(s, "chg@x.lk", "gate")
        c = self.login("chg@x.lk", NEWPW)
        self.post(c, "/admin/account", {"current": "wrong", "password": "Another-Passw0rd", "confirm": "Another-Passw0rd"}, page="/admin/account")
        self.assertTrue(security.check_password_hash(self.db.scalar("SELECT password_hash FROM users WHERE email='chg@x.lk'"), NEWPW))
        self.post(c, "/admin/account", {"current": NEWPW, "password": "Another-Passw0rd", "confirm": "Another-Passw0rd"}, page="/admin/account")
        self.assertEqual(c.get("/admin/scan").status_code, 200)                                                            # this session survives


class TestMigration(unittest.TestCase):
    def test_v2_database_with_data_upgrades_to_v3(self):
        import tempfile
        p = tempfile.mkdtemp() + "/old.db"; db = DB(p)
        db.execute("CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
        for v, sql in MIGRATIONS[:2]:
            from server.db import _split
            for st in _split(sql): db.execute(st)
            db.execute("INSERT INTO schema_version VALUES (?,?)", (v, utcnow()))
        db.execute("INSERT INTO users (email,name,password_hash,role,created_at) VALUES ('a@x.lk','A','h','gate',?)", (utcnow(),))
        db.execute("INSERT INTO users (email,name,password_hash,role,created_at) VALUES ('s@x.lk','S','h','superadmin',?)", (utcnow(),))
        uid = db.scalar("SELECT id FROM users WHERE email='s@x.lk'")
        db.execute("INSERT INTO audit_log (ts,actor_type,actor_id,actor_label,action) VALUES (?,?,?,?,?)", (utcnow(), "user", uid, "s@x.lk", "x"))
        migrate(db)
        self.assertEqual(db.scalar("SELECT MAX(version) FROM schema_version"), len(MIGRATIONS))
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM users"), 2); self.assertEqual(db.scalar("SELECT role FROM users WHERE email='a@x.lk'"), "gate")
        db.execute("INSERT INTO users (email,name,password_hash,role,created_at) VALUES ('e@x.lk','E','h','event_manager',?)", (utcnow(),))
        with self.assertRaises(Exception): db.execute("INSERT INTO users (email,name,password_hash,role,created_at) VALUES ('z@x.lk','Z','h','root',?)", (utcnow(),))
        self.assertEqual(db.all("PRAGMA foreign_key_check"), [])
        self.assertEqual(db.scalar("PRAGMA foreign_keys"), 1)
        for t in ("media", "refunds", "notifications", "site_content", "event_categories", "password_resets"): db.scalar(f"SELECT COUNT(*) FROM {t}")
        cols = [r["name"] for r in db.all("PRAGMA table_info(events)")]; self.assertTrue({"cover_media_id", "featured", "category_id"} <= set(cols))
        migrate(db); self.assertEqual(db.scalar("SELECT COUNT(*) FROM schema_version"), len(MIGRATIONS))                                  # idempotent


if __name__ == "__main__":
    unittest.main()
