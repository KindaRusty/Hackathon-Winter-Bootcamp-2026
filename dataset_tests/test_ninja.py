"""Test 3 of the team plan: covered eyes must switch to ninja_lead, a mask alone must not.

    python dataset_tests/test_ninja.py drawn                # glasses and mask drawn on recorded videos
    python dataset_tests/test_ninja.py live --person Kien   # real mask and sunglasses, in front of the webcam

Only the live test says how well it works on the day: do it with every teammate and the real props.
No images are saved, only the counts, in results/ninja_drawn.json and results/ninja_live.csv.
"""
import argparse
import csv
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from driver_vision import DriverVision
from onnx_landmarks import OnnxLandmarks

REPO = Path(__file__).resolve().parent.parent
RESULTS = REPO / "results"
COS = Path(r"D:\A Fall Semester 2026\COS30082-Applied Machine Learning"
           r"\Project Facial Recognition with Emotion and Liveness"
           r"\Project Facial Recognition with Emotion and Liveness\data\raw\spoof_selfcollected\real")
LOWER_FACE = [234, 93, 132, 58, 172, 136, 150, 149, 176, 148, 152, 377, 400, 378, 379, 365, 397, 288, 361, 323, 454, 197]
EYES = (33, 133, 159, 145), (263, 362, 386, 374)
CONDITIONS = {"bare": (False, False), "mask": (True, False), "sunglasses": (False, True), "mask+sunglasses": (True, True)}
SWITCH = 2.0  # The costume appears after this many seconds
SETTLED = 1.5  # ...and the label is counted from this long after that


# Recorded videos -------------------------------------------------------------------------------

def dress(frame, xy, mask, glasses):
    out, points = frame.copy(), xy[:, :2] * frame.shape[1::-1]
    if mask:
        cv2.fillPoly(out, [points[LOWER_FACE].astype(np.int32)], (205, 190, 150), cv2.LINE_AA)
    if glasses:
        across = points[263] - points[33]
        size, angle = float(np.hypot(*across)), float(np.degrees(np.arctan2(across[1], across[0])))
        centers = [points[list(eye)].mean(axis=0) for eye in EYES]
        for center in centers:
            box = (tuple(map(float, center)), (size * .58, size * .42), angle)
            cv2.fillPoly(out, [cv2.boxPoints(box).astype(np.int32)], (28, 24, 22), cv2.LINE_AA)
        cv2.line(out, *(tuple(map(int, c)) for c in centers), (28, 24, 22), max(2, int(size * .05)), cv2.LINE_AA)
    return out


def clips(cos):
    paths = sorted(cos.rglob("*.mp4")) if cos.is_dir() else []
    return paths + sorted((REPO / "datasets" / "team_eyes").rglob("clip.avi"))


def frames(path, fps, seconds):
    capture = cv2.VideoCapture(str(path))
    rate, due, n = capture.get(cv2.CAP_PROP_FPS) or 30, 0.0, 0
    try:
        while n / rate < seconds and capture.grab():
            if n / rate >= due:
                ok, frame = capture.retrieve()
                if ok:
                    scale = 640 / max(frame.shape[:2])
                    yield n / rate, cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
                due += 1 / fps
            n += 1
    finally:
        capture.release()


def drawn(args):
    rows = []
    for path in clips(args.cos):
        finder, video = OnnxLandmarks(), []
        for t, frame in frames(path, args.fps, args.seconds):
            video.append((t, frame, finder.detect(frame)))
        light = next((x for x in ("bright", "dim", "dark", "backlit") if x in str(path).lower()), "bright")
        person = path.parent.name if path.suffix == ".mp4" else path.parts[-4]
        for name, (mask, glasses) in CONDITIONS.items():
            vision, row = DriverVision(), dict(person=person, light=light, condition=name, frames=0, drowsy=0, ninja_lead=0, no_driver=0, face_lost=0)
            switched = None
            for t, frame, xy in video:
                worn = t >= SWITCH
                if xy is not None and worn:
                    frame = dress(frame, xy, mask, glasses)
                values = vision.measure(frame, t)
                message, _ = vision.update(*values, t)
                if glasses and worn and switched is None and message["label"] == "ninja_lead":
                    switched = round(t - SWITCH, 2)
                if t >= SWITCH + SETTLED and xy is not None:  # Frames where the bare face is visible
                    row["frames"] += 1
                    row["face_lost"] += values[0] is None
                    if message["label"] in row:
                        row[message["label"]] += 1
            vision.close()
            rows.append({**row, "switch_seconds": switched})
        print(path.name, [f"{r['condition']}: {r['ninja_lead']}/{r['frames']}" for r in rows[-4:]], flush=True)

    summary = {}
    for held_out in (False, True):
        for light in ("bright", "dim", "dark", "all"):
            for name in CONDITIONS:
                part = [r for r in rows if r["condition"] == name and light in (r["light"], "all")
                        and (not held_out or r["person"] in ("NTK", "Kien"))]
                total = sum(r["frames"] for r in part)
                if not total:
                    continue
                times = [r["switch_seconds"] for r in part if r["switch_seconds"] is not None]
                key = f"{'person not in training (Kien)' if held_out else 'all people'} / {light} / {name}"
                summary[key] = {"clips": len(part), "frames": total,
                                **{f"{k}_pct": round(100 * sum(r[k] for r in part) / total, 1)
                                   for k in ("drowsy", "ninja_lead", "no_driver", "face_lost")}}
                if CONDITIONS[name][1]:
                    summary[key].update(clips_switched=len(times), median_switch_seconds=float(np.median(times)) if times else None)
                if light == "all":
                    print(key, summary[key])
    note = "Glasses and mask are drawn on real videos, so this checks the rules and the timing. It is not proof for real ones."
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "ninja_drawn.json").write_text(json.dumps({"note": note, "summary": summary, "clips": rows}, indent=1), encoding="utf-8")


