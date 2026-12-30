import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// The user, with a screenshot of the 3D preview of Owl_Pip.3mf
///
/// Two things are pinned. WHAT HE CAN SEE (hosted in a real window, real pixels: an accessibility query certified a
/// keyboard button this week that his phone never drew) and WHERE THE TAP GOES (the route resolves the right file).
@MainActor
final class FileToolsTests: XCTestCase {
    private let size = CGSize(width: 390, height: 700)

    private func app(mock: Bool) -> AppModel {
        let a = AppModel(settings: HubSettings(), arguments: mock ? ["--mockhub"] : [],
                 pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()), identityStore: MemoryRelayIdentityStore(),
                 watchRoutes: false)
        return a
    }

    /// A mock hub whose printers have been fetched, so the viewer is not waiting on a list that never loads.
    private func loadedApp() async -> AppModel { let a = app(mock: true); await a.store.refresh(); return a }

    private func render<V: View>(_ name: String, _ content: V, wait: TimeInterval = 2.5) async -> UIImage {
        let host = UIHostingController(rootView: content)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.backgroundColor = .white
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
        let image = UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        }
        window.isHidden = true
        return image
    }

    private func pixels(_ image: UIImage) -> (data: [UInt8], w: Int, h: Int) {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        return (data, w, h)
    }

    /// How many pixels in the bottom strip (left two thirds, where the buttons sit; the right is the Colour button)
    /// differ between two renders.
    private func differingPixels(_ a: UIImage, _ b: UIImage) -> Int {
        let pa = pixels(a), pb = pixels(b)
        XCTAssertEqual(pa.w, pb.w)
        var n = 0
        let scale = Int(a.scale)
        for y in (Int(size.height) - 80) * scale ..< Int(size.height) * scale {
            for x in 0 ..< (Int(size.width) * 2 / 3) * scale {
                let i = (y * pa.w + x) * 4
                if abs(Int(pa.data[i]) - Int(pb.data[i])) > 8 || abs(Int(pa.data[i + 1]) - Int(pb.data[i + 1])) > 8
                    || abs(Int(pa.data[i + 2]) - Int(pb.data[i + 2])) > 8 { n += 1 }
            }
        }
        return n
    }

    private static let owl = ModelSource.hubPath("/lib/Owl_Pip.3mf", name: "Owl_Pip.3mf")
    /// A file the viewer cannot draw at all, so the "could not show this" state is on screen immediately and for certain.
    private static let undrawable = ModelSource.localFile(URL(fileURLWithPath: "/tmp/part.step"))

    private func viewer(_ app: AppModel, tools: Bool, source: ModelSource = FileToolsTests.owl) -> some View {
        NavigationStack {
            ModelViewer(source: source, showsFileTools: tools)
        }
        .environmentObject(app).environmentObject(app.store).environmentObject(app.queue)
    }

    // MARK: what he can see

    /// MUTANT: delete the `.overlay(alignment: .bottomLeading) { FileToolsBar }` in ModelViewer, or set `showsFileTools` false.
    func testTheViewerDrawsTheSlicerAndCadButtonsOnScreen() async {
        let a = await loadedApp()
        let with = await render("filetools-viewer-with", viewer(a, tools: true))
        let without = await render("filetools-viewer-without", viewer(a, tools: false))
        XCTAssertGreaterThan(differingPixels(with, without), 1500,
                             "two labelled capsules cover thousands of pixels; this region looks the same with and without them")
    }

    /// The failure he would hit hardest: the preview could not be drawn, and the tools went with it.
    /// MUTANT: move the overlay inside `scene(_:)` so it only exists once a model has loaded.
    func testTheButtonsAreStillDrawnWhenThePreviewCouldNotBeShown() async {
        let a = await loadedApp()
        let with = await render("filetools-unavailable-with", viewer(a, tools: true, source: Self.undrawable))
        let without = await render("filetools-unavailable-without", viewer(a, tools: false, source: Self.undrawable))
        XCTAssertGreaterThan(differingPixels(with, without), 1500)
    }

    /// The sheet he photographed: the shared sheet must carry the tools too, not only a bare ModelViewer.
    /// MUTANT: give ModelViewerSheet's ModelViewer `showsFileTools: false`.
    func testTheSharedSheetDrawsThem() async {
        let a = await loadedApp()
        let sheet = ModelViewerSheet(source: .hubPath("/lib/Owl_Pip.3mf", name: "Owl_Pip.3mf"))
            .environmentObject(a).environmentObject(a.store).environmentObject(a.queue)
        let img = await render("filetools-sheet", sheet)
        let bare = await render("filetools-sheet-bare", viewer(a, tools: false))
        XCTAssertGreaterThan(differingPixels(img, bare), 1500)
    }

    // MARK: where the tap goes

    func testAModelOnTheMacSlicesThatSamePath() async throws {
        let a = app(mock: true)
        let f = try await FileToolsRoute.flow(for: .hubPath("/lib/Owl_Pip.3mf", name: "Owl_Pip.3mf"), preferredPrinter: "u1", app: a)
        XCTAssertEqual(f.modelPath, "/lib/Owl_Pip.3mf")
        XCTAssertEqual(f.modelName, "Owl_Pip.3mf")
    }

    func testAPreparedFileSlicesThePreparedModelNotTheGcode() throws {
        var r = AdaptResult(); r.adaptedPath = "/adapted/owl.3mf"; r.sourceName = "Owl_Pip.3mf"
        let job = AdaptJob(jobId: "j1", state: "done", printer: "u1", progress: nil, steps: nil, result: r)
        let got = try FileToolsRoute.adapted(job, name: "owl.gcode")
        XCTAssertEqual(got.path, "/adapted/owl.3mf")
        XCTAssertEqual(got.name, "Owl_Pip.3mf")
    }

    func testAPreparedFileWithNoModelSaysSoInWords() {
        let job = AdaptJob(jobId: "j1", state: "done", printer: "u1", progress: nil, steps: nil, result: nil)
        XCTAssertThrowsError(try FileToolsRoute.adapted(job, name: "owl.gcode")) { e in
            XCTAssertTrue((e as? FileToolsRoute.Failure)?.message.contains("owl.gcode") == true)
        }
    }

    func testAPhoneFileIsHandedToTheMacFirst() async throws {
        let a = app(mock: true)
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("phone-\(UUID().uuidString).stl")
        try Data("solid x\nendsolid x\n".utf8).write(to: url)
        let got = try await FileToolsRoute.slicePath(for: .localFile(url), hub: a.hub)
        XCTAssertFalse(got.path.isEmpty)
        XCTAssertNotEqual(got.path, url.path, "the slicer runs on the Mac, so it must be given the Mac's copy")
    }

    func testNoHubIsAnAnswerNotACrash() async {
        do { _ = try await FileToolsRoute.slicePath(for: .hubPath("/x.3mf", name: "x"), hub: nil); XCTFail("should refuse") }
        catch let f as FileToolsRoute.Failure { XCTAssertTrue(f.message.contains("hub")) }
        catch { XCTFail("\(error)") }
    }
}
