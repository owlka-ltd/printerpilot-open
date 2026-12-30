import ClaudeTabUI
import SwiftUI

/// EVERY PRINTER'S ALERTS IN ONE LIST, as a notification centre rather than a log.
///
/// WHAT THIS USED TO BE. One flat `ForEach` of `printer.alerts`: a coloured dot, the hub's
/// sentence, the printer name and a relative time. No category, no job name, nothing about what
/// to do, no unread state (the bell counted every alert the hub was holding, and the only way to
/// make the badge go away was Clear, which DELETES them on the hub), and no way to get from a row
/// to the printer it was about.
///
/// WHAT IT IS NOW. Each row names the category, the printer, the file that was printing, the time
/// and what to do about it; unread rows are marked and clear on reading; tapping a row opens that
/// printer. Clear still clears the hub, and is now a separate act from reading.
///
/// Muting is NOT applied to this list. A muted category stops the notification, not the record:
/// hiding rows would make a switch the customer flipped look like a printer that never spoke.
/// The mute switches live in Settings > Notifications and the link to them is in the empty state
/// and the toolbar.
struct AlertsView: View {
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    /// OBSERVED HERE, not reached through `app`. `AlertReadState` is its own `ObservableObject`, so
    /// `app.alertsRead.isUnread(...)` reads the right value but publishes nothing this view is
    /// watching: marking the list read changed the data and left the unread dots on screen until
    /// something else happened to redraw. The three tab bars already observe it for their badge.
    @EnvironmentObject private var alertsRead: AlertReadState
    @Environment(\.dismiss) private var dismiss
    @State private var clearing = false
    /// Why the last Clear did not happen, in words (review B10). Cleared by the next attempt.
    @State private var clearProblem: String?

    private var feed: [AlertFeedItem] {
        AlertFeed.items(printers: store.printers, droppedOffline: store.droppedOffline)
    }

    /// Notes that aged out of the live list. Shown under "Earlier"; never counted, never unread.
    private var history: [AlertFeedItem] { AlertFeed.history(printers: store.printers) }

    @ObservedObject private var fine = FineUndo.shared

    /// The hub's open cards (redesign, phone-19): each keeps its live buttons while it applies. Empty from an older hub.
    private var openCards: [OverviewCard] {
        guard let o = store.overviewState.overview, !store.overviewState.unsupported else { return [] }
        // "Mark as dealt with" hides a card on this phone, here as on Printers and the printer page (it stayed in the bell:
        // UX sweep). Nothing is sent; it comes back when the printer changes (HubStore prunes `dealtWith`).
        return o.cards.filter { c in
            !fine.isPending(c.id)
                && !(c.buttons.contains { $0.action == "dealt_with" } && c.printerId.map(store.dealtWith.contains) == true)
        }
    }

