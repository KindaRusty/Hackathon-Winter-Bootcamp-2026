"""Send this laptop's webcam to the UNO Q (port 8070 in CONTRACTS.md). The AI runs on the board.

USB cable, no Wi-Fi needed:
    adb forward tcp:8070 tcp:8070
    python dataset_tests/laptop_camera.py
Wi-Fi:
    python dataset_tests/laptop_camera.py --host <board-ip>

The board receives with Arduino's Camera("ws://0.0.0.0:8070"), see VisionService in driver_vision.py.
Reconnects by itself when the app on the board restarts. Needs opencv-python and websockets.
"""
import argparse
import sys
import time

import cv2
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect


def open_camera(source, fps):
    live = source.isdigit()
    camera = cv2.VideoCapture(int(source), cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY) if live \
        else cv2.VideoCapture(source)
    if live:
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        camera.set(cv2.CAP_PROP_FPS, 30)
    if not camera.isOpened():
        raise SystemExit("Cannot open the camera. Is another app using it?")
    return camera, live


def fit(frame):
    """640x480 without stretching: the sides or top and bottom are filled with black."""
    h, w = frame.shape[:2]
    scale = min(640 / w, 480 / h)
    frame = cv2.resize(frame, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    h, w = frame.shape[:2]
    top, left = (480 - h) // 2, (640 - w) // 2
    return cv2.copyMakeBorder(frame, top, 480 - h - top, left, 640 - w - left, cv2.BORDER_CONSTANT)


def stream(socket, camera, live, fps):
    """Send frames until the source ends. Every webcam frame is read, so the one we send is recent."""
    next_frame, sent = time.monotonic(), 0
    while True:
        ok, frame = camera.read()
        if not ok:
            return sent
        now = time.monotonic()
        if now < next_frame:
            if live:
                continue
            time.sleep(next_frame - now)
        next_frame = max(next_frame + 1 / fps, now)
        socket.send(cv2.imencode(".jpg", fit(frame), [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes())
        sent += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1", help="board IP; default: USB with adb forward")
    parser.add_argument("--port", type=int, default=8070)
    parser.add_argument("--source", default="0",
                        help="webcam number or video file (default: 0; try 1 with multiple cameras, including virtual ones)")
    parser.add_argument("--fps", type=float, default=15)
    args = parser.parse_args()
    if not 0 < args.fps <= 60:
        parser.error("--fps must be between 0 and 60")
    camera, live = open_camera(args.source, args.fps)
    url = f"ws://{args.host}:{args.port}/?raw=true&client_name=laptop"
    try:
        while True:
            try:
                with connect(url, compression=None, open_timeout=3) as socket:
                    print(f"Connected to {args.host}:{args.port}. Ctrl+C to stop.", flush=True)
                    sent = stream(socket, camera, live, args.fps)
                if live:
                    raise SystemExit("The camera stopped sending images")
                print(f"Sent {sent} frames")
                return
            except (OSError, WebSocketException) as error:
                print(f"No connection ({error}). Is the app running on the board? Trying again...", flush=True)
                time.sleep(1)
    finally:
        camera.release()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped")
