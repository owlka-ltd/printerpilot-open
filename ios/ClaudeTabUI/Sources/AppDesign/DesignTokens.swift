import Foundation
#if canImport(CoreGraphics)
import CoreGraphics
#endif

// ONE DESIGN SYSTEM FOR THE APPS THAT SHARE IT: corners, shading and the logo are the same everywhere. These are the numbers behind them.
// They live in ClaudeTabCore (no UIKit) so `swift test` on a Mac can pin them; the SwiftUI pieces that draw with them are
// ClaudeTabUI/DesignSystem.swift. Each app keeps its own colours (another app green, PrinterPilot blue); every SHAPE, SHADE, SIZE
// and GAP below is shared.

/// Corners by ROLE, never by taste. The reference app's own controls are 8 (tab pills, Mac pill, composer) and 9 (icon
/// chips), so a control is 8; a container is the larger, softer corner iOS 26 gives its own grouped lists.
public enum AppRadius {
    /// Cards, standalone banners, list sections: anything that HOLDS content.
    public static let container: CGFloat = 20
    /// Anything you TAP: filter chips, the segmented control, buttons, text boxes. "Squared off" (the owner). The reference app's
    /// tabs and pills.
    public static let control: CGFloat = 8
    /// A top-bar icon button: the reference app's own chip corner (`OwlkaLitFace(cornerRadius: 9)`).
    public static let topBarButton: CGFloat = 9
    /// The selected segment sits inside its control with this gap all round...
    public static let segmentInset: CGFloat = 2
    /// ...so its corner is the control's corner minus the gap, which keeps the two curves parallel (Apple's concentric rule).
    public static var segment: CGFloat { control - segmentInset }
    // Tags (not tappable: who an item is for, a printer's state) are CAPSULES, so a round end always means "a label" and a
    // squared corner always means "a button". Sheets use Apple's own sheet corner, untouched.
}

/// Shading. Three levels and no others: FLAT (the page, cards, banners, tags), RAISED (what you tap: an opaque fill with a
/// faint lit top edge, the reference app's `OwlkaLitFace` at the reference app's own strength) and GLASS (only Apple's
/// bars, sheets, and controls that float over a camera picture or a 3D model). No drop shadows anywhere.
public enum AppDepth {
    /// Peak white at the very top of a raised control.
    public static let lift: Double = 0.07
    /// How deep that lit edge runs.
    public static let litEdgeHeight: CGFloat = 2
}

/// Spacing: one left margin for everything, so the logo, the filters and the cards all start on the same line.
public enum AppSpace {
    public static let margin: CGFloat = 16
    public static let cardPadding: CGFloat = 16
    /// Between controls in a row.
    public static let controlGap: CGFloat = 10
    /// The top bar's own side padding: the reference app's header (12). The content below sits on
    /// `margin`.
    public static let topBarSide: CGFloat = 12
    /// A top-bar button.
    public static let controlHeight: CGFloat = 36
    /// Apple's minimum tap target, for buttons outside the top bar.
    public static let minTap: CGFloat = 44
}

/// The logo: the app's own mark, bare (no tile), in the app's colour, top-left on the margin.
public enum AppLogo {
    /// On a main screen: the reference app's owl size, well over a top-bar button, so the logo is the first thing the eye lands
    /// on.
    public static let side: CGFloat = 63
    /// Beside a title on a sheet or a pushed screen, where the title is the thing to read: one button tall.
    public static let compactSide: CGFloat = 36
}

/// The type scale by role (Montserrat, scaling with the phone's text size). Ordered loudest first; a role lower down is
/// never bigger or heavier than one above it, so a warning can no longer out-shout the day it belongs to.
public enum AppTypeRole: String, CaseIterable, Sendable {
    /// A sheet's or pushed screen's title.
    case screenTitle
    /// A day, or a group of cards ("Saturday 31 Oct", "Printers").
    case header
    /// What a row IS ("Swimming", "Benchy").
    case rowTitle
    /// A button's words.
    case button
    /// A paragraph.
    case body
    /// A banner across a day or a screen (holiday, away, alarms off). Quieter than the header it sits under.
    case banner
    /// The second line of a row: time, place, who drives.
    case detail
    /// The words in a tag.
    case tag
    /// Small print.
    case caption

    public var size: CGFloat {
        switch self {
        case .screenTitle: 22
        case .header: 17
        case .rowTitle, .button: 16
        case .body: 15
        case .banner: 14
        case .detail, .tag: 13
        case .caption: 12
        }
    }

    /// 400 regular, 500 medium, 600 semibold, 700 bold.
    public var weight: Int {
        switch self {
        case .screenTitle: 700
        case .header, .button, .tag: 600
        case .rowTitle, .banner, .caption: 500
        case .body, .detail: 400
        }
    }

    /// The bundled Montserrat face for this role.
    public var fontName: String {
        switch weight {
        case 700: "Montserrat-Bold"
        case 600: "Montserrat-SemiBold"
        case 500: "Montserrat-Medium"
        default: "Montserrat-Regular"
        }
    }
}

/// WCAG 2 contrast, so every colour pairing in the system is checked rather than eyeballed.
public enum AppContrast {
    public static func rgb(_ hex: String) -> (Double, Double, Double) {
        var s = hex.trimmingCharacters(in: .whitespaces)
        if s.hasPrefix("#") { s.removeFirst() }
        let v = UInt64(s, radix: 16) ?? 0
        return (Double((v >> 16) & 0xFF) / 255, Double((v >> 8) & 0xFF) / 255, Double(v & 0xFF) / 255)
    }

