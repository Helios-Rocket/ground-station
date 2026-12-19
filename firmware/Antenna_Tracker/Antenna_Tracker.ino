/*
  Helios antenna tracker firmware: Alfredo NoU2 (ESP32)
  ------------------------------------------------------
  Points a pan/tilt mount at azimuth/elevation commands from the ground station
  (tracker plugin, auto-aim) over USB serial, 115200 8N1.

  Each axis is configured at run time (SET ... then SAVE, kept in flash):
    servo  hobby servo on a NoU2 servo port (1-4). Open loop: the reported
           position is the commanded one. Default for both axes.
    enc    DC motor on a motor port (1-6) + quadrature encoder (two GPIOs),
           closed loop, optional home switch. Relative: HOME or ZERO it.
    pot    DC motor + potentiometer on an ADC pin, closed loop, absolute.

  Default mount: two servos that each turn -180..+180 deg (servo_lo/servo_hi:
  the axis angle at us_min/us_max). Pan covers every azimuth; tilt runs from the
  horizon (0) through the zenith (90) to the far horizon (180). A pan with less
  than a full turn (a 180 deg servo) reaches the azimuths behind it by "flip":
  pan + 180 and the tilt tipped over the top. flip 1 (default) does that only for
  a direction out of reach otherwise, so changing azimuth never moves the tilt;
  flip 2 also does it to save a long pan swing at the end stop (the tilt then
  swings over the top as the azimuth crosses it).

  ----------------------------------------------------------------- PROTOCOL
  Lines of ASCII, ended by \n (\r ignored), case-insensitive, at most 120
  characters. Angles in degrees: azimuth clockwise from true north (after
  the "north" setting), elevation above the horizon.

  Ground station -> tracker
    HELLO                 -> ID HELIOS-TRACKER <firmware> <protocol> <name>
    ENABLE / DISABLE      motors on / off (off: servos limp, motors coast)
    POINT <az> <el>       go there (shortest way, speed/accel limited)
    AXES <pan> <tilt>     move the axes themselves, in axis degrees (no north, no
                          flip): for testing and setting limits; no ACK
    STOP                  stop where it is now
    JOG <daz> <del>       move by that much from the current target
    HOME                  find the home switches (enc axes) and go to park
    ZERO <az> <el>        "the mount points at az/el right now": aligns it
    STATUS                send POS now (also the link heartbeat)
    SET <key> <value>     change a setting (CONFIG lists them)
    GET <key>             -> CFG <key> <value>
    CONFIG                -> one CFG line per setting
    SAVE / DEFAULTS       keep settings in flash / back to factory settings
    RESET                 reboot
    HELP                  -> "# ..." lines

  Tracker -> ground station
    POS <az> <el> <state> <target_az> <target_el>
                          at "rate" Hz, and at once when the state changes.
                          state: disabled idle moving homing nolink limit fault
    ACK <command>         accepted (not sent for POINT and STATUS: POS confirms)
    ERR <text>            rejected, or a fault
    ID ..., CFG ..., # ...   replies to HELLO / GET / CONFIG / HELP

  Safety
    - Boots DISABLED (unless auto_enable 1).
    - Link watchdog: with link_timeout > 0, if nothing arrives from the ground
      station for that many seconds the mount stops where it is (state nolink)
      until the next line. The ground station sends STATUS every second.
    - Every target is clamped to the axis limits (state limit while clamped).
    - Homing gives up after 30 s (state fault, motors stopped).

  Wiring notes (NoU2 pins used by the board: motors 12-15,18,19,21-23,27,32,33;
  servos 16,17,25,26; LED 2). Free for encoders/switches/pots: 4, 5, 34, 35,
  36 (VP), 39 (VN). 34-39 are input-only with NO internal pull-ups: use
  external pull-ups (10k to 3.3 V) for switches and open-collector encoders.
  Pots: ADC1 pins only (32-39); 34/35/36/39 are free.
*/

#include <Alfredo_NoU2.h>
#include <Preferences.h>
#include <stddef.h>
#include "soc/gpio_reg.h"

#define FW_VERSION "1.0.0"
#define PROTO_VERSION 1
#define CFG_MAGIC 0x48545232UL  // "HTR2": bump when Config changes layout

