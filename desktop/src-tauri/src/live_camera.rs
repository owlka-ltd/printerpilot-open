//! THE LIVE CAMERA (review gap 10: the Mac showed "a still every 2 seconds"). The phone's `LiveCameraLoader`
//! (`PrinterPilot/Features/Shared/HubImage.swift`), copied in behaviour:
//!
//! * At home (the hub on this computer or the LAN) the picture is the hub's MJPEG stream, `GET /v1/cameras/{id}/live`,
//!   read here and handed to the screen one frame at a time, newest only. About six pictures a second on the SV08.
//! * Through the relay there is no stream (its tunnel carries one answer per request), so the picture is a fresh
//!   snapshot as soon as the last one arrives, and the badge says how often that is rather than claiming "Live".
//! * A stream that goes silent for fifteen seconds is reopened, not waited on for ever.
//! * A DROP AFTER PICTURES keeps the last picture on screen, marked as not live ("Connecting"), and tries again. Only a
//!   definite refusal from the hub, or a camera that never sent a single picture, blanks to the hub's own reason.
//!
//! Nothing here sends anything to a printer: it is two reads (`/live` and `/snapshot`).

use crate::hub::HubError;
use serde::Serialize;
use std::collections::HashMap;
use std::future::Future;
use std::sync::Mutex;
use std::time::{Duration, Instant};

/// What the screen is told. One kind at a time; a `frame` always carries the newest picture only.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum LiveEvent {
    /// A picture. `at` is when it arrived (ms since the epoch); `badge` is what the corner mark may honestly claim.
    Frame { src: String, at: i64, badge: String },
    /// Opening, or reopening after a drop: the screen keeps the last picture, greyed, with its time.
    Connecting,
    /// The hub said no (or the camera never sent anything): its own reason and fix, never a code.
    Unavailable { reason: String, fix: Option<String> },
}

/// How patient the loop is. Real values in `Timing::REAL`; the tests shrink them.
#[derive(Debug, Clone, Copy)]
pub struct Timing {
    /// Nothing for this long on an open stream: reopen it.
    pub stall: Duration,
    /// After a drop or a refusal: wait this long before trying again.
    pub retry: Duration,
    /// Relay: the gap between one snapshot arriving and asking for the next.
    pub snapshot_gap: Duration,
    /// Frames closer together than this are skipped (the next one replaces them). Keeps the bridge to the screen light.
    pub min_gap: Duration,
    /// ROBUSTNESS: after a round that gave NO picture, wait this long, doubling for each further failure in a row up to
    /// `backoff_max`. The hub's log showed ~59,000 503s a day on one camera from this app re-asking on a fixed clock for as long
    /// as a camera screen was open. A round that gave a picture starts it over (the plain `retry` applies).
    pub backoff_first: Duration,
    pub backoff_max: Duration,
}

/// The wait after `failures` rounds without a picture in a row (0 = the last round had one: the plain `retry`). Pure.
pub fn retry_delay(t: &Timing, failures: u32) -> Duration {
    if failures == 0 {
        return t.retry;
    }
    let doubled = t.backoff_first.saturating_mul(1u32 << (failures - 1).min(10));
    doubled.min(t.backoff_max)
}

/// The longest this app will wait because the hub asked it to (`Retry-After`), whatever the hub says.
pub const HUB_HINT_MAX: Duration = Duration::from_secs(120);

/// The wait after a failed round when the hub said how long to leave it (`Retry-After` on its camera 503, or the body's
/// `retry_after_s`): the longer of our own back-off and the hub's ask, never more than `HUB_HINT_MAX`. No hint = our back-off.
pub fn retry_delay_hinted(t: &Timing, failures: u32, hub_hint_s: Option<u64>) -> Duration {
    let own = retry_delay(t, failures);
    match hub_hint_s {
        Some(s) => own.max(Duration::from_secs(s).min(HUB_HINT_MAX)),
        None => own,
    }
}

/// The hub's "ask again in N s" carried by an error, if it carried one.
fn hub_hint(e: &HubError) -> Option<u64> {
    match e {
        HubError::Refused { retry_after_s, .. } => *retry_after_s,
        _ => None,
    }
}

