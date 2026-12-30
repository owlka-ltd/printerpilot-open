import SwiftUI

/// The words and choices of the Plate section, kept out of the view so a test can hold them.
enum SlicePlateText {
    /// Plate picker entries: 0 (every plate) then each plate by number. Nil means "do not show a picker": an STL has one
    /// plate, and a 3MF that a slice has shown to have exactly one plate has nothing to choose.
    static func plateChoices(isProject: Bool, knownCount: Int?) -> [Int]? {
        guard isProject else { return nil }
        if let n = knownCount { return n > 1 ? Array(0...n) : nil }
        return Array(0...12)        // not yet known: offer up to 12, and say that a number past the file's last plate fails
    }

    static func plateLabel(_ n: Int) -> String { n == 0 ? "All plates" : "Plate \(n) only" }

    /// Said under Arrange while a tip or a turn is set (the hub slices unarranged then). The desktop says the same words.
    static let arrangeOffWhileTurned = "Off while the model is tipped or turned, so it keeps the angle you set."

    /// True while a tip or a turn is set: Arrange is then shown off and disabled. His own choice stays in the options.
    static func arrangeLocked(_ o: SlicePlateOptions) -> Bool { o.rotateX != 0 || o.rotateY != 0 || o.rotateZ != 0 }

    /// What the Arrange switch shows: his choice, except off while locked.
    static func arrangeShown(_ o: SlicePlateOptions) -> Bool { o.arrange && !arrangeLocked(o) }

    static func degrees(_ d: Int) -> String { "\(d)°" }

    /// One line saying what the plate controls will do, shown in the section header: "As in the file" when nothing changed.
    static func summary(_ o: SlicePlateOptions, isProject: Bool) -> String {
        var parts: [String] = []
        if isProject, o.plate != 0 { parts.append("plate \(o.plate) only") }
        // While a tip or a turn is set the hub slices unarranged whatever he chose, so his remembered Arrange-off is not announced.
        if !o.arrange, !arrangeLocked(o) { parts.append("kept where the file puts it") }
        if o.orient { parts.append("auto-oriented") }
        if o.rotateZ != 0 { parts.append("turned \(degrees(o.rotateZ))") }
        if o.rotateX != 0 || o.rotateY != 0 { parts.append("tipped \(degrees(o.rotateX)) on X and \(degrees(o.rotateY)) on Y") }
        if o.scalePercent != 100 { parts.append("\(o.scalePercent)% size") }
        if !isProject, o.copies > 1 { parts.append("\(o.copies) copies") }
        guard let first = parts.first else { return "As in the file" }
        return ([first.prefix(1).uppercased() + first.dropFirst()] + parts.dropFirst()).joined(separator: ", ")
    }
}

/// THE PLATE: which plate of a project, arrange, auto-orient, rotate, size and copies. Nothing here
/// slices: it changes what the Slice button will ask for. Left alone, the slice is exactly what it always was.
struct SlicePlateSection: View {
    @ObservedObject var model: SliceFlowModel
    @State private var open: Bool

    /// Starts folded: the section is one line until the customer wants it. `startOpen` is for screenshots and tests.
    init(model: SliceFlowModel, startOpen: Bool = false) {
        self.model = model
        _open = State(initialValue: startOpen)
    }