// =====================================================================
//  Configuration (SET / GET / SAVE)
// =====================================================================
enum AxisKind : uint8_t { KIND_SERVO = 0, KIND_ENC = 1, KIND_POT = 2 };

struct AxisCfg {
  uint8_t kind;        // AxisKind
  uint8_t port;        // servo port 1-4 / motor port 1-6
  int8_t dir;          // +1 or -1: flips the direction of motion
  float minDeg;        // soft limits, in axis degrees (pan: from the mount's
  float maxDeg;        //   zero; tilt: 0 = horizon, 90 = zenith)
  float speed;         // max speed, deg/s
  float accel;         // max acceleration, deg/s^2
  float park;          // where HOME (and power-up) puts it, axis degrees
  float trim;          // added to the measured position (ZERO sets it)
  // servo: the pulse at each end of its travel, and the axis angle there. The
  // soft limits (min/max) are separate and may be narrower.
  uint16_t usMin;
  uint16_t usMax;
  float servoLo;       // axis degrees at usMin
  float servoHi;       // axis degrees at usMax
  // enc
  int8_t encA;
  int8_t encB;
  float countsPerDeg;  // quadrature counts (x4) per axis degree
  // pot
  int8_t potPin;
  int16_t potLo;       // ADC reading at potLoDeg
  int16_t potHi;       // ADC reading at potHiDeg
  float potLoDeg;
  float potHiDeg;
  // closed loop (enc, pot)
  float kp;            // motor output per degree of error
  float ki;            // per degree-second
  float kd;            // per degree/second
  float outMax;        // 0..1
  float outMin;        // 0..1: smallest output that moves the mount
  float tol;           // "there" within this many degrees (output 0)
  // home switch (enc): -1 = none
  int8_t homePin;
  uint8_t homeLow;     // 1: switch reads LOW when pressed
  float homeDeg;       // axis position where the switch trips
  float homeOut;       // signed motor output while seeking the switch
};

struct Config {
  uint32_t magic;
  AxisCfg az;
  AxisCfg el;
  float north;         // true azimuth the pan zero faces
  uint8_t flip;        // 0 never, 1 only when out of reach otherwise, 2 also at the end stop
  float rate;          // POS reports per second
  float linkTimeout;   // s; 0 = off
  uint8_t autoEnable;  // 1: enable at power-up
  char name[16];
};

Config cfg;
Preferences prefs;

// Declared up here: the Arduino builder puts function prototypes before the
// first function, so the types they use must come first.
struct Key { const char* name; char type; size_t off; };
enum State : uint8_t { ST_DISABLED, ST_IDLE, ST_MOVING, ST_HOMING, ST_NOLINK, ST_LIMIT, ST_FAULT };

void setDefaults() {
  memset(&cfg, 0, sizeof cfg);
  cfg.magic = CFG_MAGIC;
  AxisCfg base = {};
  base.kind = KIND_SERVO;
  base.dir = 1;
  base.speed = 60;
  base.accel = 120;
  base.usMin = 540;            // the NoU2 library's default servo range
  base.usMax = 2300;
  base.servoLo = -180;         // +-180 deg servos
  base.servoHi = 180;
  base.encA = -1;
  base.encB = -1;
  base.countsPerDeg = 10;
  base.potPin = -1;
  base.potLo = 0;
  base.potHi = 4095;
  base.potLoDeg = 0;
  base.potHiDeg = 270;
  base.kp = 0.04;
  base.ki = 0.0;
  base.kd = 0.002;
  base.outMax = 0.8;
  base.outMin = 0.12;
  base.tol = 0.3;
  base.homePin = -1;
  base.homeLow = 1;
  base.homeDeg = 0;
  base.homeOut = -0.25;

  cfg.az = base;               // pan: servo port 1, the whole turn
  cfg.az.port = 1;
  cfg.az.minDeg = -180;
  cfg.az.maxDeg = 180;
  cfg.az.park = 0;
  cfg.el = base;               // tilt: servo port 2, horizon to horizon
  cfg.el.port = 2;
  cfg.el.minDeg = 0;
  cfg.el.maxDeg = 180;
  cfg.el.park = 0;
  cfg.north = 0;
  cfg.flip = 1;
  cfg.rate = 10;
  cfg.linkTimeout = 3;
  cfg.autoEnable = 0;
  strncpy(cfg.name, "tracker", sizeof cfg.name - 1);
}

