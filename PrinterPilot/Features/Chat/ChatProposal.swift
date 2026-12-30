import SwiftUI

// ACCEPTING A PROPOSAL FROM CHAT.
//
// The hub already did its half: when the assistant tries a printer command that needs the customer's own yes (the gate answers 428),
// the tool returns a card and the turn carries it as `payload.proposals`. Until now the phone dropped it, so the assistant could offer
// something and nobody could accept it. This file is the phone's half, and it invents no second way to act:
//
//   * "Do it" goes through `PrinterCommandModel`, the same path as every other command in the app: a fresh state-bound request, the
//     hub's fresh 428, the hub's fresh token. The hub binds that token to printer, action, args and state and it expires in 60 s.
//   * The request is bound to the state the assistant SAW when it raised the proposal, not to what the phone shows now. A proposal
//     made about an idle printer that is printing by the time it is tapped therefore gets a 409 and sends nothing, and the card says so.
//   * STARTING A PRINT IS PROTECTED, NOT BANNED. A START proposal (`kind == .start`) is not sent by the generic path at all: accepting it
//     hands off to the app's own start flow, `StartFlow`, the one the Files page uses. That flow asks the hub whether the file needs the
//     colour screen; if it does, `ColourMapSheet` shows which head prints which colour and the customer presses "Start printing" there; if
//     it does not, the tap on a card that names the file and the printer is the confirmation. Either way the start goes through
//     `PrinterCommandModel`, bound to the state the assistant saw, so a printer that has since started something gets a 409 and nothing is
//     sent. A raw start LINE in any other proposal is still refused by `ChatProposalGuard`: the hub turns those into start proposals, so
//     one arriving here is a bug.
//   * A "prepare" proposal never slices. It opens the Library model in Make, where the customer prepares it themselves.
//
// THREAT MODEL: accidents. These guards stop a mistaken proposal from being sent; they are not meant to be evasion-proof.

// MARK: - The proposal

struct ChatProposal: Decodable, Hashable {
    /// What accepting does. `command` sends this one command through the gate (the original meaning); `start` hands off to the app's
    /// start flow; `prepare` opens a Library model in Make. An absent or unknown value is a `command`, the strictest handling.
    enum Kind: String, Hashable { case command, start, prepare }

    var printerId: String
    var action: String
    var args: [String: JSONValue]
    /// The state the printer was in when the assistant raised this. The request is bound to it.
    var state: PrinterState
    var title: String
    var whatHappens: String
    var whyRisky: String
    var kind: Kind
    /// For `prepare`: the Library item to open in Make.
    var libraryId: String?

    init(printerId: String, action: String, args: [String: JSONValue] = [:], state: PrinterState,
         title: String = "", whatHappens: String = "", whyRisky: String = "", kind: Kind = .command, libraryId: String? = nil) {
        self.printerId = printerId; self.action = action; self.args = args; self.state = state
        self.title = title; self.whatHappens = whatHappens; self.whyRisky = whyRisky
        self.kind = kind; self.libraryId = libraryId
    }

