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


class HeuristicImuClassifier:
    """Rule-based stand-in so integration works before the EI model exists."""

    def __init__(self, rate_hz: int = 50, window_ms: int = 1500, impact_g: float = 2.5) -> None:
        self.window_samples = int(rate_hz * window_ms / 1000)
        self.impact_g = impact_g

    def classify(self, window: list[Sample]) -> dict[str, Any]:
        mags = [math.sqrt(s[0] ** 2 + s[1] ** 2 + s[2] ** 2) for s in window]
        peak = max(mags)
        mean = sum(mags) / len(mags)
        std = math.sqrt(sum((m - mean) ** 2 for m in mags) / len(mags))
        pitch_roll_rate = max(max(abs(s[3]), abs(s[4])) for s in window)
        gyro_peak = max(math.sqrt(s[3] ** 2 + s[4] ** 2 + s[5] ** 2) for s in window)

        if peak >= self.impact_g:
            label, conf = "crash_impact", 0.85
        elif std < 0.03 and gyro_peak < 10:
            label, conf = "idle_parked", 0.9
        elif pitch_roll_rate > 120 and peak < 2.0:
            label, conf = "drowsy_nod", 0.75
        else:
            label, conf = "normal_ride", 0.8
        return {"label": label, "confidence": conf, "g_peak": round(peak, 2), "ts": int(time.time())}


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


def load_classifier(impact_g: float = 2.5) -> ImuClassifier:
    path = os.environ.get("DRIVEGUARD_IMU_EIM", "").strip()
    if path:
        model_path = Path(path).expanduser()
        if not model_path.is_absolute():
            model_path = Path(__file__).resolve().parent / model_path
        try:
            return EdgeImpulseImuClassifier(str(model_path))
        except Exception as exc:  # never let a bad model kill the demo
            log.warning("EI IMU model failed to load (%s) — using heuristic fallback", exc)
    return HeuristicImuClassifier(impact_g=impact_g)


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
