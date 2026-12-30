import SwiftUI

/// What a notification or a card asked to open: one printer's alert (`alert_id` on the push is "<printer>|<alert>").
struct AlertOpenRequest: Equatable, Identifiable {
    let printerId: String
    let alertId: String?
    var id: String { "\(printerId)|\(alertId ?? "")" }

    /// "<pid>|<aid>" as the hub sends it, or a bare alert id with the push's printer.
    static func parse(alertId raw: String?, printerId: String?) -> AlertOpenRequest? {
        guard let raw, !raw.isEmpty else { return printerId.map { AlertOpenRequest(printerId: $0, alertId: nil) } }
        let parts = raw.split(separator: "|", maxSplits: 1).map(String.init)
        if parts.count == 2 { return AlertOpenRequest(printerId: parts[0], alertId: parts[1]) }
        guard let printerId else { return nil }
        return AlertOpenRequest(printerId: printerId, alertId: raw)
    }

    /// The card this request is about, if the hub still has one open.
    func card(in o: HubOverview?) -> OverviewCard? {
        let cards = o?.cards(for: printerId) ?? []
        if let alertId, let c = cards.first(where: { $0.alertId == alertId }) { return c }
        return alertId == nil ? cards.first : nil
    }
}

/// THE FAILURE ALERT, ONE SCREEN (phone-05, phone-17): what the check saw, the camera, when it started, and Pause / Stop /
/// Skip that object / Live camera / It's fine. Stop asks first, naming what is lost. Pause never asks.
struct FailureAlertView: View {
    let card: OverviewCard
    @ObservedObject var store: HubStore
    let hub: HubAPI

    @EnvironmentObject private var app: AppModel
    @Environment(\.dismiss) private var dismiss
    @StateObject private var commands: PrinterCommandModel
    /// The Stop confirm being shown, held as ONE value: a getter that built a new `StopAsk` (a new id) on every render
    /// re-presented the confirm whenever the view redrew, and "Keep printing" could leave it on screen (UX sweep).
    @State private var stopAsk: ActionCardView.StopAsk?
    @State private var camera: Printer.Camera?
    @State private var loader: PlaybackLoader?

    init(card: OverviewCard, store: HubStore, hub: HubAPI) {
        self.card = card
        self.store = store
        self.hub = hub
        let id = card.printerId ?? ""
        let m = PrinterCommandModel(hub: hub, hubProvider: { [weak store] in store?.hub }, printerId: id,
                                    printerProvider: { [weak store] in store?.printer(id: id) },
                                    onChanged: { [weak store] in await store?.reload(id: id) })
        m.hubReachable = { [weak store] in !(store?.overviewState.hubUnreachable(now: Date(), staleAfter: 30) ?? false) }
        _commands = StateObject(wrappedValue: m)
    }

