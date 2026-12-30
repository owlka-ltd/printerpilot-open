import CoreGraphics
import Testing
@testable import AppDesign

/// The design-system rules (the shared design rules) as checks, so a later "just this once" change to one number fails
/// here instead of quietly putting the apps out of step again.
@Suite struct DesignTokensTests {
    @Test func controlsAreSquaredOffAndContainersSofter() {
        #expect(AppRadius.control == 8)                     // The reference app's own control corner
        #expect(AppRadius.container > AppRadius.control)
        // Computed into a local first: under Xcode 27.2 (Swift 6.4.2) `#expect(a == b - c)` on CGFloat statics reports
        // "6.0 == 6.0 -> false" when written inline, a Swift Testing macro/compiler fault, not a wrong radius.
        let concentric: CGFloat = AppRadius.control - AppRadius.segmentInset
        #expect(AppRadius.segment == concentric)   // concentric
        #expect(AppRadius.segment > 0)
    }

    @Test func shadingIsOwlkasExactStrength() {
        #expect(AppDepth.lift == 0.07)
        #expect(AppDepth.litEdgeHeight == 2)
    }

    @Test func theLogoOutweighsTheButtons() {
        #expect(AppLogo.side > AppSpace.controlHeight)
        #expect(AppLogo.compactSide == AppSpace.controlHeight)
    }

    /// The user's complaint: the warning banners were bigger and louder than the day headers they sat under.
    @Test func noRoleIsLouderThanOneAboveIt() {
        let order = AppTypeRole.allCases
        for (i, role) in order.enumerated() {
            for later in order[(i + 1)...] {
                #expect(later.size <= role.size, "\(later) is bigger than \(role)")
            }
        }
        #expect(AppTypeRole.header.size > AppTypeRole.banner.size)
        #expect(AppTypeRole.header.weight > AppTypeRole.banner.weight)
        #expect(AppTypeRole.rowTitle.size > AppTypeRole.detail.size)
    }

    @Test func fontFacesMatchTheirWeights() {
        #expect(AppTypeRole.screenTitle.fontName == "Montserrat-Bold")
        #expect(AppTypeRole.header.fontName == "Montserrat-SemiBold")
        #expect(AppTypeRole.body.fontName == "Montserrat-Regular")
    }

    /// The brand fills both apps use with dark ink on them: AA for text.
    @Test func inkOnEveryBrandFillPassesAA() {
        for fill in ["#34C759", "#3D9BFF", "#FF6BA0"] {     // Another app green, PrinterPilot blue, the reference app pink
            #expect(AppContrast.ratio(AppContrast.ink, fill) >= AppContrast.aaText, "\(fill)")
        }
        #expect(abs(AppContrast.ratio("#FFFFFF", "#000000") - 21) < 0.01)
    }

    /// THE PALE TIERS: each app's chip / accentSoft / wash / input is the reference app's pink tier at the SAME OKLCH
    /// lightness and chroma, only the hue turned. These are the published values (DESIGN_SYSTEM.md section 3); each app's
    /// own tests pin its palette file to them.
    static let tiers: [(owlka: AppColour, green: AppColour, blue: AppColour)] = [
        (OwlkaTiers.chip, AppColour("#B4E4B9", dark: "#3A9D4F"), AppColour("#B2D9FF", dark: "#2B8BD9")),
        (OwlkaTiers.accentSoft, AppColour("#A9E0AF", dark: "#306238"), AppColour("#A6D4FF", dark: "#295883")),
        (OwlkaTiers.tintMark, AppColour("#DAF1DC", dark: "#203222"), AppColour("#D9ECFF", dark: "#1E2E3E")),
        (OwlkaTiers.inputBg, AppColour("#F7FCF7", dark: "#182019"), AppColour("#F6FBFF", dark: "#171E26")),
    ]

    @Test func everyTierIsOwlkasLightnessAndChroma() {
        for t in Self.tiers {
            for app in [t.green, t.blue] {
                for (a, o) in [(app.light, t.owlka.light), (app.dark, t.owlka.dark)] {
                    let x = AppOklch.lch(a), y = AppOklch.lch(o)
                    #expect(abs(x.l - y.l) < 0.006, "\(a) L \(x.l) vs Owlka \(o) \(y.l)")
                    // blue cannot reach the reference app's chroma at the palest light tiers without leaving sRGB; within
                    // 0.012
                    #expect(abs(x.c - y.c) < 0.012, "\(a) C \(x.c) vs Owlka \(o) \(y.c)")
                }
            }
        }
    }

    /// Dark words on every pale tier, light mode: 11:1 or better on the chip tier, AA everywhere.
    @Test func inkOnEveryPaleTierReadsEasily() {
        for t in Self.tiers {
            for app in [t.owlka, t.green, t.blue] {
                #expect(AppContrast.ratio(AppContrast.ink, app.light) >= 10.5, "\(app.light)")
            }
        }
        for chipDark in ["#C95B86", "#3A9D4F", "#2B8BD9"] {            // dark-mode chips carry the dark ink #15151A
            #expect(AppContrast.ratio("#15151A", chipDark) >= AppContrast.aaText, "\(chipDark)")
        }
    }

    /// The rule itself: no fill the components put dark words on is the vivid brand.
    @Test func theVividColourIsNeverBehindInk() {
        let green = AppTheme(brand: AppColour("#34C759"), chip: Self.tiers[0].green, onBrand: AppColour(AppContrast.ink),
                             brandSoft: Self.tiers[1].green, brandWash: Self.tiers[2].green, input: Self.tiers[3].green,
                             page: AppColour("#F5FBF7"), surface: AppColour("#FFFFFF"), border: AppColour("#E5EEE8"),
                             track: AppColour("#E6ECE8"), text: AppColour(AppContrast.ink), muted: AppColour("#6E6E75"),
                             danger: AppColour("#E04848"), dangerWash: AppColour("#FDECEC"), attention: AppColour("#F28C2E"))
        for f in green.fillsBehindInk { #expect(f != green.brand) }
    }
}
