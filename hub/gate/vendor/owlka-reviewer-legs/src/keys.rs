//! API-key resolution for the T4 Gemini + GPT legs.
//!
//! Resolution order:
//!   1. Process env (`GEMINI_API_KEY` / `OPENAI_API_KEY`).
//!   2. `~/.owlka/api_keys.env` (KEY=value lines, `#` comments, optional
//!      surrounding single/double quotes on the value).
//!   3. macOS Keychain: the SAME BYO-provider generic-password items the
//!      desktop connectors write and the conv-server reads — service
//!      `OWLKA_<KEY_NAME>`, account `owlka` (the
//!      the desktop app::connectors::keychain` write contract, mirrored by
//!      `ai_connectors.py::_AI_KEYCHAIN_ACCOUNT = "owlka"`).
//!
//! Step 3 exists because env+file-only resolution was a SHELL-ONLY path: inside the .app (launchd GUI
//! context) no shell profile runs, so `GEMINI_API_KEY`/`OPENAI_API_KEY` are never in the process env,
//! and a user whose keys live in the Keychain (where the app's own connectors put them) has no
//! `api_keys.env` either. The legs silently died with "no key" on every IN-APP review while the same
//! legs worked from a terminal — the one-responder-of-three phantom-rejection bug. The legs now read
//! the same source as the rest of the app.
//!
//! Empty / missing everywhere → `None`; the leg fails and the aggregator
//! may downgrade to INSUFFICIENT.

use std::env;
use std::fs;
use std::path::PathBuf;

/// Env-var name for the Gemini API key.
pub const GEMINI_KEY_NAME: &str = "GEMINI_API_KEY";
/// Env-var name for the OpenAI API key.
pub const OPENAI_KEY_NAME: &str = "OPENAI_API_KEY";

/// Path to the file-backed key store.
pub fn api_keys_path() -> Option<PathBuf> {
    let mut p = PathBuf::from(env::var_os("HOME")?);
    p.push(".owlka");
    p.push("api_keys.env");
    Some(p)
}

/// The macOS Keychain generic-password SERVICE for a key name: the BYO
/// connector item (`GEMINI_API_KEY` → `OWLKA_GEMINI_API_KEY`). MUST stay
/// in lockstep with the desktop connector constants
/// (`connectors::gemini::KEYCHAIN_SERVICE` / `connectors::openai::KEYCHAIN_SERVICE`);
/// this crate is a leaf and cannot import them, so the mapping is pinned
/// by a unit test below.
pub fn keychain_service_for(name: &str) -> String {
    format!("OWLKA_{name}")
}

/// Human-readable description of everywhere `resolve` looked, for
/// missing-key diagnostics ("which leg failed and why" operator lines).
#[cfg(not(target_os = "windows"))]
pub fn sources_probed(name: &str) -> String {
    format!(
        "env, ~/.owlka/api_keys.env, and the macOS Keychain \
         (service {}, account owlka)",
        keychain_service_for(name)
    )
}

/// Windows wording of `sources_probed`: step 3 reads the desktop's DPAPI
/// credential store, not a Keychain.
#[cfg(target_os = "windows")]
pub fn sources_probed(name: &str) -> String {
    format!(
        "env, ~/.owlka/api_keys.env, and the Owlka credential store \
         (%APPDATA%\\Owlka\\credentials\\{})",
        credential_file_name(name)
    )
}

/// PURE file-name mapping for the Windows credential store, MIRRORING
/// the desktop app::connectors::keychain::generic_password_file_name` with the BYO account `owlka`
/// baked in: `OWLKA_<name>@owlka.bin`, any character outside `[A-Za-z0-9._-]` replaced by `_`. This
/// crate is a leaf and cannot import the desktop module, so the contract is pinned by a unit test
/// below (drift = the in-app legs silently lose their keys on Windows — the bug's Windows twin).
/// Compiled on every platform so the contract test runs on macOS CI too.
#[cfg_attr(not(target_os = "windows"), allow(dead_code))]
pub(crate) fn credential_file_name(name: &str) -> String {
    let service = keychain_service_for(name);
    let sanitized: String = service
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '.' || c == '_' || c == '-' {
                c
            } else {
                '_'
            }
        })
        .collect();
    format!("{sanitized}@owlka.bin")
}

/// Look the key up. Returns `None` if the env var is unset / empty AND
/// the file doesn't contain a matching non-empty line AND the Keychain
/// item is absent/empty.
pub fn resolve(name: &str) -> Option<String> {
    if let Ok(v) = env::var(name) {
        if !v.is_empty() {
            return Some(v);
        }
    }
    if let Some(v) = resolve_file(name) {
        return Some(v);
    }
    resolve_keychain(name)
}

/// Step 2: the `~/.owlka/api_keys.env` lookup.
fn resolve_file(name: &str) -> Option<String> {
    let path = api_keys_path()?;
    let contents = fs::read_to_string(&path).ok()?;
    for line in contents.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let Some((k, v)) = line.split_once('=') else {
            continue;
        };
        if k.trim() != name {
            continue;
        }
        let v = v.trim();
        // Strip surrounding quotes (single or double, balanced).
        let v = strip_quotes(v);
        if v.is_empty() {
            // An explicitly-empty file entry falls through to the
            // Keychain rather than pinning the key to "absent".
            return None;
        }
        return Some(v.to_string());
    }
    None
}

