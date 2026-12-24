//! The part of pydantic's lax validation the REST interface and the MCP tools use, with its
//! error types, texts and contexts.

use thermoctl_devices::pyjson::Json;
use thermoctl_types::Decimal;

use crate::json::Value;

const INT: &str = "Input should be a valid integer";

/// The collected errors of one request.
#[derive(Debug, Default)]
pub struct Errors {
    /// Already written: an input may be an integer beyond `i64`.
    items: Vec<String>,
    /// An input Python could not write into the answer: it fails with 500.
    pub unwritable: bool,
}

impl Errors {
    pub fn is_empty(&self) -> bool {
        self.items.is_empty()
    }

    /// The body of the 422.
    pub fn body(self) -> String {
        format!("{{\"detail\":[{}]}}", self.items.join(","))
    }

    pub fn push(&mut self, loc: &[Loc<'_>], problem: Problem, input: Option<&Value>) {
        let input = match input {
            None => "null".to_owned(),
            Some(value) => value.echo().unwrap_or_else(|| {
                self.unwritable = true;
                String::new()
            }),
        };
        let loc = loc
            .iter()
            .map(|part| match part {
                Loc::Name(name) => Json::text(*name),
                Loc::Index(index) => Json::Int(*index),
            })
            .collect();
        let head = [
            ("type", Json::text(problem.kind)),
            ("loc", Json::List(loc)),
            ("msg", Json::Str(problem.message)),
        ]
        .map(|(name, value)| format!("\"{name}\":{}", value.compact()));
        let mut item = format!("{{{},\"input\":{input}", head.join(","));
        if !problem.context.is_empty() {
            let context = problem
                .context
                .into_iter()
                .map(|(name, value)| (name.to_owned(), value))
                .collect();
            item.push_str(",\"ctx\":");
            item.push_str(&Json::Object(context).compact());
        }
        item.push('}');
        self.items.push(item);
    }
}

#[derive(Debug, Clone, Copy)]
pub enum Loc<'a> {
    Name(&'a str),
    Index(i64),
}

#[derive(Debug, Clone)]
pub struct Problem {
    pub kind: &'static str,
    pub message: String,
    pub context: Vec<(&'static str, Json)>,
}

impl Problem {
    pub fn new(kind: &'static str, message: impl Into<String>) -> Self {
        Self {
            kind,
            message: message.into(),
            context: Vec::new(),
        }
    }

