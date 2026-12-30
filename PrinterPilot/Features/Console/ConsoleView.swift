import ClaudeTabUI
import SwiftUI
import Combine

/// One printer's console session: sends through the hub's state-bound executor and logs the
/// printer's actual reply (the old console hid it).
@MainActor
final class ConsoleModel: ObservableObject {
    @Published private(set) var entries: [ConsoleEntry] = []
    /// The printer's OWN console (hub `GET /console`), polled while the console is open, so replies to commands sent from
    /// anywhere -- the touchscreen, a macro, Mainsail -- appear too. Nil until the hub has answered; stays nil on a printer
    /// that keeps no log (a Bambu), and then the screen shows only what was sent from here.
    @Published private(set) var printerLog: [ConsoleLog.Entry]?
    /// What the printer answers to, for autocomplete.
    @Published private(set) var catalog: CommandCatalog?
    /// Lines sent from this phone to this printer, newest first.
    @Published private(set) var history: [String] = []
    let commands: PrinterCommandModel
    private var bag = Set<AnyCancellable>()
    private var historyStore: ConsoleHistory?

    static let quickCommands: [(label: String, line: String, asksFirst: Bool)] = [
        ("G28", "G28", false), ("M220 S100", "M220 S100", false), ("M112", "M112", true),
        ("STATUS", "STATUS", false), ("GET_POSITION", "GET_POSITION", false),
        ("QUERY_ENDSTOPS", "QUERY_ENDSTOPS", false), ("FIRMWARE_RESTART", "FIRMWARE_RESTART", true),
    ]

    init(commands: PrinterCommandModel) {
        self.commands = commands
        commands.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }.store(in: &bag)
        commands.$lastResult.compactMap { $0 }.sink { [weak self] r in
            let line: String = { if case .string(let s)? = r.request.args["line"] { return s }; return r.request.action }()
            self?.entries.append(ConsoleEntry(at: Date(), command: line,
                                              response: r.error ?? r.response ?? "ok", isError: r.error != nil))
        }.store(in: &bag)
    }

    func send(_ line: String) async {
        let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        if var h = historyStore { h.push(trimmed); historyStore = h; history = h.lines }
        await commands.run("gcode", args: ["line": .string(trimmed)])
    }

    func clear() { entries.removeAll(); clearedAt = Date().timeIntervalSince1970 }
    /// "Clear" hides the printer's log up to now as well; it does not delete anything on the printer.
    private(set) var clearedAt: Double = 0

    /// What the screen lists: the printer's own log when there is one (plus anything refused or failed here, which never
    /// reached the printer and so is not in its log), otherwise what was sent from here.
    var shown: [ConsoleEntry] {
        guard let log = printerLog else { return entries }
        let fromPrinter = log.filter { $0.time > clearedAt }.map {
            ConsoleEntry(at: $0.date, command: $0.isCommand ? $0.message : "", response: $0.isCommand ? "" : $0.message, isError: $0.message.hasPrefix("!!"))
        }
        return (fromPrinter + entries.filter(\.isError)).sorted { $0.at < $1.at }
    }

    func start(hub: HubAPI, printerId: String, defaults: UserDefaults = .standard) async {
        let h = ConsoleHistory(printerId: printerId, defaults: defaults)
        historyStore = h
        history = h.lines
        catalog = try? await hub.commandCatalog(printerId: printerId)
        while !Task.isCancelled {
            if let log = try? await hub.consoleLog(printerId: printerId, count: 150) { printerLog = log.entries }
            try? await Task.sleep(nanoseconds: 2_000_000_000)
        }
    }
}

/// The last lines sent from this phone to one printer, newest first, kept on the phone.
struct ConsoleHistory {
    static let cap = 20
    let key: String
    let defaults: UserDefaults
    private(set) var lines: [String]

    init(printerId: String, defaults: UserDefaults = .standard) {
        key = "consoleHistory.\(printerId)"
        self.defaults = defaults
        lines = defaults.stringArray(forKey: key) ?? []
    }

    mutating func push(_ line: String) {
        lines.removeAll { $0 == line }
        lines.insert(line, at: 0)
        if lines.count > Self.cap { lines.removeLast(lines.count - Self.cap) }
        defaults.set(lines, forKey: key)
    }
}

struct ConsoleView: View {
    let initialPrinterId: String
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @Environment(\.dismiss) private var dismiss
    @State private var printerId: String

    init(printerId: String) { initialPrinterId = printerId; _printerId = State(initialValue: printerId) }

    private var choices: [Printer] { store.printers.filter { $0.can("gcode_console") && !$0.isOffline } }

    var body: some View {
        NavigationStack {
            VStack(spacing: 10) {
                if choices.count > 1 {
                    AppSegmentedPicker("Printer", selection: $printerId) {
                        ForEach(choices) { Text($0.name).tag($0.id) }
                    }.padding(.horizontal, Theme.pad)
                }
                if let hub = app.hub, let p = store.printer(id: printerId) {
                    ConsoleSession(printer: p, hub: hub, store: store).id(printerId)
                }
            }
            .navigationTitle("Console")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarLeading) { Button(role: .close) { dismiss() } } }
        }
    }
}

private struct ConsoleSession: View {
    let printer: Printer
    @StateObject private var model: ConsoleModel
    @State private var text = ""
    @FocusState private var focused: Bool

    private let hub: HubAPI

