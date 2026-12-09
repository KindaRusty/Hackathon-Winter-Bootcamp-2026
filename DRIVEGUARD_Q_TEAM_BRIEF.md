# DriveGuard Q — Ninja Lead Edition (Team Brief & Engineering Sync)

> **Event:** Swinburne–Qualcomm Winter Bootcamp 2026: *Physical Edge AI* Hackathon (7–10 Dec 2026, Hanoi)  
> **Team Size:** 4 Members | **Target Prize:** 3,000,000 VND  
> **Hardware:** Arduino UNO Q (Qualcomm Dragonwing Linux MPU + STM32 Zephyr MCU + 8×13 LED Matrix) + Modulino Movement (6-axis IMU over Qwiic/I2C) + Dashboard Browser Cam / Laptop Webcam (`:8070`) / HTTPS Phone Camera (`:8443`) + Phone Cancel & GPS UI (`:8080` / `:8443`)  
> **Note:** Updated from actual Git commit logs on `main` (unified with both `origin/main` and `origin/feat/modulino-imu-fusion`; **75/75** automated tests passing) so roles, models, endpoints, and checklists match the deployed codebase.

---

## 1. Project Overview & Why We Win

**DriveGuard Q** is an **offline-first, occlusion-aware Edge AI safety co-pilot** for both **cars and Vietnamese motorbikes**.

Most drowsiness detectors fail in Vietnam because motorbike riders wear **face masks, dark sunglasses, and helmets ("Ninja Lead" gear)**—hiding their eyes and mouth from the camera. Instead of guessing blindly behind dark glasses, **DriveGuard Q** explicitly detects facial occlusion or low light and **automatically switches to helmet/handlebar Modulino Movement IMU monitoring** for gravity-aligned head-nod micro-sleep detection and 2-stage anti-pothole crash verification.

### Core System Behavior
1. **Engine / Ride State (`PARKED` vs Active)**:
   - Enters `PARKED` only when **both** Vision reports `no_driver` (3.0 s) **and** the IMU reports `idle_parked`—so a missing face alone never disables crash monitoring.
2. **Car / Normal Mode (Face Visible)**:
   - Kiên's 4-model **ONNX Runtime** Vision pipeline (`detector.onnx`, `face_landmark.onnx`, `eye_state.onnx`, `person.onnx`) classifies `alert` (displayed as **`Focus`**), `drowsy` (eyes closed ≥ 1.5 s or sustained downward gaze; yawning is not detected), `ninja_lead`, and `no_driver`, and emits `LOOK_AWAY` (2.0 s) telemetry events.
   - Sustained `drowsy` triggers an instant **browser audio wake-up alarm** + UNO Q 8×13 **LED Matrix warning** (`!`).
3. **Vietnam Motorbike / "Ninja Lead" Mode (Face Covered / Low Light / Camera Lost)**:
   - When Vision detects `ninja_lead` (dark sunglasses, covered face, `low_light: true`, or lost camera stream), the `FusionEngine` switches to **`NINJA_IMU` Fallback Mode**.
   - **Modulino Movement 6-axis IMU (50 Hz)** runs gravity-aligned yaw/tilt kinematics (`HeuristicImuClassifier`, with optional `.eim` drop-in via `DRIVEGUARD_IMU_EIM`) to catch micro-sleep head-nods (`drowsy_nod`: ≥ 22° tilt + ≥ 60 deg/s tilt gyro, ≥ 200 ms sustained, `≤ 2` sign flips) while rejecting normal turns, left/right head turns, rapid head shakes, and hard braking.
4. **2-Stage Crash Detection (Anti-Pothole Filter)**:
   - **Stage 1:** High-G impact spike (`|a| ≥ 2.8 g`, or `crash_impact` label ≥ 0.80 confidence).
   - **Stage 2:** Deterministic verification requires **post-impact tilt ≥ 45° + 2.0 s continuous stillness** (`||a| - 1g| ≤ 0.15 g`, gyro ≤ 25 deg/s)—plus **upright-stop pothole rejection** after 1.5 s if the vehicle stops upright, and a **≥ 6.5 g severe frontal override**. *A Hanoi pothole bounces or stops upright; a real crash hits hard, tips over, and stays down.*
