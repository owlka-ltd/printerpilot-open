import ClaudeTabUI
import SwiftUI

/// Full-screen camera. ONE view: the timeline's right-hand edge is now (the live stream) and
/// everything to its left is the recording. There is no Live/Playback switch.
/// WHICH CAMERA THE SCREEN SHOWS (the hub's "Additional cameras"). A printer with one camera has no switcher and
/// behaves exactly as before; with more than one, a segmented control labelled with each camera's name picks the view.
/// Pure, so the rule is testable without a view.
enum CameraSwitcherLogic {
    /// One button per camera, only when there is a choice.
    static func showsSwitcher(cameras: [Printer.Camera]) -> Bool { cameras.count > 1 }

    /// The camera for a chosen id. Nothing chosen, or an id no longer in the list, falls back to `fallback`
    /// (the camera the screen was opened on, which is `cameras[0]` unless someone opened an extra directly).
    static func selected(in cameras: [Printer.Camera], id: String?, fallback: Printer.Camera) -> Printer.Camera {
        if let id, let c = cameras.first(where: { $0.id == id }) { return c }
        return cameras.first(where: { $0.id == fallback.id }) ?? fallback
    }

    /// The recording and its timeline belong to the printer's own camera (`cameras[0]`); the hub never records an extra.
    static func hasRecording(_ camera: Printer.Camera, in cameras: [Printer.Camera]) -> Bool {
        camera.extra != true
    }
}

struct CameraFullScreenView: View {
    let printer: Printer
    let camera: Printer.Camera
    var jobId: String? = nil
    var openAtProblem = false

    @Environment(\.dismiss) private var dismiss
    @EnvironmentObject private var store: HubStore
    @State private var closeWatch = CloseTapWatch()
    @State private var chosenCameraId: String?

    init(printer: Printer, camera: Printer.Camera, jobId: String? = nil, openAtProblem: Bool = false) {
        self.printer = printer
        self.camera = camera
        self.jobId = jobId
        self.openAtProblem = openAtProblem
    }

    private var shown: Printer.Camera { CameraSwitcherLogic.selected(in: current.cameras, id: chosenCameraId, fallback: camera) }

    /// The freshest copy of the printer, so the layer badge keeps moving while the screen is open.
    private var current: Printer { store.printer(id: printer.id) ?? printer }

    var body: some View {
        VStack(spacing: 12) {
            HStack(spacing: 12) {
                RoundIconButton(icon: .x, label: "Close camera") { close() }
                    .accessibilityIdentifier("closeCamera")
                    .stallProbe("camera")      // its "disappear" is when the sheet is gone (user.resp.camera-close-100ms)
                VStack(alignment: .leading, spacing: 1) {
                    MarqueeText(text: shown.name, font: .ppHeadline, colour: Theme.text)
                    Text(current.isOffline ? "Offline" : current.state.label).font(.ppCaption).foregroundStyle(Theme.muted)
                }
                Spacer()
            }
            if CameraSwitcherLogic.showsSwitcher(cameras: current.cameras) {
                // Apple's own segmented control on the camera screen (it belongs to the dark picture view, the glass layer),
                // and `CameraSwitcherTests` drives the UISegmentedControl directly.
                Picker("Camera", selection: Binding(get: { shown.id }, set: { chosenCameraId = $0 })) {
                    ForEach(current.cameras) { Text($0.name).tag($0.id) }
                }
                .pickerStyle(.segmented)
                .accessibilityIdentifier("cameraSwitcher")
            }
            // Switching only swaps which camera this view shows. `.id` gives each camera its own loader, so one
            // camera's last picture is never shown as another's; the new one shows its spinner and never blocks a tap.
            if CameraSwitcherLogic.hasRecording(shown, in: current.cameras) {
                PlaybackView(printer: current, camera: shown, preferredJobId: jobId, openAtProblem: openAtProblem)
                    .id(shown.id)
            } else {
                ExtraCameraPicture(camera: shown).id(shown.id)
            }
        }
        .padding(.horizontal, Theme.pad)
        .padding(.top, 8)
        .ppScreen()
        // The camera and timelapse screen can be turned sideways.
        .allowsLandscape()
        .onAppear { UIBreadcrumbs.note("camera.open") }
        .onDisappear { UIBreadcrumbs.note("camera.close.gone"); closeWatch.gone() }
    }

    /// THE X, WITH A RECORD (build 41: the X "does nothing for 8-10 s, then it closes"). Each step is noted (`UIBreadcrumbs`); a second
    /// tap more than a second after the first, with the screen still open, files an `ignored_tap` report with those steps, so the next
    /// time names whether the action ran and the close was dropped.
    private func close() {
        UIBreadcrumbs.note("camera.close.tap")
        if let waited = closeWatch.tapped(at: UIBreadcrumbs.now()) {
            UIBreadcrumbs.note("camera.close.ignored")
            let report = CrashReport.ignoredTap(control: "camera.close", ignoredForMs: waited, trail: UIBreadcrumbs.trail)
            CrashReporter.shared.file(report)
        }
        UIBreadcrumbs.note("camera.close.dismiss")
        stallMark("cameraClose")           // the UX sweep times X to the frame the dismissal begins in (user.resp.camera-close-100ms)
        dismiss()
    }
}

/// An additional camera: the live picture and the hub's own words about its pace, no timeline (it is never recorded).
private struct ExtraCameraPicture: View {
    let camera: Printer.Camera
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 6) {
                LiveCameraView(camera: camera, active: true, contentMode: .fit, showsLiveBadge: true)
                    .aspectRatio(16.0 / 9.0, contentMode: .fit)
                    .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                Text("This camera is for looking at; it is not recorded.").font(.ppCaption).foregroundStyle(Theme.muted)
                    .accessibilityIdentifier("extraCameraNote")
            }
        }
    }
}
