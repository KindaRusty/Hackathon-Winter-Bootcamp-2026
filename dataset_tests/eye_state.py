"""Are the eyes open, closed, or covered by dark sunglasses, a hand or cloth?

Face Mesh finds where the eyes are, but draws half-open eyes on closed ones and on sunglasses.
This small network looks at the pixels around both eyes instead.
"""
from pathlib import Path

import cv2
import numpy as np

WIDTH, HEIGHT = 64, 32
MODEL = Path(__file__).resolve().parent / "models" / "eye_state.onnx"


def eye_crop(bgr, xy):
    """Level 64x32 BGR crop around both eyes. xy: normalized Face Mesh points. None if the face is too small."""
    h, w = bgr.shape[:2]
    a, b = xy[33, :2] * (w, h), xy[263, :2] * (w, h)  # Outer eye corners
    dx, dy = (b - a).astype(float)
    distance = float(np.hypot(dx, dy))
    if distance < 12:
        return None
    center = tuple(((a + b) / 2).astype(float))
    matrix = cv2.getRotationMatrix2D(center, float(np.degrees(np.arctan2(dy, dx))), WIDTH / (1.5 * distance))
    matrix[:, 2] += np.array([WIDTH / 2, HEIGHT / 2]) - center
    return cv2.warpAffine(bgr, matrix, (WIDTH, HEIGHT), flags=cv2.INTER_AREA, borderMode=cv2.BORDER_REPLICATE)


class EyeState:
    def __init__(self, path=MODEL):
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        self._net = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])

    def probability(self, crops):
        """(n, 3) probabilities of open, closed and covered, for an (n, 32, 64, 3) uint8 BGR array."""
        x = np.asarray(crops, np.float32).transpose(0, 3, 1, 2) / 255
        return self._net.run(None, {"crop": np.ascontiguousarray(x)})[0]
