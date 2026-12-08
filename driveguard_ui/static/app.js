(function () {
  "use strict";

  const PAGE = document.body.dataset.page || "dashboard";

  // 8 rows x 12 cols pixel patterns mirroring Arduino UNO Q LED Matrix
  const LED_PATTERNS = {
    PARKED: [
      "............",
      "....PPPP....",
      "....P..P....",
      "....PPPP....",
      "....P.......",
      "....P.......",
      "............",
      "............",
    ],
    ALERT: [
      "............",
      ".OOO...K..K.",
      ".O.O...K.K..",
      ".O.O...KK...",
      ".O.O...K.K..",
      ".OOO...K..K.",
      "............",
      "............",
    ],
    DROWSY: [
      ".....!!.....",
      ".....!!.....",
      ".....!!.....",
      ".....!!.....",
      ".....!!.....",
      "............",
      ".....!!.....",
      ".....!!.....",
    ],
    NINJA_IMU: [
      "............",
      ".I.M...M.U.U",
      ".I.MM.MM.U.U",
      ".I.M.M.M.U.U",
      ".I.M...M.U.U",
      ".I.M...M.UUU",
      "............",
      "............",
    ],
    SOS: [
      "............",
      ".SSS.OOO.SSS",
      ".S...O.O.S..",
      ".SSS.O.O.SSS",
      "...S.O.O...S",
      ".SSS.OOO.SSS",
      "............",
      "............",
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

  // --- Web Audio API wake-up & SOS synthesizer ---
  let audioCtx = null;
  let audioArmed = false;
  let alarmTimer = null;
  let activeAlarmKind = null;
  let flashPhase = false;
  let latestState = "ALERT";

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

  function syncAlarmLoop(state) {
    let targetKind = null;
    if (state === "DROWSY") targetKind = "drowsy";
    else if (state === "CRASH_COUNTDOWN") targetKind = "countdown";
    else if (state === "SOS") targetKind = "sos";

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
      } else if (targetKind === "countdown") {
        playTone(1180, 180, "square", 0.30);
      } else if (targetKind === "sos") {
        playTone(flashPhase ? 1320 : 880, 300, "square", 0.32);
      }
    }

    tick();
    const intervalMs = targetKind === "drowsy" ? 360 : targetKind === "countdown" ? 950 : 600;
    alarmTimer = setInterval(tick, intervalMs);
  }

  // --- LED Matrix Renderer ---
  function initLedMatrix() {
    const container = document.getElementById("led-matrix");
    if (!container) return;
    container.innerHTML = "";
    for (let i = 0; i < 96; i++) {
      const cell = document.createElement("div");
      cell.className = "led-cell";
      container.appendChild(cell);
    }
  }

  function buildCountdownRows(num) {
    const clamped = Math.max(0, Math.min(99, Number(num) || 0));
    const text = String(clamped);
    const grid = Array.from({ length: 8 }, function () {
      return Array(12).fill(".");
    });

    if (text.length === 1) {
      const glyph = DIGITS[Number(text)];
      for (let r = 0; r < 5; r++) {
        for (let c = 0; c < 3; c++) {
          if (glyph[r][c] === "#") grid[r + 1][c + 4] = "#";
        }
      }
    } else {
      const d1 = DIGITS[Number(text[0])];
      const d2 = DIGITS[Number(text[1])];
      for (let r = 0; r < 5; r++) {
        for (let c = 0; c < 3; c++) {
          if (d1[r][c] === "#") grid[r + 1][c + 2] = "#";
          if (d2[r][c] === "#") grid[r + 1][c + 7] = "#";
        }
      }
    }
    return grid.map(function (row) {
      return row.join("");
    });
  }

  function renderLedMatrix(state, countdown) {
    const container = document.getElementById("led-matrix");
    if (!container) return;
    const rows =
      state === "CRASH_COUNTDOWN"
        ? buildCountdownRows(countdown)
        : LED_PATTERNS[state] || LED_PATTERNS.ALERT;

    const cells = container.children;
    for (let r = 0; r < 8; r++) {
      const line = rows[r] || "............";
      for (let c = 0; c < 12; c++) {
        const idx = r * 12 + c;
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

  function renderLogs(logs) {
    const tbody = document.getElementById("log-tbody");
    if (!tbody) return;
    if (!Array.isArray(logs) || logs.length === 0) {
      tbody.innerHTML =
        '<tr><td colspan="5" class="empty-cell">No emergency incidents recorded yet.</td></tr>';
      return;
    }

    tbody.innerHTML = "";
    logs.forEach(function (item) {
      const tr = document.createElement("tr");

      const tdTime = document.createElement("td");
      tdTime.className = "tabular";
      tdTime.textContent = formatLocalTime(item.time_local);

      const tdEvent = document.createElement("td");
      tdEvent.style.color = "var(--text)";
      tdEvent.style.fontWeight = "500";
      const prefix = item.is_test ? "[TEST] " : "";
      tdEvent.textContent = prefix + (item.state || "SOS") + " (" + (item.source || "system") + ")";

      const tdLoc = document.createElement("td");
      tdLoc.textContent = (item.mode || "CAR") + " · " + (item.location || "");

      const tdDelivery = document.createElement("td");
      const badge = document.createElement("span");
      const tg = String(item.telegram_status || "offline_only");
      if (tg === "sent") {
        badge.className = "status-badge ok";
        badge.textContent = "TG SENT";
      } else if (tg.startsWith("failed")) {
        badge.className = "status-badge danger";
        badge.textContent = "OFFLINE SAVED (TG ERR)";
      } else {
        badge.className = "status-badge warn";
        badge.textContent = "OFFLINE SAVED";
      }
      tdDelivery.appendChild(badge);

      const tdG = document.createElement("td");
      tdG.className = "num";
      tdG.style.color = "var(--text)";
      tdG.textContent = Number(item.g_peak || 0).toFixed(2) + " G";

      tr.appendChild(tdTime);
      tr.appendChild(tdEvent);
      tr.appendChild(tdLoc);
      tr.appendChild(tdDelivery);
      tr.appendChild(tdG);
      tbody.appendChild(tr);
    });
  }

  function updateInsetBanner(state, mode, alarmActive) {
    const badge = document.getElementById("inset-badge");
    const detail = document.getElementById("inset-detail");
    if (!badge || !detail) return;

    if (state === "ALERT") {
      badge.className = "status-badge ok";
      badge.textContent = "Nominal";
    } else if (state === "NINJA_IMU") {
      badge.className = "status-badge warn";
      badge.textContent = "IMU Fallback";
    } else if (state === "DROWSY") {
      badge.className = "status-badge warn";
      badge.textContent = "Wake Alarm";
    } else if (state === "CRASH_COUNTDOWN") {
      badge.className = "status-badge danger";
      badge.textContent = "Countdown";
    } else if (state === "SOS") {
      badge.className = "status-badge danger";
      badge.textContent = "SOS Active";
    } else {
      badge.className = "status-badge muted";
      badge.textContent = "Parked";
    }

    const pipeline = mode === "NINJA_IMU" ? "IMU Fallback (Occluded)" : "Vision Primary";
    const alarmTxt = alarmActive ? "Audio Ringing" : "Audio Standby";
    detail.textContent = pipeline + " · " + alarmTxt;
  }

  function renderSnapshot(snap) {
    if (!snap) return;
    const state = snap.state || "ALERT";
    const mode = snap.mode || "CAR";
    const countdown = Number(snap.countdown ?? 10);
    const vision = snap.vision || {};
    const imu = snap.imu || {};
    latestState = state;

    document.body.className = "state-" + state;
    syncAlarmLoop(state);
    updateAudioButton();

    const modePill = document.getElementById("mode-pill");
    if (modePill) {
      modePill.className = "pill mode-" + mode;
    }
    setText("mode-text", mode === "NINJA_IMU" ? "NINJA LEAD · IMU FALLBACK" : "CAR MODE");
    setText("sidebar-mode", mode);
    setText("sidebar-alarm", snap.alarm_active ? "RINGING" : "STANDBY");

    const tgPill = document.getElementById("tg-status-pill");
    if (tgPill) {
      tgPill.textContent = snap.telegram_configured
        ? "TELEGRAM READY + OFFLINE LOG"
        : "OFFLINE LOG ONLY";
    }

    if (PAGE === "dashboard") {
      setText("hero-state", state.replace("_", " "));
      setText("hero-note", snap.status_note || "");
      setText("alarm-state", "Alarm: " + (snap.alarm_active ? "RINGING" : "STANDBY"));
      setText(
        "countdown-inline",
        state === "CRASH_COUNTDOWN" ? countdown + "s ACTIVE" : state === "SOS" ? "0s EXPIRED" : "10s READY"
      );
      setText("led-badge", state === "CRASH_COUNTDOWN" ? countdown + "s" : state);

      const potholeBadge = document.getElementById("pothole-badge");
      if (potholeBadge) {
        potholeBadge.classList.toggle("hidden", !snap.pothole_rejected);
      }

      const vConf = Math.round(Number(vision.confidence || 0) * 100);
      const iConf = Math.round(Number(imu.confidence || 0) * 100);
      const gPeak = Number(imu.g_peak || 0).toFixed(2);

      setText("seg-vision", "Vision " + vConf + "%");
      setText("seg-imu", "IMU " + iConf + "%");
      setText("seg-gpeak", "Peak " + gPeak + " G");
      setText("seg-filter", imu.post_impact_still ? "Stage 2 Locked" : "2-Stage Armed");
      updateInsetBanner(state, mode, snap.alarm_active);

      setText("vision-label", vision.label || "unknown");
      setText("vision-conf", vConf + "%");
      setText("vision-light", vision.low_light ? "LOW LIGHT" : "LIGHTING OK");
      const vBar = document.getElementById("vision-bar");
      if (vBar) vBar.style.width = Math.max(0, Math.min(100, vConf)) + "%";

      setText("imu-label", imu.label || "unknown");
      setText("imu-conf", iConf + "%");
      setText("imu-gpeak", gPeak + " G");
      setText("imu-still", imu.post_impact_still ? "STILL / TILTED" : "MOVING");
      setText("imu-stage", imu.post_impact_still ? "STAGE 2 LOCKED" : "ARMED");
      const iBar = document.getElementById("imu-bar");
      if (iBar) iBar.style.width = Math.max(0, Math.min(100, iConf)) + "%";

      renderLedMatrix(state, countdown);
      renderLogs(snap.emergency_log || []);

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
      setText("phone-state", state.replace("_", " "));
      setText("phone-note", snap.status_note || "");
      setText("phone-vision", vision.label || "alert");
      setText("phone-gpeak", Number(imu.g_peak || 0).toFixed(2) + " G");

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
  }

  initLedMatrix();
  bindEvents();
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
