# DriveGuard Q — Locked Engineering Contracts

> Single source of truth for **Kiên (A)**, **Hưng (B)**, **Hùng (C)**, and **Thịnh (D)**.  
> Keep label names, JSON keys, ports, and `Bridge` RPC signatures identical across all modules.

---

## 1. Edge Impulse Class Labels

### A. Vision (`driveguard-vision`, Owner: Kiên)
Exact class labels (4):
- `alert` — face visible, eyes open, looking forward
- `drowsy` — eyes closed / heavy blink / yawning
- `ninja_lead` — face mask + dark sunglasses (or covered face → triggers `NINJA_IMU` fallback)
- `no_driver` — empty seat / no rider present

### B. IMU (`driveguard-imu`, Owner: Hưng)
Exact class labels (4–5 max):
- `idle_parked` — stationary / engine off
- `normal_ride` — normal riding vibration, turns, pothole bumps, head shake (`lắc đầu`), helmet adjustment (`gõ mũ`)
- `drowsy_nod` — forward/sideways micro-sleep head nod + recovery jerk
- `crash_impact` — sharp impact spike followed by tilt/stillness

*(Optional 5th class if split by team decision: `helmet_tap` for hands-free SOS cancel.)*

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

## 3. `Bridge` RPC Contract (UNO Q Python MPU ↔ Zephyr MCU, Owner: Hùng)

- **MCU provides (`Bridge.provide`):**
  - `set_led_state(state: str)` — accepted values:
    `"PARKED"`, `"ALERT"`, `"LOOK_AWAY"`, `"DROWSY"`, `"NINJA_IMU"`, `"CRASH_COUNTDOWN"`, `"SOS"`
    *(`LOOK_AWAY` is MCU-only: `main.py` sends it while the dashboard state is `ALERT` and `vision.looking_away` is true; `CRASH_COUNTDOWN`/`SOS` always win.)*
  - `get_imu_sample()` *(or MCU calls `Bridge.call("imu_sample", ...)` to stream 6-axis `ax,ay,az,gx,gy,gz` windows to Python)*.
  - `set_countdown(seconds: int)` — digits shown on the LED Matrix during `CRASH_COUNTDOWN` *(added by Hùng)*.
- **MCU streams (`Bridge.notify`):** `imu_sample(ax, ay, az, gx, gy, gz)` at **50 Hz** — accel in **g**, gyro in **deg/s**, in this exact order.
  **Hưng:** record/train `driveguard-imu` with the same axis order and units, then give Hùng the `.eim` (`DRIVEGUARD_IMU_EIM=/path/model.eim`).
- **Ports:**
  - `8071` — Sensor inbox, newline-delimited JSON over TCP (`adb forward tcp:8071 tcp:8071`). **Kiên:** send one `A → C` JSON per frame with `"type": "vision"` added, e.g. `{"type":"vision","label":"drowsy","confidence":0.93,"low_light":false,"ts":0}`
  - `8070` — Laptop webcam/mic WebSocket stream into UNO Q (`adb forward tcp:8070 tcp:8070`)
  - `8080` — DriveGuard Web Dashboard (`/`), Phone Cancel UI (`/phone`), & API (`adb forward tcp:8080 tcp:8080`)

---

## 4. Python & HTTP Integration for Hùng (`C → D`)

`driveguard_ui` uses **Python 3 standard library only** (zero external `pip` dependencies), so it runs directly inside the UNO Q Docker container as well as on laptops.

### Option 1 — Direct Python Integration (Recommended inside `python/main.py`)
```python
from driveguard_ui import DriveGuardServer

def handle_cancel(reason: str) -> None:
    # Reset crash latch and update UNO Q LED Matrix via Bridge
    Bridge.call("set_led_state", server.state["state"])

ui = DriveGuardServer(host="0.0.0.0", port=8080, on_cancel=handle_cancel)
ui.start(background=True)

# On every fusion loop update:
ui.update_state({
    "state": "NINJA_IMU",
    "mode": "NINJA_IMU",
    "countdown": 10,
    "vision": {"label": "ninja_lead", "confidence": 0.95, "low_light": False},
    "imu": {"label": "normal_ride", "confidence": 0.88, "g_peak": 1.12, "post_impact_still": False},
})

# To let driveguard_ui manage the 10s countdown -> automatic Telegram/Offline SOS:
ui.start_crash_countdown(seconds=10, g_peak=4.6, source="imu_2stage")
```

### Option 2 — HTTP JSON Endpoints (`localhost:8080`)
- `GET /api/state` — current state snapshot + recent offline emergency log
- `GET /api/events` — Server-Sent Events (SSE) live stream
- `POST /api/state` — push `C → D` JSON state (supports optional `"auto_countdown": true`)
- `POST /api/cancel` — cancel active `CRASH_COUNTDOWN` (`{"reason": "phone_button"}`)
- `POST /api/sos/test` — send test alert + verify offline log

> **Countdown rule:** while the state is `CRASH_COUNTDOWN` or `SOS`, do not push `ALERT`, `DROWSY`, `NINJA_IMU` or `PARKED` from camera or IMU updates. `update_state()` treats them as the end of the countdown, so the SOS would never be sent.

---

## 5. Camera Details (`A → C`, Owner: Kiên)

- **Camera path (decided):** laptop webcam over USB, `adb forward tcp:8070 tcp:8070`, sender `dataset_tests/laptop_camera.py`. On the board: `Camera("ws://0.0.0.0:8070")`. A USB webcam later only changes this one line.
- **Module:** `VisionService` in `dataset_tests/driver_vision.py`, delivered as the `camera/` folder of `results/DriveGuard-camera-*.zip`. It returns exactly the JSON in section 2. The models are ONNX files, not an Edge Impulse `.eim`.
- **`drowsy`** starts after the eyes are closed for 1.5 s. Yawning is not detected.
- **`ninja_lead`** means "somebody is there, but the eyes cannot be judged": dark sunglasses, covered face, or too dark (`low_light: true`). `confidence: 0` means that the camera stream was lost. In every case: use the IMU.
- **Mask only:** stays `alert` / `drowsy` while the face is still found, otherwise `ninja_lead`.
- **`no_driver`** alone must not stop IMU monitoring. Use `PARKED` only when the IMU also says `idle_parked`.
- **`confidence`** is the share of frames in the last second that agree with the label.

---

## 6. Who Brings What (proposal, confirm in the group chat)

| Item | Who |
| :--- | :--- |
| Laptop with webcam, small desk lamp | Kiên |
| Helmet or cap, tape / Velcro, Modulino Movement, Qwiic cable | Hưng |
| UNO Q, USB-C data cable, spare cable | Hùng |
| Face mask, dark sunglasses, second phone for Telegram, backup video | Thịnh |

---

## 7. Secrets Hygiene
Never commit keys or tokens. Set environment variables on the runtime host only:
```bash
export TELEGRAM_BOT_TOKEN="..."
export TELEGRAM_CHAT_ID="..."
export DRIVEGUARD_LOCATION="Swinburne-Qualcomm Innovation Lab, Hanoi"
```
