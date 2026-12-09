"""Chạy trực tiếp bằng Python; không cần webcam, model hoặc MediaPipe."""
import unittest

from eye_features import DriverCamera


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.cam = DriverCamera()
        self.log = []
        self.at = -0.1

    def samples(self, n, eye=.30, turn=0., light=110., dt=.1):
        for _ in range(n):
            self.at = round(self.at + dt, 8)
            self.info, events = self.cam.update(eye, turn, light, self.at)
            self.log.extend(events)

    def calibrate(self):
        self.samples(31)
        self.assertTrue(self.info["ready"])

    def test_four_events_and_hysteresis(self):
        self.calibrate()
        self.samples(3, eye=.1)                # 0.3 s blink
        self.samples(3)
        self.samples(15, eye=.15)
        self.assertEqual(self.log, [])
        self.samples(10, eye=.195)             # hysteresis: still closed
        self.samples(2, eye=.22)
        self.samples(6, eye=.12, turn=.45)     # turning suppresses eye warnings
        self.samples(22, eye=None, turn=None)  # profile disappeared in normal light
        self.samples(4)
        self.samples(13, eye=None, turn=None, light=0)
        self.samples(7)
        self.assertEqual(self.log, [("EYES_CLOSED", 5.2), ("LOOK_AWAY", 8.4),
                                    ("CANNOT_SEE", 10.6), ("CAN_SEE", 11.4)])

    def test_frame_rate_and_short_face_loss(self):
        for fps in (5, 8, 30):
            cam = DriverCamera()
            events = []
            for i in range(7 * fps):
                t = i / fps
                eye = .30 if t < 4 else .10
                if 5.0 <= t < 5.19:
                    _, ev = cam.update(None, None, 110, t)
                else:
                    _, ev = cam.update(eye, 0, 110, t)
                events.extend(ev)
            self.assertEqual([name for name, _ in events], ["EYES_CLOSED"])
            self.assertGreaterEqual(events[0][1], 5.5)
            self.assertLess(events[0][1], 5.5 + 1 / fps)

    def test_loss_restarts_eyes_and_recovery(self):
        self.calibrate()
        self.samples(10, eye=.12)
        self.samples(5, eye=None, turn=None)
        self.samples(15, eye=.12)
        self.assertEqual(self.log, [])
        self.samples(1, eye=.12)
        self.samples(11, eye=.30, light=10)
        self.samples(3)
        self.samples(1, eye=None, turn=None)
        self.samples(5)
        self.assertEqual([e for e, t in self.log], ["EYES_CLOSED", "CANNOT_SEE"])
        self.samples(1)
        self.assertEqual(self.log[-1][0], "CAN_SEE")

    def test_bad_calibrations_retry_automatically(self):
        self.samples(31, eye=.07)
        self.samples(31, turn=.50)
        self.samples(5, eye=None, turn=None)
        self.samples(26)
        self.assertFalse(self.info["ready"])
        for i in range(31):
            self.samples(1, eye=.20 if i % 2 else .40)
        self.assertFalse(self.info["ready"])
        self.calibrate()
        self.cam.calibrate()
        self.samples(1)
        self.assertFalse(self.info["ready"])

    def test_start_in_dark_then_recover(self):
        self.samples(20, eye=None, turn=None)
        self.samples(30)
        self.assertEqual(self.log, [("CANNOT_SEE", 1.), ("CAN_SEE", 2.5)])
        self.assertFalse(self.info["ready"])

    def test_time_cannot_reverse(self):
        self.samples(1)
        with self.assertRaises(ValueError):
            self.cam.update(.30, 0, 110, self.at - 1)


if __name__ == "__main__":
    unittest.main()

