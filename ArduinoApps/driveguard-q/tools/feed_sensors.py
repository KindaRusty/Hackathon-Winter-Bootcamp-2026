"""Mock sensor feeder & real IMU log replayer for DriveGuard Q.

Streams Vision + raw 6-axis IMU samples into DriveGuard Q's sensor inbox (:8071)
OR runs in-process directly against DriveGuardApp (--in-process) to produce a
verified state-transition log without needing a second terminal.

Examples:
    # 1. Live against running `python ArduinoApps/driveguard-q/python/main.py`:
    python ArduinoApps/driveguard-q/tools/feed_sensors.py ninja_cancel
    python ArduinoApps/driveguard-q/tools/feed_sensors.py demo

    # 2. Single-command verified state-transition log (no second terminal):
    python ArduinoApps/driveguard-q/tools/feed_sensors.py ninja_cancel --in-process --log-out results/e2e_ninja_cancel_log.txt

    # 3. Replay Hưng's (B) real Modulino IMU log (CSV or JSONL):
    python ArduinoApps/driveguard-q/tools/feed_sensors.py replay --file path/to/imu_log.csv --auto-cancel-after 2
    python ArduinoApps/driveguard-q/tools/feed_sensors.py replay --file path/to/imu_log.csv --in-process --auto-cancel-after 2

Scenarios: car_drowsy, ninja_nod, pothole, crash, ninja_cancel, demo, replay
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import random
import socket
from statistics import median
import sys
import tempfile
import time
from typing import Any, Callable
import urllib.request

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


# Segment tuple: (duration_s, vision_label, imu_fn, action)
# action can be None or "cancel" (triggers phone_button cancel at start of segment).
Segment = tuple[float, str | None, ImuFn, str | None]

SCENARIOS: dict[str, list[Segment]] = {
    "car_drowsy": [
        (2.5, "alert", calm, None),
        (3.5, "drowsy", calm, None),
        (3.0, "alert", calm, None),
    ],
    "ninja_nod": [
        (2.0, "ninja_lead", calm, None),
        (4.5, "ninja_lead", nod, None),
        (3.5, "ninja_lead", calm, None),
    ],
    "pothole": [
        (1.5, "ninja_lead", calm, None),
        (5.5, "ninja_lead", bump_then_moving, None),
    ],
    "pothole_stop": [
        (1.5, "ninja_lead", calm, None),
        (4.0, "ninja_lead", bump_then_upright_stop, None),
    ],
    "crash": [
        (1.0, "alert", calm, None),
        (4.0, "alert", crash_then_still, None),
        (11.0, "alert", crash_then_still, None),
    ],
    "ninja_cancel": [
        (2.2, "alert", calm, None),            # CAR / ALERT
        (2.0, "ninja_lead", calm, None),       # -> NINJA_IMU
        (4.5, "ninja_lead", crash_then_still, None),  # impact + 2s still -> CRASH_COUNTDOWN
        (2.0, "ninja_lead", calm, "cancel"),   # phone_button cancel -> back to NINJA_IMU
    ],
}
SCENARIOS["demo"] = (
    SCENARIOS["car_drowsy"] + SCENARIOS["ninja_nod"] + SCENARIOS["pothole"] + SCENARIOS["crash"]
)


# ------------------------------------------------------------------ real IMU log loader
def _pick(row: dict[str, Any], names: tuple[str, ...]) -> Any:
    lower = {k.strip().lower(): v for k, v in row.items() if k is not None}
    for n in names:
        if n in lower and lower[n] not in ("", None):
            return lower[n]
    return None


def load_imu_log(path: Path, default_rate_hz: float = RATE_HZ) -> list[dict[str, Any]]:
    """Load Hưng's real Modulino log (CSV or JSONL) into [{dt, v:[ax..gz], label}].

    Accepts CSV columns:
      time: t | ts | time | time_s | timestamp | timestamp_ms | ms (optional)
      axes: ax, ay, az, gx, gy, gz  (or roll/pitch/yaw aliases for gx/gy/gz)
      label: label | segment | class (optional)
    Or JSONL with {"v": [ax..gz]} or {"ax": ..., "gx": ...}.
    """
    raw_rows: list[dict[str, Any]] = []
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() in {".jsonl", ".ndjson"}:
        for line in text.splitlines():
            line = line.strip()
            if line:
                raw_rows.append(json.loads(line))
    else:
        reader = csv.DictReader(text.splitlines())
        raw_rows = list(reader)

    if not raw_rows:
        raise ValueError(f"No samples found in {path}")

    parsed: list[tuple[float | None, list[float], str | None]] = []
    time_fields: set[str] = set()
    for index, row in enumerate(raw_rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"Sample {index} must be an object")
        if "v" in row and isinstance(row["v"], list) and len(row["v"]) >= 6:
            vec = [float(x) for x in row["v"][:6]]
        else:
            ax = _pick(row, ("ax", "acc_x", "accel_x", "x"))
            ay = _pick(row, ("ay", "acc_y", "accel_y", "y"))
            az = _pick(row, ("az", "acc_z", "accel_z", "z"))
            gx = _pick(row, ("gx", "gyro_x", "roll", "rx"))
            gy = _pick(row, ("gy", "gyro_y", "pitch", "ry"))
            gz = _pick(row, ("gz", "gyro_z", "yaw", "rz"))
            if None in (ax, ay, az, gx, gy, gz):
                raise ValueError(f"Sample {index} is missing one or more IMU axes")
            vec = [float(ax), float(ay), float(az), float(gx), float(gy), float(gz)]

        t_val = None
        for field in ("time_s", "timestamp_ms", "ms", "t", "ts", "time", "timestamp"):
            t_raw = _pick(row, (field,))
            if t_raw is not None:
                t_val = float(t_raw)
                time_fields.add(field)
                break
        if not all(map(math.isfinite, vec)) or (t_val is not None and not math.isfinite(t_val)):
            raise ValueError(f"Sample {index} contains non-finite data")
        lbl = _pick(row, ("label", "segment", "class", "stage"))
        parsed.append((t_val, vec, str(lbl).strip() if lbl is not None else None))

    times = [ts for ts, _, _ in parsed if ts is not None]
    default_dt = 1.0 / default_rate_hz
    if times:
        if len(time_fields) != 1 or len(times) != len(parsed):
            raise ValueError("Use the same time field on every sample")
        diffs = [second - first for first, second in zip(times, times[1:])]
        if any(dt < 0 for dt in diffs):
            raise ValueError("IMU timestamps are out of order")
        field = time_fields.pop()
        positive_diffs = [dt for dt in diffs if dt > 0]
        milliseconds = field in {"timestamp_ms", "ms"} or (
            field != "time_s" and positive_diffs and median(positive_diffs) > 1
        )
        intervals = [dt / 1000 if milliseconds else dt for dt in diffs]
    else:
        intervals = [default_dt] * (len(parsed) - 1)
    return [{"dt": dt, "v": vec, "label": label}
            for dt, (_, vec, label) in zip([0.0, *intervals], parsed)]


def timed_samples(samples):
    deadline = time.monotonic()
    elapsed = 0.0
    for sample in samples:
        elapsed += sample["dt"]
        remaining = deadline + elapsed - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
        yield elapsed, sample


def sample_rate(samples, fallback):
    duration = sum(sample["dt"] for sample in samples)
    return (len(samples) - 1) / duration if duration else fallback


# ------------------------------------------------------------------ live socket mode
def _post_cancel(host: str, ui_port: int, reason: str = "phone_button") -> dict[str, Any] | None:
    url = f"http://{host}:{ui_port}/api/cancel"
    data = json.dumps({"reason": reason}).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print(f"  [warn] POST {url} failed: {exc}")
        return None


def _get_state(host: str, ui_port: int) -> dict[str, Any] | None:
    url = f"http://{host}:{ui_port}/api/state"
    try:
        with urllib.request.urlopen(url, timeout=2.0) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def run_live(name: str, host: str, port: int, ui_port: int, auto_cancel: bool) -> None:
    with socket.create_connection((host, port), timeout=5) as sock:
        print(f"Feeding '{name}' into {host}:{port} (UI http://{host}:{ui_port})")
        i = 0
        for duration, vision_label, imu_fn, action in SCENARIOS[name]:
            print(f"  segment {duration:.1f}s  vision={vision_label}  imu={imu_fn.__name__}  action={action}")
            if action == "cancel" and auto_cancel:
                before = _get_state(host, ui_port)
                if not before or before.get("state") != "CRASH_COUNTDOWN":
                    raise ValueError("Expected CRASH_COUNTDOWN before phone cancel")
                snap = _post_cancel(host, ui_port, reason="phone_button")
                if not snap or snap.get("state") != "NINJA_IMU":
                    raise ValueError("Phone cancel did not restore NINJA_IMU")
                print(f"  -> CANCELLED: state={snap['state']} mode={snap['mode']}")
            start = time.monotonic()
            while (t := time.monotonic() - start) < duration:
                lines: list[dict[str, Any]] = [{"type": "imu_sample", "v": [round(x, 4) for x in imu_fn(t)]}]
                if vision_label and i % VISION_EVERY == 0:
                    lines.append({"type": "vision", "label": vision_label,
                                  "confidence": round(random.uniform(0.85, 0.97), 3),
                                  "low_light": False, "ts": int(time.time())})
                sock.sendall("".join(json.dumps(m) + "\n" for m in lines).encode())
                i += 1
                time.sleep(1 / RATE_HZ)
    print("Done.")


def run_replay_live(
    path: Path,
    host: str,
    port: int,
    ui_port: int,
    vision_label: str,
    rate_hz: float,
    auto_cancel_after: float | None,
) -> None:
    samples = load_imu_log(path, default_rate_hz=rate_hz)
    avg_hz = sample_rate(samples, rate_hz)
    print(f"Replaying {len(samples)} samples from {path} (~{avg_hz:.1f} Hz) -> {host}:{port}")

    countdown_seen_at: float | None = None
    cancelled = False

    with socket.create_connection((host, port), timeout=5) as sock:
        next_vision = 0.0
        for elapsed, sample in timed_samples(samples):
            lines: list[dict[str, Any]] = [{"type": "imu_sample", "v": sample["v"]}]
            if elapsed >= next_vision:
                lines.append({"type": "vision", "label": vision_label,
                              "confidence": 0.94, "low_light": False, "ts": int(time.time())})
                next_vision = elapsed + VISION_EVERY / RATE_HZ
            sock.sendall("".join(json.dumps(m) + "\n" for m in lines).encode())

            if auto_cancel_after is not None and not cancelled and len(lines) == 2:
                snap = _get_state(host, ui_port)
                if snap and snap.get("state") == "CRASH_COUNTDOWN":
                    if countdown_seen_at is None:
                        countdown_seen_at = time.monotonic()
                        print(f"  [t={elapsed:.2f}s] CRASH_COUNTDOWN detected -> cancelling in {auto_cancel_after:.1f}s")
                    if time.monotonic() - countdown_seen_at >= auto_cancel_after:
                        after = _post_cancel(host, ui_port, reason="phone_button")
                        if not after or after.get("state") in {"CRASH_COUNTDOWN", "SOS"}:
                            raise ValueError("Phone cancel failed")
                        cancelled = True
                        print(f"  [t={elapsed:.2f}s] CANCELLED -> state={after.get('state')} mode={after.get('mode')}")
    if auto_cancel_after is not None and not cancelled:
        raise ValueError("Replay ended before a crash countdown was cancelled")
    print("Replay done.")


# ------------------------------------------------------------------ in-process E2E verifier
def run_in_process(
    name: str,
    replay_path: Path | None,
    vision_label: str,
    rate_hz: float,
    auto_cancel: bool,
    auto_cancel_after: float | None,
    log_out: Path | None,
) -> int:
    """Run scenario or real IMU log directly through DriveGuardApp and log every state transition."""
    py_dir = Path(__file__).resolve().parent.parent / "python"
    sys.path.insert(0, str(py_dir))
    import main as dg  # noqa: E402
    from driveguard_ui.notifier import SOSNotifier  # noqa: E402

    app = dg.DriveGuardApp(ui_port=0, inbox_port=0)
    sos_dir = tempfile.TemporaryDirectory()
    app.ui.notifier = SOSNotifier(log_path=Path(sos_dir.name) / "e2e_sos.jsonl", telegram_enabled=False)

    log_lines: list[str] = []
    transitions: list[tuple[str, str]] = []
    t0 = time.monotonic()

    def record(msg: str) -> None:
        line = f"[{time.monotonic() - t0:6.2f}s] {msg}"
        log_lines.append(line)
        print(line)

    orig_on_ui = app._on_ui_state
    last_led: list[str | None] = [None]
    pothole_logged: list[str | None] = [None]

    def spy_ui_state(state: dict[str, Any]) -> None:
        orig_on_ui(state)
        st = str(state.get("state"))
        mode = str(state.get("mode"))
        led = str(state.get("led_state", st))
        pair = (st, mode)
        if not transitions or transitions[-1] != pair:
            transitions.append(pair)
            note = state.get("status_note", "")
            record(f"STATE {st:15s} | mode={mode:9s} | led={led:15s} | {note}")
        elif st == "CRASH_COUNTDOWN" and last_led[0] != f"cd:{state.get('countdown')}":
            last_led[0] = f"cd:{state.get('countdown')}"
            record(f"COUNTDOWN {state.get('countdown')}s")
        # Pothole rejection keeps the same state, so log it explicitly (once per banner).
        note = str(state.get("status_note", ""))
        if state.get("pothole_rejected") and pothole_logged[0] != note:
            pothole_logged[0] = note
            record(f"POTHOLE_REJECTED | {note}")

    app.ui.on_state_change = spy_ui_state

    if replay_path is not None:
        samples = load_imu_log(replay_path, default_rate_hz=rate_hz)
        avg_hz = sample_rate(samples, rate_hz)
        record(f"START replay={replay_path.name} samples={len(samples)} avg_hz={avg_hz:.1f} vision={vision_label}")
        countdown_at: float | None = None
        cancelled = False
        last_seg: str | None = None
        next_vision = 0.0
        for elapsed, sample in timed_samples(samples):
            if sample["label"] and sample["label"] != last_seg:
                last_seg = sample["label"]
                record(f"SEGMENT label={last_seg}")
            app.handle_message({"type": "imu_sample", "v": sample["v"]})
            if elapsed >= next_vision:
                app.handle_message({"type": "vision", "label": vision_label, "confidence": 0.94, "low_light": False})
                next_vision = elapsed + VISION_EVERY / RATE_HZ
            app.step()
            if auto_cancel_after is not None and not cancelled and app.ui.state["state"] == "CRASH_COUNTDOWN":
                if countdown_at is None:
                    countdown_at = time.monotonic()
                if time.monotonic() - countdown_at >= auto_cancel_after:
                    record("ACTION cancel_countdown(reason='phone_button')")
                    app.ui.cancel_countdown("phone_button")
                    app.step()
                    cancelled = True
    else:
        record(f"START scenario={name} (in-process)")
        i = 0
        for duration, v_label, imu_fn, action in SCENARIOS[name]:
            record(f"SEGMENT {duration:.1f}s vision={v_label} imu={imu_fn.__name__} action={action}")
            if action == "cancel" and auto_cancel and app.ui.state["state"] == "CRASH_COUNTDOWN":
                record("ACTION cancel_countdown(reason='phone_button')")
                app.ui.cancel_countdown("phone_button")
                app.step()
            seg_start = time.monotonic()
            while (t := time.monotonic() - seg_start) < duration:
                app.handle_message({"type": "imu_sample", "v": imu_fn(t)})
                if v_label and i % VISION_EVERY == 0:
                    app.handle_message({"type": "vision", "label": v_label, "confidence": 0.93, "low_light": False})
                if i % 2 == 0:
                    app.step()
                i += 1
                time.sleep(1 / RATE_HZ)

    if name in {"crash", "demo", "ninja_cancel"} and (name != "ninja_cancel" or not auto_cancel):
        deadline = time.monotonic() + app.cfg.countdown_s + 1
        while time.monotonic() < deadline:
            if app.ui.state["state"] not in {"CRASH_COUNTDOWN", "SOS"} or app.ui.notifier.log.read_recent():
                break
            time.sleep(0.05)

    sos_records = app.ui.notifier.log.read_recent()
    seq = " -> ".join(f"{st}({m})" for st, m in transitions)
    record(f"SEQUENCE: {seq}")
    record(f"FINAL: state={app.ui.state['state']} mode={app.ui.state['mode']} latched={app.fusion.latched} sos_count={len(sos_records)}")
    passed = True
    if name == "ninja_cancel":
        expected = [("ALERT", "CAR"), ("NINJA_IMU", "NINJA_IMU"), ("CRASH_COUNTDOWN", "NINJA_IMU")]
        expected.append(("NINJA_IMU" if auto_cancel else "SOS", "NINJA_IMU"))
        # The initial IMU fallback is expected while the camera warms up.
        observed = transitions[1:] if transitions[:1] == [("NINJA_IMU", "NINJA_IMU")] else transitions
        passed = observed == expected and len(sos_records) == int(not auto_cancel) and app.fusion.latched == (not auto_cancel)
    elif name in {"crash", "demo"}:
        passed = app.ui.state["state"] == "SOS" and len(sos_records) == 1
    elif name == "pothole":
        passed = pothole_logged[0] is not None and not sos_records and not app.fusion.latched
    elif name == "car_drowsy":
        passed = ("DROWSY", "CAR") in transitions and transitions[-1] == ("ALERT", "CAR")
    elif name == "ninja_nod":
        passed = ("DROWSY", "NINJA_IMU") in transitions and not sos_records
    elif name == "replay" and auto_cancel_after is not None:
        passed = cancelled and not sos_records and not app.fusion.latched
    if name == "replay" and auto_cancel_after is None:
        record("RESULT: replay complete")
    else:
        record("RESULT: PASS" if passed else "RESULT: FAIL — expected transitions or SOS count were not observed")

    if log_out is not None:
        log_out.parent.mkdir(parents=True, exist_ok=True)
        log_out.write_text("\n".join(log_lines) + "\n", encoding="utf-8")
        print(f"Saved state log to {log_out}")
    app.ui.stop()
    sos_dir.cleanup()
    return int(not passed)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenario", choices=sorted([*SCENARIOS, "replay"]))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8071)
    parser.add_argument("--ui-port", type=int, default=8080)
    parser.add_argument("--file", type=Path, default=None, help="CSV/JSONL IMU log for 'replay'")
    parser.add_argument("--vision-label", choices=("alert", "drowsy", "ninja_lead", "no_driver"),
                        default="ninja_lead", help="Vision label sent during 'replay'")
    parser.add_argument("--rate", type=float, default=RATE_HZ, help="Fallback Hz if log has no timestamps")
    parser.add_argument("--no-auto-cancel", action="store_true", help="Do not auto-cancel in ninja_cancel")
    parser.add_argument("--auto-cancel-after", type=float, default=None,
                        help="In 'replay', auto-cancel CRASH_COUNTDOWN after N seconds")
    parser.add_argument("--in-process", action="store_true",
                        help="Run directly against DriveGuardApp without sockets and print state log")
    parser.add_argument("--log-out", type=Path, default=None, help="Save --in-process state log to file")
    args = parser.parse_args()

    if args.scenario == "replay" and args.file is None:
        parser.error("'replay' requires --file <path_to_imu_log.csv|jsonl>")
    if not math.isfinite(args.rate) or args.rate <= 0:
        parser.error("--rate must be finite and positive")
    if args.auto_cancel_after is not None and (not math.isfinite(args.auto_cancel_after) or args.auto_cancel_after < 0):
        parser.error("--auto-cancel-after must be finite and nonnegative")

    if args.in_process:
        raise SystemExit(
            run_in_process(
                name=args.scenario,
                replay_path=args.file if args.scenario == "replay" else None,
                vision_label=args.vision_label,
                rate_hz=args.rate,
                auto_cancel=not args.no_auto_cancel,
                auto_cancel_after=args.auto_cancel_after,
                log_out=args.log_out,
            )
        )

    if args.scenario == "replay":
        run_replay_live(args.file, args.host, args.port, args.ui_port,
                        args.vision_label, args.rate, args.auto_cancel_after)
    else:
        run_live(args.scenario, args.host, args.port, args.ui_port, auto_cancel=not args.no_auto_cancel)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc
