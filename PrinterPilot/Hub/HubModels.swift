import Foundation

// Models for HUB-API-CONTRACT.md v1. Decoding is deliberately tolerant: the contract
// leaves some scalar types open (ids, eta_confidence), and unknown enum values must not
// make the whole floor disappear.

// MARK: - Lenient enums

protocol LenientEnum: RawRepresentable, Codable, Hashable, CaseIterable where RawValue == String {
    static var fallback: Self { get }
}

extension LenientEnum {
    init(from decoder: Decoder) throws {
        let raw = try decoder.singleValueContainer().decode(String.self)
        self = Self(rawValue: raw) ?? Self.fallback
    }
    func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        try c.encode(rawValue)
    }
}

enum PrinterState: String, LenientEnum {
    case idle, printing, paused, complete, cancelled, error, offline, unknown
    static var fallback: PrinterState { .unknown }

    var isActiveJob: Bool { self == .printing || self == .paused }
    /// Idle in every way that matters to the next print: nothing printing, paused, broken or unreachable. Bambu reports
    /// `complete` (FINISH) until the next print starts and Klipper says `idle` (standby) after a restart, so the SAME
    /// situation arrived as two states.
    var isIdle: Bool { self == .idle || self == .complete || self == .cancelled }
    /// ONE WORD FOR EVERY IDLE PRINTER: "Ready". The A1 said "Done" while the SV08 Max and the U1 said "Ready". How the last print
    /// ended is the second line (`Printer.lastPrintLine`), never the state word. Real states (printing, paused, error, offline)
    /// keep their own words.
    var label: String {
        switch self {
        case .idle, .complete, .cancelled: return "Ready"
        case .printing: return "Printing"
        case .paused: return "Paused"
        case .error: return "Error"
        case .offline: return "Offline"
        case .unknown: return "Unknown"
        }
    }
}

enum PrinterFamily: String, LenientEnum {
    case moonraker, bambu, creality, elegoo, prusalink, flashforge, anycubic, octoprint, snapmaker2, unknown
    static var fallback: PrinterFamily { .unknown }
}

enum PrinterShape: String, LenientEnum {
    case bedslinger, corexy_enclosed, corexy_open, idex, toolchanger, multihead, resin
    static var fallback: PrinterShape { .corexy_enclosed }

    var label: String {
        switch self {
        case .bedslinger: return "Bed-slinger"
        case .corexy_enclosed: return "Enclosed CoreXY"
        case .corexy_open: return "Open CoreXY"
        case .idex: return "Dual independent heads"
        case .toolchanger: return "Tool changer"
        case .multihead: return "Multi-head"
        case .resin: return "Resin"
        }
    }
}

enum CapabilityTier: String, LenientEnum {
    case watch, control, full
    static var fallback: CapabilityTier { .watch }

    var title: String {
        switch self {
        case .watch: return "Watch"
        case .control: return "Control"
        case .full: return "Full"
        }
    }
    var summary: String {
        switch self {
        case .watch: return "See status and the camera. No controls."
        case .control: return "Pause, resume, stop and change temperatures, with safety checks."
        case .full: return "Everything: files, start, calibration and tuning."
        }
    }
}

enum AlertLevel: String, LenientEnum {
    case info, warn, error
    static var fallback: AlertLevel { .info }
}

enum FlagKind: String, LenientEnum {
    case pause, error, ai, state, other
    static var fallback: FlagKind { .other }
}

// MARK: - Flexible scalars

/// Accepts a JSON string or number and keeps it as a string. Used where the contract
/// does not fix the type (slot ids, nozzle ids, alert ids).
struct FlexString: Codable, Hashable {
    var value: String
    init(_ v: String) { value = v }
    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if let s = try? c.decode(String.self) { value = s }
        else if let i = try? c.decode(Int.self) { value = String(i) }
        else if let d = try? c.decode(Double.self) { value = String(d) }
        else { throw DecodingError.typeMismatch(String.self, .init(codingPath: decoder.codingPath, debugDescription: "not a scalar")) }
    }
    func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        try c.encode(value)
    }
}

/// Free-form JSON for command args.
enum JSONValue: Codable, Hashable {
    case string(String)
    case number(Double)
    case bool(Bool)
    case array([JSONValue])
    case null

    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let b = try? c.decode(Bool.self) { self = .bool(b) }
        else if let d = try? c.decode(Double.self) { self = .number(d) }
        else if let s = try? c.decode(String.self) { self = .string(s) }
        else if let a = try? c.decode([JSONValue].self) { self = .array(a) }
        else { self = .null }
    }
    func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        switch self {
        case .string(let s): try c.encode(s)
        case .number(let d): try c.encode(d)
        case .bool(let b): try c.encode(b)
        case .array(let a): try c.encode(a)
        case .null: try c.encodeNil()
        }
    }
}

// MARK: - Printer

struct Printer: Codable, Identifiable, Hashable {
    var id: String
    var name: String
    var colour: String?
    var family: PrinterFamily
    var brand: String
    var model: String
    var shape: PrinterShape
    var tier: CapabilityTier
    var online: Bool
    var state: PrinterState
    var job: Job?
    var temps: Temps?
    var materials: [Material]
    var cameras: [Camera]
    var alerts: [PrinterAlert]
    /// Alerts that have aged out of `alerts`, newest first (`alert_history` on the wire). HISTORY, not
    /// attention: nothing that counts, badges or announces may be built from it. Empty from a hub that
    /// predates the key.
    var alertHistory: [PrinterAlert] = []
    /// Standing facts about the printer for its page ("can watch but not control it", "first connection recorded"). NOT
    /// alerts: nothing that counts, badges or announces reads this. Empty from an older hub.
    var notes: [PrinterNote] = []
    var capabilities: [String]
    // Parity additions (docs/HUB-API-EXTENSIONS.md). All optional so a v1 hub still decodes.
    var host: String? = nil
    /// "hub" (normal), or whatever route the hub reports for this printer.
    var connection: String? = nil
    /// 1.0 = 100 %.
    var speedFactor: Double? = nil
    var liveVelocity: Double? = nil
    /// The live Z offset in millimetres (Klipper's `gcode_move.homing_origin[2]`), shown beside the nudge buttons.
    /// Absent from a printer that does not report one and from a hub that predates the key.
    var zOffset: Double? = nil
    /// The live flow multiplier, 1.0 = 100 % (Klipper's `gcode_move.extrude_factor`). Absent on a Bambu, which has no flow
    /// command, and from a hub that predates the key -- so the flow control is offered only when the printer said its value.
    var flowFactor: Double? = nil
    /// Whether the work light is on, as the printer reports it. Absent when the printer reports no light we know.
    var lightOn: Bool? = nil
    var mcuTemp: Double? = nil
    var hostTemp: Double? = nil
    /// Bambu A1: Silent / Standard / Sport / Ludicrous.
    var speedLevel: String? = nil
    var alpha: Double? = nil
    var fans: [Fan] = []
    /// A real photo of this printer model, supplied by the hub (never by the customer).
    /// Optional so a v1 hub still decodes; the card falls back to `PrinterIllustration`.
    var imageUrl: String? = nil
    /// The printer's own firmware build string, exactly as the machine reports it — on the Snapmaker U1 that is
    /// `2.0.0.205_20260914173503`. It is the first thing a vendor asks for, and he had to have it read off the
    /// machine by hand. Shown verbatim and never prettified: a support desk matches the whole string, including the
    /// build timestamp.
    var firmware: String? = nil
    /// True when this printer's own config carries the Sovol nozzle-clog check, which miscounts the filament of skipped parts
    /// and pauses the print for no reason. The hub switches the check off when it skips an object, so the skip sheet says so.
    /// Absent from a hub that predates the key and from every printer without the check.
    var clogCheck: Bool? = nil
    /// How far the printer has read into the file it is printing, and that file's size, in bytes (Moonraker's
    /// `virtual_sdcard`). With the layer preview's `layer_offsets` they say which layer is printing and how far into it,
    /// but only when `fileSize` equals the hub's copy's size. Absent on a Bambu and from a hub that predates the keys.
    var filePosition: Int? = nil
    var fileSize: Int? = nil
    /// How this printer's newest print ended (`last_print`), sent only while it is idle. Absent from a hub that predates
    /// the key; `lastPrintLine` then falls back to the printer's own `complete` / `cancelled`.
    var lastPrint: LastPrint? = nil
    /// One row per PrintTool on a multi-tool Bambu (the H3C, HUB-API-EXTENSIONS §8). EMPTY on every other printer and
    /// from a hub that predates the key. A row the app cannot read is dropped, never the printer.
    var tools: [PrintTool] = []
    /// WHEN THE HUB LAST HEARD FROM THIS PRINTER (`heard_at`, redesign). Each app counts the age from
    /// this itself (`Freshness`). Nil from a hub that predates the key, and for a printer never heard from.
    var heardAt: Date? = nil
    /// Why the printer is paused, as the hub worked it out (`pause_reason`). Nil when not paused or from an older hub.
    var pauseReason: PauseReason? = nil
    /// Whether the last print is still on the plate (`plate`). Nil from a hub that predates it.
    var plate: Plate? = nil
    /// One row per AMS on a Bambu with at least one (`ams_units`). Empty on every other printer and from a hub that predates it.
    var amsUnits: [AmsUnit] = []

