import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import delete, func, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from thermoctl import audit
from thermoctl.db.models.override import ZoneOverride
from thermoctl.db.models.schedule import SchedulePoint
from thermoctl.db.models.zone import SetpointMode, Zone, ZoneSetpoint
from thermoctl.domain.setting_row import read_setting

# The project's one setpoint bound. It applies to mode setpoints as well as to
# overrides, and to all four adapters -- interface, REST, MCP and the Home Assistant
# card all read it from here.
#
# The lower bound used to be 5 degrees, then briefly 1. It is now
# **minus 20**: a setpoint in the negative range means "no heating happens here, and
# genuinely none" -- for a garage, a shed, or a room someone only wants to monitor and
# not temperature-control. With a setpoint of 1 degree, the plant still heats as soon
# as it gets colder; that is a different thing.
#
# Minus 20 and not arbitrarily low: below that there is no longer a genuine intent, only
# a typo or a broken payload, and that should keep standing out. It is also the range
# ordinary Zigbee sensors report.
#
# **This is a bound on input, not on physics.** Whoever sets a setpoint below roughly
# 4 degrees accepts that pipes may freeze; the software no longer stops them from doing
# so. Frost protection remains a mode of its own and still kicks in on a failed sensor
# and operating mode "off".
MINIMUM_TEMPERATURE_C = Decimal("-20.0")
MAXIMUM_TEMPERATURE_C = Decimal("35.0")

# What applies, and is shown, for a frost mode without a setpoint -- and for a stored 0 °C
# wherever `schedule.frost_protection_temperature` resolves it.
FROST_FALLBACK_C = Decimal("16.0")


# 0 °C is no usable frost setpoint: resolving the setpoint reads it as "not set" and takes the
# fallback of 16 °C, the decision itself (window open, sensor stale) takes it as 0 °C. It is
# refused on input. Zeros already stored are shown with a notice and never changed silently
# (card F4821F93).
FROST_ZERO_REFUSED = (
    "0 °C geht beim Frostschutz nicht: Die Heizung behandelt 0 teils als „nicht eingestellt“ "
    "und hält dann 16 °C. Bitte einen anderen Wert eintragen, zum Beispiel 5 °C."
)
FROST_ZERO_STORED = (
    "Hier sind 0 °C gespeichert. Die Heizung behandelt 0 teils als „nicht eingestellt“ und hält "
    "dann 16 °C. Bitte einen anderen Wert eintragen, zum Beispiel 5 °C."
)


# Deliberately NOT `frozen=True`: Python attaches a traceback to an exception when it
# is raised, and a frozen dataclass refuses exactly that. The bug only surfaces once
# the exception is passed far enough — in our case through FastAPI's dependency
# resolution — and then shows up as `FrozenInstanceError` instead of the error you are
# actually looking for.
@dataclass
class DomainError(Exception):
    field: str
    notice: str


def _check_mode_values(
    session: Session, *, code: str, name: str, sort_order: int, mode_id: int | None = None
) -> tuple[str, str, int]:
    code = code.strip()
    name = name.strip()
    if not code:
        raise DomainError("code", "Der technische Code darf nicht leer sein.")
    if len(code) > 32:
        raise DomainError("code", "Der technische Code darf höchstens 32 Zeichen haben.")
    if not name:
        raise DomainError("name", "Der Name darf nicht leer sein.")
    if len(name) > 64:
        raise DomainError("name", "Der Name darf höchstens 64 Zeichen haben.")
    existing_id = session.scalar(select(SetpointMode.id).where(SetpointMode.code == code))
    if existing_id is not None and existing_id != mode_id:
        raise DomainError("code", "Dieser technische Code ist bereits vergeben.")
    return code, name, sort_order


