/*
  E32 LoRa Diversity Receiver for Teensy 3.2
  -------------------------------------------
  Radio A: E32-900T20D on Serial1 (Teensy pin 0 = RX1, pin 1 = TX1)
  Radio B: E32-915T20D on Serial2 (Teensy pin 9 = RX2, pin 10 = TX2)

  USB port 1 (Serial)     : received data, de-duplicated, raw bytes
  USB port 2 (SerialUSB1) : status lines + override commands

  >>> In the Arduino IDE set:  Tools > USB Type > "Dual Serial" <<<

  At startup both modules are put into sleep/config mode (M0=M1=HIGH),
  programmed with the over-the-air (OTA) settings below and a 115200 baud
  UART, read back to verify, then returned to normal receive mode.
  M0 and M1 MUST be wired to the Teensy for this to work.

  NOTE ON "RSSI": E32 modules do not report RSSI over their UART. Only the
  E22/E220/E90 families have the "RSSI byte" option. This sketch therefore
  reports LINK QUALITY instead: a moving average of how many packets each
  radio actually received (100% = it caught every packet that either radio
  heard). That is what the automatic selection uses.

  How diversity works here:
    - Each radio's UART output is split into packets by idle gaps.
    - Packets that arrive on both radios within MATCH_WINDOW_MS are treated
      as the same over-the-air packet (a "group").
    - The selected radio's copy is forwarded immediately.
    - If the selected radio missed a packet, the other radio's copy is
      forwarded when the window closes.

  Commands on USB port 2 (end each with Enter):
    A       force radio A
    B       force radio B
    AUTO    automatic selection (default)
    ?       print status now
    CFG     print the startup configuration result
    RESET   clear statistics
*/

#if !defined(USB_DUAL_SERIAL) && !defined(USB_TRIPLE_SERIAL)
#error "Set Tools > USB Type to 'Dual Serial' before compiling."
#endif

// =====================================================================
//  OTA (over-the-air) parameters -- the TRANSMITTER must use the same
//  frequency, address, air data rate and FEC setting.
// =====================================================================

// Air data rate (SPED bits 2..0). Faster = less range.
enum AirRate : uint8_t {
  AIR_0K3  = 0b000,
  AIR_1K2  = 0b001,
  AIR_2K4  = 0b010,   // module default
  AIR_4K8  = 0b011,
  AIR_9K6  = 0b100,
  AIR_19K2 = 0b101
};

// Transmit power (OPTION bits 1..0) for 20 dBm modules.
enum TxPower : uint8_t {
  PWR_20DBM = 0b00,   // default
  PWR_17DBM = 0b01,
  PWR_14DBM = 0b10,
  PWR_10DBM = 0b11
};

// Wake-on-radio time (OPTION bits 5..3). Only matters for WOR modes.
enum WakeTime : uint8_t {
  WOR_250MS  = 0b000,  // default
  WOR_500MS  = 0b001,
  WOR_750MS  = 0b010,
  WOR_1000MS = 0b011,
  WOR_1250MS = 0b100,
  WOR_1500MS = 0b101,
  WOR_1750MS = 0b110,
  WOR_2000MS = 0b111
};

const uint16_t OTA_FREQ_MHZ    = 915;       // carrier frequency (whole MHz)
const uint16_t OTA_ADDRESS     = 0x0000;    // ADDH:ADDL
const AirRate  OTA_AIR_RATE    = AIR_2K4;
const bool     OTA_FEC         = true;      // forward error correction
const TxPower  OTA_TX_POWER    = PWR_20DBM; // irrelevant for RX, set anyway
const WakeTime OTA_WOR_TIME    = WOR_250MS;
const bool     OTA_FIXED_MODE  = false;     // false = transparent transmission
const bool     IO_PUSH_PULL    = true;      // TXD/AUX push-pull (default)

// Channel numbering differs between the two models:
//   E32-900T20D : freq = 862 MHz + CHAN   (862..931 MHz)
//   E32-915T20D : freq = 900 MHz + CHAN   (900..931 MHz)
// Check these against your modules' datasheets.
const uint16_t FREQ_BASE_MHZ[2] = { 862, 900 };
const uint16_t FREQ_MAX_MHZ[2]  = { 931, 931 };

// false = C2 command (RAM only, no flash wear; reapplied every boot)
// true  = C0 command (saved in module flash)
const bool SAVE_TO_FLASH = false;

