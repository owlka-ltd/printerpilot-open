import SwiftUI

/// Everything the old Printers screen showed for one printer, in one card: state, file,
/// progress, elapsed and remaining, layers, ETA with confidence and method, temperatures
/// coloured by how close they are to target, system temperatures, speed, velocity, fans,
/// and which route the data came by.
struct PrinterStatusSection: View {
    let printer: Printer
    var route: HubRoute = .none
    /// "Try the controls again" for a note the hub marks `retry: true`. Answers words when it did not work. Nil hides
    /// the button (a place that cannot reach the hub).
    var retryControls: (() async -> String?)? = nil
    @State private var retrying = false
    @State private var retryProblem: String?

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: 14) {
                SectionLabel("Status")
                if let job = printer.job { jobBlock(job) }
                else if !printer.isOffline { Text("No print running.").font(.ppBody).foregroundStyle(Theme.muted) }
                temps
                system
                speed
                fans
                connection
            }
        }
        // A container, so the ETA, firmware and notes keep their own ids (the section's id was stamped on them: UX sweep).
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("statusSection")
    }

    // MARK: Job

    @ViewBuilder private func jobBlock(_ job: Printer.Job) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                FilePicture(request: .currentJob(printerId: printer.id, file: job.file, startedAt: job.startedAt, large: true),
                            width: 56, corner: 10, expandsOnRotate: true, openTitle: job.file)
                let name = PrintName.of(job)
                PrintTitleLines(title: name.title, detail: name.detail, font: .system(size: 13, design: .monospaced), colour: Theme.darkGrey)
            }
            HStack {
                Text("Progress").font(.ppCaption).foregroundStyle(Theme.muted)
                Spacer()
                Text(Format.percent(job.progress)).font(.pp(.bold, 15)).foregroundStyle(Theme.markStrong)
            }
            ProgressView(value: min(max(job.progress, 0), 1)).tint(Theme.mark)
            if let l = Format.layer(job) { row(.layers, "Layers", l.replacingOccurrences(of: "Layer ", with: "")) }
            if let s = Format.skippedObjects(job) { row(.flag, "Skipped", s.replacingOccurrences(of: " objects skipped", with: " objects")) }
            if let names = Format.skippedNames(job) {
                Text(names).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityIdentifier("skippedNames")
            }
            HStack(spacing: 18) {
                if let e = job.elapsedS ?? job.startedAt.map({ Date().timeIntervalSince($0) }) { stat("Elapsed", Format.duration(e)) }
                Spacer()
                // ONLY WHEN THE FINISH TIME IS ONE WE STAND BEHIND. `resolve().remaining` goes to
                // zero or negative on exactly the payload the ETA block now refuses, so this used
                // to read "Remaining <1m" beside "Working it out" -- the same contradiction
                // between two numbers from one payload that produced the original bug.
                if printer.state == .printing, EtaInfo.printEta(job: job).at != nil,
                   let r = EtaInfo.resolve(job: job)?.remaining, r > 0 {
                    stat("Remaining", Format.duration(r))
                }
            }
            etaBlock(job)
        }
    }

    @ViewBuilder private func etaBlock(_ job: Printer.Job) -> some View {
        if printer.state == .printing, let eta = EtaInfo.resolve(job: job) {
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    LineIcon(name: .clock, size: 14, stroke: 1.9, color: Theme.mark)
                    Text("ETA").font(.ppCaption).foregroundStyle(Theme.muted)
                    Spacer()
                    // ONE SOURCE, AND IT REFUSES A FINISH TIME THAT HAS GONE. This used to be
                    // `job.etaStr ?? weekdayTime(eta.finish)` unconditionally, so the U1 bug the user
                    // caught -- a finish eleven minutes in the past at 0.5 % done -- was visible
                    // here too. `EtaInfo.etaSlot` is the same function the lock-screen Live
                    // Activity and the printer list use, so all three agree or none do.
                    Text(EtaInfo.etaSlot(job: job)?.words ?? "Working it out")
                        .font(.ppBodyMedium).foregroundStyle(Theme.text)
                        .multilineTextAlignment(.trailing).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("etaValue")
                }
                let c = EtaInfo.confidence(job.etaConfidence?.value)
                VStack(alignment: .leading, spacing: 2) {
                    if let sentence = EtaInfo.confidenceSentence(c) {
                        Text(sentence).font(.ppCaptionSemi).foregroundStyle(EtaInfo.color(c))
                    }
                    // THE HUB OWNS THIS SENTENCE when it sends one (`eta_basis`): it is the only thing that
                    // can name the weights, the corroborating instrument and the speed-factor caveat.
                    // `methodSentence` is the fallback for an old hub, for Bambu, and for the daemon overlay.
                    Text(EtaInfo.basisSentence(job: job, method: eta.method))
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("etaBasis")
                    if let note = job.etaNote {
                        Text(note).font(.ppCaption).foregroundStyle(Theme.muted).accessibilityIdentifier("etaNote")
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }

    // MARK: Temperatures

    @ViewBuilder private var temps: some View {
        if let t = printer.temps {
            VStack(alignment: .leading, spacing: 8) {
                if t.nozzles.count > Self.oneLineNozzles {
                    // A TOOL CHANGER WITH MANY HEADS (the H3C's nine): three tiles to a row, the bed last, so no tile is
                    // squeezed to a sliver. Titled by POSITION, as the hub asks (its ids are `tool0`..`tool8`).
                    let tiles = t.nozzles.enumerated().map { i, n in
                        TempTileSpec(title: printer.tools.isEmpty ? "Nozzle \(i + 1)" : "PrintTool \(i + 1)", current: n.current, target: n.target)
                    } + (t.bed.map { [TempTileSpec(title: "Bed", current: $0.current, target: $0.target)] } ?? [])
                    VStack(spacing: 10) {
                        ForEach(Array(GridRows.chunk(tiles, 3).enumerated()), id: \.offset) { _, row in
                            HStack(spacing: 10) {
                                ForEach(Array(row.enumerated()), id: \.offset) { _, s in tempTile(s.title, s.current, s.target) }
                                ForEach(0..<(3 - row.count), id: \.self) { _ in Color.clear.frame(maxWidth: .infinity) }
                            }
                        }
                    }
                } else {
                    HStack(spacing: 10) {
                        ForEach(t.nozzles) { n in
                            tempTile(t.nozzles.count > 1 ? "Nozzle \(n.id.value)" : "Nozzle", n.current, n.target)
                        }
                        if let b = t.bed { tempTile("Bed", b.current, b.target) }
                    }
                }
                if let c = t.chamber {
                    HStack(spacing: 6) {
                        LineIcon(name: .thermometer, size: 13, stroke: 1.9, color: Theme.muted)
                        Text("Chamber").font(.ppCaption).foregroundStyle(Theme.muted)
                        Text(Format.heater(c)).font(.ppCaptionSemi)
                            .foregroundStyle(TempHealth.chamberIsHot(c.current) ? Theme.external : Theme.text)
                    }
                }
            }
        }
    }

    /// Up to this many nozzle tiles share one line with the bed, as they always have (the U1's four included).
    static let oneLineNozzles = 4

    private struct TempTileSpec { var title: String; var current: Double; var target: Double }

    private func tempTile(_ title: String, _ temp: Double, _ target: Double) -> some View {
        VStack(spacing: 4) {
            Text(title).font(.ppCaptionSemi).foregroundStyle(Theme.muted)
            Text(Format.temp(temp)).font(.pp(.bold, 19))
                .foregroundStyle(TempHealth.color(temp: temp, target: target))
            Text(target > 0 ? "Target \(Format.temp(target))" : "Off").font(.ppMicro).foregroundStyle(Theme.muted)
        }
        .frame(maxWidth: .infinity).padding(.vertical, 10)
        .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Theme.chartSurface))
        .accessibilityElement(children: .combine)
        .uiProbe("tempTile-\(title)")
    }

    @ViewBuilder private var system: some View {
        if (printer.mcuTemp ?? 0) > 0 || (printer.hostTemp ?? 0) > 0 {
            HStack(spacing: 14) {
                if let m = printer.mcuTemp, m > 0 { sys("MCU", m, TempHealth.mcuIsHot(m)) }
                if let h = printer.hostTemp, h > 0 { sys("Host", h, TempHealth.hostIsHot(h)) }
                Spacer()
            }
        }
        // THE FIRMWARE, VERBATIM AND SELECTABLE. mid a Snapmaker support ticket. A vendor asks for this first and
        // matches the WHOLE string, build timestamp included, so it is never shortened or prettified — and
        // `.textSelection` is the difference between reading it to someone and pasting it into their form. Absent
        // for a printer that does not report one, rather than showing "Unknown", because a blank row teaches
        // nothing and an invented one is worse.
        if let fw = printer.firmware, !fw.isEmpty {
            HStack(spacing: 5) {
                Text("Firmware").font(.ppMicro).foregroundStyle(Theme.muted)
                Text(fw).font(.ppCaptionSemi).foregroundStyle(Theme.darkGrey)
                    .textSelection(.enabled).lineLimit(1).minimumScaleFactor(0.7)
                Spacer()
            }
            .accessibilityIdentifier("printerFirmware")
        }
        // NOTES, not alerts: standing facts about this printer, shown quietly here and nowhere else.
        ForEach(printer.notes) { note in
            VStack(alignment: .leading, spacing: 6) {
                Text(note.text).font(.ppMicro).foregroundStyle(Theme.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("printerNote-\(note.id)")
                if note.offersRetry, let retryControls {
                    Button {
                        Task {
                            retrying = true
                            retryProblem = await retryControls()
                            retrying = false
                        }
                    } label: { Text(ControlsRetry.buttonWords).font(.ppCaptionSemi) }
                        .ppSmall()
                        .disabled(retrying)
                        .accessibilityIdentifier("retryControls")
                    if let retryProblem {
                        Text(retryProblem).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("retryControlsProblem")
                    }
                }
            }
        }
    }

    private func sys(_ name: String, _ t: Double, _ hot: Bool) -> some View {
        HStack(spacing: 5) {
            Text(name).font(.ppMicro).foregroundStyle(Theme.muted)
            Text(Format.temp(t)).font(.ppCaptionSemi).foregroundStyle(hot ? Theme.external : Theme.darkGrey)
        }
    }

    // MARK: Speed, fans

    @ViewBuilder private var speed: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let f = printer.speedFactor { row(.bolt, "Speed factor", "\(Int((f * 100).rounded()))%") }
            if let v = printer.liveVelocity, printer.state == .printing { row(.bolt, "Live velocity", String(format: "%.1f mm/s", v)) }
            if let a = printer.alpha, printer.state.isActiveJob { row(.spark, "Layer complexity", String(format: "%.3f", a)) }
            if let level = printer.speedLevel { row(.bolt, "Speed level", level) }
        }
    }

    @ViewBuilder private var fans: some View {
        if !printer.fans.isEmpty {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(printer.fans) { f in
                        HStack(spacing: 5) {
                            LineIcon(name: .fan, size: 13, stroke: 1.8, color: f.pct > 0 ? Theme.mark : Theme.muted)
                            Text(f.label).font(.ppMicro).foregroundStyle(Theme.muted)
                            Text("\(Int(f.pct))%").font(.ppCaptionSemi).foregroundStyle(Theme.text)
                        }
                        .padding(.vertical, 5).padding(.horizontal, 9)
                        .background(Capsule().fill(Theme.chartSurface))
                    }
                }
            }
        }
    }

    // MARK: Connection

    private var connection: some View {
        HStack(spacing: 8) {
            Circle().fill(printer.isOffline ? Theme.muted : Theme.success).frame(width: 8, height: 8)
            Text(connectionText).font(.ppCaption).foregroundStyle(Theme.muted)
            Spacer()
        }
        .accessibilityIdentifier("connectionLabel")
    }

    var connectionText: String {
        if printer.isOffline { return "Offline" }
        let via = (printer.connection ?? "hub") == "hub" ? "via hub" : printer.connection!
        return "Connected \(via) · \(route.short)"
    }

    private func row(_ icon: IconName, _ title: String, _ value: String) -> some View {
        HStack(spacing: 8) {
            LineIcon(name: icon, size: 14, stroke: 1.9, color: Theme.mark)
            Text(title).font(.ppCaption).foregroundStyle(Theme.muted)
            Spacer()
            Text(value).font(.ppCaptionSemi).foregroundStyle(Theme.text)
        }
    }

    private func stat(_ title: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(title).font(.ppMicro).foregroundStyle(Theme.muted)
            Text(value).font(.pp(.semibold, 14)).foregroundStyle(Theme.text)
        }
    }
}