// Settings table: types f float, b uint8 (0/1 or small), i int8, u uint16,
// s int16, k axis kind, n name. (struct Key is declared above.)
#define AX(ax, field, nm, t) { #ax "." nm, t, offsetof(Config, ax) + offsetof(AxisCfg, field) }
#define AXIS_KEYS(ax) \
  AX(ax, kind, "kind", 'k'), AX(ax, port, "port", 'b'), AX(ax, dir, "dir", 'i'), \
  AX(ax, minDeg, "min", 'f'), AX(ax, maxDeg, "max", 'f'), AX(ax, speed, "speed", 'f'), \
  AX(ax, accel, "accel", 'f'), AX(ax, park, "park", 'f'), AX(ax, trim, "trim", 'f'), \
  AX(ax, usMin, "us_min", 'u'), AX(ax, usMax, "us_max", 'u'), \
  AX(ax, servoLo, "servo_lo", 'f'), AX(ax, servoHi, "servo_hi", 'f'), \
  AX(ax, encA, "enc_a", 'i'), AX(ax, encB, "enc_b", 'i'), AX(ax, countsPerDeg, "cpd", 'f'), \
  AX(ax, potPin, "pot_pin", 'i'), AX(ax, potLo, "pot_lo", 's'), AX(ax, potHi, "pot_hi", 's'), \
  AX(ax, potLoDeg, "pot_lo_deg", 'f'), AX(ax, potHiDeg, "pot_hi_deg", 'f'), \
  AX(ax, kp, "kp", 'f'), AX(ax, ki, "ki", 'f'), AX(ax, kd, "kd", 'f'), \
  AX(ax, outMax, "out_max", 'f'), AX(ax, outMin, "out_min", 'f'), AX(ax, tol, "tol", 'f'), \
  AX(ax, homePin, "home_pin", 'i'), AX(ax, homeLow, "home_low", 'b'), \
  AX(ax, homeDeg, "home_deg", 'f'), AX(ax, homeOut, "home_out", 'f')

const Key KEYS[] = {
  {"name", 'n', offsetof(Config, name)},
  {"north", 'f', offsetof(Config, north)},
  {"flip", 'b', offsetof(Config, flip)},
  {"rate", 'f', offsetof(Config, rate)},
  {"link_timeout", 'f', offsetof(Config, linkTimeout)},
  {"auto_enable", 'b', offsetof(Config, autoEnable)},
  AXIS_KEYS(az),
  AXIS_KEYS(el),
};
const size_t NKEYS = sizeof KEYS / sizeof KEYS[0];
const char* KIND_NAMES[] = {"servo", "enc", "pot"};

// =====================================================================
//  Hardware
// =====================================================================
NoU_Motor motor1(1), motor2(2), motor3(3), motor4(4), motor5(5), motor6(6);
NoU_Servo servo1(1), servo2(2), servo3(3), servo4(4);
NoU_Motor* const MOTORS[] = {&motor1, &motor2, &motor3, &motor4, &motor5, &motor6};
NoU_Servo* const SERVOS[] = {&servo1, &servo2, &servo3, &servo4};

// Quadrature decoding in an interrupt: reads the pins straight from the GPIO
// registers (IRAM-safe), x4 resolution.
struct Encoder {
  volatile int32_t count;
  volatile uint8_t last;
  int8_t a, b;
};

static inline uint8_t IRAM_ATTR fastRead(int8_t pin) {
  return pin < 32 ? (REG_READ(GPIO_IN_REG) >> pin) & 1 : (REG_READ(GPIO_IN1_REG) >> (pin - 32)) & 1;
}

static void IRAM_ATTR encoderIsr(void* arg) {
  static const int8_t STEP[16] = {0, -1, 1, 0, 1, 0, 0, -1, -1, 0, 0, 1, 0, 1, -1, 0};
  Encoder* e = (Encoder*)arg;
  uint8_t s = (fastRead(e->a) << 1) | fastRead(e->b);
  e->count += STEP[(e->last << 2) | s];
  e->last = s;
}

// =====================================================================
//  Axis: motion profile + driver
// =====================================================================
const char* STATE_NAMES[] = {"disabled", "idle", "moving", "homing", "nolink", "limit", "fault"};

