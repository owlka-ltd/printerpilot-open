import SwiftUI
import UIKit

/// The printer's picture, best first (`PrinterImageSource`): a photo the customer took of their own
/// printer (not built yet; `customerPhoto` is the rung), the photo we ship for this brand and
/// model, an image the hub supplies, and last our line art. The customer is never asked for a
/// photo. A missing or failed image shows the next rung rather than an empty box.
struct PrinterThumb: View {
    let printer: Printer
    var tint: Color? = nil
    var lineWidth: CGFloat = 2.2

    @EnvironmentObject private var app: AppModel
    @State private var hubImage: UIImage?

    private var resolvedTint: Color {
        tint ?? printer.colour.map { Color(hex: $0) } ?? BrandTint.color(for: printer.brand)
    }

    /// The customer's own photo of this printer. Nothing stores one yet, so this is always nil.
    private var customerPhoto: UIImage? { nil }

    private var source: PrinterImageSource {
        let bundled = (PrinterImageResolver.shared.resolve(printer)?.asset).flatMap { UIImage(named: $0) != nil ? $0 : nil }
        return .pick(customerPhoto: customerPhoto != nil, bundledAsset: bundled,
                     hubUrl: hubImage != nil ? printer.imageUrl : nil)
    }

    var body: some View {
        Group {
            switch source {
            case .customer:
                if let img = customerPhoto { photo(img) }
            case .bundled(let name):
                if let img = UIImage(named: name) { photo(img) }
            case .hub:
                if let img = hubImage { photo(img) }
            case .glyph:
                PrinterIllustration(shape: printer.shape, tint: resolvedTint, lineWidth: lineWidth)
            }
        }
        .task(id: printer.imageUrl) { await load() }
    }

    /// Every photo sits in the same hairline-edged tile, so a white-background shot and a dark one
    /// read as the same kind of thing on a light or a dark card.
    private func photo(_ img: UIImage) -> some View {
        Image(uiImage: img).resizable().scaledToFit()
            .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 6, style: .continuous).stroke(Theme.border, lineWidth: 1))
            // A photo of the printer opens full screen when tapped. The line-art glyph is not a photo and does not.
            .opensFullScreen(image: img, title: printer.name)
            .accessibilityHidden(true)
    }

    private func load() async {
        guard let url = printer.imageUrl, let hub = app.hub else { hubImage = nil; return }
        if let hit = ImageCache.shared.image(for: url) { hubImage = hit; return }
        if let data = try? await hub.imageData(urlString: url), let img = UIImage(data: data) {
            ImageCache.shared.set(img, for: url)
            hubImage = img
        }
    }
}

/// Filament swatches for a printer (AMS trays, U1 toolheads). Lives on the printer's own page
/// now; the Printers screen no longer carries it.
struct MaterialsStrip: View {
    let printer: Printer
    /// Up to this many reels sit on one line, exactly as before. More (an H3C's AMS holds nine) wrap into rows of
    /// `perRow`, because nine swatches on one line overflow a phone card.
    static let oneLineMax = 6
    static let perRow = 5

    var body: some View {
        if printer.materials.count > Self.oneLineMax {
            VStack(alignment: .leading, spacing: 8) {
                ForEach(Array(GridRows.chunk(printer.materials, Self.perRow).enumerated()), id: \.offset) { _, row in
                    HStack(spacing: 12) {
                        ForEach(row) { m in swatch(m) }
                        Spacer(minLength: 0)
                    }
                }
            }
        } else {
            HStack(spacing: 12) {
                ForEach(printer.materials) { m in swatch(m) }
                Spacer(minLength: 0)
            }
        }
    }

