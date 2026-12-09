"""Camera result in the A -> C format of CONTRACTS.md.

    vision = DriverVision()                      # backend="onnx", the one for the UNO Q
    message, events = vision.process(bgr, t)     # t: seconds from time.monotonic()
    # message = {"label": "alert", "confidence": 0.97, "low_light": False, "ts": 1765185600}

alert       face visible, eyes open. confidence 0 while the first three seconds set this driver's normal eyes
drowsy      eyes closed for 1.5 s, until they open again
ninja_lead  somebody is there but the camera cannot judge the eyes: dark sunglasses, covered face, or too dark
            (low_light is then true). Use the IMU. With only a face mask the label stays alert or drowsy as long as
            the face is still found
no_driver   no face and no person for 3 s in normal light. This can be wrong, so it must not switch the IMU off:
            use PARKED only when the IMU also says idle_parked

confidence is the share of frames in the last second that agree with the label. It is not a model probability.
events are the four of DriverCamera (EYES_CLOSED, LOOK_AWAY, CANNOT_SEE, CAN_SEE), for example to warn about LOOK_AWAY.
"""
import threading
import time
from collections import deque

if __package__:
    from .eye_features import DriverCamera
    from .eye_state import EyeState, eye_crop
    from .person import PersonFinder
else:
    from eye_features import DriverCamera
    from eye_state import EyeState, eye_crop
    from person import PersonFinder

WINDOW = 1.0  # Seconds that decide whether the eyes are covered, and the confidence
COVERED_ON, COVERED_OFF = 0.7, 0.3  # Share of frames with covered eyes
DARK_AFTER = 1.0
NO_DRIVER_AFTER = 3.0
MAX_TURN = 0.6  # Beyond this the nose hides the far eye, so the eyes cannot be judged
CLOSED_BELOW, OPEN_ABOVE = 0.4, 0.55  # Openness compared with this driver's normal eyes
SMOOTH = 0.3  # Seconds. One wrong frame must not end a long closure
PERSON_SCORE, PERSON_EVERY = 0.4, 0.5  # Look for a person twice a second, and only while there is no face
HIDDEN_AFTER, TURNED_HIDDEN_AFTER = 1.5, 3.0  # Person without a face. Longer after a head turn: LOOK_AWAY covers that
LOST_AFTER = 2.0


class _KeepPoints:
    """Remembers the landmarks of the last frame."""

    def __init__(self, detector):
        self._detector, self.xy = detector, None

    def detect(self, frame):
        self.xy = self._detector.detect(frame)
        return self.xy

    def __getattr__(self, name):
        return getattr(self._detector, name)


