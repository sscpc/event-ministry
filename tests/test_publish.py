"""Publishing the website to a static host, and the 'Book tickets' button on event cards. GitHub is faked: nothing leaves this machine."""
import hashlib, io, re, sys, unittest, zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ticketing import Base, token  # noqa: E402
from server.modules import site_publish as sp  # noqa: E402


class FakeGitHub:
    """Just enough of the Git Data API, with real blob hashing, so 'only changed files are committed' is really tested."""
    def __init__(self):
        self.blobs, self.tree, self.commits, self.n_blobs, self.log = {}, {}, [], 0, []
        self.head = "c0"; self.commits.append({"sha": "c0", "tree": "t0"}); self.trees = {"t0": {}}

    def __call__(self, method, url, token_, body=None):
        self.log.append((method, url)); assert token_ == "tok-123"
        p = url.split("/repos/")[1].split("/", 2)[2]
        if p.startswith("git/ref/heads/"):
            return {"object": {"sha": self.head}}
        if p.startswith("git/commits/"):
            c = next(x for x in self.commits if x["sha"] == p.split("/")[-1]); return {"tree": {"sha": c["tree"]}}
        if p.startswith("git/trees/"):
            t = self.trees[p.split("/")[2].split("?")[0]]; return {"tree": [{"path": k, "type": "blob", "sha": v} for k, v in t.items()]}
        if p == "git/blobs":
            import base64; data = base64.b64decode(body["content"]); sha = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
            self.blobs[sha] = data; self.n_blobs += 1; return {"sha": sha}
        if p == "git/trees":
            base = dict(self.trees[next(x["tree"] for x in self.commits if x["sha"] == self.head)]); [base.__setitem__(e["path"], e["sha"]) for e in body["tree"]]
            sha = "t%d" % len(self.trees); self.trees[sha] = base; return {"sha": sha}
        if p == "git/commits":
            sha = "c%d" % len(self.commits); self.commits.append({"sha": sha, "tree": body["tree"]}); return {"sha": sha}
        if p.startswith("git/refs/heads/"):
            self.head = body["sha"]; return {}
        raise AssertionError(p)

    @property
    def files(self):
        return {k: self.blobs[v] for k, v in self.trees[next(x["tree"] for x in self.commits if x["sha"] == self.head)].items()}


class TestBookButton(Base):
    def test_event_card_has_a_book_tickets_button(self):
        eid, slug, cats = self.make_event(name="Button Night", date="2027-06-12")
        html = self.app.test_client().get("/events").get_data(as_text=True)
        self.assertRegex(html, r'<a class="btn btn--primary event-card__cta" href="/tickets/%s">Book tickets' % re.escape(slug))
        self.assertIn("Button Night", html)


