import SwiftUI

// THE LIVE PRINT CONTROLS, ON EVERY SCREEN THAT SHOWS A PRINT THAT IS RUNNING.
//
// On build 29's "Print details" for a print that was printing on the Snapmaker U1
//
// Most of the controls already existed -- on the PRINTER's page, one tap away from where he was looking. The print's own page
// (opened from "Printing now" in Jobs) was read-only, so the screen that answers "what is printing" could not change it. This
// is the one panel both pages now use, so the two cannot drift: pause / resume / cancel, speed, flow, Z offset, every heater
// (each head on the U1), the fans, the light and skip objects. Every button goes through the hub's state-bound command route
// (`PrinterCommandModel`): the request names the state on screen, and a printer that has moved on answers 409 and nothing is sent.

/// Pure rules for the panel, kept apart from the drawing so each one is a unit test.
enum LiveControlsLogic {
    /// Is this print running NOW on this printer, so its page should carry the controls?
    ///
    /// `in_progress` is the hub's word for a print it has not seen end. The printer itself must also say printing or paused,
    /// be online and be paired for more than watching. When both name a file, they must be the same file -- a stale
    /// `in_progress` row from a print the hub lost track of must not grow buttons that act on whatever is printing now.
    static func isLive(run: PrintRun, printer: Printer?) -> Bool {
        guard run.state == "in_progress", let p = printer, p.state.isActiveJob, !p.isOffline, p.tier != .watch else {
            return false
        }
        guard let jobFile = p.job?.file, !jobFile.isEmpty, !run.file.isEmpty else { return true }
        return sameFile(jobFile, run.file)
    }

    /// File names from the printer and from the hub's recorder can differ by folder ("gcodes/x.gcode" vs "x.gcode").
    static func sameFile(_ a: String, _ b: String) -> Bool {
        func last(_ s: String) -> String { (s.split(separator: "/").last.map(String.init) ?? s).lowercased() }
        return last(a) == last(b)
    }

    /// "Nozzle" on a one-head printer; "Head 1" to "Head 4" on the U1, in the printer's own order (physical heads).
    static func nozzleTitle(index: Int, count: Int) -> String { count > 1 ? "Head \(index + 1)" : "Nozzle" }

    /// The hub's working band for a temperature change mid-print (`safety_profiles.json`, `temp`). Inside it a change goes
    /// straight through; off, or colder, asks first. Held here only to SAY so on screen; the hub decides.
    static let nozzleBand: ClosedRange<Double> = 170...300
    static let bedBand: ClosedRange<Double> = 40...110

    static func tempNote(heater: String, printing: Bool) -> String {
        guard printing else { return "Sets the target straight away." }
        let band = heater == "bed" ? bedBand : nozzleBand
        return "During a print, \(Int(band.lowerBound)) to \(Int(band.upperBound))° goes straight through. Off, or lower, asks you first."
    }

    /// Flow is offered only when the printer told us its flow. Klipper does; a Bambu has no flow command at all, so a control
    /// there would open and refuse.
    static func offersFlow(_ p: Printer) -> Bool { p.state.isActiveJob && p.can("speed") && p.flowFactor != nil }

    /// A Bambu has four speed settings, not a percentage. These are the percentages the hub maps to each
    /// (`bambu._speed_level_bambu_can_express`); Ludicrous is above the pre-approved range, so the hub asks first.
    static let bambuLevels: [(title: String, pct: Double)] = [("Silent", 50), ("Standard", 100), ("Sport", 124), ("Ludicrous", 166)]

    static func lightLine(_ on: Bool?) -> String? {
        guard let on else { return nil }
        return on ? "The light is on." : "The light is off."
    }

    /// ONE RULE FOR BOTH SCREENS WHEN THE HUB GIVES ONE (robustness): with `job.skip` both this panel and the printer page read it
    /// through `ControlLogic.offersSkip`. A hub that predates it sends none, and each screen keeps the rule it always had (this
    /// one: any printer that can skip; the page: Klipper only when the file names objects), so nothing changes there.
    static func offersSkip(_ p: Printer) -> Bool {
        p.job?.skip != nil ? ControlLogic.offersSkip(p) : canSkipBase(p)
    }

    /// The capability test alone, which `ControlLogic.offersSkip` builds on.
    static func canSkipBase(_ p: Printer) -> Bool { p.state.isActiveJob && p.can("skip_objects") && !p.isOffline }
}

/// The whole live panel for one printer. The printer is read from the store on every draw, so the values shown are the
/// printer's own, refreshed after every send.
struct LivePrintControls: View {
    let printerId: String
    let hub: HubAPI
    @ObservedObject var store: HubStore
    /// The printer's own page also carries the idle-only cards (movement, extrusion, calibration) and its own "Skip objects"
    /// row among its tools. A print's page carries neither.
    var includeIdleCards = false
    var showsSkipObjects = true
    /// The printer's command for keeping a nudged Z offset (hub catalogue), passed in by the printer page.
    var zOffsetSave: String? = nil

