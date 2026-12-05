"""Die Demodaten der Doku-Bilder dürfen sich nicht selbst widersprechen (Abnahme A9957BC1)."""

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from tests.test_migrations import _alembic
from thermoctl.db.models.sensor_failure import ZoneSensorFailureState
from thermoctl.db.models.state import ZoneState
from thermoctl.domain import emergency_operation
from thermoctl.setup import create_setup_token, run_setup
from tools.screenshot_seed import seed_demo


@pytest.mark.migration
def test_the_notbetrieb_zone_has_no_fresh_reading(migrations_database_url: str) -> None:
    # Notbetrieb heißt: kein Temperaturwert. Ein Bild mit „20,3 °C, gerade eben“ neben „Der
    # Raumfühler meldet gerade keinen Wert“ widerspricht sich. Die Demodaten brauchen die
    # Stammdaten der Migrationen, deshalb eine echt migrierte und eingerichtete Datenbank.
    for args in [("downgrade", "base"), ("upgrade", "head")]:
        result = _alembic(migrations_database_url, *args)
        assert result.returncode == 0, result.stderr
    engine = create_engine(migrations_database_url)
    try:
        with Session(engine) as session:
            run_setup(
                session,
                username="demo-admin",
                display_name="Demo",
                password="lang-genug-passwort",
                timezone_name="Europe/Berlin",
                token=create_setup_token(session),
            )
            session.flush()
            seed_demo(session, "demo-passwort-nur-fuer-den-test")

            failure = session.scalar(
                select(ZoneSensorFailureState).where(
                    ZoneSensorFailureState.stage == emergency_operation.STAGE_NOTBETRIEB
                )
            )
            assert failure is not None
            state = session.get(ZoneState, failure.zone_id)
            assert state is not None
            assert state.measured_at is not None and failure.failure_started_at is not None
            assert state.measured_at <= failure.failure_started_at
            session.rollback()
    finally:
        engine.dispose()