struct Axis {
  const char* label;
  AxisCfg* c;
  Encoder enc = {0, 0, -1, -1};
  bool encAttached = false;
  float target = 0;      // where it is going (axis degrees)
  float setpoint = 0;    // the motion profile's position now
  float vel = 0;         // the profile's speed, deg/s
  float integ = 0;       // PID integral
  float lastPos = 0;
  float encOffset = 0;   // enc: degrees added to counts/cpd (HOME sets it)
  bool homed = false;    // enc: position known (HOME or ZERO done)
  bool homing = false;
  uint32_t homeStart = 0;

  Axis(const char* l, AxisCfg* cfg) : label(l), c(cfg) {}

  NoU_Motor* motor() { return c->port >= 1 && c->port <= 6 ? MOTORS[c->port - 1] : nullptr; }
  NoU_Servo* servo() { return c->port >= 1 && c->port <= 4 ? SERVOS[c->port - 1] : nullptr; }

  // Hardware setup for the current configuration (again after SET).
  void begin() {
    if (encAttached) {
      detachInterrupt(enc.a);
      detachInterrupt(enc.b);
      encAttached = false;
    }
    if (c->kind == KIND_ENC && c->encA >= 0 && c->encB >= 0) {
      enc.a = c->encA;
      enc.b = c->encB;
      pinMode(enc.a, enc.a >= 34 ? INPUT : INPUT_PULLUP);
      pinMode(enc.b, enc.b >= 34 ? INPUT : INPUT_PULLUP);
      enc.last = (fastRead(enc.a) << 1) | fastRead(enc.b);
      attachInterruptArg(enc.a, encoderIsr, &enc, CHANGE);
      attachInterruptArg(enc.b, encoderIsr, &enc, CHANGE);
      encAttached = true;
    }
    if (c->homePin >= 0) pinMode(c->homePin, c->homePin >= 34 || !c->homeLow ? INPUT : INPUT_PULLUP);
    if (c->kind == KIND_POT && c->potPin >= 0) pinMode(c->potPin, INPUT);
    if (c->kind == KIND_SERVO) homed = true;  // a servo knows where it is
    if (c->kind == KIND_POT) homed = true;    // so does a pot
    float p = position();
    setpoint = target = constrain(c->kind == KIND_SERVO ? c->park : p, c->minDeg, c->maxDeg);
    vel = 0;
    integ = 0;
    lastPos = p;
  }

  // Measured position (servo: the commanded one), axis degrees incl. trim.
  float position() {
    switch (c->kind) {
      case KIND_ENC: {
        int32_t n;
        noInterrupts();
        n = enc.count;
        interrupts();
        float cpd = c->countsPerDeg != 0 ? c->countsPerDeg : 1;
        return c->dir * n / cpd + encOffset + c->trim;
      }
      case KIND_POT: {
        if (c->potPin < 0) return setpoint;
        uint32_t sum = 0;
        for (int i = 0; i < 4; i++) sum += analogRead(c->potPin);
        float raw = sum / 4.0f;
        float span = (float)(c->potHi - c->potLo);
        float deg = c->potLoDeg + (span != 0 ? (raw - c->potLo) / span : 0) * (c->potHiDeg - c->potLoDeg);
        return c->dir * deg + c->trim;
      }
      default:
        return setpoint;
    }
  }

  // Set where the encoder says it is (HOME, ZERO).
  void declare(float deg) {
    if (c->kind == KIND_ENC) {
      encOffset += deg - position();
      homed = true;
      setpoint = target = position();
    } else if (c->kind == KIND_SERVO) {
      // Same pulse, new name for it: the servo must not move.
      c->trim += deg - setpoint;
      setpoint = target = deg;
    } else {
      c->trim += deg - position();
      setpoint = target = position();
    }
    vel = 0;
    integ = 0;
  }

  void stopHere() {
    target = c->kind == KIND_SERVO ? setpoint : position();
    setpoint = target;
    vel = 0;
    integ = 0;
  }

  // Trapezoidal profile: accelerate, cruise at speed, brake to stop on target.
  void profile(float dt) {
    float d = target - setpoint;
    float a = max(c->accel, 1.0f), vmax = max(c->speed, 0.1f);
    float vStop = sqrtf(2 * a * fabsf(d));                // fastest speed that can still stop
    float want = (d >= 0 ? 1 : -1) * min(vmax, vStop);
    float dv = constrain(want - vel, -a * dt, a * dt);
    vel += dv;
    float step = vel * dt;
    if (fabsf(d) < 0.01f || (d > 0 && step >= d) || (d < 0 && step <= d)) {
      setpoint = target;
      vel = 0;
    } else {
      setpoint += step;
    }
  }

