import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// THE DYNAMIC ISLAND SHOWS EVERY RUNNING PRINT.
///
/// The design is "x / y printing", then a name and its finish time. A widget
/// has no run loop, so nothing in it can scroll; the name may be cut short.
///
/// These tests are in three parts, because three different things could be wrong:
///
/// 1. **The rules** — which print the compact pair names, what the count says, what a stopped print
///    says instead of a time. Pure functions, so they are arithmetic rather than opinion.
/// 2. **The layout** — that it FITS. The compact regions are a few dozen points wide and this app
///    already has a card 20 pt wider than the screen at Accessibility XL, so clipping is treated as
///    a failure and not a cosmetic note.
/// 3. **The colour** — that it actually renders blue, and amber when a print has stopped. Read off
///    rendered pixels, because the user is looking at a screen and not at a diff.
final class PrintIslandTests: XCTestCase {
    /// 2025-12-29 09:20:00 UTC, computed from the number.
    private let now = Date(timeIntervalSince1970: 1_767_000_000)   // 2025-12-29 09:20:00 UTC

    private var utc: Calendar {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = TimeZone(identifier: "UTC")!
        return c
    }

    /// The brand blue, `Theme.markLightHex`, as the printers in the user's hub actually carry it.
    private static let blueHex = "#3D9BFF"

    private func snap(_ id: String, name: String? = nil, colour: String = PrintIslandTests.blueHex,
                      progress: Double = 0.5, eta: Date?, quality: PrintEtaQuality = .exact,
                      state: String = "Printing", file: String = "bracket.gcode",
                      outcome: PrintActivityOutcome? = nil) -> PrintSnapshot {
        PrintSnapshot(printerId: id, printerName: name ?? id.uppercased(), colourHex: colour,
                      fileName: file, progress: progress, layer: nil, totalLayers: nil,
                      eta: PrintEta(quality: quality, at: eta), stateLabel: state, outcome: outcome)
    }

    private func at(_ minutes: Double) -> Date { now.addingTimeInterval(minutes * 60) }

    // MARK: - 1. The rules

    /// THE SHAPE FLIP IS THE FIX, AND IT IS WHAT THIS WHOLE CHANGE RESTS ON.
    ///
    /// iOS draws the Dynamic Island's compact presentation only when exactly ONE Live Activity is
    /// active; with two or more it shows two `minimal` pills. So one activity per print could not
    /// render a compact leading view at all, whatever was written in it.
    ///
    /// MUTATION: `PrintActivityShape.current = .perPrint`.
    func testOneActivityCarriesEveryPrintSoTheCompactRegionsCanExistAtAll() {
        XCTAssertEqual(PrintActivityShape.current, .fleet,
                       "with one activity per print iOS never draws the compact pair, so the Island cannot show the name, the count or the ETA")
    }

    /// MUTATION: `islandLead` -> `prints.first`.
    func testTheCompactPairNamesTheStoppedPrinterAheadOfTheSoonestOne() {
        let prints = [snap("sv08", eta: at(30)),
                      snap("u1", eta: at(300), state: PrinterStateLabel.paused)]
        XCTAssertEqual(PrintSurfaceText.islandLead(prints)?.printerId, "u1",
                       "an amber Island that names a healthy printer is a riddle")
    }

    /// MUTATION: `islandLead` -> `prints.first(where: needsAttention)` with no fallback.
    func testWithNothingWrongTheCompactPairNamesTheSoonestToFinish() {
        let prints = [snap("sv08", eta: at(30)), snap("u1", eta: at(300))]
        XCTAssertEqual(PrintSurfaceText.islandLead(prints)?.printerId, "sv08")
    }

    /// MUTATION: drop the `printerCount > 1` guard.
    func testTheCountSaysHowManyOfHisPrintersAreRunningAndSaysNothingWhenHeHasOne() {
        XCTAssertEqual(PrintSurfaceText.islandCount(running: 2, printerCount: 3), "2/3")
        XCTAssertEqual(PrintSurfaceText.islandCount(running: 3, printerCount: 3), "3/3")
        XCTAssertNil(PrintSurfaceText.islandCount(running: 1, printerCount: 1),
                     "'1/1' spends the narrowest space on the screen telling him what he knows")
        XCTAssertNil(PrintSurfaceText.islandCount(running: 1, printerCount: 0),
                     "an absent printer count must not become a count built from a zero")
        XCTAssertNil(PrintSurfaceText.islandCount(running: 0, printerCount: 3))
    }

    /// MUTATION: `max(running, printerCount)` -> `printerCount`.
    func testACountCannotComeOutBackwards() {
        XCTAssertEqual(PrintSurfaceText.islandCount(running: 3, printerCount: 2), "3/3",
                       "'3/2' is nonsense; a push that crossed a printer being added must not produce it")
    }

    /// MUTATION: `islandTrailing` -> always `etaIsland`.
    func testAPausedPrintSaysSoWhereItsFinishTimeWouldGo() {
        let paused = snap("u1", eta: at(300), state: PrinterStateLabel.paused)
        XCTAssertEqual(PrintSurfaceText.islandTrailing(paused), "Paused",
                       "the printer is not moving, so a clock time drifts by a minute a minute")
        // 09:20 + 30 min. This read "09:10" until then and failed on its first ever run: the expected value
        // was arithmetic done from the WRONG COMMENT on `now` (see above), which claimed 08:40. The code was
        // right and the test was not.
        XCTAssertEqual(PrintSurfaceText.islandTrailing(snap("sv08", eta: at(30)), calendar: utc), "09:50")
    }

