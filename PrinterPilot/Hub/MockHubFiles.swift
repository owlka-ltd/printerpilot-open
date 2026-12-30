import Foundation

/// The mock hub's view of a Mac: a small fixed set of folders, with the same refusals in the same words as the real
/// hub (hub/printerpilot_hub/filebrowse.py), so the browser can be walked in the simulator and in tests.
extension MockHub {
    static let mockHome = "/Users/alex"
    static let mockFolder = "/Users/alex/Documents/PrinterPilot"

    static func fixturePlaces() -> [FilePlace] {
        // The customer's PrinterPilot folder is ALWAYS the first place, as the real hub lists it.
        [FilePlace(id: "printerpilot", name: "PrinterPilot", kind: "folder", path: mockFolder),
         FilePlace(id: "desktop", name: "Desktop", kind: "folder", path: "\(mockHome)/Desktop"),
         FilePlace(id: "downloads", name: "Downloads", kind: "folder", path: "\(mockHome)/Downloads"),
         FilePlace(id: "documents", name: "Documents", kind: "folder", path: "\(mockHome)/Documents"),
         FilePlace(id: "home", name: "Home", kind: "folder", path: mockHome),
         FilePlace(id: "gdrive", name: "Google Drive (alex@example.com)", kind: "cloud",
                   path: "\(mockHome)/Library/CloudStorage/GoogleDrive-alex@example.com")]
    }

    /// path -> entries. Models carry `kind`; the rest are plain files and folders.
    static func fixtureTree(now: Date) -> [String: [FileEntry]] {
        func model(_ dir: String, _ name: String, _ kind: String, _ size: Int, _ ago: TimeInterval) -> FileEntry {
            FileEntry(name: name, path: "\(dir)/\(name)", isDir: false, size: size, modified: now.addingTimeInterval(-ago),
                      isModel: true, kind: kind)
        }
        func plain(_ dir: String, _ name: String, _ size: Int, _ ago: TimeInterval) -> FileEntry {
            FileEntry(name: name, path: "\(dir)/\(name)", isDir: false, size: size, modified: now.addingTimeInterval(-ago),
                      isModel: false, kind: nil)
        }
        func folder(_ dir: String, _ name: String, _ ago: TimeInterval) -> FileEntry {
            FileEntry(name: name, path: "\(dir)/\(name)", isDir: true, size: nil, modified: now.addingTimeInterval(-ago),
                      isModel: false, kind: nil)
        }
        let h = mockHome, desk = "\(h)/Desktop", dl = "\(h)/Downloads", docs = "\(h)/Documents"
        let gd = "\(h)/Library/CloudStorage/GoogleDrive-alex@example.com"
        return [
            h: [folder(h, "Desktop", 3_600), folder(h, "Documents", 7_200), folder(h, "Downloads", 600)],
            mockFolder: [model(mockFolder, "owl.stl", "stl", 300_000, 7_200)],
            desk: [model(desk, "benchy.3mf", "3mf", 2_400_000, 86_400), folder(desk, "Prints", 172_800),
                   plain(desk, "notes.txt", 1_200, 5_000)],
            "\(desk)/Prints": [model("\(desk)/Prints", "gear.stl", "stl", 800_000, 400_000),
                               model("\(desk)/Prints", "phone-stand.gcode", "gcode", 5_200_000, 90_000)],
            dl: [model(dl, "dragon.3mf", "3mf", 41_000_000, 1_200), plain(dl, "invoice.pdf", 90_000, 900_000)],
            docs: [],
            gd: [folder(gd, "My Drive", 10_000)],
            "\(gd)/My Drive": [model("\(gd)/My Drive", "cable-organiser.stl", "stl", 1_100_000, 50_000)],
        ]
    }

    /// For tests: make this hub behave like an older one that has no file routes.
    func setFilesAvailable(_ on: Bool) { filesAvailable = on }

    func filePlaces() async throws -> [FilePlace] {
        try await hangIfAsked()
        if !filesAvailable { throw HubError.notFound }
        // `--mockhub-no-cloud`: a Mac with no cloud-drive app, so the "not found" wording can be seen and tested.
        let noCloud = ProcessInfo.processInfo.arguments.contains("--mockhub-no-cloud")
        return MockHub.fixturePlaces().filter { !(noCloud && $0.isCloud) }
    }

