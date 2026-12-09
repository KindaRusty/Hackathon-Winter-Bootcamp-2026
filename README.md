# DriveGuard Q — Ninja Lead Edition

> **Offline-First, Occlusion-Aware Physical Edge AI Safety Co-Pilot**  
> Built for the **Swinburne–Qualcomm Winter Bootcamp 2026: *Physical Edge AI* Hackathon** (7–10 Dec 2026, Hanoi)

**DriveGuard Q** is a real-time, zero-cloud driver drowsiness and crash detection system running on **Arduino UNO Q** (Qualcomm Dragonwing Linux MPU + STM32 Zephyr MCU + 8×13 LED Matrix) and **Modulino Movement (6-axis IMU)**—built for both **cars and Vietnamese motorbikes**.

---

## Why DriveGuard Q?

Most camera-based drowsiness detectors fail on Vietnamese roads because motorbike riders wear **face masks, dark sunglasses, and helmets ("Ninja Lead" gear)**—hiding their eyes from the camera.

Instead of guessing blindly behind dark lenses, **DriveGuard Q** explicitly detects facial occlusion or low light and **automatically switches to helmet/handlebar Modulino Movement IMU monitoring** to catch micro-sleep head-nods and multi-stage crashes—running **100% offline** with zero cloud inference latency.

---

## Core Features

1. **Car / Normal Mode (4-Model ONNX Vision Pipeline)**
   - Runs `VisionService` (`detector.onnx`, `face_landmark.onnx`, `eye_state.onnx`, `person.onnx`) on frames from the **dashboard browser camera (auto-starts on `/`)**, **laptop webcam (`ws://:8070`)**, or **HTTPS phone browser camera (`https://:8443/phone`)** via automatic `MultiSourceCamera` switching, with a live camera preview card (`GET /api/camera/preview.jpg`) on the main dashboard.
   - Detects `alert` (displayed as **`Focus`**), `drowsy` (eyes closed ≥ 1.5 s or sustained downward gaze; yawning not detected), `ninja_lead`, and `no_driver` (3.0 s), plus `LOOK_AWAY` (2.0 s) telemetry events.
   - Sustained drowsiness triggers an instant **browser audio wake-up alarm** and UNO Q **8×13 LED Matrix warning (`!`)** mirrored live on the web dashboard.
2. **Vietnam Motorbike / "Ninja Lead" Mode (Occlusion-Aware IMU Fallback)**
   - When the camera detects dark sunglasses, a covered face, `low_light: true`, or camera stream loss (`ninja_lead`), `FusionEngine` switches seamlessly to **`NINJA_IMU` Fallback Mode**.
   - **Modulino Movement 6-axis IMU (50 Hz)** runs gravity-aligned yaw/tilt kinematics (`HeuristicImuClassifier`, with optional Edge Impulse `.eim` drop-in via `DRIVEGUARD_IMU_EIM`) to detect micro-sleep head-nods (`drowsy_nod`: ≥ 22° tilt + ≥ 60 deg/s tilt gyro, ≥ 200 ms) while filtering out left/right head turns, rapid head shakes, hard braking, and `< 200 ms` glances.
3. **2-Stage Crash Detection (Anti-Pothole Filter)**
   - **Stage 1:** High-G impact spike (`|a| ≥ 2.8 g`, or `crash_impact` label ≥ 0.80 confidence).
   - **Stage 2:** Deterministic verification requires **post-impact tilt ≥ 45° + 2.0 s continuous stillness** (`||a| - 1g| ≤ 0.15 g`, gyro ≤ 25 deg/s).
   - **Anti-Pothole & Frontal Overrides:** Pothole bumps that keep moving or stop **upright** (`1.5 s`) are automatically rejected; severe frontal impacts (`≥ 6.5 g`) confirm even if upright.
4. **10-Second Cancel Countdown & Offline-Safe Emergency SOS**
   - Confirmed crashes latch `CRASH_COUNTDOWN` for 10 seconds across the UNO Q LED Matrix, live dashboard 8×13 LED mirror, chime, and `/phone` Web UI featuring a large **"I'm OK · Cancel SOS"** button.
   - If not cancelled before `0`, the LED Matrix locks on blinking **`SOS`**, writes the incident to the **offline local Emergency Log (`data/emergency_log.jsonl`)**, and dispatches a **Telegram Bot SOS alert** (timestamp, peak G-force, and optional opt-in live phone GPS Google Maps link from `/phone`, rate-limited by `DRIVEGUARD_TELEGRAM_COOLDOWN_S=60`).