    /// One tool of a tool-changing Bambu. Every field but `index` is optional on the wire; a temperature that is nil was
    /// NOT REPORTED, and is never shown as 0.
    struct PrintTool: Codable, Hashable, Identifiable {
        var index: Int
        var label: String?
        /// 1.75, or 2.85 for the H3C's TPU tool.
        var filamentMm: Double?
        /// "TPU" for the purpose tool.
        var purpose: String?
        /// False: the printer's report did not name this tool, so every reading below is nil.
        var reported: Bool?
        /// In the toolhead (true) or parked in the dock (false).
        var mounted: Bool?
        var present: Bool?
        var current: Double?
        var target: Double?
        var nozzleMm: Double?
        var nozzleType: String?
        var colourHex: String?
        var filamentId: String?
        var amsSlot: AmsSlot?
        var id: Int { index }

        struct AmsSlot: Codable, Hashable { var unit: Int?; var tray: Int? }

        init(index: Int, label: String? = nil, filamentMm: Double? = nil, purpose: String? = nil, reported: Bool? = nil,
             mounted: Bool? = nil, present: Bool? = nil, current: Double? = nil, target: Double? = nil,
             nozzleMm: Double? = nil, nozzleType: String? = nil, colourHex: String? = nil, filamentId: String? = nil,
             amsSlot: AmsSlot? = nil) {
            self.index = index; self.label = label; self.filamentMm = filamentMm; self.purpose = purpose
            self.reported = reported; self.mounted = mounted; self.present = present; self.current = current
            self.target = target; self.nozzleMm = nozzleMm; self.nozzleType = nozzleType; self.colourHex = colourHex
            self.filamentId = filamentId; self.amsSlot = amsSlot
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            index = try c.decode(Int.self, forKey: .index)
            label = try? c.decodeIfPresent(String.self, forKey: .label)
            filamentMm = try? c.decodeIfPresent(Double.self, forKey: .filamentMm)
            purpose = try? c.decodeIfPresent(String.self, forKey: .purpose)
            reported = try? c.decodeIfPresent(Bool.self, forKey: .reported)
            mounted = try? c.decodeIfPresent(Bool.self, forKey: .mounted)
            present = try? c.decodeIfPresent(Bool.self, forKey: .present)
            current = try? c.decodeIfPresent(Double.self, forKey: .current)
            target = try? c.decodeIfPresent(Double.self, forKey: .target)
            nozzleMm = try? c.decodeIfPresent(Double.self, forKey: .nozzleMm)
            nozzleType = try? c.decodeIfPresent(String.self, forKey: .nozzleType)
            colourHex = try? c.decodeIfPresent(String.self, forKey: .colourHex)
            filamentId = try? c.decodeIfPresent(String.self, forKey: .filamentId)
            amsSlot = try? c.decodeIfPresent(AmsSlot.self, forKey: .amsSlot)
        }

        /// "PrintTool 3": Bambu's own name, by position counted from 1.
        var title: String { "PrintTool \(index + 1)" }
    }

    struct LastPrint: Codable, Hashable {
        /// "complete" | "cancelled" | "error" | "unknown" (the hub did not see it end).
        var outcome: String
        var endedAt: Date?
        var file: String?
        var displayName: String?
    }

    struct Job: Codable, Hashable {
        var file: String
        var startedAt: Date?
        var progress: Double
        var layer: Int?
        var totalLayers: Int?
        var etaAt: Date?
        var etaConfidence: FlexString?
        var thumbnailUrl: String?
        var plasticG: Double?
        var toolsUsed: [Int]?
        // Parity additions (see docs/HUB-API-EXTENSIONS.md). All optional.
        var elapsedS: Double?
        var remainingS: Double?
        /// How the ETA was made. Moonraker's `eta_blend` says `prior` / `slicer` / `prior+slicer` /
        /// `blend` / `pace`; Bambu says `gcode`; the speed-daemon overlay says `daemon`. Never shown raw —
        /// `EtaInfo.methodSentence` turns it into words, and `etaBasis` below is preferred over it.
        var etaMethod: String?
        /// THE HUB'S OWN SENTENCE about how it built this finish time, already in plain English, e.g.
        /// "Based on your last 3 runs of this file (82%) and how the print is actually going (18%). The
        /// layer count (the last 20 layers) agrees with it."
        ///
        /// Preferred over `etaMethod` wherever the app explains an ETA, because the component that computed
        /// the weights is the only one that can describe them: `eta_method` is a single token and cannot
        /// carry a weight, a corroborator or the "running at 300% speed, which your history does not
        /// record" caveat. Two owners of one sentence is how they drift.
        ///
        /// Optional, and absent for three honest reasons, each of which falls back to `methodSentence`:
        /// a hub too old to send it, a driver that does not produce one (Bambu), and a `daemon` overlay
        /// that replaced the estimate the sentence described. `EtaInfo.basisSentence` also ignores it when
        /// the hub sent no ETA at all and the app computed its own — see there.
        ///
        /// `eta_sources` (the same answer in tokens) is deliberately NOT decoded: the sentence is what the
        /// customer reads, and a second field saying the same thing is a second thing to keep in step.
        var etaBasis: String?
        /// The hub's own formatted finish time, e.g. "Fri 04:04".
        var etaStr: String?
        /// Klipper `exclude_object`: how many plate objects exist and how many were skipped mid-print. Absent
        /// on a printer that cannot skip objects.
        var objects: SkippedObjects?
        /// In words, when the finish time was adjusted for skipped objects, e.g.
        /// "7 of 75 objects skipped, finish time adjusted". Absent when nothing was skipped.
        var etaNote: String?
        /// The name to show for this job and the settings words under it; see `PrintRun.displayName`. Nil from an older
        /// hub, and `PrintName.of(file:)` works them out instead.
        var displayName: String?
        var displayDetail: String?
        // ROBUSTNESS CONTRACT. Every field below is absent from a hub
        // that predates it, and the app then does exactly what it did before.
        /// Short human text for the print's current stage ("Heating the bed", "Auto bed levelling"). Shown instead of "printing 0%".
        var stage: String?
        /// When the print ended (`ended_at`), on a finished job. Nil while it runs and from a hub that does not send it.
        var endedAt: Date?
        /// "measured" | "header" | "unknown". "unknown": the finish time cannot be trusted yet, so none is drawn.
        var finishConfidence: String?
        /// Set only while paused: since when, why, and whether the heaters are still on.
        var paused: JobPause?
        /// The next planned pause (a colour change), from the hub's live-pace forecast. Nil when there is none.
        var nextPause: NextPause?
        /// THE ONE ANSWER to "can I skip an object on this print". Nil from an old hub: the app then uses its old rule.
        var skip: SkipRule?
    }

    /// `job.paused`: why and for how long the print has been stopped, and what is still hot.
    struct JobPause: Codable, Hashable {
        var since: Date?
        /// colour_change | runout | user | error | door | unknown
        var kind: String?
        var text: String?
        var nozzleHot: Bool?
        var bedHot: Bool?

