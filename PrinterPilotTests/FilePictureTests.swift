import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// EVERY PRINT AND EVERY FILE IS ACCOMPANIED BY AN IMAGE OF THAT FILE.
///
/// Three kinds of test here, and the difference matters:
///  1. PURE rules (which address is asked, what the sizes are, when the file leads the machine);
///  2. HOSTED-VIEW PIXEL tests: the real `FilePicture` / `PrinterSlot` in a real window, reading real pixels, because this
///     is about what the customer SEES and an accessibility query certified a button this week that the phone never drew;
///  3. the GUARD over the source tree, which fails when a view shows a file name with no picture beside it.
/// Each docstring names the MUTANT that must turn it red.
@MainActor
final class FilePictureTests: XCTestCase {

    /// VOICEOVER CAN ASK WHY (a picture "or says why not"). The custom action must be on the node VoiceOver actually reaches, which
    /// the `.accessibilityElement(children: .ignore)` above it would otherwise discard. Reads the real node.
    /// MUTANT: move the `.accessibilityAction` back inside `ExplainOnLongPress` -> the list is empty and this is red.
    func testAPicturelessRowThumbnailOffersVoiceOverTheActionWhyThereIsNoPicture() {
        let reason = "Connect your hub to see pictures."
        // SwiftUI only builds its accessibility nodes when accessibility automation is on (as it is under VoiceOver).
        if let h = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW), let f = dlsym(h, "_AXSSetAutomationEnabled") {
            unsafeBitCast(f, to: (@convention(c) (Bool) -> Void).self)(true)
        }
        func actions(width: CGFloat, fetch: @escaping (String) async throws -> HubPicture) -> [String] {
            let host = UIHostingController(rootView: AnyView(
                FilePicture(request: .remote("/x/\(UUID().uuidString)/picture", kind: "gcode", whyNone: ""), width: width, fetch: fetch)
                    .environmentObject(appModel())))
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
            window.frame = CGRect(x: 0, y: 0, width: 300, height: 300)
            window.rootViewController = host
            window.makeKeyAndVisible()
            defer { window.isHidden = true }
            func collect(_ o: AnyObject, _ depth: Int = 0) -> [String] {
                guard depth < 12 else { return [] }
                var out = (o as? NSObject)?.accessibilityCustomActions?.map(\.name) ?? []
                if let v = o as? UIView {
                    for sub in v.subviews { out += collect(sub, depth + 1) }
                }
                for e in ((o as? NSObject)?.accessibilityElements ?? []) { if let e = e as AnyObject? { out += collect(e, depth + 1) } }
                if let n = o as? NSObject, n.accessibilityElements == nil {
                    for i in 0..<max(0, n.accessibilityElementCount()) where n.accessibilityElementCount() != NSNotFound {
                        if let e = n.accessibilityElement(at: i) { out += collect(e as AnyObject, depth + 1) }
                    }
                }
                return out
            }
            var found: [String] = []
            let deadline = Date().addingTimeInterval(3)
            repeat {
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.15))
                found = collect(host.view)
            } while found.isEmpty && Date() < deadline
            return found
        }
        let small = actions(width: 44) { _ in throw PictureMissing(reason: reason) }
        XCTAssertTrue(small.contains("Why is there no picture?"), "a 44pt picture-less thumbnail offers the action (saw \(small))")
        let large = actions(width: 140) { _ in throw PictureMissing(reason: reason) }
        XCTAssertFalse(large.contains("Why is there no picture?"), "a large tile prints its reason and offers no action (saw \(large))")
    }

    /// WHO MAY EXPLAIN: a row thumbnail never takes the primary tap, so it explains on a long press, and only when it has no
    /// picture, has a sentence, and is too small to print it. A tile 110pt or wider prints its own sentence and attaches nothing;
    /// a tile that shows a picture says nothing. MUTANTS: drop the `width < roomForReason` clause (large tile gains a gesture);
    /// drop `!hasImage`.
    func testOnlyASmallPicturelessTileWithASentenceExplainsOnLongPress() {
        let f = FilePicture.explainsOnLongPress
        XCTAssertTrue(f(false, "Connect your hub to see pictures.", 44), "the 44pt row thumbnail with no picture")
        XCTAssertTrue(f(false, "why", 109))
        XCTAssertFalse(f(false, "why", 110), "a tile 110pt wide prints its reason and has no gesture")
        XCTAssertFalse(f(false, "why", 200))
        XCTAssertFalse(f(true, "stale reason", 44), "a tile that shows its picture says nothing")
        XCTAssertFalse(f(false, nil, 44))
        XCTAssertFalse(f(false, "", 44))
    }

    /// THE "i" STAYS CLEAR OF THE MIDDLE OF THE TILE. Tapping the "i" says why, and "the rest of the tile still belongs to the row".
    /// #171's fixed 6 pt padding made the "i"'s square reach the centre of a 44 pt row thumbnail, so a tap in the middle showed the
    /// reason instead of opening the file or the print.
    /// MUTANT: return `icon + 12` unbounded and the 44 pt case fails (FilePictureScreensUITests' picture-less taps fail too).
    func testTheWhyTapSquareStaysClearOfTheTilesMiddle() {
        for (w, h) in [(44.0, 44.0), (56.0, 56.0), (72.0, 72.0), (84.0, 84.0), (100.0, 60.0)] as [(CGFloat, CGFloat)] {
            let side = FilePicture.whyTapSide(width: w, height: h)
            XCTAssertLessThanOrEqual(side, min(w, h) / 2 - FilePicture.whyClearOfCentre, "the \(w)x\(h) tile's middle belongs to the row")
            XCTAssertGreaterThanOrEqual(side, max(9, w * 0.22), "the i itself is never clipped")
        }
        XCTAssertEqual(FilePicture.whyTapSide(width: 100, height: 100), 100 * 0.22 + 12, accuracy: 0.01,
                       "a tile with room keeps the full 6 pt round the icon")
    }

    // MARK: harness

    private static let size = CGSize(width: 390, height: 300)

    private func appModel() -> AppModel {
        AppModel(settings: HubSettings(defaults: UserDefaults(suiteName: "pp-fp-\(UUID().uuidString)")!, secrets: MemorySecretStore()),
                 arguments: [], pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                 identityStore: MemoryRelayIdentityStore(), makeRelayLink: { _ in FakeRelay() },
                 lanProbe: { _ in true }, watchRoutes: false)
    }

    /// Draws `content` in a real window until `settled` says it has drawn what it should (or 3 s pass), returns the pixels.
    private func render<V: View>(_ name: String, _ content: V, until settled: (Pixels) -> Bool = { _ in true }) -> Pixels {
        let host = UIHostingController(rootView: AnyView(
            ZStack(alignment: .topLeading) { Color.white; content.padding(0) }
                .frame(width: Self.size.width, height: Self.size.height, alignment: .topLeading)
                .ignoresSafeArea()
                .environmentObject(appModel())))
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: Self.size)
        window.rootViewController = host
        window.makeKeyAndVisible()
        var px = Pixels(UIImage())
        let deadline = Date().addingTimeInterval(3)
        repeat {
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.15))
            let image = UIGraphicsImageRenderer(size: Self.size).image { _ in
                window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
            }
            px = Pixels(image)
            if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
                try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
                try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
            }
        } while !settled(px) && Date() < deadline
        window.isHidden = true
        return px
    }

    struct Pixels {
        let data: [UInt8], w: Int, h: Int, scale: Int
        init(_ image: UIImage) {
            guard let cg = image.cgImage else { data = []; w = 0; h = 0; scale = 1; return }
            w = cg.width; h = cg.height; scale = Int(image.scale)
            var d = [UInt8](repeating: 0, count: w * h * 4)
            let ctx = CGContext(data: &d, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                                space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
            ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
            data = d
        }
        /// RGB at a POINT position.
        func at(_ x: Int, _ y: Int) -> (r: Int, g: Int, b: Int) {
            guard w > 0 else { return (0, 0, 0) }
            let i = ((y * scale) * w + (x * scale)) * 4
            return (Int(data[i]), Int(data[i + 1]), Int(data[i + 2]))
        }
        /// How many pixels in a point rectangle are far from white (ink): text and drawings.
        func ink(_ x0: Int, _ y0: Int, _ x1: Int, _ y1: Int) -> Int {
            var n = 0
            for y in y0..<y1 { for x in x0..<x1 { let p = at(x, y); if p.r + p.g + p.b < 600 { n += 1 } } }
            return n
        }
        func isColour(_ x: Int, _ y: Int, r: Int, g: Int, b: Int, tolerance: Int = 40) -> Bool {
            let p = at(x, y)
            return abs(p.r - r) <= tolerance && abs(p.g - g) <= tolerance && abs(p.b - b) <= tolerance
        }
    }

    private static func solid(_ colour: UIColor, jpeg: Bool = false, side: CGFloat = 200) -> Data {
        let img = UIGraphicsImageRenderer(size: CGSize(width: side, height: side)).image { c in
            colour.setFill(); c.fill(CGRect(x: 0, y: 0, width: side, height: side))
        }
        return jpeg ? img.jpegData(compressionQuality: 0.95)! : img.pngData()!
    }

    private static let magenta = UIColor(red: 1, green: 0, blue: 1, alpha: 1)
    private static let green = UIColor(red: 0, green: 0.8, blue: 0, alpha: 1)

    // MARK: 1. pure rules

    /// A print's picture is asked of the hub's one resolver, with the size in the address.
    /// MUTANT: make `PictureRequest.print` ask `/v1/files/thumbnail` (the old by-name route) instead.
    func testAPrintAsksTheHubsOnePrintPictureAddress() {
        let run = PrintRun(printId: "a1-20261018T171509", file: "Ultra Satisfying Fidget Flexy Ring", startedAt: Date(), endedAt: nil,
                           durationS: 1, state: "complete", frames: 3, hasVideo: false, flags: [], segments: [], printerId: "a1")
        XCTAssertEqual(PictureRequest.print(run).url, "/v1/prints/a1-20261018T171509/picture?size=small")
        XCTAssertEqual(PictureRequest.print(run, large: true).url, "/v1/prints/a1-20261018T171509/picture?size=large")
        var withUrl = run; withUrl.pictureUrl = "/v1/prints/x/picture"
        XCTAssertEqual(PictureRequest.print(withUrl).url, "/v1/prints/x/picture?size=small", "the hub's own address wins")
    }

    /// The Printers screen: the file leads exactly while something is being made.
    /// MUTANT: return `true` for `.idle`, or ignore `hasJob`.
    func testTheFilePictureLeadsThePrinterPhotoOnlyWhileAPrintIsBeingMade() {
        XCTAssertTrue(PrinterSlot.filePictureLeads(state: .printing, hasJob: true))
        XCTAssertTrue(PrinterSlot.filePictureLeads(state: .paused, hasJob: true))
        XCTAssertFalse(PrinterSlot.filePictureLeads(state: .idle, hasJob: true), "no print is being made: the machine's own photo")
        XCTAssertFalse(PrinterSlot.filePictureLeads(state: .printing, hasJob: false), "nothing to show a picture OF")
    }

    /// MUTANT: remove the `min(1024, ...)` ceiling or the 64 floor in `PictureSizing.maxPixel`.
    func testPicturesAreDecodedToTheTileNotToTheirOwnSize() throws {
        XCTAssertEqual(PictureSizing.maxPixel(points: 44, scale: 3), 165)
        XCTAssertEqual(PictureSizing.maxPixel(points: 4, scale: 1), 64)
        XCTAssertEqual(PictureSizing.maxPixel(points: 900, scale: 3), 1024)
        let big = Self.solid(.red, side: 1600)
        let small = try XCTUnwrap(PictureSizing.downsample(big, maxPixel: 132))
        XCTAssertLessThanOrEqual(max(small.cgImage!.width, small.cgImage!.height), 132)
        XCTAssertLessThan(ImageCache.cost(of: small), ImageCache.cost(of: UIImage(data: big)!) / 100,
                          "the bitmap that is HELD is a fraction of the picture sent")
    }

    /// A long history must not open a long line of requests at once.
    /// MUTANT: set `PictureGate.shared`'s limit to 1000 (or delete the wait in `run`).
    func testNoMoreThanFourPicturesAreInFlightAtOnce() async throws {
        let gate = PictureGate(limit: 4)
        var live = 0, peak = 0
        let lock = NSLock()
        try await withThrowingTaskGroup(of: Void.self) { group in
            for _ in 0..<24 {
                group.addTask {
                    try await gate.run {
                        lock.lock(); live += 1; peak = max(peak, live); lock.unlock()
                        try await Task.sleep(nanoseconds: 20_000_000)
                        lock.lock(); live -= 1; lock.unlock()
                    }
                }
            }
            try await group.waitForAll()
        }
        XCTAssertLessThanOrEqual(peak, 4)
        XCTAssertGreaterThan(peak, 1, "and it is not serial either")
    }

    /// An old hub's plain-text 404 is NOT a reason (the tile then tries its fallback); a hub's JSON answer is.
    /// MUTANT: make `PictureWire.missing` return a reason for non-JSON bodies.
    func testOnlyAHubsOwnSentenceCountsAsAReasonForNoPicture() {
        XCTAssertNil(PictureWire.missing(from: Data("404: Not Found".utf8)))
        XCTAssertEqual(PictureWire.missing(from: Data(#"{"reason":"No photos.","fix":"Slice it.","source":"none"}"#.utf8))?.reason,
                       "No photos. Slice it.")
    }

    // MARK: 2. pixels

    /// The slicer's picture fills the tile.
    /// MUTANT: make `FilePicture.load` never assign `image` (or draw only the placeholder).
    func testTheSlicersPictureIsActuallyDrawnInTheTile() {
        let px = render("fp-embedded", FilePicture(request: .remote("/x/\(UUID().uuidString)/picture", kind: "3mf", whyNone: ""), width: 100,
                                                  fetch: { _ in HubPicture(data: Self.solid(Self.magenta), source: .embedded) }),
                        until: { $0.isColour(50, 50, r: 255, g: 0, b: 255) })
        XCTAssertTrue(px.isColour(50, 50, r: 255, g: 0, b: 255), "centre of the tile is \(px.at(50, 50)), not the picture")
        XCTAssertTrue(px.isColour(10, 10, r: 255, g: 0, b: 255), "the picture fills the corner too")
        let badge = px.at(22, 78)
        XCTAssertGreaterThan(badge.r, 200, "an embedded picture carries NO camera badge: \(badge)")
    }

    /// A CAMERA FRAME IS NEVER A TILE'S PICTURE (photos mixed in with renders). An older hub that still sends one is answered with the "no
    /// picture" tile and its sentence; the photo is not drawn, and there is no camera badge any more.
    /// MUTANT: drop the `ModelPictureRule.isModelPicture` guard in `FilePicture.load`.
    func testACameraFrameIsNeverDrawnAsATilesPicture() {
        var told: [String?] = []
        let px = render("fp-camera", FilePicture(request: .remote("/x/\(UUID().uuidString)/picture", kind: "3mf", whyNone: ""), width: 100,
                                                onReason: { told.append($0) },
                                                fetch: { _ in HubPicture(data: Self.solid(Self.green, jpeg: true), source: .camera) }),
                        until: { _ in !told.isEmpty })
        XCTAssertEqual(told.last ?? nil, ModelPictureRule.noModelSentence, "the tile says there is no model picture")
        XCTAssertFalse(px.at(75, 25).g > 150 && px.at(75, 25).r < 100, "the camera photo is NOT drawn: \(px.at(75, 25))")
    }

    /// NO PICTURE is not an anonymous cube: the tile says why, in the hub's words.
    /// MUTANT: remove the `Text(text)` in `placeholder`, or stop calling `setReason` for a `PictureMissing`.
    func testATileWithNoPictureSaysWhy() {
        let with = render("fp-missing", FilePicture(request: .remote("/x/\(UUID().uuidString)/picture", kind: "gcode", whyNone: ""), width: 140,
                                                   fetch: { _ in throw PictureMissing(reason: "The hub took no photos of this print and does not have the file.") }),
                          until: { $0.ink(4, 4, 136, 136) > 400 })
        let without = render("fp-missing-blank", FilePicture(request: .remote("/x/\(UUID().uuidString)/picture", kind: "gcode", whyNone: ""), width: 140,
                                                            fetch: { _ in throw PictureMissing(reason: "") }))
        XCTAssertGreaterThan(with.ink(4, 4, 136, 136), without.ink(4, 4, 136, 136) + 300,
                             "the sentence is drawn: \(with.ink(4, 4, 136, 136)) ink vs \(without.ink(4, 4, 136, 136)) without it")
    }

    /// THE PRINTERS SCREEN, in pixels. Printing: the file's picture leads and the machine is a corner badge.
    /// Idle: the machine's photo, and none of the file.
    /// MUTANT: make `PrinterSlot.filePictureLeads` return false.
    func testAPrintingPrinterShowsTheFilesPictureAndAnIdleOneShowsTheMachine() {
        var printing = Fixtures.printer(state: .printing)
        printing.job = Printer.Job(file: "16x_Wyverns_60pct_SV08Max.gcode", startedAt: nil, progress: 0.4)
        let a = render("slot-printing", PrinterSlot(printer: printing, width: 120, height: 90,
                                                  fetch: { _ in HubPicture(data: Self.solid(Self.magenta), source: .embedded) }),
                       until: { $0.isColour(30, 30, r: 255, g: 0, b: 255) })
        XCTAssertTrue(a.isColour(30, 30, r: 255, g: 0, b: 255), "printing: the leading slot is the file's picture, got \(a.at(30, 30))")
        XCTAssertFalse(a.isColour(112, 82, r: 255, g: 0, b: 255), "and the corner holds the machine, not more of the file: \(a.at(112, 82))")

        var idle = printing; idle.state = .idle
        let b = render("slot-idle", PrinterSlot(printer: idle, width: 120, height: 90,
                                              fetch: { _ in HubPicture(data: Self.solid(Self.magenta), source: .embedded) }))
        XCTAssertFalse(b.isColour(30, 30, r: 255, g: 0, b: 255), "idle: no file is being made, so no file picture: \(b.at(30, 30))")
    }

    // MARK: 2a. one picture rule: loading is quiet, a camera frame is badged

    /// THE DECISION: the kind icon means "the hub said there is no picture", never "still loading".
    /// MUTANT: `tileContent` returns `.kindIcon` when `loading` (the old behaviour), or checks `loading` before `hasImage`.
    func testTheKindIconIsShownOnlyWhenTheHubSaidThereIsNoPicture() {
        let f = FilePicture.tileContent
        XCTAssertEqual(f(false, nil, true), .loading, "waiting: quiet, no icon")
        XCTAssertEqual(f(false, "No photos.", false), .kindIcon, "the hub answered with a reason")
        XCTAssertEqual(f(false, nil, false), .kindIcon, "answered, no picture, no sentence: still the honest icon")
        XCTAssertEqual(f(true, nil, false), .picture)
        XCTAssertEqual(f(true, nil, true), .picture, "a picture beats a stale loading flag")
    }

    /// IN PIXELS: a tile whose fetch never returns draws NO kind icon; the same tile once the hub says "none" does.
    /// MUTANT: in `body`, draw `placeholder` for `.loading`.
    func testATileStillWaitingForTheHubDrawsNoIcon() {
        let waiting = render("fp-loading", FilePicture(request: .remote("/x/\(UUID().uuidString)/picture", kind: "gcode", whyNone: ""), width: 100,
                                                      fetch: { _ in try await Task.sleep(nanoseconds: 60_000_000_000); throw PictureMissing(reason: "") }))
        let none = render("fp-none", FilePicture(request: .remote("/x/\(UUID().uuidString)/picture", kind: "gcode", whyNone: ""), width: 100,
                                                fetch: { _ in throw PictureMissing(reason: "") }),
                          until: { $0.ink(20, 20, 80, 80) > 10 })
        XCTAssertEqual(waiting.ink(8, 8, 92, 92), 0, "a loading tile is blank, not the cube")
        XCTAssertGreaterThan(none.ink(8, 8, 92, 92), 10, "an answered 'no picture' keeps the kind icon")
    }

    /// A PRINTING row asks the hub's one resolver for the MODEL's picture and draws it; a camera frame from an old hub is not drawn.
    /// MUTANT: `PictureRequest.currentJob` asks a stock address that does not go through the hub, or the camera guard is removed.
    func testAPrintingRowAsksTheHubForTheModelPictureAndNeverDrawsACameraFrame() {
        var printing = Fixtures.printer(state: .printing)
        printing.job = Printer.Job(file: "16x_Wyverns_60pct_SV08Max.gcode", startedAt: nil, progress: 0.4)
        var asked: [String] = []
        let px = render("slot-camera", PrinterSlot(printer: printing, width: 120, height: 90,
                                                  fetch: { url in asked.append(url); return HubPicture(data: Self.solid(Self.green, jpeg: true), source: .camera) }),
                        until: { _ in !asked.isEmpty })
        XCTAssertEqual(asked.first, "/v1/printers/p1/job/picture?size=small", "asked through the hub's one resolver")
        XCTAssertFalse(px.at(60, 30).g > 150 && px.at(60, 30).r < 100, "the camera frame is not drawn: \(px.at(60, 30))")
    }

    // MARK: 2a2. stability: a shown picture is never blanked by a refresh

    private struct Reloader: View {
        let fetch: (String) async throws -> HubPicture
        let url: String
        @State private var n = 0
        var body: some View {
            FilePicture(request: PictureRequest(url: url, kind: "3mf", whyNone: "v\(n)", cacheable: false, revalidates: true), width: 100, fetch: fetch)
                .onAppear { DispatchQueue.main.asyncAfter(deadline: .now() + 1.0) { n = 1 } }
        }
    }

    /// The user's Printers tab: the same tile flipped between a picture and the blank placeholder from one refresh to the next. A
    /// refresh re-runs the load; the second fetch FAILS here, and the first picture must still be on the tile.
    /// MUTANT: put `image = nil` back at the top of `FilePicture.load`, or call `setReason` when a refetch fails.
    func testATileWhoseSecondFetchFailsKeepsItsFirstPicture() {
        var calls = 0
        var secondAt: Date?
        let px = render("fp-stable", Reloader(fetch: { _ in
            calls += 1
            if calls == 1 { return HubPicture(data: Self.solid(Self.magenta), source: .embedded) }
            if secondAt == nil { secondAt = Date() }
            throw PictureMissing(reason: "transient")
        }, url: "/x/\(UUID().uuidString)/picture"), until: { _ in
            if let t = secondAt { return Date().timeIntervalSince(t) > 0.5 }
            return false
        })
        XCTAssertGreaterThanOrEqual(calls, 2, "the tile did ask again")
        XCTAssertTrue(px.isColour(50, 50, r: 255, g: 0, b: 255), "and still shows the first picture: \(px.at(50, 50))")
    }

    /// A RUNNING job's picture is remembered per print: the address is per printer, so the FILE is in the key, and it is
    /// asked again behind the cached picture. MUTANT: `currentJob` back to `cacheable: false`, or drop the identity.
    func testARunningJobsPictureIsCachedPerFileAndStillRevalidated() {
        let a = PictureRequest.currentJob(printerId: "p1", file: "one.gcode")
        let b = PictureRequest.currentJob(printerId: "p1", file: "two.gcode")
        XCTAssertEqual(a.url, b.url, "the address is per printer")
        XCTAssertNotEqual(a.identity, b.identity, "so the file tells one print from the next")
        XCTAssertTrue(a.cacheable); XCTAssertTrue(a.revalidates)
        let run = PrintRun(printId: "r1", file: "x", startedAt: Date(), endedAt: nil, durationS: 1, state: "in_progress",
                           frames: 0, hasVideo: false, flags: [], segments: [])
        XCTAssertTrue(PictureRequest.print(run).cacheable); XCTAssertTrue(PictureRequest.print(run).revalidates)
    }

    /// A NEW print NEVER inherits the previous print's cached render, even when the printer reports both under one job name
    /// or under none. The address `/v1/printers/{id}/job/picture` is per printer and answers for whatever prints NOW; the
    /// start time is what tells two prints apart (the H3C showed an earlier print's dragon over the feeder mounts, because
    /// the key was the file name alone). MUTANT: `currentJob` drops `startedAt` from the identity, or keys only on the file
    /// name.
    func testARunningJobKeyIsPerPrintNotPerName() {
        let first = Date(timeIntervalSince1970: 1_762_600_000)          // one print
        let later = first.addingTimeInterval(3 * 3600)                   // a different print, same printer, three hours on
        // Same job NAME, different prints: the start time must split them, so the dragon cannot carry over to the feeder.
        let a = PictureRequest.currentJob(printerId: "h3c", file: "0.2mm layer, 2 walls, 15% infill", startedAt: first)
        let b = PictureRequest.currentJob(printerId: "h3c", file: "0.2mm layer, 2 walls, 15% infill", startedAt: later)
        XCTAssertEqual(a.url, b.url, "the address is per printer")
        XCTAssertNotEqual(a.identity, b.identity, "same name, different print -> different key")
        XCTAssertTrue(a.cacheable)

        // A derived start time that drifts a second between polls (the U1's does) keeps ONE key, so the card does not
        // thrash or blank every refresh.
        let drifted = PictureRequest.currentJob(printerId: "h3c", file: "0.2mm layer, 2 walls, 15% infill",
                                                startedAt: first.addingTimeInterval(1))
        XCTAssertEqual(a.identity, drifted.identity, "a one-second drift stays in one key")

        // A job the printer gives no name is told apart by its start alone, and is still cached (no collapse to the bare
        // per-printer address, which every print would share).
        let noName = PictureRequest.currentJob(printerId: "h3c", file: nil, startedAt: first)
        let noNameLater = PictureRequest.currentJob(printerId: "h3c", file: nil, startedAt: later)
        XCTAssertFalse((noName.identity ?? "").isEmpty); XCTAssertTrue(noName.cacheable)
        XCTAssertNotEqual(noName.identity, noNameLater.identity)

        // Nothing to tell prints apart at all: not cached, so a shared address can never serve a stale render.
        XCTAssertFalse(PictureRequest.currentJob(printerId: "h3c", file: nil, startedAt: nil).cacheable)
    }

    // MARK: 2b. the search result card (image-led)

    /// A search result as the customer sees it: the picture across the top, then the words.
    private func resultCard(url: String?, fetch: @escaping (URL) async -> Data?) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            AISearchResultImage(urlString: url, siteTitle: "MakerWorld", fetch: fetch)
            Text("Dragon wing mount, 4 colour").font(.ppBodyMedium).foregroundStyle(Color.black)
        }
        .padding(0)
        .frame(width: 340, alignment: .topLeading)
    }

    /// The topmost row of pixels, from the top, that holds ink for the title line: where the words START.
    private func titleStartsAt(_ px: Pixels, below: Int) -> Int? {
        for y in below..<(Int(Self.size.height) - 6) where px.ink(8, y, 200, y + 1) > 4 { return y }
        return nil
    }

    /// WITH a picture: a full-width 160 pt image across the top, and the title beneath it.
    /// MUTANT: set `AISearchResultImage.height` to 64, or put the title above the image.
    func testASearchResultLeadsWithAFullWidthPictureAndTheWordsSitUnderIt() {
        let px = render("result-with-image", resultCard(url: "https://example.test/a.png", fetch: { _ in Self.solid(Self.magenta) }),
                        until: { $0.isColour(170, 80, r: 255, g: 0, b: 255) })
        XCTAssertTrue(px.isColour(5, 5, r: 255, g: 0, b: 255), "the picture reaches the top-left corner: \(px.at(5, 5))")
        XCTAssertTrue(px.isColour(334, 5, r: 255, g: 0, b: 255), "and the right edge: full width, \(px.at(334, 5))")
        XCTAssertTrue(px.isColour(170, 150, r: 255, g: 0, b: 255), "and is about 160 pt tall: \(px.at(170, 150))")
        XCTAssertFalse(px.isColour(170, 175, r: 255, g: 0, b: 255), "but no taller than that")
        let title = titleStartsAt(px, below: 162)
        XCTAssertNotNil(title); XCTAssertGreaterThan(title ?? 0, 160, "the words are UNDER the picture")
        XCTAssertLessThan(title ?? 999, 215, "and still on screen")
    }

    /// A picture that will not load collapses the box to a slim strip that SAYS so: no 160 pt hole, words still near the top.
    /// MUTANT: remove the `phase == .none ? Self.slimHeight : Self.height` collapse.
    func testASearchResultWhoseImageFailsCollapsesToASlimDeliberateStrip() {
        let failed = render("result-image-fails", resultCard(url: "https://example.test/gone.png", fetch: { _ in nil }),
                            until: { ($0.ink(8, 10, 330, 40)) > 30 })
        let title = titleStartsAt(failed, below: 60)
        XCTAssertNotNil(title)
        XCTAssertLessThan(title ?? 999, 90, "the words moved up under a slim strip instead of sitting under a 160 pt hole: \(title ?? -1)")
        XCTAssertGreaterThan(failed.ink(8, 10, 330, 40), 30, "the strip carries its words ('No picture from MakerWorld')")
        XCTAssertFalse(failed.isColour(170, 20, r: 255, g: 0, b: 255))
    }

    /// No address at all is the same deliberate strip, from the first frame (nothing is fetched).
    /// MUTANT: start the phase as `.loading` whatever the address.
    func testASearchResultWithNoPictureAddressIsTheSlimStripImmediately() {
        let px = render("result-no-url", resultCard(url: nil, fetch: { _ in XCTFail("nothing should be fetched"); return nil }))
        let title = titleStartsAt(px, below: 60)
        XCTAssertLessThan(title ?? 999, 90, "words under a slim strip: \(title ?? -1)")
        XCTAssertGreaterThan(px.ink(8, 10, 330, 40), 30, "the strip says there is no picture")
    }

    // MARK: 3. the guard

    private func root(file: StaticString = #filePath) -> URL {
        URL(fileURLWithPath: "\(file)").deletingLastPathComponent().deletingLastPathComponent()
    }

    private func realSources() throws -> [PictureGuard.Source] {
        var out: [PictureGuard.Source] = []
        for dir in ["PrinterPilot/Features", "PrinterPilotWidgets"] {
            let url = root().appendingPathComponent(dir)
            let e = FileManager.default.enumerator(at: url, includingPropertiesForKeys: nil)
            while let f = e?.nextObject() as? URL {
                guard f.pathExtension == "swift" else { continue }
                out.append(PictureGuard.Source(name: f.lastPathComponent, text: try String(contentsOf: f, encoding: .utf8)))
            }
        }
        return out
    }

    /// THE RULE, over the real tree: every view that shows a print or file name has a picture, or is on the exemption
    /// list with its reason. MUTANT: delete the `FilePicture(` in `JobsView.finishedRow`.
    func testEveryViewThatShowsAFileNameShowsItsPictureOrIsExemptWithAReason() throws {
        let found = PictureGuard.unpictured(try realSources())
        let keys = Set(found.map(\.key))
        let missing = keys.subtracting(PictureGuard.exemptions.keys).sorted()
        XCTAssertTrue(missing.isEmpty, "these views show a print or file with no picture beside it: \(missing). "
                      + "Add `FilePicture(request: ...)` (see PictureRequest), do NOT add an exemption.")
        let stale = Set(PictureGuard.exemptions.keys).subtracting(keys).sorted()
        XCTAssertTrue(stale.isEmpty, "these exemptions are now satisfied (or the view is gone): DELETE them: \(stale)")
    }

    /// THE LIST ONLY SHRINKS. Adding an entry is a visible edit of this number, which a reviewer sees.
    /// MUTANT: add an exemption entry without lowering/raising this.
    func testTheExemptionListCanOnlyShrink() {
        XCTAssertLessThanOrEqual(PictureGuard.exemptions.count, PictureGuard.exemptionCeiling)
        for (key, why) in PictureGuard.exemptions {
            XCTAssertGreaterThan(why.split(separator: " ").count, 8, "\(key): an exemption needs an honest reason in words")
        }
    }

    /// The scanner itself, on synthetic sources, so a green real-tree result cannot be the scanner finding nothing.
    func testTheScannerFlagsAFileNameWithNoPictureAndPassesOneWithAPicture() {
        let bad = PictureGuard.Source(name: "A.swift", text: """
        struct Row: View { var run: PrintRun
            var body: some View { HStack { Text(run.file) } } }
        """)
        let good = PictureGuard.Source(name: "B.swift", text: """
        struct Row: View { var run: PrintRun
            var body: some View { HStack { FilePicture(request: .print(run)); Text(run.file) } } }
        """)
        let viaCaller = PictureGuard.Source(name: "C.swift", text: """
        struct Row: View { var job: Job
            var body: some View { HStack { PrinterSlot(printer: p); titleBlock } }
            private var titleBlock: some View { MarqueeText(text: job.file) } }
        """)
        let nested = PictureGuard.Source(name: "D.swift", text: """
        struct Screen: View {
            var body: some View { fileRow(f); jobRow(j) }
            private func fileRow(_ f: HubFile) -> some View { HStack { FilePicture(request: .file(path: nil, kind: nil)); Text(f.name) } }
            private func jobRow(_ j: JobSummary) -> some View { HStack { MarqueeText(text: j.file) } }
        }
        """)
        XCTAssertEqual(PictureGuard.unpictured([bad]).map(\.key), ["A.swift::body"])
        XCTAssertTrue(PictureGuard.unpictured([good]).isEmpty)
        XCTAssertTrue(PictureGuard.unpictured([viaCaller]).isEmpty, "a helper called from a view that has the picture is covered")
        XCTAssertEqual(PictureGuard.unpictured([nested]).map(\.key), ["D.swift::jobRow"],
                       "one picture in a screen does not excuse its other row")
    }
}

