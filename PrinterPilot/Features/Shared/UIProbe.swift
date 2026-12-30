import SwiftUI

/// A way for a hosted-view TEST to learn what a screen really laid out, without trusting the accessibility tree.
///
/// WHY THIS EXISTS. SwiftUI builds its accessibility tree lazily and only for a client that is listening, so a unit test that
/// hosts a view and asks for its accessibility identifiers gets an EMPTY answer, and an "absent" assertion then passes for any
/// view at all. (Measured: every hosted query came back `[]`.) Pixels work but cannot say WHICH control was drawn.
///
/// A control that wants to be findable calls `.uiProbe("someIdentifier")`. In the app the environment value is nil and this
/// modifier does nothing at all. A test sets `\.uiProbe` to a closure, hosts the view in a real window, and is told the
/// identifier and the frame, in window coordinates, of each probed control that was laid out and appeared. A control that is
/// not in the view tree, or sits in a lazy container that never built it, reports nothing.
struct UIProbeKey: EnvironmentKey { static let defaultValue: (@MainActor (String, CGRect) -> Void)? = nil }

extension EnvironmentValues {
    var uiProbe: (@MainActor (String, CGRect) -> Void)? {
        get { self[UIProbeKey.self] }
        set { self[UIProbeKey.self] = newValue }
    }
}

private struct UIProbeModifier: ViewModifier {
    let identifier: String
    @Environment(\.uiProbe) private var probe

    func body(content: Content) -> some View {
        if let probe {
            content.background(
                GeometryReader { g in
                    // On appear AND on every later layout: inside a List or a sheet the first pass often reports a
                    // zero or off-screen frame before the real one, and `onAppear` alone never sees the real one.
                    Color.clear
                        .onAppear { probe(identifier, g.frame(in: .global)) }
                        .onChange(of: g.frame(in: .global)) { _, f in probe(identifier, f) }
                }
            )
        } else {
            content
        }
    }
}

extension View {
    /// Makes this control findable by a hosted test. A no-op in the app.
    func uiProbe(_ identifier: String) -> some View { modifier(UIProbeModifier(identifier: identifier)) }
}
