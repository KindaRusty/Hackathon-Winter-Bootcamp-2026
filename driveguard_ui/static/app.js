(function () {
  "use strict";

  const PAGE = document.body.dataset.page || "dashboard";

  // 8 rows x 13 cols pixel patterns mirroring Arduino UNO Q LED Matrix (sketch.ino)
  const LED_PATTERNS = {
    PARKED: [
      ".............",
      ".....PPP.....",
      ".....P.P.....",
      ".....PPP.....",
      ".....P.......",
      ".....P.......",
      ".............",
      ".............",
    ],
    ALERT: [
      ".............",
      "...OOO.K.K...",
      "...O.O.K.K...",
      "...O.O.KK....",
      "...O.O.K.K...",
      "...OOO.K.K...",
      ".............",
      ".............",
    ],
    LOOK_AWAY: [
      ".............",
      ".....!!!.....",
      ".....!!!.....",
      ".....!!!.....",
      ".............",
      ".....!!!.....",
      ".............",
      ".............",
    ],
    DROWSY: [
      ".............",
      ".ZZZ.ZZZ.ZZZ.",
      "...Z...Z...Z.",
      "..Z...Z...Z..",
      ".Z...Z...Z...",
      ".ZZZ.ZZZ.ZZZ.",
      ".............",
      ".............",
    ],
    NINJA_IMU: [
      ".............",
      ".III.M.M.U.U.",
      "..I..MMM.U.U.",
      "..I..MMM.U.U.",
      "..I..M.M.U.U.",
      ".III.M.M.UUU.",
      ".............",
      ".....*.......",
    ],
    SOS: [
      ".............",
      ".SSS.OOO.SSS.",
      ".S...O.O.S...",
      ".SSS.O.O.SSS.",
      "...S.O.O...S.",
      ".SSS.OOO.SSS.",
      ".............",
      ".............",
    ],
  };

  const DIGITS = {
    0: ["###", "#.#", "#.#", "#.#", "###"],
    1: [".#.", "##.", ".#.", ".#.", "###"],
    2: ["###", "..#", "###", "#..", "###"],
    3: ["###", "..#", "###", "..#", "###"],
    4: ["#.#", "#.#", "###", "..#", "..#"],
    5: ["###", "#..", "###", "..#", "###"],
    6: ["###", "#..", "###", "#.#", "###"],
    7: ["###", "..#", "..#", "..#", "..#"],
    8: ["###", "#.#", "###", "#.#", "###"],
    9: ["###", "#.#", "###", "..#", "###"],
  };

  // --- Web Audio API wake-up, distraction & SOS synthesizer ---
  let audioCtx = null;
  let audioArmed = false;
  let alarmTimer = null;
  let activeAlarmKind = null;
  let flashPhase = false;
  const byId = (id) => document.getElementById(id);
  let latestSnap = null;

  function ensureAudioContext() {
    if (!audioCtx) {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (Ctx) {
        audioCtx = new Ctx();
      }
    }
    if (audioCtx && audioCtx.state === "suspended") {
      audioCtx.resume().catch(function () {});
    }
  }

  function updateAudioButton() {
    const btn = byId("audio-btn");
    if (!btn) return;
    btn.setAttribute("aria-pressed", String(audioArmed));
    btn.textContent = audioArmed ? "Mute alarm" : "Enable alarm";
  }

  function armAudio() {
    ensureAudioContext();
    audioArmed = true;
    updateAudioButton();
    if (latestSnap) syncAlarmLoop(visualState(latestSnap));
  }

  function playTone(freq, durationMs, type, gainPeak) {
    if (!audioArmed || !audioCtx) return;
    if (audioCtx.state === "suspended") {
      audioCtx.resume().catch(function () {});
    }
    const now = audioCtx.currentTime;
    const osc = audioCtx.createOscillator();
    const gain = audioCtx.createGain();
    osc.type = type || "sawtooth";
    osc.frequency.setValueAtTime(freq, now);
    gain.gain.setValueAtTime(0.001, now);
    gain.gain.exponentialRampToValueAtTime(gainPeak || 0.25, now + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.001, now + durationMs / 1000);
    osc.connect(gain);
    gain.connect(audioCtx.destination);
    osc.start(now);
    osc.stop(now + durationMs / 1000 + 0.02);
  }

  function stopAlarmLoop() {
    if (alarmTimer !== null) {
      clearInterval(alarmTimer);
      alarmTimer = null;
    }
    activeAlarmKind = null;
  }

  function syncAlarmLoop(visualState) {
    let targetKind = null;
    if (visualState === "DROWSY") targetKind = "drowsy";
    else if (visualState === "LOOK_AWAY") targetKind = "look_away";
    else if (visualState === "CRASH_COUNTDOWN") targetKind = "countdown";
    else if (visualState === "SOS") targetKind = "sos";

    if (!audioArmed || !targetKind) {
      stopAlarmLoop();
      return;
    }

    if (activeAlarmKind === targetKind) return;
    stopAlarmLoop();
    activeAlarmKind = targetKind;

    function tick() {
      flashPhase = !flashPhase;
      if (targetKind === "drowsy") {
        playTone(flashPhase ? 980 : 740, 220, "sawtooth", 0.28);
      } else if (targetKind === "look_away") {
        playTone(flashPhase ? 1046 : 880, 150, "triangle", 0.24);
      } else if (targetKind === "countdown") {
        playTone(1180, 180, "square", 0.30);
      } else if (targetKind === "sos") {
        playTone(flashPhase ? 1320 : 880, 300, "square", 0.32);
      }
    }

    tick();
    const intervalMs =
      targetKind === "drowsy"
        ? 360
        : targetKind === "look_away"
        ? 550
        : targetKind === "countdown"
        ? 950
        : 600;
    alarmTimer = setInterval(tick, intervalMs);
  }

  // --- 8x13 LED Matrix Renderer ---
  function initLedMatrix() {
    const container = document.getElementById("led-matrix");
    if (!container) return;
    container.innerHTML = "";
    for (let i = 0; i < 104; i++) {
      const cell = document.createElement("div");
      cell.className = "led-cell";
      container.appendChild(cell);
    }
  }

  function buildCountdownRows(num, total) {
    const clamped = Math.max(0, Math.min(99, Number(num) || 0));
    const text = String(clamped);
    const grid = Array.from({ length: 8 }, function () {
      return Array(13).fill(".");
    });

    if (text.length === 1) {
      const glyph = DIGITS[Number(text)];
      for (let r = 0; r < 5; r++) {
        for (let c = 0; c < 3; c++) {
          if (glyph[r][c] === "#") grid[r + 1][c + 5] = "#";
        }
      }
    } else {
      const d1 = DIGITS[Number(text[0])];
      const d2 = DIGITS[Number(text[1])];
      for (let r = 0; r < 5; r++) {
        for (let c = 0; c < 3; c++) {
          if (d1[r][c] === "#") grid[r + 1][c + 3] = "#";
          if (d2[r][c] === "#") grid[r + 1][c + 7] = "#";
        }
      }
    }
    const barCols = Math.min(13, Math.floor((clamped * 13 + total - 1) / total));
    for (let c = 0; c < barCols; c++) {
      grid[7][c] = "#";
    }
    return grid.map(function (row) {
      return row.join("");
    });
  }

  function renderLedMatrix(visualState, countdown, total) {
    const container = document.getElementById("led-matrix");
    if (!container) return;
    const rows =
      visualState === "CRASH_COUNTDOWN"
        ? buildCountdownRows(countdown, total)
        : LED_PATTERNS[visualState] || [];

    const cells = container.children;
    for (let r = 0; r < 8; r++) {
      const line = rows[r] || ".............";
      for (let c = 0; c < 13; c++) {
        const idx = r * 13 + c;
        if (cells[idx]) {
          cells[idx].classList.toggle("on", line[c] !== ".");
        }
      }
    }
  }

  // --- Shared UI Actions ---
  async function postJson(url, payload) {
    armAudio();
    const errors = document.querySelectorAll(".action-error");
    errors.forEach((el) => { el.textContent = ""; });
    const before = latestSnap;
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        signal: AbortSignal.timeout(5000),
      });
      if (!res.ok) throw new Error();
      const snap = await res.json();
      // A newer stream message may have arrived while the request was in flight.
      if (before === latestSnap) renderSnapshot(snap);
    } catch {
      errors.forEach((el) => { el.textContent = "Action not confirmed. Check the connection and try again."; });
    }
  }

  function setText(id, value) {
    const el = byId(id);
    if (el && el.textContent !== value) el.textContent = value;
  }

  function formatLocalTime(isoStr) {
    if (!isoStr) return "-";
    const tPart = String(isoStr).split("T")[1] || String(isoStr);
    return tPart.split("+")[0];
  }

  let previousLog;
  function renderActivityRows(cameraEvents, emergencyLogs) {
    const tbody = document.getElementById("log-tbody");
    if (!tbody) return;
    const log = JSON.stringify([cameraEvents, emergencyLogs]);
    if (log === previousLog) return;
    previousLog = log;

    const combined = [];
    (emergencyLogs || []).forEach(function (item) {
      combined.push({
        ts: Number(item.ts || 0),
        time_local: item.time_local,
        title: (item.is_test ? "[TEST] " : "") + (item.state || "SOS") + " (" + (item.source || "system") + ")",
        detail: (item.mode || "CAR") + " · " + (item.location || ""),
        badgeClass:
          item.telegram_status === "sent"
            ? "ok"
            : String(item.telegram_status || "").startsWith("failed")
            ? "danger"
            : "warn",
        badgeText:
          item.telegram_status === "sent"
            ? "Telegram sent"
            : String(item.telegram_status || "").startsWith("failed")
            ? "Saved locally · Telegram error"
            : "Saved locally",
        metric: Number(item.g_peak || 0).toFixed(2) + " G",
      });
    });

    (cameraEvents || []).forEach(function (ev) {
      const sev = ev.severity || "warn";
      combined.push({
        ts: Number(ev.ts || 0),
        time_local: ev.time_local,
        title: ev.event || "CAMERA",
        detail: ev.detail || "",
        badgeClass: sev === "ok" ? "ok" : sev === "muted" ? "muted" : sev === "danger" ? "danger" : "warn",
        badgeText: (ev.label || "vision").toUpperCase(),
        metric: Math.round(Number(ev.confidence || 0) * 100) + "%",
      });
    });

    combined.sort(function (a, b) {
      return b.ts - a.ts;
    });

    if (combined.length === 0) {
      tbody.innerHTML =
        '<tr><td colspan="5" >No safety events recorded yet.</td></tr>';
      return;
    }

    tbody.innerHTML = "";
    combined.slice(0, 20).forEach(function (row) {
      const tr = document.createElement("tr");

      const tdTime = document.createElement("td");
      tdTime.dataset.label = "Time (ICT)";
      tdTime.textContent = formatLocalTime(row.time_local);

      const tdEvent = document.createElement("td");
      tdEvent.dataset.label = "Event";
      tdEvent.textContent = String(row.title).replace(/ALERT/g, "FOCUS");

      const tdDetail = document.createElement("td");
      tdDetail.dataset.label = "Details";
      tdDetail.textContent = row.detail;

      const tdStatus = document.createElement("td");
      tdStatus.dataset.label = "Status";
      const badge = document.createElement("span");
      badge.className = "badge " + row.badgeClass;
      badge.textContent = String(row.badgeText).replace(/ALERT/g, "FOCUS");
      tdStatus.appendChild(badge);

      const tdMetric = document.createElement("td");
      tdMetric.dataset.label = "Metric";
      tdMetric.textContent = row.metric;

      tr.appendChild(tdTime);
      tr.appendChild(tdEvent);
      tr.appendChild(tdDetail);
      tr.appendChild(tdStatus);
      tr.appendChild(tdMetric);
      tbody.appendChild(tr);
    });
  }

  const noData = "No data";
  const safetyLabels = {
    ALERT: ["Focus", "Normal", "ok"],
    PARKED: ["Parked", "Idle", "muted"],
    DROWSY: ["Drowsy", "Warning", "warn"],
    LOOK_AWAY: ["Distracted", "Warning", "warn"],
    NINJA_IMU: ["Limited vision", "Warning", "warn"],
    CRASH_COUNTDOWN: ["SOS countdown", "Emergency", "danger"],
    SOS: ["SOS", "Emergency", "danger"],
  };
  const eyes = {alert: "Eyes open", drowsy: "Eyes closed", ninja_lead: "Occluded", no_driver: "No driver"};
  const motion = {normal_ride: "Normal riding", idle_parked: "Parked", drowsy_nod: "Head nod", crash_impact: "Impact", helmet_tap: "Helmet tap"};
  const sources = {phone: "Phone (Wi-Fi)", laptop: "Laptop camera", "laptop-browser": "Laptop browser", usb: "USB camera", none: "No source"};

  function visualState(snap) {
    if (snap.has_state === false) return null;
    return snap.state === "ALERT" && snap.vision?.looking_away ? "LOOK_AWAY" : snap.state;
  }

  function sensorValues(snap, sensor) {
    const values = snap[sensor] || {};
    const fields = snap.sensor_fields?.[sensor] ?? Object.keys(values);
    return Object.fromEntries(fields.map((key) => [key, values[key]]));
  }

  function measure(value, decimals, unit) {
    return Number.isFinite(value) ? value.toFixed(decimals) + unit : "—";
  }

  function setProgress(id, value, max) {
    const el = byId(id);
    if (!el) return;
    el.hidden = !Number.isFinite(value) || !(max > 0);
    if (!el.hidden) {
      el.max = max;
      el.value = value;
    }
  }

  function confidence(sensor, value) {
    const percent = Number.isFinite(value) ? Math.round(value * 100) : null;
    setText(sensor + "-conf", measure(percent, 0, "%"));
    setProgress(sensor + "-bar", percent, 100);
  }

  function renderSensors(vision, imu) {
    setText("vision-label", eyes[vision.label] || vision.label || noData);
    confidence("vision", vision.confidence);
    setText("vision-cal", vision.calibrating == null ? "—" : vision.calibrating ? "Calibrating" : "Ready");
    const obscured = ["no_driver", "ninja_lead"].includes(vision.label) || vision.low_light;
    const pose = obscured || vision.looking_away == null ? null : vision.looking_away ? "Looking aside" : "Looking ahead";
    setText("attn-label", vision.low_light ? "Low light" : obscured ? "Face not visible" : pose || noData);
    setText("attn-pose", pose || "—");
    setText("attn-light", vision.low_light == null ? "—" : vision.low_light ? "Low light" : "Normal");
    setText("imu-label", motion[imu.label] || imu.label || noData);
    confidence("imu", imu.confidence);
    setText("imu-gpeak", measure(imu.g_peak, 2, " G"));
    setText("imu-live", measure(imu.g_live, 2, " G") + " / " + measure(imu.gyro_dps, 0, "°/s"));
    setText("imu-tilt", measure(imu.tilt_deg, 1, "°"));
    setText("imu-link", imu.connected == null ? "—" : !imu.connected ? "Not connected" :
      Number.isFinite(imu.sample_hz) ? imu.sample_hz + " Hz" : "Connected");
    setText("imu-stage", imu.post_impact_still ? "Confirmed" : imu.verifying_crash ? "Verifying" :
      imu.post_impact_still === false || imu.verifying_crash === false ? "Ready" : "—");
  }

  function renderCountdown(snap, previousState) {
    const active = snap.state === "CRASH_COUNTDOWN";
    const total = snap.countdown_total ?? 10;
    const reset = byId("reset-btn");
    reset?.classList.toggle("hidden", snap.state !== "SOS");
    if (PAGE === "phone") {
      byId("phone-countdown-box")?.classList.toggle("hidden", !active);
      setText("phone-countdown-num", snap.countdown ?? "—");
      setProgress("phone-countdown-bar", snap.countdown, total);
      if (active && previousState !== snap.state) byId("phone-cancel-btn")?.focus();
      return;
    }
    const dialog = byId("crash-overlay");
    if (!dialog) return;
    if (!active) {
      if (dialog.open) dialog.close();
      return;
    }
    setText("overlay-countdown", snap.countdown ?? "—");
    setProgress("overlay-bar", snap.countdown, total);
    if (!dialog.open) dialog.showModal();
  }

  function renderSnapshot(snap) {
    const previous = latestSnap;
    latestSnap = snap;
    const vision = sensorValues(snap, "vision");
    const imu = sensorValues(snap, "imu");
    const state = snap.has_state === false ? null : snap.state;
    const visual = visualState(snap);
    const [title, badge, tone] = safetyLabels[visual] || ["Waiting for signal", "Waiting for data", "muted"];
    document.body.dataset.tone = tone;
    setText("hero-state", title);
    setText("hero-note", state ? snap.status_note || "" : "No data from the monitoring system yet.");
    setText("state-badge", badge);
    if (byId("state-badge")) byId("state-badge").className = "badge " + tone;
    setText("mode-text", state ? (snap.mode === "NINJA_IMU" ? "IMU monitoring" : "Car mode") : "—");
    setText("diag-source", sources[snap.camera_source] || snap.camera_source || noData);
    setText("tg-status-pill", snap.telegram_configured ? "Telegram + local log" : "Local log only");
    byId("pothole-badge")?.classList.toggle("hidden", !snap.pothole_rejected);
    syncAlarmLoop(visual);
    renderSensors(vision, imu);
    renderCountdown(snap, previous?.state);
    renderLedMatrix(visual, snap.countdown, snap.countdown_total || 10);
    renderActivityRows(snap.camera_events, snap.emergency_log);
    if (PAGE === "phone" && (!previous || previous.https_port !== snap.https_port)) updatePhoneCameraHint(snap.https_port);
  }

  // --- Phone Browser Camera Streaming (/phone -> POST /api/frame) ---
  let phoneStream = null;
  let phoneStreaming = false;
  let phoneUpload = null;

  function updatePhoneCameraHint(httpsPort) {
    const hint = byId("phone-cam-hint");
    if (!hint || window.isSecureContext) return;
    hint.textContent = "Phone camera needs HTTPS.";
    if (httpsPort) {
      const url = new URL("/phone", window.location.href);
      url.protocol = "https:";
      url.port = httpsPort;
      const link = document.createElement("a");
      link.href = url.href;
      link.textContent = "Open HTTPS connection";
      hint.append(" ", link);
    }
    hint.classList.remove("hidden");
  }

  function stopPhoneCamera() {
    phoneStreaming = false;
    phoneUpload?.abort();
    if (phoneStream) {
      phoneStream.getTracks().forEach(function (track) {
        track.stop();
      });
      phoneStream = null;
    }
    const video = document.getElementById("phone-video");
    const btn = document.getElementById("phone-cam-btn");
    const status = document.getElementById("phone-cam-status");
    if (video) {
      video.srcObject = null;
      video.classList.add("hidden");
    }
    if (btn) {
      btn.textContent = "Start camera";
    }
    if (status) {
      status.textContent = "Off";
      status.classList.remove("ok");
    }
  }

  async function pumpBrowserFrames(video, source, signal, onStatus) {
    const canvas = document.createElement("canvas");
    canvas.width = 640;
    canvas.height = 480;
    const context = canvas.getContext("2d");
    let sent = 0;
    while (!signal.aborted) {
      const started = performance.now();
      if (video.readyState >= 2 && video.videoWidth > 0) {
        context.drawImage(video, 0, 0, 640, 480);
        const blob = await new Promise(function (resolve) {
          canvas.toBlob(resolve, "image/jpeg", 0.72);
        });
        if (blob && !signal.aborted) {
          try {
            const res = await fetch("/api/frame", {
              method: "POST",
              headers: {
                "Content-Type": "image/jpeg",
                "X-Camera-Source": source,
              },
              body: blob,
              signal: AbortSignal.any([signal, AbortSignal.timeout(2000)]),
            });
            if (!signal.aborted) onStatus(res.ok ? ++sent : null);
          } catch (_err) {
            if (!signal.aborted) onStatus(null);
          }
        }
      }
      const elapsed = performance.now() - started;
      const waitMs = Math.max(20, 125 - elapsed); // ~8 FPS cap
      await new Promise(function (resolve) {
        setTimeout(resolve, waitMs);
      });
    }
  }

  async function startPhoneCamera() {
    armAudio();
    const hint = document.getElementById("phone-cam-hint");
    const video = document.getElementById("phone-video");
    const btn = document.getElementById("phone-cam-btn");
    const status = document.getElementById("phone-cam-status");

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      if (window.isSecureContext && hint) {
        hint.textContent = "This browser does not support camera access.";
        hint.classList.remove("hidden");
      } else {
        updatePhoneCameraHint(latestSnap?.https_port);
      }
      return;
    }

    try {
      phoneStream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: "user",
          width: { ideal: 640 },
          height: { ideal: 480 },
        },
        audio: false,
      });
      if (video) {
        video.srcObject = phoneStream;
        video.classList.remove("hidden");
        await video.play().catch(function () {});
      }
      phoneStreaming = true;
      if (btn) {
        btn.textContent = "Stop camera";
      }
      if (status) {
        status.textContent = "Streaming";
        status.classList.add("ok");
      }
      if (hint) hint.classList.add("hidden");
      phoneUpload = new AbortController();
      pumpBrowserFrames(video, "phone", phoneUpload.signal, function (sent) {
        if (status) status.textContent = sent === null ? "Retrying" : "Streaming · " + sent + " frames";
      });
    } catch (err) {
      stopPhoneCamera();
      if (hint) {
        hint.textContent =
          "Cannot open camera (" + (err && err.message ? err.message : err) + ").";
        hint.classList.remove("hidden");
      }
    }
  }

  // --- SSE + Polling Fallback ---
  let pollTimer = null;
  let transportGeneration = 0;

  function connection(label, stale = false) {
    setText("conn-pill", label);
    if (stale) {
      setText("state-badge", latestSnap?.has_state ? "Last data" : "Waiting for data");
      const badge = byId("state-badge");
      if (badge) badge.className = "badge warn";
    }
    document.querySelectorAll(".connection-note").forEach((note) => {
      note.classList.toggle("hidden", !stale);
      const message = stale && latestSnap
        ? "Disconnected · Last data at " + new Date(latestSnap.updated_ts * 1000).toLocaleTimeString("en-GB")
        : "No data received. Reconnecting…";
      if (stale && note.textContent !== message) note.textContent = message;
    });
  }

  async function poll(generation) {
    const previous = latestSnap;
    try {
      const res = await fetch("/api/state", { cache: "no-store", signal: AbortSignal.timeout(3500) });
      if (!res.ok) throw new Error();
      const snap = await res.json();
      if (generation !== transportGeneration) return;
      if (previous === latestSnap) renderSnapshot(snap);
      connection("Updating · HTTP");
    } catch {
      if (generation === transportGeneration) connection("Disconnected", true);
    }
    if (generation === transportGeneration) pollTimer = setTimeout(() => poll(generation), 1000);
  }

  function startFallbackPolling() {
    if (pollTimer !== null) return;
    pollTimer = 0;
    poll(++transportGeneration);
  }

  function connectEvents() {
    startFallbackPolling();
    if (typeof EventSource === "undefined") return;
    const es = new EventSource("/api/events");
    es.onopen = () => { if (!latestSnap) connection("Waiting for update"); };
    es.onmessage = (event) => {
      let snap;
      try { snap = JSON.parse(event.data); } catch { return; }
      if (pollTimer !== null) {
        ++transportGeneration;
        clearTimeout(pollTimer);
        pollTimer = null;
      }
      renderSnapshot(snap);
      connection("Live · SSE");
    };
    es.onerror = () => {
      if (pollTimer === null) connection("Reconnecting");
      startFallbackPolling();
    };
  }

  // --- Wire Controls ---
  function bindEvents() {
    function toggleAudioArm() {
      if (audioArmed) {
        audioArmed = false;
        stopAlarmLoop();
        updateAudioButton();
      } else {
        armAudio();
        playTone(880, 120, "sine", 0.15);
      }
    }

    byId("audio-btn")?.addEventListener("click", toggleAudioArm);
    byId("crash-overlay")?.addEventListener("cancel", (event) => event.preventDefault());
    document.querySelectorAll('input[name="scope"]').forEach((input) => {
      input.addEventListener("change", () => { document.body.dataset.scope = input.value; });
    });
    const navLinks = [...document.querySelectorAll("nav a")];
    if (navLinks.length) {
      const syncNav = () => {
        const sections = navLinks.map((link) => byId(link.hash.slice(1)));
        const current = sections.filter((section) => section.getBoundingClientRect().top < window.innerHeight / 3).pop() || sections[0];
        navLinks.forEach((link) => {
          if (link.hash === "#" + current.id) link.setAttribute("aria-current", "location");
          else link.removeAttribute("aria-current");
        });
      };
      window.addEventListener("scroll", syncNav, { passive: true });
      syncNav();
    }

    document.querySelectorAll("[data-scenario]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        postJson("/api/mock/scenario", { scenario: btn.dataset.scenario });
      });
    });

    const overlayCancel = document.getElementById("overlay-cancel-btn");
    if (overlayCancel) {
      overlayCancel.addEventListener("click", function () {
        postJson("/api/cancel", { reason: "dashboard_button" });
      });
    }

    const phoneCancel = document.getElementById("phone-cancel-btn");
    if (phoneCancel) {
      phoneCancel.addEventListener("click", function () {
        postJson("/api/cancel", { reason: "phone_button" });
      });
    }

    const phoneReset = byId("reset-btn");
    if (phoneReset) {
      phoneReset.addEventListener("click", function () {
        postJson("/api/cancel", { reason: PAGE === "phone" ? "phone_reset" : "hero_button" });
      });
    }

    const testSosBtn = document.getElementById("test-sos-btn");
    if (testSosBtn) {
      testSosBtn.addEventListener("click", function () {
        postJson("/api/sos/test", {});
      });
    }

    const clearLogBtn = document.getElementById("clear-log-btn");
    if (clearLogBtn) {
      clearLogBtn.addEventListener("click", function () {
        postJson("/api/logs/clear", {});
      });
    }

    const phoneCamBtn = document.getElementById("phone-cam-btn");
    if (phoneCamBtn) {
      phoneCamBtn.addEventListener("click", function () {
        if (phoneStreaming) {
          stopPhoneCamera();
        } else {
          startPhoneCamera();
        }
      });
      window.addEventListener("pagehide", stopPhoneCamera);
    }
  }

  function bindPhoneLocation() {
    const button = document.getElementById("phone-location-btn");
    if (!button) return;
    const status = document.getElementById("phone-location-status");
    const details = document.getElementById("phone-location-details");
    const coordinates = document.getElementById("phone-location-coordinates");
    const map = document.getElementById("phone-location-map");
    let session = null;
    let retry = null;
    let expires = null;

    function showStatus(message) {
      if (status.textContent !== message) status.textContent = message;
    }

    function hideLocation() {
      clearTimeout(expires);
      details.hidden = true;
      coordinates.textContent = "";
      map.removeAttribute("href");
    }

    function showLocation(position, remaining) {
      hideLocation();
      if (!(remaining > 0)) {
        showStatus("Location expired. Waiting for a new fix.");
        return;
      }
      const { latitude, longitude, accuracy } = position.coords;
      const lat = latitude.toFixed(6);
      const lon = longitude.toFixed(6);
      coordinates.textContent = `${lat}, ${lon} (±${Math.round(accuracy)} m)`;
      map.href = `https://www.google.com/maps?q=${lat},${lon}`;
      details.hidden = false;
      showStatus("Phone location available for SOS.");
      expires = setTimeout(function () {
        hideLocation();
        showStatus("Location expired. Waiting for a new fix.");
      }, remaining);
    }

    function sendLocation(payload) {
      return fetch("/api/sos/location", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        keepalive: payload.clear === true,
        signal: AbortSignal.timeout(5000),
      });
    }

    function stop(message) {
      const current = session;
      session = null;
      clearTimeout(retry);
      hideLocation();
      button.textContent = "Share location for SOS";
      showStatus(message);
      if (current) sendLocation({ session: current, clear: true }).catch(function () {});
    }

    async function refresh(current) {
      if (session !== current) return;
      try {
        const position = await new Promise((resolve, reject) => navigator.geolocation.getCurrentPosition(
          resolve, reject, { enableHighAccuracy: true, maximumAge: 5000, timeout: 10000 }
        ));
        if (session !== current) return;
        const { latitude, longitude, accuracy } = position.coords;
        if (accuracy > 250) {
          showStatus("Waiting for a more accurate phone location.");
          return;
        }
        const response = await sendLocation({ session: current, latitude, longitude, accuracy,
          timestamp: position.timestamp });
        if (session !== current) return;
        if (response.status === 409) {
          stop("Another phone is sharing location. Stop sharing on that phone and try again.");
        } else if (response.ok) {
          const { expires_in_ms } = await response.json();
          if (session === current) showLocation(position, expires_in_ms);
        } else {
          showStatus("The UNO Q did not accept this location fix.");
        }
      } catch (error) {
        if (session !== current) return;
        if (error.code === 1) {
          stop("Location permission denied. Allow location access in your browser to share it.");
        } else {
          showStatus(error.code === 2 || error.code === 3
            ? "Current phone location unavailable. Retrying."
            : "Unable to update the UNO Q. Retrying.");
        }
      } finally {
        if (session === current) retry = setTimeout(() => refresh(current), 15000);
      }
    }

    button.addEventListener("click", function () {
      if (session) {
        stop("Location sharing is off.");
        return;
      }
      if (window.location.protocol !== "https:" || !window.isSecureContext || !navigator.geolocation) {
        showStatus("Open the phone page over trusted HTTPS to share location.");
        return;
      }
      session = crypto.randomUUID();
      button.textContent = "Stop sharing location";
      showStatus("Waiting for phone location.");
      refresh(session);
    });
    window.addEventListener("pagehide", function () { stop("Location sharing is off."); });
  }

  function bindCameraPreview() {
    const preview = document.getElementById("camera-preview");
    const check = document.getElementById("camera-check-btn");
    if (!preview || !check) return;
    const panel = document.getElementById("camera-check-panel");
    const select = document.getElementById("camera-device");
    const video = document.getElementById("camera-local-video");
    const use = document.getElementById("camera-use-btn");
    const stop = document.getElementById("camera-stop-btn");
    const image = document.getElementById("camera-preview-image");
    const status = document.getElementById("camera-preview-status");
    let stream = null;
    let upload = null;
    let uploadFailed = false;
    let requestId = 0;
    let checking = false;
    let frameUrl = null;
    let busy = false;

    function setStatus(message) {
      if (status.textContent !== message) status.textContent = message;
    }

    function showBoardImage(blob) {
      if (frameUrl) URL.revokeObjectURL(frameUrl);
      frameUrl = blob ? URL.createObjectURL(blob) : null;
      if (frameUrl) image.src = frameUrl;
      else image.removeAttribute("src");
      image.classList.toggle("hidden", !frameUrl);
    }

    function canShowBoard(request) {
      return request === requestId && preview.open && !checking;
    }

    function usesSelectedCamera() {
      return !upload || latestSnap?.camera_source === "laptop-browser";
    }

    async function refreshPreview() {
      const request = requestId;
      if (!canShowBoard(request) || busy) return;
      busy = true;
      let blob = null;
      try {
        if (usesSelectedCamera()) {
          const response = await fetch("/api/camera/preview.jpg", { signal: AbortSignal.timeout(2000) });
          if (response.ok) blob = await response.blob();
        }
      } catch (_err) {
        // A missed frame is handled by the same waiting state as an idle source.
      } finally {
        if (canShowBoard(request)) {
          showBoardImage(usesSelectedCamera() ? blob : null);
          if (frameUrl) {
            setStatus(latestSnap?.vision?.low_light
              ? "Image too dark to detect eyes. Check the lens cover or pick another camera."
              : "Showing the image received by UNO Q.");
          } else {
            setStatus(uploadFailed ? "Could not send frames to UNO Q. Retrying…" : "Waiting for image");
          }
        }
        setTimeout(function () {
          busy = false;
          refreshPreview();
        }, 125);
      }
    }

    function releaseCamera() {
      requestId += 1;
      upload?.abort();
      upload = null;
      uploadFailed = false;
      stream?.getTracks().forEach((track) => track.stop());
      stream = null;
      video.srcObject = null;
      video.classList.add("hidden");
      select.disabled = true;
      use.disabled = true;
    }

    async function openCamera(deviceId) {
      releaseCamera();
      checking = true;
      showBoardImage(null);
      const request = requestId;
      panel.classList.remove("hidden");
      check.setAttribute("aria-expanded", "true");
      if (!navigator.mediaDevices?.getUserMedia) {
        setStatus("Open the dashboard via localhost or HTTPS to use the camera.");
        return;
      }
      setStatus("Waiting for camera permission.");
      try {
        const next = await navigator.mediaDevices.getUserMedia({
          audio: false,
          video: {
            width: { ideal: 640 }, height: { ideal: 480 },
            ...(deviceId ? { deviceId: { exact: deviceId } } : {}),
          },
        });
        if (request !== requestId) {
          next.getTracks().forEach((track) => track.stop());
          return;
        }
        stream = next;
        const track = stream.getVideoTracks()[0];
        track.addEventListener("ended", function () {
          if (request !== requestId) return;
          releaseCamera();
          setStatus("Camera disconnected. Check the connection or pick another device.");
        });
        video.srcObject = stream;
        video.classList.remove("hidden");
        video.play().catch(function () {});
        const devices = await navigator.mediaDevices.enumerateDevices();
        if (request !== requestId) return;
        const cameras = devices.filter((device) => device.kind === "videoinput");
        select.replaceChildren(...cameras.map((device, index) =>
          new Option(device.label || "Camera " + (index + 1), device.deviceId)));
        select.value = track.getSettings().deviceId || deviceId || cameras[0]?.deviceId || "";
        select.disabled = cameras.length === 0;
        use.disabled = false;
        setStatus("Previewing. Choose Use this camera to send frames to UNO Q.");
      } catch (error) {
        if (request !== requestId) return;
        releaseCamera();
        select.disabled = select.options.length === 0;
        setStatus(error.name === "NotAllowedError" || error.name === "SecurityError"
          ? "Camera permission denied. Allow it in the browser and try again."
          : "Camera unavailable. Close other apps using it, check the lens cover or pick another device.");
      }
    }

    check.addEventListener("click", function () { return openCamera(select.value); });
    select.addEventListener("change", function () { return openCamera(select.value); });
    use.addEventListener("click", function () {
      if (!stream || upload) return;
      upload = new AbortController();
      checking = false;
      video.classList.add("hidden");
      use.disabled = true;
      setStatus("Waiting for frames from the selected camera.");
      stop.focus();
      refreshPreview();
      pumpBrowserFrames(video, "laptop-browser", upload.signal, function (sent) {
        uploadFailed = sent === null;
      });
    });
    stop.addEventListener("click", function () {
      releaseCamera();
      checking = false;
      panel.classList.add("hidden");
      check.setAttribute("aria-expanded", "false");
      check.focus();
      setStatus("Browser camera stopped.");
      refreshPreview();
    });
    window.addEventListener("pagehide", releaseCamera);
    preview.addEventListener("toggle", function () {
      if (preview.open) refreshPreview();
      else showBoardImage(null);
    });
    // Auto-start: open the browser camera and stream it to UNO Q as soon as the page loads.
    if (preview.open && !window.__DG_NO_AUTOCAM) {
      openCamera("").then(function () {
        if (stream && !upload) use.click();
      });
    }
  }

  initLedMatrix();
  bindEvents();
  bindCameraPreview();

  bindPhoneLocation();
  fetch("/api/state", { cache: "no-store" })
    .then(function (res) {
      return res.ok ? res.json() : null;
    })
    .then(function (snap) {
      if (snap) renderSnapshot(snap);
    })
    .catch(function () {});
  connectEvents();
})();