    func listFolder(path: String) async throws -> FileListing {
        try await hangIfAsked()
        if !filesAvailable { throw HubError.notFound }
        fileListCalls.append(path)
        let tree = MockHub.fixtureTree(now: Date())
        if path.contains("..") {
            throw FilesFailure(status: 400, reason: "A path may not contain \"..\".", fix: "Open the folder by name instead.")
        }
        guard let entries = tree[path] else {
            throw FilesFailure(status: 403, reason: "That folder is not one the hub shares.",
                               fix: "Only your home folder and your cloud-sync folders can be browsed.")
        }
        let place = MacFileBrowserLogic.place(containing: path, in: MockHub.fixturePlaces())
        let parent = place.flatMap { path == $0.path ? nil : (path as NSString).deletingLastPathComponent }
        return FileListing(path: path, name: (path as NSString).lastPathComponent, parent: parent,
                           entries: entries, truncated: false)
    }

    func downloadMacFile(path: String, name: String) async throws -> URL {
        if !filesAvailable { throw HubError.notFound }
        throw HubError.server(status: 501, message: "A preview isn't available in the mock hub.")
    }
}

// MARK: The PrinterPilot folder
//
// Behaves like the real hub's `folder.py`, including its words, so the question sheet can be walked in the simulator
// and tested. Nothing here touches a disk: it keeps the remembered answers in memory.
extension MockHub {
    func setFoldersAvailable(_ on: Bool) { foldersAvailable = on }
    func setFolderChooseFails(_ f: FilesFailure?) { folderChooseFails = f }
    func setFolderChooseRenames(_ on: Bool) { folderChooseRenames = on }

    private static func parentName(_ path: String) -> String {
        ((path as NSString).deletingLastPathComponent as NSString).lastPathComponent
    }

    static func folderOptions(for path: String) -> [FolderOption] {
        let name = (path as NSString).lastPathComponent
        let where_ = parentName(path)
        return [
            FolderOption(choice: "move", title: "Move it to your PrinterPilot folder",
                         consequence: "The file leaves \(where_) and lives in your PrinterPilot folder from now on. Every future edit is made there.",
                         resultName: name),
            FolderOption(choice: "copy", title: "Put a copy in your PrinterPilot folder",
                         consequence: "The original in \(where_) is left untouched. Every future edit is made on the copy in your PrinterPilot folder.",
                         resultName: name),
            FolderOption(choice: "leave", title: "Leave it where it is",
                         consequence: "Nothing is moved or copied. Edits are made to the file in \(where_), and it is not kept in your PrinterPilot folder.",
                         resultName: name),
        ]
    }

    private func touchRecent(_ path: String) {
        folderRecentPaths.removeAll { $0 == path }
        folderRecentPaths.insert(path, at: 0)
    }

    func openInFolder(path: String) async throws -> FolderOpenAnswer {
        try await hangIfAsked()
        if !foldersAvailable { throw HubError.notFound }
        folderOpenCalls.append(path)
        let name = (path as NSString).lastPathComponent
        if let a = folderAnswers[path] {
            touchRecent(a.path)
            return FolderOpenAnswer(decision: "remembered", path: a.path, name: (a.path as NSString).lastPathComponent,
                                    choice: a.choice.rawValue, options: nil, note: nil, notes: [])
        }
        if path.hasPrefix(MockHub.mockFolder + "/") {
            touchRecent(path)
            return FolderOpenAnswer(decision: "in_folder", path: path, name: name, choice: nil, options: nil, note: nil, notes: [])
        }
        return FolderOpenAnswer(decision: "ask", path: path, name: name, choice: nil,
                                options: MockHub.folderOptions(for: path), note: nil, notes: [])
    }

