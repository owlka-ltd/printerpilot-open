import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot
import ClaudeTabUI

/// EVERY PICTURE OPENS WHEN TAPPED, AND THE PHONE CAN BE TURNED SIDEWAYS
///
/// Three kinds of test: PURE rules (what turning the phone does, what a swipe does, which pictures are the model's); a HOSTED tap
/// that really opens the viewer in a real window; and a GUARD over the real source tree so a new picture cannot be added without
/// the tap. Each docstring names the MUTANT that must turn it red.
@MainActor
final class PictureOpensTests: XCTestCase {

    // MARK: 1. pure rules

    /// Turning the phone on its side opens the picture; upright, flat, face down or covered does not.
    /// MUTANT: drop `device.isLandscape` from `RotateToExpand.shouldExpand` (flat phones would expand), or drop `enabled`.
    func testTurningThePhoneSidewaysExpandsOnlyAnEnabledPictureOnAShowingScreen() {
        func go(_ d: UIDeviceOrientation, enabled: Bool = true, showing: Bool = true, open: Bool = false,
                viewerUp: Bool = false) -> Bool {
            RotateToExpand.shouldExpand(device: d, enabled: enabled, screenIsShowing: showing, somethingOpen: open,
                                        landscapeScreenShowing: viewerUp)
        }
        XCTAssertTrue(go(.landscapeLeft)); XCTAssertTrue(go(.landscapeRight))
        XCTAssertFalse(go(.portrait)); XCTAssertFalse(go(.faceUp)); XCTAssertFalse(go(.faceDown)); XCTAssertFalse(go(.unknown))
        XCTAssertFalse(go(.landscapeLeft, enabled: false), "a list tile does not expand")
        XCTAssertFalse(go(.landscapeLeft, showing: false), "a screen that is not on show does not expand")
        XCTAssertFalse(go(.landscapeLeft, open: true), "never opens a second viewer over an open one")
        // The user's build-58 bug: the job's header render opened its own viewer over the finished plate he was turning.
        XCTAssertFalse(go(.landscapeLeft, viewerUp: true),
                       "a picture under an open full-screen viewer, camera or 3D view leaves the turn to that screen")
    }

    /// THE USER'S BUILD-58 SNAP-BACK, the second half. When one sideways screen is swapped for another (SwiftUI dismissing one cover
    /// and presenting the next), the old one's `release()` used to take the count to zero and ask for portrait in the gap,
    /// mid-rotation. Now the last release waits `releaseGrace`, so a hand-over never leaves the app portrait-only.
    /// MUTANT: make `release()` call `settleRelease()` at once (the build-58 code) -> red at "straight after the swap".
    func testHandingOverFromOneSidewaysScreenToAnotherNeverDropsLandscape() async throws {
        OrientationPolicy.resetForTesting()
        defer { OrientationPolicy.resetForTesting() }
        OrientationPolicy.allow()                    // the finished plate, open
        OrientationPolicy.release()                  // SwiftUI takes it down...
        XCTAssertEqual(OrientationPolicy.mask, .allButUpsideDown, "straight after the swap the app may still turn")
        OrientationPolicy.allow()                    // ...and puts the next one up
        try await Task.sleep(nanoseconds: UInt64((OrientationPolicy.releaseGrace + 0.2) * 1_000_000_000))
        XCTAssertEqual(OrientationPolicy.landscapeRequests, 1)
        XCTAssertEqual(OrientationPolicy.mask, .allButUpsideDown, "after the hand-over the app may still turn")
        OrientationPolicy.release()                  // closed for good
        try await Task.sleep(nanoseconds: UInt64((OrientationPolicy.releaseGrace + 0.2) * 1_000_000_000))
        XCTAssertEqual(OrientationPolicy.mask, .portrait, "once nothing sideways is left, the app is upright again")
    }

    /// A viewer opened BY rotation closes when the phone is upright again; one the customer opened by tapping stays.
    /// MUTANT: drop `openedByRotation` from `shouldClose` (a tapped viewer would slam shut on a wobble).
    func testAViewerOpenedByRotationClosesWhenTheyTurnBackAndATappedOneStays() {
        XCTAssertTrue(RotateToExpand.shouldClose(device: .portrait, openedByRotation: true))
        XCTAssertFalse(RotateToExpand.shouldClose(device: .portrait, openedByRotation: false))
        XCTAssertFalse(RotateToExpand.shouldClose(device: .landscapeLeft, openedByRotation: true))
        XCTAssertFalse(RotateToExpand.shouldClose(device: .faceUp, openedByRotation: true), "lying flat is not 'turned back'")
    }

