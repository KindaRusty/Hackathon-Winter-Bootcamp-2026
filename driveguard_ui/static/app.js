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
  let latestState = "ALERT";
  let latestSnap = null;
  let fullSystemView = true;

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
    const btn = document.getElementById("audio-btn");
    if (btn) {
      if (audioArmed) {
        btn.textContent = PAGE === "phone" ? "Audio Armed" : "Audio Alarm Armed";
        btn.classList.add("btn-armed");
      } else {
        btn.textContent = PAGE === "phone" ? "Arm Audio" : "Arm Audio Alarm";
        btn.classList.remove("btn-armed");
      }
    }

    const heroBtn = document.getElementById("hero-action-btn");
    if (heroBtn) {
      if (latestState === "CRASH_COUNTDOWN" || latestState === "SOS") {
        heroBtn.textContent = "I'M OK — CANCEL SOS";
        heroBtn.className = "btn btn-danger";
      } else if (audioArmed) {
        heroBtn.textContent = "Audio Alarm Armed";
        heroBtn.className = "btn btn-armed";
      } else {
        heroBtn.textContent = "Arm Audio Alarm";
        heroBtn.className = "btn btn-primary";
      }
    }
  }

  function armAudio() {
    ensureAudioContext();
    audioArmed = true;
    updateAudioButton();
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
    document.body.classList.remove("alarm-flash");
  }

  function syncAlarmLoop(visualState) {
    let targetKind = null;
    if (visualState === "DROWSY") targetKind = "drowsy";
    else if (visualState === "LOOK_AWAY") targetKind = "look_away";
    else if (visualState === "CRASH_COUNTDOWN") targetKind = "countdown";
    else if (visualState === "SOS") targetKind = "sos";

    if (!targetKind) {
      stopAlarmLoop();
      return;
    }

    if (activeAlarmKind === targetKind) return;
    stopAlarmLoop();
    activeAlarmKind = targetKind;

    function tick() {
      flashPhase = !flashPhase;
      document.body.classList.toggle("alarm-flash", flashPhase);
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

  function buildCountdownRows(num) {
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
    const barCols = Math.min(13, Math.floor((clamped * 13 + 9) / 10));
    for (let c = 0; c < barCols; c++) {
      grid[7][c] = "#";
    }
    return grid.map(function (row) {
      return row.join("");
    });
  }

  function renderLedMatrix(visualState, countdown) {
    const container = document.getElementById("led-matrix");
    if (!container) return;
    const rows =
      visualState === "CRASH_COUNTDOWN"
        ? buildCountdownRows(countdown)
        : LED_PATTERNS[visualState] || LED_PATTERNS.ALERT;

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
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
    if (!res.ok) return null;
    const snap = await res.json();
    renderSnapshot(snap);
    return snap;
  }

  function setText(id, value) {
    const el = document.getElementById(id);
    if (el) el.textContent = value;
  }

  function formatLocalTime(isoStr) {
    if (!isoStr) return "-";
    const tPart = String(isoStr).split("T")[1] || String(isoStr);
    return tPart.split("+")[0];
  }

  function renderActivityRows(cameraEvents, emergencyLogs) {
    const tbody = document.getElementById("log-tbody");
    if (!tbody) return;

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
            ? "TG SENT"
            : String(item.telegram_status || "").startsWith("failed")
            ? "OFFLINE SAVED (TG ERR)"
            : "OFFLINE SAVED",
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
        '<tr><td colspan="5" class="empty-cell">No safety events or incidents recorded yet.</td></tr>';
      return;
    }

    tbody.innerHTML = "";
    combined.slice(0, 20).forEach(function (row) {
      const tr = document.createElement("tr");

      const tdTime = document.createElement("td");
      tdTime.className = "tabular";
      tdTime.textContent = formatLocalTime(row.time_local);

      const tdEvent = document.createElement("td");
      tdEvent.style.color = "var(--text)";
      tdEvent.style.fontWeight = "500";
      tdEvent.textContent = row.title;

      const tdDetail = document.createElement("td");
      tdDetail.textContent = row.detail;

      const tdStatus = document.createElement("td");
      const badge = document.createElement("span");
      badge.className = "status-badge " + row.badgeClass;
      badge.textContent = row.badgeText;
      tdStatus.appendChild(badge);

      const tdMetric = document.createElement("td");
      tdMetric.className = "num";
      tdMetric.style.color = "var(--text)";
      tdMetric.textContent = row.metric;

      tr.appendChild(tdTime);
      tr.appendChild(tdEvent);
      tr.appendChild(tdDetail);
      tr.appendChild(tdStatus);
      tr.appendChild(tdMetric);
      tbody.appendChild(tr);
    });
  }

  function updateInsetBanner(visualState, vision, alarmActive) {
    const badge = document.getElementById("inset-badge");
    const detail = document.getElementById("inset-detail");
    if (!badge || !detail) return;

    if (visualState === "ALERT") {
      badge.className = "status-badge ok";
      badge.textContent = vision.calibrating ? "Calibrating" : "Attentive";
    } else if (visualState === "LOOK_AWAY") {
      badge.className = "status-badge warn";
      badge.textContent = "Look Away";
    } else if (visualState === "DROWSY") {
      badge.className = "status-badge warn";
      badge.textContent = "Drowsy Alert";
    } else if (visualState === "NINJA_IMU") {
      badge.className = "status-badge warn";
      badge.textContent = vision.low_light ? "Low Light" : "Occluded";
    } else if (visualState === "CRASH_COUNTDOWN") {
      badge.className = "status-badge danger";
      badge.textContent = "Countdown";
    } else if (visualState === "SOS") {
      badge.className = "status-badge danger";
      badge.textContent = "SOS Active";
    } else {
      badge.className = "status-badge muted";
      badge.textContent = "No Driver";
    }

    const calTxt = vision.calibrating ? "Calibrating (3s)" : "Calibrated";
    const alarmTxt = alarmActive ? "Audio Ringing" : "Audio Standby";
    detail.textContent = calTxt + " · " + alarmTxt;
  }

  function applyBodyClasses(visualState) {
    if (PAGE === "phone") {
      document.body.className = "state-" + visualState;
      return;
    }
    const scopeClass = fullSystemView ? "view-full" : "view-camera";
    document.body.className = scopeClass + " state-" + visualState;
  }

  function syncScopeButtons() {
    const btn = document.getElementById("toggle-full-btn");
    const sideBtn = document.getElementById("sidebar-full-btn");
    if (btn) {
      btn.textContent = fullSystemView
        ? "Switch to Camera-Only View"
        : "Show Full Fusion (IMU & SOS)";
    }
    if (sideBtn) {
      sideBtn.textContent = fullSystemView
        ? "Camera-Only View"
        : "Full Fusion (IMU & SOS)";
      sideBtn.classList.toggle("active", fullSystemView);
    }
    setText("sidebar-scope", fullSystemView ? "FULL FUSION" : "CAMERA-ONLY");
    setText("scope-badge", fullSystemView ? "FUSE" : "CAM");
    setText("scope-title", fullSystemView ? "Full Fusion (Vision + IMU)" : "Camera-Only MVP");
    setText(
      "scope-sub",
      fullSystemView ? "2-Stage Crash & Telegram SOS active" : "Drowsy, Look Away & Occlusion"
    );
  }

  function formatCameraSource(src) {
    const s = String(src || "none").toLowerCase();
    if (s === "phone") return "PHONE (WI-FI)";
    if (s === "laptop") return "LAPTOP (USB)";
    if (s === "laptop-browser") return "Laptop browser";
    if (s === "usb") return "USB CAM";
    return "STANDBY";
  }

  function renderSnapshot(snap) {
    if (!snap) return;
    latestSnap = snap;
    const state = snap.state || "ALERT";
    const mode = snap.mode || "CAR";
    const countdown = Number(snap.countdown ?? 10);
    const vision = snap.vision || {};
    const imu = snap.imu || {};
    const lookingAway = Boolean(vision.looking_away) && state === "ALERT";
    const visualState = lookingAway ? "LOOK_AWAY" : state;
    const sourceText = formatCameraSource(snap.camera_source);

    latestState = state;
    applyBodyClasses(visualState);
    syncAlarmLoop(visualState);
    updateAudioButton();

    const modePill = document.getElementById("mode-pill");
    if (modePill) {
      modePill.className = "pill mode-" + mode;
    }
    if (fullSystemView) {
      setText("mode-text", mode === "NINJA_IMU" ? "NINJA LEAD · IMU FALLBACK" : "CAR MODE");
    } else {
      setText(
        "mode-text",
        visualState === "NINJA_IMU"
          ? "CAMERA OCCLUDED"
          : visualState === "LOOK_AWAY"
          ? "DISTRACTED"
          : "CAMERA ACTIVE"
      );
    }

    setText("sidebar-alarm", snap.alarm_active ? "RINGING" : "STANDBY");
    setText("sidebar-source", sourceText);
    setText("camera-preview-source", sourceText);
    setText("diag-source", sourceText);

    const imuConnected = Boolean(imu.connected);
    const imuHz = Number(imu.sample_hz || 0);
    const imuLiveG = Number(imu.g_live ?? 1.0).toFixed(2);
    const imuGyro = Math.round(Number(imu.gyro_dps || 0));
    const imuTilt = Number(imu.tilt_deg || 0).toFixed(1);
    const imuLinkText = imuConnected ? "LIVE " + imuHz + "Hz" : "STANDBY";
    setText("sidebar-imu", imuLinkText);

    const tgPill = document.getElementById("tg-status-pill");
    if (tgPill) {
      tgPill.textContent = snap.telegram_configured
        ? "TELEGRAM READY + OFFLINE LOG"
        : "OFFLINE LOG ONLY";
    }

    if (PAGE === "dashboard") {
      const displayTitle =
        visualState === "LOOK_AWAY"
          ? "LOOK AWAY"
          : visualState === "NINJA_IMU" && !fullSystemView
          ? vision.low_light
            ? "LOW LIGHT"
            : "OCCLUDED"
          : state.replace("_", " ");
      setText("hero-state", displayTitle);
      setText("hero-note", snap.status_note || "");
      setText("alarm-state", snap.alarm_active ? "RINGING" : "STANDBY");
      setText(
        "diag-cal",
        vision.calibrating ? "Baseline: Calibrating (3s)" : "Baseline: Calibrated"
      );
      setText(
        "countdown-inline",
        state === "CRASH_COUNTDOWN" ? countdown + "s ACTIVE" : state === "SOS" ? "0s EXPIRED" : "10s READY"
      );
      setText("led-badge", state === "CRASH_COUNTDOWN" ? countdown + "s" : visualState);

      const potholeBadge = document.getElementById("pothole-badge");
      if (potholeBadge) {
        potholeBadge.classList.toggle("hidden", !snap.pothole_rejected);
      }

      const vConf = Math.round(Number(vision.confidence || 0) * 100);
      const iConf = Math.round(Number(imu.confidence || 0) * 100);
      const gPeak = Number(imu.g_peak || 0).toFixed(2);
      const vLabel = String(vision.label || "alert");

      const eyeStateText =
        vLabel === "drowsy"
          ? "Eyes Closed"
          : vLabel === "ninja_lead"
          ? "Eyes Covered"
          : vLabel === "no_driver"
          ? "No Face"
          : "Eyes Open";
      setText("seg-vision", "Agreement " + vConf + "%");
      setText("seg-eye", eyeStateText);
      setText("seg-pose", lookingAway ? "Look Away" : "Pose Forward");
      setText("seg-light", vision.low_light ? "Low Light" : "Light OK");
      updateInsetBanner(visualState, vision, snap.alarm_active);

      setText("vision-label", vLabel);
      setText("vision-conf", vConf + "%");
      setText("vision-light", eyeStateText.toUpperCase());
      setText("vision-cal", vision.calibrating ? "Calibrating" : "Ready");
      const vBar = document.getElementById("vision-bar");
      if (vBar) vBar.style.width = Math.max(0, Math.min(100, vConf)) + "%";

      const attnGood = !lookingAway && !vision.low_light && vLabel !== "ninja_lead" && vLabel !== "no_driver";
      setText(
        "attn-pill",
        lookingAway ? "LOOK AWAY" : vision.low_light ? "LOW LIGHT" : vLabel === "ninja_lead" ? "OCCLUDED" : "FORWARD"
      );
      setText(
        "attn-label",
        lookingAway ? "looking_away" : vision.low_light ? "low_light" : vLabel === "ninja_lead" ? "occluded" : "clear_view"
      );
      setText("attn-conf", attnGood ? "OK" : "ALERT");
      setText("attn-pose", lookingAway ? "Distracted" : "Forward");
      setText("attn-light", vision.low_light ? "Low Light" : "Normal");
      const attnBar = document.getElementById("attn-bar");
      if (attnBar) {
        attnBar.style.width = attnGood ? "100%" : "45%";
      }

      const imuLinkEl = document.getElementById("imu-link");
      if (imuLinkEl) {
        imuLinkEl.textContent = imuLinkText;
        imuLinkEl.className = imuConnected ? "pill mode-CAR" : "pill";
      }
      setText("imu-label", imu.label || "unknown");
      setText("imu-conf", iConf + "%");
      setText("imu-gpeak", gPeak + " G");
      setText("imu-live", imuLiveG + " G · " + imuGyro + "°/s");
      setText("imu-tilt", imuTilt + "°");
      setText(
        "imu-still",
        imu.post_impact_still
          ? "STILL / TILTED"
          : imu.verifying_crash
          ? "VERIFYING"
          : imu.label === "idle_parked"
          ? "PARKED"
          : "MOVING"
      );
      setText(
        "imu-stage",
        imu.post_impact_still
          ? "STAGE 2 LOCKED"
          : imu.verifying_crash
          ? "VERIFYING STILLNESS"
          : "ARMED"
      );
      const iBar = document.getElementById("imu-bar");
      if (iBar) iBar.style.width = Math.max(0, Math.min(100, iConf)) + "%";

      renderLedMatrix(visualState, countdown);
      renderActivityRows(snap.camera_events || [], snap.emergency_log || []);

      const overlay = document.getElementById("crash-overlay");
      if (overlay) {
        overlay.classList.toggle("hidden", state !== "CRASH_COUNTDOWN");
      }
      setText("overlay-countdown", String(countdown));
      setText(
        "overlay-info",
        "Peak Impact: " + gPeak + " G — Tap below if you are safe."
      );
      const oBar = document.getElementById("overlay-bar");
      if (oBar) {
        oBar.style.width = Math.max(0, Math.min(100, (countdown / 10) * 100)) + "%";
      }
    } else if (PAGE === "phone") {
      setText(
        "phone-kicker",
        mode === "NINJA_IMU" ? "Rider Safety Status" : "Driver Safety Status"
      );
      setText(
        "phone-state",
        visualState === "LOOK_AWAY" ? "LOOK AWAY" : state.replace("_", " ")
      );
      setText("phone-note", snap.status_note || "");
      setText("phone-vision", vision.label || "alert");
      setText(
        "phone-imu",
        imuConnected
          ? (imu.label || "normal_ride") + " (" + imuLiveG + "G)"
          : imu.label || "standby"
      );
      setText("phone-source", sourceText);
      updatePhoneCameraHint(snap.https_port);

      const cdBox = document.getElementById("phone-countdown-box");
      const cancelBtn = document.getElementById("phone-cancel-btn");
      const resetBtn = document.getElementById("phone-reset-btn");

      if (cdBox) cdBox.classList.toggle("hidden", state !== "CRASH_COUNTDOWN");
      if (cancelBtn) cancelBtn.classList.toggle("hidden", state !== "CRASH_COUNTDOWN");
      if (resetBtn) resetBtn.classList.toggle("hidden", state !== "SOS");

      setText("phone-countdown-num", String(countdown));
      const pBar = document.getElementById("phone-countdown-bar");
      if (pBar) {
        pBar.style.width = Math.max(0, Math.min(100, (countdown / 10) * 100)) + "%";
      }
    }
  }

  // --- Phone Browser Camera Streaming (/phone -> POST /api/frame) ---
  let phoneStream = null;
  let phoneStreaming = false;
  let phoneUpload = null;

  function updatePhoneCameraHint(httpsPort) {
    const hint = document.getElementById("phone-cam-hint");
    if (!hint) return;
    const isSecure =
      window.isSecureContext ||
      window.location.protocol === "https:" ||
      window.location.hostname === "localhost" ||
      window.location.hostname === "127.0.0.1";
    if (!isSecure && httpsPort) {
      const httpsUrl =
        "https://" + window.location.hostname + ":" + httpsPort + "/phone";
      hint.innerHTML =
        'Mobile browsers require HTTPS for camera access. Open <a class="inline-link" href="' +
        httpsUrl +
        '">' +
        httpsUrl +
        "</a> and accept the local certificate.";
      hint.classList.remove("hidden");
    } else if (!phoneStreaming) {
      hint.classList.add("hidden");
    }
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
      btn.textContent = "Start Phone Camera";
      btn.className = "btn btn-primary btn-block";
    }
    if (status) {
      status.textContent = "CAMERA OFF";
      status.className = "pill";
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
      if (hint) {
        const httpsPort = (latestSnap && latestSnap.https_port) || 8443;
        const httpsUrl =
          "https://" + window.location.hostname + ":" + httpsPort + "/phone";
        hint.innerHTML =
          'Camera API blocked over plain HTTP. Open <a class="inline-link" href="' +
          httpsUrl +
          '">' +
          httpsUrl +
          "</a> and tap Continue.";
        hint.classList.remove("hidden");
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
        btn.textContent = "Stop Phone Camera";
        btn.className = "btn btn-danger btn-block";
      }
      if (status) {
        status.textContent = "STREAMING";
        status.className = "pill mode-CAR";
      }
      if (hint) hint.classList.add("hidden");
      phoneUpload = new AbortController();
      pumpBrowserFrames(video, "phone", phoneUpload.signal, function (sent) {
        if (status) status.textContent = sent === null ? "RETRYING" : "LIVE · " + sent + "f";
      });
    } catch (err) {
      stopPhoneCamera();
      if (hint) {
        hint.textContent =
          "Camera permission denied or unavailable (" + (err && err.message ? err.message : err) + ").";
        hint.classList.remove("hidden");
      }
    }
  }

  // --- SSE + Polling Fallback ---
  let pollTimer = null;

  function startFallbackPolling() {
    if (pollTimer !== null) return;
    pollTimer = setInterval(function () {
      fetch("/api/state", { cache: "no-store" })
        .then(function (res) {
          return res.ok ? res.json() : null;
        })
        .then(function (snap) {
          if (snap) renderSnapshot(snap);
        })
        .catch(function () {});
    }, 1000);
  }

  function stopFallbackPolling() {
    if (pollTimer !== null) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function connectEvents() {
    const connPill = document.getElementById("conn-pill");
    if (typeof EventSource === "undefined") {
      if (connPill) connPill.textContent = "POLLING";
      setText("sidebar-conn", "POLLING");
      startFallbackPolling();
      return;
    }

    const es = new EventSource("/api/events");
    es.onopen = function () {
      if (connPill) connPill.textContent = "LIVE SSE";
      setText("sidebar-conn", "LIVE SSE");
      stopFallbackPolling();
    };
    es.onmessage = function (ev) {
      try {
        const snap = JSON.parse(ev.data);
        renderSnapshot(snap);
      } catch (_err) {}
    };
    es.onerror = function () {
      if (connPill) connPill.textContent = "RECONNECTING";
      setText("sidebar-conn", "RETRY");
      startFallbackPolling();
    };
  }

  // --- Section Tabs & Sidebar Nav ---
  function focusSection(target) {
    document.querySelectorAll("[data-tab]").forEach(function (el) {
      el.classList.toggle("active", el.dataset.tab === target);
    });
    document.querySelectorAll("[data-nav]").forEach(function (el) {
      el.classList.toggle("active", el.dataset.nav === target);
    });

    const simDrawer = document.getElementById("sim-drawer");
    if (target === "simulator" && simDrawer) {
      simDrawer.classList.remove("hidden");
      simDrawer.scrollIntoView({ behavior: "smooth", block: "nearest" });
      return;
    }

    const sectionMap = {
      overview: "overview-section",
      telemetry: "telemetry-section",
      activity: "activity-section",
    };
    const secId = sectionMap[target];
    const secEl = secId ? document.getElementById(secId) : null;
    if (secEl) {
      secEl.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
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

    function toggleFullScope() {
      fullSystemView = !fullSystemView;
      syncScopeButtons();
      if (latestSnap) {
        renderSnapshot(latestSnap);
      } else {
        applyBodyClasses(latestState);
      }
    }

    const audioBtn = document.getElementById("audio-btn");
    if (audioBtn) {
      audioBtn.addEventListener("click", toggleAudioArm);
    }

    const heroActionBtn = document.getElementById("hero-action-btn");
    if (heroActionBtn) {
      heroActionBtn.addEventListener("click", function () {
        if (latestState === "CRASH_COUNTDOWN" || latestState === "SOS") {
          postJson("/api/cancel", { reason: "hero_button" });
        } else {
          toggleAudioArm();
        }
      });
    }

    const toggleFullBtn = document.getElementById("toggle-full-btn");
    if (toggleFullBtn) {
      toggleFullBtn.addEventListener("click", toggleFullScope);
    }

    const sidebarFullBtn = document.getElementById("sidebar-full-btn");
    if (sidebarFullBtn) {
      sidebarFullBtn.addEventListener("click", toggleFullScope);
    }

    const toggleSim = document.getElementById("toggle-sim-btn");
    const simDrawer = document.getElementById("sim-drawer");
    if (toggleSim && simDrawer) {
      toggleSim.addEventListener("click", function () {
        simDrawer.classList.toggle("hidden");
      });
    }

    document.querySelectorAll("[data-tab]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        focusSection(btn.dataset.tab);
      });
    });

    document.querySelectorAll("[data-nav]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        focusSection(btn.dataset.nav);
      });
    });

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

    const phoneReset = document.getElementById("phone-reset-btn");
    if (phoneReset) {
      phoneReset.addEventListener("click", function () {
        postJson("/api/cancel", { reason: "phone_reset" });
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
              ? "Frames received, but too dark to check eyes. Check the privacy shutter or select another camera."
              : "Showing the feed received by the UNO Q");
          } else {
            setStatus(uploadFailed ? "Frames could not reach the UNO Q. Retrying…" : "Waiting for frames");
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
        setStatus("Camera unavailable here. Open the dashboard on localhost or HTTPS.");
        return;
      }
      setStatus("Waiting for camera permission");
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
          setStatus("Camera unavailable. Check the connection or choose another device.");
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
        setStatus("Local preview. Select Use this camera to send it to the UNO Q.");
      } catch (error) {
        if (request !== requestId) return;
        releaseCamera();
        select.disabled = select.options.length === 0;
        setStatus(error.name === "NotAllowedError" || error.name === "SecurityError"
          ? "Permission denied. Allow camera access in your browser and try again."
          : "Camera unavailable. Close other apps using it, check the privacy shutter, or select another camera.");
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
      setStatus("Waiting for frames from the selected camera");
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
      setStatus("Browser camera stopped");
      refreshPreview();
    });
    window.addEventListener("pagehide", releaseCamera);
    preview.addEventListener("toggle", function () {
      if (preview.open) refreshPreview();
      else showBoardImage(null);
    });
  }

  initLedMatrix();
  syncScopeButtons();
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
