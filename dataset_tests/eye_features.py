"""camera = DriverCamera(backend="mediapipe")  # "onnx" on the UNO Q.
camera.calibrate()  # face forward, eyes open, for three seconds.
info, events = camera.process(bgr_frame, seconds)  # use a monotonic clock.
EYES_CLOSED: eye <0.6 for 1.5 s (reopen >0.7); LOOK_AWAY: |turn| >= threshold for 2 s.
CANNOT_SEE / CAN_SEE: poor view for 1 s / clear for 0.5 s. Call camera.close() at exit.
"""
import json
from math import isfinite
from pathlib import Path

import cv2
import numpy as np


class _MediaPipeLandmarks:
    def __init__(self, static_image_mode):
        import mediapipe as mp

        self.mesh = mp.solutions.face_mesh.FaceMesh(
            static_image_mode=static_image_mode, max_num_faces=1, refine_landmarks=False,
            min_detection_confidence=0.5, min_tracking_confidence=0.5,
        )

    def detect(self, frame):
        result = self.mesh.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        if not result.multi_face_landmarks:
            return None
        return np.array([(p.x, p.y) for p in result.multi_face_landmarks[0].landmark],
                        dtype=np.float32)

    def close(self):
        self.mesh.close()


def _eye_ratio(points, corners):
    a, b, c, d, e, f = points[list(corners)]
    width = np.linalg.norm(a - d)
    if width < 1:
        return None
    return float((np.linalg.norm(b - f) + np.linalg.norm(c - e)) / (2 * width))


