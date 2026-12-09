"""Offline camera benchmark using a local photograph with a detectable face.

benchmark_face.jpg is NASA's public-domain portrait of Eileen Collins, resized
and letterboxed from https://scikit-image.org/docs/stable/api/skimage.data.html#skimage.data.astronaut
"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import platform
from time import perf_counter

import cv2
import numpy as np

from eye_features import DriverCamera


HERE = Path(__file__).resolve().parent


def measure(image, runs, static):
    with closing(DriverCamera(backend="onnx", static_image_mode=static)) as camera:
        for i in range(8):
            camera.process(image, float(i))
        samples = []
        faces = 0
        started = perf_counter()
        for i in range(runs):
            before = perf_counter()
            info, _ = camera.process(image, 8 + float(i))
            elapsed = 1000 * (perf_counter() - before)
            timing = camera.last_timing_ms
            samples.append([elapsed, timing["detector"], timing["landmarks"]])
            faces += int(info["face"])
        window = perf_counter() - started
    if faces != runs:
        raise ValueError(f"Only {faces}/{runs} face measurements. Use a clear frontal photo.")
    total, detector, landmarks = np.array(samples).T
    return dict(frames=runs, faces=faces, fps=round(runs / window, 3),
                total_ms=round(total.mean(), 3), p95_ms=round(np.percentile(total, 95), 3),
                detector_ms=round(detector.mean(), 3), landmarks_ms=round(landmarks.mean(), 3),
                features_and_rules_ms=round((total - detector - landmarks).mean(), 3))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--image", type=Path, default=HERE / "benchmark_face.jpg")
    p.add_argument("--runs", type=int, default=100)
    p.add_argument("--board-csv", type=Path,
                   help="On the UNO Q, merge these results into the specified camera_results.csv")
    args = p.parse_args()
    if args.runs < 1:
        p.error("--runs must be positive")
    device_tree = Path("/proc/device-tree/model")
    model = device_tree.read_bytes().rstrip(b"\x00").decode() if device_tree.exists() else platform.node()
    if args.board_csv and (platform.system() != "Linux" or platform.machine().lower() not in ("aarch64", "arm64")):
        p.error("--board-csv requires execution on the UNO Q (ARM64 Linux)")
    image = cv2.imread(str(args.image))
    if image is None:
        p.error(f"Unreadable image: {args.image}")
    report = dict(device=model, os=platform.system(), arch=platform.machine(),
                  image=args.image.name, width=image.shape[1], height=image.shape[0],
                  tracked=measure(image, args.runs, False),
                  detect_each_frame=measure(image, args.runs, True))
    print(json.dumps(report, indent=2))
    if args.board_csv:
        from camera_eval import write_results
        rows = []
        for mode in ("tracked", "detect_each_frame"):
            for key, value in report[mode].items():
                if key not in ("faces", "frames"):
                    rows.append(dict(condition=mode, metric=key, value=value,
                                     unit="FPS" if key == "fps" else "ms", denominator=args.runs,
                                     notes=f"{model}; {image.shape[1]}x{image.shape[0]}; same offline photo, warmed up"))
        write_results("board", "onnx", rows, args.board_csv)


if __name__ == "__main__":
    main()

