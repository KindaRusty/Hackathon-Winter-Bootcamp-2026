# DriveGuard Q — Ninja Lead Edition

> **Offline-First, Occlusion-Aware Edge AI Driver Drowsiness & Crash Co-Pilot**  
> Built for the **Swinburne–Qualcomm Winter Bootcamp 2026: *Physical Edge AI* Hackathon** (7–10 Dec 2026, Hanoi)

**DriveGuard Q** is a real-time, zero-cloud safety co-pilot running on **Arduino UNO Q** (Qualcomm Dragonwing Linux MPU + STM32 Zephyr MCU) and **Modulino Movement (6-axis IMU)** for both **cars and Vietnamese motorbikes**.

---

## Why DriveGuard Q?

Most camera-based drowsiness detectors fail on Vietnamese roads because motorbike riders wear **face masks, dark sunglasses, and helmets ("Ninja Lead" gear)**—completely hiding their eyes and mouth from the camera.

Instead of guessing blindly behind dark lenses, **DriveGuard Q** explicitly detects facial occlusion and **automatically falls back to helmet/handlebar IMU monitoring** to catch micro-sleep head-nods and multi-stage crashes—running **100% offline** with zero cloud inference latency.

---

## Core Features

1. **Car / Normal Mode (Vision-First)**
   - Edge Impulse vision model classifies `alert`, `drowsy` (closed eyes / yawning), `ninja_lead`, and `no_driver`.
   - Sustained drowsiness triggers an instant **wake-up audio alarm** and UNO Q **LED Matrix warning** (`!` / `ZZZ`).
2. **Vietnam Motorbike / "Ninja Lead" Mode (Occlusion-Aware Fallback)**
   - When the camera detects a covered face (`ninja_lead`: face mask + dark sunglasses), the system seamlessly switches to **`NINJA_IMU` Fallback Mode**.
   - The **Modulino Movement 6-axis IMU** detects micro-sleep head-nods (`drowsy_nod`) while rejecting normal road vibrations, head shakes, and helmet adjustments.
3. **2-Stage Crash Detection (Anti-Pothole Filter)**
   - **Stage 1:** Modulino IMU detects a high-G `crash_impact` spike.
   - **Stage 2:** Deterministic post-impact check verifies **tilt + stillness (~2s motionless)**—filtering out Hanoi potholes that bounce and keep moving.
4. **10-Second Cancel Countdown & Emergency SOS**
   - Confirmed crash starts a **10-second countdown** across the UNO Q LED Matrix, audio chime, and Phone Web UI (`:8080`) featuring a large **"I'M OK — CANCEL"** button (plus optional hands-free `"I'm OK"` wake word).
   - If not cancelled before `0`, the LED Matrix locks on blinking **`SOS`**, logs the incident to an **offline local Emergency Log**, and dispatches a **Telegram Bot SOS alert** (timestamp, impact G-force, location) to family/emergency contacts.

---

## System Architecture

```mermaid
flowchart TD
    CAM["Webcam & Mic (USB / adb forward :8070)"] -->|"Frames / Audio"| MPU["UNO Q Linux MPU (python/main.py + Edge Impulse)"]
    IMU["Modulino Movement 6-Axis IMU (Qwiic/I2C)"] -->|"ax, ay, az, gx, gy, gz"| MCU["UNO Q STM32 Zephyr MCU (sketch/sketch.ino)"]
    MCU <-->|"Arduino_RouterBridge (Bridge RPC)"| MPU
    MPU -->|"set_led_state(state)"| MCU
    MCU -->|"OK / ZZZ / IMU / Countdown / SOS"| LED["Onboard LED Matrix"]
    MPU -->|"Wake-up Sound"| SPK["Audio Alarm (Laptop / Speaker)"]
    MPU <-->|"Local Web UI (:8080)"| PHONE["Driver Phone Cancel UI & Dashboard"]
    MPU -->|"Countdown Hits 0"| TG["Telegram Bot Alert + Offline Emergency Log"]
```

---

