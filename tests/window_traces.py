"""Temperature histories rebuilt from real sensors, for the window-drop replay tests.

Only offsets in seconds and temperatures -- no room names, no dates. Two sources: a
winter log with one value per minute (stored as change points, `raster_s=60`, and
expanded back to the minute raster by `readings()`), and raw sensor reports
(`raster_s=0`). None of the airings was confirmed by a window contact; they are
identified by their shape (sudden fall, then recovery).
"""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Trace:
    raster_s: int
    end_s: int
    points: tuple[str, ...]
    onset_s: int = 0

    def readings(self) -> list[tuple[int, Decimal]]:
        points = [
            (int(offset), Decimal(value))
            for offset, value in (token.split(":") for token in " ".join(self.points).split())
        ]
        if not self.raster_s:
            return points
        expanded: list[tuple[int, Decimal]] = []
        for index, (offset, value) in enumerate(points):
            until = points[index + 1][0] if index + 1 < len(points) else self.end_s + 1
            expanded.extend((step, value) for step in range(offset, until, self.raster_s))
        return expanded


# Airing, winter, room A: 20.5 -> 18.4 within twenty minutes, then recovery.
AIRING_A = Trace(
    raster_s=60,
    end_s=5904,
    onset_s=2345,
    points=(
        "0:20.5 2300:20.4 2425:20.1 2675:19.5 2860:19.0 3235:18.5 3360:18.4 3608:19.0 ",
        "3981:19.5 4476:19.7 4972:19.8 5472:20.0 5532:19.9",
    ),
)

# Airing, winter, room A, heating on: 19.6 -> 17.0, recovery after closing.
AIRING_B = Trace(
    raster_s=60,
    end_s=6223,
    onset_s=2046,
    points=(
        "0:19.9 120:19.6 2231:19.1 2411:18.6 2772:18.0 2832:17.9 3373:17.4 3802:17.0 ",
        "4528:17.4 5250:17.8",
    ),
)

# Airing, winter, room A: 20.0 -> 18.7, quick rebound.
AIRING_C = Trace(
    raster_s=60,
    end_s=6210,
    onset_s=2343,
    points=(
        "0:20.1 906:20.0 2349:19.5 2710:18.9 3070:18.7 3565:19.2 3805:19.3 4166:19.4 ",
        "5428:19.8 6150:19.9",
    ),
)

# Airing, winter, room B: a 2.5 K step, slow recovery.
AIRING_D = Trace(
    raster_s=60,
    end_s=5923,
    onset_s=2043,
    points=(
        "0:18.1 2552:15.6 3153:15.4 4895:16.4 5015:16.6 5616:16.9",
    ),
)

# Airing, late summer, SNZB-02 that reports every ten minutes or on change:
# 23.2 -> 22.34, then recovery. Raw reports, including the repeated ones.
AIRING_E = Trace(
    raster_s=0,
    end_s=8409,
    onset_s=3491,
    points=(
        "0:23.24 600:23.24 1200:23.19 1800:23.32 2400:23.25 3001:23.19 4595:22.56 4808:22.34 ",
        "5408:22.39 6008:22.54 6609:22.6 7209:22.71 7809:22.75 8409:22.81",
    ),
)

# Airing, winter, room A, heating on: 19.5 -> 17.7 in steps, then recovery.
AIRING_F = Trace(
    raster_s=60,
    end_s=5938,
    onset_s=1786,
    points=(
        "0:19.3 301:19.5 1948:18.8 2549:18.3 3522:17.8 3707:17.7 4792:18.3",
    ),
)

# Airing, winter, room A, heating on: 19.3 -> 18.2, then slow recovery.
AIRING_G = Trace(
    raster_s=60,
    end_s=5904,
    onset_s=2041,
    points=(
        "0:19.3 1869:18.8 2469:18.2 2955:18.4 3557:18.7 4700:18.9",
    ),
)

# Normal cooling, winter, floor heating after the night setback: 20.5 -> 19.4 in
# two hours (about 0.55 K/h), 0.1 K steps.
COOLING_NIGHT_SETBACK = Trace(
    raster_s=60,
    end_s=9600,
    points=(
        "0:20.8 60:20.7 720:20.6 1800:20.5 2460:20.4 3300:20.3 3840:20.2 4440:20.1 4860:20.0 ",
        "5400:19.9 6120:19.8 6960:19.7 7620:19.6 8520:19.5 9300:19.4 9360:19.5 9480:19.4",
    ),
)

