from __future__ import annotations

import threading
import importlib.util
import unittest
from unittest.mock import patch

from app import time_utils


class NetworkTimeAsyncTests(unittest.TestCase):
    def setUp(self):
        # Other API tests may already have requested a clock refresh.
        spec = importlib.util.spec_from_file_location("isolated_time_utils", time_utils.__file__)
        self.time_utils = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.time_utils)

    def test_business_timestamp_does_not_wait_for_unavailable_network(self):
        time_utils = self.time_utils
        entered = threading.Event()
        release = threading.Event()
        result = []

        def blocked_refresh(*_args, **_kwargs):
            entered.set()
            release.wait(2)
            return {}

        def timestamp():
            result.append(time_utils.network_beijing_now())

        with patch.object(time_utils, "refresh_network_time_offset", side_effect=blocked_refresh):
            worker = threading.Thread(target=timestamp)
            try:
                worker.start()
                self.assertTrue(entered.wait(1))
                worker.join(0.1)
                self.assertFalse(worker.is_alive(), "business timestamp blocked on network I/O")
                self.assertEqual(len(result), 1)
                self.assertIsNone(result[0].tzinfo)
            finally:
                release.set()
                worker.join(2)
                sync = getattr(time_utils, "_sync_thread", None)
                if sync:
                    sync.join(2)

    def test_concurrent_refresh_requests_share_one_background_job(self):
        time_utils = self.time_utils
        entered = threading.Event()
        release = threading.Event()
        start = getattr(time_utils, "start_network_time_refresh", None)
        self.assertIsNotNone(start, "asynchronous refresh entry point is missing")
        with patch.object(time_utils, "refresh_network_time_offset", side_effect=lambda **_: (entered.set(), release.wait(2))):
            try:
                first = start(force=True)
                self.assertTrue(entered.wait(1))
                self.assertIs(start(force=True), first)
            finally:
                release.set()
                first.join(2)


if __name__ == "__main__":
    unittest.main()
