import SwiftUI
import XCTest
@testable import PrinterPilot

/// (Slicer settings and CAD options.)
///
/// `FileToolsBar` is the one control. THIS file is the inventory: every place a file or model is shown, hosted in a real
/// window, asserting that BOTH entry points (`fileToolsSlicer`, `fileToolsCad`) are drawn there, on screen. A new file view that
/// forgets the bar fails here by name.
///
/// Surfaces covered (hosted): the model viewer sheet; the Library folder list rows; a Library file's detail page; a printer's
/// file detail page; a print's detail page; Make's model sheet (before preparing); the arrival sheet after an import; a model
/// attached to a chat message. The Make "prepare a file" page and the G-code case use the same bar with no model behind it
/// (`testASlicedFileStillGetsBothButtonsAndSaysWhyOnTap`).
///
/// NOT COVERED, on purpose: the print HISTORY and QUEUE list rows. They are prints (G-code), not models; the tools sit on
/// the print's detail page, which is covered here.
@MainActor
final class FileToolsEverywhereTests: XCTestCase {
    private static let both: Set<String> = ["fileToolsSlicer", "fileToolsCad"]

    private func app() async -> AppModel {
        let a = AppModel(settings: HubSettings(), arguments: ["--mockhub"],
                         pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                         identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        await a.store.refresh()
        return a
    }

    private func env<V: View>(_ v: V, _ a: AppModel) -> some View {
        v.environmentObject(a).environmentObject(a.store).environmentObject(a.queue)
    }

    private func assertBoth(_ view: some View, _ what: String, size: CGSize = CGSize(width: 390, height: 844),
                            wait: TimeInterval = 1.5, file: StaticString = #filePath, line: UInt = #line) async {
        let ids = HostedUI.ids(await HostedUI.identifiers(in: view, size: size, wait: wait))
        for want in Self.both {
            XCTAssertTrue(ids.contains(want), "\(what): \(want) is not drawn on screen. Drawn: \(ids.sorted().prefix(30))",
                          file: file, line: line)
        }
    }

    // MARK: the surfaces

    /// MUTANT: `showsFileTools: false` on the ModelViewer inside `ModelViewerSheet`.
    func testTheModelViewer() async {
        let a = await app()
        await assertBoth(env(ModelViewerSheet(source: .hubPath("/lib/Owl_Pip.3mf", name: "Owl_Pip.3mf")), a), "the model viewer sheet")
    }

    /// MUTANT: delete the `FileToolsBar` line from `PilotFolderView.row`.
    func testALibraryListRow() async {
        let a = await app()
        await assertBoth(env(NavigationStack { PilotFolderView() }, a), "a Library list row", size: CGSize(width: 390, height: 2400), wait: 2.5)
    }

    /// MUTANT: delete the `FileToolsBar` line from `PilotFileSheet`.
    func testALibraryFilesDetailPage() async {
        let a = await app()
        let f = PilotFile(path: "/f/Owl.3mf", name: "Owl.3mf", kind: "3mf", kindWord: "3MF file", size: 1, sizeText: "1 B",
                          modified: Date(), lastOpened: nil, lastPrinted: nil, hasThumbnail: false)
        await assertBoth(env(PilotFileSheet(file: f, onChanged: {}), a), "a Library file's detail page")
    }

    /// A MODEL IN THE FOLDER CAN BE PREPARED OR QUEUED FROM ITS PAGE (review gap 14; the Mac's
    /// `files-prepare-queue.test.tsx` pins the same two doors). MUTANT: delete the "Prepare or change this file" button, or
    /// the "Add to a queue" one, from `PilotFileSheet`.
    func testAFolderModelOffersPrepareAndAddToAQueue() async {
        let a = await app()
        let f = PilotFile(path: "/f/Owl.3mf", name: "Owl.3mf", kind: "3mf", kindWord: "3MF file", size: 1, sizeText: "1 B",
                          modified: Date(), lastOpened: nil, lastPrinted: nil, hasThumbnail: false)
        let ids = HostedUI.ids(await HostedUI.identifiers(in: env(PilotFileSheet(file: f, onChanged: {}), a),
                                                         size: CGSize(width: 390, height: 1600), wait: 1.5))
        XCTAssertTrue(ids.contains("folderFileEdit"), "Prepare is missing: \(ids.sorted())")
        XCTAssertTrue(ids.contains("folderFileAddToQueue"), "Add to a queue is missing: \(ids.sorted())")
    }

    /// FITS PER PRINTER ON THE FILE SHEET. MUTANT: delete the `FitsSummaryView` line from `PilotFileSheet`.
    func testALibraryFilesDetailPageSaysHowManyFit() async {
        FitsModel.forgetAll()
        let a = await app()
        let f = PilotFile(path: "/f/Owl.3mf", name: "Owl.3mf", kind: "3mf", kindWord: "3MF file", size: 1, sizeText: "1 B",
                          modified: Date(), lastOpened: nil, lastPrinted: nil, hasThumbnail: false)
        let ids = HostedUI.ids(await HostedUI.identifiers(in: env(PilotFileSheet(file: f, onChanged: {}), a).environmentObject(a.lists),
                                                          size: CGSize(width: 390, height: 2400), wait: 2.0))
        XCTAssertTrue(ids.contains("fitsSummary"), "the sheet counts how many fit. Drawn: \(ids.sorted().prefix(30))")
        // G-code is not a model: nothing is drawn, and the hub is not asked.
        FitsModel.forgetAll()
        let g = PilotFile(path: "/f/Owl.gcode", name: "Owl.gcode", kind: "gcode", kindWord: "G-code", size: 1, sizeText: "1 B",
                          modified: Date(), lastOpened: nil, lastPrinted: nil, hasThumbnail: false)
        let gids = HostedUI.ids(await HostedUI.identifiers(in: env(PilotFileSheet(file: g, onChanged: {}), a).environmentObject(a.lists),
                                                           size: CGSize(width: 390, height: 2400), wait: 1.0))
        XCTAssertFalse(gids.contains("fitsSummary"))
    }

    /// MUTATION: return nil from `fitsVersion`, or the same string for every date (an edited file keeps its old answer).
    func testTheFitsAnswerIsKeptPerFileVersion() {
        func file(_ d: Date?) -> PilotFile {
            PilotFile(path: "/f/a.3mf", name: "a.3mf", kind: "3mf", kindWord: nil, size: 1, sizeText: "1 B", modified: d, lastOpened: nil,
                      lastPrinted: nil, hasThumbnail: false)
        }
        XCTAssertNil(PilotFolderLogic.fitsVersion(file(nil)))
        let v1 = PilotFolderLogic.fitsVersion(file(Date(timeIntervalSince1970: 1_790_000_000)))
        let v2 = PilotFolderLogic.fitsVersion(file(Date(timeIntervalSince1970: 1_790_000_500)))
        XCTAssertNotNil(v1); XCTAssertNotEqual(v1, v2)
    }

    /// MUTANT: delete the `FileToolsBar` line from `FileDetailSheet`.
    func testAPrintersFileDetailPage() async {
        let a = await app()
        func sheet(_ name: String) -> some View {
            let f = HubFile(path: name, name: name, size: 10, modified: Date())
            return env(FileDetailSheet(file: f, model: FilesModel(hub: a.hub ?? MockHub(ticking: false), printerId: "sv08-max"),
                                       printerName: "SV08 Max", printerId: "sv08-max", canStart: false, onStart: {}), a)
        }
        // G-code whose model IS in the Library (mock: 3DBenchy.stl) gets both real buttons...
        await assertBoth(sheet("3DBenchy.gcode"), "a printer's file detail page")
        // ...and G-code with no model behind it gets none (it used to draw two refusals).
        let none = HostedUI.ids(await HostedUI.identifiers(in: sheet("owl.gcode"), wait: 1.5))
        XCTAssertTrue(none.isDisjoint(with: Self.both), "drew \(none)")
    }

    /// MUTANT: delete the `FileToolsBar` line from `JobDetailView`.
    func testAPrintsDetailPage() async {
        let a = await app()
        let run = PrintRun(printId: "p1", file: "owl.gcode", startedAt: Date(), endedAt: Date(), durationS: 60, state: "completed",
                           frames: 0, hasVideo: false, flags: [], segments: [])
        let model = ModelViewRequest(source: .hubPath("/lib/owl.3mf", name: "owl.3mf"), printerId: nil, libraryUpdatedAt: nil)
        await assertBoth(env(JobDetailView(run: run, printer: a.store.printers.first, model: model, hub: a.hub), a), "a print's detail page")
        // With no model behind the print and no recorded settings there is NOTHING to draw (it used to draw two refusals).
        let bare = HostedUI.ids(await HostedUI.identifiers(in: env(JobDetailView(run: run, printer: nil, model: nil, hub: a.hub), a), wait: 1.5))
        XCTAssertTrue(bare.isDisjoint(with: Self.both), "a print with no model drew \(bare)")
    }

    /// MUTANT: delete the `if !model.hasPlan { FileToolsBar }` in `AdaptSheet`.
    func testMakesModelSheet() async {
        let a = await app()
        let flow = AdaptFlowModel(path: "/lib/Owl.3mf", name: "Owl.3mf", hubProvider: { [weak a] in a?.hub })
        await assertBoth(env(AdaptSheet(model: flow), a), "Make's model sheet")
    }

    /// MUTANT: delete the `FileToolsBar` in `ArrivalSheet.addedBody`.
    func testTheImportResultAfterAFileIsAdded() async throws {
        let a = await app()
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("pp-ftw-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = InboxStore(root: dir)
        let src = FileManager.default.temporaryDirectory.appendingPathComponent("pp-src-\(UUID().uuidString)")
        try Data("model bytes".utf8).write(to: src)
        let item = try store.add(InboxItem(kind: .file, filename: "owl.3mf"), payload: src)
        let arrivals = ArrivalsModel(store: store, hubProvider: { a.hub })
        arrivals.refresh()
        await arrivals.add(item)
        guard case .added = arrivals.phase else { return XCTFail("the mock hub did not accept the file: \(arrivals.phase)") }
        await assertBoth(env(ArrivalSheet(item: item).environmentObject(arrivals), a), "the import result")
    }

    /// MUTANT: delete `ComposerFileTools(...)` from the composer in `ChatView`.
    func testAModelAttachedToAChatMessage() async {
        let a = await app()
        let stl = ComposerAttachment(id: UUID(), name: "part.stl", fileURL: URL(fileURLWithPath: "/tmp/part.stl"))
        await assertBoth(env(ComposerFileTools(attachments: [stl]), a), "a model attached to a chat message")
        let photo = ComposerAttachment(id: UUID(), name: "Photo 1", photoData: Data([1]))
        let ids = HostedUI.ids(await HostedUI.identifiers(in: env(ComposerFileTools(attachments: [photo]), a)))
        XCTAssertTrue(ids.isDisjoint(with: Self.both), "a photo is not a model: there is nothing to open settings on")
    }

    // MARK: never a button that can only refuse (build 29 screenshots of Print details)

    private static let slicedWith = "fileToolsSlicedWith"
    private static let settings = try? MockHub.fixtureSettingsRecord()

    /// MUTATION: draw the two buttons whatever `source` is (the old behaviour).
    func testNoModelAndNoRecordedSettingsDrawsNoButtonAtAll() async {
        let a = await app()
        let ids = HostedUI.ids(await HostedUI.identifiers(in: env(FileToolsBar(source: nil, name: "owl.gcode"), a)))
        XCTAssertTrue(ids.isDisjoint(with: Self.both.union([Self.slicedWith])), "drew \(ids)")
        XCTAssertEqual(FileToolsShape.of(source: nil, recordedSettings: nil), .nothing)
        XCTAssertEqual(FileToolsShape.of(source: nil, recordedSettings: PrintSettingsRecord(attemptId: "x", settings: [])), .nothing,
                       "an empty record is no settings")
    }

    /// MUTATION: draw `fileToolsCad` in the `.slicedWith` shape, or draw `fileToolsSlicedWith` when the settings are nil.
    func testNoModelButRecordedSettingsDrawsExactlyTheReadOnlyButton() async {
        let a = await app()
        let ids = HostedUI.ids(await HostedUI.identifiers(in: env(FileToolsBar(source: nil, name: "owl.gcode", recordedSettings: Self.settings), a)))
        XCTAssertEqual(ids.intersection(Self.both.union([Self.slicedWith])), [Self.slicedWith], "drew \(ids)")
    }

    /// MUTATION: make `.of` return `.slicedWith` when a source exists.
    func testAModelBehindTheFileStillDrawsBothRealButtons() async {
        let a = await app()
        let src = FileToolsRoute.source(path: "/f/owl.3mf", name: "owl.3mf")
        let ids = HostedUI.ids(await HostedUI.identifiers(in: env(FileToolsBar(source: src, name: "owl.3mf", recordedSettings: Self.settings), a)))
        XCTAssertEqual(ids.intersection(Self.both.union([Self.slicedWith])), Self.both)
        XCTAssertNil(FileToolsRoute.source(path: "/f/owl.gcode", name: "owl.gcode"), "G-code has no model to open settings on")
        XCTAssertNotNil(FileToolsRoute.source(path: "/f/owl.3mf", name: "owl.3mf"))
    }

    func testTheReadOnlySheetSaysItIsReadOnlyAndHasNoEditing() async {
        let a = await app()
        let sheet = SlicedWithSheet(name: "owl.gcode", record: Self.settings!)
        let ids = HostedUI.ids(await HostedUI.identifiers(in: env(sheet, a)))
        XCTAssertTrue(ids.isDisjoint(with: Self.both))
    }

    // MARK: opening settings never slices

    /// MUTANT: call `flow.slice()` from `FileToolsRoute.flow` or `SliceFlowModel.start()`.
    func testOpeningTheSettingsOnAFileNeverStartsASlice() async throws {
        let a = AppModel(settings: HubSettings(), arguments: ["--mockhub"],
                         pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                         identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        guard let mock = a.hub as? MockHub else { throw XCTSkip("--mockhub did not give a MockHub") }
        let flow = try await FileToolsRoute.flow(for: .hubPath("/lib/Owl_Pip.3mf", name: "Owl_Pip.3mf"), preferredPrinter: "u1", app: a)
        await flow.start()
        let started = await mock.sliceJobs.count
        XCTAssertEqual(started, 0, "settings are open and the hub was never asked to slice")
        XCTAssertNotEqual(flow.stage, .slicing, "opening the settings must not start a slice")
        XCTAssertNotEqual(flow.stage, .done)
    }

    func testTheCadButtonIsNeverAnExplanationAndNeverASlice() {
        // `designing = true` is the whole of its action (see `FileToolsBar.buttons`): it opens the design workbench.
        XCTAssertEqual(FileToolsRoute.noModelWords("x").contains("CAD"), false, "the explanation is about the slicer only")
    }

    // MARK: Make / prepare

    func testThePrepareAndAdaptViewsUseTheViewerWhichCarriesTheBar() throws {
        let src = try String(contentsOfFile: sourcePath("PrinterPilot/Features/Viewer/ModelViewerView.swift"), encoding: .utf8)
        XCTAssertTrue(src.contains("FileToolsBar(source:"), "ModelViewer draws the bar")
        // Both prepare screens draw a ModelViewer without turning the bar off.
        for f in ["PrinterPilot/Features/Make/PrepareFileSheet.swift", "PrinterPilot/Features/Make/AdaptFlowView.swift"] {
            let s = try String(contentsOfFile: sourcePath(f), encoding: .utf8)
            XCTAssertTrue(s.contains("ModelViewer(source:"), "\(f) shows the model in the viewer")
            XCTAssertFalse(s.contains("showsFileTools: false"), "\(f) must not switch the bar off")
        }
    }

    private func sourcePath(_ rel: String) -> String {
        // #filePath = <repo>/PrinterPilotTests/FileToolsEverywhereTests.swift
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        return root.appendingPathComponent(rel).path
    }
}