impl Timing {
    pub const REAL: Timing = Timing {
        stall: Duration::from_secs(15),
        retry: Duration::from_secs(5),
        snapshot_gap: Duration::from_millis(400),
        min_gap: Duration::from_millis(90),
        backoff_first: Duration::from_secs(2),
        backoff_max: Duration::from_secs(60),
    };
}

/// What opening the camera gave: the stream itself, or (through the relay) "use snapshots".
pub enum Opened {
    Stream(reqwest::Response),
    Snapshots,
}

// ------------------------------------------------------------------------------------------------- the MJPEG reader

/// Splits a `multipart/x-mixed-replace` body into JPEG frames, whatever sizes the network chunks come in. Uses each
/// part's `Content-Length` (the hub always sends one); a part without one ends at the JPEG end marker.
#[derive(Default)]
pub struct MjpegParser {
    buf: Vec<u8>,
}

/// A part bigger than this is not a camera frame; the buffer is dropped rather than grown for ever.
const MAX_BUFFER: usize = 16 * 1024 * 1024;

fn find(hay: &[u8], needle: &[u8], from: usize) -> Option<usize> {
    if from >= hay.len() || needle.is_empty() {
        return None;
    }
    hay[from..].windows(needle.len()).position(|w| w == needle).map(|p| p + from)
}

fn content_length(head: &[u8]) -> Option<usize> {
    let text = String::from_utf8_lossy(head);
    text.lines().find_map(|l| {
        let (k, v) = l.split_once(':')?;
        k.trim().eq_ignore_ascii_case("content-length").then(|| v.trim().parse().ok()).flatten()
    })
}

impl MjpegParser {
    /// Adds a chunk; returns every whole frame it completed, oldest first.
    pub fn feed(&mut self, chunk: &[u8]) -> Vec<Vec<u8>> {
        self.buf.extend_from_slice(chunk);
        let mut out = Vec::new();
        loop {
            let Some(hend) = find(&self.buf, b"\r\n\r\n", 0) else { break };
            let start = hend + 4;
            let end = match content_length(&self.buf[..hend]) {
                Some(len) => {
                    if self.buf.len() < start + len {
                        break;
                    }
                    start + len
                }
                None => match find(&self.buf, &[0xFF, 0xD9], start + 2) {
                    Some(e) => e + 2,
                    None => break,
                },
            };
            let frame = self.buf[start..end].to_vec();
            self.buf.drain(..end);
            if frame.starts_with(&[0xFF, 0xD8]) {
                out.push(frame);
            }
        }
        if self.buf.len() > MAX_BUFFER {
            self.buf.clear();
        }
        out
    }
}

// ------------------------------------------------------------------------------------------------- the badge

/// WHAT THE CORNER MARK MAY CLAIM (the phone's `LiveCameraView.badgeWording`): never "Live" unless pictures really
/// arrive as video. The camera's own note wins (the driver knows the firmware's ceiling, e.g. the U1's "every few
/// seconds"); through the relay the words follow how often snapshots really came.
pub fn badge(note: Option<&str>, relay: bool, per_second: f64) -> String {
    if let Some(n) = note.filter(|n| !n.trim().is_empty()) {
        return if n.to_lowercase().contains("every few seconds") { "Every few seconds".into() } else { "Not smooth video".into() };
    }
    if !relay {
        return "Live".into();
    }
    if per_second >= 1.5 {
        "About 2 a second".into()
    } else if per_second >= 0.7 {
        "About 1 a second".into()
    } else {
        "Every few seconds".into()
    }
}

/// Pictures a second over the last few, for the badge.
#[derive(Default)]
struct Rate {
    times: Vec<Instant>,
}

impl Rate {
    fn tick(&mut self, now: Instant) -> f64 {
        self.times.push(now);
        if self.times.len() > 6 {
            self.times.remove(0);
        }
        match (self.times.first(), self.times.last()) {
            (Some(a), Some(b)) if self.times.len() >= 2 && *b > *a => (self.times.len() - 1) as f64 / b.duration_since(*a).as_secs_f64(),
            _ => 0.0,
        }
    }
}

pub fn data_url(jpeg: &[u8]) -> String {
    use base64::engine::general_purpose::STANDARD;
    use base64::Engine;
    format!("data:image/jpeg;base64,{}", STANDARD.encode(jpeg))
}

fn now_ms() -> i64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_millis() as i64).unwrap_or(0)
}

