import ClaudeTabUI
import SwiftUI

/// A TAG (the shared design rules): round-ended because it is a label, flat, dark words. The colour is in the pale fill and
/// the icon, never in the words: blue words on a pale blue tag were under AA.
struct Pill: View {
    enum Style { case tint, filled, outline, glass }

    let text: String
    var icon: IconName? = nil
    var color: Color = Theme.mark
    var style: Style = .tint

    var body: some View {
        HStack(spacing: 5) {
            if let icon { LineIcon(name: icon, size: 12, stroke: 2, color: style == .filled ? foreground : color) }
            Text(text).font(.ppCaptionSemi).lineLimit(1)
        }
        .foregroundStyle(foreground)
        .padding(.vertical, 5)
        .padding(.horizontal, 10)
        .background(background)
    }

    private var foreground: Color {
        switch style {
        case .tint: return Theme.text
        case .filled: return Theme.onMark
        case .outline: return Theme.text
        case .glass: return Theme.text
        }
    }

    @ViewBuilder private var background: some View {
        switch style {
        case .tint: Capsule().fill(Theme.surface).overlay(Capsule().fill(color.opacity(0.18)))
        case .filled: Capsule().fill(color)
        case .outline: Capsule().stroke(color.opacity(0.7), lineWidth: 1.2)
        // Flat like every tag; opaque underneath so it still reads over a picture.
        case .glass: Capsule().fill(Theme.surface).overlay(Capsule().fill(color.opacity(0.18)))
        }
    }
}

/// Printer-state chip: a dot and a word, coloured by state.
struct StatusChip: View {
    let state: PrinterState

    var body: some View {
        HStack(spacing: 6) {
            LineIcon(name: StatusChip.icon(for: state), size: 12, stroke: 2.1, color: color)
            // One word, never broken. At large text sizes the chip used to be squeezed by the
            // neighbour beside it and "Printing" broke to "Printi / ng"; it now keeps its own width
            // and the row around it makes room (see `OnTrackCard`).
            Text(state.label).font(.ppCaptionSemi).foregroundStyle(Theme.text)
                .lineLimit(1).fixedSize(horizontal: true, vertical: false)
        }
        .padding(.vertical, 6)
        .padding(.horizontal, 11)
        // A tag: flat and opaque (it sits on cards AND over camera pictures), the state's colour as a pale fill.
        .background(Capsule().fill(Theme.surface).overlay(Capsule().fill(color.opacity(0.22))))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("State: \(state.label)")
    }

    var color: Color { StatusChip.color(for: state) }

    static func icon(for state: PrinterState) -> IconName {
        switch state {
        case .printing: return .printer
        case .paused: return .pause
        case .error: return .alert
        case .complete: return .check
        case .cancelled: return .x
        case .offline: return .plug
        case .idle, .unknown: return .moon
        }
    }

    static func color(for state: PrinterState) -> Color {
        switch state {
        case .printing: return Theme.success
        case .paused: return Theme.warning
        case .error: return Theme.danger
        case .complete: return Theme.muted
        case .idle: return Theme.mint
        case .cancelled: return Theme.external
        case .offline, .unknown: return Theme.muted
        }
    }
}

/// Tier chip (Watch / Control / Full).
///
/// WATCH WAS `infoBlue` UNTIL AND COULD NOT STAY. The brand mark became blue at hue 210 that day, and
/// `infoBlue` is `#4285F4` at hue 217.4 — seven degrees apart. These three chips sit beside each other in
/// the same list, so "Watch only" and the Full tier would have read as one colour. `purple` is far from
/// both, and the three tiers stay tellable apart at a glance, which is the whole job of a chip.
struct TierChip: View {
    let tier: CapabilityTier
    var body: some View {
        Pill(text: tier.title, icon: tier == .watch ? .eye : (tier == .control ? .settings : .bolt),
             color: tier == .watch ? Theme.purple : (tier == .control ? Theme.mint : Theme.mark))
    }
}

/// How an outcome looks. Label lives with the enum (`RecordingOutcome.label(in:)`); colour and icon are
/// here so every screen that shows an outcome (History, Playback) reads the same mapping.
extension RecordingOutcome {
    var color: Color {
        switch self {
        case .finished: return Theme.success
        case .failed: return Theme.danger
        case .stopped: return Theme.warning
        case .recording: return Theme.mark
        case .notRecorded: return Theme.muted
        }
    }

    var icon: IconName {
        switch self {
        case .finished: return .check
        case .failed: return .x
        case .recording: return .play
        case .stopped, .notRecorded: return .stop
        }
    }
}
