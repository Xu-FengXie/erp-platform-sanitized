from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import socket
import struct
import threading
import time
from urllib.request import Request, urlopen


BEIJING_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")
NTP_DELTA = 2_208_988_800
SYNC_INTERVAL_SECONDS = 60 * 30
NTP_SERVERS = (
    "ntp.aliyun.com",
    "ntp.tencent.com",
    "cn.pool.ntp.org",
    "time.cloudflare.com",
    "pool.ntp.org",
)
HTTP_TIME_URLS = (
    "https://www.aliyun.com",
    "https://www.baidu.com",
    "https://www.cloudflare.com",
)

_time_offset_seconds = 0.0
_last_sync_monotonic = 0.0
_last_sync_source = "本机时间"
_last_sync_error = ""
_sync_lock = threading.Lock()
_sync_thread: threading.Thread | None = None


def network_beijing_now() -> datetime:
    """Return a naive Beijing-time datetime, calibrated by network time when available."""
    start_network_time_refresh()
    utc_now = datetime.fromtimestamp(time.time() + _time_offset_seconds, tz=timezone.utc)
    return utc_now.astimezone(BEIJING_TZ).replace(tzinfo=None)


def start_network_time_refresh(force: bool = False) -> threading.Thread | None:
    """Return local/cached time immediately while one daemon refreshes its offset."""
    global _sync_thread
    with _sync_lock:
        if _sync_thread is not None and _sync_thread.is_alive():
            return _sync_thread
        if not force and _last_sync_monotonic and time.monotonic() - _last_sync_monotonic < SYNC_INTERVAL_SECONDS:
            return None
        _sync_thread = threading.Thread(
            target=refresh_network_time_offset,
            kwargs={"force": force},
            name="platform-network-time",
            daemon=True,
        )
        _sync_thread.start()
        return _sync_thread


def refresh_network_time_offset(force: bool = False) -> dict[str, object]:
    global _time_offset_seconds, _last_sync_monotonic, _last_sync_source, _last_sync_error

    now_mono = time.monotonic()
    if not force and _last_sync_monotonic and now_mono - _last_sync_monotonic < SYNC_INTERVAL_SECONDS:
        return network_time_status()

    errors = []
    for server in NTP_SERVERS:
        try:
            network_timestamp = ntp_time(server)
            _time_offset_seconds = network_timestamp - time.time()
            _last_sync_monotonic = now_mono
            _last_sync_source = f"NTP:{server}"
            _last_sync_error = ""
            return network_time_status()
        except OSError as exc:
            errors.append(f"{server}: {exc}")

    for url in HTTP_TIME_URLS:
        try:
            network_timestamp = http_date_time(url)
            _time_offset_seconds = network_timestamp - time.time()
            _last_sync_monotonic = now_mono
            _last_sync_source = f"HTTP-Date:{url}"
            _last_sync_error = ""
            return network_time_status()
        except Exception as exc:  # noqa: BLE001 - network fallbacks should not block records.
            errors.append(f"{url}: {exc}")

    _last_sync_monotonic = now_mono
    _last_sync_source = "本机时间"
    _last_sync_error = "；".join(errors[-3:])
    return network_time_status()


def network_time_status() -> dict[str, object]:
    current = datetime.fromtimestamp(time.time() + _time_offset_seconds, tz=timezone.utc).astimezone(BEIJING_TZ)
    return {
        "time": current.replace(tzinfo=None).isoformat(timespec="seconds"),
        "timezone": "Asia/Shanghai",
        "source": _last_sync_source,
        "offset_seconds": round(_time_offset_seconds, 3),
        "last_sync_seconds_ago": round(time.monotonic() - _last_sync_monotonic, 1) if _last_sync_monotonic else None,
        "error": _last_sync_error,
    }


def ntp_time(server: str, timeout: float = 1.2) -> float:
    packet = b"\x1b" + 47 * b"\0"
    address = (server, 123)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        client.settimeout(timeout)
        client.sendto(packet, address)
        data, _ = client.recvfrom(48)
    if len(data) < 48:
        raise OSError("NTP response too short")
    transmit_seconds = struct.unpack("!12I", data)[10]
    transmit_fraction = struct.unpack("!12I", data)[11]
    return transmit_seconds - NTP_DELTA + transmit_fraction / 2**32


def http_date_time(url: str, timeout: float = 2.0) -> float:
    request = Request(url, method="HEAD", headers={"User-Agent": "material-code-system-time-sync/1.0"})
    with urlopen(request, timeout=timeout) as response:
        date_header = response.headers.get("Date")
    if not date_header:
        raise OSError("missing Date header")
    value = parsedate_to_datetime(date_header)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()