    /// A ROUGH ESTIMATE IS STILL A TIME, AND A FAULT IS NOT. The distinction the user asked for: behind
    /// because it is slow reads differently from behind because it broke.
    /// MUTATION: `needsAttention` -> include `.rough` / `.estimating`.
    func testBeingSlowOrUnknownIsNotTheSameAsHavingStopped() {
        XCTAssertFalse(snap("a", eta: at(600), quality: .rough).needsAttention,
                       "a rough estimate is slow or unknown, not broken")
        XCTAssertFalse(snap("b", eta: nil, quality: .estimating).needsAttention)
        XCTAssertFalse(snap("c", eta: nil, quality: .finishing).needsAttention)
        XCTAssertTrue(snap("d", eta: at(10), state: PrinterStateLabel.paused).needsAttention)
        XCTAssertTrue(snap("e", eta: nil, quality: .estimating, outcome: .failed).needsAttention)
        XCTAssertTrue(snap("f", eta: nil, quality: .estimating, outcome: .lostTrack).needsAttention)
        XCTAssertFalse(snap("g", eta: nil, quality: .estimating, outcome: .finished).needsAttention,
                       "a finish is good news")
        XCTAssertFalse(snap("h", eta: nil, quality: .estimating, outcome: .cancelled).needsAttention,
                       "a cancellation is something he did on purpose")
    }

    /// MUTATION: `etaIsland` -> `etaCompact`.
    func testTheOneWordTheIslandShortensIsTheOneThatDoesNotFit() {
        let finishing = PrintEta(quality: .finishing, at: nil)
        XCTAssertEqual(PrintActivityText.etaCompact(finishing), "finishing")
        XCTAssertEqual(PrintActivityText.etaIsland(finishing), "soon")
        // Everything else is character-for-character the same, or the Island and the lock screen
        // would show two different answers for one print.
        for eta in [PrintEta(quality: .exact, at: at(30)),
                    PrintEta(quality: .rough, at: at(30)),
                    PrintEta.unknown] {
            XCTAssertEqual(PrintActivityText.etaIsland(eta, calendar: utc),
                           PrintActivityText.etaCompact(eta, calendar: utc))
        }
    }

    /// MUTATION: `runningCount: ordered.count` -> `rows.count`.
    func testTheCountIsNotCappedEvenThoughTheRowsAre() {
        let printers = (0..<10).map { i in
            Printer(id: "p\(i)", name: "P\(i)", colour: Self.blueHex, family: .moonraker, brand: "b",
                    model: "m", shape: .bedslinger, tier: .full, online: true, state: .printing,
                    job: .init(file: "f.gcode", startedAt: nil, progress: 0.4, layer: nil,
                               totalLayers: nil, etaAt: at(Double(i) * 10), etaConfidence: nil,
                               elapsedS: nil, remainingS: nil, etaMethod: nil))
        }
        let content = PrintActivityPlanner.fleetContent(for: printers, now: now)
        XCTAssertEqual(content?.prints.count, PrintActivityShape.fleetRowLimit, "rows are capped")
        XCTAssertEqual(content?.runningCount, 10, "the count is not — '8/10' while ten run is a wrong count")
        XCTAssertEqual(content?.printerCount, 10)
        XCTAssertEqual(PrintSurfaceText.islandOverflow(shown: 4, running: 7), "+3 more printing")
        XCTAssertNil(PrintSurfaceText.islandOverflow(shown: 3, running: 3))
    }

    /// A HUB ONE VERSION BEHIND THE APP MUST NOT BREAK THE TILE. ActivityKit decodes a pushed update
    /// ON THE PHONE and a missing key fails the whole decode there, silently, leaving the card on
    /// its old contents. So the two counts are defaulted rather than required.
    /// MUTATION: delete the custom `init(from:)` so the keys become required.
    func testAnOlderHubsPushStillDecodesAndOnlyLosesTheCount() throws {
        let json = """
        {"prints":[{"printerId":"sv08","printerName":"SV08 Max","colourHex":"#6BB5FF",
        "fileName":"a.gcode","progress":0.5,"eta":{"quality":"exact","at":1767001800},
        "stateLabel":"Printing"}],"updatedAt":1767000000}
        """
        let state = try JSONDecoder().decode(PrintActivityAttributes.ContentState.self,
                                             from: Data(json.utf8))
        XCTAssertEqual(state.prints.count, 1)
        XCTAssertEqual(state.printerCount, 0)
        XCTAssertNil(PrintSurfaceText.islandCount(running: 1, printerCount: state.printerCount),
                     "an old hub costs the count and nothing else")
    }

    /// THE RESERVED ID IS SHARED WITH THE HUB, AND A MISMATCH IS INVISIBLE FROM EITHER SIDE.
    /// `POST /v1/live-activity-token` refuses an id that is not a printer it knows, so a fleet
    /// activity whose id the hub does not reserve gets a 404 — and then the hub has nothing to push
    /// to and the tile stops updating whenever the app is closed.
    /// MUTATION: change `fleetActivityId` to "__fleet2__".
    func testTheFleetActivityIdIsTheSameStringTheHubReserves() throws {
        let url = try XCTUnwrap(Self.repoRoot?.appendingPathComponent("hub/printerpilot_hub/state.py"))
        let source = try String(contentsOf: url, encoding: .utf8)
        XCTAssertTrue(source.contains("FLEET_ACTIVITY_ID = \"\(PrintActivityShape.fleetActivityId)\""),
                      "state.py does not reserve \(PrintActivityShape.fleetActivityId); the token handover will 404")
    }

    /// Walks up from this test file to the repo root. Nil rather than a guess if it is not found.
    private static var repoRoot: URL? {
        var dir = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        for _ in 0..<6 {
            dir = dir.deletingLastPathComponent()
            if FileManager.default.fileExists(atPath: dir.appendingPathComponent("hub/printerpilot_hub/state.py").path) {
                return dir
            }
        }
        return nil
    }

    // MARK: - 2. The layout, at the extremes

