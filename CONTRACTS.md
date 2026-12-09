# DriveGuard Q — Locked Engineering Contracts

> Single source of truth for **Kiên (A)**, **Hùng (C)**, **Thịnh (D + IMU Fusion/Deploy)**, and **Hưng (Original Role B / Hardware Support)**.  
> Keep label names, JSON keys, ports, and `Bridge` RPC signatures identical across all modules.

---

## 1. Model & Classifier Class Labels

### A. Vision (`VisionService` via ONNX Runtime, Owner: Kiên)
Uses 4 ONNX models (`detector.onnx`, `face_landmark.onnx`, `eye_state.onnx`, `person.onnx` in `dataset_tests/models/`, packaged as `camera/`), **not** an Edge Impulse `.eim`.

Exact class labels (4):
- `alert` — face visible, eyes open (`confidence = 0` during initial 3 s calibration)
- `drowsy` — eyes closed ≥ 1.5 s or sustained downward gaze *(yawning is not detected)*
- `ninja_lead` — person present, eyes unreadable (dark sunglasses, covered face, `low_light: true`, or `confidence: 0` on stream loss → triggers `NINJA_IMU` fallback)
- `no_driver` — no face and no person for 3.0 s (`PARKED` only when IMU also says `idle_parked`)

### B. IMU (`HeuristicImuClassifier` + optional `.eim`, Implemented by Hùng & Thịnh; originally Role B: Hưng)
> *Repo Status Note:* No Edge Impulse `.eim` model was committed by Role B (`0` commits). `python/imu_model.py` runs a gravity-aligned kinematics classifier (`HeuristicImuClassifier` upgraded by Thịnh in `2bb8a28` on top of Hùng's `fe468ec`), while keeping `EdgeImpulseImuClassifier` ready if `DRIVEGUARD_IMU_EIM=/path/model.eim` is set.

Exact class labels (4 core + 1 optional):
- `idle_parked` — stationary / engine off
- `normal_ride` — normal riding vibration, turns, pothole bumps, left/right head turns, rapid head shakes (`lắc đầu`), hard braking, `< 200 ms` glances
- `drowsy_nod` — forward/sideways micro-sleep head nod (≥ 22° tilt + ≥ 60 deg/s tilt gyro, ≥ 200 ms sustained, `≤ 2` sign flips)
- `crash_impact` — sharp high-G impact spike (`|a| ≥ 2.8 g` default)
- *(Optional 5th class gated by `DRIVEGUARD_HELMET_TAP_CANCEL=1`: `helmet_tap` for hands-free SOS cancel.)*

---

## 2. Locked JSON Interfaces (`A/B → C → D`)

### `A → C` (Vision Output → Python State Machine)
```json
{
  "label": "alert|drowsy|ninja_lead|no_driver",
  "confidence": 0.92,
  "low_light": false,
  "ts": 1765185600
}
```

### `B → C` (IMU Output → Python State Machine)
```json
{
  "label": "idle_parked|normal_ride|drowsy_nod|crash_impact",
  "confidence": 0.89,
  "g_peak": 1.15,
  "ts": 1765185600
}
```

### `C → D` (System State → Web Dashboard, Phone Cancel UI & SOS Notifier)
```json
{
  "state": "PARKED|ALERT|DROWSY|NINJA_IMU|CRASH_COUNTDOWN|SOS",
  "mode": "CAR|NINJA_IMU",
  "countdown": 10,
  "vision": {
    "label": "alert",
    "confidence": 0.94,
    "low_light": false
  },
  "imu": {
    "label": "normal_ride",
    "confidence": 0.91,
    "g_peak": 1.04,
    "post_impact_still": false
  }
}
```

---

## 3. `Bridge` RPC Contract & Ports (UNO Q Python MPU ↔ Zephyr MCU, Owner: Hùng; Qwiic/TLS/HTTPS additions: Thịnh)

- **MCU provides (`Bridge.provide_safe`):**
  - `set_led_state(state: str)` — accepted values: `"PARKED"`, `"ALERT"`, `"DROWSY"`, `"NINJA_IMU"`, `"CRASH_COUNTDOWN"`, `"SOS"`
  - `set_countdown(seconds: int)` — renders digits + progress bar on the 8×13 LED Matrix during `CRASH_COUNTDOWN`
- **MCU streams (`Bridge.notify`):**
  - `imu_sample(ax, ay, az, gx, gy, gz)` at **50 Hz** — accel in **g**, gyro in **deg/s**, with non-blocking Qwiic (`Wire1`) auto-reconnect on read failures.
- **Ports (`app.yaml` + `deploy_unoq.ps1`):**
  - `8070` — Laptop webcam WebSocket stream into UNO Q (`adb forward tcp:8070 tcp:8070`)
  - `8071` — Sensor inbox, newline-delimited JSON over TCP (`adb forward tcp:8071 tcp:8071`), e.g. `{"type":"vision","label":"drowsy","confidence":0.93,"low_light":false,"ts":0}`
  - `8080` — HTTP DriveGuard Web Dashboard (`/` with 8×13 LED Matrix mirror), Phone Cancel UI (`/phone`), & API (`adb forward tcp:8080 tcp:8080`)
  - `8443` — HTTPS `/phone` browser camera streaming & dashboard via self-signed TLS (`driveguard_ui/tls.py`, `adb forward tcp:8443 tcp:8443`), auto-switching with `:8070` via `MultiSourceCamera`

---

## 4. Python & HTTP Integration (`C → D`, Owner: Thịnh)

`driveguard_ui` uses **Python 3 standard library only** (zero external `pip` dependencies), so it runs directly inside the UNO Q Docker container as well as on laptops.

### Option 1 — Direct Python Integration (used inside `python/main.py`)
```python
from driveguard_ui import DriveGuardServer

def handle_cancel(reason: str) -> None:
    # Reset crash latch and update UNO Q LED Matrix via Bridge
    Bridge.call("set_led_state", server.state["state"])

ui = DriveGuardServer(host="0.0.0.0", port=8080, on_cancel=handle_cancel)
ui.start(background=True)

ui.update_state({
    "state": "NINJA_IMU",
    "mode": "NINJA_IMU",
    "countdown": 10,
    "vision": {"label": "ninja_lead", "confidence": 0.95, "low_light": False},
    "imu": {"label": "normal_ride", "confidence": 0.88, "g_peak": 1.12, "post_impact_still": False},
})

ui.start_crash_countdown(seconds=10, g_peak=4.6, source="imu_2stage")
```

### Option 2 — HTTP/HTTPS JSON Endpoints (`localhost:8080` / `https://localhost:8443`)
- `GET /api/state` — current state snapshot + recent offline emergency log
- `GET /api/events` — Server-Sent Events (SSE) live stream
- `POST /api/state` — push `C → D` JSON state (supports optional `"auto_countdown": true`)
- `POST /api/cancel` — cancel active `CRASH_COUNTDOWN` (`{"reason": "phone_button"}`)
- `POST /api/camera/frame` — receive uploaded JPEG frames from `/phone` browser camera
- `POST /api/sos/test` — send test alert + verify offline log

> **Countdown rule:** while the state is `CRASH_COUNTDOWN` or `SOS`, do not push `ALERT`, `DROWSY`, `NINJA_IMU` or `PARKED` from camera or IMU updates. `update_state()` treats them as the end of the countdown, so the SOS would never be sent.

---

## 5. Camera Details (`A → C`, Owner: Kiên + HTTPS Phone Cam: Thịnh)

- **Camera paths:** Laptop webcam over USB (`adb forward tcp:8070 tcp:8070`, `dataset_tests/laptop_camera.py`) **or** HTTPS `/phone` browser camera (`:8443`), managed by `MultiSourceCamera` (phone frames override laptop automatically while active).
- **Module:** `VisionService` in `dataset_tests/driver_vision.py`, packaged into `camera/` via `dataset_tests/pack_camera.py`. Returns the exact `A → C` JSON in section 2 using ONNX models.
- **`drowsy`** starts after eyes are closed for `1.5 s` (or sustained downward gaze). Yawning is not detected.
- **`ninja_lead`** means "somebody is there, but the eyes cannot be judged": dark sunglasses, covered face, `low_light: true`, or `confidence: 0` (stream lost). In every case: use the IMU.
- **Mask only:** stays `alert` / `drowsy` while the face is still found, otherwise `ninja_lead`.
- **`no_driver`** alone must not stop IMU monitoring. Use `PARKED` only when the IMU also says `idle_parked`.
- **`confidence`** is the share of frames in the last second that agree with the label.

---

## 6. Stage Props & Ownership

| Item | Who |
| :--- | :--- |
| Laptop with webcam, small desk lamp | Kiên |
| Helmet or cap, tape / Velcro, Modulino Movement, Qwiic cable | Hưng / Hùng |
| UNO Q, USB-C data cable, spare cable | Hùng |
| Face mask, dark sunglasses, second phone for `/phone` & Telegram, backup video | Thịnh |

---

## 7. Secrets & Configuration Environment Variables (`.env.example`)
Never commit keys or tokens. Copy `.env.example` to `.env` (gitignored) or export on the runtime host:
```bash
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
DRIVEGUARD_PORT=8080
DRIVEGUARD_HTTPS_PORT=8443
DRIVEGUARD_CAMERA_ONLY=0
DRIVEGUARD_LOCATION=Swinburne-Qualcomm Innovation Lab, Hanoi
# Optional IMU / 2-stage crash tuning:
# DRIVEGUARD_IMPACT_G=2.8
# DRIVEGUARD_SEVERE_IMPACT_G=6.5
# DRIVEGUARD_REQUIRE_TILT=1
# DRIVEGUARD_TILT_DEG=45
# DRIVEGUARD_STILL_S=2.0
# DRIVEGUARD_UPRIGHT_STOP_S=1.5
# DRIVEGUARD_NOD_GYRO_DPS=60
# DRIVEGUARD_NOD_TILT_DEG=22
# DRIVEGUARD_NOD_MIN_MS=200
# DRIVEGUARD_IMU_EIM=
```
