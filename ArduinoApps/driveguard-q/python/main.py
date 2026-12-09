"""DriveGuard Q — UNO Q Linux MPU entry point (Arduino App Lab `python/main.py`). Owner: Hùng (C).

Wires together:
  MCU (sketch.ino)  --Bridge notify "imu_sample"-->  FusionEngine (fusion.py)
  Vision (Kiên, A) / IMU model (Hưng, B) --JSON-->  FusionEngine
  FusionEngine  --update_state / start_crash_countdown-->  DriveGuardServer (Thịnh, D)
  DriveGuardServer --on_state_change--> Bridge.call("set_led_state") / ("set_countdown")

Runs on the board (arduino.app_utils available) OR on a laptop (Bridge is simulated,
LED commands are logged) so everyone can integrate before getting the board.

Sensor inbox (TCP :8071, newline-delimited JSON), for Kiên's vision process and the mock feeder:
  {"type": "vision", "label": "drowsy", "confidence": 0.93, "low_light": false, "ts": 0}
  {"type": "imu", "label": "drowsy_nod", "confidence": 0.88, "g_peak": 1.4, "ts": 0}
  {"type": "imu_sample", "v": [ax, ay, az, gx, gy, gz]}
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import queue
import socketserver
import sys
import threading
import time
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
# driveguard_ui lives at the repo root during development and is copied next to main.py on the board.
for _candidate in (HERE, *HERE.parents):
    if (_candidate / "driveguard_ui").is_dir():
        sys.path.insert(0, str(_candidate))
        break
sys.path.insert(0, str(HERE))

from driveguard_ui import DriveGuardServer  # noqa: E402
from driveguard_ui.mock_simulator import load_dotenv  # noqa: E402
from fusion import IMU_LABELS, VISION_LABELS, FusionConfig, FusionEngine  # noqa: E402
from imu_model import ImuWindow, load_classifier  # noqa: E402

try:
    from arduino.app_utils import App, Bridge  # type: ignore

    ON_BOARD = True
except ImportError:  # laptop development
    App = Bridge = None
    ON_BOARD = False

log = logging.getLogger("driveguard")

CRASH_STATES = frozenset({"CRASH_COUNTDOWN", "SOS"})
PUSH_INTERVAL_S = 0.5
POTHOLE_BANNER_S = 3.0


def _normalize_bgr_frame(frame: Any, is_rgb: bool = False) -> Any:
    """Convert PIL Images or RGB arrays into contiguous uint8 BGR arrays for DriverVision."""
    if frame is None:
        return None
    import numpy as np

    if not isinstance(frame, np.ndarray):
        if hasattr(frame, "convert"):
            arr = np.asarray(frame.convert("RGB"), dtype=np.uint8)
            return np.ascontiguousarray(arr[:, :, ::-1])
        arr = np.asarray(frame)
    else:
        arr = frame

    if arr.ndim == 3 and arr.shape[2] >= 3 and is_rgb:
        arr = arr[:, :, :3][:, :, ::-1]
    if arr.dtype != np.uint8:
        arr = arr.astype(np.uint8)
    return np.ascontiguousarray(arr)


class MultiSourceCamera:
    """Switches automatically between uploaded phone JPEGs and a primary capture source."""

    def __init__(
        self,
        primary_capture: Callable[[], Any] | None = None,
        primary_name: str = "laptop",
        phone_ttl_s: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._primary_capture = primary_capture
        self._primary_name = primary_name
        self._phone_ttl_s = float(phone_ttl_s)
        self._clock = clock
        self._lock = threading.Lock()
        self._phone_frame: Any = None
        self._phone_ts = -1e9
        self._phone_source = "phone"
        self._primary_ts = -1e9
        self._preview_frame: Any = None
        self._preview_ts = -1e9

    def set_primary(self, primary_capture: Callable[[], Any] | None, primary_name: str = "laptop") -> None:
        with self._lock:
            self._primary_capture = primary_capture
            self._primary_name = primary_name

    def push_phone_jpeg(self, jpeg_bytes: bytes, source: str = "phone") -> bool:
        import cv2
        import numpy as np

        arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is None:
            return False
        now = self._clock()
        with self._lock:
            self._phone_frame = frame
            self._phone_ts = now
            self._phone_source = source or "phone"
        return True

    def capture(self) -> Any:
        now = self._clock()
        with self._lock:
            if now - self._phone_ts <= self._phone_ttl_s:
                frame = self._phone_frame
                self._phone_frame = None
                if frame is not None:
                    self._preview_frame, self._preview_ts = frame, now
                return frame
            primary = self._primary_capture
            primary_name = self._primary_name

        if primary is not None:
            frame = primary()
            if frame is not None:
                now_after = self._clock()
                with self._lock:
                    if now_after - self._phone_ts <= self._phone_ttl_s:
                        return None
                    self._preview_frame, self._preview_ts = frame, now_after
                    self._primary_ts = now_after
                return frame
        return None

    def preview_jpeg(self) -> bytes | None:
        with self._lock:
            if self._preview_frame is None or self._clock() - self._preview_ts > 2:
                return None
            frame = self._preview_frame
        import cv2

        ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
        return jpeg.tobytes() if ok else None

    @property
    def active_source(self) -> str:
        now = self._clock()
        with self._lock:
            if now - self._phone_ts <= self._phone_ttl_s:
                return self._phone_source
            if now - self._primary_ts <= self._phone_ttl_s:
                return self._primary_name
            return "none"


def _open_primary_camera() -> tuple[Callable[[], Any] | None, str]:
    """Open configured primary camera source (ws, usb, laptop, or off)."""
    source = os.environ.get("DRIVEGUARD_CAMERA", "ws" if ON_BOARD else "off").strip().lower()
    if source == "off":
        return None, "none"
    fps = int(os.environ.get("DRIVEGUARD_CAMERA_FPS", "15"))  # drop to 8 if the board is slow
    is_rgb = os.environ.get("DRIVEGUARD_CAMERA_RGB", "0") == "1"

    if source in ("ws", "usb"):
        from arduino.app_peripherals.camera import Camera  # type: ignore

        cam = Camera("ws://0.0.0.0:8070" if source == "ws" else 0, resolution=(640, 480), fps=fps)
        cam.start()
        return (lambda: _normalize_bgr_frame(cam.capture(), is_rgb=is_rgb)), ("laptop" if source == "ws" else "usb")

    import cv2

    cap = cv2.VideoCapture(int(os.environ.get("DRIVEGUARD_CAMERA_INDEX", "0")))
    return (lambda: (lambda ok_frame: ok_frame[1] if ok_frame[0] else None)(cap.read())), "laptop"


def start_camera(on_result: Any, camera_mux: MultiSourceCamera | None = None) -> Any:
    """Start Kiên's (A) VisionService backed by MultiSourceCamera (laptop + phone)."""
    allow_phone = os.environ.get("DRIVEGUARD_PHONE_CAMERA", "1" if ON_BOARD else "0") == "1"
    source = os.environ.get("DRIVEGUARD_CAMERA", "ws" if ON_BOARD else "off").strip().lower()
    if source == "off" and not allow_phone:
        return None
    try:
        from camera.driver_vision import VisionService

        primary_capture: Callable[[], Any] | None = None
        primary_name = "none"
        if source != "off":
            try:
                primary_capture, primary_name = _open_primary_camera()
            except Exception as exc:
                log.warning("Primary camera source (%s) failed (%s) — phone camera still ready", source, exc)

        if camera_mux is not None:
            camera_mux.set_primary(primary_capture, primary_name)
            capture_fn = camera_mux.capture
        elif primary_capture is not None:
            capture_fn = primary_capture
        else:
            return None

        service = VisionService(capture_fn, on_result).start()
        log.info("Camera VisionService started (primary=%s, phone_inbox=%s)", primary_name, allow_phone)
        return service
    except Exception as exc:
        log.error("Camera failed to start (%s) — continuing in IMU-only mode", exc)
        return None


