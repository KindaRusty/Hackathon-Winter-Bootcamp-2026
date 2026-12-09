# DriveGuard Q — Ninja Lead Edition

DriveGuard Q is an Arduino UNO Q hackathon prototype for driver drowsiness and crash detection. The local dashboard and phone UI work offline. An optional Telegram alert requires connectivity and configured credentials.

## What runs today

- **Kiên (A) — Camera.** The ONNX camera pipeline emits `alert`, `drowsy`, `ninja_lead`, or `no_driver`. It detects sustained eye closure after about 1.5 seconds. Occlusion, low light, or loss of the camera switches monitoring to the IMU. A mask alone can stay in camera mode when the eyes are visible.
- **Hưng (B) — IMU.** The sketch sends six axes from Modulino Movement over Bridge, targeting 50 Hz. The current nod classifier uses rules. Crash detection checks for an acceleration spike and about two seconds of continuously sampled stillness. Set `DRIVEGUARD_REQUIRE_TILT=1` for a bench trial that also requires a change in orientation.
- **Hùng (C) — Fusion and deployment.** Fusion keeps monitoring for impacts in both modes. It enters `PARKED` when the camera and IMU agree that the seat is empty and the vehicle is idle. A confirmed crash starts a 10-second countdown and updates the LED matrix.
- **Thịnh (D) — Dashboard and SOS.** The dashboard is at `/` and the phone page is at `/phone` on port 8080. Press **Arm Audio** on the page to enable the browser alarm. **I'M OK — CANCEL SOS** restores the previous mode and writes zero SOS records. An expired countdown writes one offline SOS record and attempts Telegram if enabled.

## Run the four handoff checks

Run these commands from the repository root in PowerShell. Python 3.10 or newer is required.

### Kiên — test the real mask and sunglasses

```powershell
python -m venv .driveguard
.\.driveguard\Scripts\python.exe -m pip install opencv-python onnxruntime websockets
.\.driveguard\Scripts\python.exe dataset_tests\test_ninja.py live --person Kien
```

Follow the prompts for bare face, mask, sunglasses, both, removal, and empty seat. The script appends frame counts to `results/ninja_live.csv` after each completed step. Record the light condition with `--light bright`, `dark`, or `backlit`. See [Camera setup and model benchmarks](dataset_tests/README.md).

### Hưng — capture a labeled Modulino bench trial

Connect Modulino Movement to the UNO Q Qwiic port and run the staged board app. For a bench trial, set `DRIVEGUARD_TELEGRAM_ENABLED=0` in the board app environment. With port 8071 forwarded, run:

```powershell
python ArduinoApps\driveguard-q\tools\record_imu.py results\imu_board.csv
```

The recorder prompts for four 10-second segments covering idle, nod, bump with continued motion, and simulated impact followed by stillness. Use the loose sensor on a bench for simulated impacts. The CSV contains elapsed seconds at receipt by the UNO Q Python process, acceleration in g, angular velocity in degrees per second, and the segment label. The command reports the measured rate of samples delivered over Bridge. Each run takes a new output filename.

### Hùng — verify fusion and replay the board CSV

```powershell
python -m unittest discover -s tests
python ArduinoApps\driveguard-q\tools\feed_sensors.py ninja_cancel --in-process --log-out results\e2e_ninja_cancel_log.txt
python ArduinoApps\driveguard-q\tools\feed_sensors.py pothole --in-process
python ArduinoApps\driveguard-q\tools\feed_sensors.py replay --file results\imu_board.csv --in-process --auto-cancel-after 2 --log-out results\e2e_imu_replay.txt
```

The first scenario verifies `ALERT → NINJA_IMU → CRASH_COUNTDOWN → NINJA_IMU` and zero SOS records. The app initially reports `NINJA_IMU` while it waits for a stable camera label. The pothole scenario verifies that continued motion prevents a countdown. Add `--no-auto-cancel` to the `ninja_cancel` command to verify expiry and one offline SOS record. These runs use a temporary SOS log with Telegram disabled.

For a manual cancel through the phone UI, run the integrated app in one terminal and feed the scenario in a second terminal. Open the dashboard or phone page before starting the feeder.

```powershell
$env:DRIVEGUARD_TELEGRAM_ENABLED = '0'
python ArduinoApps\driveguard-q\python\main.py
```

```powershell
python ArduinoApps\driveguard-q\tools\feed_sensors.py ninja_cancel --no-auto-cancel
```

### Thịnh — rehearse the two phone demo takes

```powershell
python -m driveguard_ui.mock_simulator --rehearsal
```

Open the dashboard at `http://localhost:8080/` and use the LAN URL printed by the simulator on a phone on the same network. Start **Act 3: Crash 10s Countdown** from the dashboard. Tap **I'M OK — CANCEL SOS** during the first take and let the countdown expire during the second. Compare the number of new entries in `data/demo_emergency_log.jsonl`. The first run adds zero and the second adds one.

## Deploy the UNO Q app

The deployment owner runs these commands. Use a USB-C data cable and a board set up in Arduino App Lab.

```powershell
.\ArduinoApps\deploy_unoq.ps1 stage
.\ArduinoApps\deploy_unoq.ps1 -DryRun
.\ArduinoApps\deploy_unoq.ps1
.\ArduinoApps\deploy_unoq.ps1 logs
.\ArduinoApps\deploy_unoq.ps1 stop
```

`stage` assembles the app in `ArduinoApps/.build/driveguard-q/` with the dashboard and camera runtime from the tracked files. An unpacked `python/camera/` handoff takes precedence. `-DryRun` prints ADB commands. Deployment forwards 8070 for the webcam, 8071 for sensor input and capture, 8080 for the dashboard, and 8443 for the HTTPS phone camera. On a phone, open `https://<board-LAN-IP>:8443/phone` to stream to the running board app. The example environment selects `DRIVEGUARD_CAMERA_ONLY=1`, which lets an empty-seat camera label park the dashboard. Set it to `0` for trials that require the IMU to confirm parking.

After deployment, start the webcam sender in another terminal.

```powershell
.\.driveguard\Scripts\python.exe dataset_tests\laptop_camera.py
```

Use `-WithEnv` to copy a repo-root `.env` to the app when you want to set board options. Start from `.env.example` and keep Telegram credentials out of Git. For an optional UNO Q-compatible six-axis Edge Impulse model, pass `-Model C:\path\driveguard-imu.eim`. The deploy script stages the model and its Python dependency together.

## Results and references

The existing CEW photo evaluation correctly classified **219/222 closed-eye** and **227/234 open-eye** images. Keep those photo scores separate from the remaining webcam-with-props trials and IMU board measurements. Use the [results table](docs/RESULTS_TABLE.md) to record each measurement with its source.

- [Engineering contracts](CONTRACTS.md)
- [Team brief](DRIVEGUARD_Q_TEAM_BRIEF.md)
- [Team roles](member_role.md)