        init(since: Date? = nil, kind: String? = nil, text: String? = nil, nozzleHot: Bool? = nil, bedHot: Bool? = nil) {
            self.since = since; self.kind = kind; self.text = text; self.nozzleHot = nozzleHot; self.bedHot = bedHot
        }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            since = (try? c.decodeIfPresent(Date.self, forKey: .since)).flatMap { $0 }
            kind = (try? c.decodeIfPresent(String.self, forKey: .kind)).flatMap { $0 }
            text = (try? c.decodeIfPresent(String.self, forKey: .text)).flatMap { $0 }
            nozzleHot = (try? c.decodeIfPresent(Bool.self, forKey: .nozzleHot)).flatMap { $0 }
            bedHot = (try? c.decodeIfPresent(Bool.self, forKey: .bedHot)).flatMap { $0 }
        }
        /// True only when the hub said BOTH heaters are off (an unknown heater is not "cold").
        var allCold: Bool { nozzleHot == false && bedHot == false }
    }

    /// `job.next_pause` (hub `pause_forecast.payload`). Every field optional.
    struct NextPause: Codable, Hashable {
        var kind: String?
        var label: String?
        var at: Date?
        var earliest: Date?
        var latest: Date?
        var inS: Double?
        /// The hub's own sentence ("The colour change should come about 22:30 ..."). Preferred over anything built here.
        var text: String?

        init(kind: String? = nil, label: String? = nil, at: Date? = nil, earliest: Date? = nil, latest: Date? = nil,
             inS: Double? = nil, text: String? = nil) {
            self.kind = kind; self.label = label; self.at = at; self.earliest = earliest; self.latest = latest
            self.inS = inS; self.text = text
        }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            kind = (try? c.decodeIfPresent(String.self, forKey: .kind)).flatMap { $0 }
            label = (try? c.decodeIfPresent(String.self, forKey: .label)).flatMap { $0 }
            at = (try? c.decodeIfPresent(Date.self, forKey: .at)).flatMap { $0 }
            earliest = (try? c.decodeIfPresent(Date.self, forKey: .earliest)).flatMap { $0 }
            latest = (try? c.decodeIfPresent(Date.self, forKey: .latest)).flatMap { $0 }
            inS = (try? c.decodeIfPresent(Double.self, forKey: .inS)).flatMap { $0 }
            text = (try? c.decodeIfPresent(String.self, forKey: .text)).flatMap { $0 }
        }
    }

    /// `job.skip`: whether an object can be skipped on this print, and if not, the true reason.
    struct SkipRule: Codable, Hashable {
        var available: Bool
        var reason: String?
        init(available: Bool, reason: String? = nil) { self.available = available; self.reason = reason }
        /// Throws unless `available` is a real Bool: a rule that cannot say yes or no is no rule. The Job's decoding
        /// (the `decodeIfPresent` overload below) turns that throw into nil, so the old rule applies instead of Skip
        /// being hidden with no reason.
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            available = try c.decode(Bool.self, forKey: .available)
            reason = (try? c.decodeIfPresent(String.self, forKey: .reason)).flatMap { $0 }
        }
    }

    /// `plate`: whether the last print's part is still on the bed.
    struct Plate: Codable, Hashable {
        /// occupied | clear | unknown
        var state: String?
        var since: Date?
        var file: String?
        init(state: String? = nil, since: Date? = nil, file: String? = nil) { self.state = state; self.since = since; self.file = file }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            state = (try? c.decodeIfPresent(String.self, forKey: .state)).flatMap { $0 }
            since = (try? c.decodeIfPresent(Date.self, forKey: .since)).flatMap { $0 }
            file = (try? c.decodeIfPresent(String.self, forKey: .file)).flatMap { $0 }
        }
        var isOccupied: Bool { state == "occupied" }
    }

    struct SkippedObjects: Codable, Hashable {
        var total: Int
        var skipped: Int
        var skippedNames: [String]?
        var current: String?
    }

    struct Fan: Codable, Hashable, Identifiable {
        var name: String
        var label: String
        var pct: Double
        var controllable: Bool
        var id: String { name }
    }

    struct Heater: Codable, Hashable {
        var current: Double
        var target: Double
    }
    struct Nozzle: Codable, Hashable, Identifiable {
        var id: FlexString
        var current: Double
        var target: Double
        /// The nozzle doing the printing (exactly one row). Absent from an older hub.
        var active: Bool? = nil
    }
    struct Temps: Codable, Hashable {
        var nozzles: [Nozzle]
        var bed: Heater?
        var chamber: Heater?
        /// The one to show where there is room for one: the hub's `active` row, else the first.
        var activeNozzle: Nozzle? { nozzles.first { $0.active == true } ?? nozzles.first }
    }

    struct Material: Codable, Hashable, Identifiable {
        var slot: FlexString
        var tool: Int?
        var colourHex: String?
        var type: String?
        var name: String?
        var remainingPct: Double?
        var active: Bool
        /// The printer's own name for the slot ("AMS 1, slot 5"), when the hub sends one.
        var label: String? = nil
        /// False when the colour is only what someone typed in, not read from the reel's tag (`colour_confirmed`). Nil from an old hub.
        var colourConfirmed: Bool? = nil
        /// False when `remainingPct` is not read from a tag or sensor (`remaining_known`), so the % is not shown. Nil from an old hub.
        var remainingKnown: Bool? = nil
        /// True for a reel the hub found by a route it has not seen confirmed on a live printer (the H3C's 2.85 mm `vir_slot`
        /// reels). Shown, and marked so.
        var unverified: Bool? = nil
        // REEL COLOURS AND RUN-OUT. Each is absent from a hub that predates it, and the row then
        // does exactly what it did before: no colour button, no run-out line.
        /// The hub's verdict on whether tapping this slot's colour may send anything (`colour_settable`). Nil from an old hub:
        /// no button. The app draws exactly what this says.
        var colourSettable: Bool? = nil
        /// The plain sentence for why not ("Colour read from the reel's tag"), shown under the row (`colour_not_settable_why`).
        var colourNotSettableWhy: String? = nil
        /// This reel's run-out forecast for the print in progress (`runs_out`); nil when there is none.
        var runsOut: RunsOut? = nil
        var id: String { slot.value }
        /// The percentage to show, or nil: hidden when the hub says it is not a reading.
        var shownRemainingPct: Double? { remainingKnown == false ? nil : remainingPct }
        /// Drawn hatched, with "colour typed in, not read": only when the hub said the colour was NOT confirmed.
        var colourIsTypedIn: Bool { colourConfirmed == false }
    }

    /// `materials[].runs_out`: only the this-print horizon. Every field is read leniently, so an odd shape costs the line, never the printer.
    struct RunsOut: Codable, Hashable {
        var duringThisPrint: Bool? = nil
        var at: Date? = nil
        /// will_run_out | tight | fine | unknown
        var verdict: String? = nil

        init(duringThisPrint: Bool? = nil, at: Date? = nil, verdict: String? = nil) {
            self.duringThisPrint = duringThisPrint; self.at = at; self.verdict = verdict
        }
        init(from decoder: Decoder) throws {
            guard let c = try? decoder.container(keyedBy: CodingKeys.self) else { return }
            duringThisPrint = (try? c.decodeIfPresent(Bool.self, forKey: .duringThisPrint)).flatMap { $0 }
            at = (try? c.decodeIfPresent(Date.self, forKey: .at)).flatMap { $0 }
            verdict = (try? c.decodeIfPresent(String.self, forKey: .verdict)).flatMap { $0 }
        }
    }

    /// One AMS on a Bambu (`ams_units[]`). Humidity is the printer's own reading; an AMS lite has no sensor (`sensor: false`)
    /// and every number is nil. Read leniently, field by field.
    struct AmsUnit: Codable, Hashable, Identifiable {
        struct Zone: Codable, Hashable {
            var zone: Int? = nil
            var slots: [Int]? = nil
            var humidityPct: Int? = nil
            var tempC: Double? = nil
            init(zone: Int? = nil, slots: [Int]? = nil, humidityPct: Int? = nil, tempC: Double? = nil) {
                self.zone = zone; self.slots = slots; self.humidityPct = humidityPct; self.tempC = tempC
            }
            init(from decoder: Decoder) throws {
                guard let c = try? decoder.container(keyedBy: CodingKeys.self) else { return }
                zone = (try? c.decodeIfPresent(Int.self, forKey: .zone)).flatMap { $0 }
                slots = (try? c.decodeIfPresent([Int].self, forKey: .slots)).flatMap { $0 }
                humidityPct = (try? c.decodeIfPresent(Int.self, forKey: .humidityPct)).flatMap { $0 }
                tempC = (try? c.decodeIfPresent(Double.self, forKey: .tempC)).flatMap { $0 }
            }
        }
        struct Drying: Codable, Hashable {
            var active: Bool? = nil
            var remainingMin: Int? = nil
            var tempC: Double? = nil
            var material: String? = nil
            init(active: Bool? = nil, remainingMin: Int? = nil, tempC: Double? = nil, material: String? = nil) {
                self.active = active; self.remainingMin = remainingMin; self.tempC = tempC; self.material = material
            }
            init(from decoder: Decoder) throws {
                guard let c = try? decoder.container(keyedBy: CodingKeys.self) else { return }
                active = (try? c.decodeIfPresent(Bool.self, forKey: .active)).flatMap { $0 }
                remainingMin = (try? c.decodeIfPresent(Int.self, forKey: .remainingMin)).flatMap { $0 }
                tempC = (try? c.decodeIfPresent(Double.self, forKey: .tempC)).flatMap { $0 }
                material = (try? c.decodeIfPresent(String.self, forKey: .material)).flatMap { $0 }
            }
        }
        var unit: Int = 0
        var label: String = ""
        var kind: String? = nil
        var humidityPct: Int? = nil
        var tempC: Double? = nil
        var zones: [Zone]? = nil
        var drying: Drying? = nil
        /// False on an AMS lite: there is no humidity sensor, so the app draws nothing for it.
        var sensor: Bool? = nil
        /// True until the hub's AMS 3H zone readings have been checked against a real H3C's screen (spec (b)).
        var unverified: Bool? = nil
        /// The hub's own "over the damp line for what is loaded" verdict, when it sends one (`damp`).
        var damp: Bool? = nil
        var id: Int { unit }

        init(unit: Int = 0, label: String = "", kind: String? = nil, humidityPct: Int? = nil, tempC: Double? = nil,
             zones: [Zone]? = nil, drying: Drying? = nil, sensor: Bool? = nil, unverified: Bool? = nil, damp: Bool? = nil) {
            self.unit = unit; self.label = label; self.kind = kind; self.humidityPct = humidityPct; self.tempC = tempC
            self.zones = zones; self.drying = drying; self.sensor = sensor; self.unverified = unverified; self.damp = damp
        }
        init(from decoder: Decoder) throws {
            guard let c = try? decoder.container(keyedBy: CodingKeys.self) else { return }
            unit = ((try? c.decodeIfPresent(Int.self, forKey: .unit)).flatMap { $0 }) ?? 0
            label = ((try? c.decodeIfPresent(String.self, forKey: .label)).flatMap { $0 }) ?? ""
            kind = (try? c.decodeIfPresent(String.self, forKey: .kind)).flatMap { $0 }
            humidityPct = (try? c.decodeIfPresent(Int.self, forKey: .humidityPct)).flatMap { $0 }
            tempC = (try? c.decodeIfPresent(Double.self, forKey: .tempC)).flatMap { $0 }
            zones = (try? c.decodeIfPresent([Zone].self, forKey: .zones)).flatMap { $0 }
            drying = (try? c.decodeIfPresent(Drying.self, forKey: .drying)).flatMap { $0 }
            sensor = (try? c.decodeIfPresent(Bool.self, forKey: .sensor)).flatMap { $0 }
            unverified = (try? c.decodeIfPresent(Bool.self, forKey: .unverified)).flatMap { $0 }
            damp = (try? c.decodeIfPresent(Bool.self, forKey: .damp)).flatMap { $0 }
        }
    }

    struct Camera: Codable, Hashable, Identifiable {
        var id: String
        var name: String
        var liveUrl: String
        var snapshotUrl: String
        /// How fast this camera's pictures actually arrive, IN THE HUB'S OWN WORDS, when that is slower than
        /// video. The Snapmaker U1 sets it ("About one picture every few seconds, not smooth video.") because
        /// its firmware refuses to go faster. Written by the driver, carried through `camera_entry`, and shown
        /// verbatim -- the app must not invent a second phrase for the same fact.
        var note: String?
        /// True for an ADDITIONAL camera (a Reolink on the SV08 Max): listed after the printer's own camera, never
        /// recorded. Absent from an older hub, which sends one camera and no such field.
        var extra: Bool?
        var kind: String?
        /// "top" when the print is in the top of this camera's picture (the A1's sits low, looking up at the nozzle), so a box
        /// that has to crop it keeps the top. Absent: keep the middle. Decided by the hub; see `cropAnchor`.
        var keep: String?
    }

    func can(_ capability: String) -> Bool { capabilities.contains(capability) }
    var isOffline: Bool { !online || state == .offline }

    init(id: String, name: String, colour: String? = nil, family: PrinterFamily, brand: String,
         model: String, shape: PrinterShape, tier: CapabilityTier, online: Bool, state: PrinterState,
         job: Job? = nil, temps: Temps? = nil, materials: [Material] = [], cameras: [Camera] = [],
         alerts: [PrinterAlert] = [], alertHistory: [PrinterAlert] = [], capabilities: [String] = [], host: String? = nil, connection: String? = nil,
         speedFactor: Double? = nil, liveVelocity: Double? = nil, mcuTemp: Double? = nil, hostTemp: Double? = nil,
         speedLevel: String? = nil, alpha: Double? = nil, fans: [Fan] = [], imageUrl: String? = nil,
         zOffset: Double? = nil, flowFactor: Double? = nil, lightOn: Bool? = nil) {
        self.id = id; self.name = name; self.colour = colour; self.family = family; self.brand = brand
        self.model = model; self.shape = shape; self.tier = tier; self.online = online; self.state = state
        self.job = job; self.temps = temps; self.materials = materials; self.cameras = cameras
        self.alerts = alerts; self.alertHistory = alertHistory; self.capabilities = capabilities
        self.host = host; self.connection = connection; self.speedFactor = speedFactor
        self.liveVelocity = liveVelocity; self.mcuTemp = mcuTemp; self.hostTemp = hostTemp
        self.speedLevel = speedLevel; self.alpha = alpha; self.fans = fans; self.imageUrl = imageUrl
        self.zOffset = zOffset; self.flowFactor = flowFactor; self.lightOn = lightOn
    }

    // Collections default to empty rather than failing the whole decode.
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        colour = try c.decodeIfPresent(String.self, forKey: .colour)
        family = try c.decode(PrinterFamily.self, forKey: .family)
        brand = try c.decodeIfPresent(String.self, forKey: .brand) ?? ""
        model = try c.decodeIfPresent(String.self, forKey: .model) ?? ""
        shape = try c.decode(PrinterShape.self, forKey: .shape)
        tier = try c.decode(CapabilityTier.self, forKey: .tier)
        online = try c.decode(Bool.self, forKey: .online)
        state = try c.decode(PrinterState.self, forKey: .state)
        job = try c.decodeIfPresent(Job.self, forKey: .job)
        temps = try c.decodeIfPresent(Temps.self, forKey: .temps)
        materials = try c.decodeIfPresent([Material].self, forKey: .materials) ?? []
        cameras = try c.decodeIfPresent([Camera].self, forKey: .cameras) ?? []
        alerts = try c.decodeIfPresent([PrinterAlert].self, forKey: .alerts) ?? []
        alertHistory = try c.decodeIfPresent([PrinterAlert].self, forKey: .alertHistory) ?? []
        notes = (try? c.decodeIfPresent([PrinterNote].self, forKey: .notes)) ?? []
        capabilities = try c.decodeIfPresent([String].self, forKey: .capabilities) ?? []
        host = try c.decodeIfPresent(String.self, forKey: .host)
        connection = try c.decodeIfPresent(String.self, forKey: .connection)
        speedFactor = try c.decodeIfPresent(Double.self, forKey: .speedFactor)
        liveVelocity = try c.decodeIfPresent(Double.self, forKey: .liveVelocity)
        mcuTemp = try c.decodeIfPresent(Double.self, forKey: .mcuTemp)
        hostTemp = try c.decodeIfPresent(Double.self, forKey: .hostTemp)
        speedLevel = try c.decodeIfPresent(String.self, forKey: .speedLevel)
        alpha = try c.decodeIfPresent(Double.self, forKey: .alpha)
        fans = try c.decodeIfPresent([Fan].self, forKey: .fans) ?? []
        imageUrl = try c.decodeIfPresent(String.self, forKey: .imageUrl)
        zOffset = try c.decodeIfPresent(Double.self, forKey: .zOffset)
        flowFactor = try c.decodeIfPresent(Double.self, forKey: .flowFactor)
        lightOn = try c.decodeIfPresent(Bool.self, forKey: .lightOn)
        clogCheck = try c.decodeIfPresent(Bool.self, forKey: .clogCheck)
        // Read as numbers and kept whole: a hub that ever wrote 1.0e8 must not fail the whole printer's decode.
        filePosition = (try? c.decodeIfPresent(Double.self, forKey: .filePosition)).flatMap { $0 }.flatMap { $0.isFinite ? Int($0) : nil }
        fileSize = (try? c.decodeIfPresent(Double.self, forKey: .fileSize)).flatMap { $0 }.flatMap { $0.isFinite ? Int($0) : nil }
        // A shape this app cannot read costs the second line, never the printer.
        lastPrint = (try? c.decodeIfPresent(LastPrint.self, forKey: .lastPrint)).flatMap { $0 }
        // Each row on its own, so one unreadable tool costs that tool's row and nothing else.
        let toolRows: [LenientTool] = (try? c.decodeIfPresent([LenientTool].self, forKey: .tools)) ?? []
        tools = toolRows.compactMap(\.tool)
        heardAt = (try? c.decodeIfPresent(Date.self, forKey: .heardAt)).flatMap { $0 }
        pauseReason = (try? c.decodeIfPresent(PauseReason.self, forKey: .pauseReason)).flatMap { $0 }
        plate = (try? c.decodeIfPresent(Plate.self, forKey: .plate)).flatMap { $0 }
        amsUnits = (try? c.decodeIfPresent([AmsUnit].self, forKey: .amsUnits)).flatMap { $0 } ?? []
    }

    private struct LenientTool: Decodable {
        var tool: PrintTool?
        init(from decoder: Decoder) throws { tool = try? PrintTool(from: decoder) }
    }

    /// The small second line under "Ready": "Last print finished 2h ago", or nil. Only for an idle printer: the plate may
    /// still hold the part. From the hub's `last_print` (which survives a Klipper restart); from an older hub, the printer's
    /// own `complete` / `cancelled` without a time.
    func lastPrintLine(now: Date = Date()) -> String? {
        guard online, state.isIdle else { return nil }
        if let lp = lastPrint {
            let verb: String
            switch lp.outcome {
            case "complete": verb = "finished"
            case "cancelled": verb = "cancelled"
            case "error": verb = "failed"
            default: verb = "ended"
            }
            guard let at = lp.endedAt else { return "Last print \(verb)" }
            return "Last print \(verb) \(Printer.ago(at, now: now))"
        }
        switch state {
        case .complete: return "Last print finished"
        case .cancelled: return "Last print cancelled"
        default: return nil
        }
    }

    /// "just now", "5 min ago", "2h ago", "3 days ago".
    static func ago(_ date: Date, now: Date = Date()) -> String {
        let s = max(0, now.timeIntervalSince(date))
        if s < 60 { return "just now" }
        if s < 3600 { return "\(Int(s / 60)) min ago" }
        if s < 86_400 { return "\(Int(s / 3600))h ago" }
        let d = Int(s / 86_400)
        return d == 1 ? "1 day ago" : "\(d) days ago"
    }
}

