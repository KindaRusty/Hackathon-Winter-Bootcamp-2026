// DriveGuard Q — UNO Q STM32 (Zephyr) MCU sketch. Owner: Hùng (C)
//
// Responsibilities:
//   1. Poll Modulino Movement (Qwiic / Wire1) at a fixed 50 Hz and stream every
//      sample to the Linux MPU:  Bridge.notify("imu_sample", ax, ay, az, gx, gy, gz)
//      Units: accel in g, gyro in deg/s  (Hưng: record training data in the SAME units/order).
//   2. Provide RPCs for the Python fusion engine:
//        set_led_state(String state)  -> "PARKED|ALERT|LOOK_AWAY|DROWSY|NINJA_IMU|CRASH_COUNTDOWN|SOS"
//        set_countdown(int seconds)   -> digits shown during CRASH_COUNTDOWN
//   3. Render the LED Matrix non-blockingly so IMU polling never stalls.
//      RPC handlers only store state; loop() does all I2C + drawing.

#include <Arduino_Modulino.h>
#include <Arduino_RouterBridge.h>
#include <Arduino_LED_Matrix.h>

// ---------------------------------------------------------------- config
static const uint32_t SAMPLE_PERIOD_MS = 20;   // 50 Hz IMU stream
static const uint32_t RENDER_PERIOD_MS = 50;   // 20 fps matrix refresh
static const uint32_t IMU_RETRY_MS = 1000;     // non-blocking Qwiic reconnect cadence
static const uint8_t IMU_MAX_FAILS = 25;       // 500 ms consecutive read failures -> reconnect
static const int ROWS = 8;
static const int COLS = 13;
static const uint8_t ON = 7;                   // max brightness with 3 grayscale bits

// NOTE: On UNO Q the class is Arduino_LED_Matrix (on UNO R4 it is ArduinoLEDMatrix).
Arduino_LED_Matrix matrix;
ModulinoMovement movement;

enum LedState { S_PARKED, S_ALERT, S_LOOK_AWAY, S_DROWSY, S_NINJA, S_COUNTDOWN, S_SOS };

volatile int g_state = S_ALERT;
volatile int g_countdown = 10;
bool g_imu_ok = false;

uint32_t g_last_sample = 0;
uint32_t g_last_render = 0;
uint32_t g_last_imu_retry = 0;
uint8_t g_imu_fail_count = 0;
uint8_t frame[ROWS * COLS];

// ---------------------------------------------------------------- 3x5 font
// Each glyph = 5 rows, 3 bits per row (bit2 = left column).
struct Glyph { char c; uint8_t rows[5]; };
static const Glyph FONT[] = {
  {'0', {7, 5, 5, 5, 7}}, {'1', {2, 6, 2, 2, 7}}, {'2', {7, 1, 7, 4, 7}},
  {'3', {7, 1, 7, 1, 7}}, {'4', {5, 5, 7, 1, 1}}, {'5', {7, 4, 7, 1, 7}},
  {'6', {7, 4, 7, 5, 7}}, {'7', {7, 1, 1, 1, 1}}, {'8', {7, 5, 7, 5, 7}},
  {'9', {7, 5, 7, 1, 7}}, {'S', {7, 4, 7, 1, 7}}, {'O', {7, 5, 5, 5, 7}},
  {'K', {5, 5, 6, 5, 5}}, {'Z', {7, 1, 2, 4, 7}}, {'P', {7, 5, 7, 4, 4}},
  {'I', {7, 2, 2, 2, 7}}, {'M', {5, 7, 7, 5, 5}}, {'U', {5, 5, 5, 5, 7}},
  {'!', {2, 2, 2, 0, 2}},
};

static const uint8_t* glyphFor(char c) {
  for (unsigned i = 0; i < sizeof(FONT) / sizeof(FONT[0]); i++) {
    if (FONT[i].c == c) return FONT[i].rows;
  }
  return nullptr;
}

static void clearFrame() { memset(frame, 0, sizeof(frame)); }

static void setPixel(int r, int c) {
  if (r >= 0 && r < ROWS && c >= 0 && c < COLS) frame[r * COLS + c] = ON;
}

// Draw centered text using the 3x5 font, top row at `row0`.
static void drawText(const char* text, int row0 = 1) {
  int n = strlen(text);
  int width = n * 3 + (n - 1);
  int x = (COLS - width) / 2;
  for (int i = 0; i < n; i++) {
    const uint8_t* g = glyphFor(text[i]);
    if (g) {
      for (int r = 0; r < 5; r++)
        for (int c = 0; c < 3; c++)
          if (g[r] & (1 << (2 - c))) setPixel(row0 + r, x + c);
    }
    x += 4;
  }
}

