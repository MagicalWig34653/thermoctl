"""Contracts of the pure control functions: decide, PI, emergency plan, window drop."""

import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from typing import Any

from common import case, case_file, plain

from thermoctl.domain import emergency_actuator_plan as plan
from thermoctl.domain import emergency_cycle, pi_control
from thermoctl.domain import window_temperature_drop as drop
from thermoctl.domain.control_decision import Situation, decide
from thermoctl.domain.zone_settings import ControlParameters

NOW = datetime(2026, 1, 15, 6, 0, tzinfo=UTC)
PARAMS = ControlParameters(D("0.30"), 300, 300, 1800, D("0.00"), 120, D("0.0"))
BASE = Situation(D("19.0"), D("20.0"), "schedule", D("7.0"), "auto", False, 900, False, None,
                 "ok", PARAMS)


def _decide() -> list[dict[str, Any]]:
    from dataclasses import replace

    named: list[tuple[str, dict[str, Any]]] = [("baseline_cold", {})]
    for measured in ("19.69", "19.70", "19.71", "20.00", "20.29", "20.30", "20.31"):
        for heating in (False, True):
            named.append((f"hysteresis_{measured}_{'on' if heating else 'off'}",
                          {"measured_c": D(measured), "heating_now": heating}))
    for held in (None, 0, 299, 300, 301):
        named.append((f"min_off_held_{held}", {"held_for_s": held}))
        named.append((f"min_on_held_{held}",
                      {"held_for_s": held, "heating_now": True, "measured_c": D("21.0")}))
    for closed in (None, 0, 119, 120, 121):
        named.append((f"window_resume_{closed}", {"window_closed_for_s": closed}))
    for status in ("veraltet", "keine_quelle"):
        for measured in (None, D("6.0"), D("7.0"), D("15.0")):
            named.append((f"sensor_{status}_{measured}",
                          {"sensor_status": status, "measured_c": measured}))
    for measured in ("6.0", "6.69", "6.7", "7.0", "7.3", "15.0"):
        for on_off in (False, True):
            named.append((f"window_open_{measured}_onoff_{on_off}",
                          {"window_open": True, "measured_c": D(measured),
                           "on_off_actuators_only": on_off}))
    named += [
        ("window_open_by_temperature", {"window_open": True, "window_open_by_temperature": True}),
        ("mode_off", {"operating_mode": "off"}),
        ("mode_off_frost", {"operating_mode": "off", "measured_c": D("5.0")}),
        ("mode_manual", {"operating_mode": "manual"}),
        ("override", {"override_active": True}),
        ("valve_protection_due", {"valve_protection_due": True, "measured_c": D("25.0")}),
        ("valve_protection_active", {"valve_protection_active": True, "measured_c": D("25.0")}),
        ("valve_protection_window", {"valve_protection_due": True, "window_open": True}),
    ]
    rng = random.Random(1)  # noqa: S311 - deterministic sample, not a secret
    for index in range(400):
        named.append((f"sample_{index:03}", {
            "measured_c": rng.choice([None, D("5.0"), D("6.7"), D("7.0"), D("19.7"),
                                      D("20.0"), D("20.3"), D("23.0")]),
            "operating_mode": rng.choice(["auto", "manual", "off"]),
            "heating_now": rng.random() < 0.5,
            "held_for_s": rng.choice([None, 0, 299, 300, 3600]),
            "window_open": rng.random() < 0.25,
            "window_closed_for_s": rng.choice([None, 60, 120, 600]),
            "sensor_status": rng.choice(["ok", "ok", "ok", "veraltet", "keine_quelle"]),
            "override_active": rng.random() < 0.2,
            "valve_protection_due": rng.random() < 0.1,
            "valve_protection_active": rng.random() < 0.1,
            "on_off_actuators_only": rng.random() < 0.4,
            "window_open_by_temperature": rng.random() < 0.1,
        }))
    enabled = replace(PARAMS, valve_protection_enabled=True)
    for held, heating in ((10, False), (900, False), (10, True), (900, True)):
        for flag in ("valve_protection_due", "valve_protection_active"):
            named.append((f"{flag}_enabled_held{held}_on{heating}",
                          {flag: True, "parameter": enabled, "measured_c": D("25.0"),
                           "held_for_s": held, "heating_now": heating}))
    situations = [(name, replace(BASE, **changes)) for name, changes in named]
    return [case(name, s, decide(s)) for name, s in situations]