5. **10-Second Cancel Countdown → Family & Emergency SOS**:
   - Confirmed crash starts a **10-second countdown** (UNO Q LED Matrix countdown digits + dashboard 8×13 LED mirror + alarm chime + `/phone` Web UI popup with a big **"I'm OK · Cancel SOS"** button).
   - While in `CRASH_COUNTDOWN` or `SOS`, camera/IMU updates are latched so they cannot accidentally clear the countdown.
   - If the countdown reaches `0` without cancellation:
     - UNO Q LED Matrix locks on blinking **`SOS`**.
     - Fires a **Telegram Bot push notification** (timestamp, impact G-force, and optional live phone GPS Google Maps link from `/phone` when shared, rate-limited to once per `60 s` via `DRIVEGUARD_TELEGRAM_COOLDOWN_S`) **AND** appends to an **offline local Emergency Log (`data/emergency_log.jsonl`)** so the demo never fails if stage Wi-Fi drops.

---

## 2. System Architecture

```mermaid
flowchart TD
    LCAM["Laptop Webcam (dataset_tests/laptop_camera.py, ws://:8070)"] -->|"Frames"| MSC["MultiSourceCamera (Auto-Switch + /api/camera/preview.jpg)"]
    PCAM["Dashboard Browser Cam (/) & Phone HTTPS Cam (/phone :8443)"] -->|"POST /api/frame"| MSC
    MSC -->|"Frames"| VIS["VisionService (4x ONNX Models, Kiên)"]
    INBOX["TCP Sensor Inbox (:8071) / feed_sensors.py"] -->|"Mock/External JSON"| FUS["FusionEngine + CrashDetector (python/fusion.py)"]
    VIS -->|"A->C JSON"| FUS
    IMU["Modulino Movement 6-Axis IMU (Qwiic/Wire1, 50 Hz)"] -->|"ax..gz (g, deg/s)"| MCU["UNO Q STM32 Zephyr MCU (sketch/sketch.ino)"]
    MCU <-->|"Arduino_RouterBridge (imu_sample, set_led_state, set_countdown)"| FUS
    FUS -->|"set_led_state / set_countdown"| MCU
    MCU -->|"OK / ! / IMU / Countdown / SOS"| LED["Onboard 8x13 LED Matrix"]
    FUS -->|"C->D JSON"| UI["DriveGuardServer (:8080 HTTP / :8443 HTTPS)"]
    UI -->|"Audio Alarm + 8x13 Mirror + Live Cam"| DASH["Light-Theme Dashboard (/) & Phone Cancel/GPS UI (/phone)"]
    UI -->|"If 10s Countdown Hits 0"| TG["Telegram Bot Alert (+ Phone GPS, 60s Cooldown) + Offline data/emergency_log.jsonl"]
```

---

## 3. Locked Shared Contracts & Implemented Reality

### A. Vision Pipeline — ONNX Runtime (`camera/driver_vision.py`, Owner: Kiên)
- **Models (4 ONNX files bundled in `dataset_tests/models/` & packaged via `pack_camera.py`):**
  1. `detector.onnx` — MediaPipe short-range face detector (opset 17)
  2. `face_landmark.onnx` — MediaPipe 468-point Face Mesh (`192×192` RGB, opset 13)
  3. `eye_state.onnx` — Custom `64×32` 3-class eye classifier (`open`, `closed`, `covered`) trained via `train_eye_state.py` on CEW, CelebA-Spoof, and COS30082 clips
  4. `person.onnx` — Ultralytics YOLO26n COCO person detector (`256×192`, AGPL-3.0)
- **Exact Class Labels (4):**
  1. `alert` — face visible, eyes open (`confidence = 0` during initial 3 s calibration; shown as **`Focus`** on the English UI)
  2. `drowsy` — eyes closed ≥ 1.5 s or sustained downward gaze (yawning is not detected)
  3. `ninja_lead` — person present, eyes unreadable (sunglasses, covered face, `low_light: true`, or `confidence: 0` on stream loss → triggers `NINJA_IMU`)
  4. `no_driver` — no face & no person for 3.0 s (`PARKED` only when IMU also reports `idle_parked`)

