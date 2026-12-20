/*
WINTER LoRa receiver: Adafruit Feather 32u4 RFM9x (SX1276, 900 MHz).

Listens with WINTER's radio settings and passes every packet to the ground station over
USB serial (115200), with its RSSI and SNR. Text lines, ending \r\n:

  ID HELIOS-LORA-RX <version>                         at boot and after HELLO
  CFG freq=915000000 sf=7 bw=250000 cr=5 pre=12 sync=0x12 crc=0 iq=0
                                                      at boot, after CFG and after each SET
  PKT <rssi dBm> <snr dB> <len> <payload hex>         one per packet received
  STAT ms=<uptime> rx=<packets> last=<ms ago or -> rssi=<dBm or -> snr=<dB or -> noise=<dBm>
                                                      every second, and after ?
  OK <what> / ERR <text>                              command replies

Commands (end with \n or \r): HELLO, CFG, ?, RESET (clear the counters),
SET <key> <value> with key freq (Hz), sf (6-12), bw (Hz), cr (5-8 = 4/5..4/8), pre
(preamble symbols), sync (sync word, 0x12 = the SX127x default), crc (0/1: ask for a
payload CRC; only applies to implicit header, the transmitter's header decides otherwise),
iq (0/1: inverted IQ). Settings are not saved: the station sends its own on connect.

WINTER (its SX1276 C driver): 915 MHz, SF7, 250 kHz, CR 4/5, preamble 12, explicit header,
CRC off. Its sync word isn't in the parameters we have; 0x12 is the SX1276's reset value.
*/

#include <Arduino.h>
#include <LoRa.h>

#define FW_VERSION "1.0"

// Feather 32u4 RFM9x wiring
const int PIN_CS = 8, PIN_RST = 4, PIN_IRQ = 7;

struct Radio
{
  long freq = 915000000L;
  int sf = 7;
  long bw = 250000L;
  int cr = 5;
  long pre = 12;
  int sync = 0x12;
  bool crc = false;
  bool iq = false;
} radio;

bool radioOk = false;
unsigned long rxCount = 0, lastRxMs = 0, lastStatMs = 0;
int lastRssi = 0;
float lastSnr = 0;
bool heard = false;

char line[48];
uint8_t lineLen = 0;

void printConfig()
{
  Serial.print(F("CFG freq="));
  Serial.print(radio.freq);
  Serial.print(F(" sf="));
  Serial.print(radio.sf);
  Serial.print(F(" bw="));
  Serial.print(radio.bw);
  Serial.print(F(" cr="));
  Serial.print(radio.cr);
  Serial.print(F(" pre="));
  Serial.print(radio.pre);
  Serial.print(F(" sync=0x"));
  if (radio.sync < 0x10) Serial.print('0');
  Serial.print(radio.sync, HEX);
  Serial.print(F(" crc="));
  Serial.print(radio.crc ? 1 : 0);
  Serial.print(F(" iq="));
  Serial.print(radio.iq ? 1 : 0);
  if (!radioOk) Serial.print(F(" radio=FAIL"));
  Serial.print(F("\r\n"));
}

void applyRadio()
{
  LoRa.idle();
  LoRa.setFrequency(radio.freq);
  LoRa.setSpreadingFactor(radio.sf);
  LoRa.setSignalBandwidth(radio.bw);
  LoRa.setCodingRate4(radio.cr);
  LoRa.setPreambleLength(radio.pre);
  LoRa.setSyncWord(radio.sync);
  if (radio.crc) LoRa.enableCrc();
  else LoRa.disableCrc();
  if (radio.iq) LoRa.enableInvertIQ();
  else LoRa.disableInvertIQ();
  LoRa.receive(); // continuous receive, explicit header
}

void printStatus()
{
  unsigned long now = millis();
  Serial.print(F("STAT ms="));
  Serial.print(now);
  Serial.print(F(" rx="));
  Serial.print(rxCount);
  Serial.print(F(" last="));
  if (heard) Serial.print(now - lastRxMs);
  else Serial.print('-');
  Serial.print(F(" rssi="));
  if (heard) Serial.print(lastRssi);
  else Serial.print('-');
  Serial.print(F(" snr="));
  if (heard) Serial.print(lastSnr, 2);
  else Serial.print('-');
  Serial.print(F(" noise="));
  Serial.print(radioOk ? LoRa.rssi() : 0); // what the channel hears between packets
  Serial.print(F("\r\n"));
}

