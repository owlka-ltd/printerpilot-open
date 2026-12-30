//! The binary's command line: a bad `--own-mcp` is a usage error (64), never a gate that silently trusts the wrong prefix.
use std::process::{Command, Stdio};

#[test]
fn a_bad_own_mcp_exits_64() {
    let bin = env!("CARGO_BIN_EXE_printerpilot-gate");
    for args in [vec!["--own-mcp", "Bad-Name"], vec!["--own-mcp", ""], vec!["--own-mcp", "x y"], vec!["--own-mcp"]] {
        let out = Command::new(bin).arg("hook").args(&args).stdin(Stdio::null()).output().unwrap();
        assert_eq!(out.status.code(), Some(64), "{args:?}");
        assert!(String::from_utf8_lossy(&out.stderr).contains("usage"), "{args:?}");
    }
}