### B. IMU Classification & Fusion (`python/imu_model.py` + `python/fusion.py`, Implemented by Hùng & Thịnh)
- **Implementation Note:** `python/imu_model.py` runs `HeuristicImuClassifier` (initial `ImuWindow` / `EdgeImpulseImuClassifier` / `CrashDetector` built by Hùng in `fe468ec`, upgraded by Thịnh in `2bb8a28` with **gravity-aligned yaw vs. tilt decomposition** rejecting left/right head turns, rapid head shakes, hard braking, and glances `< 200 ms`, plus **upright-stop pothole rejection**). The optional `DRIVEGUARD_IMU_EIM` loader remains ready if a `.eim` model is supplied.
- **Signals & Parameters:** `ax, ay, az` (`g`) and `gx, gy, gz` (`deg/s`) at `50 Hz`, `1500 ms` window (`75` samples), `200 ms` stride (`10` samples).
- **Exact Class Labels:** `idle_parked`, `normal_ride`, `drowsy_nod`, `crash_impact` *(plus optional `helmet_tap` hook gated by `DRIVEGUARD_HELMET_TAP_CANCEL`)*.

### C. `Bridge` RPC Contract (Python MPU ↔ Zephyr MCU, Owner: Hùng; Qwiic reconnect fix: Thịnh)
- **MCU provides (`Bridge.provide_safe`):**
  - `set_led_state(state: str)` — `"PARKED"`, `"ALERT"`, `"LOOK_AWAY"`, `"DROWSY"`, `"NINJA_IMU"`, `"CRASH_COUNTDOWN"`, `"SOS"`
  - `set_countdown(seconds: int)` — renders remaining seconds (`0–9` / `10`) + progress bar on the 8×13 LED Matrix during `CRASH_COUNTDOWN`
- **MCU streams (`Bridge.notify`):**
  - `imu_sample(ax, ay, az, gx, gy, gz)` at **50 Hz** (`g`, `deg/s`) with non-blocking Qwiic (`Wire1`) reconnect on read failures.

### D. Ports, Endpoints, Secrets & UNO Q Deployment
- **Ports (`app.yaml` + `deploy_unoq.ps1`):**
  - `8070`: Laptop webcam WebSocket stream into UNO Q (`dataset_tests/laptop_camera.py`)
  - `8071`: TCP newline-delimited JSON sensor inbox (`tools/feed_sensors.py` / external sensors)
  - `8080`: HTTP Web Dashboard (`/` with live camera preview + 8×13 LED mirror) & Phone Cancel UI (`/phone`)
  - `8443`: HTTPS `/phone` browser camera streaming, GPS SOS location sharing & dashboard (self-signed TLS via `driveguard_ui/tls.py`)