void printHex(uint8_t b)
{
  const char *hex = "0123456789ABCDEF";
  Serial.write(hex[b >> 4]);
  Serial.write(hex[b & 0x0F]);
}

bool setKey(const char *key, const char *val)
{
  long v = strtol(val, nullptr, 0); // 0x12 or 18
  if (!strcasecmp(key, "freq") && v >= 862000000L && v <= 1020000000L) radio.freq = v;
  else if (!strcasecmp(key, "sf") && v >= 6 && v <= 12) radio.sf = v;
  else if (!strcasecmp(key, "bw") && v >= 7800 && v <= 500000L) radio.bw = v;
  else if (!strcasecmp(key, "cr") && v >= 5 && v <= 8) radio.cr = v;
  else if (!strcasecmp(key, "pre") && v >= 6 && v <= 65535L) radio.pre = v;
  else if (!strcasecmp(key, "sync") && v >= 0 && v <= 0xFF) radio.sync = v;
  else if (!strcasecmp(key, "crc")) radio.crc = v != 0;
  else if (!strcasecmp(key, "iq")) radio.iq = v != 0;
  else return false;
  return true;
}

void handle(char *cmd)
{
  char *key = strtok(cmd, " \t");
  if (!key) return;
  if (!strcasecmp(key, "HELLO"))
  {
    Serial.print(F("ID HELIOS-LORA-RX " FW_VERSION "\r\n"));
  }
  else if (!strcasecmp(key, "CFG"))
  {
    printConfig();
  }
  else if (!strcmp(key, "?") || !strcasecmp(key, "STATUS"))
  {
    printStatus();
  }
  else if (!strcasecmp(key, "RESET"))
  {
    rxCount = 0;
    heard = false;
    Serial.print(F("OK stats cleared\r\n"));
  }
  else if (!strcasecmp(key, "SET"))
  {
    char *k = strtok(nullptr, " \t");
    char *v = strtok(nullptr, " \t");
    if (k && v && setKey(k, v))
    {
      applyRadio();
      Serial.print(F("OK set "));
      Serial.print(k);
      Serial.print(F("\r\n"));
      printConfig();
    }
    else
      Serial.print(F("ERR SET freq|sf|bw|cr|pre|sync|crc|iq <value> (out of range?)\r\n"));
  }
  else
  {
    Serial.print(F("ERR commands: HELLO, CFG, ?, RESET, SET <key> <value>\r\n"));
  }
}

void setup()
{
  Serial.begin(115200);
  pinMode(LED_BUILTIN, OUTPUT);
  unsigned long t0 = millis();
  while (!Serial && millis() - t0 < 2000) {} // give USB a moment, but run without a host too

  LoRa.setPins(PIN_CS, PIN_RST, PIN_IRQ);
  radioOk = LoRa.begin(radio.freq);
  if (radioOk) applyRadio();

  Serial.print(F("ID HELIOS-LORA-RX " FW_VERSION "\r\n"));
  printConfig();
  if (!radioOk) Serial.print(F("ERR radio not found (check the RFM9x)\r\n"));
}

void loop()
{
  if (radioOk)
  {
    int n = LoRa.parsePacket();
    if (n > 0)
    {
      digitalWrite(LED_BUILTIN, HIGH);
      lastRssi = LoRa.packetRssi();
      lastSnr = LoRa.packetSnr();
      lastRxMs = millis();
      heard = true;
      rxCount++;
      if (Serial)
      {
        Serial.print(F("PKT "));
        Serial.print(lastRssi);
        Serial.print(' ');
        Serial.print(lastSnr, 2);
        Serial.print(' ');
        Serial.print(n);
        Serial.print(' ');
        while (LoRa.available()) printHex((uint8_t)LoRa.read());
        Serial.print(F("\r\n"));
      }
      else
        while (LoRa.available()) LoRa.read();
      digitalWrite(LED_BUILTIN, LOW);
    }
  }

  while (Serial.available())
  {
    char c = Serial.read();
    if (c == '\n' || c == '\r')
    {
      if (lineLen)
      {
        line[lineLen] = 0;
        handle(line);
        lineLen = 0;
      }
    }
    else if (lineLen < sizeof(line) - 1)
      line[lineLen++] = c;
    else
      lineLen = 0;
  }

  if (Serial && millis() - lastStatMs >= 1000)
  {
    lastStatMs = millis();
    printStatus();
  }
}
