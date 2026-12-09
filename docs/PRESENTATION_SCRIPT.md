# DriveGuard Q — Day 4 Presentation Script & Canva Slide Blueprint

> **Format (Thu Dec 10, 08:30–10:30):** **12 Minutes Total** = **5:00 Presentation** + **3:00 Live Demo** + **4:00 Judge Q&A**  
> **Canva Deck Link:** `https://www.canva.com/design/DAHdObXhhRc/dimZXaErgABiMSLS0tKxLQ/edit`

---

## Part 1 — Canva Slide-by-Slide Update Blueprint

Use these exact updates when editing the Canva deck so every number, architecture diagram, and role credit matches the verified codebase and Git commit logs.

### Slide 1 — Title Slide (`0:00–0:20`)
- **Title:** **DriveGuard Q — Ninja Lead Edition**
- **Subtitle:** Offline-First, Occlusion-Aware Physical Edge AI Co-Pilot for Cars & Vietnamese Motorbikes
- **Footer:** Swinburne–Qualcomm Winter Bootcamp 2026 | Team: Kiên, Hùng, Hưng, Thịnh | Arduino UNO Q + Modulino Movement

### Slide 2 — The Problem & Vietnam "Ninja Lead" Insight (`0:20–1:00`)
- **Headline:** *Why Standard Driver Monitoring Fails on Vietnamese Roads*
- **3 Bullet Points:**
  1. Drowsiness & micro-sleep cause fatal highway and late-night motorbike crashes—and riders frequently ride solo without anyone to wake them.
  2. **The "Ninja Lead" Blind Spot:** In Vietnam, motorbike riders wear **face masks, UV dark sunglasses, and helmets** against sun and dust—hiding eyes and mouth from every camera-only AI detector.
  3. **Smartphone Apps Fail Outdoors:** Dash-mounted phones overheat in tropical sun, drain battery, and depend on 4G/cloud latency for crash alerts.

### Slide 3 — Our Solution: Occlusion-Aware Dual-Modality Safety (`1:00–1:40`)
- **Headline:** *Never Guess Behind Sunglasses — Switch Modalities Automatically*
- **3 Core Pillars:**
  1. **Car / Normal Mode (Vision-First):** 4-model **ONNX Runtime** pipeline detects eye closure (`≥ 1.5 s` → `DROWSY`) and `LOOK_AWAY` (`2.0 s`), triggering an instant audio alarm + UNO Q LED Matrix `!`.
  2. **"Ninja Lead" Mode (Automatic IMU Fallback):** Detecting dark sunglasses, covered face, low light, or camera loss flips seamlessly to **`NINJA_IMU`** using the 50 Hz **Modulino Movement IMU** for head-nod micro-sleep detection.
  3. **2-Stage Anti-Pothole Crash → 10 s Cancel → Offline-Safe SOS:** High-G impact (`≥ 2.8 g`) + post-impact tilt (`≥ 45°`) + `2.0 s` stillness starts a 10 s `/phone` cancel countdown before blinking `SOS`, saving locally, and sending Telegram SOS (with optional phone GPS location).

### Slide 4 — Dual-Brain Arduino UNO Q Architecture (`1:40–2:30`)
- **Headline:** *Real-Time Split Between STM32 MCU & Qualcomm Dragonwing MPU*
- **Diagram Callouts (verify labels match code):**
  - **STM32 Zephyr MCU (`sketch.ino`):** Polls **Modulino Movement** over Qwiic (`Wire1`) at deterministic **50 Hz** (`ax..gz` in `g` & `deg/s`, with non-blocking Qwiic auto-reconnect) and drives the **8×13 LED Matrix** (`PARKED`, `ALERT`, `LOOK_AWAY`, `DROWSY`, `NINJA_IMU`, `CRASH_COUNTDOWN`, `SOS`) via `Arduino_RouterBridge`.
  - **Qualcomm Dragonwing Linux MPU (`python/main.py`):** Runs `MultiSourceCamera` (auto-switching Dashboard Browser Cam / Laptop Webcam `:8070` ↔ HTTPS Phone Camera `:8443` + `/api/camera/preview.jpg`), `VisionService` (4 ONNX models), Gravity-Aligned `HeuristicImuClassifier` (with optional `.eim` slot), `FusionEngine` + `CrashDetector`, and zero-dependency `DriveGuardServer` (`:8080` / `:8443`).
  - **100% Offline Inference:** Zero cloud dependency for detection, alarms, and `data/emergency_log.jsonl`.

