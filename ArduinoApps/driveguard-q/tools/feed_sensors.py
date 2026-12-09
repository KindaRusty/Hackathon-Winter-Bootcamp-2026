"""Mock sensor feeder: streams fake Vision + raw IMU into DriveGuard Q's sensor inbox (:8071).

Lets Hùng/Thịnh rehearse the full fusion -> dashboard -> LED -> SOS chain without the board,
the webcam model, or the IMU model.

    python ArduinoApps/driveguard-q/tools/feed_sensors.py demo
    python ArduinoApps/driveguard-q/tools/feed_sensors.py crash --host 127.0.0.1 --port 8071
Scenarios: car_drowsy, ninja_nod, pothole, crash, demo (all in stage order)
"""

from __future__ import annotations

import argparse
import json
import math
import random
import socket
import time
from typing import Callable

RATE_HZ = 50
VISION_EVERY = 5  # vision frame every 5 IMU samples (10 fps)

ImuFn = Callable[[float], list[float]]


def calm(t: float) -> list[float]:
    n = lambda s: random.gauss(0, s)  # noqa: E731
    return [n(0.04), n(0.04), 1.0 + n(0.05), n(4), n(4), n(4)]


def nod(t: float) -> list[float]:
    s = calm(t)
    phase = t % 1.5
    if 0.2 <= phase < 0.75:  # ~30 deg forward head drop + recovery jerk
        angle = 0.55 * math.sin((phase - 0.2) / 0.55 * math.pi)
        s[0] += math.sin(angle)
        s[2] = math.cos(angle) + (s[2] - 1.0)
        s[3] += 140 * math.sin((phase - 0.2) / 0.55 * 2 * math.pi)
    return s


def bump_then_moving(t: float) -> list[float]:
    if 0.5 <= t < 0.56:
        return [0.4, 0.3, 3.6, 40, 30, 10]
    s = calm(t)
    s[2] += 0.35 * math.sin(t * 25)
    s[3] += 40 * math.sin(t * 9)
    return s


def bump_then_upright_stop(t: float) -> list[float]:
    if t < 0.5:
        return calm(t)
    if t < 0.56:
        return [0.4, 0.3, 3.6, 40, 30, 10]
    return calm(t)


def crash_then_still(t: float) -> list[float]:
    if t < 0.5:
        return calm(t)
    if t < 0.56:
        return [2.8, 1.5, 3.9, 250, 180, 90]
    n = lambda s: random.gauss(0, s)  # noqa: E731
    return [1.0 + n(0.01), n(0.01), n(0.01), n(1), n(1), n(1)]  # lying on its side, motionless


SCENARIOS: dict[str, list[tuple[float, str | None, ImuFn]]] = {
    "car_drowsy": [(2.5, "alert", calm), (3.5, "drowsy", calm), (3.0, "alert", calm)],
    "ninja_nod": [(2.0, "ninja_lead", calm), (4.5, "ninja_lead", nod), (3.5, "ninja_lead", calm)],
    "pothole": [(1.5, "ninja_lead", calm), (5.5, "ninja_lead", bump_then_moving)],
    "pothole_stop": [(1.5, "ninja_lead", calm), (4.0, "ninja_lead", bump_then_upright_stop)],
    "crash": [(1.0, "alert", calm), (4.0, "alert", crash_then_still), (11.0, "alert", crash_then_still)],
}
SCENARIOS["demo"] = (
    SCENARIOS["car_drowsy"] + SCENARIOS["ninja_nod"] + SCENARIOS["pothole"] + SCENARIOS["crash"]
)


def run(name: str, host: str, port: int) -> None:
    with socket.create_connection((host, port), timeout=5) as sock:
        print(f"Feeding '{name}' into {host}:{port}")
        i = 0
        for duration, vision_label, imu_fn in SCENARIOS[name]:
            print(f"  segment {duration:.1f}s  vision={vision_label}  imu={imu_fn.__name__}")
            start = time.monotonic()
            while (t := time.monotonic() - start) < duration:
                lines = [{"type": "imu_sample", "v": [round(x, 4) for x in imu_fn(t)]}]
                if vision_label and i % VISION_EVERY == 0:
                    lines.append({"type": "vision", "label": vision_label,
                                  "confidence": round(random.uniform(0.85, 0.97), 3),
                                  "low_light": False, "ts": int(time.time())})
                sock.sendall("".join(json.dumps(m) + "\n" for m in lines).encode())
                i += 1
                time.sleep(1 / RATE_HZ)
    print("Done.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenario", choices=sorted(SCENARIOS))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8071)
    args = parser.parse_args()
    run(args.scenario, args.host, args.port)