    pub fn with(mut self, name: &'static str, value: Json) -> Self {
        self.context.push((name, value));
        self
    }
}

pub type Checked<T> = std::result::Result<T, Problem>;

/// pydantic's `int`. Python's integers have no bound: beyond `i64` the value is clamped, which
/// no row has and no timedelta holds.
pub fn integer(value: &Value) -> Checked<i64> {
    let size = || {
        Problem::new(
            "int_parsing_size",
            "Unable to parse input string as an integer, exceeded maximum size",
        )
    };
    match value {
        Value::Bool(value) => Ok(i64::from(*value)),
        Value::Int(literal) => Ok(clamped(literal)),
        Value::Float(number) if !number.is_finite() => Err(Problem::new(
            "finite_number",
            "Input should be a finite number",
        )),
        Value::Float(number) if number.fract() != 0.0 => Err(Problem::new(
            "int_from_float",
            "Input should be a valid integer, got a number with a fractional part",
        )),
        Value::Float(number) if number.abs() >= 9.2e18 => Err(size()),
        Value::Float(number) => Ok(*number as i64),
        Value::Str(text) => {
            if text.len() > 4300 {
                return Err(size());
            }
            integer_text(text).ok_or_else(|| {
                Problem::new(
                    "int_parsing",
                    format!("{INT}, unable to parse string as an integer"),
                )
            })
        }
        _ => Err(Problem::new("int_type", INT)),
    }
}

fn clamped(literal: &str) -> i64 {
    literal.parse().unwrap_or(if literal.starts_with('-') {
        i64::MIN
    } else {
        i64::MAX
    })
}

/// `[ws][+-]digits[.000][ws]`, single underscores between digits.
fn integer_text(text: &str) -> Option<i64> {
    let text = text.trim();
    let text = match text.split_once('.') {
        Some((whole, zeros)) if zeros.chars().all(|c| c == '0') => whole,
        Some(_) => return None,
        None => text,
    };
    let (negative, digits) = match text.as_bytes().first() {
        Some(b'-') => (true, &text[1..]),
        Some(b'+') => (false, &text[1..]),
        _ => (false, text),
    };
    let well_formed = !digits.is_empty()
        && digits
            .split('_')
            .all(|group| !group.is_empty() && group.bytes().all(|b| b.is_ascii_digit()));
    if !well_formed {
        return None;
    }
    let digits = digits.replace('_', "");
    let sign = if negative { "-" } else { "" };
    Some(clamped(&format!("{sign}{digits}")))
}

/// pydantic's `bool`.
pub fn boolean(value: &Value) -> Checked<bool> {
    let parsing = Problem::new(
        "bool_parsing",
        "Input should be a valid boolean, unable to interpret input",
    );
    let wrong = Problem::new("bool_type", "Input should be a valid boolean");
    match value {
        Value::Bool(value) => Ok(*value),
        Value::Int(literal) => match literal.as_str() {
            "0" => Ok(false),
            "1" => Ok(true),
            // Beyond 64 bits it is not a number to pydantic any more.
            _ if literal.parse::<i64>().is_err() => Err(wrong),
            _ => Err(parsing),
        },
        Value::Float(number) if *number == 0.0 => Ok(false),
        Value::Float(number) if *number == 1.0 => Ok(true),
        Value::Float(number) if number.fract() == 0.0 && number.abs() < 9.2e18 => Err(parsing),
        Value::Str(text) => match text.to_ascii_lowercase().as_str() {
            "0" | "off" | "f" | "false" | "n" | "no" => Ok(false),
            "1" | "on" | "t" | "true" | "y" | "yes" => Ok(true),
            _ => Err(parsing),
        },
        _ => Err(wrong),
    }
}

/// pydantic's `str`.
pub fn string(value: &Value) -> Checked<String> {
    match value {
        Value::Str(text) => Ok(text.clone()),
        Value::Surrogate(_) => Err(Problem::new(
            "string_unicode",
            "Input should be a valid string, unable to parse raw data as a unicode string",
        )),
        _ => Err(Problem::new(
            "string_type",
            "Input should be a valid string",
        )),
    }
}

/// `min_length` and `max_length`, in characters.
pub fn length(text: &str, minimum: usize, maximum: usize) -> Checked<()> {
    let count = text.chars().count();
    let plural = |n: usize| if n == 1 { "" } else { "s" };
    if count < minimum {
        return Err(Problem::new(
            "string_too_short",
            format!(
                "String should have at least {minimum} character{}",
                plural(minimum)
            ),
        )
        .with("min_length", Json::Int(minimum as i64)));
    }
    if count > maximum {
        return Err(Problem::new(
            "string_too_long",
            format!(
                "String should have at most {maximum} character{}",
                plural(maximum)
            ),
        )
        .with("max_length", Json::Int(maximum as i64)));
    }
    Ok(())
}

/// A finite decimal as written: `digits` times ten to the `exponent`.
#[derive(Debug, Clone)]
pub struct Number {
    negative: bool,
    /// Without leading zeros; empty for zero.
    digits: String,
    exponent: i64,
}

impl Number {
    fn parse(text: &str) -> Option<Self> {
        let (negative, text) = match text.as_bytes().first() {
            Some(b'-') => (true, &text[1..]),
            Some(b'+') => (false, &text[1..]),
            _ => (false, text),
        };
        let (mantissa, exponent) = match text.split_once(['e', 'E']) {
            Some((mantissa, exponent)) => (mantissa, exponent.parse::<i64>().ok()?),
            None => (text, 0),
        };
        let (whole, fraction) = mantissa.split_once('.').unwrap_or((mantissa, ""));
        let all_digits = |part: &str| part.bytes().all(|b| b.is_ascii_digit());
        if (whole.is_empty() && fraction.is_empty()) || !all_digits(whole) || !all_digits(fraction)
        {
            return None;
        }
        let digits = format!("{whole}{fraction}")
            .trim_start_matches('0')
            .to_owned();
        Some(Self {
            negative,
            digits,
            exponent: exponent.saturating_sub(fraction.len() as i64),
        })
    }

    /// Decimal places after `normalize()`.
    fn places(&self) -> i64 {
        if self.digits.is_empty() {
            return 0;
        }
        let zeros = self.digits.len() - self.digits.trim_end_matches('0').len();
        self.exponent
            .saturating_add(zeros as i64)
            .saturating_neg()
            .max(0)
    }

    /// Compares with a whole number of tenths.
    fn compare_tenths(&self, tenths: i64) -> std::cmp::Ordering {
        use std::cmp::Ordering;
        let own_sign = match (self.digits.is_empty(), self.negative) {
            (true, _) => 0,
            (false, true) => -1,
            (false, false) => 1,
        };
        let other_sign = tenths.signum();
        if own_sign != other_sign {
            return own_sign.cmp(&other_sign);
        }
        if own_sign == 0 {
            return Ordering::Equal;
        }
        let other = tenths.unsigned_abs().to_string();
        // The position of the leading digit, then the digits.
        let own_top = self.exponent.saturating_add(self.digits.len() as i64);
        let other_top = other.len() as i64 - 1;
        let magnitude = own_top.cmp(&other_top).then_with(|| {
            let width = self.digits.len().max(other.len());
            let pad = |digits: &str| format!("{digits:0<width$}");
            pad(&self.digits).cmp(&pad(&other))
        });
        if own_sign < 0 {
            magnitude.reverse()
        } else {
            magnitude
        }
    }