/// A note for the printer's page (`notes` on the wire). Never an alert: see `Printer.notes`.
struct PrinterNote: Codable, Hashable, Identifiable {
    var id: String
    var text: String
    /// The hub sets `retry: true` when the note can be cleared by "Try the controls again"
    /// (`POST /v1/printers/{id}/controls/retry`): a Bambu that refused one of the hub's own unsigned commands.
    var retry: Bool? = nil
    var offersRetry: Bool { retry == true }
}

struct PrinterAlert: Codable, Hashable, Identifiable {
    var id: FlexString
    var at: Date
    var level: AlertLevel
    var text: String
    /// WHAT KIND of alert, if the hub says. The v1 contract does not carry it
    /// (`docs/HUB-API-CONTRACT.md:40`), so `AlertFeed.category(for:)` derives the category from
    /// the text today. This field exists so that derivation can be retired rather than relied on:
    /// when the hub starts stamping one of its own event names here, it wins.
    /// Optional, so a v1 hub still decodes.
    var kind: String? = nil
    /// `false` on a RESOLVED alert: the condition is over and the row is a record, not a problem
    /// (`docs/HUB-API-CONTRACT.md`). Absent from a hub that predates it, and absent on every
    /// ordinary live alert; use `isLive`, never this directly.
    var live: Bool? = nil
    /// When the hub saw the condition stop. Present only on a resolved alert, and the older hub
    /// that served `live: true` beside it is the reason `isLive` reads this too.
    var resolvedAt: Date? = nil
    /// Why it ended: `no_longer_reported`, `print_failed`, `job_ended`, `cleared_by_hand`, ...
    var resolution: String? = nil
    /// `true` on a history row he moved there with Clear, as opposed to one that aged out of the list.
    var dismissed: Bool? = nil
    /// The picture frozen with this alert's push (wave 3), drawn as the row's thumbnail. Nil from an older hub.
    var pictureUrl: String? = nil

