# Hardware & venue setup

## 1. AI PC Wi-Fi hotspot (first hour, minute 10)

Settings → Network & internet → Mobile hotspot → On. Note the hotspot IP
(usually `192.168.137.1` on Windows). Everything — UNO Q, phone — joins this hotspot.
No venue Wi-Fi, no internet needed.

## 2. Windows Firewall (first hour, minute 30 — the classic silent failure)

Run in an elevated prompt:

```
netsh advfirewall firewall add rule name="Dhwani" dir=in action=allow protocol=TCP localport=8000
```

Symptom if you skip this: server runs fine locally, phone and UNO Q "can't connect".

## 3. getUserMedia secure context (test before the event!)

The phone camera API requires HTTPS (plain HTTP only works on localhost). Two options:

**A. Self-signed cert (preferred):**
```
openssl req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 30 -subj "/CN=dhwani"
uvicorn pc_orchestrator.api_server:app --host 0.0.0.0 --port 8000 --ssl-keyfile key.pem --ssl-certfile cert.pem
```
(In Git Bash on Windows, prefix with `MSYS_NO_PATHCONV=1` — otherwise `/CN=dhwani`
gets mangled into a Windows path.)
Accept the browser warning once on the phone. QR/phone URL becomes `https://...`.

**B. Chrome flag fallback:** on the phone open
`chrome://flags/#unsafely-treat-insecure-origins-as-secure`, add `http://<pc-ip>:8000`,
relaunch Chrome.

## 4. MPU6050 wiring (UNO Q, I2C on the Linux side)

| MPU6050 | UNO Q |
| --- | --- |
| VCC | 3.3 V |
| GND | GND |
| SDA | SDA |
| SCL | SCL |

Verify with `i2cdetect -y 1` — expect address `0x68`.
Mount rigidly on the fan/motor housing (zip tie + strong double-sided tape), near the
motor, wires strain-relieved. The sensor goes **on the machine, not the bench** — that's
what makes the bench-bump suppression scene work.

## 5. UNO Q quick start

```
sudo apt install python3-numpy python3-smbus2   # or pip install -r device_unoq/requirements.txt
cd device_unoq
python3 publish_event.py --server http://192.168.137.1:8000 --learn-baseline 20
python3 publish_event.py --server http://192.168.137.1:8000
```

## 6. Offline wheels cache (works even if PyPI is unreachable at the venue)

`wheels/win_arm64-cp313/` (keep a copy on two USB sticks) contains ARM64 Windows
wheels for the entire pinned stack — verified July 6: every package, including numpy
and pydantic_core, has a native win_arm64 wheel. **On the Snapdragon PC, install
Python 3.13 ARM64** (the wheels are built for cp313), then:

```
python -m venv .venv
.venv\Scripts\activate
pip install --no-index --find-links wheels\win_arm64-cp313 -r pc_orchestrator\requirements.txt -r device_unoq\requirements.txt
```

No internet, no compilation, no surprises.

## 7. WSL2 fallback (if an ARM64 wheel is missing on the Snapdragon PC)

```
wsl --install -d Ubuntu
# inside WSL:
sudo apt install python3-venv && python3 -m venv .venv && source .venv/bin/activate
pip install -r pc_orchestrator/requirements.txt
uvicorn pc_orchestrator.api_server:app --host 0.0.0.0 --port 8000
```
(Then forward the port or use WSL's mirrored networking mode.)
