//! System work: what an app's chat hands to Owlka instead of doing.
//!
//! An app's chat (PrinterPilot, another app) does the app's own job. Code, builds, releases and changes to this Mac outside
//! the app's folder are SYSTEM work, done in a visible Owlka tab through the chat's `hand_to_owlka` tool. When the app says
//! the chat has that tool (it writes `can_hand_off` into the conversation's folder), a step recognised here is answered
//! "this is Owlka work: call hand_to_owlka". That answer is not a card and not a dead end: it names the way to get it done.
//!
//! WHAT IT RECOGNISES, by the ordinary spelling of each:
//!   * git commit / push / merge / rebase / tag / cherry-pick / am / revert / reset; gh pr create|merge, gh release;
//!   * xcodebuild; altool and `xcrun altool|notarytool`; cargo build|install|publish;
//!   * launchctl bootstrap / bootout / load / unload / kickstart / enable / disable / remove / start / stop / submit;
//!   * a write under ~/code or ~/.claude (Write/Edit/MultiEdit/NotebookEdit, a shell redirect or tee, rm/mv/cp/touch/mkdir
//!     and friends, sed -i), unless it is inside the app's own folder.
//!
//! PRINTERPILOT IS NARROWER (it may not change its own code or do work unrelated
//! to 3D printers; a list of what it MAY do would never be complete). For it, a step counts only when it
//! touches PrinterPilot's OWN CODE (`own_code`), builds or uploads an app, runs its release, or messages another session.
//! Everything else goes on to the ordinary judgement. Whether work is "about printing" is not guessed here from a command:
//! the chat's brief says it.
//!
//! Reading is never recognised: `git status`, `git log`, `launchctl list`, `cat ~/code/...` all pass on to the ordinary
//! judgement.
//!
//! THREAT MODEL: accidents. This is a ROUTER, not a wall: a spelling it misses goes on to Owlka's ordinary judgement exactly
//! as before, and a deliberate disguise is not what it is for (the card bar §3, the review bar §1).

use serde_json::Value;

use crate::{expand_tilde, normalise_dots, trusted_roots_for, Product};

/// The file the app writes into a conversation's folder when the chat has `hand_to_owlka`.
pub const CAN_HAND_OFF: &str = "can_hand_off";

/// The words for a step that writes PrinterPilot's own code.
const OWN_CODE: &str = "a change to PrinterPilot's own code";

/// The words for a step that writes outside the app's own folder.
const OUTSIDE_FILES: &str = "a change to files outside the app's own folder";

/// What the agent is told for a step that is Owlka's work.
pub fn hand_off_words(product: &Product, what: &str) -> String {
    format!(
        "This is Owlka work ({what}), which {name}'s chat does not do itself. Call {tool} with the request in the person's \
         words (what they want and why, and any files they attached): Owlka does it in a new tab {owner} can open and \
         watch, and the outcome comes back into this conversation. Nothing is refused and nobody needs to approve \
         anything for this. Do not try the step another way.",
        name = product.name,
        tool = format!("mcp__{}__hand_to_owlka", product.own_mcp),
        owner = product.owner,
    )
}

/// Is this step system work? -> a few plain words saying what it is, for the answer.
/// `cwd` is where the step runs, for a path or a `git` with no folder of its own.
pub fn system_work(tool: &str, input: &Value, cwd: Option<&str>, product: &Product) -> Option<String> {
    match tool {
        "Write" | "Edit" | "MultiEdit" | "NotebookEdit" => {
            let p = input.get("file_path").or_else(|| input.get("notebook_path")).and_then(Value::as_str)?;
            system_path(p, cwd, product).then(|| file_words(product))
        }
        "Bash" => bash_system_work(input.get("command").and_then(Value::as_str)?, cwd, product),
        // SendMessage reaches the user's OTHER Claude sessions on this Mac (measured: an app tab's ListAgents listed
        // three of the user's live sessions), so an app chat could steer an Owlka session mid-task. That is system work: it goes
        // through hand_to_owlka like the rest. The cost, accepted: a tab cannot message its OWN background sub-agents
        // either (the gate does not see which agent id is whose). ListAgents is a read and stays untouched.
        "SendMessage" => Some("a message to another Claude session".to_string()),
        _ => None,
    }
}