    private func swatch(_ m: Printer.Material) -> some View {
        HStack(spacing: 6) {
            ZStack {
                ReelDot(hex: m.colourHex ?? Theme.unknownFilamentHex, typedIn: m.colourIsTypedIn).frame(width: 18, height: 18)
                    .overlay(Circle().stroke(Theme.border, lineWidth: 1))
                if m.active { Circle().stroke(Theme.mark, lineWidth: 2).frame(width: 25, height: 25) }
            }
            .frame(width: 26, height: 26)
            if printer.materials.count == 1, let t = m.type {
                Text(t + (m.shownRemainingPct.map { " \(Int($0))%" } ?? "")).font(.ppCaption).foregroundStyle(Theme.darkGrey)
            } else if let low = m.shownRemainingPct, low < 10 {
                Text("\(Int(low))%").font(.ppCaptionSemi).foregroundStyle(Theme.danger)
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(m.name ?? m.type ?? "Filament") \(m.label ?? "slot \(m.slot.value)")\(m.active ? ", in use" : "")\(m.colourIsTypedIn ? ", colour typed in, not read" : "")")
        .uiProbe("materialSwatch-\(m.slot.value)")
    }
}

/// How much is left on the reels in this printer's slots, under the swatches that already name the filament.
///
/// WHY IT LIVES HERE AND NOWHERE ELSE. The user asked, so a figure he cannot see tracks nothing -- but a dedicated
/// filament screen is a feature he did not ask for, and the spool-tracker category is already dozens of near-identical
/// App Store apps deep. So this is added to the card that already shows the loaded filament, and there is no new
/// screen, tab or destination.
///
/// THE ONE RULE. A reel whose level is not known shows NO NUMBER where a figure goes -- see `FilamentLeft`. The
/// hub's own `confidenceText` is shown verbatim under every figure, because a number the customer cannot trace
/// to a source is what would make this feature a liability rather than a help.
struct FilamentLeftRows: View {
    /// The whole answer, so this view can tell "the printer named no slots" from "there are no reels". Those are
    /// different, and on a single-extruder machine the first must still offer to track a reel.
    let filament: PrinterFilament
    /// Tapping a row is the ONLY way to correct a reel: there is no separate editing destination.
    let onCorrect: (PrinterFilament.Slot) -> Void
    /// A reel set on the printer's own screen: the answer to "How full is this reel?". Throws the hub's refusal, which the line
    /// shows word for word. Nil from a screen that cannot send it (no line is drawn then).
    var onFullness: ((PrinterFilament.Slot, Double) async throws -> Void)? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if filament.rows.isEmpty {
                // We hold nothing and the printer named nothing. One extruder means one reel, so offer it --
                // with NO slot label, because the printer never gave us a slot number to show.
                Button { onCorrect(.init(slot: PrinterFilament.singleExtruderSlot, reel: nil, canAdopt: true,
                                         loaded: nil)) } label: {
                    notSetUp(label: nil, loaded: nil)
                }
                .buttonStyle(.plain)
                .accessibilityHint("Add the reel that is loaded, and PrinterPilot will track what is left")
            } else {
                ForEach(filament.rows) { slot in
                    VStack(alignment: .leading, spacing: 6) {
                        Button { onCorrect(slot) } label: {
                            if let reel = slot.reel {
                                row(slot, reel)
                            } else {
                                notSetUp(label: filament.showsSlotLabels ? slot.placeName : nil,
                                         loaded: slot.loaded)
                            }
                        }
                        .buttonStyle(.plain)
                        .accessibilityHint(slot.reel == nil ? "Add the reel that is in this slot"
                                                            : "Correct this reel, or say you have weighed it")
                        if let choices = slot.fullnessLine, let onFullness {
                            FullnessLine(slot: slot, choices: choices) { try await onFullness(slot, $0) }
                        }
                    }
                }
            }
        }
    }

