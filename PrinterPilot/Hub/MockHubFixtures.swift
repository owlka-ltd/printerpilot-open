import Foundation
import UIKit

extension MockHub {
    // MARK: Jobs table (drives recordings, index entries and rendered frames)

    struct JobSpec {
        var printerId: String
        var file: String
        var startedAgo: TimeInterval
        var span: TimeInterval          // seconds of recorded footage
        var fraction: Double            // how much of the print was recorded
        var totalLayers: Int
        var outcome: String
        var failureProgress: Double?
        var tint: String
        var inProgress: Bool
    }

    static let jobs: [String: JobSpec] = [
        "sv08-0932": JobSpec(printerId: "sv08-max", file: "owl_nightlight_arms_v3.gcode", startedAgo: 20_160, span: 20_160,
                             fraction: 0.63, totalLayers: 655, outcome: "", failureProgress: nil,
                             tint: "#4FD8E2", inProgress: true),
        "sv08-0931": JobSpec(printerId: "sv08-max", file: "benchy_petg.gcode", startedAgo: 108_000, span: 5_400,
                             fraction: 1.0, totalLayers: 410, outcome: "complete", failureProgress: nil,
                             tint: "#E8E8EC", inProgress: false),
        "u1-0417": JobSpec(printerId: "u1", file: "wing_mount_4colour.gcode", startedAgo: 11_160, span: 11_160,
                           fraction: 0.47, totalLayers: 402, outcome: "", failureProgress: nil,
                           tint: "#FF7FB0", inProgress: true),
        "u1-0416": JobSpec(printerId: "u1", file: "phone_stand.gcode", startedAgo: 97_200, span: 7_800,
                           fraction: 0.58, totalLayers: 300, outcome: "error", failureProgress: 0.52,
                           tint: "#F2CF52", inProgress: false),
        "a1-0210": JobSpec(printerId: "a1", file: "gridfinity_bin.3mf", startedAgo: 180_000, span: 3_600,
                           fraction: 1.0, totalLayers: 220, outcome: "complete", failureProgress: nil,
                           tint: "#4FD17E", inProgress: false),
    ]

    static let frameCount = 180

    static func entryCount(forJob id: String) -> Int {
        max(2, Int(Double(frameCount) * (jobs[id]?.fraction ?? 1)))
    }
    static func jobProgress(_ id: String, index: Int) -> Double {
        guard let j = jobs[id] else { return 0.5 }
        let n = entryCount(forJob: id)
        return j.fraction * Double(min(max(index, 0), n - 1)) / Double(n - 1)
    }
    static func totalLayers(forJob id: String) -> Int { jobs[id]?.totalLayers ?? 400 }
    static func failureProgress(forJob id: String) -> Double? { jobs[id]?.failureProgress }
    static func tint(forJob id: String) -> UIColor {
        if let j = jobs[id] { return UIColor(hex: j.tint) }
        switch id {
        case "sv08-max": return UIColor(hex: "#4FD8E2")
        case "u1": return UIColor(hex: "#FF7FB0")
        default: return UIColor(hex: "#8A8A93")
        }
    }
    static func progress(forPrinter id: String) -> Double {
        switch id {
        case "sv08-max": return 0.63
        case "u1": return 0.47
        case "k1-max": return 0.34
        default: return 0.3
        }
    }

    static func slug(_ s: String) -> String {
        let lower = s.lowercased().map { $0.isLetter || $0.isNumber ? $0 : "-" }
        let joined = String(lower).split(separator: "-").joined(separator: "-")
        return joined.isEmpty ? "printer" : joined
    }

    // MARK: Printers

