"""Das Meross-Konto, das gilt: was in der Oberfläche gespeichert ist, sonst die Umgebung."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import SecretStr
from sqlalchemy.orm import Session

from thermoctl.config import Settings
from thermoctl.domain.setting_row import read_setting


def with_account(session: Session, settings: Settings) -> Settings:
    """`settings` mit dem geltenden Konto. NULL: nie gesetzt, die Umgebung ist der
    Startwert; eine leere Zeichenkette heißt „gelöscht“. Jeder Leser des Kontos muss
    hier durch.
    """
    row = read_setting(session)
    update: dict[str, object] = {}
    if row is not None:
        if row.meross_api_base is not None:
            update["meross_api_base"] = row.meross_api_base
        if row.meross_email is not None:
            update["meross_email"] = row.meross_email or None
        if row.meross_password is not None:
            password = row.meross_password
            update["meross_password"] = SecretStr(password) if password else None
    return settings.model_copy(update=update)


@dataclass(frozen=True)
class MerossAttempt:
    """Only these outcomes may reach the UI. Never forward a cloud error or credentials."""

    at: datetime
    outcome: Literal[
        "rejected", "unavailable", "network", "signed_in", "list_failed", "empty", "devices"
    ]
