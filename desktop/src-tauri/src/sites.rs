//! MakerWorld and Printables, browsed in the app's own screens (contract: `docs/HUB-API-CONTRACT.md`, "Model sites,
//! native"). The hub does the fetching, caching and courtesy; this app only carries a request to the hub's
//! `/v1/sites` routes and hands the answer back with its status, because 409 (`fetch_via_client`), 503 (a site backed
//! off, with a fallback address) and 404 are answers with their own screens, not failures.
//!
//! Threat model: accidents. The check below stops a screen bug from reaching some other hub route through this door;
//! it is not a defence against a hostile webview.

/// Only the sites routes, and only plain paths: nothing that climbs out of `/v1/sites`, no spaces, no control characters.
pub fn path_ok(path: &str) -> bool {
    let under = path == "/v1/sites" || path.starts_with("/v1/sites/") || path.starts_with("/v1/sites?");
    under
        && path.len() <= 4096
        && !path.contains("..")
        && !path.contains("//")
        && !path.chars().any(|c| c.is_whitespace() || c.is_control())
}

/// The two verbs the contract uses: a read and the add. Anything else is refused before it is sent.
pub fn method_ok(method: &str) -> Option<&'static str> {
    match method {
        "GET" => Some("GET"),
        "POST" => Some("POST"),
        _ => None,
    }
}

#[derive(serde::Serialize, Debug, PartialEq)]
pub struct Answer {
    pub status: u16,
    pub body: serde_json::Value,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_sites_routes_pass() {
        assert!(path_ok("/v1/sites"));
        assert!(path_ok("/v1/sites/makerworld/models?q=dragon&printers=sv08max,a1"));
        assert!(path_ok("/v1/sites/recent"));
        assert!(!path_ok("/v1/printers"));
        assert!(!path_ok("/v1/sitesX"));
        assert!(!path_ok("/v1/sites/../printers"));
        assert!(!path_ok("/v1/sites//x"));
        assert!(!path_ok("/v1/sites/a b"));
        assert!(!path_ok("/v1/sites/a\nb"));
    }

    // The door is not a list of sites, so a keyed site needs no change here; this pins that Thingiverse's real paths
    // (username designers, numeric ids, the tag filter) pass and a climb out still does not.
    #[test]
    fn thingiverse_routes_pass_including_username_designers_and_file_ids() {
        assert!(path_ok("/v1/sites/thingiverse/browse"));
        assert!(path_ok("/v1/sites/thingiverse/models?chip=popular&sort=popular&tag=featured"));
        assert!(path_ok("/v1/sites/thingiverse/models/1223854/add"));
        assert!(path_ok("/v1/sites/thingiverse/designers/ann_maker"));
        assert!(path_ok("/v1/sites/thingiverse/designers/Ann%20Maker"));
        assert!(!path_ok("/v1/sites/thingiverse/../printers"));
    }

    #[test]
    fn only_get_and_post() {
        assert_eq!(method_ok("GET"), Some("GET"));
        assert_eq!(method_ok("POST"), Some("POST"));
        assert_eq!(method_ok("DELETE"), None);
        assert_eq!(method_ok("get"), None);
    }
}
