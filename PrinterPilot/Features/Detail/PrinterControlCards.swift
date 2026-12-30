import ClaudeTabUI
import SwiftUI

/// The control cards on a printer's page. Every button goes through `run`, which is the
/// state-bound hub executor (`PrinterCommandModel.run`): nothing here talks to a printer.
typealias CommandRunner = (_ action: String, _ args: [String: JSONValue]) -> Void

enum PrinterRules {
    /// Idle-ish states where moves, extrusion and calibration are allowed.
    static func isIdle(_ s: PrinterState) -> Bool { [.idle, .complete, .cancelled, .error].contains(s) }

    /// Highest nozzle target offered: H3C 350, SV08 310, the others 300. A CLIENT TABLE mirroring
    /// `hub/printerpilot_hub/printer_limits.json` (`nozzle_temp_max_c`): the hub does not put a temperature limit on the
    /// printer document (checked, no such field), so the app keeps its own copy. Change both together.
    static func maxNozzle(_ p: Printer) -> Double {
        let model = p.model.uppercased()
        if model.contains("H3C") { return 350 }
        return model.contains("SV08") ? 310 : 300
    }
    /// Highest bed target offered: H3C 120, the others 110. Mirrors `printer_limits.json` `bambu-lab/h3c` `bed_temp_max_c` 120 and the
    /// Mac app's `controls::bed_max_for` (the iPhone stopped the H3C's bed at 110). Change all three together.
    static func maxBed(_ p: Printer) -> Double {
        p.model.uppercased().contains("H3C") ? 120 : 110
    }
}

// MARK: - Print

struct PrintControlsCard: View {
    let printer: Printer
    let run: CommandRunner
    let confirmStop: () -> Void
    /// Emergency stop asks "Are you sure?" in the app first (EmergencyStop), never sends on one tap.
    var confirmEmergency: () -> Void = {}

    /// Whether anything is offered: an idle Bambu that can stop has no Pause, Resume, Cancel or Emergency stop, and drew a card holding
    /// only the word "Print" (seen in the A1 render). Pure.
    static func offersAnything(_ p: Printer) -> Bool {
        (p.state == .printing && p.can("pause")) || (p.state == .paused && p.can("resume"))
            || (p.state.isActiveJob && p.can("stop")) || (p.can("stop") && p.family != .bambu)
    }

    var body: some View {
        let p = printer
        if Self.offersAnything(p) {
            Card {
                VStack(alignment: .leading, spacing: 12) {
                    SectionLabel("Print")
                    HStack(spacing: 10) {
                        if p.state == .printing && p.can("pause") {
                            controlButton("Pause", .pause, id: "pauseButton") { run("pause", [:]) }
                        }
                        if p.state == .paused && p.can("resume") {
                            controlButton("Resume", .play, id: "resumeButton") { run("resume", [:]) }
                        }
                        if p.state.isActiveJob && p.can("stop") {
                            controlButton("Cancel", .stop, tint: Theme.danger, id: "stopButton", action: confirmStop)
                        }
                    }
                    if p.can("stop") && p.family != .bambu {
                        controlButton("Emergency stop", .bolt, tint: Theme.danger, id: "emergencyStop", action: confirmEmergency)
                        // The restart it needs afterwards is offered at the top of this page, on the printer's Needs-you row, as soon
                        // as the printer reports itself shut down (review C37).
                        Text("Always asks you first. Afterwards the printer needs a restart: the Restart button appears at the top of this page.")
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                }
            }
        }
    }
}

func controlButton(_ title: String, _ icon: IconName, tint: Color = Theme.text, id: String? = nil,
                   action: @escaping () -> Void) -> some View {
    Button(action: action) {
        HStack(spacing: 8) {
            LineIcon(name: icon, size: 18, stroke: 1.9, color: tint)
            // One line: three buttons in a row made "Flash" wrap to "Flas / h" on the Bambu A1 light card.
            Text(title).font(.ppHeadline).foregroundStyle(tint).lineLimit(1).minimumScaleFactor(0.75)
        }
        .frame(maxWidth: .infinity)
    }
    .ppControl()
    .controlSize(.large)
    .accessibilityIdentifier(id ?? title)
    .uiProbe(id ?? title)
}

// MARK: - Speed, flow

struct TuningCard: View {
    let printer: Printer
    let run: CommandRunner
    @State private var speed = 100.0
    @State private var flow = 100.0