---

## System Architecture

```mermaid
flowchart TD
    LCAM["Laptop Webcam (laptop_camera.py, ws://:8070)"] -->|"Frames"| MSC["MultiSourceCamera (Auto-Switch + /api/camera/preview.jpg)"]
    BCAM["Dashboard Browser Cam (/) & Phone HTTPS Cam (/phone :8443)"] -->|"POST /api/frame"| MSC
    MSC -->|"Frames"| VIS["VisionService (4x ONNX Models)"]
    INBOX["TCP Sensor Inbox (:8071) / feed_sensors.py"] -->|"JSON"| FUS["FusionEngine + CrashDetector (python/fusion.py)"]
    VIS -->|"A -> C JSON"| FUS
    IMU["Modulino Movement 6-Axis IMU (Qwiic/Wire1, 50 Hz)"] -->|"ax..gz (g, deg/s)"| MCU["UNO Q STM32 Zephyr MCU (sketch/sketch.ino)"]
    MCU <-->|"Arduino_RouterBridge (imu_sample, set_led_state, set_countdown)"| FUS
    FUS -->|"set_led_state / set_countdown"| MCU
    MCU -->|"OK / ! / IMU / Countdown / SOS"| LED["Onboard 8x13 LED Matrix"]
    FUS -->|"C -> D JSON"| UI["DriveGuardServer (:8080 HTTP / :8443 HTTPS)"]
    UI -->|"Audio Alarm + 8x13 Mirror + Live Cam"| DASH["Web Dashboard (/) & Phone Cancel/GPS UI (/phone)"]
    UI -->|"Countdown Hits 0 (60s Telegram Cooldown)"| TG["Telegram Bot Alert (+ Phone GPS) + Offline data/emergency_log.jsonl"]
```

---

## Hardware & Software Stack

- **Compute:** Arduino UNO Q (Qualcomm Dragonwing Linux MPU + STM32 Zephyr MCU + Onboard 8×13 LED Matrix)
- **Sensors:** Modulino Movement (6-axis IMU over Qwiic/`Wire1` at 50 Hz), Dashboard Browser Camera (`/`), Laptop Webcam (`ws://:8070`), and/or Phone Browser Camera (`https://:8443/phone`)
- **Vision ML (`dataset_tests/`):** ONNX Runtime (`detector.onnx`, `face_landmark.onnx`, `eye_state.onnx`, `person.onnx`)
- **IMU Processing (`python/imu_model.py`, `python/fusion.py`):** Gravity-aligned kinematics classifier + deterministic 2-stage crash state machine (with optional `DRIVEGUARD_IMU_EIM` `.eim` loader)
- **Firmware & IPC:** Arduino Zephyr (`sketch/sketch.ino` + `sketch/sketch.yaml`) ↔ Python (`python/main.py`) via `Arduino_RouterBridge`
- **UI & Alerts (`driveguard_ui/`):** Zero-dependency Python 3 stdlib HTTP/SSE/HTTPS server (`:8080` / `:8443`), clean light-theme 2-column English dashboard with live camera preview & 8×13 LED Matrix mirror, `/phone` Cancel, Camera & GPS Location UI, Web Audio alarm, rate-limited Telegram Bot API (`DRIVEGUARD_TELEGRAM_COOLDOWN_S=60`), and offline `data/emergency_log.jsonl`

---

## Repository Structure

