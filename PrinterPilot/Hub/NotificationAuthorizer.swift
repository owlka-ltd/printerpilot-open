import Foundation
import UIKit
import UserNotifications

/// WHEN WE ASK FOR PERMISSION TO NOTIFY.
///
/// It used to be asked in `didFinishLaunching`, on a cold first launch, before the customer had
/// paired a printer or seen anything work. Permission is requested only when a person
/// chooses an alert worth having.
///
/// So there are exactly two moments, and both are the customer reaching for the feature:
///
/// * she turns ON one of the switches in Settings > Notifications — literally choosing an alert
///   worth having;
/// * she opens the bell for the first time and the app has something to tell her.
///
/// iOS only ever shows the system prompt once, so asking at the WRONG moment is not a cosmetic
/// problem: a decline on launch day is a decline for good, changeable only in iOS Settings.
@MainActor
enum NotificationAuthorizer {
    /// Ask, if iOS has not already been asked. Returns whether we are authorised afterwards.
    /// Registering for APNs follows a grant, so a hub that learns to send pushes finds a token
    /// waiting.
    /// `onGrant` is injectable so a unit test can watch this logic without a real
    /// `registerForRemoteNotifications()` reaching Apple from a test run.
    @discardableResult
    static func requestIfNeeded(centre: LocalNotificationCentre = UNUserNotificationCenter.current(),
                                settings: HubSettings? = nil,
                                onGrant: (() -> Void)? = nil) async -> Bool {
        let grantAction = onGrant ?? { registerForPush(settings: settings) }
        switch await centre.authorizationStatus() {
        case .authorized, .provisional, .ephemeral:
            grantAction()
            return true
        case .denied:
            // Asking again does nothing but cost a round trip; iOS will not re-prompt.
            return false
        case .notDetermined:
            let granted = await centre.requestAuthorization()
            if granted { grantAction() }
            return granted
        @unknown default:
            return false
        }
    }

    /// The hub sends pushes now (`hub/printerpilot_hub/push.py`), and this is what puts the token
    /// where it can find it: `POST /register-device`. It was previously a no-op in practice,
    /// because nothing on the hub could send.
    private static func registerForPush(settings: HubSettings?) {
        UIApplication.shared.registerForRemoteNotifications()
        if let settings { PushRegistrar.registerIfPossible(settings: settings) }
    }
}