    /// The hub's `kind` for "the printer stopped itself mid-print and its heaters are off" (`shutdown_incident.ALERT_KIND`).
    static let printerShutdownKind = "printer_shutdown"

    /// IS THIS A PROBLEM THE PRINTER HAS RIGHT NOW? The one question that splits "Needs you" from
    /// the bell's record. It reads the hub's own `live` flag and not `level`: the split used to
    /// lean on resolved alerts happening to be served as `info`, which is a side effect that the
    /// next hub change could undo without anyone noticing.
    ///
    /// A missing flag means live (every alert before this existed was), but a `resolvedAt` beats a
    /// stray `live: true`: an earlier hub build marked resolved rows live while they merely
    /// lingered, and showing one of those as a current problem is the bug this field was added for.
    var isLive: Bool { (live ?? true) && resolvedAt == nil }
}

// MARK: - Discovery + catalogue + pairing

struct DiscoveredPrinter: Codable, Hashable, Identifiable {
    var family: PrinterFamily
    var brand: String
    var model: String
    var shape: PrinterShape
    var host: String
    var serial: String?
    var nameHint: String?
    var alreadyPaired: Bool

    var id: String { "\(host)|\(serial ?? "")" }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        family = try c.decode(PrinterFamily.self, forKey: .family)
        brand = try c.decodeIfPresent(String.self, forKey: .brand) ?? ""
        model = try c.decodeIfPresent(String.self, forKey: .model) ?? ""
        shape = try c.decodeIfPresent(PrinterShape.self, forKey: .shape) ?? .corexy_enclosed
        host = try c.decode(String.self, forKey: .host)
        serial = try c.decodeIfPresent(String.self, forKey: .serial)
        nameHint = try c.decodeIfPresent(String.self, forKey: .nameHint)
        alreadyPaired = try c.decodeIfPresent(Bool.self, forKey: .alreadyPaired) ?? false
    }
    init(family: PrinterFamily, brand: String, model: String, shape: PrinterShape, host: String,
         serial: String?, nameHint: String?, alreadyPaired: Bool) {
        self.family = family; self.brand = brand; self.model = model; self.shape = shape
        self.host = host; self.serial = serial; self.nameHint = nameHint; self.alreadyPaired = alreadyPaired
    }
}

/// The contract describes the catalogue only loosely ("brands -> models with shape, family,
/// pairing_steps[] with image_key, and the fields needed"). This is the shape the app expects:
/// `{"brands":[{"id","name","models":[{"id","name","family","shape","fields":[...],
/// "pairing_steps":[{"text","image_key"}]}]}]}`. A bare top-level array of brands is also
/// accepted, and a model may carry `fields_needed` instead of `fields`.
struct Catalogue: Codable, Hashable {
    var brands: [Brand]

    struct Brand: Codable, Hashable, Identifiable {
        var id: String
        var name: String
        var models: [Model]
        init(id: String, name: String, models: [Model]) { self.id = id; self.name = name; self.models = models }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: Keys.self)
            let name = try c.decodeIfPresent(String.self, forKey: .name)
                ?? c.decodeIfPresent(String.self, forKey: .brand) ?? ""
            self.name = name
            self.id = try c.decodeIfPresent(String.self, forKey: .id) ?? name.lowercased()
            self.models = try c.decodeIfPresent([Model].self, forKey: .models) ?? []
        }
        enum Keys: String, CodingKey { case id, name, brand, models }
        func encode(to encoder: Encoder) throws {
            var c = encoder.container(keyedBy: Keys.self)
            try c.encode(id, forKey: .id); try c.encode(name, forKey: .name); try c.encode(models, forKey: .models)
        }
    }

    struct Model: Codable, Hashable, Identifiable {
        var id: String
        var name: String
        var family: PrinterFamily
        var shape: PrinterShape
        var fields: [String]
        var pairingSteps: [Step]
        init(id: String, name: String, family: PrinterFamily, shape: PrinterShape, fields: [String], pairingSteps: [Step]) {
            self.id = id; self.name = name; self.family = family; self.shape = shape
            self.fields = fields; self.pairingSteps = pairingSteps
        }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: Keys.self)
            name = try c.decode(String.self, forKey: .name)
            id = try c.decodeIfPresent(String.self, forKey: .id) ?? name.lowercased()
            family = try c.decode(PrinterFamily.self, forKey: .family)
            shape = try c.decode(PrinterShape.self, forKey: .shape)
            fields = try c.decodeIfPresent([String].self, forKey: .fields)
                ?? c.decodeIfPresent([String].self, forKey: .fieldsNeeded) ?? []
            pairingSteps = try c.decodeIfPresent([Step].self, forKey: .pairingSteps) ?? []
        }
        enum Keys: String, CodingKey { case id, name, family, shape, fields, fieldsNeeded, pairingSteps }
        func encode(to encoder: Encoder) throws {
            var c = encoder.container(keyedBy: Keys.self)
            try c.encode(id, forKey: .id); try c.encode(name, forKey: .name)
            try c.encode(family, forKey: .family); try c.encode(shape, forKey: .shape)
            try c.encode(fields, forKey: .fields); try c.encode(pairingSteps, forKey: .pairingSteps)
        }
    }

    struct Step: Codable, Hashable {
        var text: String
        var imageKey: String?
    }

    init(brands: [Brand]) { self.brands = brands }
    init(from decoder: Decoder) throws {
        if let arr = try? [Brand](from: decoder) { brands = arr; return }
        let c = try decoder.container(keyedBy: Keys.self)
        brands = try c.decode([Brand].self, forKey: .brands)
    }
    enum Keys: String, CodingKey { case brands }
    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: Keys.self)
        try c.encode(brands, forKey: .brands)
    }
}

struct AddPrinterRequest: Codable, Hashable {
    var family: PrinterFamily
    var host: String
    var credentials: [String: String]
    var name: String
    var colour: String
}

struct PrinterPatch: Codable, Hashable {
    var name: String?
    var colour: String?
    // Parity additions: per-printer settings page (address, camera port, credentials).
    var host: String?
    var cameraPort: Int?
    var credentials: [String: String]?
    init(name: String? = nil, colour: String? = nil, host: String? = nil, cameraPort: Int? = nil,
         credentials: [String: String]? = nil) {
        self.name = name; self.colour = colour; self.host = host
        self.cameraPort = cameraPort; self.credentials = credentials
    }
}

/// What the hub reports after DELETE. The contract says only "returns what was deleted",
/// so every field is optional and unknown shapes decode to empty.
struct DeleteReport: Codable, Hashable {
    var deleted: [String]
    init(deleted: [String] = []) { self.deleted = deleted }
    init(from decoder: Decoder) throws {
        if let c = try? decoder.container(keyedBy: Keys.self),
           let d = try? c.decode([String].self, forKey: .deleted) { deleted = d } else { deleted = [] }
    }
    enum Keys: String, CodingKey { case deleted }
}