    static func fixturePrinters(now: Date) -> [Printer] {
        // `bed_mesh`, `macros` and `skip_objects` are here because the REAL Klipper machines serve all three
        // -- checked live against an SV08 Max and U1, both answering 200 on /bed-mesh, /config/macros
        // and /objects. A demo printer that offered fewer rows than the real one would hide the fault this
        // fixture is meant to exercise.
        let allCaps = ["status", "camera", "files", "pause", "resume", "stop", "speed", "fans", "temps",
                       "light", "start", "calibrate", "gcode_console", "jog", "extrude",
                       "bed_mesh", "macros", "skip_objects", "z_offset", "delete_files"]
        let controlCaps = ["status", "camera", "pause", "resume", "stop", "speed", "fans", "temps", "light"]

        let sv08 = Printer(
            id: "sv08-max", name: "SV08 Max", colour: "#3DC8D2", family: .moonraker, brand: "Sovol", model: "SV08 Max",
            shape: .corexy_enclosed, tier: .full, online: true, state: .printing,
            job: .init(file: "owl_nightlight_arms_v3.gcode", startedAt: now.addingTimeInterval(-20_160),
                       progress: 0.63, layer: 412, totalLayers: 655, etaAt: now.addingTimeInterval(8_040),
                       etaConfidence: FlexString("high"), thumbnailUrl: "mock://job/sv08-max", plasticG: 212, toolsUsed: [0],
                       elapsedS: 20_160, remainingS: 8_040, etaMethod: "daemon",
                       etaStr: Format.weekdayTime(now.addingTimeInterval(8_040))),
            temps: .init(nozzles: [.init(id: FlexString("0"), current: 249.6, target: 250)],
                         bed: .init(current: 99.8, target: 100), chamber: .init(current: 41, target: 0)),
            // No percentage: Moonraker reports none (see the U1 below). A real SV08 Max reports no slots at all,
            // which is why its reel is tracked from the hub's own records rather than from the printer.
            materials: [.init(slot: FlexString("0"), tool: 0, colourHex: "#E8E8EC", type: "PETG", name: "White PETG",
                              remainingPct: nil, active: true)],
            cameras: [.init(id: "sv08-cam", name: "SV08 Max", liveUrl: "mock://live/sv08-max", snapshotUrl: "mock://snapshot/sv08-max")],
            alerts: [], capabilities: allCaps, host: "192.0.2.108", connection: "hub",
            speedFactor: 1.0, liveVelocity: 148.2, mcuTemp: 41, hostTemp: 58, alpha: 0.214,
            fans: [
                .init(name: "front", label: "Front cooling", pct: 60, controllable: true),
                .init(name: "fan1", label: "Back", pct: 0, controllable: true),
                .init(name: "fan2", label: "Auxiliary", pct: 35, controllable: true),
                .init(name: "fan3", label: "Exhaust", pct: 0, controllable: true),
                .init(name: "hotend_fan", label: "Hotend", pct: 100, controllable: false),
                .init(name: "bed_fan", label: "Bed", pct: 40, controllable: false)],
            imageUrl: "mock://printer/sv08-max", flowFactor: 1.0, lightOn: true)

        let u1 = Printer(
            id: "u1", name: "Snapmaker U1", colour: "#FF6BA0", family: .moonraker, brand: "Snapmaker", model: "U1",
            shape: .toolchanger, tier: .control, online: true, state: .paused,
            job: .init(file: "wing_mount_4colour.gcode", startedAt: now.addingTimeInterval(-11_160),
                       progress: 0.47, layer: 188, totalLayers: 402, etaAt: now.addingTimeInterval(6_660),
                       etaConfidence: FlexString("0.5"), thumbnailUrl: "mock://job/u1", plasticG: 96, toolsUsed: [0, 1, 2, 3],
                       elapsedS: 11_160, remainingS: 6_660, etaMethod: "pace",
                       etaStr: Format.weekdayTime(now.addingTimeInterval(6_660))),
            temps: .init(nozzles: [
                .init(id: FlexString("0"), current: 150, target: 150),
                .init(id: FlexString("1"), current: 215, target: 215),
                .init(id: FlexString("2"), current: 150, target: 150),
                .init(id: FlexString("3"), current: 150, target: 150)],
                         bed: .init(current: 60, target: 60), chamber: .init(current: 58, target: 0)),
            // NO PER-SLOT PERCENTAGES. A real Snapmaker U1 reports its four slots through Moonraker's
            // `filament_detect` and `print_task_config`, and NEITHER carries a level: `moonraker.parse_status`
            // sets `remaining_pct` to None unconditionally. Only a Bambu AMS tray reports one (`tray.remain`),
            // so inventing 82/64/3/90 here was the demo claiming a capability the firmware does not have --
            // the same class of defect as a stub accepting a payload the real U1 refuses. How much is left on a
            // U1 reel comes from the hub's own reel records instead; see `MockHub.fixtureFilament`.
            materials: [
                .init(slot: FlexString("0"), tool: 0, colourHex: "#E04848", type: "PLA", name: "Red PLA", remainingPct: nil, active: false),
                .init(slot: FlexString("1"), tool: 1, colourHex: "#1A1A1F", type: "PLA", name: "Black PLA", remainingPct: nil, active: true),
                .init(slot: FlexString("2"), tool: 2, colourHex: "#F5F5F5", type: "PLA", name: "White PLA", remainingPct: nil, active: false),
                .init(slot: FlexString("3"), tool: 3, colourHex: "#4285F4", type: "PLA", name: "Blue PLA", remainingPct: nil, active: false)],
            cameras: [.init(id: "u1-cam", name: "Snapmaker U1", liveUrl: "mock://live/u1", snapshotUrl: "mock://snapshot/u1")],
            alerts: [.init(id: FlexString("a-1"), at: now.addingTimeInterval(-420), level: .warn,
                           text: "Paused on layer 188: the white spool on tool 2 is nearly empty.")],
            // The real U1 is Klipper and serves files, its bed mesh, its macros and exclude_object --
            // all four verified live. It earns Control rather than Full only because starting a job
            // goes through Snapmaker's own task setup, which is not the same thing as having no files.
            capabilities: controlCaps + ["files", "calibrate", "gcode_console", "jog", "extrude",
                                         "bed_mesh", "macros", "skip_objects", "z_offset", "delete_files"],
            host: "192.0.2.109", connection: "hub",
            speedFactor: 1.0, liveVelocity: 0, mcuTemp: 44, hostTemp: 52, alpha: 0.31,
            fans: [
                .init(name: "part", label: "Part cooling", pct: 40, controllable: true),
                .init(name: "aux", label: "Auxiliary", pct: 0, controllable: true)],
            imageUrl: "mock://printer/u1", flowFactor: 1.0, lightOn: false)

        // Error state, so "Needs you" is exercised: a runout stopped the print at 34 %.
        let k1 = Printer(
            id: "k1-max", name: "Creality K1 Max", colour: "#F28C2E", family: .creality, brand: "Creality", model: "K1 Max",
            shape: .corexy_enclosed, tier: .control, online: true, state: .error,
            job: .init(file: "cable_clip_x20.gcode", startedAt: now.addingTimeInterval(-4_200),
                       progress: 0.34, layer: 71, totalLayers: 210, etaAt: nil,
                       etaConfidence: FlexString("low"), thumbnailUrl: "mock://job/k1-max", plasticG: 44, toolsUsed: [0],
                       elapsedS: 4_200, remainingS: nil, etaMethod: "pace", etaStr: nil),
            temps: .init(nozzles: [.init(id: FlexString("0"), current: 205, target: 0)], bed: .init(current: 58, target: 0), chamber: nil),
            // No percentage: there is no Creality driver in the hub at all, so nothing could ever report one.
            // A 0 here also read as "empty", which is worse than silence -- it is a wrong figure, not a missing one.
            materials: [.init(slot: FlexString("0"), tool: 0, colourHex: "#F5F5F5", type: "PLA", name: "White PLA", remainingPct: nil, active: true)],
            cameras: [.init(id: "k1-cam", name: "Creality K1 Max", liveUrl: "mock://live/k1-max", snapshotUrl: "mock://snapshot/k1-max")],
            alerts: [.init(id: FlexString("a-2"), at: now.addingTimeInterval(-240), level: .error,
                           text: "Filament ran out, 34% in. The print stopped on layer 71.")],
            capabilities: controlCaps, host: "192.0.2.111", connection: "hub", speedFactor: 1.0)

        // Idle, so "Ready" has a one-line row. No photo from the hub: shows the line-art fallback.
        let core = Printer(
            id: "core-one", name: "Prusa Core One", colour: "#F28C2E", family: .prusalink, brand: "Prusa", model: "Core One",
            shape: .corexy_enclosed, tier: .full, online: true, state: .idle,
            job: nil, temps: .init(nozzles: [.init(id: FlexString("0"), current: 24, target: 0)], bed: .init(current: 23, target: 0), chamber: nil),
            materials: [], cameras: [], alerts: [], capabilities: allCaps, host: "192.0.2.112", connection: "hub", speedFactor: 1.0)

        let a1 = Printer(
            id: "a1", name: "Bambu A1", colour: "#4FD17E", family: .bambu, brand: "Bambu Lab", model: "A1",
            shape: .bedslinger, tier: .watch, online: false, state: .offline,
            job: nil, temps: nil, materials: [],
            cameras: [.init(id: "a1-cam", name: "Bambu A1", liveUrl: "mock://live/a1", snapshotUrl: "mock://snapshot/a1")],
            alerts: [], capabilities: ["status", "camera"], host: "192.0.2.110", connection: "hub",
            speedLevel: "Standard",
            fans: [
                .init(name: "cooling", label: "Cooling", pct: 0, controllable: false),
                .init(name: "aux", label: "Auxiliary", pct: 0, controllable: false),
                .init(name: "chamber", label: "Chamber", pct: 0, controllable: false)])
        return [sv08, u1, k1, core, a1]
    }