fn is_pp(product: &Product) -> bool {
    product.own_mcp == "pp"
}

fn file_words(product: &Product) -> String {
    if is_pp(product) { OWN_CODE } else { OUTSIDE_FILES }.to_string()
}

/// A path as the shell would see it from `dir`: quotes off, `~` and `$HOME` expanded, `..` resolved.
fn absolute(raw: &str, dir: Option<&str>) -> Option<String> {
    let raw = raw.trim().trim_matches(|c| c == '"' || c == '\'');
    let full = match raw.strip_prefix("$HOME/") {
        Some(rest) => expand_tilde(&format!("~/{rest}")),
        None if raw == "~" => expand_tilde("~/"),
        None => expand_tilde(raw),
    };
    if full.starts_with('/') {
        return Some(normalise_dots(&full));
    }
    dir.map(|d| normalise_dots(&format!("{}/{full}", d.trim_end_matches('/'))))
}

/// PrinterPilot's own code: its checkouts and the shared chat engine beside it under ~/code (PrinterPilot, printerpilot-devd,
/// claude-tab-pinned, ClaudeTabUI-pinned), the code worktrees, and what its releases run from. A print script, a printer's
/// files or a model anywhere else, ~/code included, is not.
fn own_code(path: &str) -> bool {
    let under = |root: &str| {
        path.strip_prefix(expand_tilde(root).as_str()).and_then(|r| r.strip_prefix('/')).map(str::to_lowercase)
    };
    if let Some(rest) = under("~/code") {
        let first = rest.split('/').next().unwrap_or("");
        return first.starts_with("printerpilot") || first.starts_with("claude-tab") || first.starts_with("claudetab")
            || rest.starts_with(".claude/worktrees");
    }
    under("~/.claude").is_some_and(|rest| {
        ["worktrees", "printerpilot-devd", "owlka-publish"].iter().any(|d| rest.starts_with(d))
    })
}

/// PrinterPilot: its own code. Any other app: under ~/code or ~/.claude, and not inside the app's own folder (which may
/// itself live under ~/code).
fn system_path(raw: &str, dir: Option<&str>, product: &Product) -> bool {
    if is_pp(product) {
        return absolute(raw, dir).is_some_and(|p| own_code(&p));
    }
    let raw = raw.trim().trim_matches(|c| c == '"' || c == '\'');
    let expanded = if let Some(rest) = raw.strip_prefix("$HOME/") {
        expand_tilde(&format!("~/{rest}"))
    } else {
        expand_tilde(raw)
    };
    if !expanded.starts_with('/') {
        return false;
    }
    let path = normalise_dots(&expanded);
    let inside = |root: &str| {
        let root = root.trim_end_matches('/');
        path == root || path.starts_with(&format!("{root}/"))
    };
    let roots = trusted_roots_for(product);
    // [~/code, ~/.claude, <the app's home>]
    let home = roots.get(2).cloned().unwrap_or_default();
    if !home.is_empty() && inside(&home) {
        return false;
    }
    roots.iter().take(2).any(|r| inside(r))
}

#[derive(Debug, PartialEq)]
enum Tok {
    Word(String),
    Sep,
    Redirect,
}