// =====================================================================
//  UART parameters
// =====================================================================

// SPED bits 5..3: 111 = 115200, the fastest the E32 supports.
const uint8_t  UART_BAUD_CODE  = 0b111;
const uint32_t RADIO_BAUD      = 115200;
const uint32_t CONFIG_BAUD     = 9600;    // sleep mode always uses 9600 8N1

// =====================================================================
//  Diversity / misc parameters
// =====================================================================
const uint32_t PACKET_GAP_US    = 2000;   // idle time that ends a packet
const uint32_t MATCH_WINDOW_MS  = 40;     // max delay between the two copies
const float    Q_ALPHA          = 0.10f;  // link-quality smoothing
const float    SWITCH_HYST      = 0.10f;  // 10 points better to switch
const uint32_t STATUS_PERIOD_MS = 500;
const size_t   MAX_PKT          = 256;

// Pins (M0/M1 required). AUX optional: -1 = use fixed delays instead.
const int M0_PIN[2]  = { 2, 4 };
const int M1_PIN[2]  = { 3, 5 };
const int AUX_PIN[2] = { -1, -1 };

HardwareSerial* const radioPort[2] = { &Serial1, &Serial2 };
const char radioLetter[2] = { 'A', 'B' };

// Extra UART receive buffers: at 115200 the default 64-byte buffer can
// overflow if a USB write stalls for a few milliseconds.
uint8_t rxExtra[2][512];

// ---------------- State ----------------
struct RadioState {
  uint8_t  buf[MAX_PKT];
  size_t   len;
  uint32_t lastByteUs;
  float    quality;
  uint32_t received;
  uint32_t missed;
  uint32_t lastPacketMs;
  bool     everReceived;
};

struct Group {
  bool     open;
  uint32_t startMs;
  bool     have[2];
  bool     forwarded;
  uint8_t  data[2][MAX_PKT];
  size_t   len[2];
};

struct ConfigResult {
  bool    ok;
  bool    freqValid;
  uint8_t sent[6];
  uint8_t readBack[6];
  size_t  readLen;
};

RadioState   radio[2];
Group        grp;
ConfigResult cfg[2];

int  selected = 0;
bool autoMode = true;

char     cmdBuf[16];
size_t   cmdLen = 0;
uint32_t lastStatusMs = 0;

// =====================================================================
//  Radio configuration
// =====================================================================
void waitAux(int i, uint32_t fallbackMs) {
  if (AUX_PIN[i] < 0) { delay(fallbackMs); return; }
  uint32_t t0 = millis();
  while (digitalRead(AUX_PIN[i]) == LOW && millis() - t0 < 1000) { }
  delay(2);  // datasheet: wait ~2 ms after AUX goes high
}

void setMode(int i, bool m0, bool m1) {
  digitalWrite(M0_PIN[i], m0 ? HIGH : LOW);
  digitalWrite(M1_PIN[i], m1 ? HIGH : LOW);
  waitAux(i, 60);
}

void drainInput(HardwareSerial* p) {
  while (p->available()) p->read();
}

size_t readBytes(HardwareSerial* p, uint8_t* dst, size_t n, uint32_t timeoutMs) {
  size_t got = 0;
  uint32_t t0 = millis();
  while (got < n && millis() - t0 < timeoutMs) {
    if (p->available()) dst[got++] = (uint8_t)p->read();
  }
  return got;
}