    var body: some View {
        let o = model.plateOptions
        VStack(alignment: .leading, spacing: 8) {
            SectionLabel("Plate").accessibilityAddTraits(.isHeader)
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 10) {
                    Button { withAnimation { open.toggle() } } label: {
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(SlicePlateText.summary(o, isProject: model.isProject))
                                    .font(.ppBodyMedium).foregroundStyle(Theme.text)
                                    .fixedSize(horizontal: false, vertical: true)
                                    .accessibilityIdentifier("slicePlateSummary")
                                Text(open ? "Arrange, orient, rotate, size\(model.isProject ? " and which plate" : " and copies")"
                                          : "Tap to arrange, orient, rotate or resize")
                                    .font(.ppCaption).foregroundStyle(Theme.muted)
                            }
                            Spacer()
                            Image(systemName: open ? "chevron.up" : "chevron.down").foregroundStyle(Theme.muted)
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("slicePlateOpen")
                    if open { controls }
                }
            }
            // A CONTAINER, so the card's own controls stay separate elements. Without it the card became ONE element named
            // after its first button ("As in the file, Tap to arrange..."), and the Open button, the switches and the steppers
            // inside it were not reachable by VoiceOver or by the UX sweep (SweepSliceUITests).
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("slicePlateCard")
        }
    }

    @ViewBuilder private var controls: some View {
        let o = model.plateOptions
        if let choices = SlicePlateText.plateChoices(isProject: model.isProject, knownCount: model.knownPlateCount) {
            HStack {
                Text("Which plate").font(.ppBody).foregroundStyle(Theme.text)
                Spacer()
                Picker("Which plate", selection: $model.plateOptions.plate) {
                    ForEach(choices, id: \.self) { Text(SlicePlateText.plateLabel($0)).tag($0) }
                }
                .pickerStyle(.menu)
                .accessibilityIdentifier("slicePlatePicker")
            }
            Text(model.knownPlateCount == nil
                 ? "All plates slices every plate and sends the first to the queue. A plate number past the file's last plate will fail, and say so."
                 : "This file has \(model.knownPlateCount ?? 0) plates. All plates sends the first to the queue.")
                .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
        }
        let locked = SlicePlateText.arrangeLocked(o)
        Toggle("Arrange on the plate", isOn: Binding(
            get: { SlicePlateText.arrangeShown(model.plateOptions) },
            set: { model.plateOptions.arrange = $0 }))
            .font(.ppBody).disabled(locked)
            .accessibilityIdentifier("slicePlateArrange")
        Text(locked ? SlicePlateText.arrangeOffWhileTurned
             : o.arrange ? "Orca packs the objects onto the plate." : "The objects stay exactly where the file puts them.")
            .font(.ppCaption).foregroundStyle(Theme.muted)
        Toggle("Auto-orient", isOn: $model.plateOptions.orient).font(.ppBody)
            .accessibilityIdentifier("slicePlateOrient")
        Text("Orca turns each object onto the side it prints best on.")
            .font(.ppCaption).foregroundStyle(Theme.muted)
        stepper("Turn on the plate", value: $model.plateOptions.rotateZ, range: -180...180, step: 15,
                text: SlicePlateText.degrees(o.rotateZ), id: "slicePlateRotateZ")
        stepper("Tip forward (X)", value: $model.plateOptions.rotateX, range: -180...180, step: 15,
                text: SlicePlateText.degrees(o.rotateX), id: "slicePlateRotateX")
        stepper("Tip sideways (Y)", value: $model.plateOptions.rotateY, range: -180...180, step: 15,
                text: SlicePlateText.degrees(o.rotateY), id: "slicePlateRotateY")
        stepper("Size", value: $model.plateOptions.scalePercent, range: 10...1000, step: 5,
                text: "\(o.scalePercent)%", id: "slicePlateScale")
        if model.isProject {
            Text("For copies of a project, use Copies on the model's 3D view: it packs them to fit this bed.")
                .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
        } else {
            stepper("Copies", value: $model.plateOptions.copies, range: 1...100, step: 1,
                    text: "\(o.copies)", id: "slicePlateCopies")
        }
        if !o.isDefault {
            Button("Put the plate back as in the file") { model.plateOptions = SlicePlateOptions() }
                .font(.ppCaptionSemi).accessibilityIdentifier("slicePlateReset")
        }
    }

    private func stepper(_ title: String, value: Binding<Int>, range: ClosedRange<Int>, step: Int, text: String, id: String) -> some View {
        Stepper(value: value, in: range, step: step) {
            HStack {
                Text(title).font(.ppBody).foregroundStyle(Theme.text)
                Spacer()
                Text(text).font(.ppBodyMedium.monospacedDigit()).foregroundStyle(Theme.text)
            }
        }
        .accessibilityIdentifier(id)
    }
}
