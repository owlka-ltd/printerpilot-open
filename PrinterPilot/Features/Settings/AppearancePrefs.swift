import SwiftUI

/// Light, dark, or whatever the phone is doing.
enum AppearanceChoice: String, CaseIterable, Identifiable {
    case system, light, dark
    var id: String { rawValue }

    var title: String {
        switch self {
        case .system: return "Match my phone"
        case .light: return "Light"
        case .dark: return "Dark"
        }
    }

    /// nil means "do not override": the phone decides, and the app follows it live.
    var colorScheme: ColorScheme? {
        switch self {
        case .system: return nil
        case .light: return .light
        case .dark: return .dark
        }
    }
}

/// How much bigger or smaller than the phone's own text size the app should be. This is a SHIFT along the system's
/// own Dynamic Type steps, not a second scale of our own: a customer who already made text bigger in the iPhone's
/// settings keeps that, and these choices go one or two steps either side of it.
enum TextSizeChoice: String, CaseIterable, Identifiable {
    case smaller, standard, larger, largest
    var id: String { rawValue }

    var title: String {
        switch self {
        case .smaller: return "Smaller"
        case .standard: return "Same as my phone"
        case .larger: return "Larger"
        case .largest: return "Largest"
        }
    }

    /// Whole Dynamic Type steps from the phone's size.
    var steps: Int {
        switch self {
        case .smaller: return -1
        case .standard: return 0
        case .larger: return 1
        case .largest: return 2
        }
    }

    /// The size the app should use, given the one the phone is using. Never leaves the range iOS defines.
    func apply(to system: DynamicTypeSize) -> DynamicTypeSize {
        let all = DynamicTypeSize.allCases
        guard let i = all.firstIndex(of: system) else { return system }
        return all[min(max(i + steps, 0), all.count - 1)]
    }
}

/// The customer's look-and-feel choices. Saved in UserDefaults, so they survive a relaunch, and read once at
/// start-up. `--reset-ui-state` (UI tests only) clears them so one test's choice cannot leak into the next.
@MainActor
final class AppearancePrefs: ObservableObject {
    static let appearanceKey = "appearanceChoice"
    static let textSizeKey = "textSizeChoice"

    @Published var appearance: AppearanceChoice {
        didSet { defaults.set(appearance.rawValue, forKey: Self.appearanceKey) }
    }
    @Published var textSize: TextSizeChoice {
        didSet { defaults.set(textSize.rawValue, forKey: Self.textSizeKey) }
    }

    private let defaults: UserDefaults

    init(defaults: UserDefaults = .standard, arguments: [String] = ProcessInfo.processInfo.arguments) {
        self.defaults = defaults
        if arguments.contains("--reset-ui-state") {
            defaults.removeObject(forKey: Self.appearanceKey)
            defaults.removeObject(forKey: Self.textSizeKey)
        }
        appearance = defaults.string(forKey: Self.appearanceKey).flatMap(AppearanceChoice.init(rawValue:)) ?? .system
        textSize = defaults.string(forKey: Self.textSizeKey).flatMap(TextSizeChoice.init(rawValue:)) ?? .standard
    }

    /// Back to "match my phone" and "same as my phone".
    func resetToDefaults() {
        appearance = .system
        textSize = .standard
    }
}

/// Applies the choices to everything in the app. Light/dark is `preferredColorScheme`, which reaches sheets by
/// itself. Text size is set on the WINDOW, as a trait override on the content-size category, because SwiftUI's own
/// `.dynamicTypeSize` stops at the edge of a sheet or a full-screen cover (seen on screen: the Printers tab grew and
/// the Settings sheet on top of it did not). A window-level setting is what iOS's own text-size control is, so
/// every sheet inherits it and this stays a shift along the system's scale, not a second one.
struct AppearanceRoot<Content: View>: View {
    @ObservedObject var prefs: AppearancePrefs
    @ViewBuilder var content: () -> Content

    var body: some View {
        content()
            .preferredColorScheme(prefs.appearance.colorScheme)
            .background(WindowTextSize(choice: prefs.textSize).frame(width: 0, height: 0))
    }
}

/// An invisible view whose only job is to reach the window it sits in and set its text size.
private struct WindowTextSize: UIViewRepresentable {
    let choice: TextSizeChoice

    func makeUIView(context: Context) -> Applier { Applier() }
    func updateUIView(_ view: Applier, context: Context) { view.choice = choice; view.apply() }

    final class Applier: UIView {
        var choice: TextSizeChoice = .standard
        private var observer: NSObjectProtocol?

        override func didMoveToWindow() {
            super.didMoveToWindow()
            apply()
            // The phone's own size can change while the app is open (Control Centre); look again on return.
            if observer == nil {
                observer = NotificationCenter.default.addObserver(forName: UIApplication.didBecomeActiveNotification,
                                                                  object: nil, queue: .main) { [weak self] _ in self?.apply() }
            }
        }

        deinit { if let observer { NotificationCenter.default.removeObserver(observer) } }

        func apply() {
            guard let window else { return }
            if choice == .standard {
                window.traitOverrides.remove(UITraitPreferredContentSizeCategory.self)
                return
            }
            // The PHONE's size, read from the screen (the window's own is the thing being overridden).
            guard let phone = DynamicTypeSize(window.screen.traitCollection.preferredContentSizeCategory) else { return }
            window.traitOverrides.preferredContentSizeCategory = UIContentSizeCategory(choice.apply(to: phone))
        }
    }
}
