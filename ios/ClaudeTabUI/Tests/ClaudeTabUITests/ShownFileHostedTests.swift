#if os(iOS)
// iOS only: `xcodebuild test -scheme ClaudeTabUI-Package -destination 'platform=iOS Simulator,...' -only-testing:ClaudeTabUITests`.
import ClaudeTabCore
import QuickLook
import UIKit
import XCTest
@testable import ClaudeTabUI

/// A picture or file the agent showed opens full screen in QuickLook WITH ITS OWN SHARE BUTTON (Save to Files, Save Image,
/// Print, Mail, Messages, AirDrop) and a Close, and is kept on the phone under its own name so the share sheet carries it.
/// QuickLook draws its Share button only inside a navigation controller.
@MainActor
final class ShownFileHostedTests: XCTestCase {
    private var window: UIWindow?
    override func tearDown() async throws { window?.isHidden = true; window = nil }

    /// MUTATION: return the bare QLPreviewController (no navigation controller) or drop the Close -> red.
    func testQuickLookShowsItsOwnShareButtonAndAClose() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("ShownFileHostedTests-sign.pdf")
        try Data("%PDF-1.4\n%%EOF\n".utf8).write(to: url)
        var closed = false
        let coordinator = ChatQuickLook.Coordinator(url: url)
        let nav = ChatQuickLook.make(url: url, coordinator: coordinator, onClose: { closed = true })
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let w = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        w.frame = CGRect(x: 0, y: 0, width: 390, height: 800)
        w.rootViewController = nav
        w.makeKeyAndVisible()
        window = w
        RunLoop.main.run(until: Date().addingTimeInterval(1.5))
        let ql = try XCTUnwrap(nav.viewControllers.first as? QLPreviewController)
        XCTAssertEqual(coordinator.numberOfPreviewItems(in: ql), 1)
        let close = try XCTUnwrap(ql.navigationItem.leftBarButtonItem, "no Close")
        XCTAssertEqual(close.accessibilityIdentifier, "chatQuickLookClose")
        let right = (ql.navigationItem.rightBarButtonItems ?? []) + (nav.toolbar.items ?? []) + (ql.toolbarItems ?? [])
        XCTAssertFalse(right.isEmpty, "QuickLook's own Share button is not there")
        close.primaryAction.map { _ = $0 }
        if let action = close.primaryAction { action.performWithSender(nil, target: nil) }
        XCTAssertTrue(closed, "Close did not close")
    }

    /// The phone's copy keeps the file's own name and extension (QuickLook and the share sheet go by it); a name cannot
    /// climb out of its folder. MUTATION: name the file by its id -> red.
    func testTheLocalCopyKeepsItsName() {
        let f = ChatAttachedFile(attachmentId: "a1-_x", name: "Wyverns and Eggs sign.pdf", kind: "file")
        XCTAssertEqual(ClaudeTabStore.shownFileURL(f).lastPathComponent, "Wyverns and Eggs sign.pdf")
        let sneaky = ChatAttachedFile(attachmentId: "a2", name: "../../x.pdf", kind: "file")
        let u = ClaudeTabStore.shownFileURL(sneaky)
        XCTAssertEqual(u.deletingLastPathComponent().lastPathComponent, "chat-shown-a2")
        XCTAssertFalse(u.lastPathComponent.hasPrefix("."))
    }

    func testTheChipSaysWhatTheFileIsInPlainWords() {
        XCTAssertEqual(ShownFileTile.typeLabel("plate.3mf"), "3D model")
        XCTAssertEqual(ShownFileTile.typeLabel("sign.PDF"), "PDF")
        XCTAssertTrue(ShownFileTile.detail(.failed, base: "PDF", size: 1).contains("try again"))
    }
}
#endif
