//! The Tauri commands for NAMED QUEUES and LISTS. Each is one request to the hub (or two, where it has to read first to
//! know what to send) and returns the screen's data, shaped in `queue.rs` / `lists.rs`.
//!
//! NOTHING IN THIS FILE STARTS A PRINT. The only route that starts one, `POST /v1/queue/{id}/start`, is reached from
//! `queue_start_entry` in `lib.rs` and nowhere else; `Hub::new_route` refuses a path containing `/start`. Every command
//! here changes the hub's own lists (add, rename, move, reorder, delete), and the hub answers a refusal in its own
//! `reason` and `fix`, quoted as it came.

use serde::{Deserialize, Serialize};

use crate::hub::named::{ListSource, QueueSource};
use crate::hub::HubError;
use crate::{lists, queue, with_hub, AppState};

async fn names(h: &crate::hub::Hub) -> Result<Vec<(String, String)>, String> {
    match h.printers().await {
        Ok(p) => Ok(p.into_iter().map(|p| (p.id, p.name)).collect()),
        Err(HubError::NotPaired) => Err("not paired".to_string()),
        Err(e) => Err(e.to_string()),
    }
}

async fn shaped(h: &crate::hub::Hub, snapshot: serde_json::Value) -> Result<queue::QueueView, HubError> {
    let printers = match h.printers().await {
        Ok(p) => Ok(p.into_iter().map(|p| (p.id, p.name)).collect()),
        Err(HubError::NotPaired) => return Err(HubError::NotPaired),
        Err(e) => Err(e.to_string()),
    };
    queue::build(&snapshot, printers).map_err(HubError::Other)
}

// ----------------------------------------------------------------------------------- queues

/// Drag a job onto another job of the SAME queue: it takes that job's place. The other queues keep theirs.
pub async fn queue_move_entry_to_in(state: &AppState, entry_id: &str, target_id: &str) -> Result<queue::QueueView, String> {
    let (id, target) = (entry_id.to_string(), target_id.to_string());
    with_hub(state, move |h| {
        let (id, target) = (id.clone(), target.clone());
        async move {
            let snap = h.queue().await?;
            let (qid, order) = queue::queue_and_order(&snap, &id);
            let snap = match queue::moved_to(&order, &id, &target) {
                Some(new) => h.queue_reorder_in(qid.as_deref(), &new).await?,
                None => snap,
            };
            shaped(&h, snap).await
        }
    })
    .await
}

