"""Zuordnungskarte: Verbinden und Loesen von Anschluessen -- für /ui-api."""
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl.db.models.device import ControllerChannel, Device, ZoneDevice
from thermoctl.db.models.lookup import DeviceRole
from thermoctl.db.models.zone import Zone
from thermoctl.domain.authz import hidden_device_ids, visible_zones
from thermoctl.domain.device_assignment import (
    TEMPERATURE_SOURCE,
    ActuatorInAnotherZone,
    AssignmentAlreadyExists,
    CapabilityMissing,
    actuator_elsewhere_notice,
    add_temperature_source,
    assign_device,
    detach_device,
    remove_temperature_source,
    set_thermostat_mode,
)
from thermoctl.domain.mapping_map import (
    CHANNEL_BY_SLOT,
    DISPLAY_KIND_BY_ZONE_SLOT,
    DISPLAY_SLOT,
    DISPLAY_SOURCE_KIND,
    VALVE_SLOTS,
    Connection,
    MappingMap,
    Port,
    build_mapping_map,
    can_connect,
    display_zone_candidates,
    lines_for_mode,
    mode_for_lines,
    role_for_slot,
)
from thermoctl.domain.principal import Principal
from thermoctl.domain.thermostat_mode import MODE_LABELS, MODE_READING_ONLY, MODE_SELF_REGULATING
from thermoctl.domain.wall_controller_channels import (
    ControllerChannelError,
    configure_channel,
    remove_channel,
)
from thermoctl.web.shared.controllers import require_readable_device


def display_title(source: str, device_name: str, display_label: str | None) -> str:
    """Eine Anzeigelinie, gleich in Erfolgsmeldung und Verbindungszeile.

    `source` ist „Gerät: Ausgang“ bzw. „Raum: Ausgang“ mit dem Wort, das der Ausgang in Liste
    und Karte trägt; `display_label` die Beschriftung des Eingangs („Anzeige: Temperatur“).
    """
    return f"{source} → {device_name} ({display_label})"


def connection_title(c: Connection) -> str:
    """Lesbarer Name einer Verbindung in Richtung des Datenflusses (Ausgang → Eingang)."""
    if c.slot == DISPLAY_SLOT:
        return display_title(c.text, c.device_name, c.in_label)
    if c.from_zone:
        return f"{c.text} → {c.device_name}"
    return f"{c.device_name} → {c.text}"


# Eine Anzeige schläft meist (Batteriegerät): Der Wert kommt an, sobald sie sich das nächste Mal
# meldet (`services/publishing.py::send_display_values_on_report`).
DISPLAY_CONNECTED_NOTE = (
    " thermoctl schickt den Wert bei jeder Änderung; ein Batteriegerät bekommt ihn, sobald es "
    "sich das nächste Mal meldet."
)
DISPLAY_DETACHED_NOTE = " Die Anzeige am Gerät behält den zuletzt geschickten Wert."


# Nach dem Lösen eines Aktors: thermoctl schickt dem Gerät keinen Ausschaltbefehl (`detach_device`
# löscht nur die Zuordnung, die Regelkette kennt das Gerät danach nicht mehr).
ACTUATOR_DETACHED_NOTE = (
    " Das Gerät wird nicht mehr von thermoctl geschaltet und behält seinen letzten Zustand."
)


# Zurückgestuft auf „nur Raumtemperatur": Der Sollwert am Gerät bleibt, wie er zuletzt geschrieben
# wurde (`domain/thermostat_mode.py`: `reading_only` fasst ihn nie an).
DOWNGRADE_NOTE = (
    " Der Sollwert am Gerät bleibt, wie er zuletzt geschrieben wurde; thermoctl fasst ihn in "
    "'Nur Raumtemperatur melden' nicht mehr an (kein Zeitplan, kein Frostschutz bei offenem "
    "Fenster)."
)


@dataclass(frozen=True)
class MapOutcome:
    """Ergebnis von Verbinden/Lösen, unabhängig vom Adapter.

    `code` ist der maschinenlesbare Grund, `reason` der deutsche Satz; `mode` die
    Betriebsart, die dabei gespeichert wurde (nur bei Ventillinien). Die HTML-Karte und
    `/ui-api` übersetzen dasselbe Ergebnis in ihre jeweilige Antwortform.
    """

    ok: bool
    status: int = 200
    reason: str | None = None
    code: str | None = None
    mode: str | None = None
    message: str | None = None


def no_outcome(reason: str, code: str, status: int = 422) -> MapOutcome:
    return MapOutcome(ok=False, status=status, reason=reason, code=code)


