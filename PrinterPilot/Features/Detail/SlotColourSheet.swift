import SwiftUI

/// SET A REEL'S COLOUR BY TAPPING ITS SLOT.
///
/// The HUB decides which reels may be changed (`materials[].colour_settable`) and says why not
/// (`colour_not_settable_why`); this file only draws that and sends `slot_colour` through the ordinary command path, so the
/// hub's state check and its confirm card (428 while printing) apply unchanged. The app never sends anything the hub did not
/// offer, and an old hub that sends no flag gets no button.

// MARK: - The colours on offer

enum SlotColourPalette {
    struct Entry: Hashable, Identifiable {
        let title: String
        let hex: String
        var id: String { hex }
    }

    /// 24 named colours, the names of the hub's `colour_names.py` palette so the app and the hub say the same word.
    // Written as numbers, not "#RRGGBB" text: these are not theme colours but the names of filament colours the printer is told.
    static let basic: [Entry] = [
        ("Black", 0x101010), ("Grey", 0x808080), ("Light grey", 0xC0C0C0), ("White", 0xF5F5F5),
        ("Beige", 0xE8D3B0), ("Brown", 0x7A4A24), ("Red", 0xD62828), ("Coral", 0xF4766A),
        ("Orange", 0xF28C28), ("Gold", 0xC9A227), ("Yellow", 0xF7E02D), ("Lime", 0xB5D92B),
        ("Green", 0x1DAA3B), ("Dark green", 0x0B5D2A), ("Teal", 0x1AA39A), ("Sky blue", 0x4FB3F0),
        ("Blue", 0x2468E0), ("Navy", 0x0B1F4D), ("Lavender", 0xB9A7E6), ("Purple", 0x7B3FA0),
        ("Magenta", 0xC2188F), ("Pink", 0xF55A7C), ("Burgundy", 0x7A1636), ("Terracotta", 0xB5603F),
    ].map { Entry(title: $0.0, hex: String(format: "#%06X", $0.1)) }

    /// "#1e90ffFF" / "1E90FF" -> "#1E90FF", or nil when it is not a colour.
    static func normalise(_ raw: String?) -> String? {
        guard var s = raw?.trimmingCharacters(in: .whitespaces), !s.isEmpty else { return nil }
        if s.hasPrefix("#") { s.removeFirst() }
        guard s.count == 6 || s.count == 8, s.allSatisfy(\.isHexDigit) else { return nil }
        return "#" + s.prefix(6).uppercased()
    }

    private static func rgb(_ hex: String) -> (Double, Double, Double)? {
        guard let n = normalise(hex), let v = UInt32(n.dropFirst(), radix: 16) else { return nil }
        return (Double((v >> 16) & 255), Double((v >> 8) & 255), Double(v & 255))
    }

    /// The nearest palette name ("Green"), by plain RGB distance. A naming aid, never shown as the reel's colour.
    static func name(of hex: String?) -> String? {
        guard let hex, let a = rgb(hex) else { return nil }
        return basic.min { l, r in distance(a, rgb(l.hex)!) < distance(a, rgb(r.hex)!) }?.title
    }

    private static func distance(_ a: (Double, Double, Double), _ b: (Double, Double, Double)) -> Double {
        let r = a.0 - b.0, g = a.1 - b.1, bl = a.2 - b.2
        return r * r + g * g + bl * bl
    }

    /// "Same as another reel": the colours already loaded here and in the other printers, this printer's first, no repeats,
    /// at most 8. Only colours the printers actually reported (an unknown filament has no colour to copy).
    static func loadedElsewhere(printers: [Printer], current: Printer, excluding slot: String?) -> [Entry] {
        var seen = Set<String>()
        var out: [Entry] = []
        let ordered = [current] + printers.filter { $0.id != current.id }
        for p in ordered {
            for m in p.materials {
                if p.id == current.id, m.id == slot { continue }
                guard let hex = normalise(m.colourHex), seen.insert(hex).inserted else { continue }
                out.append(Entry(title: name(of: hex) ?? "Colour", hex: hex))
                if out.count == 8 { return out }
            }
        }
        return out
    }
}

// MARK: - The optimistic state, pure

/// What a tap on a colour has done so far, per slot. Pure so its clock can be driven by a test.
///
/// The tap shows the new colour at once ("Saving…"). The printer's own next report is the only confirmation. With none within
/// `timeout` of the SEND (not of the tap: a confirm card the person is still reading is not a failure), the old colour comes
/// back with a sentence and a Try again.
struct SlotColourTracker {
    static let timeout: TimeInterval = 10
    static let didNotTake = "The printer didn't take the new colour. Try again, or set it on the printer's screen."