    var body: some View {
        let cards = openCards
        // A live alert that has an open card is drawn ONCE, as that card, with its buttons.
        let rows = feed.filter { BellStatus.coveredByCard($0, cards: cards) == false }
        let earlier = history
        NavigationStack {
            ScrollView {
                VStack(spacing: 10) {
                    if !cards.isEmpty || !fine.answered.isEmpty {
                        Text("Open ones first, then newest first. A row keeps its buttons for as long as they still apply.")
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if let hub = app.hub {
                        ForEach(cards) { c in BellCardRow(card: c, store: store, hub: hub) }
                    }
                    ForEach(fine.answered) { a in BellFineRow(answered: a) }
                    if rows.isEmpty && earlier.isEmpty && cards.isEmpty {
                        MessageCard(icon: .bell, title: "No alerts",
                                    message: "State changes, errors and failure checks from your printers appear here, even if the app was closed.")
                    }
                    if let clearProblem {
                        Text(clearProblem).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("alertsClearProblem")
                            .uiProbe("alertsClearProblem")
                    }
                    ForEach(rows) { r in
                        VStack(alignment: .trailing, spacing: 6) {
                            Button { open(r) } label: { AlertRow(item: r, unread: alertsRead.isUnread(r)) }
                                .buttonStyle(.plain)
                                .accessibilityIdentifier("alert-\(r.id)")
                                .overlay(alignment: .topTrailing) { AlertRow.picture(r) }
                            BellStatus.pill(BellStatus.forLive(read: !alertsRead.isUnread(r)))
                            AlertRowActions(item: r, busy: clearing,
                                            onClear: { Task { await clearOne(r) } },
                                            onTryAgain: { Task { await store.refresh() } })
                        }
                    }
                    if !earlier.isEmpty {
                        Text("EARLIER").font(.ppMicro).foregroundStyle(Theme.muted)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(.top, rows.isEmpty ? 0 : 8)
                            .accessibilityAddTraits(.isHeader)
                        ForEach(earlier) { r in
                            Button { open(r) } label: { AlertRow(item: r, unread: false) }
                                .buttonStyle(.plain)
                                .accessibilityIdentifier("alert-\(r.id)")
                                .overlay(alignment: .topTrailing) { BellStatus.pill(BellStatus.forHistory(r)).padding(8) }
                        }
                    }
                }
                .padding(Theme.pad)
            }
            .navigationTitle("Alerts")
            // The shared sheet bar. CLEAR MEANS EVERYTHING ON THE SCREEN, "EARLIER" INCLUDED. It was disabled whenever the live
            // list was empty, so with six old rows listed and nothing current the button was grey and they could never be
            // removed.
            .ppSheetBar("Alerts", [
                AppTopBarItem(id: "clear", systemImage: "checkmark.circle", label: "Clear", accessibilityId: "clearAlerts",
                              isEnabled: !((rows.isEmpty && earlier.isEmpty) || clearing)) { Task { await clear(rows) } },
                AppTopBarItem(id: "close", systemImage: "xmark", label: "Close", accessibilityId: "Close") { dismiss() },
            ])
            // READ ON ARRIVAL, and again whenever a new one lands while the list is open.
            .task(id: rows.map(\.id)) {
                alertsRead.markRead(rows)
                app.refreshAlertBadge()
            }
            // THE MOMENT WE ASK FOR PERMISSION. The customer opened the bell and there is
            // something in it, which is the closest this screen gets to "chose an alert worth
            // having". An empty list asks nothing.
            .task {
                guard !rows.isEmpty else { return }
                await NotificationAuthorizer.requestIfNeeded(settings: app.settings)
            }
        }
    }

    private func open(_ item: AlertFeedItem) {
        app.showPrinter(item.printerId)
        dismiss()
    }

    /// Clear deletes the hub's stored alerts. The derived offline rows are not the hub's and stay
    /// until the printer answers again, so `forget` is told only what actually went away.
    private func clear(_ rows: [AlertFeedItem]) async {
        guard let hub = app.hub else { return }
        clearing = true
        clearProblem = nil
        for p in AlertFeed.printersToClear(store.printers) {
            do { try await hub.clearAlerts(printerId: p.id, scope: .all) }
            catch where !HubError.isCancellation(error) { clearProblem = ClearAlertsWords.failed(error) }
            catch {}
        }
        await store.refresh()
        // FORGET ONLY WHAT ACTUALLY WENT AWAY, AND ONLY AFTER THE REFRESH. `clearAlerts` is
        // `try?`: a hub that refused leaves the alerts in place, and forgetting their ids first
        // would bring them back as UNREAD and announce them a second time. Comparing against the
        // refreshed feed means a failed clear changes nothing at all.
        let survivors = Set(AlertFeed.items(printers: store.printers,
                                            droppedOffline: store.droppedOffline).map(\.id))
        alertsRead.forget(rows.filter { !$0.derived && !survivors.contains($0.id) }.map(\.id))
        clearing = false
    }

    /// The Clear on one row: that printer's live alerts, as the Needs-you row's Clear does (review C6).
    private func clearOne(_ item: AlertFeedItem) async {
        guard let hub = app.hub else { clearProblem = ClearAlertsWords.failed(HubError.notConfigured); return }
        clearing = true
        clearProblem = nil
        do { try await hub.clearAlerts(printerId: item.printerId, scope: .live) }
        catch where !HubError.isCancellation(error) { clearProblem = ClearAlertsWords.failed(error) }
        catch {}
        await store.refresh()
        let survivors = Set(AlertFeed.items(printers: store.printers, droppedOffline: store.droppedOffline).map(\.id))
        if !survivors.contains(item.id), !item.derived { alertsRead.forget([item.id]) }
        clearing = false
    }
}

/// The buttons under a live alert row whose advice names an action (`AlertCategory.rowActions`).
struct AlertRowActions: View {
    let item: AlertFeedItem
    var busy = false
    var onClear: () -> Void = {}
    var onTryAgain: () -> Void = {}

