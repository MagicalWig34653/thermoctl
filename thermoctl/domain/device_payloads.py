"""Payloads the device adapters send, as pure functions (Entflechten L3, B8).

Moved here from `integrations/actuators.py` and `integrations/meross_mqtt.py` without
change, so the domain (`domain/data_flow.py`) can show the exact wire format without
importing the integrations, which pull in the MQTT client and the Meross session. The
adapters themselves import from here, so there is still only one copy of each payload.
"""

from decimal import ROUND_HALF_UP, Decimal

# The WT-A03E and similar Zigbee2MQTT thermostatic radiator valves accept
# `occupied_heating_setpoint` in this range and this step size only. Anything else
# is rejected by the device -- rejecting it in the adapter as well
# (`integrations/actuators.py`) means the caller sees the
# reason immediately instead of a silently ignored command or a device-side error
# that never reaches this service.
THERMOSTAT_MIN_SETPOINT_C = Decimal("5")
THERMOSTAT_MAX_SETPOINT_C = Decimal("30")
_THERMOSTAT_SETPOINT_STEP_C = Decimal("0.5")


def quantized_setpoint(value: Decimal) -> Decimal:
    """Rounds to the nearest step the device actually accepts."""
    steps = (value / _THERMOSTAT_SETPOINT_STEP_C).to_integral_value(rounding=ROUND_HALF_UP)
    return steps * _THERMOSTAT_SETPOINT_STEP_C


def thermostat_payload(
    on: bool, setpoint_c: Decimal, *, has_system_mode: bool
) -> dict[str, object]:
    """The exact payload `Zigbee2MqttThermostat.switching()` sends for this state.

    Exposed as its own function so a caller that only wants to *log* what a decision
    would send -- `services/publishing.py`'s command log entry -- writes down the same
    JSON the adapter actually builds, not a separately maintained approximation that
    could drift from it. `setpoint_c` is not quantised or range-checked here; the
    adapter does that itself before calling this for the `on` case.
    """
    if not on:
        return (
            {"system_mode": "off"}
            if has_system_mode
            # No `system_mode`: the lowest setpoint the device accepts is the only
            # way to tell it to stop heating. Deliberately the same bound the range
            # check in `switching()` uses, so "off" cannot mean a value the device
            # would refuse.
            else {"occupied_heating_setpoint": float(THERMOSTAT_MIN_SETPOINT_C)}
        )
    command: dict[str, object] = {
        "occupied_heating_setpoint": float(quantized_setpoint(setpoint_c))
    }
    if has_system_mode:
        # Only where the device knows it. Zigbee2MQTT rejects a payload with an
        # unknown key, and it rejects it silently -- the command would simply not
        # arrive, and the valve would stay wherever it was.
        command["system_mode"] = "heat"
    return command


def toggle_payload(channel: int, on: bool) -> dict[str, object]:
    """The `Appliance.Control.ToggleX` payload a Meross socket is switched with."""
    return {"togglex": {"channel": channel, "onoff": 1 if on else 0}}
