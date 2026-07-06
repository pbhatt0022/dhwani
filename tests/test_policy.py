import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from pc_orchestrator import placement_policy as pp  # noqa: E402


def test_stays_on_phone_when_healthy():
    assert pp.choose(80, True, current="phone")[0] == "phone"


def test_switches_to_pc_on_low_battery():
    assert pp.choose(15, True, current="phone")[0] == "ai_pc"


def test_switches_back_when_recharged():
    assert pp.choose(85, True, current="ai_pc")[0] == "phone"


def test_phone_offline_moves_to_pc():
    assert pp.choose(100, False, current="phone")[0] == "ai_pc"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