class DriverCamera:
    """One time series per instance. Frame inputs are uint8 BGR (OpenCV)."""

    def __init__(self, backend="mediapipe", clahe=None, brightness_threshold=None,
                 turn_threshold=None, static_image_mode=False, eye_close_threshold=0.6,
                 eye_open_threshold=0.7):
        if backend not in ("mediapipe", "onnx"):
            raise ValueError("backend must be mediapipe or onnx")
        profile_path = Path(__file__).with_name("camera_profile.json")
        profile = {}
        if profile_path.is_file():
            profile = json.loads(profile_path.read_text(encoding="utf-8")).get(backend, {})
        if clahe is None:
            clahe = profile.get("clahe", False)
        if brightness_threshold is None:
            brightness_threshold = profile.get("brightness_threshold", 35.0)
        if turn_threshold is None:
            turn_threshold = profile.get("turn_threshold", 0.25)
        if not 0 <= brightness_threshold <= 255 or not 0 < turn_threshold <= 2:
            raise ValueError("invalid brightness or turn threshold")
        if not 0 < eye_close_threshold < eye_open_threshold:
            raise ValueError("eye thresholds must be positive and ordered")
        self.eye_close_threshold = eye_close_threshold
        self.eye_open_threshold = eye_open_threshold
        self.backend = backend
        self.static_image_mode = static_image_mode
        self.brightness_threshold = brightness_threshold
        self.turn_threshold = turn_threshold
        self._enhancer = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)) if clahe else None
        self._detector = None
        self.calibrate()

    def calibrate(self):
        """Start a new driver's baseline. The next process calls collect observations."""
        self._eye_base = self._turn_base = None
        self._start = None
        self._seen = 0
        self._baseline = []
        self._last_t = None
        self._missing = self._poor_since = self._clear = None
        self._blind = False
        self._reset_actions()

    def _reset_actions(self):
        self._closed_since = self._turned_since = None
        self._eye_sent = self._turn_sent = False

    def close(self):
        if self._detector is not None:
            self._detector.close()
            self._detector = None

    @property
    def last_timing_ms(self):
        """ONNX crop/detection and landmark times, if the backend provides them."""
        return getattr(self._detector, "last_timing_ms", {})

    def measure(self, frame):
        """Return raw eye aspect ratio, signed nose offset, and original-image luma."""
        if self._detector is None:
            if self.backend == "mediapipe":
                self._detector = _MediaPipeLandmarks(self.static_image_mode)
            else:
                if __package__:
                    from .onnx_landmarks import OnnxLandmarks
                else:
                    from onnx_landmarks import OnnxLandmarks
                self._detector = OnnxLandmarks(static_image_mode=self.static_image_mode)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        detector_frame = frame
        if self._enhancer is not None:
            # Enhance luma only. Brightness thresholds always use the original pixels.
            ycc = cv2.cvtColor(frame, cv2.COLOR_BGR2YCrCb)
            ycc[:, :, 0] = self._enhancer.apply(ycc[:, :, 0])
            detector_frame = cv2.cvtColor(ycc, cv2.COLOR_YCrCb2BGR)
        xy = self._detector.detect(detector_frame)
        if xy is None:
            return None, None, float(gray.mean())
        h, w = gray.shape
        points = xy[:, :2] * np.array([w, h], dtype=np.float32)
        low = np.maximum(np.floor(points.min(axis=0)).astype(int), 0)
        high = np.minimum(np.ceil(points.max(axis=0)).astype(int) + 1, [w, h])
        roi = gray[low[1]:high[1], low[0]:high[0]]
        cheek_vector = points[454] - points[234]
        width2 = float(cheek_vector @ cheek_vector)
        left = _eye_ratio(points, (33, 160, 158, 133, 153, 144))
        right = _eye_ratio(points, (362, 385, 387, 263, 373, 380))
        if width2 < 1 or not roi.size or left is None or right is None:
            return None, None, float(gray.mean())
        turn = 2 * float((points[1] - points[234]) @ cheek_vector) / width2 - 1
        return (left + right) / 2, turn, float(roi.mean())

    def _collect_baseline(self, raw_eye, raw_turn, visible, t):
        if self._start is None:
            self._start = t
        self._seen += 1
        if visible:
            self._baseline.append((raw_eye, raw_turn))
        if t - self._start < 3 - 1e-8:
            return
        if len(self._baseline) >= max(5, 0.9 * self._seen):
            eyes, turns = np.array(self._baseline).T
            eye, turn = np.median(eyes), np.median(turns)
            # A mostly closed eye, a sustained profile, or an unstable pose
            # must not become the driver's definition of open / straight.
            if (eye >= 0.14 and abs(turn) <= 0.30
                    and np.ptp(np.percentile(eyes, [10, 90])) <= 0.40 * eye
                    and np.ptp(np.percentile(turns, [10, 90])) <= 0.20):
                self._eye_base, self._turn_base = float(eye), float(turn)
        self._start = None
        self._seen = 0
        self._baseline.clear()

    def _check_turn(self, t, events):
        if self._turned_since is None:
            self._turned_since = t
        if not self._turn_sent and t - self._turned_since >= 2 - 1e-8:
            events.append(("LOOK_AWAY", t))
            self._turn_sent = True

    def update(self, raw_eye, raw_turn, brightness, t):
        """Apply the same time-based rules to measured or recorded feature values."""
        t = float(t)
        if not isfinite(t) or (self._last_t is not None and t < self._last_t):
            raise ValueError("timestamps must be finite and nondecreasing")
        self._last_t = t
        face = raw_eye is not None and raw_turn is not None
        visible = face and brightness >= self.brightness_threshold
        if self._eye_base is None:
            self._collect_baseline(raw_eye, raw_turn, visible, t)
        ready = self._eye_base is not None
        eye = raw_eye / self._eye_base if ready and visible else None
        turn = raw_turn - self._turn_base if ready and visible else None
        events = []

        if visible:
            if self._missing is not None and t - self._missing >= 0.3 - 1e-8:
                self._closed_since, self._eye_sent = None, False
            self._missing = self._poor_since = None
            if self._clear is None:
                self._clear = t
            if self._blind and t - self._clear >= 0.5 - 1e-8:
                self._blind = False
                events.append(("CAN_SEE", t))
            if ready and abs(turn) >= self.turn_threshold:
                self._closed_since, self._eye_sent = None, False
                self._check_turn(t, events)
            elif ready:
                self._turned_since, self._turn_sent = None, False
                if eye > self.eye_open_threshold:
                    self._closed_since, self._eye_sent = None, False
                elif eye < self.eye_close_threshold and self._closed_since is None:
                    self._closed_since = t
                if (self._closed_since is not None and not self._eye_sent
                        and t - self._closed_since >= 1.5 - 1e-8):
                    events.append(("EYES_CLOSED", t))
                    self._eye_sent = True
        else:
            self._clear = None
            if self._missing is None:
                self._missing = t
            # A lit frame losing a face mid-turn still belongs to the same turn.
            # In darkness there is no observation supporting a continuing turn.
            if not face and self._turned_since is not None and brightness >= self.brightness_threshold:
                self._poor_since = None
                self._check_turn(t, events)
            else:
                if self._poor_since is None:
                    self._poor_since = t
                if t - self._poor_since >= 0.3 - 1e-8:
                    self._reset_actions()
                if not self._blind and t - self._poor_since >= 1 - 1e-8:
                    self._blind = True
                    events.append(("CANNOT_SEE", t))

        closed = (self._closed_since is not None) if visible and ready and self._turned_since is None else None
        info = dict(face=face, eye=eye, turn=turn, brightness=float(brightness),
                    ready=ready, closed=closed, cannot_see=self._blind,
                    looking_away=self._turn_sent, eyes_closed=self._eye_sent)
        return info, events

    def process(self, frame, t):
        return self.update(*self.measure(frame), t)

