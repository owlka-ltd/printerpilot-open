import ClaudeTabUI
import SwiftUI
import UIKit
import UserNotifications

@main
struct PrinterPilotApp: App {
    @StateObject private var model = AppModel()
    @StateObject private var appearance = AppearancePrefs()
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate

    init() {
        #if DEBUG
        // UI tests only, and FIRST, before anything can build a URLSession or a web view: nothing leaves this Mac.
        UITestNetworkFence.startIfAsked()
        #endif
        // Montserrat for navigation titles. Only text attributes are set: nothing touches
        // the bars' backgrounds, so iOS 26 Liquid Glass stays intact.
        if let large = UIFont(name: "Montserrat-Bold", size: 32), let inline = UIFont(name: "Montserrat-SemiBold", size: 17) {
            UINavigationBar.appearance().largeTitleTextAttributes = [.font: large]
            UINavigationBar.appearance().titleTextAttributes = [.font: inline]
        }
        AppTabBar.install()        // the bottom bar's words match another app's (shared AppDesign)
    }

    var body: some Scene {
        WindowGroup {
            // Light, dark and text size come from Settings (`AppearancePrefs`); the default follows the phone.
            AppearanceRoot(prefs: appearance) {
                RootView()
                    .environmentObject(model)
                    .environmentObject(model.store)
                    .environmentObject(model.prefs)
                    .environmentObject(model.arrivals)
                    .environmentObject(model.queue)
                    .environmentObject(model.lists)
                    .environmentObject(model.alertsRead)
                    .environmentObject(appearance)
                    .onAppear {
                        AppDelegate.settings = model.settings
                        AppDelegate.prefs = model.prefs
                        AppDelegate.app = model
                        AppDelegate.onPushToken = { [weak model] in Task { @MainActor in model?.pushTokenChanged() } }
                        model.pushTokenChanged()      // a token saved on an earlier launch may never have reached the hub
                    }
            }
        }
    }
}