- **Key Added Endpoints (`server.py`):** `GET /api/camera/preview.jpg`, `POST /api/frame`, `POST /api/sos/location`, `POST /api/logs/clear`, plus `has_state` / `sensor_fields` / `countdown_total` in `GET /api/state`.
- **Secrets Hygiene:** Store `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `DRIVEGUARD_TELEGRAM_COOLDOWN_S`, and tuning flags in `.env` / environment variables only (`.env` is gitignored; `.env.example` documents all variables).
- **Mandatory UNO Q Workflow:** Always edit under `ArduinoApps/driveguard-q/`, deploy via `.\ArduinoApps\deploy_unoq.ps1`, and run `.\ArduinoApps\deploy_unoq.ps1 stop` when done testing.

### E. Locked JSON Interfaces (`A/B → C → D`)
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

---

## 4. Actual Team Roles & Checklists (Synced with Git Logs)

### Role Overview
| Member | Actual Role (per Git Logs) | Core Ownership & Delivered Work | Commits |
| :--- | :--- | :--- | :--- |
| **Kiên** | **A. Camera & Vision ML + Dashboard Layout & Telegram Throttle** | 4-model ONNX Runtime pipeline (`detector`, `face_landmark`, `eye_state`, `person`), `VisionService`, `eye_features.py`, `laptop_camera.py` (`:8070`), `pack_camera.py`, Tests 1–3 benchmarks & `results/`, plus 2-column dashboard layout, auto-start browser cam (`__DG_NO_AUTOCAM`), English UI, `"Focus"` display label & 60 s Telegram cooldown (`cfc7a85`) | `4` (`4d799f5`, `69abcfc`, `bf958d5`, `cfc7a85`) |
| **Hùng** | **C. Core System, UNO Q Firmware, Board Tests & Light UI** | Zephyr `sketch.ino` (50 Hz Modulino Qwiic + Bridge RPC + 8×13 LED Matrix incl. `LOOK_AWAY`), `python/main.py` (`VisionFpsMeter`, live `looking_away`), `fusion.py`, `imu_model.py`, `deploy_unoq.ps1`, `feed_sensors.py`, `record_imu.py`, `--rehearsal`, `test_driver_vision.py`, `test_main_camera.py`, plus light-theme dashboard & `/phone` UI overhaul and `has_state`/`sensor_fields` state tracking | `7` (`56f22ec`, `81c3de1`, `fe468ec`, `a73b790`, `04ef979`, `167e979`, `9c80bed`) |
| **Hưng** | **B (Original: IMU) / Live Camera Preview, Phone GPS SOS & Browser Tests** | Dashboard live camera preview (`GET /api/camera/preview.jpg`, `MultiSourceCamera.preview_jpeg()`, browser camera picker), `/phone` GPS location sharing for Telegram SOS (`POST /api/sos/location`, session lock + TTL + Maps link), `tests/test_browser_camera.cjs` (4 Node tests) & `tests/test_main_camera.py` (`fc71591`, `90f35cf`), plus hardware props support | `2` (`fc71591`, `90f35cf`) |
| **Thịnh** | **D + B. Product, Web UI/HTTPS, IMU Fusion, Deploy & Docs** | Stdlib `DriveGuardServer` (`:8080`), initial dashboard + 8×13 LED mirror, `/phone` Cancel UI + HTTPS camera (`:8443`, `MultiSourceCamera`), audio alarm, Telegram SOS + offline log, Mock Simulator, UNO Q deploy/sketch fixes, Modulino gravity-aligned IMU fusion & upright-stop pothole rejection, `phone.html` merge cleanup, `42` Python tests, `CONTRACTS.md`, `RESULTS_TABLE.md`, `PRESENTATION_SCRIPT.md` | `11+` (`574d80f` → `2bb8a28`, `d3c973d`, `1a9520a`, + docs/fix) |

### Role A — Kiên (Camera & Vision ML + Layout & Telegram Throttle)
- [x] Build & export 4-model ONNX vision pipeline (`detector.onnx`, `face_landmark.onnx`, `eye_state.onnx`, `person.onnx`) + `VisionService` conforming to `A → C` JSON.
- [x] Implement `laptop_camera.py` (`ws://:8070`), `demo_dashboard.py`, `demo_webcam.py`, and `pack_camera.py`.
- [x] Run offline/clip Tests 1–3 benchmarks (`98.6%` closed / `97.0%` open / `0.997` AUC on CEW; `93.4%` real sunglasses; `24/24` drawn ninja clips; `99.956%` ONNX/MediaPipe parity).
- [x] Update dashboard to 2-column layout (LED Matrix stacked under Driver Status, Live Camera on right), auto-start browser camera (`window.__DG_NO_AUTOCAM`), translate UI to English (`"Focus"` label), and add 60 s Telegram real-alert cooldown (`DRIVEGUARD_TELEGRAM_COOLDOWN_S`).
- [ ] Run live 4-teammate `test_ninja.py live` props test & on-board UNO Q `benchmark_board.py` FPS check (optional/stage readiness).

