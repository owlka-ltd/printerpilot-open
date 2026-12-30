import Foundation
import UserNotifications

/// THE NOTIFICATION CARRIES THE CARD'S BUTTONS (phone-18). The hub stamps `aps.category` on a push
/// (`hub/printerpilot_hub/print_notices.py` `PUSH_CATEGORIES`); these are the same ids, and each button does what the
/// card's button does, through the same path:
///
///   PP_RUNOUT       Load filament (opens that printer at Filament) · Resume
///   PP_PAUSED       Resume · Stop… (opens the app AT THE STOP CONFIRM: a print is never stopped from the lock screen)
///   PP_PLATE_EMPTY  Pause · Stop… (opens the confirm) · It's fine (clears that one alert)
///   PP_PRINTER      no extra buttons
///
/// Buttons that act without opening the app (Resume, Pause, It's fine) need the phone unlocked (`.authenticationRequired`).
enum NotificationActions {
    enum ID {
        static let load = "PP_LOAD"
        static let resume = "PP_RESUME"
        static let pause = "PP_PAUSE"
        static let stop = "PP_STOP"
        static let itsFine = "PP_ITS_FINE"
    }

    static let categoryIds = ["PP_RUNOUT", "PP_PAUSED", "PP_PLATE_EMPTY", "PP_PRINTER"]

    static func categories() -> Set<UNNotificationCategory> {
        let load = UNNotificationAction(identifier: ID.load, title: "Load filament", options: [.foreground])
        let resume = UNNotificationAction(identifier: ID.resume, title: "Resume", options: [.authenticationRequired])
        let pause = UNNotificationAction(identifier: ID.pause, title: "Pause", options: [.authenticationRequired])
        let stop = UNNotificationAction(identifier: ID.stop, title: "Stop…", options: [.foreground, .destructive])
        let fine = UNNotificationAction(identifier: ID.itsFine, title: "It's fine", options: [.authenticationRequired])
        return [
            UNNotificationCategory(identifier: "PP_RUNOUT", actions: [load, resume], intentIdentifiers: []),
            UNNotificationCategory(identifier: "PP_PAUSED", actions: [resume, stop], intentIdentifiers: []),
            UNNotificationCategory(identifier: "PP_PLATE_EMPTY", actions: [pause, stop, fine], intentIdentifiers: []),
            UNNotificationCategory(identifier: "PP_PRINTER", actions: [], intentIdentifiers: []),
        ]
    }

    static func register(_ center: UNUserNotificationCenter = .current()) {
        center.setNotificationCategories(categories())
    }

    struct Report: Equatable { var title: String; var body: String }

    /// What he is told after a button that acts in place, or nil when the printer confirmed it. Pure, so it is pinned.
    static func report(verb: String, printer: String?, ending: SendEnding?, needsApproval: Bool) -> Report? {
        let name = printer ?? "The printer"
        let word = SendEnding.verb(verb).capitalized
        if needsApproval {
            return Report(title: "\(word) needs your OK", body: "\(name) asked for your approval first. Tap to open it and answer.")
        }
        switch ending {
        case .done?: return nil
        case .refused(let title, let reason)?: return Report(title: title, body: reason)
        case .cantTell(let text)?: return Report(title: "Can't tell if \(name) answered", body: text)
        case .notConnected(let text)?: return Report(title: "\(word) was not sent", body: text)
        case .sending?, nil: return Report(title: "Can't tell if \(name) answered", body: "No answer came back. Tap to look at the printer.")
        }
    }

    /// A local notification carrying the printer, so its tap opens that printer.
    nonisolated static func tell(_ r: Report?, printerId: String, center: UNUserNotificationCenter = .current()) {
        guard let r else { return }
        let c = UNMutableNotificationContent()
        c.title = r.title
        c.body = r.body
        c.sound = .default
        c.userInfo = ["printer_id": printerId]
        center.add(UNNotificationRequest(identifier: "pp-action-\(printerId)", content: c, trigger: nil))
    }

    /// What a button asks for. Pure, so a test can hold every button to its card's meaning.
    enum Intent: Equatable {
        case openFilament(printerId: String)
        case confirmStop(printerId: String)
        case send(action: String, printerId: String)
        case clearAlert(printerId: String, alertId: String)
        case open
    }

    static func intent(action: String, info: [AnyHashable: Any]) -> Intent {
        guard let pid = NotificationTap.printerId(in: info) else { return .open }
        switch action {
        case ID.load: return .openFilament(printerId: pid)
        case ID.stop: return .confirmStop(printerId: pid)
        case ID.resume: return .send(action: "resume", printerId: pid)
        case ID.pause: return .send(action: "pause", printerId: pid)
        case ID.itsFine:
            let raw = (info["alert_id"] ?? info["alertId"]) as? String
            guard let req = AlertOpenRequest.parse(alertId: raw, printerId: pid), let aid = req.alertId else { return .open }
            return .clearAlert(printerId: req.printerId, alertId: aid)
        default: return .open
        }
    }

    /// Carries out a button. Every printer command goes through `PrinterCommandModel` (the hub's state-bound route with its
    /// allowlist and approval cards); nothing new is sent.
    @MainActor static func perform(action: String, info: [AnyHashable: Any], app: AppModel?) async {
        guard let app else {
            // THE APP IS NOT UP (a background launch that never built it): nothing is dropped silently. He is told, and the
            // notification's tap opens the app on that printer (review).
            if case .send(let verb, let pid) = intent(action: action, info: info) {
                tell(Report(title: "\(SendEnding.verb(verb).capitalized) was not sent",
                            body: "PrinterPilot could not open in the background. Tap to open it and \(verb) from there."), printerId: pid)
            }
            return
        }
        switch intent(action: action, info: info) {
        case .open:
            NotificationTap.handle(info, app: app)
        case .openFilament(let pid):
            NotificationTap.dismissPresented()
            app.showPrinter(pid, at: .filament)
        case .confirmStop(let pid):
            NotificationTap.dismissPresented()
            app.confirmStopPrinterId = pid
            app.showPrinter(pid)
        case .send(let verb, let pid):
            guard let hub = app.hub else {
                tell(report(verb: verb, printer: nil, ending: .notConnected("Not connected. \(SendEnding.verb(verb).capitalized) was not sent."),
                            needsApproval: false), printerId: pid)
                return
            }
            if app.store.printer(id: pid) == nil { await app.store.refresh() }
            let store = app.store
            let model = PrinterCommandModel(hub: hub, hubProvider: { [weak store] in store?.hub }, printerId: pid,
                                            printerProvider: { [weak store] in store?.printer(id: pid) },
                                            onChanged: { [weak store] in await store?.reload(id: pid) })
            await model.runTracked(verb)
            // NEVER DROPPED SILENTLY (review): a refusal, an approval the hub asks for (428), "can't tell" or "not connected"
            // is said in a notification whose tap opens that printer, where the approval card is.
            if let r = report(verb: verb, printer: store.printer(id: pid)?.name, ending: model.ending,
                              needsApproval: model.pending != nil) {
                if model.pending != nil { app.showPrinter(pid) }
                tell(r, printerId: pid)
            }
        case .clearAlert(let pid, let aid):
            guard let hub = app.hub else { return }
            try? await hub.clearAlert(printerId: pid, alertId: aid)
            await app.store.refresh()
        }
    }
}
