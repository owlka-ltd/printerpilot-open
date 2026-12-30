import Foundation

/// A picture of a print or a file, and WHICH KIND it is.
///
/// The kind matters because two of them claim different things. A slicer's picture, a render and a printer's copy of
/// the same picture show WHAT THE MODEL IS. A camera frame shows HOW THE PLATE LOOKED: after a failed print it can be a
/// mess, and on a printer whose camera watches the toolheads the hub never offers one. The screen labels the second
/// kind (a small camera mark on the tile) so it is never mistaken for the first.
struct HubPicture: Equatable {
    enum Source: String, Equatable {
        case embedded, project, drawn, printer, camera
        /// True when the picture is a photograph of the plate rather than the model.
        var isPhoto: Bool { self == .camera }
    }
    var data: Data
    /// `nil` from a hub or road that does not say (an older hub). Treated as the model's picture, never as a photo.
    var source: Source?
}

/// The hub answered and there is NO picture, with the reason in words. Not a failure of the screen: a tile shows its
/// kind icon and the sentence.
struct PictureMissing: Error, Equatable {
    var reason: String
}

/// The Mac's last saved picture of a camera (`GET /v1/cameras/{id}/saved`).
struct SavedCameraPicture: Decodable, Equatable {
    var at: Date
    /// The JPEG. (`Data` decodes from the hub's base64 `data_b64`.)
    var dataB64: Data

    /// ".../cameras/<id>/live" -> ".../cameras/<id>/saved". nil for an address that is not a live one.
    static func address(liveUrl: String) -> String? {
        guard var c = URLComponents(string: liveUrl), c.path.hasSuffix("/live") else { return nil }
        c.percentEncodedPath = String(c.percentEncodedPath.dropLast("live".count)) + "saved"
        c.query = nil
        return c.string
    }
}

extension HubAPI {
    func savedCameraPicture(liveUrl: String) async throws -> SavedCameraPicture { throw HubError.notFound }

    /// A picture and its kind. The default asks `imageData`, so any client that predates this still draws pictures;
    /// the real clients override it to read the hub's `X-Picture-Source` and its reason for having none.
    func printPicture(urlString: String) async throws -> HubPicture {
        HubPicture(data: try await imageData(urlString: urlString), source: nil)
    }
}

enum PictureWire {
    /// The reason in a hub's "no picture" answer (`{"reason": ..., "fix": ...}`), or nil if the body is not one. A
    /// plain-text 404 from an older hub that has no such route is NOT a reason, so it returns nil and the caller tries
    /// its fallback instead.
    static func missing(from data: Data) -> PictureMissing? {
        struct Body: Decodable { var reason: String?; var fix: String? }
        guard let b = try? JSONDecoder().decode(Body.self, from: data), let r = b.reason, !r.isEmpty else { return nil }
        let fix = (b.fix ?? "").trimmingCharacters(in: .whitespaces)
        return PictureMissing(reason: fix.isEmpty ? r : "\(r) \(fix)")
    }
}