    /// The value as the decimal type holds it. Beyond its range the value is replaced by one
    /// that every bound and every check of decimal places judges the same way.
    pub fn to_decimal(&self) -> Decimal {
        let sign = if self.negative { "-" } else { "" };
        if self.digits.is_empty() {
            let exponent = self.exponent.clamp(-20, 0);
            return format!("{sign}0E{exponent}")
                .parse()
                .unwrap_or(Decimal::ZERO);
        }
        let top = self.exponent.saturating_add(self.digits.len() as i64);
        let kept = self.digits.len().min(30);
        let mut digits = self.digits[..kept].to_owned();
        // What is cut off must not turn a value off the grid or past a bound into one on it.
        if self.digits.bytes().skip(kept).any(|digit| digit != b'0') {
            digits.replace_range(kept - 1.., "1");
        }
        let mut exponent = self
            .exponent
            .saturating_add((self.digits.len() - kept) as i64);
        if top > 20 {
            (digits, exponent) = ("1".to_owned(), 20);
        } else if top < -20 {
            (digits, exponent) = ("1".to_owned(), -20);
        }
        format!("{sign}{digits}E{exponent}")
            .parse()
            .unwrap_or(Decimal::ZERO)
    }
}

/// pydantic's `Decimal` without constraints.
pub fn number(value: &Value) -> Checked<Number> {
    let parsing = || Problem::new("decimal_parsing", "Input should be a valid decimal");
    let finite = || Problem::new("finite_number", "Input should be a finite number");
    let text = match value {
        Value::Int(literal) => literal.clone(),
        Value::Float(number) if !number.is_finite() => return Err(finite()),
        Value::Float(number) => thermoctl_devices::pyjson::float_repr(*number),
        Value::Str(text) => text.trim().replace('_', ""),
        _ => {
            return Err(Problem::new(
                "decimal_type",
                "Decimal input should be an integer, float, string or Decimal object",
            ));
        }
    };
    if let Some(number) = Number::parse(&text) {
        return Ok(number);
    }
    let word = text.trim_start_matches(['+', '-']).to_ascii_lowercase();
    let not_a_number = ["inf", "infinity"].contains(&word.as_str())
        || word
            .strip_prefix("snan")
            .or_else(|| word.strip_prefix("nan"))
            .is_some_and(|rest| rest.bytes().all(|b| b.is_ascii_digit()));
    Err(if not_a_number { finite() } else { parsing() })
}

/// Bounds of a decimal field: the value in tenths and how Python writes it.
#[derive(Debug, Clone, Copy, Default)]
pub struct Bounds {
    pub minimum: Option<(i64, &'static str, Limit)>,
    pub maximum: Option<(i64, &'static str, Limit)>,
    pub places: Option<i64>,
}

/// How a bound appears in the context of the error.
#[derive(Debug, Clone, Copy)]
pub enum Limit {
    Int(i64),
    Float(f64),
}

impl Limit {
    fn json(self) -> Json {
        match self {
            Limit::Int(value) => Json::Int(value),
            Limit::Float(value) => Json::Float(value),
        }
    }
}

pub fn decimal(value: &Value, bounds: Bounds) -> Checked<Number> {
    let number = number(value)?;
    if let Some(places) = bounds.places
        && number.places() > places
    {
        let plural = if places == 1 { "" } else { "s" };
        return Err(Problem::new(
            "decimal_max_places",
            format!("Decimal input should have no more than {places} decimal place{plural}"),
        )
        .with("decimal_places", Json::Int(places)));
    }
    if let Some((tenths, text, limit)) = bounds.minimum
        && number.compare_tenths(tenths).is_lt()
    {
        return Err(Problem::new(
            "greater_than_equal",
            format!("Input should be greater than or equal to {text}"),
        )
        .with("ge", limit.json()));
    }
    if let Some((tenths, text, limit)) = bounds.maximum
        && number.compare_tenths(tenths).is_gt()
    {
        return Err(Problem::new(
            "less_than_equal",
            format!("Input should be less than or equal to {text}"),
        )
        .with("le", limit.json()));
    }
    Ok(number)
}

pub fn greater_than(value: i64, bound: i64) -> Checked<()> {
    if value > bound {
        return Ok(());
    }
    Err(Problem::new(
        "greater_than",
        format!("Input should be greater than {bound}"),
    )
    .with("gt", Json::Int(bound)))
}

pub fn at_least(value: i64, bound: i64) -> Checked<()> {
    if value >= bound {
        return Ok(());
    }
    Err(Problem::new(
        "greater_than_equal",
        format!("Input should be greater than or equal to {bound}"),
    )
    .with("ge", Json::Int(bound)))
}

pub fn at_most(value: i64, bound: i64) -> Checked<()> {
    if value <= bound {
        return Ok(());
    }
    Err(Problem::new(
        "less_than_equal",
        format!("Input should be less than or equal to {bound}"),
    )
    .with("le", Json::Int(bound)))
}

mod moment;

pub use moment::{Moment, date, datetime};