    /// No reel set up yet. Deliberately quiet: it is an offer, not a warning, and it says plainly that nothing is
    /// being tracked rather than showing a 0. `label` is nil when the printer named no slot.
    ///
    /// `loaded` IS WHY THIS ROW STOPPED CONTRADICTING THE SWATCHES ABOVE IT. A Bambu A1 showed four coloured
    /// dots read live from its AMS Lite -- blue, black, brown, pink -- and directly beneath them four rows
    /// reading "Slot 0 No reel set up Add one". Both halves were drawn from the same card and disagreed, which is
    /// worse than either alone.
    ///
    /// The cause was two sources, only one of which was being read. The dots come from
    /// `printer.materials` (the printer's own tray report). These rows come from `/filament`, whose
    /// every slot carries BOTH the hub's reel ledger (`reel`, empty until the customer adds one) and
    /// the printer's own answer (`loaded`). This view tested `reel == nil` and ignored `loaded`
    /// entirely, so it announced "nothing here" over a slot the printer had just described.
    ///
    /// So when the printer has told us what is in the slot, say that, and offer the tracking as the
    /// next step rather than as a correction of an absence.
    ///
    /// WHAT IT STILL MUST NOT DO IS SHOW A FIGURE. An AMS Lite reports `remain: 100` for any spool it cannot
    /// read, which is a placeholder and not a measurement -- all four of the user's slots report exactly 100, two
    /// of them with no RFID at all. Printing that as "100%" would invent the very number this feature exists to
    /// track honestly, so the name is shown and the level is not.
    private func notSetUp(label: String?, loaded: PrinterFilament.Slot.Loaded?) -> some View {
        // Trimmed to nil, not just `??`: a Bambu reports `tray_sub_brands` as an EMPTY STRING for an
        // unbranded spool, and `??` only falls through on nil, so a blank label would render where
        // the filament's name goes. An empty name is the same fact as no name.
        let loadedName = [loaded?.name, loaded?.type]
            .compactMap { $0?.trimmingCharacters(in: .whitespacesAndNewlines) }
            .first { !$0.isEmpty }
        return HStack(alignment: .firstTextBaseline, spacing: 6) {
            if let label { Text(label).font(.ppMicro).foregroundStyle(Theme.muted) }
            if let loadedName {
                Text(loadedName).font(.ppCaption).foregroundStyle(Theme.darkGrey)
                Text("not tracked").font(.ppCaption).foregroundStyle(Theme.muted)
            } else {
                Text("No reel set up").font(.ppCaption).foregroundStyle(Theme.muted)
            }
            Spacer(minLength: 4)
            Text(loadedName == nil ? "Add one" : "Track it").font(.ppCaptionSemi).foregroundStyle(Theme.markStrong)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
        .accessibilityLabel(Self.notSetUpLabel(label: label, loadedName: loadedName))
    }

    /// Pulled out so the sentence a screen-reader gets is testable without a view.
    static func notSetUpLabel(label: String?, loadedName: String?) -> String {
        let who = label.map { $0 + " has" } ?? "This printer has"
        guard let loadedName else { return "\(who) no reel set up. Add one to track what is left." }
        return "\(who) \(loadedName) loaded. How much is left is not being tracked yet. "
            + "Tap to start tracking it."
    }

    private func row(_ slot: PrinterFilament.Slot, _ reel: FilamentReel) -> some View {
        let left = reel.left
        return VStack(alignment: .leading, spacing: 3) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                // Only when the PRINTER named its slots, or there is more than one reel to tell apart. On a
                // single-extruder machine that reports none, "Slot 0" would be a number we made up.
                if filament.showsSlotLabels {
                    Text(slot.placeName).font(.ppMicro).foregroundStyle(Theme.muted)
                }
                Text(reel.name).font(.ppCaptionSemi).foregroundStyle(Theme.darkGrey).lineLimit(1)
                Spacer(minLength: 4)
                // An unknown reel is marked as well as worded, so it cannot be skimmed as a normal reading.
                if left.isUncertain {
                    Image(systemName: "questionmark.circle.fill").font(.system(size: 11)).foregroundStyle(Theme.warning)
                }
                Text(left.headline)
                    .font(left.isUncertain ? .ppCaption : .ppCaptionSemi)
                    .foregroundStyle(colour(left))
            }
            if let aside = left.aside {
                Text(aside).font(.ppMicro).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
            // VERBATIM, every time. Never shortened and never truncated: `lineLimit` is deliberately absent.
            Text(reel.confidenceText)
                .font(.ppMicro).foregroundStyle(Theme.muted)
                .fixedSize(horizontal: false, vertical: true)
            // Wave 3 (d): a guess, drawn as one ("About 2 weeks"), only when the hub had 3 prints and 7 days behind it.
            if let usual = FilamentLogic.usualLine(slot.forecast) {
                Text(usual).font(.ppMicro).foregroundStyle(Theme.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("usualRate-\(slot.slot)")
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(reel.name)"
                            + (filament.showsSlotLabels ? ", \(slot.placeName)" : "")
                            + ". \(left.headline). \(reel.confidenceText)")
    }

    private func colour(_ left: FilamentLeft) -> Color {
        switch left {
        case .known: return Theme.darkGrey
        case .empty: return Theme.danger
        case .notKnown: return Theme.warning
        }
    }
}

/// "How full is this reel?  Full · ¾ · ½ · ¼": the one quiet line for a reel set on the printer's own screen, which reports
/// what is loaded but not how much. No push, no card. Tapping an answer tells the hub to start counting that reel; nothing is
/// ever guessed, and nothing is sent to the printer. The hub's own labels are the buttons; its refusal is shown verbatim.
struct FullnessLine: View {
    static let question = "How full is this reel?"
    let slot: PrinterFilament.Slot
    let choices: [PrinterFilament.Slot.FullnessChoice]
    let answer: (Double) async throws -> Void
    @State private var busy = false
    @State private var failure: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            // One line when it fits; the question over the buttons on a narrow phone or at large text.
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 8) { Text(Self.question).font(.ppCaption).foregroundStyle(Theme.muted); buttons }
                VStack(alignment: .leading, spacing: 6) { Text(Self.question).font(.ppCaption).foregroundStyle(Theme.muted); buttons }
            }
            if let failure {
                Text(failure).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("fullnessFailed-\(slot.slot)")
            }
        }
        .accessibilityIdentifier("fullness-\(slot.slot)")
    }

    private var buttons: some View {
        HStack(spacing: 8) {
            ForEach(choices) { c in
                Button(c.label) { send(c.fraction) }
                    .rdButton(.sec, .sm).disabled(busy)
                    .accessibilityLabel("\(Self.question) \(c.label)")
                    .accessibilityIdentifier("fullness-\(slot.slot)-\(Int(c.fraction * 100))")
            }
        }
    }

    private func send(_ fraction: Double) {
        busy = true; failure = nil
        Task {
            do { try await answer(fraction) }
            catch { failure = (error as? HubError)?.message ?? "That could not be saved." }
            busy = false
        }
    }
}