/// A small shell-word splitter: quotes and backslashes respected, `; & | newline` separate commands, `>`/`>>` are
/// redirects. Enough for the ordinary spellings; anything stranger simply is not recognised.
fn tokens(cmd: &str) -> Vec<Tok> {
    let mut out = Vec::new();
    let mut cur = String::new();
    let mut has = false;
    let mut chars = cmd.chars().peekable();
    let flush = |cur: &mut String, has: &mut bool, out: &mut Vec<Tok>| {
        if *has {
            out.push(Tok::Word(std::mem::take(cur)));
            *has = false;
        }
    };
    while let Some(c) = chars.next() {
        match c {
            '\'' => {
                has = true;
                for d in chars.by_ref() {
                    if d == '\'' {
                        break;
                    }
                    cur.push(d);
                }
            }
            '"' => {
                has = true;
                while let Some(d) = chars.next() {
                    match d {
                        '"' => break,
                        '\\' => {
                            if let Some(e) = chars.next() {
                                cur.push(e);
                            }
                        }
                        _ => cur.push(d),
                    }
                }
            }
            '\\' => {
                has = true;
                if let Some(e) = chars.next() {
                    cur.push(e);
                }
            }
            ';' | '&' | '|' | '\n' | '(' | ')' => {
                flush(&mut cur, &mut has, &mut out);
                out.push(Tok::Sep);
            }
            '>' => {
                // `2>` and `&>`: the digit or & before it is not a word of its own.
                if cur.chars().all(|x| x.is_ascii_digit()) && has {
                    cur.clear();
                    has = false;
                }
                flush(&mut cur, &mut has, &mut out);
                if chars.peek() == Some(&'>') {
                    chars.next();
                }
                if chars.peek() == Some(&'&') {
                    chars.next();                    // `>&2`: a descriptor, not a file
                    continue;
                }
                out.push(Tok::Redirect);
            }
            c if c.is_whitespace() => flush(&mut cur, &mut has, &mut out),
            _ => {
                has = true;
                cur.push(c);
            }
        }
    }
    flush(&mut cur, &mut has, &mut out);
    out
}

fn base(word: &str) -> &str {
    word.rsplit('/').next().unwrap_or(word)
}

/// The first word after `git` (or `gh`) that is not an option, skipping the value of `-C <dir>` / `-c <k=v>`.
fn subcommand(args: &[String]) -> Option<&str> {
    let mut i = 0;
    while i < args.len() {
        let a = args[i].as_str();
        if a == "-C" || a == "-c" || a == "--git-dir" || a == "--work-tree" || a == "-R" || a == "--repo" {
            i += 2;
            continue;
        }
        if a.starts_with('-') {
            i += 1;
            continue;
        }
        return Some(a);
    }
    None
}

/// `git -C <dir>`: the folder it works in.
fn git_dir(args: &[String]) -> Option<String> {
    args.iter().position(|a| a == "-C").and_then(|i| args.get(i + 1)).cloned()
}

/// PrinterPilot: is this git / gh / cargo / launchctl step about something other than PrinterPilot's own code?
fn not_its_own_code(prog: &str, args: &[String], dir: Option<&str>, product: &Product) -> bool {
    if !is_pp(product) {
        return false;
    }
    let names_it = args.iter().any(|a| a.to_lowercase().contains("printerpilot"));
    match prog {
        "git" | "gh" | "cargo" => {
            let at = match git_dir(args).filter(|_| prog == "git") {
                Some(d) => absolute(&d, dir),
                None => absolute(".", dir),
            };
            !at.is_some_and(|p| own_code(&p)) && !(prog != "git" && names_it)
        }
        "launchctl" => !names_it,
        _ => false,
    }
}

/// What a printer is told to run through `ssh ... <<'EOF'` runs THERE, so its lines are not this Mac's steps.
fn without_remote_lines(cmd: &str) -> String {
    let mut out = Vec::new();
    let mut until: Option<String> = None;
    for line in cmd.lines() {
        if let Some(end) = &until {
            if line.trim() == end {
                until = None;
            }
            continue;
        }
        out.push(line);
        let ssh = line.split(|c: char| c.is_whitespace() || ";&|(".contains(c)).any(|w| base(w) == "ssh");
        if let (true, Some((_, tail))) = (ssh, line.split_once("<<")) {
            let end: String = tail
                .trim_start_matches('-')
                .trim_start()
                .trim_start_matches(['\'', '"'])
                .chars()
                .take_while(|c| c.is_alphanumeric() || *c == '_')
                .collect();
            until = (!end.is_empty()).then_some(end);
        }
    }
    out.join("\n")
}

