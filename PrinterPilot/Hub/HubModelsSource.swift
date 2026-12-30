import Foundation

// A PRINTER'S OWN CONFIGURATION AND MACROS, READ-ONLY. a recovery print homed Z in the middle of the print, and explaining why meant
// reading the macros. These are the shapes the hub answers with for `/v1/printers/{id}/config*` and `/v1/printers/{id}/source*`. Nothing
// here can change a printer: there is no write on any of these routes.
//
// A value is hidden ONLY when its option is named like a credential (password, api_key, token...) and carries a value. The hub
// reports which, by option name, in `hidden` and `note`; the app shows that sentence and never hides it.

/// An option the hub hid, named and never valued. `place` is the section or macro it was in.
struct HiddenValue: Decodable, Hashable {
    var option: String
    var place: String?
    enum CodingKeys: String, CodingKey { case option, place = "where" }
}

struct PrinterMacro: Decodable, Hashable, Identifiable {
    var name: String
    var description: String?
    var gcode: String
    var variables: [String: String]
    /// The Klipper built-in this macro replaces (`resume` replaces RESUME_BASE). The macro runs instead of it.
    var renamedFrom: String?
    var id: String { name }
}

struct PrinterMacros: Decodable, Hashable {
    var macros: [PrinterMacro]
    var count: Int
    var hidden: [HiddenValue]
    var note: String?
}

struct PrinterConfigFileInfo: Decodable, Hashable, Identifiable {
    var path: String
    var size: Int
    var readable: Bool
    var whyNot: String?
    var id: String { path }
}

struct PrinterConfigFiles: Decodable, Hashable {
    var files: [PrinterConfigFileInfo]
    var count: Int
}

struct PrinterConfigText: Decodable, Hashable {
    var path: String
    var text: String
    var hidden: [HiddenValue]
    var note: String?
}

/// A maker's open-source firmware repository that bears on this printer. NOTHING is downloaded until the customer asks.
struct VendorRepo: Decodable, Hashable, Identifiable {
    var id: String
    var name: String
    var url: String
    var license: String
    var what: String
}

struct VendorDownloaded: Decodable, Hashable, Identifiable {
    var repo: String
    var revision: String
    var path: String
    var id: String { "\(repo)@\(revision):\(path)" }
}

struct VendorSourceList: Decodable, Hashable {
    var repos: [VendorRepo]
    var downloaded: [VendorDownloaded]
    var note: String?
}

/// A downloaded file, with the exact repository, path and revision it came from, so an answer can cite it.
struct VendorSourceFile: Decodable, Hashable {
    var repo: String
    var repository: String
    var revision: String
    var path: String
    var text: String
    var license: String
    var url: String
    var downloadedNow: Bool
}

/// A downloaded vendor file the customer wants the assistant to read. Only already-downloaded files can be named.
struct VendorSourceRef: Hashable {
    var repo: String
    var path: String
}
