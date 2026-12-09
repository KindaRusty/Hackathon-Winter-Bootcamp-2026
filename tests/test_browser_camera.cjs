const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const app = fs.readFileSync(path.join(__dirname, "../driveguard_ui/static/app.js"), "utf8");

function dashboard(openCamera) {
  const keys = ["camera-check-btn", "camera-check-panel", "camera-device", "camera-local-video",
    "camera-use-btn", "camera-stop-btn", "camera-preview-status", "camera-preview", "camera-preview-image"];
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
  elements["camera-preview"].open = true;
  let events;
  const canvas = { getContext: () => ({ drawImage() {} }), toBlob: (callback) => callback({}) };
  vm.runInNewContext(app, {
    document: { body: { dataset: {} }, getElementById: (id) => elements[id] || null,
      querySelectorAll: () => [], createElement: () => canvas },
    window: { isSecureContext: true, addEventListener() {} },
    navigator: { mediaDevices: {
      getUserMedia: openCamera,
      enumerateDevices: async () => ["first", "second"].map((id) => ({ kind: "videoinput", label: id, deviceId: id })),
    } },
    Option: function (text, value) { Object.assign(this, { text, value }); },
    EventSource: class { constructor() { events = this; } },
    URL: { createObjectURL: () => "blob:test", revokeObjectURL() {} },
    AbortController, AbortSignal, performance, clearTimeout,
    setTimeout: (...args) => setTimeout(...args).unref(),
    fetch: async (url, options) => {
      if (url === "/api/frame") uploads.push(options.headers["X-Camera-Source"]);
      return { ok: url !== "/api/state", blob: async () => ({}) };
    },
  });
  return { elements, uploads,
    source(camera_source) { events.onmessage({ data: JSON.stringify({ camera_source }) }); },
    async click(id, event = "click") {
    const target = elements[id];
    await target.handlers[event]({ target });
  } };
}

test("reports camera permission denial and a blocked camera distinctly", async () => {
  for (const [name, expected] of [["NotAllowedError", "bị từ chối"], ["NotReadableError", "chưa khả dụng"]]) {
    const ui = dashboard(async () => { throw Object.assign(new Error(), { name }); });
    await ui.click("camera-check-btn");
    assert.match(ui.elements["camera-preview-status"].textContent, new RegExp(expected));
    assert.deepEqual(ui.uploads, []);
  }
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
