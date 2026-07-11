// Dhwani UNO Q sketch — runs on the STM32U585 (the processor that owns the
// header pins and Qwiic connector). Samples the MPU6050 over I2C into a ring
// buffer at SAMPLE_RATE_HZ; Python on the Linux side fetches 1 s windows via
// the Bridge RPC ("read_window") and does features/anomaly/networking.
//
// Wiring: VCC->3.3V  GND->GND  SDA->SDA  SCL->SCL (dedicated pins on the digital
// header, next to AREF — NOT A4/A5; verified on hardware July 11, A4/A5 is not
// the Wire bus on the UNO Q Zephyr core).
// For a Qwiic-cabled sensor use Wire1 instead (Qwiic = I2C4, 3.3 V only).

#include "Arduino_RouterBridge.h"
#include <Wire.h>

#define MPU_ADDR 0x68
const unsigned long SAMPLE_INTERVAL_US = 4000;  // 250 Hz
const int WINDOW = 256;                          // ~1 s of samples

float ring[WINDOW];
int head = 0;
unsigned long last_us = 0;
bool mpu_ok = false;

void mpuWake() {
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(0x6B);  // PWR_MGMT_1
  Wire.write(0);     // wake from sleep, default +/-2g range
  mpu_ok = (Wire.endTransmission(true) == 0);
}

float readAccelMagnitude() {
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(0x3B);  // ACCEL_XOUT_H
  if (Wire.endTransmission(false) != 0) return -1.0;
  Wire.requestFrom(MPU_ADDR, 6, true);
  if (Wire.available() < 6) return -1.0;
  int16_t rx = Wire.read() << 8 | Wire.read();
  int16_t ry = Wire.read() << 8 | Wire.read();
  int16_t rz = Wire.read() << 8 | Wire.read();
  float x = rx / 16384.0, y = ry / 16384.0, z = rz / 16384.0;  // +/-2g scale
  return sqrt(x * x + y * y + z * z);
}

// Returns the most recent WINDOW samples as CSV, oldest first.
String read_window() {
  String out;
  out.reserve(WINDOW * 8);
  for (int i = 0; i < WINDOW; i++) {
    out += String(ring[(head + i) % WINDOW], 4);
    if (i < WINDOW - 1) out += ",";
  }
  return out;
}

String sensor_status() {
  if (mpu_ok) return "ok";
  // Not found at boot: scan the bus live so the log says WHY, and retry the wake
  // so a reseated jumper recovers without a re-flash.
  String found;
  for (uint8_t a = 0x08; a <= 0x77; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission(true) == 0) {
      if (found.length()) found += ",";
      found += "0x" + String(a, HEX);
    }
  }
  if (found.indexOf("0x68") >= 0) {
    mpuWake();  // present at the expected address — retry
    return mpu_ok ? "ok" : "found_0x68_but_wake_failed";
  }
  if (found.length()) return "i2c_found:" + found + " expected 0x68 (AD0 strapped high?)";
  return "i2c_scan_empty: no devices answer (power/wiring/solder joint)";
}

void setup() {
  Wire.begin();
  mpuWake();
  Bridge.begin();
  Bridge.provide("read_window", read_window);
  Bridge.provide("sensor_status", sensor_status);
}

void loop() {
  unsigned long now = micros();
  if (now - last_us >= SAMPLE_INTERVAL_US) {
    last_us = now;
    float v = readAccelMagnitude();
    if (v >= 0) {
      ring[head] = v;
      head = (head + 1) % WINDOW;
    }
  }
}