    private var printer: Printer? { card.printerId.flatMap { store.printer(id: $0) } }
    private func has(_ action: String) -> OverviewCard.Button? { card.buttons.first { $0.action == action } }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                Button { dismiss() } label: {
                    LineIcon(name: .x, size: 20, stroke: 2, color: Theme.text).frame(width: 38, height: 38)
                        .background(RoundedRectangle(cornerRadius: 11, style: .continuous).fill(RD.secFill))
                }
                .buttonStyle(.plain).accessibilityLabel("Close").accessibilityIdentifier("alertClose")
                Text("Alert").font(.ppTitle).foregroundStyle(Theme.text)
                Spacer()
                FreshDot(read: { [weak store] now in
                    store?.overviewState.freshnessWords(heardAt: Freshness.heardAt(
                        printer: store?.printer(id: card.printerId ?? ""),
                        row: store?.overviewState.overview?.row(card.printerId ?? "")), now: now)
                })
            }
            .padding(.horizontal, Theme.pad).padding(.vertical, 6)
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    HStack(spacing: 10) {
                        HStack(spacing: 6) {
                            LineIcon(name: .alert, size: 14, stroke: 2, color: RD.warnInk)
                            Text(card.chipWords).font(.ppCaptionSemi)
                        }
                        .foregroundStyle(RD.warnInk).padding(.horizontal, 10).padding(.vertical, 5)
                        .background(Capsule().fill(RD.warnWash))
                        Text(subtitle).font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1)
                    }
                    Text(card.title).font(.pp(.bold, 20, relativeTo: .title2)).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true).padding(.top, 12)
                        .accessibilityIdentifier("alertHeadline")
                    if let body = card.body, !body.isEmpty, body != card.title {
                        Text(body).font(.ppBody).foregroundStyle(Theme.darkGrey)
                            .fixedSize(horizontal: false, vertical: true).padding(.top, 4)
                            .accessibilityIdentifier("alertBody")
                    }
                    frame.padding(.top, 14)
                    thumbs.padding(.top, 8)
                    Text(firstSeen).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .padding(.top, 8)
                    buttons.padding(.top, 14)
                    if let e = commands.ending, !e.isSending {
                        SendEndingView(ending: e, onOpenCamera: printer?.cameras.first.map { c in { camera = c } },
                                       onAskAgain: { Task { await commands.askAgain() } }).padding(.top, 10)
                    }
                    Text(footnote).font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
                        .frame(maxWidth: .infinity).padding(.top, 14)
                }
                .padding(.horizontal, Theme.pad).padding(.bottom, 30)
            }
        }
        .background(Theme.bg.ignoresSafeArea())
        .task { await loadFrames() }
        .rdConfirm($stopAsk) { _ in
            RDConfirmDialog(title: "Stop this print?", message: Text(StopWords.body(printer)), note: StopWords.notSure(printer),
                            confirmTitle: "Stop print", confirmIcon: .stop, cancelTitle: "Keep printing",
                            onConfirm: { stopAsk = nil; Task { await commands.runTracked("stop", alreadyConfirmed: true) } },
                            onCancel: { stopAsk = nil })
        }
        .sheet(item: $commands.pending) { approval in
            ApprovalCardView(approval: approval, printerName: card.printerName ?? "",
                             onApprove: { Task { await commands.approve() } }, onDecline: { commands.decline() })
        }
        .fullScreenCover(item: $camera) { cam in
            if let p = printer { CameraFullScreenView(printer: p, camera: cam, openAtProblem: true) }
        }
        .onReceive(NotificationCenter.default.publisher(for: .ppConfirmStop)) { note in
            if (note.object as? String) == card.printerId { stopAsk = .init(message: nil) }
        }
        // A container, so the Close button and the rest keep their own ids (the page's id was stamped on them: UX sweep).
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("failureAlert")
        .uiProbe("failureAlert")
    }

    private var subtitle: String {
        let job = printer?.job.map { PrintName.of($0).title }
        return [card.printerName, job].compactMap { $0 }.joined(separator: " · ")
    }

    /// SKIP THAT OBJECT ONLY WHEN THE HUB'S CARD OFFERS IT and the file names its objects, so the printer and the plate map
    /// agree on which is which. The empty-plate card does not offer it: there is nothing on the plate to skip.
    static func offersSkip(card: OverviewCard, printer: Printer?) -> Bool {
        guard let p = printer else { return false }
        return card.buttons.contains { $0.action == "skip_object" } && ControlLogic.offersSkip(p)
    }

    private var firstSeen: String {
        guard let at = card.at else { return "Seen just now." }
        var s = "First seen \(Format.clock(at))"
        if let layer = printer?.job?.layer { s += ", the print is on layer \(layer) now" }
        return s + "."
    }

    private var footnote: String {
        var lines: [String] = []
        if let t = printer?.temps?.bed?.target, t >= 50 { lines.append("Pause keeps the bed at \(Int(t))° so the part stays stuck.") }
        if has("its_fine") != nil { lines.append("“It’s fine” stops this check for this print only.") }
        return lines.joined(separator: "\n")
    }

    @ViewBuilder private var frame: some View {
        if let cam = printer?.cameras.first {
            Button { camera = cam } label: {
                CardCamera(camera: cam, isActive: true, recorded: nil,
                           tagDetail: printer?.job?.layer.map { "layer \($0)" }, tagPadding: 10)
                    .frame(height: 290).frame(maxWidth: .infinity)
                    .clipShape(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
                    .contentShape(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))   // tap area = the visible tile (the still overflows it)
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("alertFrame")
        }
    }

    /// The last few recorded pictures, so "since when" can be seen, not only read.
    @ViewBuilder private var thumbs: some View {
        if let l = loader, let model = l.model, !model.isEmpty {
            let entries = Array(model.entries.suffix(4))
            HStack(spacing: 6) {
                ForEach(entries, id: \.id) { e in
                    HubImage(url: e.thumbUrl, contentMode: .fill, cropAnchor: printer?.cameras.first?.cropAnchor ?? .center,
                             placeholder: .camera, opens: false)
                        .frame(height: 50).frame(maxWidth: .infinity)
                        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                        .overlay(alignment: .bottomLeading) { LiveTag(text: Format.clock(e.at), live: false).padding(4) }
                }
            }
        }
    }

    private func loadFrames() async {
        guard let p = printer, !p.cameras.isEmpty, p.state.isActiveJob else { return }
        let l = PlaybackLoader(hub: hub, hubProvider: { [weak store] in store?.hub }, printerId: p.id, maxFrames: 24)
        loader = l
        await l.load()
    }

    private var buttons: some View {
        VStack(spacing: 8) {
            HStack(spacing: 8) {
                if has("pause") != nil || printer?.state == .printing {
                    let sending = commands.ending?.isSending == true && commands.trackedAction == "pause"
                    Button { Task { await commands.runTracked("pause") } } label: {
                        RDLabel(title: sending ? "Sending…" : "Pause", icon: .pause, spinning: sending)
                    }
                    .rdButton(.primary, .big, wide: true).disabled(commands.isBusy).accessibilityIdentifier("alertPause")
                }
                if printer?.state.isActiveJob == true {
                    Button { stopAsk = .init(message: nil) } label: { RDLabel(title: "Stop print", icon: .stop, iconColor: .white) }
                        .rdButton(.solidStop, .big, wide: true).accessibilityIdentifier("alertStop")
                }
            }
            HStack(spacing: 8) {
                if let p = printer, Self.offersSkip(card: card, printer: p) {
                    Button("Skip that object") { dismiss(); app.showPrinter(p.id, at: .control, openSkip: true) }
                        .rdButton(.sec, .normal, wide: true).accessibilityIdentifier("alertSkip")
                }
                if let cam = printer?.cameras.first {
                    Button("Live camera") { camera = cam }.rdButton(.sec, .normal, wide: true).accessibilityIdentifier("alertLive")
                }
                if let fineButton = has("its_fine") ?? has("dismiss") {
                    Button(fineButton.label) {
                        let aid = fineButton.args?["alert_id"] ?? card.alertId ?? ""
                        let label = fineButton.label
                        Task {
                            await FineUndo.shared.answer(card: card, alertId: aid, said: label, hub: { [weak store] in store?.hub },
                                                         after: { [weak store] in await store?.refresh() })
                        }
                        dismiss()
                    }
                    .rdButton(.ghost, .normal).accessibilityIdentifier("alertItsFine")
                }
            }
        }
    }
}