    static func fixtureRecordings(now: Date) -> [String: [Recording]] {
        func rec(_ id: String) -> Recording {
            let j = jobs[id]!
            let start = now.addingTimeInterval(-j.startedAgo)
            let n = entryCount(forJob: id)
            func flagAt(_ progress: Double, layer: Int, kind: FlagKind, text: String) -> Recording.Flag {
                let f = j.fraction > 0 ? progress / j.fraction : 0
                return .init(at: start.addingTimeInterval(j.span * f), layer: layer, kind: kind, text: text)
            }
            var flags: [Recording.Flag] = []
            if id == "u1-0417" {
                flags = [
                    flagAt(0.40, layer: 161, kind: .ai, text: "Possible stringing near the left tower."),
                    flagAt(0.47, layer: 188, kind: .pause, text: "Paused: filament nearly out on tool 2."),
                ]
            } else if id == "u1-0416" {
                flags = [
                    flagAt(0.52, layer: 156, kind: .ai, text: "The part looks detached from the bed."),
                    flagAt(0.56, layer: 168, kind: .error, text: "Stopped: print failed."),
                ]
            }
            return Recording(jobId: id, file: j.file, startedAt: start,
                             endedAt: j.inProgress ? nil : start.addingTimeInterval(j.span),
                             outcome: j.outcome, frames: n * 14, hasVideo: !j.inProgress, flags: flags, printerId: j.printerId)
        }
        return [
            "sv08-max": [rec("sv08-0932"), rec("sv08-0931")],
            "u1": [rec("u1-0417"), rec("u1-0416")],
            "a1": [rec("a1-0210")],
        ]
    }