    @StateObject private var commands: PrinterCommandModel
    /// The Stop confirm being shown, held as ONE value: a getter that built a new `StopAsk` (a new id) on every render
    /// re-presented the confirm whenever the view redrew, and "Keep printing" could leave it on screen (UX sweep).
    @State private var confirmStop: ActionCardView.StopAsk?
    @State private var estopAsk: EmergencyStop.Ask?
    @State private var tempEditor: TempTarget?
    @State private var showSkip = false

    init(printerId: String, hub: HubAPI, store: HubStore, includeIdleCards: Bool = false, showsSkipObjects: Bool = true,
         zOffsetSave: String? = nil) {
        self.printerId = printerId
        self.hub = hub
        self.store = store
        self.includeIdleCards = includeIdleCards
        self.showsSkipObjects = showsSkipObjects
        self.zOffsetSave = zOffsetSave
        _commands = StateObject(wrappedValue: PrinterCommandModel(
            hub: hub, hubProvider: { [weak store] in store?.hub }, printerId: printerId,
            printerProvider: { [weak store] in store?.printer(id: printerId) },
            onChanged: { [weak store] in await store?.reload(id: printerId) }))
    }

    private var run: CommandRunner {
        { action, args in Task { await commands.run(action, args: args) } }
    }

    var body: some View {
        if let p = store.printer(id: printerId) {
            VStack(spacing: 14) {
                if let banner = commands.banner { CommandBannerView(banner: banner) }
                VStack(spacing: 14) {
                    PrintControlsCard(printer: p, run: run, confirmStop: { confirmStop = .init(message: nil) },
                                      confirmEmergency: { estopAsk = EmergencyStop.Ask() })
                        .rdConfirm($estopAsk) { _ in
                            EmergencyStop.dialog(p.name,
                                                 onConfirm: { estopAsk = nil; Task { await commands.emergencyStop() } },
                                                 onCancel: { estopAsk = nil })
                        }
                    TuningCard(printer: p, run: run)
                    ZOffsetCard(printer: p, run: run, saveCommand: zOffsetSave)
                    HeatCard(printer: p, run: run) { heater, tool, title, current, max in
                        tempEditor = TempTarget(heater: heater, tool: tool, title: title, current: current, max: max,
                                                printing: p.state.isActiveJob)
                    }
                    FansCard(printer: p, run: run)
                    LightCard(printer: p, run: run)
                    if showsSkipObjects && LiveControlsLogic.offersSkip(p) { SkipObjectsCard { showSkip = true } }
                    if includeIdleCards {
                        MovementCard(printer: p, run: run)
                        ExtrusionCard(printer: p, run: run)
                        CalibrationCard(printer: p, run: run)
                    }
                }
                .disabled(commands.isBusy)
            }
            .sheet(item: $commands.pending) { approval in
                ApprovalCardView(approval: approval, printerName: p.name,
                                 onApprove: { Task { await commands.approve() } },
                                 onDecline: { commands.decline() })
                    .presentationDetents([.fraction(0.82), .large])
            }
            .sheet(item: $tempEditor) { t in
                TemperatureSheet(target: t) { value in
                    var args: [String: JSONValue] = ["heater": .string(t.heater), "target": .number(value)]
                    if let tool = t.tool { args["tool"] = .string(tool) }
                    Task { await commands.run("temp", args: args) }
                }
                .presentationDetents([.height(360)])
            }
            .sheet(isPresented: $showSkip) {
                if let p = store.printer(id: printerId) { ObjectSkipView(printer: p, hub: hub, store: store) }
            }
            // STOP ALWAYS ASKS, NAMING WHAT IS LOST (phone-17). Confirmed here, in words that name it, so a second card from
            // the hub for the same stop is answered for him.
            .rdConfirm($confirmStop) { _ in
                RDConfirmDialog(title: "Stop this print?", message: Text(StopWords.body(p)), note: StopWords.notSure(p),
                                confirmTitle: "Stop print", confirmIcon: .stop, cancelTitle: "Keep printing",
                                onConfirm: { confirmStop = nil; Task { await commands.runConfirmed("stop") } },
                                onCancel: { confirmStop = nil })
            }
        }
    }
}

/// One heater the customer tapped: which heater word the hub takes, and the head when there is more than one.
struct TempTarget: Identifiable {
    let heater: String
    let tool: String?
    let title: String
    let current: Double
    let max: Double
    var printing = false
    var id: String { heater + (tool ?? "") }
}

struct TemperatureSheet: View {
    let target: TempTarget
    let onSet: (Double) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var value: Double
    @State private var askOff = false

