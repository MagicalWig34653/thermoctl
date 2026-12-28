"""A newly created room shows up on stored overviews (card 28CE5F73).

Whoever saved their overview once, even just to reorder it, used to miss every room created
afterwards. Every creation path now adds a room tile to each stored layout with a room
section.
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from tests.helpers import create_zone, operating_mode, user_with_permissions
from tests.test_ui_api_dashboard import (
    URL,
    ZONE_READ,
    _get,
    _headers,
    _login,
    _put,
    _section,
)
from thermoctl.db.models.dashboard import MAX_TILES_PER_SECTION
from thermoctl.db.models.identity import UserAccessGroup
from thermoctl.db.models.zone import Zone
from thermoctl.domain import zones as zone_domain
from thermoctl.domain.credentials.tokens import issue_token
from thermoctl.web import ui_api_dashboard

MANAGE: list[tuple[str, int | None]] = [("zone.read", None), ("zone.manage", None)]
NOTE = {"kind": "note", "note": "Hallo"}


def _room(zone_id: int) -> dict[str, Any]:
    return {"kind": "room", "zone_id": zone_id}


def _save(client: TestClient, *sections: dict[str, Any]) -> int:
    response = _put(client, _get(client)["version"], list(sections))
    assert response.status_code == 200, response.text
    return int(response.json()["version"])


def _create(client: TestClient, session: Session, name: str) -> int:
    response = client.post(
        "/ui-api/rooms",
        json={"name": name, "display_name": name.capitalize(),
              "operating_mode": operating_mode(session).code},
        headers=_headers(client),
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


def _rooms(body: Any) -> list[list[int]]:
    """Room tiles per section, in order."""
    return [
        [tile["zone_id"] for tile in section["tiles"] if tile["kind"] == "room"]
        for section in body["sections"]
    ]


def test_new_room_reaches_a_stored_layout_and_a_removed_one_stays_away(
    client: TestClient, session: Session
) -> None:
    kept, removed = create_zone(session, "kueche"), create_zone(session, "keller")
    _login(client, session, "a", MANAGE)
    version = _save(
        client, _section("Meine Räume", _room(kept.id), NOTE), _section("Sonstiges", NOTE)
    )
    new = _create(client, session, "bad")
    body = _get(client)
    assert _rooms(body) == [[kept.id, new], []]
    assert removed.id not in _rooms(body)[0]
    assert [t["kind"] for t in body["sections"][0]["tiles"]] == ["room", "note", "room"]
    assert body["sections"][0]["tiles"][-1]["width"] == 4
    assert body["version"] == version + 1


def test_the_rest_api_adds_the_tile_too(client: TestClient, session: Session) -> None:
    kept = create_zone(session, "kueche")
    _login(client, session, "a", ZONE_READ)
    _save(client, _section("Räume", _room(kept.id)))
    api_user = user_with_permissions(session, "api", MANAGE)
    _token, secret = issue_token(session, api_user, "t", MANAGE, None)
    response = client.post(
        "/api/v1/zones",
        headers={"Authorization": f"Bearer {secret}"},
        json={"name": "bad", "display_name": "Bad",
              "operating_mode_id": operating_mode(session).id},
    )
    assert response.status_code == 201, response.text
    assert _rooms(_get(client)) == [[kept.id, response.json()["id"]]]


def test_an_editor_opened_before_the_new_room_cannot_drop_it_silently(
    client: TestClient, session: Session
) -> None:
    kept = create_zone(session, "kueche")
    _login(client, session, "a", MANAGE)
    version = _save(client, _section("Räume", _room(kept.id)))
    _create(client, session, "bad")
    assert _put(client, version, [_section("Räume", _room(kept.id))]).status_code == 409


def test_a_layout_without_a_room_section_stays_as_it_is(
    client: TestClient, session: Session
) -> None:
    create_zone(session, "kueche")
    _login(client, session, "a", MANAGE)
    version = _save(client, _section("Notizen", NOTE), _section("Leer"))
    _create(client, session, "bad")
    body = _get(client)
    assert _rooms(body) == [[], []]
    assert body["version"] == version


def test_the_empty_default_room_section_gets_the_first_room(
    client: TestClient, session: Session
) -> None:
    """Customised before any room existed: the default room section is still empty."""
    _login(client, session, "a", MANAGE)
    default = _get(client)
    assert default["sections"][-1] == {"title": "Deine Räume", "tiles": []}
    _save(client, *reversed(default["sections"]))
    new = _create(client, session, "bad")
    assert _rooms(_get(client))[0] == [new]


def test_the_section_with_most_rooms_gets_the_tile_once(
    client: TestClient, session: Session
) -> None:
    zones = [create_zone(session, name).id for name in ("a1", "a2", "a3")]
    _login(client, session, "a", MANAGE)
    _save(
        client,
        _section("Favorit", _room(zones[0])),
        _section("Deine Räume", _room(zones[1]), _room(zones[2])),
    )
    new = _create(client, session, "bad")
    assert _rooms(_get(client)) == [[zones[0]], [zones[1], zones[2], new]]


def test_a_full_section_is_skipped_and_the_limit_holds(
    client: TestClient, session: Session
) -> None:
    zone = create_zone(session, "kueche")
    full = [_room(zone.id)] * MAX_TILES_PER_SECTION
    _login(client, session, "a", MANAGE)
    version = _save(client, _section("Voll", *full))
    first = _create(client, session, "bad")
    body = _get(client)
    assert len(body["sections"][0]["tiles"]) == MAX_TILES_PER_SECTION
    assert first not in _rooms(body)[0]
    assert body["version"] == version

    _save(client, _section("Voll", *full), _section("Oben", _room(zone.id)))
    second = _create(client, session, "flur")
    assert _rooms(_get(client))[1] == [zone.id, second]


def test_the_tile_is_only_shown_to_who_may_see_the_room(
    client: TestClient, session: Session
) -> None:
    own = create_zone(session, "eigene")
    tenant = _login(client, session, "mieter", [("zone.read", own.id)])
    _save(client, _section("Deine Räume", _room(own.id)))
    tenant_cookie = dict(client.cookies)
    client.cookies.clear()
    _login(client, session, "admin", MANAGE)
    new = _create(client, session, "bad")
    client.cookies.clear()
    client.cookies.update(tenant_cookie)
    assert _rooms(_get(client)) == [[own.id]]
    # Granted afterwards (a room has to exist before it can be granted): it appears.
    helper = user_with_permissions(session, "spaeter", [("zone.read", new)])
    group = session.query(UserAccessGroup).filter_by(user_id=helper.id).one().access_group_id
    session.add(UserAccessGroup(user_id=tenant, access_group_id=group))
    session.flush()
    assert _rooms(_get(client)) == [[own.id, new]]


def test_a_default_or_reset_layout_is_not_turned_into_a_stored_one(
    client: TestClient, session: Session
) -> None:
    kept = create_zone(session, "kueche")
    _login(client, session, "a", MANAGE)
    _save(client, _section("Räume", _room(kept.id)))
    reset = client.delete(URL, headers=_headers(client)).json()
    new = _create(client, session, "bad")
    body = _get(client)
    assert body["customized"] is False
    assert body["version"] == reset["version"]
    assert sorted(_rooms(body)[-1]) == sorted([kept.id, new])  # default order is by name


def test_a_refused_room_changes_no_layout(client: TestClient, session: Session) -> None:
    kept = create_zone(session, "kueche")
    _login(client, session, "a", MANAGE)
    version = _save(client, _section("Räume", _room(kept.id)))
    response = client.post(
        "/ui-api/rooms",
        json={"name": "kueche", "display_name": "Zweite",
              "operating_mode": operating_mode(session).code},
        headers=_headers(client),
    )
    assert response.status_code == 409, response.text
    body = _get(client)
    assert body["version"] == version
    assert _rooms(body) == [[kept.id]]


def _collide(_session: Session, _zone_id: int) -> None:
    raise OperationalError("UPDATE", {}, Exception(1020, "Record has changed since last read"))


def test_a_collision_on_the_overviews_answers_409_and_creates_nothing(
    client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _login(client, session, "a", MANAGE)
    api_user = user_with_permissions(session, "api", MANAGE)
    _token, secret = issue_token(session, api_user, "t", MANAGE, None)
    mode = operating_mode(session)
    session.commit()
    monkeypatch.setattr(zone_domain, "add_room_tile", _collide)
    ui = client.post(
        "/ui-api/rooms",
        json={"name": "bad", "display_name": "Bad", "operating_mode": mode.code},
        headers=_headers(client),
    )
    assert ui.status_code == 409, ui.text
    assert "erneut versuchen" in ui.json()["detail"]
    assert "--" not in ui.json()["detail"]  # shown to the user as it is
    rest = client.post(
        "/api/v1/zones",
        headers={"Authorization": f"Bearer {secret}"},
        json={"name": "flur", "display_name": "Flur", "operating_mode_id": mode.id},
    )
    assert rest.status_code == 409, rest.text
    assert session.scalar(select(func.count()).select_from(Zone)) == 0


def test_another_database_error_is_not_disguised_as_a_collision(
    client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_session: Session, _zone_id: int) -> None:
        raise OperationalError("UPDATE", {}, Exception(2013, "Lost connection"))

    _login(client, session, "a", MANAGE)
    monkeypatch.setattr(zone_domain, "add_room_tile", broken)
    with pytest.raises(OperationalError):
        _create(client, session, "bad")


@pytest.mark.parametrize(("code", "status"), [(1020, 409), (2013, None)])
def test_a_save_that_collides_with_a_new_room_is_a_conflict(
    client: TestClient,
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
    code: int,
    status: int | None,
) -> None:
    def fail(*_args: object) -> None:
        raise OperationalError("UPDATE", {}, Exception(code, "from the database"))

    _login(client, session, "a", MANAGE)
    version = _save(client, _section("Notizen", NOTE))
    monkeypatch.setattr(ui_api_dashboard, "update", fail)
    if status is None:
        with pytest.raises(OperationalError):
            _put(client, version, [])
    else:
        assert _put(client, version, []).status_code == status
