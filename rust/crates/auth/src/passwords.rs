//! Argon2id with the parameters of argon2-cffi 25.1, the hasher Python uses.
//!
//! Python never re-hashes a password on sign-in, so neither does this.

use argon2::password_hash::{PasswordHasher, PasswordVerifier, phc::PasswordHash};
use argon2::{Algorithm, Argon2, Params, Version};

use crate::error::{Error, Result};
use crate::secret::Password;

pub const MIN_PASSWORD_LENGTH: usize = 12;

const MEMORY_KIB: u32 = 65536;
const ITERATIONS: u32 = 3;
const LANES: u32 = 4;
const HASH_LENGTH: usize = 32;

/// Slow on purpose; not for an async thread, see [`hash_password`].
pub fn hash_password_blocking(password: &Password) -> Result<String> {
    if password.expose().chars().count() < MIN_PASSWORD_LENGTH {
        return Err(Error::Refused(format!(
            "Das Passwort muss mindestens {MIN_PASSWORD_LENGTH} Zeichen haben."
        )));
    }
    let failed = Error::Internal("password hashing failed");
    let params = Params::new(MEMORY_KIB, ITERATIONS, LANES, Some(HASH_LENGTH))
        .map_err(|_| failed.clone())?;
    let hash: PasswordHash = Argon2::new(Algorithm::Argon2id, Version::V0x13, params)
        .hash_password(password.expose().as_bytes())
        .map_err(|_| failed)?;
    Ok(hash.to_string())
}

/// `false` for a wrong password and for a hash that cannot be read.
pub fn verify_password_blocking(password: &Password, hash: &str) -> bool {
    PasswordHash::new(hash).is_ok_and(|hash| {
        Argon2::default()
            .verify_password(password.expose().as_bytes(), &hash)
            .is_ok()
    })
}

pub async fn hash_password(password: &Password) -> Result<String> {
    let password = password.clone();
    tokio::task::spawn_blocking(move || hash_password_blocking(&password))
        .await
        .map_err(|_| Error::Internal("password hashing failed"))?
}

pub async fn verify_password(password: &Password, hash: &str) -> bool {
    let (password, hash) = (password.clone(), hash.to_owned());
    tokio::task::spawn_blocking(move || verify_password_blocking(&password, &hash))
        .await
        .unwrap_or(false)
}
