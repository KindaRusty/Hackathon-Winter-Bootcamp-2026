"""Unit tests for Hùng's (C) fusion state machine and 2-stage crash detector."""

from __future__ import annotations

import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ArduinoApps" / "driveguard-q" / "python"))

from fusion import CrashDetector, FusionConfig, FusionEngine  # noqa: E402
from imu_model import HeuristicImuClassifier  # noqa: E402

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
        self.assertEqual(verdict["reason"], "upright_stop")

    def test_pothole_then_upright_stop_is_rejected(self) -> None:
        engine, clock = make_engine()
        feed_vision(engine, clock, "ninja_lead", 1.0)
        feed_samples(engine, clock, CALM, 1.0)
        feed_samples(engine, clock, IMPACT, 0.06)
        feed_samples(engine, clock, CALM, 2.5)
        events = engine.pop_events()
        self.assertEqual([k for k, _ in events], ["pothole"])
        self.assertEqual(events[0][1]["reason"], "upright_stop")
        self.assertFalse(engine.latched)
        self.assertEqual(engine.tick()["state"], "NINJA_IMU")

    def test_stale_crash_label_after_pothole_reject_is_ignored(self) -> None:
        engine, clock = make_engine()
        feed_samples(engine, clock, CALM, 1.0)
        feed_samples(engine, clock, IMPACT, 0.06)
        feed_samples(engine, clock, CALM, 2.5)
        self.assertEqual([k for k, _ in engine.pop_events()], ["pothole"])
        engine.on_imu_result({"label": "crash_impact", "confidence": 0.95, "g_peak": 3.5})
        self.assertFalse(engine.crash.verifying)

    def test_bump_while_parked_does_not_trigger_crash(self) -> None:
        engine, clock = make_engine()
        engine.on_imu_result({"label": "idle_parked", "confidence": 0.95})
        snap = feed_vision(engine, clock, "no_driver", 1.0)
        self.assertEqual(snap["state"], "PARKED")
        feed_samples(engine, clock, IMPACT, 0.06)
        feed_samples(engine, clock, SIDEWAYS_STILL, 2.6)
        self.assertEqual(engine.pop_events(), [])
        self.assertFalse(engine.latched)

    def test_severe_frontal_impact_confirms_even_upright(self) -> None:
        engine, clock = make_engine()
        feed_samples(engine, clock, CALM, 1.0)
        severe = (5.0, 2.0, 4.0, 100.0, 80.0, 40.0)  # ~6.71 G >= 6.5 G
        feed_samples(engine, clock, severe, 0.06)
        feed_samples(engine, clock, CALM, 2.6)
        events = engine.pop_events()
        self.assertEqual([k for k, _ in events], ["crash"])
        self.assertTrue(engine.latched)

    def test_imu_telemetry_and_stale_disconnect(self) -> None:
        engine, clock = make_engine()
        feed_samples(engine, clock, CALM, 1.0)
        snap = engine.tick()
        self.assertTrue(snap["imu"]["connected"])
        self.assertGreaterEqual(snap["imu"]["sample_hz"], 45)
        self.assertAlmostEqual(snap["imu"]["g_live"], 1.0, places=1)
        self.assertFalse(snap["imu"]["verifying_crash"])

        # Impact starts Stage 2 verification and exposes tilt + verifying_crash
        feed_samples(engine, clock, IMPACT, 0.04)
        feed_samples(engine, clock, SIDEWAYS_STILL, 0.4)
        snap = engine.tick()
        self.assertTrue(snap["imu"]["verifying_crash"])
        self.assertGreater(snap["imu"]["tilt_deg"], 70.0)

        # After >2s without samples, IMU marks disconnected
        clock.t += 2.5
        snap = engine.tick()
        self.assertFalse(snap["imu"]["connected"])
        self.assertEqual(snap["imu"]["sample_hz"], 0)
        self.assertFalse(snap["imu"]["verifying_crash"])


def _rotate_vec(v: tuple[float, float, float], target_g: tuple[float, float, float]) -> tuple[float, float, float]:
    """Rotate a vector from (0, 0, 1) upright frame into target_g mount frame."""
    nx = math.sqrt(sum(c * c for c in target_g))
    tx, ty, tz = target_g[0] / nx, target_g[1] / nx, target_g[2] / nx
    # Cross product of k=(0,0,1) and t = (-ty, tx, 0)
    kx, ky, kz = -ty, tx, 0.0
    sin_a = math.sqrt(kx * kx + ky * ky)
    cos_a = tz
    if sin_a < 1e-6:
        return v if cos_a > 0 else (-v[0], v[1], -v[2])
    ux, uy = kx / sin_a, ky / sin_a
    # Rodrigues' formula
    dot = ux * v[0] + uy * v[1]
    cx, cy, cz = uy * v[2], -ux * v[2], ux * v[1] - uy * v[0]
    return (
        v[0] * cos_a + cx * sin_a + ux * dot * (1.0 - cos_a),
        v[1] * cos_a + cy * sin_a + uy * dot * (1.0 - cos_a),
        v[2] * cos_a + cz * sin_a,
    )


