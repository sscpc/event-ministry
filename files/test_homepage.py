"""Homepage content: the home view has real sections below the hero, with honest fallbacks and no invented claims."""
import re, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ticketing import Base  # noqa: E402

IDS = ("home-about", "home-services", "home-work", "home-approach", "home-why", "home-cta")


def seg(h, start, end):
    return h[h.index(f'id="{start}"'):h.index(f'id="{end}"')]


class TestHomepage(Base):
    def setUp(self):
        super().setUp()
        self.db.execute("UPDATE events SET published=0, featured=0")  # each test starts with no public events
        self.db.execute("DELETE FROM partners")

    def home(self):
        return self.app.test_client().get("/").get_data(as_text=True)

    # ---- structure & copy
    def test_sections_exist_in_order_in_the_home_view(self):
        h = self.home()
        pos = [h.index('<section class="hero" id="home" data-view="home"')]
        for i in IDS:
            self.assertRegex(h, r'<section class="section" id="%s" data-view="home"' % i)
            pos.append(h.index(f'id="{i}"'))
        self.assertEqual(pos, sorted(pos))

    def test_hero_headline_and_buttons(self):
        h = self.home()
        hero = seg(h, "home", "home-about")
        self.assertIn("Beyond Events.", hero)
        self.assertIn('<span class="t-gradient">Experiences.</span>', hero)
        self.assertRegex(hero, r'href="/#home-work">Explore Our Work')
        self.assertRegex(hero, r'href="/contact" data-topic="general">Start a Conversation')
        self.assertIn('<canvas id="earth"', h)                                  # 3D scene + scripts kept
        self.assertIn("assets/js/earth3d.min.js", h)
        self.assertEqual(len(re.findall(r"<h1[ >]", h)), 1)

    def test_about_links_to_about_us(self):
        self.assertIn('href="/about">More about Event Ministry', seg(self.home(), "home-about", "home-services"))

    def test_what_we_do_lists_the_eight_services(self):
        s = seg(self.home(), "home-services", "home-work")
        for name in ("Event Planning", "Event Management", "Event Production", "Corporate Events", "Entertainment",
                     "Creative Direction", "Digital Ticketing", "Event Marketing"):
            self.assertIn(f">{name}</h3>", s)
        self.assertEqual(len(re.findall(r'class="service-index__item"', s)), 8)

    def test_approach_is_five_ordered_stages(self):
        s = seg(self.home(), "home-approach", "home-why")
        names = re.findall(r'<h3 class="step__title">([^<]+)</h3>', s)
        self.assertEqual(names, ["Concept", "Planning", "Coordination", "Execution", "Experience"])
        self.assertIn('<ol class="steps steps--five">', s)

    def test_why_lists_five_values(self):
        s = seg(self.home(), "home-why", "home-cta")
        for v in ("Creativity", "Professionalism", "Innovation", "Collaboration", "Attention to detail"):
            self.assertIn(f"<b>{v}</b>", s)

    def test_final_cta_points_to_contact(self):
        s = self.home()
        s = s[s.index('id="home-cta"'):s.index("</section>", s.index('id="home-cta"'))]
        self.assertIn('href="/contact" data-topic="organize">Contact Event Ministry', s)

    def test_no_invented_figures_or_sample_projects(self):
        h = self.home()
        home = h[h.index('id="home"'):h.index('id="about"')]
        self.assertNotIn('class="stat', home)
        self.assertNotIn("Sample", home)
        self.assertNotIn("Beyond The Ordinary", home)
        self.assertNotRegex(re.sub(r"<[^>]+>", " ", home), r"\d+\s*(\+|%|clients|events delivered|years)")

    # ---- featured experiences
    def test_nothing_to_feature_shows_honest_panel_and_no_markers(self):
        h = self.home()
        self.assertIn("Our featured work is on its way", h)
        for m in ("<!--cms", "<!--home-", "<!--/home-"):
            self.assertNotIn(m, h)

    def test_upcoming_events_fill_in_when_nothing_is_featured(self):
        eid, slug, cats = self.make_event(name="Home Gala", date="2030-05-10")
        s = seg(self.home(), "home-work", "home-approach")
        self.assertIn("Home Gala", s)
        self.assertIn('href="/tickets/%s">Book tickets' % slug, s)
        self.assertIn("projects--n1", s)
        self.assertNotIn("Our featured work is on its way", s)

    def test_featured_events_take_priority_and_past_ones_are_labelled(self):
        self.make_event(name="Plain Upcoming", date="2030-03-10")
        f1, s1, _ = self.make_event(name="Feature Next", date="2030-04-10")
        f2, s2, _ = self.make_event(name="Feature Past", date="2030-04-12")
        self.db.execute("UPDATE events SET featured=1 WHERE id IN (?,?)", (f1, f2))
        self.db.execute("UPDATE events SET event_date='2024-02-02' WHERE id=?", (f2,))
        s = seg(self.home(), "home-work", "home-approach")
        self.assertNotIn("Plain Upcoming", s)
        self.assertLess(s.index("Feature Next"), s.index("Feature Past"))
        self.assertIn("Past event", s)
        self.assertIn('href="/tickets/%s">View event' % s2, s)
        self.assertIn('href="/tickets/%s">Book tickets' % s1, s)
        self.assertIn("projects--n2", s)

    def test_drafts_are_never_featured(self):
        eid, slug, _ = self.make_event(name="Secret Draft", date="2030-08-10")
        self.db.execute("UPDATE events SET published=0, featured=1 WHERE id=?", (eid,))
        self.assertNotIn("Secret Draft", self.home())

    def test_event_names_are_escaped(self):
        self.make_event(name='Tom & "Jerry" Fest', date="2030-06-10")
        h = self.home()
        self.assertIn("Tom &amp; &quot;Jerry&quot; Fest", h)
        self.assertNotIn('Tom & "Jerry" Fest', h)

    def test_at_most_three_cards(self):
        for n in range(5):
            self.make_event(name=f"Many {n}", date=f"2030-0{n + 1}-10")
        s = seg(self.home(), "home-work", "home-approach")
        self.assertEqual(len(re.findall(r'<article class="project', s)), 3)
        self.assertIn("projects--n3", s)

    # ---- partners (verified only)
    def add_partner(self, name="Acme Sound", verified=1, active=1, url="", order=0):
        from server.db import utcnow
        self.db.execute("INSERT INTO partners (name,website_url,verified,verified_by,verified_at,verification_note,active,sort_order,created_at,updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?)", (name, url, verified, "t" if verified else None, utcnow() if verified else None,
                                                          "test", active, order, utcnow(), utcnow()))

    def test_partners_section_is_removed_without_verified_partners(self):
        self.add_partner("Unverified Co", verified=0)
        self.add_partner("Hidden Co", verified=1, active=0)
        h = self.home()
        self.assertNotIn('id="home-partners"', h)
        self.assertNotIn("Unverified Co", h)
        self.assertNotIn("Hidden Co", h)

    def test_only_verified_partners_are_shown_escaped_and_ordered(self):
        self.add_partner("Zeta <Lights>", url="https://zeta.example", order=2)
        self.add_partner("Alpha Stage", order=1)
        self.add_partner("Not Yet", verified=0)
        h = self.home()
        s = h[h.index('id="home-partners"'):h.index('id="home-cta"')]
        self.assertIn("Zeta &lt;Lights&gt;", s)
        self.assertNotIn("Not Yet", s)
        self.assertLess(s.index("Alpha Stage"), s.index("Zeta"))
        self.assertIn('href="https://zeta.example" rel="noopener" target="_blank"', s)
        self.assertEqual(len(re.findall(r'<li class="partner glass"', s)), 2)

    def test_admin_partner_rules(self):
        c = self.login("admin@x.lk")
        self.post(c, "/admin/partners", {"name": "Bad Link", "website_url": "javascript:alert(1)", "active": "1"}, "/admin/partners")
        self.post(c, "/admin/partners", {"name": "No Note", "verified": "1", "active": "1"}, "/admin/partners")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM partners"), 0)
        self.post(c, "/admin/partners", {"name": "Fresh Partner", "active": "1"}, "/admin/partners")
        row = self.db.one("SELECT * FROM partners WHERE name='Fresh Partner'")
        self.assertEqual(row["verified"], 0)                                      # new partners start unverified
        self.assertNotIn("Fresh Partner", self.home())
        self.post(c, f"/admin/partners/{row['id']}", {"name": "Fresh Partner", "verified": "1", "verification_note": "Signed letter, March", "active": "1"}, "/admin/partners")
        row = self.db.one("SELECT * FROM partners WHERE id=?", (row["id"],))
        self.assertEqual((row["verified"], row["verified_by"]), (1, "admin@x.lk"))
        self.assertIn("Fresh Partner", self.home())
        self.assertTrue(self.db.scalar("SELECT COUNT(*) FROM audit_log WHERE action='partner.verified'"))
        gate = self.login("gate@x.lk")
        self.assertEqual(gate.get("/admin/partners").status_code, 403)

    # ---- CMS
    def test_every_home_field_is_described_and_defaults_fit(self):
        from server.modules import cms
        html = (Path(__file__).resolve().parent.parent / "index.html").read_text(encoding="utf-8")
        flds = [f for f in cms.fields(html) if f["key"].startswith(("hero.", "home."))]
        self.assertGreaterEqual(len(flds), 60)
        for f in flds:
            self.assertIn(f["key"], cms.META, f["key"])
            self.assertEqual(f["group"], "home")
            self.assertLessEqual(len(f["default"]), f["max"], f["key"])

    def test_home_text_is_editable_and_published_through_the_cms(self):
        c = self.login("admin@x.lk")
        self.post(c, "/admin/content", {"g": "home", "home.service_1_title": "Planning & Design"}, "/admin/content?g=home")
        self.assertIn(">Event Planning</h3>", self.home())                     # draft is not live
        self.post(c, "/admin/content/publish", {"g": "home"}, "/admin/content?g=home")
        h = self.home()
        self.assertIn(">Planning &amp; Design</h3>", h)
        self.post(c, "/admin/content", {"g": "home", "home.service_1_title": ""}, "/admin/content?g=home")
        self.post(c, "/admin/content/publish", {"g": "home"}, "/admin/content?g=home")
        self.assertIn(">Event Planning</h3>", self.home())