    func chooseForFile(path: String, choice: FolderChoice) async throws -> FolderChosen {
        try await hangIfAsked()
        if !foldersAvailable { throw HubError.notFound }
        folderChooseCalls.append((path, choice))
        if let f = folderChooseFails { folderChooseFails = nil; throw f }
        if folderAnswers[path] != nil {
            throw FilesFailure(status: 409, reason: "You already chose what to do with this file.",
                               fix: "Reset that choice for the file first, then choose again.")
        }
        let name = (path as NSString).lastPathComponent
        var final = path
        var notes: [String] = []
        var renamed = false
        if choice != .leave {
            final = MockHub.mockFolder + "/" + name
            if folderChooseRenames {
                let stem = (name as NSString).deletingPathExtension, ext = (name as NSString).pathExtension
                final = MockHub.mockFolder + "/" + stem + " 2" + (ext.isEmpty ? "" : "." + ext)
                renamed = true
                notes.append("A file called \(name) was already in the folder, so this one was saved as \((final as NSString).lastPathComponent). Nothing was replaced.")
            }
        }
        folderAnswers[path] = (choice, final)
        touchRecent(final)
        return FolderChosen(decision: "chosen", choice: choice.rawValue, path: final,
                            name: (final as NSString).lastPathComponent, renamed: renamed, notes: notes)
    }

    func forgetFolderChoice(path: String) async throws {
        try await hangIfAsked()
        if !foldersAvailable { throw HubError.notFound }
        guard let key = folderAnswers.first(where: { $0.key == path || $0.value.path == path })?.key else {
            throw FilesFailure(status: 404, reason: "There is no remembered choice for that file.", fix: "")
        }
        folderAnswers[key] = nil
        folderForgotten.append(path)
    }

    func recentFiles() async throws -> [RecentFile] {
        try await hangIfAsked()
        if !foldersAvailable { throw HubError.notFound }
        let now = Date()
        return folderRecentPaths.prefix(MakeDoor.recentCount).enumerated().map { i, p in
            RecentFile(path: p, name: (p as NSString).lastPathComponent, openedAt: now.addingTimeInterval(-Double(i) * 60),
                       inFolder: p.hasPrefix(MockHub.mockFolder + "/"),
                       detail: p.hasPrefix(MockHub.mockFolder + "/") ? "In your PrinterPilot folder."
                                                                    : "In \(MockHub.parentName(p)).")
        }
    }

    // MARK: The folder as a LIST OF THE FOLDER
    //
    // The mock's folder holds MORE files than its recents record names, deliberately: that is the real shape of
    // the bug (24 files, 1 recent), so walking the simulator shows the fixed screen and not a flattering one.
    func setFolderFilesFails(_ f: FilesFailure?) { folderFilesFails = f }
    /// Makes the next rename or delete fail, for the screen that must put the row back and say why.
    func setFolderEditFails(_ e: Error?) { folderEditFails = e }

