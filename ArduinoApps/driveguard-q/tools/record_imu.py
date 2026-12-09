"""Record a labeled Modulino trial from a running UNO Q via the forwarded sensor port."""

import argparse
import csv
import json
import math
from pathlib import Path
import socket


SEGMENTS = (
    ("idle", "Keep the Modulino steady and upright."),
    ("nod", "Repeat the head-nod motion, then bring the Modulino upright."),
    ("bump_moving", "Simulate a bump on the bench and keep moving."),
    ("impact_still", "Simulate a bump on the bench, then keep the Modulino on its side."),
)


def record(host, port, path, seconds):
    with socket.create_connection((host, port), timeout=7) as conn, conn.makefile("rb") as stream:
        conn.sendall(b'{"type":"subscribe_imu"}\n')
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", newline="", encoding="utf-8") as output:
            writer = csv.writer(output)
            writer.writerow(("time_s", "ax", "ay", "az", "gx", "gy", "gz", "label"))
            start = last = None
            current = -1
            count = 0
            for line in stream:
                message = json.loads(line)
                if "error" in message:
                    raise ValueError(message["error"])
                timestamp = float(message["time_s"])
                if start is None:
                    start = timestamp
                elapsed = timestamp - start
                segment = int(elapsed / seconds)
                if segment > current + 1:
                    raise ValueError("IMU stream skipped a recording segment")
                if segment >= len(SEGMENTS):
                    break
                if segment != current:
                    current = segment
                    print(f"{SEGMENTS[current][0]}: {SEGMENTS[current][1]}", flush=True)
                writer.writerow((f"{elapsed:.6f}", *message["v"], SEGMENTS[current][0]))
                last = elapsed
                count += 1
            else:
                raise OSError(f"IMU stream ended early after {count} samples")
    if current != len(SEGMENTS) - 1 or last is None or last <= 0:
        raise ValueError(f"missing one or more segments in {path}")
    print(f"Saved {count} samples to {path}. Measured Bridge delivery rate: {(count - 1) / last:.2f} Hz.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new CSV file")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8071)
    parser.add_argument("--seconds", type=float, default=10, help="seconds per segment")
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or args.seconds < 6:
        parser.error("--seconds must be at least 6 to fit each trial")
    print(f"Recording {len(SEGMENTS)} segments of {args.seconds:g}s each.", flush=True)
    try:
        record(args.host, args.port, args.output, args.seconds)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"IMU capture failed: {exc}\n")


if __name__ == "__main__":
    main()
