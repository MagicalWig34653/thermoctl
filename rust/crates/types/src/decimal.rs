//! Decimal numbers that calculate exactly like Python's `decimal` in its default context:
//! 28 significant digits, half-even, trailing zeros kept. Common Rust decimal types limit the
//! decimal places instead and cannot hold values the controller calculates with today
//! (`0.0006944444444444444444444444448`).
//!
//! No infinities and no NaN. Exponents stay within `MAX_EXPONENT`, far beyond any physical value
//! but much tighter than Python's limit. At that limit the rules are Python's: too small a value
//! rounds towards zero, too large a one is an error, here a panic in every build.
//!
//! Which spelling of equal values (`0` or `0.00`) survives is part of the contract. `max` and
//! `min` keep `self`, as Python does; `clamp` and `Iterator::max` do not, so do not use them.

use std::cmp::Ordering;
use std::fmt;
use std::ops::{Add, Mul, Neg, Sub};
use std::str::FromStr;

use num_bigint::BigUint;
use serde::{Deserialize, Deserializer, Serialize, Serializer};

const PRECISION: usize = 28;
/// Keeps the cost of aligning two numbers bounded.
const MAX_EXPONENT: i32 = 1000;
/// Every number of 38 digits fits into `u128`.
const MAX_PARSED_DIGITS: usize = 38;

/// `(-1)^negative * coefficient * 10^exponent`. Equality and order are numeric: `1.0 == 1.00`.
#[derive(Clone, Copy)]
pub struct Decimal {
    negative: bool,
    coefficient: u128,
    exponent: i32,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Rounding {
    HalfEven,
    HalfUp,
    Down,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ParseDecimalError(String);

impl fmt::Display for ParseDecimalError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "not a decimal number: {:?}", self.0)
    }
}

impl std::error::Error for ParseDecimalError {}

fn power_of_ten(exponent: u32) -> BigUint {
    BigUint::from(10u8).pow(exponent)
}

fn digit_count(value: &BigUint) -> usize {
    value.to_string().len()
}

/// Drops the last `digits` decimal digits.
fn round_off(value: &BigUint, digits: u32, rounding: Rounding) -> BigUint {
    if digits == 0 {
        return value.clone();
    }
    let unit = power_of_ten(digits);
    let kept = value / &unit;
    let twice_rest = (value % &unit) * 2u8;
    let up = match (rounding, twice_rest.cmp(&unit)) {
        (Rounding::Down, _) | (_, Ordering::Less) => false,
        (_, Ordering::Greater) | (Rounding::HalfUp, Ordering::Equal) => true,
        (Rounding::HalfEven, Ordering::Equal) => kept.bit(0),
    };
    if up { kept + 1u8 } else { kept }
}

impl Decimal {
    pub const ZERO: Self = Self::new(0, 0);
    pub const ONE: Self = Self::new(1, 0);

    /// `coefficient * 10^exponent`, for example `new(-25, -1)` for `-2.5`. Panics if the
    /// exponent is beyond `MAX_EXPONENT`.
    pub const fn new(coefficient: i64, exponent: i32) -> Self {
        assert!(
            -MAX_EXPONENT <= exponent && exponent <= MAX_EXPONENT,
            "decimal exponent out of range"
        );
        Self {
            negative: coefficient < 0,
            coefficient: coefficient.unsigned_abs() as u128,
            exponent,
        }
    }

    pub const fn is_zero(self) -> bool {
        self.coefficient == 0
    }

    /// Rounds an exact result to the working precision.
    fn finish(negative: bool, coefficient: BigUint, exponent: i32) -> Self {
        let excess = digit_count(&coefficient).saturating_sub(PRECISION) as i32;
        let mut coefficient = round_off(&coefficient, excess as u32, Rounding::HalfEven);
        let mut exponent = exponent + excess;
        if digit_count(&coefficient) > PRECISION {
            coefficient /= 10u8; // 99…9 was rounded up to 100…0
            exponent += 1;
        }
        if exponent < -MAX_EXPONENT {
            let dropped = (-MAX_EXPONENT - exponent) as u32;
            coefficient = round_off(&coefficient, dropped, Rounding::HalfEven);
            exponent = -MAX_EXPONENT;
        }
        if coefficient == BigUint::ZERO {
            exponent = exponent.min(MAX_EXPONENT);
        }
        assert!(exponent <= MAX_EXPONENT, "decimal overflow");
        Self {
            negative,
            coefficient: coefficient.try_into().expect("28 digits fit into u128"),
            exponent,
        }
    }

