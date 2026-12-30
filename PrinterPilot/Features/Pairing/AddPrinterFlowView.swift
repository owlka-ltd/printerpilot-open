import SwiftUI

/// Add Printer: the screens for `PairingViewModel`.
struct AddPrinterFlowView: View {
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @Environment(\.dismiss) private var dismiss
    @State private var vm: PairingViewModel?

    var body: some View {
        Group {
            if let vm { FlowBody(vm: vm, close: { dismiss() }) }
            else { Color.clear }
        }
        .task {
            guard vm == nil, let hub = app.hub else { return }
            let m = PairingViewModel(hub: hub)
            m.existingNames = store.printers.map(\.name)
            vm = m
            await m.start()
        }
    }
}

private struct FlowBody: View {
    @ObservedObject var vm: PairingViewModel
    let close: () -> Void
    @EnvironmentObject private var store: HubStore

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) { screen }
                    .padding(.horizontal, Theme.pad)
                    .padding(.bottom, 30)
                    .animation(.easeInOut(duration: 0.2), value: vm.screen)
            }
            .navigationTitle("Add printer")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if vm.canGoBack {
                    ToolbarItem(placement: .topBarLeading) {
                        Button { vm.back() } label: { IconName.back.toolbarImage }
                            .accessibilityLabel("Back").accessibilityIdentifier("pairBack")
                    }
                }
                if vm.screen != .done {
                    ToolbarItem(placement: .topBarTrailing) {
                        Button(role: .close) { close() }.accessibilityIdentifier("pairClose")
                    }
                }
            }
        }
        .onChange(of: vm.paired) { _, p in if let p { store.upsert(p) } }
    }

    @ViewBuilder private var screen: some View {
        switch vm.screen {
        case .scanning: scanning
        case .found: found
        case .enterIP: enterIP
        case .brandGrid: brandGrid
        case .modelGrid(let id): modelGrid(brandId: id)
        case .bambuChoice: bambuChoice
        case .steps: steps
        case .pairing: pairing
        case .capability: capability
        case .naming: naming
        case .done: done
        case .failed(let f): failed(f)
        }
    }

    // MARK: Screens

    private var scanning: some View {
        VStack(spacing: 22) {
            Spacer(minLength: 60)
            RadarView().frame(width: 150, height: 150)
            Text("Looking on your Wi-Fi…").font(.ppTitle).foregroundStyle(Theme.text)
            Text("Make sure your printer is switched on and on the same network as your Mac.")
                .font(.ppBody).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity)
        .accessibilityIdentifier("scanning")
    }

    private var found: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(vm.discovered.isEmpty ? "No printers found" : "Found on your Wi-Fi").font(.ppLargeTitle).foregroundStyle(Theme.text)
            if let e = vm.loadError { Text(e).font(.ppBody).foregroundStyle(Theme.muted) }
            if vm.discovered.isEmpty && vm.loadError == nil {
                Text("Nothing answered. You can add a printer by its address, or pick it from the list.")
                    .font(.ppBody).foregroundStyle(Theme.muted)
            }
            ForEach(vm.discovered) { d in
                Button { vm.select(d) } label: { discoveredCard(d) }
                    .buttonStyle(.plain)
                    .disabled(d.alreadyPaired)
                    .accessibilityIdentifier("found-\(d.host)")
            }
            SectionLabel("Not here?")
            optionRow("Enter IP address", "Type the printer's address yourself.", .terminal, id: "enterIPButton") { vm.chooseEnterIP() }
            optionRow("My printer isn't listed", "Pick the brand and model from our list.", .search, id: "notListedButton") { vm.chooseNotListed() }
        }
    }

    private func discoveredCard(_ d: DiscoveredPrinter) -> some View {
        Card {
            HStack(spacing: 14) {
                PrinterIllustration(shape: d.shape, tint: BrandTint.color(for: d.brand)).frame(width: 78)
                VStack(alignment: .leading, spacing: 3) {
                    Text("\(d.brand) \(d.model)").font(.ppHeadline).foregroundStyle(Theme.text)
                    Text(d.nameHint ?? d.host).font(.ppCaption).foregroundStyle(Theme.muted)
                    Text(d.host).font(.ppMicro).foregroundStyle(Theme.muted)
                }
                Spacer(minLength: 6)
                if d.alreadyPaired { Pill(text: "Already added", icon: .check, color: Theme.success) }
                else { LineIcon(name: .chevron, size: 16, stroke: 2, color: Theme.muted) }
            }
            .opacity(d.alreadyPaired ? 0.6 : 1)
        }
    }

    private func optionRow(_ title: String, _ subtitle: String, _ icon: IconName, id: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Card(padding: 14) {
                HStack(spacing: 12) {
                    ZStack { Circle().fill(Theme.tintMark).frame(width: 42, height: 42); LineIcon(name: icon, size: 20, stroke: 1.8, color: Theme.mark) }
                    VStack(alignment: .leading, spacing: 2) {
                        Text(title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                        Text(subtitle).font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    Spacer(minLength: 0)
                    LineIcon(name: .chevron, size: 16, stroke: 2, color: Theme.muted)
                }
            }
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier(id)
    }

    private var enterIP: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Printer address").font(.ppLargeTitle).foregroundStyle(Theme.text)
            Text("On the printer's screen look under Settings, then Network. It looks like 192.168.1.x.")
                .font(.ppBody).foregroundStyle(Theme.muted)
            TextField("192.168.1.x", text: $vm.manualHost)
                .font(.ppBody).keyboardType(.numbersAndPunctuation)
                .textInputAutocapitalization(.never).autocorrectionDisabled()
                .padding(.horizontal, 16).padding(.vertical, 14)
                .background(Capsule().fill(Theme.surface).overlay(Capsule().stroke(Theme.border, lineWidth: 1)))
                .accessibilityIdentifier("manualHostField")
            if let m = vm.validationMessage { Text(m).font(.ppCaption).foregroundStyle(Theme.danger).accessibilityIdentifier("validation") }
            Button("Next") { vm.submitManualHost() }.ppPrimary().accessibilityIdentifier("manualHostNext")
        }
    }

    private var brandGrid: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Which brand?").font(.ppLargeTitle).foregroundStyle(Theme.text)
            LazyVGrid(columns: [GridItem(.flexible(), spacing: 12), GridItem(.flexible(), spacing: 12)], spacing: 12) {
                ForEach(vm.brandForGrid) { b in
                    Button { vm.selectBrand(b) } label: {
                        Card(padding: 14) {
                            VStack(alignment: .leading, spacing: 10) {
                                ZStack {
                                    Circle().fill(BrandTint.color(for: b.name).opacity(0.18)).frame(width: 44, height: 44)
                                    Text(String(b.name.prefix(1))).font(.pp(.bold, 20)).foregroundStyle(BrandTint.color(for: b.name))
                                }
                                MarqueeText(text: b.name, font: .ppHeadline, colour: Theme.text)
                                Text("\(b.models.count) model\(b.models.count == 1 ? "" : "s")").font(.ppCaption).foregroundStyle(Theme.muted)
                            }
                        }
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("brand-\(b.id)")
                }
            }
        }
    }

    private func modelGrid(brandId: String) -> some View {
        let brand = vm.brand(id: brandId)
        return VStack(alignment: .leading, spacing: 14) {
            Text(brand?.name ?? "Models").font(.ppLargeTitle).foregroundStyle(Theme.text)
            Text("Pick your model.").font(.ppBody).foregroundStyle(Theme.muted)
            if let brand {
                LazyVGrid(columns: [GridItem(.flexible(), spacing: 12), GridItem(.flexible(), spacing: 12)], spacing: 12) {
                    ForEach(brand.models) { m in
                        Button { vm.selectModel(m, of: brand) } label: {
                            Card(padding: 12) {
                                VStack(spacing: 8) {
                                    PrinterIllustration(shape: m.shape, tint: BrandTint.color(for: brand.name)).frame(maxWidth: 110)
                                    Text(m.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                                        .multilineTextAlignment(.center)
                                }
                                .frame(maxWidth: .infinity)
                            }
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("model-\(m.id)")
                    }
                }
            }
        }
    }

    private var bambuChoice: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("How do you want to use your Bambu?").font(.ppLargeTitle).foregroundStyle(Theme.text)
            Text("Bambu's newest firmware only lets other apps control the printer when it is in LAN Only mode with Developer Mode on. That switches off Bambu Handy and Bambu's cloud for this printer. You choose, and we never ask for your Bambu cloud password.")
                .font(.ppBody).foregroundStyle(Theme.darkGrey)
            bambuOption(.watchOnly, "Watch only", "Keep Bambu's app and cloud exactly as they are. You see status and the camera here, but no controls.", .eye, id: "bambuWatch")
            bambuOption(.fullControl, "Full control (LAN mode)", "Pause, resume, stop and change temperatures from here. Bambu Handy and cloud stop working for this printer.", .bolt, id: "bambuFull")
        }
    }

    private func bambuOption(_ mode: PairingViewModel.BambuMode, _ title: String, _ text: String, _ icon: IconName, id: String) -> some View {
        Button { vm.chooseBambuMode(mode) } label: {
            Card {
                HStack(alignment: .top, spacing: 14) {
                    ZStack { Circle().fill(Theme.tintMark).frame(width: 44, height: 44); LineIcon(name: icon, size: 22, stroke: 1.8, color: Theme.mark) }
                    VStack(alignment: .leading, spacing: 4) {
                        Text(title).font(.ppHeadline).foregroundStyle(Theme.text)
                        Text(text).font(.ppBody).foregroundStyle(Theme.muted).multilineTextAlignment(.leading)
                    }
                    Spacer(minLength: 0)
                }
            }
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier(id)
    }

    private var steps: some View {
        let t = vm.target
        return VStack(alignment: .leading, spacing: 14) {
            Text("Pair \(t.map { "\($0.brand) \($0.model)" } ?? "printer")").font(.ppLargeTitle).foregroundStyle(Theme.text)
            if vm.bambuMode == .watchOnly {
                Pill(text: "Watch only", icon: .eye, color: Theme.infoBlue)
            } else if vm.bambuMode == .fullControl {
                Pill(text: "Full control (LAN mode)", icon: .bolt, color: Theme.mark)
            }
            ForEach(Array((t?.steps ?? []).enumerated()), id: \.offset) { i, step in
                VStack(alignment: .leading, spacing: 8) {
                    StepIllustration(key: step.imageKey, tint: BrandTint.color(for: t?.brand ?? ""))
                    HStack(alignment: .top, spacing: 10) {
                        Text("\(i + 1)").font(.pp(.bold, 13)).foregroundStyle(Theme.onMark)
                            .frame(width: 24, height: 24).background(Circle().fill(Theme.chip))
                        Text(step.text).font(.ppBody).foregroundStyle(Theme.text)
                    }
                }
            }
            if (t?.steps ?? []).isEmpty {
                Text("Switch the printer on and make sure it is on your Wi-Fi.").font(.ppBody).foregroundStyle(Theme.muted)
            }
            ForEach(vm.fieldsToAsk, id: \.self) { f in
                VStack(alignment: .leading, spacing: 6) {
                    Text(PairingViewModel.fieldTitle(f)).font(.ppCaptionSemi).foregroundStyle(Theme.darkGrey)
                    TextField(PairingViewModel.fieldTitle(f), text: binding(f))
                        .font(.ppBody)
                        .textInputAutocapitalization(f == "access_code" ? .characters : .never).autocorrectionDisabled()
                        .padding(.horizontal, 16).padding(.vertical, 14)
                        .background(Capsule().fill(Theme.surface).overlay(Capsule().stroke(Theme.border, lineWidth: 1)))
                        .accessibilityIdentifier("field-\(f)")
                }
            }
            if let m = vm.validationMessage { Text(m).font(.ppCaption).foregroundStyle(Theme.danger).accessibilityIdentifier("validation") }
            Button("Pair") { Task { await vm.submitCredentials() } }
                .ppPrimary().accessibilityIdentifier("pairButton")
        }
    }

    private func binding(_ field: String) -> Binding<String> {
        Binding(get: { vm.credentials[field] ?? "" }, set: { vm.credentials[field] = $0 })
    }

    private var pairing: some View {
        VStack(spacing: 18) {
            Spacer(minLength: 80)
            ProgressView().controlSize(.large).tint(Theme.mark)
            Text("Checking what this printer can do…").font(.ppTitle).foregroundStyle(Theme.text).multilineTextAlignment(.center)
            Text("Status, camera, files and control, live.").font(.ppBody).foregroundStyle(Theme.muted)
        }
        .frame(maxWidth: .infinity)
    }

    private var capability: some View {
        let p = vm.paired
        return VStack(alignment: .leading, spacing: 14) {
            Text("Paired").font(.ppLargeTitle).foregroundStyle(Theme.text)
            if let p {
                Card {
                    VStack(alignment: .leading, spacing: 14) {
                        HStack(spacing: 14) {
                            PrinterIllustration(shape: p.shape, tint: BrandTint.color(for: p.brand)).frame(width: 78)
                            VStack(alignment: .leading, spacing: 6) {
                                Text("\(p.brand) \(p.model)").font(.ppHeadline).foregroundStyle(Theme.text)
                                TierChip(tier: p.tier)
                            }
                        }
                        Text(p.tier.summary).font(.ppBody).foregroundStyle(Theme.darkGrey)
                            .accessibilityIdentifier("tierSummary")
                        Divider().overlay(Theme.border)
                        capabilityRow("Status", p.can("status"))
                        capabilityRow("Camera", p.can("camera"))
                        capabilityRow("Files", p.can("files"))
                        capabilityRow("Control", p.can("pause") || p.can("resume") || p.can("stop"))
                    }
                }
                if p.tier == .watch && vm.target?.family == .bambu && vm.bambuMode == .fullControl {
                    Text("It paired as Watch only. Check that LAN Only mode and Developer Mode are both on, then pair again for full control.")
                        .font(.ppCaption).foregroundStyle(Theme.warning)
                }
            }
            Button("Continue") { vm.continueFromCapability() }.ppPrimary()
                .accessibilityIdentifier("capabilityContinue")
        }
    }

    private func capabilityRow(_ title: String, _ ok: Bool) -> some View {
        HStack(spacing: 10) {
            LineIcon(name: ok ? .check : .x, size: 16, stroke: 2.2, color: ok ? Theme.success : Theme.muted)
            Text(title).font(.ppBodyMedium).foregroundStyle(ok ? Theme.text : Theme.muted)
            Spacer()
            Text(ok ? "Works" : "Not available").font(.ppCaption).foregroundStyle(Theme.muted)
        }
    }

    private var naming: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Name it").font(.ppLargeTitle).foregroundStyle(Theme.text)
            TextField("Printer name", text: $vm.name)
                .font(.ppBody)
                .padding(.horizontal, 16).padding(.vertical, 14)
                .background(Capsule().fill(Theme.surface).overlay(Capsule().stroke(Theme.border, lineWidth: 1)))
                .accessibilityIdentifier("nameField")
            SectionLabel("Colour")
            LazyVGrid(columns: Array(repeating: GridItem(.flexible()), count: 4), spacing: 14) {
                ForEach(PairingViewModel.colourChoices, id: \.self) { hex in
                    Button { vm.colour = hex } label: {
                        ZStack {
                            Circle().fill(Color(hex: hex)).frame(width: 48, height: 48)
                            if vm.colour == hex { Circle().stroke(Theme.text, lineWidth: 3).frame(width: 58, height: 58) }
                        }
                        .frame(width: 60, height: 60)
                    }
                    .accessibilityLabel("Colour \(hex)")
                }
            }
            if let m = vm.validationMessage { Text(m).font(.ppCaption).foregroundStyle(Theme.danger) }
            Button("Done") { Task { await vm.finishNaming() } }.ppPrimary()
                .accessibilityIdentifier("namingDone")
        }
    }

    private var done: some View {
        VStack(spacing: 18) {
            Spacer(minLength: 70)
            ZStack { Circle().fill(Theme.success.opacity(0.18)).frame(width: 84, height: 84); LineIcon(name: .check, size: 40, stroke: 2.2, color: Theme.success) }
            Text("\(vm.paired?.name ?? "Printer") is on your Floor").font(.ppTitle).foregroundStyle(Theme.text).multilineTextAlignment(.center)
            Button("Back to the Floor") {
                if let p = vm.paired { store.upsert(p) }
                close()
            }
            .ppPrimary().accessibilityIdentifier("pairingFinished")
        }
        .frame(maxWidth: .infinity)
    }

    private func failed(_ f: PairingFailure) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Spacer(minLength: 30)
            LineIcon(name: .x, size: 34, stroke: 2, color: Theme.danger)
            Text("That didn't work").font(.ppLargeTitle).foregroundStyle(Theme.text)
            Text(f.reason).font(.ppBodyMedium).foregroundStyle(Theme.text).accessibilityIdentifier("failureReason")
            if !f.fix.isEmpty { Text(f.fix).font(.ppBody).foregroundStyle(Theme.muted) }
            Button("Try again") { vm.retryAfterFailure() }.ppPrimary()
                .accessibilityIdentifier("tryAgain")
        }
    }
}

/// Pulsing rings while we search.
private struct RadarView: View {
    @State private var pulse = false
    var body: some View {
        ZStack {
            ForEach(0..<3, id: \.self) { i in
                Circle().stroke(Theme.mark.opacity(0.5), lineWidth: 2)
                    .scaleEffect(pulse ? 1 : 0.3)
                    .opacity(pulse ? 0 : 0.9)
                    .animation(.easeOut(duration: 2).repeatForever(autoreverses: false).delay(Double(i) * 0.6), value: pulse)
            }
            ZStack { Circle().fill(Theme.tintMark).frame(width: 56, height: 56); LineIcon(name: .wifi, size: 26, stroke: 1.9, color: Theme.mark) }
        }
        .onAppear { pulse = true }
    }
}
