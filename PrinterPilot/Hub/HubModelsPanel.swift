import Foundation

// THE PRINTER PAGE'S EXTRA PANELS, as the hub sends them (docs/HUB-API-EXTENSIONS.md §7, hub `printer_panel.py`).
//
// On build 32: the printer page a card's "Printing >" opens is the controls screen, it needed a prominent way in, and "things like
// bed mesh and file viewers need to be in there too". These are the read-only answers behind the sections added for that: the
// printer's own console log, the commands it answers to (autocomplete and macro buttons), a short temperature history, its system
// panel (Mainsail's), saved bed meshes and an endstop reading. Every one is a GET; the only write in this feature is `delete_file`,
// which goes through the state-bound /commands route like every other command.
//
// `PrinterPilotTests/Fixtures/printer-panels.json` is the hub's own output for an SV08 Max and U1, so the decoders below
// are tested against what the hub really sends.

struct ConsoleLog: Codable, Hashable {
    struct Entry: Codable, Hashable, Identifiable {
        var time: Double
        var type: String
        var message: String
        var id: String { "\(time)|\(type)|\(message.prefix(40))" }
        var isCommand: Bool { type == "command" }
        var date: Date { Date(timeIntervalSince1970: time) }
    }
    var entries: [Entry]
}

struct CommandCatalog: Codable, Hashable {
    struct Command: Codable, Hashable, Identifiable {
        var name: String
        var help: String
        var macro: Bool
        var hidden: Bool
        var kind: String
        var asksFirst: Bool
        var id: String { name }
    }
    var commands: [Command]
    var zOffsetSave: String?
}

struct TempHistory: Codable, Hashable {
    struct Sensor: Codable, Hashable, Identifiable {
        var id: String
        var label: String
        var kind: String
        var temps: [Double?]
        var targets: [Double?]?
    }
    var seconds: Int
    var sensors: [Sensor]
}

struct PrinterSystem: Codable, Hashable {
    struct Klipper: Codable, Hashable { var state: String?; var message: String?; var version: String?; var hostname: String? }
    struct Host: Codable, Hashable {
        var cpuTempC: Double?
        var cpuUsagePct: Double?
        var memoryUsedPct: Double?
        var memoryTotalMb: Double?
        var uptimeS: Double?
        var cpus: Int?
        var os: String?
        var throttled: Bool?
    }
    struct Board: Codable, Hashable, Identifiable { var name: String; var version: String?; var loadPct: Double?; var id: String { name } }
    struct Totals: Codable, Hashable {
        var jobs: Int?
        var printTimeS: Double?
        var totalTimeS: Double?
        var filamentM: Double?
        var longestPrintS: Double?
    }
    struct Shaper: Codable, Hashable { var type: String?; var freqHz: Double; var damping: Double? }
    struct Shapers: Codable, Hashable { var x: Shaper?; var y: Shaper? }
    struct Update: Codable, Hashable, Identifiable {
        var name: String; var version: String?; var remoteVersion: String?; var updateAvailable: Bool
        var id: String { name }
    }
    struct Power: Codable, Hashable, Identifiable {
        var device: String; var status: String?; var lockedWhilePrinting: Bool
        var id: String { device }
    }
    var klipper: Klipper?
    var host: Host?
    var mcus: [Board]
    var totals: Totals?
    var inputShaper: Shapers?
    var updates: [Update]?
    var powerDevices: [Power]?
    /// Klipper is holding a change (a saved Z offset, a new mesh) until SAVE_CONFIG, which restarts it.
    var saveConfigPending: Bool?
    var spoolman: Bool?
}

struct MeshProfiles: Codable, Hashable {
    struct Profile: Codable, Hashable, Identifiable {
        var name: String
        var rangeMm: Double?
        var rows: Int
        var cols: Int
        var id: String { name }
    }
    var active: String?
    var profiles: [Profile]
}

struct EndstopReading: Codable, Hashable {
    var endstops: [String: String]
    var state: String?
}

/// "This hub has no such answer" for the panels, so a test double or an older stand-in that predates them still builds and
/// the page simply hides those sections. Both REAL transports (`HTTPHubClient`, `RelayHubClient`) implement every one, and
/// `MockHub` does too; a default here never answers for a real hub.
extension HubAPI {
    func consoleLog(printerId: String, count: Int) async throws -> ConsoleLog { throw HubError.notFound }
    func commandCatalog(printerId: String) async throws -> CommandCatalog { throw HubError.notFound }
    func tempHistory(printerId: String, seconds: Int) async throws -> TempHistory { throw HubError.notFound }
    func printerSystem(printerId: String) async throws -> PrinterSystem { throw HubError.notFound }
    func meshProfiles(printerId: String) async throws -> MeshProfiles { throw HubError.notFound }
    func endstops(printerId: String) async throws -> EndstopReading { throw HubError.notFound }
}
