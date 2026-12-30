import SwiftUI

// THE REDESIGN'S SMALL PIECES (taken from the design mockups' stylesheet): the button tiers, the
// freshness dot, the state pill, the stat column and the flagged timeline. Sizes and colours are the stylesheet's.

enum RD {
    static let secFill = Theme.rdSecFill
    static let warnWash = Theme.rdWarnWash
    static let warnInk = Theme.rdWarnInk
    static let warnMark = Theme.rdWarnMark
    static let okWash = Theme.rdOkWash
    static let okInk = Theme.rdOkInk
    static let greyWash = Theme.rdGreyWash
    static let blueInk = Theme.rdBlueInk
    static let lockWash = Theme.rdLockWash
    static let dangerWash = Color(Theme.dangerWashColour)
    static let track = Color(Theme.trackColour)
}

/// `.btn` and its tiers. `primary` is the chip blue with dark ink; `sec` the pale grey; `stop` the pink wash with red ink;
/// `solidStop` the filled red (the confirm's own Stop); `ghost` blue words with no fill.
struct RDButtonStyle: ButtonStyle {
    enum Kind { case primary, sec, stop, solidStop, ghost }
    enum Size { case sm, normal, big }
    var kind: Kind = .primary
    var size: Size = .normal
    var wide = false

    func makeBody(configuration: Configuration) -> some View {
        let h: CGFloat = size == .big ? 50 : (size == .sm ? 32 : 40)
        let font: Font = size == .big ? .pp(.semibold, 16, relativeTo: .headline)
            : (size == .sm ? .pp(.semibold, 13, relativeTo: .subheadline) : .pp(.semibold, 14, relativeTo: .subheadline))
        configuration.label
            .font(font)
            .lineLimit(1)
            .minimumScaleFactor(0.8)
            .foregroundStyle(ink)
            .padding(.horizontal, size == .sm ? 11 : 14)
            .frame(minHeight: h)
            .frame(maxWidth: wide ? .infinity : nil)
            .background(RoundedRectangle(cornerRadius: size == .big ? 14 : (size == .sm ? 10 : 12), style: .continuous).fill(fill))
            .opacity(configuration.isPressed ? 0.7 : 1)
            .contentShape(Rectangle())
    }

    private var fill: Color {
        switch kind {
        case .primary: return Theme.chip
        case .sec: return RD.secFill
        case .stop: return RD.dangerWash
        case .solidStop: return Theme.danger
        case .ghost: return .clear
        }
    }
    private var ink: Color {
        switch kind {
        case .primary, .sec: return Theme.onMark
        case .stop: return Theme.dangerStrong
        case .solidStop: return .white
        case .ghost: return Theme.markStrong
        }
    }

    static func kind(forHubStyle style: String) -> Kind {
        switch style {
        case "primary": return .primary
        case "danger": return .stop
        default: return .sec
        }
    }
}

extension View {
    func rdButton(_ kind: RDButtonStyle.Kind = .primary, _ size: RDButtonStyle.Size = .normal, wide: Bool = false) -> some View {
        buttonStyle(RDButtonStyle(kind: kind, size: size, wide: wide))
    }
}

/// An icon then a word, as on every action button in the mockups.
struct RDLabel: View {
    let title: String
    var icon: IconName? = nil
    var spinning = false
    var iconColor: Color = Theme.onMark
    var body: some View {
        HStack(spacing: 7) {
            if spinning {
                ProgressView().controlSize(.small).tint(Theme.markStrong)
            } else if let icon {
                LineIcon(name: icon, size: 17, stroke: 1.8, color: iconColor)
            }
            // Never cut to "Resu...": shrink a little before truncating ("Resume" beside Stop and Light on a phone).
            Text(title).lineLimit(1).minimumScaleFactor(0.75)
        }
    }
}

/// "● Updated just now" (green) up to 20 s, then "● Not connecting · last heard 35 s ago". Re-checked every second by itself.
struct FreshDot: View {
    /// `OverviewState.freshnessWords` for the printer, at the time given.
    let read: (Date) -> (words: String, fine: Bool)?

