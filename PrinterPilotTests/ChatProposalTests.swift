import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// ACCEPTING THE ASSISTANT'S PROPOSAL FROM CHAT. The hub already sent the proposal; the phone threw it away. Every test names the
/// MUTATION that turns it red. THREAT MODEL: accidents (a stale or mistaken tap), not a hostile app.

extension MockHub {
    func setStateForTest(_ s: PrinterState) { db[0].state = s }
    func firstPrinterName() -> String { db[0].name }
    func firstPrinterId() -> String { db[0].id }
    func nozzleTarget() -> Double? { db[0].temps?.nozzles.first?.target }
}

@MainActor
final class ChatProposalTests: XCTestCase {

    // MARK: fixtures

    /// The card the mock hub raises for a heater change mid-print, so a proposal can say what the hub will say.
    private func tempProposal(_ hub: MockHub, state: PrinterState = .printing, what: String? = nil) async -> ChatProposal {
        let name = await hub.firstPrinterName()
        return ChatProposal(
            printerId: await hub.firstPrinterId(), action: "temp",
            args: ["heater": .string("nozzle"), "target": .number(215)], state: state,
            title: "Change a heater during a print",
            whatHappens: what ?? "\(name) will be told to heat to a new temperature while it is printing.",
            whyRisky: "A wrong temperature mid-print can ruin the part or clog the nozzle. It cannot be undone once the plastic has been laid down.")
    }
    private func controller(_ hub: MockHub, defaults: UserDefaults? = nil) -> ChatProposalController {
        ChatProposalController(hub: { hub }, decisions: ChatProposalDecisions(defaults: defaults))
    }
    private func freshDefaults() -> UserDefaults {
        let d = UserDefaults(suiteName: "pp-chatproposal-\(UUID().uuidString)")!
        return d
    }

    // MARK: 1. The hub's proposals reach the phone

    private func turnJSON(_ proposals: String) -> Data {
        Data("""
        {"role":"assistant","text":"I can raise the nozzle, but it needs your yes.","tool":"",
         "payload":{"kind":"answer","proposals":\(proposals)}}
        """.utf8)
    }

    /// MUTATION: delete `proposals` from `ChatTurnRecord.Payload` (the phone drops them again) -> no `.proposal` item.
    func testAProposalInTheHubsTurnBecomesACardUnderTheMessageThatRaisedIt() throws {
        let json = turnJSON("""
        [{"printer_id":"sv08-max","action":"gcode","args":{"tool_id":"T0","line":"M104 S215"},"state":"printing",
          "title":"Send a raw G-code line","what_happens":"It runs the line.","why_risky":"Raw G-code can move the head."}]
        """)
        let turn = try HubCoding.makeDecoder().decode(ChatTurnRecord.self, from: json)
        let items = ConversationItem.build(from: [ChatTurnRecord(role: "customer", text: "hotter?"), turn], conversation: "c1")
        XCTAssertEqual(items.count, 3)
        guard case .assistant = items[1], case .proposal(let id, let p) = items[2] else { return XCTFail("expected assistant then proposal, got \(items)") }
        XCTAssertEqual(id, "c1|p1.0")
        XCTAssertEqual(p.printerId, "sv08-max")
        XCTAssertEqual(p.state, .printing)
        XCTAssertEqual(p.whatHappens, "It runs the line.")
        XCTAssertEqual(p.args["line"], .string("M104 S215"))
        XCTAssertNotNil(p.args["tool_id"], "the hub's own spelling of an argument must go back unchanged (convertFromSnakeCase rewrites it to toolId)")
        XCTAssertNil(p.args["toolId"])
    }

    /// MUTATION: decode the list as `[ChatProposal]` instead of `[ChatProposal.Lenient]` -> one bad entry empties the turn's list.
    func testOneUnreadableProposalDoesNotTakeTheOthersWithIt() throws {
        let json = turnJSON("""
        [{"action":"temp"},
         {"printer_id":"a1","action":"speed","args":{"pct":120},"state":"printing","title":"t","what_happens":"w","why_risky":"r"}]
        """)
        let turn = try HubCoding.makeDecoder().decode(ChatTurnRecord.self, from: json)
        XCTAssertEqual(turn.proposals.count, 1)
        XCTAssertEqual(turn.proposals.first?.printerId, "a1")
    }

