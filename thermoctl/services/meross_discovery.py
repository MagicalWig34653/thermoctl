"""Take Meross devices into the installation.

Until now a Meross socket could appear nowhere: `services/ingest.py` was the only place
that creates `Device` rows, and it reads the Zigbee2MQTT list alone. The switching
adapter existed, but no device it could have applied to -- reported as "the Meross
switches turn up nowhere", and that was right.

This is the second source. It deliberately follows the same rules as the first:

* **The identifier is the device's `uuid`, not its name.** Names change when somebody
  renames something in the Meross app; an assignment hanging on that would be gone
  afterwards. The display name is carried along on every pass.
* **Nothing is deleted.** A device the cloud does not name right now is usually offline,
  or the query failed. A zone would otherwise lose its actuator because the internet
  was away for a moment.
* **A failure disturbs nothing.** No account, no answer, an error of the cloud: it is
  logged, and the installation carries on with what it knows.

**Sign-in here shares `services/meross_session.py`'s cache, not just its backoff.**
This module used to sign in completely independently of the shadow cycle's own
session -- the real lockout that made that a problem was hit with both signing in
roughly two seconds apart, every cycle, doubling the login rate against the same
account limit for no reason (both authenticate the same account). At the shadow
cycle's default interval, `ensure_transport()`'s own sign-in is almost always still
fresh by the time the hourly reconciliation here runs, so `valid_http_session()` lets
this module reuse that HTTP token instead of paying for a sign-in of its own --
`fetch_devices()`'s own sign-in becomes the exception, not the rule, and inherits the
same backoff for whenever it still needs one.
"""

import logging
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from thermoctl.config import Settings
from thermoctl.db.models.device import Device, DeviceCapabilityLink, DeviceProperty
from thermoctl.db.models.lookup import DeviceCapability, Integration
from thermoctl.domain.meross_account import MerossAttempt
from thermoctl.integrations.meross import (
    JsonTransport,
    MerossDevice,
    MerossError,
    device_list,
    sign_in,
)
from thermoctl.services.meross_session import (
    MerossSessionCache,
    adopt_account,
    backoff_active,
    invalidate,
    record_login,
    record_rejection,
    superseded,
    valid_http_session,
)

log = logging.getLogger(__name__)

INTEGRATION_CODE = "meross"
SWITCH_CAPABILITY = "switch"
# The name a channel count is stored under as a `DeviceProperty` -- the same generic
# mechanism `services/ingest.py` uses for a Zigbee2MQTT device's features, reused here
# instead of a Meross-specific column. Read-only: nothing in this project writes a
# channel count back to a device.
CHANNEL_COUNT_PROPERTY = "channels"

# The Meross account API names no per-device feature list the way Zigbee2MQTT's bridge
# list does -- `device_list()` only carries a model string (`deviceType`, e.g.
# `mss710`). What that prefix means is Meross's own naming, not a guess of this
# project: `mss` is the smart-switch/socket family (MSS1xx through MSS7xx). Everything
# else the account can contain -- a hub (`msh`), a bulb (`msl`), a garage door opener
# (`msg`), a thermostatic valve (`mts`), a sensor -- reports no `switch` capability
# here, even though this pass still creates a row for it: being visible in the device
# list is useful on its own, claiming it can act as a heating actuator is not, and a
# wrong claim there is what `services/meross_discovery.py`'s caller (the shadow cycle,
# eventually the real switching in subproject 4) would act on.
_SWITCH_MODEL_PREFIXES = ("mss",)


def _switches(model: str) -> bool:
    """Whether the reported model is a Meross switching socket."""
    normalized = model.strip().lower()
    return any(normalized.startswith(prefix) for prefix in _SWITCH_MODEL_PREFIXES)


