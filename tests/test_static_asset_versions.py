from __future__ import annotations

import tempfile
import unittest
from pathlib import Path


class StaticAssetVersionTests(unittest.TestCase):
    def test_content_change_produces_new_reference_and_old_urls_revalidate(self):
        from app.static_assets import asset_cache_control, fingerprint_html

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            script = root / "client.js"
            script.write_text("old", encoding="utf-8")
            first = fingerprint_html('<script src="/static/client.js?v=manual"></script>', root)
            token = first.split("?v=", 1)[1].split('"', 1)[0]
            self.assertIn("immutable", asset_cache_control(root, "/static/client.js", token))
            script.write_text("updated content", encoding="utf-8")
            self.assertNotEqual(first, fingerprint_html('<script src="/static/client.js?v=manual"></script>', root))
            self.assertNotIn("immutable", asset_cache_control(root, "/static/client.js", token))

    def test_external_and_non_script_assets_keep_their_existing_urls(self):
        from app.static_assets import fingerprint_html

        with tempfile.TemporaryDirectory() as folder:
            original = '<a href="https://example.com/a.js">link</a><img src="/static/icon.png"><script src="/static/missing.js"></script>'
            self.assertEqual(fingerprint_html(original, Path(folder)), original)

    def test_other_query_parameters_survive_version_replacement(self):
        from app.static_assets import fingerprint_html

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "a.css").write_text("a{}", encoding="utf-8")
            result = fingerprint_html('<link href="/static/a.css?v=old&amp;theme=light">', root)
            self.assertIn("theme=light", result)
            self.assertNotIn("v=old", result)

    def test_paths_outside_static_directory_are_not_fingerprinted(self):
        from app.static_assets import asset_cache_control

        with tempfile.TemporaryDirectory() as folder:
            self.assertNotIn("immutable", asset_cache_control(Path(folder), "/static/../private.js", "anything"))


if __name__ == "__main__":
    unittest.main()
