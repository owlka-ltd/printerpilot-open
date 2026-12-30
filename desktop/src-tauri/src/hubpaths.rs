//! Where the hub keeps its files, answered the same way the hub answers it.
//!
//! This is the ONLY place in this crate that asks which operating system it is running on. It
//! mirrors `hub/printerpilot_hub/hostos.py` (`default_config_dir`) and `paths.py`
//! (`PRINTERPILOT_CONFIG_DIR` overrides it, `tokens_path` is `config/tokens.json`). If the hub
//! ever moves its config, this file is the one that has to follow -- and the test below records
//! the hub's answer as a literal string so a drift shows up as a failing test rather than as an
//! app that cannot find the hub it is installed beside.
//!
//! Why the app needs to know at all: pairing on the same machine is done by writing a token into
//! the hub's own token store (see `enrol.rs`). That is a file operation, so it needs the path.

use std::env;
use std::path::PathBuf;

/// The platform this build targets. Not read from anything at runtime -- it is the compile target,
/// which is what "which hub am I installed beside" actually means for a desktop app.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Host {
    Mac,
    Windows,
    Other,
}

pub fn host() -> Host {
    if cfg!(target_os = "windows") {
        Host::Windows
    } else if cfg!(target_os = "macos") {
        Host::Mac
    } else {
        Host::Other
    }
}

/// `%LOCALAPPDATA%`, with the same fallback the hub uses when the variable is missing.
///
/// Per-user and never roamed to another PC, because the config names THIS machine's printers.
fn local_appdata(get: &dyn Fn(&str) -> Option<String>, home: &dyn Fn() -> Option<PathBuf>) -> Option<PathBuf> {
    if let Some(v) = get("LOCALAPPDATA") {
        if !v.is_empty() {
            return Some(PathBuf::from(v));
        }
    }
    home().map(|h| h.join("AppData").join("Local"))
}

/// The hub's config directory, for a given host. Injectable so the test can ask for Windows'
/// answer from a Mac -- which is the only way to check the Windows branch from here at all.
pub fn config_dir_for(
    host: Host,
    get: &dyn Fn(&str) -> Option<String>,
    home: &dyn Fn() -> Option<PathBuf>,
) -> Option<PathBuf> {
    // The override wins on every platform, exactly as `paths.config_dir()` does. The hub's own
    // test suite drives it, and so does anyone who keeps their hub somewhere else.
    if let Some(v) = get("PRINTERPILOT_CONFIG_DIR") {
        if !v.is_empty() {
            return Some(PathBuf::from(v));
        }
    }
    match host {
        Host::Windows => local_appdata(get, home).map(|p| p.join("PrinterPilot").join("config")),
        // macOS and Linux share this: an existing hub's config stays where it is.
        Host::Mac | Host::Other => home().map(|h| h.join(".config").join("printerpilot")),
    }
}

fn env_get(k: &str) -> Option<String> {
    env::var(k).ok()
}

fn home_dir() -> Option<PathBuf> {
    // $HOME is set on the Mac and in every shell; on Windows the profile is %USERPROFILE%.
    for k in ["HOME", "USERPROFILE"] {
        if let Ok(v) = env::var(k) {
            if !v.is_empty() {
                return Some(PathBuf::from(v));
            }
        }
    }
    None
}

pub fn config_dir() -> Option<PathBuf> {
    config_dir_for(host(), &env_get, &home_dir)
}

/// `config/tokens.json` -- the hub's token store (`paths.tokens_path()`).
pub fn tokens_path() -> Option<PathBuf> {
    config_dir().map(|d| d.join("tokens.json"))
}

/// Where this app keeps the ONE thing it has to remember: the plaintext of the token it minted
/// for itself. The hub stores only a hash, so if this file is lost the app mints a new token --
/// which is why losing it is a nuisance and never a lockout.
pub fn app_state_dir_for(
    host: Host,
    get: &dyn Fn(&str) -> Option<String>,
    home: &dyn Fn() -> Option<PathBuf>,
) -> Option<PathBuf> {
    if let Some(v) = get("PRINTERPILOT_DESKTOP_STATE_DIR") {
        if !v.is_empty() {
            return Some(PathBuf::from(v));
        }
    }
    match host {
        Host::Windows => local_appdata(get, home).map(|p| p.join("PrinterPilot").join("desktop")),
        Host::Mac => home().map(|h| {
            h.join("Library")
                .join("Application Support")
                .join("com.owlkaltd.printerpilot.desktop")
        }),
        Host::Other => home().map(|h| h.join(".local").join("share").join("printerpilot-desktop")),
    }
}

