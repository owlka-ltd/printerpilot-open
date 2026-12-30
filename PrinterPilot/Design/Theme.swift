import ClaudeTabUI
import SwiftUI
import UIKit

// Owlka-aligned design tokens. Values are COPIED from the reference app's shipped palette (OwlkaTheme.swift, P01 pink
// classic, light + dark). Nothing is imported from Owlka.
//
// THIS IS PRINTERPILOT'S ONE COLOUR FILE (design pass; the shared design rules). To change a colour, edit its line here
// and build; `ColourLintTests` fails if a hex colour is written in any other app file (filament and slicer colours, which
// describe the plastic rather than the app, are the listed exceptions). The roles the shared design system draws with
// (AppDesign) are gathered in `appTheme` at the bottom.

extension Color {
    /// "#RRGGBB" or "RRGGBB". Falls back to mid grey on malformed input.
    init(hex: String) {
        self.init(uiColor: UIColor(hex: hex))
    }

    /// A colour that resolves differently in light and dark appearance.
    static func dynamic(light: String, dark: String) -> Color {
        Color(uiColor: UIColor { trait in
            trait.userInterfaceStyle == .dark ? UIColor(hex: dark) : UIColor(hex: light)
        })
    }
}

extension UIColor {
    convenience init(hex: String) {
        var s = hex.trimmingCharacters(in: .whitespacesAndNewlines)
        if s.hasPrefix("#") { s.removeFirst() }
        var v: UInt64 = 0
        guard s.count == 6, Scanner(string: s).scanHexInt64(&v) else {
            self.init(white: 0.5, alpha: 1)
            return
        }
        self.init(
            red: CGFloat((v >> 16) & 0xFF) / 255,
            green: CGFloat((v >> 8) & 0xFF) / 255,
            blue: CGFloat(v & 0xFF) / 255,
            alpha: 1
        )
    }
}

