import Foundation

// `GET /v1/overview` (docs/HUB-API-CONTRACT.md): THE HUB ANSWERS ONCE FOR BOTH APPS. The verdict line, each
// printer's group and freshness, and every open action card with its buttons. The app draws what this says and works out
// none of it itself, so the phone, the Mac and a notification cannot disagree. Every field is decoded leniently: a field
// this build does not know is ignored, and one card it cannot read costs that card, never the whole answer.

struct HubOverview: Codable, Hashable {
    /// When the hub built this answer, by the hub's clock. The app's clock and the Mac's can differ, so ages are counted
    /// against this (`Freshness`), never against the phone's clock alone.
    var at: Date
    var thresholds: Thresholds
    var verdict: Verdict
    var printers: [Row]
    /// Every card, worst first. A hub-wide card (the kill switch) has no printer.
    var cards: [OverviewCard]

    /// As the hub sends them. The app's own 20 s (`Freshness.limitS`) decides what is drawn, so an older hub's 10/30 are ignored.
    struct Thresholds: Codable, Hashable {
        var amberS: Double = 20
        var staleS: Double = 20
        var lostS: Double = 120
        init(amberS: Double = 20, staleS: Double = 20, lostS: Double = 120) {
            self.amberS = amberS; self.staleS = staleS; self.lostS = lostS
        }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            amberS = (try? c.decodeIfPresent(Double.self, forKey: .amberS)).flatMap { $0 } ?? 20
            staleS = (try? c.decodeIfPresent(Double.self, forKey: .staleS)).flatMap { $0 } ?? 20
            lostS = (try? c.decodeIfPresent(Double.self, forKey: .lostS)).flatMap { $0 } ?? 120
        }
    }

    struct Verdict: Codable, Hashable {
        /// fine | needs | unknown | empty.
        var tone: String
        var headline: String
        var detail: String?
        /// The printer the line jumps to when tapped (the first that needs you).
        var firstPrinter: String?
    }

    struct Row: Codable, Hashable, Identifiable {
        var id: String
        var name: String
        /// needs_you | check_needed | on_track | done | ready | off.
        var group: String
        var heardAt: Date?
        var stale: Bool
        var rank: Int
        var short: String
        var cards: [OverviewCard]

        init(id: String, name: String, group: String, heardAt: Date?, stale: Bool = false, rank: Int = 9, short: String = "",
             cards: [OverviewCard] = []) {
            self.id = id; self.name = name; self.group = group; self.heardAt = heardAt; self.stale = stale
            self.rank = rank; self.short = short; self.cards = cards
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = try c.decode(String.self, forKey: .id)
            name = (try? c.decodeIfPresent(String.self, forKey: .name)).flatMap { $0 } ?? id
            group = (try? c.decodeIfPresent(String.self, forKey: .group)).flatMap { $0 } ?? "ready"
            heardAt = (try? c.decodeIfPresent(Date.self, forKey: .heardAt)).flatMap { $0 }
            stale = (try? c.decodeIfPresent(Bool.self, forKey: .stale)).flatMap { $0 } ?? false
            rank = (try? c.decodeIfPresent(Int.self, forKey: .rank)).flatMap { $0 } ?? 9
            short = (try? c.decodeIfPresent(String.self, forKey: .short)).flatMap { $0 } ?? ""
            cards = OverviewCard.lenientList(c, .cards)
        }

        var needsYou: Bool { group == "needs_you" || group == "check_needed" }
        /// A print finished and the part is still on the plate: needs the user's hand, but is not an alarm.
        var isDone: Bool { group == "done" }
    }

    init(at: Date, thresholds: Thresholds = Thresholds(), verdict: Verdict, printers: [Row], cards: [OverviewCard]) {
        self.at = at; self.thresholds = thresholds; self.verdict = verdict; self.printers = printers; self.cards = cards
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        at = try c.decode(Date.self, forKey: .at)
        thresholds = (try? c.decodeIfPresent(Thresholds.self, forKey: .thresholds)).flatMap { $0 } ?? Thresholds()
        verdict = try c.decode(Verdict.self, forKey: .verdict)
        let rows: [Lenient<Row>] = (try? c.decodeIfPresent([Lenient<Row>].self, forKey: .printers)).flatMap { $0 } ?? []
        printers = rows.compactMap(\.value)
        cards = OverviewCard.lenientList(c, .cards)
    }

    func row(_ printerId: String) -> Row? { printers.first { $0.id == printerId } }
    func cards(for printerId: String) -> [OverviewCard] { row(printerId)?.cards ?? cards.filter { $0.printerId == printerId } }
}