    public static func luminance(_ hex: String) -> Double {
        func lin(_ c: Double) -> Double { c <= 0.03928 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4) }
        let (r, g, b) = rgb(hex)
        return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
    }

    public static func ratio(_ a: String, _ b: String) -> Double {
        let la = luminance(a), lb = luminance(b)
        return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)
    }

    /// The dark ink every app puts on its brand fill and on tags.
    public static let ink = "#1A1A1F"
    /// AA for ordinary text.
    public static let aaText = 4.5
}

/// ONE COLOUR, LIGHT AND DARK, as hex. Every app keeps ALL of its colours as `AppColour` values in ONE file, so changing a
/// colour is a one-line edit there. Each app's colour-lint test fails if a hex colour is written anywhere else.
public struct AppColour: Sendable, Equatable {
    public let light: String
    public let dark: String
    /// `dark` defaults to `light` (a colour that is the same in both, e.g. a child's tag tint, which always carries dark ink).
    public init(_ light: String, dark: String? = nil) { self.light = light; self.dark = dark ?? light }
}

/// AN APP'S WHOLE LOOK IN ONE VALUE. A new app adopts the design system with one file that builds an `AppTheme` from its own
/// `AppColour`s, and one line at its root: `.appTheme(MyPalette.theme)`. Everything else (corners, shading, type, spacing,
/// components) is shared and needs nothing from the app.
///
/// THE REFERENCE APP'S TIERS. Each app has ONE vivid colour and FOUR pale tiers, each tier the reference app's own pink at the same
/// OKLCH lightness and chroma in the app's hue (`AppTiers`; the shared design rules). THE VIVID COLOUR IS NEVER BEHIND DARK WORDS OR A
/// DARK ICON: every control the design system draws fills from `chip`, `brandWash` or `track`, never from `brand`.
public struct AppTheme: Sendable {
    /// THE VIVID COLOUR: the logo, the selected bottom-tab tint, small status glyphs, switches. Never a fill behind dark
    /// words or icons.
    public var brand: AppColour
    /// THE CHIP TIER: top-bar buttons, the selected segment, primary buttons, any control with dark words or a dark icon
    /// on it.
    public var chip: AppColour
    /// Ink on the chip tier (dark).
    public var onBrand: AppColour
    /// The reference app `accentSoft`.
    public var brandSoft: AppColour
    /// The reference app `tintMark`: the palest wash; a secondary button's fill.
    public var brandWash: AppColour
    /// The reference app `inputBg`: behind a text box.
    public var input: AppColour
    public var page: AppColour
    public var surface: AppColour
    public var border: AppColour
    /// The flat neutral track behind unselected segments, and the quiet button's fill.
    public var track: AppColour
    public var text: AppColour
    public var muted: AppColour
    public var danger: AppColour
    public var dangerWash: AppColour
    public var attention: AppColour

    public init(brand: AppColour, chip: AppColour, onBrand: AppColour, brandSoft: AppColour, brandWash: AppColour,
                input: AppColour, page: AppColour, surface: AppColour, border: AppColour, track: AppColour, text: AppColour,
                muted: AppColour, danger: AppColour, dangerWash: AppColour, attention: AppColour) {
        self.brand = brand; self.chip = chip; self.onBrand = onBrand; self.brandSoft = brandSoft; self.brandWash = brandWash
        self.input = input; self.page = page; self.surface = surface; self.border = border; self.track = track
        self.text = text; self.muted = muted; self.danger = danger; self.dangerWash = dangerWash; self.attention = attention
    }

    /// Every fill the shared components draw dark words or icons on, so a test can check none of them is the vivid colour.
    public var fillsBehindInk: [AppColour] { [chip, brandSoft, brandWash, track] }
}

/// THE REFERENCE APP'S PALE TIERS, as the reference app ships them (Owlka/OwlkaTheme.swift, P01 light + dark). Each
/// app's tiers are these at the same OKLCH lightness and chroma in its own hue; `swift test` checks that
/// (AppDesignTests).
public enum OwlkaTiers {
    public static let mark = AppColour("#FF6BA0", dark: "#FF7FB0")
    public static let chip = AppColour("#FFC1D9", dark: "#C95B86")
    public static let accentSoft = AppColour("#FFB8D4", dark: "#7A3F58")
    public static let tintMark = AppColour("#FFE0EC", dark: "#3A2530")
    public static let inputBg = AppColour("#FFF8FA", dark: "#241A1F")
}

/// OKLCH (Björn Ottosson's Oklab in polar form), so a tier is checked by its lightness and chroma rather than eyeballed.
public enum AppOklch {
    public static func lch(_ hex: String) -> (l: Double, c: Double, h: Double) {
        func lin(_ c: Double) -> Double { c <= 0.04045 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4) }
        let (r0, g0, b0) = AppContrast.rgb(hex)
        let r = lin(r0), g = lin(g0), b = lin(b0)
        let l = cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
        let m = cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
        let s = cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
        let L = 0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s
        let A = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s
        let B = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s
        var h = atan2(B, A) * 180 / .pi
        if h < 0 { h += 360 }
        return (L, (A * A + B * B).squareRoot(), h)
    }
}
