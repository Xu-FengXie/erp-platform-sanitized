"""Fingerprint local JS/CSS so fresh HTML and reusable assets stay consistent."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import html
from pathlib import Path
import re
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit


@lru_cache(maxsize=512)
def _digest(filename: str, modified_ns: int, size: int) -> str:
    return hashlib.sha256(Path(filename).read_bytes()).hexdigest()[:20]


def asset_fingerprint(root: Path, url_path: str) -> str:
    if not url_path.startswith("/static/") or not url_path.endswith((".js", ".css")):
        return ""
    try:
        base = root.resolve()
        file = (base / unquote(url_path[len("/static/"):])).resolve()
        if not file.is_relative_to(base):
            return ""
        stat = file.stat()
        return _digest(str(file), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return ""


def fingerprint_html(content: str, root: Path) -> str:
    def replace(match: re.Match[str]) -> str:
        prefix, source, quote = match.groups()
        parsed = urlsplit(html.unescape(source))
        token = asset_fingerprint(root, parsed.path)
        if not token:
            return match.group(0)
        pairs = [(key, value) for key, value in parse_qsl(parsed.query) if key != "v"]
        query = urlencode([("v", token), *pairs])
        url = urlunsplit(("", "", parsed.path, query, parsed.fragment))
        return prefix + html.escape(url, quote=True) + quote

    return re.sub(r'''(\b(?:src|href)=["'])(/static/[^"'\s<>]+)(["'])''', replace, content)


def asset_cache_control(root: Path, url_path: str, supplied_version: str) -> str:
    if supplied_version and supplied_version == asset_fingerprint(root, url_path):
        return "private, max-age=31536000, immutable"
    return "private, no-cache, must-revalidate, max-age=0"