```text
Hackathon-Winter-Bootcamp-2026/
├── ArduinoApps/
│   ├── deploy_unoq.ps1                  # One-command staging, adb push, port forward, start/stop
│   └── driveguard-q/
│       ├── app.yaml                     # App metadata & exposed ports (8070, 8071, 8080, 8443)
│       ├── python/
│       │   ├── main.py                  # MPU entrypoint, Bridge RPC, MultiSourceCamera, TCP inbox
│       │   ├── fusion.py                # FusionEngine & 2-stage anti-pothole CrashDetector
│       │   ├── imu_model.py             # Gravity-aligned HeuristicImuClassifier + .eim adapter
│       │   └── requirements.txt         # Board Python deps (onnxruntime)
│       ├── sketch/
│       │   ├── sketch.ino               # STM32 Zephyr 50 Hz IMU sampler & non-blocking 8x13 LED Matrix
│       │   └── sketch.yaml              # Pinned arduino:zephyr & Arduino_Modulino libraries
│       └── tools/
│           ├── feed_sensors.py          # 3-act demo, ninja_cancel & IMU log replay feeder (:8071)
│           └── record_imu.py            # Live Modulino IMU recorder over :8071
├── driveguard_ui/                       # Zero-dep Python stdlib web dashboard, /phone UI, TLS & SOS
│   ├── server.py                        # HTTP (:8080) + HTTPS (:8443) + SSE, preview, frame & GPS endpoints
│   ├── notifier.py                      # Telegram Bot SOS (with cooldown + GPS link) + offline log
│   ├── tls.py                           # Self-signed TLS cert generator for /phone camera & GPS access
│   ├── mock_simulator.py                # Standalone laptop simulator (--rehearsal mode supported)
│   └── static/                          # Light-theme dashboard (index.html), /phone (phone.html), app.js, styles.css
├── dataset_tests/                       # Kien's ONNX vision pipeline, camera bridge & evaluation suite
│   ├── driver_vision.py                 # VisionService producing A -> C JSON contract
│   ├── eye_features.py                  # Temporal eye-closure, head-pose & occlusion rules
│   ├── laptop_camera.py                 # Laptop webcam WebSocket sender (:8070)
│   ├── train_eye_state.py               # Training & evaluation script for eye_state.onnx
│   ├── test_driver_vision.py            # 13 vision rule & lost-camera fallback tests
│   ├── models/                          # detector.onnx, face_landmark.onnx, eye_state.onnx, person.onnx
│   └── ...                              # Benchmark & dataset test scripts (test_cew.py, test_ninja.py, etc.)
├── results/                             # Measured Vision benchmark & e2e cancel logs (CSV, JSON, TXT)
├── tests/                               # Automated test suites (58 Python + 4 Node tests)
│   ├── test_fusion.py                   # 33 tests: vision/IMU fusion, dropout/pothole rejection, countdown & replay
│   ├── test_driveguard_ui.py            # 13 tests: HTTP/HTTPS/TLS, camera preview/switch, state tracking, GPS & SOS
│   ├── test_main_camera.py              # 12 tests: camera preview, VisionFpsMeter, live LOOK_AWAY & physical LED
│   └── test_browser_camera.cjs          # 4 Node tests: browser camera picker/cleanup & phone GPS share/expiry
├── docs/
│   ├── RESULTS_TABLE.md                 # Evaluation metrics (Tests 1-5 & end-to-end checklist)
│   └── PRESENTATION_SCRIPT.md           # Canva slide blueprint, 5-min pitch, 3-min demo & Q&A script
├── CONTRACTS.md                         # Locked JSON, Bridge RPC, port & env var contracts
├── DRIVEGUARD_Q_TEAM_BRIEF.md           # Team brief, architecture sync & checklists
├── member_role.md                       # Team role & commit breakdown (Vietnamese)
└── .env.example                         # Safe environment variable template
```

---

## Quickstart & Verification

### 1. Run the Automated Test Suites (Zero Hardware Required)
```bash
python -m unittest discover -s tests -v
python -m unittest discover -s dataset_tests -p "test_driver_vision.py" -v
node --test tests/test_browser_camera.cjs
```
Expected: **75/75 tests passing (`OK`)** — `58` core/UI/camera tests (`tests/`), `13` vision rule tests (`dataset_tests/`), and `4` browser tests (`node --test`).

### 2. Run the Standalone Web Dashboard & Phone Simulator Locally
```bash
python -m driveguard_ui.mock_simulator
```
- Open **`http://localhost:8080`** for the live telemetry dashboard, live camera preview, and 8×13 LED Matrix mirror.
- Open **`http://localhost:8080/phone`** (or **`https://<your-ip>:8443/phone`** for phone camera streaming & GPS SOS sharing) for the Phone Cancel UI.

### 3. Configure Secrets Safely (Never Commit Keys)
Copy `.env.example` to `.env` (gitignored) and set your credentials:
```bash
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...
DRIVEGUARD_TELEGRAM_ENABLED=1
DRIVEGUARD_TELEGRAM_COOLDOWN_S=60
DRIVEGUARD_LOCATION=Swinburne-Qualcomm Innovation Lab, Hanoi
```

