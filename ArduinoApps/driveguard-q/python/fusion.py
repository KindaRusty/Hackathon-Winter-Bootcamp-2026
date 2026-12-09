"""DriveGuard Q fusion state machine + deterministic 2-stage crash detector.

Pure Python (no hardware imports) so it runs and is unit-tested on a laptop.
Owner: Hùng (C).

Inputs
  on_vision(payload)        A -> C  {"label","confidence","low_light","ts"}
  on_imu_result(payload)    B -> C  {"label","confidence","g_peak","ts"}
  on_imu_sample(ax..gz)     raw Modulino stream (g, deg/s) for the crash detector
Outputs
  tick()        -> C -> D snapshot dict (state / mode / vision / imu)
  pop_events()  -> [("crash", info) | ("pothole", info) | ("helmet_tap", info)]
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
import os
import threading
import time
from typing import Any, Callable

VISION_LABELS = frozenset({"alert", "drowsy", "ninja_lead", "no_driver"})
IMU_LABELS = frozenset({"idle_parked", "normal_ride", "drowsy_nod", "crash_impact", "helmet_tap"})


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


@dataclass
class FusionConfig:
    # Vision — Kiên's driver_vision.py already applies its own timers (1.5 s eye closure,
    # 1 s covered-eyes window, 3 s no_driver), so fusion only adds a light debounce on top.
    # `confidence` there = share of frames in the last 1 s agreeing with the label.
    vision_min_conf: float = 0.50
    vision_stale_s: float = 3.0       # no messages for this long -> IMU fallback
    ninja_enter_s: float = 0.3        # ninja_lead -> NINJA_IMU
    ninja_exit_s: float = 1.5         # sustained visible face -> back to CAR
    drowsy_enter_s: float = 0.0       # camera already waited 1.5 s of closed eyes
    drowsy_hold_s: float = 2.0        # keep alarm on at least this long
    no_driver_s: float = 0.5          # camera already waited 3 s; PARKED also needs IMU idle_parked
    # IMU nod (NINJA mode)
    nod_min_conf: float = 0.70
    nod_hits: int = 2                 # consecutive-ish windows to confirm a nod
    nod_window_s: float = 1.2
    nod_hold_s: float = 3.0
    # 2-stage crash
    impact_g: float = 2.8             # stage 1: |a| spike threshold (g)
    severe_impact_g: float = 6.5      # extreme frontal collision confirms even if upright
    crash_label_min_conf: float = 0.80
    settle_s: float = 0.3             # ignore ringing right after impact
    still_required_s: float = 2.0     # stage 2: continuous stillness needed
    verify_timeout_s: float = 4.0     # give up (pothole) after settle + this
    max_sample_gap_s: float = 0.25    # missing IMU data cannot count as stillness
    still_accel_tol_g: float = 0.15   # | |a| - 1g | below this = still
    still_gyro_dps: float = 25.0
    require_tilt: bool = True         # require post-impact tilt so pothole + stop != SOS
    tilt_deg: float = 45.0
    upright_stop_reject_s: float = 1.5
    post_reject_cooldown_s: float = 2.0
    countdown_s: int = 10

    @classmethod
    def from_env(cls) -> "FusionConfig":
        cfg = cls()
        cfg.impact_g = _env_float("DRIVEGUARD_IMPACT_G", cfg.impact_g)
        cfg.severe_impact_g = _env_float("DRIVEGUARD_SEVERE_IMPACT_G", cfg.severe_impact_g)
        cfg.still_required_s = _env_float("DRIVEGUARD_STILL_S", cfg.still_required_s)
        cfg.upright_stop_reject_s = _env_float("DRIVEGUARD_UPRIGHT_STOP_S", cfg.upright_stop_reject_s)
        cfg.tilt_deg = _env_float("DRIVEGUARD_TILT_DEG", cfg.tilt_deg)
        cfg.drowsy_enter_s = _env_float("DRIVEGUARD_DROWSY_S", cfg.drowsy_enter_s)
        cfg.countdown_s = int(_env_float("DRIVEGUARD_COUNTDOWN_S", cfg.countdown_s))
        cfg.require_tilt = os.environ.get("DRIVEGUARD_REQUIRE_TILT", "1") == "1"
        return cfg


class CrashDetector:
    """Stage 1: high-G spike (raw |a| or model label). Stage 2: sustained post-impact tilt + stillness.

    A pothole spikes and either keeps moving or stops upright -> rejected.
    A real crash spikes, tips over (or has >= severe_impact_g), and stays down -> confirmed.
    """

    def __init__(self, cfg: FusionConfig) -> None:
        self.cfg = cfg
        self._gravity: tuple[float, float, float] | None = None
        self._gravity_hist: deque[tuple[float, tuple[float, float, float]]] = deque()
        self._cooldown_until: float = -1e9
        self.reset()

    def reset(self) -> None:
        self.phase = "IDLE"
        self.impact_ts: float | None = None
        self.g_peak = 0.0
        self.still_since: float | None = None
        self.upright_still_since: float | None = None
        self._last_sample_ts: float | None = None
        self.pre_gravity: tuple[float, float, float] | None = None
        self.tilt_deg = 0.0

    @property
    def verifying(self) -> bool:
        return self.phase == "VERIFYING"

    def trigger(self, ts: float, g_peak: float) -> None:
        """Stage 1 from the Edge Impulse `crash_impact` label."""
        if self.phase == "IDLE":
            if ts < self._cooldown_until:
                return
            self._start(ts, g_peak)
        else:
            self.g_peak = max(self.g_peak, g_peak)

    def _start(self, ts: float, g_peak: float) -> None:
        self.phase = "VERIFYING"
        self.impact_ts = ts
        self.g_peak = g_peak
        self.still_since = None
        self.upright_still_since = None
        pre = None
        for sample_ts, vec in self._gravity_hist:
            if ts - 1.2 <= sample_ts <= ts - 0.35:
                pre = vec
                break
        self.pre_gravity = pre or self._gravity

    def _tilt_from(self, baseline: tuple[float, float, float] | None,
                   ax: float, ay: float, az: float) -> float:
        if baseline is None:
            return 0.0
        bx, by, bz = baseline
        nb = math.sqrt(bx * bx + by * by + bz * bz)
        na = math.sqrt(ax * ax + ay * ay + az * az)
        if nb < 1e-6 or na < 1e-6:
            return 0.0
        cos = max(-1.0, min(1.0, (ax * bx + ay * by + az * bz) / (na * nb)))
        return math.degrees(math.acos(cos))

    def _tilt_from_baseline(self, ax: float, ay: float, az: float) -> float:
        return self._tilt_from(self.pre_gravity, ax, ay, az)

    def current_tilt_deg(self, ax: float, ay: float, az: float) -> float:
        """Angle (degrees) between current gravity vector and pre-impact/calm baseline."""
        return self._tilt_from(self.pre_gravity or self._gravity, ax, ay, az)

    def update(self, ts: float, ax: float, ay: float, az: float,
               gx: float, gy: float, gz: float) -> dict[str, Any] | None:
        """Feed one sample. Returns {"result": "confirmed"|"rejected", ...} when a verdict is reached."""
        cfg = self.cfg
        mag = math.sqrt(ax * ax + ay * ay + az * az)
        gyro = math.sqrt(gx * gx + gy * gy + gz * gz)

        if self.phase == "IDLE":
            if mag >= cfg.impact_g and ts >= self._cooldown_until:
                self._start(ts, mag)
                return None
            if abs(mag - 1.0) < 0.3:  # track gravity direction only while calm
                if self._gravity is None:
                    self._gravity = (ax, ay, az)
                else:
                    a = 0.05
                    gx0, gy0, gz0 = self._gravity
                    self._gravity = (gx0 + a * (ax - gx0), gy0 + a * (ay - gy0), gz0 + a * (az - gz0))
                self._gravity_hist.append((ts, (ax, ay, az)))
                while self._gravity_hist and ts - self._gravity_hist[0][0] > 1.2:
                    self._gravity_hist.popleft()
            return None

        assert self.impact_ts is not None
        elapsed = ts - self.impact_ts
        self.g_peak = max(self.g_peak, mag) if elapsed < cfg.settle_s else self.g_peak
        if elapsed < cfg.settle_s:
            return None
        if elapsed > cfg.settle_s + cfg.verify_timeout_s:
            self.tilt_deg = self._tilt_from_baseline(ax, ay, az)
            self._cooldown_until = ts + cfg.post_reject_cooldown_s
            verdict = self._verdict("rejected", ts, reason="kept_moving")
            self.reset()
            return verdict

        if self._last_sample_ts is not None and ts - self._last_sample_ts > cfg.max_sample_gap_s:
            self.still_since = None
            self.upright_still_since = None
        self._last_sample_ts = ts

        cur_tilt = self._tilt_from_baseline(ax, ay, az)
        still = abs(mag - 1.0) <= cfg.still_accel_tol_g and gyro <= cfg.still_gyro_dps
        tilted = (
            (not cfg.require_tilt)
            or (self.g_peak >= cfg.severe_impact_g)
            or (self.pre_gravity is None)
            or (cur_tilt >= cfg.tilt_deg)
        )
        if still and tilted:
            self.upright_still_since = None
            if self.still_since is None:
                self.still_since = ts
            if ts - self.still_since >= cfg.still_required_s:
                self.tilt_deg = cur_tilt
                verdict = self._verdict("confirmed", ts, reason="impact_tilt_still")
                self.reset()
                return verdict
        elif still and not tilted:
            self.still_since = None
            if self.upright_still_since is None:
                self.upright_still_since = ts
            if ts - self.upright_still_since >= cfg.upright_stop_reject_s:
                self.tilt_deg = cur_tilt
                self._cooldown_until = ts + cfg.post_reject_cooldown_s
                verdict = self._verdict("rejected", ts, reason="upright_stop")
                self.reset()
                return verdict
        else:
            self.still_since = None
            self.upright_still_since = None

        if elapsed >= cfg.settle_s + cfg.verify_timeout_s:
            self.tilt_deg = cur_tilt
            self._cooldown_until = ts + cfg.post_reject_cooldown_s
            verdict = self._verdict("rejected", ts, reason="kept_moving")
            self.reset()
            return verdict
        return None

    def _verdict(self, result: str, ts: float, reason: str = "") -> dict[str, Any]:
        return {
            "result": result,
            "reason": reason,
            "g_peak": round(self.g_peak, 2),
            "tilt_deg": round(self.tilt_deg, 1),
            "impact_ts": self.impact_ts,
            "ts": ts,
        }


class FusionEngine:
    """Occlusion-aware fusion: Vision drives CAR mode, IMU takes over in NINJA_IMU mode."""

    def __init__(self, cfg: FusionConfig | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.cfg = cfg or FusionConfig()
        self.clock = clock
        self.lock = threading.RLock()
        self.crash = CrashDetector(self.cfg)

        self.mode = "NINJA_IMU"   # until the camera confirms a visible face
        self.state = "NINJA_IMU"
        self.latched = False      # True while CRASH_COUNTDOWN / SOS is owned by the UI server

        self.vision: dict[str, Any] = {"label": "no_driver", "confidence": 0.0, "low_light": False}
        self.vision_ts: float | None = None
        self._v_label: str | None = None      # debounced stable label
        self._v_since = 0.0
        self._v_candidate: str | None = None
        self._v_candidate_count = 0

        self.imu: dict[str, Any] = {
            "label": "normal_ride",
            "confidence": 0.0,
            "g_peak": 1.0,
            "post_impact_still": False,
            "connected": False,
            "sample_hz": 0,
            "g_live": 1.0,
            "gyro_dps": 0.0,
            "tilt_deg": 0.0,
            "verifying_crash": False,
        }
        self.imu_sample_ts: float | None = None
        self._imu_sample_times: deque[float] = deque()
        self._nod_hits: deque[float] = deque()
        self._recent_mag: deque[tuple[float, float]] = deque()
        self._drowsy_until = 0.0
        self._events: list[tuple[str, dict[str, Any]]] = []

    # ------------------------------------------------------------------ inputs
    def on_vision(self, payload: dict[str, Any]) -> None:
        label = payload.get("label")
        if label not in VISION_LABELS:
            return
        conf = float(payload.get("confidence", 0.0))
        now = self.clock()
        with self.lock:
            self.vision = {"label": label, "confidence": round(conf, 3),
                           "low_light": bool(payload.get("low_light", False))}
            self.vision_ts = now
            if label == "ninja_lead" and conf <= 0.0:
                # Camera lost (VisionService sends this once a second): fall back to IMU at once.
                if self._v_label != "ninja_lead":
                    self._v_label, self._v_since = "ninja_lead", now - self.cfg.ninja_enter_s - 1.0
                self._v_candidate, self._v_candidate_count = None, 0
                return
            # ninja_lead is the safe direction (IMU takes over), so it is never filtered by confidence.
            if conf < self.cfg.vision_min_conf and label != "ninja_lead":
                return
            # Debounce: a new label must appear in 2 consecutive confident frames.
            if label == self._v_label:
                self._v_candidate, self._v_candidate_count = None, 0
                return
            if label == self._v_candidate:
                self._v_candidate_count += 1
            else:
                self._v_candidate, self._v_candidate_count = label, 1
            if self._v_candidate_count >= 2 or self._v_label is None:
                self._v_label, self._v_since = label, now
                self._v_candidate, self._v_candidate_count = None, 0

    def on_imu_result(self, payload: dict[str, Any]) -> None:
        label = payload.get("label")
        if label not in IMU_LABELS:
            return
        conf = float(payload.get("confidence", 0.0))
        g_peak = float(payload.get("g_peak", self.imu.get("g_peak", 1.0)))
        now = self.clock()
        with self.lock:
            self.imu.update({"label": label, "confidence": round(conf, 3)})
            if label == "drowsy_nod" and conf >= self.cfg.nod_min_conf:
                self._nod_hits.append(now)
            elif label == "crash_impact" and conf >= self.cfg.crash_label_min_conf and not self.latched and self.state != "PARKED":
                self.crash.trigger(now, g_peak)
            elif label == "helmet_tap" and conf >= self.cfg.nod_min_conf:
                self._events.append(("helmet_tap", {"confidence": conf}))

    def on_imu_sample(self, ax: float, ay: float, az: float,
                      gx: float, gy: float, gz: float, ts: float | None = None) -> None:
        now = self.clock() if ts is None else ts
        with self.lock:
            mag = math.sqrt(ax * ax + ay * ay + az * az)
            gyro = math.sqrt(gx * gx + gy * gy + gz * gz)
            self.imu_sample_ts = now
            self._imu_sample_times.append(now)
            while self._imu_sample_times and now - self._imu_sample_times[0] > 1.0:
                self._imu_sample_times.popleft()

            self._recent_mag.append((now, mag))
            while self._recent_mag and now - self._recent_mag[0][0] > 1.0:
                self._recent_mag.popleft()
            self.imu.update({
                "connected": True,
                "sample_hz": len(self._imu_sample_times),
                "g_live": round(mag, 2),
                "gyro_dps": round(gyro, 1),
                "tilt_deg": round(self.crash.current_tilt_deg(ax, ay, az), 1),
                "g_peak": round(max(m for _, m in self._recent_mag), 2),
            })

            if self.latched:
                return
            if self.state == "PARKED":
                self.imu["verifying_crash"] = False
                self.imu["post_impact_still"] = False
                return
            verdict = self.crash.update(now, ax, ay, az, gx, gy, gz)
            self.imu["verifying_crash"] = bool(self.crash.verifying)
            self.imu["post_impact_still"] = bool(self.crash.verifying and self.crash.still_since is not None)
            if verdict is None:
                return
            if verdict["result"] == "confirmed":
                self.latched = True
                self.state = "CRASH_COUNTDOWN"
                self.imu.update({"label": "crash_impact", "g_peak": verdict["g_peak"],
                                 "post_impact_still": True, "verifying_crash": False})
                self._events.append(("crash", verdict))
            else:
                self._events.append(("pothole", verdict))

    # ------------------------------------------------------------------ control
    def latch(self) -> None:
        """Called when the UI server enters CRASH_COUNTDOWN / SOS on its own (e.g. mock button)."""
        with self.lock:
            self.latched = True
            self.crash.reset()

    def clear_latch(self) -> None:
        """Called after the driver cancels (phone button / helmet tap)."""
        with self.lock:
            self.latched = False
            self.crash.reset()
            self._nod_hits.clear()
            self._drowsy_until = 0.0
            self.imu["post_impact_still"] = False
            self.imu["verifying_crash"] = False
            self.state = "ALERT" if self.mode == "CAR" else "NINJA_IMU"

    def pop_events(self) -> list[tuple[str, dict[str, Any]]]:
        with self.lock:
            events, self._events = self._events, []
            return events

    # ------------------------------------------------------------------ state machine
    def _held(self, label: str, seconds: float, now: float, fresh: bool) -> bool:
        return fresh and self._v_label == label and now - self._v_since >= seconds

    def tick(self) -> dict[str, Any]:
        cfg = self.cfg
        now = self.clock()
        with self.lock:
            imu_connected = self.imu_sample_ts is not None and (now - self.imu_sample_ts) <= 2.0
            self.imu["connected"] = imu_connected
            if not imu_connected:
                self.imu["sample_hz"] = 0
                self.imu["verifying_crash"] = False

            if self.latched:
                return self.snapshot()

            fresh = self.vision_ts is not None and now - self.vision_ts <= cfg.vision_stale_s

            imu_idle = self.imu.get("label") == "idle_parked"
            no_driver = self._held("no_driver", cfg.no_driver_s, now, fresh)

            # 1. Mode: occlusion-aware switch with hysteresis.
            #    no_driver can be wrong, so unless the IMU agrees it is parked, keep the IMU watching.
            if not fresh:
                self.mode = "NINJA_IMU"
            elif self._held("ninja_lead", cfg.ninja_enter_s, now, fresh) or (no_driver and not imu_idle):
                self.mode = "NINJA_IMU"
            elif self.mode == "NINJA_IMU" and (
                self._held("alert", cfg.ninja_exit_s, now, fresh)
                or self._held("drowsy", cfg.ninja_exit_s, now, fresh)
            ):
                self.mode = "CAR"

            # 2. Parked: camera sees nobody AND the IMU says the vehicle is stationary.
            if no_driver and imu_idle:
                self.state = "PARKED"
                self._drowsy_until = 0.0
                self._nod_hits.clear()
                return self.snapshot()

            # 3. Drowsiness.
            while self._nod_hits and now - self._nod_hits[0] > cfg.nod_window_s:
                self._nod_hits.popleft()
            if self.mode == "CAR":
                self._nod_hits.clear()
                if self._held("drowsy", cfg.drowsy_enter_s, now, fresh):
                    self._drowsy_until = now + cfg.drowsy_hold_s
            elif now < self._drowsy_until:
                self._nod_hits.clear()
            elif len(self._nod_hits) >= cfg.nod_hits:
                self._drowsy_until = now + cfg.nod_hold_s
                self._nod_hits.clear()

            if now < self._drowsy_until:
                self.state = "DROWSY"
            else:
                self.state = "ALERT" if self.mode == "CAR" else "NINJA_IMU"
            return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "state": self.state,
                "mode": self.mode,
                "countdown": self.cfg.countdown_s,
                "vision": dict(self.vision),
                "imu": dict(self.imu),
            }
