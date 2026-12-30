//! The hub's NAMED QUEUES and LISTS routes (docs/HUB-API-CONTRACT.md, "Named queues, adding from anywhere, the plan" and
//! "Lists"). Request bodies are their own pure functions so a test asserts on the REAL thing, and `Hub::new_route` is the
//! one door every one of these calls goes through.
//!
//! NOTHING HERE STARTS A PRINT. Every route used is a change to the hub's own lists: add, rename, move, reorder, delete.
//! `POST /v1/queue/{id}/start` is not in this file, and `Hub::new_route` refuses to be pointed at it.
//!
//! AN OLDER HUB. An older hub has none of these routes. aiohttp answers an unknown route 404 (or 405) with NO `{reason}`;
//! a hub that knows the route and has no such queue answers 404 WITH a reason. The first is "update the hub" (said, never
//! drawn as an empty list); the second is the hub's own sentence, passed on.

use serde::Deserialize;
use serde_json::{json, Value};

use super::{encode_query_value, refusal, Hub, HubError};

/// Said when the hub does not have the route at all. The same words wherever it is shown.
pub const UPDATE_THE_HUB: &str = "Your hub is older than this version of PrinterPilot and does not have named queues and lists yet. Update the hub on your hub computer, then try again.";

/// Something to put in a queue. Exactly one of `library_id`, `printer_file`, `url` is set.
#[derive(Debug, Clone, Default, Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub struct QueueSource {
    /// One of his queues. Absent = the hub's own default (All printers).
    pub queue: Option<String>,
    pub library_id: Option<String>,
    pub printer_file: Option<PrinterFileRef>,
    pub url: Option<String>,
    pub title: Option<String>,
    pub thumbnail_url: Option<String>,
    pub name: Option<String>,
    /// A G-code file in the PrinterPilot folder on the hub's Mac (review gap 14: "add a folder file to a queue"), with the
    /// printer it was sliced for, which the customer said. The hub checks the two against each other.
    pub path: Option<String>,
    pub prepared_for: Option<String>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub struct PrinterFileRef {
    pub printer: String,
    pub path: String,
}

fn nonempty(s: &Option<String>) -> Option<&str> {
    s.as_deref().map(str::trim).filter(|s| !s.is_empty())
}

/// The body of `POST /v1/queue` for a Library model, a file on a printer, a site link, or a G-code file in the folder.
/// `Err` is a sentence for the screen, and nothing is sent.
pub fn queue_item_body(s: &QueueSource) -> Result<Value, String> {
    let sources = [nonempty(&s.library_id).is_some(), s.printer_file.is_some(), nonempty(&s.url).is_some(), nonempty(&s.path).is_some()];
    if sources.iter().filter(|b| **b).count() != 1 {
        return Err("Pick one thing to add: a model, a file on a printer, or a link.".to_string());
    }
    let mut b = serde_json::Map::new();
    if let Some(p) = nonempty(&s.path) {
        // The hub refuses a G-code queued for a printer it was not made for, so it must be told; the app never guesses.
        let Some(made_for) = nonempty(&s.prepared_for) else {
            return Err("First say which printer this file was sliced for.".to_string());
        };
        b.insert("path".into(), json!(p));
        b.insert("prepared_for".into(), json!(made_for));
    }
    if let Some(id) = nonempty(&s.library_id) {
        b.insert("library_id".into(), json!(id));
    }
    if let Some(f) = &s.printer_file {
        if f.printer.is_empty() || f.path.is_empty() {
            return Err("That file on the printer has no name or no printer.".to_string());
        }
        b.insert("printer_file".into(), json!({ "printer": f.printer, "path": f.path }));
    }
    if let Some(u) = nonempty(&s.url) {
        b.insert("url".into(), json!(u));
        if let Some(t) = nonempty(&s.title) {
            b.insert("title".into(), json!(t));
        }
        if let Some(t) = nonempty(&s.thumbnail_url) {
            b.insert("thumbnail_url".into(), json!(t));
        }
    }
    if let Some(q) = nonempty(&s.queue) {
        b.insert("queue".into(), json!(q));
    }
    if let Some(n) = nonempty(&s.name) {
        b.insert("name".into(), json!(n));
    }
    Ok(Value::Object(b))
}

