# DriveGuard Q — Ninja Lead Edition (Team Kick-Off Brief)

> **Event:** Swinburne–Qualcomm Winter Bootcamp 2026: *Physical Edge AI* Hackathon (7–10 Dec 2026, Hanoi)  
> **Team Size:** 4 Members | **Target Prize:** 3,000,000 VND  
> **Hardware:** Arduino UNO Q (Qualcomm Dragonwing Linux MPU + STM32 Zephyr MCU + LED Matrix) + Modulino Movement (6-axis IMU) + Laptop Webcam/Mic (`adb forward`) + Phone UI

---

## 1. Project Overview & Why We Win

**DriveGuard Q** is an **offline-first, occlusion-aware Edge AI safety co-pilot** for both **cars and Vietnamese motorbikes**.

Most drowsiness detectors fail in Vietnam because motorbike riders wear **face masks, dark sunglasses, and helmets ("Ninja Lead" gear)**—hiding their eyes and mouth from the camera. Instead of guessing blindly behind dark glasses, **DriveGuard Q** explicitly detects facial occlusion and **automatically switches to helmet/handlebar Modulino Movement IMU monitoring** for head-nod micro-sleep and 2-stage crash detection.

### Core System Behavior
1. **Engine / Ride State (`PARKED` vs Active)**:
   - Monitors continuously while the engine/ride is active.
2. **Car / Normal Mode (Face Visible)**:
   - Webcam Edge Impulse Vision model detects `alert` vs `drowsy` (closed eyes / yawning).
   - Sustained `drowsy` triggers an instant **loud wake-up alarm** + UNO Q LED Matrix warning (`!` / `ZZZ`).
3. **Vietnam Motorbike / "Ninja Lead" Mode (Face Covered)**:
   - When Vision detects `ninja_lead` (mask + sunglasses), the system switches to **`NINJA_IMU` Fallback Mode**.
   - **Modulino Movement IMU** catches micro-sleep head-nods / erratic sway (`drowsy_nod`) and still triggers the wake-up alarm—zero eye visibility needed.
4. **2-Stage Crash Detection (Anti-Pothole Filter)**:
   - **Stage 1:** Modulino IMU detects high-G `crash_impact`.
   - **Stage 2:** Verifies **post-impact tilt + stillness** (e.g., 2 seconds motionless/laid flat). *A Hanoi pothole bounces and keeps moving; a real crash hits hard and stays down.*
5. **10-Second Cancel Countdown → Family & Emergency SOS**:
   - Crash triggers a **10-second countdown** (LED Matrix countdown + chime + Phone Web UI popup with a big **"I'M OK — CANCEL"** button, plus optional hands-free `"I'm OK"` voice cancel).
   - If the countdown reaches `0` without cancellation:
     - UNO Q LED Matrix locks on blinking **`SOS`**.
     - Fires a **Telegram Bot push notification** (timestamp, impact G-force, GPS/location) to Family & Emergency contacts **AND** saves to a **local offline Emergency Log** on the dashboard so the demo never fails if stage Wi-Fi drops.

---

## 2. System Architecture

```mermaid
flowchart TD
    CAM["Laptop Webcam & Mic (adb forward :8070)"] -->|"Frames / Audio"| MPU["UNO Q Linux MPU (python/main.py + Edge Impulse)"]
    IMU["Modulino Movement 6-Axis IMU (Qwiic/I2C)"] -->|"ax, ay, az, gx, gy, gz"| MCU["UNO Q STM32 Zephyr MCU (sketch/sketch.ino)"]
    MCU <-->|"Arduino_RouterBridge (Bridge RPC)"| MPU
    MPU -->|"set_led_state(state)"| MCU
    MCU -->|"OK / ZZZ / IMU / Countdown / SOS"| LED["Onboard LED Matrix"]
    MPU -->|"Wake-up Sound"| SPK["Audio Alarm (Laptop / Speaker)"]
    MPU <-->|"Local Web UI (:8080)"| PHONE["Driver Phone Cancel UI & Dashboard"]
    MPU -->|"If 10s Countdown Hits 0"| TG["Telegram Bot Alert + Offline Emergency Log"]
```

---

## 3. Locked Shared Contracts (Read Before Coding!)

Locking these names and payloads now lets all 4 members (**Kiên, Hưng, Hùng, Thịnh**) build and test independently without merge conflicts.

