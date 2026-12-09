"""IMU windowing + classifier adapters (Edge Impulse .eim or heuristic fallback).

Hưng (B) delivers `driveguard-imu` as an .eim -> set DRIVEGUARD_IMU_EIM=/path/model.eim.
Until then, HeuristicImuClassifier keeps the pipeline alive end-to-end.

Feature order per sample MUST match the Edge Impulse project axes:
    ax, ay, az (g), gx, gy, gz (deg/s)   — exactly what sketch.ino streams.
"""

from __future__ import annotations

from collections import deque
import logging
import math
import os
from pathlib import Path
import time
from typing import Any, Protocol

log = logging.getLogger("driveguard.imu")

Sample = tuple[float, float, float, float, float, float]


class ImuClassifier(Protocol):
    window_samples: int

    def classify(self, window: list[Sample]) -> dict[str, Any]: ...


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _smooth_accel(window: list[Sample], alpha: float = 0.25) -> list[tuple[float, float, float]]:
    """Low-pass filter accel vectors so brief bumps do not fake gravity tilt."""
    smoothed: list[tuple[float, float, float]] = []
    sx, sy, sz = window[0][0], window[0][1], window[0][2]
    for s in window:
        sx += alpha * (s[0] - sx)
        sy += alpha * (s[1] - sy)
        sz += alpha * (s[2] - sz)
        smoothed.append((sx, sy, sz))
    return smoothed


def _count_sign_flips(values: list[float], deadband_dps: float = 25.0) -> int:
    flips = 0
    last_sign = 0
    for val in values:
        if val > deadband_dps:
            sign = 1
        elif val < -deadband_dps:
            sign = -1
        else:
            continue
        if last_sign != 0 and sign != last_sign:
            flips += 1
        last_sign = sign
    return flips


def _dominant_gyro_sign_flips(window: list[Sample], deadband_dps: float = 25.0) -> int:
    """Count +/- direction reversals on the strongest gyro axis (filters rapid head shakes)."""
    if not window:
        return 0
    dom_axis = max((3, 4, 5), key=lambda idx: max(abs(s[idx]) for s in window))
    return _count_sign_flips([s[dom_axis] for s in window], deadband_dps=deadband_dps)