    // MARK: Library (Make tab)

    static func fixtureLibrary(now: Date) -> [LibraryItem] {
        [
            LibraryItem(id: "proj-owl", name: "Owl nightlight", kind: "project",
                        detail: "3 plates, 2 sliced", thumbnailUrl: "mock://job/sv08-max", updatedAt: now.addingTimeInterval(-3_600)),
            LibraryItem(id: "proj-pta", name: "PTA sale, 100 units", kind: "project",
                        detail: "Saturday deadline", thumbnailUrl: "mock://job/u1", updatedAt: now.addingTimeInterval(-86_400)),
            // WHERE EACH MODEL'S FILE LIVES, which decides whether the Make screen draws it at all. The folder
            // listing IS the list of models, so an entry whose `location` is "folder" is already a row up there
            // and must not be drawn twice; only what the folder cannot hold is listed below it. These fixtures
            // therefore cover all three real cases, because a demo hub where every model happened to be in one
            // state would make the screen look right for the wrong reason:
            //   * `in_place`  -- a file the customer chose to LEAVE on their Desktop. Not in the folder, so it
            //                    stays a Library row, and its path is deliberately outside the mock folder.
            //   * `folder`    -- in the PrinterPilot folder, with a real file in `fixtureFolderFiles` to match.
            //   * nil         -- an older hub that does not say. Listed below, which over-reports rather than
            //                    hides, and `gcode-owl-arms` / `gcode-phone-stand` keep that case covered.
            LibraryItem(id: "model-benchy", name: "3DBenchy", kind: "model",
                        detail: "STL, 11 MB. Left where it was, in Desktop; removing it here does not delete the file.",
                        thumbnailUrl: "mock://job/a1", updatedAt: now.addingTimeInterval(-6 * 86_400),
                        path: "/Users/alex/Desktop/3DBenchy.stl", location: "in_place"),
            LibraryItem(id: "model-gridfinity", name: "Gridfinity bin 4x2", kind: "model",
                        detail: "3MF, 2 MB. In your PrinterPilot folder; removing it here does not delete the file.",
                        thumbnailUrl: "mock://job/k1-max", updatedAt: now.addingTimeInterval(-9 * 86_400),
                        path: "\(MockHub.mockFolder)/Gridfinity bin 4x2.3mf", location: "folder"),
            LibraryItem(id: "model-lighthouse", name: "Tall lighthouse", kind: "model",
                        detail: "3MF, 6 MB", thumbnailUrl: "mock://job/u1", updatedAt: now.addingTimeInterval(-10 * 86_400),
                        path: "library/models/model-lighthouse/tall-lighthouse.3mf"),
            // Named like the benchy_petg.gcode in History, so that print's detail screen offers its model.
            LibraryItem(id: "model-benchy-petg", name: "Benchy PETG", kind: "model",
                        detail: "STL, 11 MB. In your PrinterPilot folder; removing it here does not delete the file.",
                        thumbnailUrl: "mock://job/sv08-max", updatedAt: now.addingTimeInterval(-7 * 86_400),
                        path: "\(MockHub.mockFolder)/Benchy PETG.stl", location: "folder"),
            // A G-code file the customer already has (a Mac-side slice they imported). Named like the failed print in
            // History, so that print's detail screen offers its layers as well as the Library row.
            // Re-sliced AFTER the SV08's running print began (it started about 5.6 hours ago), under the same name: that print's
            // detail screen must not offer these layers as its own.
            LibraryItem(id: "gcode-owl-arms", name: "owl_nightlight_arms_v3.gcode", kind: "model",
                        detail: "G-code file, 9 MB", thumbnailUrl: "mock://job/sv08-max", updatedAt: now.addingTimeInterval(-3_600),
                        path: "library/models/gcode-owl-arms/owl_nightlight_arms_v3.gcode"),
            LibraryItem(id: "gcode-phone-stand", name: "phone_stand.gcode", kind: "model",
                        detail: "G-code file, 4 MB", thumbnailUrl: "mock://job/u1", updatedAt: now.addingTimeInterval(-8 * 86_400),
                        path: "library/models/gcode-phone-stand/phone_stand.gcode"),
        ]
    }

