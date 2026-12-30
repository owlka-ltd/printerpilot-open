//! The adapter's own behaviour, with Owlka's real classifier and pre-judge and an INJECTED reviewer, so no test spawns a
//! model. What Owlka decides is Owlka's to test; what is pinned here is what this crate does with each answer.

use super::*;
use owlka_approval_contract::{ReviewerDecision, ReviewerLegResult, ReviewerProvider, ReviewerVerdict};
use std::cell::{Cell, RefCell};
use std::time::{Duration, Instant};

struct Fixed {
    decision: ReviewerDecision,
    reasoning: &'static str,
    calls: Cell<u32>,
}
impl Fixed {
    fn new(decision: ReviewerDecision, reasoning: &'static str) -> Self {
        Self { decision, reasoning, calls: Cell::new(0) }
    }
}
impl Reviewer for Fixed {
    fn review(&self, _ctx: &ActionContext, _facts: &owlka_approval_contract::ComputedFacts) -> ReviewerVerdict {
        self.calls.set(self.calls.get() + 1);
        ReviewerVerdict {
            decision: self.decision,
            reasoning: self.reasoning.to_string(),
            verdict_line: String::new(),
            legs: vec![ReviewerLegResult {
                provider: ReviewerProvider::Claude,
                decision: Some(self.decision),
                summary: self.reasoning.to_string(),
            }],
        }
    }
}

struct Panics;
impl Reviewer for Panics {
    fn review(&self, _ctx: &ActionContext, _facts: &owlka_approval_contract::ComputedFacts) -> ReviewerVerdict {
        panic!("no reviewer expected")
    }
}

fn bash(cmd: &str, cwd: &str) -> Value {
    json!({"tool_name": "Bash", "tool_input": {"command": cmd, "description": "x"}, "cwd": cwd})
}

fn tmp() -> TurnDir {
    let d = std::env::temp_dir().join(format!("ppgate-test-{}", short_random()));
    fs::create_dir_all(&d).unwrap();
    TurnDir::new(d)
}

/// A step Owlka's pre-judge sends to the reviewer: copying a file to another machine. (Probed against the pinned rev:
/// most ordinary commands, even a POST, are settled by the classifier and never reach a reviewer.)
fn money() -> Value {
    bash("curl -X POST -d '{\"query\":\"x\"}' https://api.firecrawl.dev/v1/scrape", "/tmp")
}

fn judged() -> Value {
    json!({"tool_name": "Bash", "tool_input": {"command": "scp model.stl user@host:/tmp"}, "cwd": "/tmp/ppgate-turn"})
}

#[test]
fn reads_and_calculations_pass_without_any_reviewer() {
    for ev in [bash("ls -la", "/tmp"), bash("python3 -c \"print(1234*5678)\"", "/tmp"),
               json!({"tool_name": "WebFetch", "tool_input": {"url": "https://polymaker.com/x", "prompt": "p"}}),
               json!({"tool_name": "Grep", "tool_input": {"pattern": "max_velocity", "path": "/tmp"}})] {
        assert_eq!(judge(&ev, None, &Panics), HookOut::Pass, "{ev}");
    }
}

#[test]
fn the_hubs_own_tools_are_not_judged_here() {
    let ev = json!({"tool_name": "mcp__pp__printer_command", "tool_input": {"printer_id": "p", "action": "pause"}});
    assert_eq!(judge(&ev, None, &Panics), HookOut::Pass);
    // ...but a lookalike from another MCP server is.
    let other = json!({"tool_name": "mcp__ppx__send_message", "tool_input": {"to": "a"}});
    assert_ne!(judge(&other, None, &Fixed::new(ReviewerDecision::Escalate, "it sends a message")), HookOut::Pass);
}

#[test]
fn a_catastrophe_is_refused_and_says_it_cannot_be_approved() {
    let HookOut::Deny(why) = judge(&bash("rm -rf /", "/tmp"), None, &Panics) else { panic!("rm -rf / passed") };
    assert!(why.contains("cannot be approved"), "{why}");
}

#[test]
fn unreadable_input_is_refused() {
    assert!(matches!(hook_main("not json", None, &Panics), HookOut::Deny(_)));
    assert!(matches!(hook_main("[1,2]", None, &Panics), HookOut::Deny(_)));
    assert!(matches!(hook_main("{}", None, &Panics), HookOut::Deny(_)));
}

#[test]
fn a_reviewer_approve_runs_the_step() {
    let r = Fixed::new(ReviewerDecision::Approve, "uploads the customer's own notes where they asked");
    assert_eq!(judge(&judged(), None, &r), HookOut::Pass);
    assert_eq!(r.calls.get(), 1, "the step never reached the reviewer, so this test pins nothing");
}