### Slide 5 — Vision Pipeline & Measured Benchmarks (`2:30–3:15`)
- **Headline:** *4-Model ONNX Vision Pipeline + Real Occlusion Metrics (Tests 1–3)*
- **Pipeline Box:** `detector.onnx` (MediaPipe face) → `face_landmark.onnx` (468-pt mesh, `192×192`) → `eye_state.onnx` (custom `64×32` open/closed/covered) + `person.onnx` (YOLO26n fallback for `no_driver` vs `ninja_lead`).
- **Key Verified Metrics (from `results/eye_state.json`, `results/camera_results.csv`, `docs/RESULTS_TABLE.md`):**
  - **CEW Held-Out Eye State (unseen subjects):** **98.6%** closed recall (`219/222`), **97.0%** open accuracy (`227/234`), **0.9968 AUC**.
  - **ONNX vs. MediaPipe Parity:** **99.956%** eye-state agreement (`4,493/4,495` frames; **100%** in dark & dim).
  - **Ninja Lead Sunglasses Detection:** **93.4%** on unseen real-sunglasses photos (`71/76`); **24/24** occlusion clips switched (`0.72 s` median sunglasses, `1.53 s` mask + sunglasses).
  - **Low False-Trigger Rate:** `0.7%` wrong `ninja_lead` frames across 2,318 bright/dim/dark clip frames.

### Slide 6 — Gravity-Aligned IMU Fusion & Anti-Pothole Logic (`3:15–4:00`)
- **Headline:** *Solving Head-Turns & Hanoi Potholes Without Black-Box Guesswork*
- **Left Column — Micro-Sleep Head-Nod (`HeuristicImuClassifier`):**
  - Aligns gyro vectors to the live **gravity vector** so it works regardless of helmet/cap mounting tilt.
  - Detects `drowsy_nod` (`≥ 22°` tilt, `≥ 60 deg/s` tilt gyro, `≥ 200 ms`, `≤ 2` sign flips, 2-window confirm).
  - **Explicitly Rejects:** Left/right shoulder-check head turns (yaw energy), rapid head shakes, hard braking, and `< 200 ms` glances.
- **Right Column — 2-Stage Anti-Pothole Filter (`CrashDetector`):**
  - **Stage 1:** Spike `|a| ≥ 2.8 g`.
  - **Stage 2:** Must stay still `2.0 s` **AND** tilted `≥ 45°` (or extreme `≥ 6.5 g` frontal impact).
  - **Upright-Stop Rejection:** Hitting a pothole and braking upright is rejected at `1.5 s`—zero false SOS.

### Slide 7 — Product UX, Fail-Safes & Verification (`4:00–4:30`)
- **Headline:** *Built for Stage Reliability & Real-World Emergencies*
- **Highlights:**
  - **Light-Theme 2-Column English Dashboard (`:8080`):** Live `Focus` / safety state, confidence, live **8×13 LED Matrix mirror**, auto-starting **Live Camera preview**, event log, and browser wake-up audio alarm.
  - **HTTPS Phone Companion (`:8443/phone`):** Serves as an **auto-switching backup camera**, **opt-in GPS location sharer** (with Google Maps link in Telegram SOS), and the driver's **10 s "I'm OK · Cancel SOS" button**.
  - **Offline Fail-Safe & Anti-Spam:** Even with zero Wi-Fi/4G, LED locks `SOS` and appends to `data/emergency_log.jsonl`; when online, fires live **Telegram SOS** (60 s cooldown on real alerts, instant on Test SOS).
  - **Automated Verification:** **75/75 automated tests passing** (`33` IMU/fusion + `13` UI/HTTPS/GPS/SOS + `12` camera/FPS/`LOOK_AWAY` LED + `13` vision rules + `4` Node browser tests).

### Slide 8 — Team Roles & Contributions (`4:30–4:45`)
*(Matches actual Git commit history — keep clean and factual)*
- **Kiên (Role A — Vision ML, Layout & Telegram Throttle):** 4-model ONNX Runtime pipeline, `VisionService`, `:8070` webcam stream, Tests 1–3 benchmarks, 2-column dashboard layout, auto-start browser cam, English `"Focus"` UI & 60 s Telegram cooldown (`4` commits).
- **Hùng (Role C — UNO Q Core, Firmware, Board Tests & Light UI):** STM32 Zephyr 50 Hz IMU & LED Matrix firmware (`LOOK_AWAY` LED), `Bridge` RPC, `VisionFpsMeter`, `main.py` / `fusion.py` / `deploy_unoq.ps1` / `record_imu.py`, light-theme dashboard/`/phone` UI redesign & `has_state`/`sensor_fields` tracking (`7` commits).
- **Hưng (Live Camera Preview, Phone GPS SOS & Hardware Support):** Main dashboard live camera preview (`/api/camera/preview.jpg`), opt-in `/phone` GPS location sharing for Telegram SOS, `test_browser_camera.cjs`, `test_main_camera.py` & stage props (`2` commits).
- **Thịnh (Role D + B — Product UI, HTTPS, IMU Fusion & Deploy):** Stdlib server + 8×13 mirror, `/phone` HTTPS camera & cancel UI, Telegram/offline SOS, UNO Q deploy/pin fixes, gravity-aligned IMU head-turn/pothole fusion, `phone.html` merge cleanup & pitch (`11+` commits).