/// The hub's own words for a refusal; anything else is "not a definite answer" (`None`).
fn refused(e: &HubError) -> Option<(String, Option<String>)> {
    match e {
        HubError::Refused { reason, fix, .. } => Some((reason.clone(), fix.clone())),
        HubError::NotPaired => Some((e.to_string(), None)),
        _ => None,
    }
}

// ------------------------------------------------------------------------------------------------- the loop

/// Runs one live camera until the screen stops listening (`emit` answers false) or the task is aborted.
///
/// `open` asks the hub for the stream; `snapshot` for one still (the relay road). Both are reads.
pub async fn run<O, OF, S, SF, E>(open: O, snapshot: S, note: Option<String>, mut emit: E, t: Timing)
where
    O: Fn() -> OF,
    OF: Future<Output = Result<Opened, HubError>>,
    S: Fn() -> SF,
    SF: Future<Output = Result<Option<Vec<u8>>, HubError>>,
    E: FnMut(LiveEvent) -> bool,
{
    let mut had_picture = false;
    let mut rate = Rate::default();
    let mut failures: u32 = 0;
    loop {
        let mut round_pictures = false;
        let mut hint: Option<u64> = None;
        if !emit(LiveEvent::Connecting) {
            return;
        }
        let opened = open().await;
        let mut refusal: Option<(String, Option<String>)> = None;
        match opened {
            Err(e) => {
                hint = hub_hint(&e);
                refusal = Some(refused(&e).unwrap_or_else(|| (e.to_string(), None)));
                // A transport hiccup after pictures is not a refusal: keep the last picture and try again.
                if had_picture && refused(&e).is_none() {
                    refusal = None;
                }
            }
            Ok(Opened::Stream(mut resp)) => {
                let mut parser = MjpegParser::default();
                let mut last_sent: Option<Instant> = None;
                loop {
                    match tokio::time::timeout(t.stall, resp.chunk()).await {
                        // Silent for too long: reopen at once.
                        Err(_) => break,
                        Ok(Ok(Some(bytes))) => {
                            let frames = parser.feed(&bytes);
                            if let Some(newest) = frames.last() {
                                let now = Instant::now();
                                let per_second = rate.tick(now);
                                if last_sent.map(|l| now.duration_since(l) >= t.min_gap).unwrap_or(true) {
                                    last_sent = Some(now);
                                    had_picture = true;
                                    round_pictures = true;
                                    let ev = LiveEvent::Frame { src: data_url(newest), at: now_ms(), badge: badge(note.as_deref(), false, per_second) };
                                    if !emit(ev) {
                                        return;
                                    }
                                }
                            }
                        }
                        Ok(Ok(None)) | Ok(Err(_)) => break,
                    }
                }
                if !had_picture {
                    refusal = Some(("The camera is not sending pictures.".into(), Some("The printer's camera service may be off.".into())));
                }
            }
            Ok(Opened::Snapshots) => {
                let mut misses = 0u32;
                loop {
                    match snapshot().await {
                        Ok(Some(jpeg)) => {
                            misses = 0;
                            had_picture = true;
                            round_pictures = true;
                            let per_second = rate.tick(Instant::now());
                            let ev = LiveEvent::Frame { src: data_url(&jpeg), at: now_ms(), badge: badge(note.as_deref(), true, per_second) };
                            if !emit(ev) {
                                return;
                            }
                        }
                        Ok(None) => misses += 1,
                        Err(e) => {
                            if let Some(r) = refused(&e) {
                                hint = hub_hint(&e);
                                refusal = Some(r);
                                break;
                            }
                            misses += 1;
                        }
                    }
                    if misses >= 3 {
                        if !had_picture {
                            refusal = Some(("The camera is not sending pictures.".into(), None));
                        }
                        break;
                    }
                    tokio::time::sleep(t.snapshot_gap).await;
                }
            }
        }
        if let Some((reason, fix)) = refusal {
            if !emit(LiveEvent::Unavailable { reason, fix }) {
                return;
            }
        }
        failures = if round_pictures { 0 } else { failures.saturating_add(1) };
        tokio::time::sleep(retry_delay_hinted(&t, failures, hint)).await;
    }
}

// ------------------------------------------------------------------------------------------------- open cameras

/// Every live camera the screens have open, so Close (and a screen going away) stops its read.
static OPEN: Mutex<Option<HashMap<u64, tauri::async_runtime::JoinHandle<()>>>> = Mutex::new(None);
static NEXT: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);

