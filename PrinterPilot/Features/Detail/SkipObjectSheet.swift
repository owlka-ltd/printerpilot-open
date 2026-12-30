import SwiftUI

/// SKIP AN OBJECT, ON A PLATE MAP (phone-03b): tap the one to stop printing, see it against the live camera, and the button
/// names it ("Skip tree 5"). One object, once, and the words say it cannot be brought back.
///
/// A plate of more than `simpleLimit` objects (a 75-part tray) opens the full skip screen (`ObjectSkipView`) instead, which
/// keeps its zoom, search and several-at-once: those are what a crowded plate needs, and a numbered dot each would not fit.
struct SkipObjectSheet: View {
    let printer: Printer
    let hub: HubAPI
    let store: HubStore

    static let simpleLimit = 12

    @Environment(\.dismiss) private var dismiss
    @StateObject private var commands: PrinterCommandModel
    @State private var objects: [PrintObject] = []
    @State private var bed = (width: CGFloat(500), height: CGFloat(500))
    @State private var picked: String?
    @State private var loading = true
    @State private var problem: String?

    init(printer: Printer, hub: HubAPI, store: HubStore) {
        self.printer = printer; self.hub = hub; self.store = store
        let id = printer.id
        _commands = StateObject(wrappedValue: PrinterCommandModel(
            hub: hub, hubProvider: { [weak store] in store?.hub }, printerId: id,
            printerProvider: { [weak store] in store?.printer(id: id) },
            onChanged: { [weak store] in await store?.reload(id: id) }))
    }

    private var live: [PrintObject] { objects.filter { !$0.isExcluded } }
    private var chosen: PrintObject? { objects.first { $0.name == picked } }

    var body: some View {
        Group {
            if !loading && objects.count > Self.simpleLimit {
                ObjectSkipView(printer: printer, hub: hub, store: store)
            } else {
                content
            }
        }
        .task { await load() }
    }