def free_mode_code(session: Session, name: str) -> str:
    """A free technical code derived from the mode name ("Früh & spät" -> "frueh-spaet")."""
    text = name.strip().lower()
    for letter, spelled in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(letter, spelled)
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    base = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:32].rstrip("-") or "modus"
    # MariaDB compares codes without regard to case.
    taken = {code.lower() for code in session.scalars(select(SetpointMode.code))}
    candidate, number = base, 1
    while candidate in taken:
        number += 1
        suffix = f"-{number}"
        candidate = base[: 32 - len(suffix)].rstrip("-") + suffix
    return candidate


def create_mode(
    session: Session,
    *,
    code: str,
    name: str,
    sort_order: int,
    user_id: int,
    source: str = "web",
) -> SetpointMode:
    code, name, sort_order = _check_mode_values(
        session, code=code, name=name, sort_order=sort_order
    )
    mode = SetpointMode(code=code, name=name, sort_order=sort_order)
    session.add(mode)
    session.flush()
    audit.record(
        session,
        source=source,
        action="create",
        object_type="setpoint_mode",
        object_id=str(mode.id),
        summary=f"Sollwert-Modus '{mode.name}' angelegt",
        user_id=user_id,
    )
    return mode


def update_mode(
    session: Session,
    mode: SetpointMode,
    *,
    code: str,
    name: str,
    sort_order: int,
    user_id: int,
    source: str = "web",
) -> None:
    code, name, sort_order = _check_mode_values(
        session, code=code, name=name, sort_order=sort_order, mode_id=mode.id
    )
    mode.code = code
    mode.name = name
    mode.sort_order = sort_order
    audit.record(
        session,
        source=source,
        action="update",
        object_type="setpoint_mode",
        object_id=str(mode.id),
        summary=f"Sollwert-Modus '{mode.name}' geändert",
        user_id=user_id,
    )


def delete_guard(session: Session, mode: SetpointMode) -> str | None:
    """Why this mode cannot be deleted — or None if it can.

    The ordering is deliberate: **frost protection is checked first.** The setup
    wizard creates it with `is_builtin=True`, so the general lock also applies to it —
    and if that lock took effect first, then in every real plant exactly the most
    important mode would get the meaningless message 'the application needs it'
    instead of the reason that actually matters: it is the fallback on sensor failure.
    """
    settings = read_setting(session)
    if settings is not None and settings.frost_protection_mode_id == mode.id:
        return (
            "Der Frostschutzmodus kann nicht gelöscht werden — er ist die Rückfallebene, "
            "wenn ein Sensor ausfällt."
        )
    if mode.is_builtin:
        return "Eingebaute Modi können nicht gelöscht werden, weil die Anwendung sie benötigt."
    uses = sum(
        session.scalar(select(func.count()).select_from(model).where(column == mode.id)) or 0
        for model, column in (
            (SchedulePoint, SchedulePoint.setpoint_mode_id),
            (ZoneOverride, ZoneOverride.setpoint_mode_id),
        )
    )
    if uses:
        return (
            "Dieser Modus kann nicht gelöscht werden, weil Zeitpläne oder historische "
            "Übersteuerungen ihn noch verwenden."
        )
    return None


def delete_mode(
    session: Session, mode: SetpointMode, *, user_id: int, source: str = "web"
) -> None:
    lock = delete_guard(session, mode)
    if lock is not None:
        raise DomainError("mode_id", lock)
    # Setpoints have no meaning without their mode. They are deliberately removed here
    # in the same transaction; schedules and history, by contrast, prevent deletion
    # above because their record must be preserved.
    session.execute(delete(ZoneSetpoint).where(ZoneSetpoint.setpoint_mode_id == mode.id))
    mode_id = mode.id
    mode_name = mode.name
    session.delete(mode)
    audit.record(
        session,
        source=source,
        action="delete",
        object_type="setpoint_mode",
        object_id=str(mode_id),
        summary=f"Sollwert-Modus '{mode_name}' gelöscht",
        user_id=user_id,
    )


