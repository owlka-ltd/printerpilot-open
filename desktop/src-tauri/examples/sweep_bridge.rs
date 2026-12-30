//! The UX sweep's bridge (see `src/sweep_bridge.rs`). Run by `tools/run_mac_sweep.sh`:
//!
//!     cargo run --features sweep-bridge --example sweep_bridge -- \
//!         --workshop <workshop out dir> --out <scratch dir> --listen 127.0.0.1:18960 [--static <built harness>]
//!
//! Reads the hub address and token the workshop wrote (`hub_address`, `hub_token`) and its token store
//! (`hub/config/tokens.json`). Loopback only.
use printerpilot_desktop_lib::sweep_bridge::{serve, Config};
use std::path::PathBuf;

fn main() {
    let mut args = std::env::args().skip(1);
    let (mut workshop, mut out, mut listen, mut statics) = (None, None, "127.0.0.1:18960".to_string(), None);
    while let Some(a) = args.next() {
        let v = args.next();
        match (a.as_str(), v) {
            ("--workshop", Some(v)) => workshop = Some(PathBuf::from(v)),
            ("--out", Some(v)) => out = Some(PathBuf::from(v)),
            ("--listen", Some(v)) => listen = v,
            ("--static", Some(v)) => statics = Some(PathBuf::from(v)),
            (other, _) => {
                eprintln!("sweep_bridge: unknown or incomplete argument {other}");
                std::process::exit(2);
            }
        }
    }
    let (Some(workshop), Some(out)) = (workshop, out) else {
        eprintln!("sweep_bridge: --workshop <dir> and --out <dir> are required");
        std::process::exit(2);
    };
    let read = |n: &str| std::fs::read_to_string(workshop.join(n)).map(|s| s.trim().to_string());
    let (Ok(addr), Ok(token)) = (read("hub_address"), read("hub_token")) else {
        eprintln!("sweep_bridge: {} has no hub_address/hub_token; is the workshop running?", workshop.display());
        std::process::exit(2);
    };
    let hub = if addr.starts_with("http") { addr } else { format!("http://{addr}") };
    let cfg = Config { hub, token, hub_config: workshop.join("hub").join("config"), out, listen, static_dir: statics };
    if let Err(e) = serve(cfg) {
        eprintln!("sweep_bridge: {e}");
        std::process::exit(1);
    }
}
