"""Run directly with Python. No webcam or models needed."""
import json
import threading
import time
import unittest

from driver_vision import DriverVision, VisionService


class RulesTests(unittest.TestCase):
    def setUp(self):
        self.vision = DriverVision(eyes=object(), people=object())
        self.t, self.labels, self.events = 0.0, [], []

    def run_for(self, seconds, eye=.95, turn=0., light=110., covered=0., person=None, fps=10):
        """Feed constant values. Returns the seconds until the label changed, or None."""
        before, changed = self.labels[-1] if self.labels else None, None
        for i in range(round(seconds * fps)):
            self.t += 1 / fps
            self.message, events = self.vision.update(eye, turn, light, covered, person, self.t)
            self.events += [name for name, _ in events]
            self.labels.append(self.message["label"])
            if changed is None and self.labels[-1] != before:
                changed = (i + 1) / fps
        return changed

    def gone(self, seconds, light=110., person=False):
        return self.run_for(seconds, None, None, light, None, person)

    def test_message_matches_the_contract(self):
        self.run_for(1)
        self.assertEqual(list(self.message), ["label", "confidence", "low_light", "ts"])
        self.assertEqual([type(v) for v in self.message.values()], [str, float, bool, int])
        self.assertEqual(json.loads(json.dumps(self.message)), self.message)
        self.assertEqual(self.message["confidence"], 0)  # Still setting the normal eyes
        self.run_for(3)
        self.assertEqual((self.message["label"], self.message["confidence"]), ("alert", 1))

    def test_drowsy_and_awake(self):
        self.run_for(4)
        self.run_for(.3, eye=.1)
        self.run_for(1)
        self.assertEqual(set(self.labels), {"alert"})  # A blink
        self.assertAlmostEqual(self.run_for(3, eye=.1), 1.75, delta=.11)
        self.assertEqual(self.message["label"], "drowsy")
        self.assertLessEqual(self.run_for(1), .3)
        self.assertEqual(self.message["label"], "alert")

    def test_one_wrong_frame_does_not_end_a_closure(self):
        self.run_for(4)
        self.run_for(.9, eye=.1)
        self.run_for(.1, eye=.9)
        self.run_for(.9, eye=.1)
        self.assertEqual(self.message["label"], "drowsy")

    def test_left_and_right_turns_require_two_seconds_and_clear_on_return(self):
        self.run_for(5)
        for direction in (-0.45, 0.45):
            with self.subTest(turn=direction):
                self.events.clear()
                self.run_for(.8, turn=direction)
                self.run_for(1)
                self.assertNotIn("LOOK_AWAY", self.events)
                self.run_for(2, turn=direction)  # 20 frames span 1.9 s
                self.assertFalse(self.vision.info["looking_away"])
                self.run_for(.1, turn=direction)
                self.assertTrue(self.vision.info["looking_away"])
                self.run_for(5, turn=direction)
                self.assertTrue(self.vision.info["looking_away"])
                self.assertEqual(self.events.count("LOOK_AWAY"), 1)
                self.run_for(.1)
                self.assertFalse(self.vision.info["looking_away"])

    def test_sunglasses_switch_to_the_imu_and_back(self):
        self.run_for(4)
        # Face Mesh may draw closed eyes on the lenses: this must not become drowsy
        self.assertLessEqual(self.run_for(5, eye=.1, covered=.95), 1.2)
        self.assertEqual((self.message["label"], self.message["low_light"]), ("ninja_lead", False))
        self.assertNotIn("drowsy", self.labels)
        self.assertNotIn("EYES_CLOSED", self.events)
        self.run_for(2, turn=.6, covered=None)  # Looking aside with sunglasses
        self.assertEqual(self.message["label"], "ninja_lead")
        self.assertLessEqual(self.run_for(3), 1.2)
        self.run_for(2, eye=.1)
        self.assertEqual(self.message["label"], "drowsy")  # Normal eyes are remembered

    def test_sunglasses_from_the_start(self):
        self.run_for(5, eye=.5, covered=.9)
        self.assertEqual(self.message["label"], "ninja_lead")
        self.assertFalse(self.vision.info["ready"])
        self.run_for(5)
        self.assertEqual((self.message["label"], self.vision.info["ready"]), ("alert", True))

    def test_single_wrong_frames_do_not_switch(self):
        self.run_for(4)
        for _ in range(20):
            self.run_for(.4)
            self.run_for(.1, covered=.9)
        self.assertEqual(set(self.labels), {"alert"})

    def test_dark_uses_the_imu(self):
        self.run_for(4)
        self.run_for(2, light=10, covered=None)
        self.assertEqual((self.message["label"], self.message["low_light"]), ("ninja_lead", True))
        self.gone(5, light=10)
        self.assertEqual(self.message["label"], "ninja_lead")  # Dark is never "no_driver"
        self.run_for(2)
        self.assertEqual((self.message["label"], self.message["low_light"]), ("alert", False))

    def test_empty_seat(self):
        self.run_for(4)
        self.assertAlmostEqual(self.gone(5), 3.1, delta=.11)
        self.assertEqual((self.message["label"], self.message["confidence"]), ("no_driver", 1))
        self.run_for(1)
        self.assertEqual(self.message["label"], "alert")

    def test_covered_face_is_not_an_empty_seat(self):
        """Mask and sunglasses together: no face is found, but the person is still there."""
        self.run_for(4)
        self.assertAlmostEqual(self.gone(10, person=True), 1.6, delta=.11)
        self.assertEqual((self.message["label"], self.message["confidence"]), ("ninja_lead", 1))
        self.gone(4)
        self.assertEqual(self.message["label"], "no_driver")

    def test_face_hidden_by_a_head_turn(self):
        self.run_for(4)
        self.run_for(.5, turn=.8, covered=None)
        self.gone(2.5, person=True)
        self.assertEqual(set(self.labels), {"alert"})
        self.assertEqual(self.events, ["LOOK_AWAY"])

    def test_head_turn_is_not_drowsy(self):
        self.run_for(4)
        self.run_for(4, eye=.1, turn=.5, covered=None)
        self.assertEqual(set(self.labels), {"alert"})
        self.assertEqual(self.events, ["LOOK_AWAY"])


class FakeVision(DriverVision):
    def __init__(self):
        super().__init__(eyes=object(), people=object())

    def measure(self, frame, t):
        return frame


class ServiceTests(unittest.TestCase):
    def test_lost_camera_falls_back_to_the_imu_and_recovers(self):
        results, connected = [], threading.Event()
        connected.set()

        def capture():
            time.sleep(.05)
            if not connected.is_set():
                raise OSError("laptop disconnected")
            return .95, 0., 110., 0., None

        service = VisionService(capture, lambda message, events: results.append(message), FakeVision()).start()
        try:
            time.sleep(.6)
            self.assertEqual(results[-1]["label"], "alert")
            connected.clear()
            time.sleep(2.6)
            self.assertEqual((results[-1]["label"], results[-1]["confidence"]), ("ninja_lead", 0))
            self.assertIsInstance(service.error, OSError)
            connected.set()
            time.sleep(1)
            self.assertEqual(results[-1]["label"], "alert")
        finally:
            service.stop()


if __name__ == "__main__":
    unittest.main()