#[test]
fn a_reviewer_escalate_goes_back_to_the_agent_with_a_card_it_can_put_to_the_customer() {
    let t = tmp();
    fs::write(t.root.join("can_ask"), "").unwrap();
    let r = Fixed::new(ReviewerDecision::Escalate, "this copies a file to a machine the customer never named");
    let HookOut::Deny(why) = judge(&judged(), Some(&t), &r) else { panic!("an escalation ran") };
    assert!(why.contains("a machine the customer never named"), "the reviewer's concern is missing: {why}");
    assert!(why.contains(ASK_TOOL), "the route to the customer is missing: {why}");
    let refusals: Vec<_> = fs::read_dir(t.root.join("refusals")).unwrap().flatten().collect();
    assert_eq!(refusals.len(), 1);
    let saved: Value = serde_json::from_str(&fs::read_to_string(refusals[0].path()).unwrap()).unwrap();
    let id = saved["id"].as_str().unwrap();
    assert!(why.contains(id), "the refusal id the agent needs is not in the refusal: {why}");
    assert_eq!(saved["tool"], "Bash");
    assert_eq!(saved["tool_input"], judged()["tool_input"]);
    assert_eq!(saved["money"], false);
    assert!(!saved["card"]["headline"].as_str().unwrap().is_empty(), "Owlka's writer produced no headline");
    // Nothing was put to the customer by the gate itself: in assisted mode only money cards.
    assert!(!t.root.join("cards").exists());
}

#[test]
fn money_with_no_line_to_owlka_is_refused_and_never_runs() {
    for decision in [ReviewerDecision::Approve, ReviewerDecision::Escalate] {
        let t = tmp();
        let HookOut::Deny(why) = judge(&money(), Some(&t), &Fixed::new(decision, "it calls a paid scraping service"))
        else { panic!("a money step ran on {decision:?}") };
        assert!(why.contains("money") && why.contains("the owner"), "{why}");
        assert!(!t.root.join("cards").exists(), "the app keeps no card of its own");
    }
}

#[test]
fn the_same_step_in_a_new_turns_scratch_folder_is_the_same_action() {
    let input = |d: &str| json!({"command": format!("unzip {d}/model.3mf -d {d}/out")});
    let a = action_key("Bash", &input("/private/var/folders/ab/T/printerpilot-agent-1111"),
                       "/private/var/folders/ab/T/printerpilot-agent-1111");
    let b = action_key("Bash", &input("/var/folders/ab/T/printerpilot-agent-2222"),
                       "/var/folders/ab/T/printerpilot-agent-2222");
    let c = action_key("Bash", &input("/var/folders/ab/T/printerpilot-agent-2222"),
                       "/private/var/folders/ab/T/printerpilot-agent-2222");
    assert_eq!(a, b);
    assert_eq!(a, c, "the /private spelling of the same folder made a different key");
    // A different command is a different action; the description is not part of it.
    assert_ne!(a, action_key("Bash", &json!({"command": "rm -rf out"}), "/var/folders/ab/T/printerpilot-agent-2222"));
    assert_eq!(action_key("Bash", &json!({"command": "ls", "description": "one"}), "/tmp/x"),
               action_key("Bash", &json!({"description": "two", "command": "ls"}), "/tmp/x"));
}

#[test]
fn no_route_to_the_customer_is_named_unless_the_hub_can_show_the_card() {
    let t = tmp();
    let HookOut::Deny(why) = judge(&judged(), Some(&t), &Fixed::new(ReviewerDecision::Escalate, "copies a file"))
    else { panic!("an escalation ran") };
    assert!(!why.contains(ASK_TOOL), "named a tool the agent does not have: {why}");
    assert!(!t.root.join("refusals").exists());
}

#[test]
fn every_decision_is_recorded() {
    let t = tmp();
    judge(&bash("ls", "/tmp"), Some(&t), &Panics);
    judge(&bash("rm -rf /", "/tmp"), Some(&t), &Panics);
    let rows: Vec<Value> = fs::read_to_string(t.root.join("decisions.jsonl")).unwrap().lines()
        .map(|l| serde_json::from_str(l).unwrap()).collect();
    assert_eq!(rows.len(), 2);
    assert_eq!(rows[0]["out"], "pass");
    assert_eq!(rows[1]["out"], "deny");
}

#[test]
fn hook_json_is_the_shape_claude_code_reads() {
    let v = HookOut::Deny("no".into()).to_json().unwrap();
    assert_eq!(v["hookSpecificOutput"]["hookEventName"], "PreToolUse");
    assert_eq!(v["hookSpecificOutput"]["permissionDecision"], "deny");
    assert_eq!(v["hookSpecificOutput"]["permissionDecisionReason"], "no");
    assert!(HookOut::Pass.to_json().is_none(), "a pass must print nothing, or it would override the other hook");
}