    private var content: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("Skip an object").font(.ppTitle).foregroundStyle(Theme.text)
            Text("Tap the one to stop printing. The rest carry on.").font(.ppCaption).foregroundStyle(Theme.muted).padding(.top, 2)
            if loading {
                ProgressView().tint(Theme.mark).frame(maxWidth: .infinity, minHeight: 220)
            } else if let problem {
                Text(problem).font(.ppBody).foregroundStyle(Theme.muted).frame(maxWidth: .infinity, minHeight: 120)
            } else {
                plate.padding(.top, 12)
                if let o = chosen { chosenCard(o).padding(.top, 12) }
                HStack(spacing: 8) {
                    Button("Cancel") { dismiss() }.rdButton(.sec, .big, wide: true).accessibilityIdentifier("skipCancel")
                    Button(chosen.map { "Skip \($0.displayName.lowercasedFirst)" } ?? "Pick one to skip") { Task { await skip() } }
                        .rdButton(.solidStop, .big, wide: true)
                        .disabled(chosen == nil || live.count <= 1 || commands.isBusy)
                        .opacity(chosen == nil ? 0.5 : 1)
                        .accessibilityIdentifier("skipThisOne")
                }
                .padding(.top, 14)
                Text(live.count <= 1 && chosen != nil ? SkipPlan.endPrintWarning : "A skipped object cannot be brought back in this print.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity).padding(.top, 8)
                if let b = commands.banner {
                    Text(b.text).font(.ppCaption).foregroundStyle(b.kind == .error ? Theme.danger : Theme.success).padding(.top, 6)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, Theme.pad).padding(.top, 22)
        .background(Theme.bg.ignoresSafeArea())
        .sheet(item: $commands.pending) { approval in
            ApprovalCardView(approval: approval, printerName: printer.name,
                             onApprove: { Task { await commands.approve(); await load() } }, onDecline: { commands.decline() })
                .presentationDetents([.fraction(0.82), .large])
        }
        .uiProbe("skipObjectSheet")
    }

    /// The plate, front at the bottom, each object a numbered dot where it sits; the one picked in amber.
    private var plate: some View {
        VStack(spacing: 8) {
            GeometryReader { g in
                let size = PlateMap.size(for: bed, in: CGSize(width: g.size.width - 24, height: 230))
                let r = PlateMap.dotRadius(count: objects.count, plate: size)
                ZStack(alignment: .topLeading) {
                    RoundedRectangle(cornerRadius: 18, style: .continuous).fill(Theme.chartSurface)
                        .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous).stroke(Theme.border, lineWidth: 2))
                    ForEach(objects) { o in
                        let c = BedMap.screenPoint(o.center, map: size, bed: bed)
                        Button { if !o.isExcluded { picked = o.name } } label: {
                            ZStack {
                                Circle().fill(o.isExcluded ? Theme.border : (picked == o.name ? RD.warnWash : RD.okWash))
                                Circle().stroke(o.isExcluded ? Theme.muted : (picked == o.name ? RD.warnMark : Theme.success),
                                                lineWidth: picked == o.name ? 4 : 2.5)
                                Text(o.isExcluded ? "×" : "\(o.number)").font(.pp(.bold, r * 0.7, relativeTo: .title))
                                    .foregroundStyle(o.isExcluded ? Theme.muted : Theme.text)
                            }
                            .frame(width: r * 2, height: r * 2)
                        }
                        .buttonStyle(.plain)
                        .disabled(o.isExcluded)
                        .position(x: c.x, y: c.y)
                        .accessibilityLabel("\(o.displayName)\(o.isExcluded ? ", already skipped" : "")")
                        .accessibilityIdentifier("plateObject-\(o.number)")
                    }
                }
                .frame(width: size.width, height: size.height)
                .frame(maxWidth: .infinity)
            }
            .frame(height: PlateMap.size(for: bed, in: CGSize(width: UIScreen.main.bounds.width - 2 * Theme.pad - 56, height: 230)).height)
            Text("FRONT OF THE PRINTER").font(.pp(.semibold, 12, relativeTo: .caption)).kerning(0.6).foregroundStyle(Theme.muted)
        }
        .padding(16)
        .background(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(Theme.surface))
        .uiProbe("plateMap")
    }

    private func chosenCard(_ o: PrintObject) -> some View {
        HStack(spacing: 12) {
            if let cam = printer.cameras.first {
                CardCamera(camera: cam, isActive: true, recorded: nil, short: true, tagPadding: 4)
                    .frame(width: 92, height: 64)
                    .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            }
            VStack(alignment: .leading, spacing: 2) {
                Text("\(o.displayName.capitalisedFirst), \(PlateMap.whereWords(o.center, bed: bed))")
                    .font(.pp(.semibold, 15, relativeTo: .headline)).foregroundStyle(Theme.text)
                Text("The file names \(objects.count) objects, so the printer knows which is which.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
        .padding(12)
        .background(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(Theme.surface))
        .accessibilityElement(children: .contain)   // keeps the ids of the controls inside it
        .accessibilityIdentifier("skipChosen")
    }

    private func load() async {
        loading = true
        do {
            let r = try await hub.objects(printerId: printer.id)
            objects = PrintObject.from(r)
            if let b = r.bed { bed = (CGFloat(b.width), CGFloat(b.height)) }
            problem = objects.isEmpty ? "The file does not name its objects, so there is nothing to pick here." : nil
        } catch {
            problem = SkipPlan.loadFailureText(error)
        }
        if let p = picked, !live.contains(where: { $0.name == p }) { picked = nil }
        loading = false
    }

    /// The button named the object and the words said it cannot be undone, so the hub's own card for the same skip is
    /// answered for him (`runConfirmed`), as the full skip screen does.
    private func skip() async {
        guard let o = chosen, !o.isExcluded, live.count > 1 else { return }
        await commands.runConfirmed("exclude_object", args: ["names": .array([.string(o.name)])])
        if commands.pending == nil, commands.lastResult?.error == nil { dismiss() }
    }
}

/// The plate map's geometry and words, pure.
enum PlateMap {
    static func size(for bed: (width: CGFloat, height: CGFloat), in available: CGSize) -> CGSize {
        let s = min(available.width / max(bed.width, 1), available.height / max(bed.height, 1))
        return CGSize(width: bed.width * s, height: bed.height * s)
    }

    /// Big dots for a few objects, smaller for more, never under 16 pt.
    static func dotRadius(count: Int, plate: CGSize) -> CGFloat {
        let n = max(count, 1)
        let perRow = ceil(sqrt(Double(n)))
        let cell = min(plate.width, plate.height) / CGFloat(perRow + 1)
        return max(16, min(34, cell * 0.42))
    }

    /// "front middle", "back left": where on the plate, as he would say it standing at the printer.
    static func whereWords(_ c: CGPoint, bed: (width: CGFloat, height: CGFloat)) -> String {
        let fy = c.y / max(bed.height, 1), fx = c.x / max(bed.width, 1)
        let depth = fy < 0.4 ? "front" : (fy > 0.6 ? "back" : "centre")
        let side = fx < 0.4 ? "left" : (fx > 0.6 ? "right" : "middle")
        return depth == "centre" && side == "middle" ? "in the middle" : "\(depth) \(side)"
    }
}

private extension String {
    var capitalisedFirst: String { prefix(1).uppercased() + dropFirst() }
    var lowercasedFirst: String { prefix(1).lowercased() + dropFirst() }
}
