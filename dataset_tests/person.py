"""Is somebody in the picture? Used only while no face is found, to tell a covered face from an empty seat."""
from pathlib import Path

import cv2
import numpy as np

WIDTH, HEIGHT = 256, 192
MODEL = Path(__file__).resolve().parent / "models" / "person.onnx"  # YOLO26n trained on COCO, AGPL-3.0, Ultralytics


class PersonFinder:
    def __init__(self, path=MODEL):
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self._net = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])

    def score(self, bgr):
        """Highest score of the class person, 0 to 1."""
        h, w = bgr.shape[:2]
        scale = min(WIDTH / w, HEIGHT / h)
        nw, nh = round(w * scale), round(h * scale)
        left, top = (WIDTH - nw) // 2, (HEIGHT - nh) // 2
        canvas = np.full((HEIGHT, WIDTH, 3), 114, np.uint8)
        canvas[top:top + nh, left:left + nw] = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_AREA)
        x = np.ascontiguousarray(canvas[:, :, ::-1].transpose(2, 0, 1)[None], np.float32) / 255
        return float(self._net.run(None, {"images": x})[0][0, 4].max())
