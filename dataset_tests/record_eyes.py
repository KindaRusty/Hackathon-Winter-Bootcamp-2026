"""Thu video có nhãn cho test 3, chạy từ thư mục dự án.

python dataset_tests/record_eyes.py --person Kien
python dataset_tests/record_eyes.py --person Kien --session 2 --lighting bright --glasses
python dataset_tests/record_eyes.py --review datasets/team_eyes/Kien/1/<thu_muc_luot>

SPACE bắt đầu từng lượt, Q dừng. Âm trầm yêu cầu thực hiện động tác, âm cao
yêu cầu nhìn thẳng/mở mắt lại. Replay dùng thời điểm thu thật của từng khung.
"""
import argparse
import json
import os
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import cv2


ROOT = Path(__file__).resolve().parents[1] / "datasets" / "team_eyes"
WINDOW = "DriveGuard - thu video mat"
LIGHTS = {"bright": "Du sang", "dark": "Toi", "backlit": "Nguoc sang"}
STRAIGHT = "Mo mat, nhin thang"


def protocol():
    # 3 s calibration + 30 s of normal behaviour (including looking down).
    steps = [
        ("calibrate", 3, STRAIGHT + " de lay muc chuan"),
        ("normal", 14, "Nhin binh thuong, chop mat tu nhien"),
        ("look_down", 1, "Nhin xuong"),
        ("normal", 15, STRAIGHT + ", chop mat tu nhien"),
    ]
    for count in range(1, 6):
        steps.extend([("eyes_closed", 2.5, f"Nham mat ({count}/5)"),
                      ("normal", 3.5, STRAIGHT)])
    for count in range(1, 5):
        side = "trai" if count % 2 else "phai"
        steps.extend([("look_away", 3, f"Quay mat sang {side} ({count}/4)"),
                      ("normal", 3.25, STRAIGHT)])
    return steps


def signal(label):
    if os.name != "nt":
        print("\a", end="", flush=True)
        return
    import winsound
    frequency = 1100 if label in {"normal", "calibrate"} else 500

    def play():
        try:
            winsound.Beep(frequency, 140)
        except RuntimeError:
            print("\a", end="", flush=True)

    threading.Thread(target=play, daemon=True).start()


def display(frame, lines):
    # Render only on a display copy. Keep the video free of labels and overlays.
    view = cv2.flip(frame, 1)
    if view.shape[1] < 720:
        view = cv2.resize(view, (720, round(view.shape[0] * 720 / view.shape[1])))
    cv2.rectangle(view, (0, 0), (view.shape[1], 32 * len(lines) + 10), (18, 18, 18), -1)
    for i, line in enumerate(lines):
        cv2.putText(view, line, (10, 30 * i + 26), cv2.FONT_HERSHEY_SIMPLEX,
                    0.65, (110, 235, 255) if i == 0 else (245, 245, 245), 1, cv2.LINE_AA)
    cv2.imshow(WINDOW, view)


def keypress(delay=1):
    key = cv2.waitKey(delay) & 0xff
    if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
        return ord("q")
    return key


def get_frame(capture):
    ok, frame = capture.read()
    if not ok or frame is None:
        raise RuntimeError("Khong doc duoc khung hinh tu webcam.")
    return frame


def preview(capture, title):
    while True:
        display(get_frame(capture), ["MO MAT, NHIN THANG VAO WEBCAM NGAY BAY GIO.", title,
                                     "Dat mat giua khung, webcam ngang tam mat.",
                                     "Giu tu the khi bam SPACE va trong 3 giay lay chuan.",
                                     "Am tram: bat dau dong tac. Am cao: mo mat, nhin thang.",
                                     "SPACE: bat dau luot nay    Q: thoat"])
        key = keypress()
        if key == ord(" "):
            return True
        if key in (ord("q"), ord("Q"), 27):
            return False


def save_manifest(folder, meta):
    pending = folder / "labels.tmp"
    pending.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    pending.replace(folder / "labels.json")