# Webcam ----------------------------------------------------------------------------------------

STEPS = [("bare", "Mat tran, nhin thang, chop mat binh thuong", "alert"),
         ("mask", "Chi deo KHAU TRANG", "alert"),
         ("sunglasses", "Chi deo KINH RAM", "ninja_lead"),
         ("mask+sunglasses", "Deo KHAU TRANG + KINH RAM (Ninja Lead)", "ninja_lead"),
         ("bare_again", "Bo het ra, nhin thang", "alert"),
         ("empty", "Roi khoi ghe, khong ai trong hinh", "no_driver")]


def beep():
    if sys.platform == "win32":
        import winsound
        winsound.Beep(900, 150)


def show(frame, lines):
    view = cv2.flip(frame, 1)
    cv2.rectangle(view, (0, 0), (view.shape[1], 30 * len(lines) + 10), (25, 22, 20), -1)
    for i, line in enumerate(lines):
        cv2.putText(view, line, (10, 28 + 30 * i), cv2.FONT_HERSHEY_SIMPLEX, .6, (240, 240, 240), 1, cv2.LINE_AA)
    cv2.imshow("DriveGuard Q - Test 3", view)
    return cv2.waitKey(1) & 255


def live(args):
    vision = DriverVision()
    camera = cv2.VideoCapture(args.camera, cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY)
    if not camera.isOpened():
        vision.close()
        camera.release()
        raise SystemExit("Khong mo duoc webcam. Dong ung dung khac dang dung webcam.")
    start = time.monotonic()

    def step(lines):
        ok, frame = camera.read()
        if not ok:
            raise SystemExit("Webcam ngung gui hinh.")
        t = time.monotonic() - start
        message, _ = vision.process(frame, t)
        key = show(frame, [*lines, f"{message['label']}  {message['confidence']:.2f}  low_light={message['low_light']}"])
        if key in (27, ord("q")):
            raise KeyboardInterrupt
        return t, message["label"], key

    try:
        for i, (name, text, expected) in enumerate(STEPS):
            # Getting ready may take as long as it needs. For the empty seat the space bar starts a countdown
            while step([f"{i + 1}/{len(STEPS)}  {text}", "San sang thi bam SPACE. Q: thoat"])[2] != 32:
                pass
            begin = time.monotonic() - start
            wait = 8 if expected == "no_driver" else 2
            while step([text, "Giu nguyen..."])[0] < begin + wait:
                pass
            beep()
            begin = t = time.monotonic() - start
            labels = []
            while t < begin + args.seconds:
                t, label, _ = step([text, "DANG DO"])
                labels.append(label)
            beep()
            correct = sum(label == expected for label in labels)
            row = dict(time=datetime.now().isoformat(timespec="seconds"), person=args.person, light=args.light,
                       step=name, expected=expected, frames=len(labels), correct=correct,
                       **{k: labels.count(k) for k in ("alert", "drowsy", "ninja_lead", "no_driver")})
            RESULTS.mkdir(exist_ok=True)
            path = RESULTS / "ninja_live.csv"
            with path.open("a", newline="", encoding="utf-8") as file:
                writer = csv.DictWriter(file, row)
                if file.tell() == 0:
                    writer.writeheader()
                writer.writerow(row)
            print(f"{name}: {correct}/{len(labels)} khung dung ({expected})", flush=True)
        print(path)
    except KeyboardInterrupt:
        print("Dung som, cac buoc da xong van duoc luu.")
    finally:
        camera.release()
        vision.close()
        cv2.destroyAllWindows()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("drawn")
    p.add_argument("--cos", type=Path, default=COS, help="folder with the COS30082 live videos")
    p.add_argument("--fps", type=float, default=10)
    p.add_argument("--seconds", type=float, default=15, help="used from each video")
    p = commands.add_parser("live")
    p.add_argument("--person", required=True, help="Kien, HungB, HungC or Thinh")
    p.add_argument("--light", choices=["bright", "dark", "backlit"], default="bright")
    p.add_argument("--camera", type=int, default=0)
    p.add_argument("--seconds", type=float, default=8, help="measured per step")
    args = parser.parse_args()
    if args.command == "live" and not 0 < args.seconds < float("inf"):
        parser.error("--seconds must be finite and positive")
    (drawn if args.command == "drawn" else live)(args)


if __name__ == "__main__":
    main()
