import SwiftUI

/// The filters, built ONLY from the hub's schema for this site: a filter the site cannot really apply is not in the schema and
/// is not drawn (contract: "A filter a site cannot do is absent, never faked"). Reset and Confirm stay pinned at the bottom.
struct SiteFilterSheet: View {
    let site: ModelSite
    let schema: [SiteFilter]
    let printers: [SitePrinter]
    let filaments: [SiteFilament]
    let confirm: (SiteFilterState) -> Void
    @State private var state: SiteFilterState
    @State private var expanded: Set<String> = []

    init(site: ModelSite, schema: [SiteFilter], printers: [SitePrinter], filaments: [SiteFilament], initial: SiteFilterState,
         confirm: @escaping (SiteFilterState) -> Void) {
        self.site = site; self.schema = schema; self.printers = printers; self.filaments = filaments; self.confirm = confirm
        _state = State(initialValue: initial)
    }

    /// Chips beyond this many fold behind "Expand", as on the site.
    static let foldAfter = 4

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                Text("Filters").font(.ppTitle).padding(.top, 18)
                ForEach(SiteFilterState.shown(schema)) { f in
                    section(f).uiProbe("siteFilter-\(f.id)")
                }
            }
            .padding(.horizontal, Theme.pad)
            .padding(.bottom, 24)
        }
        .safeAreaInset(edge: .bottom) {
            HStack(spacing: 12) {
                Button("Reset") { state = SiteFilterState() }
                    .ppSecondary()
                    .accessibilityIdentifier("siteFilterReset")
                Button("Confirm") { confirm(state) }
                    .ppPrimary()
                    .accessibilityIdentifier("siteFilterConfirm")
            }
            .padding(.horizontal, Theme.pad).padding(.vertical, 10)
            .background(.bar)
            .uiProbe("siteFilterButtons")
        }
        .presentationDetents([.large])
        .presentationDragIndicator(.visible)
    }

    @ViewBuilder private func section(_ f: SiteFilter) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(f.kind == .printers ? "Print Profile: Printer" : f.title).font(.ppHeadline).foregroundStyle(Theme.text)
            switch f.kind {
            case .chips: multiChips(f, options: f.options ?? [])
            case .printers:
                if printers.isEmpty {
                    Text("Add a printer in PrinterPilot and it appears here.").font(.ppCaption).foregroundStyle(Theme.muted)
                } else {
                    multiChips(f, options: printers.map { SiteFilterOption(id: $0.id, title: $0.name) })
                }
            case .single: singleChips(f)
            case .filament:
                if !filaments.isEmpty {
                    Text("Loaded now: " + filaments.compactMap { [$0.material, SiteColourName.name($0.colour)].compactMap { $0 }.joined(separator: " ") }
                        .joined(separator: ", "))
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                }
                singleChips(f)
            case .range: range(f)
            case .toggle:
                SiteChipButton(title: f.options?.first?.title ?? f.title, selected: state.single[f.id] != nil) {
                    state.single[f.id] = state.single[f.id] == nil ? "1" : nil
                }
            case .unknown: EmptyView()
            }
        }
    }

    private func multiChips(_ f: SiteFilter, options: [SiteFilterOption]) -> some View {
        let open = expanded.contains(f.id)
        let shown = open || options.count <= Self.foldAfter + 1 ? options : Array(options.prefix(Self.foldAfter))
        return VStack(alignment: .leading, spacing: 8) {
            FlowLayout(spacing: 8) {
                ForEach(shown) { o in
                    SiteChipButton(title: o.title, selected: state.multi[f.id]?.contains(o.id) == true) {
                        var set = state.multi[f.id] ?? []
                        if set.contains(o.id) { set.remove(o.id) } else { set.insert(o.id) }
                        state.multi[f.id] = set
                    }
                }
            }
            if options.count > Self.foldAfter + 1 {
                Button {
                    withAnimation(.easeOut(duration: 0.15)) { if open { expanded.remove(f.id) } else { expanded.insert(f.id) } }
                } label: {
                    HStack(spacing: 4) {
                        Text(open ? "Hide" : "Expand").font(.ppCaption)
                        LineIcon(name: .chevronDown, size: 12, stroke: 2, color: Theme.muted).rotationEffect(.degrees(open ? 180 : 0))
                    }
                    .foregroundStyle(Theme.muted)
                }
                .buttonStyle(.plain)
            }
        }
    }

    private func singleChips(_ f: SiteFilter) -> some View {
        FlowLayout(spacing: 8) {
            ForEach(f.options ?? []) { o in
                SiteChipButton(title: o.title, selected: state.single[f.id] == o.id) {
                    state.single[f.id] = state.single[f.id] == o.id ? nil : o.id
                }
            }
        }
    }

    private func range(_ f: SiteFilter) -> some View {
        let stops = SiteRangeStops.stops(for: f)
        let r = state.ranges[f.id] ?? .init(lower: 0, upper: stops.count - 1)
        return VStack(alignment: .leading, spacing: 6) {
            SiteRangeSlider(count: stops.count, lower: r.lower, upper: r.upper) { lo, hi in
                state.ranges[f.id] = (lo == 0 && hi == stops.count - 1) ? nil : .init(lower: lo, upper: hi)
            }
            HStack {
                Text(SiteRangeStops.label(stops[r.lower], unit: f.unit)).font(.ppCaption).foregroundStyle(Theme.text)
                Spacer()
                Text(SiteRangeStops.label(stops[r.upper], unit: f.unit)).font(.ppCaption).foregroundStyle(Theme.text)
            }
        }
    }
}

