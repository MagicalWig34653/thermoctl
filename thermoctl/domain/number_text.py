"""German display text for physical values in rule explanations."""

from decimal import Decimal


def _physical_text(value: Decimal, places: int, unit: str) -> str:
    rounded = f"{value:.{places}f}"
    if Decimal(rounded) == 0:
        rounded = f"{Decimal(0):.{places}f}"
    return f"{rounded.replace('.', ',')} {unit}"


def temperature_text(value: Decimal) -> str:
    return _physical_text(value, 1, "°C")


def difference_text(value: Decimal, *, places: int = 2) -> str:
    return _physical_text(value, places, "K")


def percent_text(value: Decimal) -> str:
    return _physical_text(value, 1, "%")


def humidity_text(value: Decimal) -> str:
    """Relative Feuchte in ganzen Prozent -- so zeigt sie eine Anzeige wie der SNZB-02UL."""
    return _physical_text(value, 0, "%")


def plain_number_text(value: Decimal) -> str:
    """Eine Zahl, wie sie dasteht: ohne überzählige Nullen, mit Komma und echtem Minuszeichen."""
    text = format(value.normalize(), "f").replace(".", ",")
    return "0" if text in {"-0", "0"} else text.replace("-", "−")


def range_text(minimum: Decimal | None, maximum: Decimal | None, unit: str | None) -> str | None:
    """Wertebereich in Worten: „5 bis 95 %“, „−10 bis 10 °C“, „0,5 bis 2,5 °C“; ohne Grenzen None.

    Mit nur einer Grenze „ab …“ bzw. „bis …“. Vor der Einheit steht ein geschütztes Leerzeichen
    (U+00A0): „°C“ oder „%“ bricht sonst auf schmalen Bildschirmen allein in die nächste Zeile.
    """
    suffix = f"\u00a0{unit}" if unit else ""
    if minimum is not None and maximum is not None:
        return f"{plain_number_text(minimum)} bis {plain_number_text(maximum)}{suffix}"
    if minimum is not None:
        return f"ab {plain_number_text(minimum)}{suffix}"
    if maximum is not None:
        return f"bis {plain_number_text(maximum)}{suffix}"
    return None


def duration_text(seconds: int) -> str:
    """A duration in the largest unit it divides into, as the settings show it."""
    for factor, one, many in ((86400, "Tag", "Tage"), (3600, "Stunde", "Stunden"),
                              (60, "Minute", "Minuten"), (1, "Sekunde", "Sekunden")):
        if seconds and seconds % factor == 0:
            count = seconds // factor
            return f"{count} {one if count == 1 else many}"
    return f"{seconds} Sekunden"
