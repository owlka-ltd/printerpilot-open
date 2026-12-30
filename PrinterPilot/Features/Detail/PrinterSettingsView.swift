import SwiftUI

/// Per-printer settings: name, colour, address, camera port, and (Bambu) serial and access code.
/// "Apply and reconnect" sends one PATCH to the hub, which reconnects the driver.
struct PrinterSettingsView: View {
    let printer: Printer
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @Environment(\.dismiss) private var dismiss

    @State private var name = ""
    @State private var colour = ""
    @State private var host = ""
    @State private var cameraPort = ""
    @State private var serial = ""
    @State private var accessCode = ""
    @State private var saving = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 14) {
                    Card {
                        HStack(spacing: 10) {
                            Circle().fill(printer.isOffline ? Theme.muted : Theme.success).frame(width: 10, height: 10)
                            Text(printer.isOffline ? "Not connected" : "Connected through the hub").font(.ppBodyMedium).foregroundStyle(Theme.text)
                            Spacer()
                        }
                    }
                    Card {
                        VStack(alignment: .leading, spacing: 12) {
                            field("Name", $name, id: "settingsName")
                            SectionLabel("Colour")
                            LazyVGrid(columns: Array(repeating: GridItem(.flexible()), count: 4), spacing: 12) {
                                ForEach(PairingViewModel.colourChoices, id: \.self) { hex in
                                    Button { colour = hex } label: {
                                        ZStack {
                                            Circle().fill(Color(hex: hex)).frame(width: 40, height: 40)
                                            if colour.lowercased() == hex.lowercased() { Circle().stroke(Theme.text, lineWidth: 3).frame(width: 48, height: 48) }
                                        }.frame(width: 52, height: 52)
                                    }.accessibilityLabel("Colour \(hex)")
                                }
                            }
                        }
                    }
                    Card {
                        VStack(alignment: .leading, spacing: 12) {
                            SectionLabel("Connection")
                            field("Address", $host, id: "settingsHost", keyboard: .URL)
                            field("Camera port", $cameraPort, id: "settingsCameraPort", keyboard: .numberPad)
                            if printer.family == .bambu {
                                field("Serial number", $serial, id: "settingsSerial", prompt: "Leave blank to keep")
                                field("Access code", $accessCode, id: "settingsAccessCode", prompt: "Leave blank to keep", secure: true)
                            }
                            Text("Secrets are stored in the hub's Keychain, never on this phone.").font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                    }
                    if let error { Text(error).font(.ppBody).foregroundStyle(Theme.danger) }
                    Button(saving ? "Applying…" : "Apply and reconnect") { Task { await save() } }
                        .ppPrimary().disabled(saving).accessibilityIdentifier("applyReconnect")
                }
                .padding(Theme.pad)
            }
            .navigationTitle("Printer settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarLeading) { Button(role: .close) { dismiss() } } }
        }
        .onAppear {
            name = printer.name; colour = printer.colour ?? PairingViewModel.colourChoices[0]; host = printer.host ?? ""
        }
    }

    private func field(_ title: String, _ text: Binding<String>, id: String, prompt: String = "", secure: Bool = false,
                       keyboard: UIKeyboardType = .default) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(.ppCaptionSemi).foregroundStyle(Theme.darkGrey)
            Group {
                if secure { SecureField(prompt.isEmpty ? title : prompt, text: text) }
                else { TextField(prompt.isEmpty ? title : prompt, text: text).keyboardType(keyboard) }
            }
            .font(.ppBody).textInputAutocapitalization(.never).autocorrectionDisabled()
            .padding(.horizontal, 14).padding(.vertical, 12)
            .background(Capsule().fill(Theme.chartSurface))
            .accessibilityIdentifier(id)
        }
    }

    /// Only what changed is sent. Exposed for tests.
    static func patch(for p: Printer, name: String, colour: String, host: String, cameraPort: String,
                      serial: String, accessCode: String) -> PrinterPatch {
        var creds: [String: String] = [:]
        if !serial.trimmingCharacters(in: .whitespaces).isEmpty { creds["serial"] = serial.trimmingCharacters(in: .whitespaces) }
        if !accessCode.trimmingCharacters(in: .whitespaces).isEmpty { creds["access_code"] = accessCode.trimmingCharacters(in: .whitespaces) }
        let n = name.trimmingCharacters(in: .whitespaces), h = host.trimmingCharacters(in: .whitespaces)
        return PrinterPatch(
            name: (n.isEmpty || n == p.name) ? nil : n,
            colour: colour.lowercased() == (p.colour ?? "").lowercased() ? nil : colour,
            host: (h.isEmpty || h == (p.host ?? "")) ? nil : h,
            cameraPort: Int(cameraPort.trimmingCharacters(in: .whitespaces)),
            credentials: creds.isEmpty ? nil : creds)
    }

    private func save() async {
        guard let hub = app.hub else { return }
        saving = true; defer { saving = false }
        let patch = Self.patch(for: printer, name: name, colour: colour, host: host, cameraPort: cameraPort, serial: serial, accessCode: accessCode)
        do {
            let updated = try await hub.updatePrinter(id: printer.id, patch: patch)
            store.upsert(updated)
            dismiss()
        } catch { self.error = (error as? HubError)?.message ?? error.localizedDescription }
    }
}
