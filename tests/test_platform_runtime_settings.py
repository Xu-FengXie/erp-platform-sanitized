from __future__ import annotations

import socket
import tempfile
import unittest
from pathlib import Path

import platform_service
import uvicorn


class PlatformRuntimeSettingsTests(unittest.TestCase):
    def test_candidate_port_can_keep_share_permissions_and_loopback_binding(self):
        parse = getattr(platform_service, "parse_runtime_args", None)
        self.assertIsNotNone(parse, "candidate runtime configuration is missing")
        args = parse(["--port", "18766", "--share", "--local-only"])
        self.assertTrue(args.share)
        self.assertTrue(args.local_only)
        with platform_service.bind_platform_listener(0, share=args.share, local_only=args.local_only) as listener:
            self.assertEqual(listener.getsockname()[0], "127.0.0.1")

    def test_legacy_share_port_keeps_readonly_mode(self):
        parse = getattr(platform_service, "parse_runtime_args", None)
        self.assertIsNotNone(parse)
        self.assertTrue(parse(["--port", "8766"]).share)
        self.assertFalse(parse(["--port", "8765"]).share)

    def test_log_configuration_has_size_and_count_limits(self):
        build = getattr(platform_service, "runtime_log_config", None)
        self.assertIsNotNone(build, "bounded runtime logging is missing")
        with tempfile.TemporaryDirectory() as folder:
            config = build(Path(folder) / "runtime.log")
        handler = config["handlers"]["file"]
        self.assertEqual(handler["class"], "logging.handlers.RotatingFileHandler")
        self.assertGreater(handler["maxBytes"], 0)
        self.assertLessEqual(handler["backupCount"], 5)

    def test_log_configuration_can_be_loaded_by_installed_uvicorn(self):
        with tempfile.TemporaryDirectory() as folder:
            config = platform_service.runtime_log_config(Path(folder) / "runtime.log")
            try:
                uvicorn.Config("app.main:app", log_config=config, use_colors=False)
            finally:
                import logging
                for handler in list(logging.getLogger().handlers):
                    handler.close()
                    logging.getLogger().removeHandler(handler)


if __name__ == "__main__":
    unittest.main()