def _pi() -> list[dict[str, Any]]:
    cases = []
    sequences: dict[str, list[tuple[int, str]]] = {
        "warm_up": [(i * 60, "1.0") for i in range(40)],
        "small_error": [(i * 60, "0.2") for i in range(40)],
        "overshoot": [(i * 60, "1.0" if i < 10 else "-0.5") for i in range(30)],
        "time_gap": [(0, "0.5"), (60, "0.5"), (120, "0.5"), (4000, "0.5"), (4060, "0.5")],
        "saturation": [(i * 60, "8.0") for i in range(20)],
    }
    variants: dict[str, dict[str, Any]] = {
        "plain": {},
        "options": {"surplus_decay_factor": D("0.50"), "integral_separation_k": D("0.8"),
                    "feedforward_duty": D("0.10"), "surplus_block_k": D("0.1"),
                    "live_duty": True, "pulse_credit": True},
    }
    for sequence, steps in sequences.items():
        for variant, extra in variants.items():
            state = pi_control.NEUTRAL_PI_STATE
            given, expected = [], []
            for offset, error in steps:
                cycle = pi_control.PiCycleInput(
                    NOW + timedelta(seconds=offset), D(error), "schedule", 60,
                    D("0.25"), D("180"), 60, 120, **extra)
                output = pi_control.pi_cycle(state, cycle)
                state = output.state
                given.append(plain(cycle))
                expected.append(plain(output))
            cases.append(case(f"pi_cycle_{sequence}_{variant}",
                              {"function": "pi_cycle", "initial_state": pi_control.NEUTRAL_PI_STATE,
                               "cycles": given}, expected))
    for duty in ("0", "0.01", "0.5", "0.99", "1"):
        for on in (False, True):
            for held in (None, 30, 600):
                for remainder in ("-900", "0", "60", "900"):
                    state = pi_control.ModulatorState(on, held, D(remainder), None, None)
                    args: dict[str, Any] = {"now": NOW + timedelta(seconds=420), "u_raw": D(duty),
                                            "dt_seconds": D(60), "pi_min_on_seconds": 120,
                                            "pi_min_off_seconds": 120}
                    cases.append(case(
                        f"modulate_u{duty}_on{on}_held{held}_rem{remainder}",
                        {"function": "window_modulate", "state": state, **args},
                        pi_control.window_modulate(state, **args)))
    return cases


