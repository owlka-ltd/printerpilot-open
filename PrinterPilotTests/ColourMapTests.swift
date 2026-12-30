import XCTest
@testable import PrinterPilot

/// Starting a multi-colour file: the hub's `/files/tools` payload, the one branch that decides whether the colour
/// screen is needed, and the `mapping` argument on the start command.
final class ColourMapTests: XCTestCase {
    override func setUp() { StubURLProtocol.reset() }

    /// The hub's measured payload. `heads[2]` is synthetically empty, as in the hub's own example.
    static let fixtureJSON = """
    {
     "file": "10x_Owl_Beacon_U1_5h48m.gcode",
     "tool_count": 2,
     "head_count": 4,
     "needs_mapping": true,
     "heads": [
      {"head": 0, "colour_hex": "#000000", "type": "PLA", "name": "Generic PLA", "empty": false, "official": false},
      {"head": 2, "colour_hex": "#E72F1D", "type": "PLA", "name": "Snapmaker PLA SnapSpeed", "empty": true, "sku": "900002", "official": true}
     ],
     "tools": [
      {"tool": 0,
       "needs_colour_hex": "#FCEF01",
       "needs_type": "PLA",
       "suggested_head": 3,
       "suggestion_match": {"delta_e": 3.1, "band": "same_shade", "phrase": "the same colour to the eye"},
       "suggestion_exact": true,
       "heads": [
         {"head": 0, "match": {"delta_e": 94.6, "band": "look", "phrase": "a different colour -- worth a look before you start"},
          "empty": false, "material_differs": false, "note": null},
         {"head": 2, "match": {"delta_e": 59.6, "band": "look", "phrase": "..."},
          "empty": true, "material_differs": null, "note": "This head is empty -- load a reel, or pick another head."}
       ]}
     ]
    }
    """

    /// Two colours, the second with nothing suggested and a colour nobody could parse.
    static let twoToolJSON = """
    {"file":"two.gcode","tool_count":2,"head_count":4,"needs_mapping":true,"heads":[],
     "tools":[
      {"tool":1,"needs_colour_hex":"#112233","suggested_head":1,"suggestion_exact":true,
       "suggestion_match":{"delta_e":28.7,"band":"same_family","phrase":"a similar colour"},"heads":[]},
      {"tool":0,"needs_colour_hex":"#FCEF01","suggested_head":3,"suggestion_exact":true,
       "suggestion_match":{"delta_e":3.1,"band":"same_shade","phrase":"the same colour to the eye"},"heads":[]}
     ]}
    """

    private func decode(_ json: String) throws -> FileTools {
        try HubCoding.decode(FileTools.self, from: Data(json.utf8))
    }

    // MARK: 1. Decoding

    func testDecodesTheHubPayloadExactly() throws {
        let t = try decode(Self.fixtureJSON)
        XCTAssertEqual(t.file, "10x_Owl_Beacon_U1_5h48m.gcode")
        XCTAssertEqual(t.toolCount, 2)
        XCTAssertEqual(t.headCount, 4)
        XCTAssertTrue(t.needsMapping)

        XCTAssertEqual(t.heads.count, 2)
        XCTAssertEqual(t.heads[0].empty, false)
        XCTAssertEqual(t.heads[0].official, false)
        XCTAssertNil(t.heads[0].sku)
        XCTAssertEqual(t.heads[1].empty, true)
        XCTAssertEqual(t.heads[1].colourHex, "#E72F1D")
        XCTAssertEqual(t.heads[1].sku, "900002")

        let tool = try XCTUnwrap(t.tools.first)
        XCTAssertEqual(tool.tool, 0)
        XCTAssertEqual(tool.needsColourHex, "#FCEF01")
        XCTAssertEqual(tool.suggestedHead, 3)
        XCTAssertEqual(tool.suggestionExact, true)
        XCTAssertEqual(tool.suggestionMatch?.band, .sameShade)
        XCTAssertEqual(tool.suggestionMatch?.phrase, "the same colour to the eye")
        XCTAssertEqual(tool.suggestionMatch?.deltaE, 3.1)
        XCTAssertEqual(tool.suggestionMatch?.tone, .good)

        XCTAssertEqual(tool.heads.count, 2)
        XCTAssertEqual(tool.heads[0].match?.band, .look)
        XCTAssertEqual(tool.heads[0].match?.phrase, "a different colour -- worth a look before you start")
        XCTAssertEqual(tool.heads[0].match?.tone, .caution)
        XCTAssertNil(tool.heads[0].note)                 // JSON null
        XCTAssertNil(tool.heads[1].materialDiffers)      // JSON null: not false
        XCTAssertEqual(tool.heads[1].empty, true)
        XCTAssertEqual(tool.heads[1].note, "This head is empty -- load a reel, or pick another head.")
    }