    private enum K: String, CodingKey {
        case printerId, action, args, state, title, whatHappens, whyRisky, kind, libraryId
    }
    private struct AnyKey: CodingKey {
        var stringValue: String; var intValue: Int? { nil }
        init?(stringValue: String) { self.stringValue = stringValue }
        init?(intValue: Int) { nil }
    }
    /// `HubCoding` is `.convertFromSnakeCase`, which also rewrites the keys of a free-form object ("tool_id" arrives as "toolId").
    /// The command has to go back with the hub's own spelling or it would be a different command.
    static func snake(_ s: String) -> String {
        var out = ""
        for ch in s { if ch.isUppercase { out += "_" + ch.lowercased() } else { out.append(ch) } }
        return out
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: K.self)
        let kindRaw = ((try? c.decodeIfPresent(String.self, forKey: .kind)) ?? nil) ?? ""
        printerId = try c.decode(String.self, forKey: .printerId)
        action = try c.decode(String.self, forKey: .action)
        state = try c.decode(PrinterState.self, forKey: .state)
        title = (try? c.decodeIfPresent(String.self, forKey: .title)) ?? ""
        whatHappens = (try? c.decodeIfPresent(String.self, forKey: .whatHappens)) ?? ""
        whyRisky = (try? c.decodeIfPresent(String.self, forKey: .whyRisky)) ?? ""
        // Anything unknown is a command, the strictest handling. (A safety-check card, `kind == "approval"`, is not drawn here
        // any more: those go to the user in Owlka, and one arriving has no printer, so it fails to decode and is dropped.)
        kind = Kind(rawValue: kindRaw) ?? .command
        libraryId = (try? c.decodeIfPresent(String.self, forKey: .libraryId)) ?? nil
        var a: [String: JSONValue] = [:]
        if let ac = try? c.nestedContainer(keyedBy: AnyKey.self, forKey: .args) {
            for k in ac.allKeys { a[Self.snake(k.stringValue)] = (try? ac.decode(JSONValue.self, forKey: k)) ?? .null }
        }
        args = a
    }

    /// Stands in for a proposal that could not be read, so one bad entry does not take the others with it.
    struct Lenient: Decodable {
        let value: ChatProposal?
        init(from decoder: Decoder) throws { value = try? ChatProposal(from: decoder) }
    }
}

// MARK: - The phone's own refusal

enum ChatProposalGuard {
    /// NOTHING DANGEROUS IS BANNED HERE ANY MORE. Stop, home, jog, extrude, calibrate, skip-object and the restart / emergency-stop /
    /// cancel / power-off G-code words are PROPOSED by the hub with a card that says what they do and their risk, and the customer's tap on
    /// that card is the confirmation (then the executor's own token path). Only a raw START is still refused here, because it is routed to
    /// the app's own start screen instead.

    /// WHERE THIS LIST COMES FROM (after the first cut missed the U1's own start line). It is read off the drivers, not guessed:
    /// `hub/printerpilot_hub/drivers/moonraker.py` (`script_for` builds `HTTP_PRINT_START FILE=...`; the console door lets `SDCARD_PRINT_FILE` and
    /// `SDCARD_PRINT_FILE_WITH_PARAMETERS` through; `POST /printer/print/start` is an API call, not a line), `tool_map.py` (`_START_FORM_RE`: the bare and
    /// `_WITH_PARAMETERS` forms, the latter being what the Snapmaker touchscreen sends), and `drivers/bambu.py` (`start` becomes the MQTT `project_file`
    /// command; it has no G-code-line form). The hub now refuses the same families from chat (`hub/printerpilot_hub/start_forms.py`, applied in
    /// `chat/printer_tools.forbidden_reason`), so this guard is the first line and the hub the second. They are two lists that must agree; nothing here
    /// checks that they do. `testEveryIdentifierInAKnownStartFamilyTheDriversNameIsRefused` re-reads `drivers/moonraker.py` and `tool_map.py` and demands
    /// that every identifier in the `SDCARD_PRINT_FILE`, `PRINT_START` and `START_PRINT` families is refused, so a NEW SUFFIX or a new use of one of those
    /// names fails a test the day it is added. NOT COVERED: a start form with a name outside those three families (that is not found by the scan), and
    /// anything that lives only in `drivers/bambu.py` (the scan does not read it; `PROJECT_FILE` is refused by `neverFragments` and by a literal case in
    /// the test above, but a second Bambu start command with another name would go unnoticed).
    ///
    /// A word is refused if it BEGINS or CONTAINS one of these, because a suffix can extend a command
    /// (`SDCARD_PRINT_FILE_WITH_PARAMETERS`, and whatever firmware adds next).
    static let neverPrefixes = ["SDCARD_PRINT_FILE"]
    static let neverFragments = ["PRINT_START", "START_PRINT", "PROJECT_FILE"]
    static let startFragments = neverFragments