    private static let speedRange: ClosedRange<Double> = 50...250
    private static let flowRange: ClosedRange<Double> = 80...120

    /// The printer's live speed in percent, or nil when it reported none.
    private var liveSpeed: Double? { printer.speedFactor.map { $0 * 100 } }
    /// The printer's live flow in percent (Klipper's `extrude_factor`). Nil on a Bambu, which has no flow command,
    /// and then flow is not offered at all (`LiveControlsLogic.offersFlow`).
    private var liveFlow: Double? { printer.flowFactor.map { $0 * 100 } }

    var body: some View {
        if printer.state.isActiveJob && printer.can("speed") {
            Card {
                VStack(alignment: .leading, spacing: 14) {
                    SectionLabel(LiveControlsLogic.offersFlow(printer) ? "Speed and flow" : "Speed")
                    if printer.family == .bambu {
                        bambuLevels
                    } else {
                        adjuster("Print speed", $speed, Self.speedRange, 5, live: liveSpeed,
                                 noReading: "Printer has not reported its speed. 100% is only a starting point.",
                                 id: "speedSlider", apply: "applySpeed", liveId: "speedLive") { run("speed", ["pct": .number(speed)]) }
                        Text("50 to 150% goes straight through. Higher asks you first.").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    if LiveControlsLogic.offersFlow(printer) {
                        adjuster("Flow", $flow, Self.flowRange, 1, live: liveFlow,
                                 noReading: "Printer does not report its flow. 100% is only a starting point.",
                                 id: "flowSlider", apply: "applyFlow", liveId: "flowLive") { run("flow", ["pct": .number(flow)]) }
                    }
                }
            }
            .onAppear {
                speed = TuningLogic.start(live: liveSpeed.map { $0.rounded() }, range: Self.speedRange)
                flow = TuningLogic.start(live: liveFlow, range: Self.flowRange)
            }
        }
    }

    /// A Bambu's four speed settings, as Bambu Handy shows them, with the one the printer reports picked out.
    private var bambuLevels: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(printer.speedLevel.map { "Printing at \($0)" } ?? "The printer has not said which speed it is on.")
                .font(.ppCaption).foregroundStyle(printer.speedLevel == nil ? Theme.muted : Theme.success)
                .accessibilityIdentifier("speedLive").uiProbe("speedLive")
            HStack(spacing: 8) {
                ForEach(LiveControlsLogic.bambuLevels, id: \.title) { level in
                    let current = printer.speedLevel == level.title
                    Button { run("speed", ["pct": .number(level.pct)]) } label: {
                        Text(level.title).font(.ppCaptionSemi).lineLimit(1).minimumScaleFactor(0.7)
                            .foregroundStyle(current ? Theme.onMark : Theme.text).frame(maxWidth: .infinity)
                    }
                    .ppControl(selected: current).controlSize(.large)
                    .disabled(current)
                    .accessibilityIdentifier("speedLevel-\(level.title)").uiProbe("speedLevel-\(level.title)")
                }
            }
            Text("Ludicrous asks you first.").font(.ppCaption).foregroundStyle(Theme.muted)
        }
    }

