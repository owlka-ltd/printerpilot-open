import SwiftUI

/// WHAT THIS PRINTER'S OWN SETTINGS SAY IT DID.
///
/// A recovery print on the SV08 Max homed Z in the middle of the print, and the only way to know why was to read the printer's macros. This
/// screen is that, from the phone: the macros with their full text, the config files, and a box to ask "why did it do that?" that answers
/// from the macros the hub actually read and says which ones.
///
/// READ-ONLY. Nothing here changes the printer. A value is hidden only when its option is NAMED like a password or key and has
/// a value; the screen always says which options by name, and one switch shows them anyway. The maker's open-source firmware is
/// offered but never downloaded until the customer taps for a specific file.
@MainActor
final class PrinterSourceModel: ObservableObject {
    @Published private(set) var macros: PrinterMacros?
    @Published private(set) var macrosProblem: String?
    @Published private(set) var files: [PrinterConfigFileInfo] = []
    @Published private(set) var vendor: VendorSourceList?
    @Published private(set) var loaded = false
    @Published private(set) var fetching = false
    @Published private(set) var fetchProblem: String?
    @Published private(set) var fetched: [VendorSourceFile] = []
    @Published var vendorPath = ""
    /// DISPLAY ONLY. Seeing your own password on your own screen and handing it to the assistant are different decisions, so they
    /// are different switches. This one never sends anything to the assistant.
    @Published private(set) var includeSecrets = false
    /// The separate, explicit choice to let the assistant see the values. Off by default, off whenever display is off, and the
    /// model dies with the screen (a new visit starts with both off).
    @Published private(set) var shareSecretsWithAssistant = false

    let printerId: String
    private let hub: () -> HubAPI?
    init(printerId: String, hub: @escaping () -> HubAPI?) { self.printerId = printerId; self.hub = hub }

    func load() async {
        defer { loaded = true }
        guard let h = hub() else { macrosProblem = "Connect your Mac first."; return }
        do { macros = try await h.printerMacros(printerId: printerId, includeSecrets: includeSecrets); macrosProblem = nil }
        catch { macros = nil; macrosProblem = Self.words(error) }
        files = ((try? await h.printerConfigFiles(printerId: printerId))?.files) ?? []
        vendor = try? await h.vendorSource(printerId: printerId)
    }

    /// Showing hidden values is the customer's choice, and re-reads so the screen never shows a stale mix.
    func setIncludeSecrets(_ on: Bool) async {
        includeSecrets = on
        if !on { shareSecretsWithAssistant = false }          // hiding again withdraws the assistant's permission too
        guard let h = hub() else { return }
        do { macros = try await h.printerMacros(printerId: printerId, includeSecrets: on); macrosProblem = nil }
        catch { macrosProblem = Self.words(error) }
    }

    func setShareSecretsWithAssistant(_ on: Bool) { shareSecretsWithAssistant = on && includeSecrets }

    /// The customer allowed this one file. Nothing else is downloaded.
    func fetchFile(repo: VendorRepo) async {
        let path = vendorPath.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !path.isEmpty, !fetching else { return }
        guard let h = hub() else { fetchProblem = "Connect your Mac first."; return }
        fetching = true; fetchProblem = nil
        defer { fetching = false }
        do {
            let f = try await h.fetchVendorSource(printerId: printerId, repo: repo.id, path: path)
            fetched.removeAll { $0.repo == f.repo && $0.path == f.path }
            fetched.append(f)
            vendorPath = ""
            vendor = try? await h.vendorSource(printerId: printerId)
        } catch { fetchProblem = Self.words(error) }
    }

    /// Files the assistant may read: those already downloaded, named so the answer can cite repository, path and revision.
    var downloadedRefs: [VendorSourceRef] {
        var seen = Set<VendorSourceRef>()
        var out: [VendorSourceRef] = []
        for r in (vendor?.downloaded ?? []).map({ VendorSourceRef(repo: $0.repo, path: $0.path) })
            + fetched.map({ VendorSourceRef(repo: $0.repo, path: $0.path) }) where seen.insert(r).inserted { out.append(r) }
        return out
    }

