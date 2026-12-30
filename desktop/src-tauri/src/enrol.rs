//! PAIRING WITH NO SIGN-IN, on the machine the hub is installed on.
//!
//! *Never require a desktop sign-in* -- at most a code or a link tap. On the same machine as the hub,
//! this app asks for nothing at all, and this file is how.
//!
//! The hub has no loopback exemption: every route but `/v1/pair` needs `Authorization: Bearer
//! <token>`, and `auth.py` checks the SHA-256 of the presented token against
//! `~/.config/printerpilot/tokens.json` (`%LOCALAPPDATA%\PrinterPilot\config\tokens.json` on
//! Windows). That file is mode 0600 and owned by the customer's own user account.
//!
//! So the app MINTS ITS OWN TOKEN, in the hub's own format, straight into that store:
//!
//!   token    = "pp_" + base64url(32 random bytes, unpadded)     -- auth.py:44
//!   recorded = { label, sha256(token), created_at }              -- auth.py:46-50
//!
//! **Being able to write that file IS the authentication.** Only the account that owns the hub's
//! config can do it. A different user on the same machine cannot, and a different machine cannot
//! at all -- those fall back to a pairing code over the relay, which is the "at most a code" the
//! rule allows. There is no password, no account, no e-mail, no browser round trip, and nothing
//! for the customer to read out or type in.
//!
//! Two properties of the hub make this work without touching the running hub at all:
//!   * `TokenStore.verify()` re-reads the file on every request, so a token minted a moment ago
//!     is accepted immediately -- no restart, no reload, no signal.
//!   * Tokens are additive and labelled, so minting one neither invalidates the phone's token nor
//!     changes anything the hub is doing.
//! Both were confirmed against the live hub before this was written.
//!
//! MINT ONCE, NOT ONCE PER LAUNCH. The live token store had thirteen separate tokens labelled
//! "app" from one week of testing, because something minted a fresh one each time instead of
//! checking. This app keeps its plaintext and re-mints only when the hub no longer recognises it
//! (the customer revoked it, or reset the hub). `ensure_token` is therefore safe to call on every
//! launch and `mint_count` in the tests is what holds that down.

use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use rand::RngCore;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

/// The label this app writes, so a customer reading the token store can tell which row is which.
pub const LABEL: &str = "PrinterPilot desktop";

#[derive(Debug)]
pub enum EnrolError {
    /// No hub has ever run on this machine for this user: there is no config directory to write a
    /// token into. NOT an error to paper over -- it is the signal to offer the pairing-code route.
    NoHubHere(PathBuf),
    /// The token store exists but could not be read or written. Carries the real reason.
    Io(String),
    /// The token store is not JSON of the shape the hub writes. Deliberately fatal rather than
    /// overwritten: that file holds the phone's credentials, and replacing it with a fresh one
    /// would silently un-pair his phone.
    Unreadable(String),
}

impl std::fmt::Display for EnrolError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            // Every message here is read by the customer, so it says what happened and what to do.
            EnrolError::NoHubHere(p) => write!(
                f,
                "No PrinterPilot hub has run on this computer yet (nothing at {}). \
                 Install the hub here, or connect to the Mac that has it using a pairing code.",
                p.display()
            ),
            EnrolError::Io(e) => write!(f, "Could not reach the hub's settings on this computer: {e}"),
            EnrolError::Unreadable(e) => write!(
                f,
                "The hub's token file could not be read, so nothing was changed: {e}. \
                 Your phone's pairing is untouched."
            ),
        }
    }
}

