"""Speed of the whole camera module. On the UNO Q: python3 benchmark_vision.py

Needs no webcam and no network. Goal of the team plan: at least 8 frames per second with a face.
"""
import platform
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np

from driver_vision import PERSON_EVERY, DriverVision

RUNS = 100


def milliseconds(function):
    for _ in range(8):
        function()
    times = []
    for _ in range(RUNS):
        start = perf_counter()
        function()
        times.append(1000 * (perf_counter() - start))
    return float(np.median(times)), float(np.percentile(times, 95))


face = cv2.imread(str(Path(__file__).with_name("benchmark_face.jpg")))
empty = np.full_like(face, 120)
model = Path("/proc/device-tree/model")
print(model.read_text().rstrip("\0") if model.exists() else platform.node(), platform.machine())

vision, clock = DriverVision(), iter(np.arange(0, 1e6, 0.1))
jpeg = cv2.imencode(".jpg", face, [cv2.IMWRITE_JPEG_QUALITY, 80])[1]
decode, _ = milliseconds(lambda: cv2.imdecode(jpeg, cv2.IMREAD_COLOR))
with_face, slow = milliseconds(lambda: vision.process(face, next(clock)))
if vision.label == "no_driver" or not vision.info["face"]:
    raise SystemExit("No face found in benchmark_face.jpg: the models do not work on this device")
person, _ = milliseconds(lambda: vision.people.score(face))
vision._person_checked = 1e9  # Never look for a person here, it is measured above
search, _ = milliseconds(lambda: vision.process(empty, next(clock)))
print(f"JPEG decoding        {decode:6.1f} ms")
print(f"Frame with a face    {with_face:6.1f} ms (95 % under {slow:.1f})  -> {1000 / (decode + with_face):.1f} FPS")
print(f"Frame without a face {search:6.1f} ms, and {person:.1f} ms for the person search every {PERSON_EVERY} s")