### 4. Deploy to Arduino UNO Q & Stream Camera
Unzip the packaged `camera/` folder into `ArduinoApps/driveguard-q/python/` (via `dataset_tests/pack_camera.py`), then deploy from Windows PowerShell:
```powershell
.\ArduinoApps\deploy_unoq.ps1 -WithEnv
```
Stream the laptop webcam into UNO Q over USB (`:8070`):
```powershell
python dataset_tests\laptop_camera.py
```
Or simply open **`http://localhost:8080`** (which auto-starts the browser camera unless stopped) or **`https://<board-or-host-ip>:8443/phone`** on a phone browser to stream camera frames and share live GPS location while keeping **"I'm OK · Cancel SOS"** on screen.  
When finished testing on the board, always stop the app cleanly:
```powershell
.\ArduinoApps\deploy_unoq.ps1 stop
```

---

## Measured Evaluation Summary

| Area | Dataset / Suite | Measured Result | Reference |
| :--- | :--- | :--- | :--- |
| **Eye State (Test 1)** | CEW held-out photos (unseen subjects) | **98.6%** closed (`219/222`), **97.0%** open (`227/234`), **0.9968 AUC** | [`results/eye_state.json`](./results/eye_state.json) |
| **Lighting & Pose (Test 2)** | 24 clips (4 people, bright/dim/dark, `2,318` frames) + ONNX parity | **99.956%** ONNX vs MediaPipe eye agreement (`4,493/4,495`); wrong `ninja_lead` in **0.7%** of frames | [`results/camera_results.csv`](./results/camera_results.csv) |
| **Ninja Lead Occlusion (Test 3)** | 76 real sunglasses photos + 24 drawn occlusion clips | **93.4%** real sunglasses (`71/76`); **24/24** clips switched (`0.7 s` sunglasses, `1.5 s` mask+sunglasses median) | [`docs/RESULTS_TABLE.md`](./docs/RESULTS_TABLE.md) |
| **IMU Fusion & Anti-Pothole (Tests 4–5)** | `tests/test_fusion.py` deterministic suite | **33/33** passing (head-turn/shake/brake rejection, dropout & upright-stop pothole rejection, crash latch, replay) | [`tests/test_fusion.py`](./tests/test_fusion.py) |
| **Camera Integration, FPS & LED** | `tests/test_main_camera.py` + `dataset_tests/test_driver_vision.py` | **12/12** camera/FPS/`LOOK_AWAY` LED tests + **13/13** vision rule tests passing | [`tests/test_main_camera.py`](./tests/test_main_camera.py) |
| **Web UI, HTTPS Cam, GPS & SOS** | `tests/test_driveguard_ui.py` + `tests/test_browser_camera.cjs` | **13/13** Python UI tests + **4/4** Node browser tests passing (preview, `MultiSourceCamera`, state tracking, GPS SOS, cancel, offline log) | [`tests/test_driveguard_ui.py`](./tests/test_driveguard_ui.py) |

---

## 3-Minute Live Demo Flow

1. **Act 1 — Car Mode (`0:00–0:45`):** Driver faces camera (`Focus` / `ALERT`). Closing eyes for 1.5 s triggers `DROWSY` → audio alarm + UNO Q LED Matrix `!` + dashboard mirror.
2. **Act 2 — The "Ninja Lead" Twist (`0:45–1:40`):** Rider puts on face mask + dark sunglasses live on stage. Vision detects `ninja_lead` → dashboard flips to **`NINJA_IMU`**. Left/right head turns do not false-alarm; real micro-sleep head-nodding triggers the wake-up alarm with zero eye visibility.
3. **Act 3 — Anti-Pothole, Cancel & Real SOS (`1:40–3:00`):**
   - Sharp bump staying upright → pothole automatically rejected.
   - Tilted crash starts 10 s `CRASH_COUNTDOWN` → rider taps **"I'm OK · Cancel SOS"** on `/phone` → returns safely.
   - Hard impact + laying Modulino flat/still 2 s → countdown hits `0` → LED Matrix locks blinking **`SOS`**, `data/emergency_log.jsonl` records incident, and a live **Telegram SOS alert** (with phone GPS link when shared) arrives on the demo phone.