    /// Every string the compact regions can hold, measured against the budget at the type size the
    /// views actually use.
    ///
    /// WHY A MEASUREMENT AND NOT AN EYEBALL: the Island is a hardware cutout, so a region that asks
    /// for more than it has gets its text cut, and "it looked fine in the simulator" is how a name
    /// clips on his phone. `PrintIslandMetrics.compactWidth` is a deliberately conservative figure —
    /// Apple does not publish one — so anything that fits here fits everywhere.
    /// MUTATION: `compactFontSize` 11 -> 13.
    func testEveryStringTheCompactTrailingRegionCanShowFitsTheBudget() {
        let font = UIFont.monospacedDigitSystemFont(ofSize: PrintIslandMetrics.compactFontSize,
                                                    weight: .semibold)
        let cases: [PrintSnapshot] = [
            snap("a", eta: at(30)),                                            // 09:10
            snap("b", eta: at(30), quality: .rough),                           // ~09:10
            snap("c", eta: nil, quality: .estimating),                         // --:--
            snap("d", eta: nil, quality: .finishing),                          // soon
            snap("e", eta: at(10), state: PrinterStateLabel.paused),           // Paused
            snap("f", eta: nil, quality: .estimating, outcome: .failed),       // Failed
            snap("g", eta: nil, quality: .estimating, outcome: .lostTrack),    // Lost
            snap("h", eta: nil, quality: .estimating, outcome: .cancelled),    // Stopped
            snap("i", eta: nil, quality: .estimating, outcome: .finished),     // Done
            // Another day is two short lines at the smaller size, which is what keeps it inside the budget.
            snap("j", eta: at(60 * 20)),                                       // 05:20 / +1
            snap("k", eta: at(60 * 20), quality: .rough),                      // ~05:20 / +1
            snap("l", eta: at(60 * 24 * 1), quality: .rough),                  // tomorrow
            snap("m", eta: at(60 * 24 * 2), quality: .rough),                  // Wed 31st / ~09:20
            snap("n", eta: at(60 * 24 * 25), quality: .rough),                 // Fri 23rd
            snap("o", eta: at(60 * 24 * 30)),                                  // Wed 28th, the widest
        ]
        let small = UIFont.monospacedDigitSystemFont(ofSize: PrintIslandMetrics.compactTwoLineFontSize,
                                                     weight: .semibold)
        for p in cases {
            let s = PrintSurfaceText.islandTrailing(p, now: now, calendar: utc)
            let w = (s as NSString).size(withAttributes: [.font: s.contains("\n") ? small : font]).width
            XCTAssertLessThanOrEqual(w, PrintIslandMetrics.compactWidth,
                                     "the trailing region would clip \"\(s)\" (\(String(format: "%.1f", w)) pt)")
        }
    }

    /// The names the user's three printers actually carry, plus the count, in the leading region.
    ///
    /// WHAT HAD TO BE CUT, AND THIS TEST IS WHERE IT IS WRITTEN DOWN. "SV08 Max 2/3" does not fit —
    /// nothing like it does — so the NAME is truncated by the system and the count never is. These
    /// are the measurements that decided it, so a later edit that makes the name longer or the type
    /// bigger fails here instead of on his phone.
    func testTheLeadingRegionFitsAShortNameWholeAndTruncatesALongOne() {
        let font = UIFont.systemFont(ofSize: PrintIslandMetrics.compactFontSize, weight: .semibold)
        func width(_ s: String) -> CGFloat { (s as NSString).size(withAttributes: [.font: font]).width }

        // The count alone always fits, with room to spare, which is why it is the part that is kept.
        XCTAssertLessThan(width("3/3"), PrintIslandMetrics.compactWidth / 2)

        // ONLY A TWO-CHARACTER NAME SURVIVES WHOLE beside the count. Measured: "U1 2/3" is 34.7 pt
        // and "A1 2/3" is 33.8 pt.
        for name in ["U1", "A1"] {
            XCTAssertLessThanOrEqual(width("\(name) 2/3"), PrintIslandMetrics.compactWidth,
                                     "\"\(name) 2/3\" should fit whole")
        }
        // EVERY NAME HIS PRINTERS ACTUALLY CARRY IS TRUNCATED, and this is where that is written
        // down rather than discovered. "SV08 2/3" alone is 50.6 pt — so even the short form of the
        // shortest of the three does not fit, which is why the name is truncated by the system and
        // the count is `fixedSize` and never is.
        for name in ["SV08", "SV08 Max", "Snapmaker U1", "Bambu A1"] {
            XCTAssertGreaterThan(width("\(name) 2/3"), PrintIslandMetrics.compactWidth,
                                 "if this now fits, the budget or the type size moved — re-read the cut")
        }
        // The count is NOT capped (`runningCount` is the true number running), so it is measured up
        // to a two-digit fleet. At "10/10" it still leaves room for a character or two of name; a
        // customer with a hundred printers would lose the name entirely, which is a trade this app
        // has not had to make and would notice here first.
        for count in ["2/3", "5/5", "10/10"] {
            XCTAssertLessThan(width(count), PrintIslandMetrics.compactWidth,
                              "the count alone must always fit; it is the part that is never truncated")
        }
    }

    /// THE COMPACT REGIONS DO NOT GROW WITH DYNAMIC TYPE, AND THAT IS THE ONE ACCESSIBILITY
    /// CONCESSION IN THIS CHANGE.
    ///
    /// The Island's width is fixed in hardware. Type that scaled would be clipped by the cutout
    /// rather than reflowed, so the compact pair uses a fixed size — and everything with room to
    /// grow honours Dynamic Type in full (the two tests below).
    /// MUTATION: `.font(.system(size: compactFontSize, weight: .semibold))` -> `.font(.caption2)`.
    @MainActor
    func testTheCompactPairIsTheSameSizeAtTheLargestAccessibilityTextSize() {
        let prints = [snap("sv08", name: "SV08 Max", eta: at(30)), snap("u1", eta: at(300))]
        let normal = Self.measure(IslandCompactLeading(prints: prints, printerCount: 3, runningCount: 2),
                                  width: 200, category: .large)
        let huge = Self.measure(IslandCompactLeading(prints: prints, printerCount: 3, runningCount: 2),
                                width: 200, category: .accessibilityExtraExtraExtraLarge)
        XCTAssertEqual(normal.height, huge.height, accuracy: 0.5,
                       "the compact region grew with Dynamic Type; the cutout cannot, so it would clip")
        XCTAssertLessThanOrEqual(huge.width, PrintIslandMetrics.compactWidth + 0.5)
    }

