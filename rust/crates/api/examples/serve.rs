//! The REST router on `127.0.0.1`, for the comparison with Python. Not the service process.

use std::sync::Arc;

use thermoctl_api::{Api, rest_router};
use thermoctl_db::Db;

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut arguments = std::env::args().skip(1);
    let port: u16 = arguments
        .next()
        .ok_or("usage: serve PORT VERSION")?
        .parse()?;
    let version = arguments.next().ok_or("usage: serve PORT VERSION")?;
    let url = std::env::var("THERMOCTL_DATABASE_URL")?;
    let api = Arc::new(Api {
        db: Db::open(&url).await?,
        version,
        sending_allowed: std::env::var_os("SERVE_SENDING_ALLOWED").is_some(),
        instance: std::env::var("THERMOCTL_INSTANCE_ID").unwrap_or_default(),
        bridge: Default::default(),
        probe_start: Default::default(),
    });
    let listener = tokio::net::TcpListener::bind(("127.0.0.1", port)).await?;
    axum::serve(listener, rest_router(api)).await?;
    Ok(())
}