### Slide 9 — Impact, Cost & Roadmap (`4:45–5:00`)
- **Headline:** *Accessible Edge AI Safety for 70M+ Motorbikes in Vietnam*
- **Points:** Runs completely offline on low-cost MCU+MPU hardware; next steps include helmet/handlebar enclosure, BLE-to-SMS cellular handoff for dead zones, and optional Edge Impulse `.eim` personalization (`DRIVEGUARD_IMU_EIM`).

---

## Part 2 — 5-Minute Spoken Presentation Script (`0:00–5:00`)

*(Target pace: ~135 words/minute ≈ 675 words total. Suggested split: Thịnh opens/closes + Product/IMU, Kiên covers Vision ML, Hùng covers UNO Q architecture, Hưng handles live props/demo handoff — adjust if one presenter delivers all 5 minutes.)*

### `[0:00–0:20]` Slide 1 — Hook & Title *(Speaker: Thịnh)*
> "Good morning, judges. In Vietnam, more than 70 million motorbikes share the road every day—and rider fatigue causes thousands of preventable crashes. We built **DriveGuard Q: Ninja Lead Edition**, an offline-first, occlusion-aware Physical Edge AI co-pilot running on the **Arduino UNO Q**."

### `[0:20–1:00]` Slide 2 — The Problem & "Ninja Lead" Insight *(Speaker: Thịnh)*
> "Standard driver-monitoring systems assume the camera can always see your eyes. On Vietnamese roads, that assumption breaks immediately. Riders wear face masks, helmets, and dark UV sunglasses—the iconic 'Ninja Lead' outfit—completely hiding their eyes from any camera. Meanwhile, mounting a smartphone on handlebars in direct tropical sun leads to overheating, battery drain, and cloud latency when a crash happens in a mountain dead zone."

### `[1:00–1:40]` Slide 3 — Our Solution *(Speaker: Thịnh)*
> "DriveGuard Q solves this with **occlusion-aware modality switching**. In a car or with a clear face, our local vision pipeline tracks eye closure and wakes you up with an alarm and LED warning. The moment you put on dark sunglasses or enter a dark tunnel, DriveGuard Q doesn't guess blindly—it automatically hands drowsiness monitoring over to a 50 Hz **Modulino Movement IMU** on your helmet or cap. And if a crash happens, a two-stage anti-pothole filter triggers a 10-second cancel countdown before alerting emergency contacts."

### `[1:40–2:30]` Slide 4 — Dual-Brain UNO Q Architecture *(Speaker: Hùng)*
> "To make this deterministic and sun-proof, we split the workload across the **Arduino UNO Q's dual brains**. On the low-power **STM32 Zephyr MCU**, our firmware polls the Modulino 6-axis IMU over Qwiic at a strict 50 Hz—with non-blocking auto-reconnect—and renders real-time warnings and countdowns on the onboard **8×13 LED Matrix**. Over `Arduino_RouterBridge`, samples stream to the **Qualcomm Dragonwing Linux MPU**, which runs our ONNX vision pipeline, IMU classifier, fusion state machine, and local web server completely offline."

### `[2:30–3:15]` Slide 5 — Vision Pipeline & Benchmarks *(Speaker: Kiên)*
> "For vision, we built a lightweight **4-model ONNX Runtime pipeline**: MediaPipe face detection and 468-point landmarks, our custom `64×32` eye-state classifier, and a YOLO26n person detector to tell an empty seat apart from a covered rider. On unseen subjects in the CEW benchmark, it achieves **98.6% closed-eye recall** and **97.0% open-eye accuracy** with **0.9968 AUC**, matching MediaPipe at **99.956% agreement**. On real sunglasses photos, it catches occlusion **93.4%** of the time and switches all 24 test clips to IMU mode in under 1.6 seconds."

