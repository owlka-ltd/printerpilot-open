import Foundation

// Browsing the Mac the hub runs on (docs/HUB-API-CONTRACT.md, "Files"). The hub decides what may be seen; the app
// only draws what it is told. Nothing here is a path the app made up: every `path` came from the hub.

/// A starting point: Desktop, Downloads, Documents, Home, or a cloud-sync folder the hub found on the Mac.
struct FilePlace: Codable, Hashable, Identifiable {
    var id: String
    var name: String
    /// "folder" or "cloud".
    var kind: String
    var path: String

    var isCloud: Bool { kind == "cloud" }
}

struct FilePlacesResponse: Codable { var places: [FilePlace] }

struct FileEntry: Codable, Hashable, Identifiable {
    var id: String { path }
    var name: String
    var path: String
    var isDir: Bool
    var size: Int?
    var modified: Date?
    /// True for a 3MF, STL or G-code file: something the hub can use.
    var isModel: Bool
    /// "3mf", "stl" or "gcode" for a model.
    var kind: String?

    var isGcode: Bool { kind == "gcode" }
}

struct FileListing: Codable, Hashable {
    var path: String
    var name: String
    /// nil at the top of a place: there is nowhere further up the customer may go.
    var parent: String?
    var entries: [FileEntry]
    /// The folder held more than the hub will list.
    var truncated: Bool
}

/// A refusal from the file routes, in the hub's own words (`reason` and `fix`). A 403 here means "that folder is not
/// shared", NOT "the pair token is bad", so these routes do not use `HubError.unauthorized` for it.
struct FilesFailure: Error, Equatable {
    var status: Int
    var reason: String
    var fix: String
    var message: String { [reason, fix].filter { !$0.isEmpty }.joined(separator: " ") }
}

enum FilesWire {
    /// 401 stays "not signed in". A 404 with no words is a hub that does not have these routes (older hub).
    /// Everything else carries the hub's reason and fix.
    static func result(status: Int, data: Data) throws -> Data {
        switch status {
        case 200..<300: return data
        case 401: throw HubError.unauthorized
        default:
            struct Words: Decodable { var reason: String?; var fix: String? }
            let w = try? HubCoding.makeDecoder().decode(Words.self, from: data)
            if status == 404, w?.reason == nil { throw HubError.notFound }
            throw FilesFailure(status: status,
                               reason: w?.reason ?? "The hub could not open that (error \(status)).",
                               fix: w?.fix ?? "")
        }
    }
}

enum FileSort: String, CaseIterable, Identifiable {
    case name, date
    var id: String { rawValue }
    var label: String { self == .name ? "Name" : "Date modified" }
}

/// The pure part of the browser: ordering, searching and the breadcrumb. Kept out of the view so it can be tested.
enum MacFileBrowserLogic {
    /// The id the hub gives the customer's PrinterPilot folder in the list of places.
    static let folderPlaceId = "printerpilot"

    /// Folders first, always, as Finder does; then by the chosen order. Date puts the newest first.
    static func arranged(_ entries: [FileEntry], sort: FileSort, query: String) -> [FileEntry] {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        let kept = q.isEmpty ? entries : entries.filter { $0.name.localizedCaseInsensitiveContains(q) }
        return kept.sorted { a, b in
            if a.isDir != b.isDir { return a.isDir }
            switch sort {
            case .name:
                return a.name.localizedStandardCompare(b.name) == .orderedAscending
            case .date:
                let (da, db) = (a.modified ?? .distantPast, b.modified ?? .distantPast)
                if da != db { return da > db }
                return a.name.localizedStandardCompare(b.name) == .orderedAscending
            }
        }
    }

    /// How one row of the browser is dressed, decided in one place so the rule can be tested.
    ///
    /// WHY THIS EXISTS (looking at his `_dragon` folder). Greyed out WAS the design cue, and it was true: the "Open a file"
    /// screen refused G-code (it used to accept only `isModel && !isGcode`; it now accepts any `isModel`, i.e. 3MF, STL or
    /// G-code, so that case is gone) and drew every refused row at 40% with `.disabled`. A row that can be opened must not
    /// look like one that cannot, and a row that cannot must still look like itself.
    struct Row: Equatable {
        /// Tapping does something. Drawn at full strength, with a chevron.
        var tappable: Bool
        /// Shown at reduced strength. Only ever a file the screen refuses, never one it accepts.
        var dimmed: Bool
        /// The row carries the model's own picture (or the hub's drawing of it) in place of a generic symbol.
        var wantsPicture: Bool
    }

