//! JSON written byte for byte like Python's `json.dumps`. What a device or Home Assistant
//! receives is compared with Python, so separators, escapes and float notation matter.

use std::fmt::Write as _;

use serde_json::Value;
use thermoctl_types::Decimal;

/// A JSON value that keeps the order of its fields.
#[derive(Debug, Clone, PartialEq)]
pub enum Json {
    Null,
    Bool(bool),
    Int(i64),
    Float(f64),
    Str(String),
    List(Vec<Json>),
    Object(Vec<(String, Json)>),
}

impl Json {
    /// `float(value)` of a stored decimal.
    pub fn number(value: Decimal) -> Self {
        // A `Decimal` prints as a number literal Rust reads; beyond the range it is infinite,
        // exactly as in Python.
        Json::Float(value.to_string().parse().unwrap_or(f64::NAN))
    }

    pub fn text(value: impl Into<String>) -> Self {
        Json::Str(value.into())
    }

    pub fn object<const N: usize>(fields: [(&str, Json); N]) -> Self {
        Json::Object(fields.into_iter().map(|(k, v)| (k.to_owned(), v)).collect())
    }

    /// `json.dumps(value)`
    pub fn dumps(&self) -> String {
        self.write(&Style::DEFAULT)
    }

    /// `json.dumps(value, ensure_ascii=False, separators=(",", ":"))`
    pub fn compact(&self) -> String {
        self.write(&Style {
            ascii: false,
            item: ",",
            key: ":",
            sort: false,
        })
    }

    /// `compact` with `sort_keys=True`.
    pub fn compact_sorted(&self) -> String {
        self.write(&Style {
            ascii: false,
            item: ",",
            key: ":",
            sort: true,
        })
    }

    /// `json.dumps(value, separators=(",", ":"))`
    pub fn compact_ascii(&self) -> String {
        self.write(&Style {
            ascii: true,
            item: ",",
            key: ":",
            sort: false,
        })
    }

    fn write(&self, style: &Style) -> String {
        let mut out = String::new();
        self.write_into(style, &mut out);
        out
    }

    fn write_into(&self, style: &Style, out: &mut String) {
        match self {
            Json::Null => out.push_str("null"),
            Json::Bool(value) => out.push_str(if *value { "true" } else { "false" }),
            Json::Int(value) => {
                let _ = write!(out, "{value}");
            }
            Json::Float(value) => out.push_str(&match value {
                v if v.is_nan() => "NaN".to_owned(),
                v if v.is_infinite() && *v > 0.0 => "Infinity".to_owned(),
                v if v.is_infinite() => "-Infinity".to_owned(),
                v => float_repr(*v),
            }),
            Json::Str(value) => string(value, style.ascii, out),
            Json::List(items) => {
                out.push('[');
                for (index, item) in items.iter().enumerate() {
                    if index > 0 {
                        out.push_str(style.item);
                    }
                    item.write_into(style, out);
                }
                out.push(']');
            }
            Json::Object(fields) => {
                let mut ordered: Vec<&(String, Json)> = fields.iter().collect();
                if style.sort {
                    ordered.sort_by(|a, b| a.0.cmp(&b.0));
                }
                out.push('{');
                for (index, (name, value)) in ordered.into_iter().enumerate() {
                    if index > 0 {
                        out.push_str(style.item);
                    }
                    string(name, style.ascii, out);
                    out.push_str(style.key);
                    value.write_into(style, out);
                }
                out.push('}');
            }
        }
    }
}

struct Style {
    ascii: bool,
    item: &'static str,
    key: &'static str,
    sort: bool,
}

impl Style {
    const DEFAULT: Self = Self {
        ascii: true,
        item: ", ",
        key: ": ",
        sort: false,
    };
}

fn string(value: &str, ascii: bool, out: &mut String) {
    out.push('"');
    for c in value.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            c if (c as u32) < 0x20 || (ascii && (c as u32) >= 0x7f) => {
                let mut units = [0u16; 2];
                for unit in c.encode_utf16(&mut units) {
                    let _ = write!(out, "\\u{unit:04x}");
                }
            }
            c => out.push(c),
        }
    }
    out.push('"');
}

/// Python's `repr()` of a finite float: shortest digits, exponent below 1e-4 and from 1e16.
pub fn float_repr(value: f64) -> String {
    let scientific = format!("{value:e}");
    let (mantissa, exponent) = scientific.split_once('e').unwrap_or((&scientific, "0"));
    let exponent: i32 = exponent.parse().unwrap_or(0);
    if !(-4..16).contains(&exponent) {
        let sign = if exponent < 0 { '-' } else { '+' };
        return format!("{mantissa}e{sign}{:02}", exponent.abs());
    }
    let mut text = format!("{value}");
    if !text.contains('.') {
        text.push_str(".0");
    }
    text
}

/// Python's `str()` of a value `json.loads` returned (without `parse_float`).
pub fn python_str(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        other => python_repr(other),
    }
}

fn python_repr(value: &Value) -> String {
    match value {
        Value::Null => "None".to_owned(),
        Value::Bool(true) => "True".to_owned(),
        Value::Bool(false) => "False".to_owned(),
        Value::Number(number) if number.is_f64() => number
            .as_f64()
            .map_or_else(|| number.to_string(), float_repr),
        Value::Number(number) => number.to_string(),
        Value::String(text) => quoted(text),
        Value::Array(items) => {
            let items: Vec<String> = items.iter().map(python_repr).collect();
            format!("[{}]", items.join(", "))
        }
        Value::Object(map) => {
            let fields: Vec<String> = map
                .iter()
                .map(|(k, v)| format!("{}: {}", quoted(k), python_repr(v)))
                .collect();
            format!("{{{}}}", fields.join(", "))
        }
    }
}

/// Python's `repr()` of a text.
pub fn quoted(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::from(quote);
    for c in text.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c if (c as u32) < 0x20 || (0x7f..0xa1).contains(&(c as u32)) => {
                let _ = write!(out, "\\x{:02x}", c as u32);
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn writes_like_python() {
        let value = Json::object([
            ("b", Json::Float(21.0)),
            ("a", Json::text("Über \u{1f525} \"x\"\n")),
        ]);
        assert_eq!(
            value.dumps(),
            r#"{"b": 21.0, "a": "\u00dcber \ud83d\udd25 \"x\"\n"}"#
        );
        assert_eq!(
            value.compact_sorted(),
            "{\"a\":\"Über 🔥 \\\"x\\\"\\n\",\"b\":21.0}"
        );
        for (value, text) in [
            (1e-5, "1e-05"),
            (1.5e16, "1.5e+16"),
            (0.0001, "0.0001"),
            (-0.0, "-0.0"),
            (1e15, "1000000000000000.0"),
        ] {
            assert_eq!(float_repr(value), text);
        }
    }
}