  // Drive the hardware toward the profile's position. Returns false on a fault.
  void drive(float dt, bool enabled) {
    if (c->kind == KIND_SERVO) {
      NoU_Servo* s = servo();
      if (!s) return;
      if (!enabled) { s->writeMicroseconds(0); return; }  // no pulses: limp
      float span = c->servoHi - c->servoLo;
      float f = span != 0 ? (setpoint - c->trim - c->servoLo) / span : 0;
      if (c->dir < 0) f = 1 - f;
      f = constrain(f, 0.0f, 1.0f);
      s->writeMicroseconds((uint16_t)(c->usMin + f * ((float)c->usMax - c->usMin)));
      return;
    }
    NoU_Motor* m = motor();
    if (!m) return;
    if (!enabled) { m->set(0); integ = 0; return; }
    float pos = position();
    if (homing) {
      bool hit = c->homePin >= 0 && digitalRead(c->homePin) == (c->homeLow ? LOW : HIGH);
      if (hit) {
        m->set(0);
        homing = false;
        declare(c->homeDeg);
        target = constrain(c->park, c->minDeg, c->maxDeg);
      } else {
        m->set(c->homeOut);
      }
      lastPos = pos;
      return;
    }
    float err = setpoint - pos;
    float rate = dt > 0 ? (pos - lastPos) / dt : 0;
    lastPos = pos;
    if (fabsf(err) <= c->tol && fabsf(target - setpoint) < 0.01f) {
      m->set(0);
      integ = 0;
      return;
    }
    integ = constrain(integ + err * dt, -50.0f, 50.0f);
    float out = c->kp * err + c->ki * integ - c->kd * rate;
    out = constrain(out, -c->outMax, c->outMax);
    if (fabsf(out) < c->outMin) out = out >= 0 ? c->outMin : -c->outMin;  // beat friction
    m->set(out);
  }

  bool atTarget() {
    if (fabsf(target - setpoint) > 0.01f) return false;
    return c->kind == KIND_SERVO || fabsf(position() - target) <= max(c->tol, 0.05f) * 2;
  }
};

Axis pan("az", &cfg.az);
Axis tilt("el", &cfg.el);

// =====================================================================
//  Pointing: true az/el <-> pan/tilt (with the flip over the zenith)
// =====================================================================
float wrap360(float a) {
  a = fmodf(a, 360.0f);
  return a < 0 ? a + 360.0f : a;
}

float wrap180(float a) {
  a = wrap360(a + 180.0f) - 180.0f;
  return a;
}

// Mount angles -> true az/el.
void mountToSky(float p, float t, float& az, float& el) {
  if (t <= 90) {
    az = wrap360(p + cfg.north);
    el = t;
  } else {
    az = wrap360(p + cfg.north + 180);
    el = 180 - t;
  }
}

// True az/el -> mount angles nearest the current target. Returns false when the
// direction is out of reach (the result is then the nearest reachable one).
// The flip (pan + 180, tilt past the zenith) points the same way, but the tilt swings
// over the top to get there, so a change of azimuth alone would move the elevation axis.
// flip 0: never. 1 (default): only for a direction that can't be reached otherwise (a
// pan with less than a full turn). 2: also to save a long pan swing at the end stop.
bool nearestMount(float base, float el, bool flip, float& bp, float& bt, float& best) {
  float tc = flip ? 180 - el : el;
  if (tc < cfg.el.minDeg - 1e-3f || tc > cfg.el.maxDeg + 1e-3f) return false;
  bool found = false;
  for (int k = -2; k <= 2; k++) {                       // every turn of a multi-turn pan
    float pc = base + (flip ? 180 : 0) + 360.0f * k;
    if (pc < cfg.az.minDeg - 1e-3f || pc > cfg.az.maxDeg + 1e-3f) continue;
    float cost = fabsf(pc - pan.target) + fabsf(tc - tilt.target);
    if (cost < best) { best = cost; bp = pc; bt = tc; found = true; }
  }
  return found;
}