def _mount_sample(s: tuple[float, float, float, float, float, float], target_g: tuple[float, float, float]) -> tuple[float, float, float, float, float, float]:
    a = _rotate_vec(s[:3], target_g)
    g = _rotate_vec(s[3:], target_g)
    return (*a, *g)


class ImuClassifierTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clf = HeuristicImuClassifier()
        self.mounts = [(0.0, 0.0, 1.0), (0.48, 0.19, -0.84)]

    def test_idle_parked_and_normal_ride(self) -> None:
        idle = [CALM for _ in range(75)]
        self.assertEqual(self.clf.classify(idle)["label"], "idle_parked")

        ride = [
            (
                0.18 * math.sin(i * 0.4),
                0.12 * math.cos(i * 0.3),
                1.0 + 0.14 * math.sin(i * 0.5),
                15.0 * math.sin(i * 0.3),
                12.0 * math.cos(i * 0.25),
                8.0,
            )
            for i in range(75)
        ]
        self.assertEqual(self.clf.classify(ride)["label"], "normal_ride")

    def test_head_turn_left_right_rejected_flat_and_tilted_mount(self) -> None:
        for mount in self.mounts:
            window = [_mount_sample(CALM, mount) for _ in range(20)]
            for i in range(55):
                # Yaw scan left then back right around gravity axis (small 5 deg roll coupling)
                yaw = 120.0 * math.sin(i / 55.0 * 2.0 * math.pi)
                s = (0.08 * math.sin(i / 55.0 * math.pi), 0.0, 1.0, 0.0, 0.0, yaw)
                window.append(_mount_sample(s, mount))
            res = self.clf.classify(window)
            self.assertEqual(res["label"], "normal_ride", f"failed on mount {mount}: {res}")

    def test_real_tilt_plus_gyro_detects_drowsy_nod_flat_and_tilted_mount(self) -> None:
        for mount in self.mounts:
            window = [_mount_sample(CALM, mount) for _ in range(20)]
            # ~28 deg forward tilt + droop & snap-back gyro perpendicular to gravity
            for i in range(55):
                phase = i / 55.0
                angle = 0.49 * math.sin(phase * math.pi)
                gyro = 85.0 * math.sin(phase * 2.0 * math.pi)
                s = (math.sin(angle), 0.0, math.cos(angle), gyro, 0.0, 0.0)
                window.append(_mount_sample(s, mount))
            res = self.clf.classify(window)
            self.assertEqual(res["label"], "drowsy_nod", f"failed on mount {mount}: {res}")
            self.assertGreaterEqual(res["confidence"], 0.70)
            self.assertGreaterEqual(res["tilt_deg"], 22.0)

    def test_rapid_head_shake_rejected_as_normal_ride(self) -> None:
        for mount in self.mounts:
            window = [_mount_sample(CALM, mount) for _ in range(15)]
            for i in range(60):
                # 3 full oscillations (6 sign reversals) across 1.2s -> lắc đầu
                gyro_z = 110.0 * math.sin(i / 60.0 * 6.0 * math.pi)
                angle = 0.40 * math.sin(i / 60.0 * 6.0 * math.pi)
                window.append(_mount_sample((0.0, math.sin(angle), math.cos(angle), 0.0, 0.0, gyro_z), mount))
            res = self.clf.classify(window)
            self.assertEqual(res["label"], "normal_ride", f"failed on mount {mount}: {res}")

    def test_quick_glance_under_200ms_rejected(self) -> None:
        window = [CALM for _ in range(30)]
        # Brief 6-sample (120 ms) dip < 200 ms sustained requirement
        for i in range(6):
            angle = 0.45 * math.sin((i + 1) / 7.0 * math.pi)
            window.append((math.sin(angle), 0.0, math.cos(angle), 130.0, 0.0, 0.0))
        window.extend(CALM for _ in range(39))
        self.assertEqual(self.clf.classify(window)["label"], "normal_ride")

    def test_hard_braking_without_head_rotation_rejected(self) -> None:
        window = [CALM for _ in range(20)]
        # Linear deceleration shifts accel vector ~33 deg, but gyro stays low (~10 deg/s)
        for _ in range(55):
            window.append((0.65, 0.0, 1.0, 8.0, 5.0, 2.0))
        self.assertEqual(self.clf.classify(window)["label"], "normal_ride")

    def test_high_g_impact_classifies_crash_impact(self) -> None:
        window = [CALM for _ in range(70)] + [IMPACT for _ in range(5)]
        res = self.clf.classify(window)
        self.assertEqual(res["label"], "crash_impact")
        self.assertGreaterEqual(res["g_peak"], 2.8)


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