    var body: some View {
        let actions = item.recovered ? [] : item.category.rowActions
        if !actions.isEmpty {
            HStack(spacing: 10) {
                Spacer(minLength: 0)
                ForEach(actions, id: \.self) { a in
                    switch a {
                    case .clear:
                        Button("Dismiss", action: onClear).ppSecondary().disabled(busy)
                            .accessibilityIdentifier("alertClear-\(item.id)")
                            .uiProbe("alertClear-\(item.id)")
                    case .tryAgain:
                        Button("Try again", action: onTryAgain).ppSecondary()
                            .accessibilityIdentifier("alertTryAgain-\(item.id)")
                            .uiProbe("alertTryAgain-\(item.id)")
                    }
                }
            }
            .fixedSize(horizontal: false, vertical: true)
        }
    }
}

private struct AlertRow: View {
    let item: AlertFeedItem
    let unread: Bool

    private var tint: Color {
        if item.recovered { return Theme.muted }
        switch item.level {
        case .error: return Theme.danger
        case .warn: return Theme.external
        case .info: return Theme.warning
        }
    }

    private var headline: String { item.recovered ? "Resolved" : item.category.title }

    var body: some View {
        Card(padding: 12) {
            HStack(alignment: .top, spacing: 10) {
                ZStack {
                    Circle().fill(tint.opacity(0.16)).frame(width: 32, height: 32)
                    LineIcon(name: item.recovered ? .check : item.category.icon, size: 17, stroke: 1.9, color: tint)
                }
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Text(headline).font(.ppBodyMedium)
                            .foregroundStyle(item.recovered ? Theme.muted : Theme.text)
                        if unread {
                            Circle().fill(Theme.danger).frame(width: 7, height: 7)
                                .accessibilityLabel("Unread")
                        }
                        Spacer(minLength: 0)
                        Text(item.timeText()).font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    if let body = item.bodyText() {
                        Text(body).font(.ppBody).foregroundStyle(Theme.text)
                    }
                    HStack(spacing: 8) {
                        Text(item.printerName.uppercased()).font(.ppMicro).foregroundStyle(Theme.muted)
                        if let job = item.jobName, !job.isEmpty {
                            Text(job).font(.ppMicro).foregroundStyle(Theme.muted).lineLimit(1)
                        }
                    }
                    // A recovery has nothing to advise: there is nothing left to do.
                    if !item.recovered {
                        Text(item.category.advice).font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                }
                if NoticeCardRules.picture(item) != nil {
                    // Room for the thumbnail, which is drawn OVER this space by `AlertRow.picture` rather than inside the row's
                    // button: inside, its tap would open the printer instead of the picture, and VoiceOver could not reach it.
                    Color.clear.frame(width: NoticeCardRules.thumbnailSide, height: NoticeCardRules.thumbnailSide)
                        .accessibilityHidden(true)
                }
                LineIcon(name: .chevron, size: 14, stroke: 1.7, color: Theme.muted).padding(.top, 8)
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityLabel(item.recovered
                                ? "Resolved. \(item.printerName). \(item.text)"
                                : "\(unread ? "Unread. " : "")\(item.category.title). \(item.printerName). \(item.text) \(item.category.advice)")
        .accessibilityHint("Opens \(item.printerName)")
    }
}

extension AlertRow {
    /// The row's picture, laid over the space `AlertRow` keeps for it: the card's 12 pt padding, then the chevron (14 pt) and
    /// the 10 pt gap before it. Empty when the row has no picture.
    @ViewBuilder static func picture(_ item: AlertFeedItem) -> some View {
        if let url = NoticeCardRules.picture(item) {
            NoticeThumbnail(url: url, label: NoticeCardRules.pictureLabel(printerName: item.printerName), id: item.id,
                            title: item.printerName)
                .padding(.top, 12).padding(.trailing, 12 + 14 + 10)
        }
    }
}

/// SEEN IS NOT FIXED (phone-19). A row says which of four it is: Open (a card with its buttons), It's fine (you said so),
/// Seen, not fixed (you have read it and the printer still reports it), Fixed (the printer reports the cause has gone).
enum BellStatus: Equatable {
    case open, itsFine, seenNotFixed, unread, fixed, cleared

    var words: String {
        switch self {
        case .open: return "Open"
        case .itsFine: return "It’s fine"
        case .seenNotFixed: return "Seen, not fixed"
        case .unread: return "New"
        case .fixed: return "Fixed"
        case .cleared: return "Cleared"
        }
    }

    /// A live alert (the printer still reports it).
    static func forLive(read: Bool) -> BellStatus { read ? .seenNotFixed : .unread }

    /// A history row: Fixed when the printer stopped reporting it; Cleared when it was put away by hand.
    static func forHistory(_ r: AlertFeedItem) -> BellStatus { r.recovered ? .fixed : .cleared }

    /// True when the hub has an open card for this live alert, so the bell draws the card (with its buttons) instead.
    static func coveredByCard(_ r: AlertFeedItem, cards: [OverviewCard]) -> Bool {
        cards.contains { c in c.printerId == r.printerId && c.alertId.map { "\(r.printerId)|\($0)" == r.id } == true }
    }

    @ViewBuilder static func pill(_ s: BellStatus) -> some View {
        switch s {
        case .open: RDPill(text: s.words, tone: .warn, dot: false)
        case .seenNotFixed: RDPill(text: s.words, tone: .warn, dot: false)
        case .unread: RDPill(text: s.words, tone: .blue, dot: false)
        case .fixed: RDPill(text: s.words, tone: .ok, dot: false)
        case .itsFine, .cleared: RDPill(text: s.words, tone: .grey, dot: false)
        }
    }
}

/// An open card in the bell: its words, its time, an "Open" pill, and the card's own buttons.
private struct BellCardRow: View {
    let card: OverviewCard
    let store: HubStore
    let hub: HubAPI

    var body: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(alignment: .top, spacing: 8) {
                    if let url = NoticeCardRules.picture(card) {
                        NoticeThumbnail(url: url, label: NoticeCardRules.pictureLabel(printerName: card.printerName),
                                        id: card.id, title: card.printerName, place: "card")
                    }
                    Text(card.title).font(.pp(.semibold, 15, relativeTo: .headline)).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 6)
                    BellStatus.pill(.open)
                }
                let when = card.at.map { Format.relative($0) }
                let line = [when, card.body].compactMap { $0 }.joined(separator: " · ")
                if !line.isEmpty {
                    Text(line).font(.pp(.medium, 12.5, relativeTo: .caption)).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                ActionCardView(card: card, style: .bell, store: store, hub: hub)
            }
        }
        // The same edge as the card on Printers: amber for "check" or "paused", red for a fault. Severity colours the row;
        // the buttons keep their own tiers.
        .overlay(alignment: .leading) {
            UnevenRoundedRectangle(topLeadingRadius: Theme.cardRadius, bottomLeadingRadius: Theme.cardRadius, style: .continuous)
                .fill(card.isFault ? Theme.danger : RD.warnMark).frame(width: 5)
        }
        // `.contain` keeps the card a container: without it the card's id was stamped on every child, overwriting each
        // button's own `cardButton-<action>` (found by the UX sweep).
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("bellCard-\(card.id)")
        .uiProbe("bellCard-\(card.kind)")
    }
}