bool skyToMount(float az, float el, float& p, float& t) {
  el = constrain(el, -90.0f, 90.0f);
  float base = wrap180(az - cfg.north);
  float best = 1e9, bp = pan.target, bt = tilt.target;
  bool found = nearestMount(base, el, false, bp, bt, best);
  if (cfg.flip >= 2 || (cfg.flip == 1 && !found)) {
    float fbest = cfg.flip >= 2 ? best - 0.5f : 1e9;    // flip only when clearly better
    if (nearestMount(base, el, true, bp, bt, fbest)) found = true;
  }
  if (found) { p = bp; t = bt; return true; }
  // Out of reach: the nearest edge of the pan travel, elevation clamped.
  float pc = base, dist = 1e9;
  for (int k = -2; k <= 2; k++) {
    float c = constrain(base + 360.0f * k, cfg.az.minDeg, cfg.az.maxDeg);
    float d = fabsf(wrap180(c - base));
    if (d < dist) { dist = d; pc = c; }
  }
  p = pc;
  t = constrain(el, cfg.el.minDeg, min(cfg.el.maxDeg, 90.0f));
  return false;
}

// =====================================================================
//  State
// =====================================================================
bool enabled = false;
bool limited = false;          // last target was out of reach
bool faulted = false;
String faultText;
uint32_t lastRx = 0;           // ms of the last line from the ground station
bool linkLost = false;
State lastReported = ST_FAULT;
uint32_t lastPos = 0;

State state() {
  if (faulted) return ST_FAULT;
  if (!enabled) return ST_DISABLED;
  if (pan.homing || tilt.homing) return ST_HOMING;
  if (linkLost) return ST_NOLINK;
  if (!pan.atTarget() || !tilt.atTarget()) return ST_MOVING;
  return limited ? ST_LIMIT : ST_IDLE;
}

void sendPos() {
  float az, el, taz, tel;
  mountToSky(pan.position(), tilt.position(), az, el);
  mountToSky(pan.target, tilt.target, taz, tel);
  State s = state();
  Serial.printf("POS %.2f %.2f %s %.2f %.2f\n", az, el, STATE_NAMES[s], taz, tel);
  lastReported = s;
  lastPos = millis();
}

void ack(const char* cmd) { Serial.printf("ACK %s\n", cmd); }
void err(const char* text) { Serial.printf("ERR %s\n", text); }

void setEnabled(bool on) {
  enabled = on;
  pan.stopHere();
  tilt.stopHere();
  if (!on) { pan.homing = tilt.homing = false; }
  RSL::setState(on ? RSL_ENABLED : RSL_DISABLED);
}

void fault(const char* text) {
  faulted = true;
  faultText = text;
  pan.homing = tilt.homing = false;
  setEnabled(false);
  err(text);
}

void startHome() {
  for (Axis* a : {&pan, &tilt}) {
    if (a->c->kind == KIND_ENC && a->c->homePin >= 0) {
      a->homing = true;
      a->homeStart = millis();
    } else {
      a->target = constrain(a->c->park, a->c->minDeg, a->c->maxDeg);
    }
  }
}

// =====================================================================
//  Settings
// =====================================================================
const Key* findKey(const char* name) {
  for (size_t i = 0; i < NKEYS; i++) if (!strcasecmp(KEYS[i].name, name)) return &KEYS[i];
  return nullptr;
}

void printKey(const Key* k) {
  uint8_t* p = (uint8_t*)&cfg + k->off;
  Serial.printf("CFG %s ", k->name);
  switch (k->type) {
    case 'f': Serial.printf("%g\n", *(float*)p); break;
    case 'b': Serial.printf("%u\n", *(uint8_t*)p); break;
    case 'i': Serial.printf("%d\n", *(int8_t*)p); break;
    case 'u': Serial.printf("%u\n", *(uint16_t*)p); break;
    case 's': Serial.printf("%d\n", *(int16_t*)p); break;
    case 'k': Serial.printf("%s\n", *(uint8_t*)p < 3 ? KIND_NAMES[*(uint8_t*)p] : "?"); break;
    case 'n': Serial.printf("%s\n", (char*)p); break;
  }
}