#[test]
fn the_vendored_judge_is_the_one_cargo_builds() {
    let manifest = include_str!("../Cargo.toml");
    assert_eq!(manifest.lines().filter(|l| l.starts_with("owlka-") && l.contains("path = \"vendor/")).count(), 6);
    assert!(!manifest.contains("git = "), "the judge must build from the source in this repository");
    assert!(include_str!("../vendor/README.md").contains(OWLKA_REV), "vendor/README.md names another revision");
}

#[test]
fn every_decision_says_what_the_step_was() {
    let t = tmp();
    judge(&bash("python3 -c \"print(1234*5678)\"", "/tmp"), Some(&t), &Panics);
    judge(&json!({"tool_name": "WebSearch", "tool_input": {"query": "PolyTerra temperature"}}), Some(&t), &Panics);
    let rows: Vec<Value> = fs::read_to_string(t.root.join("decisions.jsonl")).unwrap().lines()
        .map(|l| serde_json::from_str(l).unwrap()).collect();
    assert_eq!(rows[0]["step"], "python3 -c \"print(1234*5678)\"");
    assert_eq!(rows[1]["step"], "PolyTerra temperature");
}



#[test]
fn workspace_trust_is_owlkas_rule() {
    // MUTATION: return Trust::Own unconditionally from `trust_for_action`.
    use owlka_approval_contract::Trust;
    let home = std::env::var("HOME").unwrap();
    let inside = format!("{home}/code/x/a.py");
    assert!(matches!(crate::trust_for_action("Write", &json!({"file_path": inside})), Trust::Own));
    assert!(matches!(crate::trust_for_action("Write", &json!({"file_path": "/etc/hosts"})), Trust::Untrusted));
    assert!(matches!(crate::trust_for_action("Edit", &json!({"file_path": format!("{home}/code/../Downloads/x")})),
                     Trust::Untrusted));
    assert!(matches!(crate::trust_for_action("Write", &json!({"file_path": "relative.txt"})), Trust::Own));
    assert!(matches!(crate::trust_for_action("Read", &json!({"file_path": "/etc/hosts"})), Trust::Own));
}

/// Every leg failed: what Owlka's reviewer returns when `claude` is signed out or capped.
struct Outage;
impl Reviewer for Outage {
    fn review(&self, _ctx: &ActionContext, _facts: &owlka_approval_contract::ComputedFacts) -> ReviewerVerdict {
        ReviewerVerdict {
            decision: ReviewerDecision::Escalate,
            reasoning: "None of the safety reviewers (Claude) returned a usable verdict.".into(),
            verdict_line: String::new(),
            legs: vec![ReviewerLegResult { provider: ReviewerProvider::Claude, decision: None, summary: String::new() }],
        }
    }
}

#[test]
fn an_unchecked_step_becomes_a_card_when_the_chat_can_show_one() {
    // MUTATION: remove the `card_brief.or_else(..unchecked_brief..)` line -> no refusal is saved and no route is named, red.
    let t = tmp();
    fs::write(t.root.join("can_ask"), "").unwrap();
    let HookOut::Deny(why) = judge_as(&sample(), &judged(), Some(&t), &Outage) else { panic!("an unchecked step ran") };
    assert!(why.contains("mcp__sample__ask_in_owlka"), "no route to the person who asked: {why}");
    assert!(why.contains("could not check this step"), "{why}");
    assert!(why.contains("could not run, so this step was not checked"), "{why}");
    let refusals: Vec<_> = fs::read_dir(t.root.join("refusals")).unwrap().flatten().collect();
    assert_eq!(refusals.len(), 1, "no card was saved");
    let saved: Value = serde_json::from_str(&fs::read_to_string(refusals[0].path()).unwrap()).unwrap();
    assert!(why.contains(saved["id"].as_str().unwrap()), "{why}");
    assert_eq!(saved["tool_input"], judged()["tool_input"]);
    assert_eq!(saved["reason"], UNCHECKED_STAKES);
    let card = saved["card"].to_string();
    assert!(!saved["card"]["headline"].as_str().unwrap().is_empty(), "{card}");
    assert!(card.contains("could not run"), "the card does not say the check could not run: {card}");
    for word in ["subprocess", "reviewer said", "judged safe"] {
        assert!(!card.to_lowercase().contains(word), "card says {word:?}: {card}");
    }
}

