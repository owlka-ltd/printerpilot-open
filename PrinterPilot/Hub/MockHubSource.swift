import Foundation

// The demo Mac's stand-in for a printer's own macros, config and open-source firmware. It reads like the real thing (a
// `resume` that replaces Klipper's RESUME_BASE, one credential-named option hidden BY NAME) so the screen and its tests can
// be exercised offline. It sends nothing anywhere.
extension MockHub {
    func printerMacros(printerId: String, includeSecrets: Bool) async throws -> PrinterMacros {
        let hiddenOne = HiddenValue(option: "variable_api_key", place: "in macro notify")
        let notify = PrinterMacro(name: "notify", description: "Tell a phone the print finished",
                                  gcode: "  RUN_SHELL_COMMAND CMD=curl PARAMS=\"-H 'X-Api-Key: " + (includeSecrets ? "demo-key-123" : "[hidden]") + "' http://localhost/done\"",
                                  variables: ["api_key": includeSecrets ? "demo-key-123" : "[hidden]"], renamedFrom: nil)
        let macros = [
            PrinterMacro(name: "resume", description: "Resume the print", gcode: "  _TOOLHEAD_PARK_PAUSE_CANCEL\n  G28 Z\n  RESUME_BASE",
                         variables: ["state": "idle"], renamedFrom: "RESUME_BASE"),
            PrinterMacro(name: "pause", description: nil, gcode: "  PAUSE_BASE\n  _TOOLHEAD_PARK_PAUSE_CANCEL",
                         variables: [:], renamedFrom: "PAUSE_BASE"),
            PrinterMacro(name: "_toolhead_park_pause_cancel", description: nil, gcode: "  G91\n  G1 Z10\n  G90\n  G28 X Y",
                         variables: [:], renamedFrom: nil),
            notify,
        ]
        return PrinterMacros(macros: macros, count: macros.count, hidden: includeSecrets ? [] : [hiddenOne],
                             note: includeSecrets ? nil : "I hid the value of 1 setting that looks like a password or key: variable_api_key in macro notify. Everything else is shown as it is. Ask to include them if you want to see them.")
    }

    func printerConfigFiles(printerId: String) async throws -> PrinterConfigFiles {
        let files = [PrinterConfigFileInfo(path: "printer.cfg", size: 4200, readable: true, whyNot: nil),
                     PrinterConfigFileInfo(path: "Macro.cfg", size: 2100, readable: true, whyNot: nil),
                     PrinterConfigFileInfo(path: "gcode_profile.json", size: 190_000, readable: false,
                                           whyNot: "Only printer configuration files (.cfg, .conf) can be read here.")]
        return PrinterConfigFiles(files: files, count: files.count)
    }

    func printerConfigFile(printerId: String, path: String, includeSecrets: Bool) async throws -> PrinterConfigText {
        guard path == "printer.cfg" || path == "Macro.cfg" else { throw HubError.notFound }
        return PrinterConfigText(path: path, text: "[mcu]\nserial: /dev/serial/by-id/usb-demo\n\n[authorization]\ntrusted_clients:\n    192.168.50.0/16\n",
                                 hidden: [], note: nil)
    }

    func vendorSource(printerId: String) async throws -> VendorSourceList {
        VendorSourceList(repos: [VendorRepo(id: "sovol-klipper", name: "Sovol3d/klipper", url: "https://github.com/Sovol3d/klipper",
                                            license: "GPL-3.0", what: "Sovol's fork of Klipper.")],
                         downloaded: [], note: "Nothing is downloaded until you ask for a file.")
    }

    func fetchVendorSource(printerId: String, repo: String, path: String) async throws -> VendorSourceFile {
        guard repo == "sovol-klipper", !path.isEmpty else { throw HubError.server(status: 422, message: "That repository is not one of this printer's.") }
        let rev = String(repeating: "a", count: 40)
        return VendorSourceFile(repo: repo, repository: "Sovol3d/klipper", revision: rev, path: path, text: "# demo source\n",
                                license: "GPL-3.0", url: "https://github.com/Sovol3d/klipper/blob/\(rev)/\(path)", downloadedNow: true)
    }
}
