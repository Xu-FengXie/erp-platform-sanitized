from pathlib import Path
import re
import unittest


PROJECT_DIR = Path(__file__).resolve().parents[1]


class ThemeHeaderUiTests(unittest.TestCase):
    def test_theme_toggle_uses_light_and_dark_mode_names(self):
        script = (PROJECT_DIR / "app" / "static" / "theme.js").read_text(encoding="utf-8")

        self.assertIn('dark ? "浅色模式" : "深色模式"', script)
        self.assertIn('dark ? "切换为浅色模式" : "切换为深色模式"', script)
        self.assertNotIn("日间模式", script)
        self.assertNotIn("夜间模式", script)

    def test_topbar_is_compact_and_sticky_across_pages(self):
        styles = (PROJECT_DIR / "app" / "static" / "styles.css").read_text(encoding="utf-8")
        final_rule = re.search(r"/\* Compact fixed page header\. \*/(?P<body>[\s\S]+)$", styles)

        self.assertIsNotNone(final_rule)
        body = final_rule.group("body")
        self.assertRegex(body, r"\.topbar\s*\{[\s\S]*position:\s*sticky")
        self.assertRegex(body, r"\.topbar\s*\{[\s\S]*top:\s*0")
        self.assertRegex(body, r"\.topbar\s*\{[\s\S]*min-height:\s*46px")
        self.assertRegex(body, r"\.topbar\s*\{[\s\S]*padding:\s*6px 14px")

    def test_all_table_headers_have_final_opaque_theme_colors(self):
        styles = (PROJECT_DIR / "app" / "static" / "styles.css").read_text(encoding="utf-8")
        final_layer = styles.split("/* Final table-header layer:", 1)[1]

        self.assertIn("--surface-soft: #eaf1f4;", final_layer)
        self.assertIn("--table-header-bg: #e8f0f3;", final_layer)
        self.assertIn("--table-header-bg: #1c283b;", final_layer)
        self.assertRegex(final_layer, r"table thead th,[\s\S]*background:\s*var\(--table-header-bg\) !important")
        self.assertRegex(final_layer, r"table thead th,[\s\S]*opacity:\s*1 !important")

    def test_kingdee_password_is_prompted_once_then_saved_password_is_reused(self):
        script = (PROJECT_DIR / "app" / "static" / "app.js").read_text(encoding="utf-8")
        main = (PROJECT_DIR / "app" / "main.py").read_text(encoding="utf-8")

        self.assertRegex(script, r"password_saved")
        self.assertRegex(script, r'prompt\("请输入金蝶BOS登录密码"')
        self.assertRegex(script, r"login_password:\s*loginPassword")
        self.assertRegex(main, r"save_kingdee_bos_password")
        self.assertRegex(main, r"load_saved_kingdee_bos_password")
        self.assertNotRegex(script, r'login_password\s*:\s*["\'][^"\']+["\']')
        self.assertNotRegex(main, r'DEFAULT_KINGDEE_PASSWORD\s*=\s*["\'][^"\']+["\']')


if __name__ == "__main__":
    unittest.main()