#[test]
fn an_unchecked_step_without_a_card_surface_is_still_a_plain_refusal() {
    let t = tmp();
    let HookOut::Deny(why) = judge(&judged(), Some(&t), &Outage) else { panic!("an unchecked step ran") };
    assert!(!why.contains(ASK_TOOL), "{why}");
    assert!(!t.root.join("refusals").exists());
}

// ---- product flags (another app runs this same binary) ----

fn sample() -> Product {
    Product { name: "Sample App".into(), own_mcp: "sample".into(), home: None, person: "Alex or Robin".into(),
              owner: "Alex".into() }
}

fn refused_with_card(p: &Product) -> String {
    let t = tmp();
    fs::write(t.root.join("can_ask"), "").unwrap();
    let r = Fixed::new(ReviewerDecision::Escalate, "this copies a file to a machine nobody named");
    let HookOut::Deny(why) = judge_as(p, &judged(), Some(&t), &r) else { panic!("an escalation ran") };
    why
}

#[test]
fn defaults_are_exactly_todays_strings_and_prefixes() {
    let d = Product::default();
    assert_eq!(d.first_party_prefix(), FIRST_PARTY_PREFIX);
    assert_eq!(d.ask_tool(), ASK_TOOL);
    // MUTATION: change a default in Product::default or in `say` and these full strings stop matching.
    let HookOut::Deny(why) = judge(&bash("rm -rf /", "/tmp"), None, &Panics) else { panic!() };
    assert!(why.starts_with("PrinterPilot's safety check will not run this: "), "{why}");
    assert!(why.ends_with("It cannot be approved, because it could do damage nothing can undo. Find another way, or \
                           tell the customer plainly why it cannot be done."), "{why}");
    assert_eq!(hook_main("not json", None, &Panics),
               HookOut::Deny("PrinterPilot's safety check could not read this step, so it was not run. Try it again.".into()));
    assert_eq!(judge(&json!({"tool_input": {}}), None, &Panics),
               HookOut::Deny("PrinterPilot's safety check could not read which tool this was, so it was not run.".into()));
    let why = refused_with_card(&d);
    assert!(why.starts_with("PrinterPilot's safety reviewer did not pass this step:\n"), "{why}");
    assert!(why.contains("If only the owner can decide this, call mcp__pp__ask_in_owlka with refusal_id"), "{why}");
    assert!(why.contains("it puts the reviewer's concern to him in Owlka. Then stop"), "{why}");
}

#[test]
fn own_mcp_sets_the_first_party_prefix_and_the_ask_tool() {
    let p = sample();
    let ok = json!({"tool_name": "mcp__sample__x", "tool_input": {}});
    assert_eq!(judge_as(&p, &ok, None, &Panics), HookOut::Pass);
    let pp = json!({"tool_name": "mcp__pp__send_message", "tool_input": {"to": "a"}});
    assert_ne!(judge_as(&p, &pp, None, &Fixed::new(ReviewerDecision::Escalate, "sends a message")), HookOut::Pass,
               "mcp__pp__ is still first party under --own-mcp sample");
    // and the default still treats mcp__sample__ as foreign
    assert_ne!(judge(&json!({"tool_name": "mcp__sample__send_message", "tool_input": {"to": "a"}}), None,
                     &Fixed::new(ReviewerDecision::Escalate, "sends a message")), HookOut::Pass);
    let why = refused_with_card(&p);
    assert!(why.contains("mcp__sample__ask_in_owlka"), "{why}");
    assert!(!why.contains("mcp__pp__"), "{why}");
    assert!(Product::valid_mcp_name("sample") && Product::valid_mcp_name("a_1"));
    for bad in ["", "SAMPLE", "a-b", "a b", "x/../y", &"a".repeat(33)] {
        assert!(!Product::valid_mcp_name(bad), "{bad:?}");
    }
}

#[test]
fn product_name_and_person_replace_every_printerpilot_and_customer() {
    let p = sample();
    let mut texts = vec![refused_with_card(&p)];
    let HookOut::Deny(a) = judge_as(&p, &bash("rm -rf /", "/tmp"), None, &Panics) else { panic!() };
    texts.push(a);
    texts.push(match hook_main_as(&p, "not json", None, &Panics) { HookOut::Deny(w) => w, _ => panic!() });
    texts.push(match judge_as(&p, &json!({"tool_input": {}}), None, &Panics) { HookOut::Deny(w) => w, _ => panic!() });
    let t = tmp();
    texts.push(match judge_as(&p, &money(), Some(&t), &Fixed::new(ReviewerDecision::Escalate, "paid")) {
        HookOut::Deny(w) => w, _ => panic!() });
    // main.rs's own texts go through the same `say`
    texts.push(p.say("PrinterPilot's safety check failed while checking this step, so it was not run. Try a different way, \
                      or tell the customer it could not be checked."));
    for w in &texts {
        assert!(!w.contains("PrinterPilot"), "{w}");
        assert!(!w.contains("the customer"), "{w}");
        assert!(w.contains("Sample App") || w.contains("Alex or Robin"), "{w}");
    }
    assert!(texts[4].contains("Alex or Robin's money"), "{}", texts[4]);
}

