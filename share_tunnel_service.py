"""Hidden, long-running public-share task; ngrok handles network reconnects."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
from datetime import datetime


ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "data" / "current_public_share_url.txt"
LOG_FILE = ROOT / "logs" / "share-tunnel-service.log"
PUBLIC_URL_PATTERN = re.compile(r"https://[a-z0-9.-]+\.[a-z]{2,}\b")


def tunnel_command() -> list[str]:
    packages = Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "WinGet" / "Packages"
    candidates = sorted(packages.glob("Ngrok.Ngrok_*/ngrok.exe"))
    if not candidates:
        raise ValueError("未找到已安装的 ngrok，未修改原分享地址")
    content = STATE_FILE.read_text(encoding="utf-8-sig")
    match = PUBLIC_URL_PATTERN.search(content)
    if not match:
        raise ValueError("未找到原有固定分享域名，请核对 data/current_public_share_url.txt")
    return [str(candidates[-1]), "http", "http://127.0.0.1:8766", "--url", match.group(0),
            f"--log={ROOT / 'data' / 'ngrok_direct_share.log'}", "--log-format=json", "--log-level=info"]


def run_tunnel() -> int:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("a", encoding="utf-8", buffering=1) as stream:
        stream.write(f"{datetime.now().astimezone().isoformat()} Windows public-share task starting\n")
        try:
            # This intentionally waits for the tunnel's lifetime. Windows owns
            # this task and restarts it if ngrok exits; no terminal is needed.
            result = subprocess.run(tunnel_command(), cwd=ROOT, stdin=subprocess.DEVNULL,
                                    stdout=stream, stderr=subprocess.STDOUT,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)
            stream.write(f"{datetime.now().astimezone().isoformat()} ngrok exited code={result.returncode}\n")
            return result.returncode
        except (OSError, ValueError) as error:
            stream.write(f"{datetime.now().astimezone().isoformat()} tunnel launch failed: {error}\n")
            return 1


if __name__ == "__main__":
    raise SystemExit(run_tunnel())