// Bottom-row bar: lights `filled` of 13 LEDs.
static void drawBar(int filled) {
  for (int c = 0; c < filled && c < COLS; c++) setPixel(ROWS - 1, c);
}

// ---------------------------------------------------------------- RPC handlers
void set_led_state(String state) {
  if (state == "PARKED") g_state = S_PARKED;
  else if (state == "ALERT") g_state = S_ALERT;
  else if (state == "DROWSY") g_state = S_DROWSY;
  else if (state == "LOOK_AWAY") g_state = S_LOOK_AWAY;
  else if (state == "NINJA_IMU") g_state = S_NINJA;
  else if (state == "CRASH_COUNTDOWN") g_state = S_COUNTDOWN;
  else if (state == "SOS") g_state = S_SOS;
}

void set_countdown(int seconds) {
  if (seconds < 0) seconds = 0;
  if (seconds > 99) seconds = 99;
  g_countdown = seconds;
}

// ---------------------------------------------------------------- rendering
static void render(uint32_t now) {
  clearFrame();
  bool blinkFast = (now / 250) % 2 == 0;
  bool blinkSlow = (now / 400) % 2 == 0;

  switch (g_state) {
    case S_PARKED:
      drawText("P");
      break;
    case S_ALERT:
      drawText("OK");
      break;
    case S_LOOK_AWAY:
      // Wide "!" — identical to the dashboard LED mirror (app.js LED_PATTERNS.LOOK_AWAY).
      for (int r = 1; r <= 3; r++)
        for (int c = 5; c <= 7; c++) setPixel(r, c);
      for (int c = 5; c <= 7; c++) setPixel(5, c);
      break;
    case S_DROWSY:
      drawText(blinkFast ? "ZZZ" : "!");
      break;
    case S_NINJA: {
      drawText("IMU");
      setPixel(ROWS - 1, (now / 100) % COLS);  // moving "IMU live" heartbeat dot
      break;
    }
    case S_COUNTDOWN: {
      char buf[4];
      snprintf(buf, sizeof(buf), "%d", (int)g_countdown);
      drawText(buf);
      if (blinkFast) drawBar((g_countdown * COLS + 9) / 10);
      break;
    }
    case S_SOS:
      if (blinkSlow) drawText("SOS");
      break;
  }

  if (!g_imu_ok && blinkSlow) setPixel(0, COLS - 1);  // top-right dot = IMU missing
  matrix.draw(frame);
}

// ---------------------------------------------------------------- setup / loop
void setup() {
  matrix.begin();
  matrix.setGrayscaleBits(3);
  clearFrame();
  drawText("OK");
  matrix.draw(frame);

  Bridge.begin();
  Bridge.provide_safe("set_led_state", set_led_state);
  Bridge.provide_safe("set_countdown", set_countdown);

  Modulino.begin(Wire1);  // UNO Q Qwiic connector is on Wire1
  for (int attempt = 0; attempt < 10 && !g_imu_ok; attempt++) {
    g_imu_ok = movement.begin();
    if (!g_imu_ok) delay(200);
  }

  uint32_t now = millis();
  g_last_sample = now;
  g_last_render = now;
  g_last_imu_retry = now;
}

void loop() {
  uint32_t now = millis();

  if (!g_imu_ok && now - g_last_imu_retry >= IMU_RETRY_MS) {
    g_last_imu_retry = now;
    g_imu_ok = movement.begin();
    g_imu_fail_count = 0;
  }

  if (g_imu_ok && now - g_last_sample >= SAMPLE_PERIOD_MS) {
    // Keep a steady cadence; if we fell far behind, resync instead of bursting.
    g_last_sample = (now - g_last_sample > 5 * SAMPLE_PERIOD_MS) ? now : g_last_sample + SAMPLE_PERIOD_MS;
    if (movement.update()) {
      g_imu_fail_count = 0;
      Bridge.notify("imu_sample",
                    movement.getX(), movement.getY(), movement.getZ(),
                    movement.getRoll(), movement.getPitch(), movement.getYaw());
    } else if (++g_imu_fail_count >= IMU_MAX_FAILS) {
      g_imu_ok = false;
      g_imu_fail_count = 0;
      g_last_imu_retry = now;
    }
  }

  if (now - g_last_render >= RENDER_PERIOD_MS) {
    g_last_render = now;
    render(now);
  }
}
