"""Homepage content: the home view has real sections below the hero, with honest fallbacks and no invented claims."""
import re, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ticketing import Base  # noqa: E402

IDS = ("home-intro", "home-events", "home-steps", "home-cta")


class TestHomepage(Base):
    def setUp(self):
        super().setUp()
        self.db.execute("UPDATE events SET published=0")  # each test starts with no public events

    def home(self):
        return self.app.test_client().get("/").get_data(as_text=True)

    def test_sections_exist_in_the_home_view(self):
        h = self.home()
        for i in IDS:
            self.assertRegex(h, r'<section class="section" id="%s" data-view="home"' % i)

    def test_no_events_shows_honest_panel_and_no_markers(self):
        h = self.home()
        self.assertIn("New events are on the way", h)
        self.assertNotIn("home-events-->", h)
        self.assertNotIn("<!--cms", h)

    def test_upcoming_events_replace_the_panel_with_book_buttons(self):
        eid, slug, cats = self.make_event(name="Home Gala", date="2030-05-10")
        h = self.home()
        seg = h[h.index('id="home-events"'):h.index('id="home-steps"')]
        self.assertIn("Home Gala", seg)
        self.assertIn('href="/tickets/%s">Book tickets' % slug, seg)
        self.assertNotIn("New events are on the way", seg)

    def test_event_names_are_escaped(self):
        self.make_event(name='Tom & "Jerry" Fest', date="2030-06-10")
        h = self.home()
        self.assertIn("Tom &amp; &quot;Jerry&quot; Fest", h)
        self.assertNotIn('Tom & "Jerry" Fest', h)

    def test_at_most_three_cards(self):
        for n in range(5):
            self.make_event(name=f"Many {n}", date=f"2030-0{n + 1}-10")
        h = self.home()
        seg = h[h.index('id="home-events"'):h.index('id="home-steps"')]
        self.assertLessEqual(len(re.findall(r'class="event-card ', seg)), 3)

    def test_home_text_is_editable_in_the_cms(self):
        from server.modules import cms
        for k in ("home.intro_title", "home.events_title", "home.steps_title", "home.cta_title", "home.cta_text"):
            self.assertIn(k, cms.META)
            self.assertEqual(cms.META[k][1], "home")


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