    // MARK: Catalogue

    static let fixtureCatalogue: Catalogue = {
        typealias M = Catalogue.Model
        typealias S = Catalogue.Step
        let bambuSteps = [
            S(text: "On the printer, open Settings, then Network.", imageKey: "menu_network"),
            S(text: "Turn on LAN Only Mode and Developer Mode.", imageKey: "menu_toggle"),
            S(text: "Read the 8-character Access Code shown there and type it below.", imageKey: "code_field"),
        ]
        let moonrakerSteps = [
            S(text: "Make sure the printer is on and joined to your Wi-Fi.", imageKey: "wifi"),
            S(text: "Find its address on the screen under Settings, then Network.", imageKey: "menu_network"),
        ]
        let prusaSteps = [
            S(text: "On the printer open Settings, then Network, then PrusaLink.", imageKey: "menu_network"),
            S(text: "Copy the password shown and type it below.", imageKey: "code_field"),
        ]
        let genericSteps = [
            S(text: "Switch the printer on and connect it to your Wi-Fi.", imageKey: "wifi"),
            S(text: "Find its IP address on the screen, then type it below.", imageKey: "menu_network"),
        ]
        let octoSteps = [
            S(text: "Open OctoPrint in a browser, then Settings, then API.", imageKey: "menu_network"),
            S(text: "Copy the API key and type it below.", imageKey: "code_field"),
        ]
        func m(_ name: String, _ fam: PrinterFamily, _ shape: PrinterShape, _ fields: [String], _ steps: [S]) -> M {
            M(id: slug(name), name: name, family: fam, shape: shape, fields: fields, pairingSteps: steps)
        }
        let bambuF = ["access_code", "serial"]
        return Catalogue(brands: [
            .init(id: "bambu", name: "Bambu Lab", models: [
                m("A1", .bambu, .bedslinger, bambuF, bambuSteps), m("A1 mini", .bambu, .bedslinger, bambuF, bambuSteps),
                m("P1S", .bambu, .corexy_enclosed, bambuF, bambuSteps), m("X1 Carbon", .bambu, .corexy_enclosed, bambuF, bambuSteps),
                m("H2D", .bambu, .idex, bambuF, bambuSteps)]),
            .init(id: "sovol", name: "Sovol", models: [
                m("SV06", .moonraker, .bedslinger, ["host"], moonrakerSteps), m("SV07", .moonraker, .bedslinger, ["host"], moonrakerSteps),
                m("SV08", .moonraker, .corexy_open, ["host"], moonrakerSteps), m("SV08 Max", .moonraker, .corexy_enclosed, ["host"], moonrakerSteps)]),
            .init(id: "snapmaker", name: "Snapmaker", models: [
                m("U1", .moonraker, .toolchanger, ["host"], moonrakerSteps),
                m("J1", .snapmaker2, .idex, ["host"], genericSteps), m("Artisan", .snapmaker2, .corexy_enclosed, ["host"], genericSteps)]),
            .init(id: "prusa", name: "Prusa", models: [
                m("MK4S", .prusalink, .bedslinger, ["host", "api_key"], prusaSteps), m("Core One", .prusalink, .corexy_enclosed, ["host", "api_key"], prusaSteps),
                m("XL", .prusalink, .toolchanger, ["host", "api_key"], prusaSteps)]),
            .init(id: "creality", name: "Creality", models: [
                m("Ender-3 V3", .creality, .bedslinger, ["host"], genericSteps), m("K1 Max", .creality, .corexy_enclosed, ["host"], genericSteps),
                m("K2 Plus", .creality, .corexy_enclosed, ["host"], genericSteps)]),
            .init(id: "elegoo", name: "Elegoo", models: [
                m("Centauri Carbon", .elegoo, .corexy_enclosed, ["host"], genericSteps), m("Saturn 4 Ultra", .elegoo, .resin, ["host"], genericSteps)]),
            .init(id: "qidi", name: "Qidi", models: [
                m("Q2", .moonraker, .corexy_enclosed, ["host"], moonrakerSteps), m("X-Max 4", .moonraker, .corexy_enclosed, ["host"], moonrakerSteps)]),
            .init(id: "voron", name: "Voron", models: [
                m("Trident", .moonraker, .corexy_open, ["host"], moonrakerSteps), m("2.4", .moonraker, .corexy_enclosed, ["host"], moonrakerSteps)]),
            .init(id: "flashforge", name: "Flashforge", models: [
                m("Adventurer 5M", .flashforge, .corexy_enclosed, ["host"], genericSteps)]),
            .init(id: "anycubic", name: "Anycubic", models: [
                m("Kobra 3", .anycubic, .bedslinger, ["host"], genericSteps)]),
            .init(id: "octoprint", name: "OctoPrint", models: [
                m("Any printer running OctoPrint", .octoprint, .bedslinger, ["host", "api_key"], octoSteps)]),
            .init(id: "multihead", name: "Multi-head", models: [
                m("Co Print Quadro", .moonraker, .multihead, ["host"], moonrakerSteps),
                m("AtomForm Palette 300", .moonraker, .multihead, ["host"], moonrakerSteps)]),
        ])
    }()
}
