//! The part of `thermoctl/db/migration_lock.py` a reader needs: whoever may have a SQLite file
//! open holds `<file>.use-lock` shared, so a restore cannot swap the file underneath.

use std::fs::{self, File, OpenOptions, TryLockError};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use crate::error::{Error, Result};

fn suffixed(database: &Path, suffix: &str) -> PathBuf {
    let mut name = database.as_os_str().to_owned();
    name.push(suffix);
    name.into()
}

/// Exists while a restore is swapping the database.
pub(crate) fn restore_marker(database: &Path) -> PathBuf {
    suffixed(database, ".restore-pending")
}

fn timeout() -> Duration {
    let seconds = std::env::var("THERMOCTL_MIGRATION_LOCK_TIMEOUT_SECONDS")
        .ok()
        .and_then(|raw| raw.trim().parse::<u64>().ok())
        .filter(|seconds| *seconds > 0);
    Duration::from_secs(seconds.unwrap_or(60))
}

/// Opens the lock file without trusting what lies at its path: no link, no truncation.
fn open_lock_file(path: &Path) -> Result<File> {
    let unusable = |reason: &str| {
        Error::InUse(format!(
            "Sperrdatei {} nicht nutzbar ({reason}); Pfad und Rechte prüfen.",
            path.display()
        ))
    };
    let file = OpenOptions::new()
        .read(true)
        .mode(0o644)
        .custom_flags(libc::O_CREAT | libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)
        .map_err(|error| unusable(&error.kind().to_string()))?;
    let info = file
        .metadata()
        .map_err(|error| unusable(&error.kind().to_string()))?;
    // The effective user without `geteuid`, which would need `unsafe`.
    let me = fs::metadata("/proc/self").map(|own| own.uid()).ok();
    let parent = path.parent().filter(|p| !p.as_os_str().is_empty());
    let directory = fs::metadata(parent.unwrap_or(Path::new("."))).map(|dir| dir.uid());
    let owner = info.uid();
    let trusted = owner == 0 || Some(owner) == me || directory.is_ok_and(|uid| uid == owner);
    if !info.is_file() || info.nlink() != 1 || !trusted {
        return Err(Error::InUse(format!(
            "Sperrdatei {} ist keine eigene reguläre Datei des Dienstes; \
             prüfen und entfernen, solange alle Dienste gestoppt sind.",
            path.display()
        )));
    }
    if Some(owner) == me {
        // The service must be able to open a root-made one.
        file.set_permissions(fs::Permissions::from_mode(0o644))
            .map_err(|error| unusable(&error.kind().to_string()))?;
    }
    Ok(file)
}

/// Takes the shared use lock of a database file. Dropping the file releases it.
pub(crate) async fn use_lock(database: &Path) -> Result<File> {
    let path = suffixed(database, ".use-lock");
    if let Some(parent) = path.parent().filter(|p| !p.as_os_str().is_empty()) {
        fs::create_dir_all(parent).map_err(|error| {
            Error::InUse(format!(
                "Datenbankverzeichnis nicht nutzbar ({})",
                error.kind()
            ))
        })?;
    }
    let file = open_lock_file(&path)?;
    let deadline = Instant::now() + timeout();
    loop {
        match file.try_lock_shared() {
            Ok(()) => break,
            Err(TryLockError::WouldBlock) if Instant::now() < deadline => {
                tokio::time::sleep(Duration::from_millis(100)).await;
            }
            Err(_) => {
                return Err(Error::InUse(format!(
                    "Die SQLite-Datenbank {} wird gerade wiederhergestellt; \
                     Start abgebrochen, danach erneut versuchen.",
                    database.display()
                )));
            }
        }
    }
    if restore_marker(database).exists() {
        return Err(Error::InUse(
            "Eine Datenpunkt-Wiederherstellung ist unvollständig. Sie mit derselben \
             Kennung wiederholen, bevor der Dienst startet."
                .to_owned(),
        ));
    }
    Ok(file)
}
