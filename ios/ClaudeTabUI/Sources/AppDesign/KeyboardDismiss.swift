#if os(iOS)
// iOS only: `swift test` on macOS builds AppDesign too.
import SwiftUI
import UIKit

/// A TAP ANYWHERE OFF A TEXT FIELD PUTS THE KEYBOARD AWAY, on every screen (on Make's search with the keyboard up over the model
/// cards).
///
/// THE CAUSE. Nothing did it. SwiftUI never hides the keyboard on a tap elsewhere; each screen had to, and only the chat's
/// conversation did (and not over a message, whose text view takes the touch for itself). Make, Settings, the sheets: the
/// keyboard stayed up until Return.
///
/// THE FIX, ONCE FOR THE WHOLE APP. `.dismissesKeyboardOnTapOutside()` at the root puts one tap recogniser on the window. It
/// never takes the touch (`cancelsTouchesInView = false`, recognises alongside everything), so a tap on a card still opens
/// it and a button still runs, and the keyboard goes as well. A tap on a text field (moving to another field) or inside
/// a `.keepsKeyboardOnTap()` area (the chat composer, so its Send and paperclip keep the keyboard) leaves it up. Drags are
/// not taps, so scrolling is untouched. It is switched on only while a keyboard is up, so with no keyboard the app's
/// touches are exactly as they were without it. A tap inside a system alert is left alone (the alert owns its keyboard).
///
/// THREAT MODEL: ordinary use. A screen that wants the keyboard to survive a tap somewhere marks that area.
public enum KeyboardDismiss {
    /// Whether a tap that landed on `view`, at `point` in `window`, puts the keyboard away. Pure, for tests.
    @MainActor public static func dismisses(touched view: UIView?, at point: CGPoint, in window: UIWindow) -> Bool {
        if isTextInput(view) || isInAlert(view) { return false }
        return !KeyboardKeepers.covers(point)
    }

    /// A text field, an editable text view, or anything inside one (its caret, its clear button).
    @MainActor static func isTextInput(_ view: UIView?) -> Bool {
        var v = view
        while let cur = v {
            if cur is UITextField || cur is UISearchBar { return true }
            if let tv = cur as? UITextView, tv.isEditable { return true }
            v = cur.superview
        }
        return false
    }

    /// Inside a system alert (Rename tab's field and its buttons). The alert owns its keyboard: putting it away under the
    /// finger re-centres the alert, so the lift lands off the button and "Rename" did nothing (SweepChatUITests).
    @MainActor static func isInAlert(_ view: UIView?) -> Bool {
        var v = view
        while let cur = v {
            if cur.next is UIAlertController { return true }
            v = cur.superview
        }
        return false
    }

    /// Puts the keyboard away AFTER the tap that asked for it has been delivered, never during it. Ending editing inside the
    /// tap (the recogniser fires before the row under the finger gets its touch-up) re-lays the screen under the finger: a
    /// search list's row lost the tap, so a tap on a search result only hid the keyboard and a second tap was needed to open
    /// it (UX sweep, SweepSliceUITests: "Infill density" in the settings search did not open).
    @MainActor public static func putAway(in window: UIWindow) {
        DispatchQueue.main.async { [weak window] in window?.endEditing(true) }
    }

    /// The recogniser `.dismissesKeyboardOnTapOutside()` puts on a window, found by name so it is put there once.
    public static let recogniserName = "AppDesign.KeyboardDismissTap"

    @MainActor public static func install(on window: UIWindow) {
        guard !(window.gestureRecognizers ?? []).contains(where: { $0.name == recogniserName }) else { return }
        window.addGestureRecognizer(KeyboardDismissTap())
    }

    /// The window's recogniser is switched ON only while a keyboard is showing, and OFF the rest of the time, so with no
    /// keyboard up the app's touches are exactly as they were before it existed (UX sweep: with it always on, the chat's
    /// paperclip read as "not hittable" to XCUITest after a photo picker had been up).
    @MainActor static func keyboard(showing: Bool, in window: UIWindow?) {
        for g in window?.gestureRecognizers ?? [] where g.name == recogniserName { g.isEnabled = showing }
    }
}

