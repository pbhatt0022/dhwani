# Event-day bring-up — zero to demo-ready, in order

Follow top to bottom; each phase ends with a **checkpoint** — do not move on until it
passes. Reference detail lives in [hardware_setup.md](hardware_setup.md); this is the
sequenced runbook. Budget ~90 minutes for everything the first time.

## Phase 0 — before leaving home (or minute 0 at the bench)

Carry / verify you have:

- [ ] 2 USB sticks, each with: `wheels/win_arm64-cp313/`, a zip of the repo, **and
      `key.pem` + `cert.pem`** (they are gitignored — a fresh clone has NO certs and
      the phone camera won't start without HTTPS)
- [ ] 2× MPU6050 (pre-soldered headers), jumpers (F-F and M-F), blu-tack + coins
- [ ] USB fan ×2, power bank, phone tripod, USB webcam, USB-C cables, extension cord
- [ ] Note: the ADXL345 is **not supported by the code** (sketch + drivers are
      MPU6050-only). The second MPU6050 is the spare; leave the ADXL345 in the bag.

## Phase 1 — AI PC (venue Snapdragon, Windows ARM64) — ~20 min

1. Install **Python 3.13 ARM64** (installer on USB or python.org). Verify:
   `python -c "import platform; print(platform.machine())"` → `ARM64`.
2. Unzip the repo (or `git clone https://github.com/pbhatt0022/dhwani`).
3. Copy `key.pem` and `cert.pem` from the USB stick into the repo root.
   (If lost: regenerate with the openssl command in hardware_setup.md §3.)
4. Offline install — no internet needed:
   ```
   python -m venv .venv
   .venv\Scripts\activate
   pip install --no-index --find-links wheels\win_arm64-cp313 -r pc_orchestrator\requirements.txt -r device_unoq\requirements.txt
   ```
5. Run the tests: `python tests\test_fusion_engine.py && python tests\test_policy.py`

**Checkpoint: 10/10 tests pass on the venue PC.**

Known limitation: there is **no opencv-python wheel for Windows ARM64** (verified
July 11), so on this PC the scene-4 PC-vision fallback emits clearly-labeled
SIMULATED confirmations. That path ran for real (webcam + cv2) on the x64 dev
laptop July 10 — disclose it exactly that way if asked.

## Phase 2 — hotspot + firewall — ~5 min (the classic silent failure)

1. Settings → Network & internet → Mobile hotspot → **On**, then in Properties →
   Edit set **Band = 2.4 GHz** (on "Any available" the UNO Q cannot see the SSID
   at all — verified July 11) and turn **Power saving OFF** (otherwise the
   hotspot silently shuts down whenever 0 devices are connected). Note the IP
   (`ipconfig`, usually `192.168.137.1`).
2. **Elevated** prompt:
   ```
   netsh advfirewall firewall add rule name="Dhwani" dir=in action=allow protocol=TCP localport=8000
   ```
   Do not skip: existing "Python" rules cover other interpreters, not this venv.
3. Start the hub (from the repo root, venv active):
   ```
   python -m uvicorn pc_orchestrator.api_server:app --host 0.0.0.0 --port 8000 --ssl-keyfile key.pem --ssl-certfile cert.pem
   ```

**Checkpoint: another device on the hotspot loads `https://192.168.137.1:8000/`
(cert warning → accept). If it can't connect, it is the firewall — recheck step 2.**

## Phase 3 — fan + sensor build — ~15 min

1. Wire the MPU6050 with labeled jumpers (**hardware-verified July 11 — the
   dedicated SDA/SCL pins, NOT A4/A5**; see
   [bringup_test_results.md](bringup_test_results.md)):

   | MPU6050 | UNO Q header |
   | --- | --- |
   | VCC | 3.3 V (never 5 V) |
   | GND | GND |
   | SDA | **SDA** (dedicated pin, digital header, next to AREF) |
   | SCL | **SCL** (dedicated pin, digital header, outermost) |

2. Mount the sensor **rigidly on the fan housing near the motor** — zip tie plus
   strong double-sided tape. Loose mounting = mushy signal = no fault separation.
3. Strain-relieve the jumpers (tape the bundle to the housing so a cable tug can't
   unseat a pin).
4. The sensor goes **on the machine, never the bench** — bench-mounting breaks the
   scene-3 suppression story.
5. Anomaly trigger = **blade imbalance**: press a blu-tacked coin onto one blade.
   Under 10 s to apply/remove, repeatable, no blade-jamming risk. Rehearse the
   reach-in so you can do it without shaking the table.

## Phase 4 — UNO Q — ~20 min (hardware-verified July 11; see
[bringup_test_results.md](bringup_test_results.md))

