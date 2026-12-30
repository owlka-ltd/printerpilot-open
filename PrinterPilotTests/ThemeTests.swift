import SwiftUI
import UIKit
import XCTest
import ClaudeTabUI
@testable import PrinterPilot

/// THE BRAND COLOUR IS DUPLICATED IN THE WIDGET ON PURPOSE, SO IT NEEDS PINNING.
///
/// `PrintActivityColour.fallback` in the widget extension cannot import `Theme.swift` — that would pull the
/// whole design system into a widget — so the hex is written out a second time there. Three colours went
/// wrong today for exactly this reason: the hub's fallback was a purple absent from the app's own palette,
/// the widget's was an orange the app has never used, and both reached the user's lock screen.
final class BrandColourTests: XCTestCase {
    /// THE TWO COPIES ARE COMPARED TO EACH OTHER, NOT TO A LITERAL.
    ///
    /// This test used to assert `Theme.markLightHex == "#3D9BFF"`, which is the Theme restating
    /// itself: it fires when the brand moves, but it could never catch the thing it was written for
    /// — the widget's copy being left behind. It could not do better, because `PrintSurfaceViews.swift`
    /// was in the widget target only and the test could not see `PrintActivityColour` at all. It is
    /// in the app target now (so the views can be rendered in a unit test), so the two values can
    /// finally be put side by side.
    ///
    /// MUTATION: change `Theme.markLightHex` alone, or `PrintActivityColour.fallback` alone.
    func testTheWidgetsCopyOfTheBrandColourStillMatchesTheTheme() {
        assertSameColour(PrintActivityColour.fallback, Color(hex: Theme.markLightHex),
                         "PrintActivityColour.fallback in the widget and Theme.mark light")
    }

    /// The amber is duplicated for the same reason and gets the same pin. It is the colour a STOPPED print
    /// takes on the glanceable surfaces (a print that is behind because something went wrong must not read
    /// like one that is simply slow).
    /// MUTATION: change `Theme.warningLightHex` alone, or `PrintActivityColour.attention` alone.
    func testTheWidgetsCopyOfTheAmberStillMatchesTheTheme() {
        assertSameColour(PrintActivityColour.attention, Color(hex: Theme.warningLightHex),
                         "PrintActivityColour.attention in the widget and Theme.warning light")
    }

    /// The red of a failed print's progress ring on the lock screen, duplicated for the same reason.
    /// MUTATION: change `Theme.dangerLightHex` alone, or `PrintActivityColour.failed` alone.
    func testTheWidgetsCopyOfTheRedStillMatchesTheTheme() {
        assertSameColour(PrintActivityColour.failed, Color(hex: Theme.dangerLightHex),
                         "PrintActivityColour.failed in the widget and Theme.danger light")
    }

    /// Both are resolved to RGB and compared, so the comparison does not depend on how either was
    /// spelled — one is built from `0x..` components and the other parsed from a hex string.
    private func assertSameColour(_ a: Color, _ b: Color, _ what: String,
                                  file: StaticString = #filePath, line: UInt = #line) {
        func rgb(_ c: Color) -> (CGFloat, CGFloat, CGFloat) {
            var r: CGFloat = 0, g: CGFloat = 0, bl: CGFloat = 0, al: CGFloat = 0
            UIColor(c).getRed(&r, green: &g, blue: &bl, alpha: &al)
            return (r, g, bl)
        }
        let (r1, g1, b1) = rgb(a), (r2, g2, b2) = rgb(b)
        let off = max(abs(r1 - r2), abs(g1 - g2), abs(b1 - b2))
        XCTAssertLessThan(off, 1.0 / 255,
                          "\(what) have drifted apart: "
                          + String(format: "(%.3f, %.3f, %.3f) vs (%.3f, %.3f, %.3f)", r1, g1, b1, r2, g2, b2),
                          file: file, line: line)
    }

    /// THE DEFAULT PRINTER COLOUR IS THE BRAND, AND THIS IS THE ONE THAT ACTUALLY RAN.
    ///
    /// `colourChoices[0]` is what a printer gets when the customer does not touch the swatches, and it is
    /// `PrinterSettingsView`'s fallback as well. It stayed `#FF6BA0` — the brand mark until the app went
    /// blue — so every printer added without a choice took the old pink, and the lock screen and the
    /// Dynamic Island draw the printer's colour. That is what the user photographed, and it is a different
    /// defect from the three fixed in `b923fca`: those were FALLBACKS for a colour nobody chose, this was
    /// the DEFAULT that was chosen for him.
    ///
    /// Pink is still OFFERED — a printer's colour belongs to the customer — just not first.
    /// MUTATION: move "#FF6BA0" back to the front of `colourChoices`.
    func testANewPrintersDefaultColourIsTheBrandAndNotLastSeasonsBrand() {
        XCTAssertEqual(PairingViewModel.colourChoices.first, Theme.markLightHex,
                       "a printer added without a choice would take a colour the app no longer uses")
        XCTAssertTrue(PairingViewModel.colourChoices.contains("#FF6BA0"),
                      "pink should still be offered; it is only the default that was wrong")
        XCTAssertEqual(Set(PairingViewModel.colourChoices).count, PairingViewModel.colourChoices.count,
                       "a duplicated swatch means two identical-looking buttons")
    }
}

