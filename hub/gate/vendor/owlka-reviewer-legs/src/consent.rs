//! Permission to send a person's content to a THIRD-PARTY AI provider
//! (anyone other than Anthropic), recorded once per provider on this computer.
//!
//! WHY (Apple App Review, Owlka 1.0, guidelines 5.1.1(i) and 5.1.2(i)): a
//! person's data reached a third-party AI without their explicit permission.
//! The phone now asks before it connects an AI service. Two desktop paths did
//! not: an AI connector key added on the computer itself, and Owlka's own safety
//! reviewers, which pick up OpenAI and Gemini keys and send the proposed change
//! to those companies. Both now read THIS record, so one answer covers both.
//!
//! WHERE: `~/.owlka/ai_data_consent.json`, local to the customer's computer.
//! It lives in this crate because every consumer already depends on it: the
//! reviewer legs (here), the release review (`deploy.rs`) and the connector RPC.
//!
//! FAIL DIRECTION: a missing, unreadable or unparseable file means NO provider
//! is allowed. Uncertainty never sends anything. What "not allowed" costs is
//! decided by each caller, and none of them turns it into a card: a connector
//! is simply not connected, and a reviewer leg simply does not run.
//!
//! THREAT MODEL: this stops Owlka sending without a recorded yes. It is a
//! consent record for honest use, not a defence against someone editing their
//! own file. `OWLKA_AI_CONSENT_PATH` exists so tests never touch the real home.

use std::collections::BTreeMap;
use std::path::PathBuf;
use std::time::{SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};

/// Test seam: overrides the record's location. Never set in production.
pub const CONSENT_PATH_ENV: &str = "OWLKA_AI_CONSENT_PATH";

/// The canonical provider ids the reviewer legs need.
pub const OPENAI: &str = "openai";
pub const GEMINI: &str = "gemini";

/// The AI services every surface treats as third-party AI whatever category a
/// catalogue gives them. Mirrors the phone's `AIConnectorDisclosure.knownAIWireIDs`
/// (`chatgpt` is the phone's older wire id for OpenAI). Claude is deliberately
/// absent: it is Anthropic, covered by the "Sharing with Anthropic" permission.
pub const KNOWN_AI_PROVIDERS: &[&str] = &["openai", "chatgpt", "gemini", "perplexity", "elevenlabs"];

/// Which device the answer was given on. Recorded for the customer's own
/// benefit ("you allowed this on your phone"), never used to decide anything.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Source {
    Mac,
    Phone,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Record {
    pub allowed: bool,
    /// Seconds since the epoch.
    pub updated_at: u64,
    pub source: Source,
}

#[derive(Debug, Default, Serialize, Deserialize)]
struct File {
    #[serde(default)]
    version: u32,
    #[serde(default)]
    providers: BTreeMap<String, Record>,
}

/// One id per provider: lower-case, trimmed, and the phone's `chatgpt` folded
/// into `openai`, so an answer given under either name counts for both.
pub fn canonical_provider(id: &str) -> String {
    let id = id.trim().to_ascii_lowercase();
    if id == "chatgpt" {
        OPENAI.to_string()
    } else {
        id
    }
}

/// True for an id every surface must treat as a third-party AI service.
pub fn is_known_ai_provider(id: &str) -> bool {
    let id = id.trim().to_ascii_lowercase();
    KNOWN_AI_PROVIDERS.contains(&id.as_str())
}

/// Where the record lives.
pub fn consent_path() -> Option<PathBuf> {
    if let Some(p) = std::env::var_os(CONSENT_PATH_ENV) {
        if !p.is_empty() {
            return Some(PathBuf::from(p));
        }
    }
    let mut p = PathBuf::from(std::env::var_os("HOME")?);
    p.push(".owlka");
    p.push("ai_data_consent.json");
    Some(p)
}

fn read_file() -> File {
    let Some(path) = consent_path() else { return File::default() };
    let raw = match std::fs::read_to_string(&path) {
        Ok(raw) => raw,
        Err(_) => return File::default(),
    };
    match serde_json::from_str::<File>(&raw) {
        Ok(f) => f,
        Err(e) => {
            // Fail closed: an unreadable record allows nothing, and says so.
            eprintln!(
                "[owlka-ai-consent] {} is unreadable ({e}); treating every \
                 third-party AI provider as NOT allowed",
                path.display()
            );
            File::default()
        }
    }
}

/// The recorded answer for `provider`, if any.
pub fn record(provider: &str) -> Option<Record> {
    read_file().providers.get(&canonical_provider(provider)).cloned()
}

/// True only when the customer has said yes for `provider` and not withdrawn it.
pub fn is_allowed(provider: &str) -> bool {
    record(provider).is_some_and(|r| r.allowed)
}

/// Record a yes (`allowed`) or a withdrawal for `provider`. Written atomically
/// (temp file then rename) and readable only by the customer.
pub fn set(provider: &str, allowed: bool, source: Source) -> std::io::Result<()> {
    let path = consent_path().ok_or_else(|| {
        std::io::Error::new(std::io::ErrorKind::NotFound, "no home directory")
    })?;
    let mut file = read_file();
    file.version = 1;
    let updated_at = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    file.providers.insert(
        canonical_provider(provider),
        Record { allowed, updated_at, source },
    );
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir)?;
    }
    let body = serde_json::to_string_pretty(&file)
        .map_err(|e| std::io::Error::new(std::io::ErrorKind::InvalidData, e))?;
    let tmp = path.with_extension(format!("json.tmp.{}", std::process::id()));
    std::fs::write(&tmp, body)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o600));
    }
    std::fs::rename(&tmp, &path)
}