def device_lines(graph: MappingMap, zone_id: int, device_id: int) -> set[str]:
    """Die Ventil-Linien (Heizbefehl, Sollwert, Raumtemperatur) dieses Geräts in der Zone."""
    return {
        c.slot
        for c in graph.connections
        if c.zone_id == zone_id and c.device_id == device_id and c.slot in VALVE_SLOTS
    }


STALE_NOTICE = "Die Zuordnung wurde inzwischen geändert, bitte die Seite neu laden."


def fresh_lines(graph: MappingMap, assignment: ZoneDevice) -> set[str]:
    """Die Linien, die die gespeicherte Betriebsart dieser Zeile jetzt hat, gezählt wie im Graphen.

    Eine Zeile ohne gezeichnete Linie (Altbestand) zählt dort als `actuator`.
    """
    ports = [p for p in graph.ports() if p.device_id == assignment.device_id]
    lines = lines_for_mode(
        assignment.thermostat_mode,
        has_setpoint_port=any(p.valve_channel == "setpoint" for p in ports),
        has_actual_port=any(p.valve_channel == "actual" for p in ports),
    )
    return set(lines) or {"actuator"}


def editable_graph(
    session: Session, principal: Principal
) -> tuple[MappingMap, dict[int, Zone]]:
    zones = visible_zones(session, principal, "device.manage")
    plant_wide = ("device.manage", None) in principal.grants
    graph = build_mapping_map(
        session, zones, {zone.id for zone in zones}, free_lines=plant_wide, free_editable=plant_wide
    )
    return graph, {zone.id: zone for zone in zones}