    static func row(for e: FileEntry, accepts: (FileEntry) -> Bool) -> Row {
        let usable = e.isDir || accepts(e)
        return Row(tappable: usable, dimmed: !usable, wantsPicture: !e.isDir && e.isModel && e.kind != nil)
    }

    struct Crumb: Equatable, Identifiable {
        var name: String
        var path: String
        var id: String { path }
    }

    /// Place, then each folder down to `current`. Empty when `current` is not inside the place.
    static func breadcrumb(placeName: String, placePath: String, current: String) -> [Crumb] {
        let root = placePath.hasSuffix("/") && placePath.count > 1 ? String(placePath.dropLast()) : placePath
        guard current == root || current.hasPrefix(root + "/") else { return [] }
        var out = [Crumb(name: placeName, path: root)]
        var walked = root
        for part in current.dropFirst(root.count).split(separator: "/") {
            walked += "/" + part
            out.append(Crumb(name: String(part), path: walked))
        }
        return out
    }

    /// The place a folder belongs to: the most specific one that contains it.
    static func place(containing path: String, in places: [FilePlace]) -> FilePlace? {
        places.filter { path == $0.path || path.hasPrefix($0.path + "/") }.max { $0.path.count < $1.path.count }
    }

    /// The four cloud drives the hub looks for on the Mac, by the id prefix it gives each place.
    static let cloudServices: [(id: String, name: String)] = [
        ("gdrive", "Google Drive"), ("dropbox", "Dropbox"), ("onedrive", "OneDrive"), ("icloud", "iCloud Drive"),
    ]

    /// What the "Cloud drives on your Mac" section says about drives the hub did NOT find. A section that simply
    /// vanishes looks the same as a working but empty one, so absence is said in words. The wording tells him what
    /// to do and never promises what he will see, because whether the phone's picker lists Drive depends on the
    /// Drive app being installed and switched on, which this screen cannot check.
    /// `nil` only when every drive was found.
    static func missingCloudNote(places: [FilePlace]) -> String? {
        let present = Set(places.filter(\.isCloud).map { p in
            cloudServices.first { p.id == $0.id || p.id.hasPrefix($0.id + "-") }?.id ?? p.id
        })
        let missing = cloudServices.filter { !present.contains($0.id) }.map(\.name)
        if missing.isEmpty { return nil }
        let list = missing.count == cloudServices.count ? "No cloud drive folder" : "No folder for " + joined(missing)
        var note = "\(list) was found on your Mac. A drive shows up here only when its app is installed on the Mac and syncing."
        if missing.contains("Google Drive") {
            note += " " + googleDrivePhoneHint
        }
        return note
    }

    static let phonePickerTitle = "Files on this iPhone, iCloud Drive and Google Drive"

    /// Shown under the phone's file picker, and again in the empty state above. An instruction, not a promise.
    static let googleDrivePhoneHint = "For Google Drive, install the Drive app and switch it on in Files."

    private static func joined(_ names: [String]) -> String {
        switch names.count {
        case 0, 1: return names.first ?? ""
        case 2: return names[0] + " or " + names[1]
        default: return names.dropLast().joined(separator: ", ") + " or " + names[names.count - 1]
        }
    }

    static func sizeText(_ bytes: Int?) -> String? {
        guard let bytes else { return nil }
        let f = ByteCountFormatter()
        f.countStyle = .file
        return f.string(fromByteCount: Int64(bytes))
    }
}

// MARK: The PrinterPilot folder (docs/HUB-API-CONTRACT.md, "The PrinterPilot folder")
//
// A default PrinterPilot folder on the customer's computer where everything they open or build lives until they explicitly
// delete it. Opening a file from anywhere else asks: move it in, put a copy in, or leave it. The hub owns the filesystem
// and does the moving; the phone only asks and shows the answer.

/// What the customer can do with a file opened from outside the PrinterPilot folder.
enum FolderChoice: String, Codable, CaseIterable, Identifiable {
    case move, copy, leave
    var id: String { rawValue }
}

/// One of the three answers, with what it DOES written out by the hub, so the consequence is on screen before the
/// choice rather than discovered after it. `resultName` is the name the file will have afterwards (it differs from
/// the original when a same-named file is already in the folder).
struct FolderOption: Codable, Hashable, Identifiable {
    var choice: String
    var title: String
    var consequence: String
    var resultName: String?
    var id: String { choice }
}

