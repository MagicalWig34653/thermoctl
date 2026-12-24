//! The control socket with a scripted bridge (`tests/test_matter_bridge.py`).

use std::io::{BufRead, BufReader, Write};
use std::os::unix::net::UnixListener;
use std::path::PathBuf;
use std::sync::mpsc;
use std::thread;
use std::time::Duration;

use socket2::{Domain, SockAddr, Socket, Type};

use thermoctl_devices::matter::{BridgeError, command, start_error};

const OK: &str = concat!(
    r#"{"ok":true,"version":1,"online":true,"mqttConnected":true,"port":5540,"zones":[],"#,
    r#""commissioned":false,"fabrics":[],"window":{"open":false,"kind":null,"expiresAt":null},"#,
    r#""pairing":{"qrPairingCode":"MT:EXAMPLE","manualPairingCode":"00000000000"}}"#,
    "\n"
);

fn directory(name: &str) -> PathBuf {
    let path = std::env::temp_dir().join(format!("tc-matter-{}-{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&path);
    std::fs::create_dir_all(&path).unwrap();
    path
}

/// Answers one connection with `reply` and then keeps it open for `hold`.
fn bridge(name: &str, reply: Vec<u8>, hold: Duration) -> (PathBuf, thread::JoinHandle<String>) {
    let path = directory(name);
    let listener = UnixListener::bind(path.join("control.sock")).unwrap();
    let server = thread::spawn(move || {
        let (mut stream, _) = listener.accept().unwrap();
        let mut line = String::new();
        BufReader::new(&stream).read_line(&mut line).unwrap();
        let _ = stream.write_all(&reply);
        thread::sleep(hold);
        line
    });
    (path, server)
}

fn ask(path: &std::path::Path) -> Result<thermoctl_devices::matter::Status, BridgeError> {
    command(path, "status", "status_failed", Duration::from_millis(300))
}

fn failed() -> BridgeError {
    BridgeError::Command("status_failed".to_owned())
}

#[test]
fn one_line_each_way_and_no_codes_in_debug() {
    let (path, server) = bridge("ok", OK.into(), Duration::ZERO);
    let status = ask(&path).unwrap();
    assert_eq!(server.join().unwrap(), "status\n");
    assert!(status.mqtt_connected);
    let debug = format!("{status:?}");
    assert!(
        !debug.contains("EXAMPLE") && !debug.contains("00000000000"),
        "{debug}"
    );
    assert_eq!(status.pairing.unwrap().manual_code(), "0000-000-0000");
}

#[test]
fn bad_answers() {
    for (name, reply) in [
        ("two", format!("{OK}{OK}").into_bytes()),
        ("unterminated", OK.trim_end().as_bytes().to_vec()),
        ("junk", b"nonsense\n".to_vec()),
        ("huge", vec![b'x'; 1024 * 1024 + 10]),
        ("empty", Vec::new()),
    ] {
        let (path, server) = bridge(name, reply, Duration::ZERO);
        assert_eq!(ask(&path), Err(failed()), "{name}");
        server.join().unwrap();
    }
}

#[test]
fn a_silent_bridge_is_a_timeout_and_a_missing_one_unreachable() {
    let (path, server) = bridge("silent", Vec::new(), Duration::from_millis(600));
    assert_eq!(ask(&path), Err(BridgeError::Timeout));
    server.join().unwrap();
    assert_eq!(ask(&directory("absent")), Err(BridgeError::Unreachable));
}

/// A bridge that hangs: it listens, never accepts, and its queue of waiting callers is full.
/// Linux lets a further caller wait for a place; macOS refuses it at once.
#[test]
fn a_hanging_socket_does_not_hold_the_caller() {
    let path = directory("full");
    let address = SockAddr::unix(path.join("control.sock")).unwrap();
    let listener = Socket::new(Domain::UNIX, Type::STREAM, None).unwrap();
    listener.bind(&address).unwrap();
    listener.listen(0).unwrap();
    let mut waiting = Vec::new();
    for _ in 0..1024 {
        let caller = Socket::new(Domain::UNIX, Type::STREAM, None).unwrap();
        caller.set_nonblocking(true).unwrap();
        if caller.connect(&address).is_err() {
            break;
        }
        waiting.push(caller);
    }
    assert!(waiting.len() < 1024, "the queue never filled");
    let (done, answer) = mpsc::channel();
    let asked = path.clone();
    thread::spawn(move || {
        let _ = done.send(ask(&asked));
    });
    let answer = answer.recv_timeout(Duration::from_secs(3));
    assert_eq!(
        answer.expect("connect hangs"),
        Err(BridgeError::Unreachable)
    );
}

#[test]
fn start_errors_are_redacted_shortened_and_bounded() {
    let path = directory("error");
    assert_eq!(start_error(&path), None);
    let file = path.join("last-error.json");
    let long = "x".repeat(600);
    std::fs::write(
        &file,
        format!(r#"{{"message":"code 1234-567-8901 {long}"}}"#),
    )
    .unwrap();
    let message = start_error(&path).unwrap();
    assert!(message.starts_with("code *** x") && message.chars().count() == 500);
    std::fs::write(&file, format!(r#"{{"message":"{}"}}"#, "x".repeat(70_000))).unwrap();
    assert_eq!(start_error(&path), None);
}