/// "TRY THE CONTROLS AGAIN". A Bambu that refused one of the hub's own unsigned commands has skip, speed, fans,
/// temperatures, the light and the console hidden for up to 12 hours; its note carries `retry: true`. This asks the
/// hub to forget that now (`POST /v1/printers/{id}/controls/retry`, which sends nothing to the printer), puts the
/// capabilities it answers straight onto the printer, then re-fetches the printer so its notes match too.
@MainActor
enum ControlsRetry {
    static let buttonWords = "Try the controls again"

    /// Words for the person when it did not work, else nil.
    static func run(printerId: String, hub: HubAPI?, store: HubStore?) async -> String? {
        guard let hub else { return "Not connected to the hub. Nothing was changed." }
        let answer: ControlsRetryAnswer
        do { answer = try await hub.retryControls(printerId: printerId) } catch {
            if HubError.isCancellation(error) { return nil }
            if case HubError.notFound = error {
                return "This hub cannot do that yet. The controls come back by themselves within 12 hours."
            }
            return "Couldn't try the controls again: \((error as? HubError)?.message ?? error.localizedDescription)"
        }
        if let store, var p = store.printer(id: printerId) {
            p.capabilities = answer.capabilities
            if answer.forgotten { p.notes.removeAll(where: \.offersRetry) }
            store.upsert(p)
            await store.reload(id: printerId)
        }
        return nil
    }
}