void configureRadio(int i) {
  HardwareSerial* p = radioPort[i];
  ConfigResult& r = cfg[i];

  // Build the 6-byte parameter frame
  r.freqValid = (OTA_FREQ_MHZ >= FREQ_BASE_MHZ[i] && OTA_FREQ_MHZ <= FREQ_MAX_MHZ[i]);
  uint8_t chan = r.freqValid ? (uint8_t)(OTA_FREQ_MHZ - FREQ_BASE_MHZ[i]) : 0;

  uint8_t sped = (0b00 << 6)                 // UART parity 8N1
               | ((UART_BAUD_CODE & 0x7) << 3)
               | (OTA_AIR_RATE & 0x7);

  uint8_t option = ((OTA_FIXED_MODE ? 1 : 0) << 7)
                 | ((IO_PUSH_PULL ? 1 : 0) << 6)
                 | ((OTA_WOR_TIME & 0x7) << 3)
                 | ((OTA_FEC ? 1 : 0) << 2)
                 | (OTA_TX_POWER & 0x3);

  r.sent[0] = SAVE_TO_FLASH ? 0xC0 : 0xC2;
  r.sent[1] = (uint8_t)(OTA_ADDRESS >> 8);
  r.sent[2] = (uint8_t)(OTA_ADDRESS & 0xFF);
  r.sent[3] = sped;
  r.sent[4] = chan;
  r.sent[5] = option;

  // Sleep / config mode, 9600 baud
  p->begin(CONFIG_BAUD);
  setMode(i, true, true);
  drainInput(p);

  if (r.freqValid) {
    p->write(r.sent, 6);
    p->flush();
    waitAux(i, 100);
    drainInput(p);                 // discard any echo / reply
  }

  // Read back parameters: C1 C1 C1 -> C0 ADDH ADDL SPED CHAN OPTION
  const uint8_t readCmd[3] = { 0xC1, 0xC1, 0xC1 };
  p->write(readCmd, 3);
  p->flush();
  r.readLen = readBytes(p, r.readBack, 6, 200);

  r.ok = r.freqValid && r.readLen == 6 && r.readBack[0] == 0xC0 &&
         memcmp(&r.readBack[1], &r.sent[1], 5) == 0;

  // Back to normal mode; the module now talks at the new baud rate
  setMode(i, false, false);
  p->begin(RADIO_BAUD);
  p->addMemoryForRead(rxExtra[i], sizeof(rxExtra[i]));
  drainInput(p);
}

void printHex(const uint8_t* b, size_t n) {
  for (size_t k = 0; k < n; k++) {
    if (b[k] < 0x10) SerialUSB1.print('0');
    SerialUSB1.print(b[k], HEX);
    SerialUSB1.print(' ');
  }
}

void printConfig() {
  for (int i = 0; i < 2; i++) {
    SerialUSB1.print("CFG ");
    SerialUSB1.print(radioLetter[i]);
    if (!cfg[i].freqValid) {
      SerialUSB1.print(" FAIL: ");
      SerialUSB1.print(OTA_FREQ_MHZ);
      SerialUSB1.println(" MHz is outside this module's range, not written");
      continue;
    }
    SerialUSB1.print(cfg[i].ok ? " OK " : " FAIL ");
    SerialUSB1.print(OTA_FREQ_MHZ);
    SerialUSB1.print("MHz chan=");
    SerialUSB1.print(cfg[i].sent[4]);
    SerialUSB1.print(" sent: ");
    printHex(&cfg[i].sent[1], 5);
    SerialUSB1.print(" read: ");
    if (cfg[i].readLen) printHex(cfg[i].readBack, cfg[i].readLen);
    else SerialUSB1.print("(no reply)");
    SerialUSB1.println();
  }
}

// =====================================================================
//  Diversity logic
// =====================================================================
void forwardPacket(int i) {
  Serial.write(grp.data[i], grp.len[i]);
  grp.forwarded = true;
}

void evaluateAutoSelect() {
  if (!autoMode) return;
  int other = 1 - selected;
  if (radio[other].quality > radio[selected].quality + SWITCH_HYST) {
    selected = other;
  }
}

void closeGroup() {
  if (!grp.open) return;

  if (!grp.forwarded) {
    if (grp.have[selected])          forwardPacket(selected);
    else if (grp.have[1 - selected]) forwardPacket(1 - selected);
  }

  for (int i = 0; i < 2; i++) {
    float hit = grp.have[i] ? 1.0f : 0.0f;
    radio[i].quality += Q_ALPHA * (hit - radio[i].quality);
    if (grp.have[i]) radio[i].received++;
    else             radio[i].missed++;
  }

  grp.open = false;
  evaluateAutoSelect();
}

void packetComplete(int i) {
  RadioState& r = radio[i];
  if (r.len == 0) return;

  if (grp.open && grp.have[i]) closeGroup();

  if (!grp.open) {
    grp.open      = true;
    grp.startMs   = millis();
    grp.have[0]   = grp.have[1] = false;
    grp.forwarded = false;
  }

  memcpy(grp.data[i], r.buf, r.len);
  grp.len[i]  = r.len;
  grp.have[i] = true;

  r.lastPacketMs = millis();
  r.everReceived = true;
  r.len = 0;

  if (i == selected && !grp.forwarded) forwardPacket(i);
  if (grp.have[0] && grp.have[1]) closeGroup();
}

