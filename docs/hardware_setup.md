# Hardware & venue setup

For the sequenced event-day runbook (do this, then this, with checkpoints), see
[event_day_bringup.md](event_day_bringup.md); this file is the reference detail.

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

## 3. getUserMedia secure context (verified on a real Android, July 10)

The phone camera API requires HTTPS (plain HTTP only works on localhost). Two options:

**A. Self-signed cert (preferred):**
```
openssl req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 30 -subj "/CN=dhwani"
uvicorn pc_orchestrator.api_server:app --host 0.0.0.0 --port 8000 --ssl-keyfile key.pem --ssl-certfile cert.pem
```
(In Git Bash on Windows, prefix with `MSYS_NO_PATHCONV=1` — otherwise `/CN=dhwani`
gets mangled into a Windows path.)
Accept the browser warning once on the phone. QR/phone URL becomes `https://...`.

When the hub runs HTTPS, **every** event publisher must target `https://` too —
`publish_event.py` defaults to `http://localhost:8000` and drops events silently
otherwise. It accepts the self-signed cert automatically (July 10 fix). Same for the
UNO Q quick-start commands in §5: match the scheme to how the hub was started.

**B. Chrome flag fallback:** on the phone open
`chrome://flags/#unsafely-treat-insecure-origins-as-secure`, add `http://<pc-ip>:8000`,
relaunch Chrome.

## 4. UNO Q architecture — IMPORTANT (verified against Arduino docs, July 7)

The UNO Q is two processors: a Qualcomm QRB2210 running Debian Linux (networking,
Python) and an STM32U585 MCU (Zephyr) that **owns the header pins and the Qwiic
connector** (Qwiic = I2C4 on STM32 pins PD12/PD13, 3.3 V only, `Wire1`; `Wire` =
the **dedicated SDA/SCL pins** on the digital header next to AREF — **not A4/A5**,
verified on hardware July 11, see [bringup_test_results.md](bringup_test_results.md)).
Linux and the MCU talk through Arduino's Bridge RPC (`arduino-router` service).

**Primary sensing path (hardware-verified July 11):** `device_unoq/app/` is an
App Lab app — the sketch samples the MPU6050 at 250 Hz into a ring buffer, Python
fetches 1 s windows via `Bridge.call("read_window")`, scores them with the shared
feature/anomaly modules, and POSTs to the hub. **App Lab runs on the host PC**
(Windows ARM installer), with the UNO Q connected over USB-C; import the app as a
zip (`python device_unoq/make_app_zip.py`, then My Apps → Import) and hit Run —
it flashes the sketch and starts the Python side in a container on the board.
Set `DHWANI_SERVER` only if the hub isn't at the default hotspot IP. Every app
start learns the baseline fresh (~25 s of healthy running) — the container
filesystem does not persist. Full flow + measured results:
[bringup_test_results.md](bringup_test_results.md); pitfalls:
[known_issues.md](known_issues.md).

**Fallback path:** if the Linux side exposes a usable `/dev/i2c-*` bus on the
headers (check with `i2cdetect -l`, then `i2cdetect -y <bus>` for `0x68`),
`publish_event.py` works unchanged. Don't count on it; the Bridge app is the plan.

### MPU6050 wiring (`Wire` bus — hardware-verified July 11)

| MPU6050 | UNO Q |
| --- | --- |
| VCC | 3.3 V (never 5 V) |
| GND | GND |
| SDA | **SDA** (dedicated pin, digital header, next to AREF) |
| SCL | **SCL** (dedicated pin, digital header, outermost) |

**Not A4/A5** — on the UNO Q's Zephyr core those are not the `Wire` bus (an I2C
scan finds nothing there; moving the same jumpers to the dedicated pins made the
sensor answer at 0x68 immediately).

Mount rigidly on the fan/motor housing (zip tie + strong double-sided tape), near the
motor, wires strain-relieved. The sensor goes **on the machine, not the bench** — that's
what makes the bench-bump suppression scene work.

## 5. UNO Q quick start

```
# Wi-Fi: join the AI PC's hotspot (from the UNO Q Linux shell / SSH)
sudo nmcli d wifi connect <HOTSPOT_SSID> password <HOTSPOT_PASSWORD>

# Then either run the App Lab app (primary), or the direct path if /dev/i2c works:
sudo apt install python3-numpy python3-smbus2   # or pip install -r device_unoq/requirements.txt
cd device_unoq
python3 publish_event.py --server http://192.168.137.1:8000 --learn-baseline 20
python3 publish_event.py --server http://192.168.137.1:8000
```

## 6. Qualcomm Cloud AI 100 access (for the stretch goal)

Access is via Cirrascale's Inference Cloud ("register on Cirrascale for the $3
inference credits" from the briefing): OpenAI-compatible endpoints at
`https://aisuite.cirrascale.com/apis/v2/` with API keys from the account page.
It is an **inference** service (LLMs on Cloud AI 100 Ultra), not storage — so the
stretch is: batch hourly aggregates on the PC, send them to a Cloud AI 100-hosted
model to generate the fleet-trend summary / maintenance report, display on the
dashboard. Confirm the exact model list with mentors in hour 1.

## 7. Offline wheels cache (works even if PyPI is unreachable at the venue)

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

## 8. WSL2 fallback (if an ARM64 wheel is missing on the Snapdragon PC)

```
wsl --install -d Ubuntu
# inside WSL:
sudo apt install python3-venv && python3 -m venv .venv && source .venv/bin/activate
pip install -r pc_orchestrator/requirements.txt
uvicorn pc_orchestrator.api_server:app --host 0.0.0.0 --port 8000
```
(Then forward the port or use WSL's mirrored networking mode.)