    /// The extremes: one print, four prints, a name far longer than any printer has, and every text
    /// size up to the largest.
    ///
    /// A CARD WIDER THAN ITS SCREEN IS A LIVE BUG ELSEWHERE IN THIS APP TODAY — 406.5 pt of content
    /// on a 402 pt screen at Accessibility XL — so this is measured, twice, two different ways.
    ///
    /// **WHY NOT JUST `sizeThatFits`, WHICH IS WHAT THIS TEST DID FIRST.** Both views end in
    /// `.frame(maxWidth: .infinity)`, so they ACCEPT whatever width they are proposed and
    /// `sizeThatFits` hands the proposal straight back. `XCTAssertLessThanOrEqual(measured, proposed)`
    /// was therefore true by construction — a test that could not fail, which pins nothing. An
    /// independent review caught it before the suite ever ran.
    ///
    /// So instead:
    ///
    /// 1. **The MINIMUM width the row content will compress to.** Proposing a 1 pt width makes the
    ///    layout report the smallest it can be; incompressible content (a `fixedSize` label, an
    ///    image with a fixed frame, padding that does not yield) shows up as a minimum larger than
    ///    the space available. That is the 406.5 pt failure mode, measured at its source —
    ///    `PrintRowView`, which has no `maxWidth: .infinity` to hide behind.
    /// 2. **Ink at the edge of a rendered card.** `LockScreenCard` pads by 14 pt, so a clean render
    ///    leaves its outermost columns blank. Anything drawn in them means the content outgrew the
    ///    card and SwiftUI clipped it, which is what the phone would show.
    @MainActor
    func testTheExpandedIslandAndTheLockScreenNeverOverflowAtAnyTextSize() {
        let long = "Bambu Lab A1 mini in the corner by the window"
        let four = [snap("sv08", name: "SV08 Max", eta: at(30)),
                    snap("u1", name: long, eta: at(90), state: PrinterStateLabel.paused),
                    snap("a1", name: "Bambu A1", eta: at(200), quality: .rough),
                    snap("p4", name: "Prusa MK4S", eta: nil, quality: .estimating,
                         file: "a-file-name-nobody-would-choose-but-which-exists.gcode")]
        let one = [four[0]]

        // The expanded Island is about as wide as the phone less its margins; the lock-screen card
        // gets the notification width. Both are the narrow end of what ships.
        let narrowest: CGFloat = 350
        for category in [ContentSizeCategory.large, .extraExtraExtraLarge,
                         .accessibilityExtraLarge, .accessibilityExtraExtraExtraLarge] {
            // 1. Nothing in a row refuses to compress.
            for p in four {
                let floorWidth = Self.measure(PrintRowView(print: p, now: now, onDark: true),
                                              width: 1, category: category).width
                XCTAssertLessThanOrEqual(floorWidth, narrowest,
                    "\(category): a row for \(p.printerName) will not compress below \(String(format: "%.1f", floorWidth)) pt, and it has \(narrowest) pt")
            }
            // 2. Nothing is clipped at the lock-screen card's edge.
            //
            // THE CARD ONLY, not the expanded Island: the card pads by 14 pt so its outer columns
            // are blank when all is well, whereas the Island's rows are meant to span the full
            // width — a progress bar touching the edge there is the design, so the same assertion
            // would fail on correct code. The Island is covered by (1), which measures the rows
            // themselves and is where an incompressible row would actually show up.
            for (label, prints) in [("one print", one), ("four prints", four)] {
                let size = CGSize(width: narrowest, height: 800)
                let image = Self.render(AnyView(LockScreenCard(prints: prints, now: now,
                                                               runningCount: prints.count, stale: true)),
                                        size: size, category: category)
                // "nothing is drawn at the edge" is only evidence if something was drawn at all.
                Self.assertRendered(image, "lock screen, \(label), \(category)")
                XCTAssertFalse(Self.hasInk(image, xRange: (Int(narrowest) - 2)..<Int(narrowest)),
                    "lock screen, \(label), \(category): something is drawn in the last 2 pt, so the content outgrew \(narrowest) pt and was clipped")
            }
        }
    }

    // MARK: - 2b. The lock screen fits Apple's ceiling at every count

    /// The user's three printers, as his lock screen showed them at 21:31, plus five more with realistic
    /// names so the eight-printer case is not eight copies of one row.
    private func fleet(_ n: Int) -> [PrintSnapshot] {
        let all = [
            snap("bambu-a1", name: "Bambu A1", progress: 0.19, eta: at(118), quality: .rough,
                 file: "Sample Gear Cube - Print In Place"),
            snap("snapmaker-u1", name: "Snapmaker U1", progress: 0.76, eta: at(60 * 24), quality: .rough,
                 file: "Macaroon_fidget-U1-9up.gcode"),
            snap("sv08-max", name: "SV08 Max", progress: 0.06, eta: at(60 * 41), quality: .rough,
                 file: "16x_Wyverns_60pct_SV08Max.gcode"),
            snap("k1", name: "Creality K1 Max", progress: 0.42, eta: at(200), file: "bracket.gcode"),
            snap("mk4", name: "Prusa MK4S", progress: 0.88, eta: nil, quality: .finishing, file: "x.gcode"),
            snap("x1", name: "Bambu X1C", progress: 0.33, eta: at(400), state: PrinterStateLabel.paused),
            snap("a1m", name: "Bambu A1 mini", progress: 0.51, eta: nil, quality: .estimating),
            snap("q1", name: "Qidi Q1 Pro", progress: 0.05, eta: at(3000), quality: .rough),
        ]
        return Array(all.prefix(n))
    }

