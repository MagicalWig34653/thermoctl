//! The edges of `Decimal`: which spelling survives, and what happens beyond the exponent limit.

use std::panic::catch_unwind;

use thermoctl_types::{Decimal, Rounding};

fn d(text: &str) -> Decimal {
    text.parse().unwrap()
}

#[test]
fn max_and_min_keep_the_first_of_equal_values() {
    assert_eq!(std::cmp::max(d("0"), d("0.00")).to_string(), "0");
    assert_eq!(std::cmp::max(d("0.00"), d("0")).to_string(), "0.00");
    assert_eq!(std::cmp::min(d("0"), d("0.00")).to_string(), "0");
    assert_eq!(std::cmp::min(d("0.00"), d("0")).to_string(), "0.00");
}

#[test]
fn a_decaying_value_never_stops_the_controller() {
    let factor = d("0.1");
    let (mut zero, mut value) = (Decimal::ZERO, Decimal::ONE);
    for _ in 0..3000 {
        zero = zero * factor;
        value = value * factor;
    }
    assert_eq!(zero.to_string(), "0E-1000");
    assert!(value.is_zero());
    assert_eq!((d("0E+900") * d("0E+900")).to_string(), "0E+1000");
    assert_eq!(
        d("0E-900").checked_div(d("1E+900")).unwrap().to_string(),
        "0E-1000"
    );
}

#[test]
fn results_can_be_read_back() {
    for value in [
        d("1E-200").checked_div(d("3")).unwrap(),
        d("1E-1000").checked_div(d("3")).unwrap(),
        d("0E-150") * d("0E-150"),
        d("1.5E-999") * Decimal::ONE,
        d("10E+1000").normalize(),
    ] {
        assert_eq!(d(&value.to_string()).to_string(), value.to_string());
    }
}

#[test]
fn values_beyond_the_limit_fail_loudly() {
    assert!("1E+1001".parse::<Decimal>().is_err());
    assert!("1E-1001".parse::<Decimal>().is_err());
    assert!(d("1E+5").quantize(u32::MAX >> 1, Rounding::Down).is_none());
    assert!(d("0").quantize(u32::MAX, Rounding::Down).is_none());
    let panics: [fn() -> String; 5] = [
        || (d("1E+900") * d("1E+900")).to_string(),
        || d("1E+900").checked_div(d("1E-900")).unwrap().to_string(),
        || Decimal::new(1, i32::MAX).to_string(),
        || Decimal::new(1, i32::MIN).to_string(),
        || d("1").to_fixed(65_535),
    ];
    for (index, compute) in panics.into_iter().enumerate() {
        assert!(catch_unwind(compute).is_err(), "case {index}");
    }
}
