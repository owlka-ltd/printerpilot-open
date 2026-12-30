import SwiftUI

struct NotificationSettingsView: View {
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var prefs: NotificationPrefs
    @EnvironmentObject private var store: HubStore

    var body: some View {
        ScrollView {
            VStack(spacing: 14) {
                Card {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("These switches say which alerts reach your phone.")
                            .font(.ppBody).foregroundStyle(Theme.darkGrey)
                        Text("Everything your printers say is kept in the bell either way, so turning one off hides the alert, never the record.")
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                }
                if let problem = prefs.syncProblem {
                    // A SWITCH THE MAC NEVER HEARD ABOUT SAYS SO (review B10), with the way to send it again.
                    Card {
                        VStack(alignment: .leading, spacing: 8) {
                            Text(problem).font(.ppCaption).foregroundStyle(Theme.danger)
                                .fixedSize(horizontal: false, vertical: true)
                            Button("Send to my Mac again") { prefs.syncNow() }
                                .ppSecondary()
                                .accessibilityIdentifier("notifySyncRetry")
                        }
                    }
                    .uiProbe("notifySyncProblem")
                }
                Card {
                    VStack(alignment: .leading, spacing: 14) {
                        SectionLabel("Tell me when")
                        ForEach(NotificationPrefs.Event.allCases, id: \.self) { e in
                            // TURNING ONE ON IS THE MOMENT WE ASK IOS FOR PERMISSION. It is
                            // the rule: permission is requested only when a person
                            // chooses an alert worth having. Turning one
                            // OFF asks nothing — she is choosing less, not more.
                            Toggle(isOn: Binding(get: { prefs.isOn(e) },
                                                 set: { on in
                                                     prefs.set(e, on)
                                                     guard on else { return }
                                                     Task { await NotificationAuthorizer.requestIfNeeded(settings: app.settings) }
                                                 })) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(e.title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                                    Text(e.detail).font(.ppCaption).foregroundStyle(Theme.muted)
                                }
                            }
                            .tint(Theme.mark)
                            .accessibilityIdentifier("notify-\(e.rawValue)")
                        }
                    }
                }
                let withCameras = store.printers.filter { !$0.cameras.isEmpty }
                if !withCameras.isEmpty {
                    Card {
                        VStack(alignment: .leading, spacing: 12) {
                            SectionLabel("Camera check: plate looks empty")
                            Text("While a print runs, the hub watches the camera and tells you if the plate suddenly looks empty, for example when the print has come off. It cannot spot every failure.")
                                .font(.ppCaption).foregroundStyle(Theme.muted)
                            ForEach(withCameras) { p in
                                Toggle(isOn: Binding(get: { prefs.isAICheckOn(p.id) },
                                                     set: { on in Task { await prefs.setAICheck(on, for: p.id) } })) {
                                    Text(p.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                                }
                                .tint(Theme.mark)
                                .accessibilityIdentifier("aiCheck-\(p.id)")
                            }
                            if let err = prefs.aiCheckError {
                                Text(err).font(.ppCaption).foregroundStyle(Theme.muted)
                                    .accessibilityIdentifier("aiCheckError")
                            }
                        }
                    }
                }
            }
            .padding(Theme.pad)
        }
        .task { await prefs.refreshFromHub() }
        .navigationTitle("Notifications")
        .navigationBarTitleDisplayMode(.inline)
    }
}