/// THE GUARD, and what it can and cannot see.
///
/// WHAT IT DOES. It reads every Swift file under `Features` and the widgets, finds every `some View` declaration (a struct,
/// a `var ...: some View`, a `func ...-> some View`), and takes each one's OWN text (nested declarations removed). A
/// declaration that prints a file or print name (a `Text`, `MarqueeText` or `Label` on the same line as a field this
/// app uses for one: `.file`, `.fileName`, `file.name`, `f.name`, ...) must contain `FilePicture(`, `RemoteThumbnail(`,
/// `ModelViewer(` or `PrinterSlot(`, or be called by a declaration that does. Otherwise it is listed.
///
/// WHAT IT CANNOT DO, said plainly rather than hidden. It matches on the NAMES this app gives those fields. A new view that
/// names its file field something else (`Text(thing.title)`) is invisible to it; the review of a new screen has to
/// check, and the pixel tests above are the other half. It does not know whether the picture is beside the right file.
/// It is a tripwire for the common way this rule lapses (copying a row and forgetting the tile), not a proof.
///
/// THE EXEMPTIONS ONLY SHRINK. `testEveryViewThat...` fails if a listed view is now pictured (delete the entry),
/// and `testTheExemptionListCanOnlyShrink` pins a ceiling, so growing the list is a visible edit of two places.
enum PictureGuard {
    struct Source { var name: String; var text: String }
    struct Finding { var key: String }

