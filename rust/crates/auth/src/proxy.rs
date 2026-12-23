//! Who the client is behind a reverse proxy: `X-Forwarded-For` and `X-Forwarded-Proto` as
//! uvicorn's `ProxyHeadersMiddleware` reads them, which the production service runs behind.

use std::collections::HashSet;
use std::net::{IpAddr, Ipv4Addr};

use crate::text::strip;

/// uvicorn's default for `FORWARDED_ALLOW_IPS`.
pub const DEFAULT_TRUSTED: &str = "127.0.0.1,::1";

/// An address with the zone of a link-local IPv6 one, which is part of its identity.
type Address = (IpAddr, Option<String>);

/// The proxies whose headers are believed.
#[derive(Debug, Clone)]
pub struct TrustedProxies {
    everyone: bool,
    addresses: HashSet<Address>,
    /// First address and prefix length.
    networks: Vec<(IpAddr, u32)>,
    /// Whatever is neither, such as the path of a socket.
    literals: HashSet<String>,
}

/// What the trusted proxies say about a request.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Forwarded {
    /// The client's address: what throttle, audit and rate limit count by.
    pub client: Option<String>,
    /// `None`: as the connection itself.
    pub scheme: Option<&'static str>,
}

impl Default for TrustedProxies {
    fn default() -> Self {
        Self::parse(DEFAULT_TRUSTED)
    }
}

impl TrustedProxies {
    /// The value of `FORWARDED_ALLOW_IPS`: addresses and networks separated by commas, or `*`.
    pub fn parse(setting: &str) -> Self {
        let mut trusted = Self {
            everyone: setting == "*",
            addresses: HashSet::new(),
            networks: Vec::new(),
            literals: HashSet::new(),
        };
        if trusted.everyone {
            return trusted;
        }
        for host in setting.split(',').map(strip) {
            if host.contains('/') {
                if let Some(network) = network(host) {
                    trusted.networks.push(network);
                    continue;
                }
            } else if let Some(address) = address(host) {
                trusted.addresses.insert(address);
                continue;
            }
            trusted.literals.insert(host.to_owned());
        }
        trusted
    }

    fn contains(&self, host: &str) -> bool {
        if self.everyone {
            return true;
        }
        if host.is_empty() {
            return false;
        }
        let Some(address) = address(host) else {
            return self.literals.contains(host);
        };
        self.addresses.contains(&address)
            || self
                .networks
                .iter()
                .any(|(first, prefix)| masked(address.0, *prefix) == Some(*first))
    }

    /// `peer` is the other end of the connection, `headers` are all headers in their order,
    /// with lower-case names and one character per byte of the value.
    pub fn apply<'a>(
        &self,
        peer: Option<&str>,
        headers: impl IntoIterator<Item = (&'a str, &'a str)>,
    ) -> Forwarded {
        let mut forwarded = Forwarded {
            client: peer.map(str::to_owned),
            scheme: None,
        };
        if !self.everyone && !peer.is_some_and(|peer| self.contains(peer)) {
            return forwarded;
        }
        let mut proto = None;
        let mut chain = Vec::new();
        for (name, value) in headers {
            match name {
                "x-forwarded-proto" => proto = Some(value),
                "x-forwarded-for" => chain.push(value),
                _ => {}
            }
        }
        forwarded.scheme = proto.and_then(|proto| {
            ["http", "https", "ws", "wss"]
                .into_iter()
                .find(|scheme| *scheme == strip(proto))
        });
        if !chain.is_empty() {
            let chain = chain.join(", ");
            let host = self.client_of(&chain);
            if !host.is_empty() {
                forwarded.client = Some(host.to_owned());
            }
        }
        forwarded
    }

    /// Each proxy appends, so the first untrusted address from the end is the client.
    fn client_of<'a>(&self, chain: &'a str) -> &'a str {
        let first = host_of(strip(chain.split(',').next().unwrap_or_default()));
        if self.everyone {
            return first;
        }
        chain
            .rsplit(',')
            .map(|entry| host_of(strip(entry)))
            .find(|host| !self.contains(host))
            .unwrap_or(first)
    }
}

/// The host of `address`, `address:port` or `[address]:port`; anything else as it is.
fn host_of(value: &str) -> &str {
    if let Some(rest) = value.strip_prefix('[') {
        return match rest.split_once(']') {
            Some((host, after)) if after.is_empty() || after.starts_with(':') => host,
            _ => value,
        };
    }
    match value.split_once(':') {
        Some((host, port)) if !port.contains(':') && is_python_int(port) => host,
        _ => value,
    }
}

/// Whether Python's `int()` reads this.
fn is_python_int(text: &str) -> bool {
    let text = strip(text);
    let digits = text.strip_prefix(['+', '-']).unwrap_or(text);
    digits.len() <= 4300
        && digits
            .split('_')
            .all(|group| !group.is_empty() && group.bytes().all(|b| b.is_ascii_digit()))
}

fn address(text: &str) -> Option<Address> {
    match text.split_once('%') {
        None => text.parse().ok().map(|address| (address, None)),
        Some((address, zone)) => {
            let address = IpAddr::V6(address.parse().ok()?);
            (!zone.is_empty() && !zone.contains('%')).then(|| (address, Some(zone.to_owned())))
        }
    }
}

/// `None` for a prefix longer than the address.
fn masked(address: IpAddr, prefix: u32) -> Option<IpAddr> {
    match address {
        IpAddr::V4(v4) => {
            let bits = u32::from(v4);
            let host = 32u32.checked_sub(prefix)?;
            let kept = bits.checked_shr(host).unwrap_or(0);
            let bits = kept.checked_shl(host).unwrap_or(0);
            Some(IpAddr::V4(bits.into()))
        }
        IpAddr::V6(v6) => {
            let bits = u128::from(v6);
            let host = 128u32.checked_sub(prefix)?;
            let kept = bits.checked_shr(host).unwrap_or(0);
            let bits = kept.checked_shl(host).unwrap_or(0);
            Some(IpAddr::V6(bits.into()))
        }
    }
}

/// `address/prefix` as `ipaddress.ip_network` takes it: no bits set below the prefix, and for
/// IPv4 also a net mask or host mask.
fn network(text: &str) -> Option<(IpAddr, u32)> {
    let (first, prefix) = text.split_once('/')?;
    let (first, _) = address(first)?;
    let digits = !prefix.is_empty() && prefix.bytes().all(|b| b.is_ascii_digit());
    let prefix = if digits {
        prefix.parse().ok()?
    } else if first.is_ipv4() {
        let mask = u32::from(prefix.parse::<Ipv4Addr>().ok()?);
        if mask.leading_ones() + mask.trailing_zeros() == 32 {
            mask.leading_ones()
        } else if mask.leading_zeros() + mask.trailing_ones() == 32 {
            mask.leading_zeros()
        } else {
            return None;
        }
    } else {
        return None;
    };
    (masked(first, prefix) == Some(first)).then_some((first, prefix))
}
