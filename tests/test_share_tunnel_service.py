from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import unittest
from unittest.mock import patch

import share_tunnel_service as tunnel


class ShareTunnelServiceTests(unittest.TestCase):
    def test_preserves_fixed_domain_and_targets_readonly_share(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            exe = root / "Microsoft/WinGet/Packages/Ngrok.Ngrok_Test/ngrok.exe"
            exe.parent.mkdir(parents=True)
            exe.touch()
            state = root / "urls.txt"
            state.write_text("Internal: http://materials.demo.invalid:8766/material-share\nExternal: https://share.demo.test/material-share", encoding="utf-8")
            with patch.dict(tunnel.os.environ, {"LOCALAPPDATA": directory}), patch.object(tunnel, "STATE_FILE", state):
                args = tunnel.tunnel_command()
            self.assertEqual(args[:5], [str(exe), "http", "http://127.0.0.1:8766", "--url", "https://share.demo.test"])
            self.assertNotIn("8765", " ".join(args))

    def test_uses_regular_log_file_and_hidden_process_for_the_tunnel_lifetime(self):
        with TemporaryDirectory() as directory:
            log = Path(directory) / "tunnel.log"
            with patch.object(tunnel, "LOG_FILE", log), patch.object(tunnel, "tunnel_command", return_value=["ngrok", "http"]), \
                    patch.object(tunnel.subprocess, "run", return_value=subprocess.CompletedProcess([], 7)) as run:
                self.assertEqual(tunnel.run_tunnel(), 7)
            self.assertEqual(run.call_args.kwargs["stderr"], subprocess.STDOUT)
            self.assertNotEqual(run.call_args.kwargs["stdout"], subprocess.PIPE)
            self.assertEqual(run.call_args.kwargs["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.assertIn("exited code=7", log.read_text(encoding="utf-8"))

    def test_launch_error_is_logged_and_returns_failure_for_windows_restart(self):
        with TemporaryDirectory() as directory:
            log = Path(directory) / "tunnel.log"
            with patch.object(tunnel, "LOG_FILE", log), patch.object(tunnel, "tunnel_command", side_effect=ValueError("missing domain")):
                self.assertEqual(tunnel.run_tunnel(), 1)
            self.assertIn("missing domain", log.read_text(encoding="utf-8"))
