import ClaudeTabUI
import SwiftUI

/// THE SAME TOP BAR ON EVERY TAB.
///
/// WHY THEY DIFFERED. The title was the system's inline title. iOS 26 left-aligns an inline title when
/// it has a subtitle and centres it when it does not, so Printers and Jobs (which have one) sat left and
/// Make (which has none while the Library is empty) sat in the middle. The alignment was a side effect
/// of whether there was a subtitle, which is why no tab "chose" it.
///
/// So the title and subtitle are now drawn by this bar, beside the mark, with ONE alignment
/// (`TabChrome.titleAlignment`) that does not depend on the subtitle. What is on the bar, left to right:
/// the mark, the title block, the bell, the gear. There is NO refresh button (every tab pulls down to
/// refresh) and NO add button (adding lives in the body of the screen it adds to).
enum TabChrome {
    /// ONE alignment for every tab's title block, LEADING, beside the mark.
    ///
    /// This was `.center` for a few hours and the user caught why that could not work: the centre slot gets only
    /// what the leading and trailing items leave, then centres within it, so the usable width is twice the
    /// SMALLER side's slack — and the trailing bell-and-gear capsule is wide. "Printers" was reduced to a
    /// scrolling sliver reading ":r". Leading, the title has everything between the mark and the icons. Change
    /// this one constant to move all three tabs together.
    static let titleAlignment: Alignment = .leading
    /// THE TITLE IS NEVER A TICKER. A tab name is three short fixed words we choose ourselves; there is
    /// nothing to scroll. A ticker is for text we do NOT control — a 60-character filename — and using
    /// one for our own chrome is how "Printers" ended up scrolling past in a 40-point gap.
    static let titleScrolls = false

    /// THE FLOOR under the subtitle ticker, in points. The bar has far more room than a tab name needs, and
    /// before this the subtitle inherited the TITLE's width -- so "Library" scrolled inside the width of the
    /// word "Make" while most of the bar sat empty (with a screenshot).
    ///
    /// A floor rather than a fixed width: the ticker takes more when the bar offers it, and never less than
    /// this. 190 points leaves the bell-and-gear capsule its room on the narrowest phone we support while
    /// giving a subtitle roughly three times what it used to get.
    static let subtitleMinWidth: CGFloat = 190
}

extension View {
    /// The shared bar: the one top bar (ClaudeTabUI `AppTopBar`, the same component another app and the chat use). Left to right:
    /// PrinterPilot's mark, the tab's title, then the bell and the gear as square chips in PrinterPilot blue. Still no refresh button
    /// (pull down) and no add button (it lives in the screen it adds to).
    ///
    /// `subtitle` is the live line under the title ("1 needs you", "Everything done by 18:40"); empty draws nothing.
    func ppTabToolbar(title: String,
                      subtitle: String = "",
                      alertCount: Int,
                      onAlerts: @escaping () -> Void,
                      onSettings: @escaping () -> Void) -> some View {
        self
            .appTopBar(title: title, subtitle: subtitle.isEmpty ? nil : subtitle, items: PPTopBar.items(alertCount: alertCount, onAlerts: onAlerts, onSettings: onSettings)) {
                PPTopBar.Mark()
            }
            .environment(\.appChromeStyle, PPTopBar.style)
    }
}

extension View {
    /// The same bar on a sheet: the logo one button tall, the sheet's title, squared chips at the right. Replaces the
    /// system bar's round glass X so a sheet and a tab look like one app.
    func ppSheetBar(_ title: String, _ items: [AppTopBarItem]) -> some View {
        self.appTopBar(title: title, items: items, compactMark: true) { PPTopBar.Mark() }
            .environment(\.appChromeStyle, PPTopBar.style)
    }
}

/// PrinterPilot's colours, mark and chips for the shared top bar.
enum PPTopBar {
    // SOLID, NOT A WASH (the top-bar buttons were too faint). The chip is the full brand fill with dark ink: #1A1A1F on #3D9BFF is
    // 6.05:1 (AA), and the shared LitFace keeps its faint lit top edge. `onMark`, not `Theme.text`, because the latter turns light
    // in dark mode and would put pale ink on a bright fill.
    @MainActor static let style = Theme.appTheme.chromeStyle

    /// The bell (with the unread count) and the gear. Their ids are the ones every UI test already uses.
    static func items(alertCount: Int, onAlerts: @escaping () -> Void, onSettings: @escaping () -> Void) -> [AppTopBarItem] {
        [AppTopBarItem(id: "alerts", systemImage: "bell", label: "Alerts", badge: alertCount, accessibilityId: "alertsButton",
                       action: onAlerts),
         AppTopBarItem(id: "settings", systemImage: "gearshape", label: "Settings", accessibilityId: "settingsButton",
                       action: onSettings)]
    }

    /// PrinterPilot's logo: the mark BARE (no tile) in the one blue, as the reference app shows its owl and another app
    /// its house. The pale tile it used to sit on read as a faint smudge and left the mark weaker than the two blue
    /// buttons beside it.
    struct Mark: View {
        var body: some View {
            Image("PrinterMark").resizable().renderingMode(.template).scaledToFit().foregroundStyle(Theme.mark)
                .accessibilityIdentifier("topbar.logo")
        }
    }

    /// The shared controls (segmented control) in PrinterPilot's blue.
    @MainActor static let controls = Theme.appTheme.controls
}