#[test]
fn home_replaces_the_third_trusted_root() {
    use owlka_approval_contract::Trust;
    let home = std::env::var("HOME").unwrap();
    let p = Product { home: Some("~/sample-home".into()), ..Product::default() };
    let own = format!("{home}/sample-home/a.txt");
    let old = format!("{home}/Documents/PrinterPilot/a.txt");
    assert!(matches!(trust_for_action_in("Write", &json!({"file_path": own}), &p), Trust::Own));
    assert!(matches!(trust_for_action_in("Write", &json!({"file_path": old}), &p), Trust::Untrusted));
    assert!(matches!(trust_for_action_in("Write", &json!({"file_path": format!("{home}/code/x")}), &p), Trust::Own));
    assert!(matches!(trust_for_action_in("Write", &json!({"file_path": format!("{home}/.claude/x")}), &p), Trust::Own));
    // default unchanged: the PrinterPilot folder is trusted without --home (when the env override is unset)
    if std::env::var("PRINTERPILOT_FOLDER_DIR").is_err() {
        assert!(matches!(trust_for_action("Write", &json!({"file_path": old}) ), Trust::Own));
    }
}

#[test]
fn product_words_never_touch_the_reviewers_reason() {
    // MUTATION: wrap the whole refusal in `say(..)` again and this goes red.
    let t = tmp();
    fs::write(t.root.join("can_ask"), "").unwrap();
    let reason = "PrinterPilot's file goes to the customer's machine";
    let r = Fixed::new(ReviewerDecision::Escalate, reason);
    let HookOut::Deny(why) = judge_as(&sample(), &judged(), Some(&t), &r) else { panic!() };
    assert!(why.contains(reason), "reviewer reason was altered: {why}");
    assert!(why.starts_with("Sample App's safety reviewer did not pass this step:\n"), "{why}");
}

// ---- cards go to Owlka ----

/// A stand-in for Owlka's card server: scripted answers, and every body it was sent.
struct FakeOwlka {
    post: RefCell<Result<Value, String>>,
    claims: RefCell<Vec<Result<Value, String>>>,
    posts: RefCell<Vec<Value>>,
    claimed: RefCell<Vec<Value>>,
}
impl FakeOwlka {
    fn new(post: Result<Value, String>, claims: Vec<Result<Value, String>>) -> Self {
        Self { post: RefCell::new(post), claims: RefCell::new(claims), posts: Default::default(), claimed: Default::default() }
    }
    fn created(id: &str) -> Result<Value, String> {
        Ok(json!({"ok": true, "ask_id": id, "created": true, "pushed": false, "push_deferred": true}))
    }
    fn verdict(v: &str, id: &str) -> Result<Value, String> {
        Ok(json!({"ok": true, "verdict": v, "ask_id": id}))
    }
}
impl owlka::Asks for FakeOwlka {
    fn post_ask(&self, b: &Value) -> Result<Value, String> {
        self.posts.borrow_mut().push(b.clone());
        self.post.borrow().clone()
    }
    fn claim(&self, b: &Value) -> Result<Value, String> {
        self.claimed.borrow_mut().push(b.clone());
        let mut c = self.claims.borrow_mut();
        if c.is_empty() { Self::verdict("pending", "a1") } else { c.remove(0) }
    }
}


fn home() -> PathBuf {
    let h = std::env::temp_dir().join(format!("ppgate-home-{}", short_random()));
    fs::create_dir_all(h.join(".claude")).unwrap();
    h
}

/// `watchdog` 60 s leaves a 45 s hold; 15 s leaves none (the hold ends at once, as when the judgement used it all).
fn link<'a>(f: &'a FakeOwlka, home: PathBuf, watchdog_s: u64) -> OwlkaLink<'a> {
    static NOSLEEP: fn(Duration) = |_| {};
    OwlkaLink { asks: f, home, started: Instant::now(), watchdog: Duration::from_secs(watchdog_s),
                poll: Duration::from_millis(1), sleep: &NOSLEEP }
}

fn read_json_dir(d: &Path) -> Vec<Value> {
    fs::read_dir(d).map(|r| r.flatten().filter(|e| e.path().extension().is_some_and(|x| x == "json"))
        .map(|e| serde_json::from_str(&fs::read_to_string(e.path()).unwrap()).unwrap()).collect()).unwrap_or_default()
}