---

## Team & Contributions (Synced with Git Commit History)

| Member | Role | Actual Delivered Work | Git Commits |
| :--- | :--- | :--- | :--- |
| **Kiên** | **A. Camera & Vision ML + Dashboard Layout & Telegram Throttle** | 4-model ONNX Runtime pipeline, `VisionService`, `eye_features.py`, `laptop_camera.py` (`:8070`), `pack_camera.py`, Tests 1–3 benchmarks & `results/`, plus 2-column dashboard layout, auto-start browser cam, English UI, `"Focus"` label & 60 s Telegram cooldown (`cfc7a85`) | `4` |
| **Hùng** | **C. Core System, UNO Q Firmware, Board Tests & Light UI** | Zephyr `sketch.ino` (50 Hz IMU + Bridge RPC + 8×13 LED Matrix incl. `LOOK_AWAY`), `python/main.py` (`VisionFpsMeter`, live `looking_away`), `fusion.py`, `imu_model.py`, `deploy_unoq.ps1`, `feed_sensors.py`, `record_imu.py`, `--rehearsal`, `test_driver_vision.py`, `test_main_camera.py`, plus light-theme dashboard/`/phone` UI redesign & `has_state`/`sensor_fields` tracking | `7` |
| **Hưng** | **B (Original: IMU) / Live Camera Preview, Phone GPS SOS & Browser Tests** | Main dashboard live camera preview (`/api/camera/preview.jpg`, `MultiSourceCamera.preview_jpeg()`, browser camera picker), `/phone` GPS location sharing for Telegram SOS (`/api/sos/location`), `tests/test_browser_camera.cjs`, `tests/test_main_camera.py` (`fc71591`, `90f35cf`), plus hardware/props support | `2` |
| **Thịnh** | **D + B. Product, Web UI/HTTPS, IMU Fusion, Deploy & Docs** | Stdlib `DriveGuardServer` (`:8080`), initial dashboard + 8×13 LED mirror, `/phone` Cancel UI + HTTPS camera (`:8443`, `MultiSourceCamera`), audio alarm, Telegram SOS + offline log, UNO Q deploy/sketch fixes, Modulino gravity-aligned IMU fusion & upright-stop pothole rejection, `phone.html` merge cleanup, `test_fusion.py` (29) & `test_driveguard_ui.py`, contracts & pitch script | `11+` |

---

## Third-Party Models, Datasets & Licenses

- **MediaPipe Face Detection & Face Mesh (`detector.onnx`, `face_landmark.onnx`):** Apache License 2.0 — see [`dataset_tests/models/LICENSE-MediaPipe.txt`](./dataset_tests/models/LICENSE-MediaPipe.txt) and [`dataset_tests/models/README.md`](./dataset_tests/models/README.md).
- **Ultralytics YOLO26n (`person.onnx`):** Pre-trained COCO `person` detector exported via Ultralytics 8.4.229 under **AGPL-3.0**.
- **CEW Dataset (Closed Eyes in the Wild):** F. Song et al., *Eyes Closeness Detection from Still Images with Multi-scale Histograms of Principal Oriented Gradients*, Pattern Recognition (2014).
- **CelebA-Spoof:** Used strictly for research/evaluation of `eye_state.onnx` (non-commercial research terms).

---

## Project Documents

- [`CONTRACTS.md`](./CONTRACTS.md) — Locked JSON schemas, Bridge RPC signatures, ports, HTTP/HTTPS routes, and environment variables
- [`DRIVEGUARD_Q_TEAM_BRIEF.md`](./DRIVEGUARD_Q_TEAM_BRIEF.md) — Full team brief, architecture sync, checklists, and Judge Q&A
- [`member_role.md`](./member_role.md) — Team role breakdown in Vietnamese
- [`docs/RESULTS_TABLE.md`](./docs/RESULTS_TABLE.md) — Detailed evaluation results (`Tests 1–5` & end-to-end checks)
- [`docs/PRESENTATION_SCRIPT.md`](./docs/PRESENTATION_SCRIPT.md) — Canva slide blueprint, 5-min pitch script, 3-min demo choreography, and Q&A playbook
- [`dataset_tests/README.md`](./dataset_tests/README.md) — Vision pipeline setup, scripts, and benchmark commands
