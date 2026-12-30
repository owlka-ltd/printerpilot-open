import XCTest
@testable import PrinterPilot

/// READY TO PRINT.
@MainActor
final class ReadyToPrintTests: XCTestCase {
    private func printer(_ id: String, state: PrinterState, online: Bool = true, canStart: Bool = true,
                         job: Printer.Job? = nil) -> Printer {
        Printer(id: id, name: id.uppercased(), family: .bambu, brand: "Bambu Lab", model: "H3C",
                shape: .corexy_enclosed, tier: .full, online: online, state: state, job: job,
                capabilities: canStart ? ["start"] : [])
    }

    private func entry(_ id: String, printingNow: String? = nil) -> QueueEntry {
        QueueEntry(id: id, name: "\(id).gcode.3mf", sizeBytes: 1, targetPrinter: "h3c", kind: .file, queueId: "q-h3c",
                   printingNow: printingNow)
    }

    /// The SECOND file prepared for a free printer is ready too. Before, only the first in line got Start and the globes
    /// file read "available after ..." with nothing to press.
    /// MUTATION: return `.availableAfter` instead of `readyState` for a startable entry with a printer -> red.
    func testEveryPreparedFileOnAFreePrinterIsReady() {
        let p = printer("h3c", state: .idle)
        XCTAssertEqual(JobsByPrinter.state(entry("a"), ready: [], ahead: nil, printer: p), .ready)
        XCTAssertEqual(JobsByPrinter.state(entry("b"), ready: [], ahead: "a", printer: p), .ready)
        XCTAssertEqual(JobsByPrinter.state(entry("c"), ready: [], ahead: nil, printer: printer("h3c", state: .complete)), .ready)
    }

    /// A busy, paused, off or start-less printer: still "Ready to print", saying what it waits for, with no Print.
    /// MUTATION: return `.ready` for every printer state -> red.
    func testABusyPrinterSaysWhatItWaitsFor() {
        let job = Printer.Job(file: "Acorn.gcode", startedAt: nil, progress: 0.3, layer: nil, totalLayers: nil, etaAt: nil)
        guard case .readyLater(let busy) = JobsByPrinter.state(entry("a"), ready: [], ahead: nil,
                                                                printer: printer("h3c", state: .printing, job: job)) else {
            return XCTFail("a printing printer cannot take it now")
        }
        XCTAssertTrue(busy.contains("finishes"), busy)
        guard case .readyLater(let off) = JobsByPrinter.state(entry("a"), ready: [], ahead: nil,
                                                               printer: printer("h3c", state: .idle, online: false)) else {
            return XCTFail("an off printer cannot take it now")
        }
        XCTAssertTrue(off.contains("off"), off)
        guard case .readyLater(let noStart) = JobsByPrinter.state(entry("a"), ready: [], ahead: nil,
                                                                   printer: printer("h3c", state: .idle, canStart: false)) else {
            return XCTFail("a printer the hub cannot start offers no Print")
        }
        XCTAssertTrue(noStart.contains("printer's own screen"), noStart)
    }

    /// A file the printer is printing right now is its Now row, never a ready row as well.
    /// MUTATION: drop the `printingNow == nil` filter in `groups` -> red.
    func testAFileBeingPrintedIsNotListedAsReady() {
        let g = JobsByPrinter.groups(printers: [printer("h3c", state: .printing)],
                                     entries: [entry("globes", printingNow: "h3c"), entry("dragon")], queues: [], running: [])
        XCTAssertEqual(g.first?.next.map(\.id), ["dragon"])
    }