/// The answer to "the customer is opening this file". `decision` is `ask`, `in_folder`, `in_library` or
/// `remembered`. For everything but `ask`, `path` is where to work on the file.
struct FolderOpenAnswer: Codable, Hashable {
    var decision: String
    var path: String
    var name: String
    var choice: String?
    var options: [FolderOption]?
    /// Why the customer is being asked again about a file they answered for before.
    var note: String?
    var notes: [String]?

    var needsAnswer: Bool { decision == "ask" }
}

/// The result of an answer. `path` is where the file is now, and where every future edit happens.
struct FolderChosen: Codable, Hashable {
    var decision: String
    var choice: String
    var path: String
    var name: String
    /// True when the file's own name was already taken in the folder and another was used. Nothing was replaced.
    var renamed: Bool
    var notes: [String]?
}

/// A file the customer worked on, from the hub's real record of opens and downloads (not the Library's dates).
struct RecentFile: Codable, Hashable, Identifiable {
    var path: String
    var name: String
    var openedAt: Date?
    var inFolder: Bool
    var detail: String
    var id: String { path }
}

struct RecentFilesResponse: Codable { var items: [RecentFile] }

// MARK: The PrinterPilot folder as a LIST OF THE FOLDER (docs/HUB-API-CONTRACT.md)
//
// `RecentFile` above answers a different question -- "what have you opened THROUGH PrinterPilot" -- and that
// record held exactly one entry while 24 of his models sat in the folder, because a file copied in with Finder was
// never "opened" and so was never recorded. `PilotFile` is a FILE IN THE FOLDER, so the list cannot under-report
// what the folder holds however it is sorted.

/// One file in the customer's PrinterPilot folder, with the dates they can sort by.
struct PilotFile: Codable, Hashable, Identifiable {
    var path: String
    var name: String
    /// "3mf", "stl" or "gcode".
    var kind: String?
    /// The hub's word for the kind ("3MF file"), used when there is no picture to show.
    var kindWord: String?
    var size: Int
    /// The hub's own wording for the size ("2.4 MB"), so the phone and the Mac never disagree about it.
    var sizeText: String
    /// When the file last CHANGED. Present for every file, which is what makes this list useful on day one.
    var modified: Date?
    /// When the hub last OPENED this file. `nil` for a file it has never opened -- which is most of them at
    /// first. NOT the filesystem's access time: that is rewritten by anything which reads a file, this hub
    /// included, so it measures our activity and not the customer's (folder.py says this at length).
    var lastOpened: Date?
    /// When this file was last printed, from the print ledger. `nil` when no print can honestly be attributed to
    /// it -- the hub never guesses (hub/printerpilot_hub/last_printed.py).
    var lastPrinted: Date?
    /// Whether this file's FORMAT can carry a slicer's render, so a row only asks for a picture that might exist.
    /// An unsliced 3MF still says true and its one request 404s; the row then draws its kind icon.
    var hasThumbnail: Bool
    /// The hub's plain-English note on whether this is the good file (hub/printerpilot_hub/file_verdict.py). `nil`
    /// means NOTHING is known that is worth saying, and the row then says nothing: the hub never fills the gap with
    /// a guess, so neither does this.
    var verdict: FileVerdict? = nil

    var id: String { path }
}

/// One thing the hub knows about a file, already in words. `tone` is `good`, `warn`, `bad` or `info`. `fix` is
/// present on anything that is a problem: a note that states a problem and offers nowhere to go is the dead end
/// the app is built to avoid.
struct FileFact: Codable, Hashable {
    var kind: String
    var text: String
    var tone: String
    var fix: String?
}

/// Which file is the good one. `headline` is the single most important fact, `best` is true for exactly the file
/// that is obviously right (newest of its versions, with nothing against it), and `facts` is everything, most
/// important first.
struct FileVerdict: Codable, Hashable {
    var headline: String
    var tone: String
    var best: Bool
    var facts: [FileFact]
}

/// The answer to `GET /v1/folder/files`.
struct PilotFolder: Codable, Hashable {
    var path: String
    var name: String
    var items: [PilotFile]
    /// Sub-folders inside, which are NOT listed. Counted so a customer who put models one level down is told
    /// they are there rather than being shown fewer files than they have.
    var folders: Int
    var truncated: Bool

    static let empty = PilotFolder(path: "", name: "PrinterPilot", items: [], folders: 0, truncated: false)
}

/// The result of `POST /v1/folder/save` and `/v1/folder/save-as`.
struct FileSaved: Codable, Hashable {
    var saved: Bool
    var path: String
    var name: String
    /// True when Save As found the name taken and used the next free one. NOTHING was replaced.
    var renamed: Bool
    var notes: [String]?
}