## Hardware & Software Stack

- **Compute:** Arduino UNO Q (Qualcomm Dragonwing Linux MPU + STM32 Zephyr MCU + Onboard LED Matrix)
- **Sensors:** Modulino Movement (6-axis IMU over Qwiic/I2C), USB / Laptop Webcam (`adb forward :8070`), Microphone (optional wake word)
- **Edge AI:** Edge Impulse (`driveguard-vision` MobileNetV2 INT8 + `driveguard-imu` Spectral Analysis & Classifier)
- **Firmware & IPC:** Arduino Zephyr (`sketch/sketch.ino`) ↔ Python (`python/main.py`) via `Arduino_RouterBridge`
- **UI & Alerts:** Local Web Dashboard & Phone Cancel UI (`:8080`), Web Audio Alarm, Telegram Bot API, Local Offline Emergency Log

---

## Edge Impulse Models & Datasets

### 1. Vision Model (`driveguard-vision`)
- **Input:** `96x96` webcam frames
- **Classes:** `alert`, `drowsy`, `ninja_lead`, `no_driver`

### 2. IMU Model (`driveguard-imu`)
- **Input:** 6-axis IMU (`ax, ay, az, gx, gy, gz`) at `50–100 Hz`, `1500 ms` window, `150–200 ms` stride
- **Classes:** `idle_parked`, `normal_ride` (includes potholes, head-shake, helmet-tap negatives), `drowsy_nod`, `crash_impact`

### Dataset Sources