/// One action card: what happened, what it means, and the buttons that deal with it. The SAME card is drawn on Printers, at
/// the top of the printer's page, in the bell and as a notification's buttons.
struct OverviewCard: Codable, Hashable, Identifiable {
    var id: String
    var printerId: String?
    var printerName: String?
    /// paused_runout, paused, plate_empty, printer_shutdown, auto_restarted, heater_fault, emergency_stop, needs_restart,
    /// error, lost_mid_print, alert, push_trouble, kill_switch. An unknown kind is still drawn: its words and buttons are
    /// the hub's.
    var kind: String
    /// fault | lost | paused | check | idle | info.
    var severity: String
    var title: String
    var body: String?
    var at: Date?
    var alertId: String?
    var short: String?
    /// The hub's words for the printer's status pill, when it has them ("Restarted for you · bed held at 65°C").
    var pill: String?
    /// replace | beside. "beside" while the printer prints or is paused: drawn as a strip UNDER the printing card. Nil from an old hub.
    var placement: String?
    /// True when no button can act on this printer: the body then says what to do on the printer or in Bambu Handy, and is drawn
    /// prominently. Nil/false from an older hub.
    var printerOnly: Bool?
    /// The picture frozen with the push this card came from (`/v1/notices/<id>/picture`): a camera frame of the plate, or the
    /// model. Drawn as a 56 pt thumbnail that opens full size, BESIDE the words; never in place of the printing card. Nil from
    /// an older hub, and for every card that has no picture.
    var pictureUrl: String?
    var buttons: [Button]

    struct Button: Codable, Hashable {
        var action: String
        var label: String
        /// primary | normal | danger.
        var style: String
        /// Ask this first, in these words, before acting.
        var confirm: String?
        var args: [String: String]?

        init(action: String, label: String, style: String = "normal", confirm: String? = nil, args: [String: String]? = nil) {
            self.action = action; self.label = label; self.style = style; self.confirm = confirm; self.args = args
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            action = try c.decode(String.self, forKey: .action)
            label = try c.decode(String.self, forKey: .label)
            style = (try? c.decodeIfPresent(String.self, forKey: .style)).flatMap { $0 } ?? "normal"
            confirm = (try? c.decodeIfPresent(String.self, forKey: .confirm)).flatMap { $0 }
            // Only string arguments are used (`alert_id`); anything else is dropped rather than failing the button.
            if let raw = try? c.decodeIfPresent([String: JSONValue].self, forKey: .args) {
                var out: [String: String] = [:]
                for (k, v) in raw { if case .string(let s) = v { out[k] = s } }
                args = out.isEmpty ? nil : out
            } else {
                args = nil
            }
        }
    }