/// The only two edits that exist: a fresh reel, and a weight from the kitchen scales. Reached by tapping the row
/// above and nowhere else. There is deliberately no reel inventory, no filament library, no low-stock list and
/// no cost calculator -- those are features of other apps, not things the user asked for.
struct FilamentCorrectSheet: View {
    let slot: PrinterFilament.Slot
    let printerId: String
    /// False when the printer named no slots, so the sheet must not name one either.
    let showSlotLabel: Bool
    let hub: HubAPI
    let onDone: () -> Void
    @Environment(\.dismiss) private var dismiss

    @State private var grams = ""
    @State private var material = ""
    @State private var busy = false
    @State private var failure: String?

    private var reel: FilamentReel? { slot.reel }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let reel {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(reel.name).font(.ppHeadline).foregroundStyle(Theme.text)
                            Text(reel.left.headline).font(.ppBodyMedium).foregroundStyle(Theme.darkGrey)
                            Text(reel.confidenceText).font(.ppCaption).foregroundStyle(Theme.muted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        weighIn(reel)
                    } else {
                        freshReel
                    }
                    if let failure {
                        Text(failure).font(.ppCaption).foregroundStyle(Theme.danger)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle(reel == nil ? "New reel" : "Correct this reel")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } } }
        }
    }

    private func weighIn(_ reel: FilamentReel) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Put it on the kitchen scales").font(.ppCaptionSemi).foregroundStyle(Theme.text)
            Text("A weight you measured beats anything PrinterPilot works out, and it resets the drift.")
                .font(.ppMicro).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 8) {
                TextField("Filament left", text: $grams).keyboardType(.decimalPad)
                    .textFieldStyle(.roundedBorder)
                Text("g").font(.ppBody).foregroundStyle(Theme.muted)
            }
            if let spool = reel.spoolWeightG {
                Text("That is the filament alone. The empty spool on this reel is recorded as \(Int(spool)) g, so "
                     + "take it off the reading if you weighed the whole thing.")
                    .font(.ppMicro).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            } else {
                Text("That is the filament alone, with the spool's own weight taken off.")
                    .font(.ppMicro).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
            Button(busy ? "Saving…" : "Save this weight") { save(reel) }
                .disabled(busy || Double(grams.trimmingCharacters(in: .whitespaces)) == nil)
        }
    }

    private var freshReel: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(showSlotLabel ? "A new reel in \(slot.placeName)" : "The reel that is loaded")   // "Slot 1", as every other row says
                .font(.ppCaptionSemi).foregroundStyle(Theme.text)
            Text("Say what it is. PrinterPilot assumes a 1 kg reel unless you give a weight, and it says so "
                 + "beside the figure rather than pretending the label told it.")
                .font(.ppMicro).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            TextField("Material, for example PLA", text: $material).textFieldStyle(.roundedBorder)
                .autocorrectionDisabled()
            HStack(spacing: 8) {
                TextField("Starting weight (optional)", text: $grams).keyboardType(.decimalPad)
                    .textFieldStyle(.roundedBorder)
                Text("g").font(.ppBody).foregroundStyle(Theme.muted)
            }
            Button(busy ? "Saving…" : "Add this reel") { create() }
                .disabled(busy || material.trimmingCharacters(in: .whitespaces).isEmpty)
        }
    }

    private func save(_ reel: FilamentReel) {
        guard let g = Double(grams.trimmingCharacters(in: .whitespaces)) else { return }
        busy = true; failure = nil
        Task {
            do {
                _ = try await hub.weighReel(id: reel.id, FilamentWeighIn(remainingG: g, grossWeightG: nil,
                                                                         spoolWeightG: nil))
                onDone(); dismiss()
            } catch {
                failure = (error as? HubError)?.message ?? "That weight could not be saved."
            }
            busy = false
        }
    }

    private func create() {
        busy = true; failure = nil
        Task {
            do {
                _ = try await hub.createReel(FilamentNewReel(
                    material: material.trimmingCharacters(in: .whitespaces), colour: nil, brand: nil,
                    startWeightG: Double(grams.trimmingCharacters(in: .whitespaces)),
                    printerId: printerId, slot: slot.slot))
                onDone(); dismiss()
            } catch {
                failure = (error as? HubError)?.message ?? "That reel could not be added."
            }
            busy = false
        }
    }
}


/// A REEL'S COLOUR DOT. When the hub says the colour was only typed in (`colour_confirmed: false`), it is drawn HATCHED, so
/// "this is what someone said" never looks the same as "the printer read it off the reel's tag" (robustness).
struct ReelDot: View {
    let hex: String
    var typedIn = false

    var body: some View {
        Circle().fill(Color(hex: hex))
            .overlay {
                if typedIn {
                    GeometryReader { g in
                        Path { p in
                            let step: CGFloat = 5
                            var x = -g.size.height
                            while x < g.size.width {
                                p.move(to: CGPoint(x: x, y: g.size.height)); p.addLine(to: CGPoint(x: x + g.size.height, y: 0))
                                x += step
                            }
                        }
                        .stroke(Color.white.opacity(0.75), lineWidth: 1.2)
                    }
                    .clipShape(Circle())
                }
            }
    }
}
