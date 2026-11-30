"""Welche Funktionen eine Integration zeigt -- Abweichungen vom Katalog.

Allgemein gehalten (Integration × Funktion × optional Raum), damit nach Matter auch MQTT und
andere dieselben Tabellen nutzen können. Gespeichert wird nur, was jemand ausdrücklich gesetzt
hat; ohne Zeile gilt die Vorgabe aus `domain.integration_functions`. Zwei Tabellen statt einer
mit leerer Zonenspalte, weil `NULL` in keinem Primärschlüssel stehen darf. Die Codes sind
Zeichenketten (kein ENUM): eine neue Funktion braucht keine Migration, eine unbekannte Zeile
wird übergangen.
"""

from sqlalchemy import Boolean, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from thermoctl.db.base import Base


class IntegrationFunction(Base):
    """Anlagenwert: gilt für alle Räume ohne eigenen Eintrag."""

    __tablename__ = "integration_function"

    integration: Mapped[str] = mapped_column(String(32), primary_key=True)
    function: Mapped[str] = mapped_column(String(64), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)


class IntegrationFunctionZone(Base):
    """Raumwert: geht dem Anlagenwert vor und fällt mit dem Raum weg."""

    __tablename__ = "integration_function_zone"

    integration: Mapped[str] = mapped_column(String(32), primary_key=True)
    function: Mapped[str] = mapped_column(String(64), primary_key=True)
    zone_id: Mapped[int] = mapped_column(
        ForeignKey("zone.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