    /// The coefficient written with a smaller exponent.
    fn coefficient_at(self, exponent: i32) -> BigUint {
        BigUint::from(self.coefficient) * power_of_ten((self.exponent - exponent) as u32)
    }

    /// `None` when dividing by zero.
    pub fn checked_div(self, divisor: Self) -> Option<Self> {
        if divisor.is_zero() {
            return None;
        }
        let negative = self.negative != divisor.negative;
        let ideal_exponent = self.exponent - divisor.exponent;
        if self.is_zero() {
            return Some(Self::finish(negative, BigUint::ZERO, ideal_exponent));
        }
        let dividend = BigUint::from(self.coefficient);
        let divisor = BigUint::from(divisor.coefficient);
        let shift =
            digit_count(&divisor) as i32 - digit_count(&dividend) as i32 + PRECISION as i32 + 1;
        let mut exponent = ideal_exponent - shift;
        let scale = power_of_ten(shift.unsigned_abs());
        let (dividend, divisor) = if shift >= 0 {
            (dividend * scale, divisor)
        } else {
            (dividend, divisor * scale)
        };
        let mut quotient = &dividend / &divisor;
        let nothing = BigUint::ZERO;
        if &quotient * &divisor != dividend {
            // Keeps a cut-off rest visible for the final rounding.
            if &quotient % 5u8 == nothing {
                quotient += 1u8;
            }
        } else {
            while exponent < ideal_exponent && &quotient % 10u8 == nothing {
                quotient /= 10u8;
                exponent += 1;
            }
        }
        Some(Self::finish(negative, quotient, exponent))
    }

    fn rescaled(self, exponent: i32, rounding: Rounding) -> BigUint {
        if exponent <= self.exponent {
            self.coefficient_at(exponent)
        } else {
            let dropped = (exponent - self.exponent) as u32;
            round_off(&self.coefficient.into(), dropped, rounding)
        }
    }

    /// Rounds to a number of decimal places. `None` if the result needs more than 28 digits
    /// or `places` is beyond `MAX_EXPONENT`.
    pub fn quantize(self, places: u32, rounding: Rounding) -> Option<Self> {
        if places > MAX_EXPONENT as u32 {
            return None;
        }
        let exponent = -(places as i32);
        let coefficient = self.rescaled(exponent, rounding);
        (digit_count(&coefficient) <= PRECISION).then(|| Self {
            negative: self.negative,
            coefficient: coefficient.try_into().expect("28 digits fit into u128"),
            exponent,
        })
    }

    /// Text with exactly `places` decimal places, like Python's `f"{value:.2f}"`. Panics
    /// if `places` is beyond `MAX_EXPONENT`.
    pub fn to_fixed(self, places: u32) -> String {
        assert!(places <= MAX_EXPONENT as u32, "too many decimal places");
        let digits = self
            .rescaled(-(places as i32), Rounding::HalfEven)
            .to_string();
        let places = places as usize;
        let digits = format!("{digits:0>width$}", width = places + 1);
        let (whole, fraction) = digits.split_at(digits.len() - places);
        let sign = if self.negative { "-" } else { "" };
        let point = if places > 0 { "." } else { "" };
        format!("{sign}{whole}{point}{fraction}")
    }

    /// Without trailing zeros.
    pub fn normalize(self) -> Self {
        let mut result = Self::finish(self.negative, self.coefficient.into(), self.exponent);
        if result.is_zero() {
            result.exponent = 0;
            return result;
        }
        while result.coefficient.is_multiple_of(10) && result.exponent < MAX_EXPONENT {
            result.coefficient /= 10;
            result.exponent += 1;
        }
        result
    }

    pub fn abs(self) -> Self {
        Self::finish(false, self.coefficient.into(), self.exponent)
    }
}

impl From<i64> for Decimal {
    fn from(value: i64) -> Self {
        Self::new(value, 0)
    }
}

impl Add for Decimal {
    type Output = Self;

    fn add(self, other: Self) -> Self {
        let exponent = self.exponent.min(other.exponent);
        let (left, right) = (
            self.coefficient_at(exponent),
            other.coefficient_at(exponent),
        );
        let (negative, coefficient) = if self.negative == other.negative {
            (self.negative, left + right)
        } else {
            match left.cmp(&right) {
                Ordering::Equal => (false, BigUint::ZERO),
                Ordering::Greater => (self.negative, left - right),
                Ordering::Less => (other.negative, right - left),
            }
        };
        Self::finish(negative, coefficient, exponent)
    }
}