class HeuristicImuClassifier:
    """Rule-based stand-in so integration works before the EI model exists."""

    def __init__(
        self,
        rate_hz: int = 50,
        window_ms: int = 1500,
        impact_g: float = 2.8,
        nod_gyro_dps: float = 60.0,
        nod_tilt_deg: float = 22.0,
        nod_min_ms: int = 200,
    ) -> None:
        self.window_samples = int(rate_hz * window_ms / 1000)
        self.impact_g = impact_g
        self.nod_gyro_dps = nod_gyro_dps
        self.nod_tilt_deg = nod_tilt_deg
        self.nod_min_samples = max(1, int(rate_hz * nod_min_ms / 1000))

    def classify(self, window: list[Sample]) -> dict[str, Any]:
        if not window:
            return {
                "label": "normal_ride",
                "confidence": 0.5,
                "g_peak": 1.0,
                "tilt_deg": 0.0,
                "gyro_peak": 0.0,
                "yaw_peak": 0.0,
                "tilt_gyro_peak": 0.0,
                "ts": int(time.time()),
            }

        mags = [math.sqrt(s[0] ** 2 + s[1] ** 2 + s[2] ** 2) for s in window]
        peak = max(mags)
        mean = sum(mags) / len(mags)
        std = math.sqrt(sum((m - mean) ** 2 for m in mags) / len(mags))
        gyro_peak = max(math.sqrt(s[3] ** 2 + s[4] ** 2 + s[5] ** 2) for s in window)

        smoothed = _smooth_accel(window, alpha=0.25)
        n_base = min(len(window), max(5, len(window) // 5))
        calm_idx = [i for i in range(n_base) if 0.70 <= mags[i] <= 1.35] or list(range(n_base))
        bx = sum(smoothed[i][0] for i in calm_idx) / len(calm_idx)
        by = sum(smoothed[i][1] for i in calm_idx) / len(calm_idx)
        bz = sum(smoothed[i][2] for i in calm_idx) / len(calm_idx)
        nb = math.sqrt(bx * bx + by * by + bz * bz)

        tilt_delta_deg = 0.0
        sustained_tilt_samples = 0
        yaw_peak = 0.0
        tilt_gyro_peak = 0.0
        yaw_energy = 0.0
        tilt_energy = 0.0
        tilt_sign_flips = 0
        raw_sign_flips = _dominant_gyro_sign_flips(window)

        if nb >= 1e-6:
            gx_hat, gy_hat, gz_hat = bx / nb, by / nb, bz / nb
            cur_run = 0
            tilt_vecs: list[tuple[float, float, float]] = []
            peak_tilt_vec = (0.0, 0.0, 0.0)

            for i, s in enumerate(window):
                sx, sy, sz = smoothed[i]
                ns = math.sqrt(sx * sx + sy * sy + sz * sz)
                if ns >= 1e-6:
                    cos = max(-1.0, min(1.0, (sx * gx_hat + sy * gy_hat + sz * gz_hat) / ns))
                    deg = math.degrees(math.acos(cos))
                else:
                    deg = 0.0
                if deg > tilt_delta_deg:
                    tilt_delta_deg = deg
                if deg >= self.nod_tilt_deg and 0.70 <= mags[i] <= 1.35:
                    cur_run += 1
                    if cur_run > sustained_tilt_samples:
                        sustained_tilt_samples = cur_run
                else:
                    cur_run = 0

                omega_yaw = s[3] * gx_hat + s[4] * gy_hat + s[5] * gz_hat
                tx = s[3] - omega_yaw * gx_hat
                ty = s[4] - omega_yaw * gy_hat
                tz = s[5] - omega_yaw * gz_hat
                omega_tilt = math.sqrt(tx * tx + ty * ty + tz * tz)

                tilt_vecs.append((tx, ty, tz))
                yaw_abs = abs(omega_yaw)
                if yaw_abs > yaw_peak:
                    yaw_peak = yaw_abs
                if omega_tilt > tilt_gyro_peak:
                    tilt_gyro_peak = omega_tilt
                    peak_tilt_vec = (tx, ty, tz)
                yaw_energy += omega_yaw * omega_yaw
                tilt_energy += omega_tilt * omega_tilt

            if tilt_gyro_peak > 1e-6:
                ux = peak_tilt_vec[0] / tilt_gyro_peak
                uy = peak_tilt_vec[1] / tilt_gyro_peak
                uz = peak_tilt_vec[2] / tilt_gyro_peak
                proj = [vx * ux + vy * uy + vz * uz for vx, vy, vz in tilt_vecs]
                tilt_sign_flips = _count_sign_flips(proj, deadband_dps=25.0)

        if peak >= self.impact_g:
            label = "crash_impact"
            conf = round(min(0.99, 0.85 + 0.04 * (peak - self.impact_g)), 3)
        elif std < 0.04 and gyro_peak < 12.0:
            label, conf = "idle_parked", 0.92
        elif (
            peak < min(2.2, self.impact_g)
            and tilt_delta_deg >= self.nod_tilt_deg
            and sustained_tilt_samples >= self.nod_min_samples
            and tilt_gyro_peak >= self.nod_gyro_dps
            and tilt_gyro_peak >= 1.25 * yaw_peak
            and tilt_energy >= 1.35 * yaw_energy
            and tilt_sign_flips <= 2
            and raw_sign_flips <= 2
        ):
            label = "drowsy_nod"
            conf = round(
                min(
                    0.94,
                    max(
                        0.78,
                        0.78
                        + 0.002 * max(0.0, tilt_gyro_peak - self.nod_gyro_dps)
                        + 0.003 * max(0.0, tilt_delta_deg - self.nod_tilt_deg),
                    ),
                ),
                3,
            )
        else:
            label, conf = "normal_ride", 0.85

        return {
            "label": label,
            "confidence": conf,
            "g_peak": round(peak, 2),
            "tilt_deg": round(tilt_delta_deg, 1),
            "gyro_peak": round(gyro_peak, 1),
            "yaw_peak": round(yaw_peak, 1),
            "tilt_gyro_peak": round(tilt_gyro_peak, 1),
            "ts": int(time.time()),
        }


class EdgeImpulseImuClassifier:
    """Wraps an Edge Impulse Linux .eim model (pip install edge_impulse_linux)."""

    def __init__(self, model_path: str) -> None:
        from edge_impulse_linux.runner import ImpulseRunner  # imported lazily: board-only dep

        self.runner = ImpulseRunner(model_path)
        info = self.runner.init()
        params = info["model_parameters"]
        axes = int(params.get("axis_count", 6)) or 6
        self.window_samples = int(params["input_features_count"]) // axes
        log.info("Loaded EI IMU model %s (%d samples x %d axes, labels=%s)",
                 info.get("project", {}).get("name", model_path), self.window_samples, axes,
                 params.get("labels"))

    def classify(self, window: list[Sample]) -> dict[str, Any]:
        features = [v for sample in window for v in sample]
        res = self.runner.classify(features)
        scores: dict[str, float] = res["result"]["classification"]
        label = max(scores, key=scores.get)
        peak = max(math.sqrt(s[0] ** 2 + s[1] ** 2 + s[2] ** 2) for s in window)
        return {"label": label, "confidence": round(float(scores[label]), 3),
                "g_peak": round(peak, 2), "ts": int(time.time())}

    def close(self) -> None:
        try:
            self.runner.stop()
        except Exception:
            pass


def load_classifier(impact_g: float = 2.8) -> ImuClassifier:
    path = os.environ.get("DRIVEGUARD_IMU_EIM", "").strip()
    if path:
        model_path = Path(path).expanduser()
        if not model_path.is_absolute():
            model_path = Path(__file__).resolve().parent / model_path
        try:
            return EdgeImpulseImuClassifier(str(model_path))
        except Exception as exc:  # never let a bad model kill the demo
            log.warning("EI IMU model failed to load (%s) — using heuristic fallback", exc)
    return HeuristicImuClassifier(
        impact_g=impact_g,
        nod_gyro_dps=_env_float("DRIVEGUARD_NOD_GYRO_DPS", 60.0),
        nod_tilt_deg=_env_float("DRIVEGUARD_NOD_TILT_DEG", 22.0),
        nod_min_ms=int(_env_float("DRIVEGUARD_NOD_MIN_MS", 200.0)),
    )


class ImuWindow:
    """Sliding window; `ready()` becomes True every `stride` new samples."""

    def __init__(self, window_samples: int, stride_samples: int = 10) -> None:
        self.buf: deque[Sample] = deque(maxlen=window_samples)
        self.stride = max(1, stride_samples)
        self._since_last = 0

    def push(self, sample: Sample) -> None:
        self.buf.append(sample)
        self._since_last += 1

    def ready(self) -> bool:
        return len(self.buf) == self.buf.maxlen and self._since_last >= self.stride

    def take(self) -> list[Sample]:
        self._since_last = 0
        return list(self.buf)
