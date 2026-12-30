import Foundation

/// One shipped printer photo and where it came from. Decoded from
/// `Resources/PrinterImages/manifest.json`, which is the only list of photos: an image that is
/// not in the manifest has no recorded provenance and is never shown.
struct PrinterImageEntry: Codable, Hashable {
    var asset: String
    var brand: String
    var model: String
    /// Optional refinement (AMS, enclosure, top cover). Never required: a printer with no
    /// matching variant shows its base-model photo.
    var variant: String?
    var provenance: String
    var publisher: String
    var sourceUrl: String
    var pageUrl: String?
    var fetched: String
    var terms: String
    var modifications: String?
}

/// What a printer's picture comes from, best first. A customer's own photo is the only thing that
/// outranks the maker's product shot; a hub image is generic or synthetic today, so it sits below
/// the catalogue photo. Pure, so the order is pinned by a test.
enum PrinterImageSource: Equatable {
    case customer, bundled(String), hub(String), glyph

    static func pick(customerPhoto: Bool, bundledAsset: String?, hubUrl: String?) -> PrinterImageSource {
        if customerPhoto { return .customer }
        if let a = bundledAsset { return .bundled(a) }
        if let u = hubUrl { return .hub(u) }
        return .glyph
    }
}

/// Which rung of the fallback chain produced the answer. Pinned by tests.
enum PrinterImageMatch: Equatable {
    case variant, model
}

/// Maps a printer to a shipped photo, or to nothing, in which case the caller draws the line
/// art. The customer is never asked for a photo. Chain, first hit wins: exact variant, exact
/// model, line art. There is deliberately no "nearest model of the same brand" rung: a photo of
/// the wrong printer fails silently, where the line art is honest about not knowing.
struct PrinterImageResolver {
    var entries: [PrinterImageEntry]

    static let shared = PrinterImageResolver(entries: loadBundled())

    struct Hit: Equatable {
        var asset: String
        var match: PrinterImageMatch
    }

    func resolve(brand: String, model: String, variant: String? = nil) -> Hit? {
        let b = Self.key(Self.canonicalBrand(brand))
        let m = Self.key(model)
        let sameModel = entries.filter { Self.key(Self.canonicalBrand($0.brand)) == b && Self.key($0.model) == m }
        if let v = variant.map(Self.key), !v.isEmpty,
           let hit = sameModel.first(where: { $0.variant.map(Self.key) == v }) {
            return Hit(asset: hit.asset, match: .variant)
        }
        if let hit = sameModel.first(where: { $0.variant == nil }) ?? sameModel.first {
            return Hit(asset: hit.asset, match: .model)
        }
        return nil
    }

    func resolve(_ p: Printer, variant: String? = nil) -> Hit? {
        resolve(brand: p.brand, model: p.model, variant: variant)
    }

    /// Lower-case letters and digits only, so "SV08 Max", "sv08-max" and "SV08MAX" agree.
    static func key(_ s: String) -> String {
        String(s.lowercased().unicodeScalars.filter { CharacterSet.alphanumerics.contains($0) })
    }

    /// "Bambu" and "Bambu Lab" are the same maker.
    static func canonicalBrand(_ s: String) -> String {
        key(s) == "bambu" ? "Bambu Lab" : s
    }

    private static func loadBundled() -> [PrinterImageEntry] {
        struct File: Decodable { var images: [PrinterImageEntry] }
        guard let url = Bundle.main.url(forResource: "manifest", withExtension: "json"),
              let data = try? Data(contentsOf: url),
              let file = try? JSONDecoder().decode(File.self, from: data) else { return [] }
        return file.images
    }
}
