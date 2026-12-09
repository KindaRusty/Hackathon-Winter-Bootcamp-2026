"""Single-driver face landmarks using bundled ONNX models on the CPU."""

import math
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
import onnxruntime as ort


_MODELS = Path(__file__).resolve().parent / "models"
_DET_SIZE = 128
_MESH_SIZE = 192


def _anchors():
    """896 BlazeFace anchor centers, in detector-input pixels."""
    groups = []
    for cells, repeats in ((16, 2), (8, 6)):
        axis = (np.arange(cells, dtype=np.float32) + 0.5) * (_DET_SIZE / cells)
        x, y = np.meshgrid(axis, axis)
        groups.append(np.repeat(np.column_stack((x.ravel(), y.ravel())), repeats, axis=0))
    return np.concatenate(groups)


def _best_detection(raw, logits, anchors):
    # For one driver, only the highest score's group from weighted NMS is needed.
    valid = (logits >= 0) & (raw[:, 2] > 0) & (raw[:, 3] > 0)
    if not np.any(valid):
        return None
    boxes = raw[valid].reshape(-1, 8, 2).copy()
    centers = anchors[valid]
    boxes[:, 0] += centers
    boxes[:, 2:] += centers[:, None, :]
    scores = 1 / (1 + np.exp(-logits[valid]))
    best = np.argmax(scores)
    low = boxes[:, 0] - boxes[:, 1] / 2
    high = boxes[:, 0] + boxes[:, 1] / 2
    areas = boxes[:, 1].prod(axis=1)
    overlap = np.maximum(0, np.minimum(high, high[best]) - np.maximum(low, low[best]))
    intersection = overlap.prod(axis=1)
    group = intersection > 0.3 * (areas + areas[best] - intersection)
    return np.average(boxes[group], axis=0, weights=scores[group])


def _crop_transform(center, side, eye_direction):
    """Map frame pixels to the rotated 192-pixel square used by Face Mesh."""
    dx, dy = eye_direction
    angle = math.degrees(math.atan2(dy, dx))
    center = tuple(map(float, center))
    matrix = cv2.getRotationMatrix2D(center, angle, _MESH_SIZE / float(side))
    matrix[:, 2] += _MESH_SIZE / 2 - np.array(center)
    return matrix


class OnnxLandmarks:
    """Call detect() on successive BGR frames, or set static_image_mode for photos."""

    def __init__(self, static_image_mode=False):
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        providers = ["CPUExecutionProvider"]
        self._detector = ort.InferenceSession(str(_MODELS / "detector.onnx"), options, providers=providers)
        self._mesh = ort.InferenceSession(str(_MODELS / "face_landmark.onnx"), options, providers=providers)
        self._mesh_input = self._mesh.get_inputs()[0].name
        self._anchors = _anchors()
        self._static = static_image_mode
        self._next_crop = None
        self._last_shape = None
        self.last_timing_ms = {"detector": 0.0, "landmarks": 0.0}

    def _find_face(self, bgr):
        h, w = bgr.shape[:2]
        scale = _DET_SIZE / max(h, w)
        padding = (_DET_SIZE - np.array([w, h]) * scale) / 2
        matrix = np.array([[scale, 0, padding[0]], [0, scale, padding[1]]])
        small = cv2.warpAffine(bgr, matrix, (_DET_SIZE, _DET_SIZE))
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB).astype(np.float32) / 127.5 - 1
        boxes, scores = self._detector.run(["regressors", "classificators"], {"input": rgb[None]})
        detection = _best_detection(boxes[0], scores.ravel(), self._anchors)
        if detection is None:
            return None
        center, wh, eye_a, eye_b = detection[:4]
        return _crop_transform((center - padding) / scale, wh.max() * 1.5 / scale, eye_b - eye_a)

    def _predict(self, bgr, crop):
        small = cv2.warpAffine(bgr, crop, (_MESH_SIZE, _MESH_SIZE), borderMode=cv2.BORDER_REPLICATE)
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB).astype(np.float32) / 255
        positions, presence = self._mesh.run(["conv2d_21", "conv2d_31"], {self._mesh_input: rgb[None]})
        # A positive logit corresponds to MediaPipe's 0.5 face-presence threshold.
        if presence.item() <= 0:
            return None
        xy = positions.reshape(468, 3)[:, :2]
        inverse = cv2.invertAffineTransform(crop)
        return cv2.transform(xy[None], inverse)[0]

    def detect(self, bgr):
        """Return (468, 2) full-frame normalized coordinates, or None on face loss."""
        shape = bgr.shape[:2]
        crop = self._next_crop if self._last_shape == shape else None
        self._last_shape = shape
        self._next_crop = None
        self.last_timing_ms = {"detector": 0.0, "landmarks": 0.0}
        if crop is None:
            start = perf_counter()
            crop = self._find_face(bgr)
            self.last_timing_ms["detector"] = 1000 * (perf_counter() - start)
        if crop is None:
            return None
        start = perf_counter()
        xy = self._predict(bgr, crop)
        if xy is not None:
            if not self._static:
                low, high = xy.min(axis=0), xy.max(axis=0)
                center = (low + high) / 2
                side = (high - low).max() * 1.5
                self._next_crop = _crop_transform(center, side, xy[263] - xy[33])
            xy /= shape[::-1]
        self.last_timing_ms["landmarks"] = 1000 * (perf_counter() - start)
        return xy

    def close(self):
        self._next_crop = self._mesh = self._detector = None