// MARK: - Commands

struct CommandRequest: Codable, Hashable {
    var action: String
    var args: [String: JSONValue]
    var expectState: PrinterState
    var confirmToken: String?
    /// `"emergency_stop"`: the person already answered the app's own "Emergency stop?" (EmergencyStop). The hub sends a
    /// lone M112 carrying it at once, with no card (docs/HUB-API-CONTRACT.md). Nil on every other request.
    var confirmedInApp: String?

    init(action: String, args: [String: JSONValue] = [:], expectState: PrinterState, confirmToken: String? = nil,
         confirmedInApp: String? = nil) {
        self.action = action; self.args = args; self.expectState = expectState; self.confirmToken = confirmToken
        self.confirmedInApp = confirmedInApp
    }
}

struct ApprovalCard: Codable, Hashable {
    var title: String
    var whatHappens: String
    var whyRisky: String
}

/// Body of a 428 response.
struct ConfirmationRequired: Codable, Hashable {
    var confirmToken: String
    var card: ApprovalCard
}

enum CommandOutcome: Equatable {
    case sent
    /// Sent, and the hub returned the printer's reply text (console).
    case sentWithResponse(String)
    /// 409: the printer's state differs from what the app showed. Nothing was sent.
    case stateChanged
    /// 428: show the card; resend with the token to proceed.
    case needsConfirmation(token: String, card: ApprovalCard)
    /// 503: kill switch is on.
    case killSwitch
}

// MARK: - Recordings

struct Recording: Codable, Hashable, Identifiable {
    var jobId: String
    var file: String
    var startedAt: Date
    var endedAt: Date?
    var outcome: String
    var frames: Int
    var hasVideo: Bool
    var flags: [Flag]
    var id: String { jobId }

    /// Set by the app after fetching (the contract's recording rows do not name their printer).
    var printerId: String? = nil

    struct Flag: Codable, Hashable {
        var at: Date
        var layer: Int?
        var kind: FlagKind
        var text: String
    }

    enum CodingKeys: String, CodingKey {
        case jobId, file, startedAt, endedAt, outcome, frames, hasVideo, flags
    }
    init(jobId: String, file: String, startedAt: Date, endedAt: Date?, outcome: String,
         frames: Int, hasVideo: Bool, flags: [Flag], printerId: String? = nil) {
        self.jobId = jobId; self.file = file; self.startedAt = startedAt; self.endedAt = endedAt
        self.outcome = outcome; self.frames = frames; self.hasVideo = hasVideo; self.flags = flags
        self.printerId = printerId
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        jobId = try c.decode(String.self, forKey: .jobId)
        file = try c.decodeIfPresent(String.self, forKey: .file) ?? ""
        startedAt = try c.decode(Date.self, forKey: .startedAt)
        endedAt = try c.decodeIfPresent(Date.self, forKey: .endedAt)
        outcome = try c.decodeIfPresent(String.self, forKey: .outcome) ?? ""
        frames = try c.decodeIfPresent(Int.self, forKey: .frames) ?? 0
        hasVideo = try c.decodeIfPresent(Bool.self, forKey: .hasVideo) ?? false
        flags = try c.decodeIfPresent([Flag].self, forKey: .flags) ?? []
    }
}

/// What an outcome means, in the words a person sees. THE SINGLE MAPPING: History, Playback and the
/// no-`/prints` fallback all go through this enum, so no screen can show a raw token.
///
/// THREE VOCABULARIES MEET IN THIS FILE. They are different words for different things:
///  1. per-RECORDING `outcome` (the `jobs` table; what `/recordings` returns): written by
///     `Recorder._end` -> `store.end_job` as complete / cancelled / error / unknown, or NULL while
///     open. THIS is what `init(outcome:endedAt:)` maps.
///  2. print-LEDGER outcome (a separate store): success / failed / cancelled_by_user, written by
///     `_ledger_step`. It never reaches a recording row and is NOT mapped here.
///  3. the `/v1/printers/{id}/prints` route's `state` (`PrintRun.state`): complete / cancelled /
///     error / in_progress / not_recorded, produced by the History grouping. `init(printState:)`
///     reads it back; `printState` writes it, used only by `PrintRun.init(single:)`.
enum RecordingOutcome: Equatable, CaseIterable {
    case recording, finished, stopped, failed, notRecorded

    /// Vocabulary 1.
    init(outcome: String, endedAt: Date?) {
        if endedAt == nil { self = .recording; return }
        switch outcome {
        case "complete": self = .finished
        case "cancelled": self = .stopped
        case "error": self = .failed
        default: self = .notRecorded      // "unknown", NULL on a closed recording, or a word we do not know
        }
    }

    /// Vocabulary 3. A word we do not know is `notRecorded`, never shown raw.
    init(printState: String) {
        switch printState {
        case "in_progress": self = .recording
        case "complete": self = .finished
        case "cancelled": self = .stopped
        case "error": self = .failed
        default: self = .notRecorded
        }
    }

    /// Vocabulary 3, the inverse of `init(printState:)`.
    var printState: String {
        switch self {
        case .recording: return "in_progress"
        case .finished: return "complete"
        case .stopped: return "cancelled"
        case .failed: return "error"
        case .notRecorded: return "not_recorded"
        }
    }

    /// Where the words are shown. The mapping is one; only the running state is worded for its subject.
    enum Context {
        /// A PRINT (a History row): the printer is working.
        case print
        /// A single camera CLIP (the Playback screen): the camera is capturing.
        case clip
    }

    func label(in context: Context) -> String {
        switch self {
        case .recording: return context == .print ? "Printing now" : "Recording"
        case .finished: return "Finished"
        // The hub's `cancelled` (the printer's own end state, or a recording closed as cancelled) is a CANCEL, and says
        // so. "Stopped" read as an unexplained halt on build 33's Jobs list. An end the hub did not see is
        // `notRecorded` ("Result not recorded"), never this.
        case .stopped: return "Cancelled"
        case .failed: return "Failed"
        case .notRecorded: return "Result not recorded"
        }
    }
}

extension Recording {
    var outcomeKind: RecordingOutcome { RecordingOutcome(outcome: outcome, endedAt: endedAt) }
}

/// One print as a person means it. The hub records in SEGMENTS (it closes every open recording when it
/// restarts and opens another seconds later), so one long print is several; `GET /v1/printers/{id}/prints`
/// folds them back. Playback of a print must cover every segment, in order.
struct PrintRun: Codable, Hashable, Identifiable {
    var printId: String
    var file: String
    var startedAt: Date
    var endedAt: Date?
    var durationS: Double
    /// `in_progress`, `complete`, `cancelled`, `error`, or `not_recorded` (the hub never saw it end).
    var state: String
    var frames: Int
    var hasVideo: Bool
    var flags: [Recording.Flag]
    var segments: [Segment]
    /// Where the hub serves a picture of what this print made (`/v1/prints/{id}/picture`). Nil from an older hub; the
    /// app then derives the same address from `printId`, which is what `PictureRequest.print` does.
    var pictureUrl: String? = nil
    /// THE NAME TO SHOW, decided by the hub (`print_name.py`): the model's real name when the file is named after its
    /// slicer settings and the hub read the model's own title, else the file name without its extension. Nil from an
    /// older hub; `PrintName.of` then works the same answer out from `file`.
    var displayName: String? = nil
    /// The slicer-settings words the file was named with ("0.15mm layer, 1 walls, 19% infill"), shown UNDER the name.
    /// Nil when the file name was a real name.
    var displayDetail: String? = nil
    var id: String { printId }

    /// Set by the app after fetching, as with `Recording`.
    var printerId: String? = nil

    /// The hub LEDGER's pause figures for this print, the same ones the job detail uses, so the History row and the
    /// detail cannot disagree. Nil from a hub that does not send them, and also when the ledger has no certain match.
    var pauses: Int? = nil
    var pausedS: Double? = nil
    var pausedUnwatchedS: Double? = nil
    var pausedHasBlindSpot: Bool? = nil

    /// The files this print was made from and made, as the hub keeps them (`print_files.py`): the G-code it copied off the
    /// printer, and the model (3MF) it could link that G-code to. Nil from an older hub, which then knows nothing of either;
    /// the app falls back to matching the file name against the Library, as it always did.
    var files: PrintFiles? = nil

    struct Segment: Codable, Hashable {
        var jobId: String
        var startedAt: Date
        var endedAt: Date?
        var frames: Int
        var outcome: String?
    }

    enum CodingKeys: String, CodingKey {
        case printId, file, startedAt, endedAt, durationS, state, frames, hasVideo, flags, segments, pictureUrl
        case displayName, displayDetail
        case pauses, pausedS, pausedUnwatchedS, pausedHasBlindSpot
        case files
    }