    /// The fixture folder: a printed file, a file only opened, several neither, and one that cannot have a
    /// picture (an STL), so every state a row can be in is reachable in the simulator.
    ///
    /// Deliberately MORE than `PilotFolderLogic.searchWorthwhileAbove` files, and deliberately more than the recents
    /// record names: the search box only appears above that count, so a smaller fixture would make it unreachable in
    /// the simulator and in every UI test, and a fixture whose folder and recents agreed would pass whether or not the
    /// screen reads the right one. Several names share a prefix, as the real four Robins and three Owls do, so
    /// searching has something to narrow.
    static func fixtureFolderFiles(now: Date = Date()) -> [PilotFile] {
        func f(_ name: String, _ kind: String, _ size: Int, changedAgo: TimeInterval,
               printedAgo: TimeInterval? = nil, openedAgo: TimeInterval? = nil,
               verdict: FileVerdict? = nil) -> PilotFile {
            PilotFile(path: "\(mockFolder)/\(name)", name: name, kind: kind,
                      kindWord: kind == "stl" ? "STL file" : (kind == "gcode" ? "G-code file" : "3MF file"),
                      size: size, sizeText: MacFileBrowserLogic.sizeText(size) ?? "",
                      modified: now.addingTimeInterval(-changedAgo),
                      lastOpened: openedAgo.map { now.addingTimeInterval(-$0) },
                      lastPrinted: printedAgo.map { now.addingTimeInterval(-$0) },
                      hasThumbnail: kind != "stl", verdict: verdict)
        }
        return [
            f("Owl_Beacon.3mf", "3mf", 1_981_965, changedAgo: 260_000, printedAgo: 4_000, openedAgo: 3_000),
            f("Owl_Pip.3mf", "3mf", 1_184_480, changedAgo: 266_000),
            f("Owl_Buckle_v3.3mf", "3mf", 1_504_563, changedAgo: 440_000, openedAgo: 200_000),
            f("Turnip.3mf", "3mf", 2_911_088, changedAgo: 2_200_000),
            // THE TWO SAYINGS THAT MATTER, as the hub words them (file_verdict.py): the older version points at the
            // newer, the newer is the one obviously to use. Every file is still listed.
            f("Robin_SUPPORTS_v2.3mf", "3mf", 16_149_850, changedAgo: 2_900_000, verdict: FileVerdict(
                headline: "An older version (v2). A newer one (v3) is in your folder: Robin_SUPPORTS_v3.3mf.",
                tone: "warn", best: false, facts: [FileFact(
                    kind: "older", text: "An older version (v2). A newer one (v3) is in your folder: Robin_SUPPORTS_v3.3mf.",
                    tone: "warn", fix: "Use the newer one unless you want this one on purpose. This file is still here if you do.")])),
            f("Robin_SUPPORTS_v3.3mf", "3mf", 15_692_139, changedAgo: 2_500_000, printedAgo: 600_000, verdict: FileVerdict(
                headline: "Newest version (v3) of this model.", tone: "good", best: true,
                facts: [FileFact(kind: "newest", text: "Newest version (v3) of this model.", tone: "good", fix: nil)])),
            f("Robin+Coloured+17cm.3mf", "3mf", 15_692_154, changedAgo: 3_000_000),
            f("Macaroon_20up.3mf", "3mf", 2_618_100, changedAgo: 2_000_000, printedAgo: 1_800_000),
            f("Goblet_Original_190pct.3mf", "3mf", 31_056_877, changedAgo: 1_200_000, openedAgo: 90_000),
            f("postandpeg.3mf", "3mf", 1_322_991, changedAgo: 500_000),
            f("plate_1.gcode", "gcode", 5_200_000, changedAgo: 90_000, printedAgo: 86_000, verdict: FileVerdict(
                headline: "Failed on your Snapmaker U1 at layer 57 on 11 Oct.", tone: "bad", best: false,
                facts: [FileFact(kind: "printed", text: "Failed on your Snapmaker U1 at layer 57 on 11 Oct.", tone: "bad",
                                 fix: "Open the print's notes to see what went wrong before you print it again.")])),
            // No picture is possible for an STL, so this row exercises the kind-icon fallback.
            f("owl.stl", "stl", 300_000, changedAgo: 7_200),
            // THE TWO THAT ALSO HAVE A LIBRARY ENTRY, and the reason they are here. The Make screen lists the
            // FOLDER, and a Library entry whose `location` is "folder" is the SAME file, so it must not be drawn
            // a second time below. `fixtureLibrary` marks `model-gridfinity` and `model-benchy-petg` as living
            // here, and these are the files they live in. Without them the demo hub would claim two models are in
            // a folder that does not hold them, which is the one thing this screen exists to stop.
            f("Gridfinity bin 4x2.3mf", "3mf", 2_100_000, changedAgo: 9 * 86_400),
            f("Benchy PETG.stl", "stl", 11_400_000, changedAgo: 7 * 86_400, printedAgo: 6 * 86_400),
        ]
    }

    func folderFiles() async throws -> PilotFolder {
        try await hangIfAsked()
        if !foldersAvailable { throw HubError.notFound }
        if let f = folderFilesFails { folderFilesFails = nil; throw f }
        let live = (MockHub.fixtureFolderFiles() + folderSaved)
            .filter { !folderDeletedPaths.contains($0.path) }
            .map { f -> PilotFile in
                guard let to = folderRenames[f.path] else { return f }
                var out = f
                out.name = to
                out.path = (f.path as NSString).deletingLastPathComponent + "/" + to
                return out
            }
        return PilotFolder(path: MockHub.mockFolder, name: "PrinterPilot",
                           items: live, folders: 1, truncated: false)
    }

    /// The path the fixture list keys this file under, which is NOT the path the phone just asked about once the
    /// file has been renamed. Without this, renaming the same file twice would record an override nothing reads.
    private func fixturePath(for path: String) -> String {
        if folderRenames[path] != nil { return path }
        for (original, name) in folderRenames
        where (original as NSString).deletingLastPathComponent + "/" + name == path {
            return original
        }
        return path
    }

