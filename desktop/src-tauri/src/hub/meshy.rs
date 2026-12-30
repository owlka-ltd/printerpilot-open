//! The hub's Meshy routes (docs/HUB-API-CONTRACT.md, "Meshy"; `hub/printerpilot_hub/meshy.py`, `server.py`):
//!
//! * `POST /v1/meshy/generate`            start a job from a description
//! * `GET /v1/meshy/jobs`, `/jobs/{id}`   the jobs, and one job
//!
//! Each call answers the status AND the body, because a Meshy refusal is an answer with its own screen: the hub's `reason`
//! and `fix` AND `meshy_said` (Meshy's own words), which the general `refusal()` would drop. Only a 401 is an error here
//! (this computer is no longer paired). `crate::meshy` reads the answers.
//!
//! THE DESKTOP NEVER ASKS FOR A KEY: the key route is not reachable from this app at all. Whether Meshy is available comes from
//! `available` on the jobs list.

use serde_json::Value;

use super::{path_key, Hub, HubError};

impl Hub {
    async fn meshy_call(&self, method: &str, path: &str, body: Option<&Value>) -> Result<(u16, Value), HubError> {
        let raw = self.send(method, path, body).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        let parsed = if raw.body.is_empty() { Value::Null } else { serde_json::from_slice(&raw.body).unwrap_or(Value::Null) };
        Ok((raw.status, parsed))
    }

    /// `POST /v1/meshy/generate` <- `{prompt, printer?}`. Spends the customer's own Meshy credits.
    pub async fn meshy_generate(&self, body: &Value) -> Result<(u16, Value), HubError> {
        self.meshy_call("POST", "/v1/meshy/generate", Some(body)).await
    }

    /// `GET /v1/meshy/jobs`, newest first. A READ.
    pub async fn meshy_jobs(&self) -> Result<(u16, Value), HubError> {
        self.meshy_call("GET", "/v1/meshy/jobs", None).await
    }

    /// `GET /v1/meshy/jobs/{id}`. A READ.
    pub async fn meshy_job(&self, id: &str) -> Result<(u16, Value), HubError> {
        self.meshy_call("GET", &format!("/v1/meshy/jobs/{}", path_key(id)), None).await
    }
}
