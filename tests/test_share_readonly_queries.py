from __future__ import annotations

from pathlib import Path
import unittest


PROJECT = Path(__file__).resolve().parents[1]


class ShareReadonlyQueryUiTests(unittest.TestCase):
    def test_share_bom_query_uses_the_same_identity_row_as_bom_management(self):
        html = (PROJECT / "app" / "static" / "material_share.html").read_text(encoding="utf-8")
        script = (PROJECT / "app" / "static" / "material_share.js").read_text(encoding="utf-8")
        styles = (PROJECT / "app" / "static" / "styles.css").read_text(encoding="utf-8")
        self.assertIn('class="share-bom-identity-query"', html)
        self.assertIn('id="shareBomProductCodeInput"', html)
        self.assertIn('id="shareBomProductName"', html)
        self.assertIn('id="shareBomProductSpec"', html)
        self.assertIn('id="shareBomCodeInput"', html)
        self.assertIn('id="shareBomStatus"', html)
        self.assertNotIn('id="shareBomQueryInput"', html)
        self.assertIn('function matchingPublicBomSummary', script)
        self.assertIn('function selectPublicBomFromIdentity', script)
        self.assertIn('renderPublicBomIdentity', script)
        self.assertIn('.share-bom-identity-query {', styles)

    def test_share_bom_query_exposes_multilevel_comprehensive_and_export(self):
        html = (PROJECT / "app" / "static" / "material_share.html").read_text(encoding="utf-8")
        script = (PROJECT / "app" / "static" / "material_share.js").read_text(encoding="utf-8")
        backend = (PROJECT / "app" / "main.py").read_text(encoding="utf-8")
        self.assertIn('id="shareBomViewMultilevelBtn"', html)
        self.assertIn('id="shareBomViewComprehensiveBtn"', html)
        self.assertIn('id="shareBomExportBtn"', html)
        self.assertIn('function setPublicBomView', script)
        self.assertIn('view === "terminal"', script)
        self.assertIn('/api/public/boms/${encodeURIComponent(shareState.selectedBomCode)}/export', script)
        self.assertIn('publicBomView: "multilevel"', script)
        self.assertIn('rows = bom_summaries(session, include_pending=True)', backend)
        self.assertIn('view: str = "multilevel"', backend)
        self.assertIn('@app.get("/api/public/boms/{bom_code:path}/export")', backend)
        self.assertIn('path.startswith("/api/public/boms/")', backend)

    def test_share_query_shell_uses_remaining_height_for_detail_content(self):
        styles = (PROJECT / "app" / "static" / "styles.css").read_text(encoding="utf-8")
        self.assertIn(
            ".share-query-shell {",
            styles,
        )
        self.assertIn("display: flex;\n  flex-direction: column;", styles)
        self.assertIn(
            ".share-bom-query-layout .share-query-detail {\n  height: 100%;\n  max-height: none;",
            styles,
        )

    def test_share_allowlist_contains_readonly_query_routes(self):
        source = (PROJECT / "app" / "main.py").read_text(encoding="utf-8")
        self.assertIn('path == "/api/public/boms"', source)
        self.assertIn('path.startswith("/api/public/boms/")', source)


if __name__ == "__main__":
    unittest.main()