def _grad(value: Decimal) -> str:
    """`1,0` -- with a comma, because the message is shown to the user."""
    return f"{value:.1f}".replace(".", ",")


def check_temperature(temperature: Decimal) -> Decimal:
    if not temperature.is_finite():
        raise DomainError("temperature_c", "Die Temperatur muss eine endliche Zahl sein.")
    if temperature < MINIMUM_TEMPERATURE_C or temperature > MAXIMUM_TEMPERATURE_C:
        # Built from the constants, not copied by hand: a message that states the
        # bound again would drift from it the next time it moves.
        raise DomainError(
            "temperatur",
            f"Die Temperatur muss zwischen {_grad(MINIMUM_TEMPERATURE_C)} und "
            f"{_grad(MAXIMUM_TEMPERATURE_C)} °C liegen.",
        )
    exponent = temperature.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -1:
        raise DomainError(
            "temperatur", "Die Temperatur darf höchstens eine Nachkommastelle haben."
        )
    return temperature.quantize(Decimal("0.1"))


def is_frost_mode(session: Session, mode_id: int) -> bool:
    settings = read_setting(session)
    return settings is not None and settings.frost_protection_mode_id == mode_id


def check_setpoint(session: Session, mode_id: int, temperature: Decimal) -> Decimal:
    """The check for the stored temperature of one mode: the bounds, and no 0 °C for frost."""
    checked = check_temperature(temperature)
    if checked == 0 and is_frost_mode(session, mode_id):
        raise DomainError("temperatur", FROST_ZERO_REFUSED)
    return checked


def setpoint_notice(session: Session, mode_id: int, stored: Decimal | None) -> str | None:
    """What to say beside the stored temperature of a mode, or `None`."""
    if stored is not None and stored == 0 and is_frost_mode(session, mode_id):
        return FROST_ZERO_STORED
    return None


def _write_setpoint(
    session: Session, zone_id: int, mode_id: int, temperature: Decimal
) -> None:
    """Sets the stored value of one mode, whether or not the row is still there.

    Read-then-write races two concurrent requests: both saw "no row" and both insert
    (primary key violation), or one removed the row after the other read it (the ORM
    update then matches nothing). Both used to surface as a 500. Here the write is
    an UPDATE statement; if it matches nothing the row is inserted in a savepoint, and
    if that loses the race, the row exists now and the UPDATE is simply repeated.
    """
    update_row = (
        update(ZoneSetpoint)
        .where(ZoneSetpoint.zone_id == zone_id, ZoneSetpoint.setpoint_mode_id == mode_id)
        .values(temperature_c=temperature)
    )
    if int(session.execute(update_row).rowcount):  # type: ignore[attr-defined]
        return
    try:
        with session.begin_nested():
            session.add(
                ZoneSetpoint(
                    zone_id=zone_id, setpoint_mode_id=mode_id, temperature_c=temperature
                )
            )
            session.flush()
    except IntegrityError as exc:
        if int(session.execute(update_row).rowcount):  # type: ignore[attr-defined]
            return
        # Not a primary key collision: no row exists even now, so the INSERT failed on a
        # foreign key -- the mode (or the room) was deleted in between. Saying "saved"
        # here would be wrong; nothing is stored. Karte A1713B0A.
        raise DomainError(
            "mode_id", "Der Modus oder Raum existiert nicht mehr."
        ) from exc