enum Theme {
    // Brand — BLUE SINCE.
    //
    // WHY IT HAD TO MOVE: the old mark was `#FF6BA0` at hue 338.5, and **the reference app's brand is
    // `#FF2D7A` at hue 338.0** — the same hue, a lighter tint. The two products were wearing one colour.
    //
    // HOW, EXACTLY: one constant hue delta of -128.5 applied to the whole family, so **saturation and
    // lightness are unchanged to the decimal on every value** and the family's internal hue spacing
    // survives too. Nothing about contrast changes, because contrast is a function of L and L did not
    // move; no text/background pair needed re-checking.
    //
    //   mark       #FF6BA0 -> #6BB5FF   H 338.5->210.0  S 100.0  L 71.0  (unchanged S/L)
    //              #FF7FB0 -> #7FC2FF   H 337.0->208.6  S 100.0  L 74.9
    //   accentSoft #FFB8D4 -> #B8DEFF   H 336.3->207.9  S 100.0  L 86.1
    //              #7A3F58 -> #3F607A   H 334.6->206.4  S  31.9  L 36.3
    //   tintMark   #FFE0EC -> #E0F0FF   H 336.8->209.0  S 100.0  L 93.9
    //              #3A2530 -> #25333A   H 328.6->200.0  S  22.1  L 18.6
    //
    // WHY HUE 210 and not another blue: it is unambiguously blue rather than cyan or violet, and it is
    // the hue that keeps the most distance from everything already in play — 128 degrees from the
    // reference app's pink, 42 from the reference app's violet `#7B5BFF`, and 26 from this app's own
    // `mint`.
    //
    // THE ONE COLLISION THIS CREATED, and what was done about it: `infoBlue` (`#4285F4`, hue 217.4) now
    // sits 7 degrees from the brand, and `Pill.swift` used infoBlue / mint / mark as the three printer
    // tiers — so "Watch only" and the fallback tier would have read as the same colour. The watch tier
    // moved to `purple`. That is the only semantic colour this change touched.
    //
    // NOT CHANGED, deliberately: the per-printer tint palette in `PairingViewModel.colourChoices` still
    // offers `#FF6BA0`, and the mock fixtures still tint the U1 pink. A printer's colour belongs to the
    // customer, and a pink printer is not a branding decision.
    /// The brand mark's light hex as a STRING, because two places outside this file need the value and
    /// cannot have the `Color`. The widget extension duplicates it (it cannot import the design system into
    /// a widget) and the hub uses it as a printer's default colour. `BrandColourTests` pins this against
    /// the widget's copy so a future hue change cannot move one and leave the other behind — which is
    /// precisely what happened when the lock screen and Dynamic Island stayed purple after the app went
    /// blue.
    ///
    /// BRIGHTENED. The blue was the dullest colour in the family by OKLCH chroma (fill C .130 against the
    /// reference app pink .186). Fill #6BB5FF -> #3D9BFF (L .756/C .130 -> L .682/C .172). Same hue (about
    /// 210); chroma up, lightness down a little, which is what makes it read as vivid rather than washed
    /// out. Dark ink (`onMark` #1A1A1F) on the new fill is 6.05:1, so the ink stays dark and AA still
    /// passes.
    static let markLightHex = "#3D9BFF"
    static let markColour = AppColour(markLightHex, dark: "#52A9FF")
    static let mark = Color(markColour)
    /// The STRONG blue, for text, icons and glyphs that sit directly on a page (Apple's systemBlue,
    /// dark-mode value). 4.5:1 or better on the dark surfaces, 3.5:1 on the light ones: it passes AA
    /// for icons and large text (3:1) but NOT for small body text on white (3.65:1 < 4.5:1), so it is
    /// used for glyphs and large or bold labels, never for a paragraph. WHITE ON IT FAILS AA (3.65:1);
    /// nothing puts white on it, and the ink on the fill stays dark.
    static let markStrongHex = "#0A84FF"
    static let markStrong = Color(hex: markStrongHex)
    // THE REFERENCE APP'S FOUR PALE TIERS IN BLUE. Each is the reference app's pink tier at the same OKLCH lightness and chroma,
    // turned to this blue's hue (about 248); dark values are the reference app's dark tiers turned the same way. THE VIVID `mark`
    // IS NEVER BEHIND DARK WORDS OR A DARK ICON: those sit on `chip` (the shared design rules).
    //   tier         the reference app light  here light   the reference app dark  here dark chip/active  #FFC1D9      #B2D9FF
    //   #C95B86     #2B8BD9 accentSoft   #FFB8D4      #A6D4FF      #7A3F58     #295883 tint wash    #FFE0EC      #D9ECFF
    //   #3A2530     #1E2E3E input        #FFF8FA      #F6FBFF      #241A1F     #171E26
    /// THE CHIP TIER: top-bar buttons, primary buttons, a selected control, a number badge.
    static let chipColour = AppColour("#B2D9FF", dark: "#2B8BD9")
    static let chip = Color(chipColour)
    static let accentSoftColour = AppColour("#A6D4FF", dark: "#295883")
    static let accentSoft = Color(accentSoftColour)
    static let tintMarkColour = AppColour("#D9ECFF", dark: "#1E2E3E")
    static let tintMark = Color(tintMarkColour)
    /// The reference app `inputBg`: behind a text box.
    static let inputColour = AppColour("#F6FBFF", dark: "#171E26")
    static let onMarkColour = AppColour("#1A1A1F", dark: "#15151A")
    static let onMark = Color(onMarkColour)
    static let tabActive = mark
    static let tabInactive = Color.dynamic(light: "#707A8C", dark: "#8A8A93")

    // Surfaces
    static let bgColour = AppColour("#F5FBF7", dark: "#15151A")
    static let bg = Color(bgColour)
    static let surfaceColour = AppColour("#FFFFFF", dark: "#1E1E25")
    static let surface = Color(surfaceColour)
    static let chartSurface = Color.dynamic(light: "#F5F1ED", dark: "#22222A")
    static let borderColour = AppColour("#E5EEE8", dark: "#33333D")
    static let border = Color(borderColour)
    static let scrim = Color.black.opacity(0.45)

    // Text
    static let textColour = AppColour("#1A1A1F", dark: "#E8E8EC")
    static let text = Color(textColour)
    static let darkGrey = Color.dynamic(light: "#3A3A40", dark: "#C4C4CC")
    static let mutedColour = AppColour("#6E6E75", dark: "#8A8A93")
    static let muted = Color(mutedColour)