    var askSubject: AskWhySubject { .printer(id: printerId, source: downloadedRefs, includeSecrets: shareSecretsWithAssistant) }

    static func words(_ error: Error) -> String { (error as? HubError)?.message ?? error.localizedDescription }
}

struct PrinterSourceScreen: View {
    let printerId: String
    let printerName: String
    @EnvironmentObject private var app: AppModel
    @StateObject private var model: PrinterSourceModel

    init(printerId: String, printerName: String, hub: @escaping () -> HubAPI?) {
        self.printerId = printerId
        self.printerName = printerName
        _model = StateObject(wrappedValue: PrinterSourceModel(printerId: printerId, hub: hub))
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                if !model.loaded {
                    ProgressView().tint(Theme.mark).frame(maxWidth: .infinity).padding(.top, 60)
                } else if model.macros == nil {
                    MessageCard(icon: .terminal, title: "This printer can't show that",
                                message: model.macrosProblem ?? "\(printerName) has no macros the hub can read.")
                        .accessibilityIdentifier("printerSourceNone")
                } else {
                    AskWhyCard(subject: model.askSubject, hub: { [weak app] in app?.hub },
                               title: "Ask why it did something",
                               suggestions: ["Why did it home Z when I resumed?", "What does my pause macro do?"])
                        .id("\(model.shareSecretsWithAssistant)-\(model.downloadedRefs.count)")
                    macrosCard
                    filesCard
                    vendorCard
                }
            }
            .padding(Theme.pad)
        }
        .ppScreen()
        .navigationTitle("Macros and settings")
        .navigationBarTitleDisplayMode(.inline)
        .task { await model.load() }
    }

    @ViewBuilder private var macrosCard: some View {
        if let m = model.macros {
            Card(padding: 4) {
                VStack(alignment: .leading, spacing: 0) {
                    Text("Macros on \(printerName) (\(m.count))").font(.ppHeadline).foregroundStyle(Theme.text).padding(12)
                    ForEach(m.macros) { macro in
                        NavigationLink { MacroDetailView(macro: macro) } label: {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(macro.name).font(.system(.callout, design: .monospaced)).foregroundStyle(Theme.text)
                                if let d = macro.description ?? macro.renamedFrom.map({ "Replaces Klipper's \($0)" }) {
                                    Text(d).font(.ppCaption).foregroundStyle(Theme.muted)
                                }
                            }
                            .frame(maxWidth: .infinity, alignment: .leading).padding(12).contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("macroRow-\(macro.name)")
                    }
                }
            }
            if let note = m.note {
                Text(note).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("hiddenNote")
            }
            Toggle("Show passwords and keys too", isOn: Binding(get: { model.includeSecrets },
                                                                set: { v in Task { await model.setIncludeSecrets(v) } }))
                .font(.ppCaption).tint(Theme.mark).accessibilityIdentifier("includeSecretsToggle")
            Text("This only shows them on this screen. The assistant does not see them.")
                .font(.ppCaption).foregroundStyle(Theme.muted)
            if model.includeSecrets {
                Toggle("Let the assistant see them too", isOn: Binding(get: { model.shareSecretsWithAssistant },
                                                                       set: { model.setShareSecretsWithAssistant($0) }))
                    .font(.ppCaption).tint(Theme.danger).accessibilityIdentifier("shareSecretsToggle")
                Text(model.shareSecretsWithAssistant ? "The assistant will be sent these values with your next question, and it runs in the cloud."
                                                     : "Off: your questions are answered with the values still hidden.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    @ViewBuilder private var filesCard: some View {
        let readable = model.files.filter { $0.readable }
        if !readable.isEmpty {
            Card(padding: 4) {
                VStack(alignment: .leading, spacing: 0) {
                    Text("Config files").font(.ppHeadline).foregroundStyle(Theme.text).padding(12)
                    ForEach(readable) { f in
                        NavigationLink { ConfigFileScreen(printerId: printerId, file: f, includeSecrets: model.includeSecrets) } label: {
                            Text(f.path).font(.system(.callout, design: .monospaced)).foregroundStyle(Theme.text)
                                .frame(maxWidth: .infinity, alignment: .leading).padding(12).contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
        }
    }

    @ViewBuilder private var vendorCard: some View {
        if let v = model.vendor, !v.repos.isEmpty {
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 10) {
                    Text("The maker's firmware").font(.ppHeadline).foregroundStyle(Theme.text)
                    Text("This is open source. Nothing is downloaded unless you ask for a file. If an answer needs one, the assistant will say which.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    ForEach(v.repos) { r in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(r.name).font(.system(.callout, design: .monospaced)).foregroundStyle(Theme.text)
                            Text("\(r.what) (\(r.license))").font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                    }
                    if let first = v.repos.first {
                        TextField("File to download, e.g. klippy/extras/purifier.py", text: $model.vendorPath)
                            .font(.system(.footnote, design: .monospaced)).textInputAutocapitalization(.never).autocorrectionDisabled()
                            .padding(10)
                            .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Theme.surface)
                                .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(Theme.border, lineWidth: 1)))
                            .accessibilityIdentifier("vendorPath")
                        Button(v.repos.count > 1 ? "Download this file from \(first.name)" : "Download this file") {
                            Task { await model.fetchFile(repo: first) }
                        }
                        .ppSecondary().disabled(model.fetching || model.vendorPath.trimmingCharacters(in: .whitespaces).isEmpty)
                        .accessibilityIdentifier("vendorFetch")
                    }
                    if let p = model.fetchProblem { Text(p).font(.ppCaption).foregroundStyle(Theme.danger) }
                    ForEach(v.downloaded) { d in
                        Text("Downloaded: \(d.path) at \(d.revision.prefix(7))").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                }
            }
            .accessibilityElement(children: .contain)   // keeps the ids of the controls inside it
            .accessibilityIdentifier("vendorCard")
        }
    }
}

struct MacroDetailView: View {
    let macro: PrinterMacro
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                if let d = macro.description { Text(d).font(.ppBody).foregroundStyle(Theme.text) }
                if let r = macro.renamedFrom {
                    Text("This macro runs instead of Klipper's \(r). It only does what \(r) does if its text below calls \(r).")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
                Card {
                    Text(macro.gcode).font(.system(.footnote, design: .monospaced)).foregroundStyle(Theme.text)
                        .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                        .accessibilityIdentifier("macroBody")
                }
                if !macro.variables.isEmpty {
                    Card {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("Its variables").font(.ppCaptionSemi).foregroundStyle(Theme.muted)
                            ForEach(macro.variables.keys.sorted(), id: \.self) { k in
                                Text("\(k): \(macro.variables[k] ?? "")").font(.system(.caption, design: .monospaced))
                                    .foregroundStyle(Theme.text).textSelection(.enabled)
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
            }
            .padding(Theme.pad)
        }
        .ppScreen()
        .navigationTitle(macro.name)
        .navigationBarTitleDisplayMode(.inline)
    }
}

struct ConfigFileScreen: View {
    let printerId: String
    let file: PrinterConfigFileInfo
    let includeSecrets: Bool
    @EnvironmentObject private var app: AppModel
    @State private var text: PrinterConfigText?
    @State private var problem: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                if let t = text {
                    if let n = t.note { Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true) }
                    Card {
                        Text(t.text).font(.system(.footnote, design: .monospaced)).foregroundStyle(Theme.text)
                            .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                    }
                } else if let p = problem {
                    MessageCard(icon: .terminal, title: "Couldn't read it", message: p)
                } else {
                    ProgressView().tint(Theme.mark).frame(maxWidth: .infinity).padding(.top, 60)
                }
            }
            .padding(Theme.pad)
        }
        .ppScreen()
        .navigationTitle(file.path)
        .navigationBarTitleDisplayMode(.inline)
        .task {
            guard let h = app.hub else { problem = "Connect your Mac first."; return }
            do { text = try await h.printerConfigFile(printerId: printerId, path: file.path, includeSecrets: includeSecrets) }
            catch { problem = PrinterSourceModel.words(error) }
        }
    }
}