/// Two thumbs on a track that snap to `count` stops. Index 0 and `count - 1` are the open ends.
struct SiteRangeSlider: View {
    let count: Int
    let lower: Int
    let upper: Int
    let changed: (Int, Int) -> Void
    private let thumb: CGFloat = 26

    private struct Track {
        let width: CGFloat, thumb: CGFloat, count: Int
        var step: CGFloat { max(width - thumb, 1) / CGFloat(max(count - 1, 1)) }
        func x(_ i: Int) -> CGFloat { CGFloat(i) * step + thumb / 2 }
        func index(_ px: CGFloat) -> Int { min(max(Int(((px - thumb / 2) / step).rounded()), 0), count - 1) }
    }

    var body: some View {
        GeometryReader { g in
            let t = Track(width: g.size.width, thumb: thumb, count: count)
            ZStack(alignment: .leading) {
                Capsule().fill(Theme.border).frame(height: 5).padding(.horizontal, thumb / 2)
                Capsule().fill(Theme.mark).frame(width: max(t.x(upper) - t.x(lower), 0), height: 5).offset(x: t.x(lower))
                knob.position(x: t.x(lower), y: g.size.height / 2)
                    .gesture(DragGesture(minimumDistance: 0).onChanged { v in changed(min(t.index(v.location.x), upper), upper) })
                    .accessibilityElement()
                    .accessibilityLabel("Lowest")
                    .accessibilityAdjustableAction { d in changed(d == .increment ? min(lower + 1, upper) : max(lower - 1, 0), upper) }
                knob.position(x: t.x(upper), y: g.size.height / 2)
                    .gesture(DragGesture(minimumDistance: 0).onChanged { v in changed(lower, max(t.index(v.location.x), lower)) })
                    .accessibilityElement()
                    .accessibilityLabel("Highest")
                    .accessibilityAdjustableAction { d in changed(lower, d == .increment ? min(upper + 1, count - 1) : max(upper - 1, lower)) }
            }
        }
        .frame(height: thumb + 6)
    }

    private var knob: some View {
        Circle().fill(Color.white).frame(width: thumb, height: thumb)
            .shadow(color: .black.opacity(0.18), radius: 3, y: 1)
            .overlay(Circle().stroke(Theme.border, lineWidth: 1))
    }
}

/// A plain colour word for a hex, for "Loaded now: PLA white". Nearest of a short list; nil for no colour.
enum SiteColourName {
    static func name(_ hex: String?) -> String? {
        guard let hex, hex.count >= 6 else { return nil }
        let c = UIColor(hex: hex)
        var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
        c.getRed(&r, green: &g, blue: &b, alpha: &a)
        let named: [(String, CGFloat, CGFloat, CGFloat)] = [
            ("white", 1, 1, 1), ("black", 0.1, 0.1, 0.1), ("grey", 0.5, 0.5, 0.5), ("red", 0.88, 0.2, 0.2),
            ("orange", 1, 0.5, 0.1), ("yellow", 0.95, 0.85, 0.1), ("green", 0.2, 0.7, 0.3), ("teal", 0.24, 0.78, 0.82),
            ("blue", 0.2, 0.4, 0.9), ("purple", 0.5, 0.25, 0.6), ("pink", 1, 0.5, 0.7), ("brown", 0.55, 0.35, 0.2),
        ]
        return named.min { lhs, rhs in
            func d(_ n: (String, CGFloat, CGFloat, CGFloat)) -> CGFloat { pow(n.1 - r, 2) + pow(n.2 - g, 2) + pow(n.3 - b, 2) }
            return d(lhs) < d(rhs)
        }?.0
    }
}