    // MARK: 2. Do it

    /// MUTATION: build the request from anything but the proposal (e.g. a fixed action) -> the log differs.
    func testDoItSendsExactlyTheOneCommandTheCardDescribedAndNothingElse() async {
        let hub = MockHub(ticking: false)
        await hub.setStateForTest(.printing)
        let p = await tempProposal(hub)
        let c = controller(hub)
        await c.accept("c|p0.0", p)
        let log = await hub.sentLog
        XCTAssertEqual(log.count, 1, "exactly one command reached the printer")
        XCTAssertEqual(log[0].command.action, "temp")
        XCTAssertEqual(log[0].command.args, p.args)
        XCTAssertEqual(log[0].printerId, p.printerId)
        XCTAssertEqual(log[0].command.expectState, .printing)
        XCTAssertNotNil(log[0].command.confirmToken, "it went through the hub's fresh 428 and token, not around them")
        XCTAssertEqual(c.status("c|p0.0"), .sent("Temperature set."))
        let target = await hub.nozzleTarget()
        XCTAssertEqual(target, 215, "and the change the card described is what happened")
    }

    /// MUTATION: drop the `status` guard at the top of `accept` -> the second tap sends again.
    func testAnAcceptedProposalCannotBeSentTwice() async {
        let hub = MockHub(ticking: false)
        await hub.setStateForTest(.printing)
        let p = await tempProposal(hub)
        let c = controller(hub)
        await c.accept("x", p)
        await c.accept("x", p)
        let n = await hub.sentLog.count
        XCTAssertEqual(n, 1)
    }

    // MARK: 3. Not now

    /// MUTATION: make `decline` call `accept` (or send anything) -> the log is not empty.
    func testNotNowSendsNothingAndChangesNothingAndStaysDeclined() async {
        let hub = MockHub(ticking: false)
        await hub.setStateForTest(.printing)
        let before = await hub.nozzleTarget()
        let p = await tempProposal(hub)
        let c = controller(hub)
        c.decline("x")
        XCTAssertEqual(c.status("x"), .declined)
        XCTAssertEqual(ChatProposalController.declinedWords, "Cancelled. Nothing was sent.")
        await c.accept("x", p)                       // a declined card is over: a later tap cannot revive it
        let log = await hub.sentLog
        let after = await hub.nozzleTarget()
        XCTAssertTrue(log.isEmpty)
        XCTAssertEqual(before, after)
    }

    // MARK: 4. The printer changed

    /// THE MOST IMPORTANT ONE. MUTATION: bind the request to the printer's CURRENT state instead of `proposal.state`
    /// (what a "send it with whatever the screen shows" shortcut would do) -> the idle proposal runs against the printing printer.
    func testAProposalAboutAnIdlePrinterStopsWhenThePrinterIsNowPrintingAndSaysSo() async {
        let hub = MockHub(ticking: false)
        await hub.setStateForTest(.printing)                       // now
        let p = await tempProposal(hub, state: .idle)              // raised two minutes ago, when it was idle
        let c = controller(hub)
        await c.accept("x", p)
        let log = await hub.sentLog
        XCTAssertTrue(log.isEmpty, "nothing reached the printer")
        XCTAssertEqual(c.status("x"), .stale)
        XCTAssertTrue(ChatProposalController.staleWords.contains("Nothing was sent") || ChatProposalController.staleWords.contains("nothing was sent"))
    }

    /// A card that looks live and does nothing is its own defect: the refusal must be DRAWN.
    /// MUTATION: make `.stale` render no text -> the result line is absent and this fails.
    func testTheStopIsShownOnTheCardNotSwallowed() {
        let p = ChatProposal(printerId: "p", action: "temp", state: .idle, title: "T", whatHappens: "W", whyRisky: "R")
        func red(_ status: ChatProposalController.Status) -> Int {
            Self.count(Self.render(AnyView(ChatProposalCard(proposal: p, status: status, actionable: true)), size: CGSize(width: 390, height: 520)), Self.isRed)
        }
        // Same card, same fixed "cannot be undone" line; only a drawn refusal sentence makes the stale one redder than a calm result.
        XCTAssertGreaterThan(red(.stale), red(.declined) + 150, "the refusal sentence is drawn, in the warning colour")
        let stale = Self.render(AnyView(ChatProposalCard(proposal: p, status: .stale, actionable: true)), size: CGSize(width: 390, height: 520))
        XCTAssertEqual(Self.count(stale, Self.isBlue), 0, "no Do it button is left on a card that has been refused")
    }

