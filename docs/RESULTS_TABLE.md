# DriveGuard Q — Verification & Results Table (`Tests 1–5`)

> **Owners:** **Kiên (Tests 1–3 Vision)**, **Hùng & Thịnh (Tests 4–5 IMU Fusion & Crash Logic)**, **Hưng (Browser Camera & Phone GPS SOS Tests)**  
> **Automated Suites Verified:**  
> - `python -m unittest tests/test_fusion.py tests/test_driveguard_ui.py -v` → **42/42 passing** (`tests/test_fusion.py`: 29, `tests/test_driveguard_ui.py`: 13)  
> - `node --test tests/test_browser_camera.cjs` → **4/4 passing** (camera permissions/switching + phone GPS opt-in/expiry/revocation)  
> - `tests/test_main_camera.py`: **2/2** `CameraPreviewTests` pass on `main` (the remaining 9 `VisionFpsMeter` / `LOOK_AWAY` LED tests target Hùng's `origin/main` branch `a73b790`/`04ef979` prior to unification).

---

## 1. Model, Sensor & Fusion Verification (`Tests 1–5`)

| Test ID | Owner | Scenario | Dataset / Trials | Accuracy / F1 / Coverage | False-Alarm Rate | Avg Latency | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Test 1** | **Kiên (A)** | Car Mode (`alert` vs `drowsy`: closed eyes; yawning not covered) | CEW held-out photos: `222` closed, `234` open (unseen subjects). Live team test: *TBD* | Closed `219/222` (**98.6%**), open `227/234` (**97.0%**), AUC **0.9968** | `4/234` open eyes called closed | Triggers after **1.5 s** closed, by design. UNO Q board FPS: *TBD* | `[~]` |
| **Test 2** | **Kiên (A)** | Lighting & Head-Pose Robustness (glare, dim light, head turn) + ONNX parity | `24` recorded clips, `4` people (`3` in training), bright / dim / dark, `2,318` frames at 10 FPS; ONNX vs MediaPipe parity across `17,740` frames (`4,495` classified) | ONNX vs MediaPipe eye agreement: **99.956%** (`4,493/4,495`; `100.0%` in dark & dim) | `drowsy` in `1/24` clips (laughing with eyes shut); wrong `ninja_lead` in **0.7%** of frames | UNO Q board FPS: *TBD* | `[~]` |
| **Test 3** | **Kiên (A)** | Ninja Lead Occlusion (`ninja_lead` mask + dark sunglasses → `NINJA_IMU`) | `76` photos with real sunglasses (unseen subjects); `24` clips with glasses & mask drawn on. Live props: *TBD* | Real sunglasses `71/76` (**93.4%**); drawn clips switched **24/24** | `21/4,039` photos without sunglasses called covered | Median switch on drawn clips: **0.72 s** sunglasses, **1.53 s** mask + sunglasses | `[~]` |
| **Test 4** | **Hùng (C) & Thịnh (D+B)** *(props: Hưng)* | IMU Micro-Sleep vs Anti-False-Positive (`drowsy_nod` vs `normal_ride`, head turns, `lắc đầu`, hard brake, `<200 ms` glance) | Automated deterministic suite (`tests/test_fusion.py`: `7` classifier tests + `12` mode/drowsiness tests). Live board trials: *TBD* | **19/19** automated tests pass (detects flat & tilted-mount `drowsy_nod`; `2`-window confirmation) | **0** false alarms in unit suite across left/right head turns, rapid head shakes, hard braking, and `<200 ms` glances | `1500 ms` window / `200 ms` stride at `50 Hz`; 2-window confirmation. Live trials: *TBD* | `[~]` |
| **Test 5** | **Hùng (C) & Thịnh (D+B)** *(props: Hưng)* | Crash Detection & 2-Stage Anti-Pothole Filter (`≥ 2.8 g` spike + `≥ 45°` tilt + `2.0 s` stillness vs upright pothole stop & continued ride) | Automated deterministic suite (`tests/test_fusion.py`: `10` crash/pothole tests). Live board trials: *TBD* | **10/10** automated tests pass (confirms tilt+stillness crash & `≥ 6.5 g` severe frontal override; latches `CRASH_COUNTDOWN`) | **0** false crash triggers across pothole+motion, pothole+upright-stop (`1.5 s` reject), and parked-bump tests | `0.3 s` settle + `2.0 s` stillness verify (`~2.3 s` post-impact). Live trials: *TBD* | `[~]` |

---

## 2. End-to-End System & Demo Verification

| Check | Owner | Expected Behavior | Measured Result | Status |
| :--- | :--- | :--- | :--- | :--- |
| **Car Wake-Up Alarm** | Kiên + Hùng + Thịnh | `DROWSY` triggers LED Matrix warning + browser audio alarm | Verified `LOOK_AWAY` / `drowsy` state push & frame normalization in `test_8_unoq_main_look_away_and_frame_normalization`; pending live stage run | `[~]` |
| **Ninja Lead Auto-Switch & Multi-Camera** | Kiên + Hùng + Hưng + Thịnh | Putting on mask + sunglasses switches to `NINJA_IMU`; HTTPS `/phone` (`:8443`), dashboard auto-cam (`laptop-browser`), & laptop (`:8070`) auto-switch + render preview | Verified `test_10_multisource_camera_auto_switch`, `test_9_frame_upload_and_https_server`, `CameraPreviewTests` (`2/2`), & `test_browser_camera.cjs` (`4/4`) | `[~]` |
| **8×13 LED Matrix Mirror & State Tracking UI** | Hùng + Thịnh + Kiên | Light-theme 2-column dashboard renders live 8×13 LED mirror, `"Focus"` label for `ALERT`, and hides stale defaults via `has_state` / `sensor_fields` | Verified in `test_11_imu_events_and_full_fusion_ui` & `test_ui_distinguishes_sensor_reports_from_startup_defaults` (`13/13` UI tests pass) | `[~]` |
| **Crash False-Alarm Cancel** | Hùng + Thịnh | `10 s` countdown opens on `/phone`; tapping **"I'm OK · Cancel SOS"** stops SOS and writes **0** SOS alerts | Verified in `test_4_cancel_restores_ninja_imu_and_skips_sos_log`; pending live board run | `[~]` |
| **SOS + Telegram Delivery, Cooldown & GPS Location** | Hưng + Kiên + Thịnh | Uncancelled `10 s` countdown locks LED `SOS`, logs once, attaches opt-in phone GPS Maps link, and rate-limits real Telegram alerts (`60 s`) | Verified in `test_5_uncancelled_countdown_reaches_sos_and_logs_once`, `test_phone_location_is_fresh_private_and_revocable`, & `test_browser_camera.cjs` | `[~]` |
| **Offline Wi-Fi Fail-Safe** | Thịnh | With Wi-Fi disconnected, SOS still locks LED `SOS` and saves incident to `data/emergency_log.jsonl` | Verified in `test_1_offline_emergency_log_and_notifier`; pending stage test | `[~]` |
