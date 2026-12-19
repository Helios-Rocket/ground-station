/*
  E32 beacon: find out what an E32 actually sends over the air.

  Teensy 3.2 + one E32 wired like radio A of the diversity receiver
  (Serial1 on pins 0/1, M0 = pin 2, M1 = pin 3). It transmits known test
  packets once a second, so a plain SX1276 (WINTER's radio, listening) can
  learn the E32's LoRa settings and its scrambling:

    packet 0: 16 x 0x00
    packet 1: 16 x 0xFF
    packet 2: 0x00, 0x01, ... 0x1F

  If the E32 scrambles with a fixed pattern, received packet 0 IS that
  pattern (anything XOR 0 = itself), and packets 1 and 2 confirm it.

  USB serial (115200), type a digit + Enter to pick the air data rate:
    0 = 0.3k  1 = 1.2k  2 = 2.4k (default)  3 = 4.8k  4 = 9.6k  5 = 19.2k
    F = FEC on/off
  Each packet sent is echoed in hex.
*/

const uint8_t M0 = 2, M1 = 3;
const uint16_t FREQ_MHZ = 915;
const uint16_t FREQ_BASE_MHZ = 862;   // E32-900T20D (use 900 for an E32-915T20D)

uint8_t airRate = 2;
bool fec = true;

void configure() {
  digitalWrite(M0, HIGH); digitalWrite(M1, HIGH); delay(60);   // config mode, 9600 baud
  Serial1.begin(9600);
  uint8_t sped = (0b011 << 3) | airRate;                         // UART 9600, 8N1
  uint8_t option = (1 << 6) | (fec ? 1 << 2 : 0);                // push-pull, 20 dBm
  uint8_t c[6] = {0xC2, 0x00, 0x00, sped, (uint8_t)(FREQ_MHZ - FREQ_BASE_MHZ), option};
  Serial1.write(c, 6); Serial1.flush(); delay(100);
  while (Serial1.available()) Serial1.read();
  digitalWrite(M0, LOW); digitalWrite(M1, LOW); delay(60);       // normal mode
  const char* rates[] = {"0.3k", "1.2k", "2.4k", "4.8k", "9.6k", "19.2k"};
  Serial.printf("air rate %s, FEC %s, %u MHz, address 0000, channel %u\n",
                rates[airRate], fec ? "on" : "off", FREQ_MHZ, FREQ_MHZ - FREQ_BASE_MHZ);
}

void setup() {
  Serial.begin(115200);
  pinMode(M0, OUTPUT); pinMode(M1, OUTPUT);
  delay(500);
  configure();
}

void loop() {
  static uint32_t last = 0;
  static uint8_t n = 0;
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch >= '0' && ch <= '5') { airRate = ch - '0'; configure(); }
    if (ch == 'F' || ch == 'f') { fec = !fec; configure(); }
  }
  if (millis() - last < 1000) return;
  last = millis();
  uint8_t p[32];
  for (int i = 0; i < 16; i++) p[i] = n == 0 ? 0x00 : n == 1 ? 0xFF : i;
  int len = n == 2 ? 32 : 16;
  if (n == 2) for (int i = 16; i < 32; i++) p[i] = i;
  Serial1.write(p, len);
  Serial.printf("sent %d:", n);
  for (int i = 0; i < len; i++) Serial.printf(" %02X", p[i]);
  Serial.println();
  n = (n + 1) % 3;
}
