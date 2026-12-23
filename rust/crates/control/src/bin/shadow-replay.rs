//! Replays recorded events through the control core and writes what it would have decided.
//!
//! `shadow-replay [FILE]` reads JSON lines from the file or from standard input. Each line has the
//! moment `at` and a `type`. `configuration` must come first and may come again; `restart` writes
//! the state out and reads it back; everything else is an [`Event`]. One JSON line goes to standard
//! output per event that decided something or was refused.
//!
//! A line that cannot be read is reported with its number and skipped; the exit code is then 1. If
//! it was a configuration, nothing is decided until a readable one arrives.

use std::fs::File;
use std::io::{self, BufRead, BufReader, BufWriter, ErrorKind, Write};
use std::process::ExitCode;

use serde::{Deserialize, Serialize};
use thermoctl_control::config::Configuration;
use thermoctl_control::outcome::Outcome;
use thermoctl_control::state::State;
use thermoctl_control::{Event, Rejected, step};
use thermoctl_types::Timestamp;

const CONFIGURATION: &[u8] = br#""configuration""#;

#[derive(Deserialize)]
struct Header {
    at: Timestamp,
    #[serde(rename = "type")]
    kind: String,
}

#[derive(Deserialize)]
struct ConfigurationLine {
    configuration: Configuration,
}

#[derive(Serialize)]
struct Record<'a> {
    line: usize,
    at: Timestamp,
    #[serde(rename = "type")]
    kind: &'a str,
    #[serde(flatten)]
    outcome: Option<Outcome>,
    #[serde(skip_serializing_if = "Option::is_none")]
    rejected: Option<Rejected>,
}

#[derive(Default)]
struct Replay {
    configuration: Option<Configuration>,
    state: State,
}

impl Replay {
    fn restart(&mut self) -> serde_json::Result<()> {
        self.state = serde_json::from_slice(&serde_json::to_vec(&self.state)?)?;
        Ok(())
    }

    fn apply(&mut self, header: &Header, text: &[u8]) -> Result<Result<Outcome, Rejected>, String> {
        let readable = |error: serde_json::Error| error.to_string();
        match header.kind.as_str() {
            "configuration" => {
                let line: ConfigurationLine = serde_json::from_slice(text).map_err(readable)?;
                self.configuration = Some(line.configuration);
            }
            "restart" => self.restart().map_err(readable)?,
            _ => {
                let event: Event = serde_json::from_slice(text).map_err(readable)?;
                let configuration = self
                    .configuration
                    .as_ref()
                    .ok_or("no readable configuration, nothing is decided")?;
                let state = std::mem::take(&mut self.state);
                let (state, result) = step(configuration, state, &event, header.at);
                self.state = state;
                return Ok(result);
            }
        }
        Ok(Ok(Outcome::default()))
    }
}

/// Returns whether every line could be read.
fn replay(mut input: impl BufRead, mut output: impl Write) -> io::Result<bool> {
    let mut replay = Replay::default();
    let mut all_read = true;
    let mut text = Vec::new();
    for line in 1.. {
        text.clear();
        if input.read_until(b'\n', &mut text)? == 0 {
            break;
        }
        if text.trim_ascii().is_empty() {
            continue;
        }
        let applied = serde_json::from_slice::<Header>(&text)
            .map_err(|error| error.to_string())
            .and_then(|header| Ok((replay.apply(&header, &text)?, header)));
        let (result, header) = match applied {
            Ok(applied) => applied,
            Err(error) => {
                eprintln!("line {line}: {error}");
                // It may have been a new configuration, even if only a part of it arrived. The
                // old one no longer describes the installation.
                if text
                    .windows(CONFIGURATION.len())
                    .any(|part| part == CONFIGURATION)
                {
                    replay.configuration = None;
                    eprintln!("nothing is decided until a readable configuration arrives");
                }
                all_read = false;
                continue;
            }
        };
        let (outcome, rejected) = match result {
            Ok(outcome) if outcome.is_empty() => continue,
            Ok(outcome) => (Some(outcome), None),
            Err(rejected) => (None, Some(rejected)),
        };
        let record = Record {
            line,
            at: header.at,
            kind: &header.kind,
            outcome,
            rejected,
        };
        serde_json::to_writer(&mut output, &record)?;
        output.write_all(b"\n")?;
    }
    output.flush()?;
    Ok(all_read)
}

fn main() -> ExitCode {
    let mut arguments = std::env::args_os().skip(1);
    let file = arguments.next();
    if arguments.next().is_some() {
        eprintln!("usage: shadow-replay [FILE]");
        return ExitCode::from(2);
    }
    let output = BufWriter::new(io::stdout().lock());
    let result = match file {
        None => replay(io::stdin().lock(), output),
        Some(path) => File::open(path).and_then(|file| replay(BufReader::new(file), output)),
    };
    match result {
        Ok(true) => ExitCode::SUCCESS,
        Ok(false) => ExitCode::FAILURE,
        // Whoever reads the output has seen enough.
        Err(error) if error.kind() == ErrorKind::BrokenPipe => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("{error}");
            ExitCode::FAILURE
        }
    }
}
