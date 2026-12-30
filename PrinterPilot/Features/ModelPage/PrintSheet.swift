import SwiftUI

/// THE PRINT SHEET (redesign, phone-10): ONE pattern. Two radio choices for THIS
/// printer (print now, or add to its queue), a separate link for a different printer (which goes back to Settings, because a file
/// is sliced for one printer and its colours), and the plate check, ticked while looking at the live camera. Start stays grey until
/// it is ticked.
///
/// IT SENDS NOTHING NEW. Both choices go through the queue the app has always used: the sliced file is added to this printer's
/// queue (`POST /v1/queue`), and "Print now" then presses that row's Start (`POST /v1/queue/{id}/start`). Every hub rule stays
/// where it is: the 50° bed floor refuses a cold file there, a full printer and an offline one say so in the hub's words, and a
/// tray printer opens its tray screen exactly as it does from Jobs.
struct PrintSheet: View {
    @ObservedObject var model: ModelPageModel
    let onDifferentPrinter: () -> Void
    @EnvironmentObject private var queue: QueueModel
    @EnvironmentObject private var store: HubStore
    @Environment(\.dismiss) private var dismiss

    @State private var choice: PrintSheetLogic.Choice = .now
    @State private var plateClear = false
    @State private var sending = false
    @State private var entryId: String?
    @State private var problem: String?
    @State private var done: String?

