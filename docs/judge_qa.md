# Judge Q&A prep — rehearse as 20-second answers

**1. "Why not just use the phone for everything?"**
Continuous vibration sensing needs a rigidly mounted, always-on, cheap node; a phone
is neither mountable nor spare. The phone is the opportunistic eye, not the resident
sensor. And the split is the point: the workflow is impossible on one device.

**2. "How does this scale beyond one fan?"**
N UNO Q nodes per PC hub; the schema already carries `machine_id`; the cloud trend log
is the fleet view. One phone serves many machines because vision is on-demand.

**3. "What about false negatives?"**
Suppression requires *short* duration AND negative vision. Persistent vibration
anomalies escalate to Watch/Medium even without visual confirmation — we suppress
transients, not trends.

**4. "Why a heuristic fusion instead of a learned model?"**
24 hours, no labeled failure data, and explainability is the product. The learned
policy/model is the roadmap; the heuristic is the version we can defend live.

**5. "What breaks in a real factory?"**
Sensor grade (→ IIS3DWB), mounting standards, camera placement, dust/lighting for
vision, baseline drift over time. All named in Known Limitations before you asked.

**6. "Is the battery/thermal signal real?"**
Battery: real (Battery Status API), with a demo override we disclose on the dashboard.
Thermal: simulated, labeled as simulated.

**7. "Why is cloud optional?"**
The rules require majority-edge, and maintenance decisions can't depend on
connectivity in an MSME shed. Cloud earns its place for fleet trends only.

**8. "What exactly is simulated right now?"** (be upfront, they will ask)
Phone thermal (labeled), the demo battery override (labeled), and the PC vision
fallback when no webcam/OpenCV is present (the event reason says SIMULATED). Vibration
sensing, features, anomaly scoring, fusion, placement, and phone vision are all real.

**9. "Why this sensor and not a vibration-grade one?"**
For the demo we use a low-cost I2C accelerometer to prove the sensing architecture. In
industrial deployment this node takes a vibration-grade sensor such as ST's IIS3DWB;
the pipeline is identical.

**10. "What runs on the UNO Q's microcontroller vs its Linux side?"**
The STM32 owns the physical pins, so it does the hard-real-time work: sampling the
accelerometer at 250 Hz into a ring buffer. The Linux side pulls one-second windows
over Arduino's Bridge RPC, computes features and the anomaly score in Python, and
handles Wi-Fi. Deterministic sampling where it belongs, floating point and networking
where they belong — that's the board's intended division of labor.
