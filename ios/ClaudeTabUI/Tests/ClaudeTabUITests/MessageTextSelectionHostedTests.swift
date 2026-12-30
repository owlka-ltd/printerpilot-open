#if os(iOS)
// iOS only: `xcodebuild test -scheme ClaudeTabUI-Package -destination 'platform=iOS Simulator,...' -only-testing:ClaudeTabUITests`.
import SwiftUI
import UIKit
import XCTest
@testable import ClaudeTabUI

/// Any part of a message can be highlighted and copied. SwiftUI's
/// `.textSelection(.enabled)` on iOS copies the whole Text and has no drag handles. The real `MarkdownText`, hosted in a window:
/// it must contain a selectable, non-editable UITextView whose text holds the WHOLE message (so a range can cross paragraphs),
/// that accepts a partial selection, and that sizes to its content. With the old SwiftUI-only body there is no UITextView.
@MainActor
final class MessageTextSelectionHostedTests: XCTestCase {
    private var window: UIWindow?
    override func tearDown() async throws { window?.isHidden = true; window = nil }

    private static let message = "# Plan\nFirst paragraph with **bold** and a [link](https://example.com).\n\n- one\n- two\n\n```\nlet x = 1\n```\nLast line."

    private func host() -> UITextView? {
        let hc = UIHostingController(rootView: MarkdownText(text: Self.message).frame(width: 330))
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let w = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        w.frame = CGRect(x: 0, y: 0, width: 390, height: 800)
        w.rootViewController = hc
        w.makeKeyAndVisible()
        window = w
        RunLoop.main.run(until: Date().addingTimeInterval(0.6))
        hc.view.layoutIfNeeded()
        return Self.textViews(in: hc.view).first
    }

    private static func textViews(in v: UIView) -> [UITextView] {
        (v as? UITextView).map { [$0] } ?? v.subviews.flatMap { textViews(in: $0) }
    }

    func testMessageIsOneSelectableTextViewHoldingTheWholeMessage() throws {
        let tv = try XCTUnwrap(host(), "MarkdownText must draw a UITextView (range selection), not SwiftUI Text")
        XCTAssertTrue(tv.isSelectable)
        XCTAssertFalse(tv.isEditable)
        XCTAssertFalse(tv.isScrollEnabled)
        for part in ["Plan", "First paragraph with bold and a link.", "one", "two", "let x = 1", "Last line."] {
            XCTAssertTrue(tv.text.contains(part), "the one text view must hold '\(part)' so a range can cross blocks: \(tv.text ?? "")")
        }
        XCTAssertFalse(tv.text.contains("**"), "markdown marks are drawn as bold, not shown")
        XCTAssertGreaterThan(tv.bounds.height, 100, "it sizes to its content")
        XCTAssertLessThanOrEqual(tv.bounds.width, 331)
    }

    func testARangeAcrossParagraphsCanBeSelected() throws {
        let tv = try XCTUnwrap(host())
        let ns = tv.text as NSString
        let start = ns.range(of: "paragraph").location
        let end = ns.range(of: "two").upperBound
        tv.becomeFirstResponder()
        tv.selectedRange = NSRange(location: start, length: end - start)
        let picked = ns.substring(with: tv.selectedRange)
        XCTAssertTrue(picked.hasPrefix("paragraph with"))
        XCTAssertTrue(picked.hasSuffix("two"))
        XCTAssertTrue(picked.contains("one"), "the selection runs over a paragraph break into the list")
    }

    func testLinksStayTappableAndBoldIsBold() throws {
        let tv = try XCTUnwrap(host())
        let ns = tv.text as NSString
        let linkAt = ns.range(of: "link").location
        XCTAssertEqual((tv.attributedText.attribute(.link, at: linkAt, effectiveRange: nil) as? URL)?.absoluteString, "https://example.com")
        let boldAt = ns.range(of: "bold").location
        let f = try XCTUnwrap(tv.attributedText.attribute(.font, at: boldAt, effectiveRange: nil) as? UIFont)
        let plain = try XCTUnwrap(tv.attributedText.attribute(.font, at: ns.range(of: "First").location, effectiveRange: nil) as? UIFont)
        XCTAssertNotEqual(f.fontName, plain.fontName)
    }
}
#endif