/// Handles APNs registration. The token is posted to the CONFIGURED HUB (Settings), not to a
/// separately-stored host: the old app read a `serverHost` key that nothing ever wrote.
final class AppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    /// Set by the app once it has built its settings; falls back to a fresh read of the same store.
    nonisolated(unsafe) static var settings: HubSettings = HubSettings()
    nonisolated(unsafe) static var prefs: NotificationPrefs?
    /// Set once the app's model exists, so a notification tap can route into it. A tap that arrived first (the app was
    /// not running and the tap launched it, so iOS may hand the tap over before the first screen is up) is handled now.
    @MainActor static weak var app: AppModel? { didSet { if let app { NotificationTap.appReady(app) } } }
    /// Set by the app: tells the model a push token arrived, so it registers over whichever road is in use.
    nonisolated(unsafe) static var onPushToken: (() -> Void)?

    /// PORTRAIT EVERYWHERE EXCEPT THE SCREENS THAT CAN BE DRAWN SIDEWAYS (the full-screen picture viewer, the 3D viewer, the camera
    /// screen, the expanded skip map), which register with `OrientationPolicy`. No layout that was never built for landscape may be
    /// shown in it.
    func application(_ application: UIApplication, supportedInterfaceOrientationsFor window: UIWindow?) -> UIInterfaceOrientationMask {
        MainActor.assumeIsolated { OrientationPolicy.mask }
    }

    /// PERMISSION IS NOT ASKED FOR HERE ANY MORE.
    ///
    /// This used to call `requestAuthorization` on a cold first launch, before the customer had
    /// paired a printer or seen anything work — and iOS shows that prompt exactly once, so a
    /// decline on launch day is a decline for good. Permission is requested only when a person chooses
    /// an alert worth having.
    /// It is now asked by `NotificationAuthorizer`, from the two places that are her choosing it:
    /// turning on a switch in Settings > Notifications, and opening a bell that has something in it.
    ///
    /// Registering for APNs moved with it. A phone already authorised from a previous launch
    /// re-registers below, because the token can change and nothing else would notice.
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        // The card's buttons on the notification itself (redesign phone-18; categories stamped by the hub).
        NotificationActions.register()
        // The Live Activity's Pause / Resume / Stop… buttons run here, through the same path as the notification's buttons.
        PrintActivityIntents.handler = { route in
            await NotificationActions.perform(action: route.notificationAction, info: ["printer_id": route.printerId], app: Self.app)
        }
        // Crash reporting, FIRST, because the crash it is here to explain happened on the PREVIOUS run and
        // MetricKit is already holding the report. Everything it does is off the main thread and every failure
        // inside it is swallowed by design (see `CrashReporter`), so this cannot delay or break a launch.
        CrashReporter.shared.start()
        #if DEBUG
        // The main-thread stall watchdog, only when a test asked for it (`PP_STALL_LOG`). See `MainThreadWatchdog`.
        StallLog.startIfAsked()
        // UI TESTS ONLY: `PP_TEST_COLD_CHAT_TAP=<thread id>` is a reply-ready push tapped while the app was not running, handed
        // over HERE, before any screen exists, as the earliest a cold-launch tap can arrive (`ChatPushTapUITests`).
        if ProcessInfo.processInfo.arguments.contains("--uitesting"),
           let thread = ProcessInfo.processInfo.environment["PP_TEST_COLD_CHAT_TAP"] {
            MainActor.assumeIsolated {
                NotificationTap.handle(["event": "chat_reply", "thread_id": thread], app: Self.app)
            }
        }
        #endif
        Task { @MainActor in
            if await UNUserNotificationCenter.current().authorizationStatus() == .authorized {
                UIApplication.shared.registerForRemoteNotifications()
            }
        }
        return true
    }

    /// Another go at delivering any held crash report. Needed because the commonest reason one is held is that
    /// the phone was not paired, or the Mac was asleep, when the app last launched — and pairing or waking the
    /// Mac does not relaunch the app. Without this, a held report waits for the next cold start.
    func applicationDidBecomeActive(_ application: UIApplication) {
        Task.detached(priority: .utility) { await CrashReporter.shared.flush() }
    }

    /// A tap on one of our notifications. The payload carries the printer, so it opens that
    /// printer's page rather than dumping the customer on whatever tab was last open.
    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                didReceive response: UNNotificationResponse) async {
        let info = response.notification.request.content.userInfo
        let action = response.actionIdentifier
        // A button on the notification does what the card's button does (`NotificationActions`); a plain tap opens the thing
        // the notification is about, as before. A devd push (`thread_id`) opens its conversation in Chat.
        if action != UNNotificationDefaultActionIdentifier && action != UNNotificationDismissActionIdentifier {
            await NotificationActions.perform(action: action, info: info, app: Self.app)
        } else {
            await MainActor.run { NotificationTap.handle(info, app: Self.app) }
        }
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        let token = deviceToken.map { String(format: "%02x", $0) }.joined()
        UserDefaults.standard.set(token, forKey: PushRegistrar.tokenKey)
        if let notify = Self.onPushToken { notify() } else { PushRegistrar.registerIfPossible(settings: Self.settings) }
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        print("PrinterPilot APNs registration failed: \(error)")
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        #if DEBUG
        // UI TESTS ONLY: no banner over the app under test. The alert sweep's fake printers raise alerts all through a run,
        // the app announces them, and XCUITest stops before EVERY tap and swipe while a banner is up, waiting up to 15 s for
        // it to go ("Default interruption handler waiting for banner notification to expire"): 196 waits in one iPhone sweep
        // shard. The notification is still delivered to Notification Centre; only the banner over the app is dropped. A test
        // that wants the banner itself launches with PP_TEST_SHOW_BANNERS=1.
        if ProcessInfo.processInfo.arguments.contains("--uitesting"),
           ProcessInfo.processInfo.environment["PP_TEST_SHOW_BANNERS"] != "1" {
            completionHandler([])
            return
        }
        #endif
        // The same switches as the hub's, for a push that lands while the app is open.
        let info = notification.request.content.userInfo
        let show = MainActor.assumeIsolated { Self.prefs?.shouldPresent(userInfo: info) ?? true }
        completionHandler(show ? [.banner, .sound] : [])
    }
}
