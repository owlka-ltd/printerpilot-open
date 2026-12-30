import Foundation

/// Sends commands through the hub's state-bound executor and handles its two refusals:
///
/// * `409`  the printer's state is not what the screen showed. Nothing was sent; reload.
/// * `428`  the action needs a person to say yes. Show the approval card; if approved,
///          resend the SAME request with the `confirm_token` (the hub binds it to printer,
///          action, args and state, and it expires after 60 s).
@MainActor
final class PrinterCommandModel: ObservableObject {
    struct Banner: Equatable {
        enum Kind { case success, warning, error }
        var kind: Kind
        var text: String
    }

    struct PendingApproval: Equatable, Identifiable {
        var id: String { token }
        var request: CommandRequest
        var token: String
        var card: ApprovalCard
    }

    /// What happened to the last request that finished (sent, refused or failed). The console reads this.
    struct Result: Equatable {
        let id = UUID()
        var request: CommandRequest
        /// The printer's reply text, when the hub returns one.
        var response: String?
        var error: String?
    }

    @Published var pending: PendingApproval?
    @Published private(set) var lastResult: Result?
    @Published var banner: Banner?
    @Published private(set) var isBusy = false
    /// HOW THE LAST TRACKED TAP ENDED (redesign section 2): Sending…, then Done, Refused or Can't tell -- or Not connected,
    /// when nothing was sent. Set only by `runTracked`; the older `run` paths keep their banners.
    @Published private(set) var ending: SendEnding?
    /// The command the ending is about, so "Ask the printer again" can re-check it (never resend it).
    private(set) var trackedAction: String?
    /// How long a tap waits for the printer before saying "Can't tell". Tests shorten it.
    var answerWithin: TimeInterval = SendEnding.answerWithin
    /// How often the printer is re-read while waiting for it to confirm.
    var confirmPoll: TimeInterval = 0.5
    /// Whether the hub can be reached at all right now. When it says no, a tracked tap sends NOTHING and says so.
    var hubReachable: @MainActor () -> Bool = { true }

    /// The hub this model was opened with. Used only when `hubProvider` has nothing to offer.
    private let openedWith: HubAPI
    /// THE CONNECTION AT THE MOMENT OF SENDING (review B1). The model used to keep the hub it was opened with, so a printer page
    /// left open while the phone walked out of the house kept sending Pause and Stop to the home address, which no longer answered.
    /// The app passes `{ store.hub }`, which `AppModel` re-points on every route switch.
    private let hubProvider: (@MainActor () -> HubAPI?)?
    private var hub: HubAPI { hubProvider?() ?? openedWith }
    private let printerId: String
    private let printerProvider: @MainActor () -> Printer?
    private let onChanged: @MainActor () async -> Void

    /// - Parameters:
    ///   - printerProvider: returns the printer as currently DISPLAYED; its `state` becomes `expect_state`.
    ///   - onChanged: called after a send or a 409 so the screen reloads the printer.
    init(hub: HubAPI, hubProvider: (@MainActor () -> HubAPI?)? = nil, printerId: String,
         printerProvider: @escaping @MainActor () -> Printer?,
         onChanged: @escaping @MainActor () async -> Void = {}) {
        self.openedWith = hub
        self.hubProvider = hubProvider
        self.printerId = printerId
        self.printerProvider = printerProvider
        self.onChanged = onChanged
    }

    func run(_ action: String, args: [String: JSONValue] = [:]) async {
        guard let printer = printerProvider() else { return }
        await submit(CommandRequest(action: action, args: args, expectState: printer.state))
    }

    /// The send for an action the customer has ALREADY CONFIRMED on this screen, in words that name it: "Cancel this print?" and
    /// "Skip 3 objects?". If the hub then answers 428 for that same request (it always does for skipping mid-print, and for the
    /// Snapmaker U1's own cancel), the token is spent at once instead of showing a second card for the decision he just made.
    /// Over-asking is worse than under-asking, and a second "are you sure?" for the same tap is exactly that.
    ///
    /// The protection is not weakened. The request still carries `expect_state`, so a printer that has moved on is a
    /// 409 and nothing is sent; the token is still single-use and bound by the hub to this printer, action, arguments
    /// and state; and only the very next 428 is answered, never a later one.
    func runConfirmed(_ action: String, args: [String: JSONValue] = [:]) async {
        guard let printer = printerProvider() else { return }
        await submit(CommandRequest(action: action, args: args, expectState: printer.state), alreadyConfirmed: true)
    }

