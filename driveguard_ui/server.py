"""Zero-dependency HTTP + SSE server and state engine for DriveGuard Q."""

from __future__ import annotations

import base64
import binascii
from collections import deque
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import ssl
import threading
import time
from typing import Any, Callable
from urllib.parse import urlparse
import uuid

from .notifier import SOSNotifier, UTC_PLUS_7
from .tls import ensure_self_signed_cert

STATIC_DIR = Path(__file__).resolve().parent / "static"

VALID_STATES = frozenset(
    {"PARKED", "ALERT", "DROWSY", "NINJA_IMU", "CRASH_COUNTDOWN", "SOS"}
)
VALID_MODES = frozenset({"CAR", "NINJA_IMU"})
PHONE_LOCATION_MAX_AGE_S = 60


def _default_state() -> dict[str, Any]:
    return {
        "state": "ALERT",
        "mode": "CAR",
        "led_state": "ALERT",
        "countdown": 10,
        "alarm_active": False,
        "pothole_rejected": False,
        "camera_source": "none",
        "status_note": "System ready — Car Mode active",
        "vision": {
            "label": "alert",
            "confidence": 0.96,
            "low_light": False,
            "looking_away": False,
            "calibrating": False,
        },
        "imu": {
            "label": "normal_ride",
            "confidence": 0.94,
            "g_peak": 1.02,
            "post_impact_still": False,
            "connected": False,
            "sample_hz": 0,
            "g_live": 1.0,
            "gyro_dps": 0.0,
            "tilt_deg": 0.0,
            "verifying_crash": False,
        },
        "updated_ts": int(time.time()),
    }