    /// Today's exemptions. Each is a view that shows a file name and CANNOT have its picture yet, and why.
    static let exemptionCeiling = 3
    static let exemptions: [String: String] = [
        "AlertsView.swift::body": "An alert carries only the job's NAME and not which print it was, so asking for the current job's picture would show a different print once the printer moves on; the fix is alerts carrying a print id, which is a hub change.",
        "PrintSurfaceViews.swift::body": "Lock Screen, Dynamic Island and widgets run in a separate process and cannot fetch from the hub; a picture there needs the app to write a small image into a shared app group, which needs a portal change.",
        "SiteBrowserView.swift::choiceList": "These are entries inside a zip the customer has not added yet, so no file exists on the Mac for the hub to read a picture from; extracting each model's preview from the zip on the phone is a separate piece of work.",
    ]

    static func unpictured(_ sources: [Source]) -> [Finding] {
        var out: [Finding] = []
        for src in sources {
            let clean = stripped(src.text)
            let decls = declarations(in: clean)
            for d in decls {
                let own = ownText(of: d, among: decls, in: clean)
                guard shows(own), !hasPicture(own) else { continue }
                let callers = decls.filter { $0.name != d.name && ownText(of: $0, among: decls, in: clean).contains(d.name) }
                if callers.contains(where: { hasPicture(ownText(of: $0, among: decls, in: clean)) }) { continue }
                out.append(Finding(key: "\(src.name)::\(d.name)"))
            }
        }
        return out
    }