    /// As `runConfirmed`, but bound to the state the printer was in WHEN THE PERSON WAS ASKED, not when he answered. For an
    /// action offered only on an idle printer ("Save changed settings and restart", "Measure the bed again"): if a print
    /// started while the question was on screen, the hub answers 409 and nothing is sent, instead of the auto-answered card
    /// carrying an idle-printer decision into a running print.
    func runConfirmed(_ action: String, args: [String: JSONValue] = [:], askedWhile state: PrinterState) async {
        await submit(CommandRequest(action: action, args: args, expectState: state), alreadyConfirmed: true)
    }

    /// The state-bound send for a caller that already knows which state the request is about (a chat proposal: the state the
    /// assistant SAW when it raised it, not whatever the phone happens to be showing now). If the printer has since changed, the
    /// hub answers 409 and nothing is sent.
    func run(_ action: String, args: [String: JSONValue] = [:], expecting state: PrinterState) async {
        await submit(CommandRequest(action: action, args: args, expectState: state))
    }

    /// EMERGENCY STOP, after the app's own "Emergency stop?" was answered (two taps, never a card). The request says the question
    /// was asked in the app (`confirmed_in_app`), and the hub sends a lone M112 at once. Nothing here answers an approval: a hub
    /// that still asks (an older one) shows its card in the ordinary way.
    func emergencyStop() async {
        guard let printer = printerProvider() else { return }
        await submit(CommandRequest(action: "gcode", args: EmergencyStop.request, expectState: printer.state,
                                    confirmedInApp: EmergencyStop.confirmedInApp))
    }

    /// What `lastResult.error` says when the hub refused because the printer is no longer in the state the request named.
    static let stateChangedError = "The printer changed state. Nothing was sent."

    /// The person tapped "Do it" on the card: resend with the token.
    func approve() async {
        guard let p = pending else { return }
        pending = nil
        var req = p.request
        req.confirmToken = p.token
        if trackedAction == req.action, ending == nil || ending?.isSending == true {
            await sendTracked(req, alreadyConfirmed: false)
        } else {
            await submit(req)
        }
    }

    // MARK: Tracked taps: every one ends as Done, Refused or Can't tell

    /// Pause, Resume, Stop and the like from a card or the pinned bar. Answered at once ("Sending…"), then ended as one of
    /// three plain results. `alreadyConfirmed`: the person confirmed it on this screen in words that name it (Stop), so a
    /// 428 for the same request is answered for him, as `runConfirmed` does.
    func runTracked(_ action: String, args: [String: JSONValue] = [:], alreadyConfirmed: Bool = false) async {
        trackedAction = action
        guard hubReachable() else { ending = SendEnding.notConnectedFor(action); return }
        guard let printer = printerProvider() else { return }
        await sendTracked(CommandRequest(action: action, args: args, expectState: printer.state), alreadyConfirmed: alreadyConfirmed)
    }

    /// "Ask the printer again": RE-READS the printer and re-checks the same command. It never sends a second one.
    func askAgain() async {
        guard let action = trackedAction else { return }
        ending = .sending(verb: SendEnding.verb(action))
        await onChanged()
        if let p = printerProvider(), SendEnding.confirmed(action: action, state: p.state) {
            ending = SendEnding.done(action, at: Date())
        } else {
            ending = SendEnding.cantTellFor(action)
        }
    }

    func clearEnding() { ending = nil }

    private enum Answer { case answered(Swift.Result<CommandOutcome, Error>), timedOut }

    private func sendTracked(_ request: CommandRequest, alreadyConfirmed: Bool) async {
        let action = request.action
        let started = Date()
        ending = .sending(verb: SendEnding.verb(action))
        isBusy = true
        defer { isBusy = false }
        let hub = self.hub
        let id = printerId
        let sendTask = Task { try await hub.send(request, to: id) }
        let wait = answerWithin
        let answer: Answer = await withCheckedContinuation { cont in
            let once = OnceFlag()
            Task { @MainActor in
                let r = await sendTask.result
                if once.take() { cont.resume(returning: .answered(r)) }
            }
            Task { @MainActor in
                try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
                if once.take() { cont.resume(returning: .timedOut) }
            }
        }
        switch answer {
        case .timedOut:
            ending = SendEnding.cantTellFor(action)
        case .answered(.failure(let error)):
            if HubError.isCancellation(error) { ending = nil; return }
            if let h = error as? HubError {
                switch h {
                case .notConfigured: ending = SendEnding.notConnectedFor(action)
                // The request may or may not have reached the hub: honest is "can't tell", never a guess either way.
                case .transport: ending = SendEnding.cantTellFor(action)
                default: ending = SendEnding.refused(action, reason: SendEnding.plainReason(action, h.message, printer: printerProvider()))
                }
            } else {
                ending = SendEnding.cantTellFor(action)
            }
        case .answered(.success(let outcome)):
            switch outcome {
            case .sent, .sentWithResponse:
                await waitForConfirmation(action, deadline: started.addingTimeInterval(wait))
            case .stateChanged:
                await onChanged()
                ending = SendEnding.refused(action, reason: "The printer changed while you were looking")
            case .killSwitch:
                ending = SendEnding.refused(action, reason: HubError.killSwitch.message)
            case .needsConfirmation(let token, let card):
                if alreadyConfirmed && request.confirmToken == nil {
                    var confirmed = request
                    confirmed.confirmToken = token
                    await sendTracked(confirmed, alreadyConfirmed: false)
                } else {
                    // The hub's own approval card. The ending waits for his answer (`approve` / `decline`).
                    ending = nil
                    pending = PendingApproval(request: request, token: token, card: card)
                }
            }
        }
    }

