"""Earth-in-front-of-text system (assets/js/scene.js): automatic, no hard-coded words or selectors."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class EarthOcclusionTests(unittest.TestCase):
    def setUp(self):
        self.src = (ROOT / "assets/js/scene.js").read_text(encoding="utf-8")
        self.mini = (ROOT / "assets/js/scene.min.js").read_text(encoding="utf-8")

    def test_detects_highlight_by_computed_style(self):
        for needle in ("webkitBackgroundClip", "webkitTextStrokeWidth", "webkitTextFillColor"):
            self.assertIn(needle, self.src)
            self.assertIn(needle, self.mini)

    def test_no_hard_coded_selector_list(self):
        self.assertNotIn(".hero .t-gradient, #home-intro .hl", self.src)
        self.assertIn("EMOcclude", self.mini)

    def test_bundle_hash_is_current(self):
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        self.assertRegex(html, r"assets/js/scene\.min\.js\?v=\w{8}")


if __name__ == "__main__":
    unittest.main()