    init(id: String, printerId: String?, printerName: String?, kind: String, severity: String, title: String,
         body: String? = nil, at: Date? = nil, alertId: String? = nil, short: String? = nil, pill: String? = nil,
         buttons: [Button] = []) {
        self.id = id; self.printerId = printerId; self.printerName = printerName; self.kind = kind; self.severity = severity
        self.title = title; self.body = body; self.at = at; self.alertId = alertId; self.short = short; self.pill = pill
        self.buttons = buttons
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        printerId = (try? c.decodeIfPresent(String.self, forKey: .printerId)).flatMap { $0 }
        printerName = (try? c.decodeIfPresent(String.self, forKey: .printerName)).flatMap { $0 }
        kind = (try? c.decodeIfPresent(String.self, forKey: .kind)).flatMap { $0 } ?? "alert"
        severity = (try? c.decodeIfPresent(String.self, forKey: .severity)).flatMap { $0 } ?? "info"
        title = try c.decode(String.self, forKey: .title)
        body = (try? c.decodeIfPresent(String.self, forKey: .body)).flatMap { $0 }
        at = (try? c.decodeIfPresent(Date.self, forKey: .at)).flatMap { $0 }
        alertId = (try? c.decodeIfPresent(String.self, forKey: .alertId)).flatMap { $0 }
        short = (try? c.decodeIfPresent(String.self, forKey: .short)).flatMap { $0 }
        pill = (try? c.decodeIfPresent(String.self, forKey: .pill)).flatMap { $0 }
        placement = (try? c.decodeIfPresent(String.self, forKey: .placement)).flatMap { $0 }
        printerOnly = (try? c.decodeIfPresent(Bool.self, forKey: .printerOnly)).flatMap { $0 }
        pictureUrl = (try? c.decodeIfPresent(String.self, forKey: .pictureUrl)).flatMap { $0 }.flatMap { $0.isEmpty ? nil : $0 }
        let rows: [Lenient<Button>] = (try? c.decodeIfPresent([Lenient<Button>].self, forKey: .buttons)).flatMap { $0 } ?? []
        buttons = rows.compactMap(\.value)
    }

    /// A fault (red edge) as opposed to everything else (amber edge).
    var isFault: Bool { severity == "fault" || severity == "lost" }

    /// The chip on the alert: the hub's pill words when it sent them (a printer it restarted for you reads "Restarted for
    /// you · bed held at 65°C"), else "Needs you" / "Check needed".
    var chipWords: String { pill.flatMap { $0.isEmpty ? nil : $0 } ?? (isFault ? "Needs you" : "Check needed") }

    static func lenientList<K: CodingKey>(_ c: KeyedDecodingContainer<K>, _ key: K) -> [OverviewCard] {
        let rows: [Lenient<OverviewCard>] = (try? c.decodeIfPresent([Lenient<OverviewCard>].self, forKey: key)).flatMap { $0 } ?? []
        return rows.compactMap(\.value)
    }
}

/// `POST .../alerts/{alert}/restore`'s answer.
struct RestoreAnswer: Codable { var restored: Bool }

/// `POST /v1/printers/{id}/controls/retry`'s answer: whether there was a learned refusal to forget, and the printer's
/// capabilities now.
struct ControlsRetryAnswer: Codable, Hashable {
    var forgotten: Bool
    var capabilities: [String]
}

/// Decodes one element, or nothing, so one unreadable element never fails the list it is in.
struct Lenient<T: Codable & Hashable>: Codable, Hashable {
    var value: T?
    init(from decoder: Decoder) throws { value = try? T(from: decoder) }
    func encode(to encoder: Encoder) throws { try value.encode(to: encoder) }
}

/// Why a printer is paused (`pause_reason` on the printer). Only `kind` is read by logic: a run-out unlocks
/// Load.
struct PauseReason: Codable, Hashable {
    var kind: String?
    var text: String?
    var at: Date?

    init(kind: String?, text: String? = nil, at: Date? = nil) { self.kind = kind; self.text = text; self.at = at }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        kind = (try? c.decodeIfPresent(String.self, forKey: .kind)).flatMap { $0 }
        text = (try? c.decodeIfPresent(String.self, forKey: .text)).flatMap { $0 }
        at = (try? c.decodeIfPresent(Date.self, forKey: .at)).flatMap { $0 }
    }

    /// The hub's run-out kinds (`overview._RUNOUT_KINDS`).
    static let runoutKinds: Set<String> = ["runout", "filament_change", "sensor"]
    var isRunout: Bool { kind.map { Self.runoutKinds.contains($0) } ?? false }
}
