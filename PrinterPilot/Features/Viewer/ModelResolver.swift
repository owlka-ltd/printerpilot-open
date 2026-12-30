import Foundation

// A MODEL RENDER ALWAYS OPENS THE 3D VIEWER The black full-screen picture in his recording showed a flat dragon, a flat Pocket Cat and
// a flat "I'm back" sign: the tiles on the printer cards and the Make list did not know which model they were a picture of, so a tap
// fell back to a flat image.
//
// A tile now carries a HINT about what it is a picture of (a file on the Mac, a print on a printer, a name), set where its
// `PictureRequest` is made, and a tap asks `ModelResolver` for the model behind it. A flat picture opens only when there is no
// model to open: a photo, a camera frame, a picture from a website, a print whose model the hub cannot find.

/// What a tile's picture is a picture OF, as far as the screen that made it knows.
enum ModelHint: Equatable {
    /// Nothing known (a photo, a camera frame, a picture from a website): a tap opens the picture itself.
    case none
    /// A model file the hub can read, or a G-code in a folder (resolved by its name like a print).
    case file(path: String, name: String)
    /// A print on a printer: the hub knows which model made it (`GET /v1/print-files`).
    case print(printerId: String, file: String, startedAt: Date?)
    /// Only a file name: the Library model of that name, if exactly one.
    case named(String)
    /// The model behind a prepared (sliced) file.
    case adaptJob(String, name: String)
}

enum ModelResolver {
    /// The model to open for `hint`, or nil when there is none and the picture should open as a picture. Never throws: a hub that
    /// cannot answer is "no model", and the customer still gets their picture.
    static func resolve(_ hint: ModelHint, hub: HubAPI?, library: @escaping () async -> [LibraryItem] = { [] }) async -> ModelViewRequest? {
        switch hint {
        case .none:
            return nil
        case .adaptJob(let job, let name):
            return job.isEmpty ? nil : ModelViewRequest(source: .adaptJob(job, name: name))
        case .file(let path, let name):
            if CopiesLogic.isModel(path) { return ModelViewRequest(source: .hubPath(path, name: name)) }
            return await resolve(.named(name), hub: hub, library: library)
        case .named(let file):
            return ModelAccess.request(file: file, library: await library())
        case .print(let printerId, let file, let startedAt):
            let files = try? await hub?.printFiles(printerId: printerId, file: file, startedAt: startedAt)
            if let linked = ModelAccess.linked(files: files, printerId: printerId, file: file) { return linked }
            // No link: the Library model of the same name, kept pointing at this print so its copies are still drawn.
            return ModelAccess.request(file: file, library: await library(), printerId: printerId, files: files)
        }
    }
}

/// The Library, fetched once and kept for a minute, so a list of fifty tiles tapped one after another asks the hub once.
actor LibraryMemo {
    static let shared = LibraryMemo()
    private var items: [LibraryItem] = []
    private var fetched = Date.distantPast
    static let lifetime: TimeInterval = 60

    func items(hub: HubAPI?, now: Date = Date()) async -> [LibraryItem] {
        if now.timeIntervalSince(fetched) < Self.lifetime { return items }
        guard let hub, let fresh = try? await hub.library() else { return items }
        items = fresh; fetched = now
        return fresh
    }
}