    // MARK: Renaming and deleting a file in the folder
    //
    // THE MOCK HAS TO CHANGE ITS ANSWER. A delete or a rename that the next read undoes would let a test of
    // either pass against a list that never moved -- the same trap `MockHub.removedFixtureIds` exists for on the
    // Library side.
    func renameFolderFile(path: String, to name: String) async throws -> FileRenamed {
        try await hangIfAsked()
        if !foldersAvailable { throw HubError.notFound }
        if let e = folderEditFails { throw e }
        let typed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !typed.isEmpty else {
            throw FilesFailure(status: 422, reason: "A new name is required.", fix: "Type a name for the file.")
        }
        guard let current = try await folderFiles().items.first(where: { $0.path == path }) else {
            throw FilesFailure(status: 404, reason: "That file is not in your PrinterPilot folder.",
                               fix: "Pull down to refresh the list.")
        }
        // The hub keeps the ending whether it is typed or not, and refuses a DIFFERENT model ending.
        let keep = (current.name as NSString).pathExtension
        let typedExt = (typed as NSString).pathExtension
        var final = typed
        if !typedExt.isEmpty, ["3mf", "stl", "gcode", "gco", "gc", "step", "stp", "obj"].contains(typedExt.lowercased()) {
            guard typedExt.lowercased() == keep.lowercased() else {
                throw FilesFailure(status: 422, reason: "Renaming it cannot change what kind of file it is.",
                                   fix: "Keep the .\(keep) ending, or leave the ending off.")
            }
        } else if !keep.isEmpty {
            final = typed + "." + keep
        }
        guard final != current.name else {
            return FileRenamed(path: path, name: current.name, renamed: false, notes: [])
        }
        guard try await !folderFiles().items.contains(where: { $0.name == final }) else {
            throw FilesFailure(status: 409, reason: "A file called \(final) is already in your PrinterPilot folder.",
                               fix: "Pick another name. \(current.name) was not changed.")
        }
        folderRenameCalls.append((path: path, name: typed))
        folderRenames[fixturePath(for: path)] = final
        let to = (path as NSString).deletingLastPathComponent + "/" + final
        return FileRenamed(path: to, name: final, renamed: true, notes: [])
    }

    func deleteFolderFile(path: String) async throws -> FileTrashed {
        try await hangIfAsked()
        if !foldersAvailable { throw HubError.notFound }
        if let e = folderEditFails { throw e }
        guard let f = try await folderFiles().items.first(where: { $0.path == path }) else {
            throw FilesFailure(status: 404, reason: "That file is not in your PrinterPilot folder.",
                               fix: "Pull down to refresh the list.")
        }
        folderDeleteCalls.append(path)
        folderDeletedPaths.insert(fixturePath(for: path))
        return FileTrashed(deleted: true, name: f.name, path: path, trashed: true,
                           note: "\(f.name) is in your Mac's Trash. Empty the Trash to remove it for good, or drag "
                               + "it back if you did not mean to.", notes: [])
    }

    func saveFile(source: String, target: String) async throws -> FileSaved {
        try await hangIfAsked()
        if !foldersAvailable { throw HubError.notFound }
        folderSaveCalls.append((source, target))
        let name = (target as NSString).lastPathComponent
        return FileSaved(saved: true, path: target, name: name, renamed: false, notes: [])
    }

    func saveFileAs(source: String, name: String) async throws -> FileSaved {
        try await hangIfAsked()
        if !foldersAvailable { throw HubError.notFound }
        folderSaveAsCalls.append((source, name))
        // Behaves like `safe_files.publish`: a taken name is never replaced, it gets the next free one.
        let taken = Set((MockHub.fixtureFolderFiles() + folderSaved).map(\.name))
        var final = name
        var notes: [String] = []
        if taken.contains(name) {
            let stem = (name as NSString).deletingPathExtension, ext = (name as NSString).pathExtension
            final = ext.isEmpty ? "\(stem) 2" : "\(stem) 2.\(ext)"
            notes.append("A file called \(name) was already in your PrinterPilot folder, so this one was saved as "
                         + "\(final). Nothing was replaced.")
        }
        folderSaved.append(PilotFile(path: "\(MockHub.mockFolder)/\(final)", name: final, kind: "3mf",
                                     kindWord: "3MF file", size: 1_000_000, sizeText: "1 MB",
                                     modified: Date(), lastOpened: Date(), lastPrinted: nil, hasThumbnail: true))
        return FileSaved(saved: true, path: "\(MockHub.mockFolder)/\(final)", name: final,
                         renamed: final != name, notes: notes)
    }
}