### `[3:15–4:00]` Slide 6 — Gravity-Aligned IMU & Anti-Pothole Logic *(Speaker: Thịnh)*
> "Once in Ninja Lead mode, a naive accelerometer triggers false alarms every time a rider checks their mirrors or hits a Hanoi pothole. So we built a **gravity-aligned kinematics classifier**: by projecting gyroscope motion onto the live gravity vector, our system separates pitch-and-roll micro-sleep head nods from yaw shoulder-checks, rapid head shakes, and hard braking—regardless of how the sensor is tilted on a helmet. For crashes, a spike above `2.8 g` must be followed by **45-degree tilt and 2 seconds of stillness**. If you hit a pothole and brake upright, the system rejects it in `1.5` seconds."

### `[4:00–4:45]` Slide 7 & 8 — Product UX, Verification & Team *(Speaker: Thịnh)*
> "Every component is backed by fail-safes: our 2-column dashboard shows live camera preview alongside the real-time **8×13 LED Matrix mirror**, and our **HTTPS `/phone` web app** works as an auto-switching backup camera, an opt-in GPS locator, and a one-tap **'I'm OK · Cancel SOS'** screen. Even if stage Wi-Fi dies, confirmed crashes lock `SOS` on the hardware LED and write to our offline emergency log before dispatching a rate-limited Telegram alert with a Google Maps pin. Across the codebase, **75 out of 75 automated tests** pass."

### `[4:45–5:00]` Slide 9 — Transition to Live Demo *(Speaker: Thịnh)*
> "Instead of showing more slides, let's prove it live on the Arduino UNO Q in three acts: Car Mode, the Ninja Lead switch, and our anti-pothole crash countdown. Let's switch to the live system."

---

## Part 3 — 3-Minute Live Demo Script & Choreography (`0:00–3:00`)

### Pre-Stage Checklist (Before Walking Up)
1. UNO Q plugged in via USB-C; `.\ArduinoApps\deploy_unoq.ps1 forward` active (`8070`, `8071`, `8080`, `8443`).
2. Dashboard `http://localhost:8080` open full-screen on projector (browser camera auto-starts in the right-hand **Live camera** card, or run `laptop_camera.py`); click **Enable alarm** with laptop audio at **100%**.
3. Demo phone open to `https://<ip>:8443/phone` (**Share location for SOS** enabled if demonstrating live GPS Maps link) + Telegram chat visible for judges.
4. Props ready on table: **face mask**, **dark sunglasses**, **cap/helmet with Modulino Movement mounted**.

### Act 1 — Car Mode: Vision Drowsiness (`0:00–0:45`)
- **Action:** Driver sits in front of camera looking forward (dashboard shows **`Focus`** with green `Normal` badge, LED Matrix shows `OK`, live camera preview visible on right).
- **Narration:** *"First, Car Mode. Our ONNX vision pipeline sees my eyes are open—status is **Focus**. Now I close my eyes for 1.5 seconds..."*
- **Action:** Close eyes for ~2 seconds → dashboard flips to **`Drowsy`** (`DROWSY`), browser alarm sounds, UNO Q 8×13 LED Matrix & dashboard mirror flash **`!`**.
- **Narration:** *"Instant wake-up alarm and hardware LED warning—zero cloud round-trip."* Open eyes → returns to **`Focus`**.

### Act 2 — The "Ninja Lead" Motorbike Twist (`0:45–1:40`)
- **Action:** Put on **face mask + dark sunglasses** + cap with Modulino Movement live in front of judges.
- **Narration:** *"Now, Vietnam rush hour—full Ninja Lead gear. Standard cameras are blind behind dark UV sunglasses."*
- **Expected Result:** Within ~1.5 s, Vision outputs `ninja_lead` → dashboard switches to **`Limited vision`** (`NINJA_IMU`, LED Matrix shows `IMU`).
- **Action (Anti-False-Positive):** Turn head left and right (checking traffic) and shake head briskly.
- **Narration:** *"Checking mirrors left and right—zero false alarm, because yaw rotation is filtered relative to gravity."*
- **Action (True Micro-Sleep):** Drop head slowly forward/sideways (`≥ 22°` nod) twice.
- **Expected Result:** `drowsy_nod` confirmed → **wake-up alarm fires with zero eye visibility**.

### Act 3 — Anti-Pothole + Cancel + Real SOS (`1:40–3:00`)
- **Beat 3A — Pothole Rejection (`1:40–2:05`):** Give the cap/Modulino a sharp vertical bump while keeping it **upright** and moving/stopping upright.
  - **Narration:** *"Next, a Hanoi pothole—sharp impact spike, but we stay upright. Within 1.5 seconds, our 2-stage filter rejects it as a pothole. Zero countdown, zero false SOS."*