bool setKey(const Key* k, const char* v) {
  uint8_t* p = (uint8_t*)&cfg + k->off;
  char* end = nullptr;
  switch (k->type) {
    case 'f': { float x = strtof(v, &end); if (end == v) return false; *(float*)p = x; break; }
    case 'b': { long x = strtol(v, &end, 10); if (end == v || x < 0 || x > 255) return false; *(uint8_t*)p = x; break; }
    case 'i': { long x = strtol(v, &end, 10); if (end == v || x < -128 || x > 127) return false; *(int8_t*)p = x; break; }
    case 'u': { long x = strtol(v, &end, 10); if (end == v || x < 0 || x > 65535) return false; *(uint16_t*)p = x; break; }
    case 's': { long x = strtol(v, &end, 10); if (end == v || x < -32768 || x > 32767) return false; *(int16_t*)p = x; break; }
    case 'k': {
      for (uint8_t i = 0; i < 3; i++) if (!strcasecmp(v, KIND_NAMES[i])) { *(uint8_t*)p = i; return true; }
      return false;
    }
    case 'n': strncpy((char*)p, v, sizeof cfg.name - 1); ((char*)p)[sizeof cfg.name - 1] = 0; break;
  }
  return true;
}

void loadConfig() {
  setDefaults();
  prefs.begin("tracker", true);
  Config saved;
  if (prefs.getBytesLength("cfg") == sizeof saved && prefs.getBytes("cfg", &saved, sizeof saved) == sizeof saved
      && saved.magic == CFG_MAGIC) {
    cfg = saved;
  }
  prefs.end();
}

bool saveConfig() {
  prefs.begin("tracker", false);
  bool ok = prefs.putBytes("cfg", &cfg, sizeof cfg) == sizeof cfg;
  prefs.end();
  return ok;
}

// =====================================================================
//  Commands
// =====================================================================
void help() {
  Serial.println("# HELLO | ENABLE | DISABLE | POINT az el | AXES pan tilt | STOP | JOG daz del | HOME | ZERO az el");
  Serial.println("# STATUS | SET key value | GET key | CONFIG | SAVE | DEFAULTS | RESET | HELP");
  Serial.println("# reply: POS az el state target_az target_el; ACK cmd; ERR text");
}

bool parse2(char* args, float& a, float& b) {
  char* end;
  a = strtof(args, &end);
  if (end == args) return false;
  char* s = end;
  b = strtof(s, &end);
  return end != s;
}