    var body: some View {
        TimelineView(.periodic(from: .now, by: 1)) { ctx in
            let said = read(ctx.date)
            HStack(spacing: 5) {
                Circle().fill(said?.fine == true ? Theme.success : Theme.muted).frame(width: 7, height: 7)
                Text(said?.words ?? Freshness.updatedLine(nil))
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("freshDot")
        }
    }
}

/// `.pill`: On track (green), Paused / Check needed (amber), Needs you (red), Stale (grey).
struct RDPill: View {
    enum Tone { case ok, warn, bad, grey, blue }
    let text: String
    var tone: Tone = .ok
    var dot = true
    var body: some View {
        HStack(spacing: 6) {
            if dot { Circle().fill(ink).frame(width: 8, height: 8) }
            Text(text).font(.ppCaptionSemi).lineLimit(1)
        }
        .foregroundStyle(ink)
        .padding(.horizontal, 10).padding(.vertical, 5)
        .background(Capsule().fill(wash))
        .fixedSize()
    }
    private var ink: Color {
        switch tone { case .ok: RD.okInk; case .warn: RD.warnInk; case .bad: Theme.dangerStrong; case .grey: Theme.muted; case .blue: RD.blueInk }
    }
    private var wash: Color {
        switch tone { case .ok: RD.okWash; case .warn: RD.warnWash; case .bad: RD.dangerWash; case .grey: RD.greyWash; case .blue: Theme.tintMark }
    }
}

/// `.stat`: a big number over a small word.
struct RDStat: View {
    let value: String
    let label: String
    /// Drawn smaller to fit a row (`RDStatRow`).
    var scale: CGFloat = 1
    var body: some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(value).font(.pp(.bold, 17 * scale, relativeTo: .headline)).foregroundStyle(Theme.text).lineLimit(1).minimumScaleFactor(0.7)
                .accessibilityLabel(FinishWords.spoken(value))
            Text(label).font(.pp(.medium, 11.5 * scale, relativeTo: .caption)).foregroundStyle(Theme.muted).lineLimit(1).minimumScaleFactor(0.8)
        }
    }
}