### Role C — Hùng (UNO Q Core System, Bridge RPC, Firmware & Light UI Overhaul)
- [x] Implement `sketch/sketch.ino` (`arduino:zephyr`): 50 Hz Modulino Movement over `Wire1`, `Bridge.notify("imu_sample", ...)`, `set_led_state`, `set_countdown`, non-blocking 8×13 LED Matrix rendering.
- [x] Scaffold `ArduinoApps/driveguard-q/` (`app.yaml`, `python/main.py`, `fusion.py`, `imu_model.py`, `deploy_unoq.ps1`, `tools/feed_sensors.py`, initial 17 unit tests in `tests/test_fusion.py`).
- [x] Redesign dashboard & `/phone` UI to clean light-theme layout and add `has_state` / `sensor_fields` / `countdown_total` tracking in `server.py`.
- [ ] Final stage UNO Q hardware check & live demo verification (and optionally unify `origin/main`'s `VisionFpsMeter` / physical `LOOK_AWAY` LED onto `main`).

### Role B / Camera Preview & GPS SOS — Hưng (Preview, Phone Location, Browser Tests & Props)
- [x] Add live camera preview (`GET /api/camera/preview.jpg`, `MultiSourceCamera.preview_jpeg()`) and browser camera check/device picker to the main dashboard (`fc71591`).
- [x] Add opt-in HTTPS phone GPS location sharing (`POST /api/sos/location`, session lock, TTL expiry, Google Maps link in Telegram SOS/Test alerts) and `tests/test_browser_camera.cjs` (`90f35cf`).
- [ ] Assist with mounting Modulino on helmet/cap, stage props (mask + dark sunglasses), and live rehearsal trials.

### Role D + B — Thịnh (Product, Web UI/HTTPS, IMU Fusion, Deploy & Pitch)
- [x] Build zero-dependency `DriveGuardServer` (`:8080`), initial dashboard + live 8×13 LED Matrix mirror, `/phone` Cancel UI, browser audio alarm, Telegram SOS + offline `data/emergency_log.jsonl`, Mock Simulator.
- [x] Add HTTPS `/phone` browser camera streaming (`:8443`, `tls.py`) and `MultiSourceCamera` auto-switching between phone & laptop (`:8070`), plus UNO Q capture normalization & `LOOK_AWAY` logging.
- [x] Fix `deploy_unoq.ps1` first-deploy Stop-App crash, `sketch.yaml` library pins, `Arduino_Modulino.h`, and `requirements.txt`.
- [x] Implement Modulino gravity-aligned IMU head-nod classifier (head-turn, head-shake, hard-brake, `<200 ms` glance filtering) and upright-stop pothole rejection; clean up `phone.html` post-merge duplicate cards; unify `origin/main` + `feat/modulino-imu-fusion` with **75/75** automated tests passing.
- [x] Sync `CONTRACTS.md`, `RESULTS_TABLE.md`, `member_role.md`, `README.md`, and `docs/PRESENTATION_SCRIPT.md`.
- [ ] Update Canva slides, record 60-second backup demo video, and run 3 timed rehearsals (`5:00` pitch + `3:00` demo + `4:00` Q&A).

---

## 5. Schedule & Final Pitch Milestones

| Date & Time | Milestone | Deliverable / Exit Criteria |
| :--- | :--- | :--- |
| **Tue Dec 8** | Contracts, UI & Core Architecture | `DRIVEGUARD_Q_TEAM_BRIEF.md`, `CONTRACTS.md`, `driveguard_ui/`, initial `sketch.ino` + `fusion.py` |
| **Wed Dec 9, Morning** | Vision ONNX Pipeline & Benchmarks | Kiên's 4-model ONNX pipeline + CEW/CelebA-Spoof/clip results (`bf958d5`) |
| **Wed Dec 9, Afternoon** | UNO Q Core, HTTPS Phone Cam, IMU Fusion, Preview, GPS & Light UI | Hùng's core + Light UI (`fe468ec`, `167e979`), Thịnh's HTTPS/deploy/IMU fusion (`ceaef08` → `2bb8a28`), Hưng's camera preview + phone GPS SOS (`fc71591`, `90f35cf`), Kiên's 2-column layout + Telegram cooldown (`cfc7a85`) |
| **Wed Dec 9, Evening** | **CODE FREEZE & Rehearsals** | Update Canva deck using `docs/PRESENTATION_SCRIPT.md`, record 60 s backup video, run **3 timed dry runs** (`5:00` + `3:00` + `4:00`) |
| **Thu Dec 10, 08:00–08:30** | Stage Setup | Plug in UNO Q, verify `deploy_unoq.ps1 forward`, Modulino Qwiic, browser cam / webcam (`:8070`) / phone HTTPS cam (`:8443`), `/phone` GPS + Cancel, and Telegram |
| **Thu Dec 10, 08:30–10:30** | **Final Pitching** | 12 minutes total: **5-min Presentation + 3-min Live Demo + 4-min Judge Q&A** |

---

## 6. 3-Minute Live Demo Script & Stage Props

*(Full word-for-word script and Canva slide blueprint are in [`docs/PRESENTATION_SCRIPT.md`](./docs/PRESENTATION_SCRIPT.md).)*

### Required Props Checklist
- [ ] Arduino UNO Q + USB-C data cable + Modulino Movement + Qwiic cable
- [ ] Cap / lightweight helmet + Velcro/tape to secure Modulino
- [ ] Face mask + dark sunglasses ("Ninja Lead" costume)
- [ ] Driver phone (HTTPS `/phone` backup camera + GPS share + Cancel UI + Telegram SOS receiver)
- [ ] Laptop (running dashboard `/` + audio alarm at max volume, and optionally `laptop_camera.py`)

### Choreography (3 Minutes Sharp)
- **Act 1 — Car Mode (`0:00–0:45`):** Driver looks at camera (`Focus` / `ALERT`). Closes eyes for 1.5 s (`DROWSY`) → wake-up alarm + UNO Q LED Matrix `!` + dashboard 8×13 mirror.
- **Act 2 — The "Ninja Lead" Motorbike Twist (`0:45–1:40`):** Rider puts on mask + dark sunglasses live on stage. Vision detects `ninja_lead` → dashboard switches to **`NINJA_IMU`**. Left/right head-turn does **not** false-alarm; real head nod with Modulino triggers wake-up alarm with zero eye visibility.
- **Act 3 — Anti-Pothole + Cancel + Real SOS (`1:40–3:00`):**
  1. Sharp bump staying upright → pothole rejected (`0` countdown).
  2. Tilted crash jolt → 10 s `CRASH_COUNTDOWN` on LED + `/phone` → rider taps **"I'm OK · Cancel SOS"** → returns safely.
  3. Hard impact + lay Modulino flat/still 2 s → countdown hits `0` → LED Matrix blinks **`SOS`**, offline `data/emergency_log.jsonl` records incident, and **live Telegram SOS alert** (with Google Maps GPS link if enabled on `/phone`) arrives on phone.

---

## 7. Judge Q&A Cheat Sheet (4 Minutes)

1. **"How do you prevent false crash alerts on bumpy Vietnamese roads / potholes?"**  
   → **Multi-layer deterministic filtering:** Stage 1 (`≥ 2.8 g`) requires Stage 2 (`≥ 45°` tilt + `2.0 s` stillness); stopping upright after a bump is explicitly rejected at `1.5 s`, and any real trigger still opens a **10-second `/phone` cancel window** before SOS fires.
2. **"Why not just use a smartphone app instead of Arduino UNO Q?"**  
   → Phones mounted on motorbikes overheat in direct sun and drain battery running continuous vision + IMU inference. The **UNO Q** splits real-time deterministic 50 Hz I2C/LED work onto the **STM32 Zephyr MCU** and local ONNX + sensor fusion onto the **Qualcomm Dragonwing Linux MPU**.
3. **"What happens in a mountain pass with zero 4G/Wi-Fi?"**  
   → All vision inference, IMU nod detection, wake-up alarms, and 2-stage crash detection run **100% offline on the UNO Q**. Incidents always persist locally to `data/emergency_log.jsonl` and lock the LED Matrix on `SOS`, handing off to Telegram/SMS (with live GPS coordinates when available) once connectivity returns.
4. **"Why switch to IMU instead of trying to see through sunglasses with IR cameras?"**  
   → Standard cameras cannot see through UV-blocking dark sunglasses, and IR cameras add hardware cost and wash out in bright tropical sunlight. **Occlusion-aware sensor fusion** solves the real-world Ninja Lead constraint with the Modulino IMU already on the board.
5. **"Why use gravity-aligned kinematics for IMU instead of a black-box classifier?"**  
   → Projecting gyro angular velocity onto the gravity vector lets us cleanly separate **pitch/roll micro-sleep nods** from **yaw left/right shoulder-checks** regardless of how the Modulino is tilted on a helmet, verified across **29 fusion unit tests** (with an optional `.eim` slot still supported via `DRIVEGUARD_IMU_EIM`).