/// The window's tap recogniser. It only watches: it never cancels, delays or blocks another touch.
final class KeyboardDismissTap: UITapGestureRecognizer, UIGestureRecognizerDelegate {
    init() {
        super.init(target: nil, action: nil)
        isEnabled = false        // on only while a keyboard is up (`KeyboardDismiss.keyboard(showing:in:)`)
        addTarget(self, action: #selector(tapped))
        name = KeyboardDismiss.recogniserName
        cancelsTouchesInView = false
        delaysTouchesBegan = false
        delaysTouchesEnded = false
        requiresExclusiveTouchType = false
        delegate = self
    }

    @objc private func tapped() {
        guard state == .ended, let window = view as? UIWindow else { return }
        KeyboardDismiss.putAway(in: window)
    }

    func gestureRecognizer(_ g: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool {
        guard let window = view as? UIWindow else { return false }
        return KeyboardDismiss.dismisses(touched: touch.view, at: touch.location(in: window), in: window)
    }

    func gestureRecognizer(_ g: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool { true }
    func gestureRecognizer(_ g: UIGestureRecognizer, shouldBeRequiredToFailBy other: UIGestureRecognizer) -> Bool { false }
    func gestureRecognizer(_ g: UIGestureRecognizer, shouldRequireFailureOf other: UIGestureRecognizer) -> Bool { false }
}

/// The areas where a tap keeps the keyboard up, in window coordinates, as SwiftUI reports them. Frames only: NO view of
/// its own. (A first cut marked them with a UIView behind the area, and XCUITest then read the chat's skip-to-bottom
/// button as "not hittable" in the UX sweep.) An area leaves the list when its view goes (another tab).
@MainActor enum KeyboardKeepers {
    static var areas: [UUID: CGRect] = [:]
    static func covers(_ point: CGPoint) -> Bool { areas.values.contains { $0.contains(point) } }
}

private struct KeyboardKeeper: ViewModifier {
    @State private var id = UUID()
    @State private var frame: CGRect?
    func body(content: Content) -> some View {
        content
            .onGeometryChange(for: CGRect.self) { $0.frame(in: .global) } action: { f in
                frame = f
                KeyboardKeepers.areas[id] = f
            }
            .onAppear { if let frame { KeyboardKeepers.areas[id] = frame } }
            .onDisappear { KeyboardKeepers.areas[id] = nil }
    }
}

/// Finds the window it is in and installs the recogniser there.
private final class KeyboardDismissInstallerView: UIView {
    override init(frame: CGRect) {
        super.init(frame: frame)
        isUserInteractionEnabled = false
        isAccessibilityElement = false
        accessibilityElementsHidden = true
    }
    required init?(coder: NSCoder) { fatalError("not used") }
    private var observing = false

    override func didMoveToWindow() {
        super.didMoveToWindow()
        guard let window else { return }
        KeyboardDismiss.install(on: window)
        guard !observing else { return }
        observing = true      // selector observers are dropped by the system when this view goes
        let nc = NotificationCenter.default
        nc.addObserver(self, selector: #selector(keyboardShows), name: UIResponder.keyboardWillShowNotification, object: nil)
        nc.addObserver(self, selector: #selector(keyboardHidden), name: UIResponder.keyboardDidHideNotification, object: nil)
    }

    @objc private func keyboardShows() { KeyboardDismiss.keyboard(showing: true, in: window) }
    @objc private func keyboardHidden() { KeyboardDismiss.keyboard(showing: false, in: window) }
}

private struct KeyboardDismissInstaller: UIViewRepresentable {
    func makeUIView(context: Context) -> UIView { KeyboardDismissInstallerView() }
    func updateUIView(_ v: UIView, context: Context) {}
}

public extension View {
    /// Once, at an app's root: a tap anywhere that is not a text field puts the keyboard away (`KeyboardDismiss`).
    func dismissesKeyboardOnTapOutside() -> some View {
        background(KeyboardDismissInstaller().allowsHitTesting(false).accessibilityHidden(true))
    }

    /// A tap inside this area keeps the keyboard up (the chat composer: Send, the paperclip, the box's padding).
    func keepsKeyboardOnTap() -> some View {
        modifier(KeyboardKeeper())
    }
}
#endif
