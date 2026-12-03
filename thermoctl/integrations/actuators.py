"""Switching adapters with a database-backed dry-run bolt."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Protocol

from sqlalchemy.orm import Session

from thermoctl.db.background import on_service_loop
from thermoctl.db.models.operations import Setting
from thermoctl.integrations.meross import MerossError
from thermoctl.integrations.meross_mqtt import MerossCommandTransport, toggle_payload
from thermoctl.services import cluster


@dataclass(frozen=True)
class SwitchResult:
    executed: bool
    description: str
    errors: str | None = None
    # Only ever set by `MerossSwitch.switching()` below. Whether this failure came
    # from the MQTT broker refusing the connection itself, as opposed to a device
    # that simply did not answer afterwards -- only the former means the cached
    # sign-in is actually the problem. `services/publishing.py` invalidates the
    # cached session only when this is set; see `MerossSwitch.switching()`'s
    # docstring for why the two are reliably distinguishable at all.
    session_fault: bool = False


class Actuator(Protocol):
    def description(self) -> str: ...

    async def switching(self, on: bool) -> SwitchResult: ...


class MqttPublisher(Protocol):
    async def publishing(
        self, topic: str, payload: str, *, switches: bool, retained: bool = False
    ) -> bool: ...


# The namespace a socket switches under. Confirmed by the reply of a real device: its
# `digest` reports its channel state as `togglex`.
TOGGLE_NAMESPACE = "Appliance.Control.ToggleX"


def control_armed_at_startup(session: Session) -> bool:
    """Reads only `setting.control_armed` -- the question the frozen, once-per-process
    bolt in `app.py`'s lifespan is actually supposed to answer: *was the plant armed
    when this process started?*

    Deliberately not `switching_allowed` below, and not a thinner version of it either.
    `switching_allowed` also asks whether this process currently *leads* the
    Aktiv-Bereitschafts-Verbund (`services/cluster.py::is_leader`) -- a question the
    lifespan cannot answer yet at the point it calls this, because it runs before the
    shadow loop has started, and only that loop claims and renews leadership
    (`shadow_loop::_shadow_loop`, `cluster.try_become_leader`). Freezing `switching_allowed`'s
    answer at that moment would freeze `is_leader` at `False` for the rest of the
    process -- exactly the bug this function exists to avoid: on any clustered
    installation (i.e. any real one; see `services/cluster.py`'s module docstring on
    the migration seeding the claim row) the frozen bolt would never open again, no
    matter which instance actually leads later, because it is read only this once.

    Splitting the two questions apart does not loosen anything: nothing that reads
    this frozen bolt (`MqttClient`'s own copy, `MerossSwitch.__init__`'s
    `frozen_switching_allowed`) is the last word on whether a command actually goes
    out. Two things still stand in the way of a standby instance switching anything,
    both checked at runtime, independently of this bolt:

    1. `shadow_loop::_shadow_loop` claims leadership once per pass, before doing anything
       else, and skips the *entire* rest of the pass -- sensor advance, shadow
       decisions, publication -- on the instance that does not currently hold it.
       A standby's cycle never reaches an actuator at all.
    2. Every actuator that does run (`Zigbee2MqttValve.switching`,
       `Zigbee2MqttThermostat.switching`, `MerossSwitch.switching`) calls
       `switching_allowed(session)` immediately before it would otherwise send --
       and that function, unlike this one, checks `cluster.is_leader` fresh, on
       every call, against the database's own clock. A leadership change mid-cycle
       (the loop-level gate above cannot see that; see `switching_allowed`'s own
       docstring) still gets caught here.

    So a standby instance switches nothing regardless of what this function -- or the
    frozen bolt it feeds -- returns; this function only ever widens *whose* startup
    intent a correctly-armed, currently-leading process gets to see reflected in its
    frozen bolt, immediately instead of never.
    """
    setting = session.get(Setting, 1)
    return setting is not None and setting.control_armed


def switching_allowed(session: Session) -> bool:
    """Reads setting.control_armed -- and, the cluster's third bolt, whether this
    process currently holds the active claim (`services/cluster.py`). The only
    place that decides this; every switching adapter below (Zigbee2MQTT and
    Meross alike) calls this one function, so the leadership check reaches
    both without either needing its own copy.

    In an Aktiv-Bereitschafts-Verbund, the shadow loop already skips the whole
    control cycle -- and therefore every call into this module -- on the
    instance that is not currently leading (`services/shadow_loop.py::_shadow_loop`). The check
    here is deliberately redundant with that: a bug in the loop's own gating
    must not be the only thing standing between a standby instance and a real
    relay. It also protects against the one case the loop-level gate cannot see
    on its own: an instance that *was* leading when this cycle started but
    lost the claim to a stale timeout partway through a long cycle -- the next
    actuator this cycle reaches must still refuse to switch.
    """
    setting = session.get(Setting, 1)
    if setting is None or not setting.control_armed:
        return False
    return cluster.is_leader(session, holder=cluster.instance_id())


class Zigbee2MqttValve:
    def __init__(
        self, session: Session, client: MqttPublisher, base: str, device_name: str
    ) -> None:
        self._session = session
        self._client = client
        self._topic = f"{base.rstrip('/')}/{device_name}/set"
        self._device_name = device_name

    def description(self) -> str:
        return f"Zigbee2MQTT-Ventil {self._device_name}"

    async def switching(self, on: bool) -> SwitchResult:
        payload = json.dumps({"state": "ON" if on else "OFF"})
        message = f"{self._topic} mit Nutzlast {payload}"
        if not switching_allowed(self._session):
            return SwitchResult(False, f"Trockenlauf, hätte gesendet: {message}")

        try:
            self._session.commit()
            executed = await on_service_loop(
                self._client.publishing,
                self._topic, payload, switches=True
            )
        except Exception as exc:
            return SwitchResult(False, message, str(exc))
        if not executed:
            return SwitchResult(
                False, message, "MQTT-Client hat die Veröffentlichung abgewiesen"
            )
        return SwitchResult(True, f"Gesendet: {message}")


# The WT-A03E and similar Zigbee2MQTT thermostatic radiator valves accept
# `occupied_heating_setpoint` in this range and this step size only. Anything else
# is rejected by the device -- rejecting it here as well means the caller sees the
# reason immediately instead of a silently ignored command or a device-side error
# that never reaches this service.
THERMOSTAT_MIN_SETPOINT_C = Decimal("5")
THERMOSTAT_MAX_SETPOINT_C = Decimal("30")
_THERMOSTAT_SETPOINT_STEP_C = Decimal("0.5")


def _quantized_setpoint(value: Decimal) -> Decimal:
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
        "occupied_heating_setpoint": float(_quantized_setpoint(setpoint_c))
    }
    if has_system_mode:
        # Only where the device knows it. Zigbee2MQTT rejects a payload with an
        # unknown key, and it rejects it silently -- the command would simply not
        # arrive, and the valve would stay wherever it was.
        command["system_mode"] = "heat"
    return command


class Zigbee2MqttThermostat:
    """Drives a Zigbee2MQTT thermostatic radiator valve (e.g. WT-A03E).

    Unlike `Zigbee2MqttValve`, this device has no `state` topic to switch -- it has
    no on/off output at all. It is driven through `occupied_heating_setpoint`
    (5-30 degrees C in 0.5 degree steps) and, where the device has one, `system_mode`
    (`heat` / `off`). `switching(True)` arms heating at the given setpoint;
    `switching(False)` turns the valve off. Both move the actual valve, so both go
    through the same dry-run bolt as `Zigbee2MqttValve` -- `switches=True` here too.

    **`system_mode` is optional, and that is not a detail.** A Bosch BTH-RA has none;
    sending it anyway would put a key in the payload that Zigbee2MQTT rejects, and the
    command would be lost -- silently, because a rejected payload is not an error here.
    Such a valve is switched off the way it is switched off by hand: by setting its
    setpoint to the lowest value it accepts. That is a real difference in behaviour --
    off through `system_mode` closes the valve, a minimum setpoint leaves it regulating
    towards 5 degrees -- so the caller says which it is, and the description names it.

    The setpoint is passed in at construction, not hardcoded and not looked up by
    this adapter itself: a thermostat adapter without a setpoint would have nothing
    to arm heating at, and where that value comes from (a zone's current setpoint)
    is the caller's business, not this adapter's.
    """

    def __init__(
        self,
        session: Session,
        client: MqttPublisher,
        base: str,
        device_name: str,
        setpoint_c: Decimal,
        *,
        has_system_mode: bool = True,
    ) -> None:
        self._session = session
        self._client = client
        self._topic = f"{base.rstrip('/')}/{device_name}/set"
        self._device_name = device_name
        self._setpoint_c = setpoint_c
        self._has_system_mode = has_system_mode

    def description(self) -> str:
        return f"Zigbee2MQTT-Thermostat {self._device_name}"

    async def switching(self, on: bool) -> SwitchResult:
        if on and not (
            THERMOSTAT_MIN_SETPOINT_C <= self._setpoint_c <= THERMOSTAT_MAX_SETPOINT_C
        ):
            return SwitchResult(
                False,
                (
                    f"Sollwert {self._setpoint_c} liegt außerhalb des am Geraet "
                    f"zulässigen Bereichs {THERMOSTAT_MIN_SETPOINT_C}-"
                    f"{THERMOSTAT_MAX_SETPOINT_C} Grad C"
                ),
            )
        payload = json.dumps(
            thermostat_payload(on, self._setpoint_c, has_system_mode=self._has_system_mode)
        )
        message = f"{self._topic} mit Nutzlast {payload}"
        if not switching_allowed(self._session):
            return SwitchResult(False, f"Trockenlauf, hätte gesendet: {message}")

        try:
            self._session.commit()
            executed = await on_service_loop(
                self._client.publishing,
                self._topic, payload, switches=True
            )
        except Exception as exc:
            return SwitchResult(False, message, str(exc))
        if not executed:
            return SwitchResult(
                False, message, "MQTT-Client hat die Veröffentlichung abgewiesen"
            )
        return SwitchResult(True, f"Gesendet: {message}")


def handover_payload(setpoint_c: Decimal) -> dict[str, object]:
    """The exact payload `send_emergency_handover` below sends.

    Exposed separately, like `thermostat_payload` above, so a caller that only
    wants to *log* what a handover would send writes down the same JSON the
    adapter actually builds.
    """
    return {
        "operating_mode": "manual",
        "occupied_heating_setpoint": float(_quantized_setpoint(setpoint_c)),
    }


async def send_emergency_handover(
    session: Session, client: MqttPublisher, base: str, device_name: str, setpoint_c: Decimal
) -> SwitchResult:
    """Notbetrieb-Übergabe (plan 0.11.0 Auftrag 7b, item 2): `operating_mode:
    "manual"` together with the Notsollwert, confirmed against a Bosch BTH-RA
    in `lokal/plaene/0.11.0-geraetevertrag.md` (b). The caller
    (`services/publishing.py`) is responsible for calling this **at most
    once** per armed episode per assignment -- this function itself has no
    memory of whether it was already called, it only sends.

    Same two bolts (`switching_allowed`, the step/range check) as
    `Zigbee2MqttThermostat.switching()`: a handover moves a real valve, so
    nothing here is allowed a looser gate than the regular setpoint path has.
    """
    if not (THERMOSTAT_MIN_SETPOINT_C <= setpoint_c <= THERMOSTAT_MAX_SETPOINT_C):
        return SwitchResult(
            False,
            (
                f"Notsollwert {setpoint_c} liegt außerhalb des am Gerät zulässigen "
                f"Bereichs {THERMOSTAT_MIN_SETPOINT_C}-{THERMOSTAT_MAX_SETPOINT_C} Grad C"
            ),
        )
    payload = json.dumps(handover_payload(setpoint_c))
    topic = f"{base.rstrip('/')}/{device_name}/set"
    message = f"{topic} mit Nutzlast {payload}"
    if not switching_allowed(session):
        return SwitchResult(False, f"Trockenlauf, hätte gesendet: {message}")

    try:
        session.commit()
        executed = await on_service_loop(client.publishing, topic, payload, switches=True)
    except Exception as exc:
        return SwitchResult(False, message, str(exc))
    if not executed:
        return SwitchResult(
            False, message, "MQTT-Client hat die Veröffentlichung abgewiesen"
        )
    return SwitchResult(True, f"Gesendet: {message}")


def restore_payload(operating_mode: str) -> dict[str, object]:
    """The exact payload `send_emergency_restore` below sends -- `operating_mode`
    only, no setpoint: the regular setpoint path resumes on its own the
    moment the zone is `normal` again (`services/publishing.py::cycle`), this
    only restores the one flag the Übergabe touched.
    """
    return {"operating_mode": operating_mode}


async def send_emergency_restore(
    session: Session, client: MqttPublisher, base: str, device_name: str, operating_mode: str
) -> SwitchResult:
    """Rückkehr-Gegenstück zu `send_emergency_handover` (Projektinhaber-
    Entscheidung, nach Auftrag 7b): writes back the `operating_mode` value the
    device itself reported just before the Übergabe -- "exakt der Zustand wie
    davor", never an invented one. The caller is responsible for calling this
    **at most once** per Rückkehr per assignment, and only with a value it
    actually captured beforehand; this function does not validate that the
    value is one the device declared (unlike the handover's setpoint range
    check, `operating_mode` is a device-reported string, not a number this
    module could sensibly range-check).

    Same dry-run bolt as every other command that moves a valve.
    """
    payload = json.dumps(restore_payload(operating_mode))
    topic = f"{base.rstrip('/')}/{device_name}/set"
    message = f"{topic} mit Nutzlast {payload}"
    if not switching_allowed(session):
        return SwitchResult(False, f"Trockenlauf, hätte gesendet: {message}")

    try:
        session.commit()
        executed = await on_service_loop(client.publishing, topic, payload, switches=True)
    except Exception as exc:
        return SwitchResult(False, message, str(exc))
    if not executed:
        return SwitchResult(
            False, message, "MQTT-Client hat die Veröffentlichung abgewiesen"
        )
    return SwitchResult(True, f"Gesendet: {message}")


class MerossSwitch:
    """Switches a Meross socket that serves as a valve in the plant.

    The command goes over MQTT, not over HTTP. The earlier version posted to
    `/v1/Device/devControl` and called its own payload an educated guess -- the guess
    was wrong twice over: the path does not exist (the cloud answers 404), and the
    envelope of the calls that *do* exist is signed. `integrations/meross_mqtt.py`
    carries the path that was checked against a real account.

    Checked there against real hardware: a `GET`, and since then also a `SET
    Appliance.Control.ToggleX` against four sockets (all standing at `onoff=0`, set to
    `onoff=0` -- chosen deliberately so nothing about the plant could move). All four
    answered `SETACK` on the payload `toggle_payload` below builds, and the socket's
    `lmTime` had advanced on a subsequent read. Payload shape, signature and
    confirmation are therefore measured, not assumed.

    **`executed=True` means the device confirmed the command with a matching
    `SETACK` -- nothing more.** It is not a second read of the device's state after
    the fact; a socket that accepted the command but, for whatever reason, did not
    actually move its relay would still be reported as `executed=True` here. That is
    judged acceptable for this adapter (a `SETACK` is what the manufacturer's own
    apps treat as success too), but it is the honest boundary of the claim: this
    checks that the socket *accepted* the command, not that the room got warmer.
    Verifying that would take a `GET` after the fact -- deliberately not built here,
    that is a separate feature, not this fix.

    **What "accepted" is checked against.** `MerossCommandTransport.send()` (see
    `meross_mqtt.py`) already discards any reply that does not carry a `messageId`
    matching this command, a `sign` matching `md5(messageId + key + timestamp)`, and
    a `namespace` matching the one that was asked -- a reply failing any of those is
    treated as no answer at all, not as this command's answer. What is left to check
    here is the method (`SETACK`) and, where the payload actually names one, the
    confirmed channel and state. The protocol carries no device identifier in the
    reply to compare against `device_uuid` -- each command opens its own connection
    and answer topic (a fresh, single-use nonce derived per call, see
    `MerossConnection.build`), so the reply channel is already scoped to this one
    command; there is nothing further to check that address against without a
    device-side `GET`.

    **Two bolts, like `MqttClient`.** `frozen_switching_allowed` is read once, at
    process start, and handed in here unchanged for the adapter's whole lifetime --
    the counterpart of the flag `MqttClient.__init__` freezes for the Zigbee2MQTT
    path (see its docstring for why one caller relying on the runtime check alone
    was judged too thin a margin for something that moves a real heater). This path
    has no `MqttClient` to enforce that frozen bolt on its behalf -- the Meross
    command goes out through `MerossCommandTransport.send()`, not through
    `client.publishing()` -- so this adapter carries its own copy of the same
    check instead of relying on `switching_allowed(session)` (the *runtime* bolt)
    alone. Both must agree before anything reaches the transport.
    """

    def __init__(
        self,
        session: Session,
        transport: MerossCommandTransport | None,
        device_uuid: str,
        *,
        channel: int = 0,
        frozen_switching_allowed: bool = False,
        session_unavailable_reason: str | None = None,
    ) -> None:
        self._session = session
        self._transport = transport
        self._device_uuid = device_uuid
        self._channel = channel
        self._frozen_switching_allowed = frozen_switching_allowed
        # The cloud's own reason the last sign-in was rejected
        # (`services/meross_session.py::MerossSessionCache.last_rejection`), passed
        # through so the operator sees more than "no valid session" without going
        # looking in the container log for it (principle 5). `None` when no
        # rejection is on record yet, or `transport` is not `None` in the first
        # place and this reason will never be read.
        self._session_unavailable_reason = session_unavailable_reason

    def description(self) -> str:
        return f"Meross-Schalter {self._device_uuid}"

    async def switching(self, on: bool) -> SwitchResult:
        command = "ON" if on else "OFF"
        payload = toggle_payload(self._channel, on)
        message = (
            f"{TOGGLE_NAMESPACE} an {self._device_uuid}, "
            f"Kanal {self._channel}, Zustand {command}"
        )
        if not self._frozen_switching_allowed or not switching_allowed(self._session):
            return SwitchResult(False, f"Trockenlauf, hätte gesendet: {message}")

        # No signed-in session to switch through -- the periodic sign-in
        # (`services/meross_session.py`) either has not run yet or was rejected by
        # the cloud. Reported the same way any other failed attempt is: `executed`
        # stays `False`, the reason names it, and nothing here retries or blocks --
        # the caller moves on to the next device.
        if self._transport is None:
            reason = "Keine gültige Meross-Sitzung vorhanden"
            if self._session_unavailable_reason is not None:
                reason = f"{reason} ({self._session_unavailable_reason})"
            return SwitchResult(False, message, reason)

        try:
            self._session.commit()
            answer = await on_service_loop(
                self._transport.send,
                self._device_uuid, TOGGLE_NAMESPACE, "SET", payload
            )
        except MerossError as exc:
            # By the time `AiomqttCommandTransport.send()` can raise a `MerossError`,
            # the MQTT `CONNECT`/`CONNACK` handshake has already succeeded -- the
            # broker already accepted this session's credentials (see its
            # docstring: every `MerossError` it raises, a device answer timeout or
            # the connection ending before one arrived, happens strictly after that
            # point). So this is a device or network problem, not a bad session --
            # `session_fault` stays unset, and `services/publishing.py` must not
            # treat it as a reason to sign in again.
            return SwitchResult(False, message, str(exc))
        except Exception as exc:
            # Anything else -- most commonly one of aiomqtt's own exceptions on a
            # refused `CONNACK` -- happened while establishing the connection
            # itself, exactly what a stale or revoked session produces. Flagged so
            # `services/publishing.py` invalidates the cached session for this case
            # and only this case.
            return SwitchResult(False, message, str(exc), session_fault=True)

        # The socket confirms with `SETACK`. Anything else is not a confirmation, and
        # treating it as one would report a heater as switched that never was.
        # `_transport.send()` already rejected an answer with the wrong signature or
        # the wrong namespace before returning at all (see meross_mqtt.py) -- what is
        # left to check here is specific to this command: the method, and, where the
        # payload actually carries it, the state it confirms.
        header = answer.get("header")
        method = header.get("method") if isinstance(header, Mapping) else None
        if method != "SETACK":
            return SwitchResult(
                False, message, f"Geraet bestätigte nicht, sondern antwortete {method!r}"
            )

        # A real socket answered with an empty payload in the one round trip this was
        # measured against (see the module docstring) -- so a `SETACK` without a
        # `togglex` confirmation is not itself suspicious. Where the payload *does*
        # carry one, though, it has to name the channel and state that were actually
        # sent; naming a different one is a mismatched command, not a confirmation of
        # this one, and must not be counted as success. This does not confirm the
        # relay physically moved -- only a state query would, and that is
        # deliberately not built here (see this class's docstring).
        answer_payload = answer.get("payload")
        if isinstance(answer_payload, Mapping):
            togglex = answer_payload.get("togglex")
            if isinstance(togglex, Mapping):
                confirmed_channel = togglex.get("channel")
                confirmed_onoff = togglex.get("onoff")
                expected_onoff = 1 if on else 0
                if confirmed_channel != self._channel or confirmed_onoff != expected_onoff:
                    return SwitchResult(
                        False,
                        message,
                        (
                            "Geraet bestätigte einen anderen Zustand: Kanal "
                            f"{confirmed_channel!r}, Zustand {confirmed_onoff!r}"
                        ),
                    )
        return SwitchResult(True, f"Gesendet: {message}")