    /// The app is portrait unless a screen that can be drawn sideways is on show.
    /// MUTANT: make `mask(landscapeRequests:)` return `.allButUpsideDown` always (every list would turn sideways).
    func testTheAppIsPortraitUnlessAScreenThatCanBeTurnedIsShowing() {
        XCTAssertEqual(OrientationPolicy.mask(landscapeRequests: 0), .portrait)
        XCTAssertEqual(OrientationPolicy.mask(landscapeRequests: 1), .allButUpsideDown)
        XCTAssertEqual(OrientationPolicy.mask(landscapeRequests: 2), .allButUpsideDown)
    }

    /// Two pictures that both want to expand on one turn of the phone: only the first claim in the window wins, and a screen on
    /// top (priority) is never refused.
    /// MUTANT: make `allows` return true always (two covers at once), or ignore `priority`.
    func testOnlyOnePictureExpandsPerTurnAndATopScreenAlwaysWins() {
        let t = Date(timeIntervalSince1970: 1_000)
        XCTAssertTrue(RotateExpandGate.allows(now: t, lastClaim: .distantPast, priority: false))
        XCTAssertFalse(RotateExpandGate.allows(now: t.addingTimeInterval(0.1), lastClaim: t, priority: false), "second claim in the same turn")
        XCTAssertTrue(RotateExpandGate.allows(now: t.addingTimeInterval(0.1), lastClaim: t, priority: true), "the screen on top wins")
        XCTAssertTrue(RotateExpandGate.allows(now: t.addingTimeInterval(RotateExpandGate.window + 0.1), lastClaim: t, priority: false), "the next turn works")
    }

    /// Swipe down closes only from the fitted picture; double-tap zooms in then back; paging only at 1x (the shared engine).
    /// MUTANT: drop the zoom test in `dismisses` (a zoomed picture could not be panned down), or swap the two double-tap branches.
    func testSwipeDownClosesOnlyAFittedPictureAndDoubleTapTogglesZoom() {
        XCTAssertTrue(ZoomablePhotoMath.dismisses(translationY: 200, zoom: 1))
        XCTAssertFalse(ZoomablePhotoMath.dismisses(translationY: 200, zoom: 2.5), "zoomed: a swipe pans")
        XCTAssertFalse(ZoomablePhotoMath.dismisses(translationY: 40, zoom: 1), "a small drag is not a close")
        XCTAssertEqual(ZoomablePhotoMath.doubleTapTarget(from: 1), 2.5, accuracy: 0.001)
        XCTAssertEqual(ZoomablePhotoMath.doubleTapTarget(from: 2.5), 1, accuracy: 0.001)
        XCTAssertFalse(ZoomablePhotoMath.pagingEnabled(zoom: 2), "a zoomed photo pans instead of paging")
    }

    /// A camera frame is never the model's picture; an old hub that does not say is treated as the model's.
    /// MUTANT: make `isModelPicture` return true for `.camera`.
    func testACameraFrameIsNeverTheModelsPicture() {
        XCTAssertFalse(ModelPictureRule.isModelPicture(.camera))
        for s in [HubPicture.Source.embedded, .project, .drawn, .printer] { XCTAssertTrue(ModelPictureRule.isModelPicture(s)) }
        XCTAssertTrue(ModelPictureRule.isModelPicture(nil))
        XCTAssertEqual(ModelPictureRule.largeAddress("/v1/prints/x/picture?size=small"), "/v1/prints/x/picture?size=large")
        XCTAssertNil(ModelPictureRule.largeAddress("/v1/files/thumbnail?path=a"), "no size to change")
    }

    // MARK: 2. a real tap

    private func appModel() -> AppModel {
        AppModel(settings: HubSettings(defaults: UserDefaults(suiteName: "pp-opens-\(UUID().uuidString)")!, secrets: MemorySecretStore()),
                 arguments: [], pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                 identityStore: MemoryRelayIdentityStore(), makeRelayLink: { _ in FakeRelay() },
                 lanProbe: { _ in true }, watchRoutes: false)
    }

