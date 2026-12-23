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

/// A regular file with one name, of this service: owned by root, by this user or by whoever
/// owns the directory.
fn trusted_file(
    is_file: bool,
    links: u64,
    owner: u32,
    me: Option<u32>,
    directory_owner: Option<u32>,
) -> bool {
    is_file && links == 1 && (owner == 0 || Some(owner) == me || directory_owner == Some(owner))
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
    if !trusted_file(info.is_file(), info.nlink(), owner, me, directory.ok()) {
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

/// The shared use lock, released on drop.
#[derive(Debug)]
pub(crate) struct UseLock(File);

/// Unlocks by hand: an `flock` belongs to the open file, not to the descriptor, so closing
/// alone does not release it while a process being started still holds a copy.
impl Drop for UseLock {
    fn drop(&mut self) {
        // Closing releases it at the latest.
        let _ = self.0.unlock();
    }
}

/// Takes the shared use lock of a database file.
pub(crate) async fn use_lock(database: &Path) -> Result<UseLock> {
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
    let held = UseLock(file);
    if restore_marker(database).exists() {
        return Err(Error::InUse(
            "Eine Datenpunkt-Wiederherstellung ist unvollständig. Sie mit derselben \
             Kennung wiederholen, bevor der Dienst startet."
                .to_owned(),
        ));
    }
    Ok(held)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn directory(name: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!("thermoctl_rs_{name}_{}", std::process::id()));
        let _ = fs::remove_dir_all(&path);
        fs::create_dir_all(&path).expect("directory");
        path
    }

    fn lock_is_free(database: &Path) -> bool {
        let other = File::open(suffixed(database, ".use-lock")).expect("lock file");
        other.try_lock().is_ok()
    }

    /// A process forked by another thread holds a copy of the descriptor until it execs, and
    /// an `flock` lives as long as any copy. Releasing must not wait for that.
    #[tokio::test]
    async fn dropping_releases_even_while_the_descriptor_has_a_copy() {
        let directory = directory("copy");
        let database = directory.join("thermoctl.db");
        let held = use_lock(&database).await.expect("lock");
        let copy = held.0.try_clone().expect("copy, as fork makes it");
        assert!(!lock_is_free(&database), "held");
        drop(held);
        assert!(lock_is_free(&database), "released");
        drop(copy);
        let _ = fs::remove_dir_all(directory);
    }

    /// Close-on-exec: a program the service starts does not keep the lock.
    #[test]
    fn a_child_process_does_not_inherit_the_lock_file() {
        let directory = directory("cloexec");
        let database = directory.join("thermoctl.db");
        let file = open_lock_file(&suffixed(&database, ".use-lock")).expect("open");
        file.lock_shared().expect("lock");
        let mut child = std::process::Command::new("sleep")
            .arg("30")
            .spawn()
            .expect("child");
        drop(file);
        let free = lock_is_free(&database);
        child.kill().expect("stop the child");
        child.wait().expect("child");
        assert!(free);
        let _ = fs::remove_dir_all(directory);
    }

    #[test]
    fn a_lock_file_of_somebody_else_is_not_trusted() {
        // (regular file, links, owner, this user, owner of the directory)
        assert!(trusted_file(true, 1, 0, Some(1000), Some(1000)), "root");
        assert!(trusted_file(true, 1, 1000, Some(1000), Some(0)), "own");
        assert!(
            trusted_file(true, 1, 7, Some(1000), Some(7)),
            "owner of the directory"
        );
        assert!(!trusted_file(true, 1, 7, Some(1000), Some(1000)), "foreign");
        assert!(!trusted_file(true, 1, 7, None, None), "nothing known");
        assert!(
            !trusted_file(true, 2, 1000, Some(1000), Some(1000)),
            "hard link"
        );
        assert!(
            !trusted_file(false, 1, 1000, Some(1000), Some(1000)),
            "not a file"
        );
    }

    #[tokio::test]
    async fn a_hard_linked_lock_file_is_refused() {
        let directory = directory("hardlink");
        let database = directory.join("thermoctl.db");
        fs::write(directory.join("elsewhere"), b"").expect("file");
        fs::hard_link(
            directory.join("elsewhere"),
            suffixed(&database, ".use-lock"),
        )
        .expect("link");
        assert!(matches!(use_lock(&database).await, Err(Error::InUse(_))));
        let _ = fs::remove_dir_all(directory);
    }
}