/// A finish two or more days off, on its own full-width line under the figures. It wraps, never cuts off.
struct RDFinishLine: View {
    let words: String
    var body: some View {
        Text(words).font(.pp(.bold, 17, relativeTo: .headline)).foregroundStyle(Theme.text)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// THE FOUR NUMBERS, never cut short: one row at full size, a smaller row, or two rows of two. On a 320-point iPhone the
/// bed and nozzle read "100° / 25…".
struct RDStatRow: View {
    let stats: [(value: String, label: String)]
    var body: some View {
        ViewThatFits(in: .horizontal) {
            row(1).uiProbe("statRow-1")
            row(0.9).uiProbe("statRow-0.9")
            row(0.8).uiProbe("statRow-0.8")
            Grid(alignment: .topLeading, horizontalSpacing: 12, verticalSpacing: 8) {
                ForEach(Array(stride(from: 0, to: stats.count, by: 2)), id: \.self) { i in
                    GridRow {
                        ForEach(i..<min(i + 2, stats.count), id: \.self) { j in
                            RDStat(value: stats[j].value, label: stats[j].label).frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                }
            }
            .uiProbe("statGrid")
        }
    }

    private func row(_ scale: CGFloat) -> some View {
        HStack(alignment: .top, spacing: 0) {
            ForEach(stats.indices, id: \.self) { i in
                if i > 0 { Spacer(minLength: 6) }
                RDStat(value: stats[i].value, label: stats[i].label, scale: scale)
            }
        }
    }
}

/// The flagged timeline with no recording behind it: track, fill to "now", a tick per flag, the knob.
struct RDTimeline: View {
    let progress: Double
    /// Each flag's place along the print (0...1) and colour.
    var flags: [(at: Double, color: Color)] = []
    var showsKnob = true
    var body: some View {
        GeometryReader { g in
            let w = g.size.width
            let p = CGFloat(min(max(progress, 0), 1))
            ZStack(alignment: .leading) {
                Capsule().fill(RD.track).frame(height: 8)
                Capsule().fill(Theme.mark).frame(width: max(8, w * p), height: 8)
                ForEach(Array(flags.enumerated()), id: \.offset) { _, f in
                    RoundedRectangle(cornerRadius: 1.5).fill(f.color).frame(width: 3, height: 26)
                        .offset(x: w * CGFloat(min(max(f.at, 0), 1)) - 1.5)
                }
                if showsKnob {
                    Circle().fill(.white).frame(width: 20, height: 20)
                        .overlay(Circle().stroke(Theme.markStrong, lineWidth: 3))
                        .shadow(color: .black.opacity(0.2), radius: 1.5, y: 1)
                        .offset(x: w * p - 10)
                }
            }
            .frame(height: 26)
        }
        .frame(height: 26)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Progress \(Format.percent(progress))")
    }
}

/// A plain-words toast at the foot of the screen ("Not connected. Pause was not sent.").
struct RDToast: View {
    let text: String
    var body: some View {
        Text(text).font(.pp(.medium, 14, relativeTo: .body)).foregroundStyle(.white)
            .multilineTextAlignment(.center)
            .padding(.vertical, 12).padding(.horizontal, 16)
            .frame(maxWidth: .infinity)
            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Color(white: 0.1)))
            .padding(.horizontal, Theme.pad)
            .accessibilityIdentifier("rdToast")
            .uiProbe("rdToast")
    }
}

/// A centred "are you sure" over a dim page (phone-17, phone-20). Never restored after a close: it is @State on the screen.
struct RDConfirmDialog: View {
    let title: String
    let message: Text
    var note: String? = nil
    let confirmTitle: String
    var confirmIcon: IconName? = nil
    var confirmKind: RDButtonStyle.Kind = .solidStop
    let cancelTitle: String
    var footnote: String? = nil
    let onConfirm: () -> Void
    let onCancel: () -> Void

    var body: some View {
        ZStack {
            Theme.scrim.ignoresSafeArea().onTapGesture(perform: onCancel)
            VStack(alignment: .leading, spacing: 0) {
                Text(title).font(.ppTitle).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                message.font(.pp(.regular, 14, relativeTo: .body)).foregroundStyle(Theme.darkGrey)
                    .fixedSize(horizontal: false, vertical: true).padding(.top, 8)
                if let note {
                    Text(note).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true).padding(.top, 8)
                }
                Button(action: onConfirm) {
                    RDLabel(title: confirmTitle, icon: confirmIcon,
                            iconColor: confirmKind == .solidStop ? .white : (confirmKind == .stop ? Theme.dangerStrong : Theme.onMark))
                }
                    .rdButton(confirmKind, .big, wide: true).padding(.top, 18)
                    .accessibilityIdentifier("confirmDialogYes")
                Button(action: onCancel) { Text(cancelTitle) }
                    .rdButton(.sec, .big, wide: true).padding(.top, 8)
                    .accessibilityIdentifier("confirmDialogNo")
                if let footnote {
                    Text(footnote).font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
                        .frame(maxWidth: .infinity).padding(.top, 10)
                }
            }
            .padding(20)
            .background(RoundedRectangle(cornerRadius: 26, style: .continuous).fill(Theme.bg))
            .padding(.horizontal, 30)
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("confirmDialog")
            .uiProbe("confirmDialog")
        }
        .stallProbe("confirmDialog")       // the UX sweep times Stop's tap to this frame (user.resp.stop-confirm-100ms)
    }
}

extension View {
    /// Presents an `RDConfirmDialog` over the whole screen while `item` is set.
    func rdConfirm<Item: Identifiable>(_ item: Binding<Item?>, @ViewBuilder _ dialog: @escaping (Item) -> RDConfirmDialog) -> some View {
        fullScreenCover(item: item) { i in
            dialog(i).presentationBackground(.clear)
        }
    }
}

/// THE FLAGGED TIMELINE, AS DRAWN (phone-01, phone-02): blue fill to now, a coloured tick per flag from the camera's recording
/// (green for a state change, amber for a pause or a check, red for an error), a blue thumb, and dragging it rewinds the camera
/// (the card's camera shows that moment; letting go goes back to live). With `labels`, the start and finish times sit under
/// it with the newest flag's words between them.
struct FlagTimeline: View {
    let job: Printer.Job
    var loader: PlaybackLoader?
    var labels = false
    var greyed = false

    var body: some View {
        if let loader { Observed(loader: loader) { l in content(l) } } else { content(nil) }
    }

    private struct Observed<C: View>: View {
        @ObservedObject var loader: PlaybackLoader
        @ViewBuilder let content: (PlaybackLoader) -> C
        var body: some View { content(loader) }
    }