def connect_ports(
    session: Session, principal: Principal, from_id: str, to_id: str
) -> MapOutcome:
    """Verbindet zwei Anschlüsse, sofern eine davon ein Zonen-Anschluss ist.

    `from_id` und `to_id` dürfen in beliebiger Reihenfolge stehen (Ziehen geht von jedem Ende
    aus); `can_connect` legt die Richtung fest. Zwei Prüfungen hintereinander, beide aus der
    Domäne: erst `can_connect`, dann die Speicherfunktion mit ihrer eigenen Fähigkeitsprüfung.
    Verbindungen zwischen zwei Geräten gibt es im Datenmodell nicht; solche lehnt der Endpunkt ab,
    statt still etwas anderes zu speichern.
    """
    graph, zones = editable_graph(session, principal)
    # Ein verborgenes Gerät ist hier so unbekannt wie in der Karte und in ihrer Vorprüfung.
    hidden = hidden_device_ids(session, principal)
    ports = {p.id: p for p in graph.ports() if p.device_id not in hidden}
    first = ports.get(from_id)
    second = ports.get(to_id)
    if first is None or second is None:
        return no_outcome("Anschluss nicht gefunden.", "not_found", 404)
    display = can_connect(first, second, graph.connections)
    out, inp = display.output, display.input
    if display.ok and out is not None and inp is not None and inp.display:
        return _connect_display(session, principal, zones, out, inp, ports)
    zone_port = next((p for p in (first, second) if p.node_kind == "zone"), None)
    if zone_port is None:
        # Erst die Regeln: Unsinn wird als Unsinn begründet, nicht als „nicht gespeichert".
        verdict = can_connect(first, second, graph.connections)
        return no_outcome(
            verdict.reason or "Verbindungen zwischen Geräten werden nicht gespeichert.",
            "connection_rejected",
        )
    if zone_port.zone_id not in zones or zone_port.slot is None:  # pragma: no cover
        # Der Graph ist aus genau diesen Zonen gebaut und jeder Zonenanschluss trägt eine
        # Stelle; nur ein Fehler im Graphaufbau könnte hierher führen.
        return no_outcome("Anschluss nicht gefunden.", "not_found", 404)
    verdict = can_connect(first, second, graph.connections)
    if not verdict.ok or verdict.output is None or verdict.input is None:
        return no_outcome(
            verdict.reason or "Diese Verbindung ist nicht möglich.", "connection_rejected"
        )
    device_port = verdict.input if verdict.output is zone_port else verdict.output
    zone = zones[zone_port.zone_id]
    applied_mode: str | None = None
    device = session.get(Device, device_port.device_id)
    if device is None:  # pragma: no cover - der Anschluss stammt aus derselben Sitzung
        return no_outcome("Gerät nicht gefunden.", "not_found", 404)
    try:
        if zone_port.slot == TEMPERATURE_SOURCE:
            add_temperature_source(session, zone, device, actor_id=principal.user_id)
        else:
            role = session.scalar(
                select(DeviceRole).where(DeviceRole.code == role_for_slot(zone_port.slot))
            )
            if role is None:  # pragma: no cover - die Rollen legt die Migration an
                return no_outcome("Diese Rolle gibt es in der Anlage nicht.", "role_missing")
            if zone_port.slot not in CHANNEL_BY_SLOT:
                assign_device(session, zone, device, role, actor_id=principal.user_id)
            else:
                # Sollwert oder Raumtemperatur: Das Ventil ist vielleicht schon Aktor dieser Zone
                # (über die andere Linie); die Betriebsart folgt aus der Menge der Linien.
                assignment = session.scalar(
                    select(ZoneDevice).where(
                        ZoneDevice.zone_id == zone.id,
                        ZoneDevice.device_id == device.id,
                        ZoneDevice.device_role_id == role.id,
                    )
                )
                if assignment is None:
                    assignment = assign_device(
                        session, zone, device, role, actor_id=principal.user_id
                    )
                else:
                    # Die Linienmenge des Graphen stammt vom Anfang der Anfrage. Eine gleichzeitige
                    # Anfrage kann die Betriebsart seither geändert haben; sie wäre sonst still
                    # überschrieben. Zeile gesperrt neu lesen und gegen den Graphen halten.
                    session.refresh(assignment, with_for_update=True)
                    if fresh_lines(graph, assignment) != device_lines(graph, zone.id, device.id):
                        return no_outcome(STALE_NOTICE, "stale", 409)
                lines = device_lines(graph, zone.id, device.id) | {zone_port.slot}
                has_actual = device_port.requires_actual or zone_port.slot == "room_temperature"
                mode = mode_for_lines(lines, has_actual_port=has_actual)
                if mode is None:  # pragma: no cover - `can_connect` prüfte dieselbe Menge schon
                    return no_outcome(
                        "Diese Linien ergeben keine Betriebsart des Ventils.", "no_valve_mode"
                    )
                set_thermostat_mode(session, zone, assignment, mode, actor_id=principal.user_id)
                applied_mode = mode
    except AssignmentAlreadyExists:
        # `can_connect` kennt jede Doppelzuordnung, die beim Aufbau der Karte schon stand; hier
        # landet, wer gleichzeitig mit einer anderen Anfrage dieselbe Zeile anlegt (-> 409).
        return no_outcome(
            "Dieses Gerät ist der Zone in dieser Rolle bereits zugeordnet.", "already_assigned", 409
        )
    except ActuatorInAnotherZone as exc:
        # Maßgeblich ist die Domäne; `can_connect` zeigt dieselbe Regel nur vorab. Hier landet, wer
        # gleichzeitig mit einer anderen Zuordnung dasselbe Gerät belegt. Wie in der Karte: Namen
        # von Zonen, die der Betrachter nicht sehen darf, bleiben verborgen.
        visible = set(zones)
        where = [
            f"von Zone '{name}'" if zone_id in visible else "einer anderen Zone"
            for zone_id, name in exc.zones
        ]
        return no_outcome(
            actuator_elsewhere_notice(device.display_name, where), "actuator_in_other_zone"
        )
    except CapabilityMissing as exc:  # pragma: no cover - `can_connect` prüft dieselbe Fähigkeit
        return no_outcome(exc.notice, "capability_missing")
    return MapOutcome(ok=True, mode=applied_mode)


