//! The hub this computer is paired with through the relay, remembered between launches.
//!
//! Only PUBLIC keys and addresses are in here: the hub's routing and box keys, this machine's
//! routing key and the relay's URL. The secrets are in the identity file, and the one-time pairing
//! secret is never written anywhere at all.

use serde::{Deserialize, Serialize};
use std::fs;
use std::io;
use std::path::Path;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PairedHub {
    pub relay_url: String,
    pub hub_routing: String,
    pub hub_box: String,
    pub phone_routing: String,
}

/// `Ok(None)` is "never paired this way". A file that is THERE and cannot be read is an error and
/// is not treated as "never paired": quietly offering the code screen again would hide a real
/// fault, and re-pairing needs a fresh code from a phone.
pub fn load(path: &Path) -> Result<Option<PairedHub>, String> {
    match fs::read_to_string(path) {
        Ok(text) => serde_json::from_str(&text)
            .map(Some)
            .map_err(|e| format!("{} could not be read ({e})", path.display())),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(format!("{}: {e}", path.display())),
    }
}

/// Atomic: a sibling temp file, then a rename, so a crash leaves the old pairing or the new one.
pub fn save(path: &Path, hub: &PairedHub) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let tmp = path.with_extension("tmp");
    fs::write(&tmp, serde_json::to_string_pretty(hub).map_err(|e| e.to_string())?).map_err(|e| e.to_string())?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&tmp, fs::Permissions::from_mode(0o600)).map_err(|e| e.to_string())?;
    }
    fs::rename(&tmp, path).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tmp(name: &str) -> std::path::PathBuf {
        let d = crate::testtmp::dir().join(format!("pp-store-{}-{name}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        d.join("relay_pairing.json")
    }

    fn sample() -> PairedHub {
        PairedHub {
            relay_url: "https://r".into(),
            hub_routing: "h".into(),
            hub_box: "b".into(),
            phone_routing: "p".into(),
        }
    }

    #[test]
    fn what_was_saved_is_what_comes_back() {
        let p = tmp("rt");
        assert_eq!(load(&p).unwrap(), None);
        save(&p, &sample()).unwrap();
        assert_eq!(load(&p).unwrap(), Some(sample()));
        assert!(!p.with_extension("tmp").exists());
    }

    #[test]
    fn a_damaged_file_is_an_error_not_never_paired() {
        let p = tmp("bad");
        fs::create_dir_all(p.parent().unwrap()).unwrap();
        fs::write(&p, "{{{").unwrap();
        assert!(load(&p).is_err());
    }
}