class TestAnnouncementPost(Base):
    def setUp(self):
        super().setUp()
        self.db.execute("DELETE FROM announcements")

    def announce(self, msg, label="", url=""):
        c = self.login("admin@x.lk")
        r = self.post(c, "/admin/announcements", {"message": msg, "link_label": label, "link_url": url, "active": "1"}, "/admin/announcements")
        self.assertIn(r.status_code, (200, 302))

    def home(self):
        return self.app.test_client().get("/").get_data(as_text=True)

    def test_plain_announcement_is_a_post_card_with_badge_and_dismiss(self):
        self.announce("Early-bird tickets are on sale", "Get tickets", "/tickets")
        h = self.home()
        self.assertIn('class="announce glass"', h)
        self.assertIn("announce__badge", h)
        self.assertIn("Early-bird tickets are on sale", h)
        self.assertIn('class="btn btn--primary announce__btn" href="/tickets"', h)
        self.assertIn("announce__close", h)

    def test_announcement_linking_to_an_event_is_labelled_new_event(self):
        eid, slug, cats = self.make_event(name="Post Night", date="2030-07-10")
        self.announce("Post Night is open", "Book now", f"/tickets/{slug}")
        h = self.home()
        self.assertIn("New event", h)
        self.assertIn(f'href="/tickets/{slug}"', h)

    def test_announcement_text_is_escaped(self):
        self.announce('Sale <b>now</b> & "more"')
        h = self.home()
        self.assertIn("Sale &lt;b&gt;now&lt;/b&gt; &amp; &#34;more&#34;", h.replace("&quot;", "&#34;"))


if __name__ == "__main__":
    unittest.main()