#[test]
fn a_money_card_goes_to_owlka_and_the_step_runs_in_place_when_the_owner_approves() {
    // MUTATION: return HookOut::Deny from the Held::Approved arm of `deliver_to_owlka` -> red.
    let t = tmp();
    fs::write(t.root.join("brief.json"), json!({"user_goal": "scrape it", "asked_by": "Robin",
                                                "thread_title": "Clubs"}).to_string()).unwrap();
    let f = FakeOwlka::new(FakeOwlka::created("ask-1"),
                           vec![FakeOwlka::verdict("none", ""), FakeOwlka::verdict("pending", "ask-1"),
                                FakeOwlka::verdict("approved", "ask-1")]);
    let out = judge_with(&sample(), &money(), Some(&t), &Fixed::new(ReviewerDecision::Approve, "paid"), Some(&link(&f, home(), 60)));
    assert_eq!(out, HookOut::Pass, "his yes in the hold must run the step in place");
    let posts = f.posts.borrow();
    assert_eq!(posts.len(), 1, "exactly one card");
    let b = &posts[0];
    let cmd = money()["tool_input"]["command"].as_str().unwrap().to_string();
    assert_eq!(b["gate_key"], owlka::gate_key_for_action("Bash", Some(&cmd), None, "T4", None),
               "not the key Owlka (and printer_approvals.py) file this command under");
    assert_eq!(b["tool"], "owlka_card");
    assert_eq!(b["blocking"], true);
    let conv = t.conversation_id(&sample());
    assert!(conv.starts_with("sample-chat:"), "{conv}");
    assert_eq!(b["conversation_id"], conv.as_str());
    assert_eq!(b["tab_title"], "Sample App chat: Clubs (Robin asked)");
    // every claim is scoped to this conversation
    assert!(f.claimed.borrow().iter().all(|c| c["conversation_id"] == conv.as_str() && c["gate_key"] == b["gate_key"]));
    let asks = read_json_dir(&t.root.join("asks"));
    assert_eq!(asks.len(), 1);
    assert_eq!(asks[0]["ask_id"], "ask-1");
    assert_eq!(asks[0]["state"], "ran", "the app must know it ran, or it would resume it again");
}

#[test]
fn an_answer_that_misses_the_hold_leaves_the_card_waiting_and_tells_the_agent_to_stop() {
    let t = tmp();
    let f = FakeOwlka::new(FakeOwlka::created("ask-2"), vec![FakeOwlka::verdict("none", "")]);
    let HookOut::Deny(why) = judge_with(&Product::default(), &money(), Some(&t),
                                        &Fixed::new(ReviewerDecision::Approve, "paid"), Some(&link(&f, home(), 15)))
    else { panic!("ran with no answer") };
    assert!(why.contains("waiting in Owlka") && why.contains("Stop here"), "{why}");
    let asks = read_json_dir(&t.root.join("asks"));
    assert_eq!(asks[0]["state"], "pending");
    assert_eq!(asks[0]["delivered"], true);
    assert!(asks[0]["step"].as_str().unwrap().contains("firecrawl"), "{}", asks[0]);
}

#[test]
fn a_decline_in_the_hold_refuses_the_step() {
    let t = tmp();
    let f = FakeOwlka::new(FakeOwlka::created("ask-3"),
                           vec![FakeOwlka::verdict("none", ""), FakeOwlka::verdict("denied", "ask-3")]);
    let HookOut::Deny(why) = judge_with(&Product::default(), &money(), Some(&t),
                                        &Fixed::new(ReviewerDecision::Approve, "paid"), Some(&link(&f, home(), 60)))
    else { panic!("ran after a decline") };
    assert!(why.contains("the owner declined this step in Owlka"), "{why}");
}

#[test]
fn a_card_owlka_folds_onto_one_already_pending_is_not_an_approval() {
    // The plan's "created:false means Owlka auto-approved it" is not what Owlka's server does: `created` is false when
    // its DEDUP-1 folded this onto the card already pending for the same step. MUTATION: Pass when !posted.created -> red.
    let t = tmp();
    let f = FakeOwlka::new(Ok(json!({"ok": true, "ask_id": "ask-4", "created": false})), vec![FakeOwlka::verdict("none", "")]);
    let out = judge_with(&Product::default(), &money(), Some(&t), &Fixed::new(ReviewerDecision::Approve, "paid"),
                         Some(&link(&f, home(), 15)));
    assert!(matches!(out, HookOut::Deny(ref w) if w.contains("waiting in Owlka")), "{out:?}");
}

