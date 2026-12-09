"""Webcam -> DriverVision -> Thinh's dashboard, all on this laptop. No UNO Q and no IMU.

    python dataset_tests/demo_dashboard.py        # then open http://localhost:8080
    python dataset_tests/demo_dashboard.py --video clip.avi

Shows Act 1 (eyes closed) and the first half of Act 2 (switch to Ninja Lead). Hung's state machine replaces this file.
Keys in the camera window: C = new driver (look ahead for 3 seconds), Q = quit.
"""
import argparse
import sys
import time
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from driver_vision import DriverVision
from driveguard_ui import DriveGuardServer

STATES = {"alert": ("ALERT", "CAR"), "drowsy": ("DROWSY", "CAR"), "ninja_lead": ("NINJA_IMU", "NINJA_IMU"),
          "no_driver": ("PARKED", "CAR")}  # Without an IMU there is nothing else to tell parked from a missed rider


class Dashboard:
    def __init__(self, server):
        self.server, self._key, self._sent = server, None, 0.0

    def show(self, message, info=None):
        """Send a new label/distraction state at once, and the numbers once a second."""
        now = time.monotonic()
        # Any ordinary state cancels a running countdown, so the camera stays quiet after a crash
        if self.server.state["state"] in ("CRASH_COUNTDOWN", "SOS"):
            self._key = None
            return
        info = info or {}
        looking_away = bool(info.get("looking_away", False))
        calibrating = not bool(info.get("ready", True))
        key = (message["label"], looking_away, calibrating)
        if key != self._key or now - self._sent >= 1:
            state, mode = STATES[message["label"]]
            vision_payload = {key: message[key] for key in ("label", "confidence", "low_light")}
            vision_payload["looking_away"] = looking_away
            vision_payload["calibrating"] = calibrating
            self.server.update_state({"state": state, "mode": mode, "vision": vision_payload})
            self._key, self._sent = key, now


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--camera", type=int, default=0)
    parser.add_argument("--video", help="play a recording instead of the webcam")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--no-window", action="store_true")
    args = parser.parse_args()
    capture = cv2.VideoCapture(args.video) if args.video else \
        cv2.VideoCapture(args.camera, cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY)
    if not capture.isOpened():
        raise SystemExit("Cannot open the camera. Is another app using it?")
    pause = 1 / (capture.get(cv2.CAP_PROP_FPS) or 30) if args.video else 0
    server = DriveGuardServer(port=args.port)
    server.start(background=True)
    print(f"Dashboard: http://localhost:{server.actual_port}", flush=True)
    vision, dashboard, last = DriverVision(), Dashboard(server), None
    try:
        while True:
            started = time.monotonic()
            ok, frame = capture.read()
            if not ok:
                break
            message, events = vision.process(frame, started)
            dashboard.show(message, vision.info)
            for name, _ in events:
                print(f"  event {name}", flush=True)
            if message["label"] != last:
                last = message["label"]
                print(message, flush=True)
            if not args.no_window:
                view = cv2.flip(frame, 1)
                ready = "" if vision.info["ready"] or last != "alert" else "  look ahead for 3 s"
                cv2.putText(view, f"{last} {message['confidence']:.2f}{ready}", (10, 30), cv2.FONT_HERSHEY_SIMPLEX, .8, (0, 255, 255), 2)
                cv2.imshow("DriveGuard Q camera", view)
                key = cv2.waitKey(1) & 255
                if key in (27, ord("q")):
                    break
                if key == ord("c"):
                    vision.calibrate()
            time.sleep(max(0, pause - (time.monotonic() - started)))
    except KeyboardInterrupt:
        pass
    finally:
        capture.release()
        vision.close()
        server.stop()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
