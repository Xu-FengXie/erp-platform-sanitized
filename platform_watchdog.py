"""Bounded, no-console health check invoked by Windows Task Scheduler."""

from __future__ import annotations

import argparse
import ctypes
from datetime import datetime
import http.client
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time
import urllib.error
import urllib.request


ROOT = Path(__file__).resolve().parent
START_SCRIPT = ROOT / "start_platform_services.ps1"
LOG_FILE = ROOT / "logs" / "platform-watchdog.log"
RECOVERY_LOG = ROOT / "logs" / "platform-recovery.log"
STATE_DIRECTORY = ROOT / "data"
FAILURE_THRESHOLD = 3
STARTUP_GRACE_SECONDS = 120
RECOVERY_BACKOFF_SECONDS = 300
ENDPOINTS = (
    (8765, "http://127.0.0.1:8765/health/live"),
    (8766, "http://127.0.0.1:8766/health/live"),
)


def write_log(message: str) -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("a", encoding="utf-8") as stream:
        stream.write(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {message}\n")


def running_as_system() -> bool:
    if os.name != "nt":
        return False
    name = ctypes.create_unicode_buffer(256)
    size = ctypes.c_ulong(len(name))
    if not ctypes.windll.advapi32.GetUserNameW(name, ctypes.byref(size)):
        raise ctypes.WinError()
    return name.value.upper() == "SYSTEM"


def valid_number(value: object) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        return False


class NoHealthRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def probe_endpoint(url: str) -> dict | None:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoHealthRedirects())
        with opener.open(url, timeout=5) as response:
            if response.status != 200:
                return None
            payload = json.load(response)
        expected = "ok" if url.endswith("/health/live") else "ready"
        if not isinstance(payload, dict) or payload.get("status") != expected:
            return None
        if expected == "ok" and not valid_number(payload.get("uptime_seconds")):
            return None
        return payload
    except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException):
        return None


def endpoint_is_healthy(url: str) -> bool:
    return probe_endpoint(url) is not None


def state_path(port: int) -> Path:
    return STATE_DIRECTORY / f"platform-watchdog-{port}.json"


def read_state(port: int, now: float) -> dict:
    try:
        state = json.loads(state_path(port).read_text(encoding="utf-8"))
        if (not isinstance(state, dict)
                or type(state.get("consecutive_failures")) is not int
                or state["consecutive_failures"] < 0
                or not valid_number(state.get("startup_grace_until"))
                or "last_recovery_at" not in state
                or (state.get("last_recovery_at") is not None
                    and not valid_number(state["last_recovery_at"]))
                or ("last_observed_at" in state and not valid_number(state["last_observed_at"]))):
            raise ValueError("invalid watchdog state schema")
        last_recovery = state["last_recovery_at"]
        # Legacy states have no observation time. Their future recovery time or
        # a grace longer than 120 seconds still identifies an invalid clock basis.
        if (now < state.get("last_observed_at", now)
                or (last_recovery is not None and now < last_recovery)
                or state["startup_grace_until"] > now + STARTUP_GRACE_SECONDS):
            write_log(f"Clock rollback or future watchdog deadline for port {port}; "
                      "resetting failure streak and startup grace.")
            state["consecutive_failures"] = 0
            state["startup_grace_until"] = now + STARTUP_GRACE_SECONDS
            if last_recovery is not None:
                state["last_recovery_at"] = min(last_recovery, now)
        state["last_observed_at"] = now
        return state
    except FileNotFoundError:
        pass
    except (ValueError, UnicodeError) as error:
        write_log(f"Ignoring invalid watchdog state for port {port}: {error}")
    return {"consecutive_failures": 0,
            "startup_grace_until": now + STARTUP_GRACE_SECONDS,
            "last_recovery_at": None,
            "last_observed_at": now}


def save_state(port: int, state: dict) -> None:
    path = state_path(port)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=path.name + ".", suffix=".tmp", delete=False) as output:
            temporary_path = Path(output.name)
            json.dump(state, output, allow_nan=False)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def selected_ports(ports: list[int] | None) -> list[int]:
    chosen = list(dict.fromkeys((8765, 8766) if ports is None else ports))
    if not chosen or any(type(port) is not int or port not in (8765, 8766) for port in chosen):
        raise ValueError("Ports must contain only 8765 or 8766")
    return chosen