    /// MUTATION: auto-approve whatever card the hub returns (drop the title/whatHappens comparison) -> it sends without being re-read.
    func testIfTheHubsFreshCardSaysSomethingElseNothingIsSentUntilHeReadsItAndTapsAgain() async {
        let hub = MockHub(ticking: false)
        await hub.setStateForTest(.printing)
        let p = await tempProposal(hub, what: "Something the assistant described differently.")
        let c = controller(hub)
        await c.accept("x", p)
        var log = await hub.sentLog
        XCTAssertTrue(log.isEmpty)
        guard case .recheck(let card) = c.status("x") else { return XCTFail("expected a recheck, got \(c.status("x"))") }
        XCTAssertTrue(card.whatHappens.contains("will be told to heat"))
        await c.accept("x", p)
        log = await hub.sentLog
        XCTAssertEqual(log.count, 1)
    }

    // MARK: 5. A tap can never start a print

    /// MUTATION: empty `ChatProposalGuard.startActions` -> `start` on an idle printer goes through and the log fills.
    func testNoCardCanStartAPrint() async {
        let hub = MockHub(ticking: false)
        await hub.setStateForTest(.idle)                           // idle: the mock would simply SEND a start
        let id = await hub.firstPrinterId()
        for (n, action) in ["start", "print", "reprint", "  START ", "start\n", "\nstart", "start\u{00A0}", "start_print"].enumerated() {
            let c = controller(hub)
            await c.accept("s\(n)", ChatProposal(printerId: id, action: action, state: .idle, title: "t", whatHappens: "w", whyRisky: "r"))
            if case .refused = c.status("s\(n)") {} else { XCTFail("\(action) was not refused: \(c.status("s\(n)"))") }
        }
        let log = await hub.sentLog
        XCTAssertTrue(log.isEmpty, "nothing reached the printer: \(log)")
    }

    /// NOTHING IS BANNED, DANGEROUS THINGS ARE PROTECTED. The hub proposes these with a card that names the risk; the phone must not refuse the
    /// tap. MUTATION: put "stop" or "FIRMWARE_RESTART" back into `ChatProposalGuard.refusal` -> this fails.
    func testStopRestartAndTheOtherDangerousCommandsAreNotRefusedByThePhone() {
        for a in ["stop", "calibrate", "exclude_object", "home", "jog", "extrude"] {
            XCTAssertNil(ChatProposalGuard.refusal(action: a, args: [:]), "\(a) must reach the hub's own confirm")
        }
        for line in ["FIRMWARE_RESTART", "RESTART", "M112", "CANCEL_PRINT", "CANCEL_PRINT_CONFIRMED", "M0", "M1", "M81", "M30", "M502", "SAVE_CONFIG", "M999", "m112"] {
            XCTAssertNil(ChatProposalGuard.refusal(action: "gcode", args: ["line": .string(line)]), "\(line) must reach the hub's own confirm")
        }
    }

