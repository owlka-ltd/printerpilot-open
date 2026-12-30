//! The wire to the relay: `GET /challenge`, the WebSocket upgrade (`GET /ws`), then `hello` /
//! `hello-ack`. The phone's `RelayLink.swift` + `RelayHandshake`, and the hub's
//! `RelayClient._session`. What comes back is a socket authenticated as this machine's identity.

use futures_util::{SinkExt, StreamExt};
use serde_json::{json, Value};
use std::time::Duration;
use tokio::net::TcpStream;
use tokio::time::timeout;
use tokio_tungstenite::tungstenite::Message;
use tokio_tungstenite::{MaybeTlsStream, WebSocketStream};

use super::identity::RelayIdentity;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LinkError {
    BadUrl,
    ChallengeRefused(u16),
    Malformed(String),
    /// The relay answered the hello with an error frame.
    Refused(String),
    Closed,
    TimedOut,
    Unreachable,
}

impl LinkError {
    /// Plain English for the customer: no network jargon.
    pub fn message(&self) -> String {
        match self {
            LinkError::BadUrl => "The relay address is not valid.".into(),
            LinkError::ChallengeRefused(s) => format!("The relay answered with an error ({s})."),
            LinkError::Malformed(m) | LinkError::Refused(m) => m.clone(),
            LinkError::Closed => "The relay closed the connection.".into(),
            LinkError::TimedOut => "The relay did not answer in time.".into(),
            LinkError::Unreachable => "Can't reach the PrinterPilot relay. Check your internet connection.".into(),
        }
    }
}

pub const HELLO_TIMEOUT: Duration = Duration::from_secs(15);

/// `https://relay.example.com` -> `wss://relay.example.com/ws`; plain http -> ws. The same rule as
/// the hub's `ws_url` and the phone's `webSocketURL(for:)`.
pub fn websocket_url(base: &str) -> Option<String> {
    let mut u = url::Url::parse(base).ok()?;
    let scheme = match u.scheme() {
        "https" => "wss",
        "http" => "ws",
        _ => return None,
    };
    u.set_scheme(scheme).ok()?;
    let path = u.path().trim_end_matches('/').to_string();
    u.set_path(&format!("{path}/ws"));
    Some(u.to_string())
}

pub struct Socket {
    ws: WebSocketStream<MaybeTlsStream<TcpStream>>,
}

impl Socket {
    pub async fn send(&mut self, frame: &Value) -> Result<(), LinkError> {
        self.ws
            .send(Message::Text(frame.to_string()))
            .await
            .map_err(|_| LinkError::Closed)
    }

    /// The next JSON text frame. The relay speaks text only and a frame that is not JSON is not
    /// ours to act on, so both are skipped. `Err(Closed)` is how a caller learns the socket died.
    pub async fn recv(&mut self) -> Result<Value, LinkError> {
        loop {
            match self.ws.next().await {
                Some(Ok(Message::Text(t))) => {
                    if let Ok(v) = serde_json::from_str::<Value>(&t) {
                        return Ok(v);
                    }
                }
                Some(Ok(Message::Close(_))) | None | Some(Err(_)) => return Err(LinkError::Closed),
                Some(Ok(_)) => continue, // ping/pong are answered by the library; binary is not ours
            }
        }
    }

    pub async fn close(&mut self) {
        let _ = self.ws.close(None).await;
    }
}

async fn fetch_challenge(base: &str) -> Result<String, LinkError> {
    // No proxy: the WebSocket below cannot use one, and a challenge fetched by a different route
    // than the socket that must present it is a fault waiting for a corporate network.
    let http = reqwest::Client::builder()
        .timeout(Duration::from_secs(15))
        .no_proxy()
        .build()
        .map_err(|e| LinkError::Malformed(e.to_string()))?;
    let resp = http
        .get(format!("{}/challenge", base.trim_end_matches('/')))
        .send()
        .await
        .map_err(|_| LinkError::Unreachable)?;
    if resp.status().as_u16() != 200 {
        return Err(LinkError::ChallengeRefused(resp.status().as_u16()));
    }
    let v: Value = resp
        .json()
        .await
        .map_err(|_| LinkError::Malformed("The relay's challenge was not what the app expected.".into()))?;
    match v.get("challenge").and_then(|c| c.as_str()) {
        Some(c) if !c.is_empty() => Ok(c.to_string()),
        _ => Err(LinkError::Malformed("The relay's challenge was not what the app expected.".into())),
    }
}

/// `GET /challenge` -> sign -> open the socket -> `hello` -> `hello-ack`.
pub async fn connect(base: &str, identity: &RelayIdentity) -> Result<Socket, LinkError> {
    let challenge = fetch_challenge(base).await?;
    let url = websocket_url(base).ok_or(LinkError::BadUrl)?;
    let (ws, _) = timeout(HELLO_TIMEOUT, tokio_tungstenite::connect_async(url))
        .await
        .map_err(|_| LinkError::TimedOut)?
        .map_err(|_| LinkError::Unreachable)?;
    let mut sock = Socket { ws };
    let result = hello(&mut sock, identity, &challenge).await;
    if result.is_err() {
        sock.close().await;
    }
    result.map(|_| sock)
}

async fn hello(sock: &mut Socket, identity: &RelayIdentity, challenge: &str) -> Result<(), LinkError> {
    sock.send(&json!({
        "type": "hello",
        "pubkey_b64": identity.routing_public_b64(),
        "signed_challenge_b64": identity.sign_challenge(challenge),
        "challenge": challenge,
    }))
    .await?;
    let reply = timeout(HELLO_TIMEOUT, sock.recv()).await.map_err(|_| LinkError::TimedOut)??;
    if reply.get("type").and_then(|t| t.as_str()) == Some("error") {
        let reason = reply.get("reason").and_then(|r| r.as_str()).unwrap_or("unknown reason");
        return Err(LinkError::Refused(format!("The relay refused the connection: {reason}")));
    }
    let ok = reply.get("type").and_then(|t| t.as_str()) == Some("hello-ack")
        && reply.get("ok").and_then(|o| o.as_bool()) == Some(true);
    if !ok {
        return Err(LinkError::Malformed("The relay's handshake reply was not what the app expected.".into()));
    }
    if reply.get("pubkey_b64").and_then(|p| p.as_str()) != Some(identity.routing_public_b64().as_str()) {
        return Err(LinkError::Malformed("The relay acknowledged a different key than this computer's.".into()));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_websocket_address_follows_the_hubs_rule() {
        assert_eq!(websocket_url("https://relay.example.com").unwrap(), "wss://relay.example.com/ws");
        assert_eq!(websocket_url("http://127.0.0.1:9000/").unwrap(), "ws://127.0.0.1:9000/ws");
        assert_eq!(websocket_url("https://h.example/base/").unwrap(), "wss://h.example/base/ws");
        assert!(websocket_url("ftp://x").is_none());
        assert!(websocket_url("nonsense").is_none());
    }
}
