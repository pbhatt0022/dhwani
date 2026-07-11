# dhwani-edge-node

Vibration sensing edge node for the Dhwani demo. The STM32 sketch samples an
MPU6050 over I2C (VCC->3.3V, GND, SDA/SCL on the dedicated digital-header pins
next to AREF — not A4/A5) at 250 Hz into a ring
buffer; the Python side pulls 1 s windows via the Bridge RPC, computes features
and an anomaly score against a learned healthy baseline, and POSTs events to
the Dhwani hub at https://192.168.137.1:8000 (override with DHWANI_SERVER).

First run learns the baseline (~25 s, fan must be running healthy), then streams.