    @ViewBuilder private func content(_ l: PlaybackLoader?) -> some View {
        let flags = TimelineFlags.of(job: job, flags: l?.model?.flags ?? [])
        let scrubbing = l.map { !$0.isLive } ?? false
        let knob = scrubbing ? (l.flatMap { TimelineFlags.fraction(of: $0, job: job) } ?? job.progress) : job.progress
        VStack(spacing: 2) {
            GeometryReader { g in
                RDTimeline(progress: job.progress, flags: flags.map { ($0.at, $0.color) }, showsKnob: false)
                    .overlay(alignment: .leading) {
                        if !greyed {
                            Circle().fill(.white).frame(width: 20, height: 20)
                                .overlay(Circle().stroke(Theme.markStrong, lineWidth: 3))
                                .shadow(color: .black.opacity(0.2), radius: 1.5, y: 1)
                                .offset(x: g.size.width * CGFloat(min(max(knob, 0), 1)) - 10)
                        }
                    }
                    .contentShape(Rectangle())
                    .gesture(DragGesture(minimumDistance: 0)
                        .onChanged { v in
                            guard let l, !greyed else { return }
                            let f = min(max(Double(v.location.x / max(g.size.width, 1)), 0), job.progress)
                            l.isScrubbing = true
                            l.jump(toFraction: TimelineFlags.recordingFraction(printFraction: f, job: job))
                        }
                        .onEnded { _ in if let l { Task { await l.releaseToLive() } } })
            }
            .frame(height: 26)
            if labels {
                HStack(alignment: .firstTextBaseline) {
                    Text(job.startedAt.map { Format.clock($0) } ?? "").font(.ppCaption).foregroundStyle(Theme.muted)
                    Spacer(minLength: 6)
                    if let f = flags.last(where: { $0.caption != nil }), let c = f.caption {
                        Text("⚑ \(c)").font(.ppCaption).foregroundStyle(f.color == Theme.danger ? Theme.danger : RD.warnInk)
                            .lineLimit(1).truncationMode(.tail)
                    }
                    Spacer(minLength: 6)
                    Text(job.etaAt.map { FinishWords.text($0, now: Date()) ?? Format.clock($0) } ?? "")
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                        .multilineTextAlignment(.trailing).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Timeline, \(Format.percent(job.progress)) done, \(flags.count) flag\(flags.count == 1 ? "" : "s"). Drag to rewind the camera.")
        .accessibilityIdentifier("flagTimeline")
        .uiProbe("flagTimeline")
    }
}

/// Where the flags sit on the timeline, and how the timeline maps to the recording. Pure.
enum TimelineFlags {
    struct Tick: Equatable {
        let at: Double
        let color: Color
        let caption: String?
    }

    /// Each flag's place along the whole print (start -> finish), from its time. A flag outside the print is dropped.
    static func of(job: Printer.Job, flags: [Recording.Flag]) -> [Tick] {
        guard let start = job.startedAt, let end = job.etaAt, end > start else { return [] }
        let span = end.timeIntervalSince(start)
        return flags.compactMap { f in
            let x = f.at.timeIntervalSince(start) / span
            guard x >= 0, x <= 1 else { return nil }
            return Tick(at: x, color: color(f.kind), caption: f.kind == .state ? nil : "\(Format.clock(f.at)) \(f.text.prefix(1).lowercased() + f.text.dropFirst())")
        }
    }

    static func color(_ k: FlagKind) -> Color {
        switch k {
        case .state: return Theme.success
        case .error: return Theme.danger
        case .pause, .ai, .other: return RD.warnMark
        }
    }

    /// The recording runs from the start of the print to now, so a point along the PRINT is a point along the recording
    /// scaled by how far the print has got.
    static func recordingFraction(printFraction f: Double, job: Printer.Job) -> Double {
        guard job.progress > 0 else { return 1 }
        return min(max(f / job.progress, 0), 1)
    }

    @MainActor static func fraction(of l: PlaybackLoader, job: Printer.Job) -> Double? {
        guard let m = l.model, !m.entries.isEmpty else { return nil }
        let i = Double(l.selectedIndex) / Double(max(m.entries.count - 1, 1))
        return i * job.progress
    }
}