/// ONE COLOUR FILE. Every colour of PrinterPilot's LOOK lives in PrinterPilot/Design/Theme.swift. This fails if a hex colour is written
/// in any other app source file, so a colour can never again be changed in one place and missed in another. The exceptions are DATA, not
/// the app's look: filament and slicer-feature colours (what the plastic looks like) and the mock hub's made-up printers. Each is named,
/// with its reason.
final class ColourLintTests: XCTestCase {
    static let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()

    /// Data colours, not the app's look.
    static let dataFiles: [String: String] = [
        "ViewerLogic.swift": "the filament colour names a customer can pick (the plastic, not the app)",
        "LayerPreviewLogic.swift": "Orca's slicer-feature colours, so a layer preview matches the slicer",
        "ModelPageLogic.swift": "the muted filament shades a colour is NAMED by (namingPalette, #554): the plastic, not the app",
    ]

    func testNoColourIsWrittenOutsideTheTheme() throws {
        let hex = try NSRegularExpression(pattern: ##""#[0-9A-Fa-f]{6}""##)
        var scanned = 0, offenders: [String] = []
        for dir in ["PrinterPilot", "PrinterPilotShare"] {
            guard let e = FileManager.default.enumerator(at: Self.root.appendingPathComponent(dir), includingPropertiesForKeys: nil) else { continue }
            for case let u as URL in e where u.pathExtension == "swift" {
                let name = u.lastPathComponent
                if name == "Theme.swift" || Self.dataFiles[name] != nil || name.hasPrefix("MockHub") || name == "MockImages.swift" { continue }
                scanned += 1
                for (n, line) in try String(contentsOf: u, encoding: .utf8).components(separatedBy: "\n").enumerated() {
                    let code = line.components(separatedBy: "//").first ?? line
                    if hex.firstMatch(in: code, range: NSRange(code.startIndex..., in: code)) != nil {
                        offenders.append("\(name):\(n + 1): \(line.trimmingCharacters(in: .whitespaces))")
                    }
                }
            }
        }
        XCTAssertGreaterThan(scanned, 100, "the lint is looking in the wrong place: \(Self.root.path)")
        XCTAssertTrue(offenders.isEmpty, "Colours belong in PrinterPilot/Design/Theme.swift:\n\(offenders.joined(separator: "\n"))")
    }
}

/// THE REFERENCE APP'S TIERS IN BLUE. the shared design rules.
final class PaleTierTests: XCTestCase {
    /// Each tier is the reference app's pink tier at the same OKLCH lightness and chroma, in this blue's hue,
    /// light and dark.
    /// MUTATION: put the old #A3D2FF back as accentSoft, or the vivid #3D9BFF as the chip.
    func testEveryTierIsOwlkasLightnessAndChroma() {
        let pairs: [(AppColour, AppColour)] = [(Theme.chipColour, OwlkaTiers.chip), (Theme.accentSoftColour, OwlkaTiers.accentSoft),
                                               (Theme.tintMarkColour, OwlkaTiers.tintMark), (Theme.inputColour, OwlkaTiers.inputBg)]
        for (mine, owlka) in pairs {
            for (a, o) in [(mine.light, owlka.light), (mine.dark, owlka.dark)] {
                let x = AppOklch.lch(a), y = AppOklch.lch(o)
                XCTAssertLessThan(abs(x.l - y.l), 0.006, "\(a) lightness vs Owlka \(o)")
                XCTAssertLessThan(abs(x.c - y.c), 0.012, "\(a) chroma vs Owlka \(o)")
            }
        }
    }

    /// The top bar, the switch and the primary buttons draw on the chip tier, never on the vivid blue.
    /// MUTATION: pass `chip: markColour` in `Theme.appTheme`.
    func testTheVividBlueIsNeverBehindInk() {
        XCTAssertEqual(Theme.appTheme.chip, Theme.chipColour)
        for f in Theme.appTheme.fillsBehindInk { XCTAssertNotEqual(f, Theme.markColour) }
        XCTAssertGreaterThanOrEqual(AppContrast.ratio(AppContrast.ink, Theme.chipColour.light), 11)
    }
}
