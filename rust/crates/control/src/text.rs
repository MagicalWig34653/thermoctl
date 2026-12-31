//! German display text for physical values in reasons (`thermoctl/domain/number_text.py`).

use thermoctl_types::Decimal;

fn physical(value: Decimal, places: u32, unit: &str) -> String {
    let mut number = value.to_fixed(places);
    if !number.bytes().any(|byte| matches!(byte, b'1'..=b'9')) {
        number = Decimal::ZERO.to_fixed(places); // never "-0,0"
    }
    format!("{} {unit}", number.replace('.', ","))
}

pub fn temperature(value: Decimal) -> String {
    physical(value, 1, "°C")
}

pub fn difference(value: Decimal) -> String {
    physical(value, 2, "K")
}

pub fn difference_with(value: Decimal, places: u32) -> String {
    physical(value, places, "K")
}

pub fn percent(value: Decimal) -> String {
    physical(value, 1, "%")
}

/// A duration in the largest unit it divides into (`number_text.duration_text`).
pub fn duration(seconds: i64) -> String {
    for (factor, one, many) in [
        (86_400, "Tag", "Tage"),
        (3_600, "Stunde", "Stunden"),
        (60, "Minute", "Minuten"),
        (1, "Sekunde", "Sekunden"),
    ] {
        if seconds != 0 && seconds % factor == 0 {
            let count = seconds / factor;
            return format!("{count} {}", if count == 1 { one } else { many });
        }
    }
    format!("{seconds} Sekunden")
}
