"""Demo camera độc lập. C lấy chuẩn lại, Q thoát. Nhật ký JSONL chỉ chứa sự kiện và giây."""
import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import cv2

from eye_features import DriverCamera


HERE = Path(__file__).resolve().parent
WINDOW = "DriveGuard Q - Camera"


def alarm():
    if sys.platform == "win32":
        import winsound
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    else:
        print("\a", end="", flush=True)


def overlay(frame, info, last_event):
    if info["cannot_see"]:
        label, color = "KHONG THAY RO", (45, 165, 255)
    elif info["looking_away"]:
        label, color = "CANH BAO - QUAY MAT", (35, 50, 245)
    elif info["eyes_closed"]:
        label, color = "CANH BAO - NHAM MAT", (35, 50, 245)
    elif not info["ready"]:
        label, color = "LAY CHUAN: mo mat, nhin thang 3 giay", (40, 220, 250)
    elif not info["face"] or info["eye"] is None:
        label, color = "Dang kiem tra tam nhin...", (45, 165, 255)
    else:
        label, color = "Dang theo doi", (100, 230, 125)
    view = cv2.flip(frame, 1)
    if view.shape[1] < 640:
        view = cv2.resize(view, (640, round(view.shape[0] * 640 / view.shape[1])))
    eye = "--" if info["eye"] is None else f"{info['eye']:.2f}"
    turn = "--" if info["turn"] is None else f"{info['turn']:+.2f}"
    lines = [(label, color),
             (f"Mat {eye}    Huong {turn}    Do sang {info['brightness']:.0f}/255", (240, 240, 240)),
             (f"Su kien: {last_event}    C: lay chuan    Q: thoat", (210, 210, 210))]
    cv2.rectangle(view, (0, 0), (view.shape[1], 95), (25, 22, 20), -1)
    for idx, (line, tint) in enumerate(lines):
        cv2.putText(view, line, (10, 27 + 30 * idx), cv2.FONT_HERSHEY_SIMPLEX, 0.65,
                    tint, 1, cv2.LINE_AA)
    return view


def log_path(args):
    if args.log:
        return args.log
    if not args.video:
        sample = HERE / "sample_events.jsonl"
        if not sample.exists():
            return sample
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    source = "replay" if args.video else "webcam"
    return HERE.parent / "results" / "events" / f"{source}-{stamp}.jsonl"


def recorder_times(video):
    if video is None:
        return None
    labels = video.with_name("labels.json")
    if not labels.is_file():
        return None
    data = json.loads(labels.read_text(encoding="utf-8"))
    if data.get("video") != video.name:
        return None
    if not data.get("complete") or not data.get("frame_times"):
        raise ValueError("Luot quay chua hoan tat.")
    return data["frame_times"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--camera", type=int, default=0)
    source.add_argument("--video", type=Path, help="Replay a video for a pipeline smoke test")
    parser.add_argument("--backend", choices=["mediapipe", "onnx"], default="mediapipe")
    parser.add_argument("--log", type=Path, help="New JSONL file (never overwrites)")
    parser.add_argument("--headless", action="store_true", help="Replay a video without display/audio")
    args = parser.parse_args()
    if args.headless and not args.video:
        parser.error("--headless requires --video")
    capture = cv2.VideoCapture(str(args.video) if args.video else args.camera)
    detector = DriverCamera(backend=args.backend)
    try:
        if not capture.isOpened():
            raise RuntimeError("Khong mo duoc nguon hinh. Kiem tra webcam hoac duong dan video.")
        path = log_path(args)
        path.parent.mkdir(parents=True, exist_ok=True)
        fps = capture.get(cv2.CAP_PROP_FPS)
        times = recorder_times(args.video)
        if args.video and times is None and fps <= 0:
            raise ValueError("Khong doc duoc FPS cua video.")
        print(f"Event log: {path}", flush=True)
        last_event = "--"
        count = 0
        start = time.monotonic()
        # Each run has its own time origin and file.
        with path.open("x", encoding="utf-8", buffering=1) as out:
            while True:
                ok, frame = capture.read()
                if not ok:
                    if args.video and count:
                        if times is not None and count != len(times):
                            raise ValueError("So khung hinh khong khop voi timestamps.")
                        break
                    raise RuntimeError("Khong doc duoc khung hinh.")
                if times is not None:
                    if count >= len(times):
                        raise ValueError("Video dai hon danh sach timestamps.")
                    t = times[count]
                else:
                    t = count / fps if args.video else time.monotonic() - start
                count += 1
                info, events = detector.process(frame, t)
                for event, event_t in events:
                    last_event = f"{event} {event_t:.1f}s"
                    print(json.dumps(dict(event=event, t=round(event_t, 4))), file=out)
                    if not args.headless and event != "CAN_SEE":
                        alarm()
                if not args.headless:
                    cv2.imshow(WINDOW, overlay(frame, info, last_event))
                    key = cv2.waitKey(1) & 255
                    if key in (ord("q"), ord("Q"), 27) or cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                        break
                    if key in (ord("c"), ord("C")):
                        detector.calibrate()
                        last_event = "--"
        print(f"Frames: {count}")
    finally:
        capture.release()
        detector.close()
        if not args.headless:
            cv2.destroyAllWindows()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, cv2.error) as err:
        raise SystemExit(str(err))

