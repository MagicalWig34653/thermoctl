//! What a dial or a wall button does (`domain/remote_control.py`, `wall_controller.py`): the
//! decisions and their words. Writing them, the zone lock and the audit entry belong to the
//! database side.

use jiff::{SignedDuration, Timestamp};
use thermoctl_types::Decimal;

/// How far "warmer" goes when the binding names no step.
pub const DEFAULT_STEP: &str = "0.5";

pub const SETUP_INCOMPLETE: &str = "Die Einrichtung ist unvollständig.";
pub const NO_SCHEDULE: &str = "Diese Zone hat keinen Zeitplan — es gibt keine nächste Schaltung.";
pub const NO_TEMPERATURE: &str =
    "Für den nächsten Modus ist in dieser Zone keine Temperatur hinterlegt.";

/// Why a zone cannot be adjusted from outside: nothing would come of it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Lock {
    Off,
    Emergency,
}

impl Lock {
    pub fn code(self) -> &'static str {
        match self {
            Lock::Off => "off",
            Lock::Emergency => "notbetrieb",
        }
    }

    pub fn notice(self) -> &'static str {
        match self {
            Lock::Off => {
                "Die Heizung ist hier ausgeschaltet, es gilt nur der Frostschutz. Wärmer oder \
                 kälter stellen geht wieder, sobald die Betriebsart nicht mehr „Aus“ ist."
            }
            Lock::Emergency => {
                "Der Raumfühler meldet gerade keinen Wert. Die Heizung läuft deshalb in festen \
                 Abständen, ein Sollwert würde nichts ändern. Sobald der Raumfühler wieder \
                 meldet, geht es wieder."
            }
        }
    }
}

/// `stage` is the zone's sensor failure stage, if it has one.
pub fn lock(operating_mode: &str, stage: Option<&str>) -> Option<Lock> {
    if operating_mode == "off" {
        Some(Lock::Off)
    } else {
        (stage == Some("notbetrieb")).then_some(Lock::Emergency)
    }
}

/// The end of a temporary setpoint: never unbounded. `next_switch` is `None` without a
/// schedule.
pub fn temporary_end(
    now: Timestamp,
    until_next_switch: bool,
    next_switch: Option<Timestamp>,
    minutes: i64,
) -> Timestamp {
    next_switch
        .filter(|end| until_next_switch && *end > now)
        .unwrap_or_else(|| {
            now.checked_add(SignedDuration::from_secs(minutes.saturating_mul(60)))
                .unwrap_or(Timestamp::MAX)
        })
}

/// What turning a thermostat changes: the mode in effect, or the override that has no mode.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SetpointWrite {
    Mode(i64),
    /// A new override ending when the running one would.
    Override {
        ends_at: Option<Timestamp>,
    },
}

pub fn setpoint_write(
    mode_in_effect: Option<i64>,
    running_end: Option<Timestamp>,
) -> SetpointWrite {
    match mode_in_effect {
        Some(mode) => SetpointWrite::Mode(mode),
        None => SetpointWrite::Override {
            ends_at: running_end,
        },
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Button {
    Setpoint(Decimal),
    /// Brings the next schedule point forward.
    Boost,
    OperatingMode(&'static str),
}

/// `None` for a command code the lookup table does not have.
pub fn button(command: &str, step: Option<Decimal>, current: Decimal) -> Option<Button> {
    let step = step
        .filter(|s| *s != Decimal::ZERO)
        .or_else(|| DEFAULT_STEP.parse().ok())?;
    Some(match command {
        "setpoint_up" => Button::Setpoint(current + step),
        "setpoint_down" => Button::Setpoint(current - step),
        "boost" => Button::Boost,
        "mode_off" => Button::OperatingMode("off"),
        "mode_auto" => Button::OperatingMode("auto"),
        _ => return None,
    })
}

/// The step of a binding: positive, at most one decimal place as written (`0.50` has two).
pub fn check_step(step: Decimal) -> Result<(), &'static str> {
    if step <= Decimal::ZERO {
        return Err("Die Schrittweite muss größer als null sein.");
    }
    let text = step.to_string();
    let too_fine = text.contains("E-")
        || (!text.contains('E') && text.split_once('.').is_some_and(|(_, f)| f.len() > 1));
    if too_fine {
        return Err("Die Schrittweite darf höchstens eine Nachkommastelle haben.");
    }
    Ok(())
}

pub fn unknown_command(code: &str) -> String {
    format!("Den Befehl '{code}' gibt es nicht.")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn d(text: &str) -> Decimal {
        text.parse().unwrap()
    }

    fn at(text: &str) -> Timestamp {
        text.parse().unwrap()
    }

    #[test]
    fn off_and_emergency_lock_the_dial_and_other_stages_do_not() {
        assert_eq!(lock("off", Some("notbetrieb")), Some(Lock::Off));
        assert_eq!(lock("auto", Some("notbetrieb")), Some(Lock::Emergency));
        for stage in [
            None,
            Some("normal"),
            Some("ersatzquelle"),
            Some("rueckkehrpruefung"),
        ] {
            assert_eq!(lock("auto", stage), None);
        }
    }

    #[test]
    fn a_temporary_setpoint_always_ends() {
        let now = at("2026-08-31T18:00:00Z");
        let next = at("2026-08-31T22:00:00Z");
        assert_eq!(temporary_end(now, true, Some(next), 120), next);
        assert_eq!(
            temporary_end(now, false, Some(next), 45),
            at("2026-08-31T18:45:00Z")
        );
        for missing in [None, Some(now)] {
            assert_eq!(
                temporary_end(now, true, missing, 120),
                at("2026-08-31T20:00:00Z")
            );
        }
    }

    #[test]
    fn the_thermostat_adjusts_the_mode_and_only_without_one_the_override() {
        let end = Some(at("2026-08-31T22:00:00Z"));
        assert_eq!(setpoint_write(Some(3), end), SetpointWrite::Mode(3));
        assert_eq!(
            setpoint_write(None, end),
            SetpointWrite::Override { ends_at: end }
        );
    }

    #[test]
    fn buttons_step_from_the_current_setpoint() {
        let up = button("setpoint_up", None, d("21.0"));
        assert_eq!(up, Some(Button::Setpoint(d("21.5"))));
        let down = button("setpoint_down", Some(d("2.0")), d("21.0"));
        assert_eq!(down, Some(Button::Setpoint(d("19.0"))));
        assert_eq!(button("boost", None, d("21")), Some(Button::Boost));
        assert_eq!(
            button("mode_off", None, d("21")),
            Some(Button::OperatingMode("off"))
        );
        assert_eq!(button("open_window", None, d("21")), None);
    }

    #[test]
    fn a_step_is_positive_with_one_decimal_place() {
        for good in ["0.5", "1", "2.0", "1E+1"] {
            assert_eq!(check_step(d(good)), Ok(()), "{good}");
        }
        for bad in ["0", "-0.5"] {
            assert!(check_step(d(bad)).unwrap_err().contains("größer als null"));
        }
        for bad in ["0.25", "0.50", "1E-7"] {
            assert!(check_step(d(bad)).unwrap_err().contains("Nachkommastelle"));
        }
    }
}