def _emergency() -> list[dict[str, Any]]:
    cases = []
    for attempted in (False, True):
        for capable in (False, True):
            args: dict[str, Any] = {"already_attempted": attempted, "now": NOW,
                                    "device_name": "valve-a", "emergency_setpoint_c": D("16.0"),
                                    "capable": capable}
            cases.append(case(f"thermostat_attempted{attempted}_capable{capable}",
                              {"function": "plan_thermostat", **args},
                              plan.plan_thermostat(**args)))
        for previous in (None, "auto"):
            args = {"already_attempted": attempted, "now": NOW, "device_name": "valve-a",
                    "previous_operating_mode": previous}
            cases.append(case(f"restore_attempted{attempted}_previous{previous}",
                              {"function": "plan_restore", **args}, plan.plan_restore(**args)))
    curve = (emergency_cycle.CurvePoint(D("-10.0"), 900, 600),
             emergency_cycle.CurvePoint(D("5.0"), 600, 1200),
             emergency_cycle.CurvePoint(D("15.0"), 0, 1800))
    priors = {"unknown": None, "was_on": emergency_cycle.PriorPhaseHint(True, 60),
              "was_off": emergency_cycle.PriorPhaseHint(False, 600)}
    for prior_name, prior in priors.items():
        for profile_name, points in (("fixed", ()), ("curve", curve)):
            profile = emergency_cycle.CycleProfile(600, 1200, D("1.0"), points)
            state = None
            # 3-minute loop, then a long pause that makes the stored state stale.
            for minute in [*range(0, 120, 3), 600, 603]:
                outdoor_c = None if minute in (30, 33) else D("20.0") if minute >= 75 else D("0.0")
                sample = emergency_cycle.OutdoorSample(outdoor_c, NOW, outdoor_c is not None)
                cycle = emergency_cycle.CycleInput(
                    NOW + timedelta(minutes=minute), profile, sample, 300, 300, 600, prior)
                decision = plan.plan_switch(state, cycle)
                cases.append(case(f"switch_{profile_name}_{prior_name}_minute_{minute:03}",
                                  {"function": "plan_switch", "prior_state": state,
                                   "cycle": cycle}, decision))
                state = decision.cycle.state
    return cases


def _window() -> list[dict[str, Any]]:
    def series(points: list[tuple[int, str]]) -> list[tuple[datetime, D]]:
        return [(NOW + timedelta(minutes=m), D(v)) for m, v in points]

    shapes = {
        "flat": [(m, "21.0") for m in range(-60, 21)],
        "sharp_drop": [(m, "21.0" if m < -5 else "19.5") for m in range(-60, 21)],
        "at_threshold": [(m, "21.0" if m < -5 else "20.2") for m in range(-60, 21)],
        "below_threshold": [(m, "21.0" if m < -5 else "20.3") for m in range(-60, 21)],
        "implausible": [(m, "21.0" if m < -5 else "14.0") for m in range(-60, 21)],
        "slow_cooling": [(m, str(D("23.0") - D("0.02") * (m + 60))) for m in range(-60, 21)],
        "recovering": [(m, "21.0" if m < -5 else "19.5" if m < 8 else "20.4")
                       for m in range(-60, 21)],
        "sparse": [(-60, "21.0"), (-30, "21.0"), (-2, "19.5")],
        "empty": [],
    }
    cases = []
    for name, points in shapes.items():
        for minute in (0, 10, 20):
            samples = series([p for p in points if p[0] <= minute])
            now = NOW + timedelta(minutes=minute)
            given = {"samples": samples, "now": now, "window_minutes": 15,
                     "opened_at": NOW, "closed_at": NOW, "drop_threshold_k": D("0.8"),
                     "max_plausible_drop_k": D("6.0")}
            cases.append(case(f"{name}_at_{minute:02}", given, {
                "drop_k": drop.temperature_drop_k(
                    samples, now=now, window_minutes=15, max_plausible_drop_k=D("6.0")),
                "suspected": drop.window_open_suspected(
                    samples, now=now, window_minutes=15, drop_threshold_k=D("0.8"),
                    max_plausible_drop_k=D("6.0")),
                "recovered": drop.temperature_recovered(
                    samples, opened_at=NOW, now=now, window_minutes=15,
                    drop_threshold_k=D("0.8")),
                "dropped_since_opened": drop.temperature_dropped_since(
                    samples, closed_at=NOW, now=now, drop_threshold_k=D("0.8")),
            }))
    return cases


def build() -> dict[str, str]:
    domain = "thermoctl/domain/"
    return {
        **case_file("control/decide.json", [domain + "control_decision.py"], _decide()),
        **case_file("control/pi.json", [domain + "pi_control.py"], _pi()),
        **case_file("control/emergency_plan.json",
                    [domain + "emergency_actuator_plan.py", domain + "emergency_cycle.py"],
                    _emergency()),
        **case_file("control/window_drop.json", [domain + "window_temperature_drop.py"],
                    _window()),
    }