    /// MUTATION: only look at `args["line"]`, or drop `.uppercased()` -> a start hidden in a raw G-code line, or in other case, passes.
    func testAStartHiddenInARawGcodeLineIsRefusedToo() async {
        let hub = MockHub(ticking: false)
        await hub.setStateForTest(.idle)
        let id = await hub.firstPrinterId()
        let lines = ["SDCARD_PRINT_FILE FILENAME=nine_macaroons.gcode", "start_print", "G28\nPRINT_START", "M24", "M23 a.gcode",
                     // The Snapmaker U1 touchscreen's own start line, and the line the hub itself builds for a start (the hole in the first cut):
                     "SDCARD_PRINT_FILE_WITH_PARAMETERS FILENAME=\"nine_macaroons.gcode\" MAP_TABLE=\"[[0, 3], [1, 1]]\"",
                     "HTTP_PRINT_START FILE=nine_macaroons.gcode", "HTTP_PRINT_START FILE=x.gcode MAPPING=0,1",
                     "SDCARD_PRINT_FILE_ANYTHING_A_FIRMWARE_ADDS", "M32 /nine_macaroons.gcode", "m32", "PRINT_START EXTRUDER=215 BED=60",
                     // hidden by separators
                     "SDCARD_PRINT_FILE\u{00A0}FILENAME=x.gcode", "SDCARD_PRINT_FILE\tFILENAME=x", ";SDCARD_PRINT_FILE FILENAME=x",
                     "G28 ; then\rHTTP_PRINT_START FILE=x", "{HTTP_PRINT_START}", "project_file"]
        for (n, line) in lines.enumerated() {
            let c = controller(hub)
            await c.accept("g\(n)", ChatProposal(printerId: id, action: "gcode", args: ["line": .string(line)], state: .idle,
                                                 title: "t", whatHappens: "w", whyRisky: "r"))
            if case .refused = c.status("g\(n)") {} else { XCTFail("\(line) was not refused: \(c.status("g\(n)"))") }
        }
        let log = await hub.sentLog
        XCTAssertTrue(log.isEmpty)
    }

