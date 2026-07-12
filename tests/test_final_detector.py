"""Tests for the final detector + PM analyzer (pc_orchestrator/final_detector.py).

Run:  python tests/test_final_detector.py   (or pytest tests/)

The fleet verdict test analyses the real workflow CSVs; results are cached by
mtime, so it is fast after the first run (the server warms the same cache).
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pc_orchestrator import api_server, csv_analysis, final_detector as fd


def test_lstm_forecast():
    """Numpy LSTM inference: correct shape, finite, and a flat healthy history
    must not forecast a threshold crossing."""
    hist = np.full((fd.SEQ, 4), 0.5, dtype=np.float32)   # calm health history
    out = fd.lstm_forecast(hist, 14)
    assert out.shape == (14, 4)
    assert np.isfinite(out).all()
    assert not (out > fd.ALERT_THR).any(), "flat healthy history forecast a crossing"


def test_infer_fault_type():
    code, _ = fd.infer_fault_type([], 20)
    assert code == "intermittent_stall"
    code, _ = fd.infer_fault_type(["power_w", "accel_rms_g", "sound_dba"], 0)
    assert code.startswith("bearing_wear")
    code, _ = fd.infer_fault_type(["temp_c"], 0)
    assert "overheat" in code or "temp" in code
    code, _ = fd.infer_fault_type(["power_w"], 0)
    assert "efficiency" in code or "electrical" in code
    code, _ = fd.infer_fault_type(["accel_rms_g", "sound_dba"], 0)
    assert "imbalance" in code or "mechanical" in code
    code, _ = fd.infer_fault_type([], 0)
    assert code == "none"


def test_cutoffs_match_benchmark():
    """The healthy-max cutoffs must be the shipped benchmark values."""
    assert abs(fd.CHANNEL_CUTOFFS["power_w"] - 0.0123626) < 1e-6
    assert abs(fd.CHANNEL_CUTOFFS["temp_c"] - 0.0835623) < 1e-6
    assert fd.SPIKE_CUTOFF == 1
    assert fd.SEQ == 14


def test_fleet_verdicts():
    """Detector verdicts on the workflow fleet must match the benchmark
    ground truth: 5 healthy, fan_06 bearing wear (3 channels), fan_07 stall."""
    reports = {r["machine_id"]: r for r in csv_analysis.fleet_report()}
    assert len(reports) == 7, f"expected 7 workflow fans, got {len(reports)}"
    for mid, r in reports.items():
        want = "ANOMALOUS" if r["ground_truth"] == "anomalous" else "HEALTHY"
        assert r["verdict"] == want, f"{mid}: verdict {r['verdict']} != {want}"
    bear = reports["fan_06"]
    assert set(bear["faulted_channels"]) == {"power_w", "accel_rms_g", "sound_dba"}
    assert bear["days_to_maintenance"] == 0
    stall = reports["fan_07"]
    assert stall["spike_events"] > fd.SPIKE_CUTOFF
    assert stall["fault_code"] == "intermittent_stall"
    for mid in ("fan_01", "fan_02", "fan_03", "fan_04", "fan_05"):
        assert reports[mid]["spike_events"] <= fd.SPIKE_CUTOFF
        assert not reports[mid]["faulted_channels"]


def test_demo_fans_surface_as_anomalous_in_snapshot():
    """The demo replay fans must be surfaced as alerting even if the PM report
    is otherwise healthy, so the floor diagnosis matches the streamed packet."""
    api_server.state["fleet_ready"] = True
    csv_analysis.warm_up()
    snap1 = api_server.machine_snapshot("fan_01")
    snap5 = api_server.machine_snapshot("fan_05")
    assert snap1["status"] == "alert"
    assert snap5["status"] == "alert"
    assert snap1["pm"]["verdict"] == "ANOMALOUS"
    assert snap5["pm"]["verdict"] == "ANOMALOUS"


if __name__ == "__main__":
    test_lstm_forecast(); print("lstm forecast ok")
    test_infer_fault_type(); print("fault-type inference ok")
    test_cutoffs_match_benchmark(); print("benchmark cutoffs ok")
    test_fleet_verdicts(); print("fleet verdicts ok")
    print("ALL PASS")