/// The body of `POST /v1/queue` for a file Make just prepared. `replaces` puts it in the place and queue of the model
/// row it was prepared from; absent, it is a plain add, exactly as before.
pub fn queue_adapt_body(adapt_job: &str, replaces: Option<&str>, queue: Option<&str>) -> Value {
    let mut b = json!({ "adapt_job": adapt_job });
    if let Some(q) = queue.map(str::trim).filter(|q| !q.is_empty()) {
        b["queue"] = json!(q);
    }
    if let Some(r) = replaces.map(str::trim).filter(|r| !r.is_empty()) {
        b["replaces"] = json!(r);
    }
    b
}

/// `PATCH /v1/queue/{id}`: move to another queue and/or rename. Nothing to change is an error, not an empty PATCH.
pub fn queue_edit_body(queue: Option<&str>, name: Option<&str>) -> Result<Value, String> {
    let mut b = serde_json::Map::new();
    if let Some(q) = queue.filter(|q| !q.is_empty()) {
        b.insert("queue".into(), json!(q));
    }
    if let Some(n) = name.map(str::trim).filter(|n| !n.is_empty()) {
        b.insert("name".into(), json!(n));
    }
    if b.is_empty() {
        return Err("Say which queue to move it to, or what to call it.".to_string());
    }
    Ok(Value::Object(b))
}

/// `PUT /v1/queue/order`. With a `queue`, exactly that queue's ids; without, the older whole-list form.
pub fn queue_order_body(queue: Option<&str>, order: &[String]) -> Value {
    match queue.filter(|q| !q.is_empty()) {
        Some(q) => json!({ "queue": q, "order": order }),
        None => json!({ "order": order }),
    }
}

/// `printers` for a queue: the string `"all"` or a list of printer ids.
pub fn links_value(all: bool, printers: &[String]) -> Value {
    if all {
        json!("all")
    } else {
        json!(printers)
    }
}

pub fn queues_create_body(name: &str, all: bool, printers: &[String]) -> Result<Value, String> {
    let name = name.trim();
    if name.is_empty() {
        return Err("A queue needs a name.".to_string());
    }
    Ok(json!({ "name": name, "printers": links_value(all, printers) }))
}

/// `PATCH /v1/queues/{id}`. `links` is `Some((all, ids))` only when the printers are being changed.
pub fn queues_edit_body(name: Option<&str>, links: Option<(bool, Vec<String>)>) -> Result<Value, String> {
    let mut b = serde_json::Map::new();
    if let Some(n) = name {
        if n.trim().is_empty() {
            return Err("A queue needs a name.".to_string());
        }
        b.insert("name".into(), json!(n.trim()));
    }
    if let Some((all, ids)) = links {
        b.insert("printers".into(), links_value(all, &ids));
    }
    if b.is_empty() {
        return Err("Nothing to change.".to_string());
    }
    Ok(Value::Object(b))
}

pub fn queues_delete_path(id: &str, move_to: Option<&str>) -> String {
    let base = format!("/v1/queues/{}", encode_query_value(id));
    match move_to.filter(|m| !m.is_empty()) {
        Some(m) => format!("{base}?move_to={}", encode_query_value(m)),
        None => base,
    }
}

/// Something to put on a list. Exactly one of `library_id`, `url`.
#[derive(Debug, Clone, Default, Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub struct ListSource {
    pub library_id: Option<String>,
    pub url: Option<String>,
    pub title: Option<String>,
    pub thumbnail_url: Option<String>,
}

pub fn list_item_body(s: &ListSource) -> Result<Value, String> {
    match (nonempty(&s.library_id), nonempty(&s.url)) {
        (Some(id), None) => Ok(json!({ "library_id": id })),
        (None, Some(u)) => {
            let mut b = json!({ "url": u });
            if let Some(t) = nonempty(&s.title) {
                b["title"] = json!(t);
            }
            if let Some(t) = nonempty(&s.thumbnail_url) {
                b["thumbnail_url"] = json!(t);
            }
            Ok(b)
        }
        _ => Err("Pick one thing to add: a model or a link.".to_string()),
    }
}

pub fn name_body(name: &str) -> Result<Value, String> {
    let n = name.trim();
    if n.is_empty() {
        return Err("A list needs a name.".to_string());
    }
    Ok(json!({ "name": n }))
}

/// What a non-2xx answer from one of these routes means: an older hub (no such route, no reason given) or the hub's
/// own refusal.
pub fn new_route_refusal(status: u16, body: &[u8]) -> HubError {
    let said_why = serde_json::from_slice::<Value>(body).ok().map_or(false, |v| v.get("reason").is_some());
    if matches!(status, 404 | 405) && !said_why {
        return HubError::Other(UPDATE_THE_HUB.to_string());
    }
    refusal(status, body)
}

