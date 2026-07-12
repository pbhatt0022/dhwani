import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from pc_orchestrator import fusion_engine as fe  # noqa: E402


def test_confirmed_anomaly_alerts():
    r = fe.fuse(0.87, 0.91, persistence_score=1.0, anomaly_duration_s=3.0)
    assert r["decision"] == "maintenance_alert" and r["severity"] == "high"


def test_persistent_severe_anomaly_is_critical():
    r = fe.fuse(0.95, 0.95, persistence_score=1.0, anomaly_duration_s=5.0)
    assert r["severity"] == "critical"


def test_bench_bump_is_suppressed():
    r = fe.fuse(0.90, 0.12, anomaly_duration_s=1.0)
    assert r["decision"] == "suppressed" and r["false_alarm_suppressed"]


def test_first_anomaly_window_does_not_alert():
    # escalation takes ~3 consecutive windows even with visual confirmation
    r = fe.fuse(0.87, 0.91, persistence_score=1 / 3, anomaly_duration_s=1.0)
    assert r["decision"] == "watch"


def test_persistent_anomaly_without_vision_escalates_not_alerts():
    r = fe.fuse(0.90, persistence_score=1.0, anomaly_duration_s=10.0, vision_available=False)
    assert r["decision"] == "watch" and r["severity"] == "medium"
    assert not r["false_alarm_suppressed"]


def test_healthy_is_normal():
    r = fe.fuse(0.15, vision_available=False)
    assert r["decision"] == "normal" and r["severity"] == "normal"


def test_standalone_heat_sound_power_raises_watch():
    # bearing overheats before it rattles: vibration quiet, hsp node fires alone
    r = fe.fuse(0.0, thermal_acoustic_power_score=0.81, vision_available=False)
    assert r["decision"] == "watch"
    assert "thermal_acoustic_power" in r["modalities_used"]


def test_heat_sound_power_corroborates_without_breaking_alert():
    # hsp support is additive and never blocks a confirmed vibration alert
    r = fe.fuse(0.87, 0.91, thermal_acoustic_power_score=0.8,
                persistence_score=1.0, anomaly_duration_s=3.0)
    assert r["decision"] == "maintenance_alert"


def test_weak_heat_sound_power_alone_stays_normal():
    r = fe.fuse(0.1, thermal_acoustic_power_score=0.3, vision_available=False)
    assert r["decision"] == "normal"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