pub fn app_state_dir() -> Option<PathBuf> {
    app_state_dir_for(host(), &env_get, &home_dir)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    fn fake(vars: &[(&str, &str)]) -> impl Fn(&str) -> Option<String> {
        let m: HashMap<String, String> =
            vars.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect();
        move |k: &str| m.get(k).cloned()
    }

    fn home() -> Option<PathBuf> {
        Some(PathBuf::from("/Users/someone"))
    }
    fn win_home() -> Option<PathBuf> {
        Some(PathBuf::from("C:\\Users\\someone"))
    }

    /// THE HUB'S ANSWER, WRITTEN DOWN. `hostos.default_config_dir()` returns
    /// `~/.config/printerpilot` on the Mac. If that moves and this app is not told, the app looks
    /// for a token store that is not there and pairing silently stops working -- so the literal
    /// is pinned here rather than being re-derived.
    #[test]
    fn mac_config_dir_is_dot_config_printerpilot() {
        let got = config_dir_for(Host::Mac, &fake(&[]), &home).unwrap();
        assert_eq!(got, PathBuf::from("/Users/someone/.config/printerpilot"));
    }

    /// A PATH CANNOT BE COMPARED AS A STRING ACROSS PLATFORMS, and finding that out is worth a
    /// note. `PathBuf::join` inserts the separator of the HOST it is compiled for, so these
    /// Windows paths render with `/` when the test runs on this Mac and with `\` when it runs on
    /// Windows. The first draft of these tests asserted the backslash form and failed here for
    /// that reason alone -- the code was right.
    ///
    /// So the assertion is on the COMPONENTS the path is built from, which is the thing actually
    /// being decided and is the same answer on both platforms.
    fn tail(p: &PathBuf, n: usize) -> Vec<String> {
        let all: Vec<String> = p
            .components()
            .map(|c| c.as_os_str().to_string_lossy().to_string())
            .collect();
        all[all.len().saturating_sub(n)..].to_vec()
    }

    /// `%LOCALAPPDATA%\PrinterPilot\config`, which is the Windows hub port's answer
    /// (`hostos.default_config_dir`). This is the one place Windows behaviour is checked at all
    /// from this Mac.
    #[test]
    fn windows_config_dir_is_under_local_appdata() {
        let got = config_dir_for(
            Host::Windows,
            &fake(&[("LOCALAPPDATA", "C:\\Users\\someone\\AppData\\Local")]),
            &win_home,
        )
        .unwrap();
        assert_eq!(tail(&got, 2), vec!["PrinterPilot", "config"]);
        let s = got.to_string_lossy();
        assert!(s.contains("AppData"), "{s}");
        assert!(s.starts_with("C:"), "it must stay on the drive LOCALAPPDATA named: {s}");
    }

    /// Some Windows service accounts have no LOCALAPPDATA. The hub falls back to the profile's
    /// AppData\Local rather than giving up, and so does this.
    #[test]
    fn windows_falls_back_to_the_profile_when_localappdata_is_missing() {
        let got = config_dir_for(Host::Windows, &fake(&[]), &win_home).unwrap();
        assert_eq!(tail(&got, 4), vec!["AppData", "Local", "PrinterPilot", "config"]);
        assert!(got.to_string_lossy().starts_with("C:"));
    }

    /// An empty variable is not a value. An exported-but-empty LOCALAPPDATA would otherwise put
    /// the config at `\PrinterPilot\config` on the root of the system drive -- a real directory
    /// that the hub would never look in.
    #[test]
    fn an_empty_variable_is_ignored_not_used() {
        let got = config_dir_for(Host::Windows, &fake(&[("LOCALAPPDATA", "")]), &win_home).unwrap();
        assert_eq!(tail(&got, 4), vec!["AppData", "Local", "PrinterPilot", "config"]);
        assert!(
            got.to_string_lossy().starts_with("C:\\Users\\someone"),
            "the fallback must be inside the profile, not at the drive root: {}",
            got.display()
        );
    }

    /// The override wins on BOTH platforms. The hub's suite sets it, so an app that ignored it
    /// would pair against the customer's real hub while a test hub was running.
    #[test]
    fn the_override_wins_on_every_platform() {
        for h in [Host::Mac, Host::Windows] {
            let got = config_dir_for(h, &fake(&[("PRINTERPILOT_CONFIG_DIR", "/tmp/pp-test")]), &home)
                .unwrap();
            assert_eq!(got, PathBuf::from("/tmp/pp-test"), "host {h:?}");
        }
    }

    #[test]
    fn no_home_means_no_answer_rather_than_a_guess() {
        assert!(config_dir_for(Host::Mac, &fake(&[]), &|| None).is_none());
    }

    #[test]
    fn app_state_is_separate_from_the_hubs_config_on_both_platforms() {
        let mac = app_state_dir_for(Host::Mac, &fake(&[]), &home).unwrap();
        assert_eq!(
            mac,
            PathBuf::from(
                "/Users/someone/Library/Application Support/com.owlkaltd.printerpilot.desktop"
            )
        );
        let win = app_state_dir_for(
            Host::Windows,
            &fake(&[("LOCALAPPDATA", "C:\\Users\\someone\\AppData\\Local")]),
            &win_home,
        )
        .unwrap();
        assert_eq!(tail(&win, 2), vec!["PrinterPilot", "desktop"]);
        // It must never be the hub's own config directory: this app writes its own token
        // plaintext there, and the hub's directory is the hub's to manage.
        assert_ne!(mac, config_dir_for(Host::Mac, &fake(&[]), &home).unwrap());
        assert_ne!(
            win,
            config_dir_for(
                Host::Windows,
                &fake(&[("LOCALAPPDATA", "C:\\Users\\someone\\AppData\\Local")]),
                &win_home
            )
            .unwrap()
        );
    }
}
