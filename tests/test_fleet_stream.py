import pathlib
import sys

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from pc_orchestrator import fleet_stream as fs  # noqa: E402


def test_demo_override_marks_selected_fans_as_constantly_anomalous():
    payload = {
        "machine_id": "fan_01",
        "status": np.array([0, 1, 2], dtype=np.int8),
        "score": np.array([0.12, 0.40, 0.70], dtype=np.float32),
        "flags": np.array([0, 1, 1], dtype=np.int8),
        "spike": np.array([0, 0, 1], dtype=np.int8),
        "channel_flags": np.array([[0, 0, 0, 0], [1, 0, 0, 0], [1, 1, 1, 1]], dtype=np.int8),
    }

    fs._apply_demo_anomaly_override(payload)

    assert payload["status"].tolist() == [2, 2, 2]
    assert np.allclose(payload["score"], np.full(3, 0.95, dtype=np.float32))
    assert payload["flags"].tolist() == [1, 1, 1]
    assert payload["spike"].tolist() == [1, 1, 1]
    assert payload["channel_flags"].tolist() == [[1, 1, 1, 1], [1, 1, 1, 1], [1, 1, 1, 1]]


def test_demo_override_skips_non_selected_fans():
    payload = {
        "machine_id": "fan_03",
        "status": np.array([0, 1, 2], dtype=np.int8),
        "score": np.array([0.10, 0.20, 0.30], dtype=np.float32),
        "flags": np.array([0, 0, 0], dtype=np.int8),
        "spike": np.array([0, 0, 0], dtype=np.int8),
        "channel_flags": np.array([[0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]], dtype=np.int8),
    }

    fs._apply_demo_anomaly_override(payload)

    assert payload["status"].tolist() == [0, 1, 2]
    assert np.allclose(payload["score"], np.array([0.10, 0.20, 0.30], dtype=np.float32))
    assert payload["flags"].tolist() == [0, 0, 0]
    assert payload["spike"].tolist() == [0, 0, 0]
