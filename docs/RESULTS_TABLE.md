# DriveGuard Q — Verification & Results Table (`Tests 1–5`)

> **Owners:** **Kiên (Tests 1–3)**, **Hưng (Tests 4–5)**, **Hùng & Thịnh (End-to-End Integration)**  
> Fill in measured values after each test run so metrics transfer directly into the Day 4 pitch slides.

---

## 1. Model & Sensor Verification (`Tests 1–5`)

| Test ID | Owner | Scenario | Dataset / Trials | Accuracy / F1 | False-Alarm Rate | Avg Latency | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Test 1** | **Kiên (A)** | Car Mode (`alert` vs `drowsy`: closed eyes; yawning not covered) | Photos: 222 closed, 234 open (CEW, people not in training). Live team test: *TBD* | Closed 219/222 (98.6%), open 227/234 (97.0%), AUC 0.997 | 4/234 open eyes called closed | Triggers after 1.5 s closed, by design. UNO Q: *TBD* ms | `[ ]` |
| **Test 2** | **Kiên (A)** | Lighting & Head-Pose Robustness (glare, dim light, head turn) | 24 recorded clips, 4 people (3 of them also in training), bright / dim / dark, 2,318 frames at 10 FPS. Glare and live test: *TBD* | *TBD* | `drowsy` in 1/24 clips (laughing with eyes shut); wrong `ninja_lead` in 0.7% of frames | UNO Q: *TBD* ms | `[ ]` |
| **Test 3** | **Kiên (A)** | Ninja Lead Occlusion (`ninja_lead` mask + dark sunglasses → `NINJA_IMU`) | 76 photos with real sunglasses (people not in training); 24 clips with glasses and mask **drawn on**. Real props, live: *TBD* | Real sunglasses 71/76 (93.4%); drawn clips switched 24/24 | 21/4,039 photos without sunglasses called covered | Median switch on drawn clips: 0.7 s sunglasses, 1.5 s mask + sunglasses | `[ ]` |
| **Test 4** | **Hưng (B)** | IMU Micro-Sleep vs Anti-False-Positive (`drowsy_nod` vs `normal_ride`, potholes, `lắc đầu`, `gõ mũ`) | *TBD* | *TBD* | *TBD* | *TBD* ms | `[ ]` |
| **Test 5** | **Hưng (B)** | Crash Detection & 2-Stage Filter (`crash_impact` + 2s stillness vs sharp pothole bounce) | *TBD* | *TBD* | *TBD* | *TBD* ms | `[ ]` |

---

## 2. End-to-End System & Demo Verification

| Check | Owner | Expected Behavior | Measured Result | Status |
| :--- | :--- | :--- | :--- | :--- |
| **Car Wake-Up Alarm** | Hùng + Thịnh | `DROWSY` triggers LED Matrix warning + browser audio alarm | *TBD* | `[ ]` |
| **Ninja Lead Auto-Switch** | Kiên + Hùng | Putting on mask + sunglasses switches dashboard to `NINJA_IMU` | *TBD* | `[ ]` |
| **Crash False-Alarm Cancel** | Hùng + Thịnh | 10s countdown opens on `/phone`; tapping **"I'M OK — CANCEL"** stops SOS and writes **0** SOS alerts | Laptop sensor simulation restored `NINJA_IMU` and wrote 0 entries. Mock HTTP cancel also wrote 0. Physical phone and board trial pending. | `[ ]` |
| **SOS + Telegram Delivery** | Thịnh | Uncancelled 10s countdown locks LED `SOS`, logs incident, and sends Telegram alert | *TBD* | `[ ]` |
| **Offline Wi-Fi Fail-Safe** | Thịnh | With Wi-Fi disconnected, SOS still locks LED `SOS` and saves incident to `data/emergency_log.jsonl` | Laptop sensor simulation and mock HTTP each reached `SOS` after the full countdown and wrote one offline entry. Board LED and disconnected-Wi-Fi trial pending. | `[ ]` |
