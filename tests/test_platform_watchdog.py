import io
import http.client
from concurrent.futures import ThreadPoolExecutor
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

import platform_watchdog


class PlatformWatchdogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.state_file = self.root / "data" / "platform-watchdog-8766.json"
        for name, value in (
            ("STATE_DIRECTORY", self.state_file.parent),
            ("LOG_FILE", self.root / "logs" / "watchdog.log"),
            ("RECOVERY_LOG", self.root / "logs" / "recovery.log"),
        ):
            patcher = patch.object(platform_watchdog, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        # Block real subprocesses/network even if a regression takes a wrong branch.
        self.run = self.enterContext(patch.object(
            platform_watchdog.subprocess, "run",
            return_value=subprocess.CompletedProcess([], 0),
        ))
        self.http = self.enterContext(patch.object(platform_watchdog.urllib.request, "build_opener"))
        self.system = self.enterContext(patch.object(
            platform_watchdog, "running_as_system", return_value=False, create=True,
        ))
        self.now = 1000.0
        self.live = {8765: {"status": "ok", "uptime_seconds": 1000},
                     8766: {"status": "ok", "uptime_seconds": 1000}}
        self.ready = True
        self.requests = []

        def open_response(url, timeout):
            self.requests.append(url)
            port = int(url.split(":")[2].split("/")[0])
            if url.endswith("/health/live"):
                payload = self.live[port]
                if payload is None:
                    raise TimeoutError("temporary timeout")
            elif url.endswith("/health/ready"):
                if not self.ready:
                    raise urllib.error.HTTPError(url, 503, "not ready", {}, None)
                payload = {"status": "ready"}
            else:
                raise AssertionError(f"Business page must not be probed: {url}")
            response = io.BytesIO(json.dumps(payload).encode())
            response.status = 200
            return response

        self.http.return_value.open.side_effect = open_response

    def tick(self, at, ports=None):
        self.now = float(at)
        # Also works against the old stateless implementation for the red run.
        if hasattr(platform_watchdog, "time"):
            with patch.object(platform_watchdog.time, "time", return_value=self.now):
                platform_watchdog.main() if ports is None else platform_watchdog.main(ports)
        else:
            platform_watchdog.main() if ports is None else platform_watchdog.main(ports)

    def state(self, port=8766):
        path = self.state_file.with_name(f"platform-watchdog-{port}.json")
        return json.loads(path.read_text(encoding="utf-8"))

    def logs(self):
        return platform_watchdog.LOG_FILE.read_text(encoding="utf-8")

    def prime(self):
        self.tick(1000)
        self.run.reset_mock()

    def fail_share(self):
        self.live[8766] = None
        for at in (1020, 1040, 1060):
            self.tick(at)

    def test_only_loopback_health_routes_are_probed_with_proxy_disabled(self):
        self.tick(1000)
        self.assertEqual(set(self.requests), {
            "http://127.0.0.1:8765/health/live", "http://127.0.0.1:8765/health/ready",
            "http://127.0.0.1:8766/health/live", "http://127.0.0.1:8766/health/ready",
        })
        for call in self.http.call_args_list:
            self.assertTrue(any(isinstance(handler, platform_watchdog.urllib.request.ProxyHandler)
                                and handler.proxies == {} for handler in call.args))
        self.run.assert_not_called()

    def test_single_timeout_then_success_resets_failure_streak(self):
        self.prime()
        self.live[8766] = None
        self.tick(1020)
        self.assertEqual(self.state()["consecutive_failures"], 1)
        self.live[8766] = {"status": "ok", "uptime_seconds": 1040}
        self.tick(1040)
        self.assertEqual(self.state()["consecutive_failures"], 0)
        self.live[8766] = None
        self.tick(1060)
        self.tick(1080)
        self.run.assert_not_called()

    def test_three_persistent_failures_recover_only_failed_port(self):
        self.prime()
        self.live[8766] = None
        self.tick(1020)
        self.tick(1040)
        self.run.assert_not_called()
        self.tick(1060)
        self.run.assert_called_once()
        args = self.run.call_args.args[0]
        self.assertEqual(args[args.index("-Ports") + 1:], ["8766"])
        self.assertEqual(self.state()["consecutive_failures"], 0)
        self.assertEqual(self.state()["last_recovery_at"], 1060)

    def test_successful_recovery_is_verified_and_resets_failure_streak(self):
        self.prime()

        def recover(*args, **kwargs):
            self.live[8766] = {"status": "ok", "uptime_seconds": 0}
            return subprocess.CompletedProcess([], 0)

        self.run.side_effect = recover
        self.fail_share()
        self.assertIn("Recovery verified for ports: 8766.", self.logs())
        self.assertEqual(self.state()["consecutive_failures"], 0)
        self.tick(1080)
        self.assertEqual(self.state()["consecutive_failures"], 0)

    def test_first_unreachable_observation_gets_120_second_grace(self):
        self.live[8766] = None
        for at in (1000, 1020, 1040, 1119):
            self.tick(at)
        self.run.assert_not_called()
        self.tick(1120)
        self.run.assert_called_once()

    def test_new_process_uptime_grants_only_remaining_startup_grace(self):
        self.prime()
        self.live[8766] = {"status": "ok", "uptime_seconds": 10}
        self.tick(1010)
        self.live[8766] = None
        for at in (1030, 1050, 1070, 1119):
            self.tick(at)
        self.run.assert_not_called()
        self.tick(1120)
        self.run.assert_called_once()

    def test_failed_recovery_is_backed_off_for_300_seconds(self):
        self.prime()
        self.fail_share()
        for at in (1180, 1200, 1220, 1359):
            self.tick(at)
        self.run.assert_called_once()
        self.tick(1360)
        self.assertEqual(self.run.call_count, 2)

    def test_backoff_survives_healthy_checks_and_later_failure(self):
        self.prime()
        self.fail_share()
        self.live[8766] = {"status": "ok", "uptime_seconds": 1000}
        self.tick(1080)
        self.live[8766] = None
        for at in (1200, 1220, 1240, 1359):
            self.tick(at)
        self.run.assert_called_once()

    def test_backoff_starts_after_slow_recovery_finishes(self):
        self.prime()

        def slow_recovery(*args, **kwargs):
            self.now = 1200.0
            return subprocess.CompletedProcess([], 1)

        self.run.side_effect = slow_recovery
        with patch.object(platform_watchdog.time, "time", side_effect=lambda: self.now):
            self.live[8766] = None
            for at in (1020, 1040, 1060):
                self.now = float(at)
                platform_watchdog.main()
        self.assertEqual(self.state()["last_recovery_at"], 1200)
        self.tick(1499)
        self.run.assert_called_once()

    def test_legacy_future_recovery_timestamp_has_bounded_backoff_after_rollback(self):
        self.state_file.parent.mkdir(parents=True)
        self.state_file.write_text(json.dumps({
            "consecutive_failures": 2, "startup_grace_until": 10000,
            "last_recovery_at": 9000,
        }), encoding="utf-8")
        self.live[8766] = None
        self.tick(1000, [8766])
        self.assertEqual(self.state()["consecutive_failures"], 1)
        self.assertEqual(self.state()["startup_grace_until"], 1120)
        self.assertEqual(self.state()["last_recovery_at"], 1000)
        for at in (1020, 1040, 1119, 1120, 1299):
            self.tick(at, [8766])
        self.run.assert_not_called()
        self.tick(1300, [8766])
        self.run.assert_called_once()

    def test_legacy_future_grace_restarts_streak_and_requires_three_new_failures(self):
        self.state_file.parent.mkdir(parents=True)
        self.state_file.write_text(json.dumps({
            "consecutive_failures": 2, "startup_grace_until": 10000,
            "last_recovery_at": None,
        }), encoding="utf-8")
        self.live[8766] = None
        self.tick(1000, [8766])
        self.assertEqual(self.state()["consecutive_failures"], 1)
        self.assertEqual(self.state()["startup_grace_until"], 1120)
        self.tick(1120, [8766])
        self.run.assert_not_called()
        self.tick(1140, [8766])
        self.run.assert_called_once()

    def test_observed_clock_rollback_grants_full_new_grace_and_resets_streak(self):
        self.prime()
        self.live[8766] = None
        self.tick(1020, [8766])
        self.tick(1040, [8766])
        self.assertEqual(self.state()["consecutive_failures"], 2)
        self.tick(900, [8766])
        self.assertEqual(self.state()["consecutive_failures"], 1)
        self.assertEqual(self.state()["startup_grace_until"], 1020)
        for at in (920, 940, 1000, 1019):
            self.tick(at, [8766])
        self.run.assert_not_called()
        self.tick(1020, [8766])
        self.run.assert_called_once()

    def test_rollback_during_recovery_bounds_backoff_from_completion_clock(self):
        self.prime()

        def recovery(*args, **kwargs):
            self.now = 500.0
            return subprocess.CompletedProcess([], 1)

        self.run.side_effect = recovery
        with patch.object(platform_watchdog.time, "time", side_effect=lambda: self.now):
            self.live[8766] = None
            for at in (1020, 1040, 1060):
                self.now = float(at)
                platform_watchdog.main([8766])
        self.assertEqual(self.state()["last_recovery_at"], 500)
        self.assertEqual(self.state()["startup_grace_until"], 620)
        self.assertEqual(self.state()["last_observed_at"], 500)
        self.run.side_effect = None
        for at in (520, 540, 560, 620, 799):
            self.tick(at, [8766])
        self.run.assert_called_once()
        self.tick(800, [8766])
        self.assertEqual(self.run.call_count, 2)

    def test_legacy_valid_state_preserves_streak_and_recovery_time(self):
        self.state_file.parent.mkdir(parents=True)
        self.state_file.write_text(json.dumps({
            "consecutive_failures": 2, "startup_grace_until": 900,
            "last_recovery_at": 800,
        }), encoding="utf-8")
        self.live[8766] = None
        self.tick(1000, [8766])
        self.assertEqual(self.state()["consecutive_failures"], 3)
        self.assertEqual(self.state()["last_recovery_at"], 800)
        self.run.assert_not_called()
        self.tick(1100, [8766])
        self.run.assert_called_once()

    def test_ready_503_only_logs_and_does_not_restart_live_process(self):
        self.ready = False
        for at in (1000, 1020, 1040, 1200):
            self.tick(at)
        self.run.assert_not_called()
        self.assertEqual(self.state()["consecutive_failures"], 0)
        self.assertIn("not ready", self.logs().lower())

    def test_bad_state_json_or_schema_is_rebuilt_with_grace(self):
        for content in (
            '{broken', '[]', '{"consecutive_failures":"bad"}',
            '{"consecutive_failures":2,"startup_grace_until":0}',
            json.dumps({"consecutive_failures": 2, "startup_grace_until": 10 ** 1000,
                        "last_recovery_at": None}),
        ):
            with self.subTest(content=content):
                self.state_file.parent.mkdir(parents=True, exist_ok=True)
                self.state_file.write_text(content, encoding="utf-8")
                self.live[8766] = None
                self.tick(1000)
                self.assertEqual(self.state()["consecutive_failures"], 1)
                self.run.assert_not_called()

    def test_state_is_replaced_atomically_in_same_directory(self):
        original_replace = os.replace
        replacements = []

        def replace(source, destination):
            self.assertEqual(Path(source).parent, self.state_file.parent)
            self.assertNotEqual(Path(source), self.state_file)
            json.loads(Path(source).read_text(encoding="utf-8"))
            replacements.append(destination)
            return original_replace(source, destination)

        with patch.object(os, "replace", side_effect=replace):
            self.tick(1000, [8766])
        self.assertEqual(replacements, [self.state_file])
        self.assertEqual(list(self.state_file.parent.iterdir()), [self.state_file])

    def test_state_write_failure_prevents_recovery_and_preserves_previous_state(self):
        self.prime()
        self.live[8766] = None
        self.tick(1020)
        self.tick(1040)
        previous = self.state_file.read_bytes()
        with patch.object(os, "replace", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.tick(1060)
        self.run.assert_not_called()
        self.assertEqual(self.state_file.read_bytes(), previous)
        self.assertEqual(set(self.state_file.parent.iterdir()), {
            self.state_file, self.state_file.with_name("platform-watchdog-8765.json"),
        })

    def test_explicit_ports_do_not_probe_or_update_main_port(self):
        for at in (1000, 1020, 1040, 1120):
            self.live[8766] = None
            self.tick(at, [8766])
        self.assertTrue(self.requests)
        self.assertTrue(all(":8766/" in url for url in self.requests))
        self.assertFalse(self.state_file.with_name("platform-watchdog-8765.json").exists())
        args = self.run.call_args.args[0]
        self.assertEqual(args[args.index("-Ports") + 1:], ["8766"])

    def test_concurrent_watchers_keep_both_port_states(self):
        barrier = threading.Barrier(2)
        open_response = self.http.return_value.open.side_effect

        def simultaneous_live_check(url, timeout):
            if url.endswith("/health/live"):
                barrier.wait(timeout=5)
            return open_response(url, timeout)

        self.http.return_value.open.side_effect = simultaneous_live_check
        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = [workers.submit(platform_watchdog.main, [port]) for port in (8765, 8766)]
            for future in futures:
                future.result(timeout=10)
        self.assertEqual(self.state(8765)["consecutive_failures"], 0)
        self.assertEqual(self.state(8766)["consecutive_failures"], 0)

    def test_share_checks_preserve_main_state_bytes(self):
        self.tick(1000, [8765])
        main_path = self.state_file.with_name("platform-watchdog-8765.json")
        previous = main_path.read_bytes()
        self.tick(1020, [8766])
        self.assertEqual(main_path.read_bytes(), previous)

    def test_system_context_never_recovers_main_even_with_default_ports(self):
        self.system.return_value = True
        self.live = {8765: None, 8766: None}
        for at in (1000, 1020, 1040, 1120):
            self.tick(at)
        self.run.assert_called_once()
        args = self.run.call_args.args[0]
        self.assertEqual(args[args.index("-Ports") + 1:], ["8766"])

    def test_recovery_is_only_reported_after_liveness_verification(self):
        self.assertTrue(platform_watchdog.restart_platform([8766]))
        self.assertEqual(self.requests, ["http://127.0.0.1:8766/health/live"])
        self.assertIn("Recovery verified for ports: 8766.", self.logs())
        kwargs = self.run.call_args.kwargs
        self.assertEqual(kwargs["stderr"], subprocess.STDOUT)
        self.assertEqual(kwargs["timeout"], 150)
        self.assertNotEqual(kwargs["stdout"], subprocess.PIPE)
        self.assertTrue(kwargs["stdout"].closed)

    def test_stuck_recovery_has_deadline_and_does_not_claim_success(self):
        self.run.side_effect = subprocess.TimeoutExpired("powershell", 150)
        self.assertFalse(platform_watchdog.restart_platform([8766]))
        self.assertEqual(self.requests, [])
        self.assertIn("timed out", self.logs())
        self.assertNotIn("Recovery verified", self.logs())

    def test_recovery_launch_error_is_logged(self):
        self.run.side_effect = OSError("not found")
        self.assertFalse(platform_watchdog.restart_platform([8766]))
        self.assertIn("not found", self.logs())

    def test_startup_failure_does_not_claim_recovery(self):
        self.run.return_value = subprocess.CompletedProcess([], 1, stderr=b"port unavailable")
        self.assertFalse(platform_watchdog.restart_platform([8765, 8766]))
        self.assertEqual(self.requests, [])
        self.assertIn("Recovery failed", self.logs())
        self.assertIn("port unavailable", self.logs())

    def test_listening_but_unresponsive_is_not_reported_as_recovered(self):
        self.live[8766] = None
        self.assertFalse(platform_watchdog.restart_platform([8766]))
        self.assertIn("Recovery pending for ports: 8766.", self.logs())
        self.assertNotIn("Recovery verified", self.logs())

    def test_http_200_with_wrong_json_is_not_liveness(self):
        for payload in (
            {"status": "ready"}, {"status": "ok"},
            {"status": "ok", "uptime_seconds": -1},
            {"status": "ok", "uptime_seconds": 10 ** 1000},
        ):
            with self.subTest(payload=payload):
                self.live[8766] = payload
                self.assertFalse(platform_watchdog.restart_platform([8766]))
        self.assertNotIn("Recovery verified", self.logs())

    def test_truncated_http_response_counts_as_one_failure(self):
        self.prime()
        self.http.return_value.open.side_effect = http.client.IncompleteRead(b'{"status":')
        self.tick(1020, [8766])
        self.assertEqual(self.state()["consecutive_failures"], 1)
        self.run.assert_not_called()

    def test_cli_passes_explicit_ports_and_keeps_compatible_default(self):
        for arguments, ports in (([], None), (["--ports", "8765"], [8765]),
                                 (["--ports", "8766"], [8766]),
                                 (["--ports", "8765", "8766"], [8765, 8766])):
            with self.subTest(arguments=arguments), patch.object(sys, "argv", ["watchdog", *arguments]), \
                    patch.object(platform_watchdog, "main") as main:
                platform_watchdog.cli()
                main.assert_called_once_with(ports)

    def test_invalid_cli_ports_are_rejected_before_any_probe(self):
        with patch.object(sys, "argv", ["watchdog", "--ports", "1234"]), \
                patch.object(sys, "stderr", io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                platform_watchdog.cli()
        self.assertEqual(error.exception.code, 2)
        self.assertEqual(self.requests, [])
        self.run.assert_not_called()

    def test_system_context_rejects_direct_main_recovery(self):
        self.system.return_value = True
        self.assertFalse(platform_watchdog.restart_platform([8765]))
        self.run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