def _connect_display(
    session: Session, principal: Principal, zones: dict[int, Zone], out: Port, inp: Port,
    ports: dict[str, Port],
) -> MapOutcome:
    """Eine Quelle an eine Anzeige: gespeichert als Bediengeräte-Kanal, nie als Aktor.

    Die Anzeige wird dafür Bediengerät einer Zone, die der Betrachter verwalten darf
    (`display_zone_candidates`, beim Zonen-Ausgang dessen Zone). `configure_channel` prüft
    danach selbst noch einmal, dass das Gerät nirgends Aktor ist (`may_be_written`).
    """
    device = session.get(Device, inp.device_id)
    # Der Anschluss stammt aus derselben Sitzung.
    if device is None or inp.property_name is None:  # pragma: no cover
        return no_outcome("Gerät nicht gefunden.", "not_found", 404)
    # Auch ein Kanal, den der Betrachter nicht sieht (Zone ohne Recht, fester Wert), bleibt
    # unangetastet: `configure_channel` würde ihn sonst still überschreiben.
    if session.scalar(
        select(ControllerChannel.id).where(
            ControllerChannel.device_id == device.id,
            ControllerChannel.property_name == inp.property_name,
        )
    ) is not None:
        return no_outcome(
            f"„{device.display_name}“ zeigt über „{inp.label}“ schon einen Wert an. Lösen "
            "Sie die vorhandene Verbindung zuerst; ist sie hier nicht zu sehen, gehört sie zu "
            "einem Raum, den Sie nicht ändern dürfen.",
            "connection_rejected",
        )
    if out.node_kind == "zone":
        # Der Graph ist aus genau diesen Zonen gebaut.
        if out.zone_id not in zones or out.slot is None:  # pragma: no cover
            return no_outcome("Anschluss nicht gefunden.", "not_found", 404)
        zone: Zone | None = zones[out.zone_id]
        kind, zone_id, source_id = DISPLAY_KIND_BY_ZONE_SLOT[out.slot], out.zone_id, None
    else:
        if out.device_id is None:  # pragma: no cover - ein Geräte-Ausgang trägt sein Gerät
            return no_outcome("Gerät nicht gefunden.", "not_found", 404)
        source_name = out.node_name
        candidates = [z for z in display_zone_candidates(session, device.id) if z in zones]
        if not candidates:
            # Die Anzeige hängt in keinem Raum, den der Betrachter ändern darf: dorthin, wo
            # der Fühler misst (dieselbe Rechteprüfung wie jede Zuordnung).
            candidates = [z for z in display_zone_candidates(session, out.device_id) if z in zones]
        # Anlagenweites Verwalten braucht keinen Raum: Die Linie hängt dann an keinem, und
        # gesehen und gelöst wird sie mit demselben anlagenweiten Recht (Hotfix 3, Karte 4214B981:
        # verbinden, egal ob die Geräte einem Raum zugeordnet sind).
        if not candidates and ("device.manage", None) not in principal.grants:
            # Ein Raumverwalter: Hier ist das Recht wirklich die Grenze.
            own = ports.get(f"dev-{device.id}-temperature")
            own_label = own.label if own is not None else "Temperatur"
            return no_outcome(
                f"„{device.display_name}“ und „{source_name}“ hängen beide in keinem Raum, den "
                f"Sie ändern dürfen. Verbinden Sie zuerst „{device.display_name}“ ({own_label}) "
                "mit der „Messquelle“ eines Ihrer Räume oder wählen Sie statt des Fühlers die "
                "„Raumtemperatur“ eines Ihrer Räume als Quelle.",
                "connection_rejected",
            )
        try:
            require_readable_device(session, principal, out.device_id)
        except HTTPException:
            # Der Name stand schon am Anschluss, den der Betrachter gezogen hat.
            return no_outcome(
                f"„{source_name}“ hängt in keinem Raum, den Sie sehen dürfen, und kann deshalb "
                f"nicht Quelle für „{device.display_name}“ sein. Wählen Sie einen Fühler aus Ihren "
                "Räumen oder die „Raumtemperatur“ eines Ihrer Räume als Quelle.",
                "not_found",
                404,
            )
        zone = zones[candidates[0]] if candidates else None
        kind, zone_id, source_id = DISPLAY_SOURCE_KIND[str(inp.kind)], None, out.device_id
    controller = session.scalar(select(DeviceRole).where(DeviceRole.code == "controller"))
    if controller is None:  # pragma: no cover - die Rollen legt die Migration an
        return no_outcome("Diese Rolle gibt es in der Anlage nicht.", "role_missing")
    try:
        # Ohne Raum wird kein Raum erfunden: Die Anzeige bleibt ohne Rolle (`may_be_written`
        # lässt ein Gerät zu, das nichts bewegt).
        if zone is not None and session.scalar(
            select(ZoneDevice.id).where(
                ZoneDevice.zone_id == zone.id,
                ZoneDevice.device_id == device.id,
                ZoneDevice.device_role_id == controller.id,
            )
        ) is None:
            assign_device(session, zone, device, controller, actor_id=principal.user_id)
        configure_channel(
            session, device, inp.property_name, "write", kind,
            zone_id=zone_id, source_device_id=source_id,
            source="web", user_id=principal.user_id, token_id=principal.token_id,
        )
    except AssignmentAlreadyExists:  # pragma: no cover - gleichzeitige Anfrage, siehe connect_ports
        return no_outcome(STALE_NOTICE, "stale", 409)
    # `can_connect` hat Merkmal, Aktor-Sperre und Quelle schon geprüft; hier landet nur, wer
    # gleichzeitig mit einer anderen Anfrage das Gerät irgendwo zum Aktor macht.
    except ControllerChannelError as exc:  # pragma: no cover - gleichzeitige Anfrage
        return no_outcome(str(exc), "channel_invalid")
    return MapOutcome(
        ok=True,
        message=f"Verbunden: "
        f"{display_title(f'{out.node_name}: {out.label}', device.display_name, inp.label)}."
        f"{DISPLAY_CONNECTED_NOTE}",
    )