- **Beat 3B — Tilted Crash + Phone Cancel (`2:05–2:30`):** Strike/jolt the Modulino and tilt it sideways (`≥ 45°`) for 2 seconds → **`SOS countdown`** (`CRASH_COUNTDOWN`, `10..9..8`) starts on UNO Q LED Matrix, dashboard mirror, and `/phone`.
  - **Narration:** *"Now a real tip-over impact: 10-second cancel countdown opens on the rider's phone. If I'm fine, one tap on **I'm OK · Cancel SOS** aborts the alert."* Tap button → state safely returns, **0** SOS sent.
- **Beat 3C — Uncancelled Real SOS (`2:30–3:00`):** Trigger tilted impact + lay Modulino flat/still 2 seconds → let countdown reach `0`.
  - **Expected Result:** UNO Q LED Matrix & mirror lock on blinking **`SOS`**, offline `data/emergency_log.jsonl` logs the incident in the **Safety log** table, and a **live Telegram SOS message** (including the phone's Google Maps GPS pin if shared) pops up on the demo phone in front of the judges.
  - **Closing line:** *"Local edge AI inference, hardware LED lock, offline emergency log, and live family SOS—ready for Vietnamese roads. Thank you, judges!"*

### Demo Fail-Safe Matrix (Never Panic on Stage)
- **Laptop webcam freezes/glitches:** Open `https://<ip>:8443/phone` on the phone and tap **Start camera**—`MultiSourceCamera` switches to the phone feed automatically.
- **Stage Wi-Fi drops before Telegram:** Point straight to the **Safety log** table + blinking `SOS` on the UNO Q LED Matrix—that proves our offline-first claim live.
- **Board/cable disconnects:** Run `python ArduinoApps/driveguard-q/tools/feed_sensors.py` or play the pre-recorded 60 s backup video.

---

## Part 4 — 4-Minute Judge Q&A Playbook

1. **"How do you prevent false crash alerts on bumpy Vietnamese roads or potholes?"**  
   → *"Three layers: Stage 1 needs a `≥ 2.8 g` spike; Stage 2 requires both `≥ 45°` post-impact tilt and `2.0 s` continuous stillness—stopping upright after a bump is explicitly rejected at `1.5 s`; and even after confirmation, the driver gets a 10-second `/phone` cancel window."*
2. **"Why use Arduino UNO Q instead of just running an app on a smartphone?"**  
   → *"Handlebar-mounted phones overheat in direct Vietnamese sun and drain battery running continuous vision and IMU ML. UNO Q gives us deterministic 50 Hz real-time I2C and LED control on the STM32 MCU while offloading local ONNX vision and sensor fusion to the Qualcomm Dragonwing MPU."*
3. **"What happens if a rider crashes in a mountain pass with zero 4G or Wi-Fi?"**  
   → *"Detection, alarms, and 2-stage crash verification are 100% offline on the UNO Q. Every confirmed SOS locks the hardware LED and writes to `data/emergency_log.jsonl` locally; when signal returns or via paired phone, Telegram sends the alert with GPS coordinates."*
4. **"Why fall back to an IMU instead of using an infrared (IR) camera to see through sunglasses?"**  
   → *"UV-coated dark sunglasses still block or attenuate consumer cameras, and active IR illuminators add BOM cost and struggle in bright outdoor sunlight. Sensor fusion with the Modulino IMU already in our kit solves occlusion cleanly at zero extra optical cost."*
5. **"Why use gravity-aligned kinematics for the IMU instead of an end-to-end black-box neural net?"**  
   → *"Projecting angular velocity onto the live gravity vector makes pitch/roll micro-sleep nods invariant to how a rider tilts their cap or helmet, while cleanly rejecting yaw left/right mirror checks. It also keeps `DRIVEGUARD_IMU_EIM` ready as a drop-in hook if personalized Edge Impulse `.eim` models are added later."*
6. **"What are your measured accuracies and test coverage right now?"**  
   → *"On held-out CEW unseen subjects, our ONNX eye model achieves `98.6%` closed-eye recall, `97.0%` open accuracy, and `0.9968` AUC, with `99.956%` agreement against MediaPipe and `93.4%` real sunglasses detection. Our fusion, head-turn rejection, pothole filter, camera/FPS/LED integration, and HTTPS/GPS/SOS server are covered by `75/75` passing automated tests."*
