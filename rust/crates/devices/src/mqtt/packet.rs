//! The packets of MQTT 3.1.1 that a client needs.

use std::fmt;

/// Larger packets end the connection; `bridge/devices` of a big network stays far below.
pub const MAX_PACKET: usize = 16 * 1024 * 1024;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Packet {
    ConnAck {
        code: u8,
    },
    Publish {
        topic: String,
        payload: Vec<u8>,
        qos: u8,
        retain: bool,
        id: u16,
    },
    PubAck {
        id: u16,
    },
    PubRec {
        id: u16,
    },
    PubRel {
        id: u16,
    },
    SubAck {
        id: u16,
        codes: Vec<u8>,
    },
    PingResp,
    /// Anything else a broker may send that needs no answer.
    Other,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Malformed(pub &'static str);

impl fmt::Display for Malformed {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "malformed MQTT packet: {}", self.0)
    }
}

impl std::error::Error for Malformed {}

/// The first packet in `buffer` and its length, or `None` while it is incomplete.
pub fn decode(buffer: &[u8]) -> Result<Option<(Packet, usize)>, Malformed> {
    let Some(&first) = buffer.first() else {
        return Ok(None);
    };
    let mut length = 0usize;
    let mut header = 1;
    loop {
        let Some(&byte) = buffer.get(header) else {
            return Ok(None);
        };
        length |= usize::from(byte & 0x7f) << (7 * (header - 1));
        header += 1;
        if byte & 0x80 == 0 {
            break;
        }
        if header > 4 {
            return Err(Malformed("remaining length"));
        }
    }
    if length > MAX_PACKET {
        return Err(Malformed("too large"));
    }
    let Some(body) = buffer.get(header..header + length) else {
        return Ok(None);
    };
    Ok(Some((parse(first, body)?, header + length)))
}

fn number(body: &[u8]) -> Result<(u16, &[u8]), Malformed> {
    match body {
        [high, low, rest @ ..] => Ok((u16::from_be_bytes([*high, *low]), rest)),
        _ => Err(Malformed("too short")),
    }
}

fn parse(first: u8, body: &[u8]) -> Result<Packet, Malformed> {
    Ok(match first >> 4 {
        2 => Packet::ConnAck {
            code: *body.get(1).ok_or(Malformed("too short"))?,
        },
        3 => {
            let qos = (first >> 1) & 3;
            if qos == 3 {
                return Err(Malformed("quality of service"));
            }
            let (length, rest) = number(body)?;
            let (topic, mut rest) = rest
                .split_at_checked(length.into())
                .ok_or(Malformed("too short"))?;
            let topic = std::str::from_utf8(topic)
                .map_err(|_| Malformed("topic is not UTF-8"))?
                .to_owned();
            let mut id = 0;
            if qos > 0 {
                (id, rest) = number(rest)?;
            }
            Packet::Publish {
                topic,
                payload: rest.to_vec(),
                qos,
                retain: first & 1 != 0,
                id,
            }
        }
        4 => Packet::PubAck {
            id: number(body)?.0,
        },
        5 => Packet::PubRec {
            id: number(body)?.0,
        },
        6 => Packet::PubRel {
            id: number(body)?.0,
        },
        9 => {
            let (id, codes) = number(body)?;
            Packet::SubAck {
                id,
                codes: codes.to_vec(),
            }
        }
        13 => Packet::PingResp,
        _ => Packet::Other,
    })
}

fn frame(first: u8, body: &[u8]) -> Vec<u8> {
    let mut out = vec![first];
    let mut length = body.len();
    loop {
        let byte = (length % 128) as u8;
        length /= 128;
        out.push(if length > 0 { byte | 0x80 } else { byte });
        if length == 0 {
            break;
        }
    }
    out.extend_from_slice(body);
    out
}

/// A length-prefixed field; MQTT allows no more than 65535 bytes.
fn field(body: &mut Vec<u8>, value: &[u8]) -> Result<(), Malformed> {
    let length = u16::try_from(value.len()).map_err(|_| Malformed("field too long"))?;
    body.extend_from_slice(&length.to_be_bytes());
    body.extend_from_slice(value);
    Ok(())
}

/// A clean session without a will.
pub fn connect(
    client_id: &str,
    username: Option<&str>,
    password: Option<&str>,
    keep_alive_s: u16,
) -> Result<Vec<u8>, Malformed> {
    let mut body = Vec::new();
    field(&mut body, b"MQTT")?;
    let mut flags = 0x02;
    if username.is_some() {
        flags |= 0x80;
        if password.is_some() {
            flags |= 0x40;
        }
    }
    body.extend_from_slice(&[4, flags]);
    body.extend_from_slice(&keep_alive_s.to_be_bytes());
    field(&mut body, client_id.as_bytes())?;
    if let Some(username) = username {
        field(&mut body, username.as_bytes())?;
        if let Some(password) = password {
            field(&mut body, password.as_bytes())?;
        }
    }
    Ok(frame(0x10, &body))
}

/// `id` is used for a quality of service above 0.
pub fn publish(
    topic: &str,
    payload: &[u8],
    qos: u8,
    retain: bool,
    id: u16,
) -> Result<Vec<u8>, Malformed> {
    if topic.is_empty() || topic.contains(['+', '#', '\0']) {
        return Err(Malformed("topic to publish to"));
    }
    let mut body = Vec::new();
    field(&mut body, topic.as_bytes())?;
    if qos > 0 {
        body.extend_from_slice(&id.to_be_bytes());
    }
    body.extend_from_slice(payload);
    if body.len() > MAX_PACKET {
        return Err(Malformed("too large"));
    }
    Ok(frame(0x30 | (qos << 1) | u8::from(retain), &body))
}

pub fn subscribe(id: u16, topic: &str, qos: u8) -> Result<Vec<u8>, Malformed> {
    let mut body = id.to_be_bytes().to_vec();
    field(&mut body, topic.as_bytes())?;
    body.push(qos);
    Ok(frame(0x82, &body))
}

pub fn acknowledge(kind: AckKind, id: u16) -> Vec<u8> {
    let first = match kind {
        AckKind::PubAck => 0x40,
        AckKind::PubRec => 0x50,
        AckKind::PubComp => 0x70,
    };
    frame(first, &id.to_be_bytes())
}

#[derive(Debug, Clone, Copy)]
pub enum AckKind {
    PubAck,
    PubRec,
    PubComp,
}

pub const PING_REQUEST: [u8; 2] = [0xc0, 0];
pub const DISCONNECT: [u8; 2] = [0xe0, 0];

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn publish_round_trip() {
        let long = vec![7u8; 20_000];
        let bytes = publish("a/b", &long, 1, true, 9).unwrap();
        let (packet, used) = decode(&bytes).unwrap().unwrap();
        assert_eq!(used, bytes.len());
        assert_eq!(
            packet,
            Packet::Publish {
                topic: "a/b".to_owned(),
                payload: long,
                qos: 1,
                retain: true,
                id: 9
            }
        );
        for cut in [0, 1, 2, bytes.len() - 1] {
            assert_eq!(decode(&bytes[..cut]), Ok(None), "{cut}");
        }
    }

    #[test]
    fn hostile_input_is_refused() {
        assert!(decode(&[0x30, 0xff, 0xff, 0xff, 0xff]).is_err());
        assert!(decode(&[0x30, 0xff, 0xff, 0xff, 0x7f]).is_err());
        assert!(decode(&[0x30, 2, 0xff, 0xff]).is_err());
        assert!(decode(&[0x36, 4, 0, 1, b'a', 0]).is_err());
        assert!(publish("a/#", b"", 0, false, 0).is_err());
    }
}