void pollRadio(int i) {
  RadioState& r = radio[i];
  HardwareSerial* p = radioPort[i];

  while (p->available()) {
    r.buf[r.len++] = (uint8_t)p->read();
    r.lastByteUs = micros();
    if (r.len >= MAX_PKT) packetComplete(i);
  }

  if (r.len > 0 && (micros() - r.lastByteUs) > PACKET_GAP_US) {
    packetComplete(i);
  }
}

// =====================================================================
//  Status / commands
// =====================================================================
void printStatus() {
  uint32_t now = millis();
  SerialUSB1.print("ms=");
  SerialUSB1.print(now);
  SerialUSB1.print(" mode=");
  SerialUSB1.print(autoMode ? "AUTO" : "FORCED");
  SerialUSB1.print(" sel=");
  SerialUSB1.print(radioLetter[selected]);

  for (int i = 0; i < 2; i++) {
    SerialUSB1.print(" | ");
    SerialUSB1.print(radioLetter[i]);
    if (!cfg[i].ok) SerialUSB1.print("(cfg!)");
    SerialUSB1.print(" q=");
    SerialUSB1.print(radio[i].quality * 100.0f, 1);
    SerialUSB1.print("% rx=");
    SerialUSB1.print(radio[i].received);
    SerialUSB1.print(" miss=");
    SerialUSB1.print(radio[i].missed);
    SerialUSB1.print(" last=");
    if (radio[i].everReceived) {
      SerialUSB1.print(now - radio[i].lastPacketMs);
      SerialUSB1.print("ms");
    } else {
      SerialUSB1.print("-");
    }
  }
  SerialUSB1.println();
}

void resetStats() {
  for (int i = 0; i < 2; i++) {
    radio[i].quality      = 0.0f;
    radio[i].received     = 0;
    radio[i].missed       = 0;
    radio[i].everReceived = false;
  }
}

void handleCommand(const char* cmd) {
  if (strcmp(cmd, "A") == 0 || strcmp(cmd, "1") == 0) {
    autoMode = false; selected = 0;
    SerialUSB1.println("OK forced A");
  } else if (strcmp(cmd, "B") == 0 || strcmp(cmd, "2") == 0) {
    autoMode = false; selected = 1;
    SerialUSB1.println("OK forced B");
  } else if (strcmp(cmd, "AUTO") == 0 || strcmp(cmd, "0") == 0) {
    autoMode = true;
    SerialUSB1.println("OK auto");
    evaluateAutoSelect();
  } else if (strcmp(cmd, "?") == 0 || strcmp(cmd, "STATUS") == 0) {
    printStatus();
  } else if (strcmp(cmd, "CFG") == 0) {
    printConfig();
  } else if (strcmp(cmd, "RESET") == 0) {
    resetStats();
    SerialUSB1.println("OK stats cleared");
  } else if (cmd[0] != '\0') {
    SerialUSB1.println("ERR commands: A, B, AUTO, ?, CFG, RESET");
  }
}

void pollCommands() {
  while (SerialUSB1.available()) {
    char c = (char)SerialUSB1.read();
    if (c == '\r' || c == '\n') {
      cmdBuf[cmdLen] = '\0';
      handleCommand(cmdBuf);
      cmdLen = 0;
    } else if (cmdLen < sizeof(cmdBuf) - 1) {
      cmdBuf[cmdLen++] = (char)toupper((unsigned char)c);
    }
  }
}

// =====================================================================
//  Setup / loop
// =====================================================================
void setup() {
  for (int i = 0; i < 2; i++) {
    pinMode(M0_PIN[i], OUTPUT);
    pinMode(M1_PIN[i], OUTPUT);
    if (AUX_PIN[i] >= 0) pinMode(AUX_PIN[i], INPUT_PULLUP);
  }

  Serial.begin(115200);       // USB: baud value is ignored
  SerialUSB1.begin(115200);

  memset(radio, 0, sizeof(radio));
  grp.open = false;

  delay(100);                 // module power-up
  configureRadio(0);
  configureRadio(1);

  printConfig();              // also available later with the CFG command
}

void loop() {
  pollRadio(0);
  pollRadio(1);

  if (grp.open && (millis() - grp.startMs) > MATCH_WINDOW_MS) {
    closeGroup();
  }

  pollCommands();

  if (millis() - lastStatusMs >= STATUS_PERIOD_MS) {
    lastStatusMs = millis();
    printStatus();
  }
}
