import ClaudeTabUI
import SwiftUI

/// NAMED NUMBERS THAT DRIVE THE PART (hub, "Variables and formulas"). A design may carry `variables` (each a number or a formula
/// over the others) and `links` (a number in a step, or a sketch measurement, that follows a formula). The hub works them out and
/// writes every linked number into its field before it checks or builds anything; the app holds the two lists, shows the hub's
/// worked-out value and its sentence when it could not work one out, and never evaluates a formula itself.
struct CadVariableDraft: Equatable, Identifiable {
    var name: String
    /// A plain number, or nil when it is a formula.
    var value: Double?
    var formula: String?
    var id: String { name }

    var isFormula: Bool { !(formula ?? "").isEmpty }

    /// What the hub is sent: a number, or a formula (the value a formula works out to is the hub's to say).
    var document: CadValue {
        if let f = formula, !f.isEmpty { return .object(["name": .string(name), "formula": .string(f)]) }
        return .object(["name": .string(name), "value": .number(value ?? 0)])
    }

    /// From a part document's `variables`. A formula variable is stored by the hub WITH the value it works out to; only the
    /// formula is kept here, so it is not sent back as two disagreeing definitions.
    static func list(_ v: CadValue?) -> [CadVariableDraft] {
        (v?.array ?? []).compactMap { e in
            guard let o = e.object, let n = o["name"]?.string else { return nil }
            let f = o["formula"]?.string
            return CadVariableDraft(name: n, value: (f ?? "").isEmpty ? o["value"]?.number : nil, formula: (f ?? "").isEmpty ? nil : f)
        }
    }
}

enum CadLinks {
    /// `<step>.<field>`, `<step>.<field>.<index>`, `<step>.params.<name>`, `<step>.<sketch field>.<rule id>`: the names numbers
    /// already have in a `set` change.
    static func key(step: String, field: String, index: Int? = nil) -> String {
        index.map { "\(step).\(field).\($0)" } ?? "\(step).\(field)"
    }

    /// The links that still point at something: a step that was deleted, or a sketch measurement that was taken away, takes its
    /// link with it, so the hub is never sent a link to nothing (which it refuses).
    static func pruned(_ links: [String: String], steps: [CadStep]) -> [String: String] {
        links.filter { key, _ in
            let parts = key.split(separator: ".", maxSplits: 2).map(String.init)
            guard let sid = parts.first, let step = steps.first(where: { $0.id == sid }) else { return false }
            guard parts.count == 3, let field = step.values[parts[1]], let sketch = CadSketch(field) else { return true }
            return sketch.rule(parts[2]) != nil
        }
    }

    /// The variable names a formula mentions, read as words (letters, digits, `_`). Used only to say what follows what.
    static func names(in formula: String) -> Set<String> {
        Set(formula.split { !($0.isLetter || $0.isNumber || $0 == "_") }.map(String.init).filter { $0.first?.isLetter == true })
    }
}

// MARK: - Link chip and sheet

/// The small "follows a formula" chip on a number. Linked: the formula in a filled chip; not linked: an outline "ƒx" to link it.
struct CadLinkChip: View {
    let formula: String?
    let action: () -> Void
    var identifier = "cadLinkChip"

    var body: some View {
        Button(action: action) {
            HStack(spacing: 3) {
                Text("ƒx").font(.system(size: 12, weight: .bold, design: .serif)).italic()
                if let f = formula { Text(f).font(.ppMicro).lineLimit(1) }
            }
            .padding(.horizontal, 8).padding(.vertical, 4)
            .foregroundStyle(formula == nil ? Theme.muted : Theme.onMark)
            .background(Capsule().fill(formula == nil ? Color.clear : Theme.purple.opacity(0.85)))
            .overlay(Capsule().stroke(formula == nil ? Theme.border : Color.clear, lineWidth: 1))
        }
        .buttonStyle(.borderless)
        .accessibilityLabel(formula.map { "Follows \($0). Change or stop following." } ?? "Follow a variable")
        .accessibilityIdentifier(identifier)
        .uiProbe(identifier)
    }
}

/// Pick a variable, type a formula, make a new variable from this number, or stop following one.
struct CadLinkSheet: View {
    let title: String
    let current: Double?
    let unit: String
    let formula: String?
    let variables: [CadVariable]
    let spec: CadVariablesSpec
    let onLink: (String?) -> Void
    /// Makes a variable holding `current` with this name, and links to it. nil hides the choice.
    var onMakeVariable: ((String) -> Void)? = nil
    @Environment(\.dismiss) private var dismiss
    @State private var typed = ""
    @State private var newName = ""