    func testNullsAreNullNotTicksOrClashes() throws {
        let t = try decode("""
        {"file":"a.gcode","tool_count":null,"needs_mapping":true,"heads":[{"head":0,"empty":null}],
         "tools":[{"tool":0,"needs_colour_hex":"zzz","suggested_head":null,"suggestion_match":null,
                   "heads":[{"head":0,"match":null,"empty":null}]}]}
        """)
        XCTAssertNil(t.toolCount)
        XCTAssertNil(t.heads[0].empty)
        XCTAssertNil(t.tools[0].suggestedHead)
        XCTAssertNil(t.tools[0].suggestionMatch)
        XCTAssertNil(t.tools[0].suggestionExact)
        XCTAssertNil(t.tools[0].heads[0].match)
        XCTAssertEqual(ColourMatch.cannotCompare, "Can't compare these colours.")
    }

    // MARK: 2. Unknown band

    func testUnrecognisedBandDecodesAndIsNeutral() throws {
        let t = try decode("""
        {"file":"a.gcode","needs_mapping":true,"heads":[],"tools":[{"tool":0,"suggested_head":0,
         "suggestion_match":{"delta_e":1,"band":"brand_new_band","phrase":"something new"},"heads":[]}]}
        """)
        let m = try XCTUnwrap(t.tools[0].suggestionMatch)
        XCTAssertEqual(m.bandRaw, "brand_new_band")
        XCTAssertEqual(m.band, .unrecognised)
        XCTAssertEqual(m.tone, .neutral)
        XCTAssertEqual(m.phrase, "something new")
    }

    func testOnlyLookIsCautionaryAndSameFamilyIsNeverAnError() {
        func tone(_ b: String) -> ColourMatch.Tone { ColourMatch(bandRaw: b, phrase: "x").tone }
        for good in ["identical", "same", "same_shade", "near"] { XCTAssertEqual(tone(good), .good, good) }
        XCTAssertEqual(tone("same_family"), .neutral)
        XCTAssertEqual(tone("look"), .caution)
    }

    // MARK: 3. Single-colour path pinned