    /// Letters, digits and underscore make a word; EVERYTHING else (any kind of space, a non-breaking one, `;`, quotes, `=`) ends one.
    static func words(_ text: String) -> [String] {
        text.uppercased().split(whereSeparator: { !($0.isLetter || $0.isNumber || $0 == "_") }).map(String.init)
    }
    /// -> why this COMMAND proposal must not be sent from a chat card, or nil. Applies to `kind == .command` only: a start is a
    /// `.start` proposal and takes the start flow instead (`startFile`). So a start spelled as a command, whether the action `start`
    /// or a start line inside any argument, is refused here, and the words say where the start goes.
    static func refusal(action: String, args: [String: JSONValue]) -> String? {
        let a = action.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if startActions.contains(a) || words(a).contains(where: isStartWord) {
            return rawStartWords
        }
        for v in args.values {
            guard case .string(let line) = v else { continue }
            let ws = words(line)
            if ws.contains(where: isStartWord) { return rawStartWords }
        }
        return nil
    }

    static let startActions: Set<String> = ["start", "print", "reprint"]
    static let rawStartWords = "That is a raw start command, and a print is never started that way. It starts from its own start screen, "
        + "where you see the file and the colours. Ask the assistant to offer the start again. Nothing was sent."
    static func isStartWord(_ w: String) -> Bool {
        ["M23", "M24", "M32"].contains(w) || neverPrefixes.contains(where: { w.hasPrefix($0) }) || startFragments.contains(where: { w.contains($0) })
    }

    /// The one argument a START proposal may carry: the file's path on the printer, and nothing else. No line, no mapping, no
    /// token: the colours come from the start flow's own screen. -> nil for anything else, which is then refused.
    static func startFile(_ args: [String: JSONValue]) -> String? {
        guard args.count == 1, case .string(let f)? = args["file"] else { return nil }
        let t = f.trimmingCharacters(in: .whitespacesAndNewlines)
        return t.isEmpty ? nil : t
    }
}

// MARK: - What was decided, kept across relaunches

/// A decided proposal stays decided: the conversation is read back from the hub on every open, and without this "Do it" would
/// come back after the app was ended. Ids are thread + turn + position, so they are stable.
final class ChatProposalDecisions {
    private let defaults: UserDefaults?
    private let key = "pp.chat.proposalDecisions"
    private var memory: [String: String] = [:]
    init(defaults: UserDefaults?) { self.defaults = defaults; memory = (defaults?.dictionary(forKey: key) as? [String: String]) ?? [:] }
    static var standard: ChatProposalDecisions { ChatProposalDecisions(defaults: .standard) }
    func kind(_ id: String) -> String? { memory[id] }
    func set(_ id: String, _ kind: String) { memory[id] = kind; defaults?.set(memory, forKey: key) }
}

// MARK: - The controller

@MainActor
final class ChatProposalController: ObservableObject {
    enum Status: Equatable {
        case offered
        case working
        /// The hub's fresh card says something other than the proposal did. Nothing is sent until he reads it and taps again.
        case recheck(ApprovalCard)
        case sent(String)
        case declined
        /// The printer was not in the state the proposal was about. Nothing was sent.
        case stale
        case refused(String)
        /// A start whose file uses more than one colour: the colour screen is up (or waiting to be re-opened) and nothing has started.
        case choosingColours
        /// A prepare proposal was opened in Make. Nothing was sliced or sent.
        case opened(String)
        /// THE HUB COULD NOT BE REACHED AT ALL, so nothing left the phone (review C22). Not final: the card keeps a Try again.
        /// Only for "no connection to ask", never for a send that may have reached the printer.
        case unreachable(String)
    }
    static let openedWords = "Opened in Make. Nothing was prepared or sent."
    static let declinedWords = "Cancelled. Nothing was sent."
    static let staleWords = "The printer changed since this was suggested, so nothing was sent. Ask the assistant again if you still want it."
    static let cannotReachWords = "The app cannot reach the hub right now. Nothing was sent."

