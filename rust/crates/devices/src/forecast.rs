//! The solar forecast of Open-Meteo with an hourly cache (`integrations/forecast.py`).

use std::time::Duration;

use jiff::Timestamp;
use jiff::civil::DateTime;
use jiff::tz::TimeZone;
use serde_json::Value;
use thermoctl_control::solar::HourlyForecast;
use thermoctl_types::Decimal;

use crate::http;
use crate::pyjson::python_str;

pub const OPEN_METEO_URL: &str = "https://api.open-meteo.com/v1/forecast";
const TIMEOUT: Duration = Duration::from_secs(10);
const TTL_SECONDS: i64 = 3600;

pub fn forecast_url(base: &str, latitude: Decimal, longitude: Decimal) -> String {
    // A decimal holds digits, sign, point and at most an exponent: only `+` needs escaping.
    let escape = |value: Decimal| value.to_string().replace('+', "%2B");
    format!(
        "{base}?latitude={}&longitude={}\
         &hourly=cloud_cover%2Cshortwave_radiation%2Cdirect_radiation\
         &timezone=UTC&forecast_days=2",
        escape(latitude),
        escape(longitude)
    )
}

/// `Err` for anything Python would raise on; the caller then has no forecast.
pub fn parse_hourly(response: &Value) -> Result<Vec<HourlyForecast>, &'static str> {
    let hourly = response
        .get("hourly")
        .and_then(Value::as_object)
        .ok_or("Open-Meteo answer without 'hourly' block")?;
    let times = hourly
        .get("time")
        .and_then(Value::as_array)
        .ok_or("Open-Meteo answer without timestamps")?;
    let column = |name: &str| match hourly.get(name).and_then(Value::as_array) {
        Some(values) if values.len() == times.len() => Ok(values.clone()),
        Some(_) => Err("Open-Meteo columns differ in length"),
        None => Ok(vec![Value::Null; times.len()]),
    };
    let clouds = column("cloud_cover")?;
    let shortwave = column("shortwave_radiation")?;
    let direct = column("direct_radiation")?;
    let number = |value: &Value| match value {
        Value::Null => Ok(None),
        other => python_str(other)
            .parse::<Decimal>()
            .map(Some)
            .map_err(|_| "Open-Meteo value is not a number"),
    };
    times
        .iter()
        .zip(clouds.iter().zip(shortwave.iter().zip(&direct)))
        .map(|(time, (cloud, (sun, beam)))| {
            number(cloud)?;
            number(sun)?;
            let time = python_str(time)
                .parse::<DateTime>()
                .ok()
                .and_then(|t| t.to_zoned(TimeZone::UTC).ok())
                .ok_or("Open-Meteo timestamp is not readable")?;
            Ok(HourlyForecast {
                time: time.timestamp(),
                direct_radiation_w_m2: number(beam)?,
            })
        })
        .collect()
}

/// The last successful fetch, per location. A failure predicts nothing: the plant keeps
/// controlling on its setpoint without a setback.
#[derive(Debug)]
pub struct ForecastCache {
    base: String,
    cached: Option<(Vec<HourlyForecast>, Timestamp, (Decimal, Decimal))>,
}

impl Default for ForecastCache {
    fn default() -> Self {
        Self::new(OPEN_METEO_URL)
    }
}

impl ForecastCache {
    pub fn new(base: impl Into<String>) -> Self {
        Self {
            base: base.into(),
            cached: None,
        }
    }

    pub async fn get(
        &mut self,
        latitude: Decimal,
        longitude: Decimal,
        now: Timestamp,
    ) -> Option<Vec<HourlyForecast>> {
        if let Some((forecast, fetched_at, place)) = &self.cached
            && *place == (latitude, longitude)
            && now.duration_since(*fetched_at).as_secs() < TTL_SECONDS
        {
            return Some(forecast.clone());
        }
        let url = forecast_url(&self.base, latitude, longitude);
        let answer = http::request(url, Vec::new(), None, TIMEOUT).await.ok()?;
        let forecast = parse_hourly(&serde_json::from_slice(&answer.body).ok()?).ok()?;
        self.cached = Some((forecast.clone(), now, (latitude, longitude)));
        Some(forecast)
    }
}