class DriveGuardServer:
    """Thread-safe state store, 10s countdown engine, and HTTP/SSE dashboard server."""

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = 8080,
        notifier: SOSNotifier | None = None,
        on_cancel: Callable[[str], None] | None = None,
        on_state_change: Callable[[dict[str, Any]], None] | None = None,
        tick_interval: float = 1.0,
        https_port: int | None = None,
        cert_dir: Path | str | None = None,
        on_frame: Callable[[bytes, str], None] | None = None,
        get_preview: Callable[[], bytes | None] | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.notifier = notifier or SOSNotifier()
        self.on_cancel = on_cancel
        self.on_state_change = on_state_change
        self.tick_interval = max(0.01, float(tick_interval))
        self.https_port = https_port
        self.cert_dir = cert_dir
        self.on_frame = on_frame
        self.get_preview = get_preview

        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._state: dict[str, Any] = _default_state()
        # Keep legacy defaults for the fusion engine. The UI presents only fields
        # supplied by a producer (including the simulator).
        self._sensor_fields: dict[str, set[str]] = {"vision": set(), "imu": set()}
        self._has_state = False
        self._countdown_total = 10
        self._previous_safe_state = "ALERT"
        self._countdown_gen = 0
        self._sos_dispatched = False
        self._phone_location: tuple[str, float, str | None] | None = None
        self._version = 0
        self._camera_events: deque[dict[str, Any]] = deque(maxlen=25)
        self._last_camera_sig: tuple[str, str, bool, bool, str] | None = (
            "ALERT",
            "CAR",
            False,
            False,
            "alert",
        )

        self._stop_event = threading.Event()
        self._httpd: ThreadingHTTPServer | None = None
        self._server_thread: threading.Thread | None = None
        self._httpsd: ThreadingHTTPServer | None = None
        self._https_thread: threading.Thread | None = None

    @property
    def actual_port(self) -> int:
        """Return the bound listening port (useful when initialized with port=0)."""
        if self._httpd is not None:
            return int(self._httpd.server_address[1])
        return self.port

    @property
    def actual_https_port(self) -> int | None:
        """Return the bound HTTPS port if TLS server is running, else None."""
        if self._httpsd is not None:
            return int(self._httpsd.server_address[1])
        return None

    @property
    def state(self) -> dict[str, Any]:
        """Return a shallow copy of the current system state."""
        with self._lock:
            return {
                **self._state,
                "vision": dict(self._state["vision"]),
                "imu": dict(self._state["imu"]),
            }

    def get_snapshot(self) -> dict[str, Any]:
        """Return state combined with Telegram configuration flag, camera events, and emergency logs."""
        with self._lock:
            current = {
                **self._state,
                "has_state": self._has_state,
                "sensor_fields": {k: sorted(v) for k, v in self._sensor_fields.items()},
                "countdown_total": self._countdown_total,
                "vision": dict(self._state["vision"]),
                "imu": dict(self._state["imu"]),
            }
            camera_events = list(self._camera_events)
        current["telegram_configured"] = self.notifier.is_telegram_configured()
        current["emergency_log"] = self.notifier.log.read_recent(limit=20)
        current["camera_events"] = camera_events
        current["https_port"] = self.actual_https_port
        return current

    def _notify_listeners_locked(self) -> dict[str, Any]:
        self._version += 1
        self._cond.notify_all()
        return {
            **self._state,
            "vision": dict(self._state["vision"]),
            "imu": dict(self._state["imu"]),
        }

    def _emit_state_callback(self, snapshot_state: dict[str, Any]) -> None:
        if self.on_state_change is not None:
            try:
                self.on_state_change(snapshot_state)
            except Exception:
                pass

    def _update_phone_location(self, body: dict[str, Any]) -> int | None:
        session = body.get("session")
        if not isinstance(session, str) or len(session) != 36 or uuid.UUID(session).version != 4:
            raise ValueError("Invalid location sharing session")
        clear = body.get("clear") is True
        location = None
        age = 0.0
        if not clear:
            latitude, longitude, accuracy, captured_ms = (
                body.get(key) for key in ("latitude", "longitude", "accuracy", "timestamp")
            )
            now_ms = time.time() * 1000
            if not all(type(value) in (int, float) for value in (latitude, longitude, accuracy, captured_ms)):
                raise ValueError("Invalid location fix")
            if not (-90 <= latitude <= 90 and -180 <= longitude <= 180 and 0 < accuracy <= 250):
                raise ValueError("Invalid or imprecise location fix")
            if not (now_ms - PHONE_LOCATION_MAX_AGE_S * 1000 < captured_ms <= now_ms + 5000):
                raise ValueError("Location fix is stale or the phone clock is out of sync")
            age = max(0.0, (now_ms - captured_ms) / 1000)
            location = f"https://www.google.com/maps?q={latitude:.6f},{longitude:.6f} (phone, ±{accuracy:.0f} m)"

        remaining_s = PHONE_LOCATION_MAX_AGE_S - age
        with self._lock:
            now = time.monotonic()
            if self._phone_location is not None:
                owner, expires, previous = self._phone_location
                if now < expires and ((previous is not None and session != owner)
                                      or (previous is None and session == owner and not clear)):
                    return None
            # A cleared session briefly remains invalid so a delayed upload cannot restore it.
            self._phone_location = (session, now + remaining_s, location)
        return 0 if clear else int(remaining_s * 1000)

    def _sos_location(self) -> dict[str, str]:
        with self._lock:
            if self._phone_location is not None:
                _, expires, location = self._phone_location
                if time.monotonic() >= expires:
                    self._phone_location = None
                elif location:
                    return {"location": "Phone location shared with SOS recipient", "phone_location": location}
        return {"location": "Current location unavailable"}

    def _dispatch_sos_async_or_sync(self, incident: dict[str, Any]) -> None:
        self.notifier.trigger_sos({**incident, **self._sos_location()}, is_test=False)
        with self._lock:
            self._notify_listeners_locked()

    def update_state(
        self,
        payload: dict[str, Any],
        auto_countdown: bool = False,
        *,
        only_while_monitoring: bool = False,
    ) -> dict[str, Any]:
        """Validate and apply a C -> D state payload."""
        if not isinstance(payload, dict):
            raise ValueError("Payload must be a JSON object")

        if auto_countdown and payload.get("state") == "CRASH_COUNTDOWN":
            try:
                seconds = int(payload.get("countdown", 10))
            except (TypeError, ValueError) as exc:
                raise ValueError("countdown must be an integer") from exc
            imu_in = payload.get("imu") or {}
            g_peak = float(imu_in.get("g_peak", payload.get("g_peak", 4.5)))
            self._merge_sensor_fields(payload)
            return self.start_crash_countdown(
                seconds=seconds,
                g_peak=g_peak,
                source=str(payload.get("source", "api")),
            )

        sos_incident: dict[str, Any] | None = None
        with self._lock:
            # A dashboard countdown can start between the fusion tick and this write.
            if only_while_monitoring and self._state["state"] in {"CRASH_COUNTDOWN", "SOS"}:
                return self.get_snapshot()
            new_state = payload.get("state", self._state["state"])
            if new_state not in VALID_STATES:
                raise ValueError(f"Invalid state: {new_state!r}")

            new_mode = payload.get("mode", self._state["mode"])
            if new_mode not in VALID_MODES:
                raise ValueError(f"Invalid mode: {new_mode!r}")

            if new_state == "NINJA_IMU":
                new_mode = "NINJA_IMU"

            if new_state in {"PARKED", "ALERT", "NINJA_IMU"}:
                self._previous_safe_state = new_state
                self._sos_dispatched = False
                self._countdown_gen += 1
            elif new_state == "DROWSY":
                self._previous_safe_state = "NINJA_IMU" if new_mode == "NINJA_IMU" else "ALERT"
                self._sos_dispatched = False
                self._countdown_gen += 1
            elif new_state == "CRASH_COUNTDOWN":
                self._sos_dispatched = False

            if "countdown" in payload:
                try:
                    countdown = max(0, int(payload["countdown"]))
                except (TypeError, ValueError) as exc:
                    raise ValueError("countdown must be an integer") from exc
            else:
                countdown = 0 if new_state == "SOS" else self._state["countdown"]

            vision = dict(self._state["vision"])
            if isinstance(payload.get("vision"), dict):
                v_in = payload["vision"]
                vision.update(v_in)
                if "looking_away" not in v_in:
                    vision["looking_away"] = False
                if "calibrating" not in v_in:
                    vision["calibrating"] = False
            if new_state != "ALERT":
                vision["looking_away"] = False

            imu = dict(self._state["imu"])
            if isinstance(payload.get("imu"), dict):
                imu.update(payload["imu"])

            looking_away = bool(vision.get("looking_away", False))
            alarm_active = bool(
                payload.get(
                    "alarm_active",
                    new_state in {"DROWSY", "CRASH_COUNTDOWN", "SOS"}
                    or (new_state == "ALERT" and looking_away),
                )
            )
            pothole_rejected = bool(payload.get("pothole_rejected", False))
            camera_source = str(
                payload.get("camera_source", self._state.get("camera_source", "none"))
            )
            default_note = (
                "Driver looking away — distraction alert"
                if new_state == "ALERT" and looking_away
                else self._default_note_for(new_state, new_mode)
            )
            status_note = str(payload.get("status_note", default_note))

            was_pothole = bool(self._state.get("pothole_rejected", False))
            self._record_sensor_fields_locked(payload)
            if "state" in payload:
                self._has_state = True
            if new_state == "CRASH_COUNTDOWN" and self._state["state"] != new_state:
                self._countdown_total = countdown
            self._state.update(
                {
                    "state": new_state,
                    "mode": new_mode,
                    "led_state": new_state,
                    "countdown": countdown,
                    "alarm_active": alarm_active,
                    "pothole_rejected": pothole_rejected,
                    "camera_source": camera_source,
                    "status_note": status_note,
                    "vision": vision,
                    "imu": imu,
                    "updated_ts": int(time.time()),
                }
            )
            self._record_camera_event_locked(new_state, new_mode, vision, imu)
            if pothole_rejected and not was_pothole:
                try:
                    p_conf = float(imu.get("confidence", 0.9))
                except (TypeError, ValueError):
                    p_conf = 0.9
                try:
                    g_pk = float(imu.get("g_peak", 0.0))
                except (TypeError, ValueError):
                    g_pk = 0.0
                detail = status_note if payload.get("status_note") else f"Impact ({g_pk:.2f} G) rejected — rider kept moving"
                self._append_event_locked(
                    "POTHOLE_REJECTED",
                    str(imu.get("label", "normal_ride")),
                    p_conf,
                    "ok",
                    detail,
                )

            if new_state == "SOS" and not self._sos_dispatched:
                self._sos_dispatched = True
                self._countdown_gen += 1
                sos_incident = {
                    "state": "SOS",
                    "mode": new_mode,
                    "g_peak": imu.get("g_peak", 0.0),
                    "vision": vision,
                    "imu": imu,
                    "source": str(payload.get("source", "state_update")),
                }

            state_copy = self._notify_listeners_locked()

        if sos_incident is not None:
            self._dispatch_sos_async_or_sync(sos_incident)

        self._emit_state_callback(state_copy)
        return self.get_snapshot()

    def _record_sensor_fields_locked(self, payload: dict[str, Any]) -> None:
        for sensor, fields in self._sensor_fields.items():
            values = payload.get(sensor)
            if isinstance(values, dict):
                if sensor == "vision" and payload.get("camera_source") == "none":
                    fields.clear()
                elif sensor == "imu" and values.get("connected") is False:
                    fields.clear()
                    fields.add("connected")
                else:
                    fields.update(values)

    def _merge_sensor_fields(self, payload: dict[str, Any]) -> None:
        with self._lock:
            self._record_sensor_fields_locked(payload)
            if isinstance(payload.get("vision"), dict):
                self._state["vision"].update(payload["vision"])
            if isinstance(payload.get("imu"), dict):
                self._state["imu"].update(payload["imu"])
            if payload.get("mode") in VALID_MODES:
                self._state["mode"] = payload["mode"]

    @staticmethod
    def _default_note_for(state: str, mode: str) -> str:
        notes = {
            "PARKED": "Vehicle parked — monitoring idle",
            "ALERT": "Car Mode active — driver focused",
            "DROWSY": "Drowsiness detected — wake-up alarm active",
            "NINJA_IMU": "Ninja Lead Mode — Modulino IMU monitoring active",
            "CRASH_COUNTDOWN": "2-stage crash detected — cancel within countdown",
            "SOS": "Countdown expired — SOS dispatched & logged offline",
        }
        if state == "DROWSY" and mode == "NINJA_IMU":
            return "Micro-sleep head nod detected via IMU — wake-up alarm active"
        return notes.get(state, "")

    def start_crash_countdown(
        self,
        seconds: int = 10,
        g_peak: float = 4.5,
        source: str = "imu_2stage",
        tick_interval: float | None = None,
    ) -> dict[str, Any]:
        """Enter CRASH_COUNTDOWN and transition to SOS when countdown hits 0."""
        total_seconds = max(1, int(seconds))
        interval = float(tick_interval) if tick_interval is not None else self.tick_interval

        with self._lock:
            self._has_state = True
            self._countdown_total = total_seconds
            self._sensor_fields["imu"].update(("label", "g_peak", "post_impact_still"))
            if self._state["state"] in {"PARKED", "ALERT", "NINJA_IMU"}:
                self._previous_safe_state = self._state["state"]
            elif self._state["state"] == "DROWSY":
                self._previous_safe_state = (
                    "NINJA_IMU" if self._state["mode"] == "NINJA_IMU" else "ALERT"
                )

            self._countdown_gen += 1
            gen = self._countdown_gen
            self._sos_dispatched = False

            imu = dict(self._state["imu"])
            imu.update(
                {
                    "label": "crash_impact",
                    "confidence": max(float(imu.get("confidence", 0.0)), 0.95),
                    "g_peak": round(float(g_peak), 2),
                    "post_impact_still": True,
                }
            )
            self._state.update(
                {
                    "state": "CRASH_COUNTDOWN",
                    "led_state": "CRASH_COUNTDOWN",
                    "countdown": total_seconds,
                    "alarm_active": True,
                    "pothole_rejected": False,
                    "status_note": f"Crash impact ({g_peak:.2f} G) + stillness — cancel within {total_seconds}s",
                    "imu": imu,
                    "updated_ts": int(time.time()),
                }
            )
            self._append_event_locked(
                "CRASH_COUNTDOWN",
                "crash_impact",
                float(imu.get("confidence", 0.95)),
                "danger",
                f"2-stage crash ({g_peak:.2f} G + stillness) — {total_seconds}s countdown",
            )
            state_copy = self._notify_listeners_locked()

        self._emit_state_callback(state_copy)

        ticker = threading.Thread(
            target=self._run_countdown_loop,
            args=(gen, total_seconds, interval, source),
            daemon=True,
        )
        ticker.start()
        return self.get_snapshot()

    def _run_countdown_loop(
        self,
        gen: int,
        total_seconds: int,
        interval: float,
        source: str,
    ) -> None:
        remaining = total_seconds
        while remaining > 0:
            if self._stop_event.wait(interval):
                return

            sos_incident: dict[str, Any] | None = None
            state_copy: dict[str, Any] | None = None

            with self._lock:
                if gen != self._countdown_gen or self._state["state"] != "CRASH_COUNTDOWN":
                    return
                remaining -= 1
                if remaining > 0:
                    self._state["countdown"] = remaining
                    self._state["updated_ts"] = int(time.time())
                    state_copy = self._notify_listeners_locked()
                else:
                    self._state.update(
                        {
                            "state": "SOS",
                            "led_state": "SOS",
                            "countdown": 0,
                            "alarm_active": True,
                            "status_note": "Countdown reached 0 — SOS dispatched & logged offline",
                            "updated_ts": int(time.time()),
                        }
                    )
                    if not self._sos_dispatched:
                        self._sos_dispatched = True
                        sos_incident = {
                            "state": "SOS",
                            "mode": self._state["mode"],
                            "g_peak": self._state["imu"].get("g_peak", 0.0),
                            "vision": dict(self._state["vision"]),
                            "imu": dict(self._state["imu"]),
                            "source": source,
                        }
                    state_copy = self._notify_listeners_locked()

            if sos_incident is not None:
                self._dispatch_sos_async_or_sync(sos_incident)

            if state_copy is not None:
                self._emit_state_callback(state_copy)

            if remaining <= 0:
                return

    def cancel_countdown(self, reason: str = "phone_button") -> dict[str, Any]:
        """Cancel an active crash countdown (or reset SOS) and restore safe state."""
        with self._lock:
            self._countdown_gen += 1
            self._sos_dispatched = False

            restore_state = self._previous_safe_state
            if restore_state not in {"PARKED", "ALERT", "NINJA_IMU"}:
                restore_state = "NINJA_IMU" if self._state["mode"] == "NINJA_IMU" else "ALERT"

            restore_mode = "NINJA_IMU" if restore_state == "NINJA_IMU" else self._state["mode"]
            if restore_state == "ALERT":
                restore_mode = "CAR"

            imu = dict(self._state["imu"])
            imu["label"] = "idle_parked" if restore_state == "PARKED" else "normal_ride"
            imu["post_impact_still"] = False
            imu["g_peak"] = 1.02
            # The reset values above are internal defaults, not new measurements.
            self._sensor_fields["imu"].difference_update(
                ("label", "g_peak", "post_impact_still", "confidence")
            )

            self._state.update(
                {
                    "state": restore_state,
                    "mode": restore_mode,
                    "led_state": restore_state,
                    "countdown": 10,
                    "alarm_active": False,
                    "pothole_rejected": False,
                    "status_note": f"SOS cancelled ({reason}) — returned to {restore_state}",
                    "imu": imu,
                    "updated_ts": int(time.time()),
                }
            )
            self._append_event_locked(
                "SOS_CANCELLED",
                str(imu.get("label", "normal_ride")),
                1.0,
                "ok",
                f"Countdown cancelled ({reason}) — returned to {restore_state}",
            )
            state_copy = self._notify_listeners_locked()

        if self.on_cancel is not None:
            try:
                self.on_cancel(reason)
            except Exception:
                pass

        self._emit_state_callback(state_copy)
        return self.get_snapshot()

    def trigger_test_sos(self) -> dict[str, Any]:
        """Send a test SOS incident (logs locally without locking vehicle in SOS)."""
        current = self.state
        record = self.notifier.trigger_sos(
            {
                "state": "TEST_SOS",
                "mode": current["mode"],
                "g_peak": current["imu"].get("g_peak", 4.10),
                "vision": current["vision"],
                "imu": current["imu"],
                "source": "manual_test",
                **self._sos_location(),
            },
            is_test=True,
        )
        with self._lock:
            self._state["status_note"] = f"Test alert recorded ({record['telegram_status']})"
            self._state["updated_ts"] = int(time.time())
            self._notify_listeners_locked()
        return self.get_snapshot()

    def _append_event_locked(
        self,
        event_name: str,
        label: str,
        confidence: float,
        severity: str,
        detail: str,
    ) -> None:
        now_epoch = time.time()
        try:
            conf = round(float(confidence), 2)
        except (TypeError, ValueError):
            conf = 0.0

        self._camera_events.appendleft(
            {
                "id": str(uuid.uuid4())[:8],
                "ts": int(now_epoch),
                "time_local": datetime.fromtimestamp(now_epoch, tz=UTC_PLUS_7).isoformat(
                    timespec="seconds"
                ),
                "event": event_name,
                "label": label,
                "confidence": conf,
                "severity": severity,
                "detail": detail,
            }
        )

    def _record_camera_event_locked(
        self, state: str, mode: str, vision: dict[str, Any], imu: dict[str, Any]
    ) -> None:
        looking_away = bool(vision.get("looking_away", False))
        low_light = bool(vision.get("low_light", False))
        v_label = str(vision.get("label", "unknown"))
        sig = (state, mode, looking_away, low_light, v_label)
        if sig == self._last_camera_sig:
            return
        prev = self._last_camera_sig
        self._last_camera_sig = sig

        ev_label = v_label
        ev_conf_raw = vision.get("confidence", 0.0)

        if state == "DROWSY" and (mode == "NINJA_IMU" or imu.get("label") == "drowsy_nod"):
            ev_name, severity, detail = (
                "IMU_DROWSY_NOD",
                "warn",
                "Micro-sleep head nod detected via IMU — wake-up alarm",
            )
            ev_label = str(imu.get("label", "drowsy_nod"))
            ev_conf_raw = imu.get("confidence", 0.8)
        elif state == "DROWSY":
            ev_name, severity, detail = (
                "DROWSY",
                "warn",
                "Sustained eye closure (1.5s+) — wake-up alarm",
            )
        elif state == "ALERT" and looking_away:
            ev_name, severity, detail = (
                "LOOK_AWAY",
                "warn",
                "Head turned away from road (>= 2s)",
            )
        elif state == "NINJA_IMU" and low_light:
            ev_name, severity, detail = (
                "LOW_LIGHT",
                "warn",
                "Low ambient light — camera visibility impaired",
            )
        elif state == "NINJA_IMU":
            ev_name, severity, detail = (
                "OCCLUDED",
                "warn",
                "Eyes occluded (sunglasses/mask) — camera fallback",
            )
        elif state == "PARKED":
            ev_name, severity, detail = (
                "PARKED",
                "muted",
                "No driver detected — system idle",
            )
        elif state == "ALERT" and prev is not None and prev[0] != "ALERT" or (
            state == "ALERT" and prev is not None and prev[2]
        ):
            ev_name, severity, detail = (
                "ALERT_RECOVERED",
                "ok",
                "Driver attentive — eyes open & forward",
            )
        else:
            return

        try:
            conf = float(ev_conf_raw)
        except (TypeError, ValueError):
            conf = 0.0
        self._append_event_locked(ev_name, ev_label, conf, severity, detail)

    def clear_logs(self) -> dict[str, Any]:
        """Clear offline emergency log and camera event entries."""
        self.notifier.log.clear()
        with self._lock:
            self._camera_events.clear()
            self._last_camera_sig = (
                self._state["state"],
                self._state["mode"],
                bool(self._state["vision"].get("looking_away", False)),
                bool(self._state["vision"].get("low_light", False)),
                str(self._state["vision"].get("label", "alert")),
            )
            self._state["status_note"] = "Event and emergency logs cleared"
            self._state["updated_ts"] = int(time.time())
            self._notify_listeners_locked()
        return self.get_snapshot()

    def apply_mock_scenario(
        self,
        scenario: str,
        tick_interval: float | None = None,
    ) -> dict[str, Any]:
        """Trigger a named demo scenario for rehearsals and stage testing."""
        name = scenario.strip().lower()
        if name == "parked":
            return self.update_state(
                {
                    "state": "PARKED",
                    "mode": "CAR",
                    "countdown": 10,
                    "vision": {"label": "no_driver", "confidence": 0.95, "low_light": False},
                    "imu": {"label": "idle_parked", "confidence": 0.97, "g_peak": 0.98, "post_impact_still": False},
                    "status_note": "Engine off / Parked",
                }
            )
        if name == "car_alert":
            return self.update_state(
                {
                    "state": "ALERT",
                    "mode": "CAR",
                    "countdown": 10,
                    "vision": {"label": "alert", "confidence": 0.97, "low_light": False, "looking_away": False},
                    "imu": {"label": "normal_ride", "confidence": 0.94, "g_peak": 1.01, "post_impact_still": False},
                    "status_note": "Act 1: Car Mode — Driver focused & eyes open",
                }
            )
        if name == "car_drowsy":
            return self.update_state(
                {
                    "state": "DROWSY",
                    "mode": "CAR",
                    "countdown": 10,
                    "vision": {"label": "drowsy", "confidence": 0.94, "low_light": False},
                    "imu": {"label": "normal_ride", "confidence": 0.91, "g_peak": 1.03, "post_impact_still": False},
                    "status_note": "Act 1: Sustained closed eyes — wake-up alarm triggered",
                }
            )
        if name == "ninja_imu":
            return self.update_state(
                {
                    "state": "NINJA_IMU",
                    "mode": "NINJA_IMU",
                    "countdown": 10,
                    "vision": {"label": "ninja_lead", "confidence": 0.96, "low_light": False},
                    "imu": {"label": "normal_ride", "confidence": 0.93, "g_peak": 1.08, "post_impact_still": False},
                    "status_note": "Act 2: Face masked/sunglasses -> IMU Fallback Active",
                }
            )
        if name == "ninja_drowsy":
            return self.update_state(
                {
                    "state": "DROWSY",
                    "mode": "NINJA_IMU",
                    "countdown": 10,
                    "vision": {"label": "ninja_lead", "confidence": 0.95, "low_light": False},
                    "imu": {"label": "drowsy_nod", "confidence": 0.92, "g_peak": 1.68, "post_impact_still": False},
                    "status_note": "Act 2: Micro-sleep head nod caught by Modulino IMU",
                }
            )
        if name == "camera_look_away":
            return self.update_state(
                {
                    "state": "ALERT",
                    "mode": "CAR",
                    "countdown": 10,
                    "vision": {
                        "label": "alert",
                        "confidence": 0.91,
                        "low_light": False,
                        "looking_away": True,
                        "calibrating": False,
                    },
                    "status_note": "Driver looking away (>= 2s) — distraction alert",
                }
            )
        if name == "camera_low_light":
            return self.update_state(
                {
                    "state": "NINJA_IMU",
                    "mode": "NINJA_IMU",
                    "countdown": 10,
                    "vision": {
                        "label": "ninja_lead",
                        "confidence": 0.88,
                        "low_light": True,
                        "looking_away": False,
                        "calibrating": False,
                    },
                    "status_note": "Low-light environment — camera impaired, fallback active",
                }
            )
        if name == "pothole_rejected":
            current = self.state
            safe_mode = "NINJA_IMU" if current["mode"] == "NINJA_IMU" else "CAR"
            safe_state = "NINJA_IMU" if safe_mode == "NINJA_IMU" else "ALERT"
            return self.update_state(
                {
                    "state": safe_state,
                    "mode": safe_mode,
                    "countdown": 10,
                    "pothole_rejected": True,
                    "imu": {"label": "normal_ride", "confidence": 0.90, "g_peak": 3.45, "post_impact_still": False},
                    "status_note": "Pothole bump (3.45 G) rejected — rider kept moving",
                }
            )
        if name == "crash_countdown":
            return self.start_crash_countdown(
                seconds=10,
                g_peak=4.85,
                source="mock_simulator",
                tick_interval=tick_interval,
            )
        if name == "crash_sos":
            return self.update_state(
                {
                    "state": "SOS",
                    "countdown": 0,
                    "imu": {"label": "crash_impact", "confidence": 0.98, "g_peak": 5.20, "post_impact_still": True},
                    "status_note": "Act 3: Impact + stillness confirmed — SOS dispatched",
                    "source": "mock_simulator",
                }
            )
        if name == "cancel":
            return self.cancel_countdown(reason="mock_cancel")

        raise ValueError(f"Unknown scenario: {scenario!r}")

    def start(self, background: bool = True) -> None:
        """Start the HTTP/SSE server (and optional HTTPS server for phone camera)."""
        if self._httpd is not None:
            return

        self._stop_event.clear()
        handler_cls = self._build_handler()
        ThreadingHTTPServer.allow_reuse_address = True
        self._httpd = ThreadingHTTPServer((self.host, self.port), handler_cls)
        self._httpd.daemon_threads = True

        if self.https_port is not None:
            certs = ensure_self_signed_cert(cert_dir=self.cert_dir)
            if certs is not None:
                cert_path, key_path = certs
                try:
                    httpsd = ThreadingHTTPServer((self.host, self.https_port), handler_cls)
                    httpsd.daemon_threads = True
                    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
                    httpsd.socket = ctx.wrap_socket(httpsd.socket, server_side=True)
                    self._httpsd = httpsd
                    self._https_thread = threading.Thread(
                        target=self._httpsd.serve_forever,
                        kwargs={"poll_interval": 0.25},
                        daemon=True,
                    )
                    self._https_thread.start()
                except Exception:
                    self._httpsd = None
                    self._https_thread = None

        if background:
            self._server_thread = threading.Thread(
                target=self._httpd.serve_forever,
                kwargs={"poll_interval": 0.25},
                daemon=True,
            )
            self._server_thread.start()
        else:
            self._httpd.serve_forever(poll_interval=0.25)

    def stop(self) -> None:
        """Shut down HTTP/HTTPS servers and any active countdown tickers."""
        self._stop_event.set()
        with self._lock:
            self._countdown_gen += 1
            self._cond.notify_all()

        for srv_attr, thr_attr in (("_httpd", "_server_thread"), ("_httpsd", "_https_thread")):
            srv = getattr(self, srv_attr)
            if srv is not None:
                try:
                    srv.shutdown()
                except Exception:
                    pass
                try:
                    srv.server_close()
                except Exception:
                    pass
                setattr(self, srv_attr, None)

            thr = getattr(self, thr_attr)
            if thr is not None:
                thr.join(timeout=2.0)
                setattr(self, thr_attr, None)

    def _build_handler(self) -> type[BaseHTTPRequestHandler]:
        parent = self

        class DriveGuardRequestHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                # Keep terminal output focused on startup/events rather than per-poll logs.
                return

            def _send_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _send_file(self, file_path: Path) -> None:
                if not file_path.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                    return
                content_type, _ = mimetypes.guess_type(str(file_path))
                if file_path.suffix == ".js":
                    content_type = "application/javascript"
                elif file_path.suffix == ".css":
                    content_type = "text/css"
                elif file_path.suffix == ".html":
                    content_type = "text/html"
                data = file_path.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", f"{content_type or 'application/octet-stream'}; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _read_json_body(self) -> dict[str, Any]:
                length_raw = self.headers.get("Content-Length", "0")
                try:
                    length = int(length_raw)
                except ValueError as exc:
                    raise ValueError("Invalid Content-Length") from exc
                if length <= 0:
                    return {}
                raw = self.rfile.read(length)
                try:
                    data = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ValueError("Invalid JSON body") from exc
                if not isinstance(data, dict):
                    raise ValueError("JSON body must be an object")
                return data

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                path = parsed.path

                if path == "/":
                    self._send_file(STATIC_DIR / "index.html")
                    return
                if path == "/phone":
                    self._send_file(STATIC_DIR / "phone.html")
                    return
                if path.startswith("/static/"):
                    rel = path[len("/static/"):]
                    if not rel or "\\" in rel:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                        return
                    candidate = (STATIC_DIR / rel).resolve()
                    static_root = STATIC_DIR.resolve()
                    if not candidate.is_relative_to(static_root) or not candidate.is_file():
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                        return
                    self._send_file(candidate)
                    return
                if path == "/api/state":
                    self._send_json(HTTPStatus.OK, parent.get_snapshot())
                    return
                if path == "/api/camera/preview.jpg":
                    if self.headers.get("Sec-Fetch-Site") == "cross-site":
                        self._send_json(HTTPStatus.FORBIDDEN, {"error": "Open the dashboard to view the camera"})
                        return
                    jpeg = parent.get_preview() if parent.get_preview else None
                    if jpeg is None:
                        self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Waiting for camera frames"})
                        return
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Length", str(len(jpeg)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                    self.end_headers()
                    self.wfile.write(jpeg)
                    return
                if path == "/api/events":
                    self._handle_sse()
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

            def do_POST(self) -> None:
                parsed = urlparse(self.path)
                path = parsed.path

                if path == "/api/frame":
                    self._handle_frame_upload()
                    return
                if path == "/api/sos/location":
                    self._handle_phone_location()
                    return

                try:
                    body = self._read_json_body()
                    if path == "/api/state":
                        auto_countdown = bool(body.pop("auto_countdown", False))
                        snap = parent.update_state(body, auto_countdown=auto_countdown)
                        self._send_json(HTTPStatus.OK, snap)
                        return
                    if path == "/api/cancel":
                        reason = str(body.get("reason", "phone_button"))
                        snap = parent.cancel_countdown(reason=reason)
                        self._send_json(HTTPStatus.OK, snap)
                        return
                    if path == "/api/sos/test":
                        snap = parent.trigger_test_sos()
                        self._send_json(HTTPStatus.OK, snap)
                        return
                    if path == "/api/logs/clear":
                        snap = parent.clear_logs()
                        self._send_json(HTTPStatus.OK, snap)
                        return
                    if path == "/api/mock/scenario":
                        scenario = str(body.get("scenario", ""))
                        tick_val = body.get("tick_interval")
                        tick_float = float(tick_val) if tick_val is not None else None
                        snap = parent.apply_mock_scenario(scenario, tick_interval=tick_float)
                        self._send_json(HTTPStatus.OK, snap)
                        return
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

            def _handle_phone_location(self) -> None:
                host = self.headers.get("Host")
                origin = self.headers.get("Origin")
                if not isinstance(self.connection, ssl.SSLSocket) or not host or origin != f"https://{host}":
                    self.close_connection = True
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Open the phone page over HTTPS"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 1024:
                        self.close_connection = True
                        raise ValueError("Invalid location payload size")
                    expires_in_ms = parent._update_phone_location(self._read_json_body())
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                if expires_in_ms is None:
                    self._send_json(HTTPStatus.CONFLICT, {"error": "Another session is active or this session was stopped"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "expires_in_ms": expires_in_ms})

            def _handle_frame_upload(self) -> None:
                length_raw = self.headers.get("Content-Length", "0")
                try:
                    length = int(length_raw)
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length"})
                    return
                if length <= 0:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Empty frame body"})
                    return
                if length > 2_000_000:
                    self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Frame too large"})
                    return

                raw = self.rfile.read(length)
                ctype = self.headers.get("Content-Type", "").lower()
                if ctype.startswith("application/json"):
                    try:
                        data = json.loads(raw.decode("utf-8"))
                        jpeg_bytes = base64.b64decode(data["jpeg_b64"], validate=True)
                    except (KeyError, ValueError, TypeError, UnicodeDecodeError, binascii.Error):
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON frame payload"})
                        return
                else:
                    jpeg_bytes = raw

                if not jpeg_bytes:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Empty JPEG bytes"})
                    return

                source = str(self.headers.get("X-Camera-Source", "phone")).strip() or "phone"
                if parent.on_frame is not None:
                    try:
                        parent.on_frame(jpeg_bytes, source)
                    except Exception:
                        pass

                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "bytes": len(jpeg_bytes), "source": source},
                )

            def _handle_sse(self) -> None:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "keep-alive")
                self.end_headers()

                last_version = -1
                last_heartbeat = time.monotonic()

                while not parent._stop_event.is_set():
                    with parent._cond:
                        if parent._version == last_version:
                            parent._cond.wait(timeout=0.5)
                        current_version = parent._version

                    if parent._stop_event.is_set():
                        break

                    try:
                        if current_version != last_version:
                            last_version = current_version
                            payload = json.dumps(parent.get_snapshot(), ensure_ascii=False)
                            self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                            self.wfile.flush()
                            last_heartbeat = time.monotonic()
                        elif time.monotonic() - last_heartbeat >= 10.0:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                            last_heartbeat = time.monotonic()
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                        break

        return DriveGuardRequestHandler