    var body: some View {
        NavigationStack {
            List {
                if !variables.isEmpty {
                    Section("Follow a variable") {
                        ForEach(variables) { v in
                            Button { onLink(v.name); dismiss() } label: {
                                HStack {
                                    Text(v.name).font(.ppBodyMedium.monospaced()).foregroundStyle(Theme.text)
                                    Spacer()
                                    if let x = v.value { Text(ShapeFormat.number((x * 100).rounded() / 100)).font(.ppCaption).foregroundStyle(Theme.muted) }
                                    if formula == v.name { Image(systemName: "checkmark").foregroundStyle(Theme.markStrong) }
                                }
                            }
                            .accessibilityIdentifier("cadLinkTo-\(v.name)")
                        }
                    }
                }
                Section {
                    TextField("e.g. width / 2 + 3", text: $typed)
                        .font(.ppBody.monospaced())
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                        .accessibilityIdentifier("cadLinkFormula")
                    Button("Follow this formula") { onLink(typed); dismiss() }
                        .disabled(typed.trimmingCharacters(in: .whitespaces).isEmpty || typed.count > spec.maxCharacters)
                        .accessibilityIdentifier("cadLinkFormulaApply")
                } header: { Text("Or a formula") } footer: {
                    Text("Numbers, variable names, + − × ÷ (* /), ^, brackets, and \(spec.functions.joined(separator: ", ")). Angles in degrees. Your Mac works it out.")
                }
                if let onMakeVariable, formula == nil, let current {
                    Section {
                        TextField("name, e.g. width", text: $newName)
                            .font(.ppBody.monospaced())
                            .textInputAutocapitalization(.never).autocorrectionDisabled()
                            .accessibilityIdentifier("cadLinkNewName")
                        let why = spec.problem(withName: newName, taken: variables.map(\.name))
                        if let why, !newName.isEmpty { Text(why).font(.ppCaption).foregroundStyle(Theme.danger) }
                        Button("Make a variable of \(ShapeFormat.number((current * 100).rounded() / 100))\(unit == "degrees" ? "°" : " " + unit)") {
                            onMakeVariable(newName); dismiss()
                        }
                        .disabled(why != nil)
                        .accessibilityIdentifier("cadLinkMakeVariable")
                    } header: { Text("New variable from this number") }
                }
                if formula != nil {
                    Section {
                        Button("Stop following", role: .destructive) { onLink(nil); dismiss() }
                            .accessibilityIdentifier("cadUnlink")
                    } footer: { Text("The number keeps its present value and can be changed by hand again.") }
                }
            }
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button(role: .close) { dismiss() } } }
            .onAppear { typed = formula ?? "" }
        }
        .presentationDetents([.medium, .large])
    }
}

// MARK: - The Variables card

/// THE DESIGN'S VARIABLES, on the step list: each with its number or formula, what the Mac worked it out to, and the Mac's sentence
/// when it could not. Shown only when the Mac's design language has variables.
struct CadVariablesSection: View {
    @ObservedObject var model: CadWorkbenchModel
    /// The state lives in the workbench, and the sheets and the delete question hang off ITS root view (`CadVariablesPresenters`): a
    /// sheet attached to a row of this List was torn down with the row, and took the workbench's whole full-screen cover with it.
    @Binding var editing: CadVariableDraft?
    @Binding var adding: Bool
    @Binding var deleting: CadVariableDraft?

    var body: some View {
        Section {
            if model.draft.variables.isEmpty {
                Text("A variable is a named number, like width, that sizes can follow. Change it once and everything that follows it changes.")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
                    .accessibilityIdentifier("cadNoVariables")
            }
            ForEach(model.draft.variables) { v in
                Button { editing = v } label: { row(v) }
                    .buttonStyle(.borderless)
                    .swipeActions(edge: .trailing) {
                        Button { deleting = v } label: { Label("Delete", systemImage: "trash") }.tint(Theme.danger)     // not .destructive: see AskFirstSwipeTests
                    }
                    .accessibilityIdentifier("cadVariable-\(v.name)")
                    .uiProbe("cadVariable-\(v.name)")
            }
            Button { adding = true } label: { Label("Add a variable", systemImage: "plus") }
                .disabled(model.draft.variables.count >= (model.vocabulary?.variables?.maxVariables ?? 40))
                .accessibilityIdentifier("cadAddVariable")
                .uiProbe("cadAddVariable")
        } header: {
            Text("Variables").accessibilityAddTraits(.isHeader)
        }
    }

}

/// The variable sheets and the delete question, attached to the workbench's root view (see `CadVariablesSection`).
struct CadVariablesPresenters: ViewModifier {
    @ObservedObject var model: CadWorkbenchModel
    @Binding var editing: CadVariableDraft?
    @Binding var adding: Bool
    @Binding var deleting: CadVariableDraft?