def disconnect_connection(
    session: Session, principal: Principal, connection_id: str
) -> MapOutcome:
    """Löst eine gespeicherte Verbindung (Kennung aus `MappingMap.connections`)."""
    graph, zones = editable_graph(session, principal)
    connection = next((c for c in graph.connections if c.id == connection_id), None)
    # Eine Anzeigelinie ohne Raum (`zone_id` None) steht nur mit anlagenweitem Recht im Graphen.
    if connection is None or not connection.editable:
        return no_outcome("Verbindung nicht gefunden.", "not_found", 404)
    if connection.slot == DISPLAY_SLOT:
        channel = session.get(ControllerChannel, int(connection.id.removeprefix("chan-")))
        if channel is None:  # pragma: no cover - die Verbindung stammt aus derselben Sitzung
            return no_outcome("Verbindung nicht gefunden.", "not_found", 404)
        remove_channel(
            session, channel, source="web", user_id=principal.user_id, token_id=principal.token_id
        )
        return MapOutcome(
            ok=True,
            message=f"Verbindung gelöst: {connection_title(connection)}.{DISPLAY_DETACHED_NOTE}",
        )
    # Nur Anzeigelinien hängen an keinem Raum; alle anderen stammen aus genau diesen Zonen.
    if connection.zone_id is None or connection.zone_id not in zones:  # pragma: no cover
        return no_outcome("Verbindung nicht gefunden.", "not_found", 404)
    zone = zones[connection.zone_id]
    if connection.slot == TEMPERATURE_SOURCE:
        device = session.get(Device, connection.device_id)
        if device is None:  # pragma: no cover - die Verbindung stammt aus derselben Sitzung
            return no_outcome("Gerät nicht gefunden.", "not_found", 404)
        remove_temperature_source(session, zone, device, actor_id=principal.user_id)
    else:
        assignment = session.scalar(
            select(ZoneDevice)
            .join(DeviceRole, DeviceRole.id == ZoneDevice.device_role_id)
            .where(
                ZoneDevice.zone_id == zone.id,
                ZoneDevice.device_id == connection.device_id,
                DeviceRole.code == role_for_slot(connection.slot),
            )
        )
        if assignment is None:  # pragma: no cover - die Verbindung stammt aus derselben Sitzung
            return no_outcome("Verbindung nicht gefunden.", "not_found", 404)
        remaining = device_lines(graph, zone.id, connection.device_id) - {connection.slot}
        if connection.slot in VALVE_SLOTS and remaining:
            # Eine Linie von mehreren: Das Ventil bleibt zugeordnet, die Betriebsart ändert sich.
            has_actual = any(
                p.valve_channel == "actual"
                for p in graph.ports()
                if p.device_id == connection.device_id
            )
            mode = mode_for_lines(remaining, has_actual_port=has_actual)
            if mode is None:
                return no_outcome(
                    "Der Sollwert wird immer zusammen mit der Raumtemperatur geschrieben: "
                    "thermoctl kennt keine Betriebsart nur mit Sollwert. Lösen Sie zuerst die "
                    "Linie 'Sollwert' (dann meldet das Ventil nur die Raumtemperatur).",
                    "no_valve_mode",
                )
            previous = assignment.thermostat_mode
            set_thermostat_mode(session, zone, assignment, mode, actor_id=principal.user_id)
            note = (
                DOWNGRADE_NOTE
                if previous == MODE_SELF_REGULATING and mode == MODE_READING_ONLY
                else ""
            )
            return MapOutcome(
                ok=True,
                mode=mode,
                message=f"Verbindung gelöst: {connection_title(connection)}. Betriebsart jetzt: "
                f"'{MODE_LABELS[mode]}'.{note}",
            )
        detach_device(session, zone, assignment, actor_id=principal.user_id)
    note = ACTUATOR_DETACHED_NOTE if connection.slot in VALVE_SLOTS else ""
    return MapOutcome(ok=True, message=f"Verbindung gelöst: {connection_title(connection)}.{note}")
