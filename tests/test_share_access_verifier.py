import json
import os
import re
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PUBLIC_URL_PATTERN = re.compile(
    r"https://[a-z0-9.-]+\.[a-z]{2,}"
)


class ShareAccessVerifierTests(unittest.TestCase):
    def run_verifier(self, *extra_args):
        return subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ROOT / "verify_share_access.ps1"),
                *extra_args,
                "-AsJson",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )

    def test_verifier_confirms_local_and_named_lan_share(self):
        result = self.run_verifier("-SkipPublic")

        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["internal_url"], "http://materials.demo.invalid:8766/material-share")
        self.assertEqual(payload["checks"]["local"]["status"], 200)
        self.assertEqual(payload["checks"]["internal"]["status"], 200)
        self.assertEqual(
            payload["checks"]["internal"]["title"],
            "物料请购与新增编码申请",
        )

    def test_verifier_confirms_current_direct_public_share(self):
        result = self.run_verifier()

        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["public_url"].endswith("/material-share"))
        self.assertNotIn("/material-share/material-share", payload["public_url"])
        self.assertEqual(payload["checks"]["public"]["status"], 200)
        self.assertIn(
            payload["checks"]["public"]["mode"],
            {"application", "ngrok_notice"},
        )

    @unittest.skipUnless(
        os.environ.get("RUN_SHARE_RESTART_TEST") == "1",
        "set RUN_SHARE_RESTART_TEST=1 for the live tunnel restart check",
    )
    def test_tunnel_restart_refreshes_a_reachable_public_url(self):
        state_file = ROOT / "data" / "current_public_share_url.txt"
        old_match = PUBLIC_URL_PATTERN.search(
            state_file.read_text(encoding="utf-8-sig")
        )
        old_url = old_match.group(0) if old_match else ""

        stop_result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                (
                    "Get-CimInstance Win32_Process | "
                    "Where-Object { $_.Name -eq 'ngrok.exe' "
                    "-and $_.CommandLine -match '8766' } | "
                    "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
                ),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(stop_result.returncode, 0, stop_result.stderr)

        start_result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ROOT / "start_direct_share.ps1"),
            ],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=90,
            check=False,
        )
        self.assertEqual(
            start_result.returncode,
            0,
            "the direct tunnel startup script did not produce a public URL",
        )

        new_url = PUBLIC_URL_PATTERN.search(
            state_file.read_text(encoding="utf-8-sig"),
        ).group(0)
        self.assertTrue(new_url)
        if old_url.startswith("https://") and new_url.startswith("https://"):
            self.assertEqual(new_url, old_url)

        verify_result = self.run_verifier()
        self.assertEqual(
            verify_result.returncode,
            0,
            verify_result.stderr or verify_result.stdout,
        )


if __name__ == "__main__":
    unittest.main()
