//! LISTS, in words: his own named collections of models to print one day ("To print", "Christmas", "Gifts").
//!
//! A port of what the phone does with `GET /v1/lists`. Every sentence about a list that the hub wrote (an item's title,
//! its detail, a refusal) is passed through as the hub wrote it; this file decides only the counts and the notices
//! ("Added to Christmas.", "Already on Christmas.") and shapes the rest for drawing.
//!
//! A LIST NEVER PRINTS. Nothing here starts, pauses or cancels anything and nothing reaches a printer: "Queue this" is
//! `POST /v1/queue` with the item's `library_id` or `url`, which puts a row in a queue and starts nothing. Deleting an
//! item or a list deletes no model and no file (the hub's rule, quoted in its contract).
//!
//! THREAT MODEL: ordinary mistakes (a double click, a stale screen, an older hub). Not a hub that lies.

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::hub::named::QueueSource;

#[derive(Debug, Default, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireLists {
    #[serde(default)]
    lists: Vec<WireList>,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireList {
    id: String,
    #[serde(default)]
    name: String,
    #[serde(default)]
    default: bool,
    #[serde(default)]
    items: Vec<WireItem>,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireItem {
    id: String,
    #[serde(default)]
    kind: String,
    #[serde(default)]
    title: String,
    #[serde(default)]
    detail: String,
    #[serde(default)]
    missing: bool,
    #[serde(default)]
    library_id: Option<String>,
    #[serde(default)]
    url: Option<String>,
    #[serde(default)]
    site: Option<String>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ItemView {
    pub id: String,
    /// "library" or "link".
    pub kind: String,
    pub title: String,
    pub detail: String,
    /// The model was removed from the Library. The row says so (the hub's `detail`) and "Queue this" is not offered.
    pub missing: bool,
    /// An address `Picture` can ask the hub for, or nothing (then the tile shows the kind).
    pub picture_address: Option<String>,
    pub library_id: Option<String>,
    pub url: Option<String>,
    pub site: Option<String>,
    pub can_queue: bool,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ListView {
    pub id: String,
    pub name: String,
    /// The default list ("To print") can be renamed and not deleted; no Delete button is offered for it.
    pub is_default: bool,
    pub count_text: String,
    pub items: Vec<ItemView>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ListsView {
    pub lists: Vec<ListView>,
    /// What just happened, when it is worth a line: "Added to Christmas." / "Already on Christmas."
    pub notice: Option<String>,
    /// The list a create just made, so the screen can open it.
    pub created: Option<String>,
}

pub fn count_text(n: usize) -> String {
    match n {
        0 => "Nothing on it yet".to_string(),
        1 => "1 item".to_string(),
        n => format!("{n} items"),
    }
}

/// The picture route for a list item, and nothing else: an address is only drawn if it is the hub's picture route.
fn picture_ok(a: &str) -> bool {
    crate::hub::picture_address_ok(a)
}

/// `GET /v1/lists/{list}/items/{item}/picture`: the model's own picture for a Library model (embedded, else the hub draws the
/// render), the site's cover for a link, and the hub's sentence when there is none. A MODEL RENDER FIRST, NEVER A CAMERA STILL
/// (the route has no camera in it). Built from the two ids and not taken from the wire, so an older hub that does not send
/// `picture_url` still gets its pictures, and nothing the wire says can point the tile at another route; an id with a character
/// that does not belong in a route draws no picture rather than a different one.
pub fn picture_address(list_id: &str, item_id: &str) -> Option<String> {
    Some(format!("/v1/lists/{list_id}/items/{item_id}/picture")).filter(|a| picture_ok(a))
}

pub fn shape(doc: &Value) -> Result<ListsView, String> {
    let w: WireLists = serde_json::from_value(doc.clone()).map_err(|_| "The hub's answer about your lists could not be read. Try again in a moment.".to_string())?;
    let lists = w
        .lists
        .iter()
        .map(|l| ListView {
            id: l.id.clone(),
            name: l.name.clone(),
            is_default: l.default,
            count_text: count_text(l.items.len()),
            items: l
                .items
                .iter()
                .map(|i| ItemView {
                    id: i.id.clone(),
                    kind: i.kind.clone(),
                    title: i.title.clone(),
                    detail: i.detail.clone(),
                    missing: i.missing,
                    picture_address: picture_address(&l.id, &i.id),
                    library_id: i.library_id.clone().filter(|s| !s.is_empty()),
                    url: i.url.clone().filter(|s| !s.is_empty()),
                    site: i.site.clone().filter(|s| !s.is_empty()),
                    can_queue: !i.missing,
                })
                .collect(),
        })
        .collect();
    // `created` is the new list's id on `POST /v1/lists` and a bool on `POST .../items`.
    let created = doc["created"].as_str().map(str::to_string);
    Ok(ListsView { lists, notice: None, created })
}

/// `shape`, then the one-line notice for an add: the hub says `created: false` when that thing was already on the list.
pub fn shape_after_add(doc: &Value, list_id: &str) -> Result<ListsView, String> {
    let mut v = shape(doc)?;
    let name = v.lists.iter().find(|l| l.id == list_id).map(|l| l.name.clone()).unwrap_or_else(|| "the list".to_string());
    v.notice = Some(if doc["created"].as_bool() == Some(false) { format!("Already on {name}.") } else { format!("Added to {name}.") });
    Ok(v)
}

/// What "Queue this" sends for one item. A model that has gone from the Library cannot be queued, and says why in the
/// hub's own words.
pub fn queue_source(doc: &Value, list_id: &str, item_id: &str, queue: Option<&str>) -> Result<QueueSource, String> {
    let w: WireLists = serde_json::from_value(doc.clone()).map_err(|_| "The hub's answer about your lists could not be read. Try again in a moment.".to_string())?;
    let item = w
        .lists
        .iter()
        .find(|l| l.id == list_id)
        .and_then(|l| l.items.iter().find(|i| i.id == item_id))
        .ok_or_else(|| "That item is not on the list any more. Reload your lists.".to_string())?;
    if item.missing {
        return Err(item.detail.clone());
    }
    let mut s = QueueSource { queue: queue.map(str::to_string), ..Default::default() };
    if item.kind == "link" {
        s.url = item.url.clone();
        s.title = Some(item.title.clone()).filter(|t| !t.is_empty());
    } else {
        s.library_id = item.library_id.clone();
    }
    Ok(s)
}

/// A list's item ids in order, for a drag.
pub fn item_order(doc: &Value, list_id: &str) -> Vec<String> {
    doc["lists"]
        .as_array()
        .and_then(|a| a.iter().find(|l| l["id"] == list_id))
        .and_then(|l| l["items"].as_array())
        .map(|a| a.iter().filter_map(|i| i["id"].as_str().map(str::to_string)).collect())
        .unwrap_or_default()
}

#[cfg(test)]
mod tests;
