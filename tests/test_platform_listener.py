import errno
import socket
import unittest
from unittest.mock import patch

import platform_service


class PlatformListenerTests(unittest.TestCase):
    @unittest.skipUnless(socket.has_dualstack_ipv6(), "dual-stack is unavailable")
    def test_share_listener_accepts_both_address_families_on_one_socket(self):
        with platform_service.bind_platform_listener(0, share=True) as listener:
            listener.settimeout(2)
            for address in ("127.0.0.1", "::1"):
                with socket.create_connection((address, listener.getsockname()[1]), timeout=2) as client:
                    with listener.accept()[0] as accepted:
                        client.sendall(b"ready")
                        self.assertEqual(accepted.recv(5), b"ready")

    def test_main_system_listener_remains_local_ipv4(self):
        with platform_service.bind_platform_listener(0, share=False) as listener:
            self.assertEqual(listener.family, socket.AF_INET)
            self.assertEqual(listener.getsockname()[0], "127.0.0.1")

    def test_ipv4_only_environment_keeps_share_accessible(self):
        with patch("platform_service.socket.has_dualstack_ipv6", return_value=False):
            with platform_service.bind_platform_listener(0, share=True) as listener:
                self.assertEqual(listener.getsockname()[0], "0.0.0.0")

    def test_dualstack_bind_failure_does_not_hide_an_occupied_port(self):
        with patch("platform_service.socket.has_dualstack_ipv6", return_value=True):
            with patch("platform_service.socket.create_server", side_effect=OSError(errno.EADDRINUSE, "busy")) as create:
                with self.assertRaises(OSError):
                    platform_service.bind_platform_listener(8766, share=True)
                self.assertEqual(create.call_count, 1)

    def test_unsupported_ipv6_falls_back_to_ipv4(self):
        create_server = socket.create_server
        def create(address, **kwargs):
            if kwargs.get("dualstack_ipv6"):
                raise OSError(errno.EAFNOSUPPORT, "unavailable")
            return create_server(address, **kwargs)
        with patch("platform_service.socket.has_dualstack_ipv6", return_value=True):
            with patch("platform_service.socket.create_server", side_effect=create):
                with platform_service.bind_platform_listener(0, share=True) as listener:
                    self.assertEqual(listener.family, socket.AF_INET)


if __name__ == "__main__":
    unittest.main()
