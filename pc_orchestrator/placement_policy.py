"""Hardware-aware placement heuristic (plan section 8). Transparent, not learned."""

WEIGHTS = {"latency": 0.35, "battery": 0.25, "thermal": 0.20, "availability": 0.15, "network": 0.05}
SWITCH_MARGIN = 0.03  # hysteresis: only switch on a clear win, never flap on noise


def _battery_penalty(percent):
    # ponytail: piecewise — battery only starts to hurt below 25%
    return min(1.0, max(0.0, (25 - percent) / 25))


def device_cost(latency_ms, battery_percent, thermal, availability_penalty, network_penalty=0.1):
    return (WEIGHTS["latency"] * min(latency_ms / 600, 1.0)
            + WEIGHTS["battery"] * _battery_penalty(battery_percent)
            + WEIGHTS["thermal"] * thermal
            + WEIGHTS["availability"] * availability_penalty
            + WEIGHTS["network"] * network_penalty)


def choose(phone_battery, phone_connected, current="phone", phone_thermal=0.3, pc_load=0.2):
    """Pick the device for the visual-confirmation task. Returns (device, costs)."""
    costs = {
        # latency values are hotspot-typical defaults; thermal is simulated (labeled on dashboard)
        "phone": device_cost(180, phone_battery, phone_thermal,
                             0.0 if phone_connected else 1.0),
        # PC webcam is the fallback camera, not aimed as well as the phone -> positioning penalty
        "ai_pc": device_cost(95, 100, pc_load, 0.8),
    }
    best = min(costs, key=costs.get)
    if best != current and costs[best] > costs[current] - SWITCH_MARGIN:
        best = current
    return best, {k: round(v, 3) for k, v in costs.items()}