fn command_system_work(words: &[String], dir: Option<&str>, product: &Product) -> Option<String> {
    // Skip leading `VAR=value` assignments and the usual wrappers.
    let mut i = 0;
    while i < words.len() {
        let w = words[i].as_str();
        if (w.contains('=') && !w.starts_with('-') && !w.starts_with('/')) || matches!(w, "sudo" | "env" | "time" | "nohup" | "command" | "exec") {
            i += 1;
            continue;
        }
        break;
    }
    let words = &words[i..];
    let (prog, args) = words.split_first()?;
    let prog = base(prog);
    let sub = subcommand(args);
    let word = |w: &str| w.to_string();
    if not_its_own_code(prog, args, dir, product) {
        return None;
    }
    if is_pp(product) && args.iter().any(|a| a == "printerpilot_devd") && args.iter().any(|a| a.starts_with("deploy")) {
        return Some(word("releasing PrinterPilot"));
    }
    match prog {
        "git" => match sub? {
            s @ ("commit" | "push" | "merge" | "rebase" | "tag" | "cherry-pick" | "am" | "revert" | "reset") => {
                Some(format!("git {s}"))
            }
            _ => None,
        },
        "gh" => {
            let i = args.iter().position(|a| a == sub.unwrap_or(""))?;
            match (sub?, args.get(i + 1).map(String::as_str)) {
                ("pr", Some(s @ ("create" | "merge"))) => Some(format!("gh pr {s}")),
                ("release", Some(s @ ("create" | "upload" | "edit" | "delete"))) => Some(format!("gh release {s}")),
                _ => None,
            }
        }
        "xcodebuild" => Some(word("building an app")),
        "altool" => Some(word("uploading an app")),
        "xcrun" => match sub? {
            "altool" | "notarytool" => Some(word("uploading an app")),
            _ => None,
        },
        "cargo" => match sub? {
            s @ ("build" | "install" | "publish") => Some(format!("cargo {s}")),
            _ => None,
        },
        "launchctl" => match sub? {
            s @ ("bootstrap" | "bootout" | "load" | "unload" | "kickstart" | "enable" | "disable" | "remove"
            | "start" | "stop" | "submit") => Some(format!("launchctl {s}")),
            _ => None,
        },
        "rm" | "rmdir" | "touch" | "mkdir" | "chmod" | "chown" | "truncate" | "tee" | "unlink" => args
            .iter()
            .filter(|a| !a.starts_with('-'))
            .any(|a| system_path(a, dir, product))
            .then(|| file_words(product)),
        "cp" | "mv" | "ln" | "install" | "rsync" | "ditto" => args
            .iter()
            .rev()
            .find(|a| !a.starts_with('-'))
            .filter(|a| system_path(a, dir, product))
            .map(|_| file_words(product)),
        "sed" | "perl" if args.iter().any(|a| a == "-i" || a.starts_with("-i") || a == "--in-place") => args
            .iter()
            .filter(|a| !a.starts_with('-'))
            .any(|a| system_path(a, dir, product))
            .then(|| file_words(product)),
        _ => None,
    }
}