def save_devices(
    session: Session, devices: Sequence[MerossDevice], seen_at: datetime
) -> int:
    """Carries the reported devices forward. Returns how many were new."""
    integration = session.scalar(
        select(Integration).where(Integration.code == INTEGRATION_CODE)
    )
    if integration is None:  # pragma: no cover - row comes from the migration
        raise RuntimeError("Anbindung meross fehlt in der Nachschlagetabelle")
    capability = session.scalar(
        select(DeviceCapability).where(DeviceCapability.code == SWITCH_CAPABILITY)
    )

    new_devices = 0
    for found in devices:
        device = session.scalar(
            select(Device).where(
                Device.integration_id == integration.id, Device.external_id == found.uuid
            )
        )
        if device is None:
            device = Device(
                integration_id=integration.id,
                external_id=found.uuid,
                display_name=found.name,
                is_enabled=True,
                first_seen_at=seen_at,
            )
            session.add(device)
            new_devices += 1
        else:
            # The display name follows the Meross app: whoever renames there wants to
            # see it here too. The assignment hangs on the uuid and survives it.
            device.display_name = found.name
        device.model = found.model or None
        if found.online:
            device.last_seen_at = seen_at
        session.flush()

        if capability is not None and _switches(found.model):
            link = session.scalar(
                select(DeviceCapabilityLink).where(
                    DeviceCapabilityLink.device_id == device.id,
                    DeviceCapabilityLink.capability_id == capability.id,
                )
            )
            if link is None:
                session.add(
                    DeviceCapabilityLink(
                        device_id=device.id, capability_id=capability.id
                    )
                )

        # The channel count is never allowed to just disappear: a multi-gang socket
        # (e.g. an MSS620, two channels) would otherwise leave no trace of anything but
        # channel 0 -- and a switching adapter built on that later would pick the wrong
        # output on every device but a single-gang one.
        channel_property = session.scalar(
            select(DeviceProperty).where(
                DeviceProperty.device_id == device.id,
                DeviceProperty.name == CHANNEL_COUNT_PROPERTY,
            )
        )
        if channel_property is None:
            channel_property = DeviceProperty(
                device_id=device.id,
                name=CHANNEL_COUNT_PROPERTY,
                value_type="numeric",
                is_readable=True,
                is_writable=False,
            )
            session.add(channel_property)
        channel_property.last_value_number = Decimal(found.channels)
        channel_property.last_value_at = seen_at
    return new_devices


async def fetch_devices(
    settings: Settings,
    transport: JsonTransport,
    cache: MerossSessionCache,
    now: datetime,
) -> list[MerossDevice] | None:
    """Fetch the device list without touching the database.

    `None` means that no reconciliation should be written: either Meross is not
    configured, a prior rejection's backoff is still running, or the cloud failed. An
    empty list is a successful response and must stay distinguishable from a failure.

    `cache` is the same `MerossSessionCache` the shadow cycle's own sign-in
    (`services/meross_session.py::ensure_transport`) uses -- see the module docstring
    for why reusing its HTTP session, not just sharing its backoff, is what matters
    here.
    """
    adopt_account(cache, settings)
    # Written as an explicit narrowing check, not `meross_credentials_configured(settings)`:
    # mypy cannot follow a boolean helper's implication that both fields below are set,
    # and `sign_in` needs both narrowed to `str`, not `str | None`.
    if settings.meross_email is None or settings.meross_password is None:
        return None

    account = valid_http_session(cache, now)
    if account is None:
        if backoff_active(cache, now):
            log.debug(
                "Meross-Geräteliste übersprungen -- noch in der Wartezeit nach Ablehnung"
            )
            return None
        try:
            account = await sign_in(
                transport,
                settings.meross_api_base,
                settings.meross_email,
                settings.meross_password.get_secret_value(),
            )
        except MerossError as exc:
            log.error("Meross-Geräteliste nicht abrufbar", extra={"grund": str(exc)})
            if not superseded(cache, settings):
                record_rejection(cache, now, exc)
            return None
        except Exception:
            if not superseded(cache, settings):
                cache.last_attempt = MerossAttempt(now, "network")
            log.exception("Meross-Geräteliste nicht abrufbar")
            return None
        if superseded(cache, settings):
            return None
        # The sign-in itself succeeded -- proof the account and the cloud-side limit
        # are fine, whatever happens to the device-list call below, and worth sharing
        # with `ensure_transport()` the same way its own sign-ins are shared here.
        record_login(cache, now, account)

    try:
        devices = await device_list(transport, settings.meross_api_base, account)
    except MerossError as exc:
        log.error("Meross-Geräteliste nicht abrufbar", extra={"grund": str(exc)})
        # The token was accepted at sign-in but the cloud no longer honours it here
        # (e.g. revoked from the Meross app since) -- mark it bad so the *next* call,
        # from either caller, signs in again instead of reusing a token that just
        # failed.
        if not superseded(cache, settings):
            cache.last_attempt = MerossAttempt(now, "list_failed")
            invalidate(cache)
        return None
    except Exception:
        if not superseded(cache, settings):
            cache.last_attempt = MerossAttempt(now, "list_failed")
        log.exception("Meross-Geräteliste nicht abrufbar")
        return None
    if superseded(cache, settings):
        return None
    cache.last_attempt = MerossAttempt(now, "devices" if devices else "empty")
    return devices