    /// THE BED NEVER GOES UNDER 50° WHILE A PRINT RUNS: the slider stops at 50, and Off is a separate
    /// button that asks first, naming what it costs (phone-20). Idle, anything goes.
    private var floor: Double { target.heater == "bed" && target.printing ? BedGuard.floor : 0 }
    private var offAsks: Bool { target.heater == "bed" && target.printing }

    init(target: TempTarget, onSet: @escaping (Double) -> Void) {
        self.target = target
        self.onSet = onSet
        let start = min(target.current.rounded(), target.max)
        _value = State(initialValue: target.heater == "bed" && target.printing ? max(BedGuard.floor, start) : start)
    }

    /// The one gate every bed change from this sheet passes: 1-49 is refused while printing, whatever the slider says.
    private func set(_ v: Double) {
        guard target.heater == "bed" else { onSet(v); return }
        switch BedGuard.check(target: v, state: target.printing ? .printing : .idle) {
        case .allowed: onSet(v)
        case .offAsksFirst: askOff = true; return
        case .refused: return
        }
    }

    var body: some View {
        VStack(spacing: 16) {
            Text("\(target.title) target").font(.ppTitle).foregroundStyle(Theme.text)
            Text("\(Int(value))°").font(.pp(.bold, 40)).foregroundStyle(Theme.markStrong)
            HStack(spacing: 10) {
                Button { value = max(floor, value - 5) } label: { Image(systemName: "minus").frame(width: 36, height: 36) }
                    .ppControl().accessibilityLabel("Five degrees cooler")
                Slider(value: $value, in: floor...max(floor, target.max), step: 5).tint(Theme.mark).accessibilityIdentifier("tempSlider")
                Button { value = min(target.max, value + 5) } label: { Image(systemName: "plus").frame(width: 36, height: 36) }
                    .ppControl().accessibilityLabel("Five degrees hotter")
            }
            HStack(spacing: 10) {
                Button("Off") { if offAsks { askOff = true } else { onSet(0); dismiss() } }.ppSecondary().accessibilityIdentifier("tempOff")
                Button("Set \(Int(value))°") { set(value); dismiss() }.ppPrimary().accessibilityIdentifier("tempSet")
            }
            Text(target.heater == "bed" && target.printing ? "50° or more, or Off (asks first)."
                 : LiveControlsLogic.tempNote(heater: target.heater, printing: target.printing))
                .font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
        }
        .padding(Theme.pad + 4)
        .rdConfirm(Binding(get: { askOff ? BedOffAsk() : nil }, set: { if $0 == nil { askOff = false } })) { _ in
            RDConfirmDialog(title: "Turn the bed off while it prints?",
                            message: Text("As the plate cools the part can come loose, and ") + Text("this print may fail").bold()
                                + Text(". You can turn the bed back on, to 50° or more."),
                            confirmTitle: "Turn the bed off", confirmKind: .stop,
                            cancelTitle: "Keep it at \(Int(target.current.rounded()))°",
                            footnote: "Off is always allowed. 1° to 49° is never allowed while printing.",
                            onConfirm: { askOff = false; onSet(0); dismiss() }, onCancel: { askOff = false })
        }
    }
}

/// The bed-off confirm's presentation token (phone-20).
struct BedOffAsk: Identifiable { var id: Int { 0 } }

/// The result of the last command, under the controls: green when sent, amber when nothing was sent, red when it failed.
struct CommandBannerView: View {
    let banner: PrinterCommandModel.Banner

    var body: some View {
        let color: Color = banner.kind == .success ? Theme.success : (banner.kind == .warning ? Theme.warning : Theme.danger)
        return HStack(alignment: .top, spacing: 10) {
            LineIcon(name: banner.kind == .success ? .check : .bell, size: 18, stroke: 2, color: color)
            Text(banner.text).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(12)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(color.opacity(0.15)))
        .accessibilityIdentifier("commandBanner")
        .uiProbe("commandBanner")
    }
}

/// The door to the plate map. The map, the selection and the confirmation are `ObjectSkipView`.
struct SkipObjectsCard: View {
    let open: () -> Void

    var body: some View {
        Card(padding: 4) {
            Button(action: open) {
                HStack(spacing: 12) {
                    ZStack {
                        Circle().fill(Theme.tintMark).frame(width: 40, height: 40)
                        LineIcon(name: .layers, size: 19, stroke: 1.8, color: Theme.mark)
                    }
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Skip objects").font(.ppBodyMedium).foregroundStyle(Theme.text)
                        Text("See the plate and drop a failed part, so the rest keep printing").font(.ppCaption)
                            .foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 0)
                    LineIcon(name: .chevron, size: 14, stroke: 2, color: Theme.muted)
                }
                .padding(12)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
        }
        .accessibilityIdentifier("liveSkipObjects")
        .uiProbe("liveSkipObjects")
    }
}