    func body(content: Content) -> some View {
        content
            .sheet(item: $editing) { v in
                CadVariableSheet(model: model, editing: v)
            }
            .sheet(isPresented: $adding) { CadVariableSheet(model: model, editing: nil) }
            .confirmationDialog("Delete \(deleting?.name ?? "")?", isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } }),
                                titleVisibility: .visible) {
                Button("Delete", role: .destructive) { if let d = deleting { model.removeVariable(d.name) }; deleting = nil }
            } message: {
                let n = deleting.map { model.followers(of: $0.name) } ?? 0
                Text(n == 0 ? "Nothing follows it." : "\(n) number\(n == 1 ? "" : "s") follow\(n == 1 ? "s" : "") it. They keep their present values.")
            }
    }
}

extension CadVariablesSection {
    private func row(_ v: CadVariableDraft) -> some View {
        let hub = model.workedOut(v)
        return VStack(alignment: .leading, spacing: 3) {
            HStack(alignment: .firstTextBaseline) {
                Text(v.name).font(.ppBodyMedium.monospaced()).foregroundStyle(Theme.text)
                Spacer(minLength: 8)
                Text(v.isFormula ? "= \(v.formula ?? "")" : ShapeFormat.number(v.value ?? 0))
                    .font(.ppBodyMedium.monospaced()).foregroundStyle(v.isFormula ? Theme.purple : Theme.mark).lineLimit(1)
            }
            if let p = hub?.problem, !p.isEmpty {
                Text(p).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("cadVariableProblem-\(v.name)")
            } else if v.isFormula {
                Text(hub?.value.map { "works out to \(ShapeFormat.number(($0 * 1000).rounded() / 1000))" } ?? "Worked out by your Mac when the model updates.")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
                    .accessibilityIdentifier("cadVariableValue-\(v.name)")
            }
            let n = model.followers(of: v.name)
            if n > 0 { Text("\(n) number\(n == 1 ? "" : "s") follow\(n == 1 ? "s" : "") it").font(.ppMicro).foregroundStyle(Theme.muted) }
        }
        .contentShape(Rectangle())
    }
}

/// Add or change one variable: a number, or a formula over the others.
struct CadVariableSheet: View {
    @ObservedObject var model: CadWorkbenchModel
    let editing: CadVariableDraft?
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""
    @State private var isFormula = false
    @State private var number = ""
    @State private var formula = ""

    private var spec: CadVariablesSpec? { model.vocabulary?.variables }
    private var nameProblem: String? {
        guard editing == nil, let spec else { return nil }
        return spec.problem(withName: name, taken: model.draft.variables.map(\.name))
    }
    private var valueProblem: String? {
        if isFormula {
            if formula.trimmingCharacters(in: .whitespaces).isEmpty { return "Type a formula." }
            if formula.count > (spec?.maxCharacters ?? 120) { return "A formula can be up to \(spec?.maxCharacters ?? 120) characters." }
            return nil
        }
        return Double(number.replacingOccurrences(of: ",", with: ".")) == nil ? "Type a number." : nil
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("name, e.g. width", text: $name)
                        .font(.ppBody.monospaced())
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                        .disabled(editing != nil)
                        .accessibilityIdentifier("cadVariableName")
                    if let p = nameProblem, !name.isEmpty { Text(p).font(.ppCaption).foregroundStyle(Theme.danger) }
                } footer: {
                    if editing != nil { Text("To rename a variable, add a new one and point the numbers at it.") }
                }
                Section {
                    AppSegmentedPicker("Kind", selection: $isFormula) {
                        Text("A number").tag(false)
                        Text("A formula").tag(true)
                    }
                    .accessibilityIdentifier("cadVariableKind")
                    if isFormula {
                        TextField("e.g. pen_d * 3 + 2 * wall", text: $formula)
                            .font(.ppBody.monospaced())
                            .textInputAutocapitalization(.never).autocorrectionDisabled()
                            .accessibilityIdentifier("cadVariableFormula")
                    } else {
                        TextField("e.g. 40", text: $number)
                            .keyboardType(.numbersAndPunctuation)
                            .font(.ppBody.monospaced())
                            .accessibilityIdentifier("cadVariableNumber")
                    }
                } footer: {
                    if let spec { Text("Formulas use numbers, other variables, + − * / ^, brackets and \(spec.functions.joined(separator: ", ")). Your Mac works them out.") }
                }
            }
            .navigationTitle(editing == nil ? "New variable" : editing!.name)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Save") { save(); dismiss() }
                        .disabled(nameProblem != nil || valueProblem != nil)
                        .accessibilityIdentifier("cadVariableSave")
                }
            }
            .onAppear {
                guard let v = editing else { return }
                name = v.name; isFormula = v.isFormula
                formula = v.formula ?? ""; number = v.value.map(ShapeFormat.number) ?? ""
            }
        }
        .presentationDetents([.medium, .large])
    }

    private func save() {
        let v = CadVariableDraft(name: editing?.name ?? name,
                                 value: isFormula ? nil : Double(number.replacingOccurrences(of: ",", with: ".")),
                                 formula: isFormula ? formula.trimmingCharacters(in: .whitespaces) : nil)
        model.setVariable(v)
    }
}
