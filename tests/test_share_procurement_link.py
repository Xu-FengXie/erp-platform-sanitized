from html.parser import HTMLParser
from pathlib import Path
import unittest

from app.main import admin_table_model, app, share_readonly_allowed
from app.source_bindings import SOURCE_DEFINITIONS


class AnchorParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.anchors = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and "id" in attrs:
            self.anchors[attrs["id"]] = attrs


class ShareProcurementLinkTests(unittest.TestCase):
    def test_procurement_link_replaces_progress_workspace(self):
        static = Path(__file__).resolve().parents[1] / "app" / "static"
        html = (static / "material_share.html").read_text(encoding="utf-8")
        parser = AnchorParser()
        parser.feed(html)
        link = parser.anchors.get("shareProcurementLink", {})
        self.assertEqual(link.get("href"), "https://procurement.example.invalid/index.html")
        self.assertEqual(link.get("target"), "_blank")
        self.assertIn("noreferrer", link.get("rel", "").split())
        self.assertNotIn("shareMaterialProgress", html)
        self.assertIn('id="shareTrackDemandBtn"', html)
        self.assertNotIn("/api/public/material-progress", (static / "material_share.js").read_text(encoding="utf-8"))

    def test_legacy_progress_routes_and_source_are_retired(self):
        old_api = "/api/public/material-progress"
        self.assertFalse(any(getattr(route, "path", "").startswith(old_api) for route in app.routes))
        for method, path in [("GET", old_api), ("PUT", old_api + "/1"), ("DELETE", old_api + "/1")]:
            self.assertFalse(share_readonly_allowed(method, path))
        self.assertNotIn("material_progress", SOURCE_DEFINITIONS)
        self.assertIsNone(admin_table_model("material_progress"))
        self.assertIsNone(admin_table_model("material_progress_changes"))
        self.assertTrue(share_readonly_allowed("POST", "/api/public/demand-requests/track"))
