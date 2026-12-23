//! Codes stored in the database and sent over the interfaces. The text is the contract.

use std::fmt;
use std::str::FromStr;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UnknownCode {
    pub kind: &'static str,
    pub text: String,
}

impl fmt::Display for UnknownCode {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "unknown {}: {:?}", self.kind, self.text)
    }
}

impl std::error::Error for UnknownCode {}

macro_rules! codes {
    ($name:ident { $($variant:ident = $text:literal,)+ }) => {
        #[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, serde::Serialize, serde::Deserialize)]
        pub enum $name {
            $(#[serde(rename = $text)] $variant,)+
        }

        impl $name {
            pub const ALL: &[Self] = &[$(Self::$variant,)+];

            pub const fn as_str(self) -> &'static str {
                match self {
                    $(Self::$variant => $text,)+
                }
            }
        }

        impl fmt::Display for $name {
            fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str(self.as_str())
            }
        }

        impl FromStr for $name {
            type Err = UnknownCode;

            fn from_str(text: &str) -> Result<Self, UnknownCode> {
                match text {
                    $($text => Ok(Self::$variant),)+
                    _ => Err(UnknownCode { kind: stringify!($name), text: text.to_owned() }),
                }
            }
        }
    };
}

codes!(OperatingMode {
    Auto = "auto",
    Manual = "manual",
    Off = "off",
});

codes!(SensorStatus {
    Ok = "ok",
    Stale = "veraltet",
    NoSource = "keine_quelle",
});

// Outcome of a control decision (`shadow_decision.outcome_code`). `EmergencyReturn` marks the row
// written when a zone leaves emergency operation; no decision ever produces it.
codes!(ReasonCode {
    Heating = "heizen",
    Off = "aus",
    Unchanged = "unveraendert",
    BlockedMinimumDuration = "gesperrt_mindestdauer",
    WindowOpen = "fenster_offen",
    FrostSensorFailure = "frostschutz_sensorausfall",
    NoSource = "keine_quelle",
    ValveProtection = "ventilschutz",
    FrostOverridesWindow = "frostschutz_trotz_fenster_offen",
    EmergencyReturn = "notbetrieb_rueckkehr_start",
});
