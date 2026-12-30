//! "Find the original": what the hub answers to `POST /v1/print-files/find-original`, read into the shape the screen
//! draws, and the one check on a link a customer is about to open in his browser.
//!
//! The hub only OFFERS candidates; nothing here links anything. A malformed entry is dropped (a candidate with no path
//! cannot be picked; a result with no web address cannot be opened) and the rest still show.

use serde::Serialize;
use serde_json::Value;

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct LocalCandidate {
    pub path: String,
    pub name: String,
    /// The hub's words for the place ("Your Library", "Downloads"). The JSON key is `where`.
    #[serde(rename = "where")]
    pub place: String,
    pub size: Option<u64>,
    pub library_id: Option<String>,
    pub score: Option<f64>,
    /// The fraction the print was made at when the hub could tell from the shape (0.6 = 60%).
    pub scale: Option<f64>,
    pub why: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct OnlineResult {
    pub site: String,
    pub title: String,
    pub url: String,
    pub designer: Option<String>,
    /// The site's cover picture, served BY THE HUB (`/v1/print-files/online-picture/{id}`): the app's content policy
    /// refuses outside images, and render-first wants one on every row. Only a hub address is accepted.
    pub picture_url: Option<String>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct FoundOriginal {
    pub query: String,
    pub local: Vec<LocalCandidate>,
    pub online: Vec<OnlineResult>,
    /// Why a site was not searched, in the hub's words.
    pub online_note: Option<String>,
    pub shape_note: Option<String>,
    pub printed_size_mm: Option<Vec<f64>>,
    /// Where the hub looked, in its words, when it said.
    pub searched: Vec<String>,
}

fn text(v: Option<&Value>) -> Option<String> {
    v.and_then(Value::as_str).map(str::trim).filter(|s| !s.is_empty()).map(str::to_string)
}

fn number(v: Option<&Value>) -> Option<f64> {
    v.and_then(Value::as_f64).filter(|n| n.is_finite())
}

pub fn parse_found(v: &Value) -> FoundOriginal {
    let list = |k: &str| v.get(k).and_then(Value::as_array).cloned().unwrap_or_default();
    let local = list("local")
        .iter()
        .filter_map(|c| {
            let path = text(c.get("path"))?;
            let name = text(c.get("name")).unwrap_or_else(|| crate::jobs::print_name::stem(&path));
            Some(LocalCandidate {
                place: text(c.get("where")).unwrap_or_default(),
                size: c.get("size").and_then(Value::as_u64),
                library_id: text(c.get("library_id")),
                score: number(c.get("score")),
                scale: number(c.get("scale")).filter(|s| *s > 0.0),
                why: text(c.get("why")).unwrap_or_default(),
                path,
                name,
            })
        })
        .collect();
    let online = list("online")
        .iter()
        .filter_map(|o| {
            let url = text(o.get("url")).filter(|u| browser_url_ok(u))?;
            Some(OnlineResult {
                site: text(o.get("site")).unwrap_or_default(),
                title: text(o.get("title")).unwrap_or_else(|| url.clone()),
                designer: text(o.get("designer")),
                picture_url: text(o.get("picture_url")).filter(|p| p.starts_with("/v1/")),
                url,
            })
        })
        .collect();
    // `searched` is a list of words in some hubs and a single sentence in others: both are said.
    let searched = match v.get("searched") {
        Some(Value::Array(a)) => a.iter().filter_map(|x| text(Some(x))).collect(),
        Some(Value::String(s)) if !s.trim().is_empty() => vec![s.trim().to_string()],
        _ => Vec::new(),
    };
    FoundOriginal {
        query: text(v.get("query")).unwrap_or_default(),
        local,
        online,
        online_note: text(v.get("online_note")),
        shape_note: text(v.get("shape_note")),
        printed_size_mm: v
            .get("printed_size_mm")
            .and_then(Value::as_array)
            .map(|a| a.iter().filter_map(|x| x.as_f64()).collect::<Vec<_>>())
            .filter(|a| !a.is_empty()),
        searched,
    }
}

/// A web address this app will hand to the system browser: http or https, one line, no spaces. Nothing else (a `file:`
/// or an app-scheme address from a web page is not something a search result should be able to launch).
pub fn browser_url_ok(url: &str) -> bool {
    let lower = url.to_ascii_lowercase();
    (lower.starts_with("https://") || lower.starts_with("http://"))
        && url.len() > 8
        && url.len() <= 2048
        && !url.chars().any(|c| c.is_whitespace() || c.is_control())
}

/// The body of `POST /v1/print-files/link`. A Library id wins over a path (the hub already knows that file); the scale is
/// sent only when the hub offered one, so a pick never invents a size.
pub fn link_body(printer_id: &str, file: &str, path: Option<&str>, library_id: Option<&str>, scale: Option<f64>) -> Result<Value, String> {
    let mut b = serde_json::json!({"printer": printer_id, "file": file});
    match (library_id.filter(|s| !s.is_empty()), path.filter(|s| !s.is_empty())) {
        (Some(id), _) => b["library_id"] = id.into(),
        (None, Some(p)) => b["path"] = p.into(),
        (None, None) => return Err("Choose a model to link.".to_string()),
    }
    if let Some(s) = scale.filter(|s| s.is_finite() && *s > 0.0) {
        b["scale"] = s.into();
    }
    Ok(b)
}

/// The slicer settings of a G-code, as the hub reads them out of the file, in the order of the keys. A value that is
/// not text or a number is shown as the hub's JSON for it.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SettingsView {
    pub rows: Vec<(String, String)>,
    pub count: usize,
}

pub fn parse_settings(v: &Value) -> SettingsView {
    let mut rows: Vec<(String, String)> = v
        .get("settings")
        .and_then(Value::as_object)
        .map(|o| {
            o.iter()
                .map(|(k, val)| {
                    let shown = match val {
                        Value::String(s) => s.clone(),
                        other => other.to_string(),
                    };
                    (k.clone(), shown)
                })
                .collect()
        })
        .unwrap_or_default();
    rows.sort_by(|a, b| a.0.cmp(&b.0));
    let count = rows.len();
    SettingsView { rows, count }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    // MUTATION: make `parse_found` keep a candidate with no path (drop the `?` on path) -> the candidate with no path is listed, red.
    // MUTATION: read "where" from the wrong key -> `place` is empty, red.
    #[test]
    fn the_hubs_answer_is_read_candidates_first_and_a_pathless_one_is_dropped() {
        let v = json!({
            "query": "dragon wing",
            "local": [
                {"path": "/lib/Dragon_Wing.3mf", "name": "Dragon_Wing.3mf", "where": "Your Library", "size": 1200, "modified": "2026-10-01",
                 "library_id": "m1", "score": 7.5, "scale": 0.6, "why": "Same shape at 60%."},
                {"name": "no path", "where": "Downloads"}
            ],
            "online": [
                {"site": "makerworld", "title": "Dragon Wing", "url": "https://makerworld.com/en/models/1", "thumb_url": "https://x/y.jpg", "designer": "Ann", "picture_url": "/v1/print-files/online-picture/0123456789abcdef01234567"},
                {"site": "printables", "title": "No address", "url": null},
                {"site": "printables", "title": "Bad scheme", "url": "file:///etc/passwd"}
            ],
            "online_note": "Printables could not be searched (timeout).", "shape_note": "Matched by shape.",
            "printed_size_mm": [50.0, 40.0, 12.5], "searched": ["Your Library", "Downloads"]
        });
        let f = parse_found(&v);
        assert_eq!(f.query, "dragon wing");
        assert_eq!(f.local.len(), 1);
        let c = &f.local[0];
        assert_eq!((c.place.as_str(), c.library_id.as_deref(), c.scale, c.size), ("Your Library", Some("m1"), Some(0.6), Some(1200)));
        assert_eq!(f.online.len(), 1, "an entry with no address, or an address that is not a web page, cannot be opened");
        assert_eq!(f.online[0].designer.as_deref(), Some("Ann"));
        assert_eq!(f.online_note.as_deref(), Some("Printables could not be searched (timeout)."));
        assert_eq!(f.printed_size_mm, Some(vec![50.0, 40.0, 12.5]));
        assert_eq!(f.searched, vec!["Your Library".to_string(), "Downloads".to_string()]);
        // The wire the screen reads: `where`, camelCase everywhere else.
        let out = serde_json::to_value(&f).unwrap();
        assert_eq!(out["local"][0]["where"], "Your Library");
        assert_eq!(out["local"][0]["libraryId"], "m1");
        assert!(out.get("onlineNote").is_some());
    }

    #[test]
    fn an_empty_or_odd_answer_is_an_empty_list_not_a_failure() {
        let f = parse_found(&json!({}));
        assert!(f.local.is_empty() && f.online.is_empty() && f.query.is_empty() && f.searched.is_empty());
        let f = parse_found(&json!({"searched": "Library and Downloads", "local": "x", "scale": "y"}));
        assert_eq!(f.searched, vec!["Library and Downloads".to_string()]);
        assert!(f.local.is_empty());
    }

    // MUTATION: allow any scheme in browser_url_ok -> file:/javascript: cases pass, red.
    #[test]
    fn only_web_pages_open_in_the_browser() {
        assert!(browser_url_ok("https://makerworld.com/en/models/1"));
        assert!(browser_url_ok("http://example.com/a?b=c"));
        for bad in ["file:///etc/passwd", "javascript:alert(1)", "https://a b", "https://", "", "ftp://x.y/z", "https://x.y/\nz"] {
            assert!(!browser_url_ok(bad), "{bad:?}");
        }
    }

    // MUTATION: always send path (drop the library_id preference) or always send scale (even None/0) -> red.
    #[test]
    fn the_link_names_one_model_and_carries_the_scale_only_when_there_is_one() {
        let b = link_body("sv08", "W.gcode", Some("/p/W.3mf"), Some("m1"), Some(0.6)).unwrap();
        assert_eq!(b, json!({"printer": "sv08", "file": "W.gcode", "library_id": "m1", "scale": 0.6}));
        let b = link_body("sv08", "W.gcode", Some("/p/W.3mf"), None, None).unwrap();
        assert_eq!(b, json!({"printer": "sv08", "file": "W.gcode", "path": "/p/W.3mf"}));
        assert!(link_body("sv08", "W.gcode", None, Some(""), None).is_err());
        assert!(link_body("sv08", "W.gcode", Some("/p"), None, Some(0.0)).unwrap().get("scale").is_none());
    }

    #[test]
    fn the_settings_are_sorted_and_every_value_is_said() {
        let s = parse_settings(&json!({"settings": {"layer_height": "0.2", "wall_loops": 3, "enable_support": false}, "count": 3}));
        assert_eq!(s.count, 3);
        assert_eq!(s.rows[0], ("enable_support".to_string(), "false".to_string()));
        assert_eq!(s.rows[2], ("wall_loops".to_string(), "3".to_string()));
        assert_eq!(parse_settings(&json!({})).count, 0);
    }
}

#[cfg(test)]
mod online_picture_tests {
    use super::*;
    use serde_json::json;

    /// MUTATION: drop `picture_url` from `OnlineResult` parsing, or accept an outside address.
    #[test]
    fn an_online_result_keeps_only_a_hub_picture_address() {
        let v = json!({"query": "x", "local": [], "online": [
            {"site": "makerworld", "title": "A", "url": "https://makerworld.com/m/1", "picture_url": "/v1/print-files/online-picture/abc"},
            {"site": "printables", "title": "B", "url": "https://printables.com/m/2", "picture_url": "https://evil.example/x.png"}]});
        let f = parse_found(&v);
        assert_eq!(f.online[0].picture_url.as_deref(), Some("/v1/print-files/online-picture/abc"));
        assert_eq!(f.online[1].picture_url, None);
    }
}
