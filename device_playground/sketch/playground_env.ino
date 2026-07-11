// Dhwani environment node — Adafruit Circuit Playground CLASSIC (ATmega32u4).
//
// Streams sound level (onboard MEMS mic) + temperature (onboard thermistor)
// as one CSV line every REPORT_MS on BOTH serial ports:
//   Serial   -> USB          (test on any PC; also the primary integration link)
//   Serial1  -> TX/RX pads   (wired to UNO Q D0/D1 — stretch path, unverified
//                             on the UNO Q Zephyr side; see docs/known_issues.md)
//
// Line protocol (one line per window, CSV, LF-terminated):
//   ENV,<temp_c>,<sound_rms>,<sound_p2p>
//   e.g. ENV,28.51,3.2,14
// sound_rms / sound_p2p are in raw 10-bit ADC counts around the mic's DC bias;
// they are RELATIVE loudness measures — calibrate thresholds against ambient.
//
// Flash with Arduino IDE: Tools > Board > Arduino AVR Boards >
// "Adafruit Circuit Playground"; Library Manager > "Adafruit Circuit Playground".

#include <Adafruit_CircuitPlayground.h>

const unsigned long REPORT_MS = 500;  // 2 windows/second
const int MIC_SAMPLES = 100;          // ~50 ms of mic samples per window

int vals[MIC_SAMPLES];

void setup() {
  CircuitPlayground.begin();
  Serial.begin(115200);   // USB CDC
  Serial1.begin(115200);  // TX/RX pads (D0/D1 on the 32u4)
}

void emit(Stream &s, float temp_c, float rms, int p2p) {
  s.print("ENV,");
  s.print(temp_c, 2);
  s.print(",");
  s.print(rms, 1);
  s.print(",");
  s.println(p2p);
}

void loop() {
  // Sound window: sample the mic, then RMS + peak-to-peak around the mean
  // (two-pass; the mic idles near mid-scale so the DC offset must come out).
  for (int i = 0; i < MIC_SAMPLES; i++) {
    vals[i] = CircuitPlayground.soundSensor();
    delayMicroseconds(400);
  }
  float mean = 0;
  int lo = 1023, hi = 0;
  for (int i = 0; i < MIC_SAMPLES; i++) {
    mean += vals[i];
    if (vals[i] < lo) lo = vals[i];
    if (vals[i] > hi) hi = vals[i];
  }
  mean /= MIC_SAMPLES;
  float acc = 0;
  for (int i = 0; i < MIC_SAMPLES; i++) {
    float d = vals[i] - mean;
    acc += d * d;
  }
  float rms = sqrt(acc / MIC_SAMPLES);

  float temp_c = CircuitPlayground.temperature();  // thermistor, deg C

  emit(Serial, temp_c, rms, hi - lo);
  emit(Serial1, temp_c, rms, hi - lo);

  // Onboard NeoPixel 0 as a heartbeat so you can SEE it's alive without a PC.
  static bool on = false;
  on = !on;
  CircuitPlayground.setPixelColor(0, 0, on ? 16 : 0, 0);

  delay(REPORT_MS);
}