### A. Edge Impulse Model 1 — Vision (`driveguard-vision`, Owner: Kiên)
- **Input & Signals:** Webcam frames (`96x96` RGB/Grayscale MobileNetV2 INT8, plus optional eye-state / head-pose / lighting check if needed) streamed via USB webcam on UNO Q or laptop webcam bridge (`adb forward :8070`).
- **Exact Class Labels (4):**
  1. `alert` — face visible, eyes open, looking forward
  2. `drowsy` — eyes closed / heavy blink / yawning
  3. `ninja_lead` — face mask + dark sunglasses (or covered face → triggers IMU fallback)
  4. `no_driver` — empty seat / no rider present
- **Dataset & Validation Plan:**
  - Download ~300 images/class from Kaggle (*Driver Drowsiness Dataset* / *MRL Eye Dataset* for `alert` and `drowsy`).
  - **Mandatory:** Capture **30+ webcam photos per class from ALL 4 teammates** in room lighting, especially wearing real face masks + dark sunglasses for `ninja_lead`.
  - Develop and validate on laptop first (verify ARM/Docker FPS if using any landmark/MediaPipe pre-checks), then deliver model/module to **Hùng (C)** for UNO Q deployment.

### B. Edge Impulse Model 2 — IMU (`driveguard-imu`, Owner: Hưng)
- **Input:** Modulino Movement (`ax, ay, az, gx, gy, gz` at `50 Hz` or `100 Hz`, Window `1500 ms`, Stride `150–200 ms`, Spectral Analysis + Classifier)
- **Exact Class Labels (4–5 max):**
  1. `idle_parked` — stationary / engine off
  2. `normal_ride` — normal riding vibration, turns, pothole bumps, and negative anti-false-positive movements (`lắc đầu` / head shake, `gõ mũ` / helmet adjustment)
  3. `drowsy_nod` — forward/sideways micro-sleep head nod + recovery jerk
  4. `crash_impact` — sharp impact spike followed by tilt/stillness
  - *Team Decision Note:* Confirm with **Hùng (C)** & **Thịnh (D)** whether `gõ mũ` (helmet tap) is kept inside `normal_ride` as a negative sample or split out as a dedicated hands-free SOS-cancel gesture. Keep **2-stage crash verification** (high-G spike + ~2s post-impact tilt/stillness) as deterministic threshold logic in **System (Hùng)**.
- **Dataset Plan:**
  - Record **directly on our Modulino Movement** (4 teammates × 15–20 reps per class = ~15–20 minutes total) so orientation and sensitivity match the demo board 100%.

### C. `Bridge` RPC Contract (Python MPU ↔ Zephyr MCU, Owner: Hùng)
- **MCU provides (`Bridge.provide`):**
  - `set_led_state(state: str)` — accepted values: `"PARKED"`, `"ALERT"`, `"DROWSY"`, `"NINJA_IMU"`, `"CRASH_COUNTDOWN"`, `"SOS"`
  - `get_imu_sample()` *(or MCU streams IMU window/events to MPU via `Bridge.call("imu_sample", ...)`)* — keep the method name and JSON/CSV payload format identical in `python/main.py` and `sketch/sketch.ino`.

### D. Ports, Secrets & UNO Q Handover Rule
- **Single Deployment Owner:** **Hùng (C)** is the sole owner of `adb push` / Arduino App Lab deployment on the shared UNO Q so teammates never overwrite each other's files.
- **Ports (`app.yaml` + `adb forward`):**
  - `8070`: Laptop webcam/mic WebSocket stream into UNO Q
  - `8080`: Local Phone Cancel UI & Live Telemetry Dashboard
- **Secrets Hygiene (Zero Hardcoding!):**
  - Store `EI_API_KEY`, `TELEGRAM_BOT_TOKEN`, and `TELEGRAM_CHAT_ID` in **environment variables only**—never commit keys into `python/main.py`, `app.yaml`, or Git.
- **Mandatory UNO Q Workflow:**
  - Always edit locally under `ArduinoApps/<app_name>/`, push to `/home/arduino/ArduinoApps/<app_name>/` via `adb push`, and **always stop the app** (`adb shell arduino-app-cli app stop ...`) when finished testing so we start cleanly by pressing **Run** in Arduino App Lab.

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

## 4. Team Roles, Hardware Handover & Checklists

