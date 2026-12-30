//! PrinterPilot on the desktop. ONE codebase, a Mac app and a Windows app.
//!
//! The app is a CLIENT of the same hub API the phone uses. It reimplements none of the hub's
//! judgement: the hub says what a file is, how big it is in words, whether a print may start and
//! what to do when it may not, and this app shows those answers. The only logic that lives here
//! is presentation -- grouping, ordering, wording -- and it is a port of the phone's, so the two
//! screens never describe the same machine differently.
//!
//! The webview holds no logic and no credentials. Every command below returns something already
//! shaped for a row on screen.

pub mod abilities;
#[cfg(target_os = "macos")]
pub mod mac_share;
pub mod alerts;
pub mod assistant;
pub mod bed_mesh;
pub mod cameras;
pub mod chat;
pub mod chat_fetch;
pub mod connection;
pub mod console;
pub mod ai_check;
pub mod controls;
pub mod delivery;
pub mod overview;
mod desktop_shell;
pub mod enrol;
pub mod filament;
pub mod ams;
pub mod materials;
pub mod filedetail;
pub mod finish_words;
pub mod folderedit;
pub mod fuse;
pub mod hub;
pub mod howwasit;
pub mod hubpaths;
pub mod jobs;
pub mod lists;
pub mod mac_browser;
pub mod make;
pub mod named_cmds;
pub mod notify;
pub mod needs_you;
pub mod memory;
pub mod meshcombine;
pub mod meshy;
pub mod panels;
pub mod model;
pub mod model_page;
pub mod modelpick;
pub mod modelwork;
pub mod outside;
pub mod pairing;
pub mod printdetails;
pub mod printer_detail;
pub mod printer_source;
pub mod profile_finder;
pub mod queue;
pub mod queue_add;
pub mod relay;
pub mod settings;
pub mod shapes;
pub mod cad;
pub mod design_options;
pub mod site_session;
pub mod sites;
pub mod calibration;
pub mod slice_ask;
pub mod slice_mix;
pub mod slice_objects;
pub mod slice_paint;
pub mod slice_plate;
pub mod slicer_orca;
pub mod slicer_settings;
pub mod slicing;
pub mod start;
pub mod sort;
pub mod spool_preset;
pub mod status;
pub mod truth;
pub mod trays;
pub mod print_tools;
pub mod viewer;
pub mod live_camera;

use serde::Serialize;
use std::sync::Mutex;

use hub::{Hub, HubError};
use relay::client::RelayClient;
use relay::identity::RelayIdentity;
use relay::store::PairedHub;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use model::PilotFile;
use sort::Sort;
use status::PrinterCard;

/// How the app is connected, in a shape the screen can render directly.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Connection {
    /// True when the app is talking to a hub on this very machine with no sign-in of any kind.
    pub paired: bool,
    pub base: String,
    /// What to tell the customer when `paired` is false. Always actionable.
    pub problem: Option<String>,
    /// True when the reason is "no hub on this computer", which is the only case where a pairing
    /// CODE is the answer rather than a retry.
    pub needs_a_code: bool,
    /// True when the hub is reached through the relay because it is NOT on this computer. The
    /// screen says so, so nobody believes they are talking to a hub on this machine.
    pub via_relay: bool,
}

/// Where this app keeps what it needs to reach a hub through the relay.
const IDENTITY_FILE: &str = "relay_identity.json";
const PAIRING_FILE: &str = "relay_pairing.json";

/// A hub reached through the relay: this computer's identity and the hub it was paired with.
pub struct RelayLink {
    identity: Arc<RelayIdentity>,
    hub: PairedHub,
}

/// What the app remembers between calls: the token, once. NOT a `Hub` -- holding the client here
/// would mean either a mutex held across an await or a disk read per request, and the first draft
/// of this file managed both. The token is a short string; a `Hub` is cheap to build from it.
pub struct AppState {
    token: Mutex<Option<String>>,
    base: String,
    /// Where this state reads the hub's token store and keeps its own saved token: `(tokens file, app folder)`.
    /// None: ask `hubpaths` (the real answer, production only). Every state built by `with_base` in a test build gets
    /// its own scratch folders here, so a test never reads or writes the machine's real `~/.config/printerpilot`.
    paths: Option<(PathBuf, PathBuf)>,
    /// TRUE ONCE A FRESH TOKEN HAS BEEN MINTED IN THIS RUN AND STILL BEEN REFUSED.
    ///
    /// Without this the app mints a new row in the hub's token store ON EVERY 401. Found in
    /// review, and it is the thirteen-tokens bug with a motor on it: the printers screen polls
    /// every 5 seconds, so a 401 the app cannot fix would add a row every 5 seconds, for ever,
    /// to a file the hub re-reads on every single request.
    ///
    /// A 401 the app cannot fix is a real situation, not a hypothetical: it happens whenever this
    /// app writes to a different store from the one the hub reads — `PRINTERPILOT_CONFIG_DIR` set
    /// for the hub but not for the app, or `PRINTERPILOT_HUB_URL` pointing at another machine's
    /// hub. In that case minting cannot ever help, so it stops after one attempt and says so.
    mint_was_refused: Mutex<bool>,
    /// Set when the hub is not on this computer and we were paired to it by a code. While this is
    /// set NO request goes to `base`: the relay is the only door (see `with_hub`).
    relay: Mutex<Option<Arc<RelayLink>>>,
    /// Consecutive relay requests that got a socket, were sent, and were never acknowledged by the
    /// hub (`HubError::HubSilent`). Any success, any other kind of failure, or a fresh pairing
    /// resets it. At `SILENT_THRESHOLD` the app offers the code screen again (see `connect_in`).
    silent_streak: Mutex<u32>,
    relay_timing: relay::client::Timing,
    /// Consecutive failed polls of each slice the screen is following, by job id. At `slicing::MAX_MISSES` the
    /// screen stops waiting and says the slice is lost; one good answer resets it.
    slice_misses: Mutex<std::collections::HashMap<String, u32>>,
    /// The slicer's settings list and what the chosen presets hold, kept so that searching and editing in "All settings"
    /// send nothing (`slicer_settings.rs`).
    settings_cache: Mutex<slicer_settings::Cache>,
    /// The objects of the file and plate being sliced, and what the customer changed on them (`slice_objects.rs`). The window
    /// holds none of it: a slice reads it here, and a different file or plate clears it.
    slice_objects: Mutex<slice_objects::Held>,
    /// The brush and the painting on the model being sliced (`slice_paint.rs`). Same rules: a different file or plate clears it.
    slice_paint: Mutex<slice_paint::Held>,
    /// The colour mix being chosen for the file and printer being sliced (`slice_mix.rs`). Same rules: a different file or printer
    /// clears it, and nothing is sent until the Slice click.
    slice_mix: Mutex<slice_mix::Held>,
    /// The OrcaSlicer 2.5 preview's settings list, read once when its screen is first opened (`slicer_orca.rs`), so searching it
    /// sends nothing.
    preview_schema: Mutex<Option<serde_json::Value>>,
    /// The layer previews' summaries (`viewer.rs`), so scrolling through a print does not read its summary again.
    viewer_summaries: viewer::Summaries,
    /// How long ONE model inspect or edit may take before the app stops waiting (`modelwork::MODEL_JOB_WAIT`).
    model_wait: std::time::Duration,
    /// "Start from a basic shape": the hub's shape library, which pictures the window already holds, and the last few previews
    /// (`shapes.rs`). The settings themselves live in the window and come back with every change.
    shapes: Mutex<shapes::Session>,
    /// Where the shapes used lately are kept between launches. None: not kept (tests).
    shapes_dir: Option<PathBuf>,
    /// The design workbench: the steps being edited, what they were when last saved, and what the hub said about the saved
    /// version (`cad.rs`). The window holds none of it.
    cad: Mutex<cad::Session>,
    /// Where a design's exported file is written. None: the Downloads folder (tests set a folder of their own).
    cad_dir: Option<PathBuf>,
    /// The several-designs screen: the set on offer, and whether an ask or a choose is already on its way (`design_options.rs`).
    options: Mutex<design_options::Session>,
    /// The "How was the print?" list as the hub last gave it, so that when the hub confirms an answer the list can lose
    /// exactly that question (`HowWasItView::without`) without asking for the whole page again.
    howwasit_view: Mutex<Option<howwasit::HowWasItView>>,
    /// Which printers dropped offline since the Printers screen last looked, for its "Lost contact" row (`needs_you`).
    offline_watch: Mutex<needs_you::OfflineWatch>,
    /// The same, for "What the assistant remembers".
    memory_view: Mutex<Option<memory::MemoryView>>,
    /// The Add printer flow that is open, if one is (`pairing.rs`). Its moves are made HERE, not in the webview.
    pairing: Mutex<Option<pairing::Flow>>,
    /// Chat: which conversation is open, what was read of each, and what was said since. See `ChatState`.
    chat: Mutex<ChatState>,
    /// Where the open conversation's id and the half-written message are kept between launches. None: not kept (tests).
    chat_dir: Option<PathBuf>,
    /// How often a turn's job is asked after, and when to stop waiting. The phone's numbers (1.5 s, 20 minutes).
    chat_poll: std::time::Duration,
    /// The open start screens, by number (`start.rs`). What the press will send is held HERE, not in the webview.
    starts: Mutex<(u64, std::collections::HashMap<u64, start::Session>)>,
    /// Which alerts have been read (`alerts.rs`). Kept in a file so it outlives a restart.
    alerts: alerts::Store,
    /// Which alerts reach this computer as banners (`notify.rs`). This computer's own, never the hub's or the phone's.
    notify_prefs: notify::PrefsStore,
    /// Shows one banner and says whether the operating system took it. None in tests and probes: nothing is ever shown
    /// from a test, and a sweep with no notifier announces nothing (so nothing is lost when one is set later).
    notifier: Mutex<Option<Box<dyn Fn(&notify::Notice) -> bool + Send + Sync>>>,
}

/// How many silent results IN A ROW before the app stops assuming "asleep" and offers a way back.
///
/// WHY A COUNT AND NOT ONE. A hub the relay reports connected that never acknowledges a request is
/// what a REMOVED computer sees -- the hub drops frames from senders it does not know -- but it is
/// also what a sleeping Mac looks like when the relay's droppable `peer-offline` hint is lost.
/// One such result proves nothing. Three in a row, with no relay trouble and no away hint between
/// them, is the signal. A real outage never counts: it fails before the request is sent, as relay
/// trouble, and resets the streak.
///
/// HOW MUCH THE COUNT ACTUALLY BUYS, measured rather than assumed (review). An earlier version of this
/// comment said three silents were "about two minutes", and that was wrong. The polls are NOT serial:
/// `Printers.tsx` ticks every 5 s with no in-flight guard and a silent request can take ~40 s, so
/// requests overlap and three silents can land in roughly 45-50 s. `Files.tsx` adds another 5 s poll.
/// So the three are CORRELATED by one lost hint rather than independent samples, and the count guards
/// less than it appears to.
///
/// It is still kept at three, deliberately. The case it fails on needs a lost `peer-offline` hint
/// AND a sleeping Mac, which is rare; the consequence is a code screen the customer can ignore, not
/// a lockout; and the wording never asserts removal. Making it genuinely independent would mean
/// counting one silent per poll cycle, or requiring the silents to be time-separated. Worth doing if
/// this ever misfires in the field, and not worth the complexity before then.
pub const SILENT_THRESHOLD: u32 = 3;

/// Test builds only: ONE scratch folder for this whole test run, deleted when the run ends. Every test that wants a temp
/// folder goes through `testtmp::dir()` instead of `std::env::temp_dir()`. Before this, the lib tests left a folder behind
/// per test per run: the Mac's temp held 136,053 `pp-lib-*`, 45,922 `pp-hermetic-*`, 2,949 `pp-ident-*` and 1,179
/// `pp-store-*` folders. The folder is named for this process, so two runs at once each remove only their own. Removal is an
/// `atexit` handler (libtest has no teardown hook; `process::exit` after a failure runs it too). A run that is killed
/// outright leaves its one folder, not thousands.
#[cfg(test)]
pub(crate) mod testtmp {
    use std::path::PathBuf;
    use std::sync::OnceLock;

    extern "C" {
        fn atexit(cb: extern "C" fn()) -> i32;
    }

    static RUN: OnceLock<PathBuf> = OnceLock::new();

    extern "C" fn remove_run_folder() {
        if let Some(d) = RUN.get() {
            let _ = std::fs::remove_dir_all(d);
        }
    }

    /// This run's scratch folder (created on first use).
    pub(crate) fn dir() -> PathBuf {
        RUN.get_or_init(|| {
            let d = std::env::temp_dir().join(format!("pp-run-{}", std::process::id()));
            let _ = std::fs::remove_dir_all(&d);
            std::fs::create_dir_all(&d).expect("run scratch folder");
            unsafe { atexit(remove_run_folder) };
            d
        })
        .clone()
    }

    #[cfg(test)]
    mod tests {
        #[test]
        fn dir_is_named_for_this_process() {
            let d = super::dir();
            assert_eq!(d.file_name().unwrap().to_string_lossy(), format!("pp-run-{}", std::process::id()));
            assert!(d.is_dir());
        }

        /// A test run leaves nothing behind: run THIS test binary again (one test that makes a folder, one that goes through
        /// the old `pp-store-` / `pp-ident-` helpers) with a private TMPDIR, and that TMPDIR must be empty afterwards.
        /// MUTANT: remove the `atexit` call in `dir()`, or make a test helper use `std::env::temp_dir()` again.
        #[test]
        fn a_test_run_leaves_nothing_behind() {
            let private = std::env::temp_dir().join(format!("pp-leakcheck-{}", std::process::id()));
            let _ = std::fs::remove_dir_all(&private);
            std::fs::create_dir_all(&private).unwrap();
            let exe = std::env::current_exe().unwrap();
            for filter in ["testtmp::tests::dir_is_named_for_this_process", "relay::store::tests::", "relay::identity::tests::"] {
                let out = std::process::Command::new(&exe)
                    .args([filter, "--test-threads=2"])
                    .env("TMPDIR", &private)
                    .env("TMP", &private)
                    .env("TEMP", &private)
                    .output()
                    .unwrap();
                assert!(out.status.success(), "{filter}: {}", String::from_utf8_lossy(&out.stdout));
                assert!(String::from_utf8_lossy(&out.stdout).contains("test result: ok. "), "{filter} ran no tests");
            }
            let left: Vec<_> = std::fs::read_dir(&private).unwrap().map(|e| e.unwrap().file_name()).collect();
            let _ = std::fs::remove_dir_all(&private);
            assert!(left.is_empty(), "a test run left folders behind: {left:?}");
        }
    }
}

/// Test builds only: the guard that keeps a test off the machine's real hub and real config. A test that forgets to
/// inject its own paths or base does not quietly read `~/.config/printerpilot` or call 127.0.0.1:8095 (which, on a
/// machine that really runs a hub, makes it pass or fail by the machine it happens to run on); it panics, naming this.
#[cfg(test)]
mod hermetic {
    use std::path::PathBuf;
    use std::sync::atomic::{AtomicUsize, Ordering};

    /// A fresh empty folder under the system temp dir, unique per call.
    pub fn scratch_root() -> PathBuf {
        static N: AtomicUsize = AtomicUsize::new(0);
        let d = crate::testtmp::dir().join(format!("pp-hermetic-{}-{}", std::process::id(), N.fetch_add(1, Ordering::SeqCst)));
        std::fs::create_dir_all(&d).expect("scratch folder");
        d
    }

    pub fn is_the_real_hub(base: &str) -> bool {
        let b = base.trim_end_matches('/');
        b == super::hub::DEFAULT_BASE || b == "http://localhost:8095"
    }

    pub fn refuse_the_real_hub(base: &str) {
        assert!(!is_the_real_hub(base), "a test built an AppState on the REAL hub address {base}; use an unused port such as http://127.0.0.1:1");
    }

    /// True when the config folder `hubpaths` would answer is the machine's real one: no override, so it is `~/.config/printerpilot`.
    pub fn config_is_the_real_one() -> bool {
        std::env::var("PRINTERPILOT_CONFIG_DIR").map(|v| v.is_empty()).unwrap_or(true)
    }

    pub fn refuse_the_real_home() {
        assert!(
            !config_is_the_real_one(),
            "a test reached the machine's REAL hub config through hubpaths; build the AppState with AppState::with_base (scratch paths) or call connect_in with explicit paths"
        );
    }
}

impl AppState {
    fn new() -> AppState {
        let mut s = AppState::with_base_unscratched(std::env::var("PRINTERPILOT_HUB_URL").unwrap_or_else(|_| hub::DEFAULT_BASE.to_string()));
        s.chat_dir = hubpaths::app_state_dir();
        s.shapes_dir = hubpaths::app_state_dir();
        s.alerts = alerts::Store::at(hubpaths::app_state_dir());
        s.notify_prefs = notify::PrefsStore::at(hubpaths::app_state_dir());
        s
    }

    /// For the probe and the tests: an app state that is not read from the environment.
    pub fn with_base(base: String) -> AppState {
        #[cfg(test)]
        hermetic::refuse_the_real_hub(&base);
        #[allow(unused_mut)]
        let mut s = AppState::with_base_unscratched(base);
        #[cfg(test)]
        {
            let root = hermetic::scratch_root();
            s.paths = Some((root.join("config").join("tokens.json"), root.join("app")));
            s.cad_dir = Some(root.join("downloads"));
        }
        s
    }

    fn with_base_unscratched(base: String) -> AppState {
        AppState {
            token: Mutex::new(None),
            base,
            paths: None,
            mint_was_refused: Mutex::new(false),
            relay: Mutex::new(None),
            silent_streak: Mutex::new(0),
            relay_timing: relay::client::Timing::default(),
            slice_misses: Mutex::new(std::collections::HashMap::new()),
            settings_cache: Mutex::new(slicer_settings::Cache::default()),
            slice_objects: Mutex::new(slice_objects::Held::default()),
            slice_paint: Mutex::new(slice_paint::Held::default()),
            slice_mix: Mutex::new(slice_mix::Held::default()),
            preview_schema: Mutex::new(None),
            viewer_summaries: viewer::Summaries::default(),
            model_wait: modelwork::MODEL_JOB_WAIT,
            shapes: Mutex::new(shapes::Session::default()),
            shapes_dir: None,
            cad: Mutex::new(cad::Session::default()),
            cad_dir: None,
            options: Mutex::new(design_options::Session::default()),
            howwasit_view: Mutex::new(None),
            offline_watch: Mutex::new(needs_you::OfflineWatch::default()),
            memory_view: Mutex::new(None),
            pairing: Mutex::new(None),
            chat: Mutex::new(ChatState::default()),
            chat_dir: None,
            chat_poll: std::time::Duration::from_millis(1500),
            starts: Mutex::new((0, std::collections::HashMap::new())),
            alerts: alerts::Store::default(),
            notify_prefs: notify::PrefsStore::default(),
            notifier: Mutex::new(None),
        }
    }

    /// For tests: keep which alerts were read in this folder.
    pub fn with_alerts_dir(mut self, dir: PathBuf) -> AppState {
        self.alerts = alerts::Store::at(Some(dir));
        self
    }

    /// For tests: keep the shapes used lately in this folder.
    pub fn with_shapes_dir(mut self, dir: PathBuf) -> AppState {
        self.shapes_dir = Some(dir);
        self
    }

    /// For tests: write an exported design file into this folder.
    pub fn with_cad_dir(mut self, dir: PathBuf) -> AppState {
        self.cad_dir = Some(dir);
        self
    }

    /// For tests: keep the open conversation and the draft in this folder.
    pub fn with_chat_dir(mut self, dir: PathBuf) -> AppState {
        self.chat_dir = Some(dir);
        self
    }

    /// For tests: poll a turn's job quickly and give up soon.
    pub fn with_chat_poll(mut self, every: std::time::Duration) -> AppState {
        self.chat_poll = every;
        self
    }

    /// For tests: a short wait for model jobs, so "the app stopped waiting" does not take five minutes.
    pub fn with_model_wait(mut self, wait: std::time::Duration) -> AppState {
        self.model_wait = wait;
        self
    }

    /// For tests: shorter relay timings so a silent request does not take 35 seconds.
    pub fn with_relay_timing(mut self, t: relay::client::Timing) -> AppState {
        self.relay_timing = t;
        self
    }

    fn silent_streak_reached(&self) -> bool {
        *self.silent_streak.lock().unwrap() >= SILENT_THRESHOLD
    }

    /// Which hub this computer is talking to, for anything kept on disk about it: the paired Mac's routing id, or the address of
    /// the hub on this computer.
    pub fn hub_scope(&self) -> String {
        match self.relay_link() {
            Some(l) => format!("relay:{}", l.hub.hub_routing),
            None => format!("local:{}", self.base),
        }
    }

    /// The shape library belongs to one hub: forget what was learned about the last one.
    fn forget_shapes(&self) {
        *self.shapes.lock().unwrap() = shapes::Session::default();
        shapes::forget_copy(self.shapes_dir.as_deref());
    }

    fn relay_link(&self) -> Option<Arc<RelayLink>> {
        self.relay.lock().unwrap().clone()
    }

    /// Connected already: a token is held or the relay is the door. Reads two fields and MINTS NOTHING, so the tray's
    /// timer can ask it every few seconds without pairing a machine that has not been paired by the screen.
    pub fn is_connected(&self) -> bool {
        self.relay_link().is_some() || self.token.lock().unwrap().is_some()
    }

    /// The token, pairing first if we do not have one yet.
    fn token(&self) -> Result<String, Connection> {
        if let Some(t) = self.token.lock().unwrap().clone() {
            return Ok(t);
        }
        let c = connect(self);
        match self.token.lock().unwrap().clone() {
            Some(t) => Ok(t),
            None => Err(c),
        }
    }

    /// Forget the in-memory token so the next call re-reads or re-mints. Returns false if a
    /// freshly minted token has already been refused once, in which case minting again is
    /// pointless and the caller must stop.
    ///
    /// The saved plaintext is deliberately NOT deleted here. `ensure_token` already checks it
    /// against the hub's store and re-mints when it is not there, so deleting it would throw away
    /// a working credential to solve a problem it is not the cause of.
    fn forget(&self) -> bool {
        let mut refused = self.mint_was_refused.lock().unwrap();
        if *refused {
            return false;
        }
        *refused = true;
        *self.token.lock().unwrap() = None;
        true
    }

    /// A CALL SUCCEEDED, SO THE LATCH IS RELEASED.
    ///
    /// Without this the flag is sticky for the life of the process: it is set by the first 401
    /// and never cleared, so a hub that is reset or re-paired hours later would be met with "will
    /// not accept this app's pairing" until the app was restarted. Found in review round two.
    ///
    /// The latch exists only to stop an UNBROKEN run of 401s from minting a token every 5
    /// seconds. One success proves the situation is not that, so the next 401 earns a fresh
    /// attempt — which is exactly the behaviour that makes a revoked token a non-event.
    fn worked(&self) {
        let mut refused = self.mint_was_refused.lock().unwrap();
        if *refused {
            *refused = false;
        }
    }
}

/// Pair with the hub on this machine, or fall back to the one we were paired to by a code.
/// Called on launch; safe to call again.
///
/// On the hub's own machine there is NOTHING for the customer to do: no sign-in, no account, no
/// code, no browser. See `enrol.rs` for why writing the hub's own token store is itself the proof
/// of identity. Anywhere else the answer is a twelve-character code, typed once (`pair_with_code`),
/// and after that this function finds the saved pairing and the customer sees nothing again.
fn connect(state: &AppState) -> Connection {
    if let Some((tokens, app_dir)) = &state.paths {
        return connect_in(state, Some(tokens.clone()), Some(app_dir.clone()));
    }
    #[cfg(test)]
    hermetic::refuse_the_real_home();
    connect_in(state, hubpaths::tokens_path(), hubpaths::app_state_dir())
}

pub fn connect_in(state: &AppState, tokens: Option<PathBuf>, app_dir: Option<PathBuf>) -> Connection {
    let (Some(tokens), Some(app_dir)) = (tokens, app_dir) else {
        return Connection {
            paired: false,
            base: state.base.clone(),
            problem: Some("This computer has no home folder the app can read.".into()),
            needs_a_code: false,
            via_relay: false,
        };
    };
    let saved = app_dir.join("token");

    match enrol::ensure_token(&tokens, &saved) {
        Ok(token) => {
            *state.token.lock().unwrap() = Some(token);
            *state.relay.lock().unwrap() = None; // the hub is HERE; the relay is not needed
            Connection { paired: true, base: state.base.clone(), problem: None, needs_a_code: false, via_relay: false }
        }
        Err(enrol::EnrolError::NoHubHere(_)) => {
            // No hub on this computer. Either we were paired to one elsewhere, or we ask for a code.
            match relay::store::load(&app_dir.join(PAIRING_FILE)) {
                Ok(Some(hub)) => match RelayIdentity::load_or_create(&app_dir.join(IDENTITY_FILE)) {
                    // The hub has stayed silent to this computer, repeatedly, with the relay fine.
                    // Say what is known and put the code screen back: a computer the hub has
                    // removed must have a way to pair again, not only a better sentence.
                    Ok(_) if state.silent_streak_reached() => Connection {
                        paired: false,
                        base: hub.relay_url.clone(),
                        problem: Some(
                            "Your Mac is online but hasn't answered this computer several times in a row. \
                             Either it is very busy, or it has removed this computer. To connect again, \
                             enter a new twelve-character code from PrinterPilot on your phone."
                                .into(),
                        ),
                        needs_a_code: true,
                        via_relay: false,
                    },
                    Ok(identity) => {
                        let relay_url = hub.relay_url.clone();
                        *state.relay.lock().unwrap() = Some(Arc::new(RelayLink { identity: Arc::new(identity), hub }));
                        Connection { paired: true, base: relay_url, problem: None, needs_a_code: false, via_relay: true }
                    }
                    Err(e) => Connection {
                        paired: false,
                        base: state.base.clone(),
                        problem: Some(e.to_string()),
                        needs_a_code: false,
                        via_relay: false,
                    },
                },
                Ok(None) => Connection {
                    paired: false,
                    base: state.base.clone(),
                    problem: Some(
                        "There is no PrinterPilot hub on this computer. To use the hub on another \
                         computer, enter the twelve-character code from PrinterPilot on your phone."
                            .into(),
                    ),
                    needs_a_code: true,
                    via_relay: false,
                },
                Err(e) => Connection {
                    paired: false,
                    base: state.base.clone(),
                    problem: Some(format!("The saved connection to your hub could not be read: {e}")),
                    needs_a_code: false,
                    via_relay: false,
                },
            }
        }
        Err(e) => Connection {
            paired: false,
            base: state.base.clone(),
            problem: Some(e.to_string()),
            needs_a_code: false,
            via_relay: false,
        },
    }
}

/// Pair with a hub on another computer, using the twelve-character code, and remember it.
///
/// Nothing is saved unless the hub said yes. A wrong, expired or already-used code leaves this
/// computer exactly as it was, and says which in words.
pub async fn pair_with_code_in(
    state: &AppState,
    code: &str,
    relay_url: &str,
    app_dir: &Path,
    timing: relay::pairing::Timing,
) -> Result<Connection, String> {
    let payload = relay::paircode::lookup(code, relay_url).await?;
    let identity = RelayIdentity::load_or_create(&app_dir.join(IDENTITY_FILE)).map_err(|e| e.to_string())?;
    let label = match hubpaths::host() {
        hubpaths::Host::Mac => "PrinterPilot on a Mac",
        hubpaths::Host::Windows => "PrinterPilot on Windows",
        hubpaths::Host::Other => "PrinterPilot desktop",
    };
    let hub = relay::pairing::pair(&payload, &identity, label, timing)
        .await
        .map_err(|e| e.message())?;
    relay::store::save(&app_dir.join(PAIRING_FILE), &hub)?;
    let url = hub.relay_url.clone();
    *state.relay.lock().unwrap() = Some(Arc::new(RelayLink { identity: Arc::new(identity), hub }));
    *state.silent_streak.lock().unwrap() = 0; // a fresh pairing is a fresh start
    state.forget_shapes(); // the last hub's shapes are not this one's
    Ok(Connection { paired: true, base: url, problem: None, needs_a_code: false, via_relay: true })
}

#[tauri::command]
async fn pair_with_code(state: tauri::State<'_, AppState>, code: String) -> Result<Connection, String> {
    let dir = hubpaths::app_state_dir().ok_or("This computer has no home folder the app can read.")?;
    let relay_url = std::env::var("PRINTERPILOT_RELAY_URL")
        .ok()
        .filter(|v| !v.is_empty())
        .unwrap_or_else(|| relay::paircode::DEFAULT_RELAY_URL.to_string());
    pair_with_code_in(&state, &code, &relay_url, &dir, relay::pairing::Timing::default()).await
}

#[tauri::command]
fn pair(state: tauri::State<'_, AppState>) -> Connection {
    connect(&state)
}

/// Run `f` against the hub, re-pairing once if the hub has forgotten our token.
///
/// The retry is the whole reason a revoked token is not a dead end: `ensure_token` mints a new one
/// and the call goes through, with nothing shown to the customer.
pub async fn with_hub<T, F, Fut>(state: &AppState, f: F) -> Result<T, String>
where
    F: Fn(Hub) -> Fut,
    Fut: std::future::Future<Output = Result<T, HubError>>,
{
    // A hub that is not on this computer is reached through the relay and ONLY through it: no
    // token, no address, and nothing here that could fall back to `state.base`. The retry below
    // is for a token the local hub has forgotten, which has no meaning on this path.
    if let Some(link) = state.relay_link() {
        let hub = Hub::via_relay(
            RelayClient::new(link.identity.clone(), link.hub.clone()).with_timing(state.relay_timing),
        );
        return match f(hub).await {
            Ok(v) => {
                *state.silent_streak.lock().unwrap() = 0;
                Ok(v)
            }
            Err(e) => {
                let mut streak = state.silent_streak.lock().unwrap();
                // ONLY a silent result extends the run. Anything else -- an outage, a sleeping Mac,
                // a refusal -- breaks it, so the code screen cannot be reached by a bad network.
                *streak = if matches!(e, HubError::HubSilent(_)) { *streak + 1 } else { 0 };
                Err(e.to_string())
            }
        };
    }
    // Two attempts, and only two: the second exists so a token the hub has forgotten is replaced
    // without the customer seeing anything. A third would be a retry loop, and a hub that 401s
    // twice in a row is telling us something a loop will not fix.
    for attempt in 0..2 {
        let token = state
            .token()
            .map_err(|c| c.problem.unwrap_or_else(|| "Not connected to the hub.".into()))?;
        // A fresh client per call. The mutex is never held across an await, which is the whole
        // reason the token and not the client is what is stored.
        let client = Hub::new(state.base.clone(), token).map_err(|e| e.to_string())?;
        match f(client).await {
            Ok(v) => {
                // Release the mint latch: see `AppState::worked`.
                state.worked();
                return Ok(v);
            }
            Err(HubError::NotPaired) if attempt == 0 => {
                if !state.forget() {
                    // Already minted once this run and still refused. Minting again would add a
                    // row to the hub's token store every 5 seconds and fix nothing.
                    return Err(
                        "The hub on this computer will not accept this app's pairing, and making \
                         a new one did not help. The app and the hub may be reading different \
                         settings folders. Restarting the hub is the thing to try."
                            .to_string(),
                    );
                }
            }
            Err(e) => return Err(e.to_string()),
        }
    }
    Err(HubError::NotPaired.to_string())
}

/// Everything on the printers screen.
#[tauri::command]
async fn printers(state: tauri::State<'_, AppState>) -> Result<Vec<PrinterCard>, String> {
    let ps = with_hub(&state, |h| async move { h.printers().await }).await?;
    Ok(status::cards(&ps))
}

/// Save the printer order a drag made (`PUT /v1/printers/order`). Reorders the hub's list and sends nothing to a printer.
#[tauri::command]
async fn printers_set_order(state: tauri::State<'_, AppState>, order: Vec<String>) -> Result<Vec<String>, String> {
    with_hub(&state, move |h| {
        let order = order.clone();
        async move { h.printers_set_order(&order).await }
    })
    .await
}

/// The Printers screen in one read: the cards, and the phone's "Needs you" rows with their buttons. One request, so the
/// rows and the cards always describe the same moment. A READ.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PrintersScreen {
    pub cards: Vec<PrinterCard>,
    pub needs_you: Vec<needs_you::Item>,
    /// Every printer id in the ONE shared order (the hub's), so a screen can draw in it and a drag can send the new one.
    pub order: Vec<String>,
}

#[tauri::command]
async fn printers_screen(state: tauri::State<'_, AppState>) -> Result<PrintersScreen, String> {
    printers_screen_in(&state).await
}

pub async fn printers_screen_in(state: &AppState) -> Result<PrintersScreen, String> {
    let ps = with_hub(state, |h| async move { h.printers().await }).await?;
    let dropped = {
        let mut w = state.offline_watch.lock().unwrap_or_else(|e| e.into_inner());
        w.update(&ps);
        w.dropped.clone()
    };
    let order = ps.iter().map(|p| p.id.clone()).collect();
    Ok(PrintersScreen { cards: status::cards(&ps), needs_you: needs_you::items(&ps, &dropped), order })
}

/// The redesign's Printers home (docs/HUB-API-CONTRACT.md): the verdict, each printer's group and freshness
/// and every action card, as the hub worked them out. A READ (`GET /v1/overview`). See `overview.rs`.
#[tauri::command]
async fn printers_overview(state: tauri::State<'_, AppState>) -> Result<overview::Overview, String> {
    printers_overview_in(&state).await
}

pub async fn printers_overview_in(state: &AppState) -> Result<overview::Overview, String> {
    let body = with_hub(state, |h| async move { h.overview().await }).await?;
    overview::read(&body, chrono::Utc::now())
}

/// "Plate cleared" on a finished print (`POST /v1/printers/{id}/plate_cleared`): the hub's own bookkeeping, no printer command.
/// `false` = the hub predates the route; the screen says so and nothing changed.
#[tauri::command]
async fn plate_cleared(state: tauri::State<'_, AppState>, printer_id: String) -> Result<bool, String> {
    plate_cleared_in(&state, &printer_id).await
}

pub async fn plate_cleared_in(state: &AppState, printer_id: &str) -> Result<bool, String> {
    let pid = printer_id.to_string();
    with_hub(state, move |h| {
        let pid = pid.clone();
        async move { h.plate_cleared(&pid).await }
    })
    .await
}

/// One card's Dismiss or "It's fine": that ONE alert, live scope (`?scope=live&id=`). Deletes a stored alert row on the
/// hub; it is not a printer command.
#[tauri::command]
async fn alert_clear_one(state: tauri::State<'_, AppState>, printer_id: String, alert_id: String) -> Result<(), String> {
    alert_clear_one_in(&state, &printer_id, &alert_id).await
}

pub async fn alert_clear_one_in(state: &AppState, printer_id: &str, alert_id: &str) -> Result<(), String> {
    if alert_id.trim().is_empty() {
        return Err("The app did not know which alert this was, so nothing was cleared.".to_string());
    }
    let (pid, aid) = (printer_id.to_string(), alert_id.to_string());
    with_hub(state, move |h| {
        let (pid, aid) = (pid.clone(), aid.clone());
        async move { h.clear_alert(&pid, &aid).await }
    })
    .await
}

/// Undo of one card's Dismiss or "It's fine" (`POST .../alerts/{alert}/restore`). `true` = the alert is shown again;
/// `false` = the printer no longer reports it, so there was nothing to bring back. Not a printer command.
#[tauri::command]
async fn alert_restore(state: tauri::State<'_, AppState>, printer_id: String, alert_id: String) -> Result<bool, String> {
    alert_restore_in(&state, &printer_id, &alert_id).await
}

pub async fn alert_restore_in(state: &AppState, printer_id: &str, alert_id: &str) -> Result<bool, String> {
    if alert_id.trim().is_empty() {
        return Err("The app did not know which alert this was, so nothing was brought back.".to_string());
    }
    let (pid, aid) = (printer_id.to_string(), alert_id.to_string());
    with_hub(state, move |h| {
        let (pid, aid) = (pid.clone(), aid.clone());
        async move { h.restore_alert(&pid, &aid).await }
    })
    .await
}

/// `printer_command`, with its failure sorted into "not sent" and "can't tell" (`delivery.rs`), for the screens that end
/// every press as Done / Refused / Can't tell. The SAME path and the same request: nothing new is sent.
#[tauri::command]
async fn printer_send(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    expect_state: String,
    request: controls::ControlRequest,
    confirm_token: Option<String>,
    customer_confirmed: bool,
) -> Result<delivery::Delivered<controls::Outcome>, String> {
    Ok(delivery::deliver(
        printer_command_in(&state, &printer_id, &expect_state, &request, confirm_token.as_deref(), customer_confirmed).await,
    ))
}

/// `needs_you_act` (Resume, and the FIRMWARE_RESTART the hub always cards), with the same sorting as `printer_send`.
#[tauri::command]
async fn needs_you_send(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    expect_state: String,
    action: needs_you::Action,
    confirm_token: Option<String>,
) -> Result<delivery::Delivered<controls::Outcome>, String> {
    Ok(delivery::deliver(needs_you_act_in(&state, &printer_id, &expect_state, action, confirm_token.as_deref()).await))
}

/// "Dismiss" on a "Lost contact" row. Local only: it forgets that this printer dropped, until it drops again.
#[tauri::command]
fn needs_you_dismiss(state: tauri::State<'_, AppState>, printer_id: String) -> Result<(), String> {
    state.offline_watch.lock().unwrap_or_else(|e| e.into_inner()).dismiss(&printer_id);
    Ok(())
}

/// "Clear" on a Needs-you row: that printer's LIVE alerts only, so the resolved notes in the bell are kept (the phone's
/// `AlertClearScope.live`).
#[tauri::command]
async fn needs_you_clear(state: tauri::State<'_, AppState>, printer_id: String) -> Result<(), String> {
    needs_you_clear_in(&state, &printer_id).await
}

pub async fn needs_you_clear_in(state: &AppState, printer_id: &str) -> Result<(), String> {
    let pid = printer_id.to_string();
    with_hub(state, move |h| {
        let pid = pid.clone();
        async move { h.clear_alerts(&pid, alerts::ClearScope::Live).await }
    })
    .await
}

/// "Resume" or "Restart and reheat the bed" on a Needs-you row, through the hub's state-bound command route. The app
/// never answers a card itself here: the restart is always carded by the hub and shown as the hub wrote it. Any other
/// action is refused before anything is sent.
#[tauri::command]
async fn needs_you_act(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    expect_state: String,
    action: needs_you::Action,
    confirm_token: Option<String>,
) -> Result<controls::Outcome, String> {
    needs_you_act_in(&state, &printer_id, &expect_state, action, confirm_token.as_deref()).await
}

pub async fn needs_you_act_in(
    state: &AppState,
    printer_id: &str,
    expect_state: &str,
    action: needs_you::Action,
    confirm_token: Option<&str>,
) -> Result<controls::Outcome, String> {
    if expect_state.is_empty() {
        return Err("The app did not know what state the printer was in, so nothing was sent.".to_string());
    }
    let body = needs_you::command_body(action, expect_state, confirm_token)?;
    let pid = printer_id.to_string();
    let (status, reply) = with_hub(state, move |h| {
        let (pid, body) = (pid.clone(), body.clone());
        async move { h.command(&pid, &body).await }
    })
    .await?;
    Ok(controls::interpret(status, &reply))
}

/// The "Plan a resume" sheet's words: the phone's, word for word. Nothing on it touches a printer.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlanResumeWords {
    pub intro: &'static str,
    pub steps: Vec<&'static str>,
    pub footnote: &'static str,
}

#[tauri::command]
fn plan_resume_words() -> PlanResumeWords {
    PlanResumeWords { intro: needs_you::PLAN_RESUME_INTRO, steps: needs_you::PLAN_RESUME_STEPS.to_vec(), footnote: needs_you::PLAN_RESUME_FOOTNOTE }
}

// ---------------------------------------------------------------------------------------------- Alerts
// The phone's bell: every printer's alerts in one list, the unread count, and Clear. Rules are in `alerts.rs`.

/// Drop the read marks of CONDITIONS that are no longer being reported, so the next outage of the same printer is
/// unread again rather than arriving already read. Writes nothing when there is nothing to drop.
fn alerts_forget_recovered(state: &AppState, printers: &[model::Printer]) {
    state.alerts.with(|r| {
        let gone = alerts::recovered_transient_ids(printers, &r.remembered());
        (r.forget(&gone), ())
    });
}

/// The Alerts screen. A READ (it asks the hub for the printers and nothing else).
#[tauri::command]
async fn alerts_view(state: tauri::State<'_, AppState>) -> Result<alerts::AlertsScreen, String> {
    alerts_view_in(&state).await
}

pub async fn alerts_view_in(state: &AppState) -> Result<alerts::AlertsScreen, String> {
    let ps = with_hub(state, |h| async move { h.printers().await }).await?;
    alerts_forget_recovered(state, &ps);
    let read = state.alerts.with(|r| (false, r.clone()));
    Ok(alerts::screen(&ps, &read, chrono::Utc::now(), &chrono::Local))
}

/// The number beside Alerts in the navigation: rows that need him and that he has not seen. A READ.
#[tauri::command]
async fn alerts_unread(state: tauri::State<'_, AppState>) -> Result<usize, String> {
    alerts_unread_in(&state).await
}

pub async fn alerts_unread_in(state: &AppState) -> Result<usize, String> {
    Ok(alerts_view_in(state).await?.unread)
}

/// What the tray and the dock badge need, from ONE read of the printers: the printers, and the bell's unread count (the
/// same `alerts::screen(..).unread` the Alerts screen and the sidebar show, so the badge can never disagree with the bell).
pub async fn outside_snapshot_in(state: &AppState) -> Result<(Vec<model::Printer>, usize), String> {
    let ps = with_hub(state, |h| async move { h.printers().await }).await?;
    alerts_forget_recovered(state, &ps);
    let read = state.alerts.with(|r| (false, r.clone()));
    let unread = alerts::screen(&ps, &read, chrono::Utc::now(), &chrono::Local).unread;
    Ok((ps, unread))
}

/// What happened outside the window (a tray click, a dropped model, a `printerpilot://` link) that the window has not yet
/// been told. Given once. Asked on start and whenever `outside-wake` arrives; see `outside::Pending`.
#[tauri::command]
fn outside_take<R: tauri::Runtime>(app: tauri::AppHandle<R>) -> Vec<outside::Action> {
    use tauri::Manager;
    app.state::<outside::Pending>().take()
}

/// The bell's count AND this computer's banners, from one read (App asks every 10 s). Banners only when a notifier is set
/// (the running app); what was shown, muted or overflowed is recorded so it never rings twice, and a banner the
/// operating system refused is tried again next time. A READ of the hub; the only write is the local ledger.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AlertsTick {
    pub unread: usize,
    /// How many banners this tick showed. For the screen's tests; nothing on screen depends on it.
    pub shown: usize,
}

#[tauri::command]
async fn alerts_tick(state: tauri::State<'_, AppState>) -> Result<AlertsTick, String> {
    alerts_tick_in(&state).await
}

pub async fn alerts_tick_in(state: &AppState) -> Result<AlertsTick, String> {
    let ps = with_hub(state, |h| async move { h.printers().await }).await?;
    alerts_forget_recovered(state, &ps);
    let now = chrono::Utc::now();
    let read = state.alerts.with(|r| (false, r.clone()));
    let unread = alerts::screen(&ps, &read, now, &chrono::Local).unread;
    let mut shown = 0;
    let notifier = state.notifier.lock().unwrap_or_else(|e| e.into_inner());
    // What was announced is read again INSIDE the notifier's lock: the window's tick and the app's own background sweep
    // (`desktop_shell::spawn_alerts`) can both run, and the second must see what the first just announced.
    let read = state.alerts.with(|r| (false, r.clone()));
    if let Some(show) = notifier.as_ref() {
        let items = alerts::items(&ps, now);
        let prefs = state.notify_prefs.load();
        let spent = notify::sweep(&items, now, &read, &prefs, |n| {
            let ok = show(n);
            shown += ok as usize;
            ok
        });
        if !spent.is_empty() {
            state.alerts.with(|r| (r.mark_announced(&spent), ()));
        }
    }
    Ok(AlertsTick { unread, shown })
}

/// The Notifications section of Settings: which alerts reach this computer. Local; nothing is sent.
#[tauri::command]
fn notify_prefs(state: tauri::State<'_, AppState>) -> notify::PrefsView {
    notify::view(&state.notify_prefs.load())
}

#[tauri::command]
fn notify_set(state: tauri::State<'_, AppState>, event: notify::Event, on: bool) -> Result<notify::PrefsView, String> {
    Ok(notify::view(&state.notify_prefs.set(event, on)?))
}

/// He has looked at these rows. Local only: nothing is sent to the hub. Marks exactly the ids handed over.
#[tauri::command]
fn alerts_mark_read(state: tauri::State<'_, AppState>, ids: Vec<String>) -> Result<(), String> {
    state.alerts.with(|r| (r.mark_read(&ids), ()));
    Ok(())
}

/// Clear. `scope` is `live`, `resolved` or `all` (absent means `all`, the bell's Clear); anything else is refused
/// before a request is made. Every printer with anything on screen is asked, "Earlier" rows included; what the hub
/// refused stays listed and stays unread-as-it-was.
#[tauri::command]
async fn alerts_clear(state: tauri::State<'_, AppState>, scope: Option<String>) -> Result<alerts::ClearOutcome, String> {
    alerts_clear_in(&state, scope).await
}

pub async fn alerts_clear_in(state: &AppState, scope: Option<String>) -> Result<alerts::ClearOutcome, String> {
    let scope = alerts::ClearScope::parse(scope.as_deref())?;
    let before_printers = with_hub(state, |h| async move { h.printers().await }).await?;
    let before = alerts::items(&before_printers, chrono::Utc::now());
    let targets: Vec<(String, String)> =
        alerts::printers_to_clear(&before_printers).iter().map(|p| (p.id.clone(), p.display_name())).collect();
    let mut failed = Vec::new();
    let mut reason: Option<String> = None;
    for (id, name) in &targets {
        let pid = id.clone();
        let done = with_hub(state, move |h| {
            let pid = pid.clone();
            async move { h.clear_alerts(&pid, scope).await }
        })
        .await;
        if let Err(e) = done {
            failed.push(name.clone());
            reason.get_or_insert(e);
        }
    }
    // FORGET ONLY WHAT ACTUALLY WENT AWAY, AND ONLY AFTER THE REFRESH. If the refresh itself fails nothing is
    // forgotten: no evidence is not evidence that it went.
    if let Ok(after_printers) = with_hub(state, |h| async move { h.printers().await }).await {
        let after = alerts::items(&after_printers, chrono::Utc::now());
        let gone = alerts::ids_to_forget(&before, &after);
        state.alerts.with(|r| (r.forget(&gone), ()));
    }
    Ok(alerts::ClearOutcome { sentence: alerts::clear_sentence(targets.len(), &failed, reason.as_deref()), failed })
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FileRow {
    pub path: String,
    pub name: String,
    pub detail: String,
    pub kind: Option<String>,
    pub kind_word: Option<String>,
    pub has_thumbnail: bool,
    /// Whether Print can be offered for this file AT ALL -- only G-code can be queued.
    pub ready_to_print: bool,
    /// Whether the hub's slicer takes this file, so the sheet can offer Slice.
    pub can_slice: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FileList {
    pub count_text: String,
    pub folder_path: String,
    pub truncated: bool,
    pub rows: Vec<FileRow>,
}

/// Everything on the files screen, searched and ordered the way the phone would.
#[tauri::command]
async fn files(
    state: tauri::State<'_, AppState>,
    sort: Option<Sort>,
    query: Option<String>,
) -> Result<FileList, String> {
    let folder = with_hub(&state, |h| async move { h.folder().await }).await?;
    let sort = sort.unwrap_or_default();
    let q = query.unwrap_or_default();
    let arranged = sort::arranged(&folder.items, sort, &q);
    Ok(FileList {
        // The count is the WHOLE folder, not the filtered view: the number is what reassures him
        // nothing has gone missing, and a search must not appear to delete 60 files.
        count_text: sort::count_text(folder.items.len(), folder.folders),
        folder_path: folder.path.clone(),
        truncated: folder.truncated,
        rows: arranged.iter().map(|f| row_of(f, sort)).collect(),
    })
}

fn row_of(f: &PilotFile, sort: Sort) -> FileRow {
    FileRow {
        path: f.path.clone(),
        name: f.name.clone(),
        detail: sort::detail(f, sort),
        kind: f.kind.clone(),
        kind_word: f.kind_word.clone(),
        has_thumbnail: f.has_thumbnail,
        ready_to_print: f.is_ready_to_print(),
        can_slice: f.can_slice(),
    }
}

/// A file's picture, as a data URL the webview can put straight in an `<img src>`.
///
/// `Ok(None)` means "this file has no picture", which is a normal answer. The row then draws its
/// kind icon, exactly as the phone does.
#[tauri::command]
async fn thumbnail(state: tauri::State<'_, AppState>, path: String) -> Result<Option<String>, String> {
    use base64::engine::general_purpose::STANDARD;
    use base64::Engine;
    let p = path.clone();
    let bytes = with_hub(&state, move |h| {
        let p = p.clone();
        async move { h.thumbnail(&p, true).await }
    })
    .await?;
    Ok(bytes.map(|b| format!("data:image/png;base64,{}", STANDARD.encode(b))))
}

/// What a print's picture tile gets: a data URL and which kind it is, or the hub's sentence for having none.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PictureOut {
    pub data_url: Option<String>,
    /// "embedded", "project", "drawn", "printer" or "camera". A camera frame is how the plate LOOKED, not the model.
    pub source: Option<String>,
    pub reason: Option<String>,
    /// The hub is still getting or drawing it (202): ask again. False for every settled answer.
    pub pending: bool,
}

pub fn picture_out(p: hub::PrintPicture) -> PictureOut {
    use base64::engine::general_purpose::STANDARD;
    use base64::Engine;
    match p {
        hub::PrintPicture::Picture { bytes, content_type, source } => PictureOut {
            data_url: Some(format!("data:{};base64,{}", content_type, STANDARD.encode(bytes))),
            source,
            reason: None,
            pending: false,
        },
        hub::PrintPicture::None { reason } => PictureOut { data_url: None, source: None, reason: Some(reason), pending: false },
        hub::PrintPicture::Pending { reason } => PictureOut { data_url: None, source: None, reason: Some(reason), pending: true },
    }
}

/// A picture of a print, a printer's current job or a queued file, from the hub's one resolver.
#[tauri::command]
async fn picture(state: tauri::State<'_, AppState>, address: String, large: bool) -> Result<PictureOut, String> {
    let a = address.clone();
    let p = with_hub(&state, move |h| {
        let a = a.clone();
        async move { h.picture(&a, !large).await }
    })
    .await?;
    Ok(picture_out(p))
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PrintPlan {
    /// Printer ids the FILENAME suggests the file was sliced for. Empty or several means the
    /// hint is no use and the question gets asked plainly.
    pub suggested: Vec<String>,
}

/// Which printer does this filename look like it was made for? A hint for the sheet to
/// pre-select, so the usual case is one tap rather than a quiz. See
/// `model::printers_the_name_suggests` for why this is only ever a hint.
#[tauri::command]
async fn print_plan(state: tauri::State<'_, AppState>, file_name: String) -> Result<PrintPlan, String> {
    let ps = with_hub(&state, |h| async move { h.printers().await }).await?;
    Ok(PrintPlan { suggested: model::printers_the_name_suggests(&file_name, &ps) })
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StartResult {
    /// The hub's own `state` for the transfer: checking, uploading, starting, started, refused…
    pub state: String,
    pub entry_id: Option<String>,
    pub printer_name: Option<String>,
    pub file_name: Option<String>,
    /// The hub's sentences, when it refused. Shown as they are.
    pub reason: Option<String>,
    pub fix: Option<String>,
}

/// Send a file to a printer and start it: queue it, then start it.
///
/// TWO CALLS, because that is the hub's own shape: `POST /v1/queue` puts the file in the queue and
/// `POST /v1/queue/{id}/start` sends it. The pre-flight checks run inside the second one and a
/// refusal comes back as a 412 carrying the report -- which is shown, never overridden.
/// `send_anyway` is not reachable from this app.
///
/// `prepared_for` IS A SEPARATE ARGUMENT ON PURPOSE. It is the printer the customer says the file
/// was sliced for, and the hub refuses the pairing if it does not match the destination. The
/// first version of this command passed the destination as both and switched that check off (see
/// `Hub::queue_add`), so there is now no way to call this without stating the two separately.
#[tauri::command]
async fn start_print(
    state: tauri::State<'_, AppState>,
    path: String,
    printer_id: String,
    prepared_for: String,
) -> Result<StartResult, String> {
    // THE DESTINATION IS NOT SENT HERE. `queue_add` deliberately omits `printer`, because the
    // hub reads it as `target_printer` and `compatible()` short-circuits on that field into a
    // pure id match against the destination -- which switches the wrong-printer check off. The
    // destination is supplied by `queue_start` below, which is where it belongs. See
    // `Hub::queue_add_body`.
    let (p, made_for) = (path.clone(), prepared_for.clone());
    let added = with_hub(&state, move |h| {
        let (p, made_for) = (p.clone(), made_for.clone());
        async move { h.queue_add(&p, &made_for).await }
    })
    .await?;

    let entry_id = added
        .get("id")
        .or_else(|| added.get("entry_id"))
        .and_then(|v| v.as_str())
        .map(str::to_string)
        .ok_or_else(|| {
            "The hub accepted the file but did not say which queue entry it is, so it was not started.".to_string()
        })?;

    let (eid, pid) = (entry_id.clone(), printer_id.clone());
    let outcome = with_hub(&state, move |h| {
        let (eid, pid) = (eid.clone(), pid.clone());
        async move { h.queue_start(&eid, &pid).await }
    })
    .await;

    // CLEAN UP AFTER A REFUSAL. The hub keeps its own COPY of the file when it queues it
    // (`shutil.copyfile`), and his G-code reaches 450 MB. A refusal that leaves the entry behind
    // leaves that copy behind, and every retry adds another — on a Mac that has been filled to
    // zero bytes before. So a start that did not take has its queue entry removed.
    //
    // Deliberately best-effort: if the removal itself fails, the customer still gets the REAL
    // error, which is the refusal they need to read. Swapping a useful message for "could not
    // tidy up" would be the wrong thing to say.
    let started = match outcome {
        Ok(v) => {
            let refused = matches!(
                v.get("state").and_then(|s| s.as_str()),
                Some("refused") | Some("failed")
            );
            if refused {
                remove_quietly(&state, &entry_id).await;
            }
            v
        }
        Err(e) => {
            remove_quietly(&state, &entry_id).await;
            return Err(e);
        }
    };

    Ok(StartResult {
        state: started.get("state").and_then(|v| v.as_str()).unwrap_or("starting").to_string(),
        entry_id: Some(entry_id),
        printer_name: started.get("printer_name").and_then(|v| v.as_str()).map(str::to_string),
        file_name: started.get("file_name").and_then(|v| v.as_str()).map(str::to_string),
        reason: started.get("reason").and_then(|v| v.as_str()).map(str::to_string),
        fix: started.get("fix").and_then(|v| v.as_str()).map(str::to_string),
    })
}

/// Drop a queue entry, ignoring any failure. See the comment at the call site for why a failure
/// here must not replace the error the customer actually needs to read.
async fn remove_quietly(state: &AppState, entry_id: &str) {
    let e = entry_id.to_string();
    let _ = with_hub(state, move |h| {
        let e = e.clone();
        async move { h.queue_remove(&e).await }
    })
    .await;
}

/// How a send is going, so the screen can follow it to "started" or to a refusal.
#[tauri::command]
async fn transfer(state: tauri::State<'_, AppState>, entry_id: String) -> Result<serde_json::Value, String> {
    let e = entry_id.clone();
    with_hub(&state, move |h| {
        let e = e.clone();
        async move { h.queue_transfer(&e).await }
    })
    .await
}

// ------------------------------------------------------------------------------------ Jobs
//
// PRINT HISTORY. Every command here is a READ: it asks the hub for what it recorded and returns
// sentences. None of them sends anything to a printer, and none can -- the hub client methods they
// use (`prints`, `ledger_attempts`, `recording_index`, `recording_picture`) are all GETs, and a
// test drives the real commands through a fake hub and asserts that no request it saw was anything
// else (`reads_only`). The one exception is `job_usable_save`: a note in the hub's LEDGER (how many parts came out usable),
// which addresses no printer; its own test pins exactly what it sends.

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct History {
    pub rows: Vec<jobs::HistoryRow>,
    pub count_text: String,
    /// Said when some printers' history could not be loaded and others could, so a short list is
    /// never mistaken for a short history. Never set when nothing at all loaded: that is an error.
    pub problem: Option<String>,
}

/// Everything on the Jobs list: every print on every printer, newest first.
#[tauri::command]
async fn history(state: tauri::State<'_, AppState>) -> Result<History, String> {
    history_in(&state).await
}

pub async fn history_in(state: &AppState) -> Result<History, String> {
    let now = chrono::Utc::now();
    with_hub(state, move |h| async move {
        let printers = h.printers().await?;
        // Best effort, like the phone: the folder only supplies the little picture on each row.
        let folder = h.folder().await.map(|f| f.items).unwrap_or_default();
        let mut all: Vec<jobs::PrintRun> = Vec::new();
        let mut first_error: Option<HubError> = None;
        let mut failed = 0usize;
        for p in &printers {
            match h.prints(&p.id).await {
                Ok(values) => all.extend(jobs::decode_runs(&values, &p.id)),
                // A removed pairing is not "one printer failed": it must reach `with_hub`'s retry.
                Err(HubError::NotPaired) => return Err(HubError::NotPaired),
                Err(e) => {
                    failed += 1;
                    first_error.get_or_insert(e);
                }
            }
        }
        if failed > 0 && failed == printers.len() {
            return Err(first_error.expect("failed > 0 means there was an error"));
        }
        let names: std::collections::HashMap<String, String> =
            printers.iter().map(|p| (p.id.clone(), p.name.clone())).collect();
        // What each printer is doing NOW, so a recording the hub never closed is not presented as a live print.
        let live: std::collections::HashMap<String, jobs::Live> = printers
            .iter()
            .map(|p| {
                let l = match p.state {
                    model::State::Printing => jobs::Live::Running,
                    model::State::Paused => jobs::Live::Paused,
                    model::State::Offline => jobs::Live::OutOfContact,
                    _ if !p.online => jobs::Live::OutOfContact,
                    _ => jobs::Live::NotPrinting,
                };
                (p.id.clone(), l)
            })
            .collect();
        let rows = jobs::history_rows_live(all, |id| names.get(id).cloned(), &folder, now, |id| live.get(id).copied());
        Ok(History {
            count_text: if rows.len() == 1 { "1 print".to_string() } else { format!("{} prints", rows.len()) },
            problem: first_error.map(|e| format!("Some printers' history could not be loaded ({e}).")),
            rows,
        })
    })
    .await
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct JobDetailView {
    #[serde(flatten)]
    pub detail: jobs::JobDetail,
    pub printer_name: Option<String>,
    /// The hub holds pictures of this print, so the picture card is worth asking for.
    pub has_pictures: bool,
    pub thumb: jobs::Thumb,
    /// "Ask why", when the hub has a record of this print to answer from (`assistant::ask_entry`).
    pub ask: Option<assistant::AskEntry>,
    /// "How many parts came out usable?", once the print has ended and the hub holds a record to attach the answer to.
    pub usable: Option<printdetails::UsableView>,
    /// "The bed it printed on": present unless the hub recorded nothing about the bed. `captured` is fetched by `job_bed`.
    pub bed: Option<printdetails::BedHint>,
    /// The file the printer printed and when the print started, so the screen can ask the hub for its kept G-code
    /// ("Layers", `GET /v1/print-files`), as the phone's job detail does.
    pub file: String,
    pub started_at: String,
}

/// Fetch one print (and the ledger's record of it) by printer and id. The id is only ever a lookup
/// key into what the hub just said: the webview never hands the app a print to describe.
async fn find_run(h: &Hub, printer_id: &str, print_id: &str) -> Result<(jobs::PrintRun, Vec<jobs::LedgerAttempt>), HubError> {
    let values = h.prints(printer_id).await?;
    let run = jobs::decode_runs(&values, printer_id)
        .into_iter()
        .find(|r| r.print_id == print_id)
        .ok_or_else(|| HubError::Other("The hub no longer lists this print.".to_string()))?;
    // The ledger is optional: a hub without it, or one that fails here, still gets the screen the
    // recorder alone can tell.
    let attempts = match h.ledger_attempts(printer_id).await {
        Ok(v) => jobs::decode_attempts(&v),
        Err(HubError::NotPaired) => return Err(HubError::NotPaired),
        Err(_) => Vec::new(),
    };
    Ok((run, attempts))
}

/// Everything on the screen behind one row.
#[tauri::command]
async fn job_detail(state: tauri::State<'_, AppState>, printer_id: String, print_id: String) -> Result<JobDetailView, String> {
    job_detail_in(&state, &printer_id, &print_id).await
}

pub async fn job_detail_in(state: &AppState, printer_id: &str, print_id: &str) -> Result<JobDetailView, String> {
    let (pid, jid) = (printer_id.to_string(), print_id.to_string());
    with_hub(state, move |h| {
        let (pid, jid) = (pid.clone(), jid.clone());
        async move {
            let (run, attempts) = find_run(&h, &pid, &jid).await?;
            let printer_name = h.printers().await?.into_iter().find(|p| p.id == pid).map(|p| p.name);
            let folder = h.folder().await.map(|f| f.items).unwrap_or_default();
            let now = chrono::Utc::now();
            let mine = jobs::attempts_for(&run, &attempts, now);
            let detail = jobs::build_detail(&run, &mine, printer_name.as_deref(), now, &chrono::Local);
            // The LAST attempt is the one that saw the print end, which is the one the phone asks about.
            let ids: Vec<&str> = detail.sections.iter().map(|s| s.id.as_str()).collect();
            let ask = assistant::ask_entry(&ids, mine.last().map(|a| a.attempt_id.as_str()), run.outcome() == jobs::Outcome::Failed);
            Ok(JobDetailView {
                has_pictures: !jobs::segments_to_ask(&run).is_empty(),
                thumb: jobs::thumbnail_for(&run, &folder),
                printer_name,
                detail,
                ask,
                usable: printdetails::usable_view(&mine, run.outcome()),
                bed: printdetails::bed_hint(jobs::merged(&mine).as_ref()),
                file: run.file.clone(),
                started_at: run.started_at.to_rfc3339(),
            })
        }
    })
    .await
}

/// The ledger attempts of one print, found again from what the hub says now. The webview never hands the app an attempt id: it
/// names the print, and the id is read back from the hub's own list (as `job_detail` does).
async fn find_attempts(h: &Hub, printer_id: &str, print_id: &str) -> Result<(jobs::PrintRun, Vec<jobs::LedgerAttempt>), HubError> {
    let (run, attempts) = find_run(h, printer_id, print_id).await?;
    let mine: Vec<jobs::LedgerAttempt> = jobs::attempts_for(&run, &attempts, chrono::Utc::now()).into_iter().cloned().collect();
    Ok((run, mine))
}

/// "Sliced with": the slicer settings this print was sliced with. The newest attempt the hub hints has some, that answers; a
/// 404 is skipped. None found is said as such, but only if no ask FAILED: "the hub recorded none" must not be said about a
/// hub that could not be reached.
#[tauri::command]
async fn job_settings(state: tauri::State<'_, AppState>, printer_id: String, print_id: String) -> Result<printdetails::SettingsView, String> {
    job_settings_in(&state, &printer_id, &print_id).await
}

pub async fn job_settings_in(state: &AppState, printer_id: &str, print_id: &str) -> Result<printdetails::SettingsView, String> {
    let (pid, jid) = (printer_id.to_string(), print_id.to_string());
    with_hub(state, move |h| {
        let (pid, jid) = (pid.clone(), jid.clone());
        async move {
            let (_, mine) = find_attempts(&h, &pid, &jid).await?;
            let mut failed: Option<HubError> = None;
            for a in mine.iter().rev().filter(|a| printdetails::has_recorded_settings(a)) {
                match h.ledger_settings(&a.attempt_id).await {
                    Ok(Some(v)) => {
                        let view = printdetails::settings_view(&v);
                        if view.recorded {
                            return Ok(view);
                        }
                    }
                    Ok(None) => {}
                    Err(HubError::NotPaired) => return Err(HubError::NotPaired),
                    Err(e) => {
                        failed.get_or_insert(e);
                    }
                }
            }
            match failed {
                Some(e) => Err(e),
                None => Ok(printdetails::settings_none()),
            }
        }
    })
    .await
}

/// "The bed it printed on": the mesh the hub recorded when the print began, or the words for why there is none.
#[tauri::command]
async fn job_bed(state: tauri::State<'_, AppState>, printer_id: String, print_id: String) -> Result<printdetails::BedView, String> {
    job_bed_in(&state, &printer_id, &print_id).await
}

pub async fn job_bed_in(state: &AppState, printer_id: &str, print_id: &str) -> Result<printdetails::BedView, String> {
    let (pid, jid) = (printer_id.to_string(), print_id.to_string());
    with_hub(state, move |h| {
        let (pid, jid) = (pid.clone(), jid.clone());
        async move {
            let (_, mine) = find_attempts(&h, &pid, &jid).await?;
            let refs: Vec<&jobs::LedgerAttempt> = mine.iter().collect();
            let a = printdetails::bed_attempt(&refs)
                .ok_or_else(|| HubError::Other("The hub has no record of this print's bed.".to_string()))?;
            let hint = printdetails::bed_state(a.bed_mesh_status.as_deref());
            if hint != printdetails::BedState::Captured {
                return Ok(printdetails::bed_view(hint, None));
            }
            let got = match h.ledger_bed_mesh(&a.attempt_id).await {
                Err(HubError::NotPaired) => return Err(HubError::NotPaired),
                other => other.map_err(|e| e.to_string()),
            };
            Ok(printdetails::bed_view(hint, Some(got)))
        }
    })
    .await
}

// ------------------------------------------------------------------------------------------------ the bed mesh screen

/// What the bed screen draws for one choice of options. Pure and instant: the mesh, the surface choice, whether tilt is taken
/// away and (when comparing) the earlier mesh all come from the screen; every number and sentence comes back from `bed_mesh.rs`.
/// `None` is a mesh that cannot be drawn (a short row) or an earlier one that overlaps nothing.
#[tauri::command]
fn bed_mesh_display(mesh: serde_json::Value, source: String, remove_tilt: bool, earlier: Option<serde_json::Value>, earlier_name: Option<String>) -> Result<Option<bed_mesh::DisplayView>, String> {
    let source = bed_mesh::Source::parse(&source)?;
    let Some(current) = bed_mesh::BedMesh::from_value(&mesh) else { return Ok(None) };
    let then = earlier.as_ref().and_then(bed_mesh::BedMesh::from_value);
    if earlier.is_some() && then.is_none() {
        return Ok(None);
    }
    Ok(bed_mesh::display_view(&current, source, remove_tilt, then.as_ref(), earlier_name.as_deref()))
}

/// The grid point under a click on the flat map (`nx`, `ny` are 0 to 1 from the top-left), with its words.
#[tauri::command]
fn bed_mesh_pick(mesh: serde_json::Value, nx: f64, ny: f64, measured: bool, difference: bool) -> Option<bed_mesh::PickView> {
    bed_mesh::pick_view(&bed_mesh::BedMesh::from_value(&mesh)?, nx, ny, measured, difference)
}

/// "heights drawn 240× real" for the 3D height slider.
#[tauri::command]
fn bed_mesh_height_words(exaggeration: f64, scale: f64) -> String {
    bed_mesh::height_words(exaggeration, scale)
}

/// The earlier prints whose bed the hub recorded, newest first. Asked for only when "Compare" is used: the hub's print list
/// is large (50 MB for the SV08 Max), so it is never read on opening the screen.
#[tauri::command]
async fn bed_mesh_earlier(state: tauri::State<'_, AppState>, printer_id: String) -> Result<bed_mesh::EarlierList, String> {
    let pid = printer_id.clone();
    let got = with_hub(&state, move |h| {
        let pid = pid.clone();
        async move {
            match h.ledger_attempts(&pid).await {
                Err(HubError::NotPaired) => Err(HubError::NotPaired),
                other => Ok(other.map_err(|e| e.to_string())),
            }
        }
    })
    .await?;
    Ok(bed_mesh::earlier_list(got, &chrono::Local))
}

/// Chooses one earlier print: reads the bed the hub recorded for it and hands back its mesh, or the sentence of trouble.
#[tauri::command]
async fn bed_mesh_compare(state: tauri::State<'_, AppState>, mesh: serde_json::Value, source: String, remove_tilt: bool, attempt_id: String) -> Result<bed_mesh::CompareLoad, String> {
    let source = bed_mesh::Source::parse(&source)?;
    let Some(current) = bed_mesh::BedMesh::from_value(&mesh) else {
        return Ok(bed_mesh::CompareLoad { earlier: None, problem: Some(bed_mesh::LOAD_FAILED.to_string()), note: None });
    };
    let id = attempt_id.clone();
    let got = with_hub(&state, move |h| {
        let id = id.clone();
        async move {
            match h.ledger_bed_mesh(&id).await {
                Err(HubError::NotPaired) => Err(HubError::NotPaired),
                other => Ok(other.map_err(|e| e.to_string())),
            }
        }
    })
    .await?;
    Ok(bed_mesh::compare_load(&current, source, remove_tilt, got))
}

/// The nudge on a stepper. Pure and instant; the limits are `printdetails`'s, so the screen holds none of them.
#[tauri::command]
fn usable_adjust(attempted: i64, usable: i64, field: String, to: i64) -> Result<printdetails::UsableView, String> {
    printdetails::adjust(attempted, usable, &field, to)
}

/// Save the customer's answer to "how many parts came out usable?" on the print's last ledger attempt (the one that saw it
/// end). The ONE write in this screen, and a note in the hub's ledger, not a printer command. The screen reads the print again
/// afterwards so what it shows is what the hub now holds.
#[tauri::command]
async fn job_usable_save(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    print_id: String,
    usable: i64,
    attempted: i64,
) -> Result<(), String> {
    job_usable_save_in(&state, &printer_id, &print_id, usable, attempted).await
}

pub async fn job_usable_save_in(state: &AppState, printer_id: &str, print_id: &str, usable: i64, attempted: i64) -> Result<(), String> {
    let body = printdetails::usable_body(usable, attempted)?;
    let (pid, jid) = (printer_id.to_string(), print_id.to_string());
    with_hub(state, move |h| {
        let (pid, jid, body) = (pid.clone(), jid.clone(), body.clone());
        async move {
            let (run, mine) = find_attempts(&h, &pid, &jid).await?;
            let id = mine.last().map(|a| a.attempt_id.as_str());
            if !printdetails::is_offered(id, run.outcome()) {
                return Err(HubError::Other("The hub has no finished record of this print to attach that to.".to_string()));
            }
            h.set_usable_parts(id.unwrap_or_default(), body).await.map(|_| ())
        }
    })
    .await
}

/// The rewind: the index of every picture the hub holds of this print, thinned to what a slider can
/// show, with the places the recorder flagged something marked.
#[tauri::command]
async fn job_pictures(state: tauri::State<'_, AppState>, printer_id: String, print_id: String) -> Result<jobs::PicturesView, String> {
    job_pictures_in(&state, &printer_id, &print_id).await
}

pub async fn job_pictures_in(state: &AppState, printer_id: &str, print_id: &str) -> Result<jobs::PicturesView, String> {
    let (pid, jid) = (printer_id.to_string(), print_id.to_string());
    with_hub(state, move |h| {
        let (pid, jid) = (pid.clone(), jid.clone());
        async move {
            let values = h.prints(&pid).await?;
            let run = jobs::decode_runs(&values, &pid)
                .into_iter()
                .find(|r| r.print_id == jid)
                .ok_or_else(|| HubError::Other("The hub no longer lists this print.".to_string()))?;
            let mut results: Vec<Result<Vec<jobs::Picture>, String>> = Vec::new();
            for seg in jobs::segments_to_ask(&run) {
                match h.recording_index(&seg, jobs::PICTURE_CAP as u32).await {
                    Ok(v) => results.push(Ok(jobs::decode_pictures(&seg, &v, &chrono::Local))),
                    Err(HubError::NotPaired) => return Err(HubError::NotPaired),
                    Err(e) => results.push(Err(e.to_string())),
                }
            }
            Ok(jobs::combine_pictures(&run, results))
        }
    })
    .await
}

/// One picture from a recording, as a data URL for an `<img>`. `thumb` is the small one, for while
/// the slider is moving; the sharp one follows when it stops. `Ok(None)` means the hub holds no
/// frame near that time.
#[tauri::command]
async fn job_picture(state: tauri::State<'_, AppState>, job_id: String, at: String, thumb: bool) -> Result<Option<String>, String> {
    job_picture_in(&state, &job_id, &at, thumb).await
}

pub async fn job_picture_in(state: &AppState, job_id: &str, at: &str, thumb: bool) -> Result<Option<String>, String> {
    use base64::engine::general_purpose::STANDARD;
    use base64::Engine;
    let (j, a) = (job_id.to_string(), at.to_string());
    let bytes = with_hub(state, move |h| {
        let (j, a) = (j.clone(), a.clone());
        async move { h.recording_picture(&j, &a, thumb).await }
    })
    .await?;
    Ok(bytes.map(|b| format!("data:image/jpeg;base64,{}", STANDARD.encode(b))))
}

/// One printer in full (a read; its controls are `printer_controls` and `printer_command`): readings, every alert, the two charts and whether it has a
/// camera. The charts come from their own route, so when they fail the rest of the screen stays
/// and `charts_note` carries the hub's own sentence.
#[tauri::command]
async fn printer_detail(state: tauri::State<'_, AppState>, printer_id: String) -> Result<printer_detail::PrinterDetailView, String> {
    printer_detail_in(&state, &printer_id).await
}

pub async fn printer_detail_in(state: &AppState, printer_id: &str) -> Result<printer_detail::PrinterDetailView, String> {
    let pid = printer_id.to_string();
    with_hub(state, move |h| {
        let pid = pid.clone();
        async move {
            let p = h.printer(&pid).await?;
            // A printer that is not reachable has no charts to ask for.
            let analytics = if p.online && p.state != model::State::Offline {
                match h.analytics(&pid).await {
                    Ok(v) => Ok(v),
                    Err(HubError::NotPaired) => return Err(HubError::NotPaired),
                    Err(e) => Err(e.to_string()),
                }
            } else {
                Ok(serde_json::Value::Null)
            };
            Ok(printer_detail::build(&p, &analytics, chrono::Utc::now(), &chrono::Local))
        }
    })
    .await
}

/// The filament card on a printer's page. A READ. `None` when the hub has no such route (404): no card, as on the
/// phone. Any other failure is an error the screen turns into "no card" rather than keeping a stale figure.
#[tauri::command]
async fn printer_filament(state: tauri::State<'_, AppState>, printer_id: String) -> Result<Option<filament::FilamentView>, String> {
    printer_filament_in(&state, &printer_id).await
}

pub async fn printer_filament_in(state: &AppState, printer_id: &str) -> Result<Option<filament::FilamentView>, String> {
    let pid = printer_id.to_string();
    let wire = with_hub(state, move |h| {
        let pid = pid.clone();
        async move { h.printer_filament(&pid).await }
    })
    .await?;
    Ok(wire.map(|w| filament::view(&w)))
}

// ---- "Macros and settings": the printer's own macros, config files and the maker's firmware (`printer_source.rs`). ----
// Every call but the fetch is a GET. The fetch downloads ONE named file onto the hub. Nothing is sent to a printer.

/// The whole screen. `show_secrets` is sent to the hub as `include_secrets=1` and only when true.
#[tauri::command]
async fn printer_source(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    printer_name: String,
    show_secrets: bool,
    share_with_assistant: bool,
) -> Result<printer_source::SourceScreen, String> {
    printer_source_in(&state, &printer_id, &printer_name, show_secrets, share_with_assistant).await
}

async fn source_get(state: &AppState, printer_id: &str, tail: String) -> Result<(u16, serde_json::Value), String> {
    let pid = printer_id.to_string();
    with_hub(state, move |h| {
        let (pid, tail) = (pid.clone(), tail.clone());
        async move { h.panel_get(&pid, &tail).await }
    })
    .await
}

pub async fn printer_source_in(
    state: &AppState,
    printer_id: &str,
    printer_name: &str,
    show_secrets: bool,
    share_with_assistant: bool,
) -> Result<printer_source::SourceScreen, String> {
    let macros = source_get(state, printer_id, printer_source::macros_path(show_secrets)).await;
    // The other two can fail without costing the macros: the card is simply not drawn, as on the phone.
    let files = source_get(state, printer_id, printer_source::FILES_PATH.to_string()).await.ok();
    let vendor = source_get(state, printer_id, printer_source::SOURCE_PATH.to_string()).await.ok();
    Ok(printer_source::screen(printer_name, macros, files, vendor, show_secrets, share_with_assistant))
}

/// "Ask why it did something" about one printer's macros (`AskWhyCard` on the phone). `POST /v1/ask/why` with
/// `subject: {kind: "printer", printer, include_secrets, source: [downloaded files]}`. `include_secrets` is true only while
/// BOTH switches are on (`printer_source::include_secrets`); the desktop sends that flag and never a value. The downloaded
/// files are read from the hub here, not taken from the webview. Changes nothing.
#[tauri::command]
async fn printer_ask_why(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    question: String,
    show_secrets: bool,
    share_with_assistant: bool,
) -> Result<assistant::WhyView, String> {
    printer_ask_why_in(&state, &printer_id, &question, show_secrets, share_with_assistant).await
}

pub async fn printer_ask_why_in(
    state: &AppState,
    printer_id: &str,
    question: &str,
    show_secrets: bool,
    share_with_assistant: bool,
) -> Result<assistant::WhyView, String> {
    let q = assistant::cleaned(question).ok_or_else(|| "Say what you want to know.".to_string())?;
    // The list can fail without costing the question: it is then asked with no firmware file named.
    let refs = match source_get(state, printer_id, printer_source::SOURCE_PATH.to_string()).await {
        Ok((s, b)) if (200..300).contains(&s) => printer_source::downloaded_refs(&b),
        _ => Vec::new(),
    };
    let body = printer_source::ask_body(&q, printer_id, printer_source::include_secrets(show_secrets, share_with_assistant), refs);
    let raw = with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(assistant::WHY_WAIT).ask_why(body).await }
    })
    .await
    .map_err(|e| ask_failed(e, assistant::WHY_UNAVAILABLE))?;
    Ok(assistant::why_view(&raw))
}

/// The two switches' words from their positions; pure, nothing is read or sent.
#[tauri::command]
fn printer_source_secrets(show: bool, share: bool) -> printer_source::Secrets {
    printer_source::secrets(show, share)
}

/// One config file, with credential values hidden by the hub unless `show_secrets`.
#[tauri::command]
async fn printer_config_file(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    path: String,
    show_secrets: bool,
) -> Result<printer_source::ConfigFileView, String> {
    printer_config_file_in(&state, &printer_id, &path, show_secrets).await
}

pub async fn printer_config_file_in(state: &AppState, printer_id: &str, path: &str, show_secrets: bool) -> Result<printer_source::ConfigFileView, String> {
    match source_get(state, printer_id, printer_source::file_path(path, show_secrets)).await {
        Ok((status, body)) => Ok(printer_source::config_file_view(path, status, &body)),
        Err(e) => Ok(printer_source::ConfigFileView { path: path.to_string(), note: None, text: None, problem: Some(e) }),
    }
}

/// A firmware file that is ALREADY downloaded. Never downloads.
#[tauri::command]
async fn printer_source_file(state: tauri::State<'_, AppState>, printer_id: String, repo: String, path: String) -> Result<printer_source::SourceFileView, String> {
    printer_source_file_in(&state, &printer_id, &repo, &path).await
}

pub async fn printer_source_file_in(state: &AppState, printer_id: &str, repo: &str, path: &str) -> Result<printer_source::SourceFileView, String> {
    let (status, body) = source_get(state, printer_id, printer_source::source_file_path(repo, path)).await?;
    printer_source::source_file_view(status, &body)
}

/// "Download this file": the person typed one path and pressed the button. The one POST on this screen.
#[tauri::command]
async fn printer_source_fetch(state: tauri::State<'_, AppState>, printer_id: String, repo: String, path: String) -> Result<printer_source::FetchedView, String> {
    printer_source_fetch_in(&state, &printer_id, &repo, &path).await
}

pub async fn printer_source_fetch_in(state: &AppState, printer_id: &str, repo: &str, path: &str) -> Result<printer_source::FetchedView, String> {
    let body = printer_source::fetch_body(repo, path)?;
    let pid = printer_id.to_string();
    let got = with_hub(state, move |h| {
        let (pid, body) = (pid.clone(), body.clone());
        async move { h.source_fetch(&pid, body).await }
    })
    .await?;
    let file = printer_source::source_file_view(200, &got)?;
    let vendor = match source_get(state, printer_id, printer_source::SOURCE_PATH.to_string()).await {
        Ok((s, b)) if (200..300).contains(&s) => printer_source::vendor_card(&b),
        _ => None,
    };
    Ok(printer_source::FetchedView { file, vendor })
}

/// Write one: a weight from the kitchen scales for a reel. Changes the hub's filament ledger only; no printer command.
#[tauri::command]
async fn filament_weigh(state: tauri::State<'_, AppState>, reel_id: String, grams: String) -> Result<(), String> {
    filament_weigh_in(&state, &reel_id, &grams).await
}

pub async fn filament_weigh_in(state: &AppState, reel_id: &str, grams: &str) -> Result<(), String> {
    let body = filament::weigh_body(grams)?;
    let id = reel_id.to_string();
    with_hub(state, move |h| {
        let (id, body) = (id.clone(), body.clone());
        async move { h.weigh_reel(&id, body).await.map(|_| ()) }
    })
    .await
}

/// Wave 3 (a): save a reel's colour on the HUB's record, for a printer that stores no colour. No printer command: the hub sends
/// nothing to the printer, so this is allowed at any time, mid-print included. The hub's own sentence comes back on a refusal.
#[tauri::command]
async fn filament_save_colour(state: tauri::State<'_, AppState>, printer_id: String, slot: i64, colour_hex: String) -> Result<(), String> {
    filament_save_colour_in(&state, &printer_id, slot, &colour_hex).await
}

pub async fn filament_save_colour_in(state: &AppState, printer_id: &str, slot: i64, colour_hex: &str) -> Result<(), String> {
    let hex = materials::checked_colour(colour_hex)?;
    let id = printer_id.to_string();
    with_hub(state, move |h| {
        let (id, hex) = (id.clone(), hex.clone());
        async move { h.save_reel_colour(&id, slot, &hex).await.map(|_| ()) }
    })
    .await
}

/// Write two: a fresh reel in a slot (material, and a starting weight if given). Ledger only; no printer command.
#[tauri::command]
async fn filament_add_reel(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    slot: i64,
    material: String,
    grams: String,
) -> Result<(), String> {
    filament_add_reel_in(&state, &printer_id, slot, &material, &grams).await
}

pub async fn filament_add_reel_in(state: &AppState, printer_id: &str, slot: i64, material: &str, grams: &str) -> Result<(), String> {
    let body = filament::new_reel_body(printer_id, slot, material, grams)?;
    with_hub(state, move |h| {
        let body = body.clone();
        async move { h.create_reel(body).await.map(|_| ()) }
    })
    .await
}

/// Write three: how full a reel set on the printer is. The hub starts counting that reel. Ledger only; no printer command.
#[tauri::command]
async fn filament_fullness(state: tauri::State<'_, AppState>, answer: filament::FullnessAnswer) -> Result<(), String> {
    filament_fullness_in(&state, &answer).await
}

pub async fn filament_fullness_in(state: &AppState, answer: &filament::FullnessAnswer) -> Result<(), String> {
    let body = filament::fullness_body(answer.fraction)?;
    let (pid, slot) = (answer.printer_id.clone(), answer.slot);
    with_hub(state, move |h| {
        let (pid, body) = (pid.clone(), body.clone());
        async move { h.set_fullness(&pid, slot, body).await.map(|_| ()) }
    })
    .await
}

/// What the printer screen may offer right now, decided from the printer the hub just described. A READ.
#[tauri::command]
async fn printer_controls(state: tauri::State<'_, AppState>, printer_id: String) -> Result<controls::ControlsView, String> {
    printer_controls_in(&state, &printer_id).await
}

pub async fn printer_controls_in(state: &AppState, printer_id: &str) -> Result<controls::ControlsView, String> {
    let pid = printer_id.to_string();
    with_hub(state, move |h| {
        let pid = pid.clone();
        async move { Ok(controls::build(&h.printer(&pid).await?)) }
    })
    .await
}

/// "Try the controls again" on a printer's note. Sends nothing to the printer: the hub forgets that the printer refused one of
/// its commands. A hub without the route (404) is answered in words, not as a failure.
#[tauri::command]
async fn controls_retry(state: tauri::State<'_, AppState>, printer_id: String) -> Result<controls::RetryOutcome, String> {
    controls_retry_in(&state, &printer_id).await
}

pub async fn controls_retry_in(state: &AppState, printer_id: &str) -> Result<controls::RetryOutcome, String> {
    let pid = printer_id.to_string();
    let answer = with_hub(state, move |h| {
        let pid = pid.clone();
        async move {
            match h.retry_controls(&pid).await {
                Err(HubError::Refused { status: 404, .. }) => Ok(None),
                Ok(v) => Ok(Some(v)),
                Err(e) => Err(e),
            }
        }
    })
    .await?;
    Ok(match answer {
        Some(v) => controls::retry_outcome(&v),
        None => controls::RetryOutcome { forgotten: false, capabilities: Vec::new(), message: Some(controls::RETRY_OLD_HUB.to_string()) },
    })
}

/// The objects on the plate, for skipping. A READ.
#[tauri::command]
async fn printer_objects(state: tauri::State<'_, AppState>, printer_id: String) -> Result<controls::ObjectsView, String> {
    printer_objects_in(&state, &printer_id).await
}

pub async fn printer_objects_in(state: &AppState, printer_id: &str) -> Result<controls::ObjectsView, String> {
    let pid = printer_id.to_string();
    with_hub(state, move |h| {
        let pid = pid.clone();
        async move { Ok(controls::objects_view(&h.objects(&pid).await?)) }
    })
    .await
}

/// THE ONE WRITE on the printer screen: a live control, sent through the hub's state-bound command route.
/// `expect_state` is the state the screen is showing. `customer_confirmed` is true only when the app has just
/// asked the customer about this exact request in its own words (cancel, skip objects); for those two a hub
/// card is answered at once, and for nothing else.
#[tauri::command]
async fn printer_command(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    expect_state: String,
    request: controls::ControlRequest,
    confirm_token: Option<String>,
    customer_confirmed: bool,
) -> Result<controls::Outcome, String> {
    printer_command_in(&state, &printer_id, &expect_state, &request, confirm_token.as_deref(), customer_confirmed).await
}

pub async fn printer_command_in(
    state: &AppState,
    printer_id: &str,
    expect_state: &str,
    request: &controls::ControlRequest,
    confirm_token: Option<&str>,
    customer_confirmed: bool,
) -> Result<controls::Outcome, String> {
    if expect_state.is_empty() {
        return Err("The app did not know what state the printer was in, so nothing was sent.".to_string());
    }
    if let Some(no) = controls::bed_floor_refusal(request, expect_state) {
        return Err(no);
    }
    let (action, args) = request.wire()?;
    let mark = request.confirmed_in_app_mark(customer_confirmed);
    let send = |token: Option<String>| {
        let mut body = controls::request_body(action, &args, expect_state, token.as_deref());
        if let Some(m) = mark {
            body["confirmed_in_app"] = serde_json::json!(m);
        }
        let pid = printer_id.to_string();
        async move {
            with_hub(state, move |h| {
                let (pid, body) = (pid.clone(), body.clone());
                async move { h.command(&pid, &body).await }
            })
            .await
        }
    };
    let (status, body) = send(confirm_token.map(str::to_string)).await?;
    let mut outcome = controls::interpret(status, &body);
    let again = controls::auto_resend_token(request, customer_confirmed, confirm_token.is_some(), &outcome).map(str::to_string);
    if let Some(t) = again {
        let (status, body) = send(Some(t)).await?;
        outcome = controls::interpret(status, &body);
    }
    Ok(outcome)
}

/// The printer console (the phone's `ConsoleView`). A READ. See `console.rs`.
#[tauri::command]
async fn printer_console(state: tauri::State<'_, AppState>, printer_id: String) -> Result<console::ConsoleView, String> {
    console::view_in(&state, &printer_id).await
}

/// One console line, sent through the hub's state-bound command route ONLY when the customer pressed send, a quick
/// button, or "Do it" on the hub's card (then with that card's token). See `console.rs`.
#[tauri::command]
async fn console_send(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    expect_state: String,
    line: String,
    confirm_token: Option<String>,
) -> Result<Option<console::ConsoleAnswer>, String> {
    console::send_in(&state, &printer_id, &expect_state, &line, confirm_token.as_deref(), &console::now_text()).await
}

/// The facts the printer page's panels need that the other views do not carry. A READ. See `panels.rs`.
#[tauri::command]
async fn panel_printer(state: tauri::State<'_, AppState>, printer_id: String) -> Result<panels::PanelPrinter, String> {
    let pid = printer_id.clone();
    with_hub(&state, move |h| {
        let pid = pid.clone();
        async move { Ok(panels::describe(&h.printer(&pid).await?)) }
    })
    .await
}

/// One of the panel reads (console log, command list, temperature history, system, mesh profiles, bed mesh, endstops).
/// A READ; an unknown route name is refused before anything is sent. See `panels.rs`.
#[tauri::command]
async fn panel_get(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    route: String,
    count: Option<u32>,
    seconds: Option<u32>,
) -> Result<panels::PanelRead, String> {
    let tail = panels::read_path(&route, count, seconds)?;
    let pid = printer_id.clone();
    let (status, body) = with_hub(&state, move |h| {
        let (pid, tail) = (pid.clone(), tail.clone());
        async move { h.panel_get(&pid, &tail).await }
    })
    .await?;
    Ok(panels::read_answer(status, &body))
}

/// A call to the hub's model-sites routes (`/v1/sites/...`), for the Sites screens. The answer comes back with its status
/// because 409 (`fetch_via_client`), 503 (a site backed off) and 404 each have their own screen. Reads, plus the one
/// POST that adds a model to the Library. Nothing here slices or touches a printer. See `sites.rs`.
#[tauri::command]
async fn sites_call(
    state: tauri::State<'_, AppState>,
    method: String,
    path: String,
    body: Option<serde_json::Value>,
) -> Result<sites::Answer, String> {
    let method = sites::method_ok(&method).ok_or_else(|| "That is not a request the sites screens make.".to_string())?;
    if !sites::path_ok(&path) {
        return Err("That is not a model-sites address.".to_string());
    }
    // An add downloads a file on the hub, so it may take longer than an ordinary read.
    let wait = if method == "POST" { std::time::Duration::from_secs(120) } else { std::time::Duration::from_secs(30) };
    let (status, body) = with_hub(&state, move |h| {
        let (path, body) = (path.clone(), body.clone());
        async move { h.patient(wait).sites_request(method, &path, body.as_ref()).await }
    })
    .await?;
    Ok(sites::Answer { status, body })
}

/// ONE request in the customer's own MakerWorld web session (a hidden page of the site's own origin; see `site_session.rs`).
/// The raw answer goes back to the screen, which posts it to the hub's `/normalise`. Reads and the one POST only.
#[tauri::command]
async fn site_session_fetch<R: tauri::Runtime>(
    app: tauri::AppHandle<R>,
    site: String,
    origin: String,
    method: String,
    path: String,
    body: Option<String>,
) -> Result<site_session::SessionAnswer, String> {
    site_session::fetch(&app, &site, &origin, &method, &path, body.as_deref()).await
}

/// Shows the site's OWN sign-in page and returns when the customer closes it. A password is never seen by this app.
#[tauri::command]
async fn site_sign_in<R: tauri::Runtime>(app: tauri::AppHandle<R>, site: String) -> Result<(), String> {
    site_session::sign_in(&app, &site).await
}

/// A write from the printer page's panels, through the hub's state-bound command route. Only the four actions the
/// panels use are carried (`panels::ACTIONS`); the hub still decides every safety rule. See `panels.rs`.
#[tauri::command]
async fn panel_command(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    expect_state: String,
    action: String,
    args: serde_json::Value,
    confirm_token: Option<String>,
) -> Result<controls::Outcome, String> {
    let body = panels::command_body(&action, &args, &expect_state, confirm_token.as_deref())?;
    let pid = printer_id.clone();
    let (status, reply) = with_hub(&state, move |h| {
        let (pid, body) = (pid.clone(), body.clone());
        async move { h.command(&pid, &body).await }
    })
    .await?;
    Ok(controls::interpret(status, &reply))
}

/// "Cancel" on a console card. Sends nothing; returns the history line that says so.
#[tauri::command]
fn console_declined(line: String) -> console::Entry {
    console::declined(&line, &console::now_text())
}

/// One still from a printer's camera as a data URL. `Ok(None)` means the hub answered with
/// something that is not a picture; a refusal is an error carrying the hub's own sentence.
#[tauri::command]
async fn printer_snapshot(state: tauri::State<'_, AppState>, camera_id: String) -> Result<Option<String>, String> {
    printer_snapshot_in(&state, &camera_id).await
}

pub async fn printer_snapshot_in(state: &AppState, camera_id: &str) -> Result<Option<String>, String> {
    use base64::engine::general_purpose::STANDARD;
    use base64::Engine;
    let c = camera_id.to_string();
    let bytes = with_hub(state, move |h| {
        let c = c.clone();
        async move { h.camera_snapshot(&c).await }
    })
    .await?;
    Ok(bytes.map(|b| format!("data:image/jpeg;base64,{}", STANDARD.encode(b))))
}

/// Read-only. Opens one LIVE camera (`live_camera.rs`): the hub's MJPEG stream at home, fresh snapshots through the
/// relay. Pictures arrive on `on_event`, newest only; the answer is the id `camera_live_close` takes. Two reads, never a
/// printer command.
#[tauri::command]
async fn camera_live_open<R: tauri::Runtime>(
    app: tauri::AppHandle<R>,
    camera_id: String,
    note: Option<String>,
    on_event: tauri::ipc::Channel<live_camera::LiveEvent>,
) -> Result<u64, String> {
    use tauri::Manager;
    let handle = tauri::async_runtime::spawn(async move {
        let st = app.state::<AppState>();
        let state: &AppState = st.inner();
        let cid = camera_id.clone();
        let open = || {
            let cid = cid.clone();
            async move {
                with_hub_keep(state, move |h| {
                    let c = cid.clone();
                    async move { h.camera_live(&c).await }
                })
                .await
                .map(|r| match r {
                    Some(resp) => live_camera::Opened::Stream(resp),
                    None => live_camera::Opened::Snapshots,
                })
            }
        };
        let snap = || {
            let cid = cid.clone();
            async move {
                with_hub_keep(state, move |h| {
                    let c = cid.clone();
                    async move { h.camera_snapshot(&c).await }
                })
                .await
            }
        };
        live_camera::run(open, snap, note, |e| on_event.send(e).is_ok(), live_camera::Timing::REAL).await;
    });
    Ok(live_camera::remember(handle))
}

/// Stops one live camera (the screen closed it, scrolled it away, or the window was hidden).
#[tauri::command]
fn camera_live_close(id: u64) -> bool {
    live_camera::close(id)
}

/// Read-only. Live layers: which layer of `file` (a G-code of `count` layers) the printer is on now (`viewer/live.rs`).
#[tauri::command]
async fn viewer_live_layer(state: tauri::State<'_, AppState>, printer_id: String, file: String, count: usize) -> Result<viewer::live::LiveLayer, String> {
    let p = with_hub(&state, move |h| {
        let id = printer_id.clone();
        async move { h.printer(&id).await }
    })
    .await?;
    Ok(viewer::live::live_layer(&p, &file, count))
}

/// "Add this link to your Library?": the phone's words for a model page, or a sentence when it is not a link the phone
/// would take. Nothing is sent.
#[tauri::command]
fn link_review(url: String) -> Result<outside::LinkReview, String> {
    outside::link_review(&url)
}

/// His Add: the link becomes a Library bookmark (`make::bookmark_in`). Downloads nothing, prints nothing.
#[tauri::command]
async fn import_link(state: tauri::State<'_, AppState>, url: String, client_id: String) -> Result<make::Arrived, String> {
    make::bookmark_in(&state, &url, &client_id).await
}

/// Copies, fill the plate and size INSIDE the 3D viewer (`viewer/copies.rs`): the hub writes a new plate file with the
/// copies laid out on this printer's bed. Never slices; nothing goes near a printer.
#[tauri::command]
async fn viewer_copies(
    state: tauri::State<'_, AppState>,
    path: String,
    printer_id: String,
    count: u32,
    fill: bool,
    scale: f64,
) -> Result<viewer::copies::ViewerCopies, String> {
    let body = viewer::copies::body(&path, &printer_id, count, fill, scale);
    let (status, v) = with_hub(&state, move |h| {
        let body = body.clone();
        async move { h.patient(make::PREPARE_WAIT).adapt_copies(body).await }
    })
    .await?;
    Ok(viewer::copies::answer(status, &v))
}

/// Read-only. Every camera, for the Cameras screen's grid.
#[tauri::command]
async fn cameras_view(state: tauri::State<'_, AppState>) -> Result<cameras::CamerasView, String> {
    cameras::cameras_view_in(&state).await
}

/// Read-only. One camera screen: the printer's recordings and one time window of the chosen one (never the whole index).
#[tauri::command]
async fn camera_playback(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    job_id: Option<String>,
    focus: cameras::Focus,
) -> Result<cameras::PlaybackView, String> {
    cameras::playback_in(&state, &printer_id, job_id.as_deref(), focus).await
}

/// Read-only. The Printers screen's timeline for one running print: the whole recording, thinned by the hub to 240 pictures.
#[tauri::command]
async fn hero_timeline(state: tauri::State<'_, AppState>, printer_id: String) -> Result<cameras::PlaybackView, String> {
    cameras::hero_timeline_in(&state, &printer_id).await
}

/// Read-only. Which Library model a print was made from: the hub's own link first (it keeps every print's files, even
/// for a print a script sent), then the file name; or a sentence saying why it cannot be told. An older hub, or any
/// error from the route, is "the hub cannot say" and the name match answers alone, exactly as before.
#[tauri::command]
async fn model_for_print(state: tauri::State<'_, AppState>, printer_id: String, file: String) -> Result<modelwork::ModelMatch, String> {
    let lib = modelwork_library_in(&state).await?;
    let (pid, f) = (printer_id.clone(), file.clone());
    let hub_said = with_hub(&state, move |h| {
        let (pid, f) = (pid.clone(), f.clone());
        async move { Ok(h.print_files(&pid, &f).await.ok()) }
    })
    .await
    .unwrap_or(None);
    Ok(modelwork::decide_model_for_print(&file, hub_said.as_ref(), &lib))
}

/// Read-only. The hub's own record of a print's files (`GET /v1/print-files`), raw, or null when it cannot say. The model
/// resolver reads `source.path` from it. Never an error: a hub without the route is "cannot say".
#[tauri::command]
async fn print_files_read(state: tauri::State<'_, AppState>, printer_id: String, file: String, started_at: Option<String>) -> Result<Option<serde_json::Value>, String> {
    Ok(with_hub(&state, move |h| {
        let (p, f, t) = (printer_id.clone(), file.clone(), started_at.clone());
        async move { Ok(h.print_files_at(&p, &f, t.as_deref()).await.ok()) }
    })
    .await
    .unwrap_or(None))
}

/// Read-only. "Print on a different printer" (`GET /v1/print-elsewhere`), raw: the model the print was made from and every
/// other printer, each with what it reports loaded and whether it can take a re-slice of that model, and why not. Nothing is
/// sliced or sent; choosing a printer opens the model page on it.
#[tauri::command]
async fn print_elsewhere(state: tauri::State<'_, AppState>, printer_id: String, file: String, started_at: Option<String>) -> Result<serde_json::Value, String> {
    with_hub(&state, move |h| {
        let (p, f, t) = (printer_id.clone(), file.clone(), started_at.clone());
        async move { h.print_elsewhere(&p, &f, t.as_deref()).await }
    })
    .await
}

/// Read-only. Where each copy of a print sits on the plate (`GET /v1/print-files/plate`), raw, or null when the hub has no
/// such route or cannot say. The viewer draws the model once per copy; null leaves it drawing one, as it always did.
#[tauri::command]
async fn plate_layout(state: tauri::State<'_, AppState>, printer_id: String, file: String, started_at: Option<String>) -> Result<Option<serde_json::Value>, String> {
    Ok(with_hub(&state, move |h| {
        let (p, f, t) = (printer_id.clone(), file.clone(), started_at.clone());
        async move { Ok(h.plate_layout(&p, &f, t.as_deref()).await.ok()) }
    })
    .await
    .unwrap_or(None))
}

/// How long "Find the original" may take: the first answer measures the print's shape and searches two sites.
const FIND_ORIGINAL_WAIT: std::time::Duration = std::time::Duration::from_secs(200);

/// Read-only. Candidates for the model a print was made from, for the customer to choose between: this computer first,
/// then MakerWorld and Printables. Slow the first time. Links nothing.
#[tauri::command]
async fn find_original(state: tauri::State<'_, AppState>, printer_id: String, file: String) -> Result<modelwork::original::FoundOriginal, String> {
    let (pid, f) = (printer_id.clone(), file.clone());
    let raw = with_hub(&state, move |h| {
        let (pid, f) = (pid.clone(), f.clone());
        async move { h.patient(FIND_ORIGINAL_WAIT).find_original(&pid, &f).await }
    })
    .await?;
    Ok(modelwork::original::parse_found(&raw))
}

/// The customer picked a model as a print's original (the one write here, and only from his click). The hub keeps the
/// link for good; the answer is the Library model to open, with the scale it was printed at.
#[tauri::command]
async fn link_original(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    file: String,
    path: Option<String>,
    library_id: Option<String>,
    scale: Option<f64>,
) -> Result<modelwork::ModelMatch, String> {
    let body = modelwork::original::link_body(&printer_id, &file, path.as_deref(), library_id.as_deref(), scale)?;
    let files = with_hub(&state, move |h| {
        let b = body.clone();
        async move { h.link_original(b).await }
    })
    .await?;
    let lib = modelwork_library_in(&state).await?;
    Ok(modelwork::decide_model_for_print(&file, Some(&files), &lib))
}

/// Read-only. The slicer settings a kept G-code was sliced with.
#[tauri::command]
async fn gcode_settings(state: tauri::State<'_, AppState>, path: String) -> Result<modelwork::original::SettingsView, String> {
    let raw = with_hub(&state, move |h| {
        let p = path.clone();
        async move { h.gcode_settings(&p).await }
    })
    .await?;
    Ok(modelwork::original::parse_settings(&raw))
}

/// Opens a model site's page in the system browser. Web addresses only; nothing is sent to any printer.
#[tauri::command]
fn open_in_browser(url: String) -> Result<(), String> {
    if !modelwork::original::browser_url_ok(&url) {
        return Err("That is not a web address I can open.".to_string());
    }
    #[cfg(target_os = "macos")]
    let mut cmd = std::process::Command::new("open");
    #[cfg(target_os = "windows")]
    let mut cmd = {
        let mut c = std::process::Command::new("rundll32");
        c.arg("url.dll,FileProtocolHandler");
        c
    };
    #[cfg(not(any(target_os = "macos", target_os = "windows")))]
    let mut cmd = std::process::Command::new("xdg-open");
    cmd.arg(&url).spawn().map(|_| ()).map_err(|e| format!("I could not open your browser: {e}"))
}

/// Read-only and pure: which picture "Jump to layer" lands on, or why it cannot.
#[tauri::command]
fn camera_jump_layer(layers: Vec<Option<i64>>, layer: i64) -> cameras::LayerJump {
    cameras::jump_to_layer(&layers, layer)
}

/// The queue: what is next, in print order, and which printers are free for it. The printers list
/// is only used for names, so a failure there leaves the queue standing with the hub's sentence;
/// a failure of the queue itself is an error carrying the hub's own words.
async fn queue_shaped(h: &Hub, snapshot: serde_json::Value) -> Result<queue::QueueView, HubError> {
    let printers = match h.printers().await {
        Ok(p) => Ok(p.into_iter().map(|p| (p.id, p.name)).collect()),
        Err(HubError::NotPaired) => return Err(HubError::NotPaired),
        Err(e) => Err(e.to_string()),
    };
    queue::build(&snapshot, printers).map_err(HubError::Other)
}

/// Read-only. The queue in words: the Ready prompts and the Up next list.
#[tauri::command]
async fn queue_view(state: tauri::State<'_, AppState>) -> Result<queue::QueueView, String> {
    queue_view_in(&state).await
}

pub async fn queue_view_in(state: &AppState) -> Result<queue::QueueView, String> {
    with_hub(state, |h| async move {
        let snap = h.queue().await?;
        queue_shaped(&h, snap).await
    })
    .await
}

/// Move one queued job a place up or down. Takes the hub's CURRENT order, moves the one id and
/// sends every id back (the hub refuses anything less). Changes the hub's list and nothing on a
/// printer. A job already at that end, or no longer in the queue, sends nothing and the screen
/// redraws what the hub holds.
#[tauri::command]
async fn queue_move_entry(state: tauri::State<'_, AppState>, entry_id: String, up: bool) -> Result<queue::QueueView, String> {
    queue_move_entry_in(&state, &entry_id, up).await
}

pub async fn queue_move_entry_in(state: &AppState, entry_id: &str, up: bool) -> Result<queue::QueueView, String> {
    let id = entry_id.to_string();
    with_hub(state, move |h| {
        let id = id.clone();
        async move {
            let snap = h.queue().await?;
            // Scoped to the job's own queue: the others keep their places. A hub with no named queues: the whole list.
            let (qid, order) = queue::queue_and_order(&snap, &id);
            let snap = match queue::moved(&order, &id, up) {
                Some(order) => h.queue_reorder_in(qid.as_deref(), &order).await?,
                None => snap,
            };
            queue_shaped(&h, snap).await
        }
    })
    .await
}

/// Take one job out of the queue. The hub deletes ITS OWN copy of the file and nothing on a printer,
/// and refuses (409, quoted) while that job is being sent.
#[tauri::command]
async fn queue_remove_entry(state: tauri::State<'_, AppState>, entry_id: String) -> Result<queue::QueueView, String> {
    queue_remove_entry_in(&state, &entry_id).await
}

pub async fn queue_remove_entry_in(state: &AppState, entry_id: &str) -> Result<queue::QueueView, String> {
    let id = entry_id.to_string();
    with_hub(state, move |h| {
        let id = id.clone();
        async move {
            h.queue_remove(&id).await?;
            let snap = h.queue().await?;
            queue_shaped(&h, snap).await
        }
    })
    .await
}

/// What a press of Start or Send anyway came to: the queue as the hub now holds it, and, when the hub
/// refused, why. `view` is absent only when the refusal came and the queue could not be read afterwards;
/// the screen then keeps what it had.
#[derive(Debug, Clone, serde::Serialize)]
#[serde(rename_all = "camelCase")]
pub struct QueueStartOutcome {
    pub view: Option<queue::QueueView>,
    pub problem: Option<queue::StartProblem>,
}

/// Start a queued job on the printer the hub said was free, or (with `send_anyway`) overrule a pre-flight
/// stop the customer has just been shown. THE ONLY WAY THIS RUNS IS A BUTTON PRESS on the Ready card: nothing
/// polls it, calls it on a timer or reaches it from another command. It uses the hub's own
/// `POST /v1/queue/{id}/start`, the route the Files "Print this file" sheet uses, and the same pre-flight
/// check runs inside it. The hub, not this app, decides whether the printer is free.
#[tauri::command]
///
/// `trays` is present only from the tray picker's Start (a printer whose start needs a tray mapping, the H3C); absent,
/// the body is exactly the plain one.
async fn queue_start_entry(
    state: tauri::State<'_, AppState>,
    entry_id: String,
    printer_id: String,
    send_anyway: bool,
    trays: Option<trays::TrayStart>,
) -> Result<QueueStartOutcome, String> {
    queue_start_entry_mapped_in(&state, &entry_id, &printer_id, send_anyway, trays.as_ref()).await
}

pub async fn queue_start_entry_in(
    state: &AppState,
    entry_id: &str,
    printer_id: &str,
    send_anyway: bool,
) -> Result<QueueStartOutcome, String> {
    queue_start_entry_mapped_in(state, entry_id, printer_id, send_anyway, None).await
}

pub async fn queue_start_entry_mapped_in(
    state: &AppState,
    entry_id: &str,
    printer_id: &str,
    send_anyway: bool,
    trays: Option<&trays::TrayStart>,
) -> Result<QueueStartOutcome, String> {
    let (eid, pid, trays) = (entry_id.to_string(), printer_id.to_string(), trays.cloned());
    with_hub(state, move |h| {
        let (eid, pid, trays) = (eid.clone(), pid.clone(), trays.clone());
        async move {
            let problem = match h.queue_start_checked(&eid, &pid, send_anyway, trays.as_ref()).await {
                Ok(_) => None,
                Err(hub::StartRefusal {
                    error: hub::HubError::Refused { status, reason, fix, .. },
                    preflight,
                    needs_tray_confirmation,
                    colour_mismatch,
                }) => Some(
                    queue::start_refusal(status, &reason, fix.as_deref().unwrap_or(""), preflight.as_ref())
                        .with_tray_flags(needs_tray_confirmation, colour_mismatch),
                ),
                // These two mean the connection itself needs attention, and `with_hub` handles them.
                Err(hub::StartRefusal { error: e @ (hub::HubError::NotPaired | hub::HubError::HubSilent(_)), .. }) => return Err(e),
                Err(hub::StartRefusal { error, .. }) => Some(queue::start_refusal(0, &error.to_string(), "", None)),
            };
            // The send continues on the hub; the next read of the queue carries it. A refusal also leaves its
            // reason on the entry, so read again either way, as the phone does.
            let view = match h.queue().await {
                Ok(snap) => queue_shaped(&h, snap).await.ok(),
                Err(_) => None,
            };
            Ok(QueueStartOutcome { view, problem })
        }
    })
    .await
}


/// BEFORE A QUEUE START: does this job go through the tray picker on this printer, and with what? READS ONLY:
/// `GET /v1/queue/{id}/tools?printer=` (the answer), then, only when that says the printer maps by tray,
/// `GET /v1/printers/{id}/trays` (labels and remaining % only; its failure costs the labels, not the picker). None when
/// the start goes ahead as it always did: the tools read failed (an older hub, an unreachable printer: the start itself
/// then answers in the hub's words), or the hub says this printer needs no tray mapping. Sends nothing to a printer.
///
/// SEQUENTIAL, NOT CONCURRENT (a judgement call against the brief). Run with `tokio::join!` over the relay, the two
/// requests' tunnels displaced each other and the tools answer came back as "isn't answering" (measured in
/// `the_tray_plan_reads_tools_and_trays_and_sends_nothing`). One after the other is one extra round trip, only on a
/// tray-mapped printer, and every other printer's Start makes no `/trays` read at all.
#[tauri::command]
async fn queue_tray_plan(state: tauri::State<'_, AppState>, entry_id: String, printer_id: String) -> Result<Option<trays::TrayPlan>, String> {
    Ok(queue_tray_plan_in(&state, &entry_id, &printer_id).await)
}

pub async fn queue_tray_plan_in(state: &AppState, entry_id: &str, printer_id: &str) -> Option<trays::TrayPlan> {
    let (eid, pid) = (entry_id.to_string(), printer_id.to_string());
    let raw = with_hub_keep(state, move |h| {
        let (eid, pid) = (eid.clone(), pid.clone());
        async move { h.queue_tools(&eid, &pid).await }
    })
    .await
    .ok()?;
    let tools = trays::queue_tools(&raw);
    if !trays::is_tray_mapped(&tools) {
        return None;
    }
    let pid = printer_id.to_string();
    let listed = with_hub_keep(state, move |h| {
        let pid = pid.clone();
        async move { h.printer_trays(&pid).await }
    })
    .await
    .ok()
    .map(|v| trays::trays_of(&v));
    trays::plan(&tools, listed.as_deref())
}

/// The trays loaded on a printer, for the Slice screen's tray choice. A READ; a failure is one line, not an error.
#[tauri::command]
async fn printer_trays(state: tauri::State<'_, AppState>, printer_id: String) -> Result<trays::TraysView, String> {
    Ok(printer_trays_in(&state, &printer_id).await)
}

pub async fn printer_trays_in(state: &AppState, printer_id: &str) -> trays::TraysView {
    let pid = printer_id.to_string();
    let got = with_hub_keep(state, move |h| {
        let pid = pid.clone();
        async move { h.printer_trays(&pid).await }
    })
    .await;
    match got {
        Ok(v) => trays::trays_view(Ok(&v)),
        Err(e) => trays::trays_view(Err(e.to_string())),
    }
}

// ------------------------------------------------------------------------------------- Named queues and lists
// Thin commands over `named_cmds.rs` (the logic is in the `_in` functions, as for the commands above). NOTHING HERE STARTS A
// PRINT: adding, moving, reordering, renaming and managing queues and lists change the hub's own lists and nothing on a
// printer. The only start is `queue_start_entry`.

/// Drag: the job takes the place of another job in the same queue.
#[tauri::command]
async fn queue_move_entry_to(state: tauri::State<'_, AppState>, entry_id: String, target_id: String) -> Result<queue::QueueView, String> {
    named_cmds::queue_move_entry_to_in(&state, &entry_id, &target_id).await
}

/// Move a job to another queue (it goes last there) and/or rename it.
#[tauri::command]
async fn queue_edit_entry(state: tauri::State<'_, AppState>, entry_id: String, queue: Option<String>, name: Option<String>) -> Result<queue::QueueView, String> {
    named_cmds::queue_edit_entry_in(&state, &entry_id, queue.as_deref(), name.as_deref()).await
}

#[tauri::command]
async fn queues_create(state: tauri::State<'_, AppState>, name: String, links: named_cmds::QueueLinks) -> Result<queue::QueueView, String> {
    named_cmds::queues_create_in(&state, &name, &links).await
}

#[tauri::command]
async fn queues_edit(state: tauri::State<'_, AppState>, id: String, name: Option<String>, links: Option<named_cmds::QueueLinks>) -> Result<queue::QueueView, String> {
    named_cmds::queues_edit_in(&state, &id, name.as_deref(), links).await
}

#[tauri::command]
async fn queues_delete(state: tauri::State<'_, AppState>, id: String, move_to: Option<String>) -> Result<queue::QueueView, String> {
    named_cmds::queues_delete_in(&state, &id, move_to.as_deref()).await
}

#[tauri::command]
async fn queues_move(state: tauri::State<'_, AppState>, id: String, up: bool) -> Result<queue::QueueView, String> {
    named_cmds::queues_move_in(&state, &id, up).await
}

/// The queues he can add to. An older hub answers "update the hub".
#[tauri::command]
async fn queue_choices(state: tauri::State<'_, AppState>) -> Result<Vec<queue::QueueChoice>, String> {
    named_cmds::queue_choices_in(&state).await
}

/// "Add to queue" from anywhere. Puts a row in a queue and starts nothing.
#[tauri::command]
async fn queue_add_item(state: tauri::State<'_, AppState>, source: hub::named::QueueSource) -> Result<named_cmds::Added, String> {
    named_cmds::queue_add_item_in(&state, source).await
}

/// The Printers cards' "Next up" lines. A read.
#[tauri::command]
async fn queue_next_up(state: tauri::State<'_, AppState>) -> Result<Vec<named_cmds::NextUp>, String> {
    named_cmds::queue_next_up_in(&state).await
}

// ------------------------------------------------------------------------------------- Browsing your Mac, and the queue's Add a file
// The browser (`mac_browser.rs`) is reusable: the Queue's "Add a file" and the Prepare flow both use it. Browsing is GETs; the
// first write is the customer's answer to "Where should it live?" or an add to the queue. NOTHING here starts a print.

/// Where the customer may start looking on the hub's Mac. A read.
#[tauri::command]
async fn mac_places(state: tauri::State<'_, AppState>) -> Result<mac_browser::PlacesView, String> {
    mac_browser::places_in(&state).await
}

/// One folder on the hub's Mac. A read. `places` is the list `mac_places` gave; `accepts` is the file kinds the caller can use.
#[tauri::command]
async fn mac_folder(
    state: tauri::State<'_, AppState>,
    path: String,
    places: Vec<mac_browser::Place>,
    accepts: Vec<String>,
) -> Result<mac_browser::FolderView, String> {
    mac_browser::folder_in(&state, &path, &places, &accepts).await
}

/// The folder's rows in the order asked for, narrowed by what was typed. Asks nothing of the hub.
#[tauri::command]
fn mac_arrange(rows: Vec<mac_browser::Row>, sort: String, query: String) -> mac_browser::Arranged {
    mac_browser::arrange(rows, &sort, &query)
}

/// The customer chose a file: what does that mean? Either go ahead, or "Where should it live?". Moves and copies nothing.
#[tauri::command]
async fn mac_resolve(state: tauri::State<'_, AppState>, path: String, name: String) -> Result<mac_browser::Resolution, String> {
    mac_browser::resolve_in(&state, &path, &name).await
}

/// The customer's answer to "Where should it live?". The only call here that moves or copies a file, and only the hub does.
#[tauri::command]
async fn mac_answer(state: tauri::State<'_, AppState>, path: String, name: String, choice: String) -> Result<mac_browser::AnswerOutcome, String> {
    mac_browser::answer_in(&state, &path, &name, &choice).await
}

/// "Ready to print": prepared files that are not queued yet. A read.
#[tauri::command]
async fn queue_candidates(state: tauri::State<'_, AppState>) -> Result<queue_add::CandidatesView, String> {
    queue_add::candidates_in(&state).await
}

/// Which queue (or printer) a prepared file can go to. A read.
#[tauri::command]
async fn queue_candidate_options(state: tauri::State<'_, AppState>, printer_id: String, printer_name: String) -> Result<queue_add::AddOptions, String> {
    queue_add::options_in(&state, &printer_id, &printer_name).await
}

/// Put a prepared file in a queue. Starts nothing.
#[tauri::command]
async fn queue_candidate_add(state: tauri::State<'_, AppState>, adapt_job: String, mode: String, choice: String) -> Result<named_cmds::Added, String> {
    queue_add::add_candidate_in(&state, &adapt_job, &mode, &choice).await
}

/// A G-code file was chosen: add it at once if it names exactly one of the customer's printers, otherwise ask which.
#[tauri::command]
async fn queue_gcode_open(state: tauri::State<'_, AppState>, path: String, name: String) -> Result<queue_add::GcodeStep, String> {
    queue_add::gcode_open_in(&state, &path, &name).await
}

/// The hub's whole pre-flight for this file on this printer. A read: it adds nothing and sends the printer nothing.
#[tauri::command]
async fn queue_gcode_check(state: tauri::State<'_, AppState>, path: String, printer_id: String) -> Result<queue_add::CheckOutcome, String> {
    queue_add::gcode_check_in(&state, &path, &printer_id).await
}

/// Put a G-code file in the queue for the printer it was made for. Starts nothing.
#[tauri::command]
async fn queue_gcode_add(state: tauri::State<'_, AppState>, path: String, name: String, printer_id: String) -> Result<named_cmds::Added, String> {
    queue_add::gcode_add_in(&state, &path, &name, &printer_id).await
}

#[tauri::command]
async fn lists_view(state: tauri::State<'_, AppState>) -> Result<lists::ListsView, String> {
    named_cmds::lists_view_in(&state).await
}

#[tauri::command]
async fn lists_create(state: tauri::State<'_, AppState>, name: String) -> Result<lists::ListsView, String> {
    named_cmds::lists_create_in(&state, &name).await
}

#[tauri::command]
async fn lists_rename(state: tauri::State<'_, AppState>, id: String, name: String) -> Result<lists::ListsView, String> {
    named_cmds::lists_rename_in(&state, &id, &name).await
}

/// The default list cannot be deleted: the hub refuses, and its reason is shown.
#[tauri::command]
async fn lists_delete(state: tauri::State<'_, AppState>, id: String) -> Result<lists::ListsView, String> {
    named_cmds::lists_delete_in(&state, &id).await
}

#[tauri::command]
async fn lists_move(state: tauri::State<'_, AppState>, id: String, up: bool) -> Result<lists::ListsView, String> {
    named_cmds::lists_move_in(&state, &id, up).await
}

/// "Add to list" from anywhere. A model or link already on that list is said so.
#[tauri::command]
async fn lists_add_item(state: tauri::State<'_, AppState>, list_id: String, source: hub::named::ListSource) -> Result<lists::ListsView, String> {
    named_cmds::lists_add_item_in(&state, &list_id, source).await
}

/// Removes the reference only: no model and no file is deleted.
#[tauri::command]
async fn lists_remove_item(state: tauri::State<'_, AppState>, list_id: String, item_id: String) -> Result<lists::ListsView, String> {
    named_cmds::lists_remove_item_in(&state, &list_id, &item_id).await
}

#[tauri::command]
async fn lists_move_item_to_list(state: tauri::State<'_, AppState>, list_id: String, item_id: String, to: String) -> Result<lists::ListsView, String> {
    named_cmds::lists_move_item_to_list_in(&state, &list_id, &item_id, &to).await
}

#[tauri::command]
async fn lists_reorder_item(state: tauri::State<'_, AppState>, list_id: String, item_id: String, up: Option<bool>, target_id: Option<String>) -> Result<lists::ListsView, String> {
    named_cmds::lists_reorder_item_in(&state, &list_id, &item_id, up, target_id.as_deref()).await
}

/// "Queue this": the item becomes a row in a queue; it stays on the list. Starts nothing.
#[tauri::command]
async fn lists_queue_item(state: tauri::State<'_, AppState>, list_id: String, item_id: String, queue: Option<String>) -> Result<named_cmds::Added, String> {
    named_cmds::lists_queue_item_in(&state, &list_id, &item_id, queue.as_deref()).await
}

// ------------------------------------------------------------------------------------- Slicing

/// The slice screen's first answer, and every answer after the customer picks something: who can be sliced for, the
/// presets Orca ships for the chosen printer, and what is chosen. Read-only: it lists profile files and runs nothing.
#[tauri::command]
async fn slicing_setup(
    state: tauri::State<'_, AppState>,
    printer_id: Option<String>,
    picks: Option<slicing::Picks>,
) -> Result<slicing::SetupView, String> {
    slicing_setup_in(&state, printer_id.as_deref(), &picks.unwrap_or_default()).await
}

pub async fn slicing_setup_in(state: &AppState, printer_id: Option<&str>, picks: &slicing::Picks) -> Result<slicing::SetupView, String> {
    let (want, picks) = (printer_id.map(str::to_string), picks.clone());
    with_hub(state, move |h| {
        let (want, picks) = (want.clone(), picks.clone());
        async move {
            let printers = h.printers().await?;
            let Some(chosen) = want.as_ref().and_then(|w| printers.iter().find(|p| &p.id == w)).or_else(|| printers.first()) else {
                return Ok(slicing::no_printer());
            };
            match h.slicer_presets(&chosen.id).await {
                Ok(v) => slicing::setup(&printers, chosen, &v, &picks).map_err(HubError::Other),
                Err(e) if hub::is_route_missing(&e) => Ok(slicing::no_slicer(&printers)),
                Err(HubError::NotPaired) => Err(HubError::NotPaired),
                Err(e) => Ok(slicing::setup_presets_failed(&printers, chosen, e.to_string())),
            }
        }
    })
    .await
}

/// START A SLICE. Called from exactly one place, the Slice button's click. It produces a file on the hub's Mac
/// and touches no printer; the hub runs one slice at a time and CPU-heavy, so nothing calls this on a timer, on
/// load or on a retry. `plate` is the Plate section as the screen holds it: a `plate` object is sent only when the
/// customer changed something there.
#[tauri::command]
async fn slicing_start(
    state: tauri::State<'_, AppState>,
    model_path: String,
    printer_id: String,
    machine: String,
    process: String,
    filament: String,
    plate: Option<slice_plate::PlateInput>,
    trays: Option<Vec<i64>>,
) -> Result<slicing::Started, String> {
    slicing_start_trays_in(&state, &model_path, &printer_id, &machine, &process, &filament, plate.as_ref(), trays.as_deref()).await
}

pub async fn slicing_start_in(
    state: &AppState,
    model_path: &str,
    printer_id: &str,
    machine: &str,
    process: &str,
    filament: &str,
) -> Result<slicing::Started, String> {
    slicing_start_with_in(state, model_path, printer_id, machine, process, filament, None).await
}

pub async fn slicing_start_with_in(
    state: &AppState,
    model_path: &str,
    printer_id: &str,
    machine: &str,
    process: &str,
    filament: &str,
    plate: Option<&slice_plate::PlateInput>,
) -> Result<slicing::Started, String> {
    slicing_start_trays_in(state, model_path, printer_id, machine, process, filament, plate, None).await
}

/// `slicing_start_with_in`, plus the tray chosen for each colour on a printer that slices per tray (`hub::attach_trays`).
#[allow(clippy::too_many_arguments)]
pub async fn slicing_start_trays_in(
    state: &AppState,
    model_path: &str,
    printer_id: &str,
    machine: &str,
    process: &str,
    filament: &str,
    plate: Option<&slice_plate::PlateInput>,
    trays: Option<&[i64]>,
) -> Result<slicing::Started, String> {
    let a = [model_path, printer_id, machine, process, filament].map(str::to_string);
    let trays: Option<Vec<i64>> = trays.map(<[i64]>::to_vec);
    let (plate_obj, sent_plate) = slice_plate::for_request(model_path, plate);
    let objects = slice_objects::for_request(state, model_path, sent_plate)?;
    let paint = slice_paint::for_request(state, model_path, sent_plate)?;
    let mix = slice_mix::for_request(state, model_path, printer_id)?;
    with_hub(state, move |h| {
        let [model_path, printer_id, machine, process, filament] = a.clone();
        let plate_obj = plate_obj.clone();
        let objects = objects.clone();
        let paint = paint.clone();
        let mix = mix.clone();
        let trays = trays.clone();
        async move {
            // Checked against the hub's CURRENT lists, so a screen gone stale cannot send a name the hub no longer has.
            let presets = h.slicer_presets(&printer_id).await?;
            let vendor = slicing::slice_choice(&presets, &machine, &process, &filament).map_err(HubError::Other)?;
            let body = slice_plate::attach(hub::slice_body(&model_path, &printer_id, vendor.as_deref(), &machine, &process, &filament), plate_obj);
            // The trays chosen for each colour first; a mix on a printer that slices per tray then sends EVERY loaded tray.
            let body = hub::attach_trays(slice_paint::attach(slice_objects::attach(body, objects), paint), trays.as_deref());
            let body = slice_mix::attach(body, mix);
            let job = match h.slicer_slice(body).await {
                Err(e) if hub::is_route_missing(&e) => {
                    return Err(HubError::Other("This hub can't slice yet. Update the PrinterPilot hub on your Mac.".to_string()))
                }
                other => other?,
            };
            let job_id = slicing::job_id_of(&job)
                .ok_or_else(|| HubError::Other("The hub accepted the slice but did not say which job it is.".to_string()))?;
            let view = slicing::job_view(&job, "").map_err(HubError::Other)?;
            Ok(slicing::Started { job_id, view, sent_plate })
        }
    })
    .await
}

/// Where a slice is. Read-only. A hub that has forgotten the job, or that has stopped answering for
/// `slicing::MAX_MISSES` polls in a row, gives the "lost" view; a single bad poll is an error the screen can ignore.
#[tauri::command]
async fn slicing_job(state: tauri::State<'_, AppState>, job_id: String, printer_name: String) -> Result<slicing::JobView, String> {
    slicing_job_in(&state, &job_id, &printer_name).await
}

enum JobFetch {
    Job(serde_json::Value),
    Forgotten,
}

pub async fn slicing_job_in(state: &AppState, job_id: &str, printer_name: &str) -> Result<slicing::JobView, String> {
    let id = job_id.to_string();
    let got = with_hub(state, move |h| {
        let id = id.clone();
        async move {
            match h.slicer_job(&id).await {
                Ok(v) => Ok(JobFetch::Job(v)),
                // The hub keeps jobs in memory, so a restart makes every earlier job a 404 with a sentence.
                Err(HubError::Refused { status: 404, .. }) => Ok(JobFetch::Forgotten),
                Err(e) => Err(e),
            }
        }
    })
    .await;
    let forget = |s: &AppState| {
        s.slice_misses.lock().unwrap().remove(job_id);
    };
    match got {
        Ok(JobFetch::Job(v)) => {
            forget(state);
            slicing::job_view(&v, printer_name).map(|view| slicer_settings::note_unapplied(state, &v, view))
        }
        Ok(JobFetch::Forgotten) => {
            forget(state);
            Ok(slicing::lost(slicing::FORGOTTEN.to_string()))
        }
        Err(why) => {
            let n = {
                let mut m = state.slice_misses.lock().unwrap();
                let n = m.entry(job_id.to_string()).or_insert(0);
                *n += 1;
                *n
            };
            if n >= slicing::MAX_MISSES {
                forget(state);
                Ok(slicing::lost(slicing::lost_touch(&why)))
            } else {
                Err(why)
            }
        }
    }
}

/// Put a finished slice's G-code in the hub's queue. Starts nothing: the queue only lists what to print next, and a print
/// begins when the user starts it from the phone. The path is read off the hub's own record of the job, never taken from
/// the screen, so this cannot be used to queue any other file.
#[tauri::command]
async fn slicing_add_to_queue(
    state: tauri::State<'_, AppState>,
    job_id: String,
    printer_id: String,
    model_name: String,
) -> Result<slicing::Queued, String> {
    slicing_add_to_queue_in(&state, &job_id, &printer_id, &model_name).await
}

pub async fn slicing_add_to_queue_in(state: &AppState, job_id: &str, printer_id: &str, model_name: &str) -> Result<slicing::Queued, String> {
    let a = [job_id, printer_id, model_name].map(str::to_string);
    with_hub(state, move |h| {
        let [job_id, printer_id, model_name] = a.clone();
        async move {
            let job = h.slicer_job(&job_id).await?;
            let path = slicing::gcode_of(&job).ok_or_else(|| HubError::Other(slicing::NO_GCODE.to_string()))?;
            match h.queue_add_named(&path, &printer_id, &slicing::display_name(&model_name)).await {
                Err(e) if hub::is_route_missing(&e) => Err(HubError::Other(slicing::NO_QUEUE.to_string())),
                Err(e) => Err(e),
                Ok(_) => Ok(slicing::Queued { title: slicing::QUEUED_TITLE.to_string(), text: slicing::QUEUED_TEXT.to_string() }),
            }
        }
    })
    .await
}

// ------------------------------------------------------------------------------------- Orca's calibration prints (slice 15a)

/// The fixed words of the Calibrate card and screen. Sends nothing.
#[tauri::command]
fn calibration_words() -> calibration::Words {
    calibration::words()
}

/// Open the Calibrate screen for a printer: its filaments, then the tests the hub offers. READS ONLY.
#[tauri::command]
async fn calibration_open(state: tauri::State<'_, AppState>, printer_id: String, printer_name: String) -> Result<calibration::ScreenView, String> {
    Ok(calibration::open_in(&state, &printer_id, &printer_name).await)
}

/// Ask for the tests again (another filament, or "Try again"). READS ONLY.
#[tauri::command]
async fn calibration_tests(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    printer_name: String,
    filaments: Vec<calibration::FilamentChoice>,
    filament: Option<String>,
) -> Result<calibration::ScreenView, String> {
    Ok(calibration::tests_in(&state, &printer_id, &printer_name, filaments, filament).await)
}

/// What is wrong with the values typed for a test, and why Slice is off. Pure; sends nothing.
#[tauri::command]
fn calibration_check(
    test: calibration::TestView,
    values: calibration::Values,
    filament: Option<String>,
    printer_name: String,
    slicing: bool,
) -> calibration::CheckView {
    calibration::check(&test, &values, filament.as_deref(), &printer_name, slicing)
}

/// SLICE A CALIBRATION TEST. Called from exactly one place, the Slice button's click. It makes a file on the hub's Mac and
/// PRINTS NOTHING.
#[tauri::command]
async fn calibration_start(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    printer_name: String,
    test: calibration::TestView,
    filament: Option<String>,
    values: calibration::Values,
) -> Result<calibration::Started, String> {
    calibration::start_in(&state, &printer_id, &printer_name, &test, filament.as_deref(), &values).await
}

/// Where a calibration slice is. Read-only.
#[tauri::command]
async fn calibration_job(state: tauri::State<'_, AppState>, job_id: String, printer_name: String) -> Result<calibration::CalJob, String> {
    calibration::job_in(&state, &job_id, &printer_name).await
}

/// Lists a finished calibration test in the hub's queue, from the customer's own click. Starts nothing.
#[tauri::command]
async fn calibration_add_to_queue(
    state: tauri::State<'_, AppState>,
    job_id: String,
    printer_id: String,
    printer_name: String,
    test_name: String,
) -> Result<calibration::Queued, String> {
    calibration::add_to_queue_in(&state, &job_id, &printer_id, &printer_name, &test_name).await
}

// ------------------------------------------------------------------------------------- Plate, Ask for a change, the plan card

/// The Plate section for this file: its words, its choices, when the plate picker is shown. Sends nothing.
#[tauri::command]
fn slice_plate_view(model_path: String, plate: Option<slice_plate::PlateInput>) -> slice_plate::PlateView {
    slice_plate::view(&model_path, plate.as_ref())
}

/// Change one plate control (`field` is one of the ids the view names). The value is kept inside the control's range.
/// Sends nothing: changing a control never slices.
#[tauri::command]
fn slice_plate_set(model_path: String, plate: Option<slice_plate::PlateInput>, field: String, value: i64) -> slice_plate::PlateView {
    slice_plate::set(&model_path, plate.as_ref(), &field, value)
}

/// "Put the plate back as in the file". Sends nothing.
#[tauri::command]
fn slice_plate_reset(model_path: String, plate: Option<slice_plate::PlateInput>) -> slice_plate::PlateView {
    slice_plate::reset(&model_path, plate.as_ref())
}

/// A finished slice of EVERY plate says how many the file has; the picker follows it. Sends nothing.
#[tauri::command]
fn slice_plate_learn(
    model_path: String,
    plate: Option<slice_plate::PlateInput>,
    sent_plate: i64,
    plate_count: Option<i64>,
) -> slice_plate::PlateView {
    let learned = slice_plate::learn(&plate.unwrap_or_default(), sent_plate, plate_count);
    slice_plate::view(&model_path, Some(&learned))
}

// ------------------------------------------------------------------------------------- Objects: one object's own settings

/// The row on the slice screen ("Objects", how many changed). Sends nothing. Also where a different file or plate is
/// noticed: the object changes kept for the old one are dropped. `plate` is the Plate section as the screen holds it.
#[tauri::command]
fn slice_objects_row(state: tauri::State<'_, AppState>, model_path: String, plate: Option<slice_plate::PlateInput>) -> slice_objects::ObjectsRow {
    let sent = slice_plate::for_request(&model_path, plate.as_ref()).1;
    slice_objects::row_in(&state, &model_path, sent)
}

/// Open the Objects screen: the hub lists the model's objects (a read, written to nothing), once per file and plate.
#[tauri::command]
async fn slice_objects_open(
    state: tauri::State<'_, AppState>,
    model_path: String,
    plate: Option<slice_plate::PlateInput>,
) -> Result<slice_objects::ObjectsView, String> {
    let sent = slice_plate::for_request(&model_path, plate.as_ref()).1;
    slice_objects::open_in(&state, &model_path, sent).await
}

/// One object, or one height range of it (`range` is its place among the object's ranges). Sends nothing.
#[tauri::command]
fn slice_object_view(state: tauri::State<'_, AppState>, object_id: i64, range: Option<usize>) -> Result<slice_objects::ObjectView, String> {
    slice_objects::view_in(&state, object_id, range)
}

/// The settings editor's list for one object (or range): only the settings the hub says it may carry. Reads the settings list
/// once, then answers from memory; searching sends nothing.
#[tauri::command]
async fn slice_object_settings_view(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    machine: String,
    process: String,
    filament: String,
    object_id: i64,
    range: Option<usize>,
    text: String,
) -> Result<slicer_settings::SettingsView, String> {
    let req = slicer_settings::Req { printer_id, machine, process, filament };
    slice_objects::settings_view_in(&state, &req, object_id, range, &text).await
}

/// Give one object (or height range) a value for a setting. Checked in memory; sends nothing.
#[tauri::command]
async fn slice_object_set(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    machine: String,
    process: String,
    filament: String,
    object_id: i64,
    range: Option<usize>,
    key: String,
    values: Vec<String>,
) -> Result<slice_objects::Changed, String> {
    let req = slicer_settings::Req { printer_id, machine, process, filament };
    slice_objects::set_in(&state, &req, object_id, range, &key, &values).await
}

/// Take one setting off an object (or height range). Sends nothing.
#[tauri::command]
fn slice_object_clear(state: tauri::State<'_, AppState>, object_id: i64, range: Option<usize>, key: String) -> slice_objects::Changed {
    slice_objects::clear_in(&state, object_id, range, &key)
}

/// Add a height range, "from 20 mm to 30 mm". A refusal is the sentence. Sends nothing.
#[tauri::command]
fn slice_object_add_range(state: tauri::State<'_, AppState>, object_id: i64, from: String, to: String) -> slice_objects::Changed {
    slice_objects::add_range_in(&state, object_id, &from, &to)
}

/// Remove a height range. Sends nothing.
#[tauri::command]
fn slice_object_remove_range(state: tauri::State<'_, AppState>, object_id: i64, index: usize) -> slice_objects::Changed {
    slice_objects::remove_range_in(&state, object_id, index)
}

/// "Undo my changes to this object". Sends nothing.
#[tauri::command]
fn slice_object_reset(state: tauri::State<'_, AppState>, object_id: i64) -> slice_objects::Changed {
    slice_objects::reset_in(&state, object_id)
}

// ------------------------------------------------------------------------------------- Paint on the model

/// The pill on the slice screen's Objects row ("Painted"). Sends nothing. Also where a different file or plate is noticed: the
/// painting kept for the old one is dropped.
#[tauri::command]
fn slice_paint_row(state: tauri::State<'_, AppState>, model_path: String, plate: Option<slice_plate::PlateInput>) -> slice_paint::PaintRow {
    let sent = slice_plate::for_request(&model_path, plate.as_ref()).1;
    slice_paint::row_in(&state, &model_path, sent)
}

/// Open the Paint screen: ONE read of the hub (it writes nothing), naming the slice's presets so the colour brush's filaments come
/// back. `place` is where the 3D view put the model, so the paint is drawn where it was painted.
#[tauri::command]
async fn slice_paint_open(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    machine: String,
    process: String,
    filament: String,
    model_path: String,
    plate: Option<slice_plate::PlateInput>,
    place: slice_paint::Place,
) -> Result<slice_paint::PaintView, String> {
    let sent = slice_plate::for_request(&model_path, plate.as_ref()).1;
    let req = slicer_settings::Req { printer_id, machine, process, filament };
    slice_paint::open_in(&state, &req, &model_path, sent, &place).await
}

/// Change the brush: what to paint, the brush, its size, the colour brush's filament. Sends nothing.
#[tauri::command]
fn slice_paint_brush(state: tauri::State<'_, AppState>, change: slice_paint::BrushChange, place: slice_paint::Place) -> slice_paint::PaintView {
    slice_paint::brush_in(&state, &change, &place)
}

/// The brush meets the model: `points` are SCENE points the 3D view found under the pointer. Sends nothing.
#[tauri::command]
fn slice_paint_touch(state: tauri::State<'_, AppState>, phase: slice_paint::Phase, points: Vec<[f64; 3]>, place: slice_paint::Place) -> slice_paint::PaintView {
    slice_paint::touch_in(&state, phase, &points, &place)
}

/// Take the last stroke back. Sends nothing.
#[tauri::command]
fn slice_paint_undo(state: tauri::State<'_, AppState>, place: slice_paint::Place) -> slice_paint::PaintView {
    slice_paint::undo_in(&state, &place)
}

/// Clear the strokes of the kind being painted. Sends nothing.
#[tauri::command]
fn slice_paint_clear(state: tauri::State<'_, AppState>, place: slice_paint::Place) -> slice_paint::PaintView {
    slice_paint::clear_in(&state, &place)
}

/// The words of the Ask row and its box. Sends nothing.
#[tauri::command]
fn slice_ask_words() -> slice_ask::AskWords {
    slice_ask::words()
}

/// ASK FOR A CHANGE. Called from exactly one place, the Ask button's click. The hub's assistant proposes changes, the hub
/// applies the ones that pass its checks and starts ONE slice with them (the screen says so). No key is sent or held here.
#[tauri::command]
async fn slice_ask(
    state: tauri::State<'_, AppState>,
    model_path: String,
    printer_id: String,
    machine: String,
    process: String,
    filament: String,
    edits: Option<slicer_settings::Edits>,
    plate: Option<slice_plate::PlateInput>,
    text: String,
    asked: Option<slice_ask::AskState>,
) -> Result<slice_ask::AskDone, String> {
    let req = slicer_settings::Req { printer_id, machine, process, filament };
    slice_ask::ask_in(&state, &model_path, &req, &edits.unwrap_or_default(), plate.as_ref(), &text, asked.as_ref()).await
}

/// APPLY A HELD CHANGE. Called from exactly one place, the Apply button's click on a change the hub held for his yes.
#[tauri::command]
async fn slice_ask_apply(
    state: tauri::State<'_, AppState>,
    model_path: String,
    printer_id: String,
    machine: String,
    process: String,
    filament: String,
    edits: Option<slicer_settings::Edits>,
    plate: Option<slice_plate::PlateInput>,
    asked: slice_ask::AskState,
    key: String,
) -> Result<slice_ask::AskDone, String> {
    let req = slicer_settings::Req { printer_id, machine, process, filament };
    slice_ask::apply_in(&state, &model_path, &req, &edits.unwrap_or_default(), plate.as_ref(), &asked, &key).await
}

/// "Leave it out": the held change stays on screen as left out. Sends nothing.
#[tauri::command]
fn slice_ask_leave_out(asked: slice_ask::AskState, key: String) -> slice_ask::AskState {
    slice_ask::leave_out(&asked, &key)
}

/// "Undo what the assistant changed": every setting it touched goes back to what it was, and the presets too. Sends nothing.
#[tauri::command]
fn slice_ask_undo(asked: slice_ask::AskState, edits: Option<slicer_settings::Edits>, sliced: bool) -> slice_ask::Undone {
    slice_ask::undo(&asked, &edits.unwrap_or_default(), sliced)
}

/// What a finished slice's changes did. Read-only. A plan the hub does not have comes back as a note in its words.
#[tauri::command]
async fn slice_plan(state: tauri::State<'_, AppState>, job_id: String) -> Result<slice_ask::PlanView, String> {
    slice_ask::plan_in(&state, &job_id).await
}

// ------------------------------------------------------------------------------------- All settings + saved presets

/// "All settings": every Orca setting for the chosen printer and presets, grouped as Orca groups them, with the
/// customer's changes marked. READS the settings list and what the presets hold (once, then from memory); searching and
/// editing send nothing.
#[tauri::command]
async fn slicer_settings_view(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    machine: String,
    process: String,
    filament: String,
    query: Option<slicer_settings::Query>,
    edits: Option<slicer_settings::Edits>,
    refresh: Option<bool>,
) -> Result<slicer_settings::SettingsView, String> {
    let req = slicer_settings::Req { printer_id, machine, process, filament };
    slicer_settings::settings_view_in(&state, &req, &query.unwrap_or_default(), &edits.unwrap_or_default(), refresh.unwrap_or(false)).await
}

/// Check one new value for one setting. Sends nothing: the answer is the new set of changes, or the sentence for why the
/// value was not taken.
#[tauri::command]
async fn slicer_settings_set(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    machine: String,
    process: String,
    filament: String,
    key: String,
    values: Vec<String>,
    edits: Option<slicer_settings::Edits>,
) -> Result<slicer_settings::SetResult, String> {
    let req = slicer_settings::Req { printer_id, machine, process, filament };
    slicer_settings::settings_set_in(&state, &req, &key, &values, &edits.unwrap_or_default()).await
}

/// Put one setting (or, with no key, every setting) back to what the preset says. Sends nothing.
#[tauri::command]
fn slicer_settings_reset(key: Option<String>, edits: Option<slicer_settings::Edits>) -> slicer_settings::Edits {
    slicer_settings::settings_reset(&edits.unwrap_or_default(), key.as_deref())
}

/// START A SLICE WITH THE CUSTOMER'S CHANGES. Called from exactly one place, the Slice button's click, and only when there
/// are changes. Produces a file on the hub's Mac and touches no printer.
#[tauri::command]
async fn slicing_start_changed(
    state: tauri::State<'_, AppState>,
    model_path: String,
    printer_id: String,
    machine: String,
    process: String,
    filament: String,
    edits: slicer_settings::Edits,
    plate: Option<slice_plate::PlateInput>,
    trays: Option<Vec<i64>>,
) -> Result<slicing::Started, String> {
    let req = slicer_settings::Req { printer_id, machine, process, filament };
    slicer_settings::slicing_start_changed_trays_in(&state, &model_path, &req, &edits, plate.as_ref(), trays.as_deref()).await
}

/// The customer's saved presets for one printer. Read-only.
#[tauri::command]
async fn slicer_my_presets(state: tauri::State<'_, AppState>, printer_id: String) -> Result<slicer_settings::SavedView, String> {
    slicer_settings::my_presets_in(&state, &printer_id).await
}

/// Choose a saved preset: what it was made on and its changes, to be put in the screen. Read-only.
#[tauri::command]
async fn slicer_my_preset_use(state: tauri::State<'_, AppState>, printer_id: String, preset_id: String) -> Result<slicer_settings::UseSaved, String> {
    slicer_settings::my_preset_use_in(&state, &printer_id, &preset_id).await
}

/// SAVE the changes as a named preset for this printer (or update the one just chosen). Changes the hub's list of
/// presets and nothing else. Called from the Save button's click and nowhere else.
#[tauri::command]
async fn slicer_my_preset_save(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    machine: String,
    process: String,
    filament: String,
    edits: slicer_settings::Edits,
    name: String,
    replace_id: Option<String>,
) -> Result<slicer_settings::Saved, String> {
    let req = slicer_settings::Req { printer_id, machine, process, filament };
    slicer_settings::my_preset_save_in(&state, &req, &edits, &name, replace_id.as_deref()).await
}

/// RENAME a saved preset. Changes the hub's list of presets and nothing else. Answers with the hub's list as it is now.
#[tauri::command]
async fn slicer_my_preset_rename(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    preset_id: String,
    name: String,
) -> Result<slicer_settings::SavedChanged, String> {
    slicer_settings::my_preset_rename_in(&state, &printer_id, &preset_id, &name).await
}

/// DELETE a saved preset, after the customer said yes to its question (`confirmed`). Answers with the hub's list as it is now.
#[tauri::command]
async fn slicer_my_preset_delete(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    preset_id: String,
    name: String,
    confirmed: bool,
) -> Result<slicer_settings::SavedChanged, String> {
    slicer_settings::my_preset_delete_in(&state, &printer_id, &preset_id, &name, confirmed).await
}

// ------------------------------------------------------------------------------------- OrcaSlicer's version and the 2.5 preview

/// Which OrcaSlicer is installed against the settings list, and whether the 2.5 preview is on (`slicer_orca.rs`). A READ. An
/// older hub (no route) shows nothing; any other failure shows nothing too, because the hub itself still refuses a mismatched
/// slice in words when Slice is pressed.
///
/// With a printer chosen the hub is asked for THAT printer (`?printer=<id>`), so the H3C gets Bambu Studio's `can_mix` and its
/// reason; a hub that does not know the printer (`404`) is asked again without it.
#[tauri::command]
async fn slicer_orca_status(state: tauri::State<'_, AppState>, printer_id: Option<String>) -> Result<slicer_orca::OrcaStatus, String> {
    Ok(slicer_orca_status_for_in(&state, printer_id.as_deref()).await)
}

pub async fn slicer_orca_status_in(state: &AppState) -> slicer_orca::OrcaStatus {
    slicer_orca_status_for_in(state, None).await
}

pub async fn slicer_orca_status_for_in(state: &AppState, printer_id: Option<&str>) -> slicer_orca::OrcaStatus {
    let pid = printer_id.map(str::trim).filter(|p| !p.is_empty()).map(str::to_string);
    let got = with_hub_keep(state, move |h| {
        let pid = pid.clone();
        async move {
            match pid {
                Some(p) => match h.slicer_version_for(&p).await {
                    Err(HubError::Refused { status: 404, .. }) => h.slicer_version().await,
                    other => other,
                },
                None => h.slicer_version().await,
            }
        }
    })
    .await;
    match got {
        Ok(v) => slicer_orca::status(&v),
        Err(_) => slicer_orca::OrcaStatus::nothing(),
    }
}

/// The OrcaSlicer 2.5 preview's settings list, searched and filtered. Read from the hub ONCE and kept, so typing in the search
/// box sends nothing. A READ.
#[tauri::command]
async fn slicer_preview_list(state: tauri::State<'_, AppState>, query: String, filter: slicer_orca::Filter) -> Result<slicer_orca::PreviewList, String> {
    slicer_preview_list_in(&state, &query, filter).await
}

pub async fn slicer_preview_list_in(state: &AppState, query: &str, filter: slicer_orca::Filter) -> Result<slicer_orca::PreviewList, String> {
    let kept = state.preview_schema.lock().unwrap().clone();
    let schema = match kept {
        Some(v) => v,
        None => {
            let v = with_hub(state, |h| async move { h.slicer_schema_preview().await }).await?;
            *state.preview_schema.lock().unwrap() = Some(v.clone());
            v
        }
    };
    slicer_orca::preview_list(&schema, query, filter)
}

/// COMPARE WITH 2.5: the same slice twice, once with each OrcaSlicer. TWO SLICES on the hub's Mac, nothing sent to a printer.
/// Called from the "Compare with 2.5" click only.
#[tauri::command]
async fn slicer_compare_start(
    state: tauri::State<'_, AppState>,
    model_path: String,
    printer_id: String,
    machine: String,
    process: String,
    filament: String,
    plate: Option<slice_plate::PlateInput>,
) -> Result<slicer_orca::CompareStarted, String> {
    slicer_compare_start_in(&state, &model_path, &printer_id, &machine, &process, &filament, plate.as_ref()).await
}

pub async fn slicer_compare_start_in(
    state: &AppState,
    model_path: &str,
    printer_id: &str,
    machine: &str,
    process: &str,
    filament: &str,
    plate: Option<&slice_plate::PlateInput>,
) -> Result<slicer_orca::CompareStarted, String> {
    let a = [model_path, printer_id, machine, process, filament].map(str::to_string);
    let (plate_obj, _) = slice_plate::for_request(model_path, plate);
    let started = with_hub(state, move |h| {
        let [model_path, printer_id, machine, process, filament] = a.clone();
        let plate_obj = plate_obj.clone();
        async move {
            let presets = h.slicer_presets(&printer_id).await?;
            let vendor = slicing::slice_choice(&presets, &machine, &process, &filament).map_err(HubError::Other)?;
            let body = slice_plate::attach(hub::slice_body(&model_path, &printer_id, vendor.as_deref(), &machine, &process, &filament), plate_obj);
            h.slicer_compare_start(body).await
        }
    })
    .await?;
    let id = started.get("compare_id").and_then(serde_json::Value::as_str).filter(|s| !s.is_empty()).ok_or("The hub started the comparison but did not say which it is.")?;
    Ok(slicer_orca::CompareStarted { compare_id: id.to_string(), view: slicer_orca::compare_view(&started) })
}

/// Where a comparison is. A READ.
#[tauri::command]
async fn slicer_compare_view(state: tauri::State<'_, AppState>, compare_id: String) -> Result<slicer_orca::CompareView, String> {
    let id = compare_id.clone();
    let v = with_hub(&state, move |h| {
        let id = id.clone();
        async move { h.slicer_compare(&id).await }
    })
    .await?;
    Ok(slicer_orca::compare_view(&v))
}

// ------------------------------------------------------------------------------------- Colour mixing

/// The mixing card for this file on this printer: what is loaded (one READ of the printer's filament, or of its trays on a
/// printer that slices per tray, the H3C) and the mix held so far. Sends nothing else; a different file or printer clears the mix.
#[tauri::command]
async fn slice_mix_open(state: tauri::State<'_, AppState>, model_path: String, printer_id: String, tray_mapped: Option<bool>) -> Result<slice_mix::MixView, String> {
    slice_mix_open_by_in(&state, &model_path, &printer_id, tray_mapped.unwrap_or(false)).await
}

pub async fn slice_mix_open_in(state: &AppState, model_path: &str, printer_id: &str) -> Result<slice_mix::MixView, String> {
    slice_mix_open_by_in(state, model_path, printer_id, false).await
}

/// `by_tray`: the printer slices per tray (`slicing::tray_mapped`, the window's `setup.trayMapped`). Its trays are read instead
/// of its filament, because a mixed slice there names trays (`slice_mix::loaded_of_trays`).
pub async fn slice_mix_open_by_in(state: &AppState, model_path: &str, printer_id: &str, by_tray: bool) -> Result<slice_mix::MixView, String> {
    let id = printer_id.to_string();
    let loaded = if by_tray {
        let v = with_hub(state, move |h| {
            let id = id.clone();
            async move { h.printer_trays(&id).await }
        })
        .await?;
        Some(slice_mix::loaded_of_trays(&v))
    } else {
        let v = with_hub(state, move |h| {
            let id = id.clone();
            async move { h.printer_filament(&id).await }
        })
        .await?;
        v.as_ref().map(slice_mix::loaded_of)
    };
    let mut held = state.slice_mix.lock().unwrap();
    held.sync(model_path, printer_id);
    held.set_by_tray(by_tray);
    held.set_loaded(loaded);
    Ok(held.view())
}

/// One change to the mix: held here, sends nothing.
#[tauri::command]
fn slice_mix_change(state: tauri::State<'_, AppState>, change: slice_mix::Change) -> Result<slice_mix::MixView, String> {
    let mut held = state.slice_mix.lock().unwrap();
    held.change(&change);
    Ok(held.view())
}

/// The mix's predicted colour and the extra tool changes and time it adds, BEFORE slicing. Two READS (arithmetic on the hub: no
/// OrcaSlicer, no printer). A refusal is shown as the hub's sentence and stops nothing.
#[tauri::command]
async fn slice_mix_check(state: tauri::State<'_, AppState>, model_path: String, printer_id: String, machine: String) -> Result<slice_mix::MixCheck, String> {
    slice_mix_check_in(&state, &model_path, &printer_id, &machine).await
}

pub async fn slice_mix_check_in(state: &AppState, model_path: &str, printer_id: &str, machine: &str) -> Result<slice_mix::MixCheck, String> {
    let (suggest_body, request, fine) = {
        let h = state.slice_mix.lock().unwrap();
        let fine = h.view().fine_layers;
        (h.preview_body(), h.request(), fine)
    };
    let (mix, n) = match request {
        Ok(Some(m)) => (m.mix, m.filaments),
        Ok(None) => return Ok(slice_mix::check_view(None, None, false, None)),
        Err(why) => return Ok(slice_mix::check_view(None, None, fine, Some(why))),
    };
    let estimate_body = slice_mix::estimate_body(&mix, n, model_path, machine, printer_id);
    let got = with_hub(state, move |h| {
        let (s, e) = (suggest_body.clone(), estimate_body.clone());
        async move {
            let suggest = match s {
                Some(b) => Some(h.slicer_mix_suggest(b).await),
                None => None,
            };
            let estimate = h.slicer_mix_estimate(e).await;
            Ok((suggest, estimate))
        }
    })
    .await?;
    let (suggest, estimate) = got;
    let mut problem = None;
    let suggest = match suggest {
        Some(Ok(v)) => Some(v),
        Some(Err(e)) => {
            problem = Some(e.to_string());
            None
        }
        None => None,
    };
    let estimate = match estimate {
        Ok(v) => Some(v),
        Err(e) => {
            problem.get_or_insert(e.to_string());
            None
        }
    };
    Ok(slice_mix::check_view(suggest.as_ref(), estimate.as_ref(), fine, problem))
}

/// "Match a colour": the mixes of the loaded filaments nearest a colour, nearest first. A READ (arithmetic on the hub).
#[tauri::command]
async fn slice_mix_match(state: tauri::State<'_, AppState>, target: String) -> Result<slice_mix::MatchView, String> {
    let target = slice_mix::target_colour(&target)?;
    let body = {
        let h = state.slice_mix.lock().unwrap();
        if h.filaments_wire().len() < 2 {
            return Err(slice_mix::NOT_ENOUGH.to_string());
        }
        // Carries the printer: on the H3C the hub answers from Bambu's own measured colour recipes.
        h.match_body(&target)
    };
    let v = with_hub(&state, move |h| {
        let b = body.clone();
        async move { h.slicer_mix_suggest(b).await }
    })
    .await?;
    let held = state.slice_mix.lock().unwrap();
    Ok(slice_mix::match_view(&target, &v, &held))
}

/// The objects in the file, so a mix can go on chosen objects only. One READ (the hub opens the file; a big project is slow).
#[tauri::command]
async fn slice_mix_objects(state: tauri::State<'_, AppState>, model_path: String, plate: Option<slice_plate::PlateInput>) -> Result<slice_mix::MixView, String> {
    let (_, sent_plate) = slice_plate::for_request(&model_path, plate.as_ref());
    let path = model_path.clone();
    let got = with_hub_keep(&state, move |h| {
        let p = path.clone();
        async move { h.patient(slice_mix::OBJECTS_WAIT).slicer_objects(&p, Some(sent_plate)).await }
    })
    .await;
    let objects = got.map_err(|e| e.to_string()).map(|v| {
        v.get("objects")
            .and_then(serde_json::Value::as_array)
            .map(|a| {
                a.iter()
                    .filter_map(|o| {
                        let id = o.get("id").filter(|i| !i.is_null())?.clone();
                        let name = o.get("name").and_then(serde_json::Value::as_str).filter(|n| !n.is_empty()).map(str::to_string).unwrap_or_else(|| format!("Object {id}"));
                        Some(slice_mix::ObjectChoice { id, name })
                    })
                    .collect()
            })
            .unwrap_or_default()
    });
    let mut held = state.slice_mix.lock().unwrap();
    held.set_objects(objects);
    Ok(held.view())
}

// ------------------------------------------------------------------------------------- Spoolman

/// The printer's Spoolman spools, for its filament card. None (nothing drawn) when it has no Spoolman or the hub cannot say. A READ.
#[tauri::command]
async fn spoolman_spools(state: tauri::State<'_, AppState>, printer_id: String) -> Result<Option<spool_preset::SpoolList>, String> {
    Ok(spoolman_spools_in(&state, &printer_id).await)
}

pub async fn spoolman_spools_in(state: &AppState, printer_id: &str) -> Option<spool_preset::SpoolList> {
    let id = printer_id.to_string();
    let v = with_hub_keep(state, move |h| {
        let id = id.clone();
        async move { h.spoolman_spools(&id).await }
    })
    .await
    .ok()?;
    spool_preset::list(&v)
}

/// MAKE A PRESET from one spool: ONE write, to the hub's My presets. Nothing goes to Spoolman or the printer. Called from the
/// spool's own button only.
#[tauri::command]
async fn spool_make_preset(state: tauri::State<'_, AppState>, printer_id: String, printer_name: String, spool_id: i64) -> Result<spool_preset::Made, String> {
    spool_make_preset_in(&state, &printer_id, &printer_name, spool_id).await
}

pub async fn spool_make_preset_in(state: &AppState, printer_id: &str, printer_name: &str, spool_id: i64) -> Result<spool_preset::Made, String> {
    let id = printer_id.to_string();
    let v = with_hub(state, move |h| {
        let id = id.clone();
        async move { h.my_preset_from_spool(&id, spool_id).await }
    })
    .await?;
    Ok(spool_preset::made(&v, printer_name))
}

// ------------------------------------------------------------------------------------- Find a filament profile

/// Whether this hub has the filament profile finder: one small search. Only a MISSING route (an older hub) hides it. A READ.
#[tauri::command]
async fn filament_profiles_available(state: tauri::State<'_, AppState>, printer_id: Option<String>) -> Result<bool, String> {
    Ok(filament_profiles_available_in(&state, printer_id.as_deref()).await)
}

pub async fn filament_profiles_available_in(state: &AppState, printer_id: Option<&str>) -> bool {
    let p = printer_id.map(str::to_string);
    match with_hub_keep(state, move |h| {
        let p = p.clone();
        async move { h.filament_profiles_search("pla", p.as_deref(), 1).await }
    })
    .await
    {
        Ok(_) => true,
        Err(e) => !hub::is_route_missing(&e) && !matches!(e, HubError::NotPaired | HubError::NotRunning),
    }
}

/// Search OrcaSlicer's bundled filament profiles. A READ, run from the search button or Enter only.
#[tauri::command]
async fn filament_profiles_search(state: tauri::State<'_, AppState>, query: String, printer_id: Option<String>) -> Result<profile_finder::FinderView, String> {
    filament_profiles_search_in(&state, &query, printer_id.as_deref()).await
}

pub async fn filament_profiles_search_in(state: &AppState, query: &str, printer_id: Option<&str>) -> Result<profile_finder::FinderView, String> {
    let q = query.trim().to_string();
    if q.is_empty() {
        return Err("Type a brand, a material or a name to search for.".to_string());
    }
    let p = printer_id.map(str::to_string);
    let v = with_hub(state, move |h| {
        let (q, p) = (q.clone(), p.clone());
        async move { h.filament_profiles_search(&q, p.as_deref(), profile_finder::LIMIT).await }
    })
    .await?;
    Ok(profile_finder::search_view(&v))
}

/// IMPORT one found profile as a preset in My presets: ONE write, to the hub's presets file. From the row's own button only.
#[tauri::command]
async fn filament_profile_import(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    printer_name: String,
    profile: String,
    vendor: Option<String>,
) -> Result<profile_finder::Imported, String> {
    filament_profile_import_in(&state, &printer_id, &printer_name, &profile, vendor.as_deref()).await
}

pub async fn filament_profile_import_in(state: &AppState, printer_id: &str, printer_name: &str, profile: &str, vendor: Option<&str>) -> Result<profile_finder::Imported, String> {
    let (p, pr, vd) = (printer_id.to_string(), profile.to_string(), vendor.map(str::to_string));
    let v = with_hub(state, move |h| {
        let (p, pr, vd) = (p.clone(), pr.clone(), vd.clone());
        async move { h.my_preset_from_profile(&p, &pr, vd.as_deref()).await }
    })
    .await?;
    Ok(profile_finder::imported(&v, printer_name))
}

// ------------------------------------------------------------------------------------- A logo from a picture

/// "Logo from a picture": a new design, the picture kept with it, its step replaced by the logo, then opened in the workbench.
/// Three writes to the hub's designs, from the one Make the logo click. Nothing is sliced or printed.
#[tauri::command]
async fn cad_make_logo(
    state: tauri::State<'_, AppState>,
    name: String,
    bytes: Vec<u8>,
    width: f64,
    printer_id: Option<String>,
) -> Result<cad::WorkbenchView, String> {
    cad::flow::logo_in(&state, &name, bytes, width, printer_id.as_deref()).await
}

/// The open design's logo colours and the head each prints from, matched to `printer_id`'s reels when one is chosen. None for a
/// design that is not a logo. A READ.
#[tauri::command]
async fn cad_logo_colours(
    state: tauri::State<'_, AppState>,
    printer_id: Option<String>,
    printer_name: Option<String>,
) -> Result<Option<cad::flow::LogoColours>, String> {
    cad::flow::logo_colours_in(&state, printer_id.as_deref(), printer_name.as_deref()).await
}

// ------------------------------------------------------------------------------------- Model work

/// The Library's models, for the Models screen to choose from. Read-only and cheap: it lists an index.
#[tauri::command]
async fn modelwork_library(state: tauri::State<'_, AppState>) -> Result<modelwork::LibraryView, String> {
    modelwork_library_in(&state).await
}

pub async fn modelwork_library_in(state: &AppState) -> Result<modelwork::LibraryView, String> {
    let raw = with_hub(state, |h| async move { h.library().await }).await?;
    modelwork::library_view(&raw)
}

/// What is inside one Library model. Reads and writes nothing, but the hub does the reading in a sandbox under a lock
/// (CPU-heavy, up to 120 s), so this is called from a click on a model and never on load, on a timer or on a retry.
#[tauri::command]
async fn modelwork_inspect(state: tauri::State<'_, AppState>, model_id: String, model_name: String) -> Result<modelwork::InspectView, String> {
    modelwork_inspect_in(&state, &model_id, &model_name).await
}

pub async fn modelwork_inspect_in(state: &AppState, model_id: &str, model_name: &str) -> Result<modelwork::InspectView, String> {
    let (id, wait) = (model_id.to_string(), state.model_wait);
    let raw = with_hub(state, move |h| {
        let id = id.clone();
        async move { h.patient(wait).model_inspect(&id).await }
    })
    .await?;
    modelwork::inspect_view(&raw, model_name)
}

/// Make the changes and save the result as a NEW Library model. CPU-heavy, writes one file into the hub's Library and
/// addresses no printer. What was typed is checked here first, so a typo never costs a sandbox run. Called from the
/// "Make the change" button and nowhere else.
#[tauri::command]
async fn modelwork_edit(
    state: tauri::State<'_, AppState>,
    model_id: String,
    model_name: String,
    name: String,
    steps: Vec<modelwork::DraftStep>,
) -> Result<modelwork::EditDone, String> {
    modelwork_edit_in(&state, &model_id, &model_name, &name, &steps).await
}

pub async fn modelwork_edit_in(
    state: &AppState,
    model_id: &str,
    model_name: &str,
    name: &str,
    steps: &[modelwork::DraftStep],
) -> Result<modelwork::EditDone, String> {
    let body = modelwork::edit_body(model_id, name, modelwork::build_steps(steps)?);
    let wait = state.model_wait;
    let raw = with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(wait).model_edit(body).await }
    })
    .await
    .map_err(modelwork::edit_failed)?;
    modelwork::edit_done(&raw, model_name)
}

// ------------------------------------------------------------------------------------- Fix loose pieces

/// Whether the chosen Library model is built from loose pieces. Reads and writes nothing; the hub reads the whole model, so
/// this is called from a click on "Check for loose pieces" and never on load, on a timer or on a retry.
#[tauri::command]
async fn fuse_inspect(state: tauri::State<'_, AppState>, path: String) -> Result<fuse::FuseInspectView, String> {
    fuse_inspect_in(&state, &path).await
}

pub async fn fuse_inspect_in(state: &AppState, path: &str) -> Result<fuse::FuseInspectView, String> {
    let body = fuse::inspect_body(path)?;
    let wait = state.model_wait;
    let raw = with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(wait).fuse_inspect(body).await }
    })
    .await
    .map_err(fuse::inspect_failed)?;
    fuse::inspect_view(&raw, path)
}

/// Fuse the loose pieces of a 3MF into a NEW file on the hub's computer. Called from the "Fuse them" button and nowhere
/// else. An STL never reaches the hub: `fuse::apply_body` refuses it first.
#[tauri::command]
async fn fuse_apply(state: tauri::State<'_, AppState>, path: String) -> Result<fuse::FuseApplyView, String> {
    fuse_apply_in(&state, &path).await
}

pub async fn fuse_apply_in(state: &AppState, path: &str) -> Result<fuse::FuseApplyView, String> {
    let body = fuse::apply_body(path)?;
    let wait = state.model_wait;
    let raw = with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(wait).fuse_apply(body).await }
    })
    .await
    .map_err(fuse::apply_failed)?;
    fuse::apply_view(&raw)
}

// ------------------------------------------------------------------------------------- Cut into or add onto

/// The words the "Cut into or add onto" form shows, so the webview writes none of them. Makes no hub call.
#[tauri::command]
fn meshcombine_words() -> meshcombine::MeshWords {
    meshcombine::words()
}

/// Cut into, or add onto, a Library model and save the result as a NEW Library model. CPU-heavy, writes one file into the
/// hub's Library and addresses no printer. What was typed is checked here first, so a typo sends nothing. Called from the
/// "Make it" button and nowhere else.
#[tauri::command]
async fn meshcombine_make(
    state: tauri::State<'_, AppState>,
    model_id: String,
    model_name: String,
    name: String,
    draft: meshcombine::MeshDraft,
) -> Result<meshcombine::MeshDone, String> {
    meshcombine_make_in(&state, &model_id, &model_name, &name, &draft).await
}

pub async fn meshcombine_make_in(
    state: &AppState,
    model_id: &str,
    model_name: &str,
    name: &str,
    draft: &meshcombine::MeshDraft,
) -> Result<meshcombine::MeshDone, String> {
    let body = meshcombine::request_body(model_id, draft, name)?;
    let wait = state.model_wait;
    let raw = with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(wait).mesh_combine(body).await }
    })
    .await
    .map_err(meshcombine::failed)?;
    meshcombine::done(&raw, model_name)
}

// ------------------------------------------------------------------------------------- Measure, and make a STEP file printable

/// The words the measure panel and the STEP rows show, so the webview writes none of them. Makes no hub call.
#[tauri::command]
fn modelpick_words() -> modelpick::PickWords {
    modelpick::words()
}

/// The distance between two points the customer clicked on the model. `scene_a` and `scene_b` are what the 3D view found (scene
/// space, Y up); `holder` and `turn` are the placement it was drawn with. Rust turns them into plate millimetres (the hub's
/// frame), asks the hub, and says the answer. A READ: nothing is saved and no printer is addressed.
#[tauri::command]
async fn modelwork_measure(
    state: tauri::State<'_, AppState>,
    model_id: String,
    scene_a: Vec<f64>,
    scene_b: Vec<f64>,
    holder: Vec<f64>,
    turn: f64,
    snap: bool,
) -> Result<modelpick::MeasureView, String> {
    modelwork_measure_in(&state, &model_id, &scene_a, &scene_b, &holder, turn, snap).await
}

pub async fn modelwork_measure_in(
    state: &AppState,
    model_id: &str,
    scene_a: &[f64],
    scene_b: &[f64],
    holder: &[f64],
    turn: f64,
    snap: bool,
) -> Result<modelpick::MeasureView, String> {
    let (a, b) = (modelpick::point(scene_a, "first")?, modelpick::point(scene_b, "second")?);
    let holder = modelpick::point(holder, "placement")?;
    if !turn.is_finite() {
        return Err("The model's placement was not a number, so nothing was measured.".to_string());
    }
    let to_plate = |p: [f64; 3]| modelpick::rounded(modelpick::scene_to_plate(p, holder, turn));
    let body = modelpick::measure_body(model_id, to_plate(a), to_plate(b), snap);
    let wait = state.model_wait;
    let raw = with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(wait).model_measure(body).await }
    })
    .await
    .map_err(modelpick::measure_failed)?;
    modelpick::measure_view(&raw)
}

/// Turn a STEP file in the Library into a printable STL, saved as a NEW Library model beside it. CPU-heavy, writes one file into
/// the hub's Library, never the STEP file, and addresses no printer. Called from the "Make printable" button and nowhere else.
#[tauri::command]
async fn modelwork_from_step(state: tauri::State<'_, AppState>, model_id: String, model_name: String) -> Result<meshcombine::MeshDone, String> {
    modelwork_from_step_in(&state, &model_id, &model_name).await
}

pub async fn modelwork_from_step_in(state: &AppState, model_id: &str, model_name: &str) -> Result<meshcombine::MeshDone, String> {
    let body = modelpick::from_step_body(model_id, "");
    let wait = state.model_wait;
    let raw = with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(wait).model_from_step(body).await }
    })
    .await
    .map_err(modelpick::step_failed)?;
    meshcombine::done(&raw, model_name)
}

// ------------------------------------------------------------------------------------- Start from a basic shape

/// The words every shape screen shows that do not depend on a shape. No hub call.
#[tauri::command]
fn shapes_words() -> shapes::Words {
    shapes::words()
}

/// Open the shape library: ask the hub for it (`GET /v1/cad/shapes`), keep it, and say what the picker shows. `have_version` and
/// `have` are the pictures the window already holds, so a second opening does not fetch them again. Reads only.
#[tauri::command]
async fn shapes_load(state: tauri::State<'_, AppState>, have_version: Option<String>, have: Vec<String>) -> Result<shapes::LoadView, String> {
    Ok(shapes_load_in(&state, have_version.as_deref(), &have).await)
}

pub async fn shapes_load_in(state: &AppState, have_version: Option<&str>, have: &[String]) -> shapes::LoadView {
    // THE HUB IS NOT ASKED when this computer already has the library, in memory or on disk: the picker opens at once and the
    // window then asks `shapes_refresh` in the background (a tap is answered in under 100 ms, whatever the hub is doing).
    // WHICH HUB this opening is for is fixed BEFORE the hub is asked: a re-pair while the answer is on its way must not let the old
    // hub's library be written under the new hub's id.
    let scope = state.hub_scope();
    let held = state.shapes.lock().unwrap().catalogue.clone().or_else(|| shapes::read_copy(state.shapes_dir.as_deref(), &scope));
    if let Some(c) = held {
        let view = shapes::load_view_from(&c, true);
        state.shapes.lock().unwrap().adopt(c, have_version, have);
        return view;
    }
    let r = with_hub_keep(state, |h| async move { h.cad_shapes().await }).await;
    if state.hub_scope() != scope {
        return shapes::LoadView::Failed { title: shapes::CANT_LOAD_TITLE, message: shapes::CONNECTION_CHANGED.to_string() };
    }
    match r {
        Ok(raw) => match shapes::parse_catalogue(&raw) {
            Ok(c) => {
                shapes::write_copy(state.shapes_dir.as_deref(), &raw, &scope);
                let view = shapes::load_view(&c);
                state.shapes.lock().unwrap().adopt(c, have_version, have);
                view
            }
            Err(message) => shapes::LoadView::Failed { title: shapes::CANT_LOAD_TITLE, message },
        },
        // No copy and no library from the hub: the only failure.
        Err(e) => {
            if hub::is_route_missing(&e) {
                shapes::LoadView::OutOfDate { title: shapes::OUT_OF_DATE_TITLE, message: shapes::OUT_OF_DATE }
            } else {
                shapes::LoadView::Failed { title: shapes::CANT_LOAD_TITLE, message: e.to_string() }
            }
        }
    }
}

/// Ask the hub whether its library differs from the one on screen (`GET /v1/cad/shapes`), in the background after the picker has
/// opened from the copy. A different one replaces both the copy on disk and the one in memory; an unreachable hub, an old hub or
/// an unreadable answer leaves the copy as it is (the phone: "the copy on the phone is good enough to work from"). Reads only.
#[tauri::command]
async fn shapes_refresh(state: tauri::State<'_, AppState>, have_version: Option<String>, have: Vec<String>) -> Result<shapes::RefreshView, String> {
    Ok(shapes_refresh_in(&state, have_version.as_deref(), &have).await)
}

pub async fn shapes_refresh_in(state: &AppState, have_version: Option<&str>, have: &[String]) -> shapes::RefreshView {
    let kept = shapes::RefreshView { changed: false, load: None };
    let scope = state.hub_scope(); // fixed before the hub is asked; see `shapes_load_in`
    let Ok(raw) = with_hub_keep(state, |h| async move { h.cad_shapes().await }).await else { return kept };
    if state.hub_scope() != scope {
        return kept; // re-paired while the answer was on its way: it is the OLD hub's library, and belongs nowhere now
    }
    let Ok(fresh) = shapes::parse_catalogue(&raw) else { return kept };
    let on_screen = state.shapes.lock().unwrap().catalogue.clone();
    if on_screen.as_ref() == Some(&fresh) {
        if shapes::read_copy(state.shapes_dir.as_deref(), &scope).as_ref() != Some(&fresh) {
            shapes::write_copy(state.shapes_dir.as_deref(), &raw, &scope);
        }
        return kept;
    }
    shapes::write_copy(state.shapes_dir.as_deref(), &raw, &scope);
    let view = shapes::load_view(&fresh);
    state.shapes.lock().unwrap().adopt(fresh, have_version, have);
    shapes::RefreshView { changed: true, load: Some(view) }
}

/// The next page of shape pictures (`GET /v1/cad/shapes/thumbnails`), for the shapes the window has none of. The answer says
/// whether to ask again and when. A dropped connection stops quietly: the tiles keep their placeholders. Reads only.
#[tauri::command]
async fn shapes_pictures(state: tauri::State<'_, AppState>) -> Result<shapes::PicturesView, String> {
    Ok(shapes_pictures_in(&state).await)
}

pub async fn shapes_pictures_in(state: &AppState) -> shapes::PicturesView {
    let stop = |pending_text| shapes::PicturesView { pictures: vec![], failed: vec![], pending_text, next: shapes::Next::Stop };
    let ids = state.shapes.lock().unwrap().next_ids();
    if ids.is_empty() {
        return stop(None);
    }
    let page = with_hub_keep(state, move |h| {
        let ids = ids.clone();
        async move { h.cad_shape_thumbnails(&ids).await }
    })
    .await;
    let mut session = state.shapes.lock().unwrap();
    match page {
        Ok(raw) => session.absorb(&raw),
        Err(_) => {
            let n = session.missing().len();
            stop(shapes::pending_text(n))
        }
    }
}

fn with_shape<T>(state: &AppState, shape_id: &str, f: impl FnOnce(&shapes::Shape) -> T) -> Result<T, String> {
    let session = state.shapes.lock().unwrap();
    let Some(c) = session.catalogue.as_ref() else { return Err(shapes::NOT_LOADED.to_string()) };
    let Some(shape) = c.shape(shape_id) else { return Err(shapes::NO_SUCH_SHAPE.to_string()) };
    Ok(f(shape))
}

/// What the picker shows for what is typed and which category is chosen. No hub call.
#[tauri::command]
fn shapes_browse(state: tauri::State<'_, AppState>, query: String, category: Option<String>) -> Result<shapes::Browse, String> {
    shapes_browse_in(&state, &query, category.as_deref())
}

pub fn shapes_browse_in(state: &AppState, query: &str, category: Option<&str>) -> Result<shapes::Browse, String> {
    let recent = shapes::recent_ids(state.shapes_dir.as_deref());
    let session = state.shapes.lock().unwrap();
    let Some(c) = session.catalogue.as_ref() else { return Err(shapes::NOT_LOADED.to_string()) };
    Ok(shapes::browse(c, query, category, &recent))
}

/// The settings screen for one shape, at its defaults. No hub call.
#[tauri::command]
fn shapes_open(state: tauri::State<'_, AppState>, shape_id: String) -> Result<shapes::EditorView, String> {
    shapes_open_in(&state, &shape_id)
}

pub fn shapes_open_in(state: &AppState, shape_id: &str) -> Result<shapes::EditorView, String> {
    with_shape(state, shape_id, |s| shapes::editor_view(s, &shapes::defaults(s), None))
}

/// One change to the settings (or none, to redraw): the new settings screen. Rust moves each number inside its range and onto its
/// step, hides what does not apply, and says why a typed number was changed. No hub call.
#[tauri::command]
fn shapes_edit(state: tauri::State<'_, AppState>, shape_id: String, values: shapes::Values, edit: shapes::Edit) -> Result<shapes::EditorView, String> {
    shapes_edit_in(&state, &shape_id, &values, &edit)
}

pub fn shapes_edit_in(state: &AppState, shape_id: &str, values: &shapes::Values, edit: &shapes::Edit) -> Result<shapes::EditorView, String> {
    with_shape(state, shape_id, |s| {
        let (v, note) = shapes::apply(s, values, edit);
        shapes::editor_view(s, &v, note)
    })
}

/// The live 3D preview for these settings: a read. The hub builds a light mesh and keeps nothing; a setting it has seen lately is
/// answered from memory with no request at all. `previous_radius` is the size the camera was last framed for.
#[tauri::command]
async fn shapes_preview(
    state: tauri::State<'_, AppState>,
    shape_id: String,
    values: shapes::Values,
    previous_radius: Option<f32>,
) -> Result<shapes::PreviewView, String> {
    shapes_preview_in(&state, &shape_id, &values, previous_radius).await
}

pub async fn shapes_preview_in(state: &AppState, shape_id: &str, values: &shapes::Values, previous_radius: Option<f32>) -> Result<shapes::PreviewView, String> {
    let body = with_shape(state, shape_id, |s| shapes::preview_body(s, values))?;
    let key = shapes::preview_key(&body);
    let held = state.shapes.lock().unwrap().remembered(&key).cloned();
    let view = |model: shapes::Ready, remembered: bool| {
        let reframe = shapes::needs_reframe(previous_radius, model.frame.camera.scene_radius);
        shapes::PreviewView::Ready { key: key.clone(), model, reframe, remembered }
    };
    if let Some(model) = held {
        return Ok(view(model, true));
    }
    let answer = with_hub_keep(state, move |h| {
        let body = body.clone();
        async move { h.patient(shapes::PREVIEW_WAIT).cad_preview(&body).await }
    })
    .await;
    Ok(match shapes::preview_from(answer) {
        Ok(mesh) => {
            let model = shapes::ready_from(&mesh);
            state.shapes.lock().unwrap().remember(&key, model.clone());
            view(model, false)
        }
        Err(v) => v,
    })
}

/// One thing done on the sketch pad (a point added, moved, removed, a number typed) and what the drawing looks like now. Every
/// decision is Rust's; the window reports positions in millimetres. No hub call.
#[tauri::command]
fn shapes_sketch(
    state: tauri::State<'_, AppState>,
    shape_id: String,
    param: String,
    points: Vec<shapes::sketch::Pt>,
    snap: f64,
    action: shapes::sketch::Action,
) -> Result<shapes::sketch::SketchView, String> {
    shapes_sketch_in(&state, &shape_id, &param, points, snap, &action)
}

pub fn shapes_sketch_in(
    state: &AppState,
    shape_id: &str,
    param: &str,
    points: Vec<shapes::sketch::Pt>,
    snap: f64,
    action: &shapes::sketch::Action,
) -> Result<shapes::sketch::SketchView, String> {
    with_shape(state, shape_id, |s| {
        s.param(param).filter(|p| p.kind == shapes::Kind::Points).map(|p| shapes::sketch::run(p, points, snap, action))
    })?
    .ok_or_else(|| "That shape has no drawing.".to_string())
}

/// Whether Build it is lit, and why not. No hub call.
#[tauri::command]
fn shapes_build_bar(
    state: tauri::State<'_, AppState>,
    shape_id: String,
    values: shapes::Values,
    name: String,
    refusal: Option<String>,
    building: bool,
) -> Result<shapes::BuildBar, String> {
    shapes_build_bar_in(&state, &shape_id, &values, &name, refusal.as_deref(), building)
}

pub fn shapes_build_bar_in(state: &AppState, shape_id: &str, values: &shapes::Values, name: &str, refusal: Option<&str>, building: bool) -> Result<shapes::BuildBar, String> {
    with_shape(state, shape_id, |s| shapes::build_bar(s, values, name, refusal, building))
}

/// BUILD IT: make the design. THE ONE WRITE of this feature (`POST /v1/cad/designs`), called from the Build it button and from
/// nowhere else. What was typed is checked here first, so a missing name or a drawing that crosses itself sends nothing.
#[tauri::command]
async fn shapes_build(state: tauri::State<'_, AppState>, shape_id: String, values: shapes::Values, name: String) -> Result<shapes::Built, String> {
    shapes_build_in(&state, &shape_id, &values, &name).await
}

pub async fn shapes_build_in(state: &AppState, shape_id: &str, values: &shapes::Values, name: &str) -> Result<shapes::Built, String> {
    let body = with_shape(state, shape_id, |s| shapes::build_body(s, values, name))??;
    let wait = state.model_wait;
    let raw = with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(wait).cad_create_design(body).await }
    })
    .await
    .map_err(|e| {
        if e == hub::NO_ANSWER_IN_TIME {
            "The hub did not answer in time, and it may still be working on this. Look in your Library before trying again: if it finishes, the design appears there.".to_string()
        } else {
            e
        }
    })?;
    let built = shapes::built_from(&raw)?;
    shapes::add_recent(state.shapes_dir.as_deref(), shape_id);
    Ok(built)
}

// ------------------------------------------------------------------------------------- The design workbench

/// The words every workbench screen shows that do not depend on a design. No hub call.
#[tauri::command]
fn cad_words() -> cad::Words {
    cad::words()
}

/// Your designs: `GET /v1/cad/designs`. A read.
#[tauri::command]
async fn cad_designs(state: tauri::State<'_, AppState>) -> Result<cad::DesignsView, String> {
    Ok(cad::flow::designs_in(&state).await)
}

/// A blank design to build step by step. Nothing is sent to make it; nothing is saved until Save.
#[tauri::command]
async fn cad_new(state: tauri::State<'_, AppState>) -> Result<cad::WorkbenchView, String> {
    cad::flow::new_in(&state).await
}

/// "Add another shape": the shape set up on the shape screen becomes the first step of a new design. Nothing is saved.
#[tauri::command]
async fn cad_seed(state: tauri::State<'_, AppState>, shape_id: String, values: shapes::Values, name: String) -> Result<cad::WorkbenchView, String> {
    cad::flow::seed_in(&state, &shape_id, &values, &name).await
}

/// Open a design: its steps as the newest version was built, and every version. Reads only.
#[tauri::command]
async fn cad_open(state: tauri::State<'_, AppState>, design_id: String) -> Result<cad::WorkbenchView, String> {
    cad::flow::open_in(&state, &design_id).await
}

/// What the screen shows now, for the step it has open. No hub call.
#[tauri::command]
fn cad_view(state: tauri::State<'_, AppState>, selected: Option<String>) -> cad::WorkbenchView {
    cad::flow::view_in(&state, selected.as_deref())
}

/// One change to the steps: add, edit, duplicate, delete, move, rename. Changes the draft; sends nothing to the hub.
#[tauri::command]
fn cad_edit(state: tauri::State<'_, AppState>, edit: cad::Edit, selected: Option<String>) -> Result<cad::WorkbenchView, String> {
    cad::flow::edit_in(&state, &edit, selected.as_deref())
}

/// The sketch pad's rules for an outline's corner points. No hub call.
#[tauri::command]
fn cad_sketch(
    state: tauri::State<'_, AppState>,
    step: String,
    field: String,
    points: Vec<shapes::sketch::Pt>,
    snap: f64,
    action: shapes::sketch::Action,
) -> Result<shapes::sketch::SketchView, String> {
    cad::flow::sketch_in(&state, &step, &field, points, snap, &action)
}

/// Open the constrained sketch editor on a step's sketch. No hub call.
#[tauri::command]
fn cad_sketch_open(state: tauri::State<'_, AppState>, step: String, field: String) -> Result<cad::sketch_edit::EditorView, String> {
    cad::flow::sketch_open_in(&state, &step, &field)
}

/// One action in the sketch editor (a tool, a click, a drag, a rule, a typed measurement). Local; no hub call.
#[tauri::command]
fn cad_sketch_act(state: tauri::State<'_, AppState>, action: cad::sketch_edit::Action) -> Result<cad::sketch_edit::EditorView, String> {
    cad::flow::sketch_act_in(&state, &action)
}

/// Solve the open sketch on the hub: a read (`POST /v1/cad/sketch/solve` writes nothing).
#[tauri::command]
async fn cad_sketch_solve(state: tauri::State<'_, AppState>) -> Result<cad::sketch_edit::EditorView, String> {
    cad::flow::sketch_solve_in(&state).await
}

/// Close the sketch editor, keeping the sketch in the step (an edit, saved only by Save) or not.
#[tauri::command]
fn cad_sketch_close(state: tauri::State<'_, AppState>, keep: bool, selected: Option<String>) -> Result<cad::WorkbenchView, String> {
    cad::flow::sketch_close_in(&state, keep, selected.as_deref())
}

/// The live picture of the steps as they stand: a read. The hub builds a light mesh and keeps nothing.
#[tauri::command]
async fn cad_preview(state: tauri::State<'_, AppState>, previous_radius: Option<f32>) -> Result<shapes::PreviewView, String> {
    Ok(cad::flow::preview_in(&state, previous_radius).await)
}

/// The picture of the saved version, as the hub built it: a read.
#[tauri::command]
async fn cad_model(state: tauri::State<'_, AppState>, previous_radius: Option<f32>) -> Result<shapes::PreviewView, String> {
    Ok(cad::flow::model_in(&state, previous_radius).await)
}

/// SAVE: a new design, or ONE new version of this one. THE WRITE of this screen; nothing is sent while a save is on its way or when
/// nothing changed.
#[tauri::command]
async fn cad_save(state: tauri::State<'_, AppState>, selected: Option<String>) -> Result<cad::WorkbenchView, String> {
    cad::flow::save_in(&state, selected.as_deref()).await
}

/// A picture of a design for a list: the newest version's model, framed for the window to draw. A read.
#[tauri::command]
async fn cad_design_picture(state: tauri::State<'_, AppState>, design_id: String, revision: String) -> Result<shapes::PictureItem, String> {
    cad::flow::picture_in(&state, &design_id, &revision).await
}

/// A picture for a lettering-with-a-picture step: kept with the design on the hub, then named in the step. Direct connection only.
#[tauri::command]
async fn cad_asset(state: tauri::State<'_, AppState>, step: String, field: String, bytes: Vec<u8>, selected: Option<String>) -> Result<cad::WorkbenchView, String> {
    cad::flow::asset_in(&state, &step, &field, bytes, selected.as_deref()).await
}

/// Go back to an older version: ONE new version with that version's steps. Nothing is deleted.
#[tauri::command]
async fn cad_revert(state: tauri::State<'_, AppState>, to: String, selected: Option<String>) -> Result<cad::WorkbenchView, String> {
    cad::flow::revert_in(&state, &to, selected.as_deref()).await
}

/// Save a file: the saved version's model in one of the formats the hub offers, into the Downloads folder.
#[tauri::command]
async fn cad_export(state: tauri::State<'_, AppState>, format: String) -> Result<cad::flow::Exported, String> {
    cad::flow::export_in(&state, &format).await
}

/// Print time: ask the slicer on the hub's Mac to measure the saved version, then follow the job.
#[tauri::command]
async fn cad_print_time(state: tauri::State<'_, AppState>, job: Option<String>) -> Result<cad::TimeView, String> {
    Ok(cad::flow::time_in(&state, job.as_deref()).await)
}

/// Slice it: put the saved version's model in the hub's Library and say where, so the Slice screen can open on it.
#[tauri::command]
async fn cad_slice(state: tauri::State<'_, AppState>) -> Result<cad::SlicePath, String> {
    cad::flow::slice_in(&state).await
}

// ------------------------------------------------------------------------------------- The assistant

/// A hub that has no such route answers a missing-route 404; the phone turns that into one sentence of its own.
fn ask_failed(e: String, route_missing: &str) -> String {
    // `with_hub` already turned the error into text; the missing-route sentence is `hub::refusal`'s own words.
    if e.starts_with(hub::HUB_ROUTE_MISSING) {
        route_missing.to_string()
    } else {
        e
    }
}

/// Whether an AI is set up on the hub, and what the design ask can and cannot do. Makes no model call.
#[tauri::command]
async fn ask_capabilities(state: tauri::State<'_, AppState>) -> Result<assistant::CapabilitiesView, String> {
    ask_capabilities_in(&state).await
}

pub async fn ask_capabilities_in(state: &AppState) -> Result<assistant::CapabilitiesView, String> {
    let raw = with_hub(state, |h| async move { h.ask_capabilities().await }).await?;
    Ok(assistant::capabilities_view(&raw))
}

/// "Why?" about one print, answered from what the hub recorded. Changes nothing. The attempt id is the one the print
/// detail handed out; the webview never invents one.
#[tauri::command]
async fn ask_why(state: tauri::State<'_, AppState>, attempt_id: String, question: String) -> Result<assistant::WhyView, String> {
    ask_why_in(&state, &attempt_id, &question).await
}

pub async fn ask_why_in(state: &AppState, attempt_id: &str, question: &str) -> Result<assistant::WhyView, String> {
    let q = assistant::cleaned(question).ok_or_else(|| "Say what you want to know.".to_string())?;
    let body = assistant::why_body(&q, attempt_id);
    let raw = with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(assistant::WHY_WAIT).ask_why(body).await }
    })
    .await
    .map_err(|e| ask_failed(e, assistant::WHY_UNAVAILABLE))?;
    Ok(assistant::why_view(&raw))
}

/// "Describe it": the hub's model writes a design, the hub builds and checks it, and a part that passed is STORED on the
/// hub. Minutes long, and it writes one design; called from one button.
#[tauri::command]
async fn ask_design(state: tauri::State<'_, AppState>, request: String, printer_id: Option<String>) -> Result<assistant::DesignView, String> {
    ask_design_in(&state, &request, printer_id.as_deref()).await
}

pub async fn ask_design_in(state: &AppState, request: &str, printer_id: Option<&str>) -> Result<assistant::DesignView, String> {
    let r = assistant::cleaned(request).ok_or_else(|| "Say what you want made.".to_string())?;
    let body = assistant::design_body(&r, printer_id);
    let raw = with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(assistant::DESIGN_WAIT).ask_design(body).await }
    })
    .await
    .map_err(|e| ask_failed(e, assistant::DESIGN_UNAVAILABLE))?;
    Ok(assistant::design_view(&raw))
}

/// Undo for "Describe it": the hub deletes the design the AI just made, and refuses once it has been changed.
#[tauri::command]
async fn ask_design_discard(state: tauri::State<'_, AppState>, design_id: String) -> Result<(), String> {
    ask_design_discard_in(&state, &design_id).await
}

pub async fn ask_design_discard_in(state: &AppState, design_id: &str) -> Result<(), String> {
    let id = design_id.to_string();
    with_hub(state, move |h| {
        let id = id.clone();
        async move { h.patient(assistant::DISCARD_WAIT).ask_design_discard(&id).await }
    })
    .await
    .map(|_| ())
}

// ---- Several designs to choose from (`design_options.rs`)

/// Every sentence of the several-designs screen. No hub call.
#[tauri::command]
fn ask_options_words() -> design_options::Words {
    design_options::words()
}

/// Puts a flag down again however the command ends, so a failed or dropped ask never leaves the screen stuck.
struct OptionsFlag<'a> {
    state: &'a AppState,
    choosing: bool,
}

impl Drop for OptionsFlag<'_> {
    fn drop(&mut self) {
        let mut s = self.state.options.lock().unwrap();
        if self.choosing {
            s.choosing = false;
        } else {
            s.asking = false;
        }
    }
}

/// "Show me a few to choose from": the hub's model writes three to five designs, builds and checks each, and keeps them as a
/// set. Minutes long; sent once, from one button. A set already on offer is thrown away first (asking again means none of those).
#[tauri::command]
async fn ask_options(state: tauri::State<'_, AppState>, request: String, answers: Option<String>, printer_id: Option<String>) -> Result<design_options::OptionsView, String> {
    ask_options_in(&state, &request, answers.as_deref().unwrap_or(""), printer_id.as_deref()).await
}

pub async fn ask_options_in(state: &AppState, request: &str, answers: &str, printer_id: Option<&str>) -> Result<design_options::OptionsView, String> {
    let r = assistant::cleaned(request).ok_or_else(|| design_options::NEEDS_WORDS.to_string())?;
    let held = {
        let mut s = state.options.lock().unwrap();
        if s.asking {
            return Err(design_options::ALREADY_ASKING.to_string());
        }
        if s.choosing {
            return Err(design_options::ALREADY_STARTING.to_string());
        }
        s.asking = true;
        s.offered.take()
    };
    let _flag = OptionsFlag { state, choosing: false };
    if let Some((set, _)) = held {
        discard_set(state, set).await;
    }
    let body = design_options::ask_body(&r, answers, printer_id);
    let raw = with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(design_options::ASK_WAIT).ask_design_options(body).await }
    })
    .await
    .map_err(|e| ask_failed(e, design_options::UNAVAILABLE))?;
    let view = design_options::options_view(&raw);
    if let Some(set) = &view.option_set {
        state.options.lock().unwrap().offered = Some((set.clone(), view.options.iter().map(|o| o.n).collect()));
    }
    Ok(view)
}

/// One request to throw a set away. The phone ignores its answer (`try?`), and so does this: nothing here can be done about a
/// set the hub would not discard, and the customer has already moved on.
async fn discard_set(state: &AppState, set: String) {
    let _ = with_hub(state, move |h| {
        let set = set.clone();
        async move { h.patient(design_options::QUICK_WAIT).ask_design_options_discard(&set).await }
    })
    .await;
}

/// The picture of one offered design: the model that was checked, read and framed for the window to draw. A read.
#[tauri::command]
async fn ask_option_picture(state: tauri::State<'_, AppState>, option_set: String, n: u32) -> Result<shapes::PictureItem, String> {
    ask_option_picture_in(&state, &option_set, n).await
}

pub async fn ask_option_picture_in(state: &AppState, option_set: &str, n: u32) -> Result<shapes::PictureItem, String> {
    if !state.options.lock().unwrap().holds(option_set, Some(n)) {
        return Err(design_options::SET_GONE.to_string());
    }
    let set = option_set.to_string();
    let bytes = with_hub(state, move |h| {
        let set = set.clone();
        async move { h.patient(design_options::QUICK_WAIT).ask_design_option_model(&set, n).await }
    })
    .await?;
    let mesh = shapes::stl::parse(&bytes).ok_or_else(|| design_options::PICTURE_FAILED.to_string())?;
    Ok(shapes::PictureItem { id: n.to_string(), part: mesh.draw_part(), frame: shapes::frame_of(&mesh) })
}

/// "Start from this one": the chosen option becomes a design. ONE request, however often the button is pressed.
#[tauri::command]
async fn ask_option_choose(state: tauri::State<'_, AppState>, option_set: String, n: u32) -> Result<design_options::ChosenView, String> {
    ask_option_choose_in(&state, &option_set, n).await
}

pub async fn ask_option_choose_in(state: &AppState, option_set: &str, n: u32) -> Result<design_options::ChosenView, String> {
    {
        let mut s = state.options.lock().unwrap();
        if s.choosing {
            return Err(design_options::ALREADY_STARTING.to_string());
        }
        if s.asking {
            return Err(design_options::ALREADY_ASKING.to_string());
        }
        if !s.holds(option_set, None) {
            return Err(design_options::SET_GONE.to_string());
        }
        if !s.holds(option_set, Some(n)) {
            return Err(design_options::NO_SUCH_OPTION.to_string());
        }
        s.choosing = true;
    }
    let _flag = OptionsFlag { state, choosing: true };
    let (set, body) = (option_set.to_string(), design_options::choose_body(n));
    let raw = with_hub(state, move |h| {
        let (set, body) = (set.clone(), body.clone());
        async move { h.patient(design_options::QUICK_WAIT).ask_design_option_choose(&set, body).await }
    })
    .await?;
    // The hub threw the rest of the set away when it made the design: there is nothing left to discard.
    state.options.lock().unwrap().offered = None;
    design_options::chosen_view(&raw)
}

/// None of these, or leaving without choosing: the set on offer (if any) is thrown away. The window names no set; this one
/// holds it. Does nothing while a choice is on its way.
#[tauri::command]
async fn ask_options_discard(state: tauri::State<'_, AppState>) -> Result<(), String> {
    ask_options_discard_in(&state).await
}

pub async fn ask_options_discard_in(state: &AppState) -> Result<(), String> {
    let held = {
        let mut s = state.options.lock().unwrap();
        if s.choosing {
            return Ok(());
        }
        s.offered.take()
    };
    if let Some((set, _)) = held {
        discard_set(state, set).await;
    }
    Ok(())
}

/// AI search, stage 1: a description in, a varied and explained spread (or an honestly-labelled keyword list) out.
#[tauri::command]
async fn ask_search(state: tauri::State<'_, AppState>, description: String) -> Result<assistant::SearchView, String> {
    ask_search_in(&state, &description).await
}

pub async fn ask_search_in(state: &AppState, description: &str) -> Result<assistant::SearchView, String> {
    let d = assistant::cleaned(description).ok_or_else(|| "Say what you are after.".to_string())?;
    let body = assistant::search_body(&d);
    let raw = with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(assistant::SEARCH_WAIT).ask_ai_search(body).await }
    })
    .await?;
    Ok(assistant::search_view(&raw, &d))
}

/// AI search, stage 2: "More like this" on one result.
#[tauri::command]
async fn ask_search_similar(state: tauri::State<'_, AppState>, description: String, id: String) -> Result<assistant::SimilarView, String> {
    ask_search_similar_in(&state, &description, &id).await
}

pub async fn ask_search_similar_in(state: &AppState, description: &str, id: &str) -> Result<assistant::SimilarView, String> {
    let body = assistant::similar_body(description, id);
    let raw = with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(assistant::SEARCH_WAIT).ask_ai_search_similar(body).await }
    })
    .await?;
    Ok(assistant::similar_view(&raw))
}

/// Show a search result on its own site, in the computer's browser. The address is one the hub's index gave; only an
/// ordinary web link is passed on (`assistant::openable_link`). Nothing is fetched or sent by this app.
#[tauri::command]
fn ask_open_link(url: String) -> Result<(), String> {
    let u = assistant::openable_link(&url).ok_or_else(|| "That is not a web address this app will open.".to_string())?;
    let spawned = if cfg!(target_os = "windows") {
        std::process::Command::new("rundll32").args(["url.dll,FileProtocolHandler", u]).spawn()
    } else {
        std::process::Command::new("open").arg(u).spawn()
    };
    spawned.map(|_| ()).map_err(|e| format!("Could not open the link: {e}"))
}

// ------------------------------------------------------------------------------------- How was the print?

/// A 404 from a list route is a hub that predates the route (the phone's `HubError.notFound`): said in words, never as
/// an empty list. Every other failure keeps its own words.
enum Fetched {
    Page(serde_json::Value),
    OldHub,
}

fn old_hub_or_error(e: HubError) -> Result<Fetched, HubError> {
    match e {
        HubError::Refused { status: 404, .. } => Ok(Fetched::OldHub),
        other => Err(other),
    }
}

/// The question the hub is waiting on, newest first. Makes no change anywhere. A refresh that fails KEEPS what is already
/// on screen and says why above it: a failed refresh is not an empty list.
#[tauri::command]
async fn how_was_it_list(state: tauri::State<'_, AppState>) -> Result<howwasit::HowWasItView, String> {
    Ok(how_was_it_list_in(&state).await)
}

pub async fn how_was_it_list_in(state: &AppState) -> howwasit::HowWasItView {
    let got = with_hub(state, |h| async move {
        match h.print_asks(howwasit::PAGE_SIZE).await {
            Ok(v) => Ok(Fetched::Page(v)),
            Err(e) => old_hub_or_error(e),
        }
    })
    .await;
    let now = chrono::Utc::now();
    let kept = state.howwasit_view.lock().unwrap().clone().filter(|v| v.unavailable.is_none() && !v.asks.is_empty());
    let view = match got {
        Ok(Fetched::Page(raw)) => howwasit::HowWasItView::from_hub(&raw, now),
        Ok(Fetched::OldHub) => howwasit::HowWasItView::old_hub(),
        Err(why) => match kept {
            Some(v) => v.with_notice(why),
            None => howwasit::HowWasItView::unavailable(why),
        },
    };
    *state.howwasit_view.lock().unwrap() = Some(view.clone());
    view
}

/// "Skip the ones older than a week": the hub dismisses them, then the list is read again. Only a hub that said yes
/// changes the list; a failure keeps what is on screen and says why above it.
#[tauri::command]
async fn how_was_it_skip_older(state: tauri::State<'_, AppState>) -> Result<howwasit::HowWasItView, String> {
    Ok(how_was_it_skip_older_in(&state).await)
}

pub async fn how_was_it_skip_older_in(state: &AppState) -> howwasit::HowWasItView {
    let done = with_hub(state, |h| async move { h.print_asks_dismiss_older(howwasit::DISMISS_OLDER_DAYS).await }).await;
    match done {
        Ok(_) => how_was_it_list_in(state).await,
        Err(why) => {
            let kept = state.howwasit_view.lock().unwrap().clone();
            match kept {
                Some(v) => v.with_notice(howwasit::not_saved(&why)),
                None => howwasit::HowWasItView::unavailable(why),
            }
        }
    }
}

/// Answer one question: Good, a named problem (with what he typed and up to three photos), or dismiss.
///
/// The ORDER is the rule: the answer is stored first; the question leaves the list only if the hub took it; the photos are
/// sent only after that, one at a time, and a photo that fails never undoes the answer. `choice` is `good`, `dismiss` or a
/// problem id; anything else is refused before a request is made. Photos arrive as base64 JPEGs.
#[tauri::command]
async fn how_was_it_answer(
    state: tauri::State<'_, AppState>,
    print_key: String,
    choice: String,
    note_text: String,
    photos: Vec<String>,
) -> Result<howwasit::AnswerOutcome, String> {
    how_was_it_answer_in(&state, &print_key, &choice, &note_text, &photos).await
}

pub async fn how_was_it_answer_in(
    state: &AppState,
    print_key: &str,
    choice: &str,
    note_text: &str,
    photos: &[String],
) -> Result<howwasit::AnswerOutcome, String> {
    use base64::Engine;
    if print_key.is_empty() {
        return Err("Say which print this answer is for.".to_string());
    }
    let choice = howwasit::Choice::parse(choice).ok_or_else(|| "That is not an answer this screen knows.".to_string())?;
    if photos.len() > howwasit::MAX_PHOTOS {
        return Err(format!("At most {} photos can be sent with an answer.", howwasit::MAX_PHOTOS));
    }
    // Photos belong to a PROBLEM. A Good or a dismissal that arrives with some is a screen bug; it is not obeyed.
    let photos: &[String] = if matches!(choice, howwasit::Choice::Problem(_)) { photos } else { &[] };

    let body = howwasit::answer_body(choice, note_text);
    let key = print_key.to_string();
    let stored = with_hub(state, {
        let (key, body) = (key.clone(), body.clone());
        move |h| {
            let (key, body) = (key.clone(), body.clone());
            async move { h.print_answer(&key, body).await }
        }
    })
    .await;
    if let Err(why) = stored {
        // NOT stored: the question stays exactly where it is, with the reason under it.
        let view = state.howwasit_view.lock().unwrap().clone();
        return Ok(howwasit::AnswerOutcome { stored: false, failure: Some(howwasit::not_saved(&why)), photo_note: None, view });
    }

    // The hub took it: this question, and only this one, leaves the list.
    let view = {
        let mut cache = state.howwasit_view.lock().unwrap();
        let next = cache.as_ref().map(|v| v.without(&key, chrono::Utc::now()));
        if next.is_some() {
            *cache = next.clone();
        }
        next
    };

    // Photos come AFTER, one by one; the first failure's reason is the one told.
    let mut sent = 0usize;
    let mut first_error: Option<String> = None;
    for p in photos {
        let one: Result<(), String> = match base64::engine::general_purpose::STANDARD.decode(p.trim()) {
            Err(_) => Err("That photo could not be read.".to_string()),
            Ok(bytes) => match howwasit::check_photo(&bytes) {
                Err(why) => Err(why.to_string()),
                Ok(()) => {
                    let bytes = Arc::new(bytes);
                    let key = key.clone();
                    with_hub(state, move |h| {
                        let (bytes, key) = (bytes.clone(), key.clone());
                        async move { h.print_photo(&key, &bytes).await }
                    })
                    .await
                }
            },
        };
        match one {
            Ok(()) => sent += 1,
            Err(why) => first_error = first_error.or(Some(why)),
        }
    }
    Ok(howwasit::AnswerOutcome {
        stored: true,
        failure: None,
        photo_note: howwasit::photo_note(sent, photos.len(), first_error.as_deref()),
        view,
    })
}

/// "Work out what went wrong": the hub's AI reads what the hub recorded and answers in words. Changes nothing on a
/// printer, a slicer or the hub. Called from one button.
#[tauri::command]
async fn how_was_it_diagnose(state: tauri::State<'_, AppState>, print_key: String) -> Result<howwasit::DiagnosisView, String> {
    how_was_it_diagnose_in(&state, &print_key).await
}

pub async fn how_was_it_diagnose_in(state: &AppState, print_key: &str) -> Result<howwasit::DiagnosisView, String> {
    if print_key.is_empty() {
        return Err("Say which print to look at.".to_string());
    }
    let key = print_key.to_string();
    let raw = with_hub(state, move |h| {
        let key = key.clone();
        // One model call on the hub, which can queue behind another: the phone's limit clamps to 900 s.
        async move { h.patient(assistant::FLOOR_WAIT).print_diagnose(&key, serde_json::json!({})).await }
    })
    .await?;
    Ok(howwasit::diagnosis_view(&raw))
}

/// The words for photos the webview chose and could not turn into a JPEG (the phone's "could not be read" line).
#[tauri::command]
fn how_was_it_photo_words(unreadable: usize, added: usize) -> PhotoWords {
    PhotoWords { unreadable_note: howwasit::unreadable_photos(unreadable), added_label: howwasit::photos_added(added) }
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PhotoWords {
    pub unreadable_note: Option<String>,
    pub added_label: String,
}

// ------------------------------------------------------------------------------------- Print recordings

/// Settings > Connection: how this computer reaches the hub, and whether it can be forgotten. Local; sends nothing.
#[tauri::command]
async fn connection_view(state: tauri::State<'_, AppState>) -> Result<connection::ConnectionView, String> {
    Ok(connection::view(state.relay.lock().unwrap().is_some()))
}

/// "Test connection": asks the hub's health route and nothing else. A READ.
#[tauri::command]
async fn connection_test(state: tauri::State<'_, AppState>) -> Result<connection::TestResult, String> {
    Ok(connection_test_in(&state).await)
}

pub async fn connection_test_in(state: &AppState) -> connection::TestResult {
    connection::test_result(with_hub(state, |h| async move { h.health().await }).await)
}

/// "Forget your Mac": through the relay only. Removes THIS computer's saved pairing and nothing else, then answers as a fresh
/// launch would: the code screen. This computer's relay key is KEPT: the hub still knows it, and a new code from that same key
/// is answered as a re-pair (`relay_client.py` `_on_envelope` -> `_on_pair_attempt(known=...)`), so no second, stale copy of
/// this computer is left on the hub. The hub, the phone and the printers are not touched.
#[tauri::command]
fn connection_forget(state: tauri::State<'_, AppState>) -> Result<Connection, String> {
    // The same folders `connect` reads: a state given its own (`paths`) forgets THAT pairing, not the home folder's.
    match &state.paths {
        Some((tokens, app_dir)) => connection_forget_in(&state, Some(tokens.clone()), Some(app_dir.clone())),
        None => connection_forget_in(&state, hubpaths::tokens_path(), hubpaths::app_state_dir()),
    }
}

pub fn connection_forget_in(state: &AppState, tokens: Option<PathBuf>, app_dir: Option<PathBuf>) -> Result<Connection, String> {
    if state.relay.lock().unwrap().is_none() {
        return Err("This computer is paired with the hub on it, so there is nothing to forget.".to_string());
    }
    let dir = app_dir.clone().ok_or("This computer has no folder the app can write to.")?;
    match std::fs::remove_file(dir.join(PAIRING_FILE)) {
        Ok(()) => {}
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(format!("The pairing could not be removed from this computer: {e}")),
    }
    *state.relay.lock().unwrap() = None;
    *state.silent_streak.lock().unwrap() = 0;
    state.forget_shapes();
    Ok(connect_in(state, tokens, app_dir))
}

/// How much room the hub's print recordings take, "6.2 GB of 25 GB", for Settings. `None` when the hub cannot say
/// (not reachable, or an older hub): Settings then shows nothing rather than a guess. A read.
#[tauri::command]
async fn recording_space(state: tauri::State<'_, AppState>) -> Result<Option<String>, String> {
    let got = with_hub(&state, |h| async move { h.health().await }).await;
    Ok(got.ok().and_then(|v| recording_space_text(&v)))
}

/// The same words the phone shows (`RecordingSpace.text` in the iOS app). Pure.
pub fn recording_space_text(health: &serde_json::Value) -> Option<String> {
    let r = health.get("recorder")?;
    let used = r.get("used_gb")?.as_f64()?;
    let u = if used >= 10.0 { format!("{used:.0} GB") } else { format!("{used:.1} GB") };
    match r.get("cap_gb").and_then(|c| c.as_f64()).filter(|c| *c > 0.0) {
        Some(cap) => Some(format!("{u} of {cap:.0} GB")),
        None => Some(u),
    }
}

#[cfg(test)]
mod recording_space_tests {
    use super::recording_space_text;
    use serde_json::json;

    #[test]
    fn reads_used_of_cap_like_the_phone() {
        assert_eq!(recording_space_text(&json!({"recorder": {"used_gb": 12.4, "cap_gb": 25.0}})).as_deref(),
                   Some("12 GB of 25 GB"));
        assert_eq!(recording_space_text(&json!({"recorder": {"used_gb": 6.21, "cap_gb": 25}})).as_deref(),
                   Some("6.2 GB of 25 GB"));
        assert_eq!(recording_space_text(&json!({"recorder": {"used_gb": 3.1}})).as_deref(), Some("3.1 GB"));
        assert_eq!(recording_space_text(&json!({"version": "1"})), None);
    }
}

// ------------------------------------------------------------------------------------- What the assistant remembers

/// The notes the assistant keeps between conversations. A read.
#[tauri::command]
async fn memory_list(state: tauri::State<'_, AppState>) -> Result<memory::MemoryView, String> {
    Ok(memory_list_in(&state).await)
}

pub async fn memory_list_in(state: &AppState) -> memory::MemoryView {
    let got = with_hub(state, |h| async move {
        match h.chat_memory().await {
            Ok(v) => Ok(Fetched::Page(v)),
            Err(e) => old_hub_or_error(e),
        }
    })
    .await;
    let kept = state.memory_view.lock().unwrap().clone().filter(|v| v.unavailable.is_none() && !v.notes.is_empty());
    let view = match got {
        Ok(Fetched::Page(raw)) => memory::MemoryView::from_hub(&raw),
        Ok(Fetched::OldHub) => memory::MemoryView::old_hub(),
        Err(why) => match kept {
            Some(v) => v.with_notice(why),
            None => memory::MemoryView::unavailable(why),
        },
    };
    *state.memory_view.lock().unwrap() = Some(view.clone());
    view
}

/// Delete ONE note. It leaves the list only after the hub confirms; a refusal keeps it and quotes the hub.
#[tauri::command]
async fn memory_forget(state: tauri::State<'_, AppState>, note_id: i64) -> Result<memory::ForgetOutcome, String> {
    Ok(memory_forget_in(&state, note_id).await)
}

pub async fn memory_forget_in(state: &AppState, note_id: i64) -> memory::ForgetOutcome {
    let r = with_hub(state, move |h| async move { h.chat_memory_forget(note_id).await }).await;
    let mut cache = state.memory_view.lock().unwrap();
    match r {
        Ok(()) => {
            let next = cache.as_ref().map(|v| v.without(note_id));
            if next.is_some() {
                *cache = next.clone();
            }
            memory::ForgetOutcome { done: true, failure: None, view: next }
        }
        Err(why) => memory::ForgetOutcome { done: false, failure: Some(why), view: cache.clone() },
    }
}

/// Delete EVERY note. `confirmed` must be true, and the screen sets it only from the button inside its confirmation; without
/// it nothing is sent. This cannot be undone.
#[tauri::command]
async fn memory_forget_all(state: tauri::State<'_, AppState>, confirmed: bool) -> Result<memory::ForgetOutcome, String> {
    memory_forget_all_in(&state, confirmed).await
}

pub async fn memory_forget_all_in(state: &AppState, confirmed: bool) -> Result<memory::ForgetOutcome, String> {
    if !confirmed {
        return Err(memory::NEEDS_CONFIRMATION.to_string());
    }
    let r = with_hub(state, |h| async move { h.chat_memory_forget_all().await }).await;
    let mut cache = state.memory_view.lock().unwrap();
    Ok(match r {
        Ok(()) => {
            let next = cache.as_ref().map(|v| v.emptied());
            if next.is_some() {
                *cache = next.clone();
            }
            memory::ForgetOutcome { done: true, failure: None, view: next }
        }
        Err(why) => memory::ForgetOutcome { done: false, failure: Some(why), view: cache.clone() },
    })
}

// ------------------------------------------------------------------------------------- Adding, changing, removing a printer
//
// The phone's Add printer flow, printer settings and Remove printer (`pairing.rs` holds the state machine, the bodies and
// every sentence). Discovery is the HUB's: this app scans nothing itself and talks to no printer.

/// Like `with_hub`, but the hub's refusal reaches the caller as the `HubError` it was, so a 422's reason and fix, or a 404
/// meaning "an older hub", can be told apart. Re-pairing on a forgotten token and the relay's silent count are unchanged.
pub async fn with_hub_keep<T, F, Fut>(state: &AppState, f: F) -> Result<T, HubError>
where
    F: Fn(Hub) -> Fut,
    Fut: std::future::Future<Output = Result<T, HubError>>,
{
    let r = with_hub(state, |h| {
        let fut = f(h);
        async move {
            match fut.await {
                Err(e @ (HubError::NotPaired | HubError::HubSilent(_))) => Err(e),
                other => Ok(other),
            }
        }
    })
    .await;
    match r {
        Ok(inner) => inner,
        Err(why) => Err(HubError::Other(why)),
    }
}

/// Opens Add printer on its "looking" screen. Sends nothing.
#[tauri::command]
fn pairing_begin(state: tauri::State<'_, AppState>) -> pairing::FlowView {
    pairing_begin_in(&state)
}

pub fn pairing_begin_in(state: &AppState) -> pairing::FlowView {
    let f = pairing::Flow::scanning();
    let v = f.view();
    *state.pairing.lock().unwrap() = Some(f);
    v
}

/// Asks the hub what is on its network and for its catalogue. Reads only.
#[tauri::command]
async fn pairing_search(state: tauri::State<'_, AppState>) -> Result<pairing::FlowView, String> {
    Ok(pairing_search_in(&state).await)
}

pub async fn pairing_search_in(state: &AppState) -> pairing::FlowView {
    let found = with_hub(state, |h| async move { h.patient(std::time::Duration::from_secs(20)).discover().await })
        .await
        .ok()
        .map(|v| pairing::discovered(&v));
    let brands = with_hub(state, |h| async move { h.catalogue().await }).await.ok().map(|v| pairing::catalogue(&v));
    let names = with_hub(state, |h| async move { h.printers().await })
        .await
        .map(|ps| ps.into_iter().map(|p| p.name).collect())
        .unwrap_or_default();
    let f = pairing::Flow::found(found, brands, names);
    let v = f.view();
    *state.pairing.lock().unwrap() = Some(f);
    v
}

pub const PAIRING_NOT_OPEN: &str = "Add printer is not open. Start it again from Printers.";

/// One move in the flow (select, back, a brand, a model, the Bambu choice...). Sends nothing.
#[tauri::command]
fn pairing_step(state: tauri::State<'_, AppState>, action: pairing::Action) -> Result<pairing::FlowView, String> {
    pairing_step_in(&state, action)
}

pub fn pairing_step_in(state: &AppState, action: pairing::Action) -> Result<pairing::FlowView, String> {
    let mut g = state.pairing.lock().unwrap();
    let f = g.as_mut().ok_or(PAIRING_NOT_OPEN)?;
    f.act(action);
    Ok(f.view())
}

/// "Pair": checks what was typed, then `POST /v1/printers` with the phone's body. The hub checks the printer.
#[tauri::command]
async fn pairing_submit(
    state: tauri::State<'_, AppState>,
    credentials: pairing::Credentials,
) -> Result<pairing::FlowView, String> {
    pairing_submit_in(&state, credentials).await
}

pub async fn pairing_submit_in(
    state: &AppState,
    credentials: std::collections::BTreeMap<String, String>,
) -> Result<pairing::FlowView, String> {
    let body = {
        let mut g = state.pairing.lock().unwrap();
        let f = g.as_mut().ok_or(PAIRING_NOT_OPEN)?;
        match f.prepare_add(credentials) {
            Some(b) => b,
            None => return Ok(f.view()),
        }
    };
    let r = with_hub_keep(state, |h| {
        let b = body.clone();
        async move { h.patient(std::time::Duration::from_secs(40)).add_printer(b).await }
    })
    .await;
    let mut g = state.pairing.lock().unwrap();
    let f = g.as_mut().ok_or(PAIRING_NOT_OPEN)?;
    f.added(r);
    Ok(f.view())
}

/// "Done" on the naming screen: a PATCH of the name and colour, only if either changed.
#[tauri::command]
async fn pairing_finish(state: tauri::State<'_, AppState>, name: String, colour: String) -> Result<pairing::FlowView, String> {
    pairing_finish_in(&state, &name, &colour).await
}

pub async fn pairing_finish_in(state: &AppState, name: &str, colour: &str) -> Result<pairing::FlowView, String> {
    let send = {
        let mut g = state.pairing.lock().unwrap();
        let f = g.as_mut().ok_or(PAIRING_NOT_OPEN)?;
        match f.prepare_finish(name, colour) {
            Ok(Some(s)) => s,
            _ => return Ok(f.view()),
        }
    };
    let (id, body) = send;
    let r = with_hub_keep(state, |h| {
        let (id, b) = (id.clone(), body.clone());
        async move { h.update_printer(&id, b).await }
    })
    .await;
    let mut g = state.pairing.lock().unwrap();
    let f = g.as_mut().ok_or(PAIRING_NOT_OPEN)?;
    f.finished(r);
    Ok(f.view())
}

/// A printer's settings form, from the hub's record. A read.
#[tauri::command]
async fn printer_settings_open(state: tauri::State<'_, AppState>, printer_id: String) -> Result<pairing::SettingsForm, String> {
    printer_settings_open_in(&state, &printer_id).await
}

pub async fn printer_settings_open_in(state: &AppState, printer_id: &str) -> Result<pairing::SettingsForm, String> {
    let id = printer_id.to_string();
    let p = with_hub(state, |h| {
        let id = id.clone();
        async move { h.printer_raw(&id).await }
    })
    .await?;
    Ok(pairing::SettingsForm::from_printer(&p))
}

/// "Apply and reconnect": ONE PATCH carrying only what changed (`pairing::settings_patch`), compared against the hub's
/// record as it is now, not as it was when the form opened.
#[tauri::command]
async fn printer_settings_apply(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    name: String,
    colour: String,
    host: String,
    camera_port: String,
    serial: String,
    access_code: String,
) -> Result<pairing::SettingsForm, String> {
    printer_settings_apply_in(&state, &printer_id, [&name, &colour, &host, &camera_port, &serial, &access_code]).await
}

/// `fields`: name, colour, host, camera port, serial, access code, as typed.
pub async fn printer_settings_apply_in(state: &AppState, printer_id: &str, fields: [&str; 6]) -> Result<pairing::SettingsForm, String> {
    let id = printer_id.to_string();
    let now = with_hub(state, |h| {
        let id = id.clone();
        async move { h.printer_raw(&id).await }
    })
    .await?;
    let [name, colour, host, port, serial, code] = fields;
    let patch = pairing::settings_patch(&now, name, colour, host, port, serial, code);
    let updated = with_hub(state, |h| {
        let (id, b) = (id.clone(), patch.clone());
        async move { h.update_printer(&id, b).await }
    })
    .await?;
    Ok(pairing::SettingsForm::from_printer(&updated))
}

/// What Remove would delete and keep, both ways round. Reads the printer and its recordings; changes nothing.
#[tauri::command]
async fn printer_remove_open(state: tauri::State<'_, AppState>, printer_id: String) -> Result<pairing::RemoveView, String> {
    printer_remove_open_in(&state, &printer_id).await
}

pub async fn printer_remove_open_in(state: &AppState, printer_id: &str) -> Result<pairing::RemoveView, String> {
    let id = printer_id.to_string();
    let p = with_hub(state, |h| {
        let id = id.clone();
        async move { h.printer_raw(&id).await }
    })
    .await?;
    // As the phone: recordings that cannot be counted read as none, and the screen still opens.
    let frames: Vec<i64> = with_hub(state, |h| {
        let id = id.clone();
        async move { h.recordings(&id).await }
    })
    .await
    .map(|rs| rs.iter().map(|r| r.get("frames").and_then(|f| f.as_i64()).unwrap_or(0)).collect())
    .unwrap_or_default();
    let name = p.get("name").and_then(|n| n.as_str()).unwrap_or("this printer").to_string();
    Ok(pairing::RemoveView::new(printer_id, &name, &frames))
}

/// Remove a printer. `confirmed` must be true, and the screen sets it only from the confirmation's own button; without it
/// nothing is sent. `keep_history` is sent exactly as chosen.
#[tauri::command]
async fn printer_remove(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    keep_history: bool,
    confirmed: bool,
) -> Result<bool, String> {
    printer_remove_in(&state, &printer_id, keep_history, confirmed).await
}

pub async fn printer_remove_in(state: &AppState, printer_id: &str, keep_history: bool, confirmed: bool) -> Result<bool, String> {
    if !confirmed {
        return Err(pairing::REMOVE_NEEDS_CONFIRMATION.to_string());
    }
    let id = printer_id.to_string();
    with_hub(state, |h| {
        let id = id.clone();
        async move { h.delete_printer(&id, keep_history).await }
    })
    .await?;
    Ok(true)
}

// ------------------------------------------------------------------------------------- Settings
//
// `settings.rs` holds the words and every decision. AI helpers are SUBSCRIPTION ONLY: no command here takes a key.

#[tauri::command]
fn settings_page() -> settings::Page {
    settings::page()
}

/// Opens one of the fixed legal pages, or the support e-mail. The webview names it; it cannot hand over an address.
#[tauri::command]
fn settings_open_link(which: String) -> Result<(), String> {
    let u = settings::link(&which).ok_or_else(|| "That is not a page this app opens.".to_string())?;
    open_with_the_system(&u)
}

fn open_with_the_system(u: &str) -> Result<(), String> {
    let spawned = if cfg!(target_os = "windows") {
        std::process::Command::new("rundll32").args(["url.dll,FileProtocolHandler", u]).spawn()
    } else {
        std::process::Command::new("open").arg(u).spawn()
    };
    spawned.map(|_| ()).map_err(|e| format!("Could not open the link: {e}"))
}

/// The AI helpers, read fresh. A read.
#[tauri::command]
async fn ai_helpers(state: tauri::State<'_, AppState>) -> Result<settings::AiView, String> {
    Ok(ai_helpers_in(&state).await)
}

pub async fn ai_helpers_in(state: &AppState) -> settings::AiView {
    match with_hub_keep(state, |h| async move { h.llm_providers().await }).await {
        Ok(list) => {
            let accounts = with_hub(state, |h| async move { h.claude_accounts().await }).await.ok();
            settings::AiView::from_hub(&list, accounts.as_ref())
        }
        Err(HubError::Refused { status: 404, .. }) => settings::AiView::unavailable(settings::AI_OLD_HUB, "Your Mac's PrinterPilot is too old"),
        Err(e) => settings::AiView::unavailable(e.to_string(), "Couldn't check"),
    }
}

pub const AI_NOT_HERE: &str = "That helper uses a key, and this app does not set up or change keys.";

/// Switch the subscription Claude on, or change its model. Refused for a helper that needs a key.
#[tauri::command]
async fn ai_save(state: tauri::State<'_, AppState>, id: String, model: String) -> Result<settings::AiView, String> {
    Ok(ai_save_in(&state, &id, &model).await)
}

pub async fn ai_save_in(state: &AppState, id: &str, model: &str) -> settings::AiView {
    let now = ai_helpers_in(state).await;
    let Some(row) = now.rows.iter().find(|r| r.id == id && r.can_change).cloned() else {
        return now.with_notice(Some(id), false, AI_NOT_HERE);
    };
    let m = model.trim().to_string();
    if m.is_empty() {
        return now.with_notice(Some(id), false, "Type a model name first.");
    }
    let body = settings::save_body(Some(&m), !row.set_up);
    ai_put(state, id, body).await
}

/// "Use Claude for PrinterPilot". Only for a helper that needs no key and is ready.
#[tauri::command]
async fn ai_make_default(state: tauri::State<'_, AppState>, id: String) -> Result<settings::AiView, String> {
    Ok(ai_make_default_in(&state, &id).await)
}

pub async fn ai_make_default_in(state: &AppState, id: &str) -> settings::AiView {
    let now = ai_helpers_in(state).await;
    if !now.rows.iter().any(|r| r.id == id && r.can_make_default) {
        return now.with_notice(Some(id), false, AI_NOT_HERE);
    }
    ai_put(state, id, settings::save_body(None, true)).await
}

async fn ai_put(state: &AppState, id: &str, body: serde_json::Value) -> settings::AiView {
    let key = id.to_string();
    let r = with_hub(state, |h| {
        let (k, b) = (key.clone(), body.clone());
        async move { h.llm_save(&k, b).await }
    })
    .await;
    let after = ai_helpers_in(state).await;
    match r {
        Ok(_) => after.with_notice(Some(id), true, "Saved."),
        Err(why) => after.with_notice(Some(id), false, why),
    }
}

/// "Test it": one real, cheap call on the hub. Not offered for a helper that needs a key.
#[tauri::command]
async fn ai_test(state: tauri::State<'_, AppState>, id: String) -> Result<settings::AiView, String> {
    Ok(ai_test_in(&state, &id).await)
}

pub async fn ai_test_in(state: &AppState, id: &str) -> settings::AiView {
    let now = ai_helpers_in(state).await;
    if !now.rows.iter().any(|r| r.id == id && r.can_test) {
        return now.with_notice(Some(id), false, AI_NOT_HERE);
    }
    let key = id.to_string();
    let r = with_hub(state, |h| {
        let k = key.clone();
        async move { h.patient(std::time::Duration::from_secs(30)).llm_probe(&k).await }
    })
    .await;
    match r {
        Ok(v) => {
            let n = settings::probe_words(&v);
            now.with_notice(Some(id), n.ok, n.text)
        }
        Err(why) => now.with_notice(Some(id), false, why),
    }
}

pub const AI_REMOVE_NEEDS_CONFIRMATION: &str = "Removing a helper needs your confirmation first. Nothing was removed.";

/// Take a helper, and any key it had, off the hub. `confirmed` comes only from the confirmation's own button. A hub that
/// says it is already gone has done what was asked.
#[tauri::command]
async fn ai_remove(state: tauri::State<'_, AppState>, id: String, confirmed: bool) -> Result<settings::AiView, String> {
    ai_remove_in(&state, &id, confirmed).await
}

pub async fn ai_remove_in(state: &AppState, id: &str, confirmed: bool) -> Result<settings::AiView, String> {
    if !confirmed {
        return Err(AI_REMOVE_NEEDS_CONFIRMATION.to_string());
    }
    let key = id.to_string();
    let r = with_hub_keep(state, |h| {
        let k = key.clone();
        async move { h.llm_remove(&k).await }
    })
    .await;
    let after = ai_helpers_in(state).await;
    Ok(match r {
        Ok(_) | Err(HubError::Refused { status: 404, .. }) => after,
        Err(e) => after.with_notice(Some(id), false, e.to_string()),
    })
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SignInStart {
    /// The Claude page to open in the browser (https only). None when there is nothing to open.
    pub url: Option<String>,
    pub view: settings::AiView,
}

/// Step 1 of signing in to Claude: the hub starts it and hands back the page. Nothing is typed on the Mac.
#[tauri::command]
async fn ai_sign_in_start(state: tauri::State<'_, AppState>, sign_in: Option<String>) -> Result<SignInStart, String> {
    Ok(ai_sign_in_start_in(&state, sign_in).await)
}

pub async fn ai_sign_in_start_in(state: &AppState, sign_in: Option<String>) -> SignInStart {
    let r = with_hub(state, |h| {
        let s = sign_in.clone();
        async move { h.claude_login_start(s.as_deref()).await }
    })
    .await;
    match r {
        Ok(v) => match settings::sign_in_page(&v) {
            Ok(Some(url)) => SignInStart { url: Some(url), view: ai_helpers_in(state).await },
            Ok(None) => SignInStart {
                url: None,
                view: ai_helpers_in(state).await.with_notice(None, true, "That sign-in is already signed in."),
            },
            Err(why) => SignInStart { url: None, view: ai_helpers_in(state).await.with_notice(None, false, why) },
        },
        Err(why) => SignInStart { url: None, view: ai_helpers_in(state).await.with_notice(None, false, why) },
    }
}

/// Step 2: the code Claude showed goes to the hub, which finishes the sign-in.
#[tauri::command]
async fn ai_sign_in_finish(state: tauri::State<'_, AppState>, code: String) -> Result<settings::AiView, String> {
    Ok(ai_sign_in_finish_in(&state, &code).await)
}

pub async fn ai_sign_in_finish_in(state: &AppState, code: &str) -> settings::AiView {
    let c = code.trim().to_string();
    if c.is_empty() {
        return ai_helpers_in(state).await.with_notice(None, false, "Paste the code Claude showed you first.");
    }
    let r = with_hub(state, |h| {
        let c = c.clone();
        async move { h.patient(std::time::Duration::from_secs(60)).claude_login_complete(&c).await }
    })
    .await;
    claude_answer(state, r).await
}

/// "Use this one": switch which Claude sign-in the hub uses.
#[tauri::command]
async fn ai_sign_in_use(state: tauri::State<'_, AppState>, sign_in: String) -> Result<settings::AiView, String> {
    Ok(ai_sign_in_use_in(&state, &sign_in).await)
}

pub async fn ai_sign_in_use_in(state: &AppState, sign_in: &str) -> settings::AiView {
    let id = sign_in.to_string();
    let r = with_hub(state, |h| {
        let id = id.clone();
        async move { h.claude_use(&id).await }
    })
    .await;
    claude_answer(state, r).await
}

async fn claude_answer(state: &AppState, r: Result<serde_json::Value, String>) -> settings::AiView {
    let after = ai_helpers_in(state).await;
    match r {
        Ok(accounts) => {
            let headline = settings::claude_card(&accounts).map(|c| c.headline).unwrap_or_else(|| "Switched".into());
            after.with_notice(None, true, format!("{headline}."))
        }
        Err(why) => after.with_notice(None, false, why),
    }
}

/// "Pair a phone": the hub makes a 12-character code a phone types. Shown exactly as the hub gives it.
#[tauri::command]
async fn pair_phone_code(state: tauri::State<'_, AppState>) -> Result<settings::PairCode, String> {
    Ok(pair_phone_code_in(&state).await)
}

pub async fn pair_phone_code_in(state: &AppState) -> settings::PairCode {
    match with_hub_keep(state, |h| async move { h.relay_pairing_code().await }).await {
        Ok(v) => settings::pair_code(Ok(&v)),
        // The phone shows the hub's reason alone.
        Err(HubError::Refused { reason, .. }) if !reason.starts_with(hub::UNSAID_PREFIX) => settings::pair_code(Err(Some(reason))),
        Err(HubError::Refused { .. }) => settings::pair_code(Err(None)),
        Err(e) => settings::pair_code(Err(Some(e.to_string()))),
    }
}

// ------------------------------------------------------------------------------------- Camera check (ai_check.rs)
//
// The hub's plate-empty watch, Off/On per printer. Two hub routes and no others: the read, and the ONE-printer write.
// The whole-copy `PUT /v1/notification-prefs` is never sent (see `ai_check.rs`).

/// The section, read fresh when the screen opens. A hub without the route gets the "too old" sentence and no rows.
#[tauri::command]
async fn ai_check_view(state: tauri::State<'_, AppState>) -> Result<ai_check::View, String> {
    ai_check_view_in(&state).await
}

pub async fn ai_check_view_in(state: &AppState) -> Result<ai_check::View, String> {
    let prefs = match with_hub_keep(state, |h| async move { h.ai_check_prefs().await }).await {
        Ok(v) => v,
        Err(HubError::Refused { status, .. }) if ai_check::is_old_hub(status) => return Ok(ai_check::View::too_old()),
        Err(e) => return Err(e.to_string()),
    };
    let printers = with_hub(state, |h| async move { h.printers().await }).await?;
    Ok(ai_check::from_hub(&printers, &prefs))
}

/// Set ONE printer's switch. Answers with what the hub now says for it. A refusal that carries the hub's own sentence
/// ("No such printer.") is that sentence; a plain route-404 (no sentence, aiohttp's own) is an older hub without the
/// route, the same "too old" state as the read.
#[tauri::command]
async fn ai_check_set(state: tauri::State<'_, AppState>, printer_id: String, on: bool) -> Result<ai_check::SetOutcome, String> {
    ai_check_set_in(&state, &printer_id, on).await
}

pub async fn ai_check_set_in(state: &AppState, printer_id: &str, on: bool) -> Result<ai_check::SetOutcome, String> {
    let id = printer_id.to_string();
    match with_hub_keep(state, |h| {
        let id = id.clone();
        async move { h.ai_check_put(&id, on).await }
    })
    .await
    {
        Ok(v) => Ok(ai_check::SetOutcome { on: ai_check::is_on(&v, printer_id), unavailable: None }),
        Err(e) if hub::is_route_missing(&e) => Ok(ai_check::SetOutcome { on, unavailable: Some(ai_check::OLD_HUB.to_string()) }),
        Err(e) => Err(e.to_string()),
    }
}

// ------------------------------------------------------------------------------------- Chat
//
// A full Claude conversation on the hub (the phone's Chat tab). The decisions and the words are `chat.rs`; this is the part
// that carries them out. EVERY ROUTE USED IS UNDER `/v1/chat/`: nothing here can reach a printer, a queue or a file route,
// and a test drives every command through a fake hub and fails on any request outside that prefix (`chat_traffic`).

/// What chat remembers while the app runs. Only the open conversation's id and the unsent words are also kept on disk.
#[derive(Default)]
struct ChatState {
    /// The open conversation. None is a new one that has not been started: the hub makes it when the first message goes.
    selected: Option<String>,
    loaded: bool,
    tabs: Vec<(String, String)>,
    /// What the hub said of each conversation: its turns and its status.
    remote: std::collections::HashMap<String, (Vec<chat::Turn>, String)>,
    /// The message just sent and the reply just received, so neither waits on a second round trip and neither can vanish if
    /// reading the hub fails. Keyed by thread id; "" is the new conversation.
    tails: std::collections::HashMap<String, Vec<chat::Item>>,
    notes: std::collections::HashMap<String, String>,
    decided: chat::Decided,
    /// What came of each command proposal's "Do it" (`chat::CommandRun`), including a hub card waiting to be re-read.
    runs: chat::Runs,
    status_line: Option<String>,
    unavailable: Option<String>,
    /// The words of a message that is in flight: the saved draft keeps them until the hub has taken the turn.
    held: Option<String>,
    /// What is in the field now, as last saved. The field is emptied the moment a message is sent (as on the phone), so
    /// while a turn runs this is only what was typed SINCE; it must survive the send finishing, whichever way it ends.
    typed: String,
    /// The conversations this app is waiting on a turn in ("" is a new one not yet made). PER CONVERSATION: a long turn in one
    /// tab must not stop another tab from sending, refreshing or stopping.
    waiting: std::collections::HashSet<String>,
    /// The job the hub says is working on each conversation, and the reply text it has written so far (both only while running).
    jobs: std::collections::HashMap<String, String>,
    live: std::collections::HashMap<String, String>,
    local_n: u32,
    /// What an "Ask about ..." button opened this new conversation about, until the message that carries it has gone.
    subject: Option<chat::AskSubject>,
    /// Each conversation's newest `activity` block (its Owlka job cards ride in it), as last read.
    activity: std::collections::HashMap<String, serde_json::Value>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ChatScreen {
    pub tabs: Vec<chat::Tab>,
    pub selected: Option<String>,
    pub items: Vec<chat::Item>,
    /// A sentence about the conversation itself (could not be loaded, is gone, a turn still running), or None.
    pub note: Option<String>,
    pub status_line: Option<String>,
    /// Set instead of a conversation when chat cannot be shown (a hub too old to have it).
    pub unavailable: Option<String>,
    /// The words typed and not yet sent, kept between launches.
    pub draft: String,
    pub words: chat::Words,
    /// The chip above the field after an "Ask about ...": what the next message is about.
    pub subject: Option<chat::SubjectChip>,
    /// The assistant is working on the open conversation (the hub says so, or this app is waiting on it): show Stop.
    pub running: bool,
    /// Requests this conversation handed to Owlka, each a card with its five stages (`chat::job_cards`).
    pub owlka_jobs: Vec<chat::JobCard>,
    /// "1 request waiting for you": a button on the status line that jumps to that card. None when nothing waits.
    pub jobs_waiting: Option<String>,
}

const CHAT_THREAD_FILE: &str = "chat_thread";
const CHAT_DRAFT_FILE: &str = "chat_draft";

impl AppState {
    fn chat_path(&self, name: &str) -> Option<PathBuf> {
        self.chat_dir.as_ref().map(|d| d.join(name))
    }

    fn chat_write(&self, name: &str, text: &str) {
        let Some(p) = self.chat_path(name) else { return };
        if let Some(dir) = p.parent() {
            let _ = std::fs::create_dir_all(dir);
        }
        if text.is_empty() {
            let _ = std::fs::remove_file(&p);
        } else {
            // Best effort by design: failing to write the draft must never stop the message from going.
            let _ = std::fs::write(&p, text);
        }
    }

    fn chat_read(&self, name: &str) -> String {
        self.chat_path(name).and_then(|p| std::fs::read_to_string(p).ok()).unwrap_or_default()
    }

    /// THE CONVERSATION IS WRITTEN DOWN THE MOMENT IT IS KNOWN.
    fn chat_remember(&self, id: Option<&str>) {
        self.chat.lock().unwrap().selected = id.map(str::to_string);
        self.chat_write(CHAT_THREAD_FILE, id.unwrap_or(""));
    }

    fn chat_selected(&self) -> Option<String> {
        let mut c = self.chat.lock().unwrap();
        if !c.loaded {
            c.loaded = true;
            let saved = self.chat_read(CHAT_THREAD_FILE);
            let saved = saved.trim();
            if c.selected.is_none() && !saved.is_empty() {
                c.selected = Some(saved.to_string());
            }
        }
        c.selected.clone()
    }

    /// What the saved draft is: the held words (a message in flight) then whatever is typed since.
    fn chat_save_draft(&self, typed: &str) {
        let held = {
            let mut c = self.chat.lock().unwrap();
            c.typed = typed.to_string();
            c.held.clone()
        };
        let text = match held {
            Some(h) if !typed.is_empty() => format!("{h}\n{typed}"),
            Some(h) => h,
            None => typed.to_string(),
        };
        self.chat_write(CHAT_DRAFT_FILE, &text);
    }
}

fn chat_screen(state: &AppState) -> ChatScreen {
    let selected = state.chat_selected();
    let draft = state.chat_read(CHAT_DRAFT_FILE);
    let c = state.chat.lock().unwrap();
    let key = selected.clone().unwrap_or_default();
    let mut rows = match (&selected, c.remote.get(&key)) {
        (Some(id), Some((turns, status))) => chat::items_for_screen(turns, id, status),
        _ => vec![],
    };
    rows.extend(c.tails.get(&key).cloned().unwrap_or_default().into_iter().map(|i| (i, None)));
    let running = c.waiting.contains(&key) || c.remote.get(&key).map_or(false, |(_, st)| st == "running");
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0);
    let owlka_jobs = chat::job_cards(c.activity.get(&key), now, &chrono::Local);
    // The reply being written right now, as a trailing in-progress line.
    if running {
        if let Some(t) = c.live.get(&key) {
            rows.push((chat::Item::assistant(format!("live-{key}"), t.clone(), "progress"), None));
        }
    }
    ChatScreen {
        running,
        tabs: chat::strip(&c.tabs, selected.as_deref()),
        selected,
        items: chat::decorate_with(rows, &c.decided, &c.runs),
        note: c.notes.get(&key).cloned(),
        status_line: c.status_line.clone(),
        unavailable: c.unavailable.clone(),
        draft,
        words: chat::WORDS,
        subject: c.subject.as_ref().map(|s| s.chip()),
        owlka_jobs: owlka_jobs.clone(),
        jobs_waiting: chat::waiting_words(&owlka_jobs),
    }
}

/// `with_hub` with the wait the phone's chat calls get (its limits are clamped to a 900 s floor). A turn, an upload and a
/// delete can each legitimately take longer than the ordinary fifteen seconds.
async fn chat_call<T, F, Fut>(state: &AppState, f: F) -> Result<T, String>
where
    F: Fn(Hub) -> Fut,
    Fut: std::future::Future<Output = Result<T, HubError>>,
{
    with_hub(state, move |h| f(h.patient(assistant::FLOOR_WAIT))).await
}

enum ChatRead {
    Gone,
    Failed,
}

/// One conversation, every page joined. `resume` starts after the turns already held.
async fn chat_read_thread(state: &AppState, id: &str, resume: bool) -> Result<(Vec<chat::Turn>, String, Option<String>), ChatRead> {
    let held = if resume { state.chat.lock().unwrap().remote.get(id).map(|(t, _)| t.clone()) } else { None };
    let mut walk = chat::Walk::new(held);
    loop {
        let (q, tid) = (walk.query(), id.to_string());
        let page = chat_call(state, move |h| {
            let (q, tid) = (q.clone(), tid.clone());
            async move {
                match h.chat_thread_page(&tid, &q).await {
                    Ok(v) => Ok(Some(v)),
                    Err(e) if chat::conversation_gone(&e) => Ok(None),
                    Err(e) => Err(e),
                }
            }
        })
        .await
        .map_err(|_| ChatRead::Failed)?;
        let Some(page) = page else { return Err(ChatRead::Gone) };
        match walk.feed(&page) {
            Ok(chat::Step::Done) => {
                // The job cards ride on the thread's activity block: kept per conversation, drawn by `chat_screen`.
                if let Some(a) = walk.activity.take() {
                    state.chat.lock().unwrap().activity.insert(id.to_string(), a);
                }
                return Ok((walk.turns, walk.status, walk.job_id));
            }
            Ok(chat::Step::Next) => {}
            Err(_) => return Err(ChatRead::Failed),
        }
    }
}

/// The list of conversations. Never throws and never blanks what is shown: a list that cannot be read leaves the tabs as they were.
async fn chat_load_conversations(state: &AppState) {
    let got = chat_call(state, |h| async move {
        match h.chat_threads().await {
            Ok(v) => Ok(Some(v)),
            Err(e) if hub::is_route_missing(&e) => Ok(None),
            Err(e) => Err(e),
        }
    })
    .await;
    match got {
        Ok(None) => state.chat.lock().unwrap().unavailable = Some(chat::OLD_HUB.to_string()),
        Ok(Some(raw)) => {
            let selected = state.chat_selected();
            let tabs = chat::tabs_from_hub(&raw, selected.as_deref());
            let gone = {
                let mut c = state.chat.lock().unwrap();
                c.unavailable = None;
                if c.status_line.as_deref().map_or(false, |l| l.starts_with(chat::CANT_LIST)) {
                    c.status_line = None;
                }
                c.tabs = tabs.iter().map(|t| (t.thread_id.clone(), t.label.clone())).collect();
                match &selected {
                    Some(s) => !tabs.iter().any(|t| &t.thread_id == s) && !c.waiting.contains(s) && c.tails.get(s).map_or(true, |t| t.is_empty()),
                    None => false,
                }
            };
            if gone {
                chat_gone_selected(state, &selected.unwrap());
            }
        }
        // The list could not be read (the hub stopped, its Mac asleep): the tabs stay as they were, and the screen SAYS
        // why, rather than showing an empty chat with no reason. Cleared by the next read that works.
        Err(why) => {
            let mut c = state.chat.lock().unwrap();
            if c.status_line.is_none() || c.status_line.as_deref().map_or(false, |l| l.starts_with(chat::CANT_LIST)) {
                c.status_line = Some(chat::cant_list_words(&why));
            }
        }
    }
}

fn chat_gone_selected(state: &AppState, id: &str) {
    {
        let mut c = state.chat.lock().unwrap();
        c.remote.remove(id);
        c.tails.remove(id);
        c.notes.remove(id);
        c.notes.insert(String::new(), chat::GONE_NOTE.to_string());
    }
    if state.chat.lock().unwrap().selected.as_deref() == Some(id) {
        state.chat_remember(None);
    }
}

/// Keeps one read of a conversation: its turns, its status, and (only while it is running) the job working on it.
fn chat_store_read(state: &AppState, id: &str, turns: Vec<chat::Turn>, status: String, job: Option<String>) {
    let mut c = state.chat.lock().unwrap();
    match (&job, status.as_str()) {
        (Some(j), "running") => {
            c.jobs.insert(id.to_string(), j.clone());
        }
        _ => {
            c.jobs.remove(id);
            c.live.remove(id);
        }
    }
    c.remote.insert(id.to_string(), (turns, status));
    c.tails.remove(id);
}

/// Remembers (or forgets) the reply text a running job has written so far. An older hub never sends it.
fn chat_set_live(state: &AppState, thread: &str, text: Option<String>) {
    let mut c = state.chat.lock().unwrap();
    match text {
        Some(t) => c.live.insert(thread.to_string(), t),
        None => c.live.remove(thread),
    };
}

/// Reads the open conversation back from the hub. How a conversation survives the app being closed, and how an answer that
/// arrived while the screen was elsewhere appears. A read that fails leaves the screen as it was. While this app is itself
/// waiting on a send, that wait does the reading (`chat_wait_for_answer`).
async fn chat_refresh(state: &AppState) {
    // Only the conversation being waited on is read by that wait; any other one is read here.
    if let Some(id) = state.chat_selected() {
        if state.chat.lock().unwrap().waiting.contains(&id) {
            return;
        }
    }
    chat_refresh_now(state).await;
}

async fn chat_refresh_now(state: &AppState) {
    let Some(id) = state.chat_selected() else { return };
    match chat_read_thread(state, &id, true).await {
        Ok((turns, status, job)) => {
            let note = match status.as_str() {
                "running" => Some(chat::STILL_WORKING.to_string()),
                "interrupted" => Some(chat::CUT_OFF.to_string()),
                _ => None,
            };
            let running = status == "running";
            chat_store_read(state, &id, turns, status, job.clone());
            {
                let mut c = state.chat.lock().unwrap();
                match note {
                    Some(n) => c.notes.insert(id.clone(), n),
                    None => c.notes.remove(&id),
                };
            }
            // RE-ATTACH: a conversation still working (the app was closed, or another device asked) shows the reply written so far.
            if let (true, Some(j)) = (running, job) {
                let polled = chat_call(state, move |h| {
                    let j = j.clone();
                    async move {
                        match h.chat_job(&j).await {
                            Ok(v) => Ok(Some(v)),
                            Err(HubError::Refused { status: 404, .. }) => Ok(None),
                            Err(e) => Err(e),
                        }
                    }
                })
                .await;
                if let Ok(v) = polled {
                    chat_set_live(state, &id, v.as_ref().and_then(chat::job_live_text));
                }
            }
        }
        Err(ChatRead::Gone) => {
            chat_gone_selected(state, &id);
            chat_load_conversations(state).await;
        }
        Err(ChatRead::Failed) => {
            let mut c = state.chat.lock().unwrap();
            let empty = c.remote.get(&id).map_or(true, |(t, _)| t.is_empty()) && c.tails.get(&id).map_or(true, |t| t.is_empty());
            if empty {
                c.notes.insert(id, chat::COULD_NOT_LOAD.to_string());
            }
        }
    }
}

/// Opening the Chat screen: the list, then the conversation on screen.
#[tauri::command]
async fn chat_open(state: tauri::State<'_, AppState>) -> Result<ChatScreen, String> {
    Ok(chat_open_in(&state).await)
}

pub async fn chat_open_in(state: &AppState) -> ChatScreen {
    chat_load_conversations(state).await;
    chat_refresh(state).await;
    chat_screen(state)
}

/// Looks again at the hub without changing what is open. Called on a timer by the screen.
#[tauri::command]
async fn chat_reload(state: tauri::State<'_, AppState>) -> Result<ChatScreen, String> {
    Ok(chat_open_in(&state).await)
}

/// "Ask about this printer / this file" from another screen: a NEW conversation with the subject on the chip, as on the
/// phone (the one that was open is untouched, one tab away). A subject that cannot be stated opens nothing new.
#[tauri::command]
async fn chat_ask_about(state: tauri::State<'_, AppState>, subject: chat::AskSubject) -> Result<ChatScreen, String> {
    chat_ask_about_in(&state, subject).await
}

pub async fn chat_ask_about_in(state: &AppState, subject: chat::AskSubject) -> Result<ChatScreen, String> {
    let Some(subject) = subject.checked() else {
        return Err("There is nothing to say what that question is about, so Chat was not opened on it.".to_string());
    };
    let _ = chat_select_in(state, None).await;
    state.chat.lock().unwrap().subject = Some(subject);
    Ok(chat_screen(state))
}

/// The x on the chip: the next message is about nothing in particular.
#[tauri::command]
fn chat_clear_subject(state: tauri::State<'_, AppState>) -> ChatScreen {
    state.chat.lock().unwrap().subject = None;
    chat_screen(&state)
}

/// Opens a conversation, or (None) the new one. The draft stays where it is: it is one message in progress.
#[tauri::command]
async fn chat_select(state: tauri::State<'_, AppState>, thread_id: Option<String>) -> Result<ChatScreen, String> {
    Ok(chat_select_in(&state, thread_id).await)
}

pub async fn chat_select_in(state: &AppState, thread_id: Option<String>) -> ChatScreen {
    let thread_id = thread_id.filter(|t| !t.is_empty());
    if state.chat_selected() != thread_id {
        state.chat_remember(thread_id.as_deref());
        let mut c = state.chat.lock().unwrap();
        c.status_line = None;
        c.notes.remove("");
        c.tails.remove("");
        // An "Ask about ..." subject belongs to the new conversation it opened; moving to another one drops it.
        c.subject = None;
    }
    chat_refresh(state).await;
    chat_screen(state)
}

/// Forgets one conversation, on the hub too. The hub says no (in words) while a turn is running in it; that sentence is shown
/// and the conversation stays.
#[tauri::command]
async fn chat_delete(state: tauri::State<'_, AppState>, thread_id: String) -> Result<ChatScreen, String> {
    Ok(chat_delete_in(&state, &thread_id).await)
}

pub async fn chat_delete_in(state: &AppState, thread_id: &str) -> ChatScreen {
    let tid = thread_id.to_string();
    let r = chat_call(state, move |h| {
        let tid = tid.clone();
        async move {
            match h.chat_thread_delete(&tid).await {
                Ok(()) => Ok(()),
                Err(e) if chat::conversation_gone(&e) => Ok(()), // already gone: the same outcome
                Err(e) => Err(e),
            }
        }
    })
    .await;
    let key = state.chat_selected().unwrap_or_default();
    match r {
        Err(why) => {
            let words = if why.trim().is_empty() { chat::DELETE_FAILED.to_string() } else { why };
            state.chat.lock().unwrap().notes.insert(key, words);
            return chat_screen(state);
        }
        Ok(()) => {
            {
                let mut c = state.chat.lock().unwrap();
                c.tabs.retain(|(id, _)| id != thread_id);
                c.remote.remove(thread_id);
                c.tails.remove(thread_id);
                c.notes.remove(thread_id);
            }
            if state.chat_selected().as_deref() == Some(thread_id) {
                state.chat_remember(None);
            }
            chat_load_conversations(state).await;
        }
    }
    chat_screen(state)
}

/// The webview keeps the draft here as it is typed, so an app that is closed does not lose it.
#[tauri::command]
fn chat_draft_save(state: tauri::State<'_, AppState>, text: String) -> Result<(), String> {
    state.chat_save_draft(&text);
    Ok(())
}

/// The size check, BEFORE the webview reads the file: an over-limit file is refused with the hub's own sentence and never loaded.
#[tauri::command]
fn chat_check_attachment(size_bytes: usize, name: Option<String>) -> Option<String> {
    chat::check_declared_named(size_bytes, name.as_deref().unwrap_or("")).err()
}

/// A picture on an assistant line, as a `data:` URL. Read-only, pieces of at most `IMAGE_PIECE` bytes, all under `/v1/chat/`.
/// The hub's refusal or a broken piece is an Err: the screen then says "picture unavailable".
#[tauri::command]
async fn chat_image(state: tauri::State<'_, AppState>, thread_id: String, attachment_id: String) -> Result<String, String> {
    chat_image_in(&state, &thread_id, &attachment_id).await
}

pub async fn chat_image_in(state: &AppState, thread_id: &str, attachment_id: &str) -> Result<String, String> {
    let mut walk = chat::ImageWalk::default();
    for _ in 0..200 {
        let (q, t, a) = (walk.query(), thread_id.to_string(), attachment_id.to_string());
        let page = chat_call(state, move |h| {
            let (q, t, a) = (q.clone(), t.clone(), a.clone());
            async move { h.chat_attachment_piece(&t, &a, &q).await }
        })
        .await?;
        if walk.feed(&page)? {
            return Ok(walk.data_url());
        }
    }
    Err("picture unavailable".into())
}

// ------------------------------------------------------------------------------------------------ files in Chat, both ways
//
// AGENT TO MAC: a picture or file the assistant showed (`show_file`) is fetched through the conversation's own attachment
// route into this app's cache, then opened in its own app (Preview for a picture or PDF), saved where he chooses, shared
// with the system Share menu, or shown in Finder. MAC TO AGENT: files picked with the system Open panel or dropped on the
// window while Chat is open are staged by PATH and sent from disk in pieces (`UploadFrom::Disk`), any kind, up to 4 GB.
// THREAT MODEL: accidents (a click that runs a script the assistant showed; a 2 GB video read whole into the webview).

/// TRUE while the Chat screen is open: a drop on the window is then for the message being written, not "add a model to
/// the Library" (`desktop_shell::on_drop`).
pub static CHAT_TAKES_DROPS: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

#[tauri::command]
fn chat_takes_drops(on: bool) -> Result<(), String> {
    CHAT_TAKES_DROPS.store(on, std::sync::atomic::Ordering::SeqCst);
    Ok(())
}

/// The system Open panel, any kind of file (or photos and videos only), several at once. Nothing is read: the files are
/// staged by path and checked for size; an empty list when he cancels.
#[tauri::command]
async fn chat_pick_files(pictures: bool) -> Result<chat::StagedFiles, String> {
    let mut d = rfd::AsyncFileDialog::new().set_title(if pictures { "Add a photo or video" } else { "Attach files" });
    if pictures {
        d = d.add_filter("Photos and videos", &["png", "jpg", "jpeg", "heic", "heif", "gif", "webp", "tif", "tiff", "bmp", "mov", "mp4", "m4v"]);
    }
    let picked = d.pick_files().await.unwrap_or_default();
    let paths: Vec<std::path::PathBuf> = picked.iter().map(|f| f.path().to_path_buf()).collect();
    Ok(chat::stage_paths(&paths))
}

fn chat_cache_dir<R: tauri::Runtime>(app: &tauri::AppHandle<R>) -> Result<std::path::PathBuf, String> {
    use tauri::Manager;
    app.path().app_cache_dir().map_err(|_| "This computer has no place to keep the file.".to_string())
}

/// A shown file on this computer, fetched once (read-only, pieces under `/v1/chat/`) and kept in the app's cache. Written
/// to a `.part` file and renamed only when whole, so a half-fetched file is never opened.
pub async fn chat_file_local_in(state: &AppState, cache: &std::path::Path, thread_id: &str, attachment_id: &str, name: &str) -> Result<std::path::PathBuf, String> {
    let dest = chat::shown_local_path(cache, thread_id, attachment_id, name);
    if std::fs::metadata(&dest).map(|m| m.is_file() && m.len() > 0).unwrap_or(false) {
        return Ok(dest);
    }
    let folder = dest.parent().ok_or("That file could not be kept on this computer.")?.to_path_buf();
    std::fs::create_dir_all(&folder).map_err(|_| "That file could not be kept on this computer.".to_string())?;
    // One temporary name per fetch: two clicks on the same file (Open, then Share) never write into each other.
    let part = folder.join(format!(".part-{:016x}", rand::random::<u64>()));
    let mut out = std::fs::File::create(&part).map_err(|_| "That file could not be kept on this computer.".to_string())?;
    let mut walk = chat::FileWalk::default();
    let unavailable = "That file is not available from the hub.".to_string();
    for _ in 0..(chat::SHOWN_FETCH_MAX_BYTES as usize / chat::IMAGE_PIECE + 2) {
        let (q, t, a) = (walk.query(), thread_id.to_string(), attachment_id.to_string());
        let page = chat_call(state, move |h| {
            let (q, t, a) = (q.clone(), t.clone(), a.clone());
            async move { h.chat_attachment_piece(&t, &a, &q).await }
        })
        .await
        .map_err(|_| unavailable.clone());
        let step = page.and_then(|p| walk.feed(&p));
        let (bytes, done) = match step {
            Ok(x) => x,
            Err(why) => {
                let _ = std::fs::remove_file(&part);
                return Err(why);
            }
        };
        use std::io::Write;
        if out.write_all(&bytes).is_err() {
            let _ = std::fs::remove_file(&part);
            return Err("That file could not be kept on this computer.".into());
        }
        if done {
            drop(out);
            std::fs::rename(&part, &dest).map_err(|_| "That file could not be kept on this computer.".to_string())?;
            return Ok(dest);
        }
    }
    let _ = std::fs::remove_file(&part);
    Err(unavailable)
}

/// Click on a shown picture or file: it opens in its own app (Preview for a picture or a PDF). Anything that would RUN
/// when opened (an app, a script, an installer) is shown in Finder instead (`chat::opening_would_run`).
#[tauri::command]
async fn chat_file_open<R: tauri::Runtime>(app: tauri::AppHandle<R>, state: tauri::State<'_, AppState>, thread_id: String, attachment_id: String, name: String) -> Result<(), String> {
    let path = chat_file_local_in(&state, &chat_cache_dir(&app)?, &thread_id, &attachment_id, &name).await?;
    open_on_this_computer(&path, chat::opening_would_run(&name))
}

/// "Show in Finder".
#[tauri::command]
async fn chat_file_reveal<R: tauri::Runtime>(app: tauri::AppHandle<R>, state: tauri::State<'_, AppState>, thread_id: String, attachment_id: String, name: String) -> Result<(), String> {
    let path = chat_file_local_in(&state, &chat_cache_dir(&app)?, &thread_id, &attachment_id, &name).await?;
    open_on_this_computer(&path, true)
}

fn open_on_this_computer(path: &std::path::Path, reveal_only: bool) -> Result<(), String> {
    #[cfg(target_os = "macos")]
    let mut cmd = {
        let mut c = std::process::Command::new("/usr/bin/open");
        if reveal_only {
            c.arg("-R");
        }
        c
    };
    #[cfg(target_os = "windows")]
    let mut cmd = {
        let mut c = std::process::Command::new("explorer");
        if reveal_only {
            c.arg("/select,");
        }
        c
    };
    #[cfg(not(any(target_os = "macos", target_os = "windows")))]
    let mut cmd = {
        let _ = reveal_only;
        std::process::Command::new("xdg-open")
    };
    cmd.arg(path).spawn().map(|_| ()).map_err(|e| format!("That file could not be opened: {e}"))
}

/// "Save As…": the system Save panel, named as the assistant named it. Returns where it was saved; None when cancelled.
#[tauri::command]
async fn chat_file_save<R: tauri::Runtime>(app: tauri::AppHandle<R>, state: tauri::State<'_, AppState>, thread_id: String, attachment_id: String, name: String) -> Result<Option<String>, String> {
    let path = chat_file_local_in(&state, &chat_cache_dir(&app)?, &thread_id, &attachment_id, &name).await?;
    let Some(to) = rfd::AsyncFileDialog::new().set_title("Save As").set_file_name(chat::safe_file_name(&name)).save_file().await else {
        return Ok(None);
    };
    let to = to.path().to_path_buf();
    std::fs::copy(&path, &to).map_err(|e| format!("It could not be saved there: {e}"))?;
    Ok(Some(to.to_string_lossy().into_owned()))
}

/// "Share…": the system Share menu (AirDrop, Mail, Messages, Notes...) for the file, shown where he clicked (`x`, `y`:
/// window points from the top left).
#[tauri::command]
async fn chat_file_share<R: tauri::Runtime>(app: tauri::AppHandle<R>, window: tauri::WebviewWindow<R>, state: tauri::State<'_, AppState>, thread_id: String, attachment_id: String, name: String, x: f64, y: f64) -> Result<(), String> {
    let path = chat_file_local_in(&state, &chat_cache_dir(&app)?, &thread_id, &attachment_id, &name).await?;
    #[cfg(target_os = "macos")]
    {
        let (tx, rx) = std::sync::mpsc::channel();
        let w = window.clone();
        window
            .run_on_main_thread(move || {
                let r = match w.ns_view() {
                    // A panic on the main thread would take the app down: it becomes "could not be shown" instead.
                    Ok(view) => std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| mac_share::show_share_picker(view, &path, x, y)))
                        .unwrap_or_else(|_| Err("The Share menu could not be shown.".to_string())),
                    Err(_) => Err("The Share menu could not be shown.".to_string()),
                };
                let _ = tx.send(r);
            })
            .map_err(|_| "The Share menu could not be shown.".to_string())?;
        tauri::async_runtime::spawn_blocking(move || rx.recv_timeout(std::time::Duration::from_secs(10)))
            .await
            .map_err(|_| "The Share menu could not be shown.".to_string())?
            .unwrap_or_else(|_| Err("The Share menu could not be shown.".to_string()))
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = (window, x, y);
        open_on_this_computer(&path, true)
    }
}

/// A file or photo the customer picked. Either the webview read it (`data_b64`, small files only), or it was picked or
/// dropped on this computer and comes by its `path`: then it is read from disk a piece at a time, up to 4 GB.
#[derive(Debug, Clone, Default, serde::Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ChatAttachmentIn {
    pub name: String,
    #[serde(default)]
    pub data_b64: String,
    #[serde(default)]
    pub path: Option<String>,
}

/// Where an upload's bytes come from: already in memory, or a file on disk read one piece at a time.
#[derive(Clone)]
enum UploadFrom {
    Bytes(Arc<Vec<u8>>),
    Disk(std::path::PathBuf, u64),
}

impl UploadFrom {
    fn len(&self) -> u64 {
        match self {
            UploadFrom::Bytes(b) => b.len() as u64,
            UploadFrom::Disk(_, n) => *n,
        }
    }
    /// Bytes `[off, off + n)`. A file is opened and read for this piece only, off the async threads.
    async fn piece(&self, off: u64, n: usize) -> Result<Vec<u8>, String> {
        match self {
            UploadFrom::Bytes(b) => Ok(b[off as usize..(off as usize + n).min(b.len())].to_vec()),
            UploadFrom::Disk(path, _) => {
                let path = path.clone();
                tauri::async_runtime::spawn_blocking(move || -> Result<Vec<u8>, String> {
                    use std::io::{Read, Seek, SeekFrom};
                    let mut f = std::fs::File::open(&path).map_err(|_| "That file could not be read on this computer.".to_string())?;
                    f.seek(SeekFrom::Start(off)).map_err(|_| "That file could not be read on this computer.".to_string())?;
                    let mut buf = Vec::with_capacity(n);
                    f.take(n as u64).read_to_end(&mut buf).map_err(|_| "That file could not be read on this computer.".to_string())?;
                    if buf.len() != n {
                        return Err("That file changed while it was being sent, so it was not sent.".to_string());
                    }
                    Ok(buf)
                })
                .await
                .unwrap_or_else(|_| Err("That file could not be read on this computer.".to_string()))
            }
        }
    }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SendOutcome {
    pub status: chat::SendStatus,
    /// TRUE WHENEVER THE HUB DID NOT TAKE THE MESSAGE. The screen puts the words back in the field and does not clear them.
    pub keep_text: bool,
    pub failure: Option<String>,
    pub screen: ChatScreen,
}

/// Sends what was typed. Three outcomes for the words and no fourth: the hub took them (the field may empty), or it did not
/// (`keep_text`, with the reason). Nothing here can mean "probably went".
#[tauri::command]
async fn chat_send(
    state: tauri::State<'_, AppState>,
    message: String,
    attachment: Option<ChatAttachmentIn>,
    attachments: Option<Vec<ChatAttachmentIn>>,
) -> Result<SendOutcome, String> {
    // SEVERAL FILES ON ONE MESSAGE: `attachment` alone is the one-file send it always was; `attachments` adds more. Both
    // are sent as one message.
    let all: Vec<ChatAttachmentIn> = attachment.into_iter().chain(attachments.unwrap_or_default()).collect();
    Ok(chat_send_many(&state, message, all).await)
}

pub async fn chat_send_in(state: &AppState, message: String, attachment: Option<ChatAttachmentIn>) -> SendOutcome {
    chat_send_with(state, message, attachment).await
}

pub async fn chat_send_with(state: &AppState, message: String, attachment: Option<ChatAttachmentIn>) -> SendOutcome {
    chat_send_many(state, message, attachment.into_iter().collect()).await
}

pub async fn chat_send_many(
    state: &AppState,
    message: String,
    attachment: Vec<ChatAttachmentIn>,
) -> SendOutcome {
    // A message said while another is still being waited on is a FOLLOW-UP: the hub feeds it into the running turn (same job),
    // so it is sent and returns at once, and the wait already under way carries on to the answer.
    let key = state.chat_selected().unwrap_or_default();
    let follow_up = {
        let mut c = state.chat.lock().unwrap();
        // Only a wait on THIS conversation makes it a follow-up (a new one, "", is never waited on yet).
        let was = !key.is_empty() && c.waiting.contains(&key);
        c.waiting.insert(key.clone());
        was
    };
    let mut out = chat_send_inner(state, message, attachment, follow_up).await;
    if !follow_up {
        state.chat.lock().unwrap().waiting.remove(&key);
        // The screen in the outcome was drawn while this send still counted as waiting, so a message that did NOT go showed
        // the working dot and a Stop button for nothing. Drawn again now the wait is over.
        out.screen = chat_screen(state);
    }
    out
}

fn chat_not_sent(state: &AppState, why: &str) -> SendOutcome {
    let words = chat::not_sent_words(why);
    state.chat.lock().unwrap().status_line = Some(words.clone());
    SendOutcome { status: chat::SendStatus::NotSent, keep_text: true, failure: Some(words), screen: chat_screen(state) }
}

enum Poll {
    Job(serde_json::Value),
    Missing,
}

enum Ended {
    Reply(chat::Reply),
    Interrupted,
    Pending,
}

/// Uploads (if there is a file) and says the turn. Ok(None) means the hub no longer has this conversation.
async fn chat_begin_turn(
    state: &AppState,
    thread: &str,
    words: &str,
    upload: &[(String, UploadFrom)],
    hub_path: Option<&str>,
) -> Result<Option<serde_json::Value>, String> {
    let mut ids: Vec<String> = Vec::new();
    for (name, data) in upload {
        let (t, body) = (thread.to_string(), chat::begin_body(name, data.len() as usize));
        let begun = chat_call(state, move |h| {
            let (t, body) = (t.clone(), body.clone());
            async move {
                match h.chat_attachment_begin(&t, body).await {
                    Ok(v) => Ok(Some(v)),
                    Err(e) if chat::conversation_gone(&e) => Ok(None),
                    Err(e) => Err(e),
                }
            }
        })
        .await?;
        let Some(begun) = begun else { return Ok(None) };
        // The hub's `max_bytes` for THIS caller and file is the authority (a video is owner-only): nothing is sent past it.
        if let Some(why) = chat::over_hub_limit(data.len() as usize, &begun) {
            return Err(why);
        }
        let aid = begun
            .get("attachment_id")
            .and_then(|a| a.as_str())
            .ok_or("The hub did not say where it was keeping that file, so it was not sent.")?
            .to_string();
        let step = chat::chunk_step(begun.get("chunk_bytes").and_then(|c| c.as_u64()));
        let (total, mut off, mut index) = (data.len(), 0u64, 0usize);
        while off < total {
            let n = (step as u64).min(total - off) as usize;
            let piece = data.piece(off, n).await?;
            off += n as u64;
            let (t, a, body) = (thread.to_string(), aid.clone(), chat::chunk_body(index, &piece));
            index += 1;
            chat_call(state, move |h| {
                let (t, a, body) = (t.clone(), a.clone(), body.clone());
                async move { h.chat_attachment_chunk(&t, &a, body).await }
            })
            .await?;
        }
        let (t, a) = (thread.to_string(), aid.clone());
        chat_call(state, move |h| {
            let (t, a) = (t.clone(), a.clone());
            async move { h.chat_attachment_complete(&t, &a).await }
        })
        .await?;
        ids.push(aid);
    }
    let body = match (ids.as_slice(), hub_path) {
        ([], Some(path)) => chat::turn_body_for_file(words, path),
        ([], None) => chat::turn_body(words, None),
        ([one], _) => chat::turn_body(words, Some(one)),
        (many, _) => chat::turn_body_files(words, many),
    };
    let (t, body) = (thread.to_string(), body);
    chat_call(state, move |h| {
        let (t, body) = (t.clone(), body.clone());
        async move {
            match h.chat_turn(&t, body).await {
                Ok(v) => Ok(Some(v)),
                Err(e) if chat::conversation_gone(&e) => Ok(None),
                Err(e) => Err(e),
            }
        }
    })
    .await
}

async fn chat_make_thread(state: &AppState) -> Result<String, String> {
    let made = chat_call(state, |h| async move { h.chat_thread_create().await }).await?;
    let id = made
        .get("thread_id")
        .and_then(|t| t.as_str())
        .filter(|t| !t.is_empty())
        .ok_or("The hub did not say which conversation it made.")?
        .to_string();
    // Written down NOW, before the turn is sent: if the send then fails the retry goes to the same conversation.
    state.chat_remember(Some(&id));
    Ok(id)
}

async fn chat_send_inner(
    state: &AppState,
    message: String,
    attachment: Vec<ChatAttachmentIn>,
    follow_up: bool,
) -> SendOutcome {
    let words = message.trim().to_string();
    if words.is_empty() {
        return chat_not_sent(state, "Type a message first.");
    }
    // THE SIZE IS CHECKED BEFORE THE BYTES ARE EXPANDED, and again once they are.
    if attachment.len() > chat::MAX_FILES {
        return chat_not_sent(state, &chat::too_many_files(attachment.len()));
    }
    let mut upload: Vec<(String, UploadFrom)> = Vec::new();
    for a in attachment {
        if let Some(path) = a.path.as_deref().filter(|p| !p.trim().is_empty()) {
            // PICKED OR DROPPED ON THIS COMPUTER: checked now (it may have changed since it was staged), sent from disk.
            let path = std::path::PathBuf::from(path);
            let name = if a.name.trim().is_empty() { path.file_name().and_then(|n| n.to_str()).unwrap_or("attachment").to_string() } else { a.name.trim().to_string() };
            let len = match std::fs::metadata(&path) {
                Ok(m) if m.is_file() => m.len(),
                _ => return chat_not_sent(state, &format!("{name} could not be read on this computer.")),
            };
            if let Err(why) = chat::check_path_size(&name, len) {
                return chat_not_sent(state, &why);
            }
            upload.push((name, UploadFrom::Disk(path, len)));
            continue;
        }
        if let Err(why) = chat::check_declared_named(chat::decoded_len(&a.data_b64), &a.name) {
            return chat_not_sent(state, &why);
        }
        use base64::Engine;
        let Ok(bytes) = base64::engine::general_purpose::STANDARD.decode(a.data_b64.trim()) else {
            return chat_not_sent(state, "That file could not be read.");
        };
        if let Err(why) = chat::check_declared_named(bytes.len(), &a.name) {
            return chat_not_sent(state, &why);
        }
        let name = a.name.trim();
        upload.push((if name.is_empty() { "attachment".to_string() } else { name.to_string() }, UploadFrom::Bytes(Arc::new(bytes))));
    }

    // AN "ASK ABOUT ..." SUBJECT rides on this message: a printer leads the words, a file on the hub goes as the attachment.
    // It stays on the chip until the hub has taken the turn, so a message that did not go keeps it for the retry.
    let subject = state.chat.lock().unwrap().subject.clone();
    if !upload.is_empty() && subject.as_ref().and_then(|s| s.hub_path()).is_some() {
        return chat_not_sent(state, chat::ONE_FILE_AT_A_TIME);
    }
    let sent_words = subject.as_ref().map(|s| s.message(&words)).unwrap_or_else(|| words.clone());
    let hub_path = subject.as_ref().and_then(|s| s.hub_path()).map(str::to_string);

    // The words are on disk until the hub has taken the turn: an app ended mid-send does not lose them.
    {
        let mut c = state.chat.lock().unwrap();
        c.held = Some(words.clone());
        c.typed = String::new();          // the webview empties the field as the message goes
    }
    state.chat_write(CHAT_DRAFT_FILE, &words);
    state.chat.lock().unwrap().status_line = None;

    let started_on = state.chat_selected();
    let begun: Result<(String, serde_json::Value), String> = async {
        if let Some(existing) = started_on.clone() {
            if let Some(t) = chat_begin_turn(state, &existing, &sent_words, &upload, hub_path.as_deref()).await? {
                return Ok((existing, t));
            }
            // The hub no longer has it (pruned, deleted): ask in a fresh conversation rather than refuse for a reason the
            // customer cannot do anything about.
        }
        let id = chat_make_thread(state).await?;
        match chat_begin_turn(state, &id, &sent_words, &upload, hub_path.as_deref()).await? {
            Some(t) => Ok((id, t)),
            None => Err("The hub lost that conversation straight away.".to_string()),
        }
    }
    .await;

    let (thread, ticket) = match begun {
        Ok(x) => x,
        Err(why) => {
            // NOT SENT. The words stay in the saved draft and come back to the field.
            // Anything typed while it was trying goes after the message, in the field and on disk.
            let typed = {
                let mut c = state.chat.lock().unwrap();
                c.held = None;
                std::mem::take(&mut c.typed)
            };
            let back = if typed.is_empty() { words.clone() } else { format!("{words}\n{typed}") };
            state.chat.lock().unwrap().typed = back.clone();
            state.chat_write(CHAT_DRAFT_FILE, &back);
            return chat_not_sent(state, &why);
        }
    };

    // FROM HERE THE MESSAGE IS ON THE HUB. Nothing below may report it as "not sent".
    let local = {
        let mut c = state.chat.lock().unwrap();
        c.held = None;
        c.subject = None;
        c.local_n += 1;
        c.local_n
    };
    // The message is on the hub; what stays in the draft is only what was typed since (never nothing by default: the user may have
    // started the next message while this one was being answered).
    let typed_since = state.chat.lock().unwrap().typed.clone();
    state.chat_write(CHAT_DRAFT_FILE, &typed_since);
    if started_on.as_deref() != Some(thread.as_str()) {
        let mut c = state.chat.lock().unwrap();
        c.tails.remove("");
        c.notes.remove("");
    }
    let attached = (!upload.is_empty())
        .then(|| upload.iter().map(|(n, _)| n.clone()).collect::<Vec<_>>().join(", "))
        .or_else(|| subject.as_ref().and_then(|s| s.attached_name()));
    state.chat.lock().unwrap().tails.entry(thread.clone()).or_default().push(chat::Item::customer(format!("local{local}"), words.clone(), attached));

    if follow_up {
        // The hub took it into the running turn; the first send's wait delivers the answer.
        state.chat.lock().unwrap().status_line = None;
        return SendOutcome { status: chat::SendStatus::Added, keep_text: false, failure: None, screen: chat_screen(state) };
    }
    // A conversation made by this send is waited on under its own id from here.
    state.chat.lock().unwrap().waiting.insert(thread.clone());
    let ended = chat_wait_for_answer(state, &thread, ticket.get("job_id").and_then(|j| j.as_str())).await;
    state.chat.lock().unwrap().waiting.remove(&thread);
    let status = match ended {
        Ended::Reply(r) => {
            let (text, tone, status) = match r {
                chat::Reply::Answer(t) | chat::Reply::Question(t) => (t, "answer", chat::SendStatus::Answered),
                chat::Reply::Refused(t) => (t, "problem", chat::SendStatus::CouldNotAnswer),
            };
            state.chat.lock().unwrap().tails.entry(thread.clone()).or_default().push(chat::Item::assistant(format!("local{local}r"), text, tone));
            status
        }
        Ended::Interrupted => chat::SendStatus::CutOff,
        Ended::Pending => chat::SendStatus::Waiting,
    };

    // Read the conversation back: it carries the work the assistant did, and (after a lost wait) a turn that did go.
    let still_here = state.chat_selected().as_deref() == Some(thread.as_str());
    if still_here {
        chat_refresh_now(state).await;
    }
    chat_set_live(state, &thread, None);
    let mut status = status;
    {
        let c = state.chat.lock().unwrap();
        let last_is_assistant = c.remote.get(&thread).and_then(|(t, _)| t.last()).map_or(false, |t| t.role == "assistant");
        if status == chat::SendStatus::Waiting && last_is_assistant && c.tails.get(&thread).map_or(true, |t| t.is_empty()) {
            status = chat::SendStatus::Answered; // "not back yet" is only true until it is back: the read found the answer
        }
    }
    {
        let mut c = state.chat.lock().unwrap();
        let has_note = c.notes.contains_key(&thread);
        c.status_line = chat::status_words(status, has_note).map(str::to_string);
    }
    chat_load_conversations(state).await;
    SendOutcome { status, keep_text: false, failure: None, screen: chat_screen(state) }
}

/// Polls the job rather than holding one request open: a turn is a loop of model calls and can run for an hour or more, so
/// there is NO give-up time: it ends when the job does. JOBS LIVE IN THE HUB'S MEMORY ONLY, so after a restart a job is a 404,
/// which is ordinary: the conversation is read again, and if it is still running its own `job_id` names the job to follow
/// (otherwise the answer, or the fact that the turn was cut off, is read from the transcript). While waiting, the transcript
/// is re-read about every other poll so the steps and interim text appear, and the reply written so far is kept for the screen.
async fn chat_wait_for_answer(state: &AppState, thread: &str, job: Option<&str>) -> Ended {
    let Some(first) = job.map(str::to_string) else { return Ended::Pending };
    let every = state.chat_poll;
    let mut job = Some(first);
    let mut tick = 0u32;
    loop {
        if let Some(j) = job.clone() {
            let polled = chat_call(state, move |h| {
                let j = j.clone();
                async move {
                    match h.chat_job(&j).await {
                        Ok(v) => Ok(Poll::Job(v)),
                        Err(HubError::Refused { status: 404, .. }) => Ok(Poll::Missing),
                        Err(e) => Err(e),
                    }
                }
            })
            .await;
            match polled {
                Ok(Poll::Job(v)) => {
                    if let chat::JobPoll::Finished(r) = chat::job_poll(&v) {
                        return Ended::Reply(r);
                    }
                    chat_set_live(state, thread, chat::job_live_text(&v));
                }
                Ok(Poll::Missing) => job = None,
                Err(_) => return Ended::Pending,
            }
        }
        if job.is_none() || tick % 2 == 1 {
            match chat_read_thread(state, thread, true).await {
                Ok((turns, status, tj)) => {
                    let running = status == "running";
                    if job.is_none() {
                        if running {
                            job = tj.clone(); // re-attach to the job the thread now names (None: keep reading the thread)
                        } else if let Some(r) = chat::reply_from_turns(&turns) {
                            return Ended::Reply(r);
                        } else {
                            return Ended::Interrupted;
                        }
                    }
                    chat_store_read(state, thread, turns, status, tj);
                }
                Err(_) if job.is_none() => return Ended::Pending,
                Err(_) => {}
            }
        }
        tick = tick.wrapping_add(1);
        tokio::time::sleep(every).await;
    }
}

/// The Stop button: asks the hub to stop the work in the open conversation. The job then ends normally with an answer saying
/// it stopped. A 409 means nothing was running, so the screen is just read again.
#[tauri::command]
async fn chat_stop(state: tauri::State<'_, AppState>) -> Result<ChatScreen, String> {
    Ok(chat_stop_in(&state).await)
}

pub async fn chat_stop_in(state: &AppState) -> ChatScreen {
    if let Some(id) = state.chat_selected() {
        let t = id.clone();
        let stopped = chat_call(state, move |h| {
            let t = t.clone();
            async move {
                match h.chat_stop(&t).await {
                    Ok(_) => Ok(true),
                    Err(HubError::Refused { status: 409, .. }) => Ok(false),
                    Err(e) => Err(e),
                }
            }
        })
        .await;
        // 409 means nothing was running: the screen is just read again. Anything else that failed says so.
        match stopped {
            Ok(true) => state.chat.lock().unwrap().status_line = Some(chat::STOPPING.to_string()),
            Ok(false) => state.chat.lock().unwrap().status_line = None,
            Err(why) => state.chat.lock().unwrap().status_line = Some(format!("Could not stop it. {why}")),
        }
        if !state.chat.lock().unwrap().waiting.contains(&id) {
            chat_refresh_now(state).await;
        }
    }
    chat_screen(state)
}

/// "Not now", or the card's one button. For a start or a prepare NO REQUEST IS MADE (see `chat::proposal_answer`): accepting
/// only says which screen to move to. For a COMMAND, "Do it" is the phone's send (`chat_command_in`).
#[tauri::command]
async fn chat_proposal(state: tauri::State<'_, AppState>, proposal_id: String, accept: bool) -> Result<chat::ProposalOutcome, String> {
    Ok(chat_proposal_any(&state, &proposal_id, accept).await)
}

pub async fn chat_proposal_any(state: &AppState, proposal_id: &str, accept: bool) -> chat::ProposalOutcome {
    let is_command = chat_proposal_source(state, proposal_id).map(|p| p.kind == chat::Kind::Command).unwrap_or(false);
    if accept && is_command {
        chat_command_in(state, proposal_id).await
    } else {
        if !accept && is_command {
            // "Not now" on a card waiting for a re-read lets the hub's token lapse: nothing is sent.
            let mut c = state.chat.lock().unwrap();
            if matches!(c.runs.get(proposal_id), Some(chat::CommandRun::Recheck { .. })) {
                c.runs.remove(proposal_id);
            }
        }
        chat_proposal_in(state, proposal_id, accept)
    }
}

/// The proposal behind a card, as the assistant wrote it (the command and its arguments included), from the open
/// conversation.
fn chat_proposal_source(state: &AppState, proposal_id: &str) -> Option<chat::Proposal> {
    let selected = state.chat_selected()?;
    let c = state.chat.lock().unwrap();
    let (turns, _) = c.remote.get(&selected)?;
    chat::items_from_turns(turns, &selected).into_iter().find(|(i, _)| i.id == proposal_id).and_then(|(_, p)| p)
}

/// "DO IT" ON A COMMAND PROPOSAL: the phone's `ChatProposalController.accept` for `.command`. At most two requests, both
/// `POST /v1/printers/{id}/commands`, both bound to the state the ASSISTANT saw:
///
/// 1. the phone's own guard first (`chat::guard::refusal`); refused there, nothing is sent;
/// 2. the request; a 409 means the printer has moved on (stale, nothing sent);
/// 3. a 428 whose card says what the proposal said is consented to by this tap: the IDENTICAL request goes once more with
///    the hub's token; a 428 whose card says anything else is shown, and nothing more is sent until he taps again;
/// 4. a second 428 after a token is never looped: not sent, said so.
pub async fn chat_command_in(state: &AppState, proposal_id: &str) -> chat::ProposalOutcome {
    let offered = |words: String| chat::ProposalOutcome { words, go_to: None, status: "offered" };
    let screen = chat_screen(state);
    let Some(view) = screen.items.iter().find_map(|i| i.proposal.as_ref().filter(|p| p.id == proposal_id)).cloned() else {
        return offered("That suggestion is not in this conversation any more. Nothing was sent.".into());
    };
    let Some(p) = chat_proposal_source(state, proposal_id).filter(|p| p.kind == chat::Kind::Command) else {
        return offered("That suggestion is not a command. Nothing was sent.".into());
    };
    let id = proposal_id.to_string();
    // Claimed under the lock before anything is sent, so a second tap while this one is in flight sends nothing.
    let pending = {
        let mut c = state.chat.lock().unwrap();
        if !view.actionable {
            return offered(view.status_words.clone().unwrap_or_else(|| chat::EARLIER_WORDS.to_string()));
        }
        let pending = match c.runs.get(&id) {
            Some(chat::CommandRun::Recheck { body, token, .. }) => Some((body.clone(), token.clone())),
            Some(_) => return offered(view.status_words.clone().unwrap_or_default()),
            None => None,
        };
        if pending.is_none() {
            if let Some(why) = chat::guard::refusal(&p.action, &p.args) {
                c.runs.insert(id.clone(), chat::CommandRun::Refused(why.to_string()));
                return offered(why.to_string());
            }
            if p.state.trim().is_empty() {
                c.runs.insert(id.clone(), chat::CommandRun::Refused(chat::NO_STATE_WORDS.to_string()));
                return offered(chat::NO_STATE_WORDS.to_string());
            }
        }
        c.runs.insert(id.clone(), chat::CommandRun::Working);
        pending
    };
    let send = |body: serde_json::Value| {
        let pid = p.printer_id.clone();
        async move {
            with_hub(state, move |h| {
                let (pid, body) = (pid.clone(), body.clone());
                async move { h.command(&pid, &body).await }
            })
            .await
        }
    };
    let finish = |run: chat::CommandRun, stale: bool| {
        let mut c = state.chat.lock().unwrap();
        let words = match &run {
            chat::CommandRun::Sent(w) | chat::CommandRun::Refused(w) => w.clone(),
            chat::CommandRun::Recheck { .. } => chat::RECHECK_WORDS.to_string(),
            chat::CommandRun::Working => String::new(),
        };
        if stale {
            c.runs.remove(&id);
            c.decided.insert(id.clone(), "stale".to_string());
            return offered(chat::STALE_WORDS.to_string());
        }
        c.runs.insert(id.clone(), run);
        offered(words)
    };
    // What one answer means. `after_token`: the request carried a token, so another 428 is not answered again.
    let settle = |status: u16, reply: &serde_json::Value| -> Result<(chat::CommandRun, bool), (String, controls::Card)> {
        match controls::interpret(status, reply) {
            controls::Outcome::Sent { .. } => Ok((chat::CommandRun::Sent(chat::sent_text(&p.action).to_string()), false)),
            controls::Outcome::StateChanged { .. } => Ok((chat::CommandRun::Working, true)),
            controls::Outcome::NeedsConfirm { token, card, .. } => Err((token, card)),
            controls::Outcome::Refused { message } | controls::Outcome::KillSwitch { message } => {
                Ok((chat::CommandRun::Refused(chat::not_sent(&message)), false))
            }
        }
    };
    let unknown = |e: String| {
        chat::CommandRun::Refused(format!(
            "{e} The app could not tell whether the hub received it. Look at the printer before asking again."
        ))
    };
    // C22: when the request never reached the hub, the card must not die. The tap is forgotten, nothing was sent, and
    // the next "Do it" starts again from the beginning (a fresh request, so a fresh card and token).
    let failed = |e: String| {
        if chat::request_never_arrived(&e) {
            state.chat.lock().unwrap().runs.remove(&id);
            return offered(chat::try_again_words(&e));
        }
        finish(unknown(e), false)
    };

    let (body, token) = match pending {
        // He read the hub's own card and tapped again: the identical request, with its token.
        Some((body, token)) => (body, Some(token)),
        None => {
            let body = controls::request_body(&p.action, &p.args, p.state.trim(), None);
            match send(body.clone()).await {
                Err(e) => return failed(e),
                Ok((status, reply)) => match settle(status, &reply) {
                    Ok((run, stale)) => return finish(run, stale),
                    Err((token, card)) if chat::card_matches(&p, &card) => (body, Some(token)),
                    Err((token, card)) => return finish(chat::CommandRun::Recheck { body, token, card }, false),
                },
            }
        }
    };
    let mut with_token = body.clone();
    if let Some(t) = token {
        with_token["confirm_token"] = serde_json::json!(t);
    }
    match send(with_token).await {
        Err(e) => failed(e),
        Ok((status, reply)) => match settle(status, &reply) {
            Ok((run, stale)) => finish(run, stale),
            Err(_) => finish(chat::CommandRun::Refused(chat::AGAIN_WORDS.to_string()), false),
        },
    }
}

pub fn chat_proposal_in(state: &AppState, proposal_id: &str, accept: bool) -> chat::ProposalOutcome {
    let screen = chat_screen(state);
    let found = screen.items.iter().find_map(|i| i.proposal.as_ref().filter(|p| p.id == proposal_id));
    let Some(p) = found else {
        return chat::ProposalOutcome { words: "That suggestion is not in this conversation any more. Nothing was sent.".into(), go_to: None, status: "offered" };
    };
    if !p.actionable {
        return chat::ProposalOutcome { words: p.status_words.clone().unwrap_or_else(|| chat::EARLIER_WORDS.to_string()), go_to: None, status: "offered" };
    }
    let out = chat::proposal_answer(p.kind, accept);
    if out.status == "declined" || out.status == "opened" || out.status == "approved" {
        state.chat.lock().unwrap().decided.insert(proposal_id.to_string(), out.status.to_string());
    }
    out
}

// ------------------------------------------------------------------------------------- Starting a file on a printer

/// The files on one printer, newest first, and whether Start may be offered for them. READS ONLY.
#[tauri::command]
async fn printer_files(state: tauri::State<'_, AppState>, printer_id: String) -> Result<start::PrinterFiles, String> {
    printer_files_in(&state, &printer_id).await
}

pub async fn printer_files_in(state: &AppState, printer_id: &str) -> Result<start::PrinterFiles, String> {
    let pid = printer_id.to_string();
    with_hub(state, move |h| {
        let pid = pid.clone();
        async move {
            let p = h.printer(&pid).await?;
            let list = h.printer_files(&pid).await?;
            let mut files = start::printer_files(&list, p.capabilities.iter().any(|c| c == "start"), controls::state_word(p.state));
            files.can_delete = p.capabilities.iter().any(|c| c == "delete_files");
            Ok(files)
        }
    })
    .await
}

/// The picture of a file on a printer. A READ.
#[tauri::command]
async fn printer_file_picture(state: tauri::State<'_, AppState>, printer_id: String, path: String) -> Result<PictureOut, String> {
    printer_file_picture_in(&state, &printer_id, &path).await
}

pub async fn printer_file_picture_in(state: &AppState, printer_id: &str, path: &str) -> Result<PictureOut, String> {
    let (pid, p) = (printer_id.to_string(), path.to_string());
    let pic = with_hub(state, move |h| {
        let (pid, p) = (pid.clone(), p.clone());
        async move { h.printer_file_picture(&pid, &p).await }
    })
    .await?;
    Ok(picture_out(pic))
}

/// The picture of a file in the PrinterPilot folder or the Library, with "still drawing" as its own answer. A READ.
#[tauri::command]
async fn file_picture(state: tauri::State<'_, AppState>, path: String, large: Option<bool>) -> Result<PictureOut, String> {
    let small = !large.unwrap_or(false);
    let pic = with_hub(&state, move |h| {
        let p = path.clone();
        async move { h.file_picture(&p, small).await }
    })
    .await?;
    Ok(picture_out(pic))
}

// --------------------------------------------------------------------------- A file on a printer, in detail (filedetail.rs)
//
// READS ONLY. The detail sheet's actions are made elsewhere: Print opens the start screen (its press is the one send), Add to
// a queue is `AddTo`, Delete is the panels' state-bound `delete_file`. A test drives these through a fake hub and asserts that
// nothing but GETs left.

/// The sheet for one file stored on a printer: its facts, and which of its buttons are offered.
#[tauri::command]
async fn printer_file_detail(state: tauri::State<'_, AppState>, printer_id: String, path: String) -> Result<filedetail::FileDetailView, String> {
    printer_file_detail_in(&state, &printer_id, &path).await
}

pub async fn printer_file_detail_in(state: &AppState, printer_id: &str, path: &str) -> Result<filedetail::FileDetailView, String> {
    let (pid, p) = (printer_id.to_string(), path.to_string());
    with_hub(state, move |h| {
        let (pid, p) = (pid.clone(), p.clone());
        async move {
            let printer = h.printer(&pid).await?;
            // The size and the slicer's facts are extras: a hub that cannot give them still gets the sheet. Only a removed
            // pairing is not "an extra failed", and it must reach `with_hub`'s retry.
            let list = match h.printer_files(&pid).await {
                Err(HubError::NotPaired) => return Err(HubError::NotPaired),
                other => other.ok(),
            };
            let meta = match h.printer_file_metadata(&pid, &p).await {
                Err(HubError::NotPaired) => return Err(HubError::NotPaired),
                other => other.ok(),
            };
            let state_word = controls::state_word(printer.state);
            let row = list
                .as_ref()
                .and_then(|l| start::printer_files(l, true, state_word).rows.into_iter().find(|r| r.path == p));
            Ok(filedetail::detail_view(
                &pid,
                &printer.name,
                &p,
                printer.capabilities.iter().any(|c| c == "start"),
                printer.capabilities.iter().any(|c| c == "delete_files"),
                state_word,
                row.as_ref(),
                meta.as_ref(),
            ))
        }
    })
    .await
}

/// Every recorded print of this file on this printer, newest first. A failure is said as "could not load", never as "none".
#[tauri::command]
async fn printer_file_history(state: tauri::State<'_, AppState>, printer_id: String, path: String) -> Result<filedetail::FileHistory, String> {
    printer_file_history_in(&state, &printer_id, &path).await
}

pub async fn printer_file_history_in(state: &AppState, printer_id: &str, path: &str) -> Result<filedetail::FileHistory, String> {
    let (pid, p) = (printer_id.to_string(), path.to_string());
    let now = chrono::Utc::now();
    with_hub(state, move |h| {
        let (pid, p) = (pid.clone(), p.clone());
        async move {
            let printer = h.printer(&pid).await?;
            let values = h.prints(&pid).await?;
            Ok(filedetail::history(&p, jobs::decode_runs(&values, &pid), &printer.name, now))
        }
    })
    .await
    .map_err(|why| filedetail::history_failed(&why))
}

/// The printer's own recent prints, each with Re-print (offered only where Print is).
#[tauri::command]
async fn printer_recent_jobs(state: tauri::State<'_, AppState>, printer_id: String) -> Result<filedetail::RecentJobs, String> {
    printer_recent_jobs_in(&state, &printer_id).await
}

pub async fn printer_recent_jobs_in(state: &AppState, printer_id: &str) -> Result<filedetail::RecentJobs, String> {
    let pid = printer_id.to_string();
    with_hub(state, move |h| {
        let pid = pid.clone();
        async move {
            let printer = h.printer(&pid).await?;
            let values = h.printer_jobs(&pid).await?;
            Ok(filedetail::recent_jobs(&values, printer.capabilities.iter().any(|c| c == "start"), controls::state_word(printer.state)))
        }
    })
    .await
}

// ------------------------------------------------------------- The PrinterPilot folder: rename, and move to the Trash (folderedit.rs)

/// What the rename sheet starts with and says. Pure.
#[tauri::command]
fn folder_rename_sheet(name: String) -> folderedit::RenameSheet {
    folderedit::rename_sheet(&name)
}

/// The question asked before a file goes to the Trash. Pure.
#[tauri::command]
fn folder_trash_question(name: String) -> folderedit::TrashQuestion {
    folderedit::trash_question(&name)
}

/// Whether Save is worth offering for what is typed. Pure.
#[tauri::command]
fn folder_can_rename(typed: String, current: String) -> bool {
    folderedit::can_rename(&typed, &current)
}

fn leaf_of(path: &str) -> String {
    path.rsplit('/').next().filter(|s| !s.is_empty()).unwrap_or(path).to_string()
}

/// Rename one file in the PrinterPilot folder (`POST /v1/folder/rename`). THE WRITE of the rename sheet: it runs on the press of
/// Save, names the one file the customer chose, and a name the hub would only refuse (blank, unchanged, too long) is never sent.
#[tauri::command]
async fn folder_rename_file(state: tauri::State<'_, AppState>, path: String, name: String) -> Result<folderedit::Edited, String> {
    folder_rename_file_in(&state, &path, &name).await
}

pub async fn folder_rename_file_in(state: &AppState, path: &str, name: &str) -> Result<folderedit::Edited, String> {
    let current = leaf_of(path);
    let typed = name.trim().to_string();
    if !folderedit::can_rename(&typed, &current) {
        let words = if typed.chars().count() > folderedit::MAX_NAME_LEN {
            folderedit::too_long()
        } else if typed.is_empty() {
            "A new name is required. Type a name for the file.".to_string()
        } else {
            "That is the name it already has. Nothing was changed.".to_string()
        };
        return Ok(folderedit::Edited { name: current, path: path.to_string(), kind: "problem", words });
    }
    let (p, n) = (path.to_string(), typed);
    let wait = std::time::Duration::from_secs(600);
    let got = with_hub_keep(state, move |h| {
        let (p, n) = (p.clone(), n.clone());
        async move { h.patient(wait).folder_rename(&p, &n).await }
    })
    .await;
    Ok(match got {
        Ok((status, body)) => folderedit::rename_outcome(Some(status), &body, path, &current),
        Err(_) => folderedit::rename_outcome(None, &serde_json::Value::Null, path, &current),
    })
}

/// Move one file in the PrinterPilot folder to the Mac's Trash (`POST /v1/folder/delete`). THE WRITE of the trash question: it runs
/// on the press of "Move to Trash", and names the one file the customer chose.
#[tauri::command]
async fn folder_trash_file(state: tauri::State<'_, AppState>, path: String) -> Result<folderedit::Edited, String> {
    folder_trash_file_in(&state, &path).await
}

pub async fn folder_trash_file_in(state: &AppState, path: &str) -> Result<folderedit::Edited, String> {
    let current = leaf_of(path);
    let p = path.to_string();
    let wait = std::time::Duration::from_secs(600);
    let got = with_hub_keep(state, move |h| {
        let p = p.clone();
        async move { h.patient(wait).folder_trash(&p).await }
    })
    .await;
    Ok(match got {
        Ok((status, body)) => folderedit::trash_outcome(Some(status), &body, path, &current),
        Err(_) => folderedit::trash_outcome(None, &serde_json::Value::Null, path, &current),
    })
}

/// The proposal a start screen is opened for: its printer, its one file, and the state the assistant saw. Only a start
/// proposal that can still be answered (the latest exchange, not yet decided) opens a screen.
fn start_proposal(state: &AppState, proposal_id: &str) -> Result<(String, String, String), String> {
    let screen = chat_screen(state);
    let p = screen
        .items
        .iter()
        .find_map(|i| i.proposal.as_ref().filter(|p| p.id == proposal_id))
        .ok_or_else(|| "That suggestion is not in this conversation any more. Nothing was sent.".to_string())?;
    if !p.actionable {
        return Err(p.status_words.clone().unwrap_or_else(|| chat::EARLIER_WORDS.to_string()));
    }
    if p.kind != chat::Kind::Start {
        return Err("That suggestion is not a start. Nothing was sent.".to_string());
    }
    match (&p.file, p.state.trim()) {
        (Some(f), st) if !st.is_empty() => Ok((p.printer_id.clone(), f.clone(), st.to_string())),
        _ => Err(chat::START_NO_FILE_WORDS.to_string()),
    }
}

/// OPEN A START SCREEN. READS ONLY: the printer (its name, and from the file list its state), the pre-start read, and the
/// file's picture. Nothing is sent to the printer. The state the press will carry is fixed here: the proposal's, or the
/// state the hub reported as the screen opened.
#[tauri::command]
async fn start_open(state: tauri::State<'_, AppState>, from: start::StartFrom) -> Result<start::StartView, String> {
    start_open_in(&state, from).await
}

pub async fn start_open_in(state: &AppState, from: start::StartFrom) -> Result<start::StartView, String> {
    let (printer_id, path, chat_state, proposal_id) = match &from {
        start::StartFrom::File { printer_id, path } => (printer_id.clone(), path.clone(), None, None),
        start::StartFrom::Proposal { proposal_id } => {
            let (p, f, s) = start_proposal(state, proposal_id)?;
            (p, f, Some(s), Some(proposal_id.clone()))
        }
    };
    if path.trim().is_empty() {
        return Err("Pick a file to print. Nothing was sent.".to_string());
    }
    let (pid, fp) = (printer_id.clone(), path.clone());
    let (printer, tools) = with_hub(state, move |h| {
        let (pid, fp) = (pid.clone(), fp.clone());
        async move {
            let printer = h.printer(&pid).await?;
            // `StartFlow.plan`: anything that goes wrong in asking (an older hub, a printer that is not Moonraker, a
            // payload nobody can read) means "start as before", never a refusal. The hub then answers the press.
            let tools = match h.file_tools(&pid, &fp).await {
                Ok(v) => start::file_tools(&v),
                Err(HubError::NotPaired) => return Err(HubError::NotPaired),
                Err(_) => start::FileTools::default(),
            };
            // The file's picture is drawn by the shared <Picture> tile (`printer_file_picture`), not fetched here.
            Ok((printer, tools))
        }
    })
    .await?;
    let from_chat = chat_state.is_some();
    let expect_state = chat_state.unwrap_or_else(|| controls::state_word(printer.state).to_string());
    let colour_screen = start::needs_colour_screen(&tools);
    let session = start::Session {
        printer_id: printer_id.clone(),
        path: path.clone(),
        expect_state: expect_state.clone(),
        row_tools: if colour_screen { tools.tools.iter().map(|t| t.tool).collect() } else { vec![] },
        colour_screen,
        proposal_id,
        phase: start::Phase::Open,
    };
    let id = {
        let mut book = state.starts.lock().unwrap();
        book.0 += 1;
        let id = book.0;
        book.1.insert(id, session);
        id
    };
    Ok(start::StartView {
        session: id,
        printer_id,
        printer_name: if printer.name.is_empty() { printer.id.clone() } else { printer.name.clone() },
        file_name: start::display_name(&tools, &path),
        file_path: path,
        state_line: start::state_line(&expect_state, from_chat),
        state_word: expect_state,
        from_chat,
        colour_screen,
        rows: if colour_screen { start::rows(&tools) } else { vec![] },
        shares_a_head: (colour_screen && start::shares_a_head(&tools)).then(|| start::SHARES_A_HEAD.to_string()),
        pick_every_head: start::PICK_EVERY_HEAD.to_string(),
        button: start::START_BUTTON.to_string(),
        nothing_yet: start::NOTHING_YET.to_string(),
    })
}

/// Sends one start request for a session and records what came of it. The ONE place a start leaves this app.
async fn start_send(state: &AppState, id: u64, args: serde_json::Value, token: Option<String>) -> start::StartOutcome {
    let (printer_id, expect_state, proposal_id) = {
        let book = state.starts.lock().unwrap();
        match book.1.get(&id) {
            Some(s) => (s.printer_id.clone(), s.expect_state.clone(), s.proposal_id.clone()),
            None => return start::StartOutcome::not_sent(start::GONE, true),
        }
    };
    let body = controls::request_body("start", &args, &expect_state, token.as_deref());
    let pid = printer_id.clone();
    let answer = with_hub(state, move |h| {
        let (pid, body) = (pid.clone(), body.clone());
        async move { h.command(&pid, &body).await }
    })
    .await;
    let (status, reply) = match answer {
        Ok(a) => a,
        Err(e) => {
            // The app cannot tell whether the hub received it. Pressing again is safe: the request carries the state the
            // screen showed, so a printer that did start is no longer in it and the hub refuses the second one.
            if let Some(s) = state.starts.lock().unwrap().1.get_mut(&id) {
                s.phase = start::Phase::Open;
            }
            return start::StartOutcome::not_sent(
                format!("{e} The app could not tell whether the hub received the start. Look at the printer before pressing again."),
                false,
            );
        }
    };
    let (out, mut phase) = start::outcome(status, &reply);
    if let start::Phase::Card { token, .. } = phase {
        phase = start::Phase::Card { args, token };
    }
    if let Some(s) = state.starts.lock().unwrap().1.get_mut(&id) {
        s.phase = phase;
    }
    if let Some(pid) = proposal_id {
        let decided = match out.kind {
            "started" => Some("started"),
            "stateChanged" => Some("stale"),
            _ => None,
        };
        if let Some(d) = decided {
            state.chat.lock().unwrap().decided.insert(pid, d.to_string());
        }
    }
    out
}

/// THE PRESS of "Start printing". `chosen` is one head per colour row, in the order the screen showed them (ignored on the
/// single-colour path). The body is built in Rust from what the screen was opened with; `expect_state` is the state the
/// screen showed. Exactly one request, or none when the press cannot be honoured.
#[tauri::command]
async fn start_confirm(state: tauri::State<'_, AppState>, session: u64, chosen: Vec<Option<i64>>) -> Result<start::StartOutcome, String> {
    Ok(start_confirm_in(&state, session, &chosen).await)
}

pub async fn start_confirm_in(state: &AppState, session: u64, chosen: &[Option<i64>]) -> start::StartOutcome {
    let args = {
        let mut book = state.starts.lock().unwrap();
        let Some(s) = book.1.get_mut(&session) else { return start::StartOutcome::not_sent(start::GONE, true) };
        if s.phase != start::Phase::Open {
            return start::StartOutcome::not_sent(start::ALREADY_DONE, s.phase == start::Phase::Done);
        }
        match s.args(chosen) {
            Ok(a) => {
                // Taken before the send, so a second press while this one is in flight sends nothing.
                s.phase = start::Phase::Done;
                a
            }
            Err(why) => return start::StartOutcome::not_sent(why, false),
        }
    };
    start_send(state, session, args, None).await
}

/// The hub asked for its card and the customer answered it. `confirm`: the IDENTICAL request goes once more with the
/// hub's token. Otherwise nothing is sent and the screen is back where it was.
#[tauri::command]
async fn start_card(state: tauri::State<'_, AppState>, session: u64, confirm: bool) -> Result<start::StartOutcome, String> {
    Ok(start_card_in(&state, session, confirm).await)
}

pub async fn start_card_in(state: &AppState, session: u64, confirm: bool) -> start::StartOutcome {
    let (args, token) = {
        let mut book = state.starts.lock().unwrap();
        let Some(s) = book.1.get_mut(&session) else { return start::StartOutcome::not_sent(start::GONE, true) };
        let start::Phase::Card { args, token } = s.phase.clone() else {
            return start::StartOutcome::not_sent(start::ALREADY_DONE, s.phase == start::Phase::Done);
        };
        if !confirm {
            s.phase = start::Phase::Open;
            return start::StartOutcome::not_sent(start::DECLINED, false);
        }
        s.phase = start::Phase::Done;
        (args, token)
    };
    let out = start_send(state, session, args, Some(token)).await;
    if out.kind == "needsConfirm" {
        // Asked a second time: shown, never looped (the phone's `finish`).
        if let Some(s) = state.starts.lock().unwrap().1.get_mut(&session) {
            s.phase = start::Phase::Open;
        }
        return start::StartOutcome::not_sent(
            "The hub still wants a fresh confirmation, so nothing was sent. Press Start printing to ask again.",
            false,
        );
    }
    out
}

/// The screen was closed. Nothing is sent. True when a screen of that number was open.
#[tauri::command]
fn start_close(state: tauri::State<'_, AppState>, session: u64) -> bool {
    state.starts.lock().unwrap().1.remove(&session).is_some()
}

// ------------------------------------------------------------------ The 3D viewer and the layer preview (`viewer.rs`). Reads only.

/// What a file view opens: the model, the layers, or a sentence saying there is neither. Reads the Library (and the
/// queue for a queued file).
#[tauri::command]
async fn viewer_open(state: tauri::State<'_, AppState>, source: viewer::Source, printer_id: Option<String>) -> Result<viewer::OpenView, String> {
    viewer::open_in(&state, &source, printer_id).await
}

/// The model, checked part by part, on the chosen printer's plate. `remembered` is his last choice, kept by the screen.
#[tauri::command]
async fn viewer_model(
    state: tauri::State<'_, AppState>,
    target: viewer::ModelTarget,
    printer_id: Option<String>,
    remembered: Option<String>,
) -> Result<viewer::ModelView, String> {
    viewer::model_in(&state, &target, printer_id, remembered).await
}

/// Another printer's plate under the same model, without reading the model again.
#[tauri::command]
async fn viewer_stage(
    state: tauri::State<'_, AppState>,
    printer_id: String,
    extent: Option<viewer::Extent>,
    colours_needed: usize,
) -> Result<viewer::Stage, String> {
    viewer::stage_in(&state, &printer_id, extent, colours_needed).await
}

/// The colours each part starts as on this printer (the filament loaded for it) and the swatches to choose from. A read.
#[tauri::command]
async fn viewer_colours(state: tauri::State<'_, AppState>, printer_id: Option<String>, file_colours: Vec<Option<String>>) -> Result<viewer::colours::ColourPlan, String> {
    viewer::colours_in(&state, printer_id, file_colours).await
}

/// A slice's layers: every layer's Z, the legend, the bed. No geometry.
#[tauri::command]
async fn viewer_layers(state: tauri::State<'_, AppState>, target: viewer::LayerTarget) -> Result<viewer::LayersView, String> {
    viewer::layers_in(&state, &target).await
}

/// One window of layers' geometry. A failure part-way is a sentence in the view, and the layers already drawn stay.
#[tauri::command]
async fn viewer_layer_window(
    state: tauri::State<'_, AppState>,
    target: viewer::LayerTarget,
    from: usize,
    loaded: usize,
    travel: bool,
    part: Option<usize>,
) -> Result<viewer::WindowView, String> {
    viewer::window_part_in(&state, &target, from, part.unwrap_or(0), loaded, travel).await
}

/// A typed layer number: the layer, or None when this print has no such layer.
#[tauri::command]
fn viewer_jump(text: String, count: usize) -> Option<usize> {
    viewer::jump(&text, count)
}

/// The layer preview's two-handled rail: the handles where they may be, what to say, and where the picture is cut. A read of
/// the summary the preview already holds; nothing goes to the hub.
#[tauri::command]
fn viewer_rail(state: tauri::State<'_, AppState>, target: viewer::LayerTarget, low: i64, layer: i64, single: bool) -> Result<viewer::schemes::RailView, String> {
    viewer::rail_in(&state, &target, low, layer, single)
}

// ------------------------------------------------------------------------------------- Make: home, Prepare, arrivals
// Thin doors onto `make.rs`, which holds every word, every decision and every body. Nothing here slices except
// `make_slice`, and nothing here starts a print: the queue is where a print starts.

/// The Make home: the phone's two doors. One read, to learn whether the Meshy door is offered at all.
#[tauri::command]
async fn make_home(state: tauri::State<'_, AppState>) -> Result<make::Home, String> {
    Ok(make_home_in(&state).await)
}

pub async fn make_home_in(state: &AppState) -> make::Home {
    make::with_logo(make::home(meshy_available_in(state).await), logo_available_in(state).await)
}

/// Whether "Logo from a picture" is offered: the hub's step list has a logo step. Anything else (an older hub, no answer, a
/// list that cannot be read) counts as NOT offered. A READ.
pub async fn logo_available_in(state: &AppState) -> bool {
    match with_hub_keep(state, |h| async move { h.cad_vocabulary_bytes().await }).await {
        Ok(bytes) => cad::parse_vocabulary(&bytes).map(|v| cad::flow::logo_op(&v).is_some()).unwrap_or(false),
        Err(_) => false,
    }
}

// ---- Meshy (`meshy.rs`): making a model on the Meshy account the hub already holds. -------------------------------
// THE DESKTOP NEVER ASKS FOR A KEY. There is no key box, no save, no disconnect, and no call to the key route anywhere in this app.
// The door appears only when the hub says it can already make a model (`meshy_available_in`). A job is driven by the HUB;
// `meshy_poll` only asks how it is getting on, and Rust decides when to stop asking.

/// Whether the Meshy door is offered: `GET /v1/meshy/jobs` says `available: true`. A hub that does not say (an older one,
/// one that cannot be reached, a refusal) counts as NOT available, so the door is simply absent. A READ.
pub async fn meshy_available_in(state: &AppState) -> bool {
    match with_hub_keep(state, |h| async move { meshy_reply(h.meshy_jobs().await) }).await {
        Ok(meshy::Reply::Ok(v)) => meshy::is_available(&v),
        _ => false,
    }
}

fn meshy_reply(r: Result<(u16, serde_json::Value), HubError>) -> Result<meshy::Reply, HubError> {
    r.map(|(status, body)| meshy::read_reply(status, &body))
}

/// The describe-it form's words and the printers to check against. A READ.
#[tauri::command]
async fn meshy_form(state: tauri::State<'_, AppState>) -> Result<meshy::FormView, String> {
    Ok(meshy_form_in(&state).await)
}

pub async fn meshy_form_in(state: &AppState) -> meshy::FormView {
    let printers = with_hub(state, |h| async move { h.printers().await }).await.unwrap_or_default();
    let list: Vec<(String, String)> =
        printers.into_iter().map(|p| { let name = if p.name.is_empty() { p.id.clone() } else { p.name.clone() }; (p.id, name) }).collect();
    meshy::form_view(&list)
}

/// The Library items, to find a finished model's file. Only asked once a job is done; any failure is "no picture".
async fn meshy_library(state: &AppState, job: &serde_json::Value) -> Vec<(String, String, Option<String>)> {
    if job.get("state").and_then(|s| s.as_str()) != Some("done") {
        return Vec::new();
    }
    match with_hub(state, |h| async move { h.library().await }).await {
        Ok(v) => viewer::library_match::items(&v).into_iter().map(|i| (i.id, i.name, i.path)).collect(),
        Err(_) => Vec::new(),
    }
}

/// Make it: start a job from the description. Spends the customer's own Meshy credits, so it begins in ONE place, a click.
/// Asking again for a description already being made returns that job (the hub does not pay twice).
#[tauri::command]
async fn meshy_start(state: tauri::State<'_, AppState>, prompt: String, printer_id: Option<String>) -> Result<meshy::JobView, String> {
    Ok(meshy_start_in(&state, &prompt, printer_id.as_deref()).await)
}

pub async fn meshy_start_in(state: &AppState, prompt: &str, printer_id: Option<&str>) -> meshy::JobView {
    let fail = |reason: String| meshy::refused_job(prompt, &meshy::Failure { reason, ..Default::default() });
    let body = match meshy::start_body(prompt, printer_id) {
        Ok(b) => b,
        Err(why) => return fail(why),
    };
    let sent = with_hub_keep(state, move |h| {
        let body = body.clone();
        async move { meshy_reply(h.meshy_generate(&body).await) }
    })
    .await;
    match sent {
        Ok(meshy::Reply::Ok(job)) => {
            let lib = meshy_library(state, &job).await;
            meshy::job_view(&job, &lib)
        }
        Ok(meshy::Reply::TooOld) => fail(meshy::TOO_OLD.to_string()),
        Ok(meshy::Reply::Refused(f)) => meshy::refused_job(prompt, &f),
        Err(e) => fail(e.to_string()),
    }
}

/// A job already running on the hub, so a customer who left and came back finds it and not a blank form. A READ.
#[tauri::command]
async fn meshy_resume(state: tauri::State<'_, AppState>) -> Result<Option<meshy::JobView>, String> {
    Ok(meshy_resume_in(&state).await)
}

pub async fn meshy_resume_in(state: &AppState) -> Option<meshy::JobView> {
    let Ok(meshy::Reply::Ok(jobs)) = with_hub_keep(state, |h| async move { meshy_reply(h.meshy_jobs().await) }).await else {
        return None;
    };
    meshy::running_job(&jobs).map(|j| meshy::job_view(j, &[]))
}

/// One ask about a running job. A READ. The screen hands back `misses` and `asks` exactly as given; whether to ask again,
/// and after how long, is in the answer.
#[tauri::command]
async fn meshy_poll(state: tauri::State<'_, AppState>, job_id: String, prompt: String, misses: u32, asks: u32) -> Result<meshy::PollView, String> {
    Ok(meshy_poll_in(&state, &job_id, &prompt, misses, asks).await)
}

pub async fn meshy_poll_in(state: &AppState, job_id: &str, prompt: &str, misses: u32, asks: u32) -> meshy::PollView {
    let id = job_id.to_string();
    let got = with_hub_keep(state, move |h| {
        let id = id.clone();
        async move { meshy_reply(h.meshy_job(&id).await) }
    })
    .await;
    let (asked, lib) = match got {
        Ok(meshy::Reply::Ok(job)) => {
            let lib = meshy_library(state, &job).await;
            (meshy::Asked::Hub(job), lib)
        }
        Ok(meshy::Reply::Refused(f)) if f.status == 404 => (meshy::Asked::Missing(f), Vec::new()),
        _ => (meshy::Asked::NoAnswer, Vec::new()),
    };
    meshy::after_ask(prompt, misses, asks, asked, &lib)
}

/// Open the Prepare flow on a model file on the hub: one inspect. Reads the file; no slice.
#[tauri::command]
async fn make_open(state: tauri::State<'_, AppState>, path: String, name: String) -> Result<make::MakeView, String> {
    make::open_in(&state, &path, &name).await
}

/// "Open in Make for X" or a printer's option: the colour question (nothing sent), or one apply with `slice: false`.
#[tauri::command]
async fn make_press(state: tauri::State<'_, AppState>, session: u64, action: String) -> Result<make::MakeView, String> {
    make::press_in(&state, session, &action).await
}

/// An answer to the colour question: merge, one_colour, suggested, hand, hand_back, hand_open or back.
#[tauri::command]
async fn make_colour(state: tauri::State<'_, AppState>, session: u64, answer: String) -> Result<make::MakeView, String> {
    make::colour_in(&state, session, &answer).await
}

/// The sorter: one of the file's colours onto a loaded tool. Nothing is sent.
#[tauri::command]
fn make_hand(session: u64, colour: i64, tool: i64) -> Result<make::MakeView, String> {
    make::hand_in(session, colour, tool)
}

/// Back to the printers. Nothing is sent.
#[tauri::command]
fn make_back(session: u64) -> Result<make::MakeView, String> {
    make::back_in(session)
}

/// A refusal's option, on top of what was already taken.
#[tauri::command]
async fn make_option(state: tauri::State<'_, AppState>, session: u64, option: String) -> Result<make::MakeView, String> {
    make::option_in(&state, session, &option).await
}

/// "Try again": the last apply exactly, or the inspect.
#[tauri::command]
async fn make_retry(state: tauri::State<'_, AppState>, session: u64) -> Result<make::MakeView, String> {
    make::retry_in(&state, session).await
}

/// One poll of the job on screen. A read.
#[tauri::command]
async fn make_poll(state: tauri::State<'_, AppState>, session: u64) -> Result<make::MakeView, String> {
    make::poll_in(&state, session).await
}

/// "Slice it": the only door to `/v1/adapt/jobs/{id}/slice`.
#[tauri::command]
async fn make_slice(state: tauri::State<'_, AppState>, session: u64) -> Result<make::MakeView, String> {
    make::slice_in(&state, session).await
}

/// Copies on the prepared plate (`count`), or fill it. Never slices.
#[tauri::command]
async fn make_copies(state: tauri::State<'_, AppState>, session: u64, count: Option<u32>, fill: bool) -> Result<make::MakeView, String> {
    make::copies_in(&state, session, count, fill).await
}

/// How many copies fit on each printer. A read. `None` = an older hub (the screen shows nothing).
#[tauri::command]
async fn make_fits(state: tauri::State<'_, AppState>, path: String) -> Result<Option<make::fits::FitsView>, String> {
    make::fits_in(&state, &path).await
}

/// "Prepare N for the {printer}": N copies laid out for that printer in a new file, opened in the Prepare flow. Slices nothing.
/// `scale` (the size table's "Prepare 9 at 90%") writes them at that size; none is the file's own.
#[tauri::command]
async fn make_fits_prepare(
    state: tauri::State<'_, AppState>,
    path: String,
    name: String,
    printer: String,
    count: u32,
    scale: Option<f64>,
) -> Result<make::MakeView, String> {
    make::prepare_copies_at_in(&state, &path, &name, &printer, count, scale).await
}

/// How many copies fit at each size on one printer. A read; the screen asks a few sizes at a time.
#[tauri::command]
async fn make_size_table(
    state: tauri::State<'_, AppState>,
    path: String,
    printer: String,
    scales: Vec<f64>,
    scale: f64,
) -> Result<make::sizes::TableView, String> {
    make::size_table_in(&state, &path, &printer, &scales, scale).await
}

/// About how long and heavy one piece is at each size, from a background slice on the hub. A read; ask again until `state` is
/// "done" or "failed".
#[tauri::command]
async fn make_size_estimate(
    state: tauri::State<'_, AppState>,
    path: String,
    printer: String,
    scale: f64,
    scales: Vec<f64>,
) -> Result<make::sizes::EstimateView, String> {
    make::size_estimate_in(&state, &path, &printer, scale, &scales).await
}

/// "Use M copies" under a plate that is too long. Never slices.
#[tauri::command]
async fn make_use_copies(state: tauri::State<'_, AppState>, session: u64, count: u32) -> Result<make::MakeView, String> {
    make::use_copies_in(&state, session, count).await
}

/// "Add to the queue" for the sliced file. Starts nothing.
#[tauri::command]
async fn make_queue(state: tauri::State<'_, AppState>, session: u64, replaces: Option<String>, queue: Option<String>) -> Result<make::MakeView, String> {
    make::queue_in(&state, session, replaces, queue).await
}

/// The screen was closed. Nothing is sent.
#[tauri::command]
fn make_close(session: u64) -> bool {
    make::close_session(session)
}

/// What the arrival card says about a file before it is added. No hub call.
#[tauri::command]
fn make_arrival(file_name: String) -> make::ArrivalWords {
    make::arrival_words(&file_name)
}

/// Add a file from this computer to the hub's Library (`data` is the file, base64), then open the Prepare flow on it.
#[tauri::command]
async fn make_import(state: tauri::State<'_, AppState>, file_name: String, data: String) -> Result<make::Arrived, String> {
    use base64::engine::general_purpose::STANDARD;
    use base64::Engine;
    let bytes = STANDARD.decode(data.as_bytes()).map_err(|_| "That file could not be read on this computer.".to_string())?;
    make::import_in(&state, &file_name, bytes, &format!("desk-{:032x}", rand::random::<u128>())).await
}

// ---- THE ONE MODEL PAGE (`model_page.rs`, `src/ModelPage.tsx`): Model, Settings, Preview and one button. -------------
// Reads until the Slice press; the one write before it is the page's own state on the hub (`/v1/model-page`), which touches
// no printer. Slicing begins only in `model_page_slice`; printing goes through the queue's existing start path.

/// The page as it was left (on this Mac or on the phone). `None`: nothing kept, start at step 1. A READ.
#[tauri::command]
async fn model_page_get(state: tauri::State<'_, AppState>, key: String) -> Result<Option<model_page::Kept>, String> {
    model_page_get_in(&state, &key).await
}

pub async fn model_page_get_in(state: &AppState, key: &str) -> Result<Option<model_page::Kept>, String> {
    let k = key.to_string();
    let got = with_hub(state, move |h| {
        let k = k.clone();
        async move { h.model_page_get(&k).await }
    })
    .await?;
    Ok(got.as_ref().and_then(model_page::read_kept))
}

/// Keep the page's choices on the hub, so the phone picks up where this left off. Refused before sending when the hub would.
#[tauri::command]
async fn model_page_put(state: tauri::State<'_, AppState>, key: String, page: serde_json::Value) -> Result<bool, String> {
    model_page_put_in(&state, &key, &page).await
}

pub async fn model_page_put_in(state: &AppState, key: &str, page: &serde_json::Value) -> Result<bool, String> {
    let body = model_page::put_body(key, page)?;
    with_hub(state, move |h| {
        let body = body.clone();
        async move { h.model_page_put(body).await }
    })
    .await
    .map(|_| true)
}

/// Forget the page (it was printed, or he closed it for good).
#[tauri::command]
async fn model_page_forget(state: tauri::State<'_, AppState>, key: String) -> Result<bool, String> {
    let k = key.clone();
    with_hub(&state, move |h| {
        let k = k.clone();
        async move { h.model_page_delete(&k).await }
    })
    .await
    .map(|_| true)
}

/// What the printer reports is loaded now, its camera and whether it can print now. A READ (`GET /v1/printers/{id}`).
#[tauri::command]
async fn model_page_loaded(state: tauri::State<'_, AppState>, printer_id: String) -> Result<model_page::Loaded, String> {
    model_page_loaded_in(&state, &printer_id).await
}

pub async fn model_page_loaded_in(state: &AppState, printer_id: &str) -> Result<model_page::Loaded, String> {
    let id = printer_id.to_string();
    let p = with_hub(state, move |h| {
        let id = id.clone();
        async move { h.printer(&id).await }
    })
    .await?;
    Ok(model_page::loaded(&p))
}

/// The file's colours and what each printer can do with it (`POST /v1/adapt/inspect`). A READ; nothing is sliced.
#[tauri::command]
async fn model_page_inspect(state: tauri::State<'_, AppState>, path: String) -> Result<model_page::Inspected, String> {
    model_page_inspect_in(&state, &path).await
}

pub async fn model_page_inspect_in(state: &AppState, path: &str) -> Result<model_page::Inspected, String> {
    let p = path.to_string();
    let raw = with_hub(state, move |h| {
        let p = p.clone();
        async move { h.patient(std::time::Duration::from_secs(120)).adapt_inspect(&p).await }
    })
    .await?;
    Ok(model_page::inspected(&raw))
}

/// SLICE FOR <PRINTER>: THE ONLY DOOR TO SLICING ON THIS PAGE, from the button and nowhere else. Prepares the file with the
/// confirmed colours and his changed settings (`slice: false`), and the run slices it once prepared. A second press while
/// a run for this file is going returns that run: never a second slice.
#[tauri::command]
async fn model_page_slice(
    state: tauri::State<'_, AppState>,
    path: String,
    name: String,
    printer_id: String,
    printer_name: String,
    colour_map: Option<model_page::ColourMap>,
    told: bool,
    edits: model_page::Edits,
    copies: u32,
    fill: bool,
    one_colour: bool,
    process: Option<String>,
    filament: Option<String>,
) -> Result<model_page::RunView, String> {
    let ask = model_page::Ask { path, name, printer_id, printer_name, colour_map, told, edits, copies: copies.max(1), fill, one_colour, process, filament };
    model_page_slice_in(&state, ask).await
}

pub async fn model_page_slice_in(state: &AppState, ask: model_page::Ask) -> Result<model_page::RunView, String> {
    if let Some(id) = model_page::running_for(&ask) {
        return model_page::with_run(id, |r| model_page::view(id, r)).ok_or_else(|| model_page::NOTHING_SENT.to_string());
    }
    let body = model_page::apply_body(&ask);
    let accepted = with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(std::time::Duration::from_secs(120)).adapt_apply(body).await }
    })
    .await?;
    let job = accepted.get("job_id").and_then(|j| j.as_str()).ok_or_else(|| model_page::NOTHING_SENT.to_string())?.to_string();
    let run = model_page::Run::new(ask, job);
    let id = model_page::hold(run);
    model_page::with_run(id, |r| model_page::view(id, r)).ok_or_else(|| model_page::NOTHING_SENT.to_string())
}

/// One step of a run: asks about the job it waits on and, when the hub is ready, lays out copies, slices, or reads the bed.
#[tauri::command]
async fn model_page_poll(state: tauri::State<'_, AppState>, run: u64) -> Result<model_page::RunView, String> {
    model_page_poll_in(&state, run).await
}

pub async fn model_page_poll_in(state: &AppState, run: u64) -> Result<model_page::RunView, String> {
    let gone = || "This slice is no longer held on this computer. Slice again.".to_string();
    let target = model_page::with_run(run, |r| model_page::poll_target(r)).ok_or_else(gone)?;
    let mut next = model_page::Next::Nothing;
    if let Some(job) = target {
        let j = job.clone();
        let said = with_hub_keep(state, move |h| {
            let j = j.clone();
            async move { h.adapt_job(&j).await }
        })
        .await;
        next = model_page::with_run(run, |r| match said {
            Ok(v) => match make::read_job(&v) {
                Some(job) => model_page::polled(r, &job),
                None => {
                    model_page::poll_failed(r, false);
                    model_page::Next::Nothing
                }
            },
            Err(HubError::Refused { status: 404, .. }) => {
                model_page::poll_failed(r, true);
                model_page::Next::Nothing
            }
            Err(_) => {
                model_page::poll_failed(r, false);
                model_page::Next::Nothing
            }
        })
        .ok_or_else(gone)?;
    }
    // At most two follow-ups in one poll (copies, then the slice), each answered before the next.
    for _ in 0..2 {
        match next.clone() {
            model_page::Next::Copies { job } => {
                let (count, fill) = model_page::with_run(run, |r| (r.ask.copies, r.ask.fill)).ok_or_else(gone)?;
                let body = make::copies_body(&job, Some(count), fill);
                let said = with_hub_keep(state, move |h| {
                    let body = body.clone();
                    async move { h.patient(std::time::Duration::from_secs(120)).adapt_copies(body).await }
                })
                .await;
                next = model_page::with_run(run, |r| match said {
                    Ok((status, v)) => model_page::copies_answered(r, status, &v),
                    Err(e) => {
                        r.stage = model_page::Stage::Failed { sentence: e.to_string() };
                        model_page::Next::Nothing
                    }
                })
                .ok_or_else(gone)?;
            }
            model_page::Next::Slice { job } => {
                let j = job.clone();
                let said = with_hub_keep(state, move |h| {
                    let j = j.clone();
                    async move { h.adapt_slice(&j).await }
                })
                .await;
                model_page::with_run(run, |r| match said {
                    Ok(v) => model_page::slice_started(r, &v),
                    Err(e) => r.stage = model_page::Stage::Failed { sentence: e.to_string() },
                });
                next = model_page::Next::Nothing;
            }
            model_page::Next::ReadBed { gcode } => {
                let g = gcode.clone();
                let said = with_hub_keep(state, move |h| {
                    let g = g.clone();
                    async move { h.gcode_settings(&g).await }
                })
                .await;
                if let Ok(v) = said {
                    let (bed, plate) = model_page::bed_from_settings(&v);
                    model_page::with_run(run, |r| {
                        r.bed_c = bed;
                        r.plate = plate;
                    });
                }
                next = model_page::Next::Nothing;
            }
            _ => break,
        }
    }
    model_page::with_run(run, |r| model_page::view(run, r)).ok_or_else(gone)
}

/// Cancel: the hub stops the real slicer (`POST /v1/slicer/jobs/{id}/cancel`, which kills the OrcaSlicer process), as the
/// phone's Cancel does, and this app drops the run. Nothing is sent to a printer. A run still preparing has no slicer yet
/// and is simply dropped (the prepare writes a file and slices nothing).
#[tauri::command]
async fn model_page_cancel(state: tauri::State<'_, AppState>, run: u64) -> Result<model_page::RunView, String> {
    Ok(model_page_cancel_in(&state, run).await)
}

pub async fn model_page_cancel_in(state: &AppState, run: u64) -> model_page::RunView {
    let target = model_page::with_run(run, |r| model_page::cancel_target(r)).flatten();
    model_page::forget(run);
    let mut v = model_page::cancelled_view(run);
    if let Some(id) = target {
        let said = with_hub_keep(state, move |h| {
            let id = id.clone();
            async move { h.slicer_cancel(&id).await }
        })
        .await;
        v.line = Some(model_page::cancelled_words(said.ok()).to_string());
    }
    v
}

/// Add the sliced file to THIS printer's queue (`POST /v1/queue {adapt_job, printer}`). Starts nothing: "Print now" then
/// starts it through the queue's own start (`queue_start_entry`), where the hub's checks (the 50 degree floor among them) run.
#[tauri::command]
async fn model_page_queue(state: tauri::State<'_, AppState>, sliced_job: String, printer_id: String, printer_name: String) -> Result<model_page::Queued, String> {
    let (j, p) = (sliced_job.clone(), printer_id.clone());
    let answer = with_hub(&state, move |h| {
        let (j, p) = (j.clone(), p.clone());
        async move { h.queue_add_for(&j, &p).await }
    })
    .await?;
    model_page::queued(&answer, &printer_name)
}

/// A queued job's "Prepare again": the Library model to open the page on. `None`: it could not be told which (the screen
/// then opens Make's search on its name). A READ.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ModelSource {
    pub path: String,
    pub name: String,
}

#[tauri::command]
async fn model_page_source(state: tauri::State<'_, AppState>, entry_id: String) -> Result<Option<ModelSource>, String> {
    let snap = with_hub(&state, |h| async move { h.queue().await }).await?;
    let Some(entry) = snap.get("entries").and_then(|e| e.as_array()).and_then(|a| a.iter().find(|e| e.get("id").and_then(|i| i.as_str()) == Some(entry_id.as_str())).cloned()) else {
        return Ok(None);
    };
    let lib = with_hub(&state, |h| async move { h.library().await }).await?;
    let items: Vec<(String, String, Option<String>)> = viewer::library_match::items(&lib).into_iter().map(|i| (i.id, i.name, i.path)).collect();
    Ok(model_page::source_for(&entry, &items).map(|(path, name)| ModelSource { path, name }))
}

/// LAY FLAT on the model page (the phone's Lay flat mode): the face he clicked in the 3D view, turned so it sits on the bed.
/// `POST /v1/cad/model/edit` with one `lay_flat` step; the hub saves a NEW Library model and the original is untouched.
/// Begins at the "Lay this face flat" click and nowhere else. Touches no printer.
#[tauri::command]
async fn model_lay_flat(
    state: tauri::State<'_, AppState>,
    model_id: String,
    model_name: String,
    scene_point: Vec<f64>,
    scene_normal: Vec<f64>,
    holder: Vec<f64>,
    turn: f64,
) -> Result<modelwork::EditDone, String> {
    model_lay_flat_in(&state, &model_id, &model_name, &scene_point, &scene_normal, &holder, turn).await
}

pub async fn model_lay_flat_in(
    state: &AppState,
    model_id: &str,
    model_name: &str,
    scene_point: &[f64],
    scene_normal: &[f64],
    holder: &[f64],
    turn: f64,
) -> Result<modelwork::EditDone, String> {
    let p = modelpick::point(scene_point, "picked")?;
    let n = modelpick::point(scene_normal, "face")?;
    let h = modelpick::point(holder, "placement")?;
    let body = modelwork::edit_body(model_id, "", vec![modelpick::lay_flat_step(p, n, h, turn)]);
    let wait = state.model_wait;
    let raw = with_hub(state, move |hb| {
        let body = body.clone();
        async move { hb.patient(wait).model_edit(body).await }
    })
    .await
    .map_err(modelwork::edit_failed)?;
    modelwork::edit_done(&raw, model_name)
}

/// "Send again" on a job card the hub marked `resend`: the SAME request, never a second one. The hub's sentence comes back.
#[tauri::command]
async fn chat_owlka_resend(state: tauri::State<'_, AppState>, job_id: String) -> Result<String, String> {
    let Some(thread) = state.chat_selected() else { return Err("Open the conversation the request is in.".into()) };
    let (t, j) = (thread.clone(), job_id.clone());
    let answer = chat_call(&state, move |h| {
        let (t, j) = (t.clone(), j.clone());
        async move { h.chat_owlka_resend(&t, &j).await }
    })
    .await?;
    chat_refresh_now(&state).await;
    Ok(chat::resend_words(&answer))
}

/// "Open in Owlka" on a job card: opens Owlka itself (`owlka://`, the phone's `OwlkaWaitingLine` address). A fixed address, so
/// nothing from the hub reaches the command line. Err in words when no app on this computer takes it.
#[tauri::command]
fn open_owlka() -> Result<(), String> {
    const OWLKA: &str = "owlka://";
    #[cfg(target_os = "macos")]
    let mut cmd = std::process::Command::new("open");
    #[cfg(target_os = "windows")]
    let mut cmd = {
        let mut c = std::process::Command::new("rundll32");
        c.arg("url.dll,FileProtocolHandler");
        c
    };
    #[cfg(not(any(target_os = "macos", target_os = "windows")))]
    let mut cmd = std::process::Command::new("xdg-open");
    match cmd.arg(OWLKA).status() {
        Ok(st) if st.success() => Ok(()),
        _ => Err(OWLKA_NOT_HERE.to_string()),
    }
}

/// What "Open in Owlka" says when no app on this computer takes `owlka://`.
pub const OWLKA_NOT_HERE: &str = "Owlka is not on this computer. Open it on your phone.";

/// He names a tab. The hub keeps it as his for good; an empty name hands it back to the hub's own.
#[tauri::command]
async fn chat_rename(state: tauri::State<'_, AppState>, thread_id: String, title: String) -> Result<ChatScreen, String> {
    let body = chat::rename_body(&title);
    let t = thread_id.clone();
    chat_call(&state, move |h| {
        let (t, body) = (t.clone(), body.clone());
        async move { h.chat_thread_rename(&t, body).await }
    })
    .await?;
    chat_load_conversations(&state).await;
    Ok(chat_screen(&state))
}

/// EVERY command the window can call, in ONE list. `run()` registers it, and so does the UX sweep's bridge
/// (`sweep_bridge.rs`, behind the non-default `sweep-bridge` feature), so the sweep drives exactly the commands the app
/// ships. A macro and not a function: `generate_handler!` is typed by the runtime it is given to (Wry in the app, the
/// mock runtime in the bridge).
macro_rules! app_commands {
    () => (tauri::generate_handler![
            pair,
            pair_with_code,
            printers,
            printers_screen,
            printers_set_order,
            printers_overview,
            alert_clear_one,
            plate_cleared,
            alert_restore,
            controls_retry,
            printer_send,
            needs_you_send,
            needs_you_dismiss,
            needs_you_clear,
            needs_you_act,
            plan_resume_words,
            connection_view,
            connection_test,
            connection_forget,
            alerts_tick,
            notify_prefs,
            notify_set,
            ai_check_view,
            ai_check_set,
            chat_ask_about,
            chat_clear_subject,
            hero_timeline,
            model_for_print,
            print_files_read,
            print_elsewhere,
            plate_layout,
            find_original,
            link_original,
            gcode_settings,
            open_in_browser,
            alerts_view,
            alerts_unread,
            alerts_mark_read,
            alerts_clear,
            files,
            thumbnail,
            print_plan,
            start_print,
            transfer,
            history,
            job_detail,
            job_pictures,
            job_settings,
            job_bed,
            bed_mesh_display,
            bed_mesh_pick,
            bed_mesh_height_words,
            bed_mesh_earlier,
            bed_mesh_compare,
            usable_adjust,
            job_usable_save,
            job_picture,
            picture,
            printer_detail,
            printer_filament,
            printer_source,
            printer_source_secrets,
            printer_ask_why,
            printer_config_file,
            printer_source_file,
            printer_source_fetch,
            filament_save_colour,
            filament_weigh,
            filament_add_reel,
            filament_fullness,
            printer_snapshot,
            camera_live_open,
            camera_live_close,
            viewer_live_layer,
            link_review,
            viewer_copies,
            import_link,
            cameras_view,
            camera_playback,
            camera_jump_layer,
            printer_controls,
            printer_objects,
            printer_command,
            printer_console,
            console_send,
            panel_printer,
            panel_get,
            panel_command,
            sites_call,
            site_session_fetch,
            site_sign_in,
            console_declined,
            queue_view,
            queue_move_entry,
            queue_move_entry_to,
            queue_edit_entry,
            queues_create,
            queues_edit,
            queues_delete,
            queues_move,
            queue_choices,
            mac_places,
            mac_folder,
            mac_arrange,
            mac_resolve,
            mac_answer,
            queue_candidates,
            queue_candidate_options,
            queue_candidate_add,
            queue_gcode_open,
            queue_gcode_check,
            queue_gcode_add,
            queue_add_item,
            queue_next_up,
            lists_view,
            lists_create,
            lists_rename,
            lists_delete,
            lists_move,
            lists_add_item,
            lists_remove_item,
            lists_move_item_to_list,
            lists_reorder_item,
            lists_queue_item,
            queue_remove_entry,
            queue_start_entry,
            queue_tray_plan,
            printer_trays,
            slicing_setup,
            slicing_start,
            slicing_start_changed,
            calibration_words,
            calibration_open,
            calibration_tests,
            calibration_check,
            calibration_start,
            calibration_job,
            calibration_add_to_queue,
            slice_plate_view,
            slice_plate_set,
            slice_plate_reset,
            slice_plate_learn,
            slice_objects_row,
            slice_objects_open,
            slice_paint_row,
            slice_paint_open,
            slice_paint_brush,
            slice_paint_touch,
            slice_paint_undo,
            slice_paint_clear,
            slice_object_view,
            slice_object_settings_view,
            slice_object_set,
            slice_object_clear,
            slice_object_add_range,
            slice_object_remove_range,
            slice_object_reset,
            slice_ask_words,
            slice_ask,
            slice_ask_apply,
            slice_ask_leave_out,
            slice_ask_undo,
            slice_plan,
            slicer_settings_view,
            slicer_settings_set,
            slicer_settings_reset,
            slicer_my_presets,
            slicer_my_preset_use,
            slicer_my_preset_save,
            slicer_my_preset_rename,
            slicer_my_preset_delete,
            slicer_orca_status,
            slicer_preview_list,
            slicer_compare_start,
            slicer_compare_view,
            slice_mix_open,
            slice_mix_change,
            slice_mix_check,
            slice_mix_match,
            slice_mix_objects,
            spoolman_spools,
            spool_make_preset,
            filament_profiles_available,
            filament_profiles_search,
            filament_profile_import,
            cad_make_logo,
            cad_logo_colours,
            slicing_job,
            slicing_add_to_queue,
            modelwork_library,
            modelwork_inspect,
            modelwork_edit,
            fuse_inspect,
            fuse_apply,
            meshcombine_words,
            meshcombine_make,
            modelpick_words,
            modelwork_measure,
            modelwork_from_step,
            shapes_words,
            shapes_load,
            shapes_refresh,
            shapes_pictures,
            shapes_browse,
            shapes_open,
            shapes_edit,
            shapes_preview,
            shapes_sketch,
            shapes_build_bar,
            shapes_build,
            cad_words,
            cad_designs,
            cad_new,
            cad_seed,
            cad_open,
            cad_view,
            cad_edit,
            cad_sketch,
            cad_sketch_open,
            cad_sketch_act,
            cad_sketch_solve,
            cad_sketch_close,
            cad_preview,
            cad_model,
            cad_save,
            cad_revert,
            cad_asset,
            cad_design_picture,
            cad_export,
            cad_print_time,
            cad_slice,
            ask_capabilities,
            ask_why,
            ask_design,
            ask_design_discard,
            ask_options_words,
            ask_options,
            ask_option_picture,
            ask_option_choose,
            ask_options_discard,
            ask_search,
            ask_search_similar,
            ask_open_link,
            how_was_it_list,
            how_was_it_answer,
            how_was_it_skip_older,
            how_was_it_diagnose,
            how_was_it_photo_words,
            memory_list,
            recording_space,
            memory_forget,
            memory_forget_all,
            pairing_begin,
            pairing_search,
            pairing_step,
            pairing_submit,
            pairing_finish,
            printer_settings_open,
            printer_settings_apply,
            printer_remove_open,
            printer_remove,
            settings_page,
            settings_open_link,
            ai_helpers,
            ai_save,
            ai_make_default,
            ai_test,
            ai_remove,
            ai_sign_in_start,
            ai_sign_in_finish,
            ai_sign_in_use,
            pair_phone_code,
            chat_open,
            chat_reload,
            chat_select,
            chat_delete,
            chat_draft_save,
            chat_check_attachment,
            chat_send,
            chat_stop,
            chat_image,
            chat_takes_drops,
            chat_pick_files,
            chat_file_open,
            chat_file_reveal,
            chat_file_save,
            chat_file_share,
            chat_proposal,
            printer_files,
            printer_file_picture,
            file_picture,
            printer_file_detail,
            printer_file_history,
            printer_recent_jobs,
            folder_rename_sheet,
            folder_trash_question,
            folder_can_rename,
            folder_rename_file,
            folder_trash_file,
            start_open,
            start_confirm,
            start_card,
            start_close,
            viewer_open,
            viewer_model,
            viewer_stage,
            viewer_colours,
            viewer_layers,
            viewer_layer_window,
            viewer_jump,
            viewer_rail,
            make_home,
            meshy_form,
            meshy_start,
            meshy_resume,
            meshy_poll,
            make_open,
            make_press,
            make_colour,
            make_hand,
            make_back,
            make_option,
            make_retry,
            make_poll,
            make_slice,
            make_copies,
            make_fits,
            make_fits_prepare,
            make_size_table,
            make_size_estimate,
            make_use_copies,
            make_queue,
            make_close,
            make_arrival,
            make_import,
            outside_take,
            model_page_get,
            model_page_put,
            model_page_forget,
            model_page_loaded,
            model_page_inspect,
            model_page_slice,
            model_page_poll,
            model_page_cancel,
            model_page_queue,
            model_page_source,
            chat_owlka_resend,
            chat_rename,
            open_owlka,
            model_lay_flat,
    ])
}

#[cfg(feature = "sweep-bridge")]
pub mod sweep_bridge;

/// The UX sweep's app: `run()`'s state and command list on Tauri's test runtime, with no plugins, setup, tray or windows
/// of its own. Here and not in `sweep_bridge.rs` because `app_commands!` names the commands as this module sees them.
#[cfg(feature = "sweep-bridge")]
fn sweep_bridge_app(state: AppState) -> tauri::Result<tauri::App<tauri::test::MockRuntime>> {
    tauri::test::mock_builder()
        .manage(state)
        .manage(site_session::SiteSessions::default())
        .manage(outside::Pending::default())
        .manage(outside::Banners::default())
        .invoke_handler(app_commands!())
        .build(tauri::test::mock_context(tauri::test::noop_assets()))
}

/// The UX sweep's live camera: the REAL `camera_live_open`, with its pictures going to `on_event`, a channel the bridge
/// relays over HTTP (a webview channel cannot cross it). Only the transport differs from the app's.
#[cfg(feature = "sweep-bridge")]
fn sweep_bridge_camera_live_open(
    app: tauri::AppHandle<tauri::test::MockRuntime>,
    camera_id: String,
    note: Option<String>,
    on_event: tauri::ipc::Channel<live_camera::LiveEvent>,
) -> Result<u64, String> {
    tauri::async_runtime::block_on(camera_live_open(app, camera_id, note, on_event))
}

pub fn run() {
    tauri::Builder::default()
        // Single-instance FIRST, as its plugin requires: a second launch (Windows passes a clicked link to a new process)
        // hands its link to this window instead of opening a second app.
        .plugin(desktop_shell::single_instance())
        .plugin(tauri_plugin_deep_link::init())
        .plugin(tauri_plugin_notification::init())
        .manage(AppState::new())
        .manage(site_session::SiteSessions::default())
        .manage(outside::Pending::default())
        .manage(outside::Banners::default())
        // ONE setup. Tauri keeps only the last `.setup(...)` given, so a second one would silently drop the first (that
        // is how this merge nearly lost every banner). `the_app_has_exactly_one_setup` pins it.
        .setup(|app| {
            // THE ONLY PLACE A BANNER CAN BE SHOWN FROM. Set here, in the running app, and never in a test or a probe.
            use tauri::Manager;
            use tauri_plugin_notification::NotificationExt;
            let handle = app.handle().clone();
            let show = move |n: &notify::Notice| {
                // Numbered, and the number remembered with its printer, so a click on it opens that printer.
                let banner = outside::banner_id(&n.id);
                handle.state::<outside::Banners>().remember(banner, &n.printer_id);
                let mut b = handle.notification().builder().id(banner).title(&n.title).body(&n.body);
                if n.loud {
                    b = b.sound("default");
                }
                b.show().is_ok()
            };
            *app.state::<AppState>().notifier.lock().unwrap_or_else(|e| e.into_inner()) = Some(Box::new(show));
            desktop_shell::install(app)?;
            Ok(())
        })
        .invoke_handler(app_commands!())
        // The MakerWorld session pages (`site_session.rs`) are windows too; with the main window gone they would keep the
        // app alive with nothing to see, so they go with it.
        .on_window_event(|window, event| {
            use tauri::Manager;
            // Closing the window keeps the app in the menu bar / system tray, so notifications keep coming (gap 11).
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                desktop_shell::on_close_requested(window, api);
            }
            // A model dropped on the main window (`outside.rs` decides, `desktop_shell.rs` imports).
            if let (true, tauri::WindowEvent::DragDrop(tauri::DragDropEvent::Drop { paths, .. })) = (window.label() == "main", event) {
                desktop_shell::on_drop(window.app_handle(), paths.clone());
            }
            if window.label() == "main" && matches!(event, tauri::WindowEvent::Destroyed) {
                for (label, w) in window.app_handle().webview_windows() {
                    if label.starts_with("site-") {
                        let _ = w.destroy();
                    }
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("PrinterPilot could not start")
        .run(|app, event| match event {
            // Quit from the app menu (Cmd+Q) is a real quit: the close that follows must not hide to the tray.
            tauri::RunEvent::ExitRequested { .. } => desktop_shell::mark_quitting(),
            #[cfg(target_os = "macos")]
            tauri::RunEvent::Reopen { .. } => desktop_shell::reopen(app),
            _ => {
                let _ = app;
            }
        });
}

#[cfg(test)]
mod tests {
    use super::*;
    use relay::fake::{sample_handler, FakeHub, FakeRelay, HubBehaviour};
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::time::Duration;

    // Cut into or add onto, end to end (kept in its own file; `include!` so it shares this module's fixtures).
    include!("meshcombine/end_to_end.rs");
    include!("modelpick/end_to_end.rs");
    // Start from a basic shape, end to end: the exact requests, and that a preview is a read with no write until Build it.
    include!("shapes/end_to_end.rs");
    // The design workbench, end to end: the exact requests, nothing saved until Save, one version per Save, a go-back sends the version asked for.
    include!("cad/end_to_end.rs");
    include!("design_options/end_to_end.rs");
    // Alerts, end to end: what Clear sends, what is read back, which routes are reachable.
    include!("alerts/end_to_end.rs");
    include!("overview/end_to_end.rs");
    include!("filament/end_to_end.rs");
    // The printer's macros, config and maker firmware, end to end: GETs and the one fetch, nothing else.
    include!("printer_source/end_to_end.rs");
    // The printer console, end to end: what is sent, when, and to which route.
    include!("console/end_to_end.rs");
    // The 3D viewer and the layer preview, end to end: what is read, and that nothing else is.
    include!("viewer/end_to_end.rs");
    // The Make tab's Prepare flow, end to end: the bodies sent, and that nothing slices before the press.
    include!("make/end_to_end.rs");
    // The one model page, end to end: keeps its state, reads until Slice, slices once, queues on the chosen printer.
    include!("model_page/end_to_end.rs");
    // Meshy generation end to end: the exact requests, and the desktop never sends a key (no request reaches /v1/meshy/key).
    include!("meshy/end_to_end.rs");
    // Browsing the hub's Mac and the Queue's Add a file, end to end: GETs only until the customer adds, and the exact bodies.
    include!("queue_add/end_to_end.rs");
    // "All settings" and saved presets, end to end: reads once, then nothing until the Slice or Save click; the exact bodies.
    include!("slicer_settings/end_to_end.rs");
    include!("slice_ask/end_to_end.rs");
    include!("slice_objects/end_to_end.rs");
    // Painting on the model, end to end: one read to open, nothing written until Slice, the exact `paint` body, a refusal in words.
    include!("slice_paint/end_to_end.rs");
    // Orca's calibration prints, end to end: reads until the Slice click, one exact POST, a refusal in the hub's words, never a print.
    include!("calibration/end_to_end.rs");
    // Colour mixing, OrcaSlicer's version and the 2.5 preview, end to end: choosing sends nothing, the exact `mix` body on both
    // ways of slicing, the check never slices, Slice off on a mismatch, the 2.5 list read once, compare's body.
    include!("slice_mix/end_to_end.rs");
    // Spoolman spools and "Make a preset", and a logo from a picture: the exact writes, in order, and nothing else.
    include!("spool_preset/end_to_end.rs");

    static N: AtomicUsize = AtomicUsize::new(0);
    const CODE: &str = "ABCDEFGHJKMN";

    fn scratch(name: &str) -> PathBuf {
        let d = crate::testtmp::dir().join(format!(
            "pp-lib-{}-{name}-{}",
            std::process::id(),
            N.fetch_add(1, Ordering::SeqCst)
        ));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    /// An address that counts everyone who connects to it: the hub's "own machine" door.
    async fn decoy() -> (String, Arc<AtomicUsize>) {
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", l.local_addr().unwrap());
        let hits = Arc::new(AtomicUsize::new(0));
        let h = hits.clone();
        tokio::spawn(async move {
            while l.accept().await.is_ok() {
                h.fetch_add(1, Ordering::SeqCst);
            }
        });
        (base, hits)
    }

    struct World {
        relay: FakeRelay,
        hub: FakeHub,
        /// A machine with NO hub: a config directory that does not exist.
        tokens: PathBuf,
        app_dir: PathBuf,
    }

    async fn world(name: &str) -> World {
        world_with(name, sample_handler()).await
    }

    async fn world_with(name: &str, handler: relay::fake::Handler) -> World {
        let relay = FakeRelay::start().await;
        let hub = FakeHub::start(
            &relay.url,
            HubBehaviour { answer_pairs: true, delay: Duration::ZERO, handler },
        )
        .await;
        relay.register_code(CODE, &hub.deeplink(&relay.url, &hub.secret));
        let root = scratch(name);
        World { relay, hub, tokens: root.join("no-hub-here").join("tokens.json"), app_dir: root.join("app") }
    }

    /// SETTINGS > CONNECTION, END TO END. Paired by a code, the test asks the hub and says it answered; Forget removes this
    /// computer's pairing (its relay key is kept), and the app is back at the code screen, from which a new code pairs it
    /// again with the same key, as the real hub allows. On the hub's own computer there is nothing to forget.
    #[tokio::test]
    async fn forget_your_mac_removes_only_this_computers_pairing_and_a_new_code_pairs_again() {
        let handler: relay::fake::Handler = Arc::new(|method, path, _q, _b| match (method, path) {
            ("GET", "/v1/health") => (200, serde_json::json!({"ok": true, "version": "2.4.1", "recorder": {"writing": true, "free_gb": 41.9}, "kill_switch": false})),
            _ => (404, serde_json::json!({"reason": "no such route", "fix": ""})),
        });
        let w = world_with("forget", handler).await;
        let state = AppState::with_base("http://127.0.0.1:1".into());
        assert!(connection_forget_in(&state, Some(w.tokens.clone()), Some(w.app_dir.clone())).is_err(), "not paired by relay: nothing to forget");
        pair_with_code_in(&state, "abcd-efgh-jkmn", &w.relay.url, &w.app_dir, Default::default()).await.expect("paired");
        assert!(w.app_dir.join(PAIRING_FILE).exists() && w.app_dir.join(IDENTITY_FILE).exists());
        let t = connection_test_in(&state).await;
        assert!(t.ok, "{t:?}");
        assert_eq!(t.line, "Your Mac answered. Its PrinterPilot hub is version 2.4.1. Recorder is writing, 41 GB free.");
        // What forgetting must NOT touch: the hub's own data. Snapshot what the hub holds and has been asked, then compare.
        let (ran_before, peers_before) = (w.hub.log.lock().unwrap().ran.len(), w.hub.peers.lock().unwrap().clone());
        let after = connection_forget_in(&state, Some(w.tokens.clone()), Some(w.app_dir.clone())).expect("forgotten");
        assert!(!after.paired && after.needs_a_code, "back at the code screen: {after:?}");
        assert!(!w.app_dir.join(PAIRING_FILE).exists(), "the pairing is gone");
        assert!(w.app_dir.join(IDENTITY_FILE).exists(), "this computer's relay key is kept, so the hub does not hold two of it");
        assert!(state.relay.lock().unwrap().is_none());
        assert_eq!(w.hub.log.lock().unwrap().ran.len(), ran_before, "forgetting must send the hub nothing: it is this computer's pairing only");
        assert_eq!(*w.hub.peers.lock().unwrap(), peers_before, "the hub keeps its record of this computer (and every other device)");
        // Reversible: a NEW code from the phone pairs it again.
        w.relay.register_code("MNPQRSTUVWXY", &w.hub.deeplink(&w.relay.url, &w.hub.secret_for_next()));
        let again = pair_with_code_in(&state, "mnpq-rstu-vwxy", &w.relay.url, &w.app_dir, Default::default()).await.expect("paired again");
        assert!(again.paired && again.via_relay);
    }

    /// THE REQUEST THIS TASK EXISTS FOR. A computer with no hub on it, an address for a hub on the
    /// same machine that goes nowhere, and a code. It must pair, read the printers, and have sent
    /// NOTHING to that address; and a relaunch must still be paired without being told again.
    #[tokio::test]
    async fn off_the_hubs_machine_a_code_pairs_it_and_nothing_goes_to_a_local_address() {
        let w = world("offhub").await;
        let (lan, lan_hits) = decoy().await;
        let state = AppState::with_base(lan.clone());

        let before = connect_in(&state, Some(w.tokens.clone()), Some(w.app_dir.clone()));
        assert!(!before.paired && before.needs_a_code, "it must ask for a code, not fail: {before:?}");

        let c = pair_with_code_in(&state, "abcd-efgh-jkmn", &w.relay.url, &w.app_dir, Default::default())
            .await
            .expect("pairing with the code");
        assert!(c.paired && c.via_relay);

        let printers = with_hub(&state, |h| async move { h.printers().await }).await.expect("printers");
        assert_eq!(printers.len(), 1);
        assert_eq!(printers[0].name, "SV08 Max");
        assert_eq!(lan_hits.load(Ordering::SeqCst), 0, "a request went to the local address");
        assert_eq!(w.hub.log.lock().unwrap().ran.len(), 1, "the hub saw the request through the relay");

        // Relaunch: a fresh process, no code, same folders.
        let state2 = AppState::with_base(lan);
        let again = connect_in(&state2, Some(w.tokens.clone()), Some(w.app_dir.clone()));
        assert!(again.paired && again.via_relay && !again.needs_a_code, "{again:?}");
        with_hub(&state2, |h| async move { h.printers().await }).await.expect("printers after relaunch");
        assert_eq!(lan_hits.load(Ordering::SeqCst), 0);
        assert!(w.hub.peers.lock().unwrap().len() == 1, "relaunching must not pair a second time");
    }

    #[tokio::test]
    async fn a_wrong_code_saves_nothing_and_leaves_the_code_screen_up() {
        let w = world("wrongcode").await;
        let state = AppState::with_base("http://127.0.0.1:1".into());
        let e = pair_with_code_in(&state, "ZZZZZZZZZZZZ", &w.relay.url, &w.app_dir, Default::default())
            .await
            .unwrap_err();
        assert!(e.contains("isn't recognised"), "{e}");
        assert!(!w.app_dir.join(PAIRING_FILE).exists(), "a failed pairing must save nothing");
        assert!(state.relay_link().is_none());
        let c = connect_in(&state, Some(w.tokens.clone()), Some(w.app_dir.clone()));
        assert!(!c.paired && c.needs_a_code);
    }

    /// The hub said no (the one-time secret had been used or had expired): nothing saved.
    #[tokio::test]
    async fn a_refusal_from_the_hub_saves_nothing() {
        let w = world("refused").await;
        // The code still resolves, but to a deeplink carrying a secret the hub does not hold.
        w.relay.register_code(CODE, &w.hub.deeplink(&w.relay.url, "a-secret-that-was-already-used"));
        let state = AppState::with_base("http://127.0.0.1:1".into());
        let e = pair_with_code_in(&state, CODE, &w.relay.url, &w.app_dir, Default::default())
            .await
            .unwrap_err();
        assert_eq!(e, "That pairing code is wrong or has expired.");
        assert!(!w.app_dir.join(PAIRING_FILE).exists());
        assert!(state.relay_link().is_none());
    }

    /// On the hub's own machine the relay is never consulted, even if a pairing file is lying around.
    #[tokio::test]
    async fn on_the_hubs_own_machine_the_local_hub_wins_and_asks_for_nothing() {
        let w = world("localwins").await;
        let state = AppState::with_base("http://127.0.0.1:1".into());
        pair_with_code_in(&state, CODE, &w.relay.url, &w.app_dir, Default::default()).await.unwrap();

        let hub_dir = scratch("hubdir");
        let c = connect_in(&state, Some(hub_dir.join("tokens.json")), Some(w.app_dir.clone()));
        assert!(c.paired && !c.via_relay, "{c:?}");
        assert!(state.relay_link().is_none(), "the relay link must be dropped once the hub is local");
    }

    fn fast() -> relay::client::Timing {
        relay::client::Timing {
            request_timeout: Duration::from_millis(500),
            offline_grace: Duration::from_millis(150),
            reconnect_pause: Duration::from_millis(20),
            settle_margin: Duration::ZERO,
        }
    }

    async fn paired_state(w: &World, lan: &str) -> AppState {
        let state = AppState::with_base(lan.into()).with_relay_timing(fast());
        pair_with_code_in(&state, CODE, &w.relay.url, &w.app_dir, Default::default()).await.unwrap();
        state
    }

    /// THE GUARD AGAINST THE REAL MACHINE. A state built the way every test builds one points at scratch folders, never at
    /// `~/.config/printerpilot` (where a real hub's tokens live) nor the Downloads folder. MUTANT: have `with_base` leave
    /// `paths` as None in a test build.
    #[test]
    fn a_test_state_never_points_at_the_real_home_or_hub() {
        let s = AppState::with_base("http://127.0.0.1:1".into());
        let (tokens, app) = s.paths.clone().expect("a test state has scratch paths");
        let tmp = crate::testtmp::dir();
        assert!(tokens.starts_with(&tmp) && app.starts_with(&tmp), "{tokens:?} {app:?}");
        assert!(s.cad_dir.as_ref().unwrap().starts_with(&tmp));
        assert_ne!(Some(tokens), hubpaths::tokens_path().filter(|_| hermetic::config_is_the_real_one()));
    }

    /// Building a test state on the real hub's address is refused outright.
    #[test]
    #[should_panic(expected = "REAL hub address")]
    fn a_test_cannot_build_a_state_on_the_real_hub_address() {
        let _ = AppState::with_base(hub::DEFAULT_BASE.into());
    }

    /// Asking `hubpaths` for the real config inside a test is refused (unless a test points the override elsewhere).
    #[test]
    #[should_panic(expected = "REAL hub config")]
    fn a_test_cannot_fall_through_to_the_real_config_dir() {
        if !hermetic::config_is_the_real_one() {
            panic!("REAL hub config (override set, simulating the refusal)");
        }
        let s = AppState::with_base_unscratched("http://127.0.0.1:1".into());
        let _ = connect(&s);
    }

    async fn poll(state: &AppState) -> Result<usize, String> {
        with_hub(state, |h| async move { h.printers().await }).await.map(|p| p.len())
    }

    fn view(state: &AppState, w: &World) -> Connection {
        connect_in(state, Some(w.tokens.clone()), Some(w.app_dir.clone()))
    }

    /// THE DEAD END. The hub removes this computer and goes quiet. Before this, the screen said
    /// "didn't answer" for ever and never offered the code again. Now: after three silent answers
    /// in a row the code screen is back, with words that do not claim more than is known, and a
    /// NEW code gets the computer working again.
    #[tokio::test]
    async fn a_removed_computer_is_offered_the_code_screen_and_can_pair_again() {
        let w = world("revoked").await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        assert_eq!(poll(&state).await.unwrap(), 1);

        w.hub.peers.lock().unwrap().clear(); // the hub removes this computer
        for n in 1..SILENT_THRESHOLD {
            let e = poll(&state).await.unwrap_err();
            assert!(e.contains("isn't answering this computer"), "{e}");
            let c = view(&state, &w);
            assert!(c.paired && !c.needs_a_code, "offered the code screen after only {n} silent answer(s)");
        }
        poll(&state).await.unwrap_err();

        let c = view(&state, &w);
        assert!(!c.paired && c.needs_a_code, "the dead end is still there: {c:?}");
        let said = c.problem.unwrap();
        assert!(said.contains("removed this computer") && said.contains("very busy"), "must state the doubt: {said}");

        // The way back: a fresh code from a phone that is still connected.
        w.relay.register_code("MNPQRSTUVWXY", &w.hub.deeplink(&w.relay.url, &w.hub.secret_for_next()));
        let again = pair_with_code_in(&state, "mnpq-rstu-vwxy", &w.relay.url, &w.app_dir, Default::default())
            .await
            .expect("pairing again with a new code");
        assert!(again.paired && again.via_relay);
        // Checked BEFORE any request: a good answer also clears the run, which would hide a
        // pairing that forgot to.
        assert!(view(&state, &w).paired, "the streak must reset on a fresh pairing");
        assert_eq!(poll(&state).await.unwrap(), 1, "and it works");
    }

    /// THE OTHER DIRECTION. Neither a sleeping Mac nor a dead network may ever put the code screen
    /// up or say the computer was removed.
    #[tokio::test]
    async fn a_sleeping_hub_and_a_dead_network_never_offer_the_code_screen() {
        // A sleeping Mac: the relay says so (peer-offline), so each answer is HubOffline.
        let w = world("asleep").await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let routing = w.hub.identity.routing_public_b64();
        drop(w.hub);
        for _ in 0..50 {
            if !w.relay.is_online(&routing) {
                break;
            }
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
        for _ in 0..(SILENT_THRESHOLD + 2) {
            let e = poll(&state).await.unwrap_err();
            assert!(e.contains("asleep or offline"), "{e}");
        }
        let c = connect_in(&state, Some(w.tokens.clone()), Some(w.app_dir.clone()));
        assert!(c.paired && !c.needs_a_code, "a sleeping Mac was reported as a removal: {c:?}");

        // A dead network: the relay cannot be reached at all.
        let dir = scratch("dead-net");
        let identity = RelayIdentity::load_or_create(&dir.join(IDENTITY_FILE)).unwrap();
        let dead = PairedHub {
            relay_url: "http://127.0.0.1:1".into(),
            hub_routing: STANDARD_KEY.into(),
            hub_box: STANDARD_KEY.into(),
            phone_routing: identity.routing_public_b64(),
        };
        relay::store::save(&dir.join(PAIRING_FILE), &dead).unwrap();
        let state = AppState::with_base("http://127.0.0.1:1".into()).with_relay_timing(fast());
        let tokens = dir.join("no-hub").join("tokens.json");
        assert!(connect_in(&state, Some(tokens.clone()), Some(dir.clone())).paired);
        for _ in 0..(SILENT_THRESHOLD + 2) {
            assert!(poll(&state).await.is_err());
        }
        let c = connect_in(&state, Some(tokens), Some(dir));
        assert!(c.paired && !c.needs_a_code, "a dead network was reported as a removal: {c:?}");
    }

    /// One answer in between breaks the run: silence has to be UNBROKEN to count.
    #[tokio::test]
    async fn a_good_answer_in_the_middle_resets_the_count() {
        let w = world("reset").await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let (routing, boxk) = w.hub.peers.lock().unwrap().iter().next().map(|(a, b)| (a.clone(), b.clone())).unwrap();
        for _ in 0..2 {
            w.hub.peers.lock().unwrap().clear();
            for _ in 0..(SILENT_THRESHOLD - 1) {
                poll(&state).await.unwrap_err();
            }
            w.hub.peers.lock().unwrap().insert(routing.clone(), boxk.clone());
            assert_eq!(poll(&state).await.unwrap(), 1);
        }
        assert!(view(&state, &w).paired, "silence that was interrupted by answers must not add up");
    }

    const STANDARD_KEY: &str = "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE=";

    // ---------------------------------------------------------------------------- Jobs, end to end
    //
    // The commands below are driven for real: a computer with no hub on it, paired by a code,
    // asking a fake hub that serves the hub's OWN recorded output (`tests/fixtures/jobs_wire.json`).

    const JOBS_WIRE: &str = include_str!("../tests/fixtures/jobs_wire.json");

    /// A hub with two printers. `sv08` serves the fixture; `u1`'s prints fail with a 500.
    fn jobs_handler(u1_prints_fail: bool) -> relay::fake::Handler {
        jobs_handler_with(u1_prints_fail, 200)
    }

    /// `ledger_status`: what `GET /v1/ledger/attempts` answers (200, 404 for a hub without the
    /// ledger, 500 for one that is broken).
    fn jobs_handler_with(u1_prints_fail: bool, ledger_status: u16) -> relay::fake::Handler {
        let wire: serde_json::Value = serde_json::from_str(JOBS_WIRE).unwrap();
        Arc::new(move |method, path, query, _body| {
            use serde_json::json;
            if method != "GET" {
                return (405, json!({"reason": "a test hub that only reads", "fix": ""}));
            }
            match path {
                "/v1/printers" => (
                    200,
                    json!([
                        {"id": "sv08", "name": "SV08 Max", "online": true, "state": "printing"},
                        {"id": "u1", "name": "Snapmaker U1", "online": true, "state": "idle"}
                    ]),
                ),
                "/v1/folder/files" => (
                    200,
                    json!({"path": "/p", "name": "p", "folders": 0, "truncated": false, "items": [
                        {"path": "/p/Dragon_Wing_SV08Max.gcode", "name": "Dragon_Wing_SV08Max.gcode", "kind": "gcode", "has_thumbnail": true}
                    ]}),
                ),
                "/v1/printers/sv08/prints" => (200, wire["prints"].clone()),
                "/v1/printers/u1/prints" if u1_prints_fail => (500, json!({"reason": "The hub hit an unexpected error.", "fix": "Try again."})),
                "/v1/printers/u1/prints" => (200, json!([])),
                "/v1/ledger/attempts" if ledger_status == 200 => (200, wire["attempts"].clone()),
                "/v1/ledger/attempts" => (ledger_status, json!({"reason": "ledger trouble", "fix": ""})),
                "/v1/recordings/sv08-20250723T120000/index" => {
                    assert_eq!(query["max"], "400", "the app must ask the hub to thin the index");
                    (200, wire["indexes"]["sv08-20250723T120000"].clone())
                }
                p if p.starts_with("/v1/recordings/sv08-20250723T120000/thumb/")
                    || p.starts_with("/v1/recordings/sv08-20250723T120000/frame/") =>
                {
                    (200, json!({"content_type": "image/jpeg", "data_b64": wire["jpeg_b64"].clone()}))
                }
                _ => (404, json!({"reason": "no such route", "fix": ""})),
            }
        })
    }

    fn reads_only(w: &World) {
        let log = w.hub.log.lock().unwrap();
        assert!(!log.ran.is_empty(), "the hub saw nothing, so this proves nothing");
        for (_, method, path, _, _) in log.ran.iter() {
            assert_eq!(method, "GET", "a Jobs command sent {method} {path}");
        }
    }

    #[tokio::test]
    async fn jobs_history_over_the_relay_lists_every_print_newest_first() {
        let w = world_with("jobs-history", jobs_handler(false)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let h = history_in(&state).await.expect("history");
        assert_eq!(h.rows.len(), 4);
        assert_eq!(h.count_text, "4 prints");
        assert!(h.problem.is_none());
        assert_eq!(h.rows[0].title, "Boat");
        assert_eq!(h.rows[0].printer_name.as_deref(), Some("SV08 Max"));
        // The folder supplied the picture for the one file it still holds.
        let dragon = h.rows.iter().find(|r| r.title == "Dragon Wing SV08Max").unwrap();
        assert_eq!(dragon.thumb.path.as_deref(), Some("/p/Dragon_Wing_SV08Max.gcode"));
        reads_only(&w);
    }

    #[tokio::test]
    async fn one_printer_failing_does_not_hide_the_others_and_says_so() {
        let w = world_with("jobs-partial", jobs_handler(true)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let h = history_in(&state).await.expect("one printer's failure must not fail the screen");
        assert_eq!(h.rows.len(), 4, "the printer that answered is still shown");
        let said = h.problem.expect("a short list must never pass for a short history");
        assert!(said.contains("could not be loaded") && said.contains("unexpected error"), "{said}");
    }

    #[tokio::test]
    async fn when_no_printer_can_be_read_it_is_an_error_and_not_an_empty_history() {
        let handler: relay::fake::Handler = Arc::new(|_, path, _, _| match path {
            "/v1/printers" => (200, serde_json::json!([{"id": "sv08", "name": "SV08 Max", "online": true, "state": "idle"}])),
            _ => (500, serde_json::json!({"reason": "The hub hit an unexpected error.", "fix": "Try again."})),
        });
        let w = world_with("jobs-allfail", handler).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let e = history_in(&state).await.expect_err("an empty list here would read as 'no prints yet'");
        assert!(e.contains("unexpected error"), "{e}");
    }

    #[tokio::test]
    async fn a_job_detail_is_built_from_what_the_hub_recorded_and_sends_nothing() {
        let w = world_with("jobs-detail", jobs_handler(false)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let d = job_detail_in(&state, "sv08", "sv08-20250723T120000").await.expect("detail");
        assert_eq!(d.printer_name.as_deref(), Some("SV08 Max"));
        assert_eq!(d.detail.headline, "Failed");
        assert!(d.detail.has_ledger_record);
        assert!(d.has_pictures, "this print has three frames on the hub");
        // What the screen needs to ask the hub for this print's kept G-code ("Layers"): the printer's file and its start.
        assert_eq!((d.file.as_str(), d.started_at.as_str()), ("Owl_Beacon_U1_5h48m.gcode", "2025-07-23T12:00:00+00:00"));
        reads_only(&w);
        let e = job_detail_in(&state, "sv08", "no-such-print").await.expect_err("an unknown print");
        assert!(e.contains("no longer lists"), "{e}");
    }

    #[tokio::test]
    async fn the_rewind_asks_the_hub_for_a_thinned_index_and_marks_the_flags() {
        let w = world_with("jobs-pictures", jobs_handler(false)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = job_pictures_in(&state, "sv08", "sv08-20250723T120000").await.expect("pictures");
        assert_eq!(v.entries.len(), 3, "the hub's own index of the print");
        assert!(v.problem.is_none() && v.note.is_none());
        assert_eq!(v.entries.iter().map(|e| e.layer).collect::<Vec<_>>(), [Some(0), Some(41), Some(58)]);
        // The pause (13:00) and the printer's error (13:01) are both nearest the 13:00 picture.
        assert_eq!(v.marks, [1], "one tick where the trouble was, not one per flag");
        reads_only(&w);
        // A print the hub holds no frames for is told so, in words, and is not asked about.
        let none = job_pictures_in(&state, "sv08", "sv08-20250723T080000").await.expect("pictures");
        assert!(none.entries.is_empty());
        assert_eq!(none.problem.unwrap().text, "The hub kept no pictures of this print.");
        let asked: Vec<String> = w.hub.log.lock().unwrap().ran.iter().map(|r| r.2.clone()).collect();
        assert!(
            !asked.iter().any(|p| p.contains("sv08-20250723T080000/index")),
            "a certain empty answer must not cost a request: {asked:?}"
        );
    }

    #[tokio::test]
    async fn one_picture_comes_back_as_something_an_img_tag_can_show_and_the_time_survives_the_trip() {
        let w = world_with("jobs-picture", jobs_handler(false)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let url = job_picture_in(&state, "sv08-20250723T120000", "2025-07-23T13:00:00Z", true)
            .await
            .expect("picture")
            .expect("the hub had one");
        assert!(url.starts_with("data:image/jpeg;base64,"), "{url}");
        assert!(url.len() > "data:image/jpeg;base64,".len() + 20);
        let asked: Vec<String> = w.hub.log.lock().unwrap().ran.iter().map(|r| r.2.clone()).collect();
        assert!(
            asked.iter().any(|p| p.ends_with("/thumb/2025-07-23T13%3A00%3A00Z")),
            "the time's colons must be encoded in the path: {asked:?}"
        );
        // A frame near no recorded time is a normal answer, not an error.
        let gone = job_picture_in(&state, "someone-elses-job", "2025-07-23T13:00:00Z", false).await.expect("404 is not an error");
        assert!(gone.is_none());
        reads_only(&w);
    }

    #[tokio::test]
    async fn a_hub_with_no_ledger_or_a_broken_one_still_gets_the_screen_the_recorder_can_tell() {
        for status in [404u16, 500] {
            let w = world_with(&format!("jobs-noledger-{status}"), jobs_handler_with(false, status)).await;
            let state = paired_state(&w, "http://127.0.0.1:1").await;
            let d = job_detail_in(&state, "sv08", "sv08-20250723T120000")
                .await
                .unwrap_or_else(|e| panic!("a ledger answering {status} must not take the screen with it: {e}"));
            assert!(!d.detail.has_ledger_record, "{status}");
            // What the recorder alone knows is still there: the printer's own sentence.
            let said = serde_json::to_string(&d.detail).unwrap();
            assert!(said.contains("filament ran out on head 3") || said.contains("Filament ran out on head 3"), "{said}");
        }
    }

    #[tokio::test]
    async fn a_ledger_that_answers_404_is_an_empty_ledger_and_not_an_error() {
        let w = world_with("jobs-ledger404", jobs_handler_with(false, 404)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let got = with_hub(&state, |h| async move { h.ledger_attempts("sv08").await }).await;
        assert_eq!(got.expect("404 is 'nothing recorded'").len(), 0);
        // And a 500 IS an error at this level (the command above chooses to carry on without it).
        let w = world_with("jobs-ledger500", jobs_handler_with(false, 500)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        assert!(with_hub(&state, |h| async move { h.ledger_attempts("sv08").await }).await.is_err());
    }

    // ------------------------------------------------------------------ Print details: usable parts, settings, bed

    const PRINT: &str = "sv08-20250723T120000";
    const ATTEMPT: &str = "01M5265YSDVMYN4ZD4D6RFF2YX";

    /// The jobs hub, with the first attempt made to carry settings and a bed (`settings`: what `/settings` answers, `bed`: what
    /// `/bed-mesh` answers) and `/usable` accepting a POST.
    fn details_handler(settings: (u16, serde_json::Value), bed: (u16, serde_json::Value), captured: bool) -> relay::fake::Handler {
        let mut wire: serde_json::Value = serde_json::from_str(JOBS_WIRE).unwrap();
        if captured {
            wire["attempts"][0]["settings_status"] = "captured".into();
            wire["attempts"][0]["bed_mesh_status"] = "captured".into();
        }
        let base = jobs_handler_with(false, 200);
        let settings_path = printdetails::settings_path(ATTEMPT);
        let bed_path = printdetails::bed_path(ATTEMPT);
        let usable_path = printdetails::usable_path(ATTEMPT);
        Arc::new(move |method, path, query, body| {
            use serde_json::json;
            if method == "GET" && path == "/v1/ledger/attempts" {
                return (200, wire["attempts"].clone());
            }
            if method == "GET" && path == settings_path {
                return settings.clone();
            }
            if method == "GET" && path == bed_path {
                return bed.clone();
            }
            if method == "POST" && path == usable_path {
                return (200, json!({"attempt_id": "NEWER", "usable_objects": body["usable"], "attempted_objects": body["attempted"]}));
            }
            base(method, path, query, body)
        })
    }

    fn settings_ok() -> (u16, serde_json::Value) {
        (200, serde_json::json!({"attempt_id": ATTEMPT, "count": 2, "settings": {"layer_height": "0.2", "enable_support": 1}}))
    }
    fn bed_ok() -> (u16, serde_json::Value) {
        (200, serde_json::json!({"attempt_id": ATTEMPT, "status": "captured",
            "mesh": {"mesh": [[0.0, 0.1], [0.1, 0.2]], "profile": "default"}}))
    }
    fn none_404() -> (u16, serde_json::Value) {
        (404, serde_json::json!({"reason": "The hub did not record the settings for this print.", "fix": ""}))
    }

    #[tokio::test]
    async fn the_detail_offers_the_usable_card_and_the_bed_and_still_only_reads() {
        let w = world_with("pd-detail", details_handler(settings_ok(), bed_ok(), true)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let d = job_detail_in(&state, "sv08", PRINT).await.expect("detail");
        let u = d.usable.expect("a failed print has ended: the question is asked");
        assert_eq!((u.attempted, u.usable), (1, 1), "nothing recorded: one part, one usable");
        assert_eq!(d.bed.expect("the hub holds a bed").state, printdetails::BedState::Captured);
        reads_only(&w);
        // A print the ledger has no record of has nothing to attach an answer to and no bed to show.
        let cube = job_detail_in(&state, "sv08", "sv08-20250723T144000").await.expect("detail without a ledger record");
        assert!(cube.usable.is_none() && cube.bed.is_none());
    }

    #[tokio::test]
    async fn the_settings_are_asked_for_by_the_prints_attempt_and_worded_in_rust() {
        let w = world_with("pd-settings", details_handler(settings_ok(), bed_ok(), true)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = job_settings_in(&state, "sv08", PRINT).await.expect("settings");
        assert!(v.recorded);
        assert_eq!(v.key_lines[0].label, "Layer height");
        assert_eq!(v.key_lines[0].value, "0.2 mm");
        assert_eq!(v.key_lines[1].value, "On");
        let asked: Vec<String> = w.hub.log.lock().unwrap().ran.iter().map(|r| r.2.clone()).collect();
        assert!(asked.contains(&format!("/v1/ledger/attempts/{ATTEMPT}/settings")), "{asked:?}");
        reads_only(&w);
    }

    #[tokio::test]
    async fn a_404_for_settings_is_said_as_none_recorded_and_so_is_a_hub_that_gave_no_hint() {
        // The hint says captured and the route answers 404.
        let w = world_with("pd-settings-404", details_handler(none_404(), bed_ok(), true)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = job_settings_in(&state, "sv08", PRINT).await.expect("a 404 is an answer");
        assert!(!v.recorded);
        assert_eq!(v.none_words.as_deref(), Some("The hub recorded no slicer settings for this print."));
        // No hint: the hub is not even asked.
        let w = world_with("pd-settings-nohint", details_handler(settings_ok(), bed_ok(), false)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = job_settings_in(&state, "sv08", PRINT).await.expect("none");
        assert!(!v.recorded);
        let asked: Vec<String> = w.hub.log.lock().unwrap().ran.iter().map(|r| r.2.clone()).collect();
        assert!(!asked.iter().any(|p| p.ends_with("/settings")), "nothing is asked for what the hub says it lacks: {asked:?}");
    }

    #[tokio::test]
    async fn a_settings_read_that_failed_is_an_error_and_not_a_claim_that_none_were_recorded() {
        let boom = (500, serde_json::json!({"reason": "The hub hit an unexpected error.", "fix": "Try again."}));
        let w = world_with("pd-settings-500", details_handler(boom, bed_ok(), true)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let e = job_settings_in(&state, "sv08", PRINT).await.expect_err("could not ask");
        assert!(e.contains("unexpected error"), "{e}");
    }

    #[tokio::test]
    async fn the_bed_comes_back_as_a_grid_or_as_words_and_never_as_a_flat_bed() {
        let w = world_with("pd-bed", details_handler(settings_ok(), bed_ok(), true)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = job_bed_in(&state, "sv08", PRINT).await.expect("bed");
        assert_eq!(v.state, "captured");
        assert_eq!(v.mesh.as_ref().unwrap(), &vec![vec![0.0, 0.1], vec![0.1, 0.2]]);
        assert_eq!(v.profile.as_deref(), Some("default"));
        reads_only(&w);
        // The route failing is "couldn't be loaded", said in words.
        let boom = (500, serde_json::json!({"reason": "The hub hit an unexpected error.", "fix": "Try again."}));
        let w = world_with("pd-bed-500", details_handler(settings_ok(), boom, true)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = job_bed_in(&state, "sv08", PRINT).await.expect("a failed read is words");
        assert!(v.mesh.is_none());
        assert!(v.words.unwrap().contains("couldn't be loaded"));
        // A bed the list already says is unsupported is not fetched.
        let mut wire: serde_json::Value = serde_json::from_str(JOBS_WIRE).unwrap();
        wire["attempts"][0]["bed_mesh_status"] = "unsupported".into();
        let base = jobs_handler_with(false, 200);
        let h: relay::fake::Handler = Arc::new(move |m, p, q, b| {
            if p == "/v1/ledger/attempts" {
                return (200, wire["attempts"].clone());
            }
            base(m, p, q, b)
        });
        let w = world_with("pd-bed-unsupported", h).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = job_bed_in(&state, "sv08", PRINT).await.expect("bed");
        assert_eq!(v.state, "unsupported");
        assert!(v.words.unwrap().contains("not the same as a flat bed"));
        let asked: Vec<String> = w.hub.log.lock().unwrap().ran.iter().map(|r| r.2.clone()).collect();
        assert!(!asked.iter().any(|p| p.ends_with("/bed-mesh")), "{asked:?}");
    }

    #[tokio::test]
    async fn saving_the_usable_count_posts_exactly_usable_and_attempted_to_the_prints_attempt() {
        let w = world_with("pd-save", details_handler(settings_ok(), bed_ok(), true)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        job_usable_save_in(&state, "sv08", PRINT, 3, 4).await.expect("saved");
        let log = w.hub.log.lock().unwrap();
        let posts: Vec<_> = log.ran.iter().filter(|r| r.1 != "GET").collect();
        assert_eq!(posts.len(), 1, "one write and no more: {posts:?}");
        assert_eq!(posts[0].1, "POST");
        assert_eq!(posts[0].2, format!("/v1/ledger/attempts/{ATTEMPT}/usable"));
        assert_eq!(posts[0].4, serde_json::json!({"usable": 3, "attempted": 4}));
    }

    #[tokio::test]
    async fn a_print_the_hub_restarted_in_gets_its_answer_on_the_attempt_that_saw_it_end() {
        let mut wire: serde_json::Value = serde_json::from_str(JOBS_WIRE).unwrap();
        let mut later = wire["attempts"][0].clone();
        later["attempt_id"] = "LATER".into();
        later["started_at"] = "2025-07-23T12:30:00Z".into();
        wire["attempts"].as_array_mut().unwrap().push(later);
        let base = jobs_handler_with(false, 200);
        let h: relay::fake::Handler = Arc::new(move |m, p, q, b| {
            if p == "/v1/ledger/attempts" {
                return (200, wire["attempts"].clone());
            }
            if m == "POST" {
                return (200, serde_json::json!({"attempt_id": "NEW"}));
            }
            base(m, p, q, b)
        });
        let w = world_with("pd-save-last", h).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        job_usable_save_in(&state, "sv08", PRINT, 1, 2).await.expect("saved");
        let log = w.hub.log.lock().unwrap();
        let post = log.ran.iter().find(|r| r.1 == "POST").expect("one write");
        assert_eq!(post.2, "/v1/ledger/attempts/LATER/usable");
    }

    #[tokio::test]
    async fn a_count_the_hub_would_refuse_is_never_sent_and_a_refusal_is_said() {
        let w = world_with("pd-save-bad", details_handler(settings_ok(), bed_ok(), true)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let e = job_usable_save_in(&state, "sv08", PRINT, 5, 4).await.expect_err("more usable than printed");
        assert!(e.contains("more than"), "{e}");
        assert!(w.hub.log.lock().unwrap().ran.is_empty(), "nothing at all reached the hub");
        // An unknown print has nothing to attach it to.
        let e = job_usable_save_in(&state, "sv08", "no-such-print", 1, 1).await.expect_err("unknown print");
        assert!(e.contains("no longer lists"), "{e}");
    }

    // ------------------------------------------------------------------ Printer detail, end to end

    const DETAIL_WIRE: &str = include_str!("../tests/fixtures/printer_detail_wire.json");

    /// `analytics_status`: what `GET /v1/printers/sv08/analytics` answers. `snapshot_status`: the camera.
    fn detail_handler(analytics_status: u16, snapshot_status: u16) -> relay::fake::Handler {
        let wire: serde_json::Value = serde_json::from_str(DETAIL_WIRE).unwrap();
        Arc::new(move |method, path, _query, _body| {
            use serde_json::json;
            if method != "GET" {
                return (405, json!({"reason": "a test hub that only reads", "fix": ""}));
            }
            match path {
                "/v1/printers/sv08" => (200, wire["printers"][0].clone()),
                "/v1/printers/u1" => (200, wire["printers"][1].clone()),
                "/v1/printers/sv08/analytics" if analytics_status == 200 => (200, wire["analytics"]["sv08"].clone()),
                "/v1/printers/sv08/analytics" => (
                    analytics_status,
                    json!({"reason": "The hub could not read its ETA history.", "fix": "Check the hub's disk and try again."}),
                ),
                "/v1/cameras/sv08-cam/snapshot" if snapshot_status == 200 => {
                    (200, json!({"content_type": "image/jpeg", "data_b64": wire["jpeg_b64"].clone()}))
                }
                "/v1/cameras/sv08-cam/snapshot" => {
                    (snapshot_status, json!({"reason": "The printer's camera is not responding.", "fix": "Check that the camera is plugged in."}))
                }
                _ => (404, json!({"reason": "no such route", "fix": ""})),
            }
        })
    }

    #[tokio::test]
    async fn the_printer_detail_is_built_from_the_hubs_answers_and_only_reads() {
        let w = world_with("detail-ok", detail_handler(200, 200)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let d = printer_detail_in(&state, "sv08").await.expect("detail");
        assert_eq!(d.name, "SV08 Max");
        assert_eq!(d.temps.len(), 3);
        assert_eq!(d.alerts.len(), 2);
        assert_eq!(d.charts.len(), 2, "speed profile and finish estimate");
        assert!(d.charts_note.is_none());
        let cam = d.camera.expect("camera");
        let still = printer_snapshot_in(&state, &cam.id).await.expect("still").expect("a picture");
        assert!(still.starts_with("data:image/jpeg;base64,"), "{still}");
        reads_only(&w);
        // And an offline printer is not asked for charts at all.
        w.hub.log.lock().unwrap().ran.clear();
        let off = printer_detail_in(&state, "u1").await.expect("offline detail");
        assert!(off.temps.is_empty() && off.charts.is_empty());
        assert!(
            w.hub.log.lock().unwrap().ran.iter().all(|(_, _, path, _, _)| !path.contains("analytics")),
            "an offline printer was asked for analytics"
        );
    }

    /// The charts have their own route. When it refuses, the screen keeps everything else and quotes the hub.
    #[tokio::test]
    async fn a_refused_chart_route_leaves_the_rest_of_the_screen_and_quotes_the_hub() {
        let w = world_with("detail-charts-503", detail_handler(503, 200)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let d = printer_detail_in(&state, "sv08").await.expect("the screen still loads");
        assert!(d.charts.is_empty());
        let note = d.charts_note.expect("a sentence where the charts would be");
        assert!(note.contains("could not read its ETA history"), "{note}");
        assert_eq!(d.temps.len(), 3);
        assert_eq!(d.alerts.len(), 2);
    }

    #[tokio::test]
    async fn a_refused_camera_is_an_error_with_the_hubs_sentence_and_not_an_empty_picture() {
        let w = world_with("detail-cam-503", detail_handler(200, 503)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let e = printer_snapshot_in(&state, "sv08-cam").await.expect_err("a refusal");
        assert!(e.contains("camera is not responding"), "{e}");
    }

    // ------------------------------------------------------------------ Cameras, end to end

    /// A hub with one printer, two recordings (one running) and a 5,000-picture index that answers `from`/`to`/`limit`
    /// like the real one. Anything but a GET is refused, and the index route REFUSES a request with no `from`.
    fn cameras_handler(index_status: u16) -> relay::fake::Handler {
        use serde_json::json;
        let wire: serde_json::Value = serde_json::from_str(DETAIL_WIRE).unwrap();
        let start = chrono::Utc::now().timestamp_millis() - 5_000 * 1000;
        Arc::new(move |method, path, query, _body| {
            if method != "GET" {
                return (405, json!({"reason": "a test hub that only reads", "fix": ""}));
            }
            let iso = |ms: i64| chrono::DateTime::from_timestamp_millis(ms).unwrap().format("%Y-%m-%dT%H:%M:%SZ").to_string();
            match path {
                "/v1/printers" => (200, json!([wire["printers"][0].clone()])),
                "/v1/printers/sv08" => (200, wire["printers"][0].clone()),
                "/v1/printers/sv08/recordings" => (200, json!([
                    {"job_id": "run1", "file": "Dragon_Wing.gcode", "started_at": iso(start), "ended_at": null, "outcome": null,
                     "frames": 5000, "has_video": false,
                     "flags": [{"at": iso(start + 60_000), "layer": 3, "kind": "pause", "text": "Paused for a filament change."}]},
                    {"job_id": "old1", "file": "Benchy.gcode", "started_at": iso(start - 9_000_000), "ended_at": iso(start - 8_000_000),
                     "outcome": "complete", "frames": 10, "has_video": false, "flags": []}
                ])),
                "/v1/recordings/run1/index" if index_status != 200 => {
                    (index_status, json!({"reason": "The hub could not read its pictures.", "fix": "Check the hub's disk."}))
                }
                "/v1/recordings/run1/index" => {
                    let get = |k: &str| query.get(k).and_then(|v| v.as_str()).and_then(|v| v.parse::<i64>().ok());
                    if let Some(max) = get("max") {
                        // The real hub's `?max=`: thinned evenly to at most `max`, whole recording.
                        let step = ((5_000 + max - 1) / max.max(1)).max(1);
                        let rows: Vec<serde_json::Value> = (0..5_000)
                            .step_by(step as usize)
                            .map(|i| start + i * 1000)
                            .map(|t| json!({"at": iso(t), "layer": (t - start) / 60_000, "state": "printing"}))
                            .collect();
                        return (200, json!(rows));
                    }
                    let Some(from) = get("from") else {
                        return (400, json!({"reason": "the whole index was requested", "fix": ""}));
                    };
                    let limit = get("limit").unwrap_or(i64::MAX) as usize;
                    let to = get("to");
                    let rows: Vec<serde_json::Value> = (0..5_000)
                        .map(|i| start + i * 1000)
                        .filter(|t| *t >= from && to.map_or(true, |x| *t <= x))
                        .take(limit)
                        .map(|t| json!({"at": iso(t), "layer": (t - start) / 60_000, "state": "printing"}))
                        .collect();
                    (200, json!(rows))
                }
                p if p.starts_with("/v1/recordings/run1/thumb/") || p.starts_with("/v1/recordings/run1/frame/") => {
                    (200, json!({"content_type": "image/jpeg", "data_b64": wire["jpeg_b64"].clone()}))
                }
                _ => (404, json!({"reason": "no such route", "fix": ""})),
            }
        })
    }

    /// Every request the hub ran was a GET to a route in `cameras::ROUTES`.
    fn cameras_only_read_listed_routes(w: &World) {
        let log = w.hub.log.lock().unwrap();
        assert!(!log.ran.is_empty(), "the hub saw nothing, so this proves nothing");
        for (_, method, path, _, _) in log.ran.iter() {
            assert_eq!(method, "GET", "the Cameras screen sent {method} {path}");
            let shape: Vec<&str> = path.split('/').collect();
            let listed = cameras::ROUTES.iter().any(|(_, t)| {
                let t: Vec<&str> = t.split('/').collect();
                t.len() == shape.len() && t.iter().zip(&shape).all(|(a, b)| a.starts_with('{') || a == b)
            });
            assert!(listed, "{path} is not in cameras::ROUTES");
        }
    }

    const TWO_CAMERAS_WIRE: &str = include_str!("../tests/fixtures/two_cameras_wire.json");

    /// A hub whose one printer lists `which` ("one" or "two") of the contract's camera shapes, and gives a still for each camera id.
    fn two_cameras_handler(which: &'static str) -> relay::fake::Handler {
        use serde_json::json;
        let wire: serde_json::Value = serde_json::from_str(TWO_CAMERAS_WIRE).unwrap();
        Arc::new(move |method, path, _query, _body| {
            if method != "GET" {
                return (405, json!({"reason": "a test hub that only reads", "fix": ""}));
            }
            match path {
                "/v1/printers" => (200, json!([wire[which].clone()])),
                "/v1/cameras/sv08-cam/snapshot" | "/v1/cameras/sv08-xcam-front/snapshot" => {
                    (200, json!({"content_type": "image/jpeg", "data_b64": wire["jpeg_b64"].clone()}))
                }
                _ => (404, json!({"reason": "no such route", "fix": ""})),
            }
        })
    }

    fn snapshot_paths(w: &World) -> Vec<String> {
        w.hub.log.lock().unwrap().ran.iter().map(|(_, _, path, _, _)| path.clone()).filter(|p| p.contains("/snapshot")).collect()
    }

    /// TWO CAMERAS, END TO END (the hub's "Additional cameras"): the screen is told to draw a switcher with both names in
    /// the hub's order, and a still asked for with the SECOND camera's id goes to that camera's route and to no other.
    #[tokio::test]
    async fn two_cameras_give_a_switcher_and_the_still_request_carries_the_selected_camera() {
        let w = world_with("cameras-two", two_cameras_handler("two")).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let grid = cameras::cameras_view_in(&state).await.expect("grid");
        let first = &grid.tiles[0];
        assert_eq!(first.choices.iter().map(|c| c.name.as_str()).collect::<Vec<_>>(), ["Chamber", "Front"]);
        assert_eq!(first.choices.iter().map(|c| c.extra).collect::<Vec<_>>(), [false, true]);
        assert!(!first.extra, "cameras[0] is the printer's own and keeps its timeline");
        let front = &first.choices[1];
        let still = printer_snapshot_in(&state, &front.camera_id).await.expect("still").expect("a picture");
        assert!(still.starts_with("data:image/jpeg;base64,"), "{still}");
        assert_eq!(snapshot_paths(&w), ["/v1/cameras/sv08-xcam-front/snapshot"], "only the selected camera is asked for");
        let own = printer_snapshot_in(&state, &first.choices[0].camera_id).await.expect("still").expect("a picture");
        assert!(own.starts_with("data:image/jpeg;base64,"));
        assert_eq!(snapshot_paths(&w).last().map(String::as_str), Some("/v1/cameras/sv08-cam/snapshot"));
    }

    /// One camera (an older hub): no switcher, and the camera answers exactly as before.
    #[tokio::test]
    async fn one_camera_gives_no_switcher_and_behaves_as_before() {
        let w = world_with("cameras-one", two_cameras_handler("one")).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let grid = cameras::cameras_view_in(&state).await.expect("grid");
        assert_eq!(grid.tiles.len(), 1);
        assert!(grid.tiles[0].choices.is_empty(), "one camera: nothing to switch between");
        assert!(!grid.tiles[0].extra);
        let still = printer_snapshot_in(&state, &grid.tiles[0].camera_id).await.expect("still").expect("a picture");
        assert!(still.starts_with("data:image/jpeg;base64,"));
        assert_eq!(snapshot_paths(&w), ["/v1/cameras/sv08-cam/snapshot"]);
    }

    #[tokio::test]
    async fn the_cameras_screen_reads_a_window_of_a_five_thousand_picture_print_and_only_reads() {
        let w = world_with("cameras-ok", cameras_handler(200)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let grid = cameras::cameras_view_in(&state).await.expect("grid");
        assert_eq!(grid.tiles.len(), 1);
        let v = cameras::playback_in(&state, "sv08", None, cameras::Focus::Latest).await.expect("playback");
        assert_eq!(v.phase, cameras::Phase::Ready);
        assert_eq!(v.selected_job.as_deref(), Some("run1"), "the running recording opens");
        assert!(v.running && v.has_earlier && !v.has_later);
        assert!((1100..=1300).contains(&v.frames.len()), "one twenty-minute window, not 5,000: {}", v.frames.len());
        assert_eq!(v.recordings.len(), 2);
        assert_eq!(v.recordings[0].title, "Dragon_Wing");
        // Earlier slides back; the flag, which is 60 s in, is then on screen.
        let first = v.frames[0].at_ms;
        let e = cameras::playback_in(&state, "sv08", Some("run1"), cameras::Focus::Earlier { from_ms: first }).await.unwrap();
        assert!(e.frames.last().unwrap().at_ms < first);
        // A picture, for a frame the window holds.
        let pic = job_picture_in(&state, "run1", &v.frames[0].at, true).await.unwrap();
        assert!(pic.unwrap().starts_with("data:image/jpeg;base64,"));
        cameras_only_read_listed_routes(&w);
        let ran = w.hub.log.lock().unwrap().ran.clone();
        for (_, _, path, query, _) in ran.iter().filter(|r| r.2.ends_with("/index")) {
            assert!(query.get("from").is_some() && query.get("limit").is_some(), "an index request with no window: {path} {query}");
        }
    }

    #[tokio::test]
    async fn the_printers_screen_timeline_reads_a_thinned_index_of_the_running_print_and_only_reads() {
        let w = world_with("hero-ok", cameras_handler(200)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = cameras::hero_timeline_in(&state, "sv08").await.expect("timeline");
        assert_eq!(v.phase, cameras::Phase::Ready);
        assert_eq!(v.selected_job.as_deref(), Some("run1"));
        assert!(v.frames.len() <= 240 && v.frames.len() > 100, "thinned, not 5,000: {}", v.frames.len());
        assert_eq!(v.flags.len(), 1);
        assert!(v.flags[0].tick.is_some());
        cameras_only_read_listed_routes(&w);
        let ran = w.hub.log.lock().unwrap().ran.clone();
        let idx: Vec<_> = ran.iter().filter(|r| r.2.ends_with("/index")).collect();
        assert_eq!(idx.len(), 1);
        assert_eq!(idx[0].3.get("max").and_then(|m| m.as_str()), Some("240"), "{}", idx[0].3);
    }

    #[tokio::test]
    async fn when_the_pictures_cannot_be_loaded_the_screen_says_so_in_the_hubs_words() {
        let w = world_with("cameras-503", cameras_handler(503)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = cameras::playback_in(&state, "sv08", None, cameras::Focus::Latest).await.expect("still a view, not a crash");
        assert_eq!(v.phase, cameras::Phase::Failed);
        assert!(v.frames.is_empty());
        assert_eq!(v.recordings.len(), 2, "the recordings that did load stay selectable");
        let s = v.sentence.expect("a sentence where the pictures would be");
        assert!(s.contains("could not read its pictures") && s.contains("Check the hub's disk"), "{s}");
        cameras_only_read_listed_routes(&w);
    }

    // ------------------------------------------------------------------ Live controls, end to end

    /// A hub that serves the SV08 and answers each POST to its command route from `script`, in order. Every
    /// request it receives is in `w.hub.log`, so what the app WROTE is checked against what it was allowed to.
    fn controls_handler(script: Vec<(u16, serde_json::Value)>) -> relay::fake::Handler {
        let wire: serde_json::Value = serde_json::from_str(DETAIL_WIRE).unwrap();
        let script = Arc::new(std::sync::Mutex::new(std::collections::VecDeque::from(script)));
        Arc::new(move |method, path, _query, _body| {
            use serde_json::json;
            match (method, path) {
                ("GET", "/v1/printers/sv08") => (200, wire["printers"][0].clone()),
                ("GET", "/v1/printers/sv08/objects") => (
                    200,
                    json!({"bed": {"width": 300.0, "height": 300.0}, "current_object": "a", "excluded": [],
                           "objects": [{"name": "a", "center": [10.0, 10.0], "polygon": [[0.0, 0.0], [20.0, 0.0], [20.0, 20.0]]}]}),
                ),
                ("POST", "/v1/printers/sv08/commands") => script
                    .lock()
                    .unwrap()
                    .pop_front()
                    .unwrap_or((500, json!({"reason": "the test hub was asked more times than the test expected", "fix": ""}))),
                _ => (404, json!({"reason": "no such route", "fix": ""})),
            }
        })
    }

    /// THE NEEDS-YOU ROWS, END TO END. One GET gives the cards and the rows; the printer that stopped itself gets the
    /// restart, which is carded by the hub and resent only with that card's token; Clear deletes that printer's LIVE alerts
    /// and nothing else; a printer that drops offline between two reads gets a Lost contact row until it is dismissed.
    #[tokio::test]
    async fn needs_you_reads_once_carded_restart_live_only_clear_and_remembers_a_lost_contact() {
        use serde_json::json;
        let online = Arc::new(std::sync::atomic::AtomicBool::new(true));
        let script = Arc::new(std::sync::Mutex::new(std::collections::VecDeque::from(vec![
            a_card(),
            (200, json!({"ok": true, "state": "error", "result": {}})),
        ])));
        let (on, sc) = (online.clone(), script.clone());
        let handler: relay::fake::Handler = Arc::new(move |method, path, _q, _b| match (method, path) {
            ("GET", "/v1/printers") => (
                200,
                json!([
                    {"id": "sv08", "name": "SV08 Max", "online": true, "state": "error", "capabilities": ["gcode_console"],
                     "job": {"file": "Boat.gcode"},
                     "alerts": [{"id": "s", "level": "error", "kind": "printer_shutdown", "text": "Stopped itself.", "at": "2025-08-01T11:00:00Z"}]},
                    {"id": "a1", "name": "Bambu A1", "online": on.load(std::sync::atomic::Ordering::SeqCst), "state": "idle"}
                ]),
            ),
            ("POST", "/v1/printers/sv08/commands") => sc.lock().unwrap().pop_front().unwrap_or((500, json!({"reason": "too many", "fix": ""}))),
            ("DELETE", "/v1/printers/sv08/alerts") => (200, json!({"ok": true})),
            _ => (404, json!({"reason": "no such route", "fix": ""})),
        });
        let w = world_with("needs-you", handler).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;

        let first = printers_screen_in(&state).await.expect("screen");
        assert_eq!(first.needs_you.len(), 1);
        assert_eq!(first.needs_you[0].actions[0], needs_you::Action::RestartAndReheat);
        assert!(first.cards.iter().any(|c| c.id == "sv08" && c.stopped_with_job));
        let gets = ran(&w).iter().filter(|(m, p, _)| m == "GET" && p == "/v1/printers").count();
        assert_eq!(gets, 1, "cards and rows from one read");

        let o = needs_you_act_in(&state, "sv08", "error", needs_you::Action::RestartAndReheat, None).await.unwrap();
        let token = match o {
            controls::Outcome::NeedsConfirm { token, .. } => token,
            other => panic!("the restart must come back as the hub's card, got {other:?}"),
        };
        assert_eq!(needs_you_act_in(&state, "sv08", "error", needs_you::Action::RestartAndReheat, Some(&token)).await.unwrap(),
                   controls::Outcome::Sent { response: None });
        assert!(needs_you_act_in(&state, "sv08", "error", needs_you::Action::Dismiss, None).await.is_err());
        assert_eq!(
            posts(&w),
            vec![
                ("/v1/printers/sv08/commands".to_string(), json!({"action": "gcode", "args": {"line": "FIRMWARE_RESTART"}, "expect_state": "error"})),
                ("/v1/printers/sv08/commands".to_string(), json!({"action": "gcode", "args": {"line": "FIRMWARE_RESTART"}, "expect_state": "error", "confirm_token": "tok-1"})),
            ],
            "only the two restart sends, the second with the card's token; Dismiss sent nothing"
        );

        needs_you_clear_in(&state, "sv08").await.expect("clear");
        let deletes: Vec<_> = w.hub.log.lock().unwrap().ran.iter().filter(|r| r.1 == "DELETE").map(|r| (r.2.clone(), r.3.clone())).collect();
        assert_eq!(deletes.len(), 1);
        assert_eq!(deletes[0].0, "/v1/printers/sv08/alerts");
        assert_eq!(deletes[0].1.get("scope").and_then(|v| v.as_str()), Some("live"), "live alerts only: {:?}", deletes[0].1);

        online.store(false, std::sync::atomic::Ordering::SeqCst);
        let lost = printers_screen_in(&state).await.unwrap();
        assert!(lost.needs_you.iter().any(|i| i.printer_id == "a1" && i.kind == needs_you::Kind::WentOffline));
        state.offline_watch.lock().unwrap().dismiss("a1");
        let after = printers_screen_in(&state).await.unwrap();
        assert!(!after.needs_you.iter().any(|i| i.printer_id == "a1"), "dismissed, and still offline");
    }

    /// BANNERS ON THIS COMPUTER, END TO END. A new failure rings once, through the notifier the running app installs; the
    /// next tick rings nothing; a switched-off kind never rings; a banner the system refused rings next time; and with no
    /// notifier (a test, a probe) nothing is announced at all, so nothing is lost when one appears.
    #[tokio::test]
    async fn a_new_alert_rings_once_on_this_computer_and_a_refused_banner_rings_again() {
        use serde_json::json;
        let at = (chrono::Utc::now() - chrono::Duration::minutes(1)).to_rfc3339();
        let at2 = at.clone();
        let handler: relay::fake::Handler = Arc::new(move |method, path, _q, _b| match (method, path) {
            ("GET", "/v1/printers") => (
                200,
                json!([{"id": "sv08", "name": "SV08 Max", "online": true, "state": "error",
                        "alerts": [{"id": "e1", "level": "error", "text": "Print failed at layer 40.", "at": at2}]}]),
            ),
            _ => (404, json!({"reason": "no such route", "fix": ""})),
        });
        let w = world_with("notify-tick", handler).await;
        let dir = scratch("notify-tick-app");
        let state = paired_state(&w, "http://127.0.0.1:1").await.with_alerts_dir(dir.clone());

        // No notifier: counted, never announced.
        let t = alerts_tick_in(&state).await.unwrap();
        assert_eq!((t.unread, t.shown), (1, 0));

        let shown = Arc::new(std::sync::Mutex::new(Vec::<notify::Notice>::new()));
        let refuse = Arc::new(std::sync::atomic::AtomicBool::new(true));
        let (s2, r2) = (shown.clone(), refuse.clone());
        *state.notifier.lock().unwrap() = Some(Box::new(move |n: &notify::Notice| {
            s2.lock().unwrap().push(n.clone());
            !r2.load(std::sync::atomic::Ordering::SeqCst)
        }));
        assert_eq!(alerts_tick_in(&state).await.unwrap().shown, 0, "the system refused it");
        refuse.store(false, std::sync::atomic::Ordering::SeqCst);
        assert_eq!(alerts_tick_in(&state).await.unwrap().shown, 1, "so it is tried again");
        assert_eq!(alerts_tick_in(&state).await.unwrap().shown, 0, "and then never again");
        let got = shown.lock().unwrap().clone();
        assert_eq!(got.len(), 2);
        assert_eq!(got[1].title, "Print failed");
        assert!(got[1].body.starts_with("SV08 Max: Print failed at layer 40."));
        // Reading the bell is separate from being told: it is still unread.
        assert_eq!(alerts_tick_in(&state).await.unwrap().unread, 1);
        let _ = at;
    }

    #[tokio::test]
    async fn a_switched_off_kind_never_rings_and_is_not_saved_up_for_later() {
        use serde_json::json;
        let at = (chrono::Utc::now() - chrono::Duration::minutes(1)).to_rfc3339();
        let handler: relay::fake::Handler = Arc::new(move |method, path, _q, _b| match (method, path) {
            ("GET", "/v1/printers") => (
                200,
                json!([{"id": "u1", "name": "U1", "online": true, "state": "paused",
                        "alerts": [{"id": "p1", "level": "warning", "text": "Paused: filament ran out.", "at": at}]}]),
            ),
            _ => (404, json!({"reason": "no such route", "fix": ""})),
        });
        let w = world_with("notify-off", handler).await;
        let dir = scratch("notify-off-app");
        let mut state = paired_state(&w, "http://127.0.0.1:1").await.with_alerts_dir(dir.clone());
        state.notify_prefs = notify::PrefsStore::at(Some(dir.clone()));
        let kinds: Vec<notify::Event> = alerts::items(&state_printers(&state).await, chrono::Utc::now())
            .iter()
            .map(|i| notify::switch_for(i.category))
            .collect();
        for k in kinds {
            state.notify_prefs.set(k, false).unwrap();
        }
        let shown = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let s2 = shown.clone();
        *state.notifier.lock().unwrap() = Some(Box::new(move |_n: &notify::Notice| {
            s2.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
            true
        }));
        alerts_tick_in(&state).await.unwrap();
        assert_eq!(shown.load(std::sync::atomic::Ordering::SeqCst), 0);
        // Switching it back on does not announce what happened while it was off (the phone's rule).
        for e in notify::Event::ALL {
            state.notify_prefs.set(e, true).unwrap();
        }
        alerts_tick_in(&state).await.unwrap();
        assert_eq!(shown.load(std::sync::atomic::Ordering::SeqCst), 0);
    }

    /// THE PHONE'S RULE, FOUND MISSING IN REVIEW: a condition that went away is forgotten from the announced list as well
    /// as the read list, so the SAME printer dropping off a second time rings again. Without it the second "printer lost"
    /// never produced a banner.
    #[tokio::test]
    async fn a_printer_that_drops_offline_again_rings_again() {
        use serde_json::json;
        let online = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let on = online.clone();
        let handler: relay::fake::Handler = Arc::new(move |method, path, _q, _b| match (method, path) {
            ("GET", "/v1/printers") => {
                let up = on.load(std::sync::atomic::Ordering::SeqCst);
                (200, json!([{"id": "sv08", "name": "SV08 Max", "online": up, "state": if up { "idle" } else { "offline" }}]))
            }
            _ => (404, json!({"reason": "no such route", "fix": ""})),
        });
        let w = world_with("notify-again", handler).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await.with_alerts_dir(scratch("notify-again-app"));
        let titles = Arc::new(std::sync::Mutex::new(Vec::<String>::new()));
        let t2 = titles.clone();
        *state.notifier.lock().unwrap() = Some(Box::new(move |n: &notify::Notice| {
            t2.lock().unwrap().push(n.title.clone());
            true
        }));
        alerts_tick_in(&state).await.unwrap();
        alerts_tick_in(&state).await.unwrap();
        assert_eq!(titles.lock().unwrap().len(), 1, "offline rings once, not every tick");
        online.store(true, std::sync::atomic::Ordering::SeqCst);
        alerts_tick_in(&state).await.unwrap();
        online.store(false, std::sync::atomic::Ordering::SeqCst);
        alerts_tick_in(&state).await.unwrap();
        // Copied out first: locking the list twice inside one assert_eq! deadlocks the moment it fails.
        let rang = titles.lock().unwrap().clone();
        assert_eq!(rang.len(), 2, "and again the next time it drops: {rang:?}");
    }

    async fn state_printers(state: &AppState) -> Vec<model::Printer> {
        with_hub(state, |h| async move { h.printers().await }).await.unwrap()
    }

    /// Tauri keeps only the LAST `.setup(...)` on its builder. Two of them (each slice adding its own) silently drops the first,
    /// which would have removed the banner notifier when the tray landed. One, and it installs both.
    #[test]
    fn the_app_has_exactly_one_setup_and_it_installs_the_notifier_and_the_shell() {
        let me = include_str!("lib.rs");
        let run = &me[me.find("pub fn run() {").unwrap()..];
        let run = &run[..run.find(".invoke_handler(").unwrap()];
        assert_eq!(run.matches(".setup(|").count(), 1, "one setup only");
        assert!(run.contains("notifier.lock()") && run.contains("desktop_shell::install(app)"));
        let plugins: Vec<_> = run.match_indices(".plugin(").map(|(i, _)| i).collect();
        assert!(run[plugins[0]..].starts_with(".plugin(desktop_shell::single_instance())"), "single-instance is registered first");
    }

    /// CLOSING THE WINDOW KEEPS THE APP (review gap 11). The decisions are tested in `outside`; this pins that the running
    /// app is wired to them: the close is intercepted, the tray has Quit, a notification is numbered and its click is
    /// handled, and the alerts are swept while the window is hidden. MUTANT: dropping any one of these lines.
    #[test]
    fn closing_the_window_hides_to_the_tray_and_notifications_keep_coming() {
        let me = include_str!("lib.rs");
        let run = &me[me.find("pub fn run() {").unwrap()..];
        let run = &run[..run.find("\n}\n").unwrap()];
        assert!(run.contains("WindowEvent::CloseRequested { api, .. }") && run.contains("desktop_shell::on_close_requested(window, api)"));
        assert!(run.contains(".builder().id(banner)") && run.contains("Banners>().remember(banner"));
        assert!(run.contains("RunEvent::Reopen"));
        let shell = include_str!("desktop_shell.rs");
        assert!(shell.contains("outside::QUIT_ID, outside::QUIT_LABEL"), "the tray menu has Quit");
        assert!(shell.contains("Some(TrayClick::Quit) => quit(app)"));
        assert!(shell.contains("api.prevent_close();") && shell.contains("window.hide()"));
        assert!(shell.contains("notification().on_action(") && shell.contains("spawn_alerts(handle.clone())"));
        // A Mac click that only activates the app still opens the printer (`Banners::activated`).
        assert!(shell.contains("spawn_activation_watch(handle.clone())") && shell.contains("Banners>().activated("));
    }

    fn a_card() -> (u16, serde_json::Value) {
        (
            428,
            serde_json::json!({"error": "confirm_required", "confirm_token": "tok-1", "expires_in_s": 60,
                "card": {"title": "Confirm: x", "what_happens": "It does x.", "why_risky": "Because."}}),
        )
    }

    /// (method, path, body) of every request the hub ran.
    fn ran(w: &World) -> Vec<(String, String, serde_json::Value)> {
        w.hub.log.lock().unwrap().ran.iter().map(|(_, m, p, _, b)| (m.clone(), p.clone(), b.clone())).collect()
    }

    fn posts(w: &World) -> Vec<(String, serde_json::Value)> {
        ran(w).into_iter().filter(|(m, _, _)| m == "POST").map(|(_, p, b)| (p, b)).collect()
    }

    /// THE BED FLOOR AT THE MAC'S OWN DOOR: 35° while printing never reaches the hub; Off and 60° do.
    #[tokio::test]
    async fn a_bed_under_50_while_printing_is_refused_before_anything_is_sent() {
        let ok = (200, serde_json::json!({"ok": true, "state": "printing", "result": {}}));
        let w = world_with("ctl-bed-floor", controls_handler(vec![ok.clone(), ok])).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let before = ran(&w).len();
        let no = printer_command_in(&state, "sv08", "printing", &controls::ControlRequest::Bed { target: 35.0 }, None, false).await;
        assert!(no.unwrap_err().contains("50° or more"));
        assert_eq!(ran(&w).len(), before, "nothing was sent");
        printer_command_in(&state, "sv08", "printing", &controls::ControlRequest::Bed { target: 0.0 }, None, true).await.expect("Off goes");
        printer_command_in(&state, "sv08", "paused", &controls::ControlRequest::Bed { target: 60.0 }, None, false).await.expect("60 goes");
        assert_eq!(ran(&w).iter().filter(|(m, p, _)| m == "POST" && p.ends_with("/commands")).count(), 2);
    }

    /// THE RULE THE OLD "READ-ONLY" TEST BECAME. Reading the screen sends only GETs; the single write the app
    /// makes goes to `/commands` and nowhere else.
    #[tokio::test]
    async fn the_screen_reads_with_gets_and_its_only_write_goes_to_the_command_route() {
        let w = world_with("ctl-reads", controls_handler(vec![(200, serde_json::json!({"ok": true, "state": "printing", "result": {}}))])).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = printer_controls_in(&state, "sv08").await.expect("controls");
        assert!(v.offered && v.expect_state == "printing");
        let o = printer_objects_in(&state, "sv08").await.expect("objects");
        assert_eq!(o.objects.len(), 1);
        reads_only(&w);
        let out = printer_command_in(&state, "sv08", "printing", &controls::ControlRequest::Pause, None, false).await.unwrap();
        assert_eq!(out, controls::Outcome::Sent { response: None });
        let writes: Vec<_> = ran(&w).into_iter().filter(|(m, _, _)| m != "GET").collect();
        assert_eq!(writes.len(), 1);
        assert_eq!((writes[0].0.as_str(), writes[0].1.as_str()), ("POST", "/v1/printers/sv08/commands"));
        assert_eq!(writes[0].2, serde_json::json!({"action": "pause", "args": {}, "expect_state": "printing"}));
    }

    /// Stop is asked in the app, so the hub's card for it is answered with its token and the customer is not
    /// asked twice. The resend is the IDENTICAL request plus the token.
    #[tokio::test]
    async fn a_confirmed_stop_answers_the_hubs_card_itself_with_the_identical_request() {
        let w = world_with("ctl-stop", controls_handler(vec![a_card(), (200, serde_json::json!({"ok": true}))])).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let out = printer_command_in(&state, "sv08", "printing", &controls::ControlRequest::Stop, None, true).await.unwrap();
        assert!(matches!(out, controls::Outcome::Sent { .. }), "{out:?}");
        let p = posts(&w);
        assert_eq!(p.len(), 2);
        assert!(p.iter().all(|(path, _)| path == "/v1/printers/sv08/commands"));
        assert!(p[0].1.get("confirm_token").is_none());
        assert_eq!(p[1].1["confirm_token"], "tok-1");
        let (mut a, mut b) = (p[0].1.clone(), p[1].1.clone());
        b.as_object_mut().unwrap().remove("confirm_token");
        a.as_object_mut().unwrap().remove("confirm_token");
        assert_eq!(a, b, "the resend must be the identical request");
        assert_eq!(a, serde_json::json!({"action": "stop", "args": {}, "expect_state": "printing"}));
    }

    #[tokio::test]
    async fn a_stop_the_customer_did_not_confirm_in_the_app_shows_the_hubs_card_and_sends_nothing_more() {
        let w = world_with("ctl-stop-unconfirmed", controls_handler(vec![a_card()])).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let out = printer_command_in(&state, "sv08", "printing", &controls::ControlRequest::Stop, None, false).await.unwrap();
        assert!(matches!(out, controls::Outcome::NeedsConfirm { .. }), "{out:?}");
        assert_eq!(posts(&w).len(), 1);
    }

    /// A reversible control the hub puts a card on (a heater off mid-print, a speed past the usual range) is the
    /// hub's call: the card is shown, never answered for the customer, even if a caller claims they confirmed.
    #[tokio::test]
    async fn a_card_on_any_other_control_is_shown_and_never_answered_automatically() {
        for req in [
            controls::ControlRequest::Speed { pct: 250.0 },
            controls::ControlRequest::Nozzle { tool: None, target: 0.0 },
            controls::ControlRequest::Pause,
        ] {
            let w = world_with("ctl-card", controls_handler(vec![a_card(), (200, serde_json::json!({"ok": true}))])).await;
            let state = paired_state(&w, "http://127.0.0.1:1").await;
            let out = printer_command_in(&state, "sv08", "printing", &req, None, true).await.unwrap();
            assert!(matches!(out, controls::Outcome::NeedsConfirm { .. }), "{req:?} -> {out:?}");
            assert_eq!(posts(&w).len(), 1, "{req:?} was answered for the customer");
        }
    }

    /// "Do it" on a shown card: the same request again, plus the token the hub gave.
    #[tokio::test]
    async fn do_it_on_a_card_resends_the_same_request_with_its_token() {
        let w = world_with("ctl-doit", controls_handler(vec![(200, serde_json::json!({"ok": true}))])).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let req = controls::ControlRequest::Nozzle { tool: Some("extruder1".into()), target: 0.0 };
        let out = printer_command_in(&state, "sv08", "paused", &req, Some("tok-1"), false).await.unwrap();
        assert!(matches!(out, controls::Outcome::Sent { .. }));
        assert_eq!(
            posts(&w)[0].1,
            serde_json::json!({"action": "temp", "args": {"heater": "nozzle", "tool": "extruder1", "target": 0},
                               "expect_state": "paused", "confirm_token": "tok-1"})
        );
    }

    #[tokio::test]
    async fn skipping_objects_is_confirmed_in_the_app_then_the_hubs_card_is_answered() {
        let w = world_with("ctl-skip", controls_handler(vec![a_card(), (200, serde_json::json!({"ok": true}))])).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let req = controls::ControlRequest::SkipObjects { names: vec!["a".into(), "b".into()] };
        let out = printer_command_in(&state, "sv08", "printing", &req, None, true).await.unwrap();
        assert!(matches!(out, controls::Outcome::Sent { .. }));
        let p = posts(&w);
        assert_eq!(p.len(), 2);
        assert_eq!(p[1].1["action"], "exclude_object");
        assert_eq!(p[1].1["args"], serde_json::json!({"names": ["a", "b"]}));
        assert_eq!(p[1].1["confirm_token"], "tok-1");
    }

    #[tokio::test]
    async fn a_409_sends_nothing_and_a_refusal_carries_the_hubs_words() {
        let w = world_with(
            "ctl-409",
            controls_handler(vec![
                (409, serde_json::json!({"error": "state_changed", "reason": "The printer changed under you. Nothing was sent."})),
                (422, serde_json::json!({"error": "unsupported", "reason": "This printer has four speeds.", "fix": "Pick one of them."})),
                (503, serde_json::json!({"error": "kill_switch", "reason": "The PrinterPilot kill switch is on.", "fix": "Commands are paused."})),
            ]),
        )
        .await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let go = |r: controls::ControlRequest| {
            let state = &state;
            async move { printer_command_in(state, "sv08", "printing", &r, None, true).await.unwrap() }
        };
        assert!(matches!(go(controls::ControlRequest::Pause).await, controls::Outcome::StateChanged { .. }));
        assert_eq!(
            go(controls::ControlRequest::Speed { pct: 130.0 }).await,
            controls::Outcome::Refused { message: "This printer has four speeds. Pick one of them.".into() }
        );
        assert!(matches!(go(controls::ControlRequest::Stop).await, controls::Outcome::KillSwitch { .. }));
        assert_eq!(posts(&w).len(), 3, "a refusal must not trigger a resend");
    }

    #[tokio::test]
    async fn a_request_with_no_known_state_is_not_sent() {
        let w = world_with("ctl-nostate", controls_handler(vec![])).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        assert!(printer_command_in(&state, "sv08", "", &controls::ControlRequest::Pause, None, false).await.is_err());
        assert!(posts(&w).is_empty());
    }

    // ------------------------------------------------------------------ Queue, end to end

    const QUEUE_WIRE: &str = include_str!("../tests/fixtures/queue_wire.json");

    #[derive(Clone, Copy, Default)]
    struct QueueHub {
        /// What `GET /v1/printers` answers (0 = 200).
        printers_status: u16,
        /// `DELETE /v1/queue/{id}` answers the hub's busy refusal.
        remove_busy: bool,
        /// `PUT /v1/queue/order` answers the hub's stale-order refusal.
        refuse_reorder: bool,
        /// `GET /v1/queue` answers this status when it is not 0.
        queue_status: u16,
        /// What `POST /v1/queue/{id}/start` answers.
        start: StartMode,
    }

    #[derive(Clone, Copy, Default, PartialEq)]
    enum StartMode {
        /// 202 with the hub's own Transfer.
        #[default]
        Accept,
        /// 412 carrying the pre-flight report, but only while `send_anyway` is false (the hub's rule).
        PreflightStop,
        /// 507: a full printer. The hub refuses this even with `send_anyway`.
        NoRoom,
    }

    /// A hub whose queue is the fixture the hub's own code made, and which keeps the order it is
    /// given, so a move can be followed from the request to the next read.
    fn queue_handler(cfg: QueueHub) -> relay::fake::Handler {
        use serde_json::{json, Value};
        let wire: Value = serde_json::from_str(QUEUE_WIRE).unwrap();
        let entries = wire["listing"]["entries"].as_array().unwrap().clone();
        let order: Arc<Mutex<Vec<String>>> =
            Arc::new(Mutex::new(entries.iter().map(|e| e["id"].as_str().unwrap().to_string()).collect()));
        Arc::new(move |method, path, _query, body| {
            let snapshot = |order: &Vec<String>| {
                let mut es: Vec<Value> = Vec::new();
                for id in order {
                    es.push(entries.iter().find(|e| e["id"] == *id).unwrap().clone());
                }
                let ready: Vec<Value> = wire["listing"]["ready"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .filter(|r| order.iter().any(|id| *id == r["entry_id"]))
                    .cloned()
                    .collect();
                json!({"entries": es, "ready": ready})
            };
            match (method, path) {
                ("GET", "/v1/queue") if cfg.queue_status != 0 => {
                    (cfg.queue_status, json!({"reason": "The hub could not read the queue.", "fix": "Check the hub's disk and try again."}))
                }
                ("GET", "/v1/queue") => (200, snapshot(&order.lock().unwrap())),
                ("GET", "/v1/printers") if cfg.printers_status != 0 => {
                    (cfg.printers_status, json!({"reason": "The hub could not list its printers.", "fix": "Try again."}))
                }
                ("GET", "/v1/printers") => (200, wire["printers"].clone()),
                ("PUT", "/v1/queue/order") if cfg.refuse_reorder => (409, wire["reorder_refused"].clone()),
                ("PUT", "/v1/queue/order") => {
                    let want: Vec<String> =
                        body["order"].as_array().unwrap().iter().map(|v| v.as_str().unwrap().to_string()).collect();
                    let mut o = order.lock().unwrap();
                    let (mut a, mut b) = (want.clone(), o.clone());
                    a.sort();
                    b.sort();
                    if a != b {
                        return (409, wire["reorder_refused"].clone());
                    }
                    *o = want;
                    (200, snapshot(&o))
                }
                ("POST", p) if p.starts_with("/v1/queue/") && p.ends_with("/start") => {
                    let anyway = body["send_anyway"].as_bool().unwrap_or(false);
                    match cfg.start {
                        StartMode::PreflightStop if !anyway => {
                            (wire["start_refused_preflight"]["status"].as_u64().unwrap() as u16, wire["start_refused_preflight"]["body"].clone())
                        }
                        StartMode::NoRoom => {
                            (wire["start_refused_no_room"]["status"].as_u64().unwrap() as u16, wire["start_refused_no_room"]["body"].clone())
                        }
                        _ => (wire["start_accepted"]["status"].as_u64().unwrap() as u16, wire["start_accepted"]["body"].clone()),
                    }
                }
                ("DELETE", p) if p.starts_with("/v1/queue/") && cfg.remove_busy => (409, wire["remove_busy"].clone()),
                ("DELETE", p) if p.starts_with("/v1/queue/") => {
                    let id = p.trim_start_matches("/v1/queue/").to_string();
                    order.lock().unwrap().retain(|x| *x != id);
                    (200, json!({"removed": id}))
                }
                _ => (404, json!({"reason": "no such route", "fix": ""})),
            }
        })
    }

    fn queue_ids() -> serde_json::Value {
        serde_json::from_str::<serde_json::Value>(QUEUE_WIRE).unwrap()["ids"].clone()
    }

    /// Is this one of the requests the Queue tab may make? Reads of the queue and the printers' names, the one PUT
    /// that reorders, the one DELETE that removes, and the one POST that starts a job: `POST /v1/queue/{id}/start`
    /// with a single id between the two fixed parts. Nothing that pauses, cancels or stops, no other path through
    /// `/start`, and `/start` by no other verb. Added when the Ready card gained Start: before that the guard
    /// refused every path containing `/start`; now it names the one exact shape.
    fn queue_route_allowed(m: &str, p: &str) -> bool {
        const NEVER: [&str; 5] = ["/pause", "/cancel", "/stop", "/v1/ask", "/schema"];
        if NEVER.iter().any(|n| p.contains(n)) {
            return false;
        }
        let start_of_a_job = m == "POST"
            && p.strip_prefix("/v1/queue/")
                .and_then(|rest| rest.strip_suffix("/start"))
                .map_or(false, |id| !id.is_empty() && !id.contains('/'));
        if p.contains("/start") {
            return start_of_a_job;
        }
        matches!((m, p), ("GET", "/v1/queue") | ("GET", "/v1/printers") | ("PUT", "/v1/queue/order"))
            || (m == "DELETE" && p.starts_with("/v1/queue/"))
    }

    fn queue_traffic(w: &World) -> Vec<(String, String)> {
        let log = w.hub.log.lock().unwrap();
        assert!(!log.ran.is_empty(), "the hub saw nothing, so this proves nothing");
        let out: Vec<(String, String)> = log.ran.iter().map(|(_, m, p, _, _)| (m.clone(), p.clone())).collect();
        for (m, p) in &out {
            assert!(queue_route_allowed(m, p), "the Queue tab sent {m} {p}");
        }
        out
    }

    #[test]
    fn the_queue_guard_allows_a_start_of_one_job_and_still_refuses_pause_cancel_and_stop() {
        let id = "01QUEUE00000000000000000001";
        // What it allows, exactly: the four it always allowed, plus the one start route.
        assert!(queue_route_allowed("GET", "/v1/queue"));
        assert!(queue_route_allowed("GET", "/v1/printers"));
        assert!(queue_route_allowed("PUT", "/v1/queue/order"));
        assert!(queue_route_allowed("DELETE", &format!("/v1/queue/{id}")));
        assert!(queue_route_allowed("POST", &format!("/v1/queue/{id}/start")));
        // Loosening one hole must not open three: nothing that pauses, cancels or stops, on any verb, and
        // not as a sub-route of a job either.
        for verb in ["GET", "POST", "PUT", "DELETE"] {
            for never in [
                "/v1/printers/sv08/pause",
                "/v1/printers/sv08/resume-and-cancel",
                "/v1/printers/sv08/cancel",
                "/v1/printers/sv08/stop",
                "/v1/queue/pause",
                "/v1/queue/cancel",
                "/v1/queue/stop",
                &format!("/v1/queue/{id}/pause"),
                &format!("/v1/queue/{id}/cancel"),
                &format!("/v1/queue/{id}/stop"),
                "/v1/ask",
                "/v1/printers/sv08/schema",
            ] {
                assert!(!queue_route_allowed(verb, never), "the Queue tab may never {verb} {never}");
            }
        }
        // The start route is exact: one verb, one id, nothing around it.
        for (m, p) in [
            ("GET", format!("/v1/queue/{id}/start")),
            ("PUT", format!("/v1/queue/{id}/start")),
            ("DELETE", format!("/v1/queue/{id}/start")),
            ("POST", "/v1/queue//start".to_string()),
            ("POST", "/v1/queue/start".to_string()),
            ("POST", format!("/v1/queue/{id}/extra/start")),
            ("POST", format!("/v1/queue/{id}/start/now")),
            ("POST", "/v1/printers/sv08/start".to_string()),
            ("POST", "/v1/queue".to_string()),
            ("POST", format!("/v1/queue/{id}")),
        ] {
            assert!(!queue_route_allowed(m, &p), "the Queue tab may not {m} {p}");
        }
    }

    async fn press_start(name: &str, cfg: QueueHub, anyway: bool) -> (World, QueueStartOutcome) {
        let w = world_with(name, queue_handler(cfg)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let ids = queue_ids();
        let o = queue_start_entry_in(&state, ids["owl"].as_str().unwrap(), "sv08", anyway).await.expect("an outcome");
        (w, o)
    }

    fn start_posts(w: &World) -> Vec<serde_json::Value> {
        w.hub
            .log
            .lock()
            .unwrap()
            .ran
            .iter()
            .filter(|(_, m, p, _, _)| m == "POST" && p.ends_with("/start"))
            .map(|(_, _, p, _, b)| {
                let mut b = b.clone();
                b["path"] = serde_json::json!(p);
                b
            })
            .collect()
    }

    #[tokio::test]
    async fn pressing_start_posts_that_job_to_the_printer_the_hub_named_without_overriding_anything() {
        let (w, o) = press_start("queue-start", QueueHub::default(), false).await;
        let posts = start_posts(&w);
        assert_eq!(posts.len(), 1, "one press, one start");
        let id = queue_ids()["owl"].as_str().unwrap().to_string();
        assert_eq!(posts[0]["path"], format!("/v1/queue/{id}/start"));
        assert_eq!(posts[0]["printer"], "sv08");
        assert_eq!(posts[0]["send_anyway"], false, "Start never overrides the hub's pre-flight stop");
        assert!(o.problem.is_none());
        assert_eq!(o.view.expect("the queue is read again").entries.len(), 5);
        let t = queue_traffic(&w);
        assert!(t.iter().all(|(m, p)| m == "GET" || (m == "POST" && p.ends_with("/start"))), "{t:?}");
    }

    // ------------------------------------------------------------------ Named queues and lists, end to end
    // The hub in these tests serves `queue_named_wire.json`, recording every request. Nothing it is asked here may be a
    // start, and each request must be one of the named-queue routes in `named_route_allowed`.

    const NAMED_WIRE_FIXTURE: &str = include_str!("../tests/fixtures/queue_named_wire.json");

    fn named_hub_handler() -> relay::fake::Handler {
        use serde_json::{json, Value};
        let fx: Value = serde_json::from_str(NAMED_WIRE_FIXTURE).unwrap();
        let printers: Value = serde_json::from_str::<Value>(QUEUE_WIRE).unwrap()["printers"].clone();
        Arc::new(move |method, path, _q, _body| match (method, path) {
            ("GET", "/v1/printers") => (200, printers.clone()),
            ("GET", "/v1/lists") => (200, fx["lists"].clone()),
            ("POST", "/v1/queue") => (201, json!({"id": "01NEW", "name": "Desk Vase"})),
            ("POST", p) if p.starts_with("/v1/lists/") && p.ends_with("/items") => {
                let mut d = fx["lists"].clone();
                d["created"] = json!(false);
                (200, d)
            }
            ("GET" | "PATCH" | "PUT" | "POST" | "DELETE", p) if p == "/v1/queue" || p.starts_with("/v1/queue/") || p.starts_with("/v1/queues") => {
                (200, fx["view"].clone())
            }
            _ => (404, json!({"reason": "no such route", "fix": ""})),
        })
    }

    /// The only requests named queues and lists may make. `/start` is not among them.
    fn named_route_allowed(m: &str, p: &str) -> bool {
        if p.contains("/start") || p.contains("/pause") || p.contains("/cancel") || p.contains("/stop") {
            return false;
        }
        let base = p.split('?').next().unwrap_or(p);
        matches!(
            (m, base),
            ("GET", "/v1/queue") | ("GET", "/v1/printers") | ("GET", "/v1/lists") | ("POST", "/v1/queue") | ("PUT", "/v1/queue/order")
                | ("POST", "/v1/queues") | ("PUT", "/v1/queues/order") | ("PUT", "/v1/lists/order")
        ) || (m == "PATCH" && (base.starts_with("/v1/queue/") || base.starts_with("/v1/queues/")))
            || (m == "DELETE" && base.starts_with("/v1/queues/"))
            || (base.starts_with("/v1/lists/") && matches!(m, "POST" | "PATCH" | "DELETE" | "PUT"))
    }

    // MUTATION: make `queue_move_entry_to_in` call `queue_start_entry_in` after reordering, or add `/start` handling to
    // `Hub::queue_add_item` -> the allow-list assertion (and the explicit no-start assertion) fails. Run and restored.
    #[tokio::test]
    async fn adding_moving_reordering_and_listing_never_start_a_print() {
        let w = world_with("named-never-starts", named_hub_handler()).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let src = hub::named::QueueSource { library_id: Some("lib-vase".into()), queue: Some("q-all".into()), ..Default::default() };

        queue_view_in(&state).await.unwrap();
        queue_move_entry_in(&state, "01E2", true).await.unwrap();
        named_cmds::queue_move_entry_to_in(&state, "01E1", "01E2").await.unwrap();
        named_cmds::queue_edit_entry_in(&state, "01E2", Some("q-u1"), None).await.unwrap();
        named_cmds::queue_add_item_in(&state, src).await.unwrap();
        named_cmds::queues_create_in(&state, "Fast", &named_cmds::QueueLinks { all: false, printers: vec!["sv08".into()] }).await.unwrap();
        named_cmds::queues_edit_in(&state, "q-gifts", Some("Presents"), None).await.unwrap();
        named_cmds::queues_move_in(&state, "q-gifts", true).await.unwrap();
        named_cmds::queues_delete_in(&state, "q-gifts", Some("q-all")).await.unwrap();
        named_cmds::queue_choices_in(&state).await.unwrap();
        named_cmds::queue_next_up_in(&state).await.unwrap();
        named_cmds::lists_view_in(&state).await.unwrap();
        named_cmds::lists_add_item_in(&state, "l-default", hub::named::ListSource { library_id: Some("lib-vase".into()), ..Default::default() }).await.unwrap();
        named_cmds::lists_queue_item_in(&state, "l-default", "i1", Some("q-all")).await.unwrap();

        let log = w.hub.log.lock().unwrap();
        assert!(log.ran.len() > 20, "the hub saw {} requests, so this proves something", log.ran.len());
        for (_, m, p, _, _) in log.ran.iter() {
            assert!(!p.contains("/start"), "a start was sent: {m} {p}");
            assert!(named_route_allowed(m, p), "the named-queue screens sent {m} {p}");
        }
    }

    #[test]
    fn the_named_route_guard_refuses_a_start_and_everything_that_stops_a_print() {
        for (m, p) in [("POST", "/v1/queue/01E1/start"), ("POST", "/v1/printers/sv08/pause"), ("POST", "/v1/queue/01E1/cancel"), ("PATCH", "/v1/queue/01E1/start")] {
            assert!(!named_route_allowed(m, p), "{m} {p}");
        }
        assert!(named_route_allowed("PATCH", "/v1/queue/01E1"));
        assert!(named_route_allowed("DELETE", "/v1/queues/q1?move_to=q2"));
    }

    // MUTATION: change the scoped reorder to send the whole-list form (queue None) -> the body assertion fails.
    #[tokio::test]
    async fn a_move_sends_only_that_queues_ids_with_its_queue_named() {
        let w = world_with("named-scoped-move", named_hub_handler()).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        queue_move_entry_in(&state, "01E2", true).await.unwrap();
        let log = w.hub.log.lock().unwrap();
        let put = log.ran.iter().find(|(_, m, p, _, _)| m == "PUT" && p == "/v1/queue/order").expect("a reorder was sent");
        assert_eq!(put.4, serde_json::json!({"queue": "q-sv08", "order": ["01E2", "01E1"]}));
    }

    #[tokio::test]
    async fn viewing_moving_and_removing_never_start_anything() {
        let w = world_with("queue-no-start", queue_handler(QueueHub::default())).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let ids = queue_ids();
        queue_view_in(&state).await.unwrap();
        queue_move_entry_in(&state, ids["stand"].as_str().unwrap(), true).await.unwrap();
        queue_remove_entry_in(&state, ids["cube"].as_str().unwrap()).await.unwrap();
        assert!(start_posts(&w).is_empty(), "only a press of Start may start a job");
    }

    #[tokio::test]
    async fn a_pre_flight_stop_comes_back_with_its_stops_and_send_anyway_then_sends_with_the_override() {
        let cfg = QueueHub { start: StartMode::PreflightStop, ..QueueHub::default() };
        let (w, o) = press_start("queue-start-stop", cfg, false).await;
        let p = o.problem.expect("the hub refused");
        assert!(p.can_send_anyway, "a 412 with a blocked report is the one refusal that can be overruled");
        assert_eq!(p.stops.len(), 1);
        assert_eq!(p.stops[0].fix.as_deref(), Some("Re-slice the model for this printer."));
        assert!(o.view.is_some(), "the queue is read again after a refusal, as the phone does");
        assert_eq!(start_posts(&w)[0]["send_anyway"], false);

        // The customer has seen the stop and presses Send anyway.
        let (w2, o2) = press_start("queue-start-anyway", cfg, true).await;
        assert!(o2.problem.is_none(), "the hub let it through");
        assert_eq!(start_posts(&w2)[0]["send_anyway"], true);
        queue_traffic(&w2);
    }

    #[tokio::test]
    async fn a_full_printer_is_shown_in_the_hubs_words_and_never_offers_send_anyway() {
        let cfg = QueueHub { start: StartMode::NoRoom, ..QueueHub::default() };
        let (_w, o) = press_start("queue-start-noroom", cfg, false).await;
        let p = o.problem.expect("the hub refused");
        assert!(!p.can_send_anyway && p.stops.is_empty());
        assert!(p.text.contains("has only 380 MB free"), "{}", p.text);
    }

    #[tokio::test]
    async fn the_queue_is_read_from_the_hub_and_only_read() {
        let w = world_with("queue-read", queue_handler(QueueHub::default())).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = queue_view_in(&state).await.expect("queue");
        assert_eq!(v.entries.len(), 5);
        assert_eq!(v.ready.len(), 1);
        assert_eq!(v.entries[0].target, "Prints on any Sovol SV08 Max");
        assert!(queue_traffic(&w).iter().all(|(m, _)| m == "GET"), "viewing must not write");
    }

    #[tokio::test]
    async fn moving_a_job_up_sends_every_id_with_that_one_a_place_earlier_and_shows_the_new_order() {
        let w = world_with("queue-move", queue_handler(QueueHub::default())).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let ids = queue_ids();
        let v = queue_move_entry_in(&state, ids["stand"].as_str().unwrap(), true).await.expect("moved");
        let names: Vec<&str> = v.entries.iter().map(|e| e.name.as_str()).collect();
        assert_eq!(names, ["Owl Nightlight", "Phone Stand", "Dragon Wing", "Calibration Cube", "Cable Clip"]);
        assert_eq!(v.entries[1].position, 2);
        let puts: Vec<serde_json::Value> = w
            .hub
            .log
            .lock()
            .unwrap()
            .ran
            .iter()
            .filter(|(_, m, _, _, _)| m == "PUT")
            .map(|(_, _, _, _, body)| body.clone())
            .collect();
        assert_eq!(puts.len(), 1, "one reorder, one request");
        assert_eq!(
            puts[0]["order"],
            serde_json::json!([ids["owl"], ids["stand"], ids["dragon"], ids["cube"], ids["clip"]]),
            "the hub refuses an order that leaves a job out, so every id goes back"
        );
        queue_traffic(&w);
    }

    #[tokio::test]
    async fn a_job_already_at_the_end_it_was_pushed_towards_sends_nothing() {
        let w = world_with("queue-edge", queue_handler(QueueHub::default())).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let ids = queue_ids();
        let v = queue_move_entry_in(&state, ids["owl"].as_str().unwrap(), true).await.expect("redrawn");
        assert_eq!(v.entries[0].name, "Owl Nightlight");
        let v = queue_move_entry_in(&state, "01NOSUCHJOB", false).await.expect("redrawn");
        assert_eq!(v.entries.len(), 5, "a job that is no longer there changes nothing");
        assert!(queue_traffic(&w).iter().all(|(m, _)| m == "GET"), "nothing to move, nothing written");
    }

    #[tokio::test]
    async fn removing_a_job_deletes_that_queue_entry_and_nothing_else() {
        let w = world_with("queue-remove", queue_handler(QueueHub::default())).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let ids = queue_ids();
        let cube = ids["cube"].as_str().unwrap();
        let v = queue_remove_entry_in(&state, cube).await.expect("removed");
        let names: Vec<&str> = v.entries.iter().map(|e| e.name.as_str()).collect();
        assert_eq!(names, ["Owl Nightlight", "Dragon Wing", "Phone Stand", "Cable Clip"]);
        let writes: Vec<(String, String)> = queue_traffic(&w).into_iter().filter(|(m, _)| m != "GET").collect();
        assert_eq!(writes, vec![("DELETE".to_string(), format!("/v1/queue/{cube}"))]);
    }

    #[tokio::test]
    async fn a_refused_remove_quotes_the_hub_and_the_job_is_still_there() {
        let w = world_with("queue-remove-busy", queue_handler(QueueHub { remove_busy: true, ..Default::default() })).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let ids = queue_ids();
        let e = queue_remove_entry_in(&state, ids["stand"].as_str().unwrap()).await.expect_err("a refusal");
        assert_eq!(e, "That job is being sent to a printer right now. Wait for it to finish.");
        assert_eq!(queue_view_in(&state).await.unwrap().entries.len(), 5);
    }

    #[tokio::test]
    async fn a_refused_reorder_quotes_the_hub_and_is_an_error_not_a_silent_redraw() {
        let w = world_with("queue-move-refused", queue_handler(QueueHub { refuse_reorder: true, ..Default::default() })).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let ids = queue_ids();
        let e = queue_move_entry_in(&state, ids["clip"].as_str().unwrap(), true).await.expect_err("a refusal");
        assert!(e.starts_with("The queue changed while you were reordering it."), "{e}");
        assert!(e.contains("Nothing was changed."), "{e}");
    }

    /// The printers list is only for names. When it fails the queue is still there, with the hub's sentence.
    #[tokio::test]
    async fn a_refused_printers_list_leaves_the_queue_standing_and_quotes_the_hub() {
        let w = world_with("queue-printers-503", queue_handler(QueueHub { printers_status: 503, ..Default::default() })).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = queue_view_in(&state).await.expect("the queue still loads");
        assert_eq!(v.entries.len(), 5);
        assert_eq!(v.ready.len(), 1);
        let note = v.printers_note.expect("a sentence where the names would be");
        assert!(note.contains("The hub could not list its printers."), "{note}");
    }

    /// A queue the hub will not give is an ERROR in the hub's words. It must never read as "Nothing lined up yet".
    #[tokio::test]
    async fn a_refused_queue_is_an_error_with_the_hubs_sentence_and_not_an_empty_list() {
        let w = world_with("queue-503", queue_handler(QueueHub { queue_status: 503, ..Default::default() })).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let e = queue_view_in(&state).await.expect_err("a refusal");
        assert_eq!(e, "The hub could not read the queue. Check the hub's disk and try again.");
        let w = world_with("queue-404", queue_handler(QueueHub { queue_status: 404, ..Default::default() })).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        assert!(queue_view_in(&state).await.is_err(), "a hub with no queue is not an empty queue");
    }

    // ------------------------------------------------------------------ Slicing, end to end

    const SLICING_WIRE: &str = include_str!("../tests/fixtures/slicing_wire.json");

    #[derive(Clone)]
    struct SliceHub {
        no_printers: bool,
        /// `GET /v1/slicer/presets` answers this status when it is not 0 (404 = a route the hub does not have).
        presets_status: u16,
        slice_refuses: bool,
        /// Which of the fixture's jobs `GET /v1/slicer/jobs/{id}` serves.
        job: &'static str,
        /// `GET /v1/slicer/jobs/{id}` answers this status when it is not 0; changeable mid-test.
        job_status: Arc<std::sync::atomic::AtomicU16>,
        queue_refuses: bool,
    }

    impl Default for SliceHub {
        fn default() -> Self {
            SliceHub {
                no_printers: false,
                presets_status: 0,
                slice_refuses: false,
                job: "done",
                job_status: Arc::new(std::sync::atomic::AtomicU16::new(0)),
                queue_refuses: false,
            }
        }
    }

    /// A hub whose answers are the ones the hub's own routes gave (`make-slicing-fixture.py`).
    fn slicing_handler(cfg: SliceHub) -> relay::fake::Handler {
        use serde_json::{json, Value};
        let wire: Value = serde_json::from_str(SLICING_WIRE).unwrap();
        Arc::new(move |method, path, query, _body| match (method, path) {
            ("GET", "/v1/printers") if cfg.no_printers => (200, json!([])),
            ("GET", "/v1/printers") => (200, wire["printers"].clone()),
            ("GET", "/v1/slicer/presets") if cfg.presets_status == 404 => (404, json!({})),
            ("GET", "/v1/slicer/presets") if cfg.presets_status != 0 => {
                (cfg.presets_status, json!({"reason": "The hub could not read Orca's profiles.", "fix": "Check that OrcaSlicer is installed."}))
            }
            ("GET", "/v1/slicer/presets") => {
                let pid = query["printer"].as_str().unwrap_or("");
                match wire["presets"].get(pid) {
                    Some(p) => (200, p.clone()),
                    None => (wire["presets_unknown_printer"]["status"].as_u64().unwrap() as u16, wire["presets_unknown_printer"]["body"].clone()),
                }
            }
            ("POST", "/v1/slicer/slice") if cfg.slice_refuses => (422, wire["refused_not_a_model"]["body"].clone()),
            ("POST", "/v1/slicer/slice") => (202, wire["accepted"].clone()),
            ("GET", p) if p.starts_with("/v1/slicer/jobs/") => match cfg.job_status.load(Ordering::SeqCst) {
                0 => (200, wire["jobs"][cfg.job].clone()),
                404 => (404, wire["job_unknown"]["body"].clone()),
                s => (s, json!({"reason": "The hub is busy.", "fix": "Try again."})),
            },
            ("POST", "/v1/queue") if cfg.queue_refuses => (422, wire["queue_add_refused"]["body"].clone()),
            ("POST", "/v1/queue") => (201, wire["queue_add_ok"]["body"].clone()),
            _ => (404, json!({"reason": "no such route", "fix": ""})),
        })
    }

    fn sw() -> serde_json::Value {
        serde_json::from_str(SLICING_WIRE).unwrap()
    }

    const ACME_M: &str = "Acme A1 (0.4 nozzle)";
    const ACME_P: &str = "0.20mm Standard @Acme A1 (0.4 nozzle)";
    const ACME_F: &str = "Acme PLA";

    /// Everything the hub saw, as (method, path, body). Every request must be one of the slice screen's own, and
    /// never one that starts a print, asks the assistant, or runs Orca for its defaults.
    fn slicing_traffic(w: &World) -> Vec<(String, String, serde_json::Value)> {
        let log = w.hub.log.lock().unwrap();
        assert!(!log.ran.is_empty(), "the hub saw nothing, so this proves nothing");
        let out: Vec<(String, String, serde_json::Value)> =
            log.ran.iter().map(|(_, m, p, _, b)| (m.clone(), p.clone(), b.clone())).collect();
        for (m, p, _) in &out {
            let ok = matches!(
                (m.as_str(), p.as_str()),
                ("GET", "/v1/printers") | ("GET", "/v1/slicer/presets") | ("POST", "/v1/slicer/slice") | ("POST", "/v1/queue")
            ) || (m == "GET" && p.starts_with("/v1/slicer/jobs/"));
            assert!(ok, "the slice screen sent {m} {p}");
            for never in ["/start", "/pause", "/cancel", "/stop", "/v1/ask", "/v1/slicer/preset\u{0}", "/schema", "/v1/printers/"] {
                let never = never.trim_end_matches('\u{0}');
                if never == "/v1/slicer/preset" {
                    assert_ne!(p.as_str(), never, "that route asks Orca for its defaults, and nothing here may");
                } else {
                    assert!(!p.contains(never), "the slice screen reached {p}");
                }
            }
        }
        out
    }

    fn count(t: &[(String, String, serde_json::Value)], m: &str, p: &str) -> usize {
        t.iter().filter(|(tm, tp, _)| tm == m && tp == p).count()
    }

    #[tokio::test]
    async fn opening_the_slice_screen_and_choosing_things_reads_and_never_slices() {
        let w = world_with("slice-setup", slicing_handler(SliceHub::default())).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = slicing_setup_in(&state, None, &slicing::Picks::default()).await.expect("setup");
        assert_eq!(v.printer_id.as_deref(), Some("acme-a1"), "the first printer is chosen");
        assert!(v.cannot_slice.is_none(), "Slice is ready");
        // Pick another printer, then another nozzle, then another filament: every choice is a read.
        let v = slicing_setup_in(&state, Some("sv08-max"), &slicing::Picks::default()).await.unwrap();
        assert_eq!(v.printer_id.as_deref(), Some("sv08-max"));
        let picks = slicing::Picks { machine: Some("Acme A1 (0.6 nozzle)".into()), changed: Some(slicing::Changed::Machine), ..Default::default() };
        slicing_setup_in(&state, Some("acme-a1"), &picks).await.unwrap();
        let t = slicing_traffic(&w);
        assert_eq!(count(&t, "POST", "/v1/slicer/slice"), 0, "choosing must never start a slice (it is CPU-heavy)");
        assert!(t.iter().all(|(m, _, _)| m == "GET"), "choosing wrote something: {t:?}");
    }

    #[tokio::test]
    async fn slicing_sends_a_model_a_printer_and_three_presets_and_no_setting_changes() {
        let w = world_with("slice-start", slicing_handler(SliceHub::default())).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let model = sw()["model_path"].as_str().unwrap().to_string();
        let s = slicing_start_in(&state, &model, "acme-a1", ACME_M, ACME_P, ACME_F).await.expect("slice started");
        assert_eq!(s.job_id, sw()["accepted"]["job_id"].as_str().unwrap());
        assert!(matches!(s.view, slicing::JobView::Running { .. }), "{:?}", s.view);
        let t = slicing_traffic(&w);
        let posts: Vec<&serde_json::Value> = t.iter().filter(|(m, p, _)| m == "POST" && p == "/v1/slicer/slice").map(|(_, _, b)| b).collect();
        assert_eq!(posts.len(), 1, "one click, one slice");
        let mut keys: Vec<&str> = posts[0].as_object().unwrap().keys().map(String::as_str).collect();
        keys.sort();
        assert_eq!(keys, ["filament", "machine", "model_path", "printer", "process", "vendor"], "no overrides, proposals, locks or request");
        assert_eq!(posts[0]["model_path"], model.as_str());
        assert_eq!(posts[0]["printer"], "acme-a1");
        assert_eq!(posts[0]["vendor"], "Acme");
        assert_eq!((posts[0]["machine"].as_str(), posts[0]["process"].as_str(), posts[0]["filament"].as_str()), (Some(ACME_M), Some(ACME_P), Some(ACME_F)));
    }

    #[tokio::test]
    async fn a_name_the_hub_does_not_list_sends_no_slice_at_all() {
        let w = world_with("slice-stale", slicing_handler(SliceHub::default())).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let e = slicing_start_in(&state, "/m.stl", "acme-a1", ACME_M, "A profile that was deleted", ACME_F).await.expect_err("refused");
        assert_eq!(e, slicing::CHOOSE_PRESETS);
        let e = slicing_start_in(&state, "/m.stl", "mystery", "x", "y", "z").await.expect_err("no profiles");
        assert!(e.starts_with("OrcaSlicer has no profiles for"), "{e}");
        assert_eq!(count(&slicing_traffic(&w), "POST", "/v1/slicer/slice"), 0);
    }

    #[tokio::test]
    async fn a_refused_slice_is_the_hubs_own_sentence_and_the_screen_is_still_there() {
        let w = world_with("slice-refused", slicing_handler(SliceHub { slice_refuses: true, ..Default::default() })).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let e = slicing_start_in(&state, "/nowhere.stl", "acme-a1", ACME_M, ACME_P, ACME_F).await.expect_err("refused");
        assert!(e.contains("is not a model file the hub can read."), "{e}");
        assert!(e.ends_with("Use one of: .stl, .3mf, .obj, .amf, .step, .stp."), "reason AND fix: {e}");
        // Setup is untouched by the refusal.
        assert!(slicing_setup_in(&state, None, &slicing::Picks::default()).await.is_ok());
    }

    #[tokio::test]
    async fn a_running_slice_then_a_finished_one_follow_the_hubs_job_and_only_read() {
        let w = world_with("slice-poll", slicing_handler(SliceHub { job: "running_with_percent", ..Default::default() })).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        match slicing_job_in(&state, "ceeb51a565b7", "Acme A1").await.unwrap() {
            slicing::JobView::Running { progress, .. } => assert_eq!(progress, Some(0.42)),
            other => panic!("{other:?}"),
        }
        let w = world_with("slice-poll-done", slicing_handler(SliceHub::default())).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        match slicing_job_in(&state, "ceeb51a565b7", "Acme A1").await.unwrap() {
            slicing::JobView::Done { title, tiles, .. } => {
                assert_eq!(title, "Sliced for Acme A1");
                assert_eq!(tiles[0].value, "2h 14m");
            }
            other => panic!("{other:?}"),
        }
        assert!(slicing_traffic(&w).iter().all(|(m, _, _)| m == "GET"), "following a slice must not write");
    }

    #[tokio::test]
    async fn a_hub_that_forgot_the_slice_says_so_at_once() {
        let h = SliceHub::default();
        h.job_status.store(404, Ordering::SeqCst);
        let w = world_with("slice-forgot", slicing_handler(h)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        match slicing_job_in(&state, "gone", "Acme A1").await.unwrap() {
            slicing::JobView::Lost { text, .. } => assert_eq!(text, slicing::FORGOTTEN),
            other => panic!("{other:?}"),
        }
    }

    #[tokio::test]
    async fn five_bad_polls_keep_the_screen_waiting_the_sixth_says_lost_and_a_good_one_resets_the_count() {
        let h = SliceHub::default();
        let status = h.job_status.clone();
        let w = world_with("slice-misses", slicing_handler(h)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        status.store(503, Ordering::SeqCst);
        for n in 1..slicing::MAX_MISSES {
            let e = slicing_job_in(&state, "j1", "").await.expect_err(&format!("poll {n} is an error the screen can ignore"));
            assert_eq!(e, "The hub is busy. Try again.");
        }
        // A good answer in the middle starts the count again.
        status.store(0, Ordering::SeqCst);
        assert!(matches!(slicing_job_in(&state, "j1", "").await.unwrap(), slicing::JobView::Done { .. }));
        status.store(503, Ordering::SeqCst);
        for _ in 1..slicing::MAX_MISSES {
            assert!(slicing_job_in(&state, "j1", "").await.is_err(), "the count restarted, so still waiting");
        }
        match slicing_job_in(&state, "j1", "").await.unwrap() {
            slicing::JobView::Lost { text, .. } => {
                assert_eq!(text, "Lost touch with the hub (The hub is busy. Try again.). Your Mac may still be slicing; come back and slice again to check.")
            }
            other => panic!("{other:?}"),
        }
    }

    #[tokio::test]
    async fn adding_to_the_queue_lists_the_hubs_own_gcode_by_the_models_name_and_starts_nothing() {
        let w = world_with("slice-queue", slicing_handler(SliceHub::default())).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let q = slicing_add_to_queue_in(&state, "ceeb51a565b7", "acme-a1", "Dragon Egg.stl").await.expect("queued");
        assert_eq!(q.title, "Added to your queue");
        assert_eq!(q.text, "Open the Queue tab to start it when the printer is free. Nothing prints until you say so.");
        let t = slicing_traffic(&w);
        let adds: Vec<&serde_json::Value> = t.iter().filter(|(m, p, _)| m == "POST" && p == "/v1/queue").map(|(_, _, b)| b).collect();
        assert_eq!(adds.len(), 1);
        assert_eq!(
            *adds[0],
            serde_json::json!({
                "path": sw()["jobs"]["done"]["result"]["gcode_path"],
                "prepared_for": "acme-a1",
                "name": "Dragon Egg",
            }),
            "the path is the hub's, the file is named after the model, and `printer` is absent so the hub's brand-and-model check stays on"
        );
    }

    #[tokio::test]
    async fn only_a_finished_slice_can_be_queued_and_a_refusal_is_the_hubs_sentence() {
        let w = world_with("slice-queue-running", slicing_handler(SliceHub { job: "running", ..Default::default() })).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let e = slicing_add_to_queue_in(&state, "ceeb51a565b7", "acme-a1", "Dragon Egg.stl").await.expect_err("nothing to queue yet");
        assert_eq!(e, slicing::NO_GCODE);
        assert_eq!(count(&slicing_traffic(&w), "POST", "/v1/queue"), 0, "no file, no request");
        let w = world_with("slice-queue-refused", slicing_handler(SliceHub { queue_refuses: true, ..Default::default() })).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let e = slicing_add_to_queue_in(&state, "ceeb51a565b7", "acme-a1", "Dragon Egg.stl").await.expect_err("refused");
        assert!(e.starts_with("prepared_for is required."), "{e}");
    }

    #[tokio::test]
    async fn a_hub_without_the_slicer_a_printers_list_that_fails_and_no_printers_each_say_so() {
        let w = world_with("slice-no-slicer", slicing_handler(SliceHub { presets_status: 404, ..Default::default() })).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = slicing_setup_in(&state, None, &slicing::Picks::default()).await.unwrap();
        let b = v.blocked.expect("blocked");
        assert_eq!(b.title, "Your Mac can't slice yet");
        assert!(b.message.starts_with("This hub does not have the slicer."), "{}", b.message);
        assert_eq!(v.printers.len(), 3, "the printers are still named");

        let w = world_with("slice-presets-503", slicing_handler(SliceHub { presets_status: 503, ..Default::default() })).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = slicing_setup_in(&state, None, &slicing::Picks::default()).await.expect("a failing part does not take the screen");
        assert!(v.blocked.is_none());
        assert_eq!(v.printers.len(), 3);
        assert_eq!(v.presets_problem.as_deref(), Some("The hub could not read Orca's profiles. Check that OrcaSlicer is installed."));
        assert_eq!(v.cannot_slice, v.presets_problem);

        let w = world_with("slice-no-printers", slicing_handler(SliceHub { no_printers: true, ..Default::default() })).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = slicing_setup_in(&state, None, &slicing::Picks::default()).await.unwrap();
        assert_eq!(v.blocked.expect("blocked").title, "No printer yet");
    }

    #[test]
    fn only_model_files_the_hubs_slicer_takes_get_a_slice_button() {
        let f = |name: &str| PilotFile {
            path: format!("/f/{name}"),
            name: name.to_string(),
            kind: None,
            kind_word: None,
            size: 0,
            size_text: String::new(),
            modified: None,
            last_opened: None,
            last_printed: None,
            has_thumbnail: false,
        };
        for yes in ["a.stl", "A.STL", "Robin+Coloured+17cm.3mf", "x.step", "x.obj"] {
            let r = row_of(&f(yes), Sort::default());
            assert!(r.can_slice && !r.ready_to_print, "{yes}");
        }
        for no in ["a.gcode", "a.gcode.zip", "notes.txt", "a.3mf.bak"] {
            assert!(!row_of(&f(no), Sort::default()).can_slice, "{no}");
        }
    }

    /// A slice is CPU-heavy on the hub's Mac, so it must begin in one place, on a click. This reads the screen's
    /// source: the call exists once, and no effect (which runs on load, on a change and on a timer) contains it.
    #[test]
    fn the_slice_call_is_made_only_from_the_slice_buttons_click() {
        let tsx = include_str!("../../src/Slice.tsx");
        assert_eq!(tsx.matches(".slicingStart(").count(), 1, "one call site");
        for chunk in tsx.split("useEffect(").skip(1) {
            let end = chunk.find("}, [").expect("an effect ends with its dependency list");
            assert!(!chunk[..end].contains("slicingStart"), "an effect starts a slice: {}", &chunk[..end]);
            assert!(!chunk[..end].contains("slice()"), "an effect starts a slice");
        }
        assert_eq!(tsx.matches("onSlice={slice}").count(), 1, "wired to the button and nothing else");
        assert!(tsx.contains("onClick={onSlice}"), "the button's click is what slices");
        assert!(!tsx.contains("slice();") && !tsx.contains("slice()\n"), "no bare call to slice()");
        // And the sheet offers it only for a model file, never for G-code the printer can already take.
        let files = include_str!("../../src/Files.tsx");
        assert!(files.contains("!row.readyToPrint && row.canSlice"), "Slice is offered only for a model file");
    }

    /// NOT A CLAIM, A TOOL: writes what the Rust side says for each slice screen, as the webview would receive it, to the
    /// file named by `PP_RENDER_OUT`, for `desktop/scripts/render/render-slice.sh` to feed a browser. Ignored so the suite
    /// never runs it; run it with `cargo test dump_the_slice_screens -- --ignored`.
    #[test]
    #[ignore]
    fn dump_the_slice_screens_for_the_render_check() {
        use serde_json::json;
        let out = std::env::var("PP_RENDER_OUT").expect("PP_RENDER_OUT names the file to write");
        let w = sw();
        let printers: Vec<model::Printer> = serde_json::from_value(w["printers"].clone()).unwrap();
        let by = |id: &str| printers.iter().find(|p| p.id == id).unwrap().clone();
        let setup = |id: &str, picks: slicing::Picks| slicing::setup(&printers, &by(id), &w["presets"][id], &picks).unwrap();
        let view = |name: &str| slicing::job_view(&w["jobs"][name], "Acme A1").unwrap();
        let file = PilotFile {
            path: w["model_path"].as_str().unwrap().to_string(),
            name: w["model_name"].as_str().unwrap().to_string(),
            kind: Some("STL".into()),
            kind_word: Some("an STL model".into()),
            size: 51_179,
            size_text: "51 KB".into(),
            modified: None,
            last_opened: None,
            last_printed: None,
            has_thumbnail: false,
        };
        let row = row_of(&file, Sort::default());
        let list = FileList { count_text: "1 file in your PrinterPilot folder".into(), folder_path: "/Users/alex/Documents/PrinterPilot".into(), truncated: false, rows: vec![row] };
        let big = |name: &str| {
            let mut j = w["jobs"][name].clone();
            j["result"]["error"]["stderr"] = json!("e".repeat(7_000));
            slicing::job_view(&j, "Acme A1").unwrap()
        };
        let dump = json!({
            "files": list,
            "setup_acme": setup("acme-a1", Default::default()),
            "setup_acme_06": setup("acme-a1", slicing::Picks { machine: Some("Acme A1 (0.6 nozzle)".into()), changed: Some(slicing::Changed::Machine), ..Default::default() }),
            "setup_acme_wrong_nozzle": setup("acme-a1", slicing::Picks { machine: Some("Acme A1 (0.6 nozzle)".into()), process: Some("0.20mm Standard @Acme A1 (0.4 nozzle)".into()), changed: Some(slicing::Changed::Process), ..Default::default() }),
            "setup_mystery": setup("mystery", Default::default()),
            "running": view("running"),
            "running_pct": view("running_with_percent"),
            "done": view("done"),
            "done_two_plates": view("done_two_plates"),
            "failed": view("failed_invalid_setting"),
            "failed_long": big("failed_noisy"),
            "queued": slicing::Queued { title: slicing::QUEUED_TITLE.into(), text: slicing::QUEUED_TEXT.into() },
        });
        std::fs::write(out, serde_json::to_string_pretty(&dump).unwrap()).unwrap();
    }

    /// NOT A CLAIM, A TOOL: writes what the Rust side says for the Queue screen, as the webview would receive it, to the
    /// file named by `PP_RENDER_OUT`, for `desktop/scripts/render/render-queue.sh`. Ignored so the suite never runs it.
    #[test]
    #[ignore]
    fn dump_the_queue_screens_for_the_render_check() {
        use serde_json::json;
        let out = std::env::var("PP_RENDER_OUT").expect("PP_RENDER_OUT names the file to write");
        let w: serde_json::Value = serde_json::from_str(QUEUE_WIRE).unwrap();
        let names = || Ok(vec![("sv08".to_string(), "SV08 Max".to_string()), ("u1".to_string(), "Snapmaker U1".to_string())]);
        let mut idle = w["listing"].clone();
        idle["entries"][0]["transfer"] = serde_json::Value::Null;
        let mut sending = w["listing"].clone();
        sending["entries"][0]["transfer"]["state"] = json!("uploading");
        sending["entries"][0]["transfer"]["sent_bytes"] = json!(1_200_000);
        let stop = &w["start_refused_preflight"];
        let full = &w["start_refused_no_room"];
        let b = |v: &serde_json::Value| (v["status"].as_u64().unwrap() as u16, v["body"].clone());
        let (ss, sb) = b(stop);
        let (fs, fb) = b(full);
        let problem = |s: u16, body: &serde_json::Value| {
            queue::start_refusal(s, body["reason"].as_str().unwrap(), body["fix"].as_str().unwrap(), body.get("preflight"))
        };
        let dump = json!({
            "entry_id": w["ids"]["owl"],
            "ready": queue::build(&idle, names()).unwrap(),
            "sending": queue::build(&sending, names()).unwrap(),
            "outcome_stop": {"view": queue::build(&idle, names()).unwrap(), "problem": problem(ss, &sb)},
            "outcome_no_room": {"view": queue::build(&idle, names()).unwrap(), "problem": problem(fs, &fb)},
            "outcome_sending": {"view": queue::build(&sending, names()).unwrap(), "problem": null},
        });
        std::fs::write(out, serde_json::to_string_pretty(&dump).unwrap()).unwrap();
    }

    /// THE SEAM THAT NO COMPILER CHECKS. `api.ts` names a command with a string and its arguments
    /// with object keys; Rust names them with a function and its parameters. A typo on either side
    /// type-checks on both and fails only when a customer clicks. This reads both files and
    /// requires every `invoke` to name a registered command with exactly its parameters (Tauri
    /// turns `printerId` into `printer_id`).
    #[test]
    fn every_invoke_in_the_screens_names_a_real_command_with_its_real_arguments() {
        let api = include_str!("../../src/api.ts");
        let me = include_str!("lib.rs");
        let registered: Vec<&str> = {
            let start = me.find("tauri::generate_handler![").expect("handler list");
            let end = me[start..].find("])").unwrap() + start;
            me[start + "tauri::generate_handler![".len()..end].split(',').map(str::trim).filter(|s| !s.is_empty()).collect()
        };
        let snake = |k: &str| {
            let mut out = String::new();
            for c in k.chars() {
                if c.is_ascii_uppercase() {
                    out.push('_');
                    out.push(c.to_ascii_lowercase());
                } else {
                    out.push(c);
                }
            }
            out
        };
        let mut seen = 0;
        for chunk in api.split("invoke<").skip(1) {
            let Some(q1) = chunk.find("('") else { continue };
            let rest = &chunk[q1 + 2..];
            let name = &rest[..rest.find('\'').unwrap()];
            assert!(registered.contains(&name), "api.ts invokes '{name}' but no such command is registered: {registered:?}");
            // The argument object, if there is one: `, { a, b })` or `, { a: x })`.
            let after = &rest[name.len() + 1..];
            let close = after.find(')').unwrap();
            let call = &after[..close];
            let mut js_args: Vec<String> = Vec::new();
            if let (Some(o), Some(c)) = (call.find('{'), call.rfind('}')) {
                js_args = call[o + 1..c].split(',').map(|a| a.split(':').next().unwrap().trim().to_string()).filter(|a| !a.is_empty()).collect();
            }
            // The Rust side: `async fn name(state: ..., a: T, b: T)`.
            let sig_start = me.find(&format!("async fn {name}(")).or_else(|| me.find(&format!("fn {name}("))).or_else(|| me.find(&format!("fn {name}<"))).unwrap_or_else(|| panic!("no fn {name}"));
            let sig_end = me[sig_start..].find(") ->").unwrap() + sig_start;
            let sig = me[sig_start..sig_end].replace("tauri::State<'_, AppState>", "state");
            let mut rust_args: Vec<String> = sig[sig.find('(').unwrap() + 1..]
                .split(',')
                .map(|p| p.trim().split(':').next().unwrap().trim().to_string())
                // `app: tauri::AppHandle` and `window: tauri::WebviewWindow` are injected by Tauri, like `state`; the screens
                // never pass them.
                .filter(|p| !p.is_empty() && p != "state" && p != "app" && p != "window")
                .collect();
            let mut want: Vec<String> = js_args.iter().map(|a| snake(a)).collect();
            want.sort();
            rust_args.sort();
            assert_eq!(want, rust_args, "api.ts calls '{name}' with {js_args:?} but the command takes {rust_args:?}");
            seen += 1;
        }
        assert!(seen >= 10, "this test found only {seen} invokes; it has stopped reading api.ts");
    }

    // ------------------------------------------------------------------ Model work, end to end

    const MODELWORK_WIRE: &str = include_str!("../tests/fixtures/modelwork_wire.json");
    const FUSE_WIRE: &str = include_str!("../tests/fixtures/fuse_wire.json");

    fn fw() -> serde_json::Value {
        serde_json::from_str(FUSE_WIRE).unwrap()
    }

    fn mw() -> serde_json::Value {
        serde_json::from_str(MODELWORK_WIRE).unwrap()
    }

    #[derive(Clone, Default)]
    struct ModelHub {
        /// `GET /v1/library` answers this status when it is not 0.
        library_status: u16,
        /// A key of the fixture's `inspect_refused`: every inspect is refused that way.
        inspect_refusal: Option<&'static str>,
        /// A key of the fixture's `edit_refused`: every edit is refused that way. None = the pencil topper is made.
        edit_refusal: Option<&'static str>,
        /// A top-level key of `fuse_wire.json` served for `POST /v1/fuse/inspect` ("" = inspect_needed).
        fuse_inspect: &'static str,
        /// Likewise for `POST /v1/fuse/apply` ("" = apply_unchecked). A body saying `ok: false` is served as the hub's 422.
        fuse_apply: &'static str,
    }

    /// A hub whose answers are the ones the hub's own routes gave (`make-modelwork-fixture.py`).
    fn model_handler(cfg: ModelHub) -> relay::fake::Handler {
        use serde_json::json;
        let wire = mw();
        let fuse = fw();
        Arc::new(move |method, path, _query, body| match (method, path) {
            ("POST", "/v1/fuse/inspect") => {
                let k = if cfg.fuse_inspect.is_empty() { "inspect_needed" } else { cfg.fuse_inspect };
                (200, fuse[k].clone())
            }
            ("POST", "/v1/fuse/apply") => {
                let k = if cfg.fuse_apply.is_empty() { "apply_unchecked" } else { cfg.fuse_apply };
                match fuse["refused"].get(k) {
                    Some(r) => (r["status"].as_u64().unwrap() as u16, r["body"].clone()),
                    None => {
                        let b = fuse[k].clone();
                        (if b["ok"] == false { 422 } else { 200 }, b)
                    }
                }
            }
            ("GET", "/v1/library") if cfg.library_status != 0 => {
                (cfg.library_status, json!({"reason": "The Library could not be read.", "fix": "Check the hub's disk."}))
            }
            ("GET", "/v1/library") => (200, wire["library"]["body"].clone()),
            ("POST", "/v1/cad/model/inspect") => {
                if let Some(k) = cfg.inspect_refusal {
                    let r = &wire["inspect_refused"][k];
                    return (r["status"].as_u64().unwrap() as u16, r["body"].clone());
                }
                let id = body["base"]["model"].as_str().unwrap_or("");
                match ["ginger", "kitty", "stl", "open"].iter().find(|n| wire["ids"][**n] == id) {
                    Some(n) => (200, wire["inspect"][*n]["body"].clone()),
                    None => (404, wire["inspect_refused"]["unknown_model"]["body"].clone()),
                }
            }
            ("POST", "/v1/cad/model/edit") => match cfg.edit_refusal {
                Some(k) => {
                    let r = &wire["edit_refused"][k];
                    (r["status"].as_u64().unwrap() as u16, r["body"].clone())
                }
                None => (201, wire["edit"]["topper"]["body"].clone()),
            },
            _ => (404, json!({"reason": "no such route", "fix": ""})),
        })
    }

    async fn model_world(name: &str, cfg: ModelHub, delay: Duration) -> World {
        let relay = FakeRelay::start().await;
        let hub = FakeHub::start(&relay.url, HubBehaviour { answer_pairs: true, delay, handler: model_handler(cfg) }).await;
        relay.register_code(CODE, &hub.deeplink(&relay.url, &hub.secret));
        let root = scratch(name);
        World { relay, hub, tokens: root.join("no-hub-here").join("tokens.json"), app_dir: root.join("app") }
    }

    /// Everything the hub saw, as (method, path, body). Every request must be one of the Models screen's own, and never one
    /// that addresses a printer, starts anything, asks the assistant, slices, or runs the OTHER mesh route.
    fn model_traffic(w: &World) -> Vec<(String, String, serde_json::Value)> {
        let log = w.hub.log.lock().unwrap();
        let out: Vec<(String, String, serde_json::Value)> = log.ran.iter().map(|(_, m, p, _, b)| (m.clone(), p.clone(), b.clone())).collect();
        for (m, p, _) in &out {
            let ok = matches!(
                (m.as_str(), p.as_str()),
                ("GET", "/v1/library") | ("POST", "/v1/cad/model/inspect") | ("POST", "/v1/cad/model/edit")
            );
            assert!(ok, "the Models screen sent {m} {p}");
            for never in ["/start", "/pause", "/cancel", "/stop", "/v1/ask", "/v1/printers", "/v1/queue", "/v1/slicer", "/v1/cad/mesh", "/v1/cad/designs", "/v1/fuse", "/schema"] {
                assert!(!p.contains(never), "the Models screen reached {p}");
            }
        }
        out
    }

    fn said(body: &serde_json::Value) -> String {
        let reason = body["reason"].as_str().unwrap();
        match body["fix"].as_str() {
            Some(f) if !f.is_empty() => format!("{reason} {f}"),
            _ => reason.to_string(),
        }
    }

    fn topper_steps() -> Vec<modelwork::DraftStep> {
        let d = |op: &str| modelwork::DraftStep { op: op.into(), part: "1".into(), axis: "z".into(), ..Default::default() };
        vec![
            modelwork::DraftStep { by: "size".into(), amount: "18".into(), extruder: "2".into(), ..d("scale") },
            modelwork::DraftStep {
                axis: "y".into(),
                across: "128".into(),
                up: "9".into(),
                size: "7.8".into(),
                shape: "hex".into(),
                reach: "end".into(),
                distance: "133.8709".into(),
                ..d("hole")
            },
        ]
    }

    #[tokio::test]
    async fn opening_the_models_screen_reads_the_library_and_nothing_else() {
        let w = model_world("mw-open", ModelHub::default(), Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = modelwork_library_in(&state).await.expect("the Library");
        assert_eq!(v.models.len(), 5);
        let t = model_traffic(&w);
        assert_eq!(t.len(), 1, "opening the screen is ONE read; inspecting is a click: {t:?}");
        assert_eq!((t[0].0.as_str(), t[0].1.as_str()), ("GET", "/v1/library"));
    }

    #[tokio::test]
    async fn looking_inside_a_model_sends_its_id_and_nothing_else_and_draws_what_the_hub_reported() {
        let w = model_world("mw-inspect", ModelHub::default(), Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let id = mw()["ids"]["ginger"].as_str().unwrap().to_string();
        let v = modelwork_inspect_in(&state, &id, "Garden gnome").await.expect("inspected");
        assert_eq!(v.parts.len(), 15);
        assert_eq!(v.tiles.iter().find(|t| t.id == "size").unwrap().value, "120.0 × 162.6 × 10.6 mm");
        let t = model_traffic(&w);
        assert_eq!(t.len(), 1);
        assert_eq!((t[0].0.as_str(), t[0].1.as_str()), ("POST", "/v1/cad/model/inspect"));
        assert_eq!(t[0].2, serde_json::json!({"base": {"model": id}}), "no frame, no steps, no name: a read of one model");
    }

    #[tokio::test]
    async fn every_refusal_of_an_inspection_reaches_the_screen_in_the_hubs_own_sentence() {
        for key in ["not_a_mesh", "file_gone", "timeout", "unavailable", "unknown_model"] {
            let w = model_world(&format!("mw-ir-{key}"), ModelHub { inspect_refusal: Some(key), ..Default::default() }, Duration::ZERO).await;
            let state = paired_state(&w, "http://127.0.0.1:1").await;
            let e = modelwork_inspect_in(&state, "m-1", "X").await.expect_err(key);
            assert_eq!(e, said(&mw()["inspect_refused"][key]["body"]), "{key}");
        }
        // and the two the hub says at length are not shortened
        assert!(said(&mw()["inspect_refused"]["timeout"]["body"]).ends_with("Use a lower-detail copy of the model."));
    }

    #[tokio::test]
    async fn every_refusal_of_an_edit_reaches_the_screen_whole_including_the_long_ones() {
        for key in ["hole_wider_than_part", "band_through_hole", "centre_off_part", "no_such_part", "stl", "unknown_model", "both_depth_and_end"] {
            let w = model_world(&format!("mw-er-{key}"), ModelHub { edit_refusal: Some(key), ..Default::default() }, Duration::ZERO).await;
            let state = paired_state(&w, "http://127.0.0.1:1").await;
            let e = modelwork_edit_in(&state, "m-1", "Garden gnome", "", &topper_steps()).await.expect_err(key);
            assert_eq!(e, said(&mw()["edit_refused"][key]["body"]), "{key}");
        }
        let long = said(&mw()["edit_refused"]["no_such_part"]["body"]);
        assert!(long.contains("Lebkuchenmann v4-SOLID-15") && long.len() > 300, "the hub's list of every part name survives: {long}");
        let band = said(&mw()["edit_refused"]["band_through_hole"]["body"]);
        assert!(band.contains("A hole cut into it counts as detail") && band.ends_with("Nothing was saved and your original model is untouched."), "{band}");
    }

    #[tokio::test]
    async fn making_the_change_sends_the_exact_steps_the_form_held_and_shows_the_saved_model() {
        let w = model_world("mw-edit", ModelHub::default(), Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let id = mw()["ids"]["ginger"].as_str().unwrap().to_string();
        let d = modelwork_edit_in(&state, &id, "Garden gnome", "Pencil topper", &topper_steps()).await.expect("saved");
        assert_eq!(d.saved.name, "Pencil topper");
        assert_eq!(d.lines.len(), 2);
        let t = model_traffic(&w);
        assert_eq!(t.len(), 1);
        assert_eq!((t[0].0.as_str(), t[0].1.as_str()), ("POST", "/v1/cad/model/edit"));
        assert_eq!(t[0].2["steps"], mw()["edit"]["topper"]["request"]["steps"], "what the hub was sent is what it accepted when it made the real file");
        assert_eq!(t[0].2["name"], "Pencil topper");
        assert_eq!(t[0].2["base"]["model"], id.as_str());
    }

    #[tokio::test]
    async fn a_typo_in_the_form_costs_nothing_because_nothing_is_sent() {
        let w = model_world("mw-typo", ModelHub::default(), Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let mut steps = topper_steps();
        steps[1].up = "nine".into();
        let e = modelwork_edit_in(&state, "m-1", "X", "", &steps).await.expect_err("a typo");
        assert!(e.starts_with("Change 2: “nine” is not a number."), "{e}");
        assert!(modelwork_edit_in(&state, "m-1", "X", "", &[]).await.is_err());
        assert!(w.hub.log.lock().unwrap().ran.is_empty(), "the hub was not asked, so no sandbox ran for a typo");
    }

    #[tokio::test]
    async fn a_library_the_hub_will_not_give_does_not_stop_a_model_from_being_looked_inside() {
        let w = model_world("mw-lib503", ModelHub { library_status: 503, ..Default::default() }, Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let e = modelwork_library_in(&state).await.expect_err("the Library is refused");
        assert_eq!(e, "The Library could not be read. Check the hub's disk.", "the hub's sentence, and never 'No models yet'");
        let id = mw()["ids"]["kitty"].as_str().unwrap().to_string();
        let v = modelwork_inspect_in(&state, &id, "Kitty key ring").await.expect("a model already chosen is still read");
        assert_eq!(v.parts.len(), 2);
    }

    /// THE CEILING. An ordinary call is cut off at the state's relay timing (here 500 ms); a model job is given its own
    /// longer wait. The hub below answers after 700 ms: the Library read, which has no such wait, gives up, and the
    /// inspection, which does, gets its answer. Without the longer wait the app would say the hub failed while the hub
    /// went on to save the edit.
    #[tokio::test]
    async fn a_model_job_is_given_longer_than_an_ordinary_call_to_answer() {
        let w = model_world("mw-patient", ModelHub::default(), Duration::from_millis(700)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await.with_model_wait(Duration::from_secs(5));
        assert!(modelwork_library_in(&state).await.is_err(), "an ordinary call gives up at 500 ms: the control for this test");
        let id = mw()["ids"]["ginger"].as_str().unwrap().to_string();
        let v = modelwork_inspect_in(&state, &id, "Garden gnome").await.expect("the inspection waited");
        assert_eq!(v.parts.len(), 15);
        let d = modelwork_edit_in(&state, &id, "Garden gnome", "", &topper_steps()).await.expect("and so did the edit");
        assert_eq!(d.lines.len(), 2);
    }

    #[tokio::test]
    async fn when_the_app_stops_waiting_for_an_edit_it_says_the_hub_may_still_finish() {
        let w = model_world("mw-impatient", ModelHub::default(), Duration::from_millis(900)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await.with_model_wait(Duration::from_millis(100));
        let e = modelwork_edit_in(&state, "m-1", "X", "", &topper_steps()).await.expect_err("gave up waiting");
        assert!(e.contains("may still have gone through, so check before trying again") || e.contains("check before trying again"), "{e}");
        assert!(!e.to_lowercase().contains("nothing was saved"), "the app does not know that: {e}");
    }

    // ------------------------------------------------------------------ Fix loose pieces, end to end

    /// Everything the hub saw, as (method, path, body). Every request must be one of the two fuse routes, and never one that
    /// addresses a printer, starts anything, slices, asks the assistant, or runs a model edit.
    fn fuse_traffic(w: &World) -> Vec<(String, String, serde_json::Value)> {
        let log = w.hub.log.lock().unwrap();
        let out: Vec<(String, String, serde_json::Value)> = log.ran.iter().map(|(_, m, p, _, b)| (m.clone(), p.clone(), b.clone())).collect();
        for (m, p, _) in &out {
            assert!(m == "POST" && (p == "/v1/fuse/inspect" || p == "/v1/fuse/apply"), "fix loose pieces sent {m} {p}");
            for never in ["/start", "/pause", "/cancel", "/stop", "/v1/ask", "/v1/printers", "/v1/queue", "/v1/slicer", "/v1/cad", "/v1/library", "/schema"] {
                assert!(!p.contains(never), "fix loose pieces reached {p}");
            }
        }
        out
    }

    fn toy_path() -> String {
        fw()["paths"]["toy"].as_str().unwrap().to_string()
    }

    #[tokio::test]
    async fn checking_for_loose_pieces_sends_the_path_to_the_fuse_route_and_nothing_else() {
        let w = model_world("fuse-inspect", ModelHub::default(), Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = fuse_inspect_in(&state, &toy_path()).await.expect("inspected");
        assert!(v.needed && v.can_apply);
        assert_eq!(v.headline, fw()["inspect_needed"]["headline"].as_str().unwrap());
        let t = fuse_traffic(&w);
        assert_eq!(t.len(), 1);
        assert_eq!((t[0].0.as_str(), t[0].1.as_str()), ("POST", "/v1/fuse/inspect"));
        assert_eq!(t[0].2, serde_json::json!({"path": toy_path()}));
    }

    #[tokio::test]
    async fn fusing_sends_the_path_alone_and_says_it_was_not_checked() {
        let w = model_world("fuse-apply", ModelHub::default(), Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = fuse_apply_in(&state, &toy_path()).await.expect("fused");
        assert!(v.changed && !v.verified && v.title == fuse::UNCHECKED_TITLE);
        let t = fuse_traffic(&w);
        assert_eq!(t.len(), 1);
        assert_eq!((t[0].0.as_str(), t[0].1.as_str()), ("POST", "/v1/fuse/apply"));
        assert_eq!(t[0].2, serde_json::json!({"path": toy_path()}), "no slice body, no printer");
    }

    #[tokio::test]
    async fn an_stl_is_never_fused_the_hub_is_not_even_asked() {
        let w = model_world("fuse-stl", ModelHub::default(), Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let e = fuse_apply_in(&state, "/x/Toy.stl").await.expect_err("an STL");
        assert_eq!(e, fuse::STL_CANNOT_FUSE);
        let v = fuse_inspect_in(&state, "/x/Toy.stl").await.expect("an STL can be looked at");
        assert!(v.needed && !v.can_apply);
        let t = fuse_traffic(&w);
        assert_eq!(t.len(), 1, "only the inspection reached the hub: {t:?}");
        assert_eq!(t[0].1, "/v1/fuse/inspect");
    }

    #[tokio::test]
    async fn the_hubs_refusals_arrive_word_for_word_reason_then_fix() {
        let f = fw();
        let w = model_world("fuse-refuse", ModelHub { fuse_apply: "stl_apply", ..Default::default() }, Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let e = fuse_apply_in(&state, &toy_path()).await.expect_err("refused");
        assert_eq!(e, said(&f["refused"]["stl_apply"]["body"]));
        let w = model_world("fuse-refuse2", ModelHub { fuse_apply: "apply_unreadable", ..Default::default() }, Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let e = fuse_apply_in(&state, &toy_path()).await.expect_err("refused");
        assert_eq!(e, f["apply_unreadable"]["reason"].as_str().unwrap());
        let w = model_world("fuse-refuse3", ModelHub { fuse_inspect: "inspect_unreadable", ..Default::default() }, Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let e = fuse_inspect_in(&state, &toy_path()).await.expect_err("an ok:false inspection is a refusal");
        assert_eq!(e, f["inspect_unreadable"]["reason"].as_str().unwrap());
    }

    #[tokio::test]
    async fn when_the_app_stops_waiting_for_a_fuse_it_says_the_hub_may_still_finish() {
        let w = model_world("fuse-impatient", ModelHub::default(), Duration::from_millis(900)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await.with_model_wait(Duration::from_millis(100));
        let e = fuse_apply_in(&state, &toy_path()).await.expect_err("gave up waiting");
        // The relay path words it itself ("It may still have gone through, so check before trying again"); either way it must
        // not claim nothing happened.
        assert!(e.contains("may still") && e.contains("before trying again") || e == fuse::APPLY_NO_ANSWER, "{e}");
        assert!(!e.to_lowercase().contains("nothing was"), "the app does not know that: {e}");
    }

    /// Both hub calls begin in one place each, on a click: never an effect, a timer, or the model-choosing click itself.
    #[test]
    fn the_fuse_calls_are_made_only_from_a_click_and_never_from_an_effect_or_a_timer() {
        let tsx = include_str!("../../src/Models.tsx");
        assert_eq!(tsx.matches(".fuseInspect(").count(), 1, "one call site");
        assert_eq!(tsx.matches(".fuseApply(").count(), 1, "one call site");
        assert!(!tsx.contains("setInterval") && !tsx.contains("setTimeout"));
        for chunk in tsx.split("useEffect(").skip(1) {
            let end = chunk.find("}, [").or_else(|| chunk.find("[loadLibrary]")).expect("an effect ends with its dependency list");
            for call in ["fuseInspect", "fuseApply", "checkLoose", "fuseThem"] {
                assert!(!chunk[..end].contains(call), "an effect reaches {call}");
            }
        }
        // choosing a model must not start a fuse inspection
        let look = tsx.split("const lookInside").nth(1).unwrap().split("const make").next().unwrap();
        assert!(!look.contains("fuse"), "looking inside a model must not run a fuse check: {look}");
    }

    /// Looking inside a model and changing it are CPU-heavy on the hub's Mac (a sandbox, one job at a time), and a change
    /// writes a Library file. Each must begin from a CLICK. This reads the screen's source: each call exists once, no
    /// timer exists, and no effect reaches a read on load, on navigation or on a change of choice.
    ///
    /// ONE click-originated open is permitted: clicking a running print's model render opens that model, the same as clicking it in
    /// the list. That click carries an explicit `openRequested` intent into this screen, which a single effect consumes once (a ref
    /// guards it, the parent clears it). The effect is allowed to reach `lookInside` ONLY behind `openRequested`; every other effect,
    /// and plain navigation (no intent), still reads nothing.
    #[test]
    fn the_model_calls_are_made_only_from_a_click_and_never_from_an_effect_or_a_timer() {
        let tsx = include_str!("../../src/Models.tsx");
        assert_eq!(tsx.matches(".modelworkInspect(").count(), 1, "one call site");
        assert_eq!(tsx.matches(".modelworkEdit(").count(), 1, "one call site");
        let mut click_originated = 0;
        for chunk in tsx.split("useEffect(").skip(1) {
            let end = chunk.find("}, [").or_else(|| chunk.find("[loadLibrary]")).expect("an effect ends with its dependency list");
            let body = &chunk[..end];
            for call in ["modelworkInspect", "modelworkEdit", "make("] {
                assert!(!body.contains(call), "an effect reaches {call}: {body}");
            }
            if body.contains("lookInside") {
                click_originated += 1;
                assert!(body.contains("if (!openRequested || consumedOpen.current) return"), "the one permitted open is gated on the click's intent, once: {body}");
                assert!(body.contains("consumedOpen.current = true"), "and it is consumed: {body}");
                assert!(chunk[end..].starts_with("}, [openRequested])"), "and it runs only when that intent changes: {}", &chunk[end..end + 40]);
            }
        }
        assert_eq!(click_originated, 1, "exactly one effect opens a model, and only for the render click");
        for timer in ["setInterval", "setTimeout", "requestAnimationFrame"] {
            assert!(!tsx.contains(timer), "the Models screen runs on {timer}");
        }
        assert_eq!(tsx.matches("onClick={() => lookInside(m)}").count(), 1, "the click on a model is what reads it");
        assert_eq!(tsx.matches("onClick={() => onMake(name, steps)}").count(), 1, "the button is what changes it");
        assert_eq!(tsx.matches("lookInside(").count(), 2, "the list click, and the render click's one consumed intent");
        assert_eq!(tsx.matches("lookInside(openRequested)").count(), 1);
        assert_eq!(tsx.matches("useEffect(").count(), 2, "one reads the Library list, once; one consumes the render click's intent");
        // The intent is set by that click only.
        let app = include_str!("../../src/App.tsx");
        assert_eq!(app.matches("setOpenRequested(m)").count(), 1, "only the render click's handler raises the intent");
        assert!(!include_str!("../../src/Hero.tsx").contains("modelworkInspect"), "the card asks only which model, never reads one");
    }

    /// The webview holds what was typed as TEXT and computes no number. A number parsed or rounded in TSX is a number
    /// decided outside Rust.
    #[test]
    fn the_models_screen_parses_and_computes_no_number() {
        let tsx = include_str!("../../src/Models.tsx");
        for banned in ["parseFloat", "parseInt", "Number(", "Math.", "toFixed", "isNaN", ".length *", "* 100"] {
            assert!(!tsx.contains(banned), "Models.tsx does arithmetic with {banned}");
        }
        let api = include_str!("../../src/api.ts");
        let draft = &api[api.find("export interface ModelDraftStep").unwrap()..];
        let draft = &draft[..draft.find("\n}\n").unwrap()];
        assert!(!draft.contains(": number"), "the draft form holds text only: {draft}");
        assert!(draft.contains("amount: string") && draft.contains("distance: string"));
    }

    /// The Models screen touches no printer: it offers no Start, Pause or Cancel, and calls nothing that does.
    #[test]
    fn the_models_screen_has_no_printer_control() {
        let tsx = include_str!("../../src/Models.tsx");
        for banned in ["startPrint", "queueStart", "queueMove", "queueRemove", "slicingStart", "printerDetail", "transfer(", "api.pause", "api.cancel", "api.stop"] {
            assert!(!tsx.contains(banned), "Models.tsx reaches for {banned}");
        }
        let app = include_str!("../../src/App.tsx");
        assert!(app.contains("<Models") && app.contains("setTab('models')"), "the screen is reachable");
    }

    /// NOT A CLAIM, A TOOL: writes what the Rust side says for each Models screen, as the webview would receive it, to the
    /// file named by `PP_RENDER_OUT`, for `desktop/scripts/render/render-models.sh`. Ignored so the suite never runs it.
    #[test]
    #[ignore]
    fn dump_the_model_screens_for_the_render_check() {
        use serde_json::json;
        let out = std::env::var("PP_RENDER_OUT").expect("PP_RENDER_OUT names the file to write");
        let w = mw();
        let refusal = |status_body: &serde_json::Value| hub::refusal(status_body["status"].as_u64().unwrap() as u16, status_body["body"].to_string().as_bytes()).to_string();
        let inspect = |n: &str| modelwork::inspect_view(&w["inspect"][n]["body"], n).unwrap();
        let mut bad = w["inspect"]["ginger"]["body"].clone();
        bad["report"]["parts"][1] = json!({"index": 2, "name": "Lebkuchenmann v4-SOLID-2", "triangles": "lots"});
        let dump = json!({
            "ids": w["ids"],
            "library": modelwork::library_view(&w["library"]["body"]).unwrap(),
            "library_after": modelwork::library_view(&w["library_after"]["body"]).unwrap(),
            "inspect": {
                "ginger": inspect("ginger"), "kitty": inspect("kitty"), "stl": inspect("stl"), "open": inspect("open"),
                "bad_part": modelwork::inspect_view(&bad, "bad").unwrap(),
            },
            "errors": {
                "inspect_timeout": refusal(&w["inspect_refused"]["timeout"]),
                "inspect_unavailable": refusal(&w["inspect_refused"]["unavailable"]),
                "edit_band": refusal(&w["edit_refused"]["band_through_hole"]),
                "edit_wider": refusal(&w["edit_refused"]["hole_wider_than_part"]),
                "edit_no_part": refusal(&w["edit_refused"]["no_such_part"]),
                "library": "The Library could not be read. Check the hub's disk.",
                "typo": modelwork::build_steps(&[modelwork::DraftStep { op: "scale".into(), part: "1".into(), axis: "z".into(), by: "size".into(), amount: "eighteen".into(), ..Default::default() }]).unwrap_err(),
            },
            "done": modelwork::edit_done(&w["edit"]["topper"]["body"], "Garden gnome").unwrap(),
        });
        std::fs::write(out, serde_json::to_string_pretty(&dump).unwrap()).unwrap();
    }

    /// THE DIRECT DOOR. The tests above go through the relay; a hub on the customer's own Mac is reached over HTTP, whose
    /// client has its own fifteen-second ceiling. `patient` must replace it per request. The hub below accepts the
    /// connection and never answers: a patient Hub told to wait 300 ms gives up in about 300 ms, not at the ordinary 15 s.
    /// (That a patient Hub waits LONGER than 15 s cannot be run in a test; `longest_wait` is what is checked for that.)
    #[tokio::test]
    async fn a_patient_hub_stops_waiting_when_told_to_on_the_direct_door_and_not_at_the_ordinary_ceiling() {
        // Unlike `decoy`, this keeps each connection OPEN and silent, so the only way out is the client's own timeout.
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", l.local_addr().unwrap());
        tokio::spawn(async move {
            let mut held = Vec::new();
            while let Ok((sock, _)) = l.accept().await {
                held.push(sock);
            }
        });
        let plain = Hub::new(base.clone(), "t").unwrap();
        assert_eq!(plain.longest_wait(), Duration::from_secs(15));
        let patient = Hub::new(base, "t").unwrap().patient(Duration::from_millis(300));
        assert_eq!(patient.longest_wait(), Duration::from_millis(300));
        let started = std::time::Instant::now();
        let r = tokio::time::timeout(Duration::from_secs(6), patient.model_inspect("m-1")).await.expect("it gave up on its own, well before the ordinary ceiling");
        assert_eq!(r.unwrap_err().to_string(), hub::NO_ANSWER_IN_TIME);
        assert!(started.elapsed() < Duration::from_secs(5), "{:?}", started.elapsed());
        assert_eq!(Hub::new("http://x", "t").unwrap().patient(modelwork::MODEL_JOB_WAIT).longest_wait(), modelwork::MODEL_JOB_WAIT);
    }

    // ------------------------------------------------------------------ The assistant, end to end

    const ASK_WIRE_DIR: &str = "../../PrinterPilotTests/Fixtures/ask-wire";

    /// The hub's own recorded answers (the files the phone's tests decode too), read at run time so the list of
    /// fixtures cannot drift from the directory.
    fn ask_wire(name: &str) -> serde_json::Value {
        let p = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join(ASK_WIRE_DIR).join(format!("{name}.json"));
        serde_json::from_str(&std::fs::read_to_string(&p).unwrap_or_else(|e| panic!("{}: {e}", p.display()))).unwrap()
    }

    #[derive(Clone, Default)]
    struct AskHub {
        /// Every ask route answers a missing-route 404 (a hub too old to have the assistant).
        old_hub: bool,
        /// `POST /v1/ask/design` is refused with the hub's own sentence.
        design_refused: bool,
        /// `POST /v1/ask/why` answers 422 with the hub's sentence for "no AI set up".
        no_ai: bool,
    }

    fn ask_handler(cfg: AskHub) -> relay::fake::Handler {
        use serde_json::json;
        Arc::new(move |method, path, _query, body| {
            if cfg.old_hub && path.starts_with("/v1/ask") {
                return (404, serde_json::Value::Null);
            }
            match (method, path) {
                ("GET", "/v1/ask") => (200, ask_wire("capabilities")),
                ("POST", "/v1/ask/why") if cfg.no_ai => (
                    422,
                    serde_json::json!({"reason": "No AI is set up on this hub, so I cannot work that out from a description.", "fix": "Sign in to Claude on the Mac running the hub."}),
                ),
                ("POST", "/v1/ask/why") => {
                    if body["subject"]["kind"] != "print" || body["subject"]["id"].as_str().unwrap_or("").is_empty() {
                        return (422, serde_json::json!({"reason": "wrong subject", "fix": ""}));
                    }
                    (200, ask_wire("why-answered"))
                }
                ("POST", "/v1/ask/design") if cfg.design_refused => (200, ask_wire("design-refused")),
                ("POST", "/v1/ask/design") => (201, ask_wire("design-generated")),
                ("POST", p) if p.starts_with("/v1/ask/design/") && p.ends_with("/discard") => {
                    (200, serde_json::json!({"discarded": p.trim_start_matches("/v1/ask/design/").trim_end_matches("/discard")}))
                }
                ("POST", "/v1/ask/ai-search") => (200, ask_wire("ai-search-spread")),
                ("POST", "/v1/ask/ai-search/similar") => (200, ask_wire("ai-search-similar")),
                _ => (404, serde_json::json!({"reason": "no such route", "fix": ""})),
            }
        })
    }

    async fn ask_world(name: &str, cfg: AskHub, delay: Duration) -> World {
        let relay = FakeRelay::start().await;
        let hub = FakeHub::start(&relay.url, HubBehaviour { answer_pairs: true, delay, handler: ask_handler(cfg) }).await;
        relay.register_code(CODE, &hub.deeplink(&relay.url, &hub.secret));
        let root = scratch(name);
        World { relay, hub, tokens: root.join("no-hub-here").join("tokens.json"), app_dir: root.join("app") }
    }

    /// Everything the hub saw. Every request must be one of the assistant's own, and none may reach a printer, a queue, a
    /// slicer or the chat routes the phone does not use.
    fn ask_traffic(w: &World) -> Vec<(String, String, serde_json::Value)> {
        let log = w.hub.log.lock().unwrap();
        let out: Vec<_> = log.ran.iter().map(|(_, m, p, _, b)| (m.clone(), p.clone(), b.clone())).collect();
        for (m, p, _) in &out {
            assert!(p.starts_with("/v1/ask"), "the assistant sent {m} {p}");
            for never in ["/start", "/pause", "/cancel", "/stop", "/v1/printers", "/v1/queue", "/v1/slicer", "/v1/chat", "/v1/ask/slice", "/v1/ask/design/options"] {
                assert!(!p.contains(never), "the assistant reached {p}");
            }
        }
        out
    }

    #[tokio::test]
    async fn why_is_asked_of_the_hub_about_the_print_and_answered_from_its_record() {
        let w = ask_world("ask-why", AskHub::default(), Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = ask_why_in(&state, "att-77", "  Why did this print fail?  ").await.expect("answered");
        assert_eq!(v.answer, "It warped at layer 40.");
        assert!(v.facts.contains(&"failure class: warp".to_string()));
        let t = ask_traffic(&w);
        assert_eq!(t.len(), 1);
        assert_eq!((t[0].0.as_str(), t[0].1.as_str()), ("POST", "/v1/ask/why"));
        assert_eq!(t[0].2, assistant::why_body("Why did this print fail?", "att-77"), "the hub got exactly the body the phone sends");
    }

    #[tokio::test]
    async fn an_empty_question_never_reaches_the_hub() {
        let w = ask_world("ask-empty", AskHub::default(), Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        assert!(ask_why_in(&state, "att-1", "   ").await.is_err());
        assert!(ask_design_in(&state, "", None).await.is_err());
        assert!(ask_search_in(&state, " \n").await.is_err());
        assert!(w.hub.log.lock().unwrap().ran.is_empty(), "nothing was asked, so the hub saw nothing");
    }

    #[tokio::test]
    async fn the_hubs_own_refusal_reaches_the_customer_word_for_word() {
        let w = ask_world("ask-noai", AskHub { no_ai: true, ..Default::default() }, Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let e = ask_why_in(&state, "att-1", "why?").await.expect_err("refused");
        assert_eq!(
            e,
            "No AI is set up on this hub, so I cannot work that out from a description. Sign in to Claude on the Mac running the hub."
        );
    }

    #[tokio::test]
    async fn a_hub_with_no_assistant_gets_the_phones_sentences() {
        let w = ask_world("ask-oldhub", AskHub { old_hub: true, ..Default::default() }, Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        assert_eq!(ask_why_in(&state, "a", "why?").await.unwrap_err(), assistant::WHY_UNAVAILABLE);
        assert_eq!(ask_design_in(&state, "a hook", None).await.unwrap_err(), assistant::DESIGN_UNAVAILABLE);
    }

    #[tokio::test]
    async fn a_design_the_ai_makes_is_stored_by_the_hub_and_can_be_discarded() {
        let w = ask_world("ask-design", AskHub::default(), Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = ask_design_in(&state, " A 40 mm hook that holds a broom handle ", None).await.expect("made");
        let d = v.design.expect("a design");
        assert!(v.made && d.name == "Broom hook");
        ask_design_discard_in(&state, &d.design).await.expect("discarded");
        let t = ask_traffic(&w);
        assert_eq!(t[0].2, serde_json::json!({"request": "A 40 mm hook that holds a broom handle"}));
        assert_eq!((t[1].0.as_str(), t[1].1.as_str()), ("POST", "/v1/ask/design/broom-hook-3f9243/discard"));
    }

    #[tokio::test]
    async fn a_refused_design_is_a_normal_answer_with_the_hubs_words() {
        let w = ask_world("ask-design-no", AskHub { design_refused: true, ..Default::default() }, Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = ask_design_in(&state, "a clock", None).await.expect("a refusal is an answer, not an error");
        assert!(!v.made && v.design.is_none() && v.message.contains("a clock needs many"));
    }

    #[tokio::test]
    async fn ai_search_runs_in_two_stages_and_the_second_carries_the_first_ones_words() {
        let w = ask_world("ask-search", AskHub::default(), Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let first = ask_search_in(&state, " a bendy dragon ").await.expect("stage 1");
        let id = match &first {
            assistant::SearchView::Spread { items, .. } => items[0].id.clone(),
            other => panic!("{other:?}"),
        };
        let second = ask_search_similar_in(&state, "a bendy dragon", &id).await.expect("stage 2");
        assert!(matches!(second, assistant::SimilarView::Close { .. }));
        let t = ask_traffic(&w);
        assert_eq!(t[0].2, serde_json::json!({"description": "a bendy dragon"}));
        assert_eq!((t[1].1.as_str(), &t[1].2), ("/v1/ask/ai-search/similar", &serde_json::json!({"description": "a bendy dragon", "id": "printables:1"})));
    }

    #[tokio::test]
    async fn capabilities_make_no_model_call_and_ask_nothing_else() {
        let w = ask_world("ask-caps", AskHub::default(), Duration::ZERO).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let c = ask_capabilities_in(&state).await.expect("capabilities");
        assert!(!c.ai_ready && c.ai_note.is_some());
        let t = ask_traffic(&w);
        assert_eq!(t.iter().map(|(m, p, _)| format!("{m} {p}")).collect::<Vec<_>>(), vec!["GET /v1/ask"]);
    }

    /// THE CEILING. An ordinary call is cut off at the relay's 500 ms here; an ask is a model call and is given its own,
    /// longer wait. The hub answers after 700 ms: the capabilities read gives up and every ask gets its answer. Without
    /// `patient` the Mac would say the hub failed while the hub went on to STORE the design.
    #[tokio::test]
    async fn an_ask_is_given_longer_than_an_ordinary_call_to_answer() {
        let w = ask_world("ask-patient", AskHub::default(), Duration::from_millis(700)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        assert!(ask_capabilities_in(&state).await.is_err(), "an ordinary call gives up at 500 ms: the control for this test");
        ask_why_in(&state, "a", "why?").await.expect("why waited");
        ask_design_in(&state, "a hook", None).await.expect("design waited");
        ask_search_in(&state, "a dragon").await.expect("search waited");
        ask_search_similar_in(&state, "a dragon", "printables:1").await.expect("similar waited");
    }

    #[tokio::test]
    async fn a_print_with_a_ledger_record_offers_ask_why_under_its_story_and_one_without_does_not() {
        let w = world_with("jobs-ask", jobs_handler(false)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let d = job_detail_in(&state, "sv08", "sv08-20250723T120000").await.expect("detail");
        let a = d.ask.expect("this print has a ledger record, so the question is offered");
        assert_eq!(a.title, "Ask why this print failed", "the print failed");
        assert_eq!(a.attempt_id, "01M5265YSDVMYN4ZD4D6RFF2YX", "the attempt the hub's ledger holds for it");
        assert!(d.detail.sections.iter().any(|s| s.id == a.after_section), "the card has a section to sit under");
        let w2 = world_with("jobs-ask-none", jobs_handler_with(false, 404)).await;
        let state2 = paired_state(&w2, "http://127.0.0.1:1").await;
        let d2 = job_detail_in(&state2, "sv08", "sv08-20250723T120000").await.expect("detail without a ledger");
        assert!(d2.ask.is_none(), "no record: the ask could only answer that it has nothing");
    }

    /// A print the hub restarted during has more than one attempt. The question is about the one that SAW IT END, which is
    /// the last; asking about the first would answer from a record that stops at the restart.
    #[tokio::test]
    async fn ask_why_is_about_the_attempt_that_saw_the_print_end() {
        let wire: serde_json::Value = serde_json::from_str(JOBS_WIRE).unwrap();
        let first = wire["attempts"][0].clone();
        let mut second = first.clone();
        second["attempt_id"] = serde_json::json!("SECOND-ATTEMPT");
        second["started_at"] = serde_json::json!("2025-07-23T12:30:00Z");
        let two = serde_json::json!([first, second]);
        let inner = jobs_handler(false);
        let handler: relay::fake::Handler = Arc::new(move |m, p, q, b| {
            if p == "/v1/ledger/attempts" {
                (200, two.clone())
            } else {
                inner(m, p, q, b)
            }
        });
        let w = world_with("jobs-ask-two", handler).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let d = job_detail_in(&state, "sv08", "sv08-20250723T120000").await.expect("detail");
        assert_eq!(d.ask.expect("offered").attempt_id, "SECOND-ATTEMPT");
    }

    /// Every ask is a model call on the hub, and "Describe it" also stores a design there. Each must begin in one place,
    /// on a click. This reads the screen's source: each call exists once, no effect contains one, and nothing on the
    /// screen is a timer. The one call allowed in an effect makes no model call.
    #[test]
    fn the_asks_are_made_only_from_a_click_and_never_from_an_effect_or_a_timer() {
        let tsx = include_str!("../../src/Ask.tsx");
        for call in [".askWhy(", ".askDesign(", ".askSearch(", ".askSearchSimilar(", ".askDesignDiscard("] {
            assert_eq!(tsx.matches(call).count(), 1, "{call} must have one call site");
        }
        assert_eq!(tsx.matches("useEffect(").count(), 1, "the one effect reads the capabilities");
        for chunk in tsx.split("useEffect(").skip(1) {
            let end = chunk.find("}, [").expect("an effect ends with its dependency list");
            let effect = &chunk[..end];
            assert!(effect.contains("askCapabilities"), "the one effect is the capabilities read");
            for call in ["askWhy", "askDesign", "askSearch", "askOpenLink"] {
                assert!(!effect.contains(call), "an effect reaches {call}");
            }
        }
        for timer in ["setInterval", "setTimeout", "requestAnimationFrame"] {
            assert!(!tsx.contains(timer), "the assistant runs on {timer}");
        }
        // And the button is what asks.
        assert_eq!(tsx.matches("onClick={ask}").count(), 1);
        assert_eq!(tsx.matches("onClick={submit}").count(), 1);
        assert_eq!(tsx.matches("onClick={find}").count(), 1);
    }

    /// "AI picked these" is the phone's label for an answer the AI chose, and only that. It must appear in exactly one
    /// branch of the screen: the one that renders a `spread`.
    #[test]
    fn the_chosen_label_is_drawn_only_for_a_spread() {
        let tsx = include_str!("../../src/Ask.tsx");
        assert_eq!(tsx.matches("AI picked these").count(), 1);
        let at = tsx.find("AI picked these").unwrap();
        let before = &tsx[..at];
        let branch = before.rfind("phase.v.kind === ").unwrap();
        assert!(before[branch..].starts_with("phase.v.kind === 'spread'"), "the label sits under: {}", &before[branch..branch + 40]);
    }

    /// Jobs is read-only except for this one card, and the card is drawn only where the hub offered the question.
    #[test]
    fn the_jobs_screen_draws_ask_why_only_when_the_hub_offered_it() {
        let tsx = include_str!("../../src/Jobs.tsx");
        assert_eq!(tsx.matches("<AskWhyCard").count(), 1);
        assert!(tsx.contains("detail.ask && detail.ask.afterSection === s.id && <AskWhyCard"), "gated on the offer and on its section");
    }

    /// A link from the hub's index is opened by the operating system. The webview may not have a way to open anything
    /// else: the command takes a URL and the Rust side is what refuses a non-web one.
    #[test]
    fn opening_a_link_refuses_anything_that_is_not_a_web_address() {
        assert!(ask_open_link("file:///etc/passwd".into()).is_err());
        assert!(ask_open_link("javascript:alert(1)".into()).is_err());
        assert!(ask_open_link("".into()).is_err());
    }

    // ------------------------------------------------------------------ How was the print? and What the assistant remembers

    #[derive(Clone, Default)]
    struct HwiHub {
        /// Every route answers a missing-route 404 (a hub that predates them).
        old_hub: bool,
        /// `POST /v1/prints/{key}/answer` is refused with the hub's sentence.
        answer_refused: bool,
        /// `POST /v1/prints/{key}/diagnose` answers 422 "no AI".
        no_ai: bool,
        /// `DELETE /v1/chat/memory/{id}` answers the hub's "no note with that number".
        forget_missing: bool,
    }

    fn hwi_row(key: &str, shape: &str, secs_ago: i64) -> serde_json::Value {
        let at = (chrono::Utc::now() - chrono::Duration::seconds(secs_ago)).to_rfc3339_opts(chrono::SecondsFormat::Secs, true);
        serde_json::json!({"print_key": key, "printer_id": "snapmaker-u1", "shape": shape, "asked_at": at, "photo_count": 0,
                           "printer_name": "Snapmaker U1", "file": "a.gcode"})
    }

    fn hwi_handler(cfg: HwiHub) -> relay::fake::Handler {
        use serde_json::json;
        Arc::new(move |method, path, _query, _body| {
            if cfg.old_hub {
                return (404, serde_json::Value::Null);
            }
            match (method, path) {
                ("GET", "/v1/prints/asks") => (
                    200,
                    json!({"asks": [hwi_row("moonraker:00A11D", "finished", 600), hwi_row("hub:X", "stopped", 3 * 3600), hwi_row("bambu:1:2", "finished", 5 * 86_400)],
                           "total": 40, "photo_promise": "Your photos stay on this Mac."}),
                ),
                ("POST", p) if p.starts_with("/v1/prints/") && p.ends_with("/answer") => {
                    if cfg.answer_refused {
                        (503, json!({"reason": "The print feedback store could not be read.", "fix": ""}))
                    } else {
                        (200, json!({"print_key": "x", "wants_help": false}))
                    }
                }
                ("POST", p) if p.starts_with("/v1/prints/") && p.ends_with("/diagnose") => {
                    if cfg.no_ai {
                        (422, json!({"reason": "No AI is set up on this hub.", "fix": "Sign in to Claude on the Mac running the hub."}))
                    } else {
                        (
                            200,
                            json!({"answered": true, "causes": [{"cause": "Bed too cool.", "how_sure": "Most likely",
                                   "evidence": [{"label": "first layer bed temperature (C)", "quote": "55"}], "what_to_change": "Raise it to 60."}],
                                   "next_step": "Print again.", "evidence": {"looked_at": ["the slicer settings used"], "could_not_see": []}}),
                        )
                    }
                }
                ("GET", "/v1/chat/memory") => (
                    200,
                    json!({"notes": [{"id": 1, "text": "Prints PETG at 240 C.", "topic": "materials", "saved": 1721292800.0},
                                     {"id": 2, "text": "No brim."}, {"id": 3, "text": "SV08 is in the garage."}],
                           "count": 3, "promise": "Kept on this Mac."}),
                ),
                ("DELETE", "/v1/chat/memory") => (200, json!({"deleted": 3})),
                ("DELETE", p) if p.starts_with("/v1/chat/memory/") => {
                    if cfg.forget_missing {
                        (404, json!({"reason": "I do not have a note with that number.", "fix": "Refresh the list; it may already be gone."}))
                    } else {
                        (200, json!({"deleted": p.trim_start_matches("/v1/chat/memory/").parse::<i64>().unwrap_or(0)}))
                    }
                }
                _ => (404, json!({"reason": "no such route", "fix": ""})),
            }
        })
    }

    async fn hwi_world(name: &str, cfg: HwiHub) -> World {
        let relay = FakeRelay::start().await;
        let hub = FakeHub::start(&relay.url, HubBehaviour { answer_pairs: true, delay: Duration::ZERO, handler: hwi_handler(cfg) }).await;
        relay.register_code(CODE, &hub.deeplink(&relay.url, &hub.secret));
        let root = scratch(name);
        World { relay, hub, tokens: root.join("no-hub-here").join("tokens.json"), app_dir: root.join("app") }
    }

    /// THE ONLY ROUTES THESE TWO SCREENS MAY CALL, whichever door they used. Anything else, and anything that could reach
    /// a printer, panics. `photos` is allowed here because the direct-door tests use it; over the relay it never arrives.
    fn assert_own_route(method: &str, path: &str) {
        let key_route = |suffix: &str| path.starts_with("/v1/prints/") && path.ends_with(suffix) && path.matches('/').count() == 4;
        let ok = match method {
            "GET" => path == "/v1/prints/asks" || path == "/v1/chat/memory",
            "POST" => key_route("/answer") || key_route("/diagnose") || key_route("/photos"),
            "DELETE" => path == "/v1/chat/memory" || (path.starts_with("/v1/chat/memory/") && path.matches('/').count() == 4),
            _ => false,
        };
        assert!(ok, "these screens sent {method} {path}");
        for never in ["/start", "/pause", "/resume", "/cancel", "/stop", "/v1/printers", "/v1/queue", "/v1/slicer", "/v1/ask", "/v1/files", "/gcode", "/command"] {
            assert!(!path.contains(never), "these screens reached {path}");
        }
    }

    fn hwi_traffic(w: &World) -> Vec<(String, String, serde_json::Value)> {
        let log = w.hub.log.lock().unwrap();
        let out: Vec<_> = log.ran.iter().map(|(_, m, p, _, b)| (m.clone(), p.clone(), b.clone())).collect();
        for (m, p, _) in &out {
            assert_own_route(m, p);
        }
        out
    }

    fn keys(v: &howwasit::HowWasItView) -> Vec<&str> {
        v.asks.iter().map(|a| a.key.as_str()).collect()
    }

    #[tokio::test]
    async fn opening_how_was_it_reads_the_asks_newest_first_and_sends_nothing_else() {
        let w = hwi_world("hwi-open", HwiHub::default()).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = how_was_it_list_in(&state).await;
        assert_eq!(keys(&v), ["moonraker:00A11D", "hub:X", "bambu:1:2"]);
        assert_eq!(v.total, 40);
        assert_eq!(v.prompt_key.as_deref(), Some("moonraker:00A11D"), "the newest recent question is the prompt");
        assert_eq!(v.more_waiting.as_deref(), Some("39 more waiting"));
        assert_eq!(v.photo_promise.as_deref(), Some("Your photos stay on this Mac."));
        let log = w.hub.log.lock().unwrap();
        assert_eq!(log.ran.len(), 1);
        assert_eq!((log.ran[0].1.as_str(), log.ran[0].2.as_str()), ("GET", "/v1/prints/asks"));
        assert_eq!(log.ran[0].3, serde_json::json!({"order": "newest", "limit": "200"}), "the phone's exact query");
    }

    /// MUTATION: `how_was_it_answer_in` removes the row before the hub answers (or never removes it).
    #[tokio::test]
    async fn a_good_answer_reaches_the_hub_and_the_question_leaves_the_list() {
        let w = hwi_world("hwi-good", HwiHub::default()).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        how_was_it_list_in(&state).await;
        let out = how_was_it_answer_in(&state, "moonraker:00A11D", "good", "", &[]).await.unwrap();
        assert!(out.stored && out.failure.is_none() && out.photo_note.is_none());
        let v = out.view.expect("the list after the answer");
        assert_eq!(keys(&v), ["hub:X", "bambu:1:2"]);
        assert_eq!(v.total, 39, "the hub's total, one less");
        let sent: Vec<_> = hwi_traffic(&w).into_iter().filter(|t| t.0 == "POST").collect();
        assert_eq!(sent.len(), 1);
        assert_eq!(sent[0].1, "/v1/prints/moonraker:00A11D/answer", "the colon travels as the phone sends it");
        assert_eq!(sent[0].2, serde_json::json!({"rating": "great"}));
    }

    /// MUTATION: on a refusal, still drop the row (move `without` above the hub call).
    #[tokio::test]
    async fn an_answer_the_hub_refused_stays_in_the_list_with_the_reason() {
        let w = hwi_world("hwi-refused", HwiHub { answer_refused: true, ..Default::default() }).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        how_was_it_list_in(&state).await;
        let out = how_was_it_answer_in(&state, "moonraker:00A11D", "good", "", &[]).await.unwrap();
        assert!(!out.stored, "a tap that was not stored must not look answered");
        assert_eq!(out.failure.as_deref(), Some("That answer was not saved. The print feedback store could not be read."));
        let v = out.view.expect("the unchanged list");
        assert!(keys(&v).contains(&"moonraker:00A11D"));
        assert_eq!(v.total, 40);
        // The cache the NEXT answer starts from is unchanged too.
        let again = how_was_it_answer_in(&state, "hub:X", "dismiss", "", &[]).await.unwrap();
        assert!(!again.stored);
        assert_eq!(again.view.unwrap().asks.len(), 3);
    }

    /// MUTATION: dismiss sends another rating, or sends a note.
    #[tokio::test]
    async fn dismissing_sends_dismissed_to_the_hub_and_touches_nothing_else() {
        let w = hwi_world("hwi-dismiss", HwiHub::default()).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        how_was_it_list_in(&state).await;
        let out = how_was_it_answer_in(&state, "hub:X", "dismiss", "typed text that must not be sent", &[]).await.unwrap();
        assert!(out.stored);
        assert_eq!(keys(&out.view.unwrap()), ["moonraker:00A11D", "bambu:1:2"]);
        let t = hwi_traffic(&w);
        assert_eq!(t.len(), 2, "the list read, then the one answer: {t:?}");
        assert_eq!((t[1].0.as_str(), t[1].1.as_str()), ("POST", "/v1/prints/hub:X/answer"));
        assert_eq!(t[1].2, serde_json::json!({"rating": "dismissed"}));
        assert!(t.iter().all(|x| x.0 != "DELETE"), "the print's record is kept: nothing is deleted");
    }

    #[tokio::test]
    async fn a_problem_sends_the_kind_as_words_with_what_he_typed_and_the_phones_rating() {
        let w = hwi_world("hwi-problem", HwiHub::default()).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        how_was_it_list_in(&state).await;
        let out = how_was_it_answer_in(&state, "hub:X", "didntStick", " corner lifted ", &[]).await.unwrap();
        assert!(out.stored);
        let t = hwi_traffic(&w);
        assert_eq!(t[1].2, serde_json::json!({"rating": "failed", "note": "Problem: the print did not stick to the bed. corner lifted"}));
    }

    /// Over the relay a photo cannot be sent. The answer is stored FIRST, so that failure loses nothing.
    #[tokio::test]
    async fn a_photo_the_relay_cannot_carry_never_loses_the_saved_answer() {
        let w = hwi_world("hwi-photo-relay", HwiHub::default()).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        how_was_it_list_in(&state).await;
        let jpeg = base64_of(&[0xFF, 0xD8, 0xFF, 0xE0, 1, 2, 3]);
        let out = how_was_it_answer_in(&state, "hub:X", "spaghetti", "", &[jpeg]).await.unwrap();
        assert!(out.stored, "the answer is saved");
        let note = out.photo_note.expect("the customer is told about the photo");
        assert!(note.starts_with("Your answer is saved. No photo was sent: Sending a photo of the print needs a direct connection"), "{note}");
        assert!(!keys(&out.view.unwrap()).contains(&"hub:X"), "and the question is answered");
        let t = hwi_traffic(&w);
        assert_eq!(t.iter().filter(|x| x.1.ends_with("/answer")).count(), 1);
        assert!(t.iter().all(|x| !x.1.ends_with("/photos")), "a photo never travels as a relay request");
    }

    fn base64_of(b: &[u8]) -> String {
        use base64::Engine;
        base64::engine::general_purpose::STANDARD.encode(b)
    }

    #[tokio::test]
    async fn an_answer_the_screen_does_not_know_or_too_many_photos_send_nothing_at_all() {
        let w = hwi_world("hwi-refuse-early", HwiHub::default()).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        assert!(how_was_it_answer_in(&state, "hub:X", "cancel_print", "", &[]).await.is_err());
        assert!(how_was_it_answer_in(&state, "hub:X", "", "", &[]).await.is_err());
        assert!(how_was_it_answer_in(&state, "", "good", "", &[]).await.is_err());
        let four = vec![base64_of(&[0xFF, 0xD8, 0xFF, 1]); 4];
        assert!(how_was_it_answer_in(&state, "hub:X", "other", "", &four).await.is_err(), "refused BEFORE the answer is stored");
        assert!(w.hub.log.lock().unwrap().ran.is_empty(), "nothing reached the hub");
    }

    #[tokio::test]
    async fn the_diagnosis_is_words_asked_of_the_hub_for_that_print_and_changes_nothing() {
        let w = hwi_world("hwi-diagnose", HwiHub::default()).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let d = how_was_it_diagnose_in(&state, "moonraker:00A11D").await.expect("diagnosed");
        assert_eq!(d.causes[0].cause, "Bed too cool.");
        assert_eq!(d.causes[0].what_to_change.as_deref(), Some("Raise it to 60."));
        assert_eq!(d.footer, "This is a suggestion. Nothing has been changed on your printer.");
        let t = hwi_traffic(&w);
        assert_eq!(t.len(), 1);
        assert_eq!((t[0].0.as_str(), t[0].1.as_str()), ("POST", "/v1/prints/moonraker:00A11D/diagnose"));
        assert_eq!(t[0].2, serde_json::json!({}), "no question, as the phone sends none");
    }

    #[tokio::test]
    async fn a_diagnosis_the_hub_refuses_is_its_own_sentence_and_can_be_asked_again() {
        let w = hwi_world("hwi-noai", HwiHub { no_ai: true, ..Default::default() }).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let e = how_was_it_diagnose_in(&state, "hub:X").await.unwrap_err();
        assert_eq!(e, "No AI is set up on this hub. Sign in to Claude on the Mac running the hub.");
        assert!(how_was_it_diagnose_in(&state, "").await.is_err());
    }

    #[tokio::test]
    async fn an_old_hub_is_told_so_in_words_by_both_screens_and_not_shown_as_an_empty_list() {
        let w = hwi_world("hwi-old", HwiHub { old_hub: true, ..Default::default() }).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = how_was_it_list_in(&state).await;
        assert_eq!(v.unavailable.as_deref(), Some("This hub is too old to ask how prints went. Update PrinterPilot on your Mac."));
        assert!(v.asks.is_empty() && v.empty.is_none());
        let m = memory_list_in(&state).await;
        assert_eq!(m.unavailable.as_deref(), Some("This hub is too old to show this. Update PrinterPilot on your Mac."));
        assert_eq!(m.empty_text, None);
    }

    #[tokio::test]
    async fn a_refresh_that_fails_keeps_the_list_already_on_screen_and_says_why() {
        let w = hwi_world("hwi-keep", HwiHub::default()).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        how_was_it_list_in(&state).await;
        memory_list_in(&state).await;
        // The relay disappears; the app keeps what it has.
        w.relay.drop_connection(None);
        drop(w);
        let v = how_was_it_list_in(&state).await;
        assert_eq!(v.asks.len(), 3, "a failed refresh is not an empty list");
        assert!(v.notice.is_some());
        let m = memory_list_in(&state).await;
        assert_eq!(m.notes.len(), 3);
        assert!(m.notice.is_some());
    }

    // ---------------------------------------------------------------- the memory screen

    #[tokio::test]
    async fn opening_the_memory_screen_reads_the_notes_and_deletes_nothing() {
        let w = hwi_world("mem-open", HwiHub::default()).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = memory_list_in(&state).await;
        assert_eq!(v.notes.iter().map(|n| n.id).collect::<Vec<_>>(), [1, 2, 3]);
        assert_eq!(v.promise.as_deref(), Some("Kept on this Mac."));
        let t = hwi_traffic(&w);
        assert_eq!(t.len(), 1);
        assert_eq!((t[0].0.as_str(), t[0].1.as_str()), ("GET", "/v1/chat/memory"));
    }

    /// MUTATION: `memory_forget_in` removes the note whether or not the hub confirmed.
    #[tokio::test]
    async fn a_note_leaves_the_list_only_after_the_hub_confirms_the_delete() {
        let w = hwi_world("mem-forget", HwiHub::default()).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        memory_list_in(&state).await;
        let out = memory_forget_in(&state, 2).await;
        assert!(out.done && out.failure.is_none());
        assert_eq!(out.view.unwrap().notes.iter().map(|n| n.id).collect::<Vec<_>>(), [1, 3]);
        let t = hwi_traffic(&w);
        assert_eq!((t[1].0.as_str(), t[1].1.as_str()), ("DELETE", "/v1/chat/memory/2"));
        assert_eq!(t.len(), 2);
    }

    #[tokio::test]
    async fn a_failed_delete_keeps_the_note_and_quotes_the_hub() {
        let w = hwi_world("mem-forget-fail", HwiHub { forget_missing: true, ..Default::default() }).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        memory_list_in(&state).await;
        let out = memory_forget_in(&state, 99).await;
        assert!(!out.done);
        assert_eq!(out.failure.as_deref(), Some("I do not have a note with that number. Refresh the list; it may already be gone."));
        assert_eq!(out.view.unwrap().notes.len(), 3, "nothing vanished");
    }

    /// MUTATION: drop the `if !confirmed` refusal in `memory_forget_all_in`.
    #[tokio::test]
    async fn forget_everything_does_nothing_until_it_is_confirmed() {
        let w = hwi_world("mem-all", HwiHub::default()).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        memory_list_in(&state).await;
        let e = memory_forget_all_in(&state, false).await.unwrap_err();
        assert_eq!(e, "Forget everything needs your confirmation first. Nothing was deleted.");
        assert_eq!(hwi_traffic(&w).len(), 1, "only the list read: no DELETE was sent");
        let out = memory_forget_all_in(&state, true).await.unwrap();
        assert!(out.done);
        let v = out.view.unwrap();
        assert!(v.notes.is_empty() && v.empty_text.is_some() && !v.can_forget_all);
        let t = hwi_traffic(&w);
        assert_eq!((t[1].0.as_str(), t[1].1.as_str()), ("DELETE", "/v1/chat/memory"));
    }

    // ---------------------------------------------------------------- the direct door (raw HTTP, so the bytes can be read)

    #[derive(Clone, Debug)]
    struct Seen {
        method: String,
        path: String,
        headers: Vec<(String, String)>,
        body: Vec<u8>,
    }

    /// A hub on a loopback port that records every request exactly as it arrived and answers from `script`.
    async fn raw_hub(script: impl Fn(&str, &str) -> (u16, String) + Send + Sync + 'static) -> (String, Arc<Mutex<Vec<Seen>>>) {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", l.local_addr().unwrap());
        let seen = Arc::new(Mutex::new(Vec::<Seen>::new()));
        let (seen2, script) = (seen.clone(), Arc::new(script));
        tokio::spawn(async move {
            loop {
                let Ok((mut sock, _)) = l.accept().await else { break };
                let (seen, script) = (seen2.clone(), script.clone());
                tokio::spawn(async move {
                    let mut buf: Vec<u8> = Vec::new();
                    let mut chunk = [0u8; 8192];
                    let (head_end, len) = loop {
                        let n = sock.read(&mut chunk).await.unwrap_or(0);
                        if n == 0 {
                            return;
                        }
                        buf.extend_from_slice(&chunk[..n]);
                        if let Some(i) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
                            let head = String::from_utf8_lossy(&buf[..i]).to_lowercase();
                            let len = head
                                .lines()
                                .find_map(|l| l.strip_prefix("content-length:").map(|v| v.trim().parse::<usize>().unwrap_or(0)))
                                .unwrap_or(0);
                            break (i + 4, len);
                        }
                    };
                    while buf.len() < head_end + len {
                        let n = sock.read(&mut chunk).await.unwrap_or(0);
                        if n == 0 {
                            break;
                        }
                        buf.extend_from_slice(&chunk[..n]);
                    }
                    let head = String::from_utf8_lossy(&buf[..head_end]).to_string();
                    let mut lines = head.lines();
                    let mut first = lines.next().unwrap_or("").split(' ');
                    let (method, path) = (first.next().unwrap_or("").to_string(), first.next().unwrap_or("").to_string());
                    let headers = lines
                        .filter_map(|l| l.split_once(':').map(|(k, v)| (k.trim().to_lowercase(), v.trim().to_string())))
                        .collect();
                    let (status, body) = script(&method, &path);
                    seen.lock().unwrap().push(Seen { method, path, headers, body: buf[head_end..].to_vec() });
                    let resp = format!(
                        "HTTP/1.1 {status} X\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                        body.len()
                    );
                    let _ = sock.write_all(resp.as_bytes()).await;
                    let _ = sock.shutdown().await;
                });
            }
        });
        (base, seen)
    }

    fn direct_state(base: &str) -> AppState {
        let root = scratch("hwi-direct");
        let cfg = root.join("hub-config");
        std::fs::create_dir_all(&cfg).unwrap();
        let state = AppState::with_base(base.to_string()).with_relay_timing(fast());
        let c = connect_in(&state, Some(cfg.join("tokens.json")), Some(root.join("app")));
        assert!(c.paired && !c.via_relay, "{:?}", c.problem);
        state
    }

    fn header<'a>(s: &'a Seen, name: &str) -> Option<&'a str> {
        s.headers.iter().find(|(k, _)| k == name).map(|(_, v)| v.as_str())
    }

    /// THE ORDER AND THE BYTES, on the door that can carry a photo: the answer first, then each photo as a multipart part
    /// named `file`, each with the bearer token, each on the colon-bearing key's path.
    #[tokio::test]
    async fn on_the_direct_door_the_answer_is_stored_before_each_photo_and_the_photo_is_a_real_multipart_part() {
        let (base, seen) = raw_hub(|_, _| (200, "{}".to_string())).await;
        let state = direct_state(&base);
        let jpeg_a = vec![0xFF, 0xD8, 0xFF, 0xE0, 10, 11, 12];
        let jpeg_b = vec![0xFF, 0xD8, 0xFF, 0xDB, 20, 21];
        let out = how_was_it_answer_in(&state, "moonraker:00A11D", "spaghetti", "", &[base64_of(&jpeg_a), base64_of(&jpeg_b)]).await.unwrap();
        assert!(out.stored && out.photo_note.is_none(), "{out:?}");
        let s = seen.lock().unwrap().clone();
        assert_eq!(s.len(), 3);
        assert_eq!((s[0].method.as_str(), s[0].path.as_str()), ("POST", "/v1/prints/moonraker:00A11D/answer"));
        assert_eq!((s[1].method.as_str(), s[1].path.as_str()), ("POST", "/v1/prints/moonraker:00A11D/photos"));
        assert_eq!(s[2].path, "/v1/prints/moonraker:00A11D/photos");
        for r in &s {
            assert_own_route(&r.method, &r.path);
            assert!(header(r, "authorization").unwrap_or("").starts_with("Bearer pp_"), "{:?}", r.headers);
        }
        let ct = header(&s[1], "content-type").unwrap();
        let boundary = ct.strip_prefix("multipart/form-data; boundary=").expect(ct);
        assert_eq!(s[1].body, hub::multipart_photo_body(boundary, &jpeg_a));
        assert!(String::from_utf8_lossy(&s[1].body).contains("name=\"file\""));
        assert!(s[1].body.windows(jpeg_a.len()).any(|w| w == jpeg_a.as_slice()), "the photo's bytes are in the part");
        assert!(s[2].body.windows(jpeg_b.len()).any(|w| w == jpeg_b.as_slice()));
    }

    /// MUTATION: send the photos before the answer, or send them even when the answer was refused.
    #[tokio::test]
    async fn when_the_hub_refuses_the_answer_no_photo_is_sent_at_all() {
        let (base, seen) = raw_hub(|_, p| {
            if p.ends_with("/answer") { (503, r#"{"reason":"The print feedback store could not be read.","fix":""}"#.to_string()) } else { (200, "{}".to_string()) }
        })
        .await;
        let state = direct_state(&base);
        let out = how_was_it_answer_in(&state, "hub:X", "warping", "", &[base64_of(&[0xFF, 0xD8, 0xFF, 1])]).await.unwrap();
        assert!(!out.stored);
        assert_eq!(out.failure.as_deref(), Some("That answer was not saved. The print feedback store could not be read."));
        let s = seen.lock().unwrap().clone();
        assert_eq!(s.len(), 1, "only the answer was tried: {s:?}");
        assert!(s[0].path.ends_with("/answer"));
    }

    #[tokio::test]
    async fn a_photo_the_hub_refuses_says_so_in_its_words_and_the_answer_stays_saved() {
        let (base, seen) = raw_hub(|_, p| {
            if p.ends_with("/photos") { (413, r#"{"reason":"That photo is too large.","fix":"Send a smaller one."}"#.to_string()) } else { (200, "{}".to_string()) }
        })
        .await;
        let state = direct_state(&base);
        let ok = base64_of(&[0xFF, 0xD8, 0xFF, 1]);
        let out = how_was_it_answer_in(&state, "hub:X", "other", "", &[ok.clone(), base64_of(b"not a jpeg"), ok]).await.unwrap();
        assert!(out.stored);
        assert_eq!(
            out.photo_note.as_deref(),
            Some("Your answer is saved. No photo was sent: That photo is too large. Send a smaller one."),
            "the first reason told; a non-JPEG never leaves the Mac"
        );
        let photos = seen.lock().unwrap().iter().filter(|s| s.path.ends_with("/photos")).count();
        assert_eq!(photos, 2, "two valid photos tried; the non-JPEG was stopped here");
    }

    /// A key can never add a segment or a query. The colon stays as the phone sends it.
    #[tokio::test]
    async fn a_print_key_is_one_path_segment_on_the_wire() {
        let (base, seen) = raw_hub(|_, _| (200, "{}".to_string())).await;
        let state = direct_state(&base);
        how_was_it_answer_in(&state, "hub:a/b?c#d e%", "good", "", &[]).await.unwrap();
        how_was_it_diagnose_in(&state, "bambu:1200000032:1200000032").await.unwrap();
        let s = seen.lock().unwrap().clone();
        assert_eq!(s[0].path, "/v1/prints/hub:a%2Fb%3Fc%23d%20e%25/answer");
        assert_eq!(s[1].path, "/v1/prints/bambu:1200000032:1200000032/diagnose");
        for r in &s {
            assert_own_route(&r.method, &r.path);
        }
    }

    // ---------------------------------------------------------------- the screens (source)

    #[test]
    fn the_new_screens_name_real_commands_and_each_call_has_one_call_site() {
        let settings = include_str!("../../src/Settings.tsx");
        for call in [".memoryList(", ".memoryForget(", ".memoryForgetAll("] {
            assert_eq!(settings.matches(call).count(), 1, "{call} must have one call site in Settings.tsx");
        }
    }

    /// Forget everything is behind a confirmation in the SCREEN too: the only call passes `true`, and sits in the handler
    /// of the confirm button, never in the one that opens the confirmation.
    #[test]
    fn forget_everything_is_called_only_from_the_confirm_button() {
        let tsx = include_str!("../../src/Settings.tsx");
        assert_eq!(tsx.matches(".memoryForgetAll(true)").count(), 1);
        assert_eq!(tsx.matches(".memoryForgetAll(").count(), 1, "no call that passes anything but true");
        let at = tsx.find(".memoryForgetAll(true)").unwrap();
        let before = &tsx[..at];
        let handler = before.rfind("const ").unwrap();
        assert!(before[handler..].starts_with("const confirmForgetAll"), "the call sits in: {}", &before[handler..handler + 30]);
        assert!(tsx.contains("setConfirming(true)"), "another button only opens the confirmation");
    }

    /// Nothing answers a question, asks the AI or deletes a note from an effect or a timer: each begins in one click.
    #[test]
    fn answers_diagnoses_and_deletes_are_made_only_from_a_click() {
        for (name, tsx, calls) in [
            ("Settings.tsx", include_str!("../../src/Settings.tsx"), vec!["memoryForget", "memoryForgetAll"]),
        ] {
            for chunk in tsx.split("useEffect(").skip(1) {
                let end = chunk.find("}, [").expect("an effect ends with its dependency list");
                let effect = &chunk[..end];
                for c in &calls {
                    assert!(!effect.contains(c), "{name}: an effect reaches {c}");
                }
            }
            for timer in ["setTimeout", "requestAnimationFrame"] {
                assert!(!tsx.contains(timer), "{name} runs on {timer}");
            }
        }
    }

    #[test]
    fn jobs_no_longer_asks_how_it_came_out_and_the_app_has_a_settings_screen_for_the_memory() {
        // MUTATION: render `<HowWasIt` in Jobs.tsx again.
        let jobs = include_str!("../../src/Jobs.tsx");
        assert_eq!(jobs.matches("<HowWasIt").count(), 0);
        assert!(!jobs.contains("HowWasIt"), "no import of the removed card");
        let app = include_str!("../../src/App.tsx");
        assert!(app.contains("<Settings") && app.contains("setTab('settings')"));
    }

    // ------------------------------------------------------------------------------------------------ Chat

    #[derive(Default)]
    struct ChatFake {
        /// `POST .../turns` is refused with the hub's own sentence.
        turn_refused: bool,
        /// How many `GET /v1/chat/jobs/{id}` answers say "running" before "done".
        running_polls: usize,
        /// The routes answer a missing-route 404.
        old_hub: bool,
        polls: usize,
        /// What the hub holds for thread "t1": five turns, served two at a time.
        chunks_seen: Vec<(u64, usize)>,
        deleted: Vec<String>,
        /// When set, `begin` answers this `max_bytes`.
        begin_max: Option<u64>,
        /// Thread "t1" is running job-9, which has written this much of its reply.
        t1_running_live: Option<String>,
        /// `POST .../stop` answers 409 (nothing running).
        stop_conflict: bool,
        stops: usize,
        /// `POST /v1/chat/threads` has made "made-1": from then on the hub LISTS it, as a real hub does (the app checks the
        /// list to know a conversation still exists, so a fake that forgot it made one read as "no longer on the hub").
        made: bool,
        /// `GET /v1/chat/threads` fails (500, the hub's sentence).
        list_fails: bool,
    }

    fn chat_turn_json(role: &str, text: &str) -> serde_json::Value {
        serde_json::json!({"role": role, "at": 1.0, "text": text, "payload": {}})
    }

    fn chat_handler(cfg: Arc<std::sync::Mutex<ChatFake>>, refuse_turns: bool, old_hub: bool) -> relay::fake::Handler {
        use serde_json::json;
        Arc::new(move |method, path, query, body| {
            let mut c = cfg.lock().unwrap();
            if old_hub || c.old_hub {
                return (404, serde_json::Value::Null);
            }
            match (method, path) {
                ("GET", "/v1/chat/threads") if c.list_fails => (500, json!({"reason": "The hub could not read its conversations."})),
                ("GET", "/v1/chat/threads") => {
                    let mut threads = vec![
                        json!({"thread_id": "t0", "title": "Old", "status": "idle", "turns": 2, "updated": 10.0}),
                        json!({"thread_id": "t1", "title": "Why is my bed cold?", "status": "idle", "turns": 5, "updated": 900.0}),
                    ];
                    if c.made {
                        threads.push(json!({"thread_id": "made-1", "title": "hello there", "status": "idle", "turns": 2, "updated": 950.0}));
                    }
                    (200, json!({ "threads": threads }))
                }
                ("POST", "/v1/chat/threads") => {
                    c.made = true;
                    (201, json!({"thread_id": "made-1"}))
                }
                ("GET", "/v1/chat/threads/t1") => {
                    let from: usize = query["from"].as_str().unwrap_or("0").parse().unwrap_or(0);
                    let all = ["q1", "a1", "q2", "a2", "q3"];
                    let roles = ["customer", "assistant", "customer", "assistant", "customer"];
                    let end = (from + 2).min(5);
                    let page: Vec<_> = (from..end).map(|i| chat_turn_json(roles[i], all[i])).collect();
                    let (st, jid) = if c.t1_running_live.is_some() { ("running", json!("job-9")) } else { ("idle", serde_json::Value::Null) };
                    (
                        200,
                        json!({"thread_id": "t1", "status": st, "job_id": jid, "transcript_total": 5, "from": from,
                               "next_from": if end < 5 { json!(end) } else { serde_json::Value::Null },
                               "next_measured_from": 0, "transcript": page, "measured": []}),
                    )
                }
                ("GET", "/v1/chat/threads/gone") => (404, json!({"reason": "That conversation is not on this hub any more.", "fix": "Start a new one."})),
                ("GET", p) if p.starts_with("/v1/chat/threads/made-1") => (
                    200,
                    json!({"status": "idle", "transcript_total": 2, "next_from": null,
                           "transcript": [chat_turn_json("customer", "hello there"), chat_turn_json("assistant", "Hi, I can help.")]}),
                ),
                ("DELETE", p) if p.starts_with("/v1/chat/threads/") => {
                    c.deleted.push(p.trim_start_matches("/v1/chat/threads/").to_string());
                    (200, json!({"deleted": true}))
                }
                ("POST", p) if p.ends_with("/stop") => {
                    c.stops += 1;
                    if c.stop_conflict {
                        (409, json!({"reason": "Nothing is running in that conversation.", "fix": ""}))
                    } else {
                        (202, json!({"stopping": true, "job_id": "job-9"}))
                    }
                }
                ("POST", p) if p.ends_with("/turns") => {
                    if refuse_turns || c.turn_refused {
                        (422, json!({"reason": "No AI is set up on this hub.", "fix": "Sign in to Claude on the Mac running the hub."}))
                    } else {
                        (202, json!({"job_id": "job-9", "state": "running"}))
                    }
                }
                ("POST", p) if p.ends_with("/attachments") => match c.begin_max {
                    Some(m) => (201, json!({"attachment_id": "att-1", "chunk_bytes": 262144, "max_bytes": m})),
                    None => (201, json!({"attachment_id": "att-1", "chunk_bytes": 262144})),
                },
                // A 5-byte picture served 3 bytes at a time.
                ("GET", "/v1/chat/threads/t1/attachments/img1") => {
                    use base64::Engine;
                    let all = [0x89u8, b'P', b'N', b'G', 1];
                    let off: usize = query["offset"].as_str().unwrap_or("0").parse().unwrap_or(0);
                    let end = (off + 3).min(all.len());
                    (200, json!({"attachment_id": "img1", "name": "q.png", "kind": "image", "size_bytes": 5, "offset": off, "length": end - off,
                                 "data_b64": base64::engine::general_purpose::STANDARD.encode(&all[off..end]), "done": end == all.len()}))
                }
                ("POST", p) if p.ends_with("/chunks") => {
                    let n = body["data_b64"].as_str().map(chat::decoded_len).unwrap_or(0);
                    c.chunks_seen.push((body["index"].as_u64().unwrap_or(99), n));
                    (200, json!({"received": n}))
                }
                ("POST", p) if p.ends_with("/complete") => (200, json!({"attachment_id": "att-1", "state": "complete"})),
                ("GET", "/v1/chat/jobs/job-9") => {
                    c.polls += 1;
                    if c.polls <= c.running_polls || c.t1_running_live.is_some() {
                        (200, json!({"job_id": "job-9", "state": "running", "steps": [], "live_text": c.t1_running_live}))
                    } else {
                        (200, json!({"job_id": "job-9", "state": "done", "result": {"kind": "answer", "text": "Hi, I can help."}}))
                    }
                }
                _ => (404, json!({"reason": "no such route", "fix": ""})),
            }
        })
    }

    async fn chat_world(name: &str, cfg: Arc<std::sync::Mutex<ChatFake>>, refuse_turns: bool, old_hub: bool) -> (World, AppState) {
        let relay = FakeRelay::start().await;
        let hub = FakeHub::start(&relay.url, HubBehaviour { answer_pairs: true, delay: Duration::ZERO, handler: chat_handler(cfg, refuse_turns, old_hub) }).await;
        relay.register_code(CODE, &hub.deeplink(&relay.url, &hub.secret));
        let root = scratch(name);
        let w = World { relay, hub, tokens: root.join("no-hub-here").join("tokens.json"), app_dir: root.join("app") };
        let state = paired_state(&w, "http://127.0.0.1:1").await.with_chat_dir(root.join("chat")).with_chat_poll(Duration::from_millis(5));
        (w, state)
    }

    /// THE ONLY ROUTES CHAT MAY CALL. Everything is under `/v1/chat/threads` or `/v1/chat/jobs`, and nothing that could reach
    /// a printer, a queue or a file, whatever the door.
    fn chat_traffic(w: &World) -> Vec<(String, String, serde_json::Value, serde_json::Value)> {
        let log = w.hub.log.lock().unwrap();
        let out: Vec<_> = log.ran.iter().map(|(_, m, p, q, b)| (m.clone(), p.clone(), q.clone(), b.clone())).collect();
        for (m, p, _, _) in &out {
            assert!(p.starts_with("/v1/chat/threads") || p.starts_with("/v1/chat/jobs/"), "chat sent {m} {p}");
            for never in ["/start", "/pause", "/resume", "/cancel", "/stop", "/v1/printers", "/v1/queue", "/v1/slicer", "/v1/ask", "/v1/files", "/gcode", "/command", "/v1/chat/memory"] {
                // Stopping the assistant's own turn is a chat route: `/v1/chat/threads/{id}/stop`.
                if never == "/stop" && p.starts_with("/v1/chat/threads/") && p.ends_with("/stop") {
                    continue;
                }
                assert!(!p.contains(never), "chat reached {p}");
            }
        }
        out
    }

    fn texts(s: &ChatScreen) -> Vec<String> {
        s.items.iter().map(|i| i.text.clone()).collect()
    }

    /// MUTATION: in `chat_send_with`, make a second send while `sending` return NotSent again, or make the follow-up wait.
    #[tokio::test]
    async fn a_follow_up_while_the_assistant_is_working_is_taken_into_the_same_job_and_the_first_wait_delivers_the_answer() {
        let (w, state) = chat_world("chat-follow-up", Default::default(), false, false).await;
        let _ = chat_select_in(&state, Some("t1".into())).await;
        // The first send is mid-wait on this conversation. (Its flag is set directly: the fake hub cannot serve two overlapping
        // waits reliably.)
        state.chat.lock().unwrap().waiting.insert("t1".to_string());
        let before = chat_traffic(&w).len();
        let second = chat_send_in(&state, "and also this".into(), None).await;
        assert_eq!(second.status, chat::SendStatus::Added, "{:?}", second.failure);
        let t = chat_traffic(&w);
        let new: Vec<_> = t[before..].iter().map(|r| format!("{} {}", r.0, r.1)).collect();
        assert_eq!(new, ["POST /v1/chat/threads/t1/turns"], "the follow-up only says the words: the first send's wait owns the job");
        assert!(state.chat.lock().unwrap().waiting.contains("t1"), "the follow-up must not end the first wait");
    }

    /// Each tab is its own session: a long turn in one tab must not make another tab's send a follow-up, nor freeze its refresh.
    /// MUTATION: make `waiting` one app-wide flag again (follow_up = any wait, `chat_refresh` returns while any wait runs).
    #[tokio::test]
    async fn a_long_turn_in_one_tab_does_not_stop_another_tab_refreshing_or_sending_its_own_turn() {
        let cfg = Arc::new(std::sync::Mutex::new(ChatFake::default()));
        let (_w, state) = chat_world("chat-two-tabs", cfg, false, false).await;
        // Tab A ("t1") is mid-wait on a long turn. (Its flag is set directly: the fake hub cannot serve two overlapping
        // waits reliably, and what is tested is what the OTHER tab does while that flag is up.)
        state.chat.lock().unwrap().waiting.insert("t1".to_string());
        // Tab B is read while A is waiting (it used to be skipped until A finished).
        let b = chat_select_in(&state, Some("made-1".into())).await;
        assert!(texts(&b).contains(&"hello there".to_string()), "tab B was not refreshed: {:?}", texts(&b));
        assert!(!b.running, "tab A's wait is not tab B's");
        // B's own send is a real send, waited on to its answer, not a follow-up into A's job.
        let sent = chat_send_in(&state, "hi from B".into(), None).await;
        assert_eq!(sent.status, chat::SendStatus::Answered, "{:?}", sent.failure);
        assert!(state.chat.lock().unwrap().waiting.contains("t1"), "B's send must not clear A's wait");
        assert!(!state.chat.lock().unwrap().waiting.contains("made-1"));
        // Back in A, a message IS a follow-up.
        let _ = chat_select_in(&state, Some("t1".into())).await;
        let again = chat_send_in(&state, "and also".into(), None).await;
        assert_eq!(again.status, chat::SendStatus::Added);
        assert!(again.screen.running, "A shows Stop while its wait is up");
    }

    /// MUTATION: drop the `live` push in `chat_screen`, or `job_live_text` in the re-attach in `chat_refresh_now`.
    #[tokio::test]
    async fn a_running_conversation_shows_stop_and_the_reply_written_so_far_and_stop_calls_the_hub() {
        let cfg = Arc::new(std::sync::Mutex::new(ChatFake { t1_running_live: Some("Checking the bed now".into()), ..Default::default() }));
        let (_w, state) = chat_world("chat-running", cfg.clone(), false, false).await;
        let s = chat_select_in(&state, Some("t1".into())).await;
        assert!(s.running);
        assert_eq!(s.items.last().map(|i| i.text.as_str()), Some("Checking the bed now"));
        let s = chat_stop_in(&state).await;
        assert_eq!(cfg.lock().unwrap().stops, 1);
        assert_eq!(s.status_line.as_deref(), Some(chat::STOPPING));
        cfg.lock().unwrap().stop_conflict = true;
        let s = chat_stop_in(&state).await;
        assert_eq!(cfg.lock().unwrap().stops, 2);
        assert_eq!(s.status_line, None, "a 409 only re-reads the conversation");
    }

    /// MUTATION: make `chat_image_in` stop after the first piece, or drop `offset` from `ImageWalk::query`.
    #[tokio::test]
    async fn a_chat_picture_is_fetched_in_pieces_over_chat_routes_only_and_a_refusal_is_an_error() {
        let (w, state) = chat_world("chat-image", Default::default(), false, false).await;
        let url = chat_image_in(&state, "t1", "img1").await.unwrap();
        use base64::Engine;
        assert_eq!(url, format!("data:image/png;base64,{}", base64::engine::general_purpose::STANDARD.encode([0x89u8, b'P', b'N', b'G', 1])));
        let t = chat_traffic(&w);
        let asked: Vec<_> = t.iter().map(|r| (r.1.as_str(), r.2["offset"].as_str().unwrap().to_string(), r.2["length"].as_str().unwrap().to_string())).collect();
        assert_eq!(asked, [("/v1/chat/threads/t1/attachments/img1", "0".into(), "393216".into()), ("/v1/chat/threads/t1/attachments/img1", "3".into(), "393216".into())]);
        assert!(chat_image_in(&state, "t1", "nope").await.is_err(), "a 404 is an error, which the screen shows as 'picture unavailable'");
    }

    /// MUTATION: make the path branch in `chat_send_inner` fall through to the base64 branch, or read the whole file
    /// instead of `UploadFrom::piece` offsets -> red.
    #[tokio::test]
    async fn a_file_picked_on_this_computer_goes_up_from_disk_in_the_same_pieces_with_no_8_mb_limit() {
        let cfg: Arc<std::sync::Mutex<ChatFake>> = Default::default();
        let (w, state) = chat_world("chat-path", cfg.clone(), false, false).await;
        let dir = scratch("chat-path-file");
        std::fs::create_dir_all(&dir).unwrap();
        let f = dir.join("plans.pdf");
        let mut body = vec![7u8; 9 * 1024 * 1024];
        body[9 * 1024 * 1024 - 1] = 9;
        std::fs::write(&f, &body).unwrap();
        let out = chat_send_in(&state, "see this".into(), Some(ChatAttachmentIn { name: "plans.pdf".into(), path: Some(f.to_string_lossy().into()), ..Default::default() })).await;
        assert_eq!(out.status, chat::SendStatus::Answered, "{:?}", out.failure);
        let seen = cfg.lock().unwrap().chunks_seen.clone();
        assert_eq!(seen.len(), 36, "9 MB in 256 KB pieces");
        assert_eq!(seen.iter().map(|c| c.1 as u64).sum::<u64>(), 9 * 1024 * 1024);
        assert!(seen.iter().enumerate().all(|(i, c)| c.0 == i as u64));
        let begin = chat_traffic(&w).into_iter().find(|r| r.1.ends_with("/attachments")).unwrap();
        assert_eq!(begin.3["size_bytes"], 9 * 1024 * 1024);
        assert_eq!(begin.3["name"], "plans.pdf");
        // a file that has gone since it was staged is not sent, and the words stay
        let gone = chat_send_in(&state, "and this".into(), Some(ChatAttachmentIn { name: "x.pdf".into(), path: Some(dir.join("x.pdf").to_string_lossy().into()), ..Default::default() })).await;
        assert!(gone.keep_text && gone.failure.unwrap().contains("x.pdf could not be read"));
    }

    /// MUTATION: skip the cache check in `chat_file_local_in` (fetches again), or rename before the last piece -> red.
    #[tokio::test]
    async fn a_shown_file_is_fetched_once_through_the_conversations_route_into_the_cache_and_a_404_is_words() {
        let (w, state) = chat_world("chat-file-local", Default::default(), false, false).await;
        let cache = scratch("chat-file-cache");
        let p = chat_file_local_in(&state, &cache, "t1", "img1", "../q.png").await.unwrap();
        assert_eq!(p, cache.join("chat-files/t1/img1/q.png"));
        assert_eq!(std::fs::read(&p).unwrap(), [0x89u8, b'P', b'N', b'G', 1]);
        let asked = chat_traffic(&w).iter().filter(|r| r.1 == "/v1/chat/threads/t1/attachments/img1").count();
        assert_eq!(asked, 2, "two pieces");
        chat_file_local_in(&state, &cache, "t1", "img1", "q.png").await.unwrap();
        assert_eq!(chat_traffic(&w).iter().filter(|r| r.1 == "/v1/chat/threads/t1/attachments/img1").count(), 2, "kept, not fetched again");
        let no = chat_file_local_in(&state, &cache, "t1", "nope", "r.pdf").await.unwrap_err();
        assert_eq!(no, "That file is not available from the hub.");
        assert!(!cache.join("chat-files/t1/nope/r.pdf").exists() && std::fs::read_dir(cache.join("chat-files/t1/nope")).map(|d| d.count()).unwrap_or(0) == 0);
    }

    /// MUTATION: delete the `over_hub_limit` check in `chat_begin_turn`.
    #[tokio::test]
    async fn a_file_over_the_hubs_own_max_bytes_is_not_sent_past_begin_and_says_why() {
        use base64::Engine;
        let cfg: Arc<std::sync::Mutex<ChatFake>> = Default::default();
        cfg.lock().unwrap().begin_max = Some(1000);
        let (w, state) = chat_world("chat-hubmax", cfg.clone(), false, false).await;
        let data = base64::engine::general_purpose::STANDARD.encode(vec![1u8; 5000]);
        let out = chat_send_in(&state, "see".into(), Some(ChatAttachmentIn { name: "clip.mp4".into(), data_b64: data, path: None })).await;
        assert!(out.keep_text && out.status == chat::SendStatus::NotSent);
        assert!(out.failure.unwrap().contains("The most the hub will take"));
        assert!(cfg.lock().unwrap().chunks_seen.is_empty(), "no piece was uploaded");
        assert!(!w.hub.log.lock().unwrap().ran.iter().any(|r| r.2.ends_with("/turns")));
        // a video is judged by the video limit on this side, not the 8 MB one
        assert_eq!(chat_check_attachment(50 * 1024 * 1024, Some("clip.MOV".into())), None);
        assert!(chat_check_attachment(50 * 1024 * 1024, Some("clip.gcode".into())).is_some());
    }

    /// MUTATION: leave `chat_load_conversations`' Err arm empty -> Chat opens on an empty screen that says nothing.
    #[tokio::test]
    async fn conversations_that_cannot_be_read_say_why_until_they_can() {
        let cfg: Arc<std::sync::Mutex<ChatFake>> = Default::default();
        cfg.lock().unwrap().list_fails = true;
        let (_w, state) = chat_world("chat-list-fails", cfg.clone(), false, false).await;
        let s = chat_open_in(&state).await;
        let line = s.status_line.clone().unwrap_or_default();
        assert!(line.starts_with(chat::CANT_LIST), "{line}");
        cfg.lock().unwrap().list_fails = false;
        let s = chat_open_in(&state).await;
        assert_eq!(s.status_line, None, "a read that works clears it");
        assert!(s.tabs.iter().any(|t| t.thread_id == "t1"));
    }

    /// MUTATION: make `Walk::feed` stop after the first page (or `chat_thread_page` drop `paged=1`).
    #[tokio::test]
    async fn chat_opens_newest_first_and_reads_the_open_conversation_page_by_page() {
        let (w, state) = chat_world("chat-open", Default::default(), false, false).await;
        state.chat_remember(Some("t1"));
        let s = chat_open_in(&state).await;
        assert_eq!(s.tabs.iter().map(|t| t.thread_id.as_str()).collect::<Vec<_>>(), ["t1", "t0"]);
        assert_eq!(s.tabs[0].label, "Why is my bed cold?");
        assert_eq!(texts(&s), ["q1", "a1", "q2", "a2", "q3"], "three pages joined in order");
        let t = chat_traffic(&w);
        assert_eq!((t[0].0.as_str(), t[0].1.as_str()), ("GET", "/v1/chat/threads"));
        let pages: Vec<_> = t[1..].iter().map(|r| (r.1.as_str(), r.2["paged"].as_str().unwrap(), r.2["from"].as_str().unwrap())).collect();
        assert_eq!(pages, [("/v1/chat/threads/t1", "1", "0"), ("/v1/chat/threads/t1", "1", "2"), ("/v1/chat/threads/t1", "1", "4")]);
    }

    #[tokio::test]
    async fn a_hub_without_chat_is_said_plainly_and_a_gone_conversation_is_dropped_with_a_sentence() {
        let (_w, state) = chat_world("chat-old", Default::default(), false, true).await;
        let s = chat_open_in(&state).await;
        assert_eq!(s.unavailable.as_deref(), Some(chat::OLD_HUB));

        let (_w, state) = chat_world("chat-gone", Default::default(), false, false).await;
        state.chat_remember(Some("gone"));
        let s = chat_open_in(&state).await;
        assert_eq!(s.selected, None);
        assert_eq!(s.note.as_deref(), Some(chat::GONE_NOTE));
    }

    /// MUTATION: delete `state.chat_remember(Some(&id))` from `chat_make_thread`.
    #[tokio::test]
    async fn a_send_makes_the_conversation_saves_its_id_and_shows_the_answer() {
        let (w, state) = chat_world("chat-send", Default::default(), false, false).await;
        let out = chat_send_in(&state, "  hello there  ".into(), None).await;
                assert_eq!(out.status, chat::SendStatus::Answered);
        assert!(!out.keep_text && out.failure.is_none());
        assert_eq!(out.screen.selected.as_deref(), Some("made-1"));
        assert_eq!(texts(&out.screen), ["hello there", "Hi, I can help."]);
        assert_eq!(std::fs::read_to_string(state.chat_path(CHAT_THREAD_FILE).unwrap()).unwrap(), "made-1", "saved on disk for the next launch");
        assert_eq!(out.screen.draft, "", "the draft is cleared once the hub has the turn");
        let t = chat_traffic(&w);
        let route: Vec<_> = t.iter().map(|r| (r.0.as_str(), r.1.as_str())).take(3).collect();
        assert_eq!(route, [("POST", "/v1/chat/threads"), ("POST", "/v1/chat/threads/made-1/turns"), ("GET", "/v1/chat/jobs/job-9")]);
        assert_eq!(t[1].3, chat::turn_body("hello there", None));
    }

    /// "ASK ABOUT ...", END TO END. A printer subject leads the message and its chip goes once the hub has the turn; a file
    /// subject goes as the hub's own path with NOTHING uploaded; a file asked about plus a file picked is refused, keeping both.
    #[tokio::test]
    async fn ask_about_a_printer_leads_the_message_and_ask_about_a_file_sends_its_hub_path_without_uploading() {
        let (w, state) = chat_world("chat-ask", Default::default(), false, false).await;
        let screen = chat_ask_about_in(&state, chat::AskSubject::Printer { name: "SV08 Max".into() }).await.unwrap();
        assert_eq!(screen.selected, None, "a NEW conversation");
        assert_eq!(screen.subject.as_ref().map(|c| c.line.as_str()), Some("About SV08 Max"));
        let out = chat_send_in(&state, "why is it slow?".into(), None).await;
        assert_eq!(out.status, chat::SendStatus::Answered);
        assert_eq!(out.screen.subject, None, "the chip has gone with the message");
        let turns: Vec<_> = chat_traffic(&w).into_iter().filter(|r| r.1.ends_with("/turns")).collect();
        assert_eq!(turns[0].3, chat::turn_body("Asking about SV08 Max: why is it slow?", None));

        chat_ask_about_in(&state, chat::AskSubject::File { path: "/PP/Boat.3mf".into(), name: "Boat.3mf".into() }).await.unwrap();
        let refused = chat_send_in(&state, "will it fit?".into(), Some(ChatAttachmentIn { name: "x.jpg".into(), data_b64: "AAAA".into(), path: None })).await;
        assert_eq!(refused.status, chat::SendStatus::NotSent);
        assert_eq!(refused.screen.subject.as_ref().map(|c| c.line.as_str()), Some("Boat.3mf"), "kept for the retry");
        let out = chat_send_in(&state, "will it fit?".into(), None).await;
        assert_eq!(out.status, chat::SendStatus::Answered);
        let t = chat_traffic(&w);
        let turns: Vec<_> = t.iter().filter(|r| r.1.ends_with("/turns")).collect();
        assert_eq!(turns.len(), 2, "the refused one never reached the hub");
        assert_eq!(turns[1].3, chat::turn_body_for_file("will it fit?", "/PP/Boat.3mf"));
        assert!(!t.iter().any(|r| r.1.contains("/attachments")), "nothing uploaded for a file the hub already has");

        assert!(chat_ask_about_in(&state, chat::AskSubject::Printer { name: " ".into() }).await.is_err());
    }

    #[tokio::test]
    async fn a_running_job_is_polled_until_it_is_done() {
        let cfg = Arc::new(std::sync::Mutex::new(ChatFake { running_polls: 3, ..Default::default() }));
        let (w, state) = chat_world("chat-poll", cfg, false, false).await;
        let out = chat_send_in(&state, "hello there".into(), None).await;
        assert_eq!(out.status, chat::SendStatus::Answered);
        let polls = chat_traffic(&w).iter().filter(|r| r.1 == "/v1/chat/jobs/job-9").count();
        assert_eq!(polls, 4);
    }

    /// NEVER LOSE THE TYPED MESSAGE. MUTATION: set `keep_text: false` in `chat_not_sent`, or clear the draft before the hub answers.
    #[tokio::test]
    async fn a_refused_send_keeps_the_words_says_why_and_the_retry_uses_the_same_conversation() {
        let cfg = Arc::new(std::sync::Mutex::new(ChatFake { turn_refused: true, ..Default::default() }));
        let (w, state) = chat_world("chat-refused", cfg.clone(), false, false).await;
        let out = chat_send_in(&state, "my message".into(), None).await;
        assert_eq!(out.status, chat::SendStatus::NotSent);
        assert!(out.keep_text);
        assert_eq!(
            out.failure.as_deref(),
            Some("Not sent. No AI is set up on this hub. Sign in to Claude on the Mac running the hub. Your message is still here.")
        );
        assert_eq!(out.screen.draft, "my message", "the words are on disk too");
        assert_eq!(out.screen.selected.as_deref(), Some("made-1"), "the conversation the hub made is kept");
        assert!(out.screen.items.is_empty(), "a message the hub did not take is not shown as sent");

        cfg.lock().unwrap().turn_refused = false;
        let out = chat_send_in(&state, "my message".into(), None).await;
        assert_eq!(out.status, chat::SendStatus::Answered);
        let t = chat_traffic(&w);
        assert_eq!(t.iter().filter(|r| r.0 == "POST" && r.1 == "/v1/chat/threads").count(), 1, "no second empty conversation");
        assert_eq!(t.iter().filter(|r| r.1 == "/v1/chat/threads/made-1/turns").count(), 2);
    }

    /// NEVER LOSE WHAT WAS TYPED WHILE A TURN RAN (review of the first cut: success cleared the field and the draft, wiping
    /// the next message the user had started). MUTATION: write "" to the draft on success, or clear `typed` there.
    #[tokio::test]
    async fn words_typed_while_the_answer_comes_survive_the_send_finishing() {
        let cfg = Arc::new(std::sync::Mutex::new(ChatFake { running_polls: 3, ..Default::default() }));
        let (_w, state) = chat_world("chat-typing", cfg.clone(), false, false).await;
        let typing = async {
            for _ in 0..400 {
                if state.chat.lock().unwrap().held.is_some() {
                    state.chat_save_draft("and another thing");
                    return true;
                }
                tokio::time::sleep(std::time::Duration::from_millis(1)).await;
            }
            false
        };
        let (out, typed) = tokio::join!(chat_send_in(&state, "first message".into(), None), typing);
        assert!(typed, "the test typed while the message was in flight");
        assert_eq!(out.status, chat::SendStatus::Answered);
        assert_eq!(out.screen.draft, "and another thing", "the next message is still there after the first was answered");
    }

    #[tokio::test]
    async fn an_empty_message_never_reaches_the_hub_and_is_not_lost() {
        let (w, state) = chat_world("chat-empty", Default::default(), false, false).await;
        let out = chat_send_in(&state, "   ".into(), None).await;
        assert!(out.keep_text && out.status == chat::SendStatus::NotSent);
        assert!(w.hub.log.lock().unwrap().ran.is_empty());
        // MUTATION: drop the redraw in `chat_send_many` -> a message that did not go shows as working, with a Stop button.
        assert!(!out.screen.running, "a message that was not sent is not shown as being worked on");
    }

    /// MUTATION: delete the `check_declared` calls from `chat_send_inner`.
    #[tokio::test]
    async fn a_file_over_the_limit_is_refused_before_a_single_request_is_made() {
        use base64::Engine;
        let (w, state) = chat_world("chat-big", Default::default(), false, false).await;
        let big = base64::engine::general_purpose::STANDARD.encode(vec![1u8; chat::MAX_BYTES + 1]);
        let out = chat_send_in(&state, "look".into(), Some(ChatAttachmentIn { name: "big.3mf".into(), data_b64: big, path: None })).await;
        assert_eq!(out.status, chat::SendStatus::NotSent);
        assert!(out.keep_text);
        assert!(out.failure.unwrap().contains("The most the assistant can take from this computer is 8 MB"));
        assert!(w.hub.log.lock().unwrap().ran.is_empty(), "nothing was sent, not even a new conversation");
        assert_eq!(chat_check_attachment(chat::MAX_BYTES + 1, None).as_deref(), Some(chat::too_big_words(chat::MAX_BYTES + 1).as_str()));
        assert_eq!(chat_check_attachment(10, None), None);
    }

    #[tokio::test]
    async fn a_file_goes_up_in_pieces_the_way_the_phone_sends_it_then_the_turn_names_it() {
        use base64::Engine;
        let cfg: Arc<std::sync::Mutex<ChatFake>> = Default::default();
        let (w, state) = chat_world("chat-attach", cfg.clone(), false, false).await;
        let data = base64::engine::general_purpose::STANDARD.encode(vec![7u8; 600_000]);
        let out = chat_send_in(&state, "see this".into(), Some(ChatAttachmentIn { name: "benchy.gcode".into(), data_b64: data, path: None })).await;
        assert_eq!(out.status, chat::SendStatus::Answered);
        // (The screen is read back from the hub once the answer is in, and this fake hub's transcript does not carry the attachment.)
        assert_eq!(cfg.lock().unwrap().chunks_seen, [(0, 262_144), (1, 262_144), (2, 75_712)]);
        let t = chat_traffic(&w);
        let paths: Vec<_> = t.iter().map(|r| r.1.as_str()).collect();
        assert_eq!(
            paths[..6],
            [
                "/v1/chat/threads",
                "/v1/chat/threads/made-1/attachments",
                "/v1/chat/threads/made-1/attachments/att-1/chunks",
                "/v1/chat/threads/made-1/attachments/att-1/chunks",
                "/v1/chat/threads/made-1/attachments/att-1/chunks",
                "/v1/chat/threads/made-1/attachments/att-1/complete"
            ]
        );
        assert_eq!(t[1].3, chat::begin_body("benchy.gcode", 600_000));
        assert_eq!(t[6].3, chat::turn_body("see this", Some("att-1")));
    }

    #[tokio::test]
    async fn deleting_a_conversation_asks_the_hub_and_drops_it_from_the_list() {
        let cfg: Arc<std::sync::Mutex<ChatFake>> = Default::default();
        let (w, state) = chat_world("chat-delete", cfg.clone(), false, false).await;
        state.chat_remember(Some("t1"));
        let s = chat_delete_in(&state, "t1").await;
        assert_eq!(cfg.lock().unwrap().deleted, ["t1"]);
        assert_eq!(s.selected, None, "the deleted conversation is no longer open");
        assert!(w.hub.log.lock().unwrap().ran.iter().any(|r| r.1 == "DELETE" && r.2 == "/v1/chat/threads/t1"));
        chat_traffic(&w);
    }

    /// MUTATION: make `chat::proposal_answer` or `chat_proposal_in` take a hub and call a start route.
    #[tokio::test]
    async fn answering_a_proposal_never_makes_a_request_of_any_kind() {
        let (w, state) = chat_world("chat-proposal", Default::default(), false, false).await;
        {
            let turn = |v: serde_json::Value| chat::turn_from(&v);
            let mut c = state.chat.lock().unwrap();
            c.remote.insert(
                "t1".into(),
                (
                    vec![
                        turn(serde_json::json!({"role": "customer", "text": "print it"})),
                        turn(serde_json::json!({"role": "assistant", "text": "ok", "payload": {"proposals": [
                            {"kind": "start", "printer_id": "snapmaker-u1", "action": "start", "title": "Start benchy"},
                            {"kind": "prepare", "printer_id": "snapmaker-u1", "action": "prepare", "title": "Prepare benchy"}]}})),
                    ],
                    "idle".into(),
                ),
            );
        }
        state.chat_remember(Some("t1"));
        let ran_before = w.hub.log.lock().unwrap().ran.len();
        let start = chat_proposal_in(&state, "t1|p1.0", true);
        assert_eq!((start.go_to, start.status), (Some("start"), "offered"), "a start only opens the start screen");
        assert!(start.words.contains("Nothing has been sent"));
        let prep = chat_proposal_in(&state, "t1|p1.1", true);
        assert_eq!(prep.go_to, Some("models"));
        assert_eq!(chat_proposal_in(&state, "t1|p1.1", false).status, "offered", "answered once, history after");
        assert_eq!(w.hub.log.lock().unwrap().ran.len(), ran_before, "no request reached the hub");
    }

    #[test]
    fn the_app_has_a_chat_screen_and_every_chat_command_is_registered() {
        let app = include_str!("../../src/App.tsx");
        assert!(app.contains("<Chat") && app.contains("'chat'"));
        let src = include_str!("lib.rs");
        for cmd in ["chat_open", "chat_reload", "chat_select", "chat_delete", "chat_draft_save", "chat_check_attachment", "chat_send", "chat_stop", "chat_proposal", "chat_takes_drops", "chat_pick_files", "chat_file_open", "chat_file_reveal", "chat_file_save", "chat_file_share"] {
            assert!(src.contains(&format!("            {cmd},")) || src.contains(&format!("            {cmd}\n")), "{cmd} is not registered");
        }
        let tsx = include_str!("../../src/Chat.tsx");
        let api = include_str!("../../src/api.ts");
        for (call, cmd) in [("chatSend", "chat_send"), ("chatPickFiles", "chat_pick_files"), ("chatTakesDrops", "chat_takes_drops"), ("chatProposal", "chat_proposal"), ("chatDelete", "chat_delete")] {
            assert!(tsx.contains(&format!(".{call}(")), "Chat.tsx never calls {call}");
            assert!(api.contains(&format!("'{cmd}'")), "api.ts has no {cmd}");
        }
        // Files the assistant showed: opened, saved, shared and shown in Finder from the tiles.
        let tiles = include_str!("../../src/ChatFiles.tsx");
        for (call, cmd) in [("chatFileOpen", "chat_file_open"), ("chatFileSave", "chat_file_save"), ("chatFileShare", "chat_file_share"), ("chatFileReveal", "chat_file_reveal")] {
            assert!(tiles.contains(&format!(".{call}(")), "ChatFiles.tsx never calls {call}");
            assert!(api.contains(&format!("'{cmd}'")), "api.ts has no {cmd}");
        }
    }

    // ------------------------------------------------------------------ starting a file on a printer (start.rs)

    #[derive(Default)]
    struct StartFake {
        /// The printer's state as the hub reports it right now.
        state: String,
        /// `files/tools` answer; None = an older hub with no such route (404).
        tools: Option<serde_json::Value>,
        /// What `POST .../commands` answers, in order; the last one repeats.
        answers: Vec<(u16, serde_json::Value)>,
        posts: usize,
    }

    fn start_handler(cfg: Arc<std::sync::Mutex<StartFake>>) -> relay::fake::Handler {
        use serde_json::json;
        Arc::new(move |method, path, _query, _body| {
            let mut c = cfg.lock().unwrap();
            match (method, path) {
                ("GET", "/v1/printers/u1") => (
                    200,
                    json!({"id": "u1", "name": "Snapmaker U1", "online": true, "state": c.state, "capabilities": ["start", "pause"]}),
                ),
                ("GET", "/v1/printers/u1/files") => (
                    200,
                    json!([{"path": "paddle.gcode", "name": "paddle.gcode", "size": 1000, "modified": 5.0}]),
                ),
                ("GET", "/v1/printers/u1/files/tools") => match &c.tools {
                    Some(t) => (200, t.clone()),
                    None => (404, json!({})),
                },
                ("GET", "/v1/printers/u1/files/thumbnail") => (200, json!({"content_type": "image/png", "data_b64": "iVBORw0K"})),
                ("POST", "/v1/printers/u1/commands") => {
                    c.posts += 1;
                    let i = (c.posts - 1).min(c.answers.len().saturating_sub(1));
                    c.answers.get(i).cloned().unwrap_or((200, json!({"ok": true})))
                }
                _ => (404, json!({"reason": "no such route", "fix": ""})),
            }
        })
    }

    async fn start_world(name: &str, cfg: Arc<std::sync::Mutex<StartFake>>) -> (World, AppState) {
        let w = world_with(name, start_handler(cfg)).await;
        let root = scratch(&format!("{name}-chat"));
        let state = paired_state(&w, "http://127.0.0.1:1").await.with_chat_dir(root);
        (w, state)
    }

    /// THE ONLY ROUTES THE START FLOW MAY CALL: the printer, its file list, the pre-start read, the file's picture (all
    /// GETs), and the hub's state-bound command route. Anything else panics.
    fn start_traffic(w: &World) -> Vec<(String, String, serde_json::Value, serde_json::Value)> {
        let log = w.hub.log.lock().unwrap();
        let out: Vec<_> = log.ran.iter().map(|(_, m, p, q, b)| (m.clone(), p.clone(), q.clone(), b.clone())).collect();
        for (m, p, _, _) in &out {
            let ok = match m.as_str() {
                "GET" => ["/v1/printers/u1", "/v1/printers/u1/files", "/v1/printers/u1/files/tools", "/v1/printers/u1/files/thumbnail"].contains(&p.as_str()),
                "POST" => p == "/v1/printers/u1/commands",
                _ => false,
            };
            assert!(ok, "the start flow sent {m} {p}");
        }
        out
    }

    fn start_flow_posts(t: &[(String, String, serde_json::Value, serde_json::Value)]) -> Vec<serde_json::Value> {
        t.iter().filter(|r| r.0 == "POST").map(|r| r.3.clone()).collect()
    }

    fn paddle_tools() -> serde_json::Value {
        serde_json::json!({"file": "paddle.gcode", "needs_mapping": true,
            "heads": [{"head": 0}, {"head": 1}, {"head": 2}, {"head": 3}],
            "tools": [{"tool": 1, "suggested_head": 1, "suggestion_note": "You chose this in Make."},
                      {"tool": 4, "suggested_head": 3}, {"tool": 8, "suggested_head": 0}]})
    }

    /// MUTATION: send `tools` as the chosen heads, or build `mapping` by tool number instead of by row.
    #[tokio::test]
    async fn from_the_file_list_opening_reads_only_and_one_press_sends_the_phones_mapped_body() {
        let cfg = Arc::new(std::sync::Mutex::new(StartFake { state: "idle".into(), tools: Some(paddle_tools()), ..Default::default() }));
        let (w, state) = start_world("start-mapped", cfg.clone()).await;
        let files = printer_files_in(&state, "u1").await.unwrap();
        assert!(files.can_start);
        let v = start_open_in(&state, start::StartFrom::File { printer_id: "u1".into(), path: "paddle.gcode".into() }).await.unwrap();
        assert_eq!((v.printer_name.as_str(), v.file_name.as_str(), v.state_word.as_str()), ("Snapmaker U1", "paddle.gcode", "idle"));
        assert!(v.colour_screen);
        let pic = printer_file_picture_in(&state, "u1", "paddle.gcode").await.unwrap();
        assert!(pic.data_url.as_deref().unwrap().starts_with("data:image/png;base64,"), "the file's picture is a read");
        assert_eq!(v.rows.iter().map(|r| r.suggested_head).collect::<Vec<_>>(), [Some(1), Some(3), Some(0)], "pre-filled with the hub's heads");
        assert_eq!(v.rows[0].suggestion_note.as_deref(), Some("You chose this in Make."));
        assert!(start_flow_posts(&start_traffic(&w)).is_empty(), "nothing is sent before the press");

        let out = start_confirm_in(&state, v.session, &[Some(1), Some(3), Some(0)]).await;
        assert_eq!((out.kind, out.words.as_str()), ("started", start::STARTED));
        let sent = start_flow_posts(&start_traffic(&w));
        assert_eq!(sent, [serde_json::json!({"action": "start", "args": {"file": "paddle.gcode", "mapping": [1, 3, 0], "tools": [1, 4, 8]}, "expect_state": "idle"})]);
        // One press, one send.
        let again = start_confirm_in(&state, v.session, &[Some(1), Some(3), Some(0)]).await;
        assert_eq!((again.kind, again.words.as_str()), ("notSent", start::ALREADY_DONE));
        assert_eq!(start_flow_posts(&start_traffic(&w)).len(), 1);
    }

    #[tokio::test]
    async fn a_single_colour_file_sends_only_the_file_and_an_older_hub_starts_as_before() {
        for tools in [Some(serde_json::json!({"file": "a.gcode", "needs_mapping": false})), None] {
            let cfg = Arc::new(std::sync::Mutex::new(StartFake { state: "idle".into(), tools, ..Default::default() }));
            let (w, state) = start_world("start-single", cfg).await;
            let v = start_open_in(&state, start::StartFrom::File { printer_id: "u1".into(), path: "a.gcode".into() }).await.unwrap();
            assert!(!v.colour_screen && v.rows.is_empty());
            start_confirm_in(&state, v.session, &[]).await;
            assert_eq!(start_flow_posts(&start_traffic(&w)), [serde_json::json!({"action": "start", "args": {"file": "a.gcode"}, "expect_state": "idle"})]);
        }
    }

    /// The press with a gap sends nothing; so does closing the screen.
    #[tokio::test]
    async fn a_gap_in_the_colours_or_closing_the_screen_sends_nothing() {
        let cfg = Arc::new(std::sync::Mutex::new(StartFake { state: "idle".into(), tools: Some(paddle_tools()), ..Default::default() }));
        let (w, state) = start_world("start-gap", cfg).await;
        let v = start_open_in(&state, start::StartFrom::File { printer_id: "u1".into(), path: "paddle.gcode".into() }).await.unwrap();
        let out = start_confirm_in(&state, v.session, &[Some(1), None, Some(0)]).await;
        assert_eq!((out.kind, out.words.as_str()), ("notSent", start::PICK_EVERY_HEAD));
        state.starts.lock().unwrap().1.remove(&v.session);
        assert_eq!(start_confirm_in(&state, v.session, &[Some(1), Some(3), Some(0)]).await.words, start::GONE);
        assert!(start_flow_posts(&start_traffic(&w)).is_empty());
    }

    // ------------------------------------------------- a file's detail, and the folder's rename and trash (filedetail.rs, folderedit.rs)

    #[derive(Default)]
    struct FileFake {
        state: String,
        /// What `POST /v1/folder/rename` and `/delete` answer; None = the default success.
        rename: Option<(u16, serde_json::Value)>,
        trash: Option<(u16, serde_json::Value)>,
        /// `GET .../prints` answers 500 (the history cannot be loaded).
        prints_fail: bool,
    }

    fn file_handler(cfg: Arc<std::sync::Mutex<FileFake>>) -> relay::fake::Handler {
        use serde_json::json;
        Arc::new(move |method, path, _query, _body| {
            let c = cfg.lock().unwrap();
            match (method, path) {
                ("GET", "/v1/printers/u1") => (
                    200,
                    json!({"id": "u1", "name": "Snapmaker U1", "online": true, "state": c.state, "capabilities": ["start", "delete_files"]}),
                ),
                ("GET", "/v1/printers/u1/files") => (200, json!([{"path": "paddle.gcode", "name": "paddle.gcode", "size": 4_200_000, "modified": 1_760_000_000.0}])),
                ("GET", "/v1/printers/u1/files/metadata") => (
                    200,
                    json!({"estimated_time_s": 4500, "filament_total_mm": 12500.0, "filament_weight_g": 37.46, "layer_height": 0.2, "object_height": 41.25, "slicer": "OrcaSlicer"}),
                ),
                ("GET", "/v1/printers/u1/prints") if c.prints_fail => (500, json!({"reason": "The recorder is busy.", "fix": "Try again."})),
                ("GET", "/v1/printers/u1/prints") => (
                    200,
                    json!([
                        {"print_id": "p1", "file": "paddle.gcode", "started_at": "2025-07-27T10:00:00Z", "ended_at": "2025-07-27T11:00:00Z", "duration_s": 3600, "state": "complete", "frames": 5, "flags": [], "segments": []},
                        {"print_id": "p2", "file": "shield.gcode", "started_at": "2025-07-28T10:00:00Z", "ended_at": "2025-07-28T11:00:00Z", "duration_s": 3600, "state": "complete", "frames": 5, "flags": [], "segments": []}
                    ]),
                ),
                ("GET", "/v1/printers/u1/jobs") => (
                    200,
                    json!([{"job_id": "1", "file": "paddle.gcode", "status": "completed", "started_at": "2025-07-27T10:00:00Z", "ended_at": "2025-07-27T11:00:00Z", "duration_s": 3600}]),
                ),
                ("POST", "/v1/folder/rename") => c.rename.clone().unwrap_or((
                    200,
                    json!({"path": "/p/Robin big.3mf", "name": "Robin big.3mf", "renamed": true, "notes": []}),
                )),
                ("POST", "/v1/folder/delete") => c.trash.clone().unwrap_or((
                    200,
                    json!({"deleted": true, "name": "Robin.3mf", "path": "/p/Robin.3mf", "trashed": true, "where": "/t/Robin.3mf",
                           "note": "Robin.3mf is in your Mac's Trash. Empty the Trash to remove it for good, or drag it back if you did not mean to.", "notes": []}),
                )),
                _ => (404, json!({"reason": "no such route", "fix": ""})),
            }
        })
    }

    async fn file_world(name: &str, cfg: Arc<std::sync::Mutex<FileFake>>) -> (World, AppState) {
        let w = world_with(name, file_handler(cfg)).await;
        let root = scratch(&format!("{name}-chat"));
        let state = paired_state(&w, "http://127.0.0.1:1").await.with_chat_dir(root);
        (w, state)
    }

    fn file_traffic(w: &World) -> Vec<(String, String, serde_json::Value, serde_json::Value)> {
        w.hub.log.lock().unwrap().ran.iter().map(|(_, m, p, q, b)| (m.clone(), p.clone(), q.clone(), b.clone())).collect()
    }

    /// OPENING THE SHEET SENDS NOTHING BUT READS. Every request the three reads made is asserted, so a write added to any of
    /// them fails here, and the metadata read names the one file asked about.
    ///
    /// MUTATION: make `printer_file_detail_in` send a command, or ask the metadata of another path -> fails.
    #[tokio::test]
    async fn opening_a_files_sheet_history_and_recent_prints_makes_only_reads_and_says_what_the_hub_recorded() {
        let cfg = Arc::new(std::sync::Mutex::new(FileFake { state: "idle".into(), ..Default::default() }));
        let (w, state) = file_world("file-detail-reads", cfg).await;
        let d = printer_file_detail_in(&state, "u1", "paddle.gcode").await.unwrap();
        assert_eq!((d.name.as_str(), d.printer_name.as_str(), d.can_start, d.can_delete), ("paddle.gcode", "Snapmaker U1", true, true));
        assert_eq!(d.facts.iter().map(|f| f.label.as_str()).collect::<Vec<_>>(), ["Size", "Modified", "Est. time", "Filament", "Layer height", "Object height", "Slicer"]);
        let h = printer_file_history_in(&state, "u1", "paddle.gcode").await.unwrap();
        assert_eq!(h.runs.iter().map(|r| r.row.print_id.as_str()).collect::<Vec<_>>(), ["p1"], "only this file's prints, not the shield's");
        let r = printer_recent_jobs_in(&state, "u1").await.unwrap();
        assert_eq!((r.rows.len(), r.can_reprint, r.rows[0].file.as_str()), (1, true, "paddle.gcode"));

        let t = file_traffic(&w);
        assert!(!t.is_empty());
        for (m, p, _, _) in &t {
            assert_eq!(m, "GET", "the sheet sent {m} {p}");
            assert!(
                ["/v1/printers/u1", "/v1/printers/u1/files", "/v1/printers/u1/files/metadata", "/v1/printers/u1/prints", "/v1/printers/u1/jobs"].contains(&p.as_str()),
                "the sheet asked {p}"
            );
        }
        let meta: Vec<_> = t.iter().filter(|r| r.1 == "/v1/printers/u1/files/metadata").collect();
        assert_eq!(meta.len(), 1);
        assert_eq!(meta[0].2["path"], "paddle.gcode");
        assert!(t.iter().any(|r| r.1 == "/v1/printers/u1/jobs") && t.iter().any(|r| r.1 == "/v1/printers/u1/prints"));
    }

    /// A printing printer offers neither Print nor Re-print; a history the hub cannot read is "could not load", not "none".
    #[tokio::test]
    async fn a_printing_printer_offers_no_print_and_a_history_that_cannot_load_says_so() {
        let cfg = Arc::new(std::sync::Mutex::new(FileFake { state: "printing".into(), prints_fail: true, ..Default::default() }));
        let (_w, state) = file_world("file-detail-busy", cfg).await;
        assert!(!printer_file_detail_in(&state, "u1", "paddle.gcode").await.unwrap().can_start);
        assert!(!printer_recent_jobs_in(&state, "u1").await.unwrap().can_reprint);
        let why = printer_file_history_in(&state, "u1", "paddle.gcode").await.unwrap_err();
        assert_eq!(why, "This file's print history couldn't be loaded. The recorder is busy. Try again.");
    }

    /// THE WRITES GO ONLY WHERE INTENDED. A rename posts to `/v1/folder/rename` with the one path and the typed name; a trash posts
    /// to `/v1/folder/delete` with the one path; nothing else is called, not a printer command, not the Library's delete; a name the
    /// hub would only refuse is never sent.
    ///
    /// MUTATION: point the trash at `/v1/library/models/...` or a printer command, send a body with another key, or drop the
    /// can_rename guard -> fails.
    #[tokio::test]
    async fn rename_and_trash_post_only_to_the_folder_routes_with_the_one_chosen_path() {
        let cfg = Arc::new(std::sync::Mutex::new(FileFake { state: "idle".into(), ..Default::default() }));
        let (w, state) = file_world("folder-edit-writes", cfg).await;
        // Refused before the hub is asked: blank, unchanged, too long.
        for typed in ["   ", "Robin", &"x".repeat(201)] {
            let e = folder_rename_file_in(&state, "/p/Robin.3mf", typed).await.unwrap();
            assert_eq!(e.kind, "problem", "{typed:?}");
        }
        assert!(file_traffic(&w).is_empty(), "a rename the hub would only refuse is not sent");

        let e = folder_rename_file_in(&state, "/p/Robin.3mf", "  Robin big ").await.unwrap();
        assert_eq!((e.kind, e.name.as_str(), e.path.as_str()), ("done", "Robin big.3mf", "/p/Robin big.3mf"));
        let e = folder_trash_file_in(&state, "/p/Robin.3mf").await.unwrap();
        assert_eq!(e.kind, "done");
        assert!(e.words.starts_with("Robin.3mf is in your Mac's Trash."), "{}", e.words);

        let t = file_traffic(&w);
        assert_eq!(
            t.iter().map(|r| (r.0.as_str(), r.1.as_str())).collect::<Vec<_>>(),
            [("POST", "/v1/folder/rename"), ("POST", "/v1/folder/delete")],
            "exactly the two folder writes and nothing else"
        );
        assert_eq!(t[0].3, serde_json::json!({"path": "/p/Robin.3mf", "name": "Robin big"}), "the typed name, trimmed, without the ending");
        assert_eq!(t[1].3, serde_json::json!({"path": "/p/Robin.3mf"}));
    }

    /// A refusal is the hub's own words and the row is left as it was; an unreachable hub says the file was NOT changed.
    #[tokio::test]
    async fn a_refused_rename_or_trash_says_why_and_changes_nothing_on_screen() {
        let taken = (409, serde_json::json!({"reason": "A file called Robin big.3mf is already in your PrinterPilot folder.", "fix": "Pick another name. Robin.3mf was not changed."}));
        let cfg = Arc::new(std::sync::Mutex::new(FileFake { state: "idle".into(), rename: Some(taken), trash: Some((404, serde_json::json!({}))), ..Default::default() }));
        let (_w, state) = file_world("folder-edit-refused", cfg).await;
        let e = folder_rename_file_in(&state, "/p/Robin.3mf", "Robin big").await.unwrap();
        assert_eq!(e.kind, "problem");
        assert_eq!(e.words, "A file called Robin big.3mf is already in your PrinterPilot folder. Pick another name. Robin.3mf was not changed.");
        assert_eq!((e.name.as_str(), e.path.as_str()), ("Robin.3mf", "/p/Robin.3mf"));
        let e = folder_trash_file_in(&state, "/p/Robin.3mf").await.unwrap();
        assert_eq!((e.kind, e.words.as_str()), ("problem", "Your hub can't delete files yet. Update the PrinterPilot hub on your Mac."));
    }

    fn start_proposal_chat(state: &AppState, assistant_saw: &str) {
        let mut c = state.chat.lock().unwrap();
        c.remote.insert(
            "t1".into(),
            (
                vec![
                    chat::turn_from(&serde_json::json!({"role": "customer", "text": "print the paddle"})),
                    chat::turn_from(&serde_json::json!({"role": "assistant", "text": "Ready when you are.", "payload": {"proposals": [
                        {"kind": "start", "printer_id": "u1", "action": "start", "args": {"file": "paddle.gcode"}, "state": assistant_saw,
                         "title": "Start printing paddle.gcode", "what_happens": "Open the start screen."}]}})),
                ],
                "idle".into(),
            ),
        );
        drop(c);
        state.chat_remember(Some("t1"));
    }

    /// THE USER'S RULING, end to end. Accepting a chat start sends NOTHING and only names the start screen; the screen is the
    /// proposal's printer and file, bound to the state the ASSISTANT saw (not what the printer says now); a printer that has moved
    /// on is refused by the hub, the refusal is quoted as the hub wrote it, and the card says so.
    /// MUTATION: bind `expect_state` to the printer's current state instead of the proposal's.
    #[tokio::test]
    async fn a_chat_start_opens_the_start_screen_bound_to_what_the_assistant_saw_and_a_changed_printer_is_refused_verbatim() {
        let cfg = Arc::new(std::sync::Mutex::new(StartFake {
            state: "printing".into(),
            tools: Some(paddle_tools()),
            answers: vec![(409, serde_json::json!({"error": "state_changed", "reason": "The printer changed under you. Nothing was sent.", "expected": "idle", "actual": "printing"}))],
            ..Default::default()
        }));
        let (w, state) = start_world("start-chat", cfg).await;
        start_proposal_chat(&state, "idle");
        let accepted = chat_proposal_in(&state, "t1|p1.0", true);
        assert_eq!(accepted.go_to, Some("start"));
        assert!(start_traffic(&w).is_empty(), "accepting sends nothing at all");

        let v = start_open_in(&state, start::StartFrom::Proposal { proposal_id: "t1|p1.0".into() }).await.unwrap();
        assert_eq!((v.printer_id.as_str(), v.file_path.as_str(), v.state_word.as_str()), ("u1", "paddle.gcode", "idle"));
        assert!(v.from_chat && v.state_line.starts_with("The assistant saw this printer idle."));
        assert!(start_flow_posts(&start_traffic(&w)).is_empty(), "opening the screen sends nothing");

        let out = start_confirm_in(&state, v.session, &[Some(1), Some(3), Some(0)]).await;
        assert_eq!((out.kind, out.words.as_str(), out.finished), ("stateChanged", "The printer changed under you. Nothing was sent.", true));
        let sent = start_flow_posts(&start_traffic(&w));
        assert_eq!(sent.len(), 1);
        assert_eq!(sent[0]["expect_state"], "idle", "the state the screen showed, not the printer's state now");
        let card = chat_screen(&state).items.into_iter().find_map(|i| i.proposal).unwrap();
        assert_eq!((card.status.as_str(), card.actionable), ("stale", false));
        assert!(start_open_in(&state, start::StartFrom::Proposal { proposal_id: "t1|p1.0".into() }).await.is_err(), "a decided card opens nothing");
    }

    /// A multi-colour start the hub refuses (here: mapless) is quoted as the hub wrote it, reason then fix, and the screen
    /// stays usable: each press is exactly one request.
    #[tokio::test]
    async fn a_refused_start_is_quoted_and_each_press_is_one_request() {
        let cfg = Arc::new(std::sync::Mutex::new(StartFake {
            state: "idle".into(),
            tools: Some(serde_json::json!({"needs_mapping": false})),
            answers: vec![(422, serde_json::json!({"error": "unsupported", "reason": "This file prints in 3 colours and no head was chosen for them.", "fix": "Pick a head for each colour on the start screen."}))],
            ..Default::default()
        }));
        let (w, state) = start_world("start-refused", cfg).await;
        let v = start_open_in(&state, start::StartFrom::File { printer_id: "u1".into(), path: "paddle.gcode".into() }).await.unwrap();
        let out = start_confirm_in(&state, v.session, &[]).await;
        assert_eq!(out.words, "This file prints in 3 colours and no head was chosen for them. Pick a head for each colour on the start screen.");
        assert!(!out.finished);
        start_confirm_in(&state, v.session, &[]).await;
        assert_eq!(start_flow_posts(&start_traffic(&w)).len(), 2);
    }

    /// The hub's card: shown, and confirming it resends the IDENTICAL request once with the hub's token. Declining sends
    /// nothing.
    #[tokio::test]
    async fn the_hubs_card_is_confirmed_by_a_press_and_resends_the_identical_request_once() {
        let card = serde_json::json!({"confirm_token": "tok-1", "expires_in_s": 60,
            "card": {"title": "Start a print", "what_happens": "Start printing paddle.gcode on u1. Printing colour 1 from head 2.", "why_risky": "It cannot be recalled."}});
        let cfg = Arc::new(std::sync::Mutex::new(StartFake {
            state: "idle".into(),
            tools: Some(paddle_tools()),
            answers: vec![(428, card.clone()), (428, card.clone()), (200, serde_json::json!({"ok": true}))],
            ..Default::default()
        }));
        let (w, state) = start_world("start-card", cfg).await;
        let v = start_open_in(&state, start::StartFrom::File { printer_id: "u1".into(), path: "paddle.gcode".into() }).await.unwrap();
        let out = start_confirm_in(&state, v.session, &[Some(1), Some(3), Some(0)]).await;
        assert_eq!(out.kind, "needsConfirm");
        assert_eq!(out.card.unwrap().title, "Start a print");
        let declined = start_card_in(&state, v.session, false).await;
        assert_eq!(declined.words, start::DECLINED);
        assert_eq!(start_flow_posts(&start_traffic(&w)).len(), 1, "declining sends nothing");
        // Back at the press: pressed again, the card again, and this time confirmed.
        start_confirm_in(&state, v.session, &[Some(1), Some(3), Some(0)]).await;
        let done = start_card_in(&state, v.session, true).await;
        assert_eq!(done.kind, "started");
        let sent = start_flow_posts(&start_traffic(&w));
        assert_eq!(sent.len(), 3);
        let mut expect = sent[1].clone();
        expect["confirm_token"] = serde_json::json!("tok-1");
        assert_eq!(sent[2], expect, "the identical request plus the hub's token");
        assert!(sent[1].get("confirm_token").is_none());
    }

    #[test]
    fn the_start_commands_are_registered_and_drawn() {
        let src = include_str!("lib.rs");
        for cmd in ["printer_files", "printer_file_picture", "start_open", "start_confirm", "start_card", "start_close"] {
            assert!(src.contains(&format!("            {cmd},")) || src.contains(&format!("            {cmd}\n")), "{cmd} is not registered");
        }
        let api = include_str!("../../src/api.ts");
        for cmd in ["printer_files", "printer_file_picture", "start_open", "start_confirm", "start_card", "start_close"] {
            assert!(api.contains(&format!("'{cmd}'")), "api.ts has no {cmd}");
        }
        let chat = include_str!("../../src/Chat.tsx");
        assert!(chat.contains("onStart("), "Chat.tsx never opens the start screen");
        assert!(chat.contains("<StartScreen"), "Chat does not draw the start screen");
        let detail = include_str!("../../src/PrinterDetail.tsx");
        assert!(detail.contains("<StartScreen") && detail.contains("<PrinterFiles"), "the printer's files cannot open the start screen");
    }

    // ------------------------------------------------------------------ a command proposal's "Do it" (ChatProposal.swift)

    /// A conversation whose latest exchange offers one COMMAND proposal, made while the assistant saw the printer `saw`.
    fn command_proposal_chat(state: &AppState, action: &str, args: serde_json::Value, saw: &str) {
        let mut c = state.chat.lock().unwrap();
        c.remote.insert(
            "t1".into(),
            (
                vec![
                    chat::turn_from(&serde_json::json!({"role": "customer", "text": "pause it"})),
                    chat::turn_from(&serde_json::json!({"role": "assistant", "text": "Shall I?", "payload": {"proposals": [
                        {"kind": "command", "printer_id": "u1", "action": action, "args": args, "state": saw,
                         "title": "Pause the print", "what_happens": "Pause the print on Snapmaker U1.", "why_risky": "r"}]}})),
                ],
                "idle".into(),
            ),
        );
        drop(c);
        state.chat_remember(Some("t1"));
    }

    fn hub_card(title: &str, what: &str) -> serde_json::Value {
        serde_json::json!({"confirm_token": "tok-9", "expires_in_s": 60, "card": {"title": title, "what_happens": what, "why_risky": "r"}})
    }

    fn card_status(state: &AppState) -> (String, bool, String) {
        let p = chat_screen(state).items.into_iter().find_map(|i| i.proposal).unwrap();
        (p.status, p.actionable, p.title)
    }

    /// The phone: the hub's fresh card says what he was shown, so his tap was the consent and the IDENTICAL request goes
    /// once more with the token. Both requests are bound to the state the ASSISTANT saw, not the printer's state now.
    /// MUTATION: bind the command to the printer's current state, or resend without the token.
    #[tokio::test]
    async fn do_it_on_a_command_whose_hub_card_matches_sends_the_identical_request_once_with_the_token() {
        let cfg = Arc::new(std::sync::Mutex::new(StartFake {
            state: "idle".into(),
            answers: vec![(428, hub_card("Pause the print", "Pause the print on Snapmaker U1.")), (200, serde_json::json!({"ok": true}))],
            ..Default::default()
        }));
        let (w, state) = start_world("cmd-match", cfg).await;
        command_proposal_chat(&state, "pause", serde_json::json!({}), "printing");
        let out = chat_proposal_any(&state, "t1|p1.0", true).await;
        assert_eq!(out.words, "Paused.");
        let sent = start_flow_posts(&start_traffic(&w));
        assert_eq!(sent.len(), 2);
        assert_eq!(sent[0], serde_json::json!({"action": "pause", "args": {}, "expect_state": "printing"}));
        let mut expect = sent[0].clone();
        expect["confirm_token"] = serde_json::json!("tok-9");
        assert_eq!(sent[1], expect);
        assert_eq!(card_status(&state).0, "sent");
        // One tap, one send: tapping again sends nothing.
        chat_proposal_any(&state, "t1|p1.0", true).await;
        assert_eq!(start_flow_posts(&start_traffic(&w)).len(), 2);
    }

    /// The phone: a hub card that says something else is SHOWN, nothing more is sent, and only the next tap spends the
    /// token. "Not now" on that card sends nothing.
    /// MUTATION: make `card_matches` always true.
    #[tokio::test]
    async fn a_hub_card_that_differs_is_shown_and_only_a_second_tap_sends() {
        let cfg = Arc::new(std::sync::Mutex::new(StartFake {
            state: "printing".into(),
            answers: vec![(428, hub_card("Pause Snapmaker U1", "Pause the print and park the head.")), (200, serde_json::json!({"ok": true}))],
            ..Default::default()
        }));
        let (w, state) = start_world("cmd-recheck", cfg).await;
        command_proposal_chat(&state, "pause", serde_json::json!({}), "printing");
        let out = chat_proposal_any(&state, "t1|p1.0", true).await;
        assert_eq!(out.words, chat::RECHECK_WORDS);
        assert_eq!(start_flow_posts(&start_traffic(&w)).len(), 1, "the card is shown; nothing more is sent");
        assert_eq!(card_status(&state), ("recheck".to_string(), true, "Pause Snapmaker U1".to_string()), "the HUB's card is shown");
        chat_proposal_any(&state, "t1|p1.0", true).await;
        let sent = start_flow_posts(&start_traffic(&w));
        assert_eq!(sent.len(), 2);
        assert_eq!(sent[1]["confirm_token"], "tok-9");
        assert_eq!(card_status(&state).0, "sent");
    }

    /// B13: the Mac sends the SAME proposals the phone sends. A stop or a move goes to the hub's state-bound command route,
    /// the hub answers with its own card, and only the tap on a card that says what was proposed is the consent. Before this,
    /// the Mac refused them all with "yours to do from the printer's own screen" while the phone allowed them.
    /// MUTATION: put `NEVER_FROM_CHAT` back in `guard::refusal` -> no request is made and this fails.
    #[tokio::test]
    async fn a_stop_or_a_move_proposal_goes_to_the_hub_exactly_as_it_does_on_the_phone() {
        let cfg = Arc::new(std::sync::Mutex::new(StartFake {
            state: "printing".into(),
            answers: vec![(428, hub_card("Pause the print", "Pause the print on Snapmaker U1.")), (200, serde_json::json!({"ok": true}))],
            ..Default::default()
        }));
        let (w, state) = start_world("cmd-stop", cfg).await;
        command_proposal_chat(&state, "stop", serde_json::json!({}), "printing");
        let out = chat_proposal_any(&state, "t1|p1.0", true).await;
        assert_eq!(out.words, "Stopped.");
        let sent = start_flow_posts(&start_traffic(&w));
        assert_eq!(sent.len(), 2, "the hub's own card is asked, then the identical request goes once with its token");
        assert_eq!(sent[0], serde_json::json!({"action": "stop", "args": {}, "expect_state": "printing"}));
        assert_eq!(sent[1]["confirm_token"], "tok-9");
        // A hub card that says something else is still SHOWN first, not consented to blindly.
        let cfg2 = Arc::new(std::sync::Mutex::new(StartFake {
            state: "printing".into(),
            answers: vec![(428, hub_card("Home Snapmaker U1", "Home all axes.")), (200, serde_json::json!({"ok": true}))],
            ..Default::default()
        }));
        let (w2, state2) = start_world("cmd-home", cfg2).await;
        command_proposal_chat(&state2, "home", serde_json::json!({}), "printing");
        assert_eq!(chat_proposal_any(&state2, "t1|p1.0", true).await.words, chat::RECHECK_WORDS);
        assert_eq!(start_flow_posts(&start_traffic(&w2)).len(), 1);
    }

    /// The phone's guard refuses before anything is sent; a printer that moved on is a 409 and the card goes stale.
    #[tokio::test]
    async fn a_guarded_command_sends_nothing_and_a_changed_printer_makes_the_card_stale() {
        let cfg = Arc::new(std::sync::Mutex::new(StartFake {
            state: "idle".into(),
            answers: vec![(409, serde_json::json!({"error": "state_changed", "expected": "printing", "actual": "idle"}))],
            ..Default::default()
        }));
        let (w, state) = start_world("cmd-guard", cfg).await;
        command_proposal_chat(&state, "gcode", serde_json::json!({"line": "M24"}), "paused");
        assert_eq!(chat_proposal_any(&state, "t1|p1.0", true).await.words, chat::guard::RAW_START_WORDS);
        // (a stop is NOT refused on the Mac any more: phone parity, B13. See the test below.)
        command_proposal_chat(&state, "gcode", serde_json::json!({"line": "SDCARD_PRINT_FILE FILENAME=a.gcode"}), "paused");
        assert_eq!(chat_proposal_any(&state, "t1|p1.0", true).await.words, chat::guard::RAW_START_WORDS, "already refused: final");
        assert!(start_flow_posts(&start_traffic(&w)).is_empty(), "a refused command sends nothing");

        let cfg2 = Arc::new(std::sync::Mutex::new(StartFake {
            state: "idle".into(),
            answers: vec![(409, serde_json::json!({"error": "state_changed"}))],
            ..Default::default()
        }));
        let (w2, state2) = start_world("cmd-stale", cfg2).await;
        command_proposal_chat(&state2, "pause", serde_json::json!({}), "printing");
        assert_eq!(chat_proposal_any(&state2, "t1|p1.0", true).await.words, chat::STALE_WORDS);
        assert_eq!(start_flow_posts(&start_traffic(&w2)).len(), 1);
        let (status, actionable, _) = card_status(&state2);
        assert_eq!((status.as_str(), actionable), ("stale", false));
    }

    // ---------------------------------------------------------------- Add printer, printer settings, Remove, Settings
    //
    // A FAKE HUB through the fake relay. No printer, no live hub. Every request is recorded with its body and query.

    #[derive(Clone, Default)]
    struct SetHub {
        /// `POST /v1/printers` is refused with the hub's 422 (a wrong access code).
        refuse_add: bool,
        /// The AI routes answer a missing-route 404 (a hub that predates them).
        old_ai: bool,
        /// `POST /v1/relay/pairing-code` is refused (outside access not switched on).
        no_relay_code: bool,
        /// The pairing code arrives with no key fingerprint (an older hub).
        no_fingerprint: bool,
        /// The hub has the subscription Claude set up already.
        claude_set_up: bool,
    }

    fn set_handler(cfg: SetHub) -> relay::fake::Handler {
        use serde_json::json;
        Arc::new(move |method, path, _query, body| match (method, path) {
            ("GET", "/v1/discover") => (
                200,
                json!([
                    {"family": "bambu", "brand": "Bambu Lab", "model": "P1S", "shape": "corexy_enclosed", "host": "192.0.2.41",
                     "serial": "01P00A000000042", "name_hint": "P1S-0042", "already_paired": false},
                    {"family": "moonraker", "brand": "Sovol", "model": "SV08 Max", "host": "192.0.2.108", "already_paired": true}
                ]),
            ),
            ("GET", "/v1/catalogue") => (200, serde_json::from_str(include_str!("../../../hub/printerpilot_hub/catalogue.json")).unwrap()),
            ("GET", "/v1/printers") => (200, json!([{"id": "sv08", "name": "SV08 Max", "online": true, "state": "idle"}])),
            ("POST", "/v1/printers") => {
                if cfg.refuse_add {
                    (422, json!({"reason": "The printer refused that access code.", "fix": "Read it again on the printer."}))
                } else {
                    (201, json!({"id": "p1s-1", "name": body["name"], "colour": body["colour"], "brand": "Bambu Lab", "model": "P1S",
                                 "tier": "control", "capabilities": ["status", "camera", "pause", "resume", "stop"]}))
                }
            }
            ("GET", "/v1/printers/sv08") => (
                200,
                json!({"id": "sv08", "name": "SV08 Max", "colour": "#FF6BA0", "host": "192.0.2.108", "family": "moonraker",
                       "online": true, "state": "idle"}),
            ),
            ("PATCH", p) if p.starts_with("/v1/printers/") => {
                let mut out = json!({"id": p.trim_start_matches("/v1/printers/"), "name": "SV08 Max", "colour": "#FF6BA0",
                                     "host": "192.0.2.108", "online": true});
                for (k, v) in body.as_object().cloned().unwrap_or_default() {
                    out[k] = v;
                }
                (200, out)
            }
            ("GET", "/v1/printers/sv08/recordings") => (200, json!([{"job_id": "j1", "frames": 1200}, {"job_id": "j2", "frames": 34}])),
            ("DELETE", "/v1/printers/sv08") => (200, json!({"deleted": ["credentials"]})),
            (_, p) if cfg.old_ai && p.starts_with("/v1/llm") => (404, serde_json::Value::Null),
            ("GET", "/v1/llm/providers") => {
                let mut list = vec![json!({"id": "openai", "kind": "openai", "model": "gpt-4o", "enabled": true, "is_default": false, "has_key": true})];
                if cfg.claude_set_up {
                    list.insert(0, json!({"id": "claude", "kind": "claude_cli", "model": "sonnet", "enabled": true,
                                          "is_default": false, "has_key": false, "needs_key": false}));
                }
                (200, json!({"providers": list, "claude_on_this_mac": {"usable": true, "reason": "", "fix": ""}}))
            }
            ("GET", "/v1/llm/claude/accounts") => (
                200,
                json!({"installed": true, "headline": "Signed in as alex@example.org (Max plan)", "sign_in_pending": false,
                       "sign_ins": [{"id": "default", "where": "Claude Code's standard sign-in on this Mac", "label": "alex@example.org",
                                     "in_use": true, "signed_in": true, "readable": true, "plan": "Max plan"}]}),
            ),
            ("PUT", p) if p.starts_with("/v1/llm/providers/") => (200, json!({"id": p.trim_start_matches("/v1/llm/providers/")})),
            ("DELETE", p) if p.starts_with("/v1/llm/providers/") => (200, json!({"removed": true})),
            ("POST", p) if p.starts_with("/v1/llm/probe/") => (200, json!({"ok": true, "model": "sonnet", "latency_ms": 900})),
            ("POST", "/v1/llm/claude/login/start") => (200, json!({"status": "started", "url": "https://claude.ai/oauth/authorize?x=1"})),
            ("POST", "/v1/llm/claude/login/complete") => (200, json!({"installed": true, "headline": "Signed in as alex@example.org (Max plan)", "sign_ins": []})),
            ("POST", "/v1/llm/claude/use") => (200, json!({"installed": true, "headline": "Signed in as work@example.org", "sign_ins": []})),
            ("POST", "/v1/relay/pairing-code") => {
                if cfg.no_relay_code {
                    (404, json!({"reason": "Connecting from outside your home is not switched on for this Mac.", "fix": "Set PRINTERPILOT_RELAY_URL for the hub and restart it."}))
                } else if cfg.no_fingerprint {
                    (200, json!({"code": "ABCD-EFGH-JKMN", "expires_at_unix": 1900000000.0}))
                } else {
                    (200, json!({"code": "ABCD-EFGH-JKMN", "expires_at_unix": 1900000000.0, "key_fingerprint": "K7Q2-M9XA-4T"}))
                }
            }
            _ => (404, json!({"reason": "no such route", "fix": ""})),
        })
    }

    async fn set_world(name: &str, cfg: SetHub) -> (World, AppState) {
        let relay = FakeRelay::start().await;
        let hub = FakeHub::start(&relay.url, HubBehaviour { answer_pairs: true, delay: Duration::ZERO, handler: set_handler(cfg) }).await;
        relay.register_code(CODE, &hub.deeplink(&relay.url, &hub.secret));
        let root = scratch(name);
        let w = World { relay, hub, tokens: root.join("no-hub-here").join("tokens.json"), app_dir: root.join("app") };
        // PAIRED BY CODE, WITH NO ACCOUNT ANYWHERE: there is no sign-in on this computer, and every screen below works.
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        (w, state)
    }

    /// THE ROUTE TABLE FOR THESE SCREENS. Every request they make is one of these; nothing reaches a printer command,
    /// the queue, the slicer, a file, or the hub's sign-in / release routes.
    const SETTINGS_ROUTES: &[(&str, &str)] = &[
        ("GET", "/v1/discover"),
        ("GET", "/v1/catalogue"),
        ("GET", "/v1/printers"),
        ("POST", "/v1/printers"),
        ("GET", "/v1/printers/{id}"),
        ("PATCH", "/v1/printers/{id}"),
        ("GET", "/v1/printers/{id}/recordings"),
        ("DELETE", "/v1/printers/{id}"),
        ("GET", "/v1/llm/providers"),
        ("PUT", "/v1/llm/providers/{id}"),
        ("DELETE", "/v1/llm/providers/{id}"),
        ("POST", "/v1/llm/probe/{id}"),
        ("GET", "/v1/llm/claude/accounts"),
        ("POST", "/v1/llm/claude/login/start"),
        ("POST", "/v1/llm/claude/login/complete"),
        ("POST", "/v1/llm/claude/use"),
        ("POST", "/v1/relay/pairing-code"),
    ];

    /// `/v1/printers/sv08/recordings` -> `/v1/printers/{id}/recordings`.
    fn route_of(path: &str) -> String {
        let parts: Vec<&str> = path.split('/').collect();
        match parts.as_slice() {
            ["", "v1", "printers", _] => "/v1/printers/{id}".into(),
            ["", "v1", "printers", _, rest] => format!("/v1/printers/{{id}}/{rest}"),
            ["", "v1", "llm", "providers", _] => "/v1/llm/providers/{id}".into(),
            ["", "v1", "llm", "probe", _] => "/v1/llm/probe/{id}".into(),
            _ => path.into(),
        }
    }

    fn set_traffic(w: &World) -> Vec<(String, String, serde_json::Value, serde_json::Value)> {
        let log = w.hub.log.lock().unwrap();
        let out: Vec<_> = log.ran.iter().map(|(_, m, p, q, b)| (m.clone(), p.clone(), q.clone(), b.clone())).collect();
        for (m, p, _, b) in &out {
            assert!(
                SETTINGS_ROUTES.iter().any(|(rm, rp)| rm == m && *rp == route_of(p)),
                "these screens sent {m} {p}, which is not in their route table"
            );
            // NO KEY EVER TRAVELS. Not as a field of any body, at any depth.
            assert!(!b.to_string().contains("\"key\""), "{m} {p} carried a key: {b}");
        }
        out
    }

    /// The whole Add printer flow, through the relay, to the bytes: the body of the add and of the naming PATCH are the
    /// phone's for the same choices.
    #[tokio::test]
    async fn adding_a_printer_sends_the_phones_bodies_and_nothing_else() {
        let (w, state) = set_world("pp-add", SetHub::default()).await;
        let v = pairing_begin_in(&state);
        assert_eq!(v.screen, pairing::Screen::Scanning);
        assert!(set_traffic(&w).is_empty(), "opening sends nothing");
        let v = pairing_search_in(&state).await;
        assert_eq!(v.screen, pairing::Screen::Found);
        assert_eq!(v.discovered.len(), 2);
        assert!(v.brands.len() >= 5, "the real catalogue came through");
        pairing_step_in(&state, pairing::Action::Select { index: 1 }).unwrap();
        assert_eq!(pairing_step_in(&state, pairing::Action::Back).unwrap().screen, pairing::Screen::Found, "already added: nothing happened");
        let v = pairing_step_in(&state, pairing::Action::Select { index: 0 }).unwrap();
        assert_eq!(v.screen, pairing::Screen::BambuChoice);
        let v = pairing_step_in(&state, pairing::Action::Bambu { mode: pairing::BambuMode::FullControl }).unwrap();
        assert_eq!(v.fields.iter().map(|f| f.key.as_str()).collect::<Vec<_>>(), ["serial", "access_code"]);
        let mut typed = v.credentials.clone();
        typed.insert("access_code".into(), "12345678".into());
        let v = pairing_submit_in(&state, typed).await.unwrap();
        assert_eq!(v.screen, pairing::Screen::Capability);
        assert_eq!(v.paired.as_ref().unwrap().tier_title, "Control");
        pairing_step_in(&state, pairing::Action::Continue).unwrap();
        let v = pairing_finish_in(&state, "Shop P1S", "#4285F4").await.unwrap();
        assert_eq!(v.screen, pairing::Screen::Done);

        let t = set_traffic(&w);
        let writes: Vec<_> = t.iter().filter(|(m, ..)| m != "GET").collect();
        assert_eq!(writes.len(), 2, "one add and one rename: {writes:?}");
        assert_eq!((writes[0].0.as_str(), writes[0].1.as_str()), ("POST", "/v1/printers"));
        assert_eq!(
            writes[0].3,
            serde_json::json!({"family": "bambu", "host": "192.0.2.41", "credentials": {"serial": "01P00A000000042", "access_code": "12345678"},
                               "name": "P1S-0042", "colour": "#3D9BFF"})
        );
        assert_eq!((writes[1].0.as_str(), writes[1].1.as_str()), ("PATCH", "/v1/printers/p1s-1"));
        assert_eq!(writes[1].3, serde_json::json!({"name": "Shop P1S", "colour": "#4285F4"}));
    }

    #[tokio::test]
    async fn a_refused_add_shows_the_hubs_reason_and_fix_and_try_again_keeps_what_was_typed() {
        let (_w, state) = set_world("pp-add-refused", SetHub { refuse_add: true, ..Default::default() }).await;
        pairing_begin_in(&state);
        pairing_search_in(&state).await;
        pairing_step_in(&state, pairing::Action::Select { index: 0 }).unwrap();
        pairing_step_in(&state, pairing::Action::Bambu { mode: pairing::BambuMode::WatchOnly }).unwrap();
        let mut typed = std::collections::BTreeMap::new();
        typed.insert("serial".into(), "01P00A000000042".into());
        typed.insert("access_code".into(), "00000000".into());
        let v = pairing_submit_in(&state, typed).await.unwrap();
        assert_eq!(
            v.screen,
            pairing::Screen::Failed { reason: "The printer refused that access code.".into(), fix: "Read it again on the printer.".into() }
        );
        let v = pairing_step_in(&state, pairing::Action::Retry).unwrap();
        assert_eq!(v.screen, pairing::Screen::Steps);
        assert_eq!(v.credentials.get("access_code").map(String::as_str), Some("00000000"));
    }

    #[tokio::test]
    async fn printer_settings_patch_only_what_changed_as_the_phone() {
        let (w, state) = set_world("pp-settings", SetHub::default()).await;
        let form = printer_settings_open_in(&state, "sv08").await.unwrap();
        assert_eq!((form.name.as_str(), form.colour.as_str(), form.host.as_str()), ("SV08 Max", "#FF6BA0", "192.0.2.108"));
        assert!(!form.bambu && form.connected);
        let after = printer_settings_apply_in(&state, "sv08", ["Garage SV08", "#ff6ba0", "192.0.2.108", "", "", ""]).await.unwrap();
        assert_eq!(after.name, "Garage SV08");
        let t = set_traffic(&w);
        let patch = t.iter().find(|(m, ..)| m == "PATCH").unwrap();
        assert_eq!(patch.1, "/v1/printers/sv08");
        assert_eq!(patch.3, serde_json::json!({"name": "Garage SV08"}), "a rename alone: the colour's case and the same address are not changes");
    }

    /// MUTATION: drop the `if !confirmed` refusal in `printer_remove_in`.
    #[tokio::test]
    async fn removing_a_printer_needs_confirmation_and_sends_keep_history_as_chosen() {
        let (w, state) = set_world("pp-remove", SetHub::default()).await;
        let plan = printer_remove_open_in(&state, "sv08").await.unwrap();
        assert_eq!(plan.title, "Remove SV08 Max?");
        assert_eq!(plan.keep.will_keep[0].detail, "2 recordings, 1,234 camera frames.");
        assert_eq!(plan.delete_all.will_delete.len(), 3);
        assert!(set_traffic(&w).iter().all(|(m, ..)| m == "GET"), "opening Remove changes nothing");

        let e = printer_remove_in(&state, "sv08", false, false).await.unwrap_err();
        assert_eq!(e, "Removing a printer needs your confirmation first. Nothing was removed.");
        assert!(!set_traffic(&w).iter().any(|(m, ..)| m == "DELETE"), "no DELETE without the confirmation");

        assert!(printer_remove_in(&state, "sv08", false, true).await.unwrap());
        assert!(printer_remove_in(&state, "sv08", true, true).await.unwrap());
        let deletes: Vec<_> = set_traffic(&w).into_iter().filter(|(m, ..)| m == "DELETE").collect();
        assert_eq!(deletes.len(), 2);
        assert_eq!(deletes[0].1, "/v1/printers/sv08");
        assert_eq!(deletes[0].2, serde_json::json!({"keep_history": "false"}), "the phone's RelayHubClientTests query");
        assert_eq!(deletes[1].2, serde_json::json!({"keep_history": "true"}));
    }

    /// MUTATION: let `ai_save_in` accept a row whose `can_change` is false.
    #[tokio::test]
    async fn ai_helpers_switch_on_the_subscription_claude_and_refuse_a_key_billed_one() {
        let (w, state) = set_world("pp-ai", SetHub::default()).await;
        let v = ai_helpers_in(&state).await;
        assert_eq!(v.rows.iter().map(|r| r.id.as_str()).collect::<Vec<_>>(), ["claude", "openai"]);
        assert_eq!(v.claude.as_ref().unwrap().headline, "Signed in as alex@example.org (Max plan)");
        assert_eq!(v.subtitle, "ChatGPT is set up");

        let refused = ai_save_in(&state, "openai", "gpt-5").await;
        assert_eq!(refused.notice.as_ref().map(|n| (n.ok, n.text.as_str())), Some((false, AI_NOT_HERE)));
        assert!(!ai_make_default_in(&state, "openai").await.notice.unwrap().ok);
        assert!(!ai_test_in(&state, "openai").await.notice.unwrap().ok);
        assert!(!set_traffic(&w).iter().any(|(m, p, ..)| m == "PUT" || p.starts_with("/v1/llm/probe")), "nothing was sent for a key-billed helper");

        let on = ai_save_in(&state, "claude", " sonnet ").await;
        assert_eq!(on.notice.as_ref().map(|n| n.ok), Some(true));
        let puts: Vec<_> = set_traffic(&w).into_iter().filter(|(m, ..)| m == "PUT").collect();
        assert_eq!(puts.len(), 1);
        assert_eq!(puts[0].1, "/v1/llm/providers/claude");
        assert_eq!(puts[0].3, serde_json::json!({"model": "sonnet", "default": true}), "the phone's first save: model and make-default");

        // A key-billed helper the hub already has CAN be taken off, after a confirmation.
        assert!(ai_remove_in(&state, "openai", false).await.is_err());
        ai_remove_in(&state, "openai", true).await.unwrap();
        assert!(set_traffic(&w).iter().any(|(m, p, ..)| m == "DELETE" && p == "/v1/llm/providers/openai"));
    }

    #[tokio::test]
    async fn signing_in_to_claude_opens_only_the_hubs_https_page_and_finishes_with_the_pasted_code() {
        let (w, state) = set_world("pp-claude", SetHub { claude_set_up: true, ..Default::default() }).await;
        let v = ai_helpers_in(&state).await;
        assert!(v.rows[0].can_make_default && v.rows[0].can_test);
        let start = ai_sign_in_start_in(&state, Some("work".into())).await;
        assert_eq!(start.url.as_deref(), Some("https://claude.ai/oauth/authorize?x=1"));
        let done = ai_sign_in_finish_in(&state, "  abc123  ").await;
        assert_eq!(done.notice.unwrap().text, "Signed in as alex@example.org (Max plan).");
        let used = ai_sign_in_use_in(&state, "work").await;
        assert_eq!(used.notice.unwrap().text, "Signed in as work@example.org.");
        let tested = ai_test_in(&state, "claude").await;
        assert_eq!(tested.notice.unwrap().text, "It works.");
        let t = set_traffic(&w);
        let body = |p: &str| t.iter().find(|(m, q, ..)| m == "POST" && q == p).unwrap().3.clone();
        assert_eq!(body("/v1/llm/claude/login/start"), serde_json::json!({"sign_in": "work"}));
        assert_eq!(body("/v1/llm/claude/login/complete"), serde_json::json!({"code": "abc123"}));
        assert_eq!(body("/v1/llm/claude/use"), serde_json::json!({"sign_in": "work"}));
    }

    #[tokio::test]
    async fn an_old_hub_says_so_for_ai_helpers_and_is_not_none_set_up() {
        let (_w, state) = set_world("pp-ai-old", SetHub { old_ai: true, ..Default::default() }).await;
        let v = ai_helpers_in(&state).await;
        assert_eq!(v.unavailable.as_deref(), Some(settings::AI_OLD_HUB));
        assert_eq!(v.subtitle, "Your Mac's PrinterPilot is too old");
        assert!(v.rows.is_empty());
    }

    #[tokio::test]
    async fn the_phone_pairing_code_is_shown_exactly_as_the_hub_gives_it() {
        let (w, state) = set_world("pp-code", SetHub::default()).await;
        let c = pair_phone_code_in(&state).await;
        assert_eq!(c.code.as_deref(), Some("ABCD-EFGH-JKMN"));
        assert_eq!(c.fingerprint.as_deref(), Some("K7Q2-M9XA-4T"));
        assert_eq!(set_traffic(&w).len(), 1);

        let (_w2, state2) = set_world("pp-code-old", SetHub { no_fingerprint: true, ..Default::default() }).await;
        let c = pair_phone_code_in(&state2).await;
        assert_eq!(c.code.as_deref(), Some("ABCD-EFGH-JKMN"));
        assert!(c.safety_needs_action && c.fingerprint.is_none());

        let (_w3, state3) = set_world("pp-code-off", SetHub { no_relay_code: true, ..Default::default() }).await;
        let c = pair_phone_code_in(&state3).await;
        assert_eq!(c.code, None, "no code is ever shown that the hub did not give");
        assert_eq!(c.problem.as_deref(), Some("Connecting from outside your home is not switched on for this Mac."));
    }

    // ----------------------------------------------------------------------------- Settings > Camera check

    /// A hub with the routes: three printers (two with cameras), one switched Off, and a record of every PUT body.
    fn camera_hub(old_status: Option<u16>, refuse_put: Option<(u16, serde_json::Value)>) -> relay::fake::Handler {
        use serde_json::json;
        let off = Arc::new(std::sync::Mutex::new(std::collections::BTreeSet::from(["sv08".to_string()])));
        Arc::new(move |method, path, _q, body| match (method, path) {
            ("GET", "/v1/printers") => (
                200,
                json!([{"id": "u1", "name": "Snapmaker U1", "cameras": [{"id": "main"}]},
                       {"id": "a1", "name": "Bambu A1", "cameras": []},
                       {"id": "sv08", "name": "SV08 Max", "cameras": [{"id": "main"}]}]),
            ),
            ("GET", "/v1/notification-prefs") => match old_status {
                Some(st) => (st, json!({"reason": "Method not allowed.", "fix": ""})),
                None => {
                    let o = off.lock().unwrap();
                    let on: serde_json::Map<String, serde_json::Value> = o.iter().map(|k| (k.clone(), json!(false))).collect();
                    (200, json!({"events": {"print_started": true}, "ai_check_interval_s": {}, "ai_check_on": on}))
                }
            },
            ("PUT", p) if p.starts_with("/v1/notification-prefs/ai-check/") => {
                if let Some(r) = &refuse_put {
                    return r.clone();
                }
                let id = p.rsplit('/').next().unwrap().to_string();
                let want = body.get("on").and_then(|v| v.as_bool()).unwrap_or(true);
                let mut o = off.lock().unwrap();
                if want { o.remove(&id); } else { o.insert(id); }
                let on: serde_json::Map<String, serde_json::Value> = o.iter().map(|k| (k.clone(), json!(false))).collect();
                (200, json!({"events": {}, "ai_check_interval_s": {}, "ai_check_on": on}))
            }
            _ => (404, json!({"reason": "no such route", "fix": ""})),
        })
    }

    fn puts(w: &World) -> Vec<(String, serde_json::Value)> {
        ran(w).into_iter().filter(|(m, _, _)| m == "PUT").map(|(_, p, b)| (p, b)).collect()
    }

    /// MUTATION: drop the camera filter in `ai_check::from_hub` -> the A1 (no camera) appears and this is red.
    #[tokio::test]
    async fn the_camera_check_lists_only_printers_with_a_camera_and_reads_without_writing() {
        let w = world_with("cam-view", camera_hub(None, None)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = ai_check_view_in(&state).await.unwrap();
        let got: Vec<_> = v.rows.iter().map(|r| (r.printer_id.as_str(), r.on)).collect();
        assert_eq!(got, vec![("u1", true), ("sv08", false)]);
        assert!(v.unavailable.is_none());
        assert!(ran(&w).iter().all(|(m, _, _)| m == "GET"), "reading the screen writes nothing");
    }

    /// MUTATION: send `{"seconds": ..}`, send the wrong way round, or reach another printer's path -> red.
    #[tokio::test]
    async fn a_tap_puts_one_printers_on_or_off_and_never_the_whole_copy() {
        let w = world_with("cam-put", camera_hub(None, None)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        assert_eq!(ai_check_set_in(&state, "u1", false).await.unwrap().on, false);
        assert_eq!(ai_check_set_in(&state, "sv08", true).await.unwrap().on, true);
        assert_eq!(
            puts(&w),
            vec![
                ("/v1/notification-prefs/ai-check/u1".to_string(), serde_json::json!({"on": false})),
                ("/v1/notification-prefs/ai-check/sv08".to_string(), serde_json::json!({"on": true})),
            ]
        );
        // The whole-copy write is never sent by anything on this screen, whatever happens.
        let v = ai_check_view_in(&state).await.unwrap();
        assert_eq!(v.rows.iter().map(|r| r.on).collect::<Vec<_>>(), vec![false, true]);
        assert!(ran(&w).iter().all(|(m, p, _)| !(m == "PUT" && p == "/v1/notification-prefs")));
    }

    /// MUTATION: swallow the error in `ai_check_set_in` -> the screen would keep a switch the hub refused.
    #[tokio::test]
    async fn a_refused_tap_comes_back_as_the_hubs_own_sentence() {
        let refuse = (404, serde_json::json!({"reason": "No such printer.", "fix": "Check the printer id and try again."}));
        let w = world_with("cam-refuse", camera_hub(None, Some(refuse))).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let e = ai_check_set_in(&state, "u1", false).await.unwrap_err();
        assert_eq!(e, "No such printer. Check the printer id and try again.");
        let w2 = world_with("cam-422", camera_hub(None, Some((422, serde_json::json!({"reason": "on must be true or false.", "fix": ""}))))).await;
        let state2 = paired_state(&w2, "http://127.0.0.1:1").await;
        assert_eq!(ai_check_set_in(&state2, "u1", true).await.unwrap_err(), "on must be true or false.");
    }

    /// MUTATION: treat every 404 as old -> "No such printer." is lost and this is red; treat none as old -> the plain
    /// route-404 becomes a made-up refusal and this is red. aiohttp's missing-route answer is plain text, no `reason`.
    #[tokio::test]
    async fn a_missing_put_route_is_an_older_hub_but_no_such_printer_stays_its_own_sentence() {
        let w = world_with("cam-put-404", {
            let h: relay::fake::Handler = Arc::new(|method, path, _q, _b| match (method, path) {
                // The relay fake carries JSON; a body with no `reason` is what a text 404 becomes.
                ("PUT", _) => (404, serde_json::json!({})),
                _ => (404, serde_json::json!({"reason": "no such route", "fix": ""})),
            });
            h
        })
        .await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let o = ai_check_set_in(&state, "u1", false).await.unwrap();
        assert_eq!(o.unavailable.as_deref(), Some(ai_check::OLD_HUB));

        let refuse = (404, serde_json::json!({"reason": "No such printer.", "fix": "Check the printer id and try again."}));
        let w2 = world_with("cam-put-404b", camera_hub(None, Some(refuse))).await;
        let state2 = paired_state(&w2, "http://127.0.0.1:1").await;
        assert_eq!(ai_check_set_in(&state2, "u1", false).await.unwrap_err(), "No such printer. Check the printer id and try again.");
    }

    /// MUTATION: treat only 404 as old -> a 405 hub shows switches that do nothing. An older hub has PUT but no GET on this
    /// path, so aiohttp says 405; one older still says 404. Neither shows a switch, and nothing is written.
    #[tokio::test]
    async fn an_older_hub_says_so_and_offers_no_switch() {
        for (st, name) in [(405u16, "cam-405"), (404u16, "cam-404")] {
            let w = world_with(name, camera_hub(Some(st), None)).await;
            let state = paired_state(&w, "http://127.0.0.1:1").await;
            let v = ai_check_view_in(&state).await.unwrap();
            assert_eq!(v.unavailable.as_deref(), Some(ai_check::OLD_HUB), "{st}");
            assert!(v.rows.is_empty());
            assert!(puts(&w).is_empty());
        }
        // A hub that is merely failing is an error to show, not "too old".
        let w = world_with("cam-500", camera_hub(Some(500), None)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        assert!(ai_check_view_in(&state).await.is_err());
    }

    /// Every route in the table is one these screens really use: run them all and compare.
    #[tokio::test]
    async fn the_route_table_is_exactly_what_the_screens_use() {
        let (w, state) = set_world("pp-routes", SetHub::default()).await;
        pairing_begin_in(&state);
        pairing_search_in(&state).await;
        pairing_step_in(&state, pairing::Action::Select { index: 0 }).unwrap();
        pairing_step_in(&state, pairing::Action::Bambu { mode: pairing::BambuMode::WatchOnly }).unwrap();
        let typed = std::collections::BTreeMap::from([("serial".to_string(), "S".to_string()), ("access_code".to_string(), "1".to_string())]);
        pairing_submit_in(&state, typed).await.unwrap();
        printer_settings_open_in(&state, "sv08").await.unwrap();
        printer_settings_apply_in(&state, "sv08", ["X", "#FF6BA0", "", "", "", ""]).await.unwrap();
        printer_remove_open_in(&state, "sv08").await.unwrap();
        printer_remove_in(&state, "sv08", true, true).await.unwrap();
        ai_save_in(&state, "claude", "m").await;
        ai_sign_in_start_in(&state, None).await;
        ai_sign_in_finish_in(&state, "c").await;
        ai_sign_in_use_in(&state, "default").await;
        ai_remove_in(&state, "openai", true).await.unwrap();
        pair_phone_code_in(&state).await;
        // The probe needs a set-up subscription Claude; a second hub has one.
        let (w2, state2) = set_world("pp-routes-2", SetHub { claude_set_up: true, ..Default::default() }).await;
        ai_test_in(&state2, "claude").await;
        let mut used: Vec<(String, String)> =
            set_traffic(&w).into_iter().chain(set_traffic(&w2)).map(|(m, p, ..)| (m, route_of(&p))).collect();
        used.sort();
        used.dedup();
        let mut table: Vec<(String, String)> = SETTINGS_ROUTES.iter().map(|(m, p)| (m.to_string(), p.to_string())).collect();
        table.sort();
        assert_eq!(used, table);
    }

    fn desktop_sources() -> Vec<(PathBuf, String)> {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"));
        let mut out = Vec::new();
        let mut stack = vec![root.join("src"), root.join("../src")];
        while let Some(dir) = stack.pop() {
            for entry in std::fs::read_dir(&dir).unwrap() {
                let p = entry.unwrap().path();
                if p.is_dir() {
                    stack.push(p);
                } else if matches!(p.extension().and_then(|e| e.to_str()), Some("rs" | "ts" | "tsx")) {
                    let text = std::fs::read_to_string(&p).unwrap();
                    // Code only: line comments go, so the prose that explains a rule may name what it forbids.
                    let code: String = text.lines().map(|l| l.split("//").next().unwrap_or("")).collect::<Vec<_>>().join("\n");
                    out.push((p, code));
                }
            }
        }
        out
    }

    /// NEVER ASK A CUSTOMER FOR AN AI KEY (hard rule). The phone still has a paste-your-key screen for three providers; this
    /// app must never grow one. The needles are assembled so this test does not find itself.
    #[test]
    fn the_desktop_never_asks_for_an_ai_key() {
        let needles: Vec<String> = vec![
            ["Paste your ", "key"].concat(),
            ["console.", "anthropic.com"].concat(),
            ["platform.", "openai.com"].concat(),
            ["aistudio.", "google.com"].concat(),
            ["/v1/meshy/", "key"].concat(),
            ["Save ", "key"].concat(),
            ["Change the ", "key"].concat(),
        ];
        let files = desktop_sources();
        assert!(files.len() >= 30, "only {} files read", files.len());
        for (p, code) in &files {
            for n in &needles {
                assert!(!code.contains(n.as_str()), "{} contains {n:?}: the desktop never takes an AI key", p.display());
            }
        }
        // The Settings screen has no hidden input at all, and the only PUT to the AI routes is `settings::save_body`.
        let settings_tsx = files.iter().find(|(p, _)| p.ends_with("Settings.tsx")).expect("Settings.tsx").1.clone();
        assert!(!settings_tsx.contains(&["type=\"pass", "word\""].concat()), "a password field in Settings");
        for (p, code) in &files {
            let name = p.file_name().unwrap().to_string_lossy();
            if name == "lib.rs" || name == "hub.rs" || name == "settings.rs" {
                let body = code.split("#[cfg(test)]").next().unwrap();
                assert!(!body.contains(&["\"", "key", "\""].concat()), "{name} builds a body with a key in it");
            }
        }
    }

    /// NOTHING IS GATED ON AN ACCOUNT. The desktop has no sign-in (hard rule): the phone's account card -- Sign in with Apple, the
    /// signed-in name, Delete my account, releasing the hub -- is not ported, and none of it may appear.
    #[test]
    fn nothing_on_the_desktop_is_gated_on_an_account() {
        let needles: Vec<String> = vec![
            ["\"/v1/", "release\""].concat(),
            ["Sign in with ", "Apple"].concat(),
            ["signedIn", "Name"].concat(),
            ["Delete my ", "account"].concat(),
            ["account", "Required"].concat(),
        ];
        for (p, code) in desktop_sources() {
            for n in &needles {
                assert!(!code.contains(n.as_str()), "{} contains {n:?}", p.display());
            }
        }
    }

    /// Remove (a printer, an AI helper) is confirmed in the SCREEN too: one call site each, passing `true`, inside the
    /// confirmation's own button. Opening the confirmation is a different button that sends nothing.
    #[test]
    fn removes_are_called_only_from_their_confirmation_button() {
        let manage = include_str!("../../src/PrinterManage.tsx");
        assert_eq!(manage.matches(".printerRemove(").count(), 1);
        assert!(manage.contains(".printerRemove(printerId, keepHistory, true)"), "keep_history is the toggle, as chosen");
        let at = manage.find(".printerRemove(").unwrap();
        assert!(manage[..at].rfind("const ").map(|h| manage[h..].starts_with("const confirmRemove")).unwrap_or(false));
        let settings = include_str!("../../src/Settings.tsx");
        assert_eq!(settings.matches(".aiRemove(").count(), 1);
        assert!(settings.contains(".aiRemove(helper.id, true)"));
        let at = settings.find(".aiRemove(").unwrap();
        assert!(settings[..at].rfind("setConfirmRemove(false)").unwrap() > settings[..at].rfind("role=\"alertdialog\"").unwrap(), "inside the confirmation");
    }

    // ------------------------------------------------------------------ the H3C: tray-mapped queue start and slice (trays.rs)

    /// An H3C hub: the tools and trays reads, and a start that follows the hub's rules (`print_queue.start`): a plain start
    /// is refused with `needs_tray_confirmation`, a mapped start whose tray colour differs is refused with
    /// `colour_mismatch` unless `allow_colour_mismatch`, and every start that passes is then withheld (no `start`
    /// capability yet) in the hub's words.
    fn h3c_handler(tools_status: u16, trays_status: u16) -> relay::fake::Handler {
        use serde_json::json;
        Arc::new(move |method, path, _query, body| match (method, path) {
            ("GET", p) if p.starts_with("/v1/queue/") && p.ends_with("/tools") => {
                if tools_status != 200 {
                    return (tools_status, json!({"reason": "no such route", "fix": ""}));
                }
                (200, json!({"file": "owl.gcode", "needs_mapping": true, "mapping_kind": "bambu_trays", "heads": [
                    {"head": 0, "colour_hex": "#FFFFFF", "type": "PLA", "name": "PLA Basic", "empty": false, "tool": 0, "ams_kind": "AMS 3H", "addressable": true},
                    {"head": 2, "colour_hex": "#FF0000", "type": "PLA", "name": "PLA Basic", "empty": false, "tool": 2, "ams_kind": "AMS 3H", "addressable": true}],
                  "tools": [{"tool": 0, "filament": 1, "needs_colour_hex": "#FFFFFF", "needs_type": "PLA", "sliced_for_tool": 0,
                             "suggested_head": 0, "heads": [{"head": 0, "colour_band": "identical", "type_ok": true, "tool_ok": true},
                                                            {"head": 2, "colour_band": "look", "type_ok": true, "tool_ok": false}]}]}))
            }
            ("GET", "/v1/printers/h3c/trays") if trays_status == 200 => (200, json!({"trays": [
                {"slot": 0, "ams_id": 0, "slot_id": 0, "ams_kind": "AMS 3H", "mapping_id": 28, "tool": 0, "type": "PLA", "name": "PLA Basic", "colour_hex": "#FFFFFF", "remaining_pct": 80},
                {"slot": 2, "ams_id": 0, "slot_id": 2, "ams_kind": "AMS 3H", "mapping_id": 30, "tool": 2, "type": "PLA", "name": "PLA Basic", "colour_hex": "#FF0000", "remaining_pct": 40}]})),
            ("GET", "/v1/printers/h3c/trays") => (trays_status, json!({"reason": "The printer is not connected.", "fix": ""})),
            ("POST", p) if p.starts_with("/v1/queue/") && p.ends_with("/start") => {
                if body.get("mapping_confirmed").and_then(|v| v.as_bool()) != Some(true) {
                    return (422, json!({"reason": "Confirm which tray each colour prints from.", "fix": "Choose the trays, then start.", "needs_tray_confirmation": true}));
                }
                if body["trays"]["1"] == json!(2) && body["allow_colour_mismatch"] != json!(true) {
                    return (422, json!({"reason": "Filament 1 was sliced as #FFFFFF and the tray chosen holds #FF0000.", "fix": "Choose the matching tray, or say to use this colour anyway.", "colour_mismatch": true, "filament": 1, "slot": 2}));
                }
                (422, json!({"reason": "PrinterPilot cannot start prints on H3C yet.", "fix": ""}))
            }
            ("GET", "/v1/queue") => (200, json!({"entries": [], "ready": []})),
            _ => (404, json!({"reason": "no such route", "fix": ""})),
        })
    }

    fn h3c_ran(w: &World) -> Vec<(String, String, serde_json::Value, serde_json::Value)> {
        w.hub.log.lock().unwrap().ran.iter().map(|(_, m, p, q, b)| (m.clone(), p.clone(), q.clone(), b.clone())).collect()
    }

    // MUTATION: skip the `/trays` read, or return the plan when the tools read failed -> red.
    #[tokio::test]
    async fn the_tray_plan_reads_tools_and_trays_and_sends_nothing() {
        let w = world_with("h3c-plan", h3c_handler(200, 200)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let plan = queue_tray_plan_in(&state, "E1", "h3c").await.expect("an H3C start goes through the picker");
        assert_eq!(plan.rows.len(), 1);
        assert_eq!(plan.trays[1].label, "AMS 1, slot 3");
        assert_eq!(plan.trays[0].remaining_pct, Some(80));
        let ran = h3c_ran(&w);
        assert!(ran.iter().all(|(m, ..)| m == "GET"), "reads only: {ran:?}");
        let tools = ran.iter().find(|(_, p, ..)| p == "/v1/queue/E1/tools").expect("the tools read");
        assert_eq!(tools.2["printer"], "h3c");
        assert!(ran.iter().any(|(_, p, ..)| p == "/v1/printers/h3c/trays"));

        // /trays failing costs the labels, not the picker.
        let w2 = world_with("h3c-plan-nolabels", h3c_handler(200, 503)).await;
        let state2 = paired_state(&w2, "http://127.0.0.1:1").await;
        let plan = queue_tray_plan_in(&state2, "E1", "h3c").await.expect("still the picker");
        assert!(plan.labels_missing);
        assert_eq!(plan.trays[1].label, "Tray 2");

        // An older hub without the route: no picker, the start goes as it always did.
        let w3 = world_with("h3c-plan-old", h3c_handler(404, 200)).await;
        let state3 = paired_state(&w3, "http://127.0.0.1:1").await;
        assert!(queue_tray_plan_in(&state3, "E1", "h3c").await.is_none());
    }

    // MUTATION: drop `with_tray_flags` in `queue_start_entry_mapped_in`, or send the mapped keys on the plain path -> red.
    #[tokio::test]
    async fn a_plain_start_on_the_h3c_sends_no_tray_keys_and_its_refusal_opens_the_picker() {
        let w = world_with("h3c-plain", h3c_handler(200, 200)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let o = queue_start_entry_in(&state, "E1", "h3c", false).await.unwrap();
        let p = o.problem.expect("refused");
        assert!(p.needs_tray_confirmation);
        assert!(!p.colour_mismatch);
        assert!(p.text.contains("Confirm which tray"));
        let posts: Vec<_> = h3c_ran(&w).into_iter().filter(|r| r.0 == "POST").collect();
        assert_eq!(posts.len(), 1);
        assert_eq!(posts[0].3, serde_json::json!({"printer": "h3c", "send_anyway": false}));
    }

    #[tokio::test]
    async fn a_mapped_start_sends_the_trays_and_a_colour_refusal_is_flagged() {
        let w = world_with("h3c-mapped", h3c_handler(200, 200)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let mut chosen = std::collections::BTreeMap::new();
        chosen.insert("1".to_string(), 2);
        let t = trays::TrayStart { trays: chosen.clone(), allow_colour_mismatch: false };
        let o = queue_start_entry_mapped_in(&state, "E1", "h3c", false, Some(&t)).await.unwrap();
        let p = o.problem.expect("refused for colour");
        assert!(p.colour_mismatch);
        assert!(!p.needs_tray_confirmation);
        assert!(p.text.starts_with("Filament 1 was sliced as #FFFFFF"));

        let t = trays::TrayStart { trays: chosen, allow_colour_mismatch: true };
        let o = queue_start_entry_mapped_in(&state, "E1", "h3c", false, Some(&t)).await.unwrap();
        let p = o.problem.expect("withheld in the hub's words");
        assert_eq!(p.text, "PrinterPilot cannot start prints on H3C yet.");
        assert!(!p.colour_mismatch);
        let posts: Vec<_> = h3c_ran(&w).into_iter().filter(|r| r.0 == "POST").map(|r| r.3).collect();
        assert_eq!(
            posts[1],
            serde_json::json!({"printer": "h3c", "send_anyway": false, "mapping_confirmed": true, "trays": {"1": 2}, "allow_colour_mismatch": true})
        );
    }

    #[tokio::test]
    async fn the_slice_screens_trays_read_says_why_when_it_fails() {
        let w = world_with("h3c-trays", h3c_handler(200, 200)).await;
        let state = paired_state(&w, "http://127.0.0.1:1").await;
        let v = printer_trays_in(&state, "h3c").await;
        assert_eq!(v.trays.len(), 2);
        assert_eq!(v.problem, None);
        let w2 = world_with("h3c-trays-bad", h3c_handler(200, 503)).await;
        let state2 = paired_state(&w2, "http://127.0.0.1:1").await;
        let v = printer_trays_in(&state2, "h3c").await;
        assert!(v.trays.is_empty());
        assert!(v.problem.unwrap().starts_with(trays::TRAYS_UNREAD));
    }

    #[test]
    fn the_window_reaches_the_tray_commands() {
        let src = include_str!("lib.rs");
        for cmd in ["queue_tray_plan", "printer_trays"] {
            assert!(src.contains(&format!("            {cmd},")), "{cmd} is not registered");
        }
        let api = include_str!("../../src/api.ts");
        assert!(api.contains("'queue_tray_plan'") && api.contains("'printer_trays'"));
    }
}