    private var printer: Printer? { model.printer }
    private var short: String { printer.map { PrinterShortName.of($0.name) } ?? "printer" }
    private var waiting: Int { queue.entries.filter { ($0.targetPrinter ?? $0.preparedFor?.printerId) == model.state.printerId }.count }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Print \(PrintName.of(file: model.request.name).title)").font(.pp(.bold, 22)).foregroundStyle(Theme.text)
                            .fixedSize(horizontal: false, vertical: true)
                        Text(PrintSheetLogic.summary(copies: model.state.copies, seconds: model.slice.job?.result?.predictedTimeS, now: Date()))
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    SheetLabel(text: "When, on the \(printer?.name ?? "printer")")
                    Card(padding: 0) {
                        VStack(spacing: 0) {
                            radio(.now, title: "Print now", detail: nowDetail, badge: readyBadge)
                            Divider().padding(.leading, 60)
                            radio(.queue, title: "Add to the \(short)\u{2019}s queue",
                                  detail: "Starts when you say · \(waiting) waiting", badge: nil)
                        }
                    }
                    Button(action: onDifferentPrinter) {
                        VStack(alignment: .leading, spacing: 4) {
                            HStack {
                                Text("Print on a different printer instead").font(.pp(.semibold, 15)).foregroundStyle(Theme.markStrong)
                                Spacer()
                                LineIcon(name: .chevron, size: 13, stroke: 2, color: Theme.markStrong)
                            }
                            Text(PrintSheetLogic.otherPrintersLine(others: store.printers.filter { $0.id != model.state.printerId }.map(\.name)))
                                .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(.horizontal, 4)
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("printDifferentPrinter")
                    SheetLabel(text: "Before it starts")
                    plateCheck
                    if let problem {
                        Text(problem).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("printProblem")
                    }
                    if let line = transferLine {
                        Text(line).font(.ppCaptionSemi).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("printTransfer")
                    }
                    if let done {
                        Text(done).font(.ppCaptionSemi).foregroundStyle(Theme.success).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("printDone")
                    }
                }
                .padding(.horizontal, Theme.pad).padding(.bottom, 12)
            }
            .safeAreaInset(edge: .bottom) { startBar }
            .ppScreen()
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) { Button(role: .close) { dismiss() }.accessibilityLabel("Close") }
            }
        }
        .presentationDetents([.large])
        .sheet(item: $queue.trayAsk) { ask in
            ColourMapSheet(trayTools: ask.tools, trays: ask.trays, fileName: model.request.name, picture: .queued(ask.entryId)) { trays, mismatch in
                await queue.startMapped(ask, trays: trays, allowColourMismatch: mismatch)
            }
        }
    }

    // MARK: Pieces

    private var nowDetail: String {
        var parts: [String] = [printer.map { PrintSheetLogic.stateWord($0) } ?? "Not known"]
        let colours = model.choices.compactMap { c -> String? in
            guard let l = model.loadedFilament(c.slot), let name = ModelPageLogic.colourName(c.colour) else { return nil }
            return "\(name) on \(l.place.prefix(1).lowercased() + l.place.dropFirst())"
        }
        if !colours.isEmpty && model.choices.count > 1 { parts.append(colours.joined(separator: ", ")) }
        return parts.joined(separator: " · ")
    }

    private var readyBadge: (String, Color)? {
        guard let p = printer else { return nil }
        return PrintSheetLogic.canPrintNow(p) ? ("Ready", Theme.success) : (PrintSheetLogic.stateWord(p), Theme.warning)
    }

    private func radio(_ c: PrintSheetLogic.Choice, title: String, detail: String, badge: (String, Color)?) -> some View {
        Button { choice = c } label: {
            HStack(alignment: .top, spacing: 14) {
                ZStack {
                    Circle().strokeBorder(choice == c ? Theme.markStrong : Theme.muted.opacity(0.4), lineWidth: 2).frame(width: 24, height: 24)
                    if choice == c { Circle().fill(Theme.markStrong).frame(width: 13, height: 13) }
                }
                .padding(.top, 2)
                VStack(alignment: .leading, spacing: 3) {
                    Text(title).font(.pp(.semibold, 16)).foregroundStyle(Theme.text)
                    Text(detail).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 6)
                if let (word, colour) = badge {
                    Text(word).font(.ppCaptionSemi).foregroundStyle(colour)
                        .padding(.horizontal, 10).padding(.vertical, 6)
                        .background(Capsule().fill(colour.opacity(0.14)))
                }
            }
            .padding(14)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(choice == c ? .isSelected : [])
        .accessibilityIdentifier("printChoice-\(c.rawValue)")
    }

    private var plateCheck: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .top, spacing: 12) {
                    Group {
                        if let cam = printer?.cameras.first {
                            LiveCameraView(camera: cam, active: true, showsLiveBadge: true, opens: true)
                        } else {
                            Theme.chartSurface.overlay(Text("No camera").font(.ppCaption).foregroundStyle(Theme.muted))
                        }
                    }
                    .frame(width: 128, height: 84)
                    .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Is the \(short)\u{2019}s plate clear?").font(.pp(.semibold, 15)).foregroundStyle(Theme.text)
                        Text(printer?.cameras.isEmpty == false
                             ? "Look at the live picture. You decide, not the camera."
                             : "This printer has no camera. Look at the plate yourself.")
                            .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                }
                Divider()
                Button { plateClear.toggle() } label: {
                    HStack(spacing: 12) {
                        RoundedRectangle(cornerRadius: 7, style: .continuous)
                            .fill(plateClear ? Theme.success : Color.clear)
                            .overlay(RoundedRectangle(cornerRadius: 7, style: .continuous)
                                .strokeBorder(plateClear ? Theme.success : Theme.muted.opacity(0.5), lineWidth: 2))
                            .overlay { if plateClear { LineIcon(name: .check, size: 16, stroke: 2.6, color: .white) } }
                            .frame(width: 26, height: 26)
                        Text("I can see the plate is clear").font(.pp(.semibold, 15)).foregroundStyle(Theme.text)
                        Spacer()
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(plateClear ? .isSelected : [])
                .accessibilityIdentifier("printPlateClear")
            }
        }
    }

    private var startBar: some View {
        let title = PrintSheetLogic.startTitle(choice, printer: printer?.name ?? "printer", sending: sending)
        let enabled = PrintSheetLogic.startEnabled(choice: choice, plateClear: plateClear, sending: sending, finished: done != nil,
                                                   printerReady: printer.map(PrintSheetLogic.canPrintNow) ?? false,
                                                   hasFile: model.printable)
        return VStack(spacing: 6) {
            Button(title) { Task { await go() } }
                .ppPrimary()
                .disabled(!enabled)
                .opacity(enabled ? 1 : 0.5)
                .accessibilityIdentifier("printStart")
                .uiProbe(enabled ? "printStartOn" : "printStartOff")
            Text(PrintSheetLogic.startHint(choice: choice, plateClear: plateClear, printerReady: printer.map(PrintSheetLogic.canPrintNow) ?? false,
                                           printer: short))
                .font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
        }
        .padding(.horizontal, Theme.pad).padding(.top, 8).padding(.bottom, 4)
        .background(Theme.bg.opacity(0.96).ignoresSafeArea(edges: .bottom))
    }

    private var transferLine: String? {
        guard let id = entryId, let t = queue.transfers[id] ?? queue.entries.first(where: { $0.id == id })?.transfer else { return nil }
        let words = QueueText.transfer(t)
        return words.isEmpty ? nil : words
    }

    // MARK: Acting

    /// Adds the sliced file to THIS printer's queue, then (for "Print now") presses that row's Start. Through the queue, always.
    private func go() async {
        // RE-CHECKED AT THE TAP: the printer may have reported other filament, a setting may have changed, since the sheet opened.
        guard model.printable else {
            problem = "The printer or the settings changed since this was sliced, so it was not sent. Close this and check the page."
            return
        }
        guard !sending, done == nil, let pid = model.state.printerId, let path = model.slice.job?.result?.gcodePath else { return }
        sending = true
        defer { sending = false }
        problem = nil
        let id: String
        if let existing = entryId { id = existing } else {
            guard let e = await queue.add(AddToQueueRequest(adaptJob: nil, printer: pid, name: model.slice.displayName, path: path,
                                                            preparedFor: pid)) else {
                problem = queue.notice ?? "The file was not added. Try again."
                return
            }
            entryId = e.id
            id = e.id
        }
        guard choice == .now else {
            done = "It is in the \(short)\u{2019}s queue and nothing has started. If the printer takes files ahead of time, it is copied there first; Jobs shows when it is there."
            return
        }
        await queue.start(id, on: pid)
        if let why = queue.startProblems[id] { problem = why; return }
        if queue.trayAsk != nil { return }
        done = "Sent to the \(short). Jobs shows it from here."
    }
}