    init(printId: String, file: String, startedAt: Date, endedAt: Date?, durationS: Double, state: String,
         frames: Int, hasVideo: Bool, flags: [Recording.Flag], segments: [Segment], printerId: String? = nil) {
        self.printId = printId; self.file = file; self.startedAt = startedAt; self.endedAt = endedAt
        self.durationS = durationS; self.state = state; self.frames = frames; self.hasVideo = hasVideo
        self.flags = flags; self.segments = segments; self.printerId = printerId
    }

    /// A hub with no `/prints` route: each recording stands alone.
    ///
    /// Takes vocabulary 1 (a RECORDING's `outcome`, via `RecordingOutcome`) and produces vocabulary 3
    /// (a print's `state`). Vocabulary 2, the print ledger's success / failed / cancelled_by_user, is a
    /// different store and never arrives here, so it is deliberately not mapped. An end nobody saw is
    /// `not_recorded`, never a guess.
    init(single r: Recording) {
        self.init(printId: r.jobId, file: r.file, startedAt: r.startedAt, endedAt: r.endedAt,
                  durationS: (r.endedAt ?? Date()).timeIntervalSince(r.startedAt),
                  state: r.outcomeKind.printState,
                  frames: r.frames, hasVideo: r.hasVideo, flags: r.flags,
                  segments: [Segment(jobId: r.jobId, startedAt: r.startedAt, endedAt: r.endedAt,
                                     frames: r.frames, outcome: r.outcome)],
                  printerId: r.printerId)
    }

    /// The one mapping, read from this print's `state` (vocabulary 3).
    var outcomeKind: RecordingOutcome { RecordingOutcome(printState: state) }

    /// Plain English for the history row; the raw state words never reach the screen.
    var stateLabel: String { outcomeKind.label(in: .print) }
}

/// WHAT THE HUB KEEPS OF A PRINT: its G-code (copied read-only off the printer) and the model it is linked to.
/// `GET /v1/printers/{id}/prints` carries one per row and `GET /v1/print-files` returns exactly this.
///
/// Decoding is deliberately forgiving: this rides on EVERY row of History, so a field of an unexpected shape must cost the
/// screen its Files card and nothing more. It must never make the whole list fail to load. An unknown `state` is kept as the
/// hub's own word, never mapped to a guess.
struct PrintFiles: Codable, Hashable {
    var gcode: Gcode?
    var source: Source?
    /// Said when there is no linked model: why, and what to do ("Add that 3MF to your Library and it will be linked.").
    var sourceSentence: String?

    init(gcode: Gcode? = nil, source: Source? = nil, sourceSentence: String? = nil) {
        self.gcode = gcode; self.source = source; self.sourceSentence = sourceSentence
    }

    enum CodingKeys: String, CodingKey { case gcode, source, sourceSentence }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        gcode = try? c.decodeIfPresent(Gcode.self, forKey: .gcode)
        source = try? c.decodeIfPresent(Source.self, forKey: .source)
        sourceSentence = try? c.decodeIfPresent(String.self, forKey: .sourceSentence)
    }

    struct Gcode: Codable, Hashable {
        /// `kept`, `queued`, `fetching`, `waiting`, `failed`, `gone`, `unsupported`, `too_big`, `no_room`, or a word from a
        /// newer hub. Kept as sent.
        var state: String
        var name: String?
        /// Plain English from the hub, shown as it is.
        var sentence: String?
        var libraryId: String?
        /// Where the hub holds the kept G-code. Only on `kept`.
        var path: String?
        var size: Int?
        var done: Double?
        var total: Double?
        var title: String?
        var settingsCount: Int?
        var hasPicture: Bool?

        init(state: String, name: String? = nil, sentence: String? = nil, libraryId: String? = nil, path: String? = nil,
             size: Int? = nil, done: Double? = nil, total: Double? = nil, title: String? = nil,
             settingsCount: Int? = nil, hasPicture: Bool? = nil) {
            self.state = state; self.name = name; self.sentence = sentence; self.libraryId = libraryId; self.path = path
            self.size = size; self.done = done; self.total = total; self.title = title
            self.settingsCount = settingsCount; self.hasPicture = hasPicture
        }

        enum CodingKeys: String, CodingKey {
            case state, name, sentence, libraryId, path, size, done, total, title, settingsCount, hasPicture
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            state = (try? c.decodeIfPresent(String.self, forKey: .state)) ?? ""
            name = try? c.decodeIfPresent(String.self, forKey: .name)
            sentence = try? c.decodeIfPresent(String.self, forKey: .sentence)
            libraryId = try? c.decodeIfPresent(String.self, forKey: .libraryId)
            path = try? c.decodeIfPresent(String.self, forKey: .path)
            size = try? c.decodeIfPresent(Int.self, forKey: .size)
            done = try? c.decodeIfPresent(Double.self, forKey: .done)
            total = try? c.decodeIfPresent(Double.self, forKey: .total)
            title = try? c.decodeIfPresent(String.self, forKey: .title)
            settingsCount = try? c.decodeIfPresent(Int.self, forKey: .settingsCount)
            hasPicture = try? c.decodeIfPresent(Bool.self, forKey: .hasPicture)
        }

        /// The hub is still going to get this file. The screen says so instead of "not available".
        var isComing: Bool { Self.comingStates.contains(state) }
        static let comingStates: Set<String> = ["queued", "fetching", "waiting"]
        /// The hub holds the G-code. A `kept` with no path cannot be opened, so it is not treated as kept.
        var isKept: Bool { state == "kept" && !(path ?? "").isEmpty }
    }

    struct Source: Codable, Hashable {
        var libraryId: String?
        /// Where the hub holds the model. What the viewer, the slicer settings and the CAD tools open.
        var path: String
        var name: String?
        var file: String?
        /// `import`, `embedded`, `name` or `objects`: how the hub knew. Not shown; `sentence` says it in words.
        var how: String?
        var sentence: String?
        /// How big the print is next to this model, as a fraction (0.6 = printed at 60%). Only when the person chose a model
        /// that was a different size from the print (`POST /v1/print-files/link`); nil otherwise.
        var scale: Double?

        init(libraryId: String? = nil, path: String, name: String? = nil, file: String? = nil, how: String? = nil,
             sentence: String? = nil, scale: Double? = nil) {
            self.libraryId = libraryId; self.path = path; self.name = name; self.file = file; self.how = how
            self.sentence = sentence; self.scale = scale
        }
    }

    /// Whether the hub is still fetching this print's G-code (so the screen keeps asking).
    var isComing: Bool { gcode?.isComing ?? false }
}

struct IndexEntry: Codable, Hashable, Identifiable {
    var at: Date
    var layer: Int?
    var state: PrinterState
    var thumbUrl: String
    var frameUrl: String
    var id: Date { at }
}

// MARK: - Health

struct HubHealth: Codable, Hashable {
    var version: String
    var uptimeS: Double?
    var drivers: [String: String]
    var recorder: Recorder?
    var killSwitch: Bool

    struct Recorder: Codable, Hashable {
        var writing: Bool
        var freeGb: Double?
        var usedGb: Double?
        /// The total the hub keeps its print recordings under (25 GB unless changed on the Mac). Older hubs send none.
        var capGb: Double? = nil
    }
}

/// The Settings line for print recordings: "6.2 GB of 25 GB". Pure, so the wording is a test.
enum RecordingSpace {
    static func text(_ r: HubHealth.Recorder?) -> String? {
        guard let r, let used = r.usedGb else { return nil }
        let u = used >= 10 ? String(format: "%.0f GB", used) : String(format: "%.1f GB", used)
        guard let cap = r.capGb, cap > 0 else { return u }
        return "\(u) of \(String(format: "%.0f GB", cap))"
    }
}

// MARK: - Errors

struct PairingFailure: Equatable {
    var reason: String
    var fix: String
}

/// The hub answered a picture request with 202: "not yet". For a G-code file with no picture of its own the hub draws
/// one in the background (`gcode_preview.py`), which takes up to a minute for a big file, and says so rather than
/// holding the request. This is NOT a failure and must not be shown as one: `HubImage` waits and asks again.
struct PictureNotReady: Error, Equatable {
    var sentence: String
}

/// How long a picture request keeps asking after a 202, and how often. Bounded on purpose: a folder of twenty files
/// has twenty tiles asking at once, so the pause grows to half a minute and the asking stops after ten minutes
/// (the hub gives up on a drawing long before that). Pure, so the bound is a test and not a hope.
enum PictureRetry {
    static let giveUpAfter: TimeInterval = 600
    /// Seconds to wait before attempt number `attempt` (0 = the first retry), or nil when it is time to stop.
    static func delay(attempt: Int) -> TimeInterval? {
        let steps: [TimeInterval] = [6, 6, 10, 15, 20]
        let d = attempt < steps.count ? steps[attempt] : 30
        let spent = steps.prefix(attempt).reduce(0, +) + Double(max(0, attempt - steps.count)) * 30
        return spent + d > giveUpAfter ? nil : d
    }