impl From<io::Error> for EnrolError {
    fn from(e: io::Error) -> Self {
        EnrolError::Io(e.to_string())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
struct TokenFile {
    #[serde(default)]
    tokens: Vec<TokenRow>,
}

/// One row of the hub's token store. `#[serde(flatten)] rest` keeps every key this app does not
/// know about -- `account`, which the hub writes for a token minted by signing in, and anything
/// added later. Dropping an unknown key would quietly downgrade someone else's token.
#[derive(Debug, Clone, Serialize, Deserialize)]
struct TokenRow {
    label: String,
    sha256: String,
    created_at: String,
    #[serde(flatten)]
    rest: serde_json::Map<String, serde_json::Value>,
}

/// `"pp_" + secrets.token_urlsafe(32)`, which is what `auth.py:44` produces: 3 + 43 characters.
fn mint_token() -> String {
    let mut bytes = [0u8; 32];
    rand::rngs::OsRng.fill_bytes(&mut bytes);
    format!("pp_{}", URL_SAFE_NO_PAD.encode(bytes))
}

/// `hashlib.sha256(token.encode()).hexdigest()` -- `auth.py:16`.
pub fn hash_token(token: &str) -> String {
    let mut h = Sha256::new();
    h.update(token.as_bytes());
    h.finalize().iter().map(|b| format!("{b:02x}")).collect()
}

/// `models.now_iso()`: UTC, seconds, trailing Z.
fn now_iso() -> String {
    chrono::Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string()
}

fn read_store(path: &Path) -> Result<TokenFile, EnrolError> {
    match fs::read_to_string(path) {
        Ok(text) => serde_json::from_str(&text)
            .map_err(|e| EnrolError::Unreadable(format!("{} is not valid JSON ({e})", path.display()))),
        // No file yet is normal: a hub whose config directory exists but which has never minted a
        // token. An empty store is the right reading of that, and appending to it is correct.
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(TokenFile::default()),
        Err(e) => Err(EnrolError::Io(format!("{}: {e}", path.display()))),
    }
}

/// Write the store the way `TokenStore._save` does: a sibling temp file, 0600, then a rename.
/// The rename is atomic, so a reader never sees half a file -- which matters because the reader
/// is the running hub and it re-reads on every single request.
fn write_store(path: &Path, store: &TokenFile) -> Result<(), EnrolError> {
    let parent = path.parent().ok_or_else(|| EnrolError::Io("token path has no parent".into()))?;
    fs::create_dir_all(parent)?;
    let tmp = path.with_extension("tmp");
    let body = serde_json::to_string_pretty(store)
        .map_err(|e| EnrolError::Io(format!("could not encode the token store: {e}")))?;
    fs::write(&tmp, body)?;
    restrict_to_owner(&tmp)?;
    // ONE RENAME, ON BOTH PLATFORMS, AND NO DELETE FIRST.
    //
    // The first version of this function deleted the destination before renaming on Windows, on
    // the belief that Windows' rename will not replace an existing file. **That belief is wrong**
    // (found in review): `std::fs::rename` on Windows is `MoveFileExW` with
    // `MOVEFILE_REPLACE_EXISTING`, so it replaces atomically, exactly as it does on Unix.
    //
    // The delete was not merely unnecessary, it was dangerous. If `remove_file` succeeded and the rename
    // then failed — antivirus holding the temp file open is the ordinary way that happens on Windows —
    // `tokens.json` would be GONE, and every paired device on that hub, the user's phone included, would
    // lose its pairing. A comment's wrong guess about an OS was one line away from being the worst
    // regression this app could cause.
    fs::rename(&tmp, path)?;
    restrict_to_owner(path)?;
    Ok(())
}

/// `os.chmod(tmp, 0o600)`. On Windows there is no mode to set: the file inherits the ACL of
/// `%LOCALAPPDATA%`, which is already per-user and not readable by other accounts. UNVERIFIED on
/// Windows -- the inheritance is documented behaviour, not something this has been run against.
fn restrict_to_owner(path: &Path) -> Result<(), EnrolError> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(path, fs::Permissions::from_mode(0o600))?;
    }
    #[cfg(not(unix))]
    {
        let _ = path;
    }
    Ok(())
}

/// Does the hub already know this token?
fn store_knows(store: &TokenFile, token: &str) -> bool {
    let want = hash_token(token);
    store.tokens.iter().any(|t| t.sha256 == want)
}

