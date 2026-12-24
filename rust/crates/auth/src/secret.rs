//! Secrets as types of their own, and how they are made, hashed and compared.

use std::fmt;

use base64::Engine;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use hmac::{Hmac, KeyInit, Mac};
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;

use crate::error::{Error, Result};

macro_rules! secrets {
    ($($(#[$meta:meta])* $name:ident,)+) => {
        $(
            $(#[$meta])*
            #[derive(Clone)]
            pub struct $name(String);

            impl $name {
                pub fn new(value: impl Into<String>) -> Self {
                    Self(value.into())
                }

                /// The plaintext, for the one answer or cookie it belongs in.
                pub fn expose(&self) -> &str {
                    &self.0
                }
            }

            impl fmt::Debug for $name {
                fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                    f.write_str(concat!(stringify!($name), "(<redacted>)"))
                }
            }
        )+
    };
}

secrets! {
    Password,
    /// `THERMOCTL_SECRET_KEY`.
    SecretKey,
    /// The value of the session cookie.
    SessionSecret,
    /// A whole API, OAuth access or kiosk token: `tctl_<prefix>_<secret>`.
    Token,
    RefreshToken,
    /// Identifies an authorization request between `/authorize` and the consent page.
    RequestId,
    AuthorizationCode,
    CodeVerifier,
    SetupCode,
    CsrfToken,
}

const TOKEN_PREFIX: &str = "tctl";

fn random<const N: usize>() -> Result<[u8; N]> {
    let mut bytes = [0u8; N];
    getrandom::fill(&mut bytes).map_err(|_| Error::Internal("no randomness"))?;
    Ok(bytes)
}

/// Python's `secrets.token_urlsafe(N)`.
pub(crate) fn token_urlsafe<const N: usize>() -> Result<String> {
    Ok(URL_SAFE_NO_PAD.encode(random::<N>()?))
}

/// 256 bits of randomness.
pub(crate) fn new_secret() -> Result<String> {
    token_urlsafe::<32>()
}

pub(crate) fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// What the database stores of a random secret. Passwords go through [`crate::passwords`].
pub fn hash_secret(secret: &str) -> String {
    hex(&Sha256::digest(secret.as_bytes()))
}

pub(crate) struct NewToken {
    pub plaintext: Token,
    pub prefix: String,
    pub hash: String,
}

pub(crate) fn new_token() -> Result<NewToken> {
    let prefix = hex(&random::<4>()?);
    let secret = new_secret()?;
    Ok(NewToken {
        plaintext: Token(format!("{TOKEN_PREFIX}_{prefix}_{secret}")),
        hash: hash_secret(&secret),
        prefix,
    })
}

/// The part of a token that is hashed, or `None` if it has not the form of one.
pub(crate) fn token_secret(plaintext: &str) -> Option<&str> {
    let (kind, rest) = plaintext.split_once('_')?;
    let (_prefix, secret) = rest.split_once('_')?;
    (kind == TOKEN_PREFIX).then_some(secret)
}

pub(crate) fn hmac_sha256(key: &str, message: &str) -> Result<String> {
    let mut mac = Hmac::<Sha256>::new_from_slice(key.as_bytes())
        .map_err(|_| Error::Internal("HMAC key refused"))?;
    mac.update(message.as_bytes());
    Ok(hex(&mac.finalize().into_bytes()))
}

/// Equality whose duration does not tell where two values differ.
pub(crate) fn same(a: &str, b: &str) -> bool {
    a.as_bytes().ct_eq(b.as_bytes()).into()
}
