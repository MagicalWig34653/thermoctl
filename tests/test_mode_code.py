from sqlalchemy.orm import Session

from thermoctl.db.models.zone import SetpointMode
from thermoctl.domain.modes import free_mode_code


def test_a_derived_mode_code_avoids_codes_that_differ_only_in_case(session: Session) -> None:
    session.add(SetpointMode(code="PROBE", name="Alt", sort_order=9))
    session.commit()

    assert free_mode_code(session, "Probe") == "probe-2"