class TestPublish(Base):
    def setUp(self):
        super().setUp()
        c = self.cfg
        self._old = (c.publish_repo, c.publish_token, c.publish_branch, c.publish_path, c.static_app_url)
        c.publish_repo, c.publish_token, c.publish_branch, c.publish_path, c.static_app_url = "owner/site", "tok-123", "main", "", ""
        self.gh = FakeGitHub(); self.patch = mock.patch.object(sp, "_real_request", self.gh); self.patch.start()

    def tearDown(self):
        self.patch.stop(); c = self.cfg
        c.publish_repo, c.publish_token, c.publish_branch, c.publish_path, c.static_app_url = self._old

    def run_publish(self, c):
        t = token(c.get("/admin/publish").get_data(as_text=True))
        return c.post("/admin/publish/run", data={"csrf_token": t}, follow_redirects=True).get_data(as_text=True)

    def test_export_has_the_pages_images_and_no_private_things(self):
        eid, slug, cats = self.make_event(name="Export Night", date="2027-07-12")
        files = sp.build(self.cfg, self.db)
        for p in ("index.html", "about/index.html", "events/index.html", "services/index.html", "contact/index.html", "robots.txt", "sitemap.xml"):
            self.assertIn(p, files)
        ev = files["events/index.html"].decode()
        self.assertIn("Export Night", ev); self.assertIn("Book tickets", ev); self.assertNotIn("tok-123", ev)
        blob = b"".join(files.values()).decode("utf-8", "ignore")
        for bad in ("csrf", "password_hash", "scrypt:", "/admin/login", "secret"):
            self.assertNotIn(bad, blob.replace("secrets", ""), bad)

    def test_drafts_are_not_exported_until_published(self):
        su = self.login("super@x.lk")
        t = token(su.get("/admin/content").get_data(as_text=True))
        field = re.search(r'<input id="f-[\w.]+" name="([\w.]+)"', su.get("/admin/content").get_data(as_text=True))
        name = field.group(1)
        su.post("/admin/content", data={"csrf_token": t, "g": "home", name: "DRAFT-ONLY-TEXT-123"})
        self.assertNotIn(b"DRAFT-ONLY-TEXT-123", b"".join(sp.build(self.cfg, self.db).values()))
        su.post("/admin/content/publish", data={"csrf_token": token(su.get("/admin/content").get_data(as_text=True)), "g": "home"})
        self.assertIn(b"DRAFT-ONLY-TEXT-123", b"".join(sp.build(self.cfg, self.db).values()))

    def test_push_commits_once_then_only_what_changed(self):
        files = {"index.html": b"<h1>a</h1>", "about/index.html": b"<h1>b</h1>"}
        r1 = sp.push_to_github(self.cfg, files, "m")
        self.assertEqual(r1["changed"], 2); self.assertEqual(self.gh.files, files)
        n = len(self.gh.commits); r2 = sp.push_to_github(self.cfg, files, "m")
        self.assertEqual((r2["changed"], len(self.gh.commits)), (0, n))                          # nothing changed: no new commit
        files["about/index.html"] = b"<h1>b2</h1>"; blobs = self.gh.n_blobs
        r3 = sp.push_to_github(self.cfg, files, "m")
        self.assertEqual((r3["changed"], self.gh.n_blobs - blobs), (1, 1))
        self.cfg.publish_path = "public"; sp.push_to_github(self.cfg, {"index.html": b"x"}, "m")
        self.assertIn("public/index.html", self.gh.files)

    def test_errors_are_readable_and_never_contain_the_token(self):
        def boom(*a, **k): raise sp.PublishError("GitHub refused the token (expired or wrong).")
        with mock.patch.object(sp, "_real_request", boom):
            su = self.login("super@x.lk"); out = self.run_publish(su)
        self.assertIn("Publishing failed", out); self.assertNotIn("tok-123", out)
        self.cfg.publish_token = ""
        with self.assertRaises(sp.PublishError): sp.push_to_github(self.cfg, {"a": b"b"}, "m")

    def test_admin_flow_publish_status_and_audit(self):
        su = self.login("super@x.lk")
        page = su.get("/admin/publish").get_data(as_text=True)
        self.assertIn("Changes waiting", page); self.assertIn("owner/site", page); self.assertNotIn("tok-123", page)
        out = self.run_publish(su)
        self.assertIn("Published", out); self.assertIn("Up to date", out)
        self.assertIn("index.html", self.gh.files)
        out2 = self.run_publish(su); self.assertIn("already matches", out2)
        self.make_event(name="After Publish Night", date="2027-08-14")                              # a change made in admin
        self.assertIn("Changes waiting", su.get("/admin/publish").get_data(as_text=True))
        self.assertTrue(self.db.one("SELECT 1 FROM audit_log WHERE action='site.published'"))

    def test_not_configured_and_permissions(self):
        self.cfg.publish_repo = ""
        su = self.login("super@x.lk"); out = self.run_publish(su)
        self.assertIn("not set up", out); self.assertEqual(self.gh.log, [])
        for who in ("gate@x.lk", "fin@x.lk"):
            c = self.login(who)
            self.assertEqual(c.get("/admin/publish").status_code, 403); self.assertEqual(c.get("/admin/publish/export").status_code, 403)
        anon = self.app.test_client()
        self.assertEqual(anon.get("/admin/publish").status_code, 302)
        self.assertEqual(anon.post("/admin/publish/run", data={}).status_code, 400)               # no CSRF token

    def test_zip_download(self):
        su = self.login("super@x.lk")
        r = su.get("/admin/publish/export")
        self.assertEqual(r.mimetype, "application/zip")
        z = zipfile.ZipFile(io.BytesIO(r.data)); self.assertIn("index.html", z.namelist()); self.assertIn("events/index.html", z.namelist())

    def test_static_app_url_is_written_into_the_pages(self):
        self.cfg.static_app_url = "https://tickets.example.com"
        html = sp.build(self.cfg, self.db)["index.html"].decode()
        self.assertIn('name="em-app-url" content="https://tickets.example.com"', html)


if __name__ == "__main__":
    unittest.main()