    @Published private(set) var statuses: [String: Status] = [:]
    /// The colour screens waiting to be shown, by proposal id. `ChatProposalRow` presents the app's own `ColourMapSheet` for these.
    @Published private(set) var colourAsks: [String: StartFlow.Ask] = [:]
    /// How a "prepare" proposal reaches Make. Set by `RootView`, which owns the tab selection and the Library deep link.
    var openInMake: ((String) -> Void)?
    private let hub: () -> HubAPI?
    private let decisions: ChatProposalDecisions
    private var models: [String: PrinterCommandModel] = [:]

    init(hub: @escaping () -> HubAPI? = { nil }, decisions: ChatProposalDecisions = ChatProposalDecisions(defaults: nil)) {
        self.hub = hub; self.decisions = decisions
    }

    func status(_ id: String) -> Status {
        if let s = statuses[id] { return s }
        switch decisions.kind(id) {
        case "sent": return .sent("Sent earlier.")
        case "declined": return .declined
        case "stale": return .stale
        default: return .offered
        }
    }

    /// "Not now": changes nothing and sends nothing.
    func decline(_ id: String) {
        switch status(id) {
        case .offered, .recheck, .choosingColours, .unreachable: break
        default: return
        }
        models[id] = nil
        colourAsks[id] = nil
        statuses[id] = .declined
        decisions.set(id, "declined")
    }

    /// "Do it" / "Start print" / "Open in Make", by what the proposal is.
    func accept(_ id: String, _ p: ChatProposal) async {
        switch status(id) {
        case .offered, .recheck, .unreachable: break
        case .choosingColours:
            return                           // the colour screen is the next step; a second tap here sends nothing
        case .opened:
            if p.kind == .prepare { openPrepare(id, p) }   // opening is repeatable: it only navigates
            return
        default: return                      // one tap, one send: working, sent, declined and stale are all final
        }
        switch p.kind {
        case .prepare: openPrepare(id, p); return
        case .start: await acceptStart(id, p); return
        case .command: break
        }
        if let why = ChatProposalGuard.refusal(action: p.action, args: p.args) { statuses[id] = .refused(why); return }
        if case .recheck = status(id), let m = models[id], m.pending != nil {
            statuses[id] = .working
            await m.approve()
            finish(id, m, p, afterApproval: true)
            return
        }
        guard let h = hub() else { statuses[id] = .unreachable(Self.cannotReachWords); return }
        statuses[id] = .working
        let m = PrinterCommandModel(hub: h, printerId: p.printerId, printerProvider: { nil })
        models[id] = m
        await m.run(p.action, args: p.args, expecting: p.state)
        if let pending = m.pending {
            if pending.card.title == p.title && pending.card.whatHappens == p.whatHappens {
                statuses[id] = .working
                await m.approve()            // the hub's fresh card says what he was shown: his tap was the consent
                finish(id, m, p, afterApproval: true)
            } else {
                statuses[id] = .recheck(pending.card)
            }
            return
        }
        finish(id, m, p, afterApproval: false)
    }

    // MARK: A start, handed to the app's own start flow

    /// THE HAND-OFF. Nothing here builds a start command of its own: the arguments come from `StartFlow.args`, the question "does
    /// this file need the colour screen" is `StartFlow.plan`, and the send is `PrinterCommandModel` bound to the state the assistant
    /// saw. The only thing a start proposal may carry is a file path (`ChatProposalGuard.startFile`).
    private func acceptStart(_ id: String, _ p: ChatProposal) async {
        if case .recheck = status(id), let m = models[id], m.pending != nil {
            statuses[id] = .working                // he read the hub's fresh card and tapped again
            await m.approve()
            finish(id, m, p, afterApproval: true)
            return
        }
        guard let path = ChatProposalGuard.startFile(p.args) else {
            statuses[id] = .refused("That start did not name one file, so nothing was sent. Ask the assistant to offer it again.")
            return
        }
        guard let h = hub() else { statuses[id] = .unreachable(Self.cannotReachWords); return }
        statuses[id] = .working
        switch await StartFlow.plan(hub: h, printerId: p.printerId, path: path) {
        case .askColours(let tools):
            colourAsks[id] = StartFlow.Ask(path: path, printerId: p.printerId, tools: tools)
            statuses[id] = .choosingColours
        case .cantReadHeads:
            statuses[id] = .refused(StartFlow.cantReadWords)
        case .startNow:
            // One colour, so there is no screen to show and the tap on a card naming the file and the printer is the confirmation.
            // A multi-colour file with no mapping would be refused by the hub, exactly as it is from the Files page.
            let m = PrinterCommandModel(hub: h, printerId: p.printerId, printerProvider: { nil })
            models[id] = m
            await m.run("start", args: StartFlow.args(path: path, mapping: nil), expecting: p.state)
            if let pending = m.pending { statuses[id] = .recheck(pending.card); return }
            finish(id, m, p, afterApproval: false)
        }
    }