/// The body of a save. `target` for Save (the file being replaced), `name` for Save As (the new file's name).
struct FileSaveRequest: Encodable {
    var source: String
    var target: String?
    var name: String?
}

// MARK: Renaming and deleting a file in the folder
//
// Swipe-to-delete and long-press rename were features of the Library listing and of nothing else, so the folder carries
// them now.
//
// NOT the Library's own two routes, and the difference is the file:
//   * `PATCH /v1/library/models/{id}` changes a DISPLAY name and deliberately leaves the file alone, because the
//     file's name is part of the `path` an adapt flow was already handed. A file in a folder has no separate
//     display name, so `POST /v1/folder/rename` renames it on disk.
//   * `DELETE /v1/library/models/{id}` never deletes a file in this folder. A swipe on a folder row has to
//     actually remove the file or the gesture is a lie -- so `POST /v1/folder/delete` MOVES IT TO THE TRASH.
//     Never an unlink: a mis-swipe is the ordinary accident and the Trash is the undo every Mac customer has.

/// The result of `POST /v1/folder/rename`. `renamed` is false when the name asked for was the one it already had.
struct FileRenamed: Codable, Hashable {
    var path: String
    var name: String
    var renamed: Bool
    var notes: [String]?
}

/// The result of `POST /v1/folder/delete`.
struct FileTrashed: Codable, Hashable {
    var deleted: Bool
    var name: String
    /// Where the file WAS. The screen takes this row off the list.
    var path: String
    /// True when it went to the Mac's own Trash. False when the hub could not use the Trash and moved it to its
    /// own holding directory instead -- still a move and still not a delete, and `note` says where it is.
    var trashed: Bool
    /// What happened, in the hub's words, for the customer to read. Always says where the file is now.
    var note: String?
    var notes: [String]?
}

/// The body of a rename. `name` may be typed without the file's ending; the hub keeps the ending either way.
struct FileRenameRequest: Encodable {
    var path: String
    var name: String
}

/// The address of the picture inside a model file (`GET /v1/files/thumbnail`).
///
/// A relative address, so `HubImage` resolves and caches it like every other hub picture and it works over the relay
/// unchanged.
enum ModelThumbnailURL {
    /// `nil` when there is no path to ask about. `small` is for a list row; a detail screen passes `small: false`.
    ///
    /// The path is percent-encoded with a character set that encodes `/`, `+`, `&`, `=` and `?`. The user really has a file
    /// called `Robin+Coloured+17cm.3mf`, and a `+` left raw in a query is read as a SPACE by many servers, so that one file
    /// would ask for a path that does not exist and show no icon.
    static func make(path: String?, small: Bool = true) -> String? {
        guard let path, !path.isEmpty,
              let encoded = path.addingPercentEncoding(withAllowedCharacters: .pilotQueryValue) else { return nil }
        return "/v1/files/thumbnail?path=\(encoded)&size=\(small ? "small" : "large")"
    }
}

extension CharacterSet {
    /// Safe inside a query VALUE: alphanumerics plus the handful of marks RFC 3986 calls unreserved. Everything
    /// else, `/` and `+` included, is encoded.
    static let pilotQueryValue = CharacterSet(charactersIn:
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
}

/// How the folder is ordered. The user asked for last printed and last accessed; `modified` is here because it is the only
/// one of the three that is true for EVERY file, so it is the default -- a list whose default sort is a column that is
/// empty for 23 of 24 files is the bug this screen was built to fix, wearing a different hat.
enum PilotFileSort: String, CaseIterable, Identifiable {
    case lastPrinted, lastOpened, modified, name, largest

    var id: String { rawValue }

    var label: String {
        switch self {
        case .lastPrinted: return "Last printed"
        case .lastOpened: return "Last opened"
        case .modified: return "Last changed"
        case .name: return "Name"
        case .largest: return "Largest first"
        }
    }
}

/// Ordering and searching the folder. Pure, so it is tested without a hub or a view.
enum PilotFolderLogic {
    /// What the file sheet's "how many fit" answer is kept under besides the path: the file's modified time, so an edited file is
    /// counted afresh instead of being described by an old answer (`FitsSummaryView.version`). Nil when the hub gave no date.
    static func fitsVersion(_ file: PilotFile) -> String? {
        file.modified.map { String(Int($0.timeIntervalSince1970)) }
    }

