import Foundation

/// The demo hub's answers for the printer page's panels. Shaped like the real hub's (`printer_panel.py`) for a Klipper
/// printer; a printer without the capability answers 404, as the real hub does, so the page hides that section.
extension MockHub {
    private func klipper(_ printerId: String) async throws -> Printer {
        let p = try await printer(id: printerId)
        guard p.can("gcode_console"), p.family != .bambu else { throw HubError.notFound }
        return p
    }

    func consoleLog(printerId: String, count: Int) async throws -> ConsoleLog {
        _ = try await klipper(printerId)
        let t = Date().timeIntervalSince1970
        let rows: [(String, String)] = [("command", "G28"), ("response", "// Homing complete"),
                                        ("command", "BED_MESH_PROFILE LOAD=default"), ("response", "// Loaded mesh: default"),
                                        ("response", "// Klipper state: Ready")]
        return ConsoleLog(entries: rows.enumerated().map { i, r in
            ConsoleLog.Entry(time: t - Double(rows.count - i) * 30, type: r.0, message: r.1) }.suffix(count))
    }

    func commandCatalog(printerId: String) async throws -> CommandCatalog {
        _ = try await klipper(printerId)
        func c(_ n: String, _ help: String = "", macro: Bool = true, kind: String, asks: Bool = true) -> CommandCatalog.Command {
            .init(name: n, help: help, macro: macro, hidden: n.hasPrefix("_"), kind: macro ? kind : "builtin", asksFirst: asks)
        }
        return CommandCatalog(commands: [
            c("BED_MESH_CALIBRATE", "Perform Mesh Bed Leveling", macro: false, kind: "builtin"),
            c("BED_MESH_PROFILE", "Bed Mesh Persistent Storage management", macro: false, kind: "builtin"),
            c("CLEAN_NOZZLE", kind: "nozzle"), c("G28", kind: "motion"),
            c("GET_POSITION", "Return information about the current location of the toolhead", macro: false, kind: "builtin", asks: false),
            c("LOAD_FILAMENT", kind: "filament"), c("M600", kind: "filament"), c("MAINLED_ON", kind: "light", asks: false),
            c("MAINLED_OFF", kind: "light", asks: false), c("PAUSE", "Pause the actual running print", kind: "print", asks: false),
            c("QUAD_GANTRY_LEVEL", kind: "calibration"), c("QUERY_ENDSTOPS", "Report on the status of each endstop", macro: false,
                                                           kind: "builtin", asks: false),
            c("SET_HEATER_TEMPERATURE", "Sets a heater temperature", macro: false, kind: "builtin"),
            c("STATUS", "Report the printer status", macro: false, kind: "builtin", asks: false),
            c("UNLOAD_FILAMENT", kind: "filament"), c("Z_OFFSET_APPLY_PROBE", "Adjust the probe's z_offset", macro: false, kind: "builtin"),
            c("_CLIENT_EXTRUDE", "Extrudes, if the extruder is hot enough", kind: "filament"),
        ], zOffsetSave: "Z_OFFSET_APPLY_PROBE")
    }

    func tempHistory(printerId: String, seconds: Int) async throws -> TempHistory {
        let p = try await klipper(printerId)
        let n = 60
        func wave(_ base: Double, _ amp: Double) -> [Double?] { (0..<n).map { base + amp * sin(Double($0) / 6) } }
        var sensors: [TempHistory.Sensor] = (p.temps?.nozzles ?? []).enumerated().map { i, z in
            .init(id: z.id.value, label: (p.temps?.nozzles.count ?? 1) > 1 ? "Head \(i + 1)" : "Nozzle", kind: "nozzle",
                  temps: wave(max(z.current, 25), 0.8), targets: Array(repeating: z.target, count: n))
        }
        if let b = p.temps?.bed {
            sensors.append(.init(id: "heater_bed", label: "Bed", kind: "bed", temps: wave(max(b.current, 25), 0.3),
                                 targets: Array(repeating: b.target, count: n)))
        }
        return TempHistory(seconds: min(seconds, 600), sensors: sensors)
    }

    func printerSystem(printerId: String) async throws -> PrinterSystem {
        _ = try await klipper(printerId)
        return PrinterSystem(
            klipper: .init(state: "ready", message: "Printer is ready", version: "v0.12.0-demo", hostname: "demo"),
            host: .init(cpuTempC: 47, cpuUsagePct: 6.2, memoryUsedPct: 29.4, memoryTotalMb: 987, uptimeS: 884_182, cpus: 4,
                        os: "Debian 11", throttled: false),
            mcus: [.init(name: "Main board", version: "v0.12.0", loadPct: 0.4), .init(name: "toolhead", version: "v0.12.0", loadPct: 1.1)],
            totals: .init(jobs: 137, printTimeS: 8_017_321, totalTimeS: 8_412_838, filamentM: 18_467.2, longestPrintS: 317_988),
            inputShaper: .init(x: .init(type: "mzv", freqHz: 54, damping: 0.1), y: .init(type: "mzv", freqHz: 47.5, damping: 0.1)),
            updates: nil, powerDevices: nil, saveConfigPending: false, spoolman: false)
    }

    func meshProfiles(printerId: String) async throws -> MeshProfiles {
        let p = try await printer(id: printerId)
        guard p.can("bed_mesh") else { throw HubError.notFound }
        return MeshProfiles(active: "default", profiles: [.init(name: "default", rangeMm: 0.212, rows: 6, cols: 6)])
    }

    func endstops(printerId: String) async throws -> EndstopReading {
        let p = try await klipper(printerId)
        if p.state.isActiveJob { throw HubError.server(status: 409, message: "The printer is \(p.state.rawValue), so the endstops are not checked now.") }
        return EndstopReading(endstops: ["x": "open", "y": "open", "z": "TRIGGERED"], state: p.state.rawValue)
    }
}
