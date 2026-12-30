import XCTest
import UIKit
@testable import PrinterPilot

/// The photo fallback chain: exact variant, exact model, line art. Plus the
/// shipped manifest: every photo it lists exists in the bundle and carries its provenance.
final class PrinterImageResolverTests: XCTestCase {
    private func entry(_ asset: String, _ brand: String, _ model: String, variant: String? = nil) -> PrinterImageEntry {
        PrinterImageEntry(asset: asset, brand: brand, model: model, variant: variant, provenance: "vendor_product_page", publisher: "P",
                          sourceUrl: "https://example.com/\(asset).jpg", pageUrl: nil, fetched: "2026-10-02",
                          terms: "T", modifications: nil)
    }
    private var resolver: PrinterImageResolver {
        PrinterImageResolver(entries: [
            entry("a1-base", "Bambu Lab", "A1"),
            entry("a1-ams", "Bambu Lab", "A1", variant: "AMS Lite"),
            entry("x1c", "Bambu Lab", "X1C"),
        ])
    }

    func testExactVariantWins() {
        let h = resolver.resolve(brand: "Bambu Lab", model: "A1", variant: "ams lite")
        XCTAssertEqual(h, .init(asset: "a1-ams", match: .variant))
    }

    func testUnknownVariantFallsBackToTheBaseModelPhoto() {
        let h = resolver.resolve(brand: "Bambu Lab", model: "A1", variant: "Chamber kit")
        XCTAssertEqual(h, .init(asset: "a1-base", match: .model))
    }

    func testNoVariantGivenUsesBaseNotTheVariantPhoto() {
        let h = resolver.resolve(brand: "Bambu Lab", model: "A1")
        XCTAssertEqual(h, .init(asset: "a1-base", match: .model))
    }

    func testAnUnlistedModelOfAKnownBrandGetsNoPhotoNotANeighbouringModels() {
        XCTAssertNil(resolver.resolve(brand: "Bambu Lab", model: "A1 Mini"), "an A1 photo for an A1 Mini would be a silent lie")
        XCTAssertNil(resolver.resolve(brand: "Bambu Lab", model: "P1S", variant: "AMS"))
        XCTAssertNil(resolver.resolve(brand: "Other", model: "A1"), "same model name, different brand")
    }

    func testUnknownPrinterResolvesToNothingSoTheLineArtDraws() {
        XCTAssertNil(PrinterImageResolver(entries: []).resolve(brand: "Sovol", model: "SV08 Max"))
    }

    func testMatchingIgnoresCaseSpacingPunctuationAndBambuAlias() {
        XCTAssertEqual(resolver.resolve(brand: "bambu", model: "a-1")?.match, .model)
        XCTAssertEqual(resolver.resolve(brand: "BAMBU LAB", model: " A1 ")?.match, .model)
    }

    // MARK: Which source wins

    func testSourceOrderIsCustomerThenBundledThenHubThenGlyph() {
        typealias S = PrinterImageSource
        XCTAssertEqual(S.pick(customerPhoto: true, bundledAsset: "b", hubUrl: "h"), .customer)
        XCTAssertEqual(S.pick(customerPhoto: false, bundledAsset: "b", hubUrl: "h"), .bundled("b"), "a hub image never outranks the catalogue photo")
        XCTAssertEqual(S.pick(customerPhoto: false, bundledAsset: nil, hubUrl: "h"), .hub("h"))
        XCTAssertEqual(S.pick(customerPhoto: false, bundledAsset: nil, hubUrl: nil), .glyph)
    }

    // MARK: The shipped manifest

    func testEveryManifestEntryHasProvenanceAndABundledAsset() {
        let entries = PrinterImageResolver.shared.entries
        for e in entries {
            XCTAssertNotNil(UIImage(named: e.asset), "\(e.asset) listed but not bundled")
            XCTAssertTrue(e.sourceUrl.hasPrefix("https://"), e.asset)
            XCTAssertFalse(e.publisher.isEmpty, e.asset)
            XCTAssertFalse(e.terms.isEmpty, e.asset)
            XCTAssertNotNil(ISO8601DateFormatter().date(from: e.fetched + "T00:00:00Z"), "\(e.asset) fetched date")
        }
    }
}
