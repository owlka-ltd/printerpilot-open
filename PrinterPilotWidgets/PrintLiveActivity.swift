import ActivityKit
import SwiftUI
import WidgetKit

/// THE RUNNING PRINTS, ON THE LOCK SCREEN AND IN THE DYNAMIC ISLAND.
///
/// WIRING ONLY. Every pixel is drawn by a plain `View` in `PrintSurfaceViews.swift`, because a
/// `DynamicIsland` builder cannot be rendered outside a widget extension and anything written
/// inside one is therefore untestable by construction. This file decides which view goes in which
/// region and nothing else.
///
/// ONE ACTIVITY CARRIES EVERY RUNNING PRINT (`PrintActivityShape.current` is `.fleet`). The reason is
/// written out where that constant is declared and it is not a preference: **iOS draws the compact
/// presentation only when exactly ONE Live Activity is active**, and shows two `minimal` pills
/// otherwise. With one activity per print the user's three prints could never produce a compact leading
/// or trailing view at all, and a third print could not be reached from the Island by any route. That is
/// what he reported.
///
/// FOUR STATES, as iOS requires: the lock-screen card, the Island expanded, the Island compact
/// pair, and `minimal` — which the system now only reaches if some OTHER app is also running an
/// activity, so it carries the percentage rather than a logo.
struct PrintLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: PrintActivityAttributes.self) { context in
            LockScreenCard(prints: context.state.prints,
                           now: context.state.updatedAt,
                           runningCount: context.state.runningCount,
                           stale: context.isStale)
                .activityBackgroundTint(Color.black.opacity(0.55))
                .activitySystemActionForegroundColor(.white)
                .widgetURL(tapTarget(context.state))
        } dynamicIsland: { context in
            island(context)
        }
    }

    /// A tap goes to the printer when there is one print, and to the app otherwise — a fleet tile
    /// has no single printer to mean.
    private func tapTarget(_ state: PrintActivityAttributes.ContentState) -> URL? {
        guard state.prints.count == 1, let one = state.first else { return nil }
        return PrintActivityLink.url(printerId: one.printerId)
    }

    private func island(_ context: ActivityViewContext<PrintActivityAttributes>) -> DynamicIsland {
        let state = context.state
        return DynamicIsland {
            // No leading or trailing expanded region on purpose. The bottom region spans the full
            // width, and a header above a list of printers would spend a row repeating what the
            // rows already say.
            DynamicIslandExpandedRegion(.bottom) {
                IslandExpandedRows(prints: state.prints, now: state.updatedAt,
                                   runningCount: state.runningCount)
            }
        } compactLeading: {
            IslandCompactLeading(prints: state.prints, printerCount: state.printerCount,
                                 runningCount: state.runningCount)
        } compactTrailing: {
            IslandCompactTrailing(prints: state.prints)
        } minimal: {
            Text(PrintSurfaceText.islandLead(state.prints).map { PrintActivityText.percent($0.progress) } ?? "--")
                .font(.system(size: PrintIslandMetrics.compactFontSize, weight: .semibold))
                .monospacedDigit()
                .foregroundStyle(PrintActivityColour.fleetStatus(state.prints))
        }
        .widgetURL(tapTarget(state))
        .keylineTint(PrintActivityColour.fleetStatus(state.prints))
    }
}