    init(printer: Printer, hub: HubAPI, store: HubStore) {
        self.printer = printer
        self.hub = hub
        let id = printer.id
        _model = StateObject(wrappedValue: ConsoleModel(commands: PrinterCommandModel(
            hub: hub, hubProvider: { [weak store] in store?.hub }, printerId: id,
            printerProvider: { [weak store] in store?.printer(id: id) },
            onChanged: { [weak store] in await store?.reload(id: id) })))
    }

    var body: some View {
        VStack(spacing: 10) {
            HStack(spacing: 8) {
                LineIcon(name: .shield, size: 16, stroke: 1.9, color: Theme.warning)
                Text("Commands go through the hub's safety checks. Anything off the printer's safe list during a print asks you first.")
                    .font(.ppCaption).foregroundStyle(Theme.darkGrey)
            }
            .padding(10)
            .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Theme.warning.opacity(0.14)))
            .padding(.horizontal, Theme.pad)

            HStack {
                StatusChip(state: printer.state)
                Spacer()
                Button("Clear") { model.clear() }.font(.ppCaptionSemi).foregroundStyle(Theme.muted)
            }
            .padding(.horizontal, Theme.pad)

            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 8) {
                        if model.shown.isEmpty {
                            Text("Type a command, or tap a quick button.").font(.ppBody).foregroundStyle(Theme.muted).padding(.top, 20)
                        }
                        ForEach(model.shown) { e in
                            VStack(alignment: .leading, spacing: 2) {
                                HStack(spacing: 6) {
                                    Text(e.at.formatted(date: .omitted, time: .standard)).font(.system(size: 10, design: .monospaced)).foregroundStyle(Theme.muted)
                                    if !e.command.isEmpty {
                                        Text("> \(e.command)").font(.system(size: 13, weight: .semibold, design: .monospaced)).foregroundStyle(Theme.text)
                                    }
                                    Spacer()
                                    if !e.command.isEmpty || e.isError {
                                        LineIcon(name: e.isError ? .x : .check, size: 12, stroke: 2.2, color: e.isError ? Theme.danger : Theme.success)
                                    }
                                }
                                if !e.response.isEmpty {
                                    Text(e.response).font(.system(size: 12, design: .monospaced))
                                        .foregroundStyle(e.isError ? Theme.danger : Theme.darkGrey)
                                        .textSelection(.enabled)
                                }
                            }
                            .id(e.id)
                            .padding(10)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Theme.surface))
                        }
                    }
                    .padding(.horizontal, Theme.pad)
                }
                .onChange(of: model.shown.count) { _, _ in
                    if let last = model.shown.last { withAnimation { proxy.scrollTo(last.id, anchor: .bottom) } }
                }
            }

            // AUTOCOMPLETE while typing the command word; RECENT lines when the field is empty; the quick buttons after them.
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    let suggestions = PanelLogic.suggestions(for: text, in: model.catalog)
                    ForEach(suggestions, id: \.self) { name in
                        Button { text = name + " " } label: {
                            Text(name).font(.system(size: 12, weight: .semibold, design: .monospaced)).foregroundStyle(Theme.markStrong)
                        }
                        .ppControl().accessibilityIdentifier("suggest-\(name)")
                    }
                    if text.isEmpty {
                        ForEach(model.history.prefix(6), id: \.self) { line in
                            Button { text = line } label: {
                                HStack(spacing: 4) {
                                    LineIcon(name: .history, size: 11, stroke: 2, color: Theme.muted)
                                    Text(line).font(.system(size: 12, design: .monospaced)).foregroundStyle(Theme.text).lineLimit(1)
                                }
                            }
                            .ppControl().accessibilityIdentifier("recent-\(line)")
                        }
                    }
                    ForEach(suggestions.isEmpty ? ConsoleModel.quickCommands : [], id: \.label) { q in
                        Button { Task { await model.send(q.line) } } label: {
                            Text(q.label).font(.system(size: 12, weight: .semibold, design: .monospaced))
                                .foregroundStyle(q.asksFirst ? Theme.danger : Theme.text)
                        }
                        .ppControl()
                        .accessibilityIdentifier("quick-\(q.label)")
                    }
                }
                .padding(.horizontal, Theme.pad)
            }

            HStack(spacing: 8) {
                TextField("G-code or macro", text: $text)
                    .font(.system(size: 15, design: .monospaced))
                    .textInputAutocapitalization(.characters).autocorrectionDisabled()
                    .focused($focused)
                    .padding(.horizontal, 14).padding(.vertical, 11)
                    .background(Capsule().fill(Theme.chartSurface))
                    .onSubmit(send)
                    .accessibilityIdentifier("consoleField")
                Button(action: send) {
                    LineIcon(name: .chevron, size: 20, stroke: 2, color: .white)
                        .frame(width: 44, height: 44)
                }
                .buttonStyle(.glassProminent).tint(Theme.mark).buttonBorderShape(.circle)
                .accessibilityLabel("Send")
                .accessibilityIdentifier("consoleSend")
            }
            .padding(.horizontal, Theme.pad).padding(.bottom, 8)
        }
        .task(id: printer.id) { await model.start(hub: hub, printerId: printer.id) }
        .sheet(item: Binding(get: { model.commands.pending }, set: { model.commands.pending = $0 })) { approval in
            ApprovalCardView(approval: approval, printerName: printer.name,
                             onApprove: { Task { await model.commands.approve() } },
                             onDecline: { model.commands.decline() })
                .presentationDetents([.fraction(0.82), .large])
        }
    }

    private func send() {
        let line = text
        text = ""
        Task { await model.send(line) }
    }
}