    // Signal
    static let mint = Color.dynamic(light: "#3DC8D2", dark: "#4FD8E2")
    static let tintMint = Color.dynamic(light: "#E8F8F3", dark: "#16302F")
    /// The red's light hex as a STRING, for the widget extension's progress ring on a failed print.
    /// `BrandColourTests` pins this against the widget's copy, `PrintActivityColour.failed`.
    static let dangerLightHex = "#E04848"
    static let dangerColour = AppColour(dangerLightHex, dark: "#FF6B6B")
    static let danger = Color(dangerColour)
    /// The amber's light hex as a STRING, for the same reason as `markLightHex`: the widget extension
    /// needs the value and cannot import the design system. The glanceable surfaces use it for a print
    /// that has STOPPED, as against one that is merely slow. `BrandColourTests` pins this against the
    /// widget's copy.
    static let warningLightHex = "#F2C433"
    static let warning = Color.dynamic(light: warningLightHex, dark: "#F2CF52")
    static let externalColour = AppColour("#F28C2E", dark: "#FF9E45")
    static let external = Color(externalColour)
    static let success = Color.dynamic(light: "#33B366", dark: "#4FD17E")
    static let info = Color.dynamic(light: "#3DC8D2", dark: "#4FD8E2")
    static let infoBlue = Color.dynamic(light: "#4285F4", dark: "#6BA2FF")
    static let purple = Color.dynamic(light: "#66236E", dark: "#C77FD0")

    // Design pass
    /// The flat track behind the segmented control.
    static let trackColour = AppColour("#E6ECE8", dark: "#2B2B33")
    /// A pale red wash behind a problem.
    static let dangerWashColour = AppColour("#FDECEC", dark: "#3A2224")
    /// A destructive button's fill: white words on it at 5.6:1 (white on `danger` would be 4.0:1).
    static let dangerStrong = Color(AppColour("#C62828"))
    /// A filament or object whose colour nobody told us.
    static let unknownFilamentHex = "#8A8A93"
    /// The colours a customer can give a printer when pairing it.
    static let printerColourChoices = [markLightHex, "#3DC8D2", "#4285F4", "#33B366", "#F2C433",
                                       "#F28C2E", "#E04848", "#66236E", "#FF6BA0"]
    /// Each printer maker's colour on the printer illustrations.
    static let makerColours: [String: String] = [
        "bambu lab": "#33B366", "bambu": "#33B366", "sovol": "#4285F4", "snapmaker": "#F2C433", "prusa": "#F28C2E",
        "creality": "#3DC8D2", "elegoo": "#9B59D0", "qidi": "#E04848", "voron": "#C95B86", "flashforge": "#6BA2FF",
        "anycubic": "#4FD8E2",
    ]

    /// PrinterPilot's look for Owlka Ltd's shared design system (AppDesign). `.appTheme(Theme.appTheme)` at the root.
    static let appTheme = AppTheme(brand: markColour, chip: chipColour, onBrand: onMarkColour, brandSoft: accentSoftColour,
                                   brandWash: tintMarkColour, input: inputColour, page: bgColour, surface: surfaceColour, border: borderColour, track: trackColour,
                                   text: textColour, muted: mutedColour, danger: dangerColour, dangerWash: dangerWashColour,
                                   attention: externalColour)

    // Shape
    // The redesign's washes and inks (mockups' style.css): pills, verdict line, button tiers, lock row.
    static let rdSecFill = Color.dynamic(light: "#EEF3F0", dark: "#2A2A32")
    static let rdWarnWash = Color.dynamic(light: "#FFF6D6", dark: "#3A3420")
    static let rdWarnInk = Color.dynamic(light: "#7A5A00", dark: "#F2CF52")
    static let rdWarnMark = Color.dynamic(light: "#E0A800", dark: "#F2C433")
    static let rdOkWash = Color.dynamic(light: "#E6F6EC", dark: "#1D3326")
    static let rdOkInk = Color.dynamic(light: "#1C7A43", dark: "#4FD17E")
    static let rdGreyWash = Color.dynamic(light: "#EEF1EF", dark: "#26262E")
    static let rdBlueInk = Color.dynamic(light: "#0B5CAD", dark: "#8CC4FF")
    static let rdLockWash = Color.dynamic(light: "#F1F4F2", dark: "#24242B")

    static let cardRadius: CGFloat = AppRadius.container
    static let pillRadius: CGFloat = 999
    static let pad: CGFloat = 16
}