    /// NOTHING IS CLIPPED, AT ONE TO EIGHT PRINTERS. iOS gives a lock-screen Live Activity at most
    /// `LockScreenLayout.maxHeight` (160 pt) and cuts the rest off from BOTH ends — the user's photo had the
    /// summary gone from the top and the SV08 Max's bar and finish time gone from the bottom.
    ///
    /// The card's IDEAL height is measured, not its framed one: nothing in it is height-flexible, so what it asks
    /// for is what it would draw, and anything over the ceiling is exactly what the phone cuts off. At the default
    /// text size and one step either side, at the narrowest card width any supported iPhone gives (350 pt) and at
    /// the user's Pro Max (412 pt), fresh and stale.
    ///
    /// MUTATION: `LockScreenLayout.plan` -> always `.twoLine` with every row (the bug shape), or
    /// `ringRowsWithHeader = 6`.
    @MainActor
    func testTheLockScreenCardFitsUnderApplesCeilingAtOneToEightPrinters() {
        for category in [ContentSizeCategory.medium, .large, .extraLarge] {
            for width: CGFloat in [350, 412] {
                for n in 1...8 {
                    for stale in [false, true] {
                        let prints = fleet(n)
                        let h = Self.measure(LockScreenCard(prints: prints, now: now, runningCount: n, stale: stale),
                                             width: width, category: category).height
                        XCTAssertLessThanOrEqual(h, LockScreenLayout.maxHeight,
                            "\(n) printers, \(category), \(width) pt, stale \(stale): the card is \(String(format: "%.1f", h)) pt and iOS clips at \(LockScreenLayout.maxHeight)")
                    }
                }
            }
        }
    }

    /// The expanded Dynamic Island is no taller than the lock-screen card, and gets the same rows.
    /// MUTATION: `IslandExpandedRows` -> `PrintRowView` per print (the old rows), or
    /// `expandedRowLimit = 8`.
    @MainActor
    func testTheExpandedIslandFitsAtOneToEightPrinters() {
        for category in [ContentSizeCategory.medium, .large, .extraLarge] {
            for n in 1...8 {
                let h = Self.measure(IslandExpandedRows(prints: fleet(n), now: now, runningCount: n),
                                     width: 370, category: category).height
                XCTAssertLessThanOrEqual(h, LockScreenLayout.maxHeight,
                    "expanded Island, \(n) printers, \(category): \(String(format: "%.1f", h)) pt")
            }
        }
    }

    /// EVERY PRINTER IS EITHER A ROW OR COUNTED, and with three — the user's case — every one is a row and the
    /// summary is still on top. With eight, six lines: five rows and "+3 more · all done by …".
    /// MUTATION: `rowsShown` -> `min(running, limit)` (eight rows, no overflow line), or the
    /// `3...ringRowsWithHeader` case's `header: true` -> `false`.
    func testEveryPrinterGetsARowOrIsCountedAndThreeKeepTheSummary() {
        for n in 1...8 {
            let plan = LockScreenLayout.plan(count: n)
            let hidden = n - plan.rows
            let lines = plan.rows + (plan.header ? 1 : 0) + (hidden > 0 ? 1 : 0)
            XCTAssertLessThanOrEqual(lines, LockScreenLayout.ringLines, "\(n): \(lines) lines")
            if hidden > 0 {
                XCTAssertEqual(PrintSurfaceText.fleetOverflow(fleet(n), shown: plan.rows, running: n, now: now,
                                                              calendar: utc),
                               "+\(hidden) more · all done by \(n == 7 ? "Wed 31st 02:20" : "Wed 31st 11:20")",
                               "\(n): the summary must move to the last line, not vanish")
            }
        }
        XCTAssertEqual(LockScreenLayout.plan(count: 3), .init(header: true, style: .ring, rows: 3))
        XCTAssertEqual(LockScreenLayout.plan(count: 2), .init(header: true, style: .twoLine, rows: 2))
        XCTAssertEqual(LockScreenLayout.plan(count: 1), .init(header: false, style: .twoLine, rows: 1))
        XCTAssertGreaterThanOrEqual(LockScreenLayout.plan(count: 6).rows, 6, "the user's target: six at a readable size")
        XCTAssertEqual(LockScreenLayout.plan(count: 8).rows, 5)
        XCTAssertEqual(PrintSurfaceText.fleetOverflow(fleet(8), shown: 5, running: 8, now: now,
                                                      stale: true, calendar: utc),
                       "+3 more · last heard 09:20", "a stale card must not promise 'all done by'")
    }

    /// THE USER'S PRIORITY ORDER ON THE TWO-LINE ROW: printer name, then finish time, then the print's name. The
    /// print's name truncates first and is dropped altogether before anything else gives way.
    /// MUTATION: `room >= minFileWidth` -> `room >= 0` (a lone "…" survives), or drop the
    /// `min(w[fileIndex], room)` clamp (the print name pushes the finish time off the line).
    func testThePrintNameGivesWayBeforeTheFinishTimeOrThePrinterName() {
        let ideal: [CGFloat] = [7, 80, 200, 70, 30]   // dot, printer, print name, finish, percent
        let roomy = PrintLineLayout.columnWidths(ideal: ideal, available: 350, spacing: 6)
        XCTAssertEqual(roomy[1], 80, "the printer name is never truncated")
        XCTAssertEqual(roomy[3], 70, "nor the finish time")
        // 350 - (7 + 80 + 70 + 30) - 4 gaps of 6 = 139.
        XCTAssertEqual(roomy[2], 139, "the print name takes what is left")
        // 211 pt is everything else plus its gaps, so 20 pt is left for the print name.
        let tight = PrintLineLayout.columnWidths(ideal: ideal, available: 231, spacing: 6)
        XCTAssertEqual(tight[2], 0, "20 pt of print name is a lone ellipsis; drop it")
        XCTAssertEqual(tight[1], 80)
        XCTAssertEqual(tight[3], 70)
        let fits = PrintLineLayout.columnWidths(ideal: [7, 80, 40, 70, 30], available: 350, spacing: 6)
        XCTAssertEqual(fits[2], 40, "a short print name is not stretched")
    }

