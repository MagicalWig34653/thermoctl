"""Contract of Python's decimal arithmetic (28 significant digits, half-even)."""

import random
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP
from decimal import Decimal as D
from typing import Any

from common import case, case_file

ROUNDINGS = {"half_even": ROUND_HALF_EVEN, "half_up": ROUND_HALF_UP, "down": ROUND_DOWN}
VALUES = [
    "0", "0.0", "0.00", "-0", "-0.0", "0E-30", "0E+3", "1", "-1", "1.0", "1.00", "3", "7", "10",
    "60.0", "180", "10800", "100", "0.25", "0.30", "0.05", "0.15", "2.5", "3.5", "-2.5", "-0.04",
    "19.70", "20.05",
    "0.0006944444444444444444444444448", "0.2513888888888888888888888889",
    "9999999999999999999999999999", "0.9999999999999999999999999999", "1E+5", "1E-7", "1.5E-9",
    "0.000001", "0.0000001", "1234567890.123456789012345678",
]


def _pair(a: str, b: str) -> dict[str, Any]:
    left, right = D(a), D(b)
    return {
        "add": left + right,
        "sub": left - right,
        "mul": left * right,
        "div": left / right if right else None,
        "compare": int(left.compare(right)),
        "max": max(left, right),
        "min": min(left, right),
    }


def _single(value: str) -> dict[str, Any]:
    number = D(value)
    result: dict[str, Any] = {
        "text": number, "neg": -number, "abs": abs(number), "normalized": number.normalize(),
    }
    for places in (0, 1, 2, 4):
        step = D(1).scaleb(-places)
        result[f"fixed_{places}"] = f"{number:.{places}f}"
        for name, rounding in ROUNDINGS.items():
            result[f"quantize_{places}_{name}"] = number.quantize(step, rounding=rounding)
    return result


def _random_value(rng: random.Random) -> str:
    digits = rng.choice([1, 2, 3, 4, 9, 17, 28])
    sign = rng.choice(["", "", "-"])
    # At most 20 digits before the point, so that quantize to four places stays within 28.
    exponent = -rng.randint(max(0, digits - 20), 30)
    return str(D(f"{sign}{rng.randrange(10**digits)}E{exponent}"))


def build() -> dict[str, str]:
    cases = []
    singles = [v for v in VALUES if abs(D(v)) < D("1E+20")]
    pairs = [(a, b) for a in VALUES for b in VALUES]
    rng = random.Random(3)  # noqa: S311 - deterministic sample, not a secret
    singles += [_random_value(rng) for _ in range(150)]
    pairs += [(_random_value(rng), _random_value(rng)) for _ in range(500)]
    for index, value in enumerate(singles):
        cases.append(case(f"single_{index:04}", {"a": value, "b": None}, _single(value)))
    for index, (a, b) in enumerate(pairs):
        cases.append(case(f"pair_{index:04}", {"a": a, "b": b}, _pair(a, b)))
    return case_file("control/decimal.json", ["thermoctl/domain/pi_control.py",
                                              "thermoctl/domain/number_text.py"], cases)
