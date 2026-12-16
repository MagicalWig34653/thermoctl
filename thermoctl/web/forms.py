from dataclasses import dataclass


# Deliberately NOT `frozen=True`: Python attaches its traceback to an exception when
# it's raised, and a frozen dataclass refuses exactly that. The bug only surfaces once
# the exception is passed deep enough -- in our case through FastAPI's dependency
# resolution -- and then shows up as a `FrozenInstanceError` instead of the bug you're
# actually looking for.
@dataclass
class FormError(Exception):
    """An input the user can correct -- not a fault of the service."""

    field: str
    notice: str
