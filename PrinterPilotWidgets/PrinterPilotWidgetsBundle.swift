import SwiftUI
import WidgetKit

/// Two surfaces off one data layer: the running-print Live Activity (lock screen + Dynamic
/// Island) and the home-screen widget. Both read `PrintSnapshot`; the Live Activity gets it in the
/// activity's own payload, the widget reads it from the App Group board the app writes.
///
/// THE HOME-SCREEN WIDGET IS DELIBERATELY HELD OUT OF THIS BUNDLE, AND THE CODE IS FINISHED.
/// `PrintBoardWidget.swift` is complete, is still compiled into this target so it cannot rot, and
/// is tested (`PrintBoardTests`). It is not listed below for one reason: it is the only thing here
/// that needs the App Group, and no provisioning profile that GRANTS the App Group exists for
/// `com.owlkaltd.printerpilot.widgets`.
///
/// WHY THAT PROFILE CANNOT SIMPLY BE MADE. The App Store Connect API cannot assign an app group at
/// all: `/v1/appGroups` answers 404 ("the path provided does not match a defined resource type"),
/// and the capability it does create reads `{"capabilityType": "APP_GROUPS", "settings": null}`
/// with no route to populate it. Automatic signing WOULD assign it, but there is no Apple ID signed
/// into Xcode on the build machine (`scripts/build_and_upload.sh` documents the exact failure,
/// `No Account for Team YOURTEAMID`), so Xcode has nothing to ask Apple with.
///
/// IT IS OBTAINABLE BY SOME OTHER ROUTE, and the proof is installed on this machine:
/// the App Store profile carries `["group.com.owlkaltd.printerpilot"]` while the
/// API-made `PrinterPilot AppStore 2026-10` carries `[]`. So this is a one-line restoration the
/// moment a group-bearing widgets profile exists — add `PrintBoardWidget()` back, and put
/// `CODE_SIGN_ENTITLEMENTS` back on the target in `scripts/add_widget_target.rb`.
///
/// The LOCK SCREEN and DYNAMIC ISLAND need no app group whatsoever, which is why they ship now:
/// their data arrives in the activity payload and over APNs, never through a shared container.
@main
struct PrinterPilotWidgetsBundle: WidgetBundle {
    var body: some Widget {
        PrintLiveActivity()
    }
}