    /// The files to show, searched then ordered.
    ///
    /// A file with NO date for the chosen column sorts to the BOTTOM rather than being hidden or being treated as
    /// 1970: sorting by "last printed" must not make the 23 files he has not printed disappear, because
    /// disappearing files is the whole complaint. Ties, and everything undated, fall back to the name so the
    /// order is stable and never reshuffles between two identical loads.
    static func arranged(_ items: [PilotFile], sort: PilotFileSort, query: String) -> [PilotFile] {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        let kept = q.isEmpty ? items : items.filter { $0.name.localizedCaseInsensitiveContains(q) }

        func byName(_ a: PilotFile, _ b: PilotFile) -> Bool {
            a.name.localizedStandardCompare(b.name) == .orderedAscending
        }
        func newestFirst(_ a: PilotFile, _ b: PilotFile, _ date: (PilotFile) -> Date?) -> Bool {
            switch (date(a), date(b)) {
            case let (x?, y?): return x == y ? byName(a, b) : x > y
            case (nil, _?): return false            // undated sinks, never vanishes
            case (_?, nil): return true
            case (nil, nil): return byName(a, b)
            }
        }

        switch sort {
        case .lastPrinted: return kept.sorted { newestFirst($0, $1, \.lastPrinted) }
        case .lastOpened: return kept.sorted { newestFirst($0, $1, \.lastOpened) }
        case .modified: return kept.sorted { newestFirst($0, $1, \.modified) }
        case .name: return kept.sorted(by: byName)
        case .largest: return kept.sorted { $0.size == $1.size ? byName($0, $1) : $0.size > $1.size }
        }
    }

    /// What a row says about a print. NEVER a dash: the user reads this on a phone and "—" tells him nothing about
    /// whether the app forgot or he never printed it. The words say which.
    static func printedText(_ f: PilotFile) -> String {
        guard let at = f.lastPrinted else { return "Not printed yet" }
        return "Printed \(Format.relative(at))"
    }

    /// What a row says about opening. Same rule: words, not a dash.
    static func openedText(_ f: PilotFile) -> String {
        guard let at = f.lastOpened else { return "Not opened here yet" }
        return "Opened \(Format.relative(at))"
    }

    /// The line under the name: size, then the date for the column being sorted by, so the thing he ordered the
    /// list by is the thing he can read on every row.
    static func detail(_ f: PilotFile, sort: PilotFileSort) -> String {
        var parts = [f.sizeText]
        switch sort {
        case .lastPrinted: parts.append(printedText(f))
        case .lastOpened: parts.append(openedText(f))
        case .modified, .name, .largest:
            if let m = f.modified { parts.append("Changed \(Format.relative(m))") }
        }
        return parts.joined(separator: " · ")
    }

    /// How serious the hub's note about a file is, as a word the view can colour. An unknown tone reads as `info`,
    /// the quietest, so a hub newer than this app can never make a row alarming by accident.
    enum VerdictTone: Equatable { case good, warn, bad, info }

    static func tone(_ raw: String) -> VerdictTone {
        switch raw {
        case "good": return .good
        case "warn": return .warn
        case "bad": return .bad
        default: return .info
        }
    }

    /// The note under a row, or `nil` when the hub had nothing to say. NEVER invented here: no verdict, no line.
    static func verdictLine(_ f: PilotFile) -> (text: String, tone: VerdictTone)? { line(f.verdict) }

    /// Same rule for any list that carries a verdict (the folder, and the files stored on a printer).
    static func line(_ verdict: FileVerdict?) -> (text: String, tone: VerdictTone)? {
        guard let v = verdict else { return nil }
        let text = v.headline.trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? nil : (text, tone(v.tone))
    }

    /// True only for the file the hub marked as the obviously right one.
    static func isBestPick(_ f: PilotFile) -> Bool { f.verdict?.best == true }

    /// The words on the pill beside the best file.
    static let bestPickText = "Best pick"

    /// Above this many files, the list offers a search box. Below it, finding one by eye is quicker than typing,
    /// and a search box on a folder of three is clutter.
    static let searchWorthwhileAbove = 8

    /// "24 files in your PrinterPilot folder". The COUNT is the headline, because the count is what was wrong:
    /// he was shown 1 of 24. Reading the real number back to him is how he can see at a glance that nothing has
    /// gone missing.
    static func countText(_ listing: PilotFolder) -> String {
        listing.items.count == 1 ? "1 file in your PrinterPilot folder"
                                 : "\(listing.items.count) files in your PrinterPilot folder"
    }