/// The print sheet's words and rules, pure so they are pinned.
enum PrintSheetLogic {
    enum Choice: String { case now, queue }

    static func canPrintNow(_ p: Printer) -> Bool { !p.isOffline && p.state.isIdle }

    static func stateWord(_ p: Printer) -> String { p.isOffline ? "Not answering" : p.state.label }

    /// "2 copies · 3 h 12 m · finishes about 00:55".
    static func summary(copies: Int?, seconds: Int?, now: Date, calendar: Calendar = .current) -> String {
        var parts: [String] = []
        let n = copies ?? 1
        parts.append(n == 1 ? "1 copy" : "\(n) copies")
        if let s = seconds {
            parts.append(Format.duration(TimeInterval(s)))
            let at = now.addingTimeInterval(TimeInterval(s))
            parts.append("finishes about \(FinishWords.text(at, now: now, calendar: calendar) ?? Format.clock(at, calendar: calendar))")
        }
        return parts.joined(separator: " · ")
    }

    /// "SV08 Max or H3C. It goes back to Settings to be sliced for that printer and its colours."
    static func otherPrintersLine(others: [String]) -> String {
        let names = others.map(PrinterShortName.of)
        let list: String
        switch names.count {
        case 0: return "There is no other printer to choose. Add one in Settings."
        case 1: list = names[0]
        default: list = names.dropLast().joined(separator: ", ") + " or " + names.last!
        }
        return "\(list). It goes back to Settings to be sliced for that printer and its colours."
    }

    static func startTitle(_ c: Choice, printer: String, sending: Bool) -> String {
        if sending { return "Sending…" }
        return c == .now ? "Start printing on \(printer)" : "Add to the queue"
    }

    /// START IS GREY UNTIL THE PLATE BOX IS TICKED, whichever choice: a queued job still starts on this printer's plate.
    /// `hasFile` is the page's `printable`: a current slice, made for the printer and colours he confirmed, bed 50° or more.
    static func startEnabled(choice: Choice, plateClear: Bool, sending: Bool, finished: Bool, printerReady: Bool, hasFile: Bool) -> Bool {
        guard hasFile, plateClear, !sending, !finished else { return false }
        return choice == .queue || printerReady
    }

    static func startHint(choice: Choice, plateClear: Bool, printerReady: Bool, printer: String) -> String {
        if !plateClear { return "Start stays grey until the plate box is ticked" }
        if choice == .now && !printerReady { return "The \(printer) is busy. Add it to its queue instead, or wait until it is free." }
        return choice == .now ? "Starts as soon as the file is on the printer" : "Nothing starts until you press Print in Jobs"
    }
}

/// The small grey capital label over a group, as drawn ("WHEN, ON THE SNAPMAKER U1").
struct SheetLabel: View {
    let text: String
    var body: some View {
        Text(text.uppercased()).font(.pp(.semibold, 12)).tracking(1.1).foregroundStyle(Theme.muted)
            .padding(.horizontal, 4).padding(.top, 6)
            .accessibilityAddTraits(.isHeader)
    }
}