pub fn remember(handle: tauri::async_runtime::JoinHandle<()>) -> u64 {
    let id = NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    OPEN.lock().unwrap().get_or_insert_with(HashMap::new).insert(id, handle);
    id
}

/// Stops one live camera. Closing one that already stopped is fine.
pub fn close(id: u64) -> bool {
    match OPEN.lock().unwrap().as_mut().and_then(|m| m.remove(&id)) {
        Some(h) => {
            h.abort();
            true
        }
        None => false,
    }
}

pub fn open_count() -> usize {
    OPEN.lock().unwrap().as_ref().map(|m| m.len()).unwrap_or(0)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Arc;

    fn jpeg(n: u8) -> Vec<u8> {
        vec![0xFF, 0xD8, 0x00, n, n, 0xFF, 0xD9]
    }

    fn part(f: &[u8]) -> Vec<u8> {
        let mut v = format!("--frame\r\nContent-Type: image/jpeg\r\nContent-Length: {}\r\n\r\n", f.len()).into_bytes();
        v.extend_from_slice(f);
        v.extend_from_slice(b"\r\n");
        v
    }

    #[test]
    fn frames_come_out_whole_whatever_the_chunk_sizes() {
        let mut body = Vec::new();
        for i in 0..5 {
            body.extend(part(&jpeg(i)));
        }
        for size in [1usize, 3, 7, 64, 10_000] {
            let mut p = MjpegParser::default();
            let mut got = Vec::new();
            for c in body.chunks(size) {
                got.extend(p.feed(c));
            }
            assert_eq!(got, (0..5).map(jpeg).collect::<Vec<_>>(), "chunk size {size}");
        }
    }

    #[test]
    fn a_frame_containing_the_end_marker_is_cut_by_its_length_not_the_marker() {
        // An EXIF thumbnail inside a frame carries its own FFD9; Content-Length is what decides.
        let f = vec![0xFF, 0xD8, 1, 0xFF, 0xD9, 2, 3, 0xFF, 0xD9];
        let mut p = MjpegParser::default();
        assert_eq!(p.feed(&part(&f)), vec![f]);
    }

    #[test]
    fn a_part_without_a_length_ends_at_the_jpeg_end_marker() {
        let mut p = MjpegParser::default();
        let mut b = b"--frame\r\nContent-Type: image/jpeg\r\n\r\n".to_vec();
        b.extend(jpeg(9));
        b.extend(b"\r\n--frame\r\n");
        assert_eq!(p.feed(&b), vec![jpeg(9)]);
    }

    #[test]
    fn the_badge_never_says_live_unless_it_is_video() {
        assert_eq!(badge(None, false, 0.0), "Live");
        assert_eq!(badge(Some("About one picture every few seconds, not smooth video."), false, 6.0), "Every few seconds");
        assert_eq!(badge(Some("Slow camera."), false, 6.0), "Not smooth video");
        assert_eq!(badge(None, true, 2.2), "About 2 a second");
        assert_eq!(badge(None, true, 1.0), "About 1 a second");
        assert_eq!(badge(None, true, 0.2), "Every few seconds");
        assert_ne!(badge(None, true, 30.0), "Live", "the relay road is never called live");
    }

    /// A fake hub on a plain thread: answers `/live` with `frames` multipart parts, then holds the line open (`hold`)
    /// or closes it; or refuses with the hub's JSON sentence when `status` is not 200.
    async fn fake_hub(frames: usize, hold: bool, status: u16) -> (String, Arc<std::sync::atomic::AtomicUsize>) {
        use std::io::{Read, Write};
        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let base = format!("http://{}", l.local_addr().unwrap());
        let opened = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let o = opened.clone();
        std::thread::spawn(move || {
            for s in l.incoming() {
                let Ok(mut s) = s else { return };
                o.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                std::thread::spawn(move || {
                    let mut req = [0u8; 4096];
                    let n = s.read(&mut req).unwrap_or(0);
                    let head = String::from_utf8_lossy(&req[..n]).to_string();
                    assert!(head.starts_with("GET /v1/cameras/cam%201/live "), "{head}");
                    if status != 200 {
                        let body = r#"{"reason":"The camera is switched off.","fix":"Turn it on in the printer's settings."}"#;
                        let _ = s.write_all(format!("HTTP/1.1 {status} X\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{body}", body.len()).as_bytes());
                        return;
                    }
                    let _ = s.write_all(b"HTTP/1.1 200 OK\r\nContent-Type: multipart/x-mixed-replace; boundary=frame\r\nCache-Control: no-cache\r\nConnection: close\r\n\r\n");
                    for i in 0..frames {
                        let _ = s.write_all(&part(&jpeg(i as u8)));
                        let _ = s.flush();
                        std::thread::sleep(Duration::from_millis(5));
                    }
                    if hold {
                        std::thread::sleep(Duration::from_secs(5));
                    }
                });
            }
        });
        (base, opened)
    }

    fn quick() -> Timing {
        Timing { stall: Duration::from_millis(300), retry: Duration::from_millis(50), snapshot_gap: Duration::from_millis(10), min_gap: Duration::ZERO,
                 backoff_first: Duration::from_millis(50), backoff_max: Duration::from_millis(50) }
    }

    #[tokio::test]
    async fn the_stream_is_read_frame_by_frame_and_a_silent_stream_is_reopened() {
        let (base, opened) = fake_hub(3, true, 200).await;
        let hub = crate::hub::Hub::new(base, "t").unwrap();
        let hub = &hub;
        let mut events = Vec::new();
        let run_it = run(
            || async move { hub.camera_live("cam 1").await.map(|r| Opened::Stream(r.expect("direct is a stream"))) },
            || async { panic!("a direct hub is never polled for stills") },
            None,
            |e| {
                events.push(e);
                // Stop once the second connection has delivered its first frame.
                events.iter().filter(|e| matches!(e, LiveEvent::Frame { .. })).count() < 4
            },
            quick(),
        );
        tokio::time::timeout(Duration::from_secs(10), run_it).await.expect("the loop ended");
        let frames: Vec<_> = events.iter().filter_map(|e| if let LiveEvent::Frame { src, badge, .. } = e { Some((src.clone(), badge.clone())) } else { None }).collect();
        assert_eq!(frames.len(), 4);
        assert_eq!(frames[0].0, data_url(&jpeg(0)));
        assert_eq!(frames[2].0, data_url(&jpeg(2)));
        assert!(frames.iter().all(|(_, b)| b == "Live"));
        // Three frames, then fifteen (here 0.3) silent seconds: the stream was reopened, saying "Connecting" first.
        assert_eq!(opened.load(std::sync::atomic::Ordering::SeqCst), 2);
        let kinds: Vec<&str> = events.iter().map(|e| match e { LiveEvent::Frame { .. } => "f", LiveEvent::Connecting => "c", LiveEvent::Unavailable { .. } => "u" }).collect();
        assert_eq!(kinds.join(""), "cfffcf", "a drop after pictures reconnects without blanking");
    }

    #[tokio::test]
    async fn a_refusal_shows_the_hubs_own_words_and_keeps_trying() {
        let (base, opened) = fake_hub(0, false, 503).await;
        let hub = crate::hub::Hub::new(base, "t").unwrap();
        let hub = &hub;
        let mut events = Vec::new();
        let run_it = run(
            || async move { hub.camera_live("cam 1").await.map(|r| Opened::Stream(r.unwrap())) },
            || async { Ok(None) },
            None,
            |e| {
                events.push(e);
                events.iter().filter(|e| matches!(e, LiveEvent::Unavailable { .. })).count() < 2
            },
            quick(),
        );
        tokio::time::timeout(Duration::from_secs(10), run_it).await.expect("the loop ended");
        assert_eq!(
            events[1],
            LiveEvent::Unavailable { reason: "The camera is switched off.".into(), fix: Some("Turn it on in the printer's settings.".into()) }
        );
        assert_eq!(opened.load(std::sync::atomic::Ordering::SeqCst), 2, "it asked again after the retry wait");
    }

    #[tokio::test]
    async fn through_the_relay_it_shows_fresh_snapshots_and_never_claims_live() {
        let asked = std::sync::atomic::AtomicUsize::new(0);
        let asked = &asked;
        let mut events = Vec::new();
        let run_it = run(
            || async { Ok(Opened::Snapshots) },
            || async move {
                let n = asked.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                Ok(Some(jpeg(n as u8)))
            },
            None,
            |e| {
                events.push(e);
                events.len() < 5
            },
            quick(),
        );
        tokio::time::timeout(Duration::from_secs(10), run_it).await.expect("the loop ended");
        let badges: Vec<String> = events.iter().filter_map(|e| if let LiveEvent::Frame { badge, .. } = e { Some(badge.clone()) } else { None }).collect();
        assert_eq!(badges.len(), 4);
        assert!(badges.iter().all(|b| b != "Live"), "{badges:?}");
        assert_eq!(asked.load(std::sync::atomic::Ordering::SeqCst), 4);
    }

    #[test]
    fn the_wait_doubles_from_two_seconds_to_sixty_and_a_picture_starts_it_over() {
        let t = Timing::REAL;
        assert_eq!(retry_delay(&t, 0), Duration::from_secs(5));
        let w: Vec<u64> = (1..=7).map(|n| retry_delay(&t, n).as_secs()).collect();
        assert_eq!(w, vec![2, 4, 8, 16, 32, 60, 60]);
        assert_eq!(retry_delay(&t, 500), Duration::from_secs(60));
    }

    // MUTANT: drop `hint = hub_hint(&e)` in `run` and the loop asks again at its own 50 ms pace, ignoring the hub's "wait 1 s".
    #[tokio::test]
    async fn the_loop_waits_as_long_as_the_hub_asked_before_asking_again() {
        let asked = std::sync::Mutex::new(Vec::<Instant>::new());
        let asked = &asked;
        let mut unavailable = 0;
        let run_it = run(
            || async move {
                asked.lock().unwrap().push(Instant::now());
                Err::<Opened, _>(crate::hub::refusal_with_retry(503, br#"{"reason": "The camera is not reachable."}"#, Some("1")))
            },
            || async { Ok(None) },
            None,
            |e| {
                if matches!(e, LiveEvent::Unavailable { .. }) {
                    unavailable += 1;
                }
                unavailable < 2
            },
            quick(),
        );
        tokio::time::timeout(Duration::from_secs(10), run_it).await.expect("the loop ended");
        let t = asked.lock().unwrap().clone();
        assert!(t.len() >= 2);
        assert!(t[1].duration_since(t[0]) >= Duration::from_millis(950), "asked again after only {:?}", t[1].duration_since(t[0]));
    }

    #[test]
    fn the_hubs_retry_after_lengthens_the_wait_and_is_capped() {
        let t = Timing::REAL;
        // No hint: our own back-off. A small hint never shortens it. A big hint wins, up to the cap.
        assert_eq!(retry_delay_hinted(&t, 1, None), Duration::from_secs(2));
        assert_eq!(retry_delay_hinted(&t, 3, Some(1)), Duration::from_secs(8));
        assert_eq!(retry_delay_hinted(&t, 1, Some(30)), Duration::from_secs(30));
        assert_eq!(retry_delay_hinted(&t, 1, Some(100_000)), HUB_HINT_MAX);
    }

    #[test]
    fn a_503_carries_retry_after_from_the_header_or_the_body() {
        use crate::hub::{refusal_with_retry, HubError};
        let body = br#"{"reason": "The camera is not reachable.", "retry_after_s": 20}"#;
        let from_body = refusal_with_retry(503, body, None);
        assert!(matches!(from_body, HubError::Refused { retry_after_s: Some(20), .. }), "{from_body:?}");
        // The header wins over the body, and a date (not seconds) is ignored rather than guessed at.
        assert!(matches!(refusal_with_retry(503, body, Some("45")), HubError::Refused { retry_after_s: Some(45), .. }));
        assert!(matches!(refusal_with_retry(503, body, Some("Wed, 21 Oct 2026 07:28:00 GMT")), HubError::Refused { retry_after_s: Some(20), .. }));
        assert!(matches!(refusal_with_retry(503, b"", None), HubError::Refused { retry_after_s: None, .. }));
        assert_eq!(hub_hint(&refusal_with_retry(503, b"", Some("7"))), Some(7));
    }

    #[tokio::test]
    async fn closing_stops_the_read() {
        let h = tauri::async_runtime::spawn(async { tokio::time::sleep(Duration::from_secs(60)).await });
        let id = remember(h);
        assert!(close(id));
        assert!(!close(id), "closing twice is harmless");
    }
}
