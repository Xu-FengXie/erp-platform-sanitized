"""Scheduled-task entry point; does not depend on a terminal or Codex."""

from __future__ import annotations

import argparse
import errno
import logging
import logging.config
import os
from pathlib import Path
import sys
import socket


ROOT = Path(__file__).resolve().parent


def configure_translation_models(root: Path) -> str | None:
    models = root / "data" / "translation-models"
    if any(models.glob("translate-zh_en-*/metadata.json")):
        os.environ.setdefault("ARGOS_PACKAGES_DIR", str(models))
    return os.getenv("ARGOS_PACKAGES_DIR")


def bind_platform_listener(port: int, *, share: bool, local_only: bool = False) -> socket.socket:
    if share and not local_only and socket.has_dualstack_ipv6():
        try:
            return socket.create_server(("::", port), family=socket.AF_INET6, dualstack_ipv6=True, backlog=2048)
        except OSError as error:
            if error.errno not in {errno.EAFNOSUPPORT, errno.EPROTONOSUPPORT, errno.EADDRNOTAVAIL, errno.ENOPROTOOPT}:
                raise
    return socket.create_server(("0.0.0.0" if share and not local_only else "127.0.0.1", port), backlog=2048)


def parse_runtime_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--share", action="store_true")
    parser.add_argument("--local-only", action="store_true")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    if args.port not in (8765, 8766) and not args.share:
        parser.error("candidate ports require --share")
    args.share = args.share or args.port == 8766
    return args


def runtime_log_config(path: Path) -> dict:
    return {
        "version": 1, "disable_existing_loggers": False,
        "formatters": {
            "default": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
            "access": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
        },
        "handlers": {"file": {
            "class": "logging.handlers.RotatingFileHandler", "filename": str(path),
            "maxBytes": 8 * 1024 * 1024, "backupCount": 3, "encoding": "utf-8", "formatter": "default",
        }},
        "root": {"handlers": ["file"], "level": "INFO"},
        "loggers": {
            "uvicorn": {"handlers": [], "propagate": True, "level": "INFO"},
            "uvicorn.error": {"handlers": [], "propagate": True, "level": "INFO"},
            "uvicorn.access": {"handlers": [], "propagate": False},
        },
    }


class LogStream:
    def __init__(self, level: int):
        self.level = level

    def write(self, value: str) -> int:
        if value.strip():
            logging.getLogger("platform.console").log(self.level, value.rstrip())
        return len(value)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False


def main() -> None:
    args = parse_runtime_args()
    os.chdir(ROOT)
    os.environ["PYTHONPATH"] = str(ROOT)
    if args.share:
        os.environ["MATERIAL_SHARE_READONLY"] = "1"
    else:
        os.environ.pop("MATERIAL_SHARE_READONLY", None)
    translation_models = configure_translation_models(ROOT)

    log_dir = ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    log_config = runtime_log_config(log_dir / f"platform-service-{args.port}.log")
    logging.config.dictConfig(log_config)
    previous_streams = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = LogStream(logging.INFO), LogStream(logging.ERROR)
    logger = logging.getLogger("platform.runtime")
    logger.info("service start pid=%s port=%s share=%s", os.getpid(), args.port, args.share)
    if translation_models:
        logger.info("Offline translation package directory: %s", translation_models)
    try:
        import uvicorn

        with bind_platform_listener(args.port, share=args.share, local_only=args.local_only) as listener:
            logger.info("Listener ready: %s dual_stack=%s", listener.getsockname(), listener.family == socket.AF_INET6)
            config = uvicorn.Config(
                "app.main:app", port=args.port, use_colors=False, log_config=log_config, access_log=False,
                forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1,::1,::ffff:127.0.0.1"),
            )
            uvicorn.Server(config).run(sockets=[listener])
    except BaseException:
        logger.exception("service failed port=%s", args.port)
        raise
    finally:
        logger.info("service exit port=%s", args.port)
        sys.stdout, sys.stderr = previous_streams


if __name__ == "__main__":
    main()