    struct Entry: Equatable {
        var hex: String
        var old: String?
        /// Nil until the hub accepted the send (or while a confirm card is open): no clock runs before then.
        var sentAt: Date?
    }

    private(set) var saving: [String: Entry] = [:]
    /// slot id -> (the colour that was tried, the sentence). Cleared by the next attempt or a confirmation.
    private(set) var failed: [String: (hex: String, message: String)] = [:]

    mutating func begin(slot: String, hex: String, old: String?) {
        failed[slot] = nil
        saving[slot] = Entry(hex: hex, old: old, sentAt: nil)
    }

    /// The hub accepted it: now the printer has `timeout` to say so.
    mutating func sent(slot: String, now: Date) {
        saving[slot]?.sentAt = now
    }

    /// The person said no to the confirm card, or the send never left: back to the old colour, with no failure shown.
    mutating func cancel(slot: String) { saving[slot] = nil }

    mutating func fail(slot: String, message: String) {
        guard let e = saving[slot] else { return }
        saving[slot] = nil
        failed[slot] = (e.hex, message)
    }

    /// The printer's report: a slot now showing the colour that was asked for is confirmed. Returns the slots confirmed.
    @discardableResult
    mutating func observe(_ materials: [Printer.Material]) -> [String] {
        var done: [String] = []
        for m in materials {
            guard let e = saving[m.id], SlotColourPalette.normalise(m.colourHex) == SlotColourPalette.normalise(e.hex) else { continue }
            saving[m.id] = nil
            done.append(m.id)
        }
        return done
    }

    /// Slots whose clock has run out at `now`; they become failures.
    @discardableResult
    mutating func expire(now: Date) -> [String] {
        let late = saving.filter { _, e in e.sentAt.map { now.timeIntervalSince($0) >= Self.timeout } ?? false }.map(\.key)
        for s in late { fail(slot: s, message: Self.didNotTake) }
        return late
    }

    /// The confirm card went away without an answer (swiped down): every colour not yet sent goes back to the printer's, with no failure shown.
    mutating func cancelUnsent() {
        for (slot, e) in saving where e.sentAt == nil { saving[slot] = nil }
    }

    /// The colour a row should draw: what was just asked for while saving, else what the printer reports.
    func shownHex(for m: Printer.Material) -> String? { saving[m.id]?.hex ?? m.colourHex }
    func isSaving(_ slot: String) -> Bool { saving[slot] != nil }
}

/// Owns the tracker for one printer page and the 10 second clock.
@MainActor
final class SlotColourModel: ObservableObject {
    @Published private(set) var tracker = SlotColourTracker()
    private var clocks: [String: Task<Void, Never>] = [:]
    var timeout: TimeInterval = SlotColourTracker.timeout

    func begin(slot: String, hex: String, old: String?) {
        clocks[slot]?.cancel()
        tracker.begin(slot: slot, hex: hex, old: old)
    }

    func sent(slot: String) {
        guard tracker.isSaving(slot) else { return }
        tracker.sent(slot: slot, now: Date())
        clocks[slot]?.cancel()
        let wait = timeout
        clocks[slot] = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
            guard !Task.isCancelled else { return }
            guard let self, self.tracker.isSaving(slot) else { return }
            self.tracker.fail(slot: slot, message: SlotColourTracker.didNotTake)
        }
    }

    func cancelUnsent() { tracker.cancelUnsent() }
    func cancel(slot: String) { clocks[slot]?.cancel(); tracker.cancel(slot: slot) }
    func fail(slot: String, message: String) { clocks[slot]?.cancel(); tracker.fail(slot: slot, message: message) }

    func observe(_ materials: [Printer.Material]) {
        for slot in tracker.observe(materials) { clocks[slot]?.cancel() }
    }
}

// MARK: - Which words and which button

enum SlotColourLogic {
    /// What the hub's flag and the live job allow for one row: a button, a reason, or nothing.
    enum Offer: Equatable {
        case button
        case reason(String)
        case none
    }