class DriverVision:
    def __init__(self, backend="onnx", eyes=None, people=None, **settings):
        settings = {"eye_close_threshold": CLOSED_BELOW, "eye_open_threshold": OPEN_ABOVE, **settings}
        self.camera = DriverCamera(backend=backend, **settings)
        self.eyes, self.people = eyes or EyeState(), people or PersonFinder()
        self._frames = deque()  # (time, what this frame shows, eyes covered)
        self._open = deque()  # (time, openness)
        self.covered = self._person = self._turning = False
        self._person_checked = None
        self._dark_since = self._gone_since = self._hidden_since = None
        self.label = "alert"
        self.info = {}

    def calibrate(self):
        """Call for a new driver: three seconds looking ahead with open eyes."""
        self.camera.calibrate()

    def close(self):
        self.camera.close()

    def measure(self, frame, t):
        """(openness 0..1, turn, brightness, eyes covered, person in view). None: no face, or not judged."""
        if self.camera._detector is None:
            self.camera.measure(frame)  # Loads the models
            self.camera._detector = _KeepPoints(self.camera._detector)
        eye, turn, light = self.camera.measure(frame)
        bright = light >= self.camera.brightness_threshold
        if eye is None:
            person = None
            if bright and (self._person_checked is None or t - self._person_checked >= PERSON_EVERY):
                self._person_checked = t
                person = self.people.score(frame) >= PERSON_SCORE
            return None, None, light, None, person
        self._person_checked = None
        openness, covered = 1.0, None
        if abs(turn) <= MAX_TURN and bright:
            crop = eye_crop(frame, self.camera._detector.xy)
            if crop is not None:
                opened, closed, hidden = map(float, self.eyes.probability(crop[None])[0])
                openness, covered = opened / max(opened + closed, 1e-6), hidden
        return openness, turn, light, covered, None

    def _smooth(self, eye, t):
        if eye is None:
            return None
        self._open.append((t, eye))
        while t - self._open[0][0] > SMOOTH:
            self._open.popleft()
        values = sorted(value for _, value in self._open)
        return values[len(values) // 2]

    def update(self, eye, turn, light, covered, person, t):
        """The time rules, on measured values."""
        face, dark = eye is not None, light < self.camera.brightness_threshold
        since = lambda start, active: (t if start is None else start) if active else None
        if person is not None:
            self._person = person
        self._dark_since = since(self._dark_since, dark)
        self._gone_since = since(self._gone_since, not face and not dark and not self._person)
        if face or dark:
            self._turning = face and turn is not None and abs(turn) > self.camera.turn_threshold
        self._hidden_since = since(self._hidden_since, not face and not dark and self._person)

        hidden = covered is not None and covered > 0.5
        if hidden or (face and covered is None and self.covered):
            # Eyes drawn on sunglasses mean nothing. Brightness 0: DriverCamera then also drops an unfinished turn
            self._open.clear()
            self.info, events = self.camera.update(None, None, 0.0, t)
        else:
            self.info, events = self.camera.update(self._smooth(eye, t), turn, light, t)

        if dark or hidden or (self.covered and covered is None) or (not face and self._person):
            shows = "ninja_lead"
        elif not face:
            shows = "no_driver"
        else:
            shows = "drowsy" if self.info["closed"] else "alert"
        self._frames.append((t, shows, covered))
        while t - self._frames[0][0] > WINDOW:
            self._frames.popleft()

        judged = [c > 0.5 for _, _, c in self._frames if c is not None]
        if len(judged) >= 3 and t - self._frames[0][0] >= WINDOW / 2:
            share = sum(judged) / len(judged)
            self.covered = share >= (COVERED_OFF if self.covered else COVERED_ON)

        wait = TURNED_HIDDEN_AFTER if self._turning else HIDDEN_AFTER
        if self._gone_since is not None and t - self._gone_since >= NO_DRIVER_AFTER:
            self.covered = False
            self.label = "no_driver"
        elif (self.covered or (dark and t - self._dark_since >= DARK_AFTER)
              or (self._hidden_since is not None and t - self._hidden_since >= wait)):
            self.label = "ninja_lead"
        elif face and not dark:
            self.label = "drowsy" if self.info["eyes_closed"] else "alert"
        # Otherwise the view has just been lost: keep the last label for a moment

        agree = sum(s == self.label for _, s, _ in self._frames) / len(self._frames)
        if self.label == "alert" and not self.info["ready"]:
            agree = 0.0
        low_light = dark and t - self._dark_since >= DARK_AFTER
        return self._message(self.label, agree, low_light), events

    @staticmethod
    def _message(label, confidence, low_light):
        return {"label": label, "confidence": round(confidence, 2), "low_light": low_light, "ts": int(time.time())}

    def process(self, frame, t):
        return self.update(*self.measure(frame, t), t)


class VisionService:
    """Reads a camera in the background and calls on_result(message, events) for the newest frame.

        from arduino.app_peripherals.camera import Camera
        camera = Camera("ws://0.0.0.0:8070", resolution=(640, 480), fps=15)   # laptop webcam, see laptop_camera.py
        # camera = Camera(0, resolution=(640, 480), fps=15)                   # or a USB webcam on the board
        camera.start()
        VisionService(camera.capture, on_result).start()

    If no frame arrives for 2 s it reports ninja_lead with confidence 0 once a second, so that the system
    falls back to the IMU and never keeps an old "alert".
    """

    def __init__(self, capture, on_result, vision=None):
        self.capture, self.on_result = capture, on_result
        self.vision = vision or DriverVision()
        self.error = None  # Last problem with the camera or a frame, for the log
        self._new, self._frame, self._stop = threading.Condition(), None, False

    def start(self):
        for loop in (self._read, self._analyse):
            threading.Thread(target=loop, name=f"vision{loop.__name__}", daemon=True).start()
        return self

    def stop(self):
        with self._new:
            self._stop = True
            self._new.notify_all()

    def _read(self):
        while not self._stop:
            try:
                frame = self.capture()
            except Exception as error:  # The laptop may disconnect and come back
                self.error, frame = error, None
            if frame is None:
                time.sleep(0.02)
                continue
            with self._new:
                self._frame = frame, time.monotonic()
                self._new.notify_all()

    def _analyse(self):
        last = time.monotonic()
        while not self._stop:
            with self._new:
                self._new.wait_for(lambda: self._frame is not None or self._stop, timeout=0.25)
                item, self._frame = self._frame, None
            if self._stop:
                return
            try:
                if item is not None:
                    message, events = self.vision.process(*item)
                    last = item[1]
                elif time.monotonic() - last >= LOST_AFTER:
                    # Nothing seen: forget half-closed eyes and half-finished turns as well
                    _, events = self.vision.update(None, None, 0.0, None, None, time.monotonic())
                    message = DriverVision._message("ninja_lead", 0.0, False)
                    last += 1
                else:
                    continue
                self.on_result(message, events)
            except Exception as error:
                self.error = error
                time.sleep(0.1)
