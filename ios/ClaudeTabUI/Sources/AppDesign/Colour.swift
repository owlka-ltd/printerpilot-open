#if os(iOS)
import SwiftUI
import UIKit

// How an app's palette file (ClaudeTabCore `AppColour` values) becomes something SwiftUI and UIKit can draw: the light value
// in light mode, the dark value in dark mode, switching live with the phone.

public extension UIColor {
    convenience init(appHex hex: String) {
        var s = hex.trimmingCharacters(in: .whitespacesAndNewlines)
        if s.hasPrefix("#") { s.removeFirst() }
        var v: UInt64 = 0
        guard s.count == 6, Scanner(string: s).scanHexInt64(&v) else { self.init(white: 0.5, alpha: 1); return }
        self.init(red: CGFloat((v >> 16) & 0xFF) / 255, green: CGFloat((v >> 8) & 0xFF) / 255, blue: CGFloat(v & 0xFF) / 255, alpha: 1)
    }

    convenience init(_ c: AppColour) {
        self.init { $0.userInterfaceStyle == .dark ? UIColor(appHex: c.dark) : UIColor(appHex: c.light) }
    }
}

public extension Color {
    init(_ c: AppColour) { self.init(uiColor: UIColor(c)) }
}

public extension AppTheme {
    /// The top bar in this theme's colours: CHIP-tier buttons with dark ink.
    var chromeStyle: AppChromeStyle {
        AppChromeStyle(chipFill: Color(chip), chipInk: Color(onBrand), badgeFill: Color(danger), background: Color(page),
                       titleFont: .app(.screenTitle), titleInk: Color(text), subtitleFont: .app(.caption), subtitleInk: Color(muted))
    }

    /// Every control's colours: the selected segment and primary buttons on the chip tier, secondary buttons on the tint
    /// wash, quiet buttons on the neutral track. The vivid brand is none of them.
    var controls: AppControlColors {
        AppControlColors(fill: Color(chip), ink: Color(onBrand), track: Color(track), text: Color(text), wash: Color(brandWash))
    }
}

public extension View {
    /// Apply an app's theme at its root: the top bar's and the controls' colours, and the vivid brand as the tint (the
    /// selected bottom tab's icon and words, which sit on the bar, never on a fill). This is the one line an app needs;
    /// everything below reads it from the environment.
    func appTheme(_ theme: AppTheme) -> some View {
        self.environment(\.appChromeStyle, theme.chromeStyle)
            .environment(\.appControls, theme.controls)
            .tint(Color(theme.brand))
    }
}
#endif

#if os(iOS)
/// THE BOTTOM TAB BAR, the same in the apps that share it (the reference app has none; the other two keep theirs and they must
/// match each other). It is Apple's own iOS 26 glass bar; the shared parts are the words (Montserrat semibold 10) and the selected
/// colour (the brand, from `.appTheme`). Call once at launch.
public enum AppTabBar {
    @MainActor public static func install() {
        if let f = UIFont(name: AppTypeRole.button.fontName, size: 10) {
            UITabBarItem.appearance().setTitleTextAttributes([.font: f], for: .normal)
            UITabBarItem.appearance().setTitleTextAttributes([.font: f], for: .selected)
        }
    }
}
#endif
