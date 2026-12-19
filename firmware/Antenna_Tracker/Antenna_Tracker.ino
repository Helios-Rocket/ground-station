/*
  Helios antenna tracker: Alfredo NoU2 (ESP32) with two servos.

  Pan servo on port 1, tilt servo on port 2, each -180..+180 degrees.
  The servos are set directly:  pan = azimuth - NORTH,  tilt = elevation.
  Everything is clamped to the limits below (never outside -180..180).

  USB serial, 115200 baud, one command per line:
    HELLO              -> ID HELIOS-TRACKER <version> 1 tracker
    ENABLE / DISABLE   servos on / off (off = no pulses, the servos go limp)
    POINT <az> <el>    point at azimuth/elevation (degrees)
    AXES <pan> <tilt>  set the servo angles themselves (for testing)
    ZERO <az> <el>     "it points at az/el right now" (until the next reset)
    HOME               pan 0, tilt 0
    STOP               nothing to stop (servos only move when told); ACK
    RESET              reboot
    STATUS             send POS now
  It sends 10 times a second:
    POS <az> <el> <state> <az> <el>     state: disabled, idle, or limit (clamped)
  and ACK <command> / ERR <text>.
*/

#include <Alfredo_NoU2.h>

// ---- settings ----
const float NORTH_DEFAULT = 0;    // azimuth the pan servo's centre (0) faces
const int US_MIN = 540;           // servo pulse at -180 degrees
const int US_MAX = 2300;          // servo pulse at +180 degrees
const float PAN_MIN = -180, PAN_MAX = 180;
const float TILT_MIN = -180, TILT_MAX = 180;

NoU_Servo panServo(1);
NoU_Servo tiltServo(2);

bool enabled = false;
bool limited = false;
float pan = 0, tilt = 0;          // servo angles, degrees
float north = NORTH_DEFAULT;
float tiltOffset = 0;             // set by ZERO

float wrap360(float a) { a = fmodf(a, 360); return a < 0 ? a + 360 : a; }
float wrap180(float a) { return wrap360(a + 180) - 180; }

void writeServo(NoU_Servo& s, float deg) {
  if (!enabled) { s.writeMicroseconds(0); return; }   // no pulses: limp
  deg = constrain(deg, -180.0f, 180.0f);
  s.writeMicroseconds(US_MIN + (deg + 180) / 360 * (US_MAX - US_MIN));
}

void setServos(float p, float t) {
  pan = constrain(p, PAN_MIN, PAN_MAX);
  tilt = constrain(t, TILT_MIN, TILT_MAX);
  limited = pan != p || tilt != t;
  writeServo(panServo, pan);
  writeServo(tiltServo, tilt + tiltOffset);
}

void sendPos() {
  float az = wrap360(pan + north);
  const char* state = !enabled ? "disabled" : limited ? "limit" : "idle";
  Serial.printf("POS %.2f %.2f %s %.2f %.2f\n", az, tilt, state, az, tilt);
}

void handle(String line) {
  line.trim();
  line.toUpperCase();
  float a = 0, b = 0;
  char cmd[16] = "";
  int n = sscanf(line.c_str(), "%15s %f %f", cmd, &a, &b);
  if (n < 1) return;
  String c = cmd;

  if (c == "HELLO") {
    Serial.println("ID HELIOS-TRACKER 2.0 1 tracker");
  } else if (c == "ENABLE" || c == "DISABLE") {
    enabled = c == "ENABLE";
    setServos(pan, tilt);
    RSL::setState(enabled ? RSL_ENABLED : RSL_DISABLED);
    Serial.println("ACK " + c);
  } else if (c == "POINT" || c == "AXES") {
    if (n < 3) { Serial.println("ERR " + c + " needs two numbers"); return; }
    if (!enabled) { Serial.println("ERR disabled"); return; }
    if (c == "POINT") setServos(wrap180(a - north), b);
    else setServos(a, b);
  } else if (c == "ZERO") {
    if (n < 3) { Serial.println("ERR ZERO needs az el"); return; }
    north = wrap360(a - pan);
    tiltOffset += tilt - b;   // same pulse, now called elevation b
    tilt = b;
    Serial.println("ACK ZERO");
  } else if (c == "HOME") {
    setServos(0, 0);
    Serial.println("ACK HOME");
  } else if (c == "STOP") {
    Serial.println("ACK STOP");   // nothing moves on its own
  } else if (c == "RESET") {
    Serial.println("ACK RESET");
    Serial.flush();
    ESP.restart();
  } else if (c == "STATUS") {
    // POS follows
  } else {
    Serial.println("ERR unknown command");
    return;
  }
  sendPos();
}

void setup() {
  Serial.begin(115200);
  RSL::initialize();
  RSL::setState(RSL_DISABLED);
  setServos(0, 0);
  Serial.println("ID HELIOS-TRACKER 2.0 1 tracker");
}

void loop() {
  static String line;
  static uint32_t lastPos = 0;
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == '\n') { handle(line); line = ""; }
    else if (ch != '\r' && line.length() < 100) line += ch;
  }
  if (millis() - lastPos >= 100) { lastPos = millis(); sendPos(); }
  RSL::update();
}
