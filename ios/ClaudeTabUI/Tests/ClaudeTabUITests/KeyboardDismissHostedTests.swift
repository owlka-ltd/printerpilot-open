#if os(iOS)
// iOS only (a hosted SwiftUI view on a simulator). Empty under `swift test` on a Mac.
import AppDesign
import SwiftUI
import UIKit
import XCTest

/// The rule `.dismissesKeyboardOnTapOutside()` applies, checked on
/// real views in a window: a tap on a text field or in a `.keepsKeyboardOnTap()` area keeps the keyboard, a tap anywhere else
/// puts it away. (The tap itself, on the real app, is `KeyboardAndChatLayoutUITests`.)
@MainActor
final class KeyboardDismissHostedTests: XCTestCase {
    private var window: UIWindow?
    override func tearDown() async throws { window?.isHidden = true; window = nil }

    private static func all(_ v: UIView) -> [UIView] { [v] + v.subviews.flatMap(all) }

    func testTheWindowGetsOneWatchingTapAndOnlyTapsOffTheFieldsPutTheKeyboardAway() {
        struct Screen: View {
            @State var text = "hello"
            var body: some View {
                VStack(spacing: 40) {
                    TextField("Search", text: $text).frame(height: 44)
                    Color.blue.frame(height: 80).keepsKeyboardOnTap()
                    Color.green.frame(height: 80)
                    Spacer()
                }
                .dismissesKeyboardOnTapOutside()
            }
        }
        let host = UIHostingController(rootView: Screen())
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let w = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        w.frame = CGRect(x: 0, y: 0, width: 400, height: 800)
        w.rootViewController = host
        w.makeKeyAndVisible()
        window = w
        RunLoop.current.run(until: Date().addingTimeInterval(1))

        let taps = (w.gestureRecognizers ?? []).filter { $0.name == KeyboardDismiss.recogniserName }
        XCTAssertEqual(taps.count, 1, "the window has no keyboard-dismissing tap")
        XCTAssertEqual(taps.first?.cancelsTouchesInView, false, "it would swallow the tap: a card would no longer open")

        guard let field = Self.all(host.view).first(where: { $0 is UITextField }) else { return XCTFail("no text field") }
        let fieldCentre = field.convert(CGPoint(x: field.bounds.midX, y: field.bounds.midY), to: w)
        XCTAssertFalse(KeyboardDismiss.dismisses(touched: field, at: fieldCentre, in: w), "a tap on a field must keep it")

        // the blue band (kept) sits 40 pt under the field, the green (not kept) 40 pt under that
        let kept = CGPoint(x: 200, y: field.convert(field.bounds, to: w).maxY + 40 + 40)
        let plain = CGPoint(x: 200, y: kept.y + 40 + 80)
        XCTAssertFalse(KeyboardDismiss.dismisses(touched: host.view, at: kept, in: w), "a tap in a kept area put the keyboard away")
        XCTAssertTrue(KeyboardDismiss.dismisses(touched: host.view, at: plain, in: w), "a tap on plain space kept the keyboard")
    }

    /// The keyboard goes AFTER the tap has been delivered, never inside it: ending editing while the tap is still being
    /// handled re-laid the screen under the finger, and a tap on a search result only hid the keyboard (the settings search,
    /// SweepSliceUITests). REVERT `putAway` to a plain `window.endEditing(true)` and the first assertion fails.
    func testTheKeyboardIsPutAwayAfterTheTapNotDuringIt() {
        let field = UITextField(frame: CGRect(x: 20, y: 100, width: 300, height: 44))
        let host = UIViewController()
        host.view.addSubview(field)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let w = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        w.frame = CGRect(x: 0, y: 0, width: 400, height: 800)
        w.rootViewController = host
        w.makeKeyAndVisible()
        window = w
        XCTAssertTrue(field.becomeFirstResponder(), "the field took the keyboard")
        KeyboardDismiss.putAway(in: w)
        XCTAssertTrue(field.isFirstResponder, "the keyboard went inside the tap: the row under the finger loses it")
        RunLoop.current.run(until: Date().addingTimeInterval(0.2))
        XCTAssertFalse(field.isFirstResponder, "and it does go once the tap has been delivered")
    }
}
#endif