    /// What the rename sheet starts with: the name WITHOUT its ending. The ending says what kind of file it is
    /// and the hub keeps it whatever is typed, so putting ".3mf" in the field invites the customer to edit the
    /// one part of the name that is not theirs to change — and then refuses them for doing it.
    static func renameStart(_ name: String) -> String {
        let stem = (name as NSString).deletingPathExtension
        return stem.isEmpty ? name : stem
    }

    /// WHAT RENAMING ACTUALLY DOES to a file in the folder, for the sheet to say before it happens.
    ///
    /// The sheet's own default sentence is the Library's -- "the file on your Mac is left exactly as it is" --
    /// which is TRUE of a Library display name and FALSE here: the name of a file in a folder is the file's
    /// name, so this really renames it on disk. A reassurance that is a lie is worse than no reassurance, so the
    /// caller supplies the true one. It also names the ending, which is the part the hub keeps.
    static func renameNote(_ name: String) -> String {
        let ext = (name as NSString).pathExtension
        let keeps = ext.isEmpty ? "" : " The .\(ext) ending is kept for you."
        return "This renames the file in your PrinterPilot folder.\(keeps)"
    }

    /// Whether the rename sheet's Save is worth offering. Same rule the Library's sheet used: not blank, not the
    /// name it already has, not longer than the hub will take.
    static func canRename(typed: String, current: String) -> Bool {
        let t = typed.trimmingCharacters(in: .whitespacesAndNewlines)
        return !t.isEmpty && t != renameStart(current) && t.count <= RenameModelSheet.maxLength
    }

    /// WHAT WENT WRONG, in a sentence that says what did NOT happen. "Deleted" and "we could not reach your Mac"
    /// must never read the same, because one of them means the file is still there.
    ///
    /// Moved here from `MakeView` with the listing it belonged to, and widened from models to FILES: the hub's
    /// own words win where it gave any, and the fallback names the file and the verb.
    static func editProblem(_ error: Error, verb: String, name: String) -> String {
        let didnt = verb == "delete" ? "not deleted" : "not renamed"
        if let f = error as? FilesFailure { return f.message }
        switch error as? HubError {
        case .notFound:
            return "Your hub can't \(verb) files yet. Update the PrinterPilot hub on your Mac."
        case .transport:
            return "Couldn't reach your hub, so \(name) was \(didnt)."
        case .unprocessable(let f):
            return "\(f.reason) \(f.fix)".trimmingCharacters(in: .whitespaces)
        default:
            return "Your hub didn't \(verb) \(name). Try it again."
        }
    }

    /// Said out loud when this flat list is not everything: sub-folders it does not show, and a folder so large
    /// the hub stopped listing it.
    ///
    /// Both are the same rule as the bug this screen fixes: showing a customer fewer files than they have is only
    /// acceptable if the screen SAYS it is doing it. A silent cap reads exactly like lost work.
    static func folderNote(_ listing: PilotFolder) -> String? {
        var parts: [String] = []
        switch listing.folders {
        case 0: break
        case 1: parts.append("There is also 1 folder inside, which isn't listed here.")
        default: parts.append("There are also \(listing.folders) folders inside, which aren't listed here.")
        }
        if listing.truncated {
            parts.append("This folder holds more files than the hub will list at once, so some aren't shown. "
                         + "Search to find one by name.")
        }
        return parts.isEmpty ? nil : parts.joined(separator: " ")
    }
}

struct FolderRequest: Encodable {
    var path: String
    var choice: String?
}

extension FileEntry {
    /// The same entry, at the place the hub says to work on it. Size and date are kept: they are the file's.
    func relocated(to newPath: String, name newName: String) -> FileEntry {
        var e = self
        e.path = newPath
        e.name = newName
        return e
    }
}

extension PilotFolderLogic {
    /// "412 g of filament, 4 h 35 min, 109 layers": what the file itself says it takes. Only what it states: a
    /// figure the file does not carry is left out, never shown as zero.
    static func gcodeFacts(_ g: GcodeInfo) -> String {
        var parts: [String] = []
        if let grams = g.grams, grams > 0 { parts.append("\(Int(grams.rounded())) g of filament") }
        if let t = g.timeS, t > 0 {
            let h = t / 3600, m = (t % 3600) / 60
            parts.append(h > 0 ? "\(h) h \(m) min" : "\(max(m, 1)) min")
        }
        if let l = g.layers, l > 0 { parts.append("\(l) layers") }
        return parts.joined(separator: ", ")
    }
}