    /// Rows that do not compress below the card's width, at every text size. Same floor measurement as
    /// `testTheExpandedIslandAndTheLockScreenNeverOverflowAtAnyTextSize`, for the two new rows.
    /// MUTATION: `.fixedSize()` on the ring row's printer name.
    @MainActor
    func testTheNewRowsCompressToTheNarrowestCard() {
        let long = snap("long", name: "Bambu Lab A1 mini in the corner by the window", eta: at(90),
                        file: "a-file-name-nobody-would-choose-but-which-exists.gcode")
        for category in [ContentSizeCategory.large, .accessibilityExtraExtraExtraLarge] {
            for view in [AnyView(PrintRingRowView(print: long, now: now, onDark: true)),
                         AnyView(PrintCompactRowView(print: long, now: now, onDark: true))] {
                let floor = Self.measure(view, width: 1, category: category).width
                XCTAssertLessThanOrEqual(floor, 350, "\(category): a row will not compress below \(floor) pt")
            }
        }
    }

    /// THE RING IS COLOURED BY STATE: blue printing, amber paused, red failed.
    /// MUTATION: `PrintActivityColour.ring` -> `from(p.colourHex)`.
    @MainActor
    func testTheRingIsBluePrintingAmberPausedAndRedFailed() {
        let size = CGSize(width: 340, height: 160)
        func ring(_ p: PrintSnapshot) -> [(Int, Int, Int)] {
            Self.hues(AnyView(PrintRingRowView(print: p, now: now, onDark: true)), size: size, what: p.printerId)
        }
        // A printer whose own colour is green, so "blue" can only have come from the state.
        let green = "#33B366"
        XCTAssertTrue(ring(snap("p", colour: green, progress: 0.6, eta: at(30))).contains { Self.isBrandBlue($0) })
        XCTAssertTrue(ring(snap("q", colour: green, progress: 0.6, eta: at(30), state: PrinterStateLabel.paused))
            .contains { Self.isAmber($0) })
        XCTAssertTrue(ring(snap("r", colour: green, progress: 0.6, eta: nil, quality: .estimating, outcome: .failed))
            .contains { abs($0.0 - 224) <= 40 && abs($0.1 - 72) <= 40 && abs($0.2 - 72) <= 40 },
            "a failed print's ring is not red")
    }

    // MARK: - 2c. The lock screen's finish time is the app's finish time

    /// "Done Sun 09:17" ON THE LOCK SCREEN, "Wed 09:16" IN THE APP, ONE PRINT.
    ///
    /// The hub pushed 1970-based seconds; ActivityKit decodes `content-state` with a plain
    /// `JSONDecoder`, which reads a number as seconds since 2001. Every pushed finish time landed 31
    /// years late, at the same clock time on a different weekday. This decodes the hub's encoding the
    /// way the phone does and checks it comes back as the instant the Printers screen shows, from
    /// `EtaInfo.printEta` on the same job.
    ///
    /// MUTATION (hub): `_apple_seconds` -> `return epoch_s`; this test reads the offset from the hub's
    /// source, and `test_pushed_dates_are_counted_from_2001_as_the_phones_decoder_reads_them` pins
    /// that the hub applies it.
    func testAPushedFinishTimeDecodesToTheSameInstantThePrintersScreenShows() throws {
        let url = try XCTUnwrap(Self.repoRoot?.appendingPathComponent("hub/printerpilot_hub/print_notices.py"))
        let source = try String(contentsOf: url, encoding: .utf8)
        XCTAssertTrue(source.contains("APPLE_REFERENCE_OFFSET_S = 978_307_200.0"),
                      "the hub no longer converts to Apple's reference date")
        XCTAssertEqual(Date.timeIntervalBetween1970AndReferenceDate, 978_307_200)

        // A Snapmaker U1, 21:30: the hub said done at 09:16:32 the next morning.
        let hubEta = Date(timeIntervalSince1970: 1_792_570_592)
        let hubNow = Date(timeIntervalSince1970: 1_792_528_219)
        let job = Printer.Job(file: "Macaroon_fidget-U1-9up.gcode", startedAt: nil, progress: 0.76, layer: nil,
                              totalLayers: nil, etaAt: hubEta, etaConfidence: nil,
                              elapsedS: nil, remainingS: nil, etaMethod: "pace")
        let appEta = EtaInfo.printEta(job: job, now: hubNow)

        let wireAt = hubEta.timeIntervalSince1970 - 978_307_200
        let wireNow = hubNow.timeIntervalSince1970 - 978_307_200
        let json = """
        {"prints":[{"printerId":"snapmaker-u1","printerName":"Snapmaker U1","colourHex":"#6BB5FF",
        "fileName":"Macaroon_fidget-U1-9up.gcode","progress":0.76,"eta":{"quality":"rough","at":\(wireAt)},
        "stateLabel":"Printing"}],"updatedAt":\(wireNow),"printerCount":3,"runningCount":3}
        """
        // A plain JSONDecoder, as ActivityKit uses: no date strategy set.
        let state = try JSONDecoder().decode(PrintActivityAttributes.ContentState.self, from: Data(json.utf8))
        XCTAssertEqual(state.prints[0].eta.at, appEta.at, "the lock screen and the Printers screen disagree")
        XCTAssertEqual(state.updatedAt, hubNow)
        var london = Calendar(identifier: .gregorian)
        london.timeZone = TimeZone(identifier: "Europe/London")!
        XCTAssertEqual(PrintActivityText.eta(state.prints[0].eta, now: state.updatedAt, calendar: london),
                       "done 09:16 +1", "what the user's lock screen should have said")
    }

    // MARK: - 3. The colour, off rendered pixels