/// The token to use, minting one only if there is not already a working one.
///
/// `tokens_path` is the hub's store; `saved_path` is where this app keeps its own plaintext.
pub fn ensure_token(tokens_path: &Path, saved_path: &Path) -> Result<String, EnrolError> {
    // A hub that has never run here has no config directory. Saying so is the whole point: the
    // screen then offers a pairing code instead of inventing a token store the hub will never read.
    let config_dir = tokens_path
        .parent()
        .ok_or_else(|| EnrolError::Io("token path has no parent".into()))?;
    if !config_dir.is_dir() {
        return Err(EnrolError::NoHubHere(config_dir.to_path_buf()));
    }

    let store = read_store(tokens_path)?;

    if let Ok(saved) = fs::read_to_string(saved_path) {
        let saved = saved.trim().to_string();
        if !saved.is_empty() && store_knows(&store, &saved) {
            return Ok(saved);
        }
        // Held a token the hub no longer recognises: revoked, or the hub was reset. Mint again
        // rather than reporting a failure the customer cannot act on.
    }

    let token = mint_token();
    // Re-read immediately before writing. The phone could have paired in the last millisecond,
    // and this app must never be the reason a row disappears from that file.
    let mut store = read_store(tokens_path)?;
    store.tokens.push(TokenRow {
        label: LABEL.to_string(),
        sha256: hash_token(&token),
        created_at: now_iso(),
        rest: serde_json::Map::new(),
    });
    write_store(tokens_path, &store)?;

    if let Some(parent) = saved_path.parent() {
        fs::create_dir_all(parent)?;
    }
    fs::write(saved_path, &token)?;
    restrict_to_owner(saved_path)?;
    Ok(token)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};

    static NEXT: AtomicUsize = AtomicUsize::new(0);

    struct Tmp(PathBuf);
    impl Tmp {
        fn new() -> Tmp {
            let n = NEXT.fetch_add(1, Ordering::SeqCst);
            let p = crate::testtmp::dir().join(format!("pp-enrol-test-{}-{n}", std::process::id()));
            let _ = fs::remove_dir_all(&p);
            fs::create_dir_all(p.join("config")).unwrap();
            fs::create_dir_all(p.join("state")).unwrap();
            Tmp(p)
        }
        fn tokens(&self) -> PathBuf {
            self.0.join("config").join("tokens.json")
        }
        fn saved(&self) -> PathBuf {
            self.0.join("state").join("token")
        }
        fn rows(&self) -> Vec<TokenRow> {
            read_store(&self.tokens()).unwrap().tokens
        }
    }
    impl Drop for Tmp {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    /// The format the hub expects. If this drifts, every request 401s.
    #[test]
    fn a_minted_token_has_the_hubs_shape() {
        let t = mint_token();
        assert!(t.starts_with("pp_"), "{t}");
        assert_eq!(t.len(), 46, "pp_ plus 43 base64url characters, like secrets.token_urlsafe(32)");
        assert!(
            t[3..].chars().all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_'),
            "url-safe alphabet only, no padding: {t}"
        );
        assert_ne!(t, mint_token(), "two mints must not collide");
    }

    /// THE ONE THING THAT MUST MATCH PYTHON EXACTLY. Both digests below were produced by
    /// `hashlib.sha256(s.encode()).hexdigest()` -- the hub's own expression, run. A lowercase/uppercase
    /// slip or a stray newline here is a silent 401 on every request, and nothing else in this crate would
    /// notice.
    #[test]
    fn the_hash_matches_pythons_hexdigest() {
        assert_eq!(
            hash_token("pp_test"),
            "ff0dc4d8d4beac3ba8530146d1f0b26685650e7678862e7f444623e5602afee4"
        );
        assert_eq!(
            hash_token(""),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
    }

    /// First run on a machine with a hub: one token appears, and the app can read it back.
    #[test]
    fn the_first_run_mints_exactly_one_token() {
        let tmp = Tmp::new();
        let t = ensure_token(&tmp.tokens(), &tmp.saved()).unwrap();
        let rows = tmp.rows();
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0].label, LABEL);
        assert_eq!(rows[0].sha256, hash_token(&t));
        assert!(!rows[0].created_at.is_empty());
        // The plaintext is kept, because the hub keeps only the hash.
        assert_eq!(fs::read_to_string(tmp.saved()).unwrap().trim(), t);
    }

    /// THE THIRTEEN-TOKENS BUG. Launching again must reuse, not mint.
    #[test]
    fn launching_again_reuses_the_token_and_never_mints_a_second() {
        let tmp = Tmp::new();
        let first = ensure_token(&tmp.tokens(), &tmp.saved()).unwrap();
        for _ in 0..10 {
            assert_eq!(ensure_token(&tmp.tokens(), &tmp.saved()).unwrap(), first);
        }
        assert_eq!(tmp.rows().len(), 1, "ten launches must leave one token, not eleven");
    }

    /// A revoked token is not a lockout: the hub forgot it, so mint again.
    #[test]
    fn a_revoked_token_is_replaced_rather_than_reported_as_a_failure() {
        let tmp = Tmp::new();
        let first = ensure_token(&tmp.tokens(), &tmp.saved()).unwrap();
        // The customer revoked it: the row is gone from the hub's store.
        write_store(&tmp.tokens(), &TokenFile::default()).unwrap();
        let second = ensure_token(&tmp.tokens(), &tmp.saved()).unwrap();
        assert_ne!(second, first);
        assert_eq!(tmp.rows().len(), 1);
        assert_eq!(tmp.rows()[0].sha256, hash_token(&second));
    }

    /// THE PHONE'S PAIRING IS SACRED. Minting must preserve every existing row byte for byte,
    /// including keys this app knows nothing about (`account`, written by a sign-in).
    #[test]
    fn minting_preserves_every_other_token_including_unknown_keys() {
        let tmp = Tmp::new();
        fs::write(
            tmp.tokens(),
            r#"{"tokens": [
                 {"label": "Alexs iPhone TestFlight", "sha256": "aa", "created_at": "2025-08-02T07:02:31Z"},
                 {"label": "signed in", "sha256": "bb", "created_at": "2025-08-03T00:00:00Z",
                  "account": "alex@example.org", "future_field": {"nested": 1}}
               ]}"#,
        )
        .unwrap();

        ensure_token(&tmp.tokens(), &tmp.saved()).unwrap();

        let text = fs::read_to_string(tmp.tokens()).unwrap();
        let v: serde_json::Value = serde_json::from_str(&text).unwrap();
        let rows = v["tokens"].as_array().unwrap();
        assert_eq!(rows.len(), 3, "two kept, one added");
        assert_eq!(rows[0]["sha256"], "aa");
        assert_eq!(rows[1]["sha256"], "bb");
        assert_eq!(rows[1]["account"], "alex@example.org", "an unknown key must survive the rewrite");
        assert_eq!(rows[1]["future_field"]["nested"], 1);
        assert_eq!(rows[2]["label"], LABEL);
    }

    /// `TokenStore.verify()`, reimplemented in the TEST ONLY, so the assertion below is "the
    /// phone can still sign in" and not merely "a string is still in the file".
    ///
    /// `auth.py:53-55`:
    ///     def verify(self, token): h = _hash(token); return any(... for t in self._load())
    ///
    /// Reimplemented deliberately rather than shared with production code: a shared helper would
    /// make the test pass for the same wrong reason the app failed for.
    fn hub_would_accept(tokens_path: &Path, token: &str) -> bool {
        let text = fs::read_to_string(tokens_path).expect("the hub must be able to read its store");
        let v: serde_json::Value = serde_json::from_str(&text).expect("and to parse it");
        let want = hash_token(token);
        v["tokens"]
            .as_array()
            .expect("tokens must stay an array")
            .iter()
            .any(|t| t["sha256"].as_str() == Some(want.as_str()))
    }

    /// THE WORST POSSIBLE REGRESSION, MADE AN ASSERTION.
    ///
    /// The phone IS the product. If installing the desktop app un-paired the user's phone, that would be
    /// worse than the desktop app not existing. The other test above checks the file's bytes survive; this
    /// one checks the BEHAVIOUR survives -- it mints a token the way the hub does, hands it to the "phone",
    /// runs the desktop's enrolment, and then asks the hub's own verify logic whether the phone would still
    /// be let in.
    ///
    /// It also checks the reverse direction, because a store where only one of the two works is
    /// just as broken.
    #[test]
    fn the_phones_pairing_still_works_after_the_desktop_pairs() {
        let tmp = Tmp::new();

        // A phone token, minted exactly as the hub mints one, and recorded exactly as the hub
        // records it: the plaintext exists only here, and only its hash goes in the file.
        let phone = mint_token();
        let mut store = TokenFile::default();
        store.tokens.push(TokenRow {
            label: "Alexs iPhone TestFlight".to_string(),
            sha256: hash_token(&phone),
            created_at: "2025-08-02T07:02:31Z".to_string(),
            rest: serde_json::Map::new(),
        });
        write_store(&tmp.tokens(), &store).unwrap();
        assert!(hub_would_accept(&tmp.tokens(), &phone), "precondition: the phone is paired");

        // The desktop app pairs. Repeatedly, because a launch loop is the realistic way this
        // would go wrong -- the file is rewritten every time.
        let desktop = ensure_token(&tmp.tokens(), &tmp.saved()).unwrap();
        for _ in 0..5 {
            ensure_token(&tmp.tokens(), &tmp.saved()).unwrap();
        }

        // THE ASSERTION: the hub would still let the phone in.
        assert!(
            hub_would_accept(&tmp.tokens(), &phone),
            "the desktop app un-paired the phone -- the phone is the product"
        );
        // And the desktop, so the store is not simply unchanged.
        assert!(hub_would_accept(&tmp.tokens(), &desktop), "the desktop must be paired too");
        assert_ne!(phone, desktop, "they must be different credentials");

        // Exactly two rows: the phone's, untouched, and one for the desktop.
        let rows = tmp.rows();
        assert_eq!(rows.len(), 2, "six pairings must leave two rows");
        assert_eq!(rows[0].label, "Alexs iPhone TestFlight");
        assert_eq!(rows[0].created_at, "2025-08-02T07:02:31Z", "not re-stamped");
        assert_eq!(rows[1].label, LABEL);
    }

    /// The same protection where it is hardest: a store the desktop app cannot parse. Refusing
    /// is what keeps the phone paired -- an app that "recovered" by writing a fresh store would
    /// take the phone's row with it.
    #[test]
    fn a_store_the_app_cannot_parse_leaves_the_phone_paired() {
        let tmp = Tmp::new();
        // Valid JSON the hub wrote, in a shape this app does not model: `tokens` as an object.
        // The app must not "fix" it.
        fs::write(tmp.tokens(), r#"{"tokens": {"unexpected": "shape"}}"#).unwrap();
        let before = fs::read_to_string(tmp.tokens()).unwrap();

        assert!(ensure_token(&tmp.tokens(), &tmp.saved()).is_err());
        assert_eq!(
            fs::read_to_string(tmp.tokens()).unwrap(),
            before,
            "an unparseable store must be left exactly as it was"
        );
    }

    /// No hub here is a named condition, not a crash and not a token store conjured out of
    /// nothing. The screen turns this into the pairing-code route.
    #[test]
    fn with_no_hub_on_the_machine_it_says_so_and_writes_nothing() {
        let tmp = Tmp::new();
        let absent = tmp.0.join("not-a-hub").join("tokens.json");
        match ensure_token(&absent, &tmp.saved()) {
            Err(EnrolError::NoHubHere(p)) => assert_eq!(p, tmp.0.join("not-a-hub")),
            other => panic!("expected NoHubHere, got {other:?}"),
        }
        assert!(!absent.exists(), "it must not create a token store the hub will never read");
        assert!(!tmp.saved().exists());
    }

    /// A token store that is not JSON is left ALONE. Overwriting it would un-pair his phone, and
    /// an app that cannot read a file has no business replacing it.
    #[test]
    fn a_corrupt_token_store_is_refused_and_never_overwritten() {
        let tmp = Tmp::new();
        fs::write(tmp.tokens(), "{{{ not json").unwrap();
        match ensure_token(&tmp.tokens(), &tmp.saved()) {
            Err(EnrolError::Unreadable(_)) => {}
            other => panic!("expected Unreadable, got {other:?}"),
        }
        assert_eq!(fs::read_to_string(tmp.tokens()).unwrap(), "{{{ not json", "untouched");
    }

    /// A config directory with no token file yet is a hub that has simply never minted one.
    #[test]
    fn a_missing_token_file_in_a_real_config_dir_is_an_empty_store() {
        let tmp = Tmp::new();
        assert!(!tmp.tokens().exists());
        let t = ensure_token(&tmp.tokens(), &tmp.saved()).unwrap();
        assert_eq!(tmp.rows().len(), 1);
        assert_eq!(tmp.rows()[0].sha256, hash_token(&t));
    }

    /// The store holds credentials. 0600 on the way in and on the way out.
    #[cfg(unix)]
    #[test]
    fn the_token_store_and_the_saved_plaintext_are_owner_only() {
        use std::os::unix::fs::PermissionsExt;
        let tmp = Tmp::new();
        ensure_token(&tmp.tokens(), &tmp.saved()).unwrap();
        for p in [tmp.tokens(), tmp.saved()] {
            let mode = fs::metadata(&p).unwrap().permissions().mode() & 0o777;
            assert_eq!(mode, 0o600, "{} is {mode:o}", p.display());
        }
    }

    /// No temp file left behind to be read by anything else.
    #[test]
    fn the_temp_file_does_not_survive_the_write() {
        let tmp = Tmp::new();
        ensure_token(&tmp.tokens(), &tmp.saved()).unwrap();
        assert!(!tmp.tokens().with_extension("tmp").exists());
    }
}