### Role Overview
| Member | Role | Core Ownership | Primary Interfaces |
| :--- | :--- | :--- | :--- |
| **Kiên** | **A. Camera & Vision ML** | Eye state, head pose, lighting check, `ninja_lead` detection, laptop/USB camera input, Tests 1–3 | Outputs `A → C` JSON + Vision model/module |
| **Hưng** | **B. Modulino IMU & Sensor ML** | Modulino data collection, Edge Impulse IMU model (`drowsy_nod`, `crash_impact`, `lắc đầu`, `gõ mũ`), Tests 4–5 | Outputs `B → C` JSON + `.eim` / IMU params |
| **Hùng** | **C. Core System & UNO Q Lead** | Single UNO Q deployment owner, Zephyr `sketch.ino` + LED Matrix + Bridge RPC, Python fusion state machine & 2-stage crash logic, full integration | Consumes `A`, `B`; calls `D` hooks (`update_state`, `trigger_sos`) |
| **Thịnh** | **D. Product, Web UI, Alarm, SOS & Pitch** | Phone Cancel UI & Dashboard (`:8080`), Audio wake-up alarm, Telegram SOS Bot + Offline Emergency Log, Mock Simulator, Rubric, Results Table (`Tests 1–5`), Slides, Demo Script & Props | Consumes `C → D` JSON; provides standalone UI + Notifier module |

> **1-Board Hardware Schedule (Avoid Contention):**
> 1. **Phase 1 (~20–30 min):** **Hưng (B)** holds the UNO Q + Modulino first to record IMU data with all 4 teammates and upload to Edge Impulse.
> 2. **Phase 2:** Board transfers to **Hùng (C)** as the **single deployment owner** (`adb push` / Arduino App Lab) for Zephyr sketch, Bridge RPC, and integration.
> 3. Meanwhile, **Kiên (A)** validates Vision on laptop, **Hưng (B)** trains/tunes IMU in browser, and **Thịnh (D)** builds & tests Web UI + Alarm + Telegram SOS against a **Mock State Simulator**.