    /// A colour the HUB keeps (wave 3 (a)): a printer that stores none (SV08 Max, plain Klipper). The hub offered it
    /// (`colour_saved_in == "hub"` and `colour_settable`), so the same sheet saves on the hub's reel record instead of sending the
    /// printer a command, and shows the hub's sentence under the picker.
    struct HubSave: Equatable {
        /// The hub's slot key for the reel (what goes in the path).
        let slot: Int
        /// "Saved in PrinterPilot. The printer does not store colours.", exactly as the hub wrote it. Nil when it sent none.
        let note: String?
        /// The colour saved on the reel now, for the dot and "Now: ...".
        let hex: String?
    }

    /// What one tap on a colour sends: a command to the printer, or a save on the hub's own record.
    enum Send: Equatable {
        case printerCommand(args: [String: JSONValue])
        case hubSave(slot: Int, hex: String)
    }

    /// The hub's offer for this row, or nil (the printer stores the colour itself, an old hub, or no reel here). A printer with no
    /// slots of its own has ONE row, the single extruder, which the hub keys as slot 0.
    static func hubSave(_ f: PrinterFilament?, printer p: Printer, material m: Printer.Material) -> HubSave? {
        guard let f else { return nil }
        let key: Int
        if p.materials.isEmpty { key = PrinterFilament.singleExtruderSlot } else if let n = Int(m.slot.value) { key = n } else { return nil }
        guard let s = f.slots.first(where: { $0.slot == key }), s.colourSavedIn == "hub", s.colourSettable == true, let r = s.reel else { return nil }
        let note = s.colourNote?.trimmingCharacters(in: .whitespaces)
        return HubSave(slot: s.slot, note: (note?.isEmpty ?? true) ? nil : note, hex: SlotColourPalette.normalise(r.colourHex))
    }

    /// Which request a picked colour becomes. The hub's own offer decides; nothing goes to the printer for a hub colour.
    static func request(_ m: Printer.Material, hub: HubSave?, hex: String) -> Send? {
        guard let n = SlotColourPalette.normalise(hex) else { return nil }
        if let hub { return .hubSave(slot: hub.slot, hex: n) }
        guard let args = args(slot: m.id, hex: n) else { return nil }
        return .printerCommand(args: args)
    }

    /// The sentence for a failed hub save: the hub's own words and next step, verbatim.
    static func hubSaveMessage(_ error: Error) -> String {
        switch error {
        case HubError.server(_, let message) where !message.isEmpty: return message
        case HubError.unprocessable(let f): return [f.reason, f.fix].filter { !$0.isEmpty }.joined(separator: " ")
        case HubError.notFound: return "This PrinterPilot hub is too old to save a colour. Update the hub, or set the colour on the printer's screen."
        default: return "The colour could not be saved. Try again in a moment."
        }
    }

    /// Save one colour on the hub. Returns nil when it was saved, else the sentence to show.
    static func saveOnHub(_ hub: HubAPI, printerId: String, slot: Int, hex: String) async -> String? {
        do {
            _ = try await hub.setReelColour(printerId: printerId, slot: slot, hex: hex)
            return nil
        } catch {
            return hubSaveMessage(error)
        }
    }

    static func offer(_ p: Printer, _ m: Printer.Material, hub: HubSave? = nil) -> Offer {
        // The hub keeps this colour and sends nothing to the printer, so no print state can make it unsafe: allowed any time.
        if hub != nil { return .button }
        // A reel the running job is feeding is never offered, whatever the hub flag says: changing what the printer believes is
        // loaded under a running print is the accident to avoid. (The hub refuses it too.)
        if p.state.isActiveJob && m.active && m.colourSettable == true { return .reason("Change this colour after the print") }
        // The Snapmaker U1 (Decision 1 = yes): its edit command also resets that head's flow calibration, so there is NO button on any head
        // while it prints or is paused, whichever head the job uses.
        if p.state.isActiveJob && isU1(p) && m.colourSettable == true { return .reason("Change this after the print") }
        if m.colourSettable == true { return .button }
        if let why = m.colourNotSettableWhy?.trimmingCharacters(in: .whitespaces), !why.isEmpty { return .reason(why) }
        return .none
    }

    static func isU1(_ p: Printer) -> Bool {
        p.family == .snapmaker2 || p.model.uppercased().contains("U1")
    }

    static func sheetTitle(_ p: Printer, _ m: Printer.Material) -> String {
        "Colour of " + (m.label ?? (p.materials.count > 1 ? "slot \((Int(m.slot.value) ?? 0) + 1)" : "the loaded reel"))
    }