    private func solid() -> Data {
        let r = UIGraphicsImageRenderer(size: CGSize(width: 40, height: 40))
        return r.pngData { c in UIColor.magenta.setFill(); c.fill(CGRect(x: 0, y: 0, width: 40, height: 40)) }
    }

    /// A TILE THAT SHOWS A PICTURE HAS A TAP TARGET THAT OPENS IT; one with no picture leaves the tap to its row. (The tap target
    /// reports itself through `uiProbe`; the viewer actually opening is checked in the simulator.)
    /// MUTANT: remove `.modifier(OpensTile(...))` from `FilePicture.body`, or make `TapIfPicture` ignore `enabled`.
    func testAShowingPictureHasATapTargetAndATileWithNoPictureDoesNot() async {
        let png = solid()
        let app = appModel()
        let with = await HostedUI.identifiers(in: FilePicture(request: .remote("/x/\(UUID().uuidString)/picture", kind: "3mf", whyNone: ""),
                                                              width: 120, fetch: { _ in HubPicture(data: png, source: .embedded) })
                                                  .environmentObject(app),
                                              size: CGSize(width: 300, height: 300), wait: 1.5)
        XCTAssertTrue(HostedUI.ids(with).contains("picture-opens"), "a picture that is showing can be tapped open: \(HostedUI.ids(with))")
        let none = await HostedUI.identifiers(in: FilePicture(request: .remote("/x/\(UUID().uuidString)/picture", kind: "3mf", whyNone: ""),
                                                              width: 120, fetch: { _ in throw PictureMissing(reason: "No picture.") })
                                                  .environmentObject(app),
                                              size: CGSize(width: 300, height: 300), wait: 1.5)
        XCTAssertFalse(HostedUI.ids(none).contains("picture-opens"), "no picture: the tap stays with the row")
        let off = await HostedUI.identifiers(in: FilePicture(request: .remote("/x/\(UUID().uuidString)/picture", kind: "3mf", whyNone: ""),
                                                             width: 120, fetch: { _ in HubPicture(data: png, source: .embedded) }, opens: false)
                                                 .environmentObject(app),
                                             size: CGSize(width: 300, height: 300), wait: 1.5)
        XCTAssertFalse(HostedUI.ids(off).contains("picture-opens"), "`opens: false` is the named exemption")
    }

    // MARK: 3. the guard over the real tree

    private func root(file: StaticString = #filePath) -> URL {
        URL(fileURLWithPath: "\(file)").deletingLastPathComponent().deletingLastPathComponent()
    }

    private func sources() throws -> [(name: String, text: String)] {
        var out: [(String, String)] = []
        let e = FileManager.default.enumerator(at: root().appendingPathComponent("PrinterPilot/Features"), includingPropertiesForKeys: nil)
        while let f = e?.nextObject() as? URL {
            guard f.pathExtension == "swift" else { continue }
            out.append((f.lastPathComponent, try String(contentsOf: f, encoding: .utf8)))
        }
        return out
    }

