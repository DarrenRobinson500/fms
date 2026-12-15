"""Energy (FMS spec 10): predicting what a trip costs, and the charge levels a robot is at.

Prediction (FMS-NRG-01, the first cut): a trip of t seconds on the route graph costs (idle + drive power) x t,
and time standing or handling costs idle power, and the lamp its own. Drive power is drawn in proportion to
speed, so charging it in full for every second of travel time (which includes accelerating, braking, turning
and slower edges) overestimates: the error is on the side of keeping the reserve. Payload, lifts and battery
health (FMS-NRG-05) come later.

Levels (FMS-NRG-03), per robot model, as % of a full battery: opportunistic (charge when idle below it),
must (no new missions below it until charged), critical (give up unstarted work and charge at once). The
reserve (FMS-NRG-02) is what a robot must still have on reaching a charger after a mission.

Lamps (ICD, Lamp reserve): a UV-C robot refuses its lamps, or turns them off, at or below LAMP_RESERVE_PCT. The FMS
gives it a clean only if it would end the lamp time LAMP_MARGIN_PCT above that."""
import math
from enum import IntEnum


LAMP_RESERVE_PCT = 20.0   # the robot's (ICD, Safety and UV-C interlocks)
LAMP_MARGIN_PCT = 5.0     # the FMS's on top: the prediction is not exact


class Level(IntEnum):
    """How much a robot needs charging; higher is more urgent."""
    FINE = 0
    OPPORTUNISTIC = 1
    MUST = 2
    CRITICAL = 3


def level(model, battery_pct):
    if battery_pct is None:
        return Level.FINE
    if battery_pct < model.charge_critical_pct:
        return Level.CRITICAL
    if battery_pct < model.charge_must_pct:
        return Level.MUST
    if battery_pct < model.charge_opportunistic_pct:
        return Level.OPPORTUNISTIC
    return Level.FINE


def wh(model, travel_s=0.0, still_s=0.0, lamp_s=0.0):
    """Predicted energy, in Wh, for travel_s seconds of travel, still_s standing (handling, waiting) and
    lamp_s with the lamp on."""
    if math.isinf(travel_s):
        return math.inf
    joules = ((model.power_idle_w + model.power_drive_w) * travel_s + model.power_idle_w * still_s
              + model.power_lamp_w * lamp_s)
    return joules / 3600


def pct(model, energy_wh):
    """Energy as % of the model's full battery."""
    return 100 * energy_wh / model.battery_capacity_wh


def charge_seconds(model, from_pct, to_pct):
    """Time on a charger from one level to another, at the model's charging rate less its idle draw."""
    net_w = max(1e-6, model.charge_power_w - model.power_idle_w)
    return max(0.0, to_pct - from_pct) / 100 * model.battery_capacity_wh * 3600 / net_w


def enough(model, battery_pct, mission_wh, to_charger_wh):
    """FMS-NRG-02: after the mission, then the trip to the nearest charger, the robot still has its reserve.
    An unknown battery passes: the robot has not said, and the must-charge rules stop it when it does."""
    if battery_pct is None:
        return True
    left = battery_pct - pct(model, mission_wh + to_charger_wh)
    return left >= model.charge_reserve_pct


def enough_for_lamp(model, battery_pct, mission_wh):
    """At the end of a clean's lamp time the robot is still above its lamp reserve, with the FMS's margin."""
    return battery_pct is None or battery_pct - pct(model, mission_wh) >= LAMP_RESERVE_PCT + LAMP_MARGIN_PCT
