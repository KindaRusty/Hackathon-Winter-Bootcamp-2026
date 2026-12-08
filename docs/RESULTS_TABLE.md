# DriveGuard Q — Verification & Results Table (`Tests 1–5`)

> **Owners:** **Kiên (Tests 1–3)**, **Hưng (Tests 4–5)**, **Hùng & Thịnh (End-to-End Integration)**  
> Fill in measured values after each test run so metrics transfer directly into the Day 4 pitch slides.

---

## 1. Model & Sensor Verification (`Tests 1–5`)

| Test ID | Owner | Scenario | Dataset / Trials | Accuracy / F1 | False-Alarm Rate | Avg Latency | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Test 1** | **Kiên (A)** | Car Mode (`alert` vs `drowsy`: closed eyes / yawn) | *TBD* | *TBD* | *TBD* | *TBD* ms | `[ ]` |
| **Test 2** | **Kiên (A)** | Lighting & Head-Pose Robustness (glare, dim light, head turn) | *TBD* | *TBD* | *TBD* | *TBD* ms | `[ ]` |
| **Test 3** | **Kiên (A)** | Ninja Lead Occlusion (`ninja_lead` mask + dark sunglasses → `NINJA_IMU`) | *TBD* | *TBD* | *TBD* | *TBD* ms | `[ ]` |
| **Test 4** | **Hưng (B)** | IMU Micro-Sleep vs Anti-False-Positive (`drowsy_nod` vs `normal_ride`, potholes, `lắc đầu`, `gõ mũ`) | *TBD* | *TBD* | *TBD* | *TBD* ms | `[ ]` |
| **Test 5** | **Hưng (B)** | Crash Detection & 2-Stage Filter (`crash_impact` + 2s stillness vs sharp pothole bounce) | *TBD* | *TBD* | *TBD* | *TBD* ms | `[ ]` |

---

## 2. End-to-End System & Demo Verification

| Check | Owner | Expected Behavior | Measured Result | Status |
| :--- | :--- | :--- | :--- | :--- |
| **Car Wake-Up Alarm** | Hùng + Thịnh | `DROWSY` triggers LED Matrix warning + browser audio alarm | *TBD* | `[ ]` |
| **Ninja Lead Auto-Switch** | Kiên + Hùng | Putting on mask + sunglasses switches dashboard to `NINJA_IMU` | *TBD* | `[ ]` |
| **Crash False-Alarm Cancel** | Hùng + Thịnh | 10s countdown opens on `/phone`; tapping **"I'M OK — CANCEL"** stops SOS and writes **0** SOS alerts | Verified in unit tests (`mock`); pending live board | `[ ]` |
| **SOS + Telegram Delivery** | Thịnh | Uncancelled 10s countdown locks LED `SOS`, logs incident, and sends Telegram alert | *TBD* | `[ ]` |
| **Offline Wi-Fi Fail-Safe** | Thịnh | With Wi-Fi disconnected, SOS still locks LED `SOS` and saves incident to `data/emergency_log.jsonl` | Verified in unit tests (`offline_only`); pending stage test | `[ ]` |