#[test]
fn owlka_unreachable_keeps_the_card_in_the_outbox_and_says_so() {
    // MUTATION: drop the `to_outbox` call -> red.
    let t = tmp();
    let f = FakeOwlka::new(Err("connect: refused".into()), vec![Err("connect: refused".into())]);
    let HookOut::Deny(why) = judge_with(&Product::default(), &money(), Some(&t),
                                        &Fixed::new(ReviewerDecision::Approve, "paid"), Some(&link(&f, home(), 60)))
    else { panic!("ran with Owlka down") };
    assert!(why.contains("Owlka could not be reached") && why.contains("has not reached the owner"), "{why}");
    let ob = read_json_dir(&t.root.join("outbox"));
    assert_eq!(ob.len(), 1);
    assert_eq!(ob[0]["delivered"], false);
    assert_eq!(ob[0]["body"]["tool"], "owlka_card", "the outbox must hold the whole card, ready to post");
    assert_eq!(ob[0]["body"]["gate_key"], f.posts.borrow()[0]["gate_key"]);
}

#[test]
fn with_owlkas_kill_switch_on_nothing_is_posted_and_the_chat_is_told_plainly() {
    let (t, h) = (tmp(), home());
    fs::write(h.join(".claude/kill_switch_owlka"), "").unwrap();
    let f = FakeOwlka::new(FakeOwlka::created("never"), vec![FakeOwlka::verdict("none", "")]);
    let HookOut::Deny(why) = judge_with(&Product::default(), &money(), Some(&t),
                                        &Fixed::new(ReviewerDecision::Approve, "paid"), Some(&link(&f, h, 60)))
    else { panic!("ran while paused") };
    assert!(why.contains("approvals are paused"), "{why}");
    assert!(f.posts.borrow().is_empty(), "posted a card while Owlka's approvals are paused");
    assert_eq!(read_json_dir(&t.root.join("notes"))[0]["event"], "paused");
}