def record(capture, folder, person, session, light, glasses):
    steps = protocol()
    frame = get_frame(capture)
    height, width = frame.shape[:2]
    fps = capture.get(cv2.CAP_PROP_FPS)
    if not 1 <= fps <= 120:
        fps = 25.0
    folder.mkdir(parents=True, exist_ok=False)
    meta = dict(person=person, session=session, lighting=light, glasses=glasses,
                segments=[], frame_times=[], complete=False, video="clip.avi", nominal_fps=fps)
    save_manifest(folder, meta)
    video = folder / "clip.avi"
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"MJPG"), fps, (width, height))
    done = False
    start = time.perf_counter()
    try:
        if not writer.isOpened():
            raise RuntimeError(f"Khong mo duoc file video {video}")
        i = 0
        segment_start = 0.0
        while True:
            t = time.perf_counter() - start if meta["frame_times"] else 0.0
            if t - segment_start >= steps[i][1]:
                meta["segments"][-1]["end"] = t
                i += 1
                if i == len(steps):
                    done = True
                    break
                segment_start = t
            label, duration, prompt = steps[i]
            if len(meta["segments"]) == i:
                meta["segments"].append({"label": label, "start": t, "end": None})
                signal(label)
            writer.write(frame)
            meta["frame_times"].append(t)
            remaining = max(0, duration - (t - segment_start))
            lines = [f"BAY GIO: {prompt}   {remaining:.1f}s"]
            if remaining <= 2 and i + 1 < len(steps):
                lines.append(f"KHI CO TIENG BIP TIEP: {steps[i + 1][2]}")
            lines.append(f"Buoi {session} | {LIGHTS[light]} | {t:.1f}s | Q: dung")
            display(frame, lines)
            if keypress() in (ord("q"), ord("Q"), 27):
                break
            frame = get_frame(capture)
    finally:
        writer.release()
        if meta["segments"] and meta["segments"][-1]["end"] is None:
            meta["segments"][-1]["end"] = time.perf_counter() - start
        valid_video = True
        if done:
            check = cv2.VideoCapture(str(video))
            try:
                valid_video = check.isOpened() and int(check.get(cv2.CAP_PROP_FRAME_COUNT)) == len(meta["frame_times"])
            finally:
                check.release()
        meta["complete"] = done and valid_video
        save_manifest(folder, meta)
        print(f"{'Da luu' if meta['complete'] else 'Luot chua xong'}: {folder}", flush=True)
        if not valid_video:
            raise RuntimeError(f"So khung hinh luu duoc khong khop nhan: {video}")
    return done


def review(folder):
    meta = json.loads((folder / "labels.json").read_text(encoding="utf-8"))
    capture = cv2.VideoCapture(str(folder / "clip.avi"))
    try:
        start = time.perf_counter()
        i = 0
        for t in meta["frame_times"]:
            frame = get_frame(capture)
            while i + 1 < len(meta["segments"]) and t >= meta["segments"][i + 1]["start"]:
                i += 1
            while time.perf_counter() - start < t:
                if keypress(5) in (ord("q"), ord("Q"), 27):
                    return
            display(frame, [f"Xem lai: {meta['segments'][i]['label']}   {t:.2f}s", "Q: thoat"])
            if keypress() in (ord("q"), ord("Q"), 27):
                return
    finally:
        capture.release()


def component(value):
    if not re.fullmatch(r"[\w-]+", value) or Path(value).is_reserved():
        raise argparse.ArgumentTypeError("Chi dung chu, so, _ hoac - cho ten nguoi/buoi.")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--person", type=component)
    mode.add_argument("--review", type=Path, metavar="CLIP_DIR")
    parser.add_argument("--session", type=component, nargs="+", default=["1", "2"])
    parser.add_argument("--lighting", choices=LIGHTS, nargs="+", default=list(LIGHTS))
    parser.add_argument("--glasses", action="store_true", help="Danh dau tat ca luot dang quay la deo kinh")
    parser.add_argument("--camera", type=int, default=0)
    parser.add_argument("--output", type=Path, default=ROOT)
    args = parser.parse_args()
    if args.review:
        review(args.review)
        return
    capture = cv2.VideoCapture(args.camera)
    try:
        if not capture.isOpened():
            raise RuntimeError(f"Khong mo duoc webcam {args.camera}. Thu --camera 1.")
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        for session in args.session:
            for light in args.lighting:
                title = f"{args.person} | Buoi {session} | {LIGHTS[light]} | {'Co kinh' if args.glasses else 'Khong kinh'}"
                print(title, flush=True)
                if not preview(capture, title):
                    return
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                folder = args.output / args.person / session / f"{light}_{stamp}"
                if not record(capture, folder, args.person, session, light, args.glasses):
                    return
    finally:
        capture.release()


if __name__ == "__main__":
    if os.name == "nt" and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except KeyboardInterrupt:
        print("Da dung quay.")
    except (OSError, ValueError, RuntimeError, cv2.error) as exc:
        raise SystemExit(str(exc))
    finally:
        cv2.destroyAllWindows()