App Lab runs **on the AI PC** (Windows ARM installer), not on the board; the
board connects over USB-C. The Python side runs in a Docker container **on the
board**; its logs are read from the board shell.

1. Install Arduino App Lab (Windows 11 ARM NSIS installer) on the AI PC, plug
   the UNO Q in via USB-C, let App Lab detect it (first connect may update
   board firmware — don't unplug).
2. From the board shell (App Lab terminal or SSH, user `arduino`), join the
   hotspot — **run each command separately, multi-line pastes mangle**:
   ```
   sudo nmcli d wifi connect "<HOTSPOT_SSID>" password "<HOTSPOT_PW>"
   curl -k -s -o /dev/null -w "%{http_code}\n" https://192.168.137.1:8000/
   ```
   The curl must print `200` (proves hotspot + firewall + TLS hub end to end).
3. Build the app zip on the PC and import it: `python device_unoq/make_app_zip.py`
   → App Lab → My Apps → Import → select `dhwani-edge-node.zip`. (Import is
   zip-only; the script writes the forward-slash entries App Lab requires.)
4. Hub URL defaults to `https://192.168.137.1:8000` — override only if the
   hotspot IP differs (`DHWANI_SERVER=https://<hub-ip>:8000`).
5. With the **fan running healthy at demo speed, sensor in final mount
   position**, hit ▶ Run. Every start learns the baseline fresh (~25 s — the
   container filesystem doesn't persist), then streams. No baseline file to
   delete: it saves next to `main.py` inside the container.

Diagnostics, from the board shell:
```
docker logs --tail 20 dhwani-edge-node-main-1
```
If the sensor is missing the log now tells you WHY (the sketch runs a live I2C
bus scan): `i2c_scan_empty` = wiring/power/solder; `i2c_found:0x69` = AD0
strapped high (change `MPU_ADDR`); `found_0x68_but_wake_failed` = bad chip, use
the spare. Wiring faults: check 3.3 V (not 5 V), confirm SDA/SCL are on the
**dedicated digital-header pins next to AREF** (not A4/A5), tug-test the solder
joints. The wake retry means a reseated jumper recovers without a re-flash, but
after real rewiring hit ▶ Run again anyway (flash + fresh probe).
If Bridge/App Lab itself misbehaves, try the direct-I2C fallback
(hardware_setup.md §4), and if that's also dead, fall back to the laptop
simulator (`publish_event.py --simulate ... --server https://<hub-ip>:8000`) and
demo ladder level 3.

**Checkpoint: dashboard UQ circle lights up and the signal wave shows real windows
scoring ~0.1–0.2 with the fan healthy. If healthy scores sit above ~0.4, re-learn
the baseline (just restart the app — every start learns fresh) before touching any
threshold; the tuning knobs of last resort are `Z_SIGMOID_CENTER` /
`ANOMALY_THRESHOLD` in `app/python/main.py`. Fault check: coin blu-tacked at the
**blade tip** (mid-blade creeps hubward and the signal decays — verified July 11)
should hold ≥0.70 for 40 s+.**

## Phase 5 — phone — ~5 min

1. **Charge check: >50%**, or keep it on the power bank. Below ~25% the placement
   policy pulls vision to the PC and the phone stops getting cues (rehearsal-proven).
2. Join the hotspot, open `https://192.168.137.1:8000/phone/`, accept the cert
   warning, Start camera.
3. Mount on the tripod framing the fan in the ROI box, **then** tap Save healthy
   reference. Never save it hand-held (hand-held reference → ROI diff 1.00 →
   false ALERT on every cue — rehearsal-proven).

**Checkpoint: dashboard PH circle green with a real battery %.**

## Phase 6 — full dress run — ~10 min

Run [demo_script.md](demo_script.md) once end-to-end:

1. Healthy fan 30 s → HEALTHY, scores ~0.1–0.2.
2. Coin on blade → escalation → phone confirms → **ALERT + ticket**.
3. Remove coin, settle to HEALTHY → **bump the bench** (not the fan) → phone sees
   no change → **SUPPRESSED** — read the sentence aloud; that's the product.
4. Battery slider to 15% → placement flips to PC (SIMULATED label on this PC —
   disclose) → slider back to 85%.

Reset between runs: `curl -k -X DELETE https://127.0.0.1:8000/api/events`

**Checkpoint: one clean 5-scene run, timed ≤ 4 minutes. Demo-ready.**

## If something dies mid-demo

Fallback ladder is in [demo_script.md](demo_script.md) — decide the level, say the
disclosure line, keep talking. Level 3 command, pre-typed in a spare terminal on
the hub PC:

```
cd device_unoq && ..\.venv\Scripts\python.exe publish_event.py --simulate fault --server https://localhost:8000
```

(and `--simulate bump` for the suppression scene; both handle the self-signed cert
as of July 11.)
