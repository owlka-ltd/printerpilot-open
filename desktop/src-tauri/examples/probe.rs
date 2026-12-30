//! END-TO-END PROOF, READ-ONLY. Run the app's real pairing and its real hub client against the
//! real hub on this machine, and print what a person would see.
//!
//!     cargo run --example probe --manifest-path src-tauri/Cargo.toml
//!
//! Why this exists: "it compiled" and "the window opened" are not evidence that the app works.
//! This drives the same `enrol::ensure_token`, the same `Hub`, the same `sort::arranged` and the
//! same `status::cards` the window drives, and prints the result. If this is right, the screens
//! are showing the right thing.
//!
//! IT SENDS NO PRINTER COMMANDS AND STARTS NO PRINT. Four reads: pair, printers, folder,
//! thumbnail. It cannot start a print -- `queue_add`/`queue_start` are never called from here --
//! which is deliberate, because this is run while real prints are on the machines.
//!
//! In `examples/` rather than `src/bin/` so `tauri build` does not try to bundle it, which is the
//! same reason the desktop app puts its gate-hook sidecar there.

use printerpilot_desktop_lib::{enrol, hub, hubpaths, sort, status};

#[tokio::main(flavor = "current_thread")]
async fn main() {
    println!("== 1. where is the hub's config? ==");
    let tokens = hubpaths::tokens_path().expect("no home directory");
    println!("   host           {:?}", hubpaths::host());
    println!("   token store    {}", tokens.display());
    println!("   exists         {}", tokens.exists());

    println!("\n== 2. pair, with no sign-in ==");
    let saved = hubpaths::app_state_dir().expect("no home directory").join("token");
    let before = count_rows(&tokens);
    let token = match enrol::ensure_token(&tokens, &saved) {
        Ok(t) => t,
        Err(e) => {
            println!("   FAILED: {e}");
            return;
        }
    };
    let after = count_rows(&tokens);
    println!("   token          {}…{} ({} chars)", &token[..6], &token[token.len() - 4..], token.len());
    println!("   store rows     {before} -> {after}");
    println!("   saved at       {}", saved.display());

    // Called twice on purpose: the second call must reuse, so the row count must not move again.
    let again = enrol::ensure_token(&tokens, &saved).expect("second pair");
    println!(
        "   second call    {} (rows now {})",
        if again == token { "REUSED the same token" } else { "MINTED A SECOND -- BUG" },
        count_rows(&tokens)
    );

    let h = hub::Hub::new(hub::DEFAULT_BASE, token).expect("client");

    println!("\n== 3. the printers screen ==");
    match h.printers().await {
        Ok(ps) => {
            for c in status::cards(&ps) {
                // `heading()` is None for Offline, which has no heading of its own on screen.
                println!("   [{}] {}", c.group.heading().unwrap_or("Ready (offline)"), c.name);
                println!("        {}", c.line);
                if let Some(t) = &c.job_title {
                    println!("        {t}");
                }
                match (c.percent, c.nozzle_c, c.bed_c) {
                    (p, n, b) => println!(
                        "        progress {:?}  nozzle {:?}  bed {:?}",
                        p.map(|v| format!("{v}%")),
                        n,
                        b
                    ),
                }
                println!(
                    "        can start now: {}{}",
                    c.can_start_now,
                    c.why_not_startable.map(|w| format!("  ({w})")).unwrap_or_default()
                );
            }
        }
        Err(e) => println!("   FAILED: {e}"),
    }

    println!("\n== 4. the files screen ==");
    let folder = match h.folder().await {
        Ok(f) => f,
        Err(e) => {
            println!("   FAILED: {e}");
            return;
        }
    };
    println!("   {}", sort::count_text(folder.items.len(), folder.folders));
    println!("   folder         {}", folder.path);
    println!("   truncated      {}", folder.truncated);
    let ready = folder.items.iter().filter(|f| f.is_ready_to_print()).count();
    println!("   printable now  {ready} of {} (only G-code can be queued)", folder.items.len());

    for s in sort::Sort::all() {
        let rows = sort::arranged(&folder.items, s, "");
        println!("\n   -- sorted by \"{}\" -- first 3 of {} --", s.label(), rows.len());
        for f in rows.iter().take(3) {
            println!("      {}", f.name);
            println!("         {}", sort::detail(f, s));
        }
        // THE RULE THAT MATTERS: every sort must still show every file.
        assert_eq!(rows.len(), folder.items.len(), "{:?} dropped a file", s);
    }

    println!("\n   -- a search --");
    let hits = sort::arranged(&folder.items, sort::Sort::default(), "dragon");
    println!("      \"dragon\" matches {} of {}", hits.len(), folder.items.len());

    println!("\n== 5. a thumbnail ==");
    // The first file that claims to have a picture. `None` back is a normal answer, not a failure.
    if let Some(f) = folder.items.iter().find(|f| f.has_thumbnail) {
        match h.thumbnail(&f.path, true).await {
            Ok(Some(b)) => println!("   {} -> {} bytes of PNG", f.name, b.len()),
            Ok(None) => println!("   {} -> no picture inside it (a normal answer)", f.name),
            Err(e) => println!("   FAILED: {e}"),
        }
    }
    // And the awkward one, if he still has it: a `+` in the name must survive the query.
    if let Some(f) = folder.items.iter().find(|f| f.name.contains('+')) {
        println!("   the file with a '+' in its name: {}", f.name);
        match h.thumbnail(&f.path, true).await {
            Ok(Some(b)) => println!("      -> {} bytes of PNG (the + survived encoding)", b.len()),
            Ok(None) => println!("      -> no picture inside it; the request still resolved"),
            Err(e) => println!("      FAILED: {e}"),
        }
    }

    println!("\nDone. No printer command was sent and no print was started.");
}

fn count_rows(p: &std::path::Path) -> usize {
    std::fs::read_to_string(p)
        .ok()
        .and_then(|t| serde_json::from_str::<serde_json::Value>(&t).ok())
        .and_then(|v| v.get("tokens").and_then(|t| t.as_array()).map(|a| a.len()))
        .unwrap_or(0)
}