def update_setpoints(
    session: Session,
    zone: Zone,
    values: dict[int, Decimal | None],
    *,
    # `None` means: nobody is logged in. That applies to a command from Home
    # Assistant, which has no account behind it. This used to be `int`, and the
    # adapters passed through `principal.user_id or 0` -- an id that does not exist
    # and on which MariaDB rejects the audit entry's foreign key.
    user_id: int | None,
    source: str = "web",
) -> None:
    # Check all values first, only then touch any row. The view catches the domain
    # error and shows the form again; without this ordering, an earlier valid input
    # would get saved despite a later error.
    checked_values = {
        mode_id: (
            check_setpoint(session, mode_id, temperature) if temperature is not None else None
        )
        for mode_id, temperature in values.items()
    }
    existing = {
        mode_id: stored
        for mode_id, stored in session.execute(
            select(ZoneSetpoint.setpoint_mode_id, ZoneSetpoint.temperature_c).where(
                ZoneSetpoint.zone_id == zone.id
            )
        )
    }
    changed = False
    for mode_id, temperature in checked_values.items():
        stored = existing.get(mode_id)
        if temperature is None:
            if stored is not None:
                # A statement, not `session.delete(row)`: a concurrent request may have
                # removed the row in the meantime -- the ORM delete would then fail.
                session.execute(
                    delete(ZoneSetpoint).where(
                        ZoneSetpoint.zone_id == zone.id,
                        ZoneSetpoint.setpoint_mode_id == mode_id,
                    )
                )
                changed = True
            continue
        if stored is not None and stored == temperature:
            continue
        _write_setpoint(session, zone.id, mode_id, temperature)
        changed = True
    if changed:
        audit.record(
            session,
            source=source,
            action="update",
            object_type="zone_setpoint",
            object_id=str(zone.id),
            summary=f"Sollwerte für Zone '{zone.display_name}' geändert",
            user_id=user_id,
        )


#: Ein Schritt am Thermostat. Ein halbes Grad, weil ein Raum darunter nicht spürbar
#: anders wird und man sonst zu oft klicken müsste.
SETPOINT_STEP = Decimal("0.5")


