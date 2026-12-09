"""Unit and HTTP integration tests for driveguard_ui."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import ssl
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from driveguard_ui import DriveGuardServer, EmergencyLog, SOSNotifier


class DriveGuardUITests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.log_path = Path(self._tmpdir.name) / "emergency_log.jsonl"

        self._orig_token = os.environ.pop("TELEGRAM_BOT_TOKEN", None)
        self._orig_chat = os.environ.pop("TELEGRAM_CHAT_ID", None)

        self.cancel_reasons: list[str] = []
        self.notifier = SOSNotifier(log_path=self.log_path, location="Test Lab Hanoi")
        self.server = DriveGuardServer(
            host="127.0.0.1",
            port=0,
            notifier=self.notifier,
            on_cancel=self.cancel_reasons.append,
            tick_interval=0.05,
        )
        self.server.start(background=True)
        self.base_url = f"http://127.0.0.1:{self.server.actual_port}"

    def tearDown(self) -> None:
        self.server.stop()
        if self._orig_token is not None:
            os.environ["TELEGRAM_BOT_TOKEN"] = self._orig_token
        if self._orig_chat is not None:
            os.environ["TELEGRAM_CHAT_ID"] = self._orig_chat
        self._tmpdir.cleanup()

    def _get(self, path: str) -> tuple[int, str]:
        with urllib.request.urlopen(f"{self.base_url}{path}", timeout=3.0) as resp:
            return resp.status, resp.read().decode("utf-8")

    def _post_json(self, path: str, payload: dict) -> tuple[int, dict]:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_1_offline_emergency_log_and_notifier(self) -> None:
        record = self.notifier.trigger_sos(
            {"state": "SOS", "mode": "NINJA_IMU", "g_peak": 5.12}
        )
        self.assertEqual(record["telegram_status"], "offline_only")
        self.assertEqual(record["location"], "Test Lab Hanoi")
        self.assertEqual(record["g_peak"], 5.12)

        entries = EmergencyLog(self.log_path).read_recent(limit=10)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["id"], record["id"])

    def test_phone_location_is_fresh_private_and_revocable(self) -> None:
        phone_server = DriveGuardServer(
            host="127.0.0.1", port=0, https_port=0, notifier=self.notifier,
            cert_dir=Path(self._tmpdir.name) / "location-certs", tick_interval=0.01,
        )
        phone_server.start(background=True)
        self.addCleanup(phone_server.stop)
        origin = f"https://127.0.0.1:{phone_server.actual_https_port}"
        route = "/api/sos/location"
        session = "55bde815-52eb-4473-a01d-0e5e6f498524"
        fix = {"session": session, "latitude": 10.123456, "longitude": 106.123456,
               "accuracy": 30, "timestamp": time.time() * 1000}

        def post(payload, *, base=origin, header=origin):
            request = urllib.request.Request(
                base + route, data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json", "Origin": header},
            )
            try:
                with urllib.request.urlopen(request, context=ssl._create_unverified_context(), timeout=3) as response:
                    return response.status
            except urllib.error.HTTPError as error:
                return error.code

        self.assertEqual(post(fix, base=f"http://127.0.0.1:{phone_server.actual_port}"), 403)
        self.assertEqual(post(fix, header="https://example.org"), 403)
        self.assertEqual(post({**fix, "latitude": 95}), 400)
        self.assertEqual(post({**fix, "timestamp": fix["timestamp"] - 120000}), 400)
        self.assertEqual(post(fix), 200)
        self.assertEqual(post({**fix, "session": "4efeb763-1bb8-487e-81dd-89aee13ed8ce"}), 409)
        self.assertNotIn("106.123456", json.dumps(phone_server.get_snapshot()))

        with patch.object(self.notifier, "_send_telegram", return_value="sent") as send:
            phone_server.start_crash_countdown(seconds=1)
            deadline = time.monotonic() + 1
            while send.call_count == 0 and time.monotonic() < deadline:
                time.sleep(0.01)
            send.assert_called_once()
            self.assertIn("https://www.google.com/maps?q=10.123456,106.123456", send.call_args.args[0])
            phone_server.trigger_test_sos()
            self.assertIn("[TEST]", send.call_args.args[0])
            self.assertNotIn("106.123456", self.log_path.read_text(encoding="utf-8"))

            with patch("driveguard_ui.server.time.monotonic", return_value=time.monotonic() + 61):
                phone_server.trigger_test_sos()
            self.assertIn("Current location unavailable", send.call_args.args[0])
            self.assertEqual(post({"session": session, "clear": True}), 200)
            self.assertEqual(post(fix), 409)
            phone_server.trigger_test_sos()
            self.assertIn("Current location unavailable", send.call_args.args[0])
    def test_2_http_pages_static_and_state_schema(self) -> None:
        for path, needle in [
            ("/", "DriveGuard Q"),
            ("/phone", "I'm OK · Cancel SOS"),
            ("/static/app.js", "EventSource"),
            ("/static/styles.css", "--forest-ink"),
        ]:
            status, body = self._get(path)
            self.assertEqual(status, 200)
            self.assertIn(needle, body)

        status, state_raw = self._get("/api/state")
        self.assertEqual(status, 200)
        snap = json.loads(state_raw)
        for key in ("state", "mode", "led_state", "countdown", "vision", "imu", "emergency_log"):
            self.assertIn(key, snap)
        self.assertFalse(snap["telegram_configured"])

    def test_ui_distinguishes_sensor_reports_from_startup_defaults(self) -> None:
        initial = self.server.get_snapshot()
        self.assertFalse(initial["has_state"])
        self.assertEqual(initial["sensor_fields"], {"vision": [], "imu": []})

        partial = self.server.update_state({"state": "ALERT", "vision": {"confidence": 0.0}})
        self.assertTrue(partial["has_state"])
        self.assertEqual(partial["sensor_fields"], {"vision": ["confidence"], "imu": []})
        self.server.update_state({"imu": {"connected": True, "g_live": 0.0}})
        offline = self.server.update_state({"imu": {"connected": False}})
        self.assertEqual(offline["sensor_fields"]["imu"], ["connected"])

    def test_3_static_path_traversal_blocked(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(f"{self.base_url}/static/../server.py", timeout=3.0)
        self.assertIn(ctx.exception.code, (403, 404))

    def test_4_cancel_restores_ninja_imu_and_skips_sos_log(self) -> None:
        status, snap = self._post_json(
            "/api/state",
            {
                "state": "NINJA_IMU",
                "mode": "NINJA_IMU",
                "vision": {"label": "ninja_lead", "confidence": 0.96, "low_light": False},
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(snap["state"], "NINJA_IMU")

        status, snap = self._post_json(
            "/api/state",
            {
                "state": "CRASH_COUNTDOWN",
                "countdown": 4,
                "auto_countdown": True,
                "imu": {"label": "crash_impact", "confidence": 0.97, "g_peak": 4.9, "post_impact_still": True},
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(snap["state"], "CRASH_COUNTDOWN")

        status, cancelled = self._post_json("/api/cancel", {"reason": "phone_button"})
        self.assertEqual(status, 200)
        self.assertEqual(cancelled["state"], "NINJA_IMU")
        self.assertEqual(cancelled["mode"], "NINJA_IMU")
        self.assertFalse(cancelled["alarm_active"])
        self.assertEqual(self.cancel_reasons, ["phone_button"])

        # Wait past original 4 * 0.05s countdown to confirm ticker exited cleanly.
        time.sleep(0.35)
        self.assertEqual(len(self.notifier.log.read_recent()), 0)
        self.assertEqual(self.server.state["state"], "NINJA_IMU")

    def test_5_uncancelled_countdown_reaches_sos_and_logs_once(self) -> None:
        self.server.start_crash_countdown(seconds=3, g_peak=5.4, source="unit_test", tick_interval=0.05)

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if self.server.state["state"] == "SOS":
                break
            time.sleep(0.03)

        self.assertEqual(self.server.state["state"], "SOS")
        self.assertEqual(self.server.state["countdown"], 0)
        self.assertTrue(self.server.state["alarm_active"])

        # Give any extra ticks a brief moment; ensure only 1 SOS record exists.
        time.sleep(0.15)
        logs = self.notifier.log.read_recent()
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["state"], "SOS")
        self.assertEqual(logs[0]["g_peak"], 5.4)

    def test_6_mock_scenarios_flow(self) -> None:
        _, snap = self._post_json("/api/mock/scenario", {"scenario": "car_drowsy"})
        self.assertEqual(snap["state"], "DROWSY")
        self.assertTrue(snap["alarm_active"])

        _, snap = self._post_json("/api/mock/scenario", {"scenario": "ninja_imu"})
        self.assertEqual(snap["state"], "NINJA_IMU")
        self.assertEqual(snap["mode"], "NINJA_IMU")

        _, snap = self._post_json("/api/mock/scenario", {"scenario": "pothole_rejected"})
        self.assertEqual(snap["state"], "NINJA_IMU")
        self.assertTrue(snap["pothole_rejected"])
        self.assertFalse(snap["alarm_active"])

        _, snap = self._post_json(
            "/api/mock/scenario",
            {"scenario": "crash_countdown", "tick_interval": 0.05},
        )
        self.assertEqual(snap["state"], "CRASH_COUNTDOWN")

        _, snap = self._post_json("/api/mock/scenario", {"scenario": "cancel"})
        self.assertEqual(snap["state"], "NINJA_IMU")
        self.assertFalse(snap["alarm_active"])

    def test_7_camera_look_away_low_light_and_event_log(self) -> None:
        _, snap = self._post_json("/api/mock/scenario", {"scenario": "camera_look_away"})
        self.assertEqual(snap["state"], "ALERT")
        self.assertTrue(snap["vision"]["looking_away"])
        self.assertTrue(snap["alarm_active"])
        self.assertTrue(any(ev["event"] == "LOOK_AWAY" for ev in snap["camera_events"]))

        _, snap = self._post_json("/api/mock/scenario", {"scenario": "camera_low_light"})
        self.assertEqual(snap["state"], "NINJA_IMU")
        self.assertTrue(snap["vision"]["low_light"])
        self.assertTrue(any(ev["event"] == "LOW_LIGHT" for ev in snap["camera_events"]))

        _, cleared = self._post_json("/api/logs/clear", {})
        self.assertEqual(cleared["camera_events"], [])

    def test_8_unoq_main_look_away_and_frame_normalization(self) -> None:
        main_path = (
            Path(__file__).resolve().parent.parent
            / "ArduinoApps"
            / "driveguard-q"
            / "python"
            / "main.py"
        )
        spec = importlib.util.spec_from_file_location("driveguard_q_main", main_path)
        mod = importlib.util.module_from_spec(spec)
        assert spec is not None and spec.loader is not None
        spec.loader.exec_module(mod)

        app = mod.DriveGuardApp(ui_port=0, inbox_port=0)
        app._on_camera_result(
            {"label": "alert", "confidence": 0.95, "low_light": False, "ts": 1},
            [("LOOK_AWAY", 1.5)],
        )
        self.assertGreater(app._look_away_until, time.monotonic())

        app._on_camera_result(
            {"label": "alert", "confidence": 0.95, "low_light": False, "ts": 2},
            [("CAN_SEE", 2.0)],
        )
        self.assertEqual(app._look_away_until, 0.0)

        if importlib.util.find_spec("numpy") is not None:
            import numpy as np

            rgb = np.zeros((2, 2, 3), dtype=np.uint8)
            rgb[:, :, 0] = 255  # Red channel in RGB
            bgr = mod._normalize_bgr_frame(rgb, is_rgb=True)
            self.assertEqual(int(bgr[0, 0, 2]), 255)
            self.assertEqual(int(bgr[0, 0, 0]), 0)

    def test_9_frame_upload_and_https_server(self) -> None:
        received: list[tuple[bytes, str]] = []
        cert_dir = Path(self._tmpdir.name) / "certs"
        tls_server = DriveGuardServer(
            host="127.0.0.1",
            port=0,
            https_port=0,
            cert_dir=cert_dir,
            notifier=self.notifier,
            on_frame=lambda data, src: received.append((data, src)),
        )
        tls_server.start(background=True)
        try:
            self.assertIsNotNone(tls_server.actual_https_port)
            fake_jpeg = b"\xff\xd8\xff\xe0MOCKJPEG\xff\xd9"
            req = urllib.request.Request(
                f"http://127.0.0.1:{tls_server.actual_port}/api/frame",
                data=fake_jpeg,
                headers={"Content-Type": "image/jpeg", "X-Camera-Source": "phone"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                self.assertEqual(resp.status, 200)
                body = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(body["ok"])
                self.assertEqual(body["bytes"], len(fake_jpeg))
                self.assertEqual(body["source"], "phone")
            self.assertEqual(received, [(fake_jpeg, "phone")])

            # Empty frame rejected with 400
            empty_req = urllib.request.Request(
                f"http://127.0.0.1:{tls_server.actual_port}/api/frame",
                data=b"",
                headers={"Content-Type": "image/jpeg"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(empty_req, timeout=3.0)
            self.assertEqual(ctx.exception.code, 400)

            # HTTPS GET /api/state works over self-signed cert
            ctx_tls = ssl._create_unverified_context()
            https_url = f"https://127.0.0.1:{tls_server.actual_https_port}/api/state"
            with urllib.request.urlopen(https_url, context=ctx_tls, timeout=3.0) as resp:
                self.assertEqual(resp.status, 200)
                snap = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(snap["https_port"], tls_server.actual_https_port)
        finally:
            tls_server.stop()

    def test_10_multisource_camera_auto_switch(self) -> None:
        if importlib.util.find_spec("cv2") is None or importlib.util.find_spec("numpy") is None:
            self.skipTest("cv2/numpy required for JPEG decode test")
        import cv2
        import numpy as np

        main_path = (
            Path(__file__).resolve().parent.parent
            / "ArduinoApps"
            / "driveguard-q"
            / "python"
            / "main.py"
        )
        spec = importlib.util.spec_from_file_location("driveguard_q_main_mux", main_path)
        mod = importlib.util.module_from_spec(spec)
        assert spec is not None and spec.loader is not None
        spec.loader.exec_module(mod)

        now = [100.0]
        laptop_frame = np.full((8, 8, 3), 10, dtype=np.uint8)
        phone_raw = np.full((8, 8, 3), 200, dtype=np.uint8)
        ok, buf = cv2.imencode(".jpg", phone_raw)
        self.assertTrue(ok)
        phone_jpeg = buf.tobytes()

        mux = mod.MultiSourceCamera(
            primary_capture=lambda: laptop_frame,
            primary_name="laptop",
            phone_ttl_s=2.0,
            clock=lambda: now[0],
        )

        # Primary laptop active when no phone frame pushed
        f1 = mux.capture()
        self.assertIsNotNone(f1)
        self.assertEqual(mux.active_source, "laptop")
        self.assertEqual(int(f1[0, 0, 0]), 10)

        # Phone frame overrides laptop immediately
        self.assertTrue(mux.push_phone_jpeg(phone_jpeg, source="phone"))
        f2 = mux.capture()
        self.assertIsNotNone(f2)
        self.assertEqual(mux.active_source, "phone")
        self.assertGreater(int(f2[0, 0, 0]), 150)

        # After phone TTL expires, reverts cleanly to laptop
        now[0] += 2.5
        f3 = mux.capture()
        self.assertIsNotNone(f3)
        self.assertEqual(mux.active_source, "laptop")
        self.assertEqual(int(f3[0, 0, 0]), 10)

    def test_11_imu_events_and_full_fusion_ui(self) -> None:
        status, html = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn('name="scope" value="fusion" checked', html)
        self.assertIn('id="imu-card"', html)

        _, snap = self._post_json("/api/mock/scenario", {"scenario": "ninja_drowsy"})
        self.assertTrue(any(ev["event"] == "IMU_DROWSY_NOD" for ev in snap["camera_events"]))

        _, snap = self._post_json("/api/mock/scenario", {"scenario": "pothole_rejected"})
        self.assertTrue(any(ev["event"] == "POTHOLE_REJECTED" for ev in snap["camera_events"]))

        _, snap = self._post_json(
            "/api/mock/scenario",
            {"scenario": "crash_countdown", "tick_interval": 0.05},
        )
        self.assertTrue(any(ev["event"] == "CRASH_COUNTDOWN" for ev in snap["camera_events"]))

        _, snap = self._post_json("/api/mock/scenario", {"scenario": "cancel"})
        self.assertTrue(any(ev["event"] == "SOS_CANCELLED" for ev in snap["camera_events"]))


if __name__ == "__main__":
    unittest.main()
