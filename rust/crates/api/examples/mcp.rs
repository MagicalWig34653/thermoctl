//! The MCP server over stdio, for the comparison with Python: `mcp`, with
//! `THERMOCTL_DATABASE_URL` and `THERMOCTL_MCP_TOKEN`.

use thermoctl_api::mcp::Mcp;
use thermoctl_auth::secret::Token;
use thermoctl_db::Db;

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let db = Db::open(&std::env::var("THERMOCTL_DATABASE_URL")?).await?;
    let token = Token::new(std::env::var("THERMOCTL_MCP_TOKEN")?);
    let input = tokio::io::BufReader::new(tokio::io::stdin());
    Mcp::new(db)
        .serve_stdio(&token, input, tokio::io::stdout())
        .await?;
    Ok(())
}