def step_setpoint(
    session: Session,
    zone: Zone,
    mode_id: int,
    direction: int,
    *,
    fallback: Decimal | None = None,
    user_id: int | None = None,
    source: str = "web",
) -> Decimal:
    """Verstellt den gespeicherten Sollwert eines Modus um einen halben Schritt.

    Gibt den **neuen** Wert zurück.

    **Als eine einzige Anweisung**, nicht als Lesen-Rechnen-Schreiben. Der alte Weg
    las den Wert, rechnete in Python und schrieb das Ergebnis zurück -- zwei
    gleichzeitige Anfragen lasen dann beide 21,0 und schrieben beide 21,5. Zwei
    Klicks ergaben einen Schritt, und niemand bekam das mit: es gab keinen Fehler,
    nur einen um ein halbes Grad zu niedrigen Sollwert an einer echten Heizung.
    Genau die Zusicherung "zwei Klicks sind zwei Schritte" steht seit jeher im
    Docstring der Weboberfläche.

    Die Grenzen stehen in derselben Anweisung: schlägt sie fehl (`rowcount == 0`),
    lag der Zielwert außerhalb -- **oder** es gibt für diesen Modus noch keine Zeile.
    Erst danach wird gelesen, um die beiden Fälle zu unterscheiden. Dasselbe Muster
    wie `services/cluster.py::try_become_leader`, und aus demselben Grund: unter
    SQLite kann eine Transaktion, die erst liest und dann schreibt, beim Hochstufen
    der Sperre scheitern, ohne dass der Busy-Handler das auflöst.

    `fallback` ist der Wert, den die Oberfläche anzeigt, wenn für diesen Modus noch
    nichts gespeichert ist (etwa der Frostschutz-Rückfall). Ist er gesetzt und fehlt
    die Zeile, wird sie mit `fallback ± Schritt` angelegt -- sonst könnte man einen
    Sollwert, den man sieht, nicht verstellen.


    A stored frost setpoint of 0 °C is shown as something else (card D97A8012): the step
    starts at `fallback`, or at `FROST_FALLBACK_C` when the caller names no shown value.
    """
    schritt = SETPOINT_STEP if direction > 0 else -SETPOINT_STEP
    frost = is_frost_mode(session, mode_id)
    if frost:
        base = FROST_FALLBACK_C if fallback is None else fallback
        target = base + schritt
        if target != 0 and MINIMUM_TEMPERATURE_C <= target <= MAXIMUM_TEMPERATURE_C:
            # Conditional on the 0 still being there: of two steps that both saw 16 °C,
            # the second finds 16.5 and adds to it below.
            replaced = session.execute(
                update(ZoneSetpoint)
                .where(
                    ZoneSetpoint.zone_id == zone.id,
                    ZoneSetpoint.setpoint_mode_id == mode_id,
                    ZoneSetpoint.temperature_c == 0,
                )
                .values(temperature_c=target)
            )
            if int(replaced.rowcount):  # type: ignore[attr-defined]
                session.flush()
                _record_step(session, zone, user_id, source)
                return target
    ergebnis = session.execute(
        update(ZoneSetpoint)
        .where(
            ZoneSetpoint.zone_id == zone.id,
            ZoneSetpoint.setpoint_mode_id == mode_id,
            ZoneSetpoint.temperature_c + schritt >= MINIMUM_TEMPERATURE_C,
            ZoneSetpoint.temperature_c + schritt <= MAXIMUM_TEMPERATURE_C,
            # No 0 °C for the frost mode (`check_setpoint`).
            ZoneSetpoint.temperature_c + schritt != 0 if frost else true(),
        )
        .values(temperature_c=ZoneSetpoint.temperature_c + schritt)
    )
    # `rowcount` gibt es nur auf `CursorResult`, nicht auf dem allgemeinen `Result`;
    # bei einem UPDATE ist es immer eines (dieselbe Begründung wie in
    # `services/cluster.py` und `domain/passkey.py`).
    if int(ergebnis.rowcount):  # type: ignore[attr-defined]
        session.flush()
        neu = _stored_setpoint(session, zone, mode_id)
        assert neu is not None, "gerade geschrieben, also vorhanden"
        _record_step(session, zone, user_id, source)
        return neu

    # Nichts geändert: entweder gibt es die Zeile nicht, oder der Schritt hätte die
    # Grenze überschritten. Jetzt erst nachsehen -- das ist der eine Fall, in dem
    # gelesen wird, und er schreibt nichts mehr.
    vorhanden = _stored_setpoint(session, zone, mode_id)
    if vorhanden is None:
        if fallback is None:
            raise DomainError(
                "mode_id", "Für diesen Modus gibt es keinen Sollwert."
            )
        neu = check_setpoint(session, mode_id, fallback + schritt)
        session.add(
            ZoneSetpoint(zone_id=zone.id, setpoint_mode_id=mode_id, temperature_c=neu)
        )
        session.flush()
        _record_step(session, zone, user_id, source)
        return neu
    # Die Zeile gibt es, der Schritt ging über die Grenze oder auf 0 °C Frostschutz.
    # `check_setpoint` liefert den Text -- die Regel steht damit an genau einer Stelle.
    return check_setpoint(session, mode_id, vorhanden + schritt)


def _stored_setpoint(session: Session, zone: Zone, mode_id: int) -> Decimal | None:
    """Der gespeicherte Sollwert dieses Modus, oder `None`.

    Hier noch einmal statt aus `domain.schedule.temperature_for_mode`: dieses Modul
    liegt unter `schedule`, das seinerseits von hier importiert -- der Weg zurück
    wäre ein Kreis. Zwei Zeilen SELECT sind das kleinere Übel.
    """
    return session.scalar(
        select(ZoneSetpoint.temperature_c).where(
            ZoneSetpoint.zone_id == zone.id, ZoneSetpoint.setpoint_mode_id == mode_id
        )
    )


def _record_step(
    session: Session, zone: Zone, user_id: int | None, source: str
) -> None:
    audit.record(
        session,
        source=source,
        action="update",
        object_type="zone_setpoint",
        object_id=str(zone.id),
        summary=f"Sollwerte für Zone '{zone.display_name}' geändert",
        user_id=user_id,
    )
