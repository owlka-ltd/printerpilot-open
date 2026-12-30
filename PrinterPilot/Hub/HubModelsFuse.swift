import Foundation

/// The wire shapes of `POST /v1/fuse/inspect` and `POST /v1/fuse/apply` (hub `fuse/service.py`, `fuse/report.py`).
///
/// A model built from separate pieces that only touch at their edges (pixel art, say) prints as loose islands. Fusing joins the
/// pieces of each colour into one solid shape and writes a NEW 3MF; the original is never edited.
///
/// TOLERANT: every field but `ok` may be absent or null (the hub's `details` can even carry a null), and a field of the wrong type
/// is dropped rather than failing the whole answer. The words (`headline`, `details`, `lines`, `reason`) are the hub's and are
/// shown as given. `findings` (the hub's raw measurements) is deliberately not decoded: the screen shows the sentences.

/// `POST /v1/fuse/inspect`. Either `ok` with an answer to "does this model need it?", or `ok == false` with the hub's `reason`.
struct FuseInspection: Decodable, Equatable, Sendable {
    var ok: Bool
    var needed: Bool
    /// False when the hub could not measure every part, so "not needed" is not a promise.
    var measuredAll: Bool
    var headline: String
    var details: [String]
    /// What the hub offers to do ("I can fuse the pieces of each colour..."); only present when `needed`.
    var offer: String?
    var reason: String?
    var fix: String?

    private enum Keys: String, CodingKey { case ok, needed, measuredAll, headline, details, offer, reason, fix }

    init(ok: Bool = true, needed: Bool = false, measuredAll: Bool = true, headline: String = "", details: [String] = [],
         offer: String? = nil, reason: String? = nil, fix: String? = nil) {
        self.ok = ok; self.needed = needed; self.measuredAll = measuredAll; self.headline = headline; self.details = details
        self.offer = offer; self.reason = reason; self.fix = fix
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        ok = (try? c.decode(Bool.self, forKey: .ok)) ?? false
        needed = (try? c.decode(Bool.self, forKey: .needed)) ?? false
        measuredAll = (try? c.decode(Bool.self, forKey: .measuredAll)) ?? false
        headline = (try? c.decode(String.self, forKey: .headline)) ?? ""
        details = ((try? c.decode(LossyList<String>.self, forKey: .details))?.items ?? []).filter { !$0.isEmpty }
        offer = try? c.decodeIfPresent(String.self, forKey: .offer)
        reason = try? c.decodeIfPresent(String.self, forKey: .reason)
        fix = try? c.decodeIfPresent(String.self, forKey: .fix)
    }
}

/// Loose patches of plastic on a typical layer, counted by slicing the original and the fixed file.
struct FuseMeasured: Decodable, Equatable, Sendable {
    var before: Int?
    var after: Int?
    var layer: Int?

    private enum Keys: String, CodingKey { case before, after, layer }
    init(before: Int? = nil, after: Int? = nil, layer: Int? = nil) { self.before = before; self.after = after; self.layer = layer }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        before = try? c.decodeIfPresent(Int.self, forKey: .before)
        after = try? c.decodeIfPresent(Int.self, forKey: .after)
        layer = try? c.decodeIfPresent(Int.self, forKey: .layer)
    }
}

/// `POST /v1/fuse/apply`. `ok` with what was done, or `ok == false` (HTTP 422) with `reason`.
struct FuseResult: Decodable, Equatable, Sendable {
    var ok: Bool
    var changed: Bool
    /// True ONLY when the hub sliced both versions and counted. False means "not checked", never "it worked".
    var verified: Bool
    /// What was done, in the hub's sentences, in order. The last may say it was not checked, or that it did not improve.
    var lines: [String]
    /// Hub-side path of the NEW 3MF; nil when nothing was changed.
    var file: String?
    var measured: FuseMeasured?
    var reason: String?

    private enum Keys: String, CodingKey { case ok, changed, verified, lines, file, measured, reason }

    init(ok: Bool = true, changed: Bool = true, verified: Bool = false, lines: [String] = [], file: String? = nil,
         measured: FuseMeasured? = nil, reason: String? = nil) {
        self.ok = ok; self.changed = changed; self.verified = verified; self.lines = lines; self.file = file
        self.measured = measured; self.reason = reason
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        ok = (try? c.decode(Bool.self, forKey: .ok)) ?? false
        changed = (try? c.decode(Bool.self, forKey: .changed)) ?? false
        verified = (try? c.decode(Bool.self, forKey: .verified)) ?? false
        lines = ((try? c.decode(LossyList<String>.self, forKey: .lines))?.items ?? []).filter { !$0.isEmpty }
        file = try? c.decodeIfPresent(String.self, forKey: .file)
        measured = try? c.decodeIfPresent(FuseMeasured.self, forKey: .measured)
        reason = try? c.decodeIfPresent(String.self, forKey: .reason)
    }
}

enum FuseWire {
    /// The body of `POST /v1/fuse/apply`: the path, and, when the hub is to check the fix by slicing, the slicing request WITHOUT its
    /// `model_path` (the hub slices the original and the fixed file itself; a model_path here would be overwritten anyway).
    static func applyBody(path: String, slice: SliceRequest?) throws -> [String: Any] {
        var body: [String: Any] = ["path": path]
        if let slice {
            var o = (try JSONSerialization.jsonObject(with: try slice.body())) as? [String: Any] ?? [:]
            o.removeValue(forKey: "model_path")
            body["slice"] = o
        }
        return body
    }
}