# Normal cooling, winter, evening with heating off: 20.3 -> 19.1 within an hour.
COOLING_EVENING = Trace(
    raster_s=60,
    end_s=6273,
    points=(
        "0:20.1 300:20.3 1515:20.0 2125:19.7 2726:19.5 3929:19.3 4530:19.1 5131:19.0 ",
        "5732:18.8",
    ),
)

# Fast but steady cooling, winter morning, heating off: 18.1 -> 16.7 in an hour.
COOLING_MORNING_FAST = Trace(
    raster_s=60,
    end_s=5958,
    points=(
        "0:17.9 963:18.1 1565:17.8 2167:17.5 2768:17.3 3370:17.1 3972:16.9 4574:16.7 ",
        "5175:16.6 5777:16.7",
    ),
)

# Noise, no event: a motion sensor's thermometer jumping by up to 0.65 K.
NOISY_SENSOR = Trace(
    raster_s=0,
    end_s=5059,
    points=(
        "0:24.76 42:24.76 52:24.76 138:24.76 152:24.76 167:24.76 204:24.76 297:24.53 ",
        "479:24.53 489:24.53 492:24.53 502:24.53 595:24.79 892:24.57 1190:24.49 1488:24.91 ",
        "1785:24.57 2083:24.36 2381:24.39 2449:24.39 2678:24.14 2976:24.5 3274:24.61 ",
        "3571:24.47 3869:24.49 4074:24.49 4166:24.52 4464:24.5 4762:24.42 5059:24.23",
    ),
)

# Bathroom after a shower: +1.6 K in three minutes, then falling back. The fall from
# the peak is steep, but the room never gets colder than before.
AFTER_SHOWER = Trace(
    raster_s=0,
    end_s=2648,
    points=(
        "0:24.6 182:24.6 481:24.6 547:24.7 577:24.6 613:24.7 643:24.6 673:24.7 703:24.6 ",
        "732:24.7 762:24.7 792:24.7 822:24.6 865:24.6 868:24.6 871:24.6 874:24.6 877:24.6 ",
        "1122:24.6 1181:24.7 1211:24.7 1241:24.7 1271:24.7 1300:24.7 1357:24.7 1417:24.7 ",
        "1442:24.7 1568:24.7 1588:24.7 1600:24.7 1623:24.7 1784:24.7 1834:24.8 1859:24.8 ",
        "1879:24.8 1990:24.8 2035:24.8 2101:24.8 2126:24.8 2134:24.8 2151:24.8 2157:24.8 ",
        "2174:24.8 2282:24.8 2297:24.9 2307:24.9 2317:24.9 2327:25.1 2357:25.4 2386:25.7 ",
        "2392:25.7 2402:25.7 2412:25.7 2416:26 2422:26 2432:26 2442:26 2446:26.2 2452:26.2 ",
        "2462:26.2 2473:26.2 2476:26.3 2483:26.3 2506:26.2 2538:26.1 2568:26 2598:25.9 ",
        "2628:25.8 2648:25.8",
    ),
)

# The known limit: a coarse sensor jittering, 0.8 K down for five minutes.
# This does trigger at the default threshold; such a sensor needs a higher one
# (silent from 1.1 K).
JITTERY_SENSOR = Trace(
    raster_s=60,
    end_s=5329,
    points=(
        "0:19.7 436:19.4 745:19.7 1612:19.9 1921:19.4 2170:19.7 2479:18.9 2791:19.7 3098:19.2 ",
        "3407:19.4 3968:19.2 4584:18.9 4895:19.2",
    ),
)

AIRINGS = {
    "airing_a": AIRING_A,
    "airing_b": AIRING_B,
    "airing_c": AIRING_C,
    "airing_d": AIRING_D,
    "airing_e_sparse_sensor": AIRING_E,
    "airing_f": AIRING_F,
    "airing_g": AIRING_G,
}
NOT_AIRINGS = {
    "night_setback": COOLING_NIGHT_SETBACK,
    "evening": COOLING_EVENING,
    "morning_fast": COOLING_MORNING_FAST,
    "noisy_sensor": NOISY_SENSOR,
    "after_shower": AFTER_SHOWER,
}