impl Hub {
    /// THE ONE DOOR for the routes in this file. 401 is `NotPaired`; a 404/405 with no `{reason}` is an older hub
    /// (`UPDATE_THE_HUB`); any other refusal is the hub's own `reason` and `fix`. Starting a print is refused here by
    /// path, so this door cannot be turned into one.
    async fn new_route(&self, method: &str, path: &str, body: Option<&Value>) -> Result<Value, HubError> {
        if path.contains("/start") {
            return Err(HubError::Other("This door does not start prints.".to_string()));
        }
        let raw = self.send(method, path, body).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        if !(200..300).contains(&raw.status) {
            return Err(new_route_refusal(raw.status, &raw.body));
        }
        if raw.body.is_empty() {
            return Ok(Value::Null);
        }
        serde_json::from_slice(&raw.body).map_err(|_| HubError::Other("The hub's answer could not be read. Try again in a moment.".to_string()))
    }

    /// `POST /v1/queue` for something other than a file path. Starts nothing.
    pub async fn queue_add_item(&self, s: &QueueSource) -> Result<Value, HubError> {
        let body = queue_item_body(s).map_err(HubError::Other)?;
        self.new_route("POST", "/v1/queue", Some(&body)).await
    }

    /// `PATCH /v1/queue/{id}`: move or rename. Returns the whole view.
    pub async fn queue_edit(&self, id: &str, queue: Option<&str>, name: Option<&str>) -> Result<Value, HubError> {
        let body = queue_edit_body(queue, name).map_err(HubError::Other)?;
        self.new_route("PATCH", &format!("/v1/queue/{}", encode_query_value(id)), Some(&body)).await
    }

    /// `PUT /v1/queue/order`, scoped to one queue when `queue` is given.
    pub async fn queue_reorder_in(&self, queue: Option<&str>, order: &[String]) -> Result<Value, HubError> {
        self.new_route("PUT", "/v1/queue/order", Some(&queue_order_body(queue, order))).await
    }

    pub async fn queues_create(&self, name: &str, all: bool, printers: &[String]) -> Result<Value, HubError> {
        let body = queues_create_body(name, all, printers).map_err(HubError::Other)?;
        self.new_route("POST", "/v1/queues", Some(&body)).await
    }

    pub async fn queues_edit(&self, id: &str, name: Option<&str>, links: Option<(bool, Vec<String>)>) -> Result<Value, HubError> {
        let body = queues_edit_body(name, links).map_err(HubError::Other)?;
        self.new_route("PATCH", &format!("/v1/queues/{}", encode_query_value(id)), Some(&body)).await
    }

    pub async fn queues_delete(&self, id: &str, move_to: Option<&str>) -> Result<Value, HubError> {
        self.new_route("DELETE", &queues_delete_path(id, move_to), None).await
    }

    pub async fn queues_order(&self, order: &[String]) -> Result<Value, HubError> {
        self.new_route("PUT", "/v1/queues/order", Some(&json!({ "order": order }))).await
    }

    // ---- lists
    pub async fn lists(&self) -> Result<Value, HubError> {
        self.new_route("GET", "/v1/lists", None).await
    }

    pub async fn lists_create(&self, name: &str) -> Result<Value, HubError> {
        let body = name_body(name).map_err(HubError::Other)?;
        self.new_route("POST", "/v1/lists", Some(&body)).await
    }

    pub async fn lists_rename(&self, id: &str, name: &str) -> Result<Value, HubError> {
        let body = name_body(name).map_err(HubError::Other)?;
        self.new_route("PATCH", &format!("/v1/lists/{}", encode_query_value(id)), Some(&body)).await
    }

    pub async fn lists_delete(&self, id: &str) -> Result<Value, HubError> {
        self.new_route("DELETE", &format!("/v1/lists/{}", encode_query_value(id)), None).await
    }

    pub async fn lists_order(&self, order: &[String]) -> Result<Value, HubError> {
        self.new_route("PUT", "/v1/lists/order", Some(&json!({ "order": order }))).await
    }

    pub async fn lists_add_item(&self, list: &str, s: &ListSource) -> Result<Value, HubError> {
        let body = list_item_body(s).map_err(HubError::Other)?;
        self.new_route("POST", &format!("/v1/lists/{}/items", encode_query_value(list)), Some(&body)).await
    }