    /// THE PICTURES THAT DO NOT OPEN ON TAP, by name, each with the reason. A new `opens: false` is a decision, not an accident.
    /// MUTANT: add `opens: false` to any other picture call site, or remove the exemption's reason by deleting its line here.
    func testOnlyTheNamedPicturesOptOutOfOpeningOnTap() throws {
        var optOuts: [String] = []
        for (name, text) in try sources() where name != "FilePicture.swift" && name != "HubImage.swift" {
            for line in text.split(separator: "\n") where line.contains("opens: false") && !line.trimmingCharacters(in: .whitespaces).hasPrefix("//") {
                optOuts.append(name)
            }
        }
        // Each
        // sits inside a button that opens something better: the printer card's camera tile (the camera screen), the printer card's render
        // (the "This print" screen), the printer detail's camera card (the camera screen), and the file-in-folder picture, which the user
        // asked to open the file in Make; and a MakerWorld collection card's cover, whose card opens the collection's models. And every
        // picture inside a MakerWorld / Printables control: a model card's photo and its designer's avatar (the card opens the model page;
        // the photo's tap had swallowed it), the model page's designer link avatar (opens the designer), and the print-profile and file
        // rows' pictures (the tap chooses the row). And the "This print" sheet's big picture, when it has a 3D to open: it sits inside a
        // Button that opens that print's 3D (the model, or its layers), so a picture that opened itself would swallow the tap and show a
        // flat picture instead. When the print has no 3D (`.flatPicture`) the same spot uses the plain FilePicture, which does open on tap.
        // And the picture in a Mac file browser row: the row's Button asks "Where should it live?" for a file outside the PrinterPilot
        // folder, and the picture's own tap had opened 3D straight past that question. And the "Ready to print" rows of the queue's Add a
        // file sheet: the row opens "Add to the queue". And the printer detail's camera card when it shows the last print's final picture:
        // the card opens that print's playback in the camera screen. And (redesign) the same two doors on the new screens: the home printing
        // card's model render (opens "This print"), the printer page's Now render (opens "This print"), the failure alert's recorded
        // thumbnails, which sit beside the frame that opens the camera, and the Live layers row's picture, whose row's Open opens the
        // layers. And (the redesign) the two picture tiles on Make's search results (one of his models, one site result): the whole tile is
        // the button that opens the model page or the site's page, as the site cards above. And the printer's Files-list
        // row picture, inside the row's Button that opens the file; and a plate chip's picture on the model page, inside
        // the Button that chooses that plate. The second PilotFolderView entry was added with the Pilot folder rows (the row is the Button).
        // (The camera box draws its own kept picture now, so one PrinterRows entry went from here to the list below.)
        XCTAssertEqual(optOuts.sorted(), ["AddToQueueSheet.swift", "FailureAlertView.swift", "FilesView.swift", "MacFileBrowser.swift", "MakeHome.swift", "MakeHome.swift", "ModelPageView.swift", "PilotFolderView.swift", "PilotFolderView.swift", "PrintRenderSheet.swift", "PrinterDetailView.swift", "PrinterDetailView.swift", "PrinterPage.swift", "PrinterPanels.swift", "PrinterRows.swift", "PrinterRows.swift", "PrintersHome.swift",
                                          "SiteHomeView.swift", "SiteHomeView.swift", "SiteHomeView.swift",
                                          "SiteModelView.swift", "SiteModelView.swift", "SiteModelView.swift"])
    }

    /// Every place that draws a picture from bytes goes through a view that opens it. Anything NEW that decodes an image into an
    /// `Image(uiImage:)` must be added here on purpose.
    /// MUTANT: add a bare `Image(uiImage: ...)` in any Features file not listed.
    func testNoBareImageViewsOutsideTheOnesThatOpenOrAreNotPictures() throws {
        let allowed: Set<String> = [
            "FilePicture.swift", "HubImage.swift", "SiteImages.swift", "ArrivalSheet.swift", "PrinterThumb.swift", // open on tap (PrinterThumb: photos only)
            "PictureViewer.swift",      // the viewer's own image
            "RootView.swift", "ScreenHeader.swift",      // tab and toolbar icons
            "ShapePickerView.swift",    // a CAD shape icon in a picker, selected by tapping it
            "ChatPictures.swift",       // a picture devd posted in the conversation: opens in PictureViewer on tap
            "CadDesignOptionsView.swift", // each AI design option's picture: `.opensFullScreen`, so it opens on tap
            "PrintTimelapseCards.swift", // the timelapse's first-frame poster inside the Button that plays the video in place
            "LogoFromPicture.swift",    // the picture chosen for a logo: `.opensFullScreen`, so it opens on tap
            "ModelPageSteps.swift",     // the printer's photo on the model page, decoded off the main thread: `.opensFullScreen`
            // Drawings of DATA, not photos, each inside its own tap: the bed preview opens the 3D bed; the flat map's
            // tap reads out the height at that point. Opening them as pictures would take that tap away.
            "BedMeshView.swift", "BedMeshMapView.swift",
        ]
        // One line, not a file: the camera box's kept picture, inside the box whose tap opens the camera viewer.
        // A second picture in PrinterRows.swift, or this one drawn another way, is looked at again.
        // MUTANT: add another `Image(uiImage: ...)` to PrinterRows.swift.
        let cameraPicture = "Image(uiImage: image).resizable().aspectRatio(contentMode: .fill)"
        var bare: [String] = []
        for (name, text) in try sources() where text.contains("Image(uiImage:") && !allowed.contains(name) {
            let lines = text.split(separator: "\n").map { $0.trimmingCharacters(in: .whitespaces) }.filter { $0.contains("Image(uiImage:") }
            if name == "PrinterRows.swift", lines == [cameraPicture] { continue }
            bare.append(name)
        }
        XCTAssertEqual(bare.sorted(), [], "these draw a picture that does not open when tapped: \(bare)")
    }
}
