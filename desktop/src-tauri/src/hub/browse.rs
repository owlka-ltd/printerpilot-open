//! The hub's FILE routes: browsing the hub's own computer, "Where should it live?", and the queue's "Add a file"
//! (docs/HUB-API-CONTRACT.md, "Files", "The PrinterPilot folder", "Queue"). Every request is a plain request with a plain
//! JSON answer, so every one of them works through the relay exactly as it does on the hub's own machine. NONE of them
//! carries a file: the hub already holds, or can read, what is being named (`make.rs IMPORT_NEEDS_DIRECT` is the one
//! route that must upload, and nothing here is it).
//!
//! BROWSING IS GETS. `files_places` and `files_list` are the only calls made while a customer is looking around. The
//! first write is `folder_open` (which only decides what choosing a file means, and notes it as opened), and the first
//! thing that changes anything is `folder_choose` (a move or a copy, only on the customer's answer) or `queue_post`.
//!
//! Every path comes FROM THE HUB (a place's `path`, an entry's `path`); this file never builds one, and nothing in it
//! touches the disk of the computer the app runs on, which may be a Windows PC.

use serde_json::{json, Value};

use super::{encode_query_value, Hub, HubError};

/// `GET /v1/files/list?path=`.
pub fn files_list_path(path: &str) -> String {
    format!("/v1/files/list?path={}", encode_query_value(path))
}

/// `GET /v1/files/gcode?path=`: what a G-code file is and which of the customer's printers it suits.
pub fn gcode_info_path(path: &str) -> String {
    format!("/v1/files/gcode?path={}", encode_query_value(path))
}

/// `GET /v1/files/gcode/check?path=&printer=`: the whole pre-flight against ONE printer. Read-only.
pub fn gcode_check_path(path: &str, printer_id: &str) -> String {
    format!("/v1/files/gcode/check?path={}&printer={}", encode_query_value(path), encode_query_value(printer_id))
}

/// The picture of a prepared file that is waiting to be queued.
pub fn candidate_picture_address(adapt_job: &str) -> String {
    format!("/v1/queue/candidates/{}/picture", encode_query_value(adapt_job))
}

/// `POST /v1/folder/open` body.
pub fn folder_open_body(path: &str) -> Value {
    json!({ "path": path })
}

/// `POST /v1/folder/choose` body. `choice` is `move`, `copy` or `leave`, as the hub's option said.
pub fn folder_choose_body(path: &str, choice: &str) -> Value {
    json!({ "path": path, "choice": choice })
}

impl Hub {
    /// `GET /v1/files/places` -> `{places: [...]}`: where the customer may start looking.
    pub async fn files_places(&self) -> Result<Value, HubError> {
        self.get_json("/v1/files/places").await
    }

    /// `GET /v1/files/list?path=` -> one folder.
    pub async fn files_list(&self, path: &str) -> Result<Value, HubError> {
        self.get_json(&files_list_path(path)).await
    }

    /// `POST /v1/folder/open`: what choosing this file means (`ask`, `in_folder`, `in_library`, `remembered`). Moves and
    /// copies nothing.
    pub async fn folder_open(&self, path: &str) -> Result<Value, HubError> {
        self.post_json("/v1/folder/open", folder_open_body(path)).await
    }

    /// `POST /v1/folder/choose`: carry out the customer's answer, once. The only call that moves or copies a file.
    pub async fn folder_choose(&self, path: &str, choice: &str) -> Result<Value, HubError> {
        self.post_json("/v1/folder/choose", folder_choose_body(path, choice)).await
    }

    /// `GET /v1/queue/candidates`: prepared files that are ready to queue and not queued yet (a JSON array).
    pub async fn queue_candidates(&self) -> Result<Value, HubError> {
        self.get_json("/v1/queue/candidates").await
    }

    /// `GET /v1/files/gcode`.
    pub async fn gcode_info(&self, path: &str) -> Result<Value, HubError> {
        self.get_json(&gcode_info_path(path)).await
    }

    /// `GET /v1/files/gcode/check`. Slow on a big file (the hub reads all of it), so the caller gives this Hub a longer
    /// wait (`Hub::patient`).
    pub async fn gcode_check(&self, path: &str, printer_id: &str) -> Result<Value, HubError> {
        self.get_json(&gcode_check_path(path, printer_id)).await
    }

    /// `POST /v1/queue` with a body `queue_add.rs` built. Puts a job in a queue; starts nothing.
    pub async fn queue_post(&self, body: Value) -> Result<Value, HubError> {
        self.post_json("/v1/queue", body).await
    }
}
