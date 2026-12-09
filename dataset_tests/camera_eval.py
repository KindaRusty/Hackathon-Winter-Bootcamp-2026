"""Dataset readers and the shared CSV used by the camera experiments."""
import contextlib
import csv
import hashlib
import json
import math
import os
import re
import tempfile
import warnings
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np


ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
TEAM = ROOT / "datasets" / "team_eyes"
COURSE = Path("D:/A Fall Semester 2026/COS30082-Applied Machine Learning")
COS = Path(os.environ.get("COS30082_REAL") or
           COURSE / "Project Facial Recognition with Emotion and Liveness" /
           "Project Facial Recognition with Emotion and Liveness/data/raw/spoof_selfcollected/real")
FIELDS = ("test", "backend", "condition", "metric", "value", "unit", "numerator",
          "denominator", "people", "clips", "notes")


@contextlib.contextmanager
def _results_lock(path):
    key = hashlib.sha256(str(path.resolve()).encode()).hexdigest()
    with (Path(tempfile.gettempdir()) / f"driveguard-{key}.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            if not lock.tell():
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def atomic_text(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", delete=False,
                                     dir=path.parent) as output:
        tmp = Path(output.name)
        try:
            output.write(data)
            output.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def write_results(test, backend, rows, path=RESULTS / "camera_results.csv"):
    """Replace one test/backend's rows, preserving other experiments and concurrent writers."""
    import io
    path = Path(path)
    with _results_lock(path):
        previous = []
        if path.exists():
            with path.open(encoding="utf-8-sig", newline="") as source:
                reader = csv.DictReader(source)
                if tuple(reader.fieldnames or ()) != FIELDS:
                    raise ValueError(f"CSV columns differ from camera_results schema: {path}")
                previous = [row for row in reader if (row["test"], row["backend"]) != (test, backend)]
        previous.extend(dict(row, test=test, backend=backend) for row in rows)
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(sorted(previous, key=lambda r: tuple(r.get(k, "") for k in FIELDS[:4])))
        atomic_text(path, buffer.getvalue())


@dataclass
class Clip:
    path: Path
    person: str
    light: str
    session: str = ""
    glasses: bool = False
    segments: tuple = ()
    times: tuple = ()


def cos_clips(root):
    clips = []
    for path in sorted(Path(root).rglob("*")):
        if path.suffix.lower() not in {".avi", ".mp4", ".mov", ".mkv"}:
            continue
        match = re.search(r"^(.*?)_live_(bright|dim|dark)(?:_|$)", path.stem, re.I)
        if match:
            clips.append(Clip(path, match[1], match[2].lower()))
    return clips


def team_clips(root):
    clips = []
    for path in sorted(Path(root).rglob("labels.json")):
        with path.open(encoding="utf-8") as source:
            data = json.load(source)
        if data.get("complete") is not True:
            continue
        times = tuple(map(float, data["frame_times"]))
        if (not times or times[0] < 0 or not all(map(math.isfinite, times))
                or any(t2 <= t1 for t1, t2 in zip(times, times[1:]))):
            raise ValueError(f"Invalid frame times in {path}")
        segments = []
        for s in data["segments"]:
            a, b = float(s["start"]), float(s["end"])
            if (not math.isfinite(a) or not math.isfinite(b) or a < 0 or a >= b
                    or (segments and a < segments[-1][2])):
                raise ValueError(f"Invalid or overlapping action intervals in {path}")
            label = s["label"]
            if label not in {"calibrate", "normal", "look_down", "eyes_closed", "look_away"}:
                raise ValueError(f"Unknown action {label!r} in {path}")
            segments.append((label, a, b))
        clips.append(Clip(path.with_name("clip.avi"), str(data["person"]), str(data["lighting"]),
                          str(data["session"]), data["glasses"], tuple(segments), times))
    return clips


def frames(clip, max_fps=0, max_width=640):
    """Decode in place. Recorder wall-clock times take precedence over AVI playback FPS."""
    if max_fps < 0 or max_width < 0:
        raise ValueError("FPS/width must be >= 0 (0 means native)")
    cap = cv2.VideoCapture(str(clip.path))
    try:
        if not cap.isOpened():
            raise OSError(f"Cannot read {clip.path}")
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not clip.times and (not math.isfinite(fps) or fps <= 0):
            raise ValueError(f"No usable time base in {clip.path}")
        next_t, i, previous = 0., 0, -1.
        n_expected = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        while cap.grab():
            if clip.times and i >= len(clip.times):
                raise ValueError(f"Video longer than labels: {clip.path}")
            t = clip.times[i] if clip.times else cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
            if not math.isfinite(t) or t <= previous:
                t = max(i / fps, previous + 1 / fps)
            previous = t
            i += 1
            if max_fps and t + 1e-7 < next_t:
                continue
            if max_fps:
                next_t = (math.floor(t * max_fps + 1e-7) + 1) / max_fps
            ok, frame = cap.retrieve()
            if not ok or frame is None:
                raise OSError(f"Cannot decode frame {i} in {clip.path}")
            h, w = frame.shape[:2]
            if max_width and w > max_width:
                frame = cv2.resize(frame, (max_width, max(1, round(h * max_width / w))),
                                   interpolation=cv2.INTER_AREA)
            yield t, frame
        if i == 0 or (clip.times and i != len(clip.times)):
            raise OSError(f"Incomplete video or mismatched labels: {clip.path} ({i} frames read)")
        if not clip.times and n_expected > 0 and i != n_expected:
            # Some COS30082 MP4 indexes include one trailing frame that cannot be decoded.
            if abs(i - n_expected) > max(2, n_expected * .005):
                raise OSError(f"Large frame-count discrepancy in {clip.path}: {i}/{n_expected}")
            warnings.warn(f"{clip.path.name}: used {i} decoded frames (header says {n_expected})")
    finally:
        cap.release()


def measurements(clip, backend, clahe, max_fps, width, cache=None):
    from eye_features import DriverCamera
    stored = None
    if cache:
        from importlib.metadata import version
        here = Path(__file__).resolve().parent
        sources = [Path(__file__), here / "eye_features.py"]
        runtime = version("mediapipe" if backend == "mediapipe" else "onnxruntime")
        if backend == "onnx":
            sources += [here / "onnx_landmarks.py", *sorted((here / "models").glob("*.onnx"))]
        stat = clip.path.stat()
        key = (str(clip.path.resolve()), stat.st_size, stat.st_mtime_ns, backend, clahe,
               max_fps, width, clip.times, cv2.__version__, runtime)
        digest = hashlib.sha256(repr(key).encode())
        for source in sources:
            digest.update(source.read_bytes())
        stored = Path(cache) / (digest.hexdigest() + ".npy")
        if stored.is_file():
            values = np.load(stored, allow_pickle=False)
            return [(t, None if np.isnan(e) else e, None if np.isnan(v) else v, b)
                    for t, e, v, b in values.tolist()]
    with contextlib.closing(DriverCamera(backend=backend, clahe=clahe)) as camera:
        values = [(t, *camera.measure(frame)) for t, frame in frames(clip, max_fps, width)]
    if stored:
        stored.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=stored.parent, delete=False) as output:
            tmp = Path(output.name)
            try:
                np.save(output, np.asarray(values, dtype=np.float64), allow_pickle=False)
                output.close()
                os.replace(tmp, stored)
            finally:
                tmp.unlink(missing_ok=True)
    return values


def camera_settings(backend, results=RESULTS):
    path = Path(results) / f"camera_settings_{backend}.json"
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        return {key: data[key] for key in ("clahe", "brightness_threshold")}
    return {"clahe": False, "brightness_threshold": 35.}


def pct(a, b):
    return round(100 * a / b, 3) if b else None


def row(condition, metric, value=None, unit="", numerator=None, denominator=None,
        people=None, clips=None, notes=""):
    return dict(condition=condition, metric=metric, value=value, unit=unit, numerator=numerator,
                denominator=denominator, people=people, clips=clips, notes=notes)


def common_args(parser):
    parser.add_argument("--backend", choices=["mediapipe", "onnx"], default="mediapipe")
    parser.add_argument("--max-fps", type=float, default=0, help="0 = process every source frame")
    parser.add_argument("--width", type=int, default=640, help="Maximum processing width; 0 = native")
    parser.add_argument("--results", type=Path, default=RESULTS)
    parser.add_argument("--cache", type=Path, help="Optional local cache of numeric features (no images)")
    return parser