    private func adjuster(_ title: String, _ value: Binding<Double>, _ range: ClosedRange<Double>, _ step: Double,
                          live: Double?, noReading: String, id: String, apply: String, liveId: String,
                          action: @escaping () -> Void) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                Spacer()
                Text("\(Int(value.wrappedValue))%").font(.ppCaptionSemi).foregroundStyle(Theme.markStrong)
            }
            Text(TuningLogic.liveLine(live, noReading: noReading)).font(.ppCaption)
                .foregroundStyle(live == nil ? Theme.muted : Theme.success)
                .accessibilityIdentifier(liveId)
            Slider(value: value, in: range, step: step).tint(Theme.mark).accessibilityIdentifier(id).uiProbe(id)
            HStack {
                Text("\(Int(range.lowerBound))%").font(.ppMicro).foregroundStyle(Theme.muted)
                Spacer()
                Button(TuningLogic.applyTitle(value: value.wrappedValue, live: live), action: action).ppControl(selected: true)
                    .controlSize(.small).disabled(!TuningLogic.canApply(value: value.wrappedValue, live: live))
                    .accessibilityIdentifier(apply)
                Spacer()
                Text("\(Int(range.upperBound))%").font(.ppMicro).foregroundStyle(Theme.muted)
            }
        }
    }
}

// MARK: - Heat

struct HeatCard: View {
    let printer: Printer
    /// For the material presets and Cool down. Nil leaves them out (a caller that only wants the rows).
    var run: CommandRunner? = nil
    let openEditor: (_ heater: String, _ tool: String?, _ title: String, _ current: Double, _ max: Double) -> Void