void handle(char* line) {
  while (*line == ' ' || *line == '\t') line++;
  if (!*line) return;
  char* args = line;
  while (*args && *args != ' ' && *args != '\t') args++;
  if (*args) *args++ = 0;
  while (*args == ' ' || *args == '\t') args++;
  for (char* p = line; *p; p++) *p = toupper(*p);
  const char* cmd = line;

  if (!strcmp(cmd, "POINT")) {
    float az, el, p, t;
    if (!parse2(args, az, el)) return err("POINT needs az el");
    if (!enabled) return err("disabled");
    if (pan.homing || tilt.homing) return err("homing");
    limited = !skyToMount(az, el, p, t);
    pan.target = p;
    tilt.target = t;
  } else if (!strcmp(cmd, "AXES")) {
    float p, t;
    if (!parse2(args, p, t)) return err("AXES needs pan tilt");
    if (!enabled) return err("disabled");
    if (pan.homing || tilt.homing) return err("homing");
    pan.target = constrain(p, cfg.az.minDeg, cfg.az.maxDeg);
    tilt.target = constrain(t, cfg.el.minDeg, cfg.el.maxDeg);
    limited = pan.target != p || tilt.target != t;
  } else if (!strcmp(cmd, "STATUS")) {
    sendPos();
  } else if (!strcmp(cmd, "HELLO") || !strcmp(cmd, "ID")) {
    Serial.printf("ID HELIOS-TRACKER %s %d %s\n", FW_VERSION, PROTO_VERSION, cfg.name);
  } else if (!strcmp(cmd, "ENABLE")) {
    if (faulted) { faulted = false; faultText = ""; }
    setEnabled(true);
    ack(cmd);
  } else if (!strcmp(cmd, "DISABLE")) {
    setEnabled(false);
    ack(cmd);
  } else if (!strcmp(cmd, "STOP")) {
    pan.homing = tilt.homing = false;
    pan.stopHere();
    tilt.stopHere();
    limited = false;
    ack(cmd);
  } else if (!strcmp(cmd, "JOG")) {
    float da, de;
    if (!parse2(args, da, de)) return err("JOG needs daz del");
    if (!enabled) return err("disabled");
    pan.target = constrain(pan.target + da, cfg.az.minDeg, cfg.az.maxDeg);
    tilt.target = constrain(tilt.target + de, cfg.el.minDeg, cfg.el.maxDeg);
    ack(cmd);
  } else if (!strcmp(cmd, "HOME")) {
    if (!enabled) return err("disabled");
    startHome();
    ack(cmd);
  } else if (!strcmp(cmd, "ZERO")) {
    float az, el;
    if (!parse2(args, az, el)) return err("ZERO needs az el");
    // Tilt first (it decides whether the mount is flipped), then pan to match.
    float t = tilt.position();
    tilt.declare(t > 90 ? 180 - el : el);
    float flipAdd = t > 90 ? 180 : 0;
    cfg.north = wrap360(az - pan.position() - flipAdd);
    pan.stopHere();
    ack(cmd);
  } else if (!strcmp(cmd, "SET")) {
    char* val = args;
    while (*val && *val != ' ') val++;
    if (*val) *val++ = 0;
    while (*val == ' ') val++;
    const Key* k = findKey(args);
    if (!k) return err("unknown key");
    if (!*val || !setKey(k, val)) return err("bad value");
    bool wasOn = enabled;
    setEnabled(false);       // hardware may change: stop, set up again
    pan.begin();
    tilt.begin();
    if (wasOn) setEnabled(true);
    printKey(k);
  } else if (!strcmp(cmd, "GET")) {
    const Key* k = findKey(args);
    if (!k) return err("unknown key");
    printKey(k);
  } else if (!strcmp(cmd, "CONFIG")) {
    for (size_t i = 0; i < NKEYS; i++) printKey(&KEYS[i]);
  } else if (!strcmp(cmd, "SAVE")) {
    if (!saveConfig()) return err("save failed");
    ack(cmd);
  } else if (!strcmp(cmd, "DEFAULTS")) {
    setDefaults();
    setEnabled(false);
    pan.begin();
    tilt.begin();
    ack(cmd);
  } else if (!strcmp(cmd, "RESET")) {
    ack(cmd);
    Serial.flush();
    setEnabled(false);
    delay(50);
    ESP.restart();
  } else if (!strcmp(cmd, "HELP") || !strcmp(cmd, "?")) {
    help();
  } else {
    err("unknown command");
  }
}

// =====================================================================
//  Main loop
// =====================================================================
char buf[128];
size_t len = 0;
bool overflow = false;

void readSerial() {
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == '\r') continue;
    if (ch == '\n') {
      buf[len] = 0;
      lastRx = millis();
      if (overflow) err("line too long");
      else handle(buf);
      len = 0;
      overflow = false;
    } else if (len < sizeof buf - 1) {
      buf[len++] = ch;
    } else {
      overflow = true;
    }
  }
}

void setup() {
  Serial.begin(115200);
  RSL::initialize();
  loadConfig();
  pan.begin();
  tilt.begin();
  setEnabled(cfg.autoEnable);
  lastRx = millis();
  Serial.printf("ID HELIOS-TRACKER %s %d %s\n", FW_VERSION, PROTO_VERSION, cfg.name);
  sendPos();
}

void loop() {
  static uint32_t lastUs = micros();
  readSerial();

  uint32_t now = millis();
  bool lost = cfg.linkTimeout > 0 && now - lastRx > (uint32_t)(cfg.linkTimeout * 1000);
  if (lost && !linkLost && enabled) {   // stop where it is until the ground station is back
    pan.stopHere();
    tilt.stopHere();
  }
  linkLost = lost;

  uint32_t us = micros();
  float dt = (us - lastUs) * 1e-6f;
  if (dt >= 0.005f) {                   // 200 Hz control loop
    lastUs = us;
    dt = min(dt, 0.05f);
    for (Axis* a : {&pan, &tilt}) {
      if (a->homing && now - a->homeStart > 30000) {
        fault("homing timed out");
        break;
      }
      if (enabled && !linkLost) a->profile(dt);
      a->drive(dt, enabled);
    }
  }

  State s = state();
  uint32_t period = cfg.rate > 0 ? (uint32_t)(1000 / cfg.rate) : 0;
  if (s != lastReported || (period && now - lastPos >= period)) sendPos();
  RSL::update();
}