    /// Ask for a picture, and while the hub says "I am drawing it" (`PictureNotReady`) ask again after `delay`.
    /// `onDrawing` hears the hub's sentence while waiting and nil once that is over. Any other error is thrown at
    /// once; running out of schedule rethrows the last `PictureNotReady`; cancelling (the tile left the screen)
    /// stops it between asks. `sleep` is injectable so a test does not wait ten minutes.
    static func fetch(_ get: () async throws -> Data, onDrawing: (String?) -> Void,
                      sleep: (TimeInterval) async throws -> Void = { try await Task.sleep(nanoseconds: UInt64($0 * 1_000_000_000)) }
    ) async throws -> Data {
        var attempt = 0
        while true {
            do {
                let data = try await get()
                onDrawing(nil)
                return data
            } catch let n as PictureNotReady {
                try Task.checkCancellation()
                guard let wait = delay(attempt: attempt) else { onDrawing(nil); throw n }
                onDrawing(n.sentence)
                attempt += 1
                try await sleep(wait)
            }
        }
    }
}

enum HubError: Error, Equatable {
    case notConfigured
    case unauthorized
    case killSwitch
    case notFound
    case unprocessable(PairingFailure)
    case server(status: Int, message: String)
    /// A camera the hub reached but could not get a picture from. `reason` and `fix` are the
    /// hub's own words, so the app never has to invent wording for it.
    case cameraUnavailable(reason: String, fix: String)
    case transport(String)
    case decoding(String)
    /// This transport (the relay) cannot carry this call, and the hub is fine. The payload is the customer-facing
    /// sentence. Never shown as "update your hub": updating changes nothing.
    case needsDirectConnection(String)
    /// The attempt was replaced or abandoned by the app itself (a route change, a screen closing), not refused by the
    /// hub or lost on the network. It is NOT a failure to report: `HubStore.refresh` ignores it. The words exist only
    /// for the call sites that print any `HubError`, so nothing ever shows Swift's own text for a cancellation.
    case cancelled

    /// True for every spelling of "this attempt was cancelled": Swift's `CancellationError`, `URLError.cancelled`, and the
    /// `HubError.cancelled` the clients now throw. The user's phone showed "(Swift.CancellationError error 1.)" on a card
    /// because the HTTP client wrapped a cancellation into `.transport` like any other network error.
    static func isCancellation(_ error: Error) -> Bool {
        if error is CancellationError { return true }
        if let h = error as? HubError, h == .cancelled { return true }
        let ns = error as NSError
        return ns.domain == NSURLErrorDomain && ns.code == NSURLErrorCancelled
    }

    /// What a client throws when the transport fails: `.cancelled` for a cancellation, else `.transport`.
    static func wrapTransport(_ error: Error) -> HubError {
        isCancellation(error) ? .cancelled : .transport((error as NSError).localizedDescription)
    }

    /// Whether asking again can possibly give a different answer. A 413 is a SIZE: the same request next time is the same
    /// size, so a "Try again" beside it only trains the customer to tap a button that cannot work. `needsDirectConnection`
    /// is the same shape (the transport cannot carry the call, and tapping does not change the transport).
    var retryCanHelp: Bool {
        switch self {
        case .server(let status, _): return status != 413
        case .needsDirectConnection: return false
        default: return true
        }
    }

    /// A 5xx with no words of its own (review C13). It used to read "The hub returned an error (500).", a number and no next step.
    static let serverTroubleWords = "The hub ran into a problem with that. Try again in a moment."
    /// An answer this app could not read (review C12): almost always the app and the hub being different versions.
    static let versionMismatchWords = "This app and the PrinterPilot hub on your Mac don't match. Update both, then try again."

    /// The decoding message, PLAIN WORDS ONLY. A caller that wrote its own sentence keeps it; anything that looks like a Swift
    /// decoding dump (`keyNotFound(CodingKeys(...`) is replaced by the version sentence. The dump is logged where it is made.
    static func plainDecoding(_ m: String) -> String {
        let t = m.trimmingCharacters(in: .whitespacesAndNewlines)
        let technical = ["CodingKeys", "keyNotFound", "typeMismatch", "valueNotFound", "dataCorrupted", "Swift.", "codingPath",
                         "debugDescription", "NSCocoaErrorDomain"]
        if t.isEmpty || technical.contains(where: { t.contains($0) }) { return versionMismatchWords }
        return t
    }

    var message: String {
        switch self {
        case .notConfigured: return "No hub address set. Open Settings and add it."
        case .unauthorized: return "The hub rejected the pair token."
        case .killSwitch: return "The hub's kill switch is on. Printers can be watched but not controlled."
        case .notFound: return "The hub does not know about that."
        case .unprocessable(let f): return "\(f.reason) \(f.fix)"
        case .server(_, let m): return m.isEmpty ? Self.serverTroubleWords : m
        case .cameraUnavailable(let r, let f): return f.isEmpty ? r : "\(r) \(f)"
        case .transport(let m): return "Can't reach the hub. \(m)"
        case .decoding(let m): return Self.plainDecoding(m)
        case .needsDirectConnection(let m): return m
        case .cancelled: return "That was interrupted before it finished. Try again."
        }
    }
}


// MARK: - Print on a different printer

/// `GET /v1/print-elsewhere`. Read-only: it says where a finished print's MODEL could be prepared again, printer by printer, and starts
/// nothing. Rows arrive sorted (free now, then busy and will queue, then cannot); the printer it was printed on is never in the list. Keys
/// are snake_case on the wire.
struct PrintElsewhere: Codable, Hashable {
    struct Named: Codable, Hashable { var id: String; var name: String }
    struct Model: Codable, Hashable { var path: String; var name: String }
    struct Colour: Codable, Hashable {
        var tool: Int?
        var hex: String?
        var name: String?
        var material: String?
    }
    struct Row: Codable, Hashable, Identifiable {
        var id: String
        var name: String
        var state: String?
        var online: Bool?
        /// Whether "Optimise for this printer" is offered. false: `why` says why.
        var can: Bool
        /// "now" (free), "queue" (busy, waits in its queue), or nil (cannot).
        var when: String?
        var why: String?
        var note: String?
        var colours: [Colour] = []
        var coloursText: String = ""

        init(id: String, name: String, state: String? = nil, online: Bool? = nil, can: Bool, when: String? = nil,
             why: String? = nil, note: String? = nil, colours: [Colour] = [], coloursText: String = "") {
            self.id = id; self.name = name; self.state = state; self.online = online; self.can = can; self.when = when
            self.why = why; self.note = note; self.colours = colours; self.coloursText = coloursText
        }

        enum CodingKeys: String, CodingKey { case id, name, state, online, can, when, why, note, colours, coloursText }

        // Forgiving: one row of an unexpected shape costs that row its extras, never the whole list.
        init(from d: Decoder) throws {
            let c = try d.container(keyedBy: CodingKeys.self)
            id = try c.decode(String.self, forKey: .id)
            name = try c.decode(String.self, forKey: .name)
            state = try? c.decodeIfPresent(String.self, forKey: .state)
            online = try? c.decodeIfPresent(Bool.self, forKey: .online)
            can = (try? c.decodeIfPresent(Bool.self, forKey: .can)) ?? false
            when = try? c.decodeIfPresent(String.self, forKey: .when)
            why = try? c.decodeIfPresent(String.self, forKey: .why)
            note = try? c.decodeIfPresent(String.self, forKey: .note)
            colours = (try? c.decodeIfPresent([Colour].self, forKey: .colours)) ?? []
            coloursText = (try? c.decodeIfPresent(String.self, forKey: .coloursText)) ?? ""
        }
    }

    var printedOn: Named?
    /// The model this print was made from; nil when the hub could not find it (then `noModel` says why).
    var model: Model?
    var noModel: String?
    var coloursNeeded: Int?
    var any: Bool = false
    var printers: [Row] = []

    init(printedOn: Named? = nil, model: Model? = nil, noModel: String? = nil, coloursNeeded: Int? = nil, any: Bool = false, printers: [Row] = []) {
        self.printedOn = printedOn; self.model = model; self.noModel = noModel; self.coloursNeeded = coloursNeeded
        self.any = any; self.printers = printers
    }

    enum CodingKeys: String, CodingKey { case printedOn, model, noModel, coloursNeeded, any, printers }

    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        printedOn = try? c.decodeIfPresent(Named.self, forKey: .printedOn)
        model = try? c.decodeIfPresent(Model.self, forKey: .model)
        noModel = try? c.decodeIfPresent(String.self, forKey: .noModel)
        coloursNeeded = try? c.decodeIfPresent(Int.self, forKey: .coloursNeeded)
        any = (try? c.decodeIfPresent(Bool.self, forKey: .any)) ?? false
        printers = (try? c.decodeIfPresent([Row].self, forKey: .printers)) ?? []
    }
}

extension KeyedDecodingContainer {
    /// Picked by `Job`'s synthesized decoder for `job.skip` (a concrete overload beats the generic one): a present but
    /// malformed skip rule is nil, never a failed job and never `available == false`.
    func decodeIfPresent(_ type: Printer.SkipRule.Type, forKey key: Key) throws -> Printer.SkipRule? {
        (try? decode(Printer.SkipRule.self, forKey: key))
    }
}