    static func shows(_ text: String) -> Bool {
        text.range(of: displayPattern, options: .regularExpression) != nil
            || text.range(of: bindPattern, options: .regularExpression) != nil
    }
    /// `if let job = item.jobName { Text(job) ... }`: a file field bound to a short name and then shown.
    private static let bindPattern = #"if let \w+ = [\w.?]*\b(jobName|fileName|file)\b"#
    static func hasPicture(_ text: String) -> Bool {
        // `SiteImageView(` is the native MakerWorld / Printables picture (a site's own CDN image, cached on the phone).
        ["FilePicture(", "RemoteThumbnail(", "AISearchResultImage(", "ModelViewer(", "PrinterSlot(", "SiteImageView("].contains { text.contains($0) }
    }

    private static let displayPattern =
        #"\b(Text|MarqueeText|Label)\([^\n]*(\.file\b|\.fileName\b|\bfile\.name\b|\bf\.name\b|\bj\.file\b|\be\.name\b|\bcandidate\.name\b|\bc\.name\b|\bitem\.name\b|\bprint\.fileName\b|\bjobName\b|\bmodel\.name\b)"#

    struct Decl { var name: String; var range: Range<Int> }

    /// Comments and string contents blanked (same length), so braces inside them cannot confuse the matcher.
    static func stripped(_ s: String) -> String {
        var out = Array(s.unicodeScalars), i = 0
        func blank(_ a: Int, _ b: Int) { for k in a..<min(b, out.count) where out[k] != "\n" { out[k] = " " } }
        while i < out.count {
            if out[i] == "/", i + 1 < out.count, out[i + 1] == "/" {
                var j = i; while j < out.count, out[j] != "\n" { j += 1 }; blank(i, j); i = j
            } else if out[i] == "/", i + 1 < out.count, out[i + 1] == "*" {
                var j = i + 2; while j + 1 < out.count, !(out[j] == "*" && out[j + 1] == "/") { j += 1 }; blank(i, j + 2); i = j + 2
            } else if out[i] == "\"" {
                var j = i + 1
                // keep interpolations out of it: this matcher only needs the braces balanced
                while j < out.count, out[j] != "\"", out[j] != "\n" { if out[j] == "\\" { j += 1 }; j += 1 }
                // the string's contents may be the field names we are looking for (Text("...file...")), so blank them
                blank(i + 1, j); i = j + 1
            } else { i += 1 }
        }
        return String(String.UnicodeScalarView(out))
    }

