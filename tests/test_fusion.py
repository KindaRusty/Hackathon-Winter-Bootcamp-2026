"""Unit tests for Hùng's (C) fusion state machine and 2-stage crash detector."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ArduinoApps" / "driveguard-q" / "python"))

from fusion import CrashDetector, FusionConfig, FusionEngine  # noqa: E402

DT = 0.02  # 50 Hz


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def make_engine() -> tuple[FusionEngine, FakeClock]:
    clock = FakeClock()
    return FusionEngine(FusionConfig(), clock=clock), clock


def feed_vision(engine: FusionEngine, clock: FakeClock, label: str, seconds: float, conf: float = 0.9) -> dict:
    snap = engine.tick()
    for _ in range(int(seconds / 0.1)):
        clock.t += 0.1
        engine.on_vision({"label": label, "confidence": conf, "low_light": False})
        snap = engine.tick()
    return snap


def feed_samples(engine: FusionEngine, clock: FakeClock, sample, seconds: float) -> None:
    for _ in range(int(seconds / DT)):
        clock.t += DT
        engine.on_imu_sample(*sample)


CALM = (0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
SIDEWAYS_STILL = (1.0, 0.0, 0.0, 0.0, 0.0, 0.0)
MOVING = (0.3, 0.2, 1.4, 60.0, 40.0, 0.0)
IMPACT = (2.5, 1.5, 3.5, 200.0, 100.0, 50.0)


class ModeAndDrowsinessTests(unittest.TestCase):
    def test_starts_in_imu_fallback_without_camera(self) -> None:
        engine, _ = make_engine()
        self.assertEqual(engine.tick()["mode"], "NINJA_IMU")

    def test_visible_face_switches_to_car_alert(self) -> None:
        engine, clock = make_engine()
        snap = feed_vision(engine, clock, "alert", 2.0)
        self.assertEqual((snap["mode"], snap["state"]), ("CAR", "ALERT"))

    def test_camera_drowsy_triggers_alarm_without_extra_delay(self) -> None:
        # Kiên's camera already waited 1.5 s of closed eyes before sending `drowsy`.
        engine, clock = make_engine()
        feed_vision(engine, clock, "alert", 2.0)
        self.assertEqual(feed_vision(engine, clock, "drowsy", 0.3)["state"], "DROWSY")
        # Alarm holds briefly after eyes reopen, then clears.
        self.assertEqual(feed_vision(engine, clock, "alert", 0.5)["state"], "DROWSY")
        self.assertEqual(feed_vision(engine, clock, "alert", 3.0)["state"], "ALERT")

    def test_single_flicker_frame_does_not_alarm(self) -> None:
        engine, clock = make_engine()
        feed_vision(engine, clock, "alert", 2.0)
        engine.on_vision({"label": "drowsy", "confidence": 0.9})
        self.assertEqual(feed_vision(engine, clock, "alert", 0.3)["state"], "ALERT")

    def test_calibration_alert_with_zero_confidence_is_ignored(self) -> None:
        engine, clock = make_engine()
        self.assertEqual(feed_vision(engine, clock, "alert", 2.5, conf=0.0)["mode"], "NINJA_IMU")
        self.assertEqual(feed_vision(engine, clock, "alert", 2.0)["mode"], "CAR")

    def test_camera_lost_message_switches_to_imu_immediately(self) -> None:
        engine, clock = make_engine()
        feed_vision(engine, clock, "alert", 2.0)
        engine.on_vision({"label": "ninja_lead", "confidence": 0.0, "low_light": False})
        self.assertEqual(engine.tick()["mode"], "NINJA_IMU")

    def test_low_confidence_ninja_lead_still_counts(self) -> None:
        engine, clock = make_engine()
        feed_vision(engine, clock, "alert", 2.0)
        self.assertEqual(feed_vision(engine, clock, "ninja_lead", 1.0, conf=0.35)["mode"], "NINJA_IMU")

    def test_ninja_lead_switches_to_imu_mode_and_nod_triggers_drowsy(self) -> None:
        engine, clock = make_engine()
        feed_vision(engine, clock, "alert", 2.0)
        snap = feed_vision(engine, clock, "ninja_lead", 1.5)
        self.assertEqual((snap["mode"], snap["state"]), ("NINJA_IMU", "NINJA_IMU"))
        for _ in range(2):
            clock.t += 0.2
            engine.on_imu_result({"label": "drowsy_nod", "confidence": 0.9, "g_peak": 1.3})
        self.assertEqual(engine.tick()["state"], "DROWSY")

    def test_single_nod_window_is_not_enough(self) -> None:
        engine, clock = make_engine()
        feed_vision(engine, clock, "ninja_lead", 1.5)
        engine.on_imu_result({"label": "drowsy_nod", "confidence": 0.9})
        self.assertEqual(engine.tick()["state"], "NINJA_IMU")

    def test_imu_nod_ignored_in_car_mode(self) -> None:
        engine, clock = make_engine()
        feed_vision(engine, clock, "alert", 2.0)
        for _ in range(3):
            engine.on_imu_result({"label": "drowsy_nod", "confidence": 0.95})
        self.assertEqual(engine.tick()["state"], "ALERT")

    def test_no_driver_goes_parked_only_when_imu_idle(self) -> None:
        engine, clock = make_engine()
        feed_vision(engine, clock, "alert", 2.0)
        engine.on_imu_result({"label": "normal_ride", "confidence": 0.9})
        snap = feed_vision(engine, clock, "no_driver", 2.0)
        self.assertEqual((snap["state"], snap["mode"]), ("NINJA_IMU", "NINJA_IMU"))  # IMU keeps watching
        engine.on_imu_result({"label": "idle_parked", "confidence": 0.9})
        self.assertEqual(feed_vision(engine, clock, "no_driver", 0.5)["state"], "PARKED")

    def test_camera_loss_falls_back_to_imu(self) -> None:
        engine, clock = make_engine()
        feed_vision(engine, clock, "alert", 2.0)
        clock.t += 5.0
        self.assertEqual(engine.tick()["mode"], "NINJA_IMU")


class CrashTests(unittest.TestCase):
    def test_impact_then_stillness_confirms_crash_and_latches(self) -> None:
        engine, clock = make_engine()
        feed_vision(engine, clock, "alert", 2.0)
        feed_samples(engine, clock, CALM, 1.0)
        feed_samples(engine, clock, IMPACT, 0.06)
        feed_samples(engine, clock, SIDEWAYS_STILL, 2.6)
        events = engine.pop_events()
        self.assertEqual([k for k, _ in events], ["crash"])
        self.assertGreaterEqual(events[0][1]["g_peak"], 4.0)
        self.assertGreater(events[0][1]["tilt_deg"], 80)
        self.assertTrue(engine.latched)
        self.assertEqual(engine.tick()["state"], "CRASH_COUNTDOWN")

    def test_pothole_bump_with_continued_motion_is_rejected(self) -> None:
        engine, clock = make_engine()
        feed_samples(engine, clock, CALM, 1.0)
        feed_samples(engine, clock, IMPACT, 0.06)
        feed_samples(engine, clock, MOVING, 5.0)
        self.assertEqual([k for k, _ in engine.pop_events()], ["pothole"])
        self.assertFalse(engine.latched)

    def test_sample_dropout_does_not_count_as_stillness(self) -> None:
        engine, clock = make_engine()
        feed_samples(engine, clock, CALM, 1.0)
        feed_samples(engine, clock, IMPACT, 0.06)
        feed_samples(engine, clock, SIDEWAYS_STILL, 0.5)
        clock.t += 2.0
        engine.on_imu_sample(*SIDEWAYS_STILL)
        self.assertEqual(engine.pop_events(), [])
        feed_samples(engine, clock, SIDEWAYS_STILL, 2.0)
        self.assertEqual([kind for kind, _ in engine.pop_events()], ["pothole"])
        self.assertFalse(engine.latched)

    def test_no_second_crash_while_latched_and_cancel_resets(self) -> None:
        engine, clock = make_engine()
        feed_vision(engine, clock, "alert", 2.0)
        feed_samples(engine, clock, IMPACT, 0.06)
        feed_samples(engine, clock, SIDEWAYS_STILL, 2.6)
        engine.pop_events()
        feed_samples(engine, clock, IMPACT, 0.06)
        feed_samples(engine, clock, SIDEWAYS_STILL, 2.6)
        self.assertEqual(engine.pop_events(), [])
        engine.clear_latch()
        self.assertFalse(engine.latched)
        self.assertEqual(engine.state, "ALERT")

    def test_model_crash_label_starts_stage_two(self) -> None:
        engine, clock = make_engine()
        engine.on_imu_result({"label": "crash_impact", "confidence": 0.95, "g_peak": 3.1})
        feed_samples(engine, clock, SIDEWAYS_STILL, 2.6)
        self.assertEqual([k for k, _ in engine.pop_events()], ["crash"])

    def test_require_tilt_blocks_upright_stillness(self) -> None:
        cfg = FusionConfig(require_tilt=True)
        det = CrashDetector(cfg)
        t = 0.0
        for _ in range(50):
            t += DT
            det.update(t, *CALM)
        det.update(t + DT, *IMPACT)
        verdict = None
        for _ in range(int(5 / DT)):
            t += DT
            verdict = det.update(t, *CALM) or verdict
        self.assertEqual(verdict["result"], "rejected")


class CountdownIntegrationTests(unittest.TestCase):
    def test_dashboard_countdown_survives_concurrent_sensor_publish(self) -> None:
        from unittest.mock import patch
        from main import DriveGuardApp

        app = DriveGuardApp(ui_port=0, inbox_port=0)
        self.addCleanup(app.stop)
        publish = app.ui.update_state

        def start_countdown_then_publish(payload, **kwargs):
            app.ui.start_crash_countdown(seconds=10)
            return publish(payload, **kwargs)

        with patch.object(app.ui, "update_state", side_effect=start_countdown_then_publish):
            app.step()
        self.assertEqual(app.ui.state["state"], "CRASH_COUNTDOWN")
        self.assertTrue(app.fusion.latched)
        app.ui.cancel_countdown()
        app.step()
        self.assertFalse(app.fusion.latched)
        self.assertEqual(app.ui.state["state"], app.fusion.state)


class ReplayLoaderTests(unittest.TestCase):
    def test_load_csv_ms_and_jsonl_logs(self) -> None:
        import tempfile
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ArduinoApps" / "driveguard-q" / "tools"))
        import feed_sensors as fs  # noqa: E402

        tmp = Path(tempfile.mkdtemp())
        csv_path = tmp / "hung_imu.csv"
        csv_path.write_text(
            "timestamp_ms,ax,ay,az,gx,gy,gz,label\n"
            "1000,0.0,0.0,1.0,1.0,2.0,3.0,idle\n"
            "1020,0.1,0.0,1.0,1.5,2.0,3.0,idle\n"
            "1040,2.5,1.0,3.2,100,80,40,crash\n",
            encoding="utf-8",
        )
        rows = fs.load_imu_log(csv_path)
        self.assertEqual(len(rows), 3)
        self.assertAlmostEqual(rows[1]["dt"], 0.02, places=4)
        self.assertEqual(rows[2]["label"], "crash")
        self.assertEqual(rows[2]["v"], [2.5, 1.0, 3.2, 100.0, 80.0, 40.0])

        jsonl_path = tmp / "hung_imu.jsonl"
        jsonl_path.write_text(
            '{"t": 0.0, "v": [0, 0, 1, 0, 0, 0], "label": "normal"}\n'
            '{"t": 0.02, "ax": 0.1, "ay": 0.2, "az": 0.98, "gx": 1, "gy": 2, "gz": 3, "label": "nod"}\n',
            encoding="utf-8",
        )
        jrows = fs.load_imu_log(jsonl_path)
        self.assertEqual(len(jrows), 2)
        self.assertAlmostEqual(jrows[1]["dt"], 0.02, places=4)
        self.assertEqual(jrows[1]["label"], "nod")

    def test_ninja_lead_crash_then_cancel_returns_to_ninja_imu(self) -> None:
        engine, clock = make_engine()
        feed_vision(engine, clock, "alert", 2.0)
        self.assertEqual(engine.tick()["state"], "ALERT")
        feed_vision(engine, clock, "ninja_lead", 1.0)
        self.assertEqual((engine.tick()["state"], engine.tick()["mode"]), ("NINJA_IMU", "NINJA_IMU"))
        feed_samples(engine, clock, CALM, 1.0)
        feed_samples(engine, clock, IMPACT, 0.06)
        feed_samples(engine, clock, SIDEWAYS_STILL, 2.6)
        self.assertEqual([k for k, _ in engine.pop_events()], ["crash"])
        self.assertEqual(engine.tick()["state"], "CRASH_COUNTDOWN")
        engine.clear_latch()
        self.assertEqual((engine.state, engine.mode), ("NINJA_IMU", "NINJA_IMU"))


if __name__ == "__main__":
    unittest.main()
