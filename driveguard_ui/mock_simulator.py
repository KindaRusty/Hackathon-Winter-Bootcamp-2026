"""Standalone launcher and demo simulator for DriveGuard Q UI & SOS."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import socket
import time

from .server import DriveGuardServer
from .notifier import SOSNotifier


def load_dotenv(env_path: Path) -> None:
    """Load simple KEY=VALUE lines from .env if present without overwriting env."""
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def detect_lan_ip() -> str:
    """Best-effort LAN IP detection for opening /phone on a teammate's device."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def main() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    load_dotenv(repo_root / ".env")

    parser = argparse.ArgumentParser(description="Run DriveGuard Q Web Dashboard & Simulator")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--rehearsal", action="store_true",
                        help="Disable Telegram and save SOS entries to data/demo_emergency_log.jsonl")
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("DRIVEGUARD_PORT", "8080")),
    )
    parser.add_argument(
        "--https-port",
        type=int,
        default=int(os.environ.get("DRIVEGUARD_HTTPS_PORT", "8443")),
        help="HTTPS port for mobile browser camera access (0 to disable)",
    )
    args = parser.parse_args()

    https_port = args.https_port if args.https_port > 0 else None
    notifier = None
    if args.rehearsal:
        notifier = SOSNotifier(log_path=repo_root / "data" / "demo_emergency_log.jsonl", telegram_enabled=False)
    server = DriveGuardServer(host=args.host, port=args.port, https_port=https_port, notifier=notifier)
    server.start(background=True)

    lan_ip = detect_lan_ip()
    tg_status = "CONFIGURED" if server.notifier.is_telegram_configured() else "OFFLINE-ONLY (no env keys)"
    print(f"DriveGuard Q UI running on HTTP :{server.actual_port}")
    print(f"  Stage Dashboard     : http://localhost:{server.actual_port}/")
    print(f"  Phone UI (HTTP)     : http://{lan_ip}:{server.actual_port}/phone")
    if server.actual_https_port is not None:
        print(f"  Phone Camera (HTTPS): https://{lan_ip}:{server.actual_https_port}/phone")
    print(f"  Telegram Alert      : {tg_status}")
    print("Press Ctrl+C to stop.")

    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nStopping DriveGuard Q UI...")
    finally:
        server.stop()


if __name__ == "__main__":
    main()