def restart_platform(unhealthy_ports: list[int]) -> bool:
    unhealthy_ports = selected_ports(unhealthy_ports)
    if 8765 in unhealthy_ports and running_as_system():
        write_log("SYSTEM recovery of main port 8765 is forbidden; no tasks changed.")
        return False
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    ports = ','.join(map(str, unhealthy_ports))
    RECOVERY_LOG.parent.mkdir(parents=True, exist_ok=True)
    try:
        # A pipe inherited by a descendant can outlive PowerShell. Use a regular
        # file and a deadline so the next scheduled health check remains runnable.
        with RECOVERY_LOG.open("ab") as output:
            result = subprocess.run(
                [
                    "powershell.exe", "-NoProfile", "-NonInteractive",
                    "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                    "-File", str(START_SCRIPT), "-Ports", ports,
                ],
                cwd=ROOT,
                check=False,
                creationflags=creation_flags,
                stdout=output,
                stderr=subprocess.STDOUT,
                timeout=150,
            )
    except subprocess.TimeoutExpired:
        write_log(f"Recovery timed out for ports {ports}; see {RECOVERY_LOG}.")
        return False
    except OSError as error:
        write_log(f"Recovery launch failed for ports {ports}: {error}")
        return False
    if result.returncode:
        error = (result.stderr or b'').decode(errors='replace').strip()[-2000:]
        write_log(f"Recovery failed for ports {ports}: exit={result.returncode}; {error}; see {RECOVERY_LOG}")
        return False
    remaining = [port for port, url in ENDPOINTS if port in unhealthy_ports and not endpoint_is_healthy(url)]
    if remaining:
        write_log(f"Recovery pending for ports: {','.join(map(str, remaining))}.")
        return False
    else:
        write_log(f"Recovery verified for ports: {ports}.")
        return True


def main(ports: list[int] | None = None) -> None:
    chosen = selected_ports(ports)
    if running_as_system() and 8765 in chosen:
        write_log("SYSTEM watchdog skips main port 8765; it remains interactively managed.")
        chosen.remove(8765)
    recovering = {}
    for port, url in ENDPOINTS:
        if port not in chosen:
            continue
        now = time.time()
        state = read_state(port, now)
        live = probe_endpoint(url)
        if live is not None:
            state["consecutive_failures"] = 0
            state["startup_grace_until"] = now + max(0, STARTUP_GRACE_SECONDS - live["uptime_seconds"])
            if not endpoint_is_healthy(url.removesuffix("live") + "ready"):
                write_log(f"Port {port} not ready; liveness is healthy, no recovery requested.")
        else:
            state["consecutive_failures"] = min(FAILURE_THRESHOLD, state["consecutive_failures"] + 1)
            last_recovery = state["last_recovery_at"]
            in_backoff = last_recovery is not None and now - last_recovery < RECOVERY_BACKOFF_SECONDS
            in_grace = now < state["startup_grace_until"]
            write_log(f"Port {port} liveness failed: count={state['consecutive_failures']}; "
                      f"startup_grace={in_grace}; recovery_backoff={in_backoff}.")
            if state["consecutive_failures"] >= FAILURE_THRESHOLD and not in_grace and not in_backoff:
                # Persist the reservation before starting PowerShell, including on
                # launch failure/timeout. Separate port files cannot overwrite each other.
                state["last_recovery_at"] = now
                state["consecutive_failures"] = 0
                state["startup_grace_until"] = now + STARTUP_GRACE_SECONDS
                recovering[port] = state
        save_state(port, state)
    if recovering:
        try:
            restart_platform(list(recovering))
        finally:
            finished = time.time()
            for port, state in recovering.items():
                state["last_recovery_at"] = finished
                state["startup_grace_until"] = finished + STARTUP_GRACE_SECONDS
                state["last_observed_at"] = finished
                save_state(port, state)


def cli() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ports", type=int, choices=(8765, 8766), nargs="+", default=None)
    args = parser.parse_args()
    main(args.ports)


if __name__ == "__main__":
    try:
        cli()
    except Exception as error:
        write_log(f"Watchdog failed; no further recovery attempted: {error}")
        raise