class McuLink:
    """Serialises every Bridge.call through one worker thread (UI/countdown threads call this)."""

    def __init__(self) -> None:
        self._q: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=64)
        self._last: dict[str, Any] = {}
        threading.Thread(target=self._run, name="mcu-link", daemon=True).start()

    def _send(self, method: str, arg: Any) -> None:
        if self._last.get(method) == arg:
            return
        self._last[method] = arg
        try:
            self._q.put_nowait((method, arg))
        except queue.Full:
            log.warning("MCU queue full, dropping %s(%r)", method, arg)

    def set_led_state(self, state: str) -> None:
        self._send("set_led_state", state)

    def set_countdown(self, seconds: int) -> None:
        self._send("set_countdown", int(seconds))

    def _run(self) -> None:
        while True:
            method, arg = self._q.get()
            if ON_BOARD:
                try:
                    Bridge.call(method, arg)
                except Exception as exc:
                    log.warning("Bridge.call(%s, %r) failed: %s", method, arg, exc)
            else:
                log.info("[MCU-SIM] %s(%r)", method, arg)


class DriveGuardApp:
    def __init__(
        self,
        ui_port: int = 8080,
        inbox_port: int = 8071,
        https_port: int | None = None,
    ) -> None:
        self.cfg = FusionConfig.from_env()
        self.fusion = FusionEngine(self.cfg)
        self.classifier = load_classifier(self.cfg.impact_g)
        self.window = ImuWindow(self.classifier.window_samples, stride_samples=10)  # 200 ms @ 50 Hz
        self._window_lock = threading.Lock()
        self.mcu = McuLink()
        self.camera_mux = MultiSourceCamera()
        self.ui = DriveGuardServer(
            host="0.0.0.0", port=ui_port,
            https_port=https_port,
            on_cancel=self._on_cancel, on_state_change=self._on_ui_state,
            on_frame=self._on_phone_frame,
            get_preview=self.camera_mux.preview_jpeg,
        )
        self.inbox_port = inbox_port
        self._inbox: socketserver.ThreadingTCPServer | None = None
        self._last_push = 0.0
        self._last_key: tuple[str, str, bool, str, str, bool, bool] | None = None
        self._pothole_until = 0.0
        self._pothole_note = ""
        self.helmet_tap_cancel = os.environ.get("DRIVEGUARD_HELMET_TAP_CANCEL", "0") == "1"
        self.camera_only = os.environ.get("DRIVEGUARD_CAMERA_ONLY", "0") == "1"
        self._look_away_until = 0.0
        self._look_away_lock = threading.Lock()
        self._imu_stream_logged = False
        self.vision: Any = None

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self.ui.start(background=True)
        self._start_inbox()
        if ON_BOARD:
            Bridge.provide("imu_sample", self.handle_imu_sample)
        self.vision = start_camera(self._on_camera_result, camera_mux=self.camera_mux)
        self.mcu.set_led_state(self.fusion.state)
        log.info("DriveGuard Q up | dashboard :%d (https=%s) | sensor inbox :%d | board=%s | imu model=%s | camera=%s",
                 self.ui.actual_port, self.ui.actual_https_port, self.inbox_port, ON_BOARD,
                 type(self.classifier).__name__, "on" if self.vision else "off (inbox / IMU only)")

    def _on_phone_frame(self, jpeg_bytes: bytes, source: str) -> None:
        self.camera_mux.push_phone_jpeg(jpeg_bytes, source=source)

    def _on_camera_result(self, message: dict[str, Any], events: Any) -> None:
        # Runs on Kiên's camera thread; FusionEngine locks internally.
        self.fusion.on_vision(message)
        event_names = {
            ev[0] if isinstance(ev, (tuple, list)) and ev else ev
            for ev in (events or ())
        }
        now = time.monotonic()
        with self._look_away_lock:
            if "LOOK_AWAY" in event_names:
                self._look_away_until = now + 2.5
                log.debug("camera event LOOK_AWAY")
            elif "CAN_SEE" in event_names or "EYES_CLOSED" in event_names:
                self._look_away_until = 0.0

    def stop(self) -> None:
        if self.vision is not None:
            self.vision.stop()
        if self._inbox is not None:
            self._inbox.shutdown()
            self._inbox.server_close()
        self.ui.stop()

    def _start_inbox(self) -> None:
        app = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                for raw in self.rfile:
                    try:
                        app.handle_message(json.loads(raw.decode("utf-8")))
                    except (ValueError, TypeError) as exc:
                        log.debug("bad inbox line %r: %s", raw[:80], exc)

        socketserver.ThreadingTCPServer.allow_reuse_address = True
        self._inbox = socketserver.ThreadingTCPServer(("0.0.0.0", self.inbox_port), Handler)
        self._inbox.daemon_threads = True
        threading.Thread(target=self._inbox.serve_forever, name="inbox", daemon=True).start()

    # ------------------------------------------------------------------ inputs
    def handle_imu_sample(self, ax: float, ay: float, az: float,
                          gx: float, gy: float, gz: float) -> None:
        sample = (float(ax), float(ay), float(az), float(gx), float(gy), float(gz))
        if not self._imu_stream_logged:
            self._imu_stream_logged = True
            log.info("Modulino IMU stream live (a=%.2f,%.2f,%.2f G | g=%.1f,%.1f,%.1f dps)", *sample)
        self.fusion.on_imu_sample(*sample)
        with self._window_lock:
            self.window.push(sample)

    def handle_message(self, msg: dict[str, Any]) -> None:
        kind = msg.get("type")
        if kind == "imu_sample":
            self.handle_imu_sample(*msg["v"][:6])
        elif kind == "vision" or (kind is None and msg.get("label") in VISION_LABELS):
            self.fusion.on_vision(msg)
        elif kind == "imu" or (kind is None and msg.get("label") in IMU_LABELS):
            self.fusion.on_imu_result(msg)

    # ------------------------------------------------------------------ UI callbacks
    def _on_ui_state(self, state: dict[str, Any]) -> None:
        led = state.get("led_state", state.get("state", "ALERT"))
        if led == "CRASH_COUNTDOWN":
            self.mcu.set_countdown(state.get("countdown", self.cfg.countdown_s))
        self.mcu.set_led_state(led)
        if led in CRASH_STATES:
            self.fusion.latch()  # also covers countdowns started from the dashboard mock buttons

    def _on_cancel(self, reason: str) -> None:
        log.info("Crash countdown cancelled (%s)", reason)
        self.fusion.clear_latch()
        self._last_key = None  # force an immediate fresh push

    # ------------------------------------------------------------------ main loop
    def step(self) -> None:
        window = None
        with self._window_lock:
            if self.window.ready():
                window = self.window.take()
        if window is not None:
            self.fusion.on_imu_result(self.classifier.classify(window))

        snap = self.fusion.tick()

        for kind, info in self.fusion.pop_events():
            if kind == "crash":
                log.warning("CRASH confirmed: %.2f G, tilt %.0f° -> %ds countdown",
                            info["g_peak"], info["tilt_deg"], self.cfg.countdown_s)
                self.ui.start_crash_countdown(seconds=self.cfg.countdown_s,
                                              g_peak=info["g_peak"], source="imu_2stage")
            elif kind == "pothole":
                if info.get("reason") == "upright_stop":
                    note = f"Bump ({info['g_peak']:.2f} G) rejected — bike stayed upright ({info['tilt_deg']:.0f}°)"
                else:
                    note = f"Bump ({info['g_peak']:.2f} G) rejected — rider kept moving"
                log.info(note)
                self._pothole_until = time.monotonic() + POTHOLE_BANNER_S
                self._pothole_note = note
                self._last_key = None
            elif kind == "helmet_tap" and self.helmet_tap_cancel:
                if self.ui.state["state"] == "CRASH_COUNTDOWN":
                    self.ui.cancel_countdown(reason="helmet_tap")

        if self.fusion.latched or self.ui.state["state"] in CRASH_STATES:
            return  # the UI server owns the countdown / SOS until the driver cancels

        now = time.monotonic()
        if self.camera_only and snap.get("vision", {}).get("label") == "no_driver":
            snap = {**snap, "state": "PARKED", "mode": "CAR"}

        with self._look_away_lock:
            looking_away = now < self._look_away_until and snap["state"] == "ALERT"
        cam_source = self.camera_mux.active_source
        imu_snap = snap.get("imu", {})
        imu_label = str(imu_snap.get("label", ""))
        imu_verifying = bool(imu_snap.get("verifying_crash", False))
        imu_connected = bool(imu_snap.get("connected", False))

        key = (snap["state"], snap["mode"], looking_away, cam_source, imu_label, imu_verifying, imu_connected)
        if key == self._last_key and now - self._last_push < PUSH_INTERVAL_S:
            return
        if key != self._last_key:
            log.info("State -> %s (mode %s, look_away=%s, src=%s, imu=%s, verify=%s, imu_up=%s)", *key)
        payload = {**snap, "camera_source": cam_source, "vision": dict(snap["vision"])}
        payload["vision"]["looking_away"] = looking_away
        if now < self._pothole_until:
            payload.update({"pothole_rejected": True, "status_note": self._pothole_note})
        self.ui.update_state(payload)
        self._last_key, self._last_push = key, now

    def loop_once(self) -> None:
        try:
            self.step()
        except Exception:
            log.exception("fusion step failed")  # keep the demo alive no matter what
        time.sleep(0.05)  # 20 Hz


def main() -> None:
    logging.basicConfig(level=os.environ.get("DRIVEGUARD_LOG", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for env_dir in (HERE, *HERE.parents):
        if (env_dir / ".env").is_file():
            load_dotenv(env_dir / ".env")
            break

    https_raw = int(os.environ.get("DRIVEGUARD_HTTPS_PORT", "8443"))
    app = DriveGuardApp(
        ui_port=int(os.environ.get("DRIVEGUARD_PORT", "8080")),
        inbox_port=int(os.environ.get("DRIVEGUARD_INBOX_PORT", "8071")),
        https_port=https_raw if https_raw > 0 else None,
    )
    app.start()
    if ON_BOARD:
        App.run(user_loop=app.loop_once)
    else:
        try:
            while True:
                app.loop_once()
        except KeyboardInterrupt:
            pass
        finally:
            app.stop()


if __name__ == "__main__":
    main()