    /// The colour screen's confirm. Returns a problem for the sheet to show (it stays up), or nil when the sheet should close.
    func startMapped(_ id: String, _ p: ChatProposal, mapping: [Int], tools: [Int]) async -> String? {
        guard let ask = colourAsks[id], let h = hub() else { return Self.cannotReachWords }
        let m = PrinterCommandModel(hub: h, printerId: p.printerId, printerProvider: { nil })
        models[id] = m
        await m.run("start", args: StartFlow.args(path: ask.path, mapping: mapping, tools: tools), expecting: p.state)
        if let pending = m.pending { colourAsks[id] = nil; statuses[id] = .recheck(pending.card); return nil }
        guard let r = m.lastResult else { return "Couldn't start the print. Nothing was sent." }
        if r.error == nil || r.error == PrinterCommandModel.stateChangedError {
            colourAsks[id] = nil
            finish(id, m, p, afterApproval: false)
            return nil
        }
        models[id] = nil
        return r.error
    }

    /// The colour screen was closed without starting: back to the card, nothing sent.
    func cancelColours(_ id: String) {
        colourAsks[id] = nil
        if case .choosingColours = status(id) { statuses[id] = .offered }
    }

    private func openPrepare(_ id: String, _ p: ChatProposal) {
        guard let lib = p.libraryId, !lib.isEmpty, let open = openInMake else {
            statuses[id] = .refused("I could not open that in Make. Nothing was prepared or sent.")
            return
        }
        open(lib)
        statuses[id] = .opened(Self.openedWords)
    }

    private func finish(_ id: String, _ m: PrinterCommandModel, _ p: ChatProposal, afterApproval: Bool) {
        models[id] = nil
        if m.pending != nil {                // asked for confirmation a second time: not sent, and not retried
            statuses[id] = .refused("The hub still wants a fresh confirmation, so nothing was sent. Ask the assistant again.")
            return
        }
        guard let r = m.lastResult else { statuses[id] = .refused("Nothing was sent."); return }
        if r.error == nil {
            statuses[id] = .sent(PrinterCommandModel.sentText(r.request))
            decisions.set(id, "sent")
        } else if r.error == PrinterCommandModel.stateChangedError {
            statuses[id] = .stale
            decisions.set(id, "stale")
        } else {
            statuses[id] = .refused((r.error ?? "") + " Nothing was sent.")
        }
    }
}

// MARK: - The card

/// What the assistant is offering, in plain words, with the two ways to answer. Its own view so a test can host it and read pixels.
struct ChatProposalCard: View {
    let proposal: ChatProposal
    let status: ChatProposalController.Status
    /// False for a proposal from earlier in the conversation: it is shown, and cannot be accepted from here.
    let actionable: Bool
    var onDo: () -> Void = {}
    var onNotNow: () -> Void = {}

    static let cannotUndo = "This cannot be undone: a command sent to the printer cannot be taken back."
    static let startNote = "Nothing has started. A started print cannot be recalled, so you confirm it on the start screen first."
    static let prepareNote = "Nothing is prepared, sliced or sent until you do it in Make."
    private var note: String {
        switch proposal.kind {
        case .command: return Self.cannotUndo
        case .start: return Self.startNote
        case .prepare: return Self.prepareNote
        }
    }
    private var doTitle: String {
        switch proposal.kind {
        case .command: return "Do it"
        case .start: return "Start print"
        case .prepare: return "Open in Make"
        }
    }
    static let earlierWords = "From earlier in this conversation. Ask the assistant again if you still want it."