    /// THE LOCK SCREEN AND THE ISLAND ACTUALLY RENDER THE BRAND BLUE.
    ///
    /// The user is looking at a screen, so this renders the real views and reads their pixels rather than
    /// reading the source. `#3D9BFF` is `Theme.markLightHex` and is the colour his three printers carry in the
    /// hub today.
    /// MUTATION: set the snapshots' `colourHex` to "" and `PrintActivityColour.fallback` to red.
    @MainActor
    func testTheLockScreenAndTheIslandRenderTheBrandBlue() {
        let prints = [snap("sv08", name: "SV08", eta: at(30)), snap("u1", eta: at(300))]
        for (what, view) in [
            ("lock screen", AnyView(LockScreenCard(prints: prints, now: now, runningCount: 2, stale: false))),
            ("compact leading", AnyView(IslandCompactLeading(prints: prints, printerCount: 3, runningCount: 2))),
            ("expanded rows", AnyView(IslandExpandedRows(prints: prints, now: now, runningCount: 2))),
        ] {
            let found = Self.hues(view, size: CGSize(width: 340, height: 160), what: what)
            XCTAssertTrue(found.contains { Self.isBrandBlue($0) },
                          "\(what) renders no brand blue at all; nearest hues: \(Self.describe(found))")
            XCTAssertFalse(found.contains { Self.isPink($0) },
                           "\(what) still renders a pink; \(Self.describe(found))")
        }
    }

    /// AMBER, NOT BLUE, WHEN THE SHORTFALL IS A FAULT.
    /// MUTATION: `PrintActivityColour.fleetStatus` -> `from(lead.colourHex)`.
    @MainActor
    func testAStoppedPrintRendersAmberAndAMerelySlowOneDoesNot() {
        let stopped = [snap("u1", eta: at(90), state: PrinterStateLabel.paused),
                       snap("sv08", name: "SV08", eta: at(30))]
        let slow = [snap("u1", eta: at(900), quality: .rough),
                    snap("sv08", name: "SV08", eta: nil, quality: .estimating)]
        let size = CGSize(width: 340, height: 160)

        for (what, view) in [
            ("lock screen", AnyView(LockScreenCard(prints: stopped, now: now, runningCount: 2, stale: false))),
            ("compact leading", AnyView(IslandCompactLeading(prints: stopped, printerCount: 3, runningCount: 2))),
            ("compact trailing", AnyView(IslandCompactTrailing(prints: stopped))),
        ] {
            XCTAssertTrue(Self.hues(view, size: size, what: what).contains { Self.isAmber($0) },
                          "\(what) does not go amber for a paused print, so a stopped printer reads like a slow one")
        }
        for (what, view) in [
            ("lock screen", AnyView(LockScreenCard(prints: slow, now: now, runningCount: 2, stale: false))),
            ("compact leading", AnyView(IslandCompactLeading(prints: slow, printerCount: 3, runningCount: 2))),
        ] {
            XCTAssertFalse(Self.hues(view, size: size, what: what).contains { Self.isAmber($0) },
                           "\(what) goes amber for a print that is only slow, which spends the signal")
        }
    }

    /// NEITHER HALF OF THE LEADING REGION MAY VANISH. With a name far longer than the budget, the system
    /// truncates it — but the user asked for the name, and the count is the thing the region exists to add,
    /// so both must still be on screen.
    /// MUTATION: drop `.fixedSize()` from the count, or `.lineLimit(1)` from the name.
    /// THE 44 pt REGION IS RENDERED INSIDE A FULL-SIZE CANVAS, NOT IN A 44 pt WINDOW.
    ///
    /// It used a 44x18 window and drew NOTHING — `assertRendered` caught it on the first execution
    /// these tests ever had. A window that small is not composed; every other pixel test here uses
    /// 340x160 and all of them rendered correctly in the same run, which is how the cause was
    /// narrowed to the canvas rather than to the scene. So the view keeps its real 44 pt width (the
    /// thing under test) and is pinned to the top-leading corner of a canvas big enough to exist.
    @MainActor
    func testALongNameAndTheCountBothSurviveInTheLeadingRegion() {
        let prints = [snap("u1", name: "Bambu Lab A1 mini in the corner", eta: at(30)),
                      snap("sv08", eta: at(300))]
        let canvas = Self.canvas
        let view = AnyView(
            IslandCompactLeading(prints: prints, printerCount: 3, runningCount: 2)
                .frame(width: PrintIslandMetrics.compactWidth, alignment: .leading)
                .frame(width: canvas.width, height: canvas.height, alignment: .topLeading))
        let image = Self.render(view, size: canvas, category: .large)
        Self.assertRendered(image, "compact leading")
        let third = Int(PrintIslandMetrics.compactWidth / 3)
        XCTAssertTrue(Self.hasInk(image, xRange: 0..<third),
                      "the printer's name was squeezed out of the leading region entirely")
        XCTAssertTrue(Self.hasInk(image, xRange: (Int(PrintIslandMetrics.compactWidth) - third)..<Int(PrintIslandMetrics.compactWidth)),
                      "the count was squeezed out of the leading region entirely")
        // And nothing spills past the budget, which the old 44 pt window could not have shown
        // because it clipped at exactly that width whatever the content did.
        XCTAssertFalse(Self.hasInk(image, xRange: (Int(PrintIslandMetrics.compactWidth) + 2)..<Int(canvas.width)),
                       "the leading region drew past its \(PrintIslandMetrics.compactWidth) pt budget")
    }

    // MARK: - Rendering helpers
    //
    // The same real-window-and-real-pixels approach as `ScreenBackgroundTests`: weaker than a phone
    // and the same thing a photograph shows, which is more than a diff can say.

    @MainActor
    private static func host<V: View>(_ v: V, width: CGFloat,
                                      category: ContentSizeCategory) -> UIHostingController<AnyView> {
        let host = UIHostingController(rootView: AnyView(v.environment(\.sizeCategory, category)))
        host.overrideUserInterfaceStyle = .dark
        host.view.frame = CGRect(x: 0, y: 0, width: width, height: 400)
        host.view.layoutIfNeeded()
        return host
    }

    /// The IDEAL size of a view given a width to fit into. A returned width larger than the one
    /// proposed is exactly the 406.5-pt-in-402-pt overflow, measured.
    @MainActor
    private static func measure<V: View>(_ v: V, width: CGFloat, category: ContentSizeCategory) -> CGSize {
        host(v, width: width, category: category)
            .sizeThatFits(in: CGSize(width: width, height: .greatestFiniteMagnitude))
    }

