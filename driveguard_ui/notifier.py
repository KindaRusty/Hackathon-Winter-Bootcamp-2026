"""Offline Emergency Log and Telegram SOS notifier for DriveGuard Q."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import threading
import time
import urllib.error
import urllib.request
import uuid
from typing import Any

UTC_PLUS_7 = timezone(timedelta(hours=7))
DEFAULT_LOG_PATH = Path(__file__).resolve().parent.parent / "data" / "emergency_log.jsonl"
DEFAULT_LOCATION = "Swinburne-Qualcomm Innovation Lab, Hanoi"


class EmergencyLog:
    """Thread-safe JSONL persistence for offline emergency incidents."""

    def __init__(self, log_path: Path | str | None = None) -> None:
        self.log_path = Path(log_path) if log_path is not None else DEFAULT_LOG_PATH
        self._lock = threading.Lock()

    def append(self, record: dict[str, Any]) -> dict[str, Any]:
        """Append one incident record to the JSONL log file."""
        line = json.dumps(record, ensure_ascii=False)
        with self._lock:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        return record

    def read_recent(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return up to `limit` most recent records, newest first."""
        with self._lock:
            if not self.log_path.exists():
                return []
            lines = self.log_path.read_text(encoding="utf-8").splitlines()

        records: list[dict[str, Any]] = []
        for raw in reversed(lines):
            raw = raw.strip()
            if not raw:
                continue
            try:
                records.append(json.loads(raw))
            except json.JSONDecodeError:
                continue
            if len(records) >= limit:
                break
        return records

    def clear(self) -> None:
        """Remove all stored log entries."""
        with self._lock:
            if self.log_path.exists():
                self.log_path.unlink()


class SOSNotifier:
    """Sends Telegram SOS alerts when configured and always logs locally offline."""

    def __init__(
        self,
        log_path: Path | str | None = None,
        location: str | None = None,
        timeout_seconds: float = 4.0,
        telegram_enabled: bool = True,
    ) -> None:
        self.log = EmergencyLog(log_path=log_path)
        self.default_location = location
        self.timeout_seconds = timeout_seconds
        self.telegram_enabled = telegram_enabled
        # Real (non-test) Telegram alerts are rate-limited so a flapping crash detector
        # cannot spam the chat. Test SOS sends always bypass the limit.
        self.cooldown_seconds = self._env_cooldown()
        self._last_real_send = 0.0
        self._send_lock = threading.Lock()

    @staticmethod
    def _env_cooldown() -> float:
        try:
            return max(0.0, float(os.environ.get("DRIVEGUARD_TELEGRAM_COOLDOWN_S", "60")))
        except ValueError:
            return 60.0

    def _telegram_credentials(self) -> tuple[str, str]:
        if not self.telegram_enabled or os.environ.get("DRIVEGUARD_TELEGRAM_ENABLED", "1") == "0":
            return "", ""
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        return token, chat_id

    def is_telegram_configured(self) -> bool:
        """Return True if both Telegram bot token and chat ID are set in env."""
        token, chat_id = self._telegram_credentials()
        return bool(token and chat_id)

    def _resolve_location(self, incident: dict[str, Any]) -> str:
        if incident.get("location"):
            return str(incident["location"])
        if self.default_location:
            return self.default_location
        return os.environ.get("DRIVEGUARD_LOCATION", "").strip() or DEFAULT_LOCATION

    @staticmethod
    def _format_telegram_message(record: dict[str, Any]) -> str:
        prefix = "[TEST] " if record.get("is_test") else ""
        return (
            f"{prefix}DRIVEGUARD Q — SOS EMERGENCY ALERT\n"
            f"Time (ICT): {record['time_local']}\n"
            f"State: {record['state']} | Mode: {record['mode']}\n"
            f"Peak Impact: {record['g_peak']:.2f} G\n"
            f"Location: {record['location']}\n"
            f"Incident ID: {record['id']}"
        )

    def _send_telegram(self, text: str) -> str:
        token, chat_id = self._telegram_credentials()
        if not (token and chat_id):
            return "offline_only"

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                if 200 <= resp.status < 300:
                    return "sent"
                return f"failed: HTTP {resp.status}"
        except urllib.error.HTTPError as exc:
            return f"failed: HTTP {exc.code}"
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return f"failed: {exc}"

    def trigger_sos(self, incident: dict[str, Any], is_test: bool = False) -> dict[str, Any]:
        """Dispatch Telegram alert if configured and always save to offline log."""
        now_epoch = time.time()
        now_local = datetime.fromtimestamp(now_epoch, tz=UTC_PLUS_7).isoformat(timespec="seconds")

        imu_data = incident.get("imu") or {}
        raw_g = incident.get("g_peak", imu_data.get("g_peak", 0.0))
        try:
            g_peak = float(raw_g)
        except (TypeError, ValueError):
            g_peak = 0.0

        record: dict[str, Any] = {
            "id": str(uuid.uuid4())[:8],
            "ts": int(now_epoch),
            "time_local": now_local,
            "state": str(incident.get("state", "SOS")),
            "mode": str(incident.get("mode", "CAR")),
            "g_peak": round(g_peak, 2),
            "location": self._resolve_location(incident),
            "vision": dict(incident.get("vision") or {}),
            "imu": dict(imu_data),
            "source": str(incident.get("source", "system")),
            "is_test": bool(is_test),
            "telegram_status": "pending",
        }

        telegram_record = {**record, "location": incident.get("phone_location") or record["location"]}
        if is_test:
            record["telegram_status"] = self._send_telegram(self._format_telegram_message(telegram_record))
        else:
            with self._send_lock:
                wait = self.cooldown_seconds - (time.monotonic() - self._last_real_send)
                if self._last_real_send and wait > 0:
                    record["telegram_status"] = f"throttled: next alert in {int(wait) + 1}s"
                else:
                    record["telegram_status"] = self._send_telegram(self._format_telegram_message(telegram_record))
                    if record["telegram_status"] == "sent":
                        self._last_real_send = time.monotonic()
        self.log.append(record)
        return record
