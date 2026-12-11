"""Stage 7 QA regression tests: things found and fixed during the final quality pass."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ticketing import Base  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class TestStage7(Base):
    def test_long_event_names_keep_search_titles_short_and_consistent(self):
        long_name = "The Annual Colombo International Music and Cultural Festival Grand Finale Night"
        eid, slug, cats = self.make_event(name=long_name, date="2027-05-05", slug="long-name-night")
        html = self.app.test_client().get(f"/tickets/{slug}").get_data(as_text=True)
        title = re.search(r"<title>(.*?)</title>", html, re.S).group(1)
        og = re.search(r'<meta property="og:title" content="([^"]*)"', html).group(1)
        self.assertLessEqual(len(title), 70, title)
        self.assertIn("Tickets", title)
        self.assertEqual(title, og)                      # visible <title> and the social-preview title never disagree

    def test_short_event_names_keep_the_date_in_the_title(self):
        eid, slug, cats = self.make_event(name="Short Night", date="2027-06-06")
        html = self.app.test_client().get(f"/tickets/{slug}").get_data(as_text=True)
        title = re.search(r"<title>(.*?)</title>", html, re.S).group(1)
        self.assertIn("2027", title)
        self.assertLessEqual(len(title), 70)

    def test_order_refund_reaches_the_finance_ledger_immediately(self):
        # regression: admin_orders.order_refund did not call finance.safe_sync_order, so refunds only appeared after a page-view catch-up
        self.assertIn("safe_sync_order", (ROOT / "server/routes/admin_orders.py").read_text(encoding="utf-8"))

    def test_built_assets_contain_the_qa_fixes(self):
        css = (ROOT / "assets/css/site.min.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"main\{overflow-x:clip\}")                     # hero/section halos no longer widen the page on phones/tablets
        self.assertIn("data-earth-map", (ROOT / "assets/js/scene.min.js").read_text(encoding="utf-8"))   # optional texture is opt-in: no 404 per page view
        self.assertIn("hero-title", (ROOT / "assets/js/main.min.js").read_text(encoding="utf-8"))        # Home regains its level-1 heading after tab switches

    def test_finance_routes_module_is_present_and_registered(self):
        rules = {r.rule for r in self.app.url_map.iter_rules()}
        for r in ("/admin/finance", "/admin/finance/transactions", "/admin/finance/events", "/admin/finance/reports", "/admin/finance/new/<kind>",
                  "/admin/finance/t/<txn>", "/admin/finance/doc/<int:did>"):
            self.assertIn(r, rules)


def test_custom_inquiry_type_is_accepted():
    from server.routes import public
    assert "custom" in public.INQUIRY_TYPES
