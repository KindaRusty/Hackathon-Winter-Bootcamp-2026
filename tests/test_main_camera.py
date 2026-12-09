"""Tests for Hùng's (C) camera integration in main.py: live looking_away, LED mapping, FPS meter."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import types
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ArduinoApps" / "driveguard-q" / "python"))

import main as dg  # noqa: E402
from fusion import FusionConfig, FusionEngine  # noqa: E402


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class FakeMcu:
    def __init__(self) -> None:
        self.led: list[str] = []
        self.countdown: list[int] = []

    def set_led_state(self, state: str) -> None:
        if not self.led or self.led[-1] != state:
            self.led.append(state)

    def set_countdown(self, seconds: int) -> None:
        self.countdown.append(seconds)


def make_app() -> tuple[dg.DriveGuardApp, FakeClock, FakeMcu]:
    app = dg.DriveGuardApp(ui_port=0, inbox_port=0, https_port=None)
    clock = FakeClock()
    app.fusion = FusionEngine(FusionConfig(), clock=clock)
    app.mcu = FakeMcu()
    return app, clock, app.mcu


def camera_frame(app: dg.DriveGuardApp, clock: FakeClock, looking_away: bool | None, label: str = "alert") -> None:
    clock.t += 0.1
    info = {} if looking_away is None else {"looking_away": looking_away, "turn": 0.4 if looking_away else 0.0}
    app._on_camera_result({"label": label, "confidence": 0.95, "low_light": False}, [], info)


def settle_alert(app: dg.DriveGuardApp, clock: FakeClock) -> None:
    for _ in range(25):  # 2.5 s of visible face -> CAR / ALERT
        camera_frame(app, clock, False)
        app._last_push = 0.0
        app.step()
    assert app.ui.state["state"] == "ALERT", app.ui.state["state"]


def push(app: dg.DriveGuardApp) -> dict:
    app._last_push = 0.0
    app.step()
    return app.ui.state


class CameraPreviewTests(unittest.TestCase):
    def test_browser_camera_has_exclusive_input_until_timeout(self) -> None:
        import cv2

        clock = FakeClock()
        frame = cv2.imread(str(Path(__file__).resolve().parents[1] / "dataset_tests/benchmark_face.jpg"))
        jpeg = cv2.imencode(".jpg", frame)[1].tobytes()
        camera = dg.MultiSourceCamera(primary_capture=lambda: frame, clock=clock)
        self.assertTrue(camera.push_phone_jpeg(jpeg, source="laptop-browser"))
        self.assertIsNotNone(camera.capture())
        self.assertIsNone(camera.capture())
        self.assertEqual(camera.active_source, "laptop-browser")
        clock.t += 3
        self.assertIs(camera.capture(), frame)
        self.assertEqual(camera.active_source, "laptop")

    def test_http_preview_serves_latest_capture_and_expires(self) -> None:
        import cv2

        app, clock, _ = make_app()
        frame = cv2.imread(str(Path(__file__).resolve().parents[1] / "dataset_tests/benchmark_face.jpg"))
        app.camera_mux._clock = clock
        app.camera_mux.set_primary(lambda: frame)
        app.ui.start(background=True)
        self.addCleanup(app.ui.stop)
        url = f"http://127.0.0.1:{app.ui.actual_port}/api/camera/preview.jpg"

        with self.assertRaises(HTTPError) as missing:
            urlopen(url, timeout=2)
        self.assertEqual(missing.exception.code, 503)

        self.assertIs(app.camera_mux.capture(), frame)
        with urlopen(url, timeout=2) as response:
            self.assertEqual(response.headers["Content-Type"], "image/jpeg")
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertTrue(response.read().startswith(b"\xff\xd8"))

        clock.t += 3
        with self.assertRaises(HTTPError) as expired:
            urlopen(url, timeout=2)
        self.assertEqual(expired.exception.code, 503)


class LiveLookAwayTests(unittest.TestCase):
    def test_api_reports_detector_calibration_and_runtime(self) -> None:
        app, clock, _ = make_app()
        settle_alert(app, clock)
        for ready in (False, True):
            app._on_camera_result({"label": "alert", "confidence": 0.95}, [], {"ready": ready})
            vision = push(app)["vision"]
            self.assertEqual(vision["calibrating"], not ready)
            self.assertEqual(vision["runtime"], "uno_q" if dg.ON_BOARD else "laptop")
    def test_flag_follows_camera_and_turns_off_immediately(self) -> None:
        app, clock, _ = make_app()
        settle_alert(app, clock)
        camera_frame(app, clock, True)
        self.assertTrue(push(app)["vision"]["looking_away"])
        camera_frame(app, clock, False)
        self.assertFalse(push(app)["vision"]["looking_away"])  # no 2.5 s tail

    def test_long_turn_keeps_alert_on(self) -> None:
        # Plan test: turned for 6-8 s must stay DISTRACTED (old 2.5 s hold switched off mid-turn).
        app, clock, _ = make_app()
        settle_alert(app, clock)
        app._look_away_until = 0.0
        for _ in range(80):  # 8 s of frames that still report the head turned
            camera_frame(app, clock, True)
        app._look_away_until = -1.0  # prove the result does not depend on the legacy timer
        self.assertTrue(push(app)["vision"]["looking_away"])

    def test_legacy_event_without_info_still_works(self) -> None:
        app, clock, _ = make_app()
        settle_alert(app, clock)
        app._on_camera_result({"label": "alert", "confidence": 0.95}, [("LOOK_AWAY", 1.0)], {})
        self.assertTrue(push(app)["vision"]["looking_away"])

    def test_no_look_away_outside_alert(self) -> None:
        app, clock, _ = make_app()
        settle_alert(app, clock)
        for _ in range(25):
            camera_frame(app, clock, True, label="drowsy")
            push(app)
        state = app.ui.state
        self.assertEqual(state["state"], "DROWSY")
        self.assertFalse(state["vision"]["looking_away"])


class PhysicalLedTests(unittest.TestCase):
    def test_led_shows_look_away_then_back_to_ok(self) -> None:
        app, clock, mcu = make_app()
        settle_alert(app, clock)
        camera_frame(app, clock, True)
        push(app)
        camera_frame(app, clock, False)
        push(app)
        self.assertEqual(mcu.led[-2:], ["LOOK_AWAY", "ALERT"])

    def test_crash_countdown_beats_look_away(self) -> None:
        app, clock, mcu = make_app()
        settle_alert(app, clock)
        camera_frame(app, clock, True)
        push(app)
        app.ui.start_crash_countdown(seconds=10, g_peak=4.2, source="test")
        self.assertEqual(mcu.led[-1], "CRASH_COUNTDOWN")
        camera_frame(app, clock, True)
        push(app)  # fusion must not override the countdown
        self.assertEqual(mcu.led[-1], "CRASH_COUNTDOWN")
        app.ui.stop()


class FpsMeterTests(unittest.TestCase):
    def test_counts_processed_and_received_frames(self) -> None:
        clock = FakeClock()
        meter = dg.VisionFpsMeter(clock=clock)
        for _ in range(100):  # 10 s: 15 frames received/s, 9 processed/s
            for i in range(15):
                clock.t += 1 / 15
                meter.mark_received()
                if i < 9:
                    meter.mark_processed()
        snap = meter.snapshot()
        self.assertAlmostEqual(snap["fps"], 9.0, delta=0.3)
        self.assertAlmostEqual(snap["fps_30s"], 9.0, delta=0.3)
        self.assertAlmostEqual(snap["received_fps"], 15.0, delta=0.3)
        self.assertEqual(snap["frames_total"], 900)

    def test_startup_uses_elapsed_time_not_full_window(self) -> None:
        clock = FakeClock()
        meter = dg.VisionFpsMeter(clock=clock)
        for _ in range(20):  # 2 s at 10 fps
            clock.t += 0.1
            meter.mark_processed()
        self.assertAlmostEqual(meter.snapshot()["fps_30s"], 10.0, delta=0.6)


class StartCameraWrapperTests(unittest.TestCase):
    def test_passes_info_and_counts_real_process_calls(self) -> None:
        delivered: list[tuple] = []

        class FakeDriverVision:
            def __init__(self) -> None:
                self.info: dict = {}

            def process(self, frame, t):
                self.info = {"looking_away": True, "turn": 0.5}
                return {"label": "alert", "confidence": 0.9}, []

        class FakeVisionService:
            def __init__(self, capture, on_result):
                self.capture, self.on_result, self.vision = capture, on_result, FakeDriverVision()

            def start(self):
                for _ in range(3):
                    message, events = self.vision.process(self.capture(), 0.0)
                    self.on_result(message, events)
                return self

        class FakeMux:
            def set_primary(self, capture, name):
                pass

            def capture(self):
                return "frame"

        pkg, mod = types.ModuleType("camera"), types.ModuleType("camera.driver_vision")
        mod.VisionService = FakeVisionService
        saved = {k: sys.modules.get(k) for k in ("camera", "camera.driver_vision")}
        old_env = {k: os.environ.get(k) for k in ("DRIVEGUARD_CAMERA", "DRIVEGUARD_PHONE_CAMERA")}
        sys.modules.update({"camera": pkg, "camera.driver_vision": mod})
        os.environ.update({"DRIVEGUARD_CAMERA": "off", "DRIVEGUARD_PHONE_CAMERA": "1"})
        try:
            meter = dg.VisionFpsMeter()
            service = dg.start_camera(lambda m, e, i: delivered.append((m, e, i)), camera_mux=FakeMux(), fps_meter=meter)
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

        self.assertIsNotNone(service)
        self.assertEqual(len(delivered), 3)
        self.assertTrue(delivered[0][2]["looking_away"])
        self.assertEqual(meter.total_processed, 3)
        self.assertEqual(meter.snapshot()["frames_total"], 3)


if __name__ == "__main__":
    unittest.main()