    func testNeedsMappingFalseStartsWithNoMappingArg() throws {
        let single = try decode(#"{"file":"a.gcode","tool_count":1,"head_count":4,"needs_mapping":false,"heads":[],"tools":[]}"#)
        XCTAssertEqual(StartFlow.plan(for: single), .startNow)
        let args = StartFlow.args(path: "a.gcode", mapping: nil)
        XCTAssertNil(args["mapping"])
        XCTAssertEqual(args, ["file": .string("a.gcode")])           // exactly what the app always sent
        let body = try XCTUnwrap(String(data: HubCoding.makeEncoder().encode(StartFlow.request(path: "a.gcode", mapping: nil)),
                                        encoding: .utf8))
        XCTAssertFalse(body.contains("mapping"), body)
        // needs_mapping is the only flag: a single tool list on a flag of false must not ask anything.
        var odd = try decode(Self.fixtureJSON); odd.needsMapping = false
        XCTAssertEqual(StartFlow.plan(for: odd), .startNow)
    }

    func testMissingFlagMeansStartAsBefore() throws {
        XCTAssertEqual(StartFlow.plan(for: try decode(#"{"file":"a.gcode"}"#)), .startNow)
    }

    func testPlanStartsAsBeforeWhenTheHubCannotAnswer() async {
        for failure in [HubError.notFound, HubError.unauthorized] as [Error] {
            let hub = ColourStubHub(tools: nil, failure: failure)
            let plan = await StartFlow.plan(hub: hub, printerId: "p", path: "a.gcode")
            XCTAssertEqual(plan, .startNow)
        }
    }

    /// A hub that FAILS to answer (not one that has no such route) never lets a start through unmapped: it is tried three times and
    /// then refused with words. MUTANT: return .startNow after the failure again.
    func testPlanRefusesToStartUnmappedWhenTheHeadsCannotBeRead() async {
        let hub = ColourStubHub(tools: nil, failure: HubError.transport("offline"))
        let plan = await StartFlow.plan(hub: hub, printerId: "p", path: "a.gcode", retryDelayNs: 0)
        XCTAssertEqual(plan, .cantReadHeads)
        let five = await StartFlow.plan(hub: ColourStubHub(tools: nil, failure: HubError.server(status: 503, message: "x")),
                                        printerId: "p", path: "a.gcode", retryDelayNs: 0)
        XCTAssertEqual(five, .cantReadHeads)
    }

    func testPlanRetriesAndThenAsksWhenTheSecondTryWorks() async throws {
        let multi = try decode(Self.fixtureJSON)
        let hub = ColourStubHub(tools: multi, failFirst: 2, failure: HubError.transport("blip"))
        let plan = await StartFlow.plan(hub: hub, printerId: "p", path: "x.gcode", retryDelayNs: 0)
        XCTAssertEqual(plan, .askColours(multi))
    }

    func testPlanAsksOnlyWhenTheHubSaysMappingIsNeeded() async throws {
        let multi = try decode(Self.fixtureJSON)
        let plan = await StartFlow.plan(hub: ColourStubHub(tools: multi), printerId: "p", path: "x.gcode")
        XCTAssertEqual(plan, .askColours(multi))
        var single = multi; single.needsMapping = false
        let plan2 = await StartFlow.plan(hub: ColourStubHub(tools: single), printerId: "p", path: "x.gcode")
        XCTAssertEqual(plan2, .startNow)
    }

    func testMockHubFilesNeverAskForColours() async throws {
        let t = try await MockHub(ticking: false).fileTools(printerId: "p", path: "a.gcode")
        XCTAssertEqual(StartFlow.plan(for: t), .startNow)
    }

    // MARK: 4. Mapping encoding

    func testMappedStartEncodesMappingAsAJSONArrayOfNumbers() throws {
        let req = StartFlow.request(path: "x.gcode", mapping: [3, 1])
        let data = try HubCoding.makeEncoder().encode(req)
        let text = try XCTUnwrap(String(data: data, encoding: .utf8))
        XCTAssertTrue(text.contains("\"mapping\":[3,1]"), text)
        XCTAssertEqual(req.action, "start")
        XCTAssertEqual(req.expectState, .idle)
        let obj = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        let args = try XCTUnwrap(obj["args"] as? [String: Any])
        XCTAssertEqual(args["file"] as? String, "x.gcode")
        XCTAssertEqual(args["mapping"] as? [Int], [3, 1])
    }

    func testMappedStartReachesTheWireWithTheMapping() async throws {
        StubURLProtocol.handler = { _, _ in .init(200) }
        let c = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
        _ = try await c.send(StartFlow.request(path: "x.gcode", mapping: [2, 0, 1]), to: "u1")
        let seen = try XCTUnwrap(StubURLProtocol.seen.first)
        let body = try XCTUnwrap(String(data: try XCTUnwrap(seen.body), encoding: .utf8))
        XCTAssertTrue(body.contains("\"mapping\":[2,0,1]"), body)
    }

    /// The rows the screen asked about travel WITH the mapping, so the hub can refuse if the file has been
    /// replaced under the same name in between. Without this the two would be paired by position in silence.
    func testTheRowsAskedAboutAreSentAlongsideTheMapping() throws {
        let req = StartFlow.request(path: "paddle.gcode", mapping: [1, 3, 0], tools: [1, 4, 8])
        let data = try HubCoding.makeEncoder().encode(req)
        let obj = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        let args = try XCTUnwrap(obj["args"] as? [String: Any])
        XCTAssertEqual(args["mapping"] as? [Int], [1, 3, 0])
        XCTAssertEqual(args["tools"] as? [Int], [1, 4, 8])
    }

    /// `tools` never travels without a mapping: on the single-colour path neither key exists at all, so the
    /// start is byte-for-byte the one that shipped before this feature.
    func testNeitherKeyIsSentOnTheSingleColourPath() throws {
        let args = StartFlow.args(path: "x.gcode", mapping: nil, tools: [0, 1])
        XCTAssertNil(args["mapping"])
        XCTAssertNil(args["tools"])
        XCTAssertEqual(args.count, 1)
    }

    /// What the sheet hands back is what the hub asked about, in the hub's order -- including the
    /// twelve-colour file whose tools are 1, 4 and 8.
    @MainActor func testTheSheetReportsTheToolNumbersItAskedAbout() throws {
        let m = ColourMapModel(tools: try decode(Self.twelveToolJSON))
        XCTAssertEqual(m.toolIndices, [1, 4, 8])
        XCTAssertEqual(m.toolIndices.count, m.mapping?.count)
    }

    func testFileToolsFetchHitsTheDocumentedPath() async throws {
        StubURLProtocol.handler = { _, _ in .init(200, Self.fixtureJSON) }
        let c = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
        let t = try await c.fileTools(printerId: "u1", path: "a b.gcode")
        XCTAssertTrue(t.needsMapping)
        let seen = try XCTUnwrap(StubURLProtocol.seen.first)
        XCTAssertEqual(seen.request.httpMethod, "GET")
        XCTAssertEqual(seen.request.url?.path, "/v1/printers/u1/files/tools")
        XCTAssertTrue(seen.request.url!.query!.contains("path=a%20b.gcode"))
    }

    // MARK: 5 and 6. The sheet's model

    @MainActor func testInitialSelectionEqualsSuggestedHeadForEveryTool() throws {
        let m = ColourMapModel(tools: try decode(Self.twoToolJSON))
        // `twoToolJSON` lists tool 1 BEFORE tool 0, on purpose: the rows are the hub's own order, untouched, and
        // `mapping` is positional (one head per ROW, see ColourMapModel). The real hub always sends ascending tool
        // numbers, so this is the harder case -- a model that sorted or re-indexed would send tool 1's colour to
        // tool 0's head. (This used to assert [0, 1] against this very fixture and could not pass.)
        XCTAssertEqual(m.rows.map(\.tool), [1, 0])
        for tool in m.rows { XCTAssertEqual(m.chosenHead(for: tool.tool), tool.suggestedHead) }
        XCTAssertEqual(m.chosenHead(for: 0), 3)
        XCTAssertEqual(m.chosenHead(for: 1), 1)
        XCTAssertEqual(m.mapping, [1, 3])                            // row 0 is tool 1 -> head 1; row 1 is tool 0 -> head 3
        XCTAssertTrue(m.canStart)
        // The same file in the order the hub really sends (ascending): same choices, mapping follows the rows.
        var ascending = try decode(Self.twoToolJSON)
        ascending.tools.reverse()
        let a = ColourMapModel(tools: ascending)
        XCTAssertEqual(a.rows.map(\.tool), [0, 1])
        XCTAssertEqual(a.mapping, [3, 1])
        let single = ColourMapModel(tools: try decode(Self.fixtureJSON))
        XCTAssertEqual(single.chosenHead(for: 0), 3)
    }

    /// The hub re-suggests from the user's own Make answer and says so (`hub/printerpilot_hub/prepared_maps.py`). The sheet must
    /// pre-select THAT head -- Start unchanged prints his answer -- and carry the reason through decoding.
    /// MUTATION: drop `suggestionNote` from the decoder; the reason is lost.
    @MainActor func testHisMakeAnswerIsPreselectedAndItsReasonDecodes() throws {
        let json = """
        {"file":"two-u1.gcode","tool_count":4,"head_count":4,"needs_mapping":true,"suggestion_basis":"your_answer",
         "heads":[{"head":0,"colour_hex":"#FFFFFF"},{"head":1,"colour_hex":"#FFFFFF"},{"head":2,"colour_hex":"#FFFFFF"},{"head":3,"colour_hex":"#FFFFFF"}],
         "tools":[{"tool":1,"needs_colour_hex":"#0000FF","suggested_head":1,"suggestion_exact":true,
                   "suggestion_note":"The head you chose for this colour when you prepared the file.","heads":[]},
                  {"tool":3,"needs_colour_hex":"#FF0000","suggested_head":3,"suggestion_exact":true,
                   "suggestion_note":"The head you chose for this colour when you prepared the file.","heads":[]}]}
        """
        let t = try decode(json)
        XCTAssertEqual(t.tools.map(\.suggestionNote), Array(repeating: "The head you chose for this colour when you prepared the file.", count: 2))
        let m = ColourMapModel(tools: t)
        XCTAssertEqual(m.mapping, [1, 3])
        XCTAssertEqual(m.toolIndices, [1, 3])
    }

    @MainActor func testStartIsDisabledWhileAToolHasNoHead() throws {
        var t = try decode(Self.twoToolJSON)
        t.tools[0].suggestedHead = nil                                // tool 1 now has nothing suggested
        let m = ColourMapModel(tools: t)
        XCTAssertNil(m.chosenHead(for: t.tools[0].tool))
        XCTAssertFalse(m.canStart)
        XCTAssertNil(m.mapping)
        m.select(head: 2, for: t.tools[0].tool)                       // the customer fills the gap
        XCTAssertTrue(m.canStart)
        XCTAssertEqual(m.mapping?.count, 2)
    }

    @MainActor func testEmptyHeadIsKnownEmptyAndMoreColoursThanHeadsIsSaid() throws {
        var t = try decode(Self.fixtureJSON)
        let m = ColourMapModel(tools: t)
        let tool = m.rows[0]
        XCTAssertTrue(m.isEmpty(head: 2, for: tool))
        XCTAssertFalse(m.isEmpty(head: 0, for: tool))
        XCTAssertNil(m.match(head: 1, for: tool))                    // no comparison: "can't compare"
        XCTAssertEqual(m.match(head: 3, for: tool)?.phrase, "the same colour to the eye")
        XCTAssertEqual(m.headNumbers(for: tool), [0, 2, 3])          // the suggested head is listed even if unreported
        XCTAssertFalse(m.sharesAHead)
        t.tools[0].suggestionExact = false
        XCTAssertTrue(ColourMapModel(tools: t).sharesAHead)
    }

    // MARK: 7. The twelve-colour file, where the tool numbers are NOT 0, 1, 2

    /// THE REGRESSION THIS TEST EXISTS FOR, measured off a live print. `Blocky Paddle_PLA_5h35m.gcode` declares
    /// twelve colours and extrudes through three of them, so the hub asks about tools 1, 4 and 8. An earlier cut of
    /// `ColourMapModel.mapping` required the rows to be tools `0...n-1` and returned nil otherwise, which left the
    /// start button permanently disabled for exactly that file: the app refusing a multi-colour print again, by a
    /// different route from the one the user overruled.
    @MainActor func testAFileWhoseToolNumbersAreNotZeroBasedCanStillStart() throws {
        let m = ColourMapModel(tools: try decode(Self.twelveToolJSON))
        XCTAssertEqual(m.rows.map(\.tool), [1, 4, 8])
        XCTAssertEqual(m.chosenHead(for: 1), 1)
        XCTAssertEqual(m.chosenHead(for: 4), 3)
        XCTAssertEqual(m.chosenHead(for: 8), 2)
        XCTAssertTrue(m.canStart, "the twelve-colour file must be startable")
        // One head per ROW, in the hub's row order -- the hub pairs them back with tools 1, 4 and 8.
        XCTAssertEqual(m.mapping, [1, 3, 2])
        XCTAssertFalse(m.sharesAHead, "three colours on four heads is one-to-one")
    }

    /// Counted by position, so three rows read "Colour 1/2/3" and not "Colour 2/5/9".
    @MainActor func testColoursAreCountedByPositionNotByToolNumber() throws {
        let m = ColourMapModel(tools: try decode(Self.twelveToolJSON))
        XCTAssertEqual(m.colourLabel(forRow: 0), "Colour 1")
        XCTAssertEqual(m.colourLabel(forRow: 2), "Colour 3")
    }

    /// The wire is 0-based and every human-facing number on this printer is 1-based.
    @MainActor func testHeadsAreNamedFromOneBecauseThePrinterNamesThemFromOne() {
        XCTAssertEqual(ColourMapModel.headLabel(0), "Head 1")
        XCTAssertEqual(ColourMapModel.headLabel(3), "Head 4")
    }

    /// Three used tools out of twelve declared, with the heads the printer itself chose. Trimmed from
    /// `hub/tests/fixtures/u1_tool_map_measured.json` `third_capture`.
    static let twelveToolJSON = """
    {"file": "Blocky Paddle_PLA_5h35m.gcode", "tool_count": 12, "head_count": 4, "needs_mapping": true,
     "heads": [{"head": 0, "colour_hex": "#000000", "type": "PLA", "empty": false},
               {"head": 1, "colour_hex": "#FFFFFF", "type": "PLA", "empty": false},
               {"head": 2, "colour_hex": "#1E88E5", "type": "PLA", "empty": false},
               {"head": 3, "colour_hex": "#F4C032", "type": "PLA", "empty": false}],
     "tools": [{"tool": 1, "needs_colour_hex": "#FFFFFF", "needs_type": "PLA", "suggested_head": 1,
                "suggestion_match": {"delta_e": 0.0, "band": "identical", "phrase": "exactly this colour"},
                "suggestion_exact": true, "heads": []},
               {"tool": 4, "needs_colour_hex": "#808000", "needs_type": "PLA", "suggested_head": 3,
                "suggestion_match": {"delta_e": 26.3, "band": "same_family",
                                     "phrase": "the same colour but a clearly different shade"},
                "suggestion_exact": true, "heads": []},
               {"tool": 8, "needs_colour_hex": "#00FFFF", "needs_type": "PLA", "suggested_head": 2,
                "suggestion_match": {"delta_e": 39.8, "band": "same_family",
                                     "phrase": "the same colour but a clearly different shade"},
                "suggestion_exact": true, "heads": []}]}
    """
}

/// A hub that answers only `fileTools`, and records nothing else.
private final class ColourStubHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    private let tools: FileTools?
    private let failure: Error?
    private var failFirst: Int
    init(tools: FileTools?, failFirst: Int = .max, failure: Error? = nil) { self.tools = tools; self.failure = failure; self.failFirst = failFirst }

    func fileTools(printerId: String, path: String) async throws -> FileTools {
        if let failure, failFirst > 0 { failFirst -= 1; throw failure }
        guard let tools else { throw HubError.notFound }
        return tools
    }

    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }
}
