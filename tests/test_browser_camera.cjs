const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const app = fs.readFileSync(path.join(__dirname, "../driveguard_ui/static/app.js"), "utf8");

function dashboard(openCamera, geolocation, expiresInMs = 60000) {
  const keys = ["camera-check-btn", "camera-check-panel", "camera-device", "camera-local-video",
    "camera-use-btn", "camera-stop-btn", "camera-preview-status", "camera-preview", "camera-preview-image",
    "phone-location-btn", "phone-location-status", "phone-location-details",
    "phone-location-coordinates", "phone-location-map"];
  const elements = Object.fromEntries(keys.map((key) => [key, {
    handlers: {}, options: [], classList: new class extends Set {
      remove(name) { this.delete(name); }
      toggle(name, on) { if (on) this.add(name); else this.delete(name); }
    }(key === "camera-preview-image" || key === "camera-local-video" ? ["hidden"] : []),
    addEventListener(name, fn) { this.handlers[name] = fn; },
    setAttribute() {},
    removeAttribute() {},
    focus() {},
    replaceChildren(...options) { this.options = options; },
    async play() {}, readyState: 2, videoWidth: 640, videoHeight: 480,
  }]));
  const uploads = [];
  const locations = [];
  elements["camera-preview"].open = true;
  elements["phone-location-details"].hidden = true;
  let events;
  const canvas = { getContext: () => ({ drawImage() {} }), toBlob: (callback) => callback({}) };
  vm.runInNewContext(app, {
    document: { body: { dataset: {} }, getElementById: (id) => elements[id] || null,
      querySelectorAll: () => [], createElement: () => canvas },
    window: { __DG_NO_AUTOCAM: true, isSecureContext: true, location: { protocol: "https:" }, addEventListener() {} },
    navigator: { geolocation, mediaDevices: {
      getUserMedia: openCamera,
      enumerateDevices: async () => ["first", "second"].map((id) => ({ kind: "videoinput", label: id, deviceId: id })),
    } },
    Option: function (text, value) { Object.assign(this, { text, value }); },
    EventSource: class { constructor() { events = this; } },
    URL: { createObjectURL: () => "blob:test", revokeObjectURL() {} },
    AbortController, AbortSignal, performance, crypto: require("node:crypto").webcrypto, clearTimeout,
    setTimeout: (...args) => setTimeout(...args).unref(),
    fetch: async (url, options) => {
      if (url === "/api/frame") uploads.push(options.headers["X-Camera-Source"]);
      if (url === "/api/sos/location") locations.push(JSON.parse(options.body));
      return { ok: url !== "/api/state", blob: async () => ({}),
        json: async () => ({ expires_in_ms: expiresInMs }) };
    },
  });
  return { elements, uploads, locations,
    source(camera_source) { events.onmessage({ data: JSON.stringify({ camera_source }) }); },
    async click(id, event = "click") {
    const target = elements[id];
    await target.handlers[event]({ target });
  } };
}

test("reports camera permission denial and a blocked camera distinctly", async () => {
  for (const [name, expected] of [["NotAllowedError", "permission denied"], ["NotReadableError", "unavailable"]]) {
    const ui = dashboard(async () => { throw Object.assign(new Error(), { name }); });
    await ui.click("camera-check-btn");
    assert.match(ui.elements["camera-preview-status"].textContent, new RegExp(expected));
    assert.deepEqual(ui.uploads, []);
  }
});

test("shares location only after opt-in and clears it when stopped", async () => {
  const ui = dashboard(null, { getCurrentPosition(success) {
    success({ coords: { latitude: 10, longitude: 106, accuracy: 30 }, timestamp: Date.now() });
  } });
  assert.deepEqual(ui.locations, []);
  assert.equal(ui.elements["phone-location-details"].hidden, true);
  await ui.click("phone-location-btn");
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(ui.locations[0].latitude, 10);
  assert.match(ui.elements["phone-location-status"].textContent, /available for SOS/);
  assert.equal(ui.elements["phone-location-details"].hidden, false);
  assert.match(ui.elements["phone-location-coordinates"].textContent, /10\.000000, 106\.000000.*30 m/);
  assert.equal(ui.elements["phone-location-map"].href, "https://www.google.com/maps?q=10.000000,106.000000");
  await ui.click("phone-location-btn");
  assert.deepEqual(ui.locations[1], { session: ui.locations[0].session, clear: true });
  assert.match(ui.elements["phone-location-status"].textContent, /off/i);
  assert.equal(ui.elements["phone-location-details"].hidden, true);
  assert.equal(ui.elements["phone-location-coordinates"].textContent, "");
});

test("hides the map when the lifetime returned by the board ends", async () => {
  const ui = dashboard(null, { getCurrentPosition(success) {
    success({ coords: { latitude: 10, longitude: 106, accuracy: 30 }, timestamp: Date.now() });
  } }, 20);
  await ui.click("phone-location-btn");
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(ui.elements["phone-location-details"].hidden, false);
  await new Promise((resolve) => setTimeout(resolve, 40));
  assert.equal(ui.elements["phone-location-details"].hidden, true);
  assert.match(ui.elements["phone-location-status"].textContent, /expired/);
  await ui.click("phone-location-btn");
});

test("checks locally, sends only on request, releases before switching and stops", async () => {
  let active = null;
  const stopped = [];
  const ui = dashboard(async ({ video }) => {
    assert.equal(active, null);
    const id = video.deviceId?.exact || "first";
    active = id;
    const track = { getSettings: () => ({ deviceId: id }), addEventListener() {},
      stop() { stopped.push(id); active = null; } };
    return { getTracks: () => [track], getVideoTracks: () => [track] };
  });
  await ui.click("camera-check-btn");
  assert.equal(active, "first");
  assert.equal(ui.elements["camera-device"].options.length, 2);
  assert.deepEqual(ui.uploads, []);
  assert.equal(ui.elements["camera-local-video"].classList.has("hidden"), false);
  assert.equal(ui.elements["camera-preview-image"].classList.has("hidden"), true);
  await ui.click("camera-use-btn");
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(ui.uploads, ["laptop-browser"]);
  assert.equal(ui.elements["camera-local-video"].classList.has("hidden"), true);
  ui.source("laptop-browser");
  await new Promise((resolve) => setTimeout(resolve, 160));
  assert.equal(ui.elements["camera-preview-image"].classList.has("hidden"), false);
  ui.elements["camera-device"].value = "second";
  await ui.click("camera-device", "change");
  assert.equal(active, "second");
  assert.deepEqual(stopped, ["first"]);
  assert.equal(ui.elements["camera-local-video"].classList.has("hidden"), false);
  assert.equal(ui.elements["camera-preview-image"].classList.has("hidden"), true);
  await ui.click("camera-stop-btn");
  assert.equal(active, null);
  assert.deepEqual(stopped, ["first", "second"]);
  assert.ok(ui.uploads.every((source) => source === "laptop-browser"));
});