    pub async fn lists_remove_item(&self, list: &str, item: &str) -> Result<Value, HubError> {
        self.new_route("DELETE", &format!("/v1/lists/{}/items/{}", encode_query_value(list), encode_query_value(item)), None).await
    }

    pub async fn lists_move_item(&self, list: &str, item: &str, to: &str) -> Result<Value, HubError> {
        self.new_route(
            "PATCH",
            &format!("/v1/lists/{}/items/{}", encode_query_value(list), encode_query_value(item)),
            Some(&json!({ "list": to })),
        )
        .await
    }

    pub async fn lists_order_items(&self, list: &str, order: &[String]) -> Result<Value, HubError> {
        self.new_route("PUT", &format!("/v1/lists/{}/items/order", encode_query_value(list)), Some(&json!({ "order": order }))).await
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn src() -> QueueSource {
        QueueSource::default()
    }

    // MUTATION: (a) drop the `queue` insert in queue_item_body -> the "to a named queue" assertions fail; (b) change the
    // `!= 1` source count check to `== 0` -> `two_sources_...` fails. Both run and restored.
    #[test]
    fn a_library_model_goes_to_the_named_queue_and_carries_nothing_else() {
        let b = queue_item_body(&QueueSource { library_id: Some("lib1".into()), queue: Some("q9".into()), ..src() }).unwrap();
        assert_eq!(b, json!({ "library_id": "lib1", "queue": "q9" }));
    }

    #[test]
    fn a_file_on_a_printer_is_sent_as_printer_and_path_and_never_as_a_library_id() {
        let b = queue_item_body(&QueueSource {
            printer_file: Some(PrinterFileRef { printer: "sv08".into(), path: "gcodes/Owl.gcode".into() }),
            ..src()
        })
        .unwrap();
        assert_eq!(b, json!({ "printer_file": { "printer": "sv08", "path": "gcodes/Owl.gcode" } }));
    }

    #[test]
    fn a_link_carries_its_title_and_thumbnail_and_a_model_does_not() {
        let b = queue_item_body(&QueueSource {
            url: Some("https://makerworld.com/en/models/1".into()),
            title: Some("Dragon".into()),
            thumbnail_url: Some("https://x/y.jpg".into()),
            queue: Some("q1".into()),
            ..src()
        })
        .unwrap();
        assert_eq!(b, json!({ "url": "https://makerworld.com/en/models/1", "title": "Dragon", "thumbnail_url": "https://x/y.jpg", "queue": "q1" }));
        let m = queue_item_body(&QueueSource { library_id: Some("l".into()), title: Some("ignored".into()), ..src() }).unwrap();
        assert!(m.get("title").is_none(), "a title only rides with a link");
    }

    // MUTATION: dropping `prepared_for` from the body (or not requiring it) -> this fails.
    #[test]
    fn a_folder_gcode_goes_with_the_printer_it_was_sliced_for_and_never_without_it() {
        let b = queue_item_body(&QueueSource {
            path: Some("/Users/x/PrinterPilot/Tree_SV08Max.gcode".into()),
            prepared_for: Some("sv08".into()),
            queue: Some("q2".into()),
            name: Some("Tree".into()),
            ..src()
        })
        .unwrap();
        assert_eq!(b, json!({ "path": "/Users/x/PrinterPilot/Tree_SV08Max.gcode", "prepared_for": "sv08", "queue": "q2", "name": "Tree" }));
        let unsaid = queue_item_body(&QueueSource { path: Some("/p/a.gcode".into()), ..src() });
        assert_eq!(unsaid.unwrap_err(), "First say which printer this file was sliced for.");
        let two = QueueSource { path: Some("/p/a.gcode".into()), prepared_for: Some("sv08".into()), library_id: Some("l".into()), ..src() };
        assert!(queue_item_body(&two).is_err());
    }

    #[test]
    fn two_sources_or_none_is_a_sentence_and_not_a_request() {
        assert!(queue_item_body(&src()).is_err());
        let both = QueueSource { library_id: Some("l".into()), url: Some("https://x".into()), ..src() };
        assert!(queue_item_body(&both).is_err());
        let blank = QueueSource { library_id: Some("   ".into()), ..src() };
        assert!(queue_item_body(&blank).is_err());
    }

    // MUTATION: drop the `replaces` insert -> this fails; always insert it -> the "plain add" assertion fails.
    #[test]
    fn a_prepared_file_says_which_model_row_it_replaces_and_a_plain_add_says_nothing() {
        assert_eq!(queue_adapt_body("job1", Some("entry7"), None), json!({ "adapt_job": "job1", "replaces": "entry7" }));
        assert_eq!(queue_adapt_body("job1", None, None), json!({ "adapt_job": "job1" }));
        assert_eq!(queue_adapt_body("job1", Some("  "), None), json!({ "adapt_job": "job1" }));
        assert_eq!(queue_adapt_body("job1", None, Some("q2")), json!({ "adapt_job": "job1", "queue": "q2" }), "a chosen queue rides with the add");
    }

    #[test]
    fn editing_a_job_needs_something_to_change() {
        assert_eq!(queue_edit_body(Some("q2"), None).unwrap(), json!({ "queue": "q2" }));
        assert_eq!(queue_edit_body(None, Some(" New name ")).unwrap(), json!({ "name": "New name" }));
        assert!(queue_edit_body(None, None).is_err());
    }

    // MUTATION: drop the `queue` arm in queue_order_body -> the scoped assertion fails.
    #[test]
    fn a_reorder_names_its_queue_so_the_other_queues_keep_their_places() {
        let order = vec!["a".to_string(), "b".to_string()];
        assert_eq!(queue_order_body(Some("q1"), &order), json!({ "queue": "q1", "order": ["a", "b"] }));
        assert_eq!(queue_order_body(None, &order), json!({ "order": ["a", "b"] }), "the older whole-list form still works");
    }

    // MUTATION: make links_value ignore `all` -> the "all" assertion fails.
    #[test]
    fn a_queue_is_linked_to_all_printers_or_to_a_list_of_them() {
        assert_eq!(queues_create_body("Fast", true, &["x".into()]).unwrap(), json!({ "name": "Fast", "printers": "all" }));
        assert_eq!(queues_create_body(" Gifts ", false, &["sv08".into(), "u1".into()]).unwrap(), json!({ "name": "Gifts", "printers": ["sv08", "u1"] }));
        assert!(queues_create_body("  ", true, &[]).is_err());
        assert_eq!(queues_edit_body(None, Some((false, vec![]))).unwrap(), json!({ "printers": [] }), "unlinking every printer is a real edit");
        assert!(queues_edit_body(None, None).is_err());
    }

    // MUTATION: drop the move_to arm -> the second assertion fails.
    #[test]
    fn deleting_a_queue_with_jobs_names_where_they_go() {
        assert_eq!(queues_delete_path("q1", None), "/v1/queues/q1");
        assert_eq!(queues_delete_path("q1", Some("q 2")), "/v1/queues/q1?move_to=q%202");
        assert_eq!(queues_delete_path("q1", Some("")), "/v1/queues/q1");
    }

    #[test]
    fn a_list_item_is_a_model_or_a_link_and_never_both() {
        assert_eq!(list_item_body(&ListSource { library_id: Some("l1".into()), ..Default::default() }).unwrap(), json!({ "library_id": "l1" }));
        let link = ListSource { url: Some("https://printables.com/model/1".into()), title: Some("Vase".into()), thumbnail_url: Some("https://t/1.jpg".into()), ..Default::default() };
        assert_eq!(list_item_body(&link).unwrap(), json!({ "url": "https://printables.com/model/1", "title": "Vase", "thumbnail_url": "https://t/1.jpg" }));
        assert!(list_item_body(&ListSource::default()).is_err());
        assert!(list_item_body(&ListSource { library_id: Some("a".into()), url: Some("https://b".into()), ..Default::default() }).is_err());
        assert!(name_body("   ").is_err());
    }

    /// An older hub answers an unknown route 404 with no reason; a hub that knows the route and has no such queue says
    /// why. Only the first is "update the hub".
    // MUTATION: drop the `said_why` test (treat every 404 as an old hub) -> the second assertion fails.
    #[test]
    fn an_old_hub_is_told_apart_from_a_queue_that_does_not_exist() {
        let classify = |st: u16, body: &[u8]| new_route_refusal(st, body).to_string();
        assert_eq!(classify(404, b"404: Not Found"), UPDATE_THE_HUB);
        assert_eq!(classify(405, b""), UPDATE_THE_HUB);
        assert!(classify(404, br#"{"reason":"No such queue.","fix":"Pull down to refresh your queues."}"#).contains("No such queue."));
    }
}
