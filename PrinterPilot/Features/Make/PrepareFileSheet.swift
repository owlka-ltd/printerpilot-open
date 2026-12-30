import SwiftUI

/// Opening a file you already have, and getting it ready to print.
///
/// That claim was wrong for him and is not repeated here. The iOS file picker shows the PHONE and the cloud apps
/// installed on the phone; it cannot see his Mac's Desktop, Downloads or the Google Drive folder synced there.
/// So this sheet opens `MacFileBrowser`, which browses the Mac through the hub, with the phone and iCloud route
/// kept as one of its places. A file on the Mac is already where the hub can read it, so choosing one sends
/// nothing: the hub is given its path. A file from the phone is added to the hub first, exactly as a shared one is.
struct PrepareFileSheet: View {
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @EnvironmentObject private var queue: QueueModel
    @Environment(\.dismiss) private var dismiss

    @State private var picked: FileChoice?
    @State private var working = false
    @State private var problem: String?
    @State private var adapting: AdaptFlowModel?
    /// The slicer, for a file the customer wants to slice with their own printer, presets and settings.
    @State private var slicing: SliceFlowModel?
    /// A sliced file the customer chose, on its way to the "which printer?" screen.
    @State private var queuing: GcodeRoute?

    var body: some View {
        NavigationStack {
            Group {
                if let picked {
                    if picked.isGcode { gcodeView(picked) } else { chosenView(picked) }
                } else {
                    MacFileBrowser(hubProvider: { [weak app] in app?.hub },
                                   // G-code is accepted: it used to be refused here, which drew every sliced file greyed out and
                                   // untappable. A sliced file is not "prepared" -- it goes to a printer.
                                   accepts: { $0.isModel },
                                   onChoose: choose)
                }
            }
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button(role: .close) { dismiss() }.accessibilityLabel("Close")
                }
            }
        }
        .sheet(item: $adapting) { flow in
            AdaptSheet(model: flow)
                .environmentObject(app).environmentObject(store).environmentObject(queue)
        }
        .sheet(item: $slicing) { flow in ModelPageSheet(flow: flow) }
    }

    /// A G-code file is already sliced, so "get it ready" and "slice it" do not apply: the one thing to do with it is
    /// send it to a printer, and the hub says which printer it was made for on the next screen.
    private func gcodeView(_ picked: FileChoice) -> some View {
        VStack(spacing: 14) {
            if case .mac(let e) = picked {
                FilePicture(request: .file(path: e.path, kind: "gcode", large: true), width: 220, corner: 16,
                            expandsOnRotate: true, openTitle: e.name)
                    .padding(.top, Theme.pad)
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Card {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(picked.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                                .fixedSize(horizontal: false, vertical: true)
                            Text(subtitle(picked)).font(.ppCaption).foregroundStyle(Theme.muted)
                            Text("This file is already sliced. It is ready to go to a printer.")
                                .font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                    }
                    .accessibilityIdentifier("preparePicked")
                    // No tools bar here: this file is sliced G-code with no model behind it, so every button the bar could draw
                    // would only refuse (never show a button that cannot work).
                    if let problem {
                        Text(problem).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                            .accessibilityIdentifier("prepareProblem")
                    }
                    Button(working ? "Getting it ready..." : "Add to the queue") { Task { await sendToPrinter(picked) } }
                        .ppPrimary()
                        .disabled(working)
                        .accessibilityIdentifier("queueGcodeButton")
                    Button("Choose a different file") { self.picked = nil; problem = nil }
                        .font(.ppCaptionSemi).frame(maxWidth: .infinity)
                        .accessibilityIdentifier("chooseFileButton")
                }
                .padding(Theme.pad)
            }
        }
        .ppScreen()
        .navigationTitle("Open a file")
        .navigationBarTitleDisplayMode(.inline)
        .navigationDestination(item: $queuing) { route in
            GcodePrinterChoice(path: route.path, name: route.name, onDone: { dismiss() })
        }
    }

    private func sendToPrinter(_ p: FileChoice) async {
        guard let hub = app.hub else { problem = "Connect a hub in Settings first."; return }
        working = true
        defer { working = false }
        do {
            let (path, name) = try await FilePreparation.hubPath(for: p, hub: hub)
            queuing = GcodeRoute(path: path, name: name)
        } catch let f as FilePreparation.Failure {
            problem = f.message
        } catch {
            problem = HubStore.describe(error)
        }
    }

    private func choose(_ choice: FileChoice) {
        problem = nil
        picked = choice
    }

    private func chosenView(_ picked: FileChoice) -> some View {
        // The viewer is OUTSIDE the scroll view on purpose: inside it, a one-finger drag to turn the model competes with
        // the page's own scrolling. Pinned above, it owns every touch on it, and only what is below scrolls.
        VStack(spacing: 14) {
            // The model on the build plate, in colour, turnable by touch. A file on the Mac is read by the hub by
            // path (so nothing is sent from the phone and the relay can carry it); a file from the phone is read
            // here (STL) or sent to the hub (3MF, direct connection only, said in words if refused).
            ModelViewer(source: viewerSource(picked), height: 340, showsCopies: false)
                .padding(.horizontal, Theme.pad).padding(.top, Theme.pad)
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Card {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(picked.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                                .fixedSize(horizontal: false, vertical: true)
                            Text(subtitle(picked)).font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                    }
                    .accessibilityIdentifier("preparePicked")
                    if let problem {
                        Text(problem).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                            .accessibilityIdentifier("prepareProblem")
                    }
                    Button(working ? "Getting it ready..." : "Get it ready for a printer") { Task { await prepare(picked) } }
                        .ppPrimary()
                        .disabled(working)
                        .accessibilityIdentifier("prepareFileButton")
                    // BOTH SIDES OF THIS MERGE BELONG. The viewer branch moved these buttons inside a ScrollView under
                    // a pinned `ModelViewer`; the slicing branch added "Slice it with my own settings" beside them.
                    // Git could only match the two blocks partially, so the whole run came back as a conflict and
                    // taking either side alone loses one of the two features silently.
                    Button("Slice it with my own settings") { Task { await slice(picked) } }
                        .ppSecondary()
                        .disabled(working)
                        .accessibilityIdentifier("sliceFileButton")
                    Button("Choose a different file") { self.picked = nil; problem = nil }
                        .font(.ppCaptionSemi).frame(maxWidth: .infinity)
                        .accessibilityIdentifier("chooseFileButton")
                }
                .padding(Theme.pad)
            }
        }
        .ppScreen()
        .navigationTitle("Open a file")
        .navigationBarTitleDisplayMode(.inline)
    }

    private func subtitle(_ p: FileChoice) -> String {
        switch p {
        case .mac(let e):
            return ["On your Mac", MacFileBrowserLogic.sizeText(e.size)].compactMap { $0 }.joined(separator: " · ")
        case .phone:
            return "From this iPhone or iCloud Drive"
        }
    }

    private func viewerSource(_ p: FileChoice) -> ModelSource {
        switch p {
        case .mac(let e): return .hubPath(e.path, name: e.name)
        case .phone(let u): return .localFile(u)
        }
    }

    private func slice(_ p: FileChoice) async {
        guard let hub = app.hub else { problem = "Connect a hub in Settings first."; return }
        working = true
        defer { working = false }
        do {
            let (path, name) = try await FilePreparation.hubPath(for: p, hub: hub)
            slicing = SliceFlowModel(path: path, name: name, hubProvider: { [weak app] in app?.hub },
                                     printersProvider: { [weak app] in app?.store.printers ?? [] },
                                     onQueued: { [weak app] in Task { await app?.queue.refresh() } })
        } catch let f as FilePreparation.Failure {
            problem = f.message
        } catch {
            problem = HubStore.describe(error)
        }
    }

    private func prepare(_ p: FileChoice) async {
        guard let hub = app.hub else { problem = "Connect a hub in Settings first."; return }
        working = true
        defer { working = false }
        do {
            let (path, name) = try await FilePreparation.hubPath(for: p, hub: hub)
            adapting = AdaptFlowModel(path: path, name: name, hubProvider: { [weak app] in app?.hub })
        } catch let f as FilePreparation.Failure {
            problem = f.message
        } catch {
            problem = HubStore.describe(error)
        }
    }
}