| Modality | Dataset | Source | What's Inside |
| :--- | :--- | :--- | :--- |
| **Vision (Eyes / Drowsiness)** | **MRL Eye Dataset** | Kaggle — search `"MRL Eye Dataset"` | 85,000+ labeled images (`Open Eyes` vs `Closed Eyes`) across lighting & glasses |
| **Vision (Full Face / Yawn)** | **Driver Drowsiness Dataset (DDD) & YawDD** | Kaggle — search `"Driver Drowsiness Dataset"` or `"YawDD"` | Labeled `Drowsy` / `Non-Drowsy` face & yawning crops |
| **Vision (Team & Ninja Lead)** | **Custom Teammate Captures** | Local webcam (all 4 teammates) | 30+ images/class per teammate in room lighting, including real face masks + dark sunglasses for `ninja_lead` |
| **Cloneable Baseline** | **Edge Impulse Public Projects** | [studio.edgeimpulse.com/public](https://studio.edgeimpulse.com/public/) (search `"Driver Drowsiness"`) | Pre-labeled datasets & impulses ready to clone |
| **IMU (Head Nod / Crash)** | **Custom Modulino Recordings** | Local Modulino Movement → CSV/JSON | Recorded directly on our demo board (~15–20 reps/class × 4 teammates) so axes and sensitivity match 100% |

---

## Shared Interfaces & Contracts

### JSON Contracts
- **Vision → System (`A → C`):**
  ```json
  {"label": "alert|drowsy|ninja_lead|no_driver", "confidence": 0.0, "low_light": false, "ts": 0}
  ```
- **IMU → System (`B → C`):**
  ```json
  {"label": "idle_parked|normal_ride|drowsy_nod|crash_impact", "confidence": 0.0, "g_peak": 0.0, "ts": 0}
  ```
- **System → Web UI / Notifier (`C → D`):**
  ```json
  {"state": "PARKED|ALERT|DROWSY|NINJA_IMU|CRASH_COUNTDOWN|SOS", "mode": "CAR|NINJA_IMU", "countdown": 10, "vision": {}, "imu": {}}
  ```

### Bridge RPC & Ports
- **MCU RPC (`Bridge.provide`):** `set_led_state(state)` supporting `"PARKED"`, `"ALERT"`, `"DROWSY"`, `"NINJA_IMU"`, `"CRASH_COUNTDOWN"`, `"SOS"`
- **Port `8070`:** Laptop webcam/mic stream to UNO Q (`adb forward`)
- **Port `8080`:** Local Phone Cancel UI & Live Telemetry Dashboard

---

## Configuration & Secrets Hygiene

Never hardcode API keys or tokens in source files or `app.yaml`. Provide credentials strictly via environment variables:

```bash
export EI_API_KEY="your_edge_impulse_api_key"
export TELEGRAM_BOT_TOKEN="your_telegram_bot_token"
export TELEGRAM_CHAT_ID="your_telegram_chat_id"
```

### UNO Q Deployment Workflow
1. Edit locally under `ArduinoApps/driveguard-q/`.
2. Push to the board via `adb push` to `/home/arduino/ArduinoApps/driveguard-q/` (coordinated through the single deployment owner).
3. Always stop running instances cleanly after testing:
   ```bash
   adb shell arduino-app-cli app stop driveguard-q
   ```

---

## Evaluation & Test Plan

| Test ID | Owner | Scenario | Key Metrics |
| :--- | :--- | :--- | :--- |
| **Test 1** | Kiên (A) | Car Mode — `alert` vs `drowsy` (closed eyes / yawn) | Precision, F1-score, trigger latency |
| **Test 2** | Kiên (A) | Lighting & Head-Pose Robustness (glare, dim room, head turn) | False-positive & miss rate |
| **Test 3** | Kiên (A) | Ninja Lead Occlusion (`ninja_lead` → `NINJA_IMU` switch) | Detection accuracy & mode switch time |
| **Test 4** | Hưng (B) | IMU Micro-Sleep vs Negatives (`drowsy_nod` vs potholes / head shake / helmet tap) | Nod recall & false-alarm rate |
| **Test 5** | Hưng (B) | Crash Detection & 2-Stage Anti-Pothole Filter | Crash recall & pothole rejection rate |

---

## 3-Minute Live Demo Flow

1. **Act 1 — Car Mode (`0:00–0:45`):** Driver faces webcam (`ALERT`). Closing eyes for 2s triggers `DROWSY` → loud wake-up alarm + LED Matrix `!`.
2. **Act 2 — The "Ninja Lead" Twist (`0:45–1:40`):** Rider puts on face mask + dark sunglasses live on stage. Vision detects `ninja_lead` → dashboard flips to **`NINJA_IMU` Fallback Mode**. Head-nodding with Modulino triggers the wake-up alarm with zero eye visibility.
3. **Act 3 — Crash Cancel & Real SOS (`1:40–3:00`):**
   - Quick jolt starts 10s `CRASH_COUNTDOWN` → rider taps **"I'M OK — CANCEL"** on phone → returns safely to `ALERT`.
   - Hard impact + laying Modulino flat/still → countdown hits `0` → LED Matrix blinks **`SOS`**, offline log records event, and a live **Telegram SOS alert** arrives on the demo phone.

---

## Team

| Member | Role | Core Ownership |
| :--- | :--- | :--- |
| **Kiên** | **A. Camera & Vision ML** | Eye/drowsiness & `ninja_lead` vision model, lighting/head-pose checks, camera stream, Tests 1–3 |
| **Hưng** | **B. Modulino IMU & Sensor ML** | Modulino data collection, Edge Impulse IMU model (`drowsy_nod`, `crash_impact`, anti-false-positive gestures), Tests 4–5 |
| **Hùng** | **C. Core System & UNO Q Lead** | Single UNO Q deployment owner, Zephyr `sketch.ino`, LED Matrix, Bridge RPC, Python fusion state machine & 2-stage crash logic |
| **Thịnh** | **D. Product, Web UI, Alarm, SOS & Pitch** | Phone Cancel UI & Dashboard (`:8080`), audio alarm, Telegram SOS Bot + offline log, mock simulator, results table, pitch deck & demo script |

---

## Project Documents

- [DRIVEGUARD_Q_TEAM_BRIEF.md](./DRIVEGUARD_Q_TEAM_BRIEF.md) — Full team kick-off brief, checklists, milestones, and judge Q&A cheat sheet
- [member_role.md](./member_role.md) — Team role breakdown
