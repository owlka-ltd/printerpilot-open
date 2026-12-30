import ClaudeTabUI
import SwiftUI

/// What the Z-offset nudge sends, kept apart from the view so a test can hold it to the hub's own contract.
///
/// THE ROUTE IS THE HUB'S EXISTING ONE: the typed `gcode` action carrying `SET_GCODE_OFFSET Z_ADJUST=<mm> MOVE=1`.
/// The hub passes that mid-print without a card while `Z_ADJUST` is within +/-1 mm (`safety_profiles.json`,
/// `z_offset`). `MOVE=1` is what makes the nozzle follow at once; without it the number changes and the head stays put
/// until the next layer move, which on a first layer looks like the button did nothing.
enum ZOffsetLogic {
    /// The two step sizes offered, in millimetres.
    static let steps: [Double] = [0.01, 0.05]
    /// The hub's own limit on one adjustment. Held here only so a button that could not pass is never offered.
    static let hubLimit: Double = 1.0

    /// Positive moves the nozzle AWAY from the bed (Klipper adds `Z_ADJUST` to the offset); negative moves it closer.
    static func request(adjust mm: Double) -> (action: String, args: [String: JSONValue]) {
        ("gcode", ["line": .string(line(adjust: mm))])
    }

    static func line(adjust mm: Double) -> String {
        // Always two decimals, never a locale comma and never "-0.00": Klipper parses the number with Python's float().
        let v = (abs(mm) < 0.0005) ? 0 : mm
        return "SET_GCODE_OFFSET Z_ADJUST=" + String(format: "%.2f", locale: Locale(identifier: "en_US_POSIX"), v) + " MOVE=1"
    }

    /// Only a printing or paused printer whose driver declared the capability.
    static func isOffered(for p: Printer) -> Bool { p.state.isActiveJob && p.can("z_offset") && !p.isOffline }

    /// "Offset -0.04 mm", or a plain statement that the printer did not say.
    static func currentLine(_ z: Double?) -> String {
        guard let z else { return "This printer has not reported its current offset." }
        return "Offset now " + String(format: "%+.2f mm", locale: Locale(identifier: "en_US_POSIX"), abs(z) < 0.005 ? 0 : z)
    }

    /// What "keep" means, in words: Klipper stores it as a pending change, and only a restart makes it permanent.
    static let saveExplanation = "The printer stores the new offset as a pending setting. It becomes permanent the next time its "
        + "settings are saved, which restarts the printer, so the app offers that under System once the printer is idle. During "
        + "a print the hub asks you first, because it is not on the printer's list of commands checked as safe mid-print."

    static func stepLabel(_ s: Double) -> String { String(format: "%.2f", locale: Locale(identifier: "en_US_POSIX"), s) }
}

/// Nudge the first layer closer to, or further from, the bed while a print is running.
struct ZOffsetCard: View {
    let printer: Printer
    let run: CommandRunner
    /// The printer's own command that keeps a nudged offset for good (`Z_OFFSET_APPLY_PROBE` / `_ENDSTOP`, from the hub's
    /// command catalogue), or nil when it has neither -- then no Save button is drawn.
    var saveCommand: String? = nil
    @State private var step = ZOffsetLogic.steps[0]

    var body: some View {
        if ZOffsetLogic.isOffered(for: printer) {
            Card {
                VStack(alignment: .leading, spacing: 12) {
                    SectionLabel("Z offset")
                    Text(ZOffsetLogic.currentLine(printer.zOffset))
                        .font(.ppBodyMedium).foregroundStyle(printer.zOffset == nil ? Theme.muted : Theme.text)
                        .accessibilityIdentifier("zOffsetLive").uiProbe("zOffsetLive")
                    AppSegmentedPicker("Step", selection: $step) {
                        ForEach(ZOffsetLogic.steps, id: \.self) { Text("\(ZOffsetLogic.stepLabel($0)) mm").tag($0) }
                    }
                    .accessibilityIdentifier("zOffsetStep").uiProbe("zOffsetStep")
                    HStack(spacing: 10) {
                        controlButton("Closer", .chevronDown, id: "zOffsetCloser") { send(-step) }.uiProbe("zOffsetCloser")
                        controlButton("Further", .plus, id: "zOffsetFurther") { send(step) }.uiProbe("zOffsetFurther")
                    }
                    Text("Closer squashes the line harder into the bed. Further lifts it. Changes apply straight away.")
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                    if let saveCommand {
                        Button { run("gcode", ["line": .string(saveCommand)]) } label: {
                            Text("Keep this offset for future prints").font(.ppCaptionSemi).frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.glass).controlSize(.regular)
                        .accessibilityIdentifier("zOffsetSave").uiProbe("zOffsetSave")
                        Text(ZOffsetLogic.saveExplanation).font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                }
            }

        }
    }

    private func send(_ mm: Double) {
        let r = ZOffsetLogic.request(adjust: mm)
        run(r.action, r.args)
    }
}