    private var card: (title: String, what: String, why: String) {
        if case .recheck(let c) = status { return (c.title, c.whatHappens, c.whyRisky) }
        return (proposal.title, proposal.whatHappens, proposal.whyRisky)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(card.title.isEmpty ? "The assistant suggests a change" : card.title).font(.ppHeadline).foregroundStyle(Theme.text)
            Text("On \(proposal.printerId)").font(.ppCaption).foregroundStyle(Theme.muted)
            if !card.what.isEmpty { Text(card.what).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true) }
            if !card.why.isEmpty { Text(card.why).font(.ppBody).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true) }
            Text(note).font(.ppCaptionSemi).foregroundStyle(proposal.kind == .prepare ? Theme.muted : Theme.danger)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("chatProposalCannotUndo")
            footer
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous).stroke(Theme.border))
        .padding(.trailing, 16)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("chatProposalCard")
    }

    @ViewBuilder private var footer: some View {
        switch status {
        case .offered, .recheck:
            if actionable {
                if case .recheck = status {
                    Text("The details changed since the assistant suggested this. Read them again.").font(.ppCaptionSemi)
                        .foregroundStyle(Theme.text).accessibilityIdentifier("chatProposalRecheck")
                }
                HStack(spacing: 10) {
                    Button("Not now", action: onNotNow).ppSecondary().accessibilityIdentifier("chatProposalNotNow")
                    Button(doTitle, action: onDo).ppPrimary().accessibilityIdentifier("chatProposalDo")
                }
            } else {
                result(ChatProposalCard.earlierWords, problem: false)
            }
        case .working: ProgressView().accessibilityIdentifier("chatProposalWorking")
        case .sent(let t): result(t, problem: false)
        case .declined: result(ChatProposalController.declinedWords, problem: false)
        case .stale: result(ChatProposalController.staleWords, problem: true)
        case .refused(let t): result(t, problem: true)
        case .unreachable(let t):
            result(t, problem: true)
            if actionable {
                HStack(spacing: 10) {
                    Button("Not now", action: onNotNow).ppSecondary().accessibilityIdentifier("chatProposalNotNow")
                    Button("Try again", action: onDo).ppPrimary().accessibilityIdentifier("chatProposalTryAgain")
                        .uiProbe("chatProposalTryAgain")
                }
            }
        case .choosingColours:
            // The colour screen is up. If it was closed without a start, this card goes back to its buttons (the controller does that).
            ProgressView().accessibilityIdentifier("chatProposalChoosingColours")
        case .opened(let t): result(t, problem: false)
        }
    }

    private func result(_ text: String, problem: Bool) -> some View {
        Text(text).font(.ppCaptionSemi).foregroundStyle(problem ? Theme.danger : Theme.text)
            .fixedSize(horizontal: false, vertical: true).accessibilityIdentifier("chatProposalResult")
    }
}

/// The card in the transcript, wired to the controller.
struct ChatProposalRow: View {
    let id: String
    let proposal: ChatProposal
    let actionable: Bool
    @ObservedObject var controller: ChatProposalController
    var body: some View {
        ChatProposalCard(proposal: proposal, status: controller.status(id), actionable: actionable,
                         onDo: { Task { await controller.accept(id, proposal) } },
                         onNotNow: { controller.decline(id) })
            // THE APP'S OWN COLOUR SCREEN, unchanged: it shows the file, which head prints which colour, and has the customer press
            // "Start printing". Closing it without starting puts the card back and sends nothing.
            .sheet(item: Binding(get: { controller.colourAsks[id] },
                                 set: { if $0 == nil { controller.cancelColours(id) } })) { ask in
                ColourMapSheet(tools: ask.tools, fileName: ask.displayName,
                               picture: .printerFile(printerId: ask.printerId, path: ask.path)) { mapping, tools in
                    await controller.startMapped(id, proposal, mapping: mapping, tools: tools)
                }
            }
    }
}
