import unittest
from unittest.mock import patch

from starlette.requests import Request

from app.main import request_share_readonly


def make_request(*, host: str, server_port: int) -> Request:
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "GET",
            "scheme": "https",
            "path": "/",
            "raw_path": b"/",
            "query_string": b"",
            "headers": [(b"host", host.encode("ascii"))],
            "client": ("203.0.113.10", 52100),
            "server": ("127.0.0.1", server_port),
        }
    )


class ShareReadonlyRoutingTests(unittest.TestCase):
    def test_public_host_on_share_listener_stays_in_share_mode(self):
        request = make_request(
            host="share.demo.test",
            server_port=8766,
        )

        with patch.dict("app.main.os.environ", {"MATERIAL_SHARE_READONLY": ""}):
            self.assertTrue(request_share_readonly(request))

    def test_admin_listener_does_not_become_share_only(self):
        request = make_request(host="127.0.0.1:8765", server_port=8765)

        with patch.dict("app.main.os.environ", {"MATERIAL_SHARE_READONLY": ""}):
            self.assertFalse(request_share_readonly(request))


if __name__ == "__main__":
    unittest.main()