    /// Sent: now wait for the PRINTER to say so, re-reading it, until the deadline. Done only when it confirms.
    private func waitForConfirmation(_ action: String, deadline: Date) async {
        while true {
            await onChanged()
            if let p = printerProvider(), SendEnding.confirmed(action: action, state: p.state) {
                ending = SendEnding.done(action, at: Date())
                return
            }
            if Date() >= deadline || Task.isCancelled { ending = SendEnding.cantTellFor(action); return }
            try? await Task.sleep(nanoseconds: UInt64(confirmPoll * 1_000_000_000))
        }
    }

    func decline() {
        if trackedAction == pending?.request.action { ending = nil }
        if let p = pending { lastResult = Result(request: p.request, response: nil, error: "Cancelled. Nothing was sent.") }
        pending = nil
        banner = Banner(kind: .warning, text: "Cancelled. Nothing was sent.")
    }

    /// Result banners clear themselves after a few seconds (errors stay a little longer).
    private func scheduleDismiss() {
        let shown = banner
        Task { [weak self] in
            try? await Task.sleep(nanoseconds: (shown?.kind == .error ? 8 : 4) * 1_000_000_000)
            if let self, self.banner == shown { self.banner = nil }
        }
    }

    private func submit(_ request: CommandRequest, alreadyConfirmed: Bool = false) async {
        isBusy = true
        defer { isBusy = false; if banner != nil { scheduleDismiss() } }
        do {
            switch try await hub.send(request, to: printerId) {
            case .sent:
                banner = Banner(kind: .success, text: Self.sentText(request))
                lastResult = Result(request: request, response: nil, error: nil)
                await onChanged()
            case .sentWithResponse(let text):
                banner = Banner(kind: .success, text: Self.sentText(request))
                lastResult = Result(request: request, response: text, error: nil)
                await onChanged()
            case .stateChanged:
                pending = nil
                banner = Banner(kind: .warning, text: "The printer changed while you were looking. Nothing was sent. Check its new state and try again.")
                lastResult = Result(request: request, response: nil, error: Self.stateChangedError)
                await onChanged()
            case .needsConfirmation(let token, let card):
                if alreadyConfirmed && request.confirmToken == nil {
                    var confirmed = request
                    confirmed.confirmToken = token
                    await submit(confirmed)
                } else {
                    pending = PendingApproval(request: request, token: token, card: card)
                }
            case .killSwitch:
                banner = Banner(kind: .error, text: HubError.killSwitch.message)
                lastResult = Result(request: request, response: nil, error: HubError.killSwitch.message)
            }
        } catch {
            let message = (error as? HubError)?.message ?? error.localizedDescription
            banner = Banner(kind: .error, text: message)
            lastResult = Result(request: request, response: nil, error: message)
        }
    }

    static func sentText(_ r: CommandRequest) -> String {
        switch r.action {
        case "pause": return "Paused."
        case "resume": return "Resumed."
        case "stop": return "Stopped."
        case "speed": return "Speed set."
        case "flow": return "Flow set."
        case "fan": return "Fan set."
        case "light": return "Light changed."
        case "temp": return "Temperature set."
        case "jog": return "Moved."
        case "home": return "Homing."
        case "extrude": return "Extruding."
        case "calibrate": return "Calibration started."
        case "exclude_object": return "Objects skipped."
        case "start": return "Print started."
        case "gcode": return "Sent."
        default: return "Sent."
        }
    }
}

/// Lets exactly one of two racing answers through.
@MainActor private final class OnceFlag {
    private var used = false
    func take() -> Bool { if used { return false }; used = true; return true }
}
