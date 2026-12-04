"""Local watchdog interface. All successful commands emit one JSON object."""

import argparse
import asyncio
import json
import sqlite3
import sys
from pathlib import Path

from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from thermoctl.config import get_settings
from thermoctl.db.datenpunkt_db import DatenpunktFehler
from thermoctl.db.migration_lock import MigrationLockTimeout
from thermoctl.integrations.mqtt.pairing import permit_join
from thermoctl.services.datenpunkt import (
    PAIRING_CLOSED,
    PAIRING_LOCK,
    create_point,
    locked_store,
    release_update,
    restore_point,
    sync_path,
    write_own,
)


def _arguments(args: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="thermoctl datenpunkt")
    parser.add_argument("--ablage", type=Path, required=True, help="Private Datenpunkt-Ablage")
    sub = parser.add_subparsers(dest="action", required=True)
    create = sub.add_parser("erstellen")
    restore = sub.add_parser("wiederherstellen")
    for command in (create, restore):
        command.add_argument("--z2m", type=Path, help="Lokales Zigbee2MQTT-Datenverzeichnis")
        command.add_argument("--matter", type=Path, help="Lokales Matter-Speicherverzeichnis")
    create.add_argument(
        "--funkspeicher-gestoppt", action="store_true",
        help="Zusage: Zigbee2MQTT und Matter sind gestoppt (Pflicht mit --z2m/--matter).",
    )
    restore.add_argument("datenpunkt")
    restore.add_argument(
        "--grund", required=True, choices=(
            "rollback", "migration-fehlgeschlagen", "migration-nicht-rueckfallfaehig",
            "db-beschaedigt",
        ),
        help="migration-nicht-rueckfallfaehig nur, wenn die neue Version im "
        "Beobachtungsfenster scheitert (Datenverlust seit dem Datenpunkt).",
    )
    restore.add_argument("--beschaedigt", choices=("z2m", "matter"), action="append", default=[])
    restore.add_argument(
        "--dienste-gestoppt", action="store_true",
        help="Zusage: Webdienst, MCP-Server und die betroffenen Funkdienste sind gestoppt, "
        "und bis zum Ende des Befehls gibt es keinen Neustart.",
    )
    pair = sub.add_parser("kopplung")
    pair.add_argument("stellung", choices=("status", "sperren", "freigeben", "oeffnen"))
    pair.add_argument("--sekunden", type=int, default=60, choices=range(1, 255), metavar="1–254")
    return parser.parse_args(args)


def _pairing(root: Path, args: argparse.Namespace) -> dict[str, bool]:
    marker = root / PAIRING_LOCK
    if args.stellung == "sperren":
        write_own(marker, "")
        settings = get_settings()
        if settings.mqtt_host:
            asyncio.run(permit_join(settings, 0))
        write_own(marker, PAIRING_CLOSED)
    elif args.stellung == "freigeben":
        marker.unlink(missing_ok=True)
        sync_path(root)
        release_update(root, make_url(get_settings().database_url))
    elif args.stellung == "oeffnen":
        if marker.exists():
            raise DatenpunktFehler("Kopplung ist bis zur Update-Bestätigung gesperrt.")
        asyncio.run(permit_join(get_settings(), args.sekunden))
    return {"gesperrt": marker.exists()}


def _run(args: argparse.Namespace) -> dict[str, object] | dict[str, bool]:
    root = args.ablage.absolute()
    with locked_store(root):
        if args.action == "kopplung":
            return _pairing(root, args)
        radio = {name: path.absolute() for name, path in {
            "z2m": args.z2m, "matter": args.matter,
        }.items() if path is not None}
        if args.action == "erstellen":
            if radio and not args.funkspeicher_gestoppt:
                raise DatenpunktFehler("Zigbee2MQTT und Matter vor der Notfallkopie stoppen.")
            return create_point(root, make_url(get_settings().database_url), radio)
        damaged = list(dict.fromkeys(args.beschaedigt))
        if args.grund == "rollback" and not damaged:
            return {"wiederhergestellt": [], "verlustminuten": 0}
        if not args.dienste_gestoppt:
            raise DatenpunktFehler("Vor der Wiederherstellung alle betroffenen Dienste stoppen.")
        if set(damaged) - radio.keys():
            raise DatenpunktFehler("Der Zielpfad des beschädigten Funkspeichers fehlt.")
        return restore_point(
            root, make_url(get_settings().database_url), args.datenpunkt,
            reason=args.grund, damaged=damaged, radio=radio,
        )


def run(args: list[str]) -> None:
    try:
        print(json.dumps(_run(_arguments(args)), ensure_ascii=False))
    except (DatenpunktFehler, MigrationLockTimeout) as error:
        print(f"Datenpunkt: {error}", file=sys.stderr)
        raise SystemExit(1) from None
    except (OSError, sqlite3.Error, SQLAlchemyError, ValueError) as error:
        # Never pass client errors, SQL statements or secrets into watchdog logs.
        print(
            f"Datenpunkt fehlgeschlagen ({type(error).__name__}). Ablage, Pfade und Rechte prüfen, "
            "Dienste gestoppt lassen und denselben Aufruf wiederholen.",
            file=sys.stderr,
        )
        raise SystemExit(1) from None