    /// GUARDS EXTENSIONS OF THE KNOWN START-FORM FAMILIES. Reads the real source of `drivers/moonraker.py` and `tool_map.py` and
    /// demands that every identifier containing `SDCARD_PRINT_FILE`, `PRINT_START` or `START_PRINT` is refused. MUTATION: delete
    /// `SDCARD_PRINT_FILE` from `neverPrefixes` (or `PRINT_START` from `neverFragments`) -> red, naming the form.
    /// WHAT IT DOES NOT DO: find a start form whose name is in none of those three families, and it does not read
    /// `drivers/bambu.py` at all. Such a form is NOT caught here and has to be added to the guard by hand.
    func testEveryIdentifierInAKnownStartFamilyTheDriversNameIsRefused() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("hub/printerpilot_hub")
        var forms = Set<String>()
        for f in ["drivers/moonraker.py", "tool_map.py"] {
            let text = try String(contentsOf: root.appendingPathComponent(f), encoding: .utf8)
            let re = try NSRegularExpression(pattern: "[A-Z_]*(?:SDCARD_PRINT_FILE|PRINT_START|START_PRINT)[A-Z_]*")
            for m in re.matches(in: text, range: NSRange(text.startIndex..., in: text)) { forms.insert((text as NSString).substring(with: m.range)) }
        }
        XCTAssertTrue(forms.isSuperset(of: ["SDCARD_PRINT_FILE", "SDCARD_PRINT_FILE_WITH_PARAMETERS", "HTTP_PRINT_START"]),
                      "the scan found the forms the reviewer named (got \(forms)); if it did not, the files moved and this test reads nothing")
        for form in forms.sorted() {
            XCTAssertNotNil(ChatProposalGuard.refusal(action: "gcode", args: ["line": .string("\(form) FILENAME=x.gcode")]), "\(form) must be refused")
        }
    }

    /// The guard is not a blanket: an ordinary, allowed command is not caught by it (a guard that refuses everything proves nothing).
    func testTheGuardLetsAnOrdinaryCommandThrough() {
        XCTAssertNil(ChatProposalGuard.refusal(action: "gcode", args: ["line": .string("M104 S215")]))
        XCTAssertNil(ChatProposalGuard.refusal(action: "gcode", args: ["line": .string("RESUME")]))
        XCTAssertNil(ChatProposalGuard.refusal(action: "gcode", args: ["line": .string("SET_GCODE_OFFSET Z_ADJUST=0.02")]))
        XCTAssertNil(ChatProposalGuard.refusal(action: "temp", args: ["heater": .string("nozzle"), "target": .number(215)]))
    }

    // MARK: 5b. A start is PROTECTED, not banned: it goes through the app's own start flow

    private func startProposal(_ hub: MockHub, state: PrinterState = .idle, args: [String: JSONValue]? = nil) async -> ChatProposal {
        ChatProposal(printerId: await hub.firstPrinterId(), action: "start", args: args ?? ["file": .string("benchy.gcode")], state: state,
                     title: "Start printing benchy.gcode", whatHappens: "Open the start screen for benchy.gcode.",
                     whyRisky: "A print cannot be recalled once started.", kind: .start)
    }
    private func twoColourTools() -> FileTools {
        FileTools(file: "x", toolCount: 2, headCount: 4, needsMapping: true, heads: [],
                  tools: [FileTools.Tool(tool: 0, needsColourHex: "#FCEF01", suggestedHead: 0), FileTools.Tool(tool: 1, needsColourHex: "#112233", suggestedHead: 1)])
    }

    /// A single-colour start sends exactly one `start`, built by `StartFlow` (the Files page's own arguments), bound to the state the
    /// assistant saw. MUTATION: send anything but `StartFlow.args(path:mapping:nil)` -> the args differ; MUTATION 2: make `acceptStart`
    /// treat `.start` like a command (drop the `case .start` branch) -> the generic guard refuses it and nothing is sent.
    func testAStartProposalSendsOneStartThroughTheAppsOwnStartFlow() async {
        let hub = MockHub(ticking: false)
        await hub.setStateForTest(.idle)
        let p = await startProposal(hub)
        let c = controller(hub)
        await c.accept("s", p)
        let log = await hub.sentLog
        XCTAssertEqual(log.count, 1)
        XCTAssertEqual(log[0].command.action, "start")
        XCTAssertEqual(log[0].command.args, StartFlow.args(path: "benchy.gcode", mapping: nil))
        XCTAssertNil(log[0].command.args["mapping"], "a one-colour start carries no mapping, exactly as from the Files page")
        XCTAssertEqual(log[0].command.expectState, .idle)
        XCTAssertEqual(c.status("s"), .sent("Print started."))
    }

    /// A multi-colour file shows the app's colour screen FIRST and sends nothing until the customer confirms there.
    /// MUTATION: skip `StartFlow.plan` and start straight away -> the log is not empty after the first accept.
    func testAMultiColourStartAsksForTheColoursAndSendsNothingUntilTheyConfirm() async {
        let hub = MockHub(ticking: false)
        await hub.setStateForTest(.idle)
        await hub.setFileToolsForTest(twoColourTools())
        let p = await startProposal(hub)
        let c = controller(hub)
        await c.accept("s", p)
        var log = await hub.sentLog
        XCTAssertTrue(log.isEmpty, "nothing is sent while the colour screen is up")
        XCTAssertEqual(c.status("s"), .choosingColours)
        XCTAssertEqual(c.colourAsks["s"]?.path, "benchy.gcode")
        XCTAssertEqual(c.colourAsks["s"]?.printerId, p.printerId)
        await c.accept("s", p)                                     // a second tap on the card changes nothing
        log = await hub.sentLog
        XCTAssertTrue(log.isEmpty)
        let problem = await c.startMapped("s", p, mapping: [1, 0], tools: [0, 1])
        XCTAssertNil(problem)
        log = await hub.sentLog
        XCTAssertEqual(log.count, 1)
        XCTAssertEqual(log[0].command.args, StartFlow.args(path: "benchy.gcode", mapping: [1, 0], tools: [0, 1]),
                       "the mapping the customer confirmed, with the tools it answers about")
        XCTAssertNil(c.colourAsks["s"])
        XCTAssertEqual(c.status("s"), .sent("Print started."))
    }

    /// MUTATION: have `cancelColours` leave the status at `.choosingColours` -> the card is stuck on a spinner with no buttons.
    func testClosingTheColourScreenSendsNothingAndGivesTheCardBackItsButtons() async {
        let hub = MockHub(ticking: false)
        await hub.setStateForTest(.idle)
        await hub.setFileToolsForTest(twoColourTools())
        let p = await startProposal(hub)
        let c = controller(hub)
        await c.accept("s", p)
        c.cancelColours("s")
        let log = await hub.sentLog
        XCTAssertTrue(log.isEmpty)
        XCTAssertEqual(c.status("s"), .offered)
        XCTAssertNil(c.colourAsks["s"])
    }

    /// STATE-BOUND, both routes. MUTATION: bind either route to the printer's CURRENT state -> the idle proposal starts on a printing printer.
    func testAStartProposedForAnIdlePrinterThatIsNowPrintingSendsNothing() async {
        let hub = MockHub(ticking: false)
        await hub.setStateForTest(.printing)
        let p = await startProposal(hub, state: .idle)
        let c = controller(hub)
        await c.accept("s", p)
        var log = await hub.sentLog
        XCTAssertTrue(log.isEmpty)
        XCTAssertEqual(c.status("s"), .stale)

        await hub.setFileToolsForTest(twoColourTools())
        await hub.setStateForTest(.idle)
        let c2 = controller(hub)
        await c2.accept("m", p)
        XCTAssertEqual(c2.status("m"), .choosingColours)
        await hub.setStateForTest(.printing)                       // it started something while he was choosing colours
        let problem = await c2.startMapped("m", p, mapping: [0, 1], tools: [0, 1])
        XCTAssertNil(problem, "the sheet closes; the card says the printer changed")
        log = await hub.sentLog
        XCTAssertTrue(log.isEmpty, "nothing reached the printer")
        XCTAssertEqual(c2.status("m"), .stale)
    }

    /// A start proposal carries a FILE and nothing else: no raw line, no mapping smuggled past the colour screen.
    /// MUTATION: loosen `ChatProposalGuard.startFile` to ignore extra keys -> the line or the mapping travels and these are sent.
    func testAStartProposalMayCarryOnlyAFile() async {
        let hub = MockHub(ticking: false)
        await hub.setStateForTest(.idle)
        let bad: [[String: JSONValue]] = [
            [:], ["file": .string("")], ["file": .string("  ")],
            ["file": .string("a.gcode"), "line": .string("SDCARD_PRINT_FILE FILENAME=a.gcode")],
            ["file": .string("a.gcode"), "mapping": .array([.number(0)])],
            ["line": .string("SDCARD_PRINT_FILE FILENAME=a.gcode")],
        ]
        for (n, args) in bad.enumerated() {
            let c = controller(hub)
            await c.accept("b\(n)", await startProposal(hub, args: args))
            if case .refused = c.status("b\(n)") {} else { XCTFail("\(args) was not refused: \(c.status("b\(n)"))") }
        }
        let log = await hub.sentLog
        XCTAssertTrue(log.isEmpty)
    }

    /// A raw start still never goes straight to the printer from a COMMAND card, and the refusal says where a start goes.
    /// MUTATION: delete the `startActions` / `isStartWord` branch -> the wording is the generic one, or the line passes.
    func testARawStartInACommandCardIsRefusedAndPointsToTheStartScreen() async {
        let hub = MockHub(ticking: false)
        await hub.setStateForTest(.idle)
        let id = await hub.firstPrinterId()
        for (n, p) in [ChatProposal(printerId: id, action: "start", args: ["file": .string("a.gcode")], state: .idle),
                       ChatProposal(printerId: id, action: "gcode", args: ["line": .string("SDCARD_PRINT_FILE FILENAME=a.gcode")], state: .idle)].enumerated() {
            let c = controller(hub)
            await c.accept("r\(n)", p)
            guard case .refused(let why) = c.status("r\(n)") else { return XCTFail("not refused: \(c.status("r\(n)"))") }
            XCTAssertTrue(why.contains("start screen"), why)
        }
        let log = await hub.sentLog
        XCTAssertTrue(log.isEmpty)
    }

    /// "Prepare" never slices: it opens the Library model in Make and sends nothing. MUTATION: drop the `open(lib)` call -> not called.
    func testAPrepareProposalOpensTheModelInMakeAndSendsNothing() async {
        let hub = MockHub(ticking: false)
        await hub.setStateForTest(.idle)
        let c = controller(hub)
        var opened: [String] = []
        c.openInMake = { opened.append($0) }
        let p = ChatProposal(printerId: await hub.firstPrinterId(), action: "prepare", state: .idle, title: "Owl needs preparing first",
                             whatHappens: "Open it in Make.", kind: .prepare, libraryId: "m1")
        await c.accept("p", p)
        XCTAssertEqual(opened, ["m1"])
        XCTAssertEqual(c.status("p"), .opened(ChatProposalController.openedWords))
        let log = await hub.sentLog
        XCTAssertTrue(log.isEmpty)
        let none = ChatProposal(printerId: await hub.firstPrinterId(), action: "prepare", state: .idle, kind: .prepare)
        await c.accept("q", none)
        if case .refused = c.status("q") {} else { XCTFail("a prepare with no model must be refused, got \(c.status("q"))") }
        XCTAssertEqual(opened, ["m1"])
    }

    /// The hub's `kind` and `library_id` reach the phone; a missing or unknown kind is a plain command (the strictest handling).
    /// MUTATION: drop `kind` from the decoder -> a start proposal arrives as a command and is refused.
    func testTheHubsKindAndLibraryIdAreDecoded() throws {
        func decode(_ extra: String) throws -> ChatProposal {
            try HubCoding.makeDecoder().decode(ChatProposal.self, from: Data("""
            {"printer_id":"sv08-max","action":"start","args":{"file":"a.gcode"},"state":"idle","title":"t","what_happens":"w","why_risky":"r"\(extra)}
            """.utf8))
        }
        XCTAssertEqual(try decode(#","kind":"start""#).kind, .start)
        XCTAssertEqual(try decode(#","kind":"prepare","library_id":"m9""#).kind, .prepare)
        XCTAssertEqual(try decode(#","kind":"prepare","library_id":"m9""#).libraryId, "m9")
        XCTAssertEqual(try decode("").kind, .command)
        XCTAssertEqual(try decode(#","kind":"something-new""#).kind, .command)
    }

    /// The start card draws its button, and says nothing has started. MUTATION: delete the buttons from `footer` -> no brand-blue ink.
    func testTheStartCardDrawsItsButtonAndSaysNothingHasStarted() {
        let p = ChatProposal(printerId: "u1", action: "start", args: ["file": .string("a.gcode")], state: .idle, title: "Start printing a.gcode",
                             whatHappens: "Open the start screen.", whyRisky: "It cannot be recalled.", kind: .start)
        let live = Self.render(AnyView(ChatProposalCard(proposal: p, status: .offered, actionable: true)), size: CGSize(width: 390, height: 520))
        XCTAssertGreaterThan(Self.count(live, Self.isBlue), 500, "the Start print button is drawn")
        XCTAssertTrue(ChatProposalCard.startNote.contains("Nothing has started"))
    }

    // MARK: 6. It stays decided

    /// MUTATION: skip `decisions.set` -> a relaunch (new controller, same store) offers "Do it" again and a second send happens.
    func testWhatWasDecidedStaysDecidedAfterTheAppIsReopened() async {
        let hub = MockHub(ticking: false)
        await hub.setStateForTest(.printing)
        let p = await tempProposal(hub)
        let d = freshDefaults()
        await controller(hub, defaults: d).accept("x", p)
        let reopened = controller(hub, defaults: d)
        XCTAssertEqual(reopened.status("x"), .sent("Sent earlier."))
        await reopened.accept("x", p)
        let n = await hub.sentLog.count
        XCTAssertEqual(n, 1)
        let other = controller(hub, defaults: d)
        other.decline("y")
        XCTAssertEqual(controller(hub, defaults: d).status("y"), .declined)
    }

    // MARK: 7. Real pixels

    /// MUTATION: delete the buttons from `footer` (or draw them under the card background) -> no brand-blue ink.
    func testTheCardDrawsBothButtonsAndTheCannotBeUndoneLine() {
        let p = ChatProposal(printerId: "sv08-max", action: "temp", state: .printing, title: "Change a heater during a print",
                             whatHappens: "The printer will heat to a new temperature.", whyRisky: "It cannot be taken back.")
        let live = Self.render(AnyView(ChatProposalCard(proposal: p, status: .offered, actionable: true)), size: CGSize(width: 390, height: 520))
        XCTAssertGreaterThan(Self.count(live, Self.isBlue), 500, "the Do it button is drawn")
        XCTAssertGreaterThan(Self.count(live, Self.isRed), 100, "the cannot-be-undone line is drawn in the warning colour")
        let old = Self.render(AnyView(ChatProposalCard(proposal: p, status: .offered, actionable: false)), size: CGSize(width: 390, height: 520))
        XCTAssertEqual(Self.count(old, Self.isBlue), 0, "a proposal from earlier has no Do it button")
    }

    // The tap itself is driven by real touches in `ChatProposalUITests` (ChatUITests.swift): an in-process test cannot synthesise one.


    // MARK: harness

    private static func render(_ v: AnyView, size: CGSize) -> UIImage {
        let host = UIHostingController(rootView: AnyView(v.frame(width: size.width, height: size.height).background(Color.black)))
        host.overrideUserInterfaceStyle = .dark
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.backgroundColor = .black
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.4))
        let image = UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        window.isHidden = true
        return image
    }
    private static func isBlue(_ r: Int, _ g: Int, _ b: Int) -> Bool { b > 200 && b - r > 70 && g > 120 && r < 170 }
    private static func isRed(_ r: Int, _ g: Int, _ b: Int) -> Bool { r > 200 && r - g > 70 && r - b > 70 }
    private static func count(_ image: UIImage, _ test: (Int, Int, Int) -> Bool) -> Int {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4, space: CGColorSpaceCreateDeviceRGB(),
                            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        var n = 0
        for i in stride(from: 0, to: data.count, by: 4) where test(Int(data[i]), Int(data[i + 1]), Int(data[i + 2])) { n += 1 }
        return n
    }
}

// MARK: - Safety-check cards now go to Owlka

/// Safety-check cards are Owlka's now: the app draws none. An `approval` entry
/// in a turn has no printer, so it fails to decode and is dropped, while printer proposals decode as before.
/// MUTATION: bring back an `approval` kind in `ChatProposal.init(from:)` -> the first test goes red.
@MainActor
final class ChatApprovalCardTests: XCTestCase {
    private func decode(_ s: String) throws -> ChatProposal {
        try HubCoding.decode(ChatProposal.self, from: Data(s.utf8))
    }

    func testASafetyCheckCardIsNotDrawnByTheApp() {
        XCTAssertNil(try? decode(#"{"kind": "approval", "card_id": "abc", "title": "Copy a model", "what_happens": "w"}"#))
        let turn = try? HubCoding.decode(ChatTurnRecord.self, from: Data(#"{"role": "assistant", "text": "x", "payload": {"kind": "progress", "proposals": [{"kind": "approval", "card_id": "abc", "title": "t"}]}}"#.utf8))
        XCTAssertEqual(turn?.proposals.count, 0)
    }

    func testAPrinterProposalStillDecodesAsBefore() throws {
        let p = try decode(#"{"printer_id": "u1", "action": "pause", "state": "printing", "title": "Pause"}"#)
        XCTAssertEqual(p.kind, .command)
        XCTAssertEqual(p.printerId, "u1")
    }
}


/// The assistant's **bold** and `code` showed their markup. MUTATION: render `Text(text)` again, or make `ChatMarkdown.inline`
/// return `AttributedString(text)`.
final class ChatMarkdownTests: XCTestCase {
    func testBoldAndCodeLoseTheirMarkupButKeepTheirWords() {
        let a = ChatMarkdown.inline("**Maths:** 1234 × 5678 = **7,006,652**. I ran `python3 -c \"print(1234*5678)\"`.\n\nNext line.")
        let plain = String(a.characters)
        XCTAssertEqual(plain, "Maths: 1234 × 5678 = 7,006,652. I ran python3 -c \"print(1234*5678)\".\n\nNext line.")
        XCTAssertTrue(a.runs.contains { $0.inlinePresentationIntent?.contains(.stronglyEmphasized) == true })
        XCTAssertTrue(a.runs.contains { $0.inlinePresentationIntent?.contains(.code) == true })
    }

    func testTextWithNoMarkupIsUnchanged() {
        XCTAssertEqual(String(ChatMarkdown.inline("The nozzle is at 230 °C.").characters), "The nozzle is at 230 °C.")
    }
}