/// Move a job to another of his queues (it goes last there) and/or rename it. The hub says `422` when none of that
/// queue's printers could print the file, before anything moves.
pub async fn queue_edit_entry_in(state: &AppState, entry_id: &str, queue: Option<&str>, name: Option<&str>) -> Result<queue::QueueView, String> {
    let (id, q, n) = (entry_id.to_string(), queue.map(str::to_string), name.map(str::to_string));
    with_hub(state, move |h| {
        let (id, q, n) = (id.clone(), q.clone(), n.clone());
        async move {
            let snap = h.queue_edit(&id, q.as_deref(), n.as_deref()).await?;
            shaped(&h, snap).await
        }
    })
    .await
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub struct QueueLinks {
    pub all: bool,
    pub printers: Vec<String>,
}

pub async fn queues_create_in(state: &AppState, name: &str, links: &QueueLinks) -> Result<queue::QueueView, String> {
    let (n, l) = (name.to_string(), links.clone());
    with_hub(state, move |h| {
        let (n, l) = (n.clone(), l.clone());
        async move {
            let snap = h.queues_create(&n, l.all, &l.printers).await?;
            shaped(&h, snap).await
        }
    })
    .await
}

pub async fn queues_edit_in(state: &AppState, id: &str, name: Option<&str>, links: Option<QueueLinks>) -> Result<queue::QueueView, String> {
    let (id, n) = (id.to_string(), name.map(str::to_string));
    with_hub(state, move |h| {
        let (id, n, l) = (id.clone(), n.clone(), links.clone());
        async move {
            let snap = h.queues_edit(&id, n.as_deref(), l.map(|l| (l.all, l.printers))).await?;
            shaped(&h, snap).await
        }
    })
    .await
}

/// A queue with jobs in it is refused (409, in the hub's words) unless `move_to` says where they go. No file is deleted.
pub async fn queues_delete_in(state: &AppState, id: &str, move_to: Option<&str>) -> Result<queue::QueueView, String> {
    let (id, m) = (id.to_string(), move_to.map(str::to_string));
    with_hub(state, move |h| {
        let (id, m) = (id.clone(), m.clone());
        async move {
            let snap = h.queues_delete(&id, m.as_deref()).await?;
            shaped(&h, snap).await
        }
    })
    .await
}

/// Move a queue one place up or down his order (his order is the priority a free printer is offered jobs in).
pub async fn queues_move_in(state: &AppState, id: &str, up: bool) -> Result<queue::QueueView, String> {
    let id = id.to_string();
    with_hub(state, move |h| {
        let id = id.clone();
        async move {
            let snap = h.queue().await?;
            let order: Vec<String> = snap["queues"].as_array().map(|a| a.iter().filter_map(|q| q["id"].as_str().map(str::to_string)).collect()).unwrap_or_default();
            let snap = match queue::moved(&order, &id, up) {
                Some(new) => h.queues_order(&new).await?,
                None => snap,
            };
            shaped(&h, snap).await
        }
    })
    .await
}

/// The queues he can add to. An older hub has none, and the error is "update the hub".
pub async fn queue_choices_in(state: &AppState) -> Result<Vec<queue::QueueChoice>, String> {
    with_hub(state, |h| async move {
        let snap = h.queue().await?;
        let printers = names(&h).await.unwrap_or_default();
        queue::choices(&snap, &printers).map_err(HubError::Other)
    })
    .await
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Added {
    pub text: String,
}

/// "Add to queue" from anywhere. Puts a row in a queue and starts nothing.
pub async fn queue_add_item_in(state: &AppState, source: QueueSource) -> Result<Added, String> {
    with_hub(state, move |h| {
        let s = source.clone();
        async move {
            let entry = h.queue_add_item(&s).await?;
            let name = entry["name"].as_str().filter(|n| !n.is_empty()).map(str::to_string).or_else(|| s.name.clone()).or_else(|| s.title.clone()).unwrap_or_else(|| "It".to_string());
            let qname = match (&s.queue, h.queue().await) {
                (Some(q), Ok(snap)) => snap["queues"].as_array().and_then(|a| a.iter().find(|x| x["id"] == q.as_str())).and_then(|x| x["name"].as_str()).map(str::to_string),
                _ => None,
            };
            Ok(Added { text: match qname {
                Some(q) => format!("Added {name} to {q}."),
                None => format!("Added {name} to your queue."),
            } })
        }
    })
    .await
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct NextUp {
    pub printer_id: String,
    pub name: String,
}

/// The Printers cards' "Next up" line: what the hub's forecast says each printer will take next. A READ.
pub async fn queue_next_up_in(state: &AppState) -> Result<Vec<NextUp>, String> {
    with_hub(state, |h| async move {
        let snap = h.queue().await?;
        Ok(queue::next_up(&snap).into_iter().map(|(printer_id, name)| NextUp { printer_id, name }).collect())
    })
    .await
}

// ----------------------------------------------------------------------------------- lists

pub async fn lists_view_in(state: &AppState) -> Result<lists::ListsView, String> {
    with_hub(state, |h| async move { lists::shape(&h.lists().await?).map_err(HubError::Other) }).await
}

pub async fn lists_create_in(state: &AppState, name: &str) -> Result<lists::ListsView, String> {
    let n = name.to_string();
    with_hub(state, move |h| {
        let n = n.clone();
        async move { lists::shape(&h.lists_create(&n).await?).map_err(HubError::Other) }
    })
    .await
}

pub async fn lists_rename_in(state: &AppState, id: &str, name: &str) -> Result<lists::ListsView, String> {
    let (i, n) = (id.to_string(), name.to_string());
    with_hub(state, move |h| {
        let (i, n) = (i.clone(), n.clone());
        async move { lists::shape(&h.lists_rename(&i, &n).await?).map_err(HubError::Other) }
    })
    .await
}

pub async fn lists_delete_in(state: &AppState, id: &str) -> Result<lists::ListsView, String> {
    let i = id.to_string();
    with_hub(state, move |h| {
        let i = i.clone();
        async move { lists::shape(&h.lists_delete(&i).await?).map_err(HubError::Other) }
    })
    .await
}

pub async fn lists_move_in(state: &AppState, id: &str, up: bool) -> Result<lists::ListsView, String> {
    let i = id.to_string();
    with_hub(state, move |h| {
        let i = i.clone();
        async move {
            let doc = h.lists().await?;
            let order: Vec<String> = doc["lists"].as_array().map(|a| a.iter().filter_map(|l| l["id"].as_str().map(str::to_string)).collect()).unwrap_or_default();
            let doc = match queue::moved(&order, &i, up) {
                Some(new) => h.lists_order(&new).await?,
                None => doc,
            };
            lists::shape(&doc).map_err(HubError::Other)
        }
    })
    .await
}

/// "Add to list" from anywhere. A model or link already on that list answers `created: false` and is said so.
pub async fn lists_add_item_in(state: &AppState, list_id: &str, source: ListSource) -> Result<lists::ListsView, String> {
    let l = list_id.to_string();
    with_hub(state, move |h| {
        let (l, s) = (l.clone(), source.clone());
        async move { lists::shape_after_add(&h.lists_add_item(&l, &s).await?, &l).map_err(HubError::Other) }
    })
    .await
}

pub async fn lists_remove_item_in(state: &AppState, list_id: &str, item_id: &str) -> Result<lists::ListsView, String> {
    let (l, i) = (list_id.to_string(), item_id.to_string());
    with_hub(state, move |h| {
        let (l, i) = (l.clone(), i.clone());
        async move { lists::shape(&h.lists_remove_item(&l, &i).await?).map_err(HubError::Other) }
    })
    .await
}

pub async fn lists_move_item_to_list_in(state: &AppState, list_id: &str, item_id: &str, to: &str) -> Result<lists::ListsView, String> {
    let (l, i, t) = (list_id.to_string(), item_id.to_string(), to.to_string());
    with_hub(state, move |h| {
        let (l, i, t) = (l.clone(), i.clone(), t.clone());
        async move { lists::shape(&h.lists_move_item(&l, &i, &t).await?).map_err(HubError::Other) }
    })
    .await
}

pub async fn lists_reorder_item_in(state: &AppState, list_id: &str, item_id: &str, up: Option<bool>, target_id: Option<&str>) -> Result<lists::ListsView, String> {
    let (l, i, t0) = (list_id.to_string(), item_id.to_string(), target_id.map(str::to_string));
    with_hub(state, move |h| {
        let (l, i, t) = (l.clone(), i.clone(), t0.clone());
        async move {
            let doc = h.lists().await?;
            let order = lists::item_order(&doc, &l);
            let new = match (&t, up) {
                (Some(t), _) => queue::moved_to(&order, &i, t),
                (None, Some(u)) => queue::moved(&order, &i, u),
                _ => None,
            };
            let doc = match new {
                Some(n) => h.lists_order_items(&l, &n).await?,
                None => doc,
            };
            lists::shape(&doc).map_err(HubError::Other)
        }
    })
    .await
}

/// "Queue this": the item's model (or link) becomes a row in a queue. The item stays on the list. Starts nothing.
pub async fn lists_queue_item_in(state: &AppState, list_id: &str, item_id: &str, queue: Option<&str>) -> Result<Added, String> {
    let (l, i, q) = (list_id.to_string(), item_id.to_string(), queue.map(str::to_string));
    let source = with_hub(state, move |h| {
        let (l, i, q) = (l.clone(), i.clone(), q.clone());
        async move {
            let doc = h.lists().await?;
            lists::queue_source(&doc, &l, &i, q.as_deref()).map_err(HubError::Other)
        }
    })
    .await?;
    queue_add_item_in(state, source).await
}