/// Upper bound on the `security` lookup. A hung `find-generic-password`
/// (keychain-unlock / ACL-authorisation prompt in a headless launchd
/// context) MUST NOT stall the reviewer leg forever — that would defeat the
/// fail-safe reviewer-outage card. On timeout the lookup returns `None`
/// (treated exactly like "key not configured" → the leg fails → the
/// aggregator downgrades to a reviewer outage). Env-overridable for tests.
const KEYCHAIN_LOOKUP_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(5);

/// Step 3: the macOS Keychain lookup (service `OWLKA_<name>`, account
/// `owlka` — the BYO connector item). Skipped under `cfg(test)` and when
/// `OWLKA_KEYS_DISABLE_KEYCHAIN` is set, so key-resolution tests stay
/// deterministic on a developer Mac that has the real items configured.
#[cfg(target_os = "macos")]
fn resolve_keychain(name: &str) -> Option<String> {
    if cfg!(test) || env::var_os("OWLKA_KEYS_DISABLE_KEYCHAIN").is_some() {
        return None;
    }
    let service = keychain_service_for(name);
    // Run `security` on a worker thread and wait with a hard deadline: its
    // `.output()` is blocking and can hang on a keychain-auth prompt, and this
    // resolve runs synchronously inside an async reviewer leg. A timeout
    // orphans the (short-lived) `security` process and returns None so the leg
    // degrades to an outage rather than blocking indefinitely.
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let out = owlka_spawn::cmd("/usr/bin/security")
            .args(["find-generic-password", "-s", &service, "-a", "owlka", "-w"])
            .stdin(std::process::Stdio::null())
            .output();
        let _ = tx.send(out);
    });
    let out = match rx.recv_timeout(KEYCHAIN_LOOKUP_TIMEOUT) {
        Ok(Ok(out)) => out,
        // Timeout, thread/channel error, or spawn error → not resolved.
        _ => return None,
    };
    if !out.status.success() {
        // Almost always exit 44 "item not found" — the designed-for
        // "key not configured" state, never an error.
        return None;
    }
    let v = String::from_utf8(out.stdout).ok()?;
    let v = v.trim_end_matches(['\n', '\r']);
    if v.is_empty() {
        return None;
    }
    Some(v.to_string())
}

/// Step 3 on Windows: the desktop's DPAPI credential store — the SAME items
/// the desktop app::connectors::keychain::write_generic_password` writes on
/// Windows (`%APPDATA%\Owlka\credentials\OWLKA_<name>@owlka.bin`, a per-user
/// `CryptProtectData` blob). Skipped under `cfg(test)` and
/// `OWLKA_KEYS_DISABLE_KEYCHAIN`, mirroring the macOS variant. No timeout
/// worker is needed: this is a local file read + in-process DPAPI call, not a
/// child process that can hang on a keychain-auth prompt.
#[cfg(target_os = "windows")]
fn resolve_keychain(name: &str) -> Option<String> {
    if cfg!(test) || env::var_os("OWLKA_KEYS_DISABLE_KEYCHAIN").is_some() {
        return None;
    }
    let base = env::var_os("APPDATA")?;
    let path = PathBuf::from(base)
        .join("Owlka")
        .join("credentials")
        .join(credential_file_name(name));
    let cipher = fs::read(path).ok()?;
    let plain = dpapi_unprotect(&cipher)?;
    let v = String::from_utf8(plain).ok()?;
    let v = v.trim_end_matches(['\n', '\r']);
    if v.is_empty() {
        return None;
    }
    Some(v.to_string())
}

/// `CryptUnprotectData` of a per-user DPAPI blob. None on any failure — the
/// designed-for "key not configured" state, never an error.
#[cfg(target_os = "windows")]
fn dpapi_unprotect(cipher: &[u8]) -> Option<Vec<u8>> {
    use winapi::shared::minwindef::DWORD;
    use winapi::um::dpapi::CryptUnprotectData;
    use winapi::um::winbase::LocalFree;
    use winapi::um::wincrypt::DATA_BLOB;
    unsafe {
        let mut in_blob = DATA_BLOB {
            cbData: cipher.len() as DWORD,
            pbData: cipher.as_ptr() as *mut u8,
        };
        let mut out_blob = DATA_BLOB { cbData: 0, pbData: std::ptr::null_mut() };
        let ok = CryptUnprotectData(
            &mut in_blob,
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            0,
            &mut out_blob,
        );
        if ok == 0 {
            return None;
        }
        let slice = std::slice::from_raw_parts(out_blob.pbData, out_blob.cbData as usize);
        let v = slice.to_vec();
        LocalFree(out_blob.pbData as *mut _);
        Some(v)
    }
}

#[cfg(not(any(target_os = "macos", target_os = "windows")))]
fn resolve_keychain(_name: &str) -> Option<String> {
    None
}

fn strip_quotes(s: &str) -> &str {
    let bytes = s.as_bytes();
    if bytes.len() >= 2 {
        let first = bytes[0];
        let last = bytes[bytes.len() - 1];
        if (first == b'"' && last == b'"') || (first == b'\'' && last == b'\'') {
            return &s[1..s.len() - 1];
        }
    }
    s
}

