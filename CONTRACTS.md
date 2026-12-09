# DriveGuard Q — Locked Engineering Contracts

> Single source of truth for **Kiên (A + Layout/Throttle)**, **Hùng (C + Light UI/State Tracking)**, **Hưng (Preview/GPS SOS/Hardware)**, and **Thịnh (D + IMU Fusion/HTTPS/Deploy)**.  
> Keep label names, JSON keys, ports, and `Bridge` RPC signatures identical across all modules.

---

## 1. Model & Classifier Class Labels

### A. Vision (`VisionService` via ONNX Runtime, Owner: Kiên)
Uses 4 ONNX models (`detector.onnx`, `face_landmark.onnx`, `eye_state.onnx`, `person.onnx` in `dataset_tests/models/`, packaged as `camera/`), **not** an Edge Impulse `.eim`.

Exact class labels (4):
- `alert` — face visible, eyes open (`confidence = 0` during initial 3 s calibration; displayed on the English UI as **`Focus`**)
- `drowsy` — eyes closed ≥ 1.5 s or sustained downward gaze *(yawning is not detected)*
- `ninja_lead` — person present, eyes unreadable (dark sunglasses, covered face, `low_light: true`, or `confidence: 0` on stream loss → triggers `NINJA_IMU` fallback)
- `no_driver` — no face and no person for 3.0 s (`PARKED` only when IMU also says `idle_parked`)

### B. IMU (`HeuristicImuClassifier` + optional `.eim`, Implemented by Hùng & Thịnh)
> *Repo Status Note:* `python/imu_model.py` runs a gravity-aligned kinematics classifier (`HeuristicImuClassifier` upgraded by Thịnh in `2bb8a28` on top of Hùng's `fe468ec`), while keeping `EdgeImpulseImuClassifier` ready if `DRIVEGUARD_IMU_EIM=/path/model.eim` is set.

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
    "low_light": false,
    "looking_away": false
  },
  "imu": {
    "label": "normal_ride",
    "confidence": 0.91,
    "g_peak": 1.04,
    "post_impact_still": false
  }
}
```
> *Snapshot Metadata (`GET /api/state` & SSE):* `DriveGuardServer` also includes `has_state` (`bool`), `sensor_fields` (`{"vision": [...], "imu": [...]}`), and `countdown_total` (`int`) so the light-theme UI distinguishes live reported fields from startup defaults. Internal state `"ALERT"` is displayed as `"Focus"` on the UI without changing the JSON contract.

---

## 3. `Bridge` RPC Contract & Ports (UNO Q Python MPU ↔ Zephyr MCU, Owner: Hùng; Qwiic/TLS/HTTPS additions: Thịnh)

- **MCU provides (`Bridge.provide_safe`):**
  - `set_led_state(state: str)` — accepted values: `"PARKED"`, `"ALERT"`, `"LOOK_AWAY"`, `"DROWSY"`, `"NINJA_IMU"`, `"CRASH_COUNTDOWN"`, `"SOS"`
  - `set_countdown(seconds: int)` — renders digits + progress bar on the 8×13 LED Matrix during `CRASH_COUNTDOWN`
- **MCU streams (`Bridge.notify`):**
  - `imu_sample(ax, ay, az, gx, gy, gz)` at **50 Hz** — accel in **g**, gyro in **deg/s**, with non-blocking Qwiic (`Wire1`) auto-reconnect on read failures.
- **Ports (`app.yaml` + `deploy_unoq.ps1`):**
  - `8070` — Laptop webcam WebSocket stream into UNO Q (`adb forward tcp:8070 tcp:8070`)
  - `8071` — Sensor inbox, newline-delimited JSON over TCP (`adb forward tcp:8071 tcp:8071`), e.g. `{"type":"vision","label":"drowsy","confidence":0.93,"low_light":false,"ts":0}`
  - `8080` — HTTP DriveGuard Web Dashboard (`/` with 8×13 LED Matrix mirror & live camera preview), Phone Cancel UI (`/phone`), & API (`adb forward tcp:8080 tcp:8080`)
  - `8443` — HTTPS `/phone` browser camera streaming, GPS SOS location sharing & dashboard via self-signed TLS (`driveguard_ui/tls.py`, `adb forward tcp:8443 tcp:8443`), auto-switching with `:8070` via `MultiSourceCamera`

---

## 4. Python & HTTP Integration (`C → D`, Owners: Thịnh, Hùng, Hưng, Kiên)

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
- `GET /api/state` — current state snapshot (`has_state`, `sensor_fields`, `countdown_total`) + recent offline emergency log
- `GET /api/events` — Server-Sent Events (SSE) live stream
- `GET /api/camera/preview.jpg` — latest captured JPEG frame (`MultiSourceCamera.preview_jpeg()`) for the main dashboard preview card
- `POST /api/state` — push `C → D` JSON state (supports optional `"auto_countdown": true`)
- `POST /api/cancel` — cancel active `CRASH_COUNTDOWN` (`{"reason": "phone_button"}`)
- `POST /api/frame` — receive uploaded JPEG frames (`X-Camera-Source: phone|laptop-browser`) from `/phone` or dashboard browser camera
- `POST /api/sos/location` — opt-in phone GPS update (`session`, `latitude`, `longitude`, `accuracy`, `timestamp`, or `clear: true`) with single-session lock and TTL expiry for Telegram SOS/test messages
- `POST /api/sos/test` — send test alert (bypasses Telegram cooldown) + verify offline log
- `POST /api/logs/clear` — clear recorded camera events and offline emergency log entries

> **Countdown rule:** while the state is `CRASH_COUNTDOWN` or `SOS`, do not push `ALERT`, `DROWSY`, `NINJA_IMU` or `PARKED` from camera or IMU updates. `update_state()` treats them as the end of the countdown, so the SOS would never be sent.

---

## 5. Camera Details (`A → C`, Owners: Kiên + Thịnh + Hưng)

- **Camera paths:** Laptop webcam over USB (`adb forward tcp:8070 tcp:8070`, `dataset_tests/laptop_camera.py`), main dashboard auto-starting browser camera (`laptop-browser` → `POST /api/frame`), **or** HTTPS `/phone` browser camera (`:8443`), managed by `MultiSourceCamera` (phone/browser frames override laptop automatically while active). Note: opening `/` auto-starts the browser camera unless stopped via **"Stop browser camera"** (or `window.__DG_NO_AUTOCAM = true` in tests).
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
DRIVEGUARD_TELEGRAM_ENABLED=1
DRIVEGUARD_TELEGRAM_COOLDOWN_S=60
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