    var body: some View {
        if !printer.isOffline && printer.can("temps"), let t = printer.temps {
            Card {
                VStack(alignment: .leading, spacing: 8) {
                    SectionLabel("Temperatures")
                    // One row per head, in the printer's own order. On the U1 the hub's nozzle ids ARE its Klipper heaters
                    // (`extruder`, `extruder1`, ...), sent back as `tool`, so the row tapped is the head that is set.
                    ForEach(Array(t.nozzles.enumerated()), id: \.element.id) { i, n in
                        let title = LiveControlsLogic.nozzleTitle(index: i, count: t.nozzles.count)
                        row(title, n.current, n.target, id: t.nozzles.count > 1 ? "nozzleRow-\(i)" : "nozzleRow") {
                            openEditor("nozzle", t.nozzles.count > 1 ? n.id.value : nil,
                                       title, n.target > 0 ? n.target : n.current, PrinterRules.maxNozzle(printer))
                        }
                    }
                    if let b = t.bed {
                        row("Bed", b.current, b.target, id: "bedRow") { openEditor("bed", nil, "Bed", b.target > 0 ? b.target : b.current, PrinterRules.maxBed(printer)) }
                    }
                    // THE CHAMBER, read only: neither of the user's Klipper printers has a chamber HEATER the hub can set (the SV08's
                    // `heater_generic chamber_temp` and the U1's `cavity` sensor are read here; `temp` takes nozzle and bed).
                    if let c = t.chamber {
                        HStack {
                            LineIcon(name: .thermometer, size: 18, stroke: 1.9, color: Theme.muted)
                            Text("Chamber").font(.ppBodyMedium).foregroundStyle(Theme.text)
                            Spacer()
                            Text(c.target > 0 ? Format.heater(.init(current: c.current, target: c.target)) : "\(Int(c.current.rounded()))°")
                                .font(.ppCaptionSemi).foregroundStyle(Theme.muted)
                        }
                        .padding(.vertical, 4)
                        .accessibilityIdentifier("chamberRow").uiProbe("chamberRow")
                    }
                    if let run, PanelLogic.offersPresets(printer) {
                        HStack(spacing: 6) {
                            ForEach(PanelLogic.presets) { pr in
                                Button { for a in PanelLogic.presetRequests(printer, nozzle: pr.nozzle, bed: pr.bed) { run("temp", a) } } label: {
                                    Text(pr.name).font(.ppCaptionSemi).frame(maxWidth: .infinity)
                                }
                                .ppControl().controlSize(.small).accessibilityIdentifier("preset-\(pr.name)")
                            }
                            Button { for a in PanelLogic.presetRequests(printer, nozzle: 0, bed: 0) { run("temp", a) } } label: {
                                Text("Cool").font(.ppCaptionSemi).foregroundStyle(Theme.infoBlue).frame(maxWidth: .infinity)
                            }
                            .ppControl().controlSize(.small).accessibilityIdentifier("preset-cool")
                        }
                        Text("Heats every nozzle and the bed for that material. Offered when nothing is printing.")
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    if printer.state.isActiveJob {
                        Text("Tap a heater to change it. Turning one off during a print asks you first.")
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                }
            }
        }
    }

    private func row(_ title: String, _ cur: Double, _ target: Double, id: String, tap: @escaping () -> Void) -> some View {
        Button(action: tap) {
            HStack {
                LineIcon(name: .thermometer, size: 18, stroke: 1.9, color: target > 0 ? Theme.external : Theme.muted)
                Text(title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                Spacer()
                Text(Format.heater(.init(current: cur, target: target)))
                    .font(.ppCaptionSemi).foregroundStyle(TempHealth.color(temp: cur, target: target))
                LineIcon(name: .chevron, size: 14, stroke: 2, color: Theme.muted)
            }
            .padding(.vertical, 4)
            // THE WHOLE ROW IS THE BUTTON (UX sweep): a plain button answers only where something is drawn, so a tap in
            // the gap between "Bed" and "60° / 60°", where a thumb lands, did nothing at all.
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier(id)
        .uiProbe(id)
    }
}

// MARK: - Fans

struct FansCard: View {
    let printer: Printer
    let run: CommandRunner
    @State private var values: [String: Double] = [:]

    var body: some View {
        if printer.can("fans") && !printer.fans.isEmpty && !printer.isOffline {
            Card {
                VStack(alignment: .leading, spacing: 12) {
                    SectionLabel("Fans")
                    ForEach(printer.fans) { f in
                        if f.controllable {
                            VStack(alignment: .leading, spacing: 4) {
                                HStack {
                                    Text(f.label).font(.ppBodyMedium).foregroundStyle(Theme.text)
                                    Spacer()
                                    Text("\(Int(values[f.name] ?? f.pct))%").font(.ppCaptionSemi).foregroundStyle(Theme.muted)
                                }
                                Slider(value: Binding(get: { values[f.name] ?? f.pct }, set: { values[f.name] = $0 }),
                                       in: 0...100, step: 5) { editing in
                                    if !editing { run("fan", ["name": .string(f.name), "pct": .number(values[f.name] ?? f.pct)]) }
                                }
                                .tint(Theme.mark)
                                .accessibilityIdentifier("fan-\(f.name)")
                                .uiProbe("fan-\(f.name)")
                            }
                        } else {
                            HStack {
                                Text(f.label).font(.ppBodyMedium).foregroundStyle(Theme.muted)
                                Spacer()
                                Text("\(Int(f.pct))%  read only").font(.ppCaption).foregroundStyle(Theme.muted)
                            }
                        }
                    }
                }
            }
        }
    }
}

// MARK: - Movement and extrusion (idle only)

struct MovementCard: View {
    let printer: Printer
    let run: CommandRunner
    @State private var xyStep = 10.0
    @State private var zStep = 1.0

    var body: some View {
        if printer.can("jog") && !printer.isOffline {
            Card {
                VStack(alignment: .leading, spacing: 12) {
                    SectionLabel("Movement")
                    if !PrinterRules.isIdle(printer.state) {
                        idleBanner
                    } else {
                        HStack {
                            AppSegmentedPicker("XY", selection: $xyStep) { Text("1 mm").tag(1.0); Text("10 mm").tag(10.0); Text("50 mm").tag(50.0) }
                            AppSegmentedPicker("Z", selection: $zStep) { Text("0.1").tag(0.1); Text("1").tag(1.0); Text("10").tag(10.0) }
                        }
                        HStack(alignment: .top, spacing: 18) {
                            Spacer(minLength: 0)
                            VStack(spacing: 8) {
                                move("Y", xyStep, "arrow.up")
                                HStack(spacing: 8) { move("X", -xyStep, "arrow.left"); home("XY"); move("X", xyStep, "arrow.right") }
                                move("Y", -xyStep, "arrow.down")
                            }
                            VStack(spacing: 8) { move("Z", zStep, "arrow.up"); home("Z"); move("Z", -zStep, "arrow.down") }
                            Spacer(minLength: 0)
                        }
                        Button { run("home", ["axes": .string("ALL")]) } label: {
                            HStack { LineIcon(name: .floor, size: 16, stroke: 1.9, color: Theme.text); Text("Home all").font(.ppHeadline) }
                                .frame(maxWidth: .infinity)
                        }
                        .ppControl().controlSize(.large).accessibilityIdentifier("homeAll")
                    }
                }
            }
        }
    }

    private func move(_ axis: String, _ distance: Double, _ symbol: String) -> some View {
        Button { run("jog", ["axis": .string(axis), "distance": .number(distance)]) } label: {
            Image(systemName: symbol).font(.system(size: 16, weight: .semibold)).frame(width: 40, height: 40)
        }
        .ppControl().accessibilityLabel("Move \(axis) \(distance > 0 ? "plus" : "minus")")
        .accessibilityIdentifier("jog\(axis)\(distance > 0 ? "+" : "-")")
    }

    private func home(_ axes: String) -> some View {
        Button { run("home", ["axes": .string(axes)]) } label: {
            Image(systemName: "house.fill").font(.system(size: 13)).frame(width: 40, height: 40)
        }
        .ppControl().accessibilityLabel("Home \(axes)")
    }
}

struct ExtrusionCard: View {
    let printer: Printer
    let run: CommandRunner
    @State private var length = 10.0
    @State private var speed = 5.0

    var body: some View {
        if printer.can("extrude") && !printer.isOffline {
            Card {
                VStack(alignment: .leading, spacing: 12) {
                    SectionLabel("Extrusion")
                    if !PrinterRules.isIdle(printer.state) { idleBanner } else {
                        HStack(spacing: 8) {
                            btn("-1 mm", -1, Theme.external)
                            btn("-5 mm", -5, Theme.external)
                            btn("+\(Int(length)) mm", length, Theme.success)
                        }
                        HStack {
                            Text("Length").font(.ppCaption).foregroundStyle(Theme.muted)
                            Slider(value: $length, in: 1...50, step: 1).tint(Theme.mark)
                            Text("\(Int(length)) mm").font(.ppCaption).foregroundStyle(Theme.muted).frame(width: 52)
                        }
                        AppSegmentedPicker("Speed", selection: $speed) {
                            Text("1 mm/s").tag(1.0); Text("3 mm/s").tag(3.0); Text("5 mm/s").tag(5.0); Text("10 mm/s").tag(10.0)
                        }
                    }
                }
            }
        }
    }

    private func btn(_ label: String, _ len: Double, _ color: Color) -> some View {
        Button { run("extrude", ["length": .number(len), "speed": .number(speed)]) } label: {
            Text(label).font(.ppCaptionSemi).foregroundStyle(color).frame(maxWidth: .infinity)
        }
        .ppControl().controlSize(.large)
        .accessibilityIdentifier("extrude\(Int(len))")
    }
}

private var idleBanner: some View {
    HStack(spacing: 8) {
        LineIcon(name: .pause, size: 16, stroke: 1.9, color: Theme.warning)
        Text("Only available when the printer is idle.").font(.ppCaption).foregroundStyle(Theme.darkGrey)
    }
    .padding(10).frame(maxWidth: .infinity, alignment: .leading)
    .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Theme.warning.opacity(0.14)))
}

// MARK: - Calibration

struct CalibrationCard: View {
    let printer: Printer
    let run: CommandRunner
    @State private var pending: (kind: String, title: String)?

    private var kinds: [(String, String, IconName)] {
        printer.model.uppercased().contains("SV08") ? [("qgl", "QGL", .layers), ("bed_mesh", "Bed mesh", .floor)] : [("bed_mesh", "Bed mesh", .floor)]
    }

    var body: some View {
        if printer.can("calibrate") && !printer.isOffline {
            Card {
                VStack(alignment: .leading, spacing: 12) {
                    SectionLabel("Calibration")
                    if !PrinterRules.isIdle(printer.state) { idleBanner } else {
                        HStack(spacing: 10) {
                            ForEach(kinds, id: \.0) { k in
                                Button { pending = (k.0, k.1) } label: {
                                    VStack(spacing: 4) { LineIcon(name: k.2, size: 20, stroke: 1.8, color: Theme.mark); Text(k.1).font(.ppCaptionSemi) }
                                        .frame(maxWidth: .infinity)
                                }
                                .ppControl().controlSize(.large)
                                .accessibilityIdentifier("calibrate-\(k.0)")
                            }
                        }
                    }
                }
            }
            .alert("Run \(pending?.title ?? "calibration")?", isPresented: Binding(get: { pending != nil }, set: { if !$0 { pending = nil } })) {
                Button("Cancel", role: .cancel) { pending = nil }
                Button("Run") { if let p = pending { run("calibrate", ["kind": .string(p.kind)]) }; pending = nil }
            } message: { Text("The printer will home and move across the bed. Make sure the bed is clear.") }
        }
    }
}

// MARK: - Light (Bambu A1: On / Off / Flash)

struct LightCard: View {
    let printer: Printer
    let run: CommandRunner

    var body: some View {
        if printer.can("light") && !printer.isOffline && printer.tier != .watch {
            Card {
                VStack(alignment: .leading, spacing: 12) {
                    SectionLabel("Light")
                    if let line = LiveControlsLogic.lightLine(printer.lightOn) {
                        Text(line).font(.ppBodyMedium).foregroundStyle(Theme.text)
                            .accessibilityIdentifier("lightState").uiProbe("lightState")
                    }
                    HStack(spacing: 10) {
                        controlButton("On", .bulb, tint: Theme.warning, id: "lightOn") { run("light", ["on": .bool(true)]) }
                        controlButton("Off", .bulb, tint: Theme.muted, id: "lightOff") { run("light", ["on": .bool(false)]) }
                        if printer.family == .bambu {
                            // The hub maps this to Bambu's real ledctrl command on chamber_light with led_mode "flashing".
                            controlButton("Flash", .bolt, tint: Theme.external, id: "lightFlash") {
                                run("light", ["on": .bool(true), "mode": .string("flashing")])
                            }
                        }
                    }
                }
            }
        }
    }
}

/// EMERGENCY STOP IS TWO TAPS, ALWAYS, AND NEVER A CARD. The first tap shows this question at once, in the app; "Stop everything
/// now" sends M112 straight away, marked as asked in the app (`PrinterCommandModel.emergencyStop`), so the hub sends it with no
/// card; Cancel sends nothing.
enum EmergencyStop {
    struct Ask: Identifiable { let id = UUID() }
    static let request: [String: JSONValue] = ["line": .string("M112")]
    /// The marker the hub requires on that one request (docs/HUB-API-CONTRACT.md).
    static let confirmedInApp = "emergency_stop"

    static func dialog(_ printerName: String, onConfirm: @escaping () -> Void, onCancel: @escaping () -> Void) -> RDConfirmDialog {
        RDConfirmDialog(title: "Emergency stop?",
                        message: Text("\(printerName) stops everything at once: heaters, motors and the print. It needs a restart afterwards."),
                        confirmTitle: "Stop everything now", confirmIcon: .bolt, cancelTitle: "Cancel",
                        onConfirm: onConfirm, onCancel: onCancel)
    }
}