    /// "Now: Green (typed in)".
    static func nowLine(_ m: Printer.Material) -> String {
        let name = SlotColourPalette.name(of: m.colourHex)?.lowercased()
        let head = name.map { "Now: \($0.prefix(1).uppercased() + $0.dropFirst())" } ?? "Now: colour not known"
        return m.colourIsTypedIn ? head + " (typed in)" : head
    }

    /// VoiceOver: "AMS 1, slot 3, green, colour typed in. Double-tap to change the colour."
    static func accessibility(_ p: Printer, _ m: Printer.Material, offer: Offer) -> String {
        let place = m.label ?? (p.materials.count > 1 ? "Slot \((Int(m.slot.value) ?? 0) + 1)" : "Filament")
        var parts = [place]
        if let n = SlotColourPalette.name(of: m.colourHex)?.lowercased() { parts.append(n) }
        if m.colourIsTypedIn { parts.append("colour typed in") }
        var s = parts.joined(separator: ", ")
        if offer == .button { s += ". Double-tap to change the colour." }
        return s
    }

    /// The hub's `colour_hex` argument for the command: six digits with the hash.
    static func args(slot: String, hex: String) -> [String: JSONValue]? {
        guard let n = SlotColourPalette.normalise(hex), let s = Int(slot) else { return nil }
        return ["slot": .number(Double(s)), "colour_hex": .string(n)]
    }
}

// MARK: - The sheet

struct SlotColourSheet: View {
    let title: String
    let nowLine: String
    let currentHex: String?
    let others: [SlotColourPalette.Entry]
    /// The hub's sentence under the picker for a colour saved in PrinterPilot ("Saved in PrinterPilot. The printer does not store
    /// colours."). Nil for every colour the printer stores.
    var note: String? = nil
    let onPick: (String) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var exact = Color.gray

    private let columns = Array(repeating: GridItem(.flexible(), spacing: 8), count: 4)

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    Text(nowLine).font(.ppBodyMedium).foregroundStyle(Theme.darkGrey)
                        .accessibilityIdentifier("slotColourNow")
                    LazyVGrid(columns: columns, spacing: 12) {
                        ForEach(SlotColourPalette.basic) { e in dot(e) }
                    }
                    if let note {
                        Text(note).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("slotColourNote").uiProbe("slotColourNote")
                    }
                    if !others.isEmpty {
                        VStack(alignment: .leading, spacing: 8) {
                            Text("Same as another reel").font(.ppCaptionSemi).foregroundStyle(Theme.text)
                            ScrollView(.horizontal, showsIndicators: false) {
                                HStack(spacing: 10) { ForEach(others) { e in dot(e, small: true) } }
                            }
                        }
                    }
                    VStack(alignment: .leading, spacing: 8) {
                        Text("Exact colour").font(.ppCaptionSemi).foregroundStyle(Theme.text)
                        HStack(spacing: 12) {
                            ColorPicker("Pick any colour", selection: $exact, supportsOpacity: false)
                                .font(.ppBody)
                            Button("Use this") { pick(Self.hex(of: exact)) }
                                .rdButton(.sec, .sm)
                                .accessibilityIdentifier("slotColourExactUse")
                        }
                    }
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } } }
        }
        .uiProbe("slotColourSheet")
    }

    private func dot(_ e: SlotColourPalette.Entry, small: Bool = false) -> some View {
        let selected = SlotColourPalette.normalise(currentHex) == e.hex
        return Button { pick(e.hex) } label: {
            VStack(spacing: 4) {
                Circle().fill(Color(hex: e.hex)).frame(width: 44, height: 44)
                    .overlay(Circle().stroke(selected ? Theme.mark : Theme.border, lineWidth: selected ? 3 : 1))
                Text(e.title).font(.ppMicro).foregroundStyle(Theme.darkGrey).lineLimit(1).minimumScaleFactor(0.7)
            }
            .frame(minWidth: small ? 56 : 0, minHeight: 44)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(e.title)
        .accessibilityIdentifier("slotColour-\(e.hex.dropFirst())")
    }

    /// The sheet closes first and the send follows, so the tap is answered at once.
    private func pick(_ hex: String) {
        dismiss()
        onPick(hex)
    }

    static func hex(of color: Color) -> String {
        let ui = UIColor(color)
        var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
        ui.getRed(&r, green: &g, blue: &b, alpha: &a)
        func c(_ v: CGFloat) -> Int { max(0, min(255, Int((v * 255).rounded()))) }
        return String(format: "#%02X%02X%02X", c(r), c(g), c(b))
    }
}