impl Sub for Decimal {
    type Output = Self;

    fn sub(self, other: Self) -> Self {
        self + Self {
            negative: !other.negative,
            ..other
        }
    }
}

impl Mul for Decimal {
    type Output = Self;

    fn mul(self, other: Self) -> Self {
        Self::finish(
            self.negative != other.negative,
            BigUint::from(self.coefficient) * other.coefficient,
            self.exponent + other.exponent,
        )
    }
}

impl Neg for Decimal {
    type Output = Self;

    fn neg(self) -> Self {
        let negative = !self.negative && !self.is_zero();
        Self::finish(negative, self.coefficient.into(), self.exponent)
    }
}

impl Ord for Decimal {
    fn cmp(&self, other: &Self) -> Ordering {
        let exponent = self.exponent.min(other.exponent);
        let left = self.coefficient_at(exponent);
        let right = other.coefficient_at(exponent);
        let sign = |value: &Self| match (value.is_zero(), value.negative) {
            (true, _) => 0,
            (false, true) => -1,
            (false, false) => 1,
        };
        sign(self).cmp(&sign(other)).then_with(|| {
            if self.negative {
                right.cmp(&left)
            } else {
                left.cmp(&right)
            }
        })
    }

    /// `self` when both are equal, like Python; the default would return `other`.
    fn max(self, other: Self) -> Self {
        if other > self { other } else { self }
    }
}

impl PartialOrd for Decimal {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

impl PartialEq for Decimal {
    fn eq(&self, other: &Self) -> bool {
        self.cmp(other) == Ordering::Equal
    }
}

impl Eq for Decimal {}

impl fmt::Display for Decimal {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let digits = self.coefficient.to_string();
        let length = digits.len() as i32;
        let before_point = self.exponent + length;
        let plain = self.exponent <= 0 && before_point > -6;
        let point = if plain { before_point } else { 1 };
        let mut text = String::new();
        if self.negative {
            text.push('-');
        }
        if point <= 0 {
            text.push_str("0.");
            text.extend(std::iter::repeat_n('0', point.unsigned_abs() as usize));
            text.push_str(&digits);
        } else if point < length {
            let (whole, fraction) = digits.split_at(point as usize);
            text.push_str(whole);
            text.push('.');
            text.push_str(fraction);
        } else {
            text.push_str(&digits);
        }
        if point != before_point {
            text.push_str(&format!("E{:+}", before_point - point));
        }
        f.write_str(&text)
    }
}

impl fmt::Debug for Decimal {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Decimal({self})")
    }
}

impl FromStr for Decimal {
    type Err = ParseDecimalError;

    fn from_str(text: &str) -> Result<Self, ParseDecimalError> {
        parse(text).ok_or_else(|| ParseDecimalError(text.to_owned()))
    }
}

fn parse(text: &str) -> Option<Decimal> {
    let (negative, unsigned) = match text.as_bytes().first()? {
        b'-' => (true, &text[1..]),
        b'+' => (false, &text[1..]),
        _ => (false, text),
    };
    let (number, exponent) = match unsigned.split_once(['e', 'E']) {
        Some((number, exponent)) => (number, exponent.parse::<i32>().ok()?),
        None => (unsigned, 0),
    };
    let (whole, fraction) = number.split_once('.').unwrap_or((number, ""));
    let digits = format!("{whole}{fraction}");
    if digits.is_empty() || !digits.bytes().all(|byte| byte.is_ascii_digit()) {
        return None;
    }
    let exponent = exponent.checked_sub(i32::try_from(fraction.len()).ok()?)?;
    let significant = digits.trim_start_matches('0');
    if significant.len() > MAX_PARSED_DIGITS || !(-MAX_EXPONENT..=MAX_EXPONENT).contains(&exponent)
    {
        return None;
    }
    Some(Decimal {
        negative,
        coefficient: if significant.is_empty() {
            0
        } else {
            significant.parse().ok()?
        },
        exponent,
    })
}

impl Serialize for Decimal {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.collect_str(self)
    }
}

/// Only from text: a JSON number has already lost its digits.
impl<'de> Deserialize<'de> for Decimal {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let text = <std::borrow::Cow<'de, str>>::deserialize(deserializer)?;
        text.parse().map_err(serde::de::Error::custom)
    }
}