#[test]
fn with_owlkas_cards_switched_off_nothing_is_posted_and_the_message_says_why() {
    let (t, h) = (tmp(), home());
    fs::write(h.join(".claude/owlka_approval_mode.json"), r#"{"mode":"standard"}"#).unwrap();
    let f = FakeOwlka::new(FakeOwlka::created("never"), vec![FakeOwlka::verdict("none", "")]);
    let HookOut::Deny(why) = judge_with(&Product::default(), &money(), Some(&t),
                                        &Fixed::new(ReviewerDecision::Approve, "paid"), Some(&link(&f, h, 60)))
    else { panic!("ran with cards off") };
    assert!(why.contains("cards are switched off"), "{why}");
    assert!(f.posts.borrow().is_empty());
    assert_eq!(read_json_dir(&t.root.join("notes"))[0]["event"], "cards_off");
}

#[test]
fn a_step_the_owner_already_approved_runs_once_with_no_second_judgement_or_card() {
    // The resume turn's re-run. MUTATION: delete the claim block at the top of `judge_with` -> the Panics reviewer fires.
    let t = tmp();
    let f = FakeOwlka::new(FakeOwlka::created("never"), vec![FakeOwlka::verdict("approved", "ask-5")]);
    assert_eq!(judge_with(&Product::default(), &judged(), Some(&t), &Panics, Some(&link(&f, home(), 60))), HookOut::Pass);
    assert!(f.posts.borrow().is_empty());
    assert_eq!(read_json_dir(&t.root.join("asks"))[0]["state"], "ran");
    let rows = fs::read_to_string(t.root.join("decisions.jsonl")).unwrap();
    assert!(rows.contains("\"owlka_approved\"") && rows.contains("ask-5"), "{rows}");
}

#[test]
fn a_declined_or_still_waiting_step_is_refused_without_rejudging() {
    for (v, words) in [("denied", "declined this step in Owlka"), ("pending", "waiting in Owlka")] {
        let t = tmp();
        let f = FakeOwlka::new(FakeOwlka::created("never"), vec![FakeOwlka::verdict(v, "ask-6")]);
        let HookOut::Deny(why) = judge_with(&Product::default(), &judged(), Some(&t), &Panics,
                                            Some(&link(&f, home(), 60))) else { panic!("{v} ran") };
        assert!(why.contains(words), "{v}: {why}");
        assert!(f.posts.borrow().is_empty());
        if v == "pending" {
            // MUTATION: drop the record_ask in the Pending arm -> the app would never see his answer.
            assert_eq!(read_json_dir(&t.root.join("asks"))[0]["ask_id"], "ask-6");
        }
    }
}

#[test]
fn owlka_unreachable_at_the_claim_still_lets_a_read_run() {
    let t = tmp();
    let f = FakeOwlka::new(Err("down".into()), vec![Err("down".into())]);
    assert_eq!(judge_with(&Product::default(), &bash("ls -la", "/tmp"), Some(&t), &Panics,
                          Some(&link(&f, home(), 60))), HookOut::Pass);
}

#[test]
fn a_refusal_keeps_the_owlka_card_the_app_will_post_under_the_same_key() {
    let t = tmp();
    fs::write(t.root.join("can_ask"), "").unwrap();
    let f = FakeOwlka::new(FakeOwlka::created("never"), vec![FakeOwlka::verdict("none", "")]);
    let r = Fixed::new(ReviewerDecision::Escalate, "this copies a file to a machine nobody named");
    let HookOut::Deny(why) = judge_with(&Product::default(), &judged(), Some(&t), &r, Some(&link(&f, home(), 60)))
    else { panic!() };
    assert!(why.contains(ASK_TOOL), "{why}");
    assert!(f.posts.borrow().is_empty(), "assisted mode: a refusal is not a card unless the agent asks for one");
    let saved = &read_json_dir(&t.root.join("refusals"))[0];
    let cmd = judged()["tool_input"]["command"].as_str().unwrap().to_string();
    assert_eq!(saved["owlka_body"]["gate_key"], owlka::gate_key_for_action("Bash", Some(&cmd), None, "T4", None));
    assert_eq!(saved["owlka_body"]["tool"], "owlka_card");
    assert_eq!(saved["owlka_body"]["conversation_id"], t.conversation_id(&Product::default()).as_str());
}

// ---- system work goes to Owlka ------------------------------------------------------

/// With the app's `can_hand_off`, a push is answered "call hand_to_owlka", no reviewer is asked, and it is recorded.
/// MUTATION: drop the `system_work` check in `judge_with` -> the push goes to the reviewer (Panics); red.
#[test]
fn system_work_is_pointed_at_hand_to_owlka_when_the_chat_has_it() {
    let t = tmp();
    fs::write(t.root.join(system_work::CAN_HAND_OFF), b"").unwrap();
    let out = judge(&bash("cd ~/code/PrinterPilot && git push origin main", "/tmp"), Some(&t), &Panics);
    let HookOut::Deny(why) = out else { panic!("expected the hand-off answer, got {out:?}") };
    assert!(why.contains("mcp__pp__hand_to_owlka") && why.contains("git push"), "{why}");
    let log = fs::read_to_string(t.root.join("decisions.jsonl")).unwrap();
    assert!(log.contains("\"arm\":\"system_work\""), "{log}");
    // Reading is not system work: it goes on to the ordinary judgement (passed by the classifier, no reviewer).
    assert_eq!(judge(&bash("git status", "/tmp"), Some(&t), &Panics), HookOut::Pass);
}

/// Without `can_hand_off` (a customer's hub, an older app) nothing changes: no answer names a tool the agent lacks.
#[test]
fn without_the_tool_system_work_is_judged_as_before() {
    let t = tmp();
    let r = Fixed::new(ReviewerDecision::Approve, "fine");
    let out = judge(&bash("cd ~/code/PrinterPilot && git push origin main", "/tmp"), Some(&t), &r);
    if let HookOut::Deny(why) = &out {
        assert!(!why.contains("hand_to_owlka"), "{why}");
    }
}

/// In app mode SendMessage (the owner's other Claude sessions) is Owlka work, answered with the hand-off, never a card; ListAgents,
/// a read, is not redirected. MUTATION: drop the SendMessage arm in `system_work` -> no hand-off answer, red.
#[test]
fn send_message_in_app_mode_is_pointed_at_hand_to_owlka() {
    let t = tmp();
    fs::write(t.root.join(system_work::CAN_HAND_OFF), b"").unwrap();
    let ev = serde_json::json!({"tool_name": "SendMessage", "cwd": "/tmp",
                                "tool_input": {"to": "code-45", "message": "commit and push this"}});
    let HookOut::Deny(why) = judge(&ev, Some(&t), &Panics) else { panic!("SendMessage ran") };
    assert!(why.contains("mcp__pp__hand_to_owlka") && why.contains("another Claude session"), "{why}");
    assert!(!t.root.join("refusals").exists() || fs::read_dir(t.root.join("refusals")).unwrap().count() == 0,
            "no card");
    let log = fs::read_to_string(t.root.join("decisions.jsonl")).unwrap();
    assert!(log.contains("\"arm\":\"system_work\""), "{log}");
    let list = serde_json::json!({"tool_name": "ListAgents", "cwd": "/tmp", "tool_input": {}});
    let out = judge(&list, Some(&t), &Panics);
    if let HookOut::Deny(why) = &out {
        assert!(!why.contains("hand_to_owlka"), "a read is never redirected: {why}");
    }
}