    /// The hub's new fields read, and an older hub (none of them) still reads.
    func testTheNewFieldsDecodeAndOldHubsStillRead() throws {
        let json = """
        {"id":"g","name":"Globes.gcode.3mf","size_bytes":5,"printing_now":"bambu-h3c",
         "loaded":{"state":"on_printer","printer_id":"bambu-h3c","printer_name":"Bambu H3C","sentence":"On the H3C, ready to print."},
         "plan":{"time_s":56520,"grams":412.4,"bed_c":55,
                 "colours":{"rows":[{"need":{"hex":"#8BD5EE","type":"PLA","grams":120.5,"name":"light blue"}}]}}}
        """
        let e = try HubCoding.makeDecoder().decode(QueueEntry.self, from: Data(json.utf8))
        XCTAssertEqual(e.printingNow, "bambu-h3c")
        XCTAssertEqual(e.loaded?.isOnPrinter, true)
        XCTAssertEqual(e.plan?.bedC, 55)
        XCTAssertEqual(e.plan?.colours?.rows.first?.need.name, "light blue")
        XCTAssertEqual(e.plan?.colours?.rows.first?.need.grams, 120.5)
        let old = try HubCoding.makeDecoder().decode(QueueEntry.self, from: Data(#"{"id":"o","name":"x.gcode"}"#.utf8))
        XCTAssertNil(old.loaded); XCTAssertNil(old.printingNow); XCTAssertNil(old.plan)

        let tools = try HubCoding.makeDecoder().decode(FileTools.self, from: Data("""
        {"file":"g","needs_mapping":true,"mapping_kind":"bambu_trays","missing_sentence":"Green and red are not loaded.",
         "missing_colours":["green","red"],"bed_c":55,"time_s":100,"grams":12,
         "tools":[{"tool":0,"filament":1,"needs_colour_hex":"#39FF14","needs_colour_name":"green","grams":30,"missing":true,"heads":[]}]}
        """.utf8))
        XCTAssertEqual(tools.missingSentence, "Green and red are not loaded.")
        XCTAssertEqual(tools.missingColours, ["green", "red"])
        XCTAssertEqual(tools.tools.first?.needsColourName, "green")
        XCTAssertEqual(tools.tools.first?.missing, true)
    }

    /// The sheet's facts line, the missing colours in words, and the 50 °C floor held on the phone too.
    /// MUTATION: make `coldBed` always false -> red.
    func testTheStartSheetFacts() {
        var plan = EntryPlan(timeS: 56520, grams: 412, bedC: 55)
        plan.colours = .init(rows: [
            .init(need: .init(hex: "#39FF14", type: "PLA", grams: 30, name: "green"), slot: 1, loaded: .init(hex: "#F8FF80", type: "PLA", name: "PLA"),
                  match: .init(band: "same_family")),
            .init(need: .init(hex: "#E72F1D", type: "PLA", grams: 20, name: "red"), slot: nil, loaded: nil, match: nil),
            .init(need: .init(hex: "#F4C032", type: "PLA", grams: 50, name: "yellow"), slot: 2, loaded: .init(hex: "#F8FF80", type: "PLA", name: "PLA"),
                  match: .init(band: "near")),
        ])
        let e = QueueEntry(id: "g", name: "Globes.gcode.3mf", sizeBytes: 1, plan: plan)
        let f = PrintStartFacts(entry: e, printerName: "Bambu H3C", tools: nil)
        XCTAssertEqual(f.line, "15h 42m · 412 g · bed 55°C")
        XCTAssertEqual(f.missingSentence, "Green and red are not loaded.")
        XCTAssertFalse(f.coldBed)
        var cold = plan; cold.bedC = 35
        XCTAssertTrue(PrintStartFacts(entry: QueueEntry(id: "c", name: "c", sizeBytes: 1, plan: cold), printerName: nil, tools: nil).coldBed)
    }
}

/// UNTAGGED REELS. The H3C's untagged spools report whatever colour was last typed in; the sheet must say it isn't sure, never
/// match or clash on it.
@MainActor
final class UnconfirmedReelColourTests: XCTestCase {
    /// MUTATION: drop the `colourConfirmed == false` branch in `trayMatch` or `colourMismatches` -> red.
    func testAnUntaggedReelIsNeverAMatchOrAClash() throws {
        let tools = try HubCoding.makeDecoder().decode(FileTools.self, from: Data("""
        {"file":"g","needs_mapping":true,"mapping_kind":"bambu_trays","colours_confirmed":false,
         "heads":[{"head":516,"colour_hex":"#E8AFCF","type":"PLA","colour_confirmed":false}],
         "tools":[{"tool":0,"filament":1,"needs_colour_hex":"#8BD5EE","needs_type":"PLA","suggested_head":516,
                   "heads":[{"head":516,"colour_band":"look","type_ok":true,"tool_ok":true}]}]}
        """.utf8))
        let m = ColourMapModel(tools: tools)
        XCTAssertEqual(m.chosenHead(for: 0), 516)
        // Never a tick on a typed-in colour; a far one says "check", but never asks "use anyway".
        XCTAssertEqual(m.match(head: 516, for: tools.tools[0])?.tone, .caution)
        XCTAssertEqual(m.match(head: 516, for: tools.tools[0])?.phrase, ColourMapModel.notCloseWords)
        XCTAssertNil(m.colourMismatchQuestion, "an unconfirmed colour asks no 'use anyway' question")
        XCTAssertEqual(PrintStartFacts(entry: nil, printerName: nil, tools: tools).missingSentence, PrintStartFacts.notSure)
    }
}

final class StartSheetBedUnknownTests: XCTestCase {
    /// A bed of 0 is "not known", never a cold bed that hides Start. MUTATION: drop the `b > 0` guard -> red.
    @MainActor func testABedOfZeroIsNotCold() {
        let e = QueueEntry(id: "z", name: "z", sizeBytes: 1, plan: EntryPlan(bedC: 0))
        XCTAssertFalse(PrintStartFacts(entry: e, printerName: nil, tools: nil).coldBed)
    }
}

final class TrayBandWordsTests: XCTestCase {
    /// The widest "family" band never claims the same colour (yellow vs light blue fell in it on the live H3C).
    /// MUTATION: restore "The same colour, a different shade" -> red.
    func testTheFamilyBandDoesNotClaimTheSameColour() {
        XCTAssertFalse(ColourMapModel.bandWords("same_family").lowercased().contains("same colour"))
    }

    /// Pink proposed on an orange reel read "A very close colour" with a tick. On a reel printer only a real match ticks.
    /// MUTATION: return `.good` for "near" in `trayTone` -> red.
    func testOnlyARealMatchTicksOnAReelPrinter() {
        XCTAssertEqual(ColourMapModel.trayTone("identical"), .good)
        XCTAssertEqual(ColourMapModel.trayTone("same_shade"), .good)
        XCTAssertEqual(ColourMapModel.trayTone("near"), .caution)
        XCTAssertEqual(ColourMapModel.trayTone("same_family"), .caution)
        XCTAssertTrue(ColourMapModel.bandWords("near").contains("check"))
    }
}

@MainActor
final class StartOnPrinterTests: XCTestCase {
    /// "Can't start yet: Bambu H3C cannot start a print from here" was a dead end; then (build 76) the row carried the hub's
    /// whole six-line how-to. The row now says where the file is in one short line; the steps are in the start sheet.
    /// MUTATION: drop the `startOnPrinter` line in `readyState` -> the generic sentence; or return the hub's sentence -> red.
    func testTheRowSaysWhereItIsInOneShortLine() throws {
        let e = try HubCoding.makeDecoder().decode(QueueEntry.self, from: Data("""
        {"id":"z","name":"Borealis.gcode.3mf","target_printer":"h3c","queue_id":"q","blocked_reason":"x",
         "start_on_printer":"It is on the Bambu H3C. Start it on the printer's screen: open Files, choose Borealis, then tap Print."}
        """.utf8))
        let p = Printer(id: "h3c", name: "Bambu H3C", family: .bambu, brand: "Bambu Lab", model: "H3C", shape: .corexy_enclosed,
                        tier: .full, online: true, state: .complete, capabilities: ["status", "files"])
        guard case .readyLater(let words) = JobsByPrinter.state(e, ready: [], ahead: nil, printer: p) else {
            return XCTFail("no Print where PrinterPilot cannot start it")
        }
        XCTAssertEqual(words, "start it on the printer's screen", "no copy recorded on the printer: where to start it, nothing more")
        var on = e
        on.loaded = .init(state: "on_printer", printerId: "h3c", printerName: "Bambu H3C", sentence: "On the Bambu H3C, ready to print.")
        XCTAssertEqual(JobsByPrinter.onPrinterLine(on, printer: p), "start it on the printer")
        XCTAssertNil(JobsByPrinter.loadedLine(on), "the status line already says it is on the printer")
        var failed = e
        failed.loaded = .init(state: "failed", printerId: "h3c", printerName: "Bambu H3C", sentence: "Could not put it on the Bambu H3C: x.")
        XCTAssertEqual(JobsByPrinter.onPrinterLine(failed, printer: p), "not on the printer yet")
        XCTAssertEqual(JobsByPrinter.loadedLine(failed), "Could not put it on the Bambu H3C: x.", "a failed send is always said")
        for w in [words, JobsByPrinter.onPrinterLine(on, printer: p)] {
            XCTAssertFalse(w.contains("Developer Mode") || w.contains("open Files"), w)
        }
    }

    /// The steps and the Developer Mode text arrive as their own fields, for the sheet to say once each.
    func testTheHowToArrivesInTwoParts() throws {
        let e = try HubCoding.makeDecoder().decode(QueueEntry.self, from: Data("""
        {"id":"z","name":"Z.gcode.3mf","start_on_printer":"whole","start_on_printer_steps":"On the printer's screen: open Files.",
         "start_from_app":"To start it from PrinterPilot instead, turn on Developer Mode."}
        """.utf8))
        XCTAssertEqual(e.startOnPrinterSteps, "On the printer's screen: open Files.")
        XCTAssertEqual(e.startFromApp, "To start it from PrinterPilot instead, turn on Developer Mode.")
    }
}

/// THE ROW AND HEADER AFTER "UX is poor".
final class JobsUXFixTests: XCTestCase {
    /// "Everything done by Wed 00:34" over two jobs nobody had started was false.
    /// MUTATION: return "Everything done by ..." whenever a time is known -> red.
    func testTheHeaderNeverFoldsUnstartedJobsIntoAFinishTime() {
        XCTAssertEqual(JobsByPrinter.headerLine(lastFinishWords: "Wed 00:34", notStarted: 0), "Everything done by Wed 00:34")
        XCTAssertEqual(JobsByPrinter.headerLine(lastFinishWords: "Wed 00:34", notStarted: 2),
                       "Printing till Wed 00:34")
        XCTAssertEqual(JobsByPrinter.headerLine(lastFinishWords: nil, notStarted: 1), "1 job not started")
        XCTAssertEqual(JobsByPrinter.headerLine(lastFinishWords: nil, notStarted: 0), "")
    }

    /// The bar has one line and cuts off past about 29 characters, so a finish on a later day is said short.
    /// MUTATION: put the long words in the header -> red.
    func testTheHeaderFitsItsOneLineForAFinishOnALaterDay() {
        let later = "Wednesday 30th at 21:38"
        XCTAssertEqual(JobsByPrinter.headerLine(lastFinishWords: later, notStarted: 0), "All done by Wed 30th 21:38")
        XCTAssertEqual(JobsByPrinter.headerLine(lastFinishWords: later, notStarted: 2), "Printing till Wed 30th 21:38")
        XCTAssertEqual(JobsByPrinter.headerLine(lastFinishWords: "21:38 +1", notStarted: 0), "Everything done by 21:38 +1")
        for same in ["21:38", "21:38 +1", "Wed 30th 21:38", "Finishing"] { XCTAssertEqual(FinishWords.tightened(same), same) }
    }

    /// "PrinterPilot isn't sure what's loaded ..." was on one row twice: as the colours note and as a warning.
    /// MUTATION: return the note unconditionally from `colourNoteToShow` -> red.
    func testTheUnsureSentenceIsSaidOnceOnARow() {
        let unsure = "PrinterPilot isn't sure what's loaded in slots 1 and 2, so check the printer before you start."
        var plan = EntryPlan(warnings: [unsure])
        plan.colours = .init(rows: [.init(need: .init(hex: "#000000", type: "PLA"), slot: 1, loaded: nil, match: nil)], note: unsure)
        XCTAssertNil(QueueText.colourNoteToShow(plan))
        plan.warnings = []
        XCTAssertEqual(QueueText.colourNoteToShow(plan), unsure)
    }
}

/// PROPOSED, NOT "CHOOSE A TRAY" (six red "Choose a tray" rows on untagged reels).
@MainActor
final class TrayProposalTests: XCTestCase {
    /// The hub proposes a reel for every colour from the reported colours; the sheet pre-selects each, marks it a proposal,
    /// and Start is possible without picking every row by hand. MUTATION: skip pre-selecting an unconfirmed suggestion -> red.
    func testUntaggedProposalsArePreselectedAndMarked() throws {
        let tools = try HubCoding.makeDecoder().decode(FileTools.self, from: Data("""
        {"file":"z","needs_mapping":true,"mapping_kind":"bambu_trays","colours_confirmed":false,
         "heads":[{"head":516,"colour_hex":"#E8AFCF","type":"PLA","colour_confirmed":false},
                  {"head":518,"colour_hex":"#FF9D5B","type":"PLA","colour_confirmed":true}],
         "tools":[{"tool":0,"filament":1,"needs_colour_hex":"#594177","needs_type":"PLA","suggested_head":516,
                   "suggestion_basis":"reported_colour","uncertain":true,
                   "heads":[{"head":516,"colour_band":"look","type_ok":true,"tool_ok":true},
                            {"head":518,"colour_band":"look","type_ok":true,"tool_ok":true}]},
                  {"tool":1,"filament":2,"needs_colour_hex":"#FF9D5B","needs_type":"PLA","suggested_head":518,
                   "suggestion_basis":"reported_colour","uncertain":true,
                   "heads":[{"head":516,"colour_band":"look","type_ok":true,"tool_ok":true},
                            {"head":518,"colour_band":"identical","type_ok":true,"tool_ok":true}]}]}
        """.utf8))
        let m = ColourMapModel(tools: tools)
        XCTAssertEqual(m.chosenHead(for: 0), 516)
        XCTAssertEqual(m.chosenHead(for: 1), 518)
        XCTAssertTrue(m.isProposal)
        XCTAssertTrue(m.canStart)
        XCTAssertEqual(LoadedReelsStrip.shortLabel("AMS 1, slot 5"), "Slot 5")
        XCTAssertEqual(LoadedReelsStrip.shortLabel("AMS 2, slot 1"), "AMS 2, slot 1")
    }
}