/// What the bell row says about an answer given on this phone. "I've dried it" (the AMS damp card, wave 3) is DONE, not a
/// dismissal: saying "You dismissed this" about it would be untrue. Pure.
enum FineWords {
    static func isDone(_ said: String) -> Bool { said.hasPrefix("I've") || said.hasPrefix("I’ve") || said == "Done" }
    static func pill(_ said: String) -> String {
        if said == "It's fine" { return "It’s fine" }
        return isDone(said) ? "Done" : "Dismissed"
    }
    static func line(_ said: String) -> String {
        if said == "It's fine" { return "You said it’s fine. That check is off for this print only." }
        return isDone(said) ? "You marked this done." : "You dismissed this."
    }
}

/// "It's fine" / "Dismiss" answered on this phone: Undo shows it again (while the printer still reports it), Look again
/// opens the printer.
private struct BellFineRow: View {
    let answered: FineUndo.Answered
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @ObservedObject private var fine = FineUndo.shared
    @State private var undoing = false

    var body: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(alignment: .top, spacing: 8) {
                    Text(answered.title).font(.pp(.semibold, 15, relativeTo: .headline)).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 6)
                    RDPill(text: FineWords.pill(answered.said), tone: .grey, dot: false)
                }
                Text("\(Format.clock(answered.at)) · " + FineWords.line(answered.said))
                    .font(.pp(.medium, 12.5, relativeTo: .caption)).foregroundStyle(Theme.muted)
                    .fixedSize(horizontal: false, vertical: true)
                if let note = answered.note {
                    Text(note).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                }
                HStack(spacing: 8) {
                    Button(undoing ? "Undoing…" : "Undo") {
                        undoing = true
                        Task {
                            await fine.undo(cardId: answered.cardId, hub: { [weak store] in store?.hub },
                                            after: { [weak store] in await store?.refresh() })
                            undoing = false
                        }
                    }
                    .rdButton(.sec, .sm).disabled(undoing).accessibilityIdentifier("bellUndo")
                    Button("Look again") { app.showPrinter(answered.printerId) }.rdButton(.sec, .sm)
                        .accessibilityIdentifier("bellLookAgain")
                }
            }
        }
        .uiProbe("bellAnswered")
    }
}