    /// THE SMALLEST CANVAS THAT IS ACTUALLY COMPOSED. Measured, both ways, in one run: at 340x160
    /// every pixel test rendered; at 44x18 the image came back entirely black. So a view narrower
    /// than this is given its real width with `.frame` and placed INSIDE a canvas this size — never
    /// rendered in a window its own size.
    private static let canvas = CGSize(width: 340, height: 160)

    /// RENDERS THROUGH A REAL WINDOW ON THE LIVE SCENE, which is not a detail.
    ///
    /// The first version of this helper drew a bare `UIHostingController`'s view straight into an
    /// image renderer. **Measured on the simulator, that produces an entirely black image** —
    /// `drawHierarchy` on a view whose window has no scene composites nothing. (`layer.render(in:)`
    /// is no better: it returns a uniform white.) A blank image is the worst possible outcome here,
    /// because it fails the POSITIVE colour assertions loudly and satisfies every NEGATIVE one
    /// silently: "no amber was rendered" and "nothing was rendered" are indistinguishable, so
    /// `testAStoppedPrintRendersAmberAndAMerelySlowOneDoesNot` would have half-passed on no evidence,
    /// and the clipping check would have passed on an empty canvas.
    ///
    /// So it goes through `UIApplication.shared.connectedScenes` exactly as `ScreenBackgroundTests`
    /// does, and `hues`/`hasInk` callers assert the canvas is not blank first.
    @MainActor
    private static func render(_ v: AnyView, size: CGSize, category: ContentSizeCategory) -> UIImage {
        let host = UIHostingController(rootView: AnyView(
            v.environment(\.sizeCategory, category)
             .frame(width: size.width, height: size.height)
             .background(Color.black)))
        host.overrideUserInterfaceStyle = .dark
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.backgroundColor = .black
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.3))
        let image = UIGraphicsImageRenderer(size: size).image { _ in
            window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        window.isHidden = true
        return image
    }

    /// How many pixels are not the black background. Zero means the harness drew nothing, which is
    /// a BROKEN TEST and not a passing one.
    private static func inkCount(_ image: UIImage) -> Int {
        let (data, w, h) = pixels(image)
        var n = 0
        for i in stride(from: 0, to: w * h * 4, by: 4)
        where Int(data[i]) + Int(data[i + 1]) + Int(data[i + 2]) > 24 { n += 1 }
        return n
    }

    /// THE GUARD THAT MAKES EVERY NEGATIVE ASSERTION BELOW MEAN SOMETHING. Call it before asserting
    /// that a colour is ABSENT, or the absence is just a blank canvas agreeing with you.
    private static func assertRendered(_ image: UIImage, _ what: String,
                                       file: StaticString = #filePath, line: UInt = #line) {
        let ink = inkCount(image)
        XCTAssertGreaterThan(ink, 200,
                             "\(what): the harness rendered \(ink) non-black pixels, so it drew (next to) nothing — "
                             + "this test proves neither presence nor absence of a colour",
                             file: file, line: line)
    }

    private static func pixels(_ image: UIImage) -> (data: [UInt8], w: Int, h: Int) {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(),
                            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        return (data, w, h)
    }

    /// Every distinct colour in the rendered view, as (r, g, b), ignoring near-black and near-white
    /// so the background and the text do not drown the signal.
    @MainActor
    private static func hues(_ v: AnyView, size: CGSize, what: String = "render",
                             file: StaticString = #filePath, line: UInt = #line) -> [(Int, Int, Int)] {
        let image = render(v, size: size, category: .large)
        assertRendered(image, what, file: file, line: line)
        let (data, w, h) = pixels(image)
        var seen = Set<Int>()
        var out: [(Int, Int, Int)] = []
        for y in 0..<h {
            for x in 0..<w {
                let i = (y * w + x) * 4
                let r = Int(data[i]), g = Int(data[i + 1]), b = Int(data[i + 2])
                let maxC = max(r, g, b), minC = min(r, g, b)
                // Grey, black and white carry no hue: the card's background and its white text.
                guard maxC - minC > 30, maxC > 60 else { continue }
                let key = (r / 8) << 16 | (g / 8) << 8 | (b / 8)
                if seen.insert(key).inserted { out.append((r, g, b)) }
            }
        }
        return out
    }

    /// Is there anything drawn in this column range at all?
    private static func hasInk(_ image: UIImage, xRange: Range<Int>) -> Bool {
        let (data, w, h) = pixels(image)
        let scale = Int(image.scale)
        for y in 0..<h {
            for x in xRange {
                let px = x * scale
                guard px < w else { continue }
                let i = (y * w + px) * 4
                if Int(data[i]) + Int(data[i + 1]) + Int(data[i + 2]) > 90 { return true }
            }
        }
        return false
    }

    /// `#3D9BFF` (61, 155, 255), allowing for the blending a rendered glyph does at its edges: the
    /// test is "this colour is present", so the match is on hue and on blue being dominant.
    private static func isBrandBlue(_ c: (Int, Int, Int)) -> Bool {
        abs(c.0 - 61) <= 40 && abs(c.1 - 155) <= 40 && abs(c.2 - 255) <= 40
    }

    /// `#F2C433` (242, 196, 51).
    private static func isAmber(_ c: (Int, Int, Int)) -> Bool {
        abs(c.0 - 242) <= 40 && abs(c.1 - 196) <= 40 && abs(c.2 - 51) <= 50
    }

    /// The old brand pink `#FF6BA0` (255, 107, 160) and the hub's old purple `#C77DFF` (199, 125, 255): red
    /// or magenta dominant with blue not leading. This is the shape of what the user photographed.
    private static func isPink(_ c: (Int, Int, Int)) -> Bool {
        c.0 > 150 && c.2 > 100 && c.1 < c.0 - 50 && c.1 < c.2 - 30
    }

    private static func describe(_ cs: [(Int, Int, Int)]) -> String {
        cs.prefix(8).map { "(\($0.0),\($0.1),\($0.2))" }.joined(separator: " ")
    }
}