fn bash_system_work(cmd: &str, cwd: Option<&str>, product: &Product) -> Option<String> {
    let toks = if is_pp(product) { tokens(&without_remote_lines(cmd)) } else { tokens(cmd) };
    let mut dir: Option<String> = cwd.map(str::to_string); // moved by each `cd` in the line
    let mut words: Vec<String> = Vec::new();
    let mut into_file = false;
    for t in toks.into_iter().chain([Tok::Sep]) {
        match t {
            // A redirect, from the folder the line is in by then.
            Tok::Word(w) if into_file => {
                into_file = false;
                if system_path(&w, dir.as_deref(), product) {
                    return Some(file_words(product));
                }
            }
            Tok::Word(w) => words.push(w),
            Tok::Redirect => into_file = true,
            Tok::Sep => {
                if let Some(found) = command_system_work(&words, dir.as_deref(), product) {
                    return Some(found);
                }
                if let [cd, to, ..] = words.as_slice() {
                    if cd == "cd" {
                        dir = absolute(to, dir.as_deref());
                    }
                }
                words.clear();
            }
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn pp() -> Product {
        let mut p = Product::default();
        p.home = Some("~/Documents/PrinterPilot".into());
        p
    }

    /// PrinterPilot's chat, in its real working folder (~/code).
    fn sys(cmd: &str) -> Option<String> {
        system_work("Bash", &json!({ "command": cmd }), Some(&expand_tilde("~/code")), &pp())
    }

    /// Any other app's chat: the wide rule.
    fn other() -> Product {
        let mut p = pp();
        p.own_mcp = "other".into();
        p
    }

    fn other_sys(cmd: &str) -> Option<String> {
        system_work("Bash", &json!({ "command": cmd }), Some("/tmp"), &other())
    }

    #[test]
    fn the_ordinary_spellings_of_system_work_are_recognised() {
        for cmd in [
            "git commit -m 'fix the > in the title'",
            "cd ~/code/PrinterPilot && git push origin HEAD",
            "git -C ~/code/PrinterPilot merge main",
            "gh pr create --fill",
            "gh pr merge 451 --squash",
            "xcodebuild -scheme PrinterPilot build",
            "xcrun altool --upload-app -f x.ipa",
            "/usr/bin/xcrun notarytool submit x.zip",
            "launchctl kickstart -k gui/501/com.example.printerpilot-hub",
            "sudo launchctl bootout gui/501/com.x",
            "cargo build --release",
            "echo hi > ~/code/PrinterPilot/hub/x.py",
            "printf x >> $HOME/.claude/settings.json",
            "cat a.txt | tee ~/code/notes.md",
            "rm -rf ~/code/PrinterPilot/build",
            "cp /tmp/x.py ~/code/PrinterPilot/hub/x.py",
            "sed -i '' 's/a/b/' ~/code/PrinterPilot/README.md",
            "FOO=1 git tag v1",
            "ssh localhost <<E\ngit commit -m x\nE",
        ] {
            assert!(other_sys(cmd).is_some(), "not recognised: {cmd}");
        }
    }

    #[test]
    fn reading_and_the_apps_own_folder_are_never_system_work() {
        for cmd in [
            "git status",
            "git log --oneline -5",
            "git diff main",
            "gh pr view 451",
            "gh pr list",
            "launchctl list | grep printerpilot",
            "cat ~/code/PrinterPilot/README.md",
            "grep -rn commit ~/code/PrinterPilot",
            "cat ~/code/x > /tmp/copy.txt",
            "cp ~/code/PrinterPilot/README.md /tmp/",
            "echo 'git push' > /tmp/note.txt",
            "ls -la ~/.claude",
            "echo hi > ~/Documents/PrinterPilot/notes.txt",
            "cargo --version",
            "make 2>&1 | tail",
        ] {
            assert_eq!(sys(cmd), None, "wrongly recognised: {cmd}");
            assert_eq!(other_sys(cmd), None, "wrongly recognised: {cmd}");
        }
        let home = expand_tilde("~/code/PrinterPilot/hub/x.py");
        assert!(system_work("Write", &json!({ "file_path": home }), None, &pp()).is_some());
        let own = expand_tilde("~/Documents/PrinterPilot/plate.3mf");
        assert!(system_work("Write", &json!({ "file_path": own }), None, &pp()).is_none());
        assert!(system_work("Read", &json!({ "file_path": home }), None, &pp()).is_none());
    }

    #[test]
    fn printerpilots_chat_is_stopped_only_at_its_own_code() {
        // Only its own code is refused. MUTATION: use the other apps' rule for `pp` in
        // `system_path` or `not_its_own_code` -> printing work goes to Owlka again, red.
        for cmd in [
            "ssh sovol@sv08.example.lan 'cd ~/klipper && git reset --hard && sudo systemctl restart klipper'",
            "ssh sovol@sv08.example.lan <<'EOF'\ncd ~/code/PrinterPilot\ngit commit -am undo\nEOF\necho done",
            "scp fix.py sovol@sv08.example.lan:klipper/klippy/extras/probe.py",
            "mkdir -p ~/code/voronoi_bag/out; cat > ~/code/voronoi_bag/slice_bag.py <<'E'\nx\nE",
            "cd ~/code/scratch-sv08-gc && git init && git add -A && git commit -m 'before the fix'",
            "git -C ~/Documents/PrinterPilot/Workshop/sv08 commit -am x",
            "cd ~/code/klipper-copy && cargo build --release",
            "rm -rf ~/code/voronoi_bag",
            "cp ~/code/PrinterPilot/README.md ~/code/printer-plans/",
        ] {
            assert_eq!(sys(cmd), None, "printing work passed on: {cmd}");
        }
        // MUTATION: drop `own_code`, the `cd` tracking or the relative paths -> it can change its own app, red.
        for cmd in [
            "cd PrinterPilot && git commit -m x",
            "cd ~/Documents/PrinterPilot/Workshop && cd ~/code/PrinterPilot && git commit -m x",
            "ssh sovol@sv08.example.lan <<EOF\nls\nEOF\ncd ~/code/PrinterPilot && git push",
            "git -C ~/code/PrinterPilot push",
            "echo hi > ~/code/PrinterPilot/hub/x.py",
            "echo hi > PrinterPilot/hub/x.py",
            "cd ~/code/PrinterPilot && sed -i '' 's/a/b/' hub/x.py",
            "cd ~/code/PrinterPilot && echo x > hub/x.py",
            "cd ~/code/PrinterPilot && cat > hub/printerpilot_hub/x.py <<'E'\nx\nE",
            "cp /tmp/x.py ~/code/claude-tab-pinned/hub/x.py",
            "rm -rf ~/.claude/worktrees/pp-x",
            "gh pr merge 451 --repo example-org/PrinterPilot",
            "cd ~/code/PrinterPilot && gh pr create --fill",
            "xcodebuild -scheme PrinterPilot build",
            "xcrun altool --upload-app -f x.ipa",
            "launchctl kickstart -k gui/501/com.example.printerpilot-hub",
            "python3.11 -m printerpilot_devd deploy-hub",
        ] {
            assert!(sys(cmd).is_some(), "its own code not recognised: {cmd}");
        }
    }

    #[test]
    fn an_apps_home_under_code_is_its_own_folder() {
        let mut sample = Product::default();
        sample.home = Some("~/code/sample-app/data".into());
        sample.own_mcp = "sample".into();
        let own = expand_tilde("~/code/sample-app/data/reminders.json");
        assert!(system_work("Write", &json!({ "file_path": own }), None, &sample).is_none());
        let code = expand_tilde("~/code/sample-app/sample_app/api.py");
        assert!(system_work("Edit", &json!({ "file_path": code }), None, &sample).is_some());
    }

    #[test]
    fn send_message_is_owlka_work_and_list_agents_is_a_read() {
        // MUTATION: drop the SendMessage arm -> the message goes to another session, red. Add ListAgents -> a read is
        // redirected, red.
        let to = json!({"to": "code-45", "message": "please commit this"});
        assert_eq!(system_work("SendMessage", &to, None, &pp()).as_deref(), Some("a message to another Claude session"));
        assert_eq!(system_work("ListAgents", &json!({}), None, &pp()), None);
    }

    #[test]
    fn the_answer_names_the_tool_and_says_it_is_not_a_refusal() {
        let w = hand_off_words(&pp(), "git push");
        assert!(w.contains("mcp__pp__hand_to_owlka") && w.contains("git push"));
        assert!(w.contains("Nothing is refused"));
        assert!(!w.contains("Workshop"));
    }
}