### Role A — Kiên (Camera & Vision ML)
- [ ] Create Edge Impulse Vision project (`driveguard-vision`) with exact labels: `alert`, `drowsy`, `ninja_lead`, `no_driver`.
- [ ] Curate ~300 images/class from Kaggle (*Driver Drowsiness Dataset* / *MRL Eye*) + capture **30+ webcam photos/class from all 4 teammates** (including real mask + dark sunglasses for `ninja_lead`).
- [ ] Implement & validate eye state, head-pose, lighting handling, and `ninja_lead` occlusion detection on laptop first (confirm ARM/Docker FPS if using landmark pre-checks).
- [ ] Finalize camera stream path to UNO Q (USB webcam or laptop stream via `adb forward :8070`).
- [ ] Run **Tests 1, 2, 3**; export confusion matrix, F1-score, and latency metrics for Thịnh's results table & pitch slides.
- [ ] Deliver exported `.eim` / Python inference module conforming to the locked `A → C` JSON contract to **Hùng (C)** (do not push independently over Hùng's board files).

### Role B — Hưng (Modulino Movement IMU & Sensor ML)
- [ ] Hold UNO Q + Modulino first (~20–30 min) to collect IMU dataset across all 4 teammates (`idle_parked`, `normal_ride`, `drowsy_nod`, `crash_impact`, plus `lắc đầu` & `gõ mũ` per agreed class plan), then hand board to **Hùng (C)**.
- [ ] Train Edge Impulse IMU model (`driveguard-imu`, Spectral Analysis + Classifier) in browser and capture F1/latency metrics for slides.
- [ ] Confirm with **Hùng (C)** & **Thịnh (D)** whether `gõ mũ` is a negative anti-false-positive sample or a hands-free SOS-cancel trigger.
- [ ] Run **Tests 4, 5** (head-nod micro-sleep, pothole/head-shake/helmet-tap false-alarm check, crash impact) and share metrics with **Thịnh (D)**.
- [ ] Deliver exported `.eim` / IMU inference config conforming to the locked `B → C` JSON contract to **Hùng (C)**.

### Role C — Hùng (UNO Q Core System, Bridge RPC & Integration)
- [ ] Act as **single UNO Q deployment owner** (`adb push` / Arduino App Lab; always run `arduino-app-cli app stop` when done).
- [ ] Implement `sketch/sketch.ino` (`sketch/sketch.yaml` with `arduino:zephyr`):
  - Poll Modulino Movement over Qwiic/I2C at consistent `50–100 Hz`.
  - Implement `Bridge.provide("set_led_state", ...)` and non-blocking LED Matrix frames (`PARKED`, `ALERT`, `DROWSY`, `NINJA_IMU`, `CRASH_COUNTDOWN`, `SOS`) so IMU polling never stalls.
- [ ] Scaffold `ArduinoApps/driveguard-q/` (`app.yaml`, `python/main.py`) and implement the Python fusion state machine:
  - `alert` / `drowsy` → alarm + `set_led_state("DROWSY")`
  - `ninja_lead` detected → auto-switch to `NINJA_IMU` mode and monitor IMU `drowsy_nod`
  - Deterministic **2-stage crash verification** (high-G `crash_impact` spike + ~2s post-impact tilt/stillness) → 10-second `CRASH_COUNTDOWN`.
- [ ] Wire state updates and SOS trigger into **Thịnh's (D)** Web UI / Notifier module (`update_state(...)` / `trigger_sos(...)`) and lead end-to-end integration on UNO Q.

### Role D — Thịnh (Product, Web UI, Alarm, SOS & Pitch)
- [ ] Build **Phone Cancel UI & Live Telemetry Dashboard** on port `8080` showing live mode (`CAR` vs `NINJA_IMU`), model confidence, emergency log, countdown popup, and big **"I'M OK — CANCEL"** button.
- [ ] Implement **Audio Wake-Up Alarm** (browser/Web UI audio) and standalone **Telegram SOS Bot + Offline Local Emergency Log** Python module (using env vars `TELEGRAM_BOT_TOKEN` & `TELEGRAM_CHAT_ID` only—zero hardcoded secrets).
- [ ] Build a **Mock State Simulator** so Web UI, alarm, 10s countdown, and SOS flow can be tested immediately without waiting for hardware or ML models.
- [ ] Coordinate challenge rubric alignment, compile **Results Table (`Tests 1–5` from Kiên & Hưng)**, and build the **5-minute Pitch Deck**.
- [ ] Source stage props: **medical/cloth face mask**, **dark sunglasses**, **cap/helmet + Velcro/tape** for Modulino, and **secondary phone** for live Telegram + Cancel UI demo.
- [ ] Lead stress-testing (pothole false alarms, noisy room, offline Wi-Fi fallback), record a **60-second backup demo video**, and run **3 timed rehearsals** (`5:00` pitch + `3:00` demo + `4:00` Q&A).
- [ ] *(Stretch Goal if ahead of schedule)* Wire Day 1 Wake Word `"im_ok"` (or integrate B's `gõ mũ`) for hands-free glove-friendly crash cancellation.

### Agreed Test Plan (`Tests 1–5` → Results Table & Demo Verification)
| Test ID | Owner | Scenario / What It Verifies | Target Output for Results Table (`D`) |
| :--- | :--- | :--- | :--- |
| **Test 1** | **Kiên (A)** | Car Mode — Normal vs Drowsy (`alert` vs `drowsy`: closed eyes / yawn) | Precision / F1 / trigger latency |
| **Test 2** | **Kiên (A)** | Lighting & Head-Pose Robustness (glare, dim room, head turn) | False-positive / miss rate |
| **Test 3** | **Kiên (A)** | Ninja Lead Occlusion (`ninja_lead`: mask + dark sunglasses → `NINJA_IMU` trigger) | Detection accuracy & switch time |
| **Test 4** | **Hưng (B)** | IMU Micro-Sleep vs Anti-False-Positive (`drowsy_nod` vs `normal_ride` / potholes / `lắc đầu` / `gõ mũ`) | Nod recall & false-alarm rate |
| **Test 5** | **Hưng (B)** | Crash Detection & 2-Stage Filter (`crash_impact` + stillness vs sharp bump recovery) | Crash recall & pothole rejection rate |

---

## 5. Deadlines & Milestones

| Date & Time | Milestone | Deliverable / Exit Criteria |
| :--- | :--- | :--- |
| **Tue Dec 8, 16:30–17:00** | Hackathon Kick-off | Confirm official Qualcomm/FPT challenge alignment & judging criteria. |
| **Tue Dec 8, 18:00** | Contracts & Datasets Locked | Edge Impulse projects live; Kaggle subset + teammate webcam & Modulino recordings started. |
| **Tue Dec 8, 22:00** | **Milestone 1: Walking Skeleton** | `sketch.ino` + `python/main.py` talking over `Bridge`; mock states flip LED Matrix; v1 datasets uploaded. |
| **Wed Dec 9, 08:30–11:45** | FPT Software Sessions | Listen for judge priorities (*Edge Intelligence in Vehicle*, *IoT*, *Robotics*); refine pitch wording during breaks. |
| **Wed Dec 9, 13:30–15:00** | **Milestone 2: Live AI + Mentoring 1** | Both v1 Edge Impulse models running on UNO Q. Ask mentors: *"What would stop us from winning tomorrow?"* |
| **Wed Dec 9, 15:15–16:30** | **Milestone 3: Mentoring 2 & 16:30 Checkpoint** | 2-stage crash + 10s Phone Cancel UI + Telegram alert working end-to-end; QA audit passed. |
| **Wed Dec 9, 21:00** | **CODE FREEZE** | Final `adb push` verified, backup video recorded. **No risky firmware/model edits after 21:00!** |
| **Wed Dec 9, 21:00–22:00** | Rehearsals | **3 timed dry runs** (`5:00` pitch + `3:00` live demo + `4:00` Q&A). |
| **Thu Dec 10, 08:00–08:30** | Stage Setup | Plug in UNO Q, verify `adb forward`, Modulino I2C, webcam focus, phone UI, and Telegram. |
| **Thu Dec 10, 08:30–10:30** | **Final Pitching** | 12 minutes total: **5-min Presentation + 3-min Live Demo + 4-min Judge Q&A**. |

---

## 6. 3-Minute Live Demo Script & Stage Props

### Required Props Checklist (Pack Tonight!)
- [ ] Arduino UNO Q + USB-C data cable + Modulino Movement + Qwiic cable
- [ ] Cap / lightweight helmet + Velcro/tape to secure Modulino
- [ ] Face mask + dark sunglasses ("Ninja Lead" costume)
- [ ] Driver phone (for Cancel UI + receiving live Telegram SOS ping)
- [ ] Laptop (running webcam bridge + dashboard + audio alarm at max volume)

### Choreography (3 Minutes Sharp)
- **Act 1 — Car Mode (`0:00–0:45`):** Driver looks at webcam (`ALERT`, green/OK LED). Closes eyes for 2s (`DROWSY`) → loud alarm wakes driver + LED Matrix flashes `!`.
- **Act 2 — The "Ninja Lead" Motorbike Twist (`0:45–1:40`):** Rider puts on face mask + dark sunglasses live on stage. Vision detects `ninja_lead` → Dashboard automatically flips to **`NINJA LEAD MODE: IMU Fallback Active`**. Rider nods head with Modulino on cap/hand → alarm **still** catches micro-sleep without seeing eyes!
- **Act 3 — Crash False-Alarm Cancel + Real SOS (`1:40–3:00`):**
  1. Quick tap/jolt → `CRASH_COUNTDOWN` (10s) starts → rider taps **"I'M OK — CANCEL"** on phone → returns safely to `ALERT`.
  2. Hard impact + lay Modulino flat/still → 10s countdown hits `0` → LED Matrix locks blinking **`SOS`**, Offline Log records incident, and **real Telegram SOS message** pops up on teammate's phone in front of the judges.

---

## 7. Judge Q&A Cheat Sheet (4 Minutes)

1. **"How do you prevent false crash alerts on bumpy Vietnamese roads / potholes?"**  
   → **2-stage verification** (high-G impact spike + 2 seconds of post-impact tilt/stillness) **plus** the **10-second driver cancel window** (and optional voice `"I'm OK"` for gloved riders).
2. **"Why not just use a smartphone app instead of Arduino UNO Q?"**  
   → Smartphones mounted on Vietnamese motorbikes overheat in direct sun and drain battery running continuous camera + ML. The **Arduino UNO Q** splits work cleanly: the low-power **STM32 MCU** handles deterministic IMU polling and LED feedback, while the **Qualcomm Dragonwing MPU** runs Edge Impulse inference locally.
3. **"What happens if a crash happens in a mountain pass with zero 4G/Wi-Fi?"**  
   → All AI inference, drowsiness alarms, and crash detection run **100% offline on the UNO Q** (zero cloud latency). Only the final emergency dispatch needs connectivity—in production, the UNO Q hands off via BLE/GSM/SMS fallback, simulated in our prototype via Telegram + local Emergency Log.
4. **"Why switch to IMU instead of trying to see through sunglasses with IR cameras?"**  
   → Standard dashcams/phone cams cannot see through dark UV-blocking sunglasses, and IR cameras add hardware cost and struggle in bright outdoor sunlight. **Occlusion-aware sensor fusion** solves the real-world Ninja Lead constraint using the IMU sensor already in our kit.