    static func declarations(in s: String) -> [Decl] {
        let chars = Array(s.unicodeScalars)
        let ns = s as NSString
        let patterns = [
            #"\bstruct\s+(\w+)\s*(?::[^{]*\bView\b[^{]*)\{"#,
            #"\bvar\s+(\w+)\s*:\s*some View\s*\{"#,
            #"\bfunc\s+(\w+)\s*\([^{]*?\)\s*->\s*some View\s*\{"#,
        ]
        var out: [Decl] = []
        for p in patterns {
            let re = try! NSRegularExpression(pattern: p)
            for m in re.matches(in: s, range: NSRange(location: 0, length: ns.length)) {
                let nameRange = m.range(at: 1)
                let start = utf16ToScalar(s, m.range.location)
                var depth = 0, end = start, k = utf16ToScalar(s, m.range.location + m.range.length) - 1
                depth = 1; k += 1
                while k < chars.count, depth > 0 { if chars[k] == "{" { depth += 1 } else if chars[k] == "}" { depth -= 1 }; k += 1 }
                end = k
                out.append(Decl(name: ns.substring(with: nameRange), range: start..<end))
            }
        }
        return out
    }

    private static func utf16ToScalar(_ s: String, _ u16: Int) -> Int {
        s.utf16.index(s.utf16.startIndex, offsetBy: u16).samePosition(in: s.unicodeScalars).map { s.unicodeScalars.distance(from: s.unicodeScalars.startIndex, to: $0) } ?? 0
    }

    static func ownText(of d: Decl, among all: [Decl], in s: String) -> String {
        var scalars = Array(s.unicodeScalars)[d.range]
        let base = d.range.lowerBound
        for inner in all where inner.range != d.range && inner.range.lowerBound > d.range.lowerBound && inner.range.upperBound <= d.range.upperBound {
            for k in inner.range { scalars[k] = " " }
        }
        _ = base
        return String(String.UnicodeScalarView(scalars))
    }
}
