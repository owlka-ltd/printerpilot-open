import AppIntents
import Foundation

/// THE LIVE ACTIVITY'S BUTTONS (phone-18): Pause / Resume / Stop… on the lock-screen card.
///
/// Compiled into BOTH the app and the widget extension, as `LiveActivityIntent` requires: the button is drawn by the
/// extension, and `perform()` runs IN THE APP'S PROCESS, where `PrintActivityIntents.handler` is set at launch. Every printer
/// command then goes through the app's existing path (`NotificationActions.perform` -> `PrinterCommandModel`, the hub's
/// state-bound route with its allowlist and approval cards). Nothing new is sent.
///
/// STOP NEVER STOPS FROM THE LOCK SCREEN: its intent opens the app (`openAppWhenRun`) at the Stop confirm, which names what is
/// lost. Pause and Resume act in place, as the card's own Pause does.
enum PrintActivityIntents {
    /// What a button asks for. Pure, so a test can hold each button to its meaning.
    enum Route: Equatable {
        case pause(printerId: String)
        case resume(printerId: String)
        case confirmStop(printerId: String)

        /// The notification action id carrying the same meaning, so both doors run one handler.
        var notificationAction: String {
            switch self {
            case .pause: return "PP_PAUSE"
            case .resume: return "PP_RESUME"
            case .confirmStop: return "PP_STOP"
            }
        }

        var printerId: String {
            switch self {
            case .pause(let id), .resume(let id), .confirmStop(let id): return id
            }
        }
    }

    /// Set by the app at launch. Nil in the extension's own process, where `perform()` is never run for a Live Activity
    /// intent; nil also means "nothing to do", never a guess.
    nonisolated(unsafe) static var handler: (@MainActor (Route) async -> Void)?

    /// false when there is no handler in this process (never the case in the app: it is set at launch).
    @MainActor static func run(_ route: Route) async -> Bool {
        guard let handler else { return false }
        await handler(route)
        return true
    }
}

struct PausePrintIntent: LiveActivityIntent {
    /// The phone must be unlocked, as for the notification's own buttons (`.authenticationRequired`).
    static let authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication
    static let title: LocalizedStringResource = "Pause print"
    static let openAppWhenRun = false
    @Parameter(title: "Printer") var printerId: String

    init() { printerId = "" }
    init(printerId: String) { self.printerId = printerId }

    var route: PrintActivityIntents.Route { .pause(printerId: printerId) }

    func perform() async throws -> some IntentResult {
        // With no app model on this launch the handler says so in a notification whose tap opens the app on that printer
        // (`NotificationActions.perform`), rather than doing nothing (review).
        _ = await PrintActivityIntents.run(route)
        return .result()
    }
}

struct ResumePrintIntent: LiveActivityIntent {
    /// The phone must be unlocked, as for the notification's own buttons (`.authenticationRequired`).
    static let authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication
    static let title: LocalizedStringResource = "Resume print"
    static let openAppWhenRun = false
    @Parameter(title: "Printer") var printerId: String

    init() { printerId = "" }
    init(printerId: String) { self.printerId = printerId }

    var route: PrintActivityIntents.Route { .resume(printerId: printerId) }

    func perform() async throws -> some IntentResult {
        // With no app model on this launch the handler says so in a notification whose tap opens the app on that printer
        // (`NotificationActions.perform`), rather than doing nothing (review).
        _ = await PrintActivityIntents.run(route)
        return .result()
    }
}

/// Opens the app AT THE STOP CONFIRM. It never stops anything by itself.
struct StopPrintIntent: LiveActivityIntent {
    static let title: LocalizedStringResource = "Stop print…"
    static let openAppWhenRun = true
    @Parameter(title: "Printer") var printerId: String

    init() { printerId = "" }
    init(printerId: String) { self.printerId = printerId }

    var route: PrintActivityIntents.Route { .confirmStop(printerId: printerId) }

    func perform() async throws -> some IntentResult {
        // It opens the app anyway (`openAppWhenRun`); with no handler the app simply opens.
        _ = await PrintActivityIntents.run(route)
        return .result()
    }
}

