#if os(iOS)
// iOS only: `swift test` on macOS builds this target too, and runs ClaudeTabCore's tests.
import ClaudeTabCore
import SwiftUI

/// The tab strip across the top, mirroring the reference app's (Owlka/Views/TmuxTabPill.swift +
/// TerminalView+TmuxTabs.swift): horizontally scrolling cards, each with its number and status mark stacked on the left
/// and a title of up to three lines beside them; the selected card in the soft accent with dark text, the rest slate with
/// white text; a "+" card the same height as the tabs. Tap to switch; long-press for Rename / Close. The reference app's
/// top menu row (computer picker, inbox, search, menu) is deliberately not here.
struct TabStrip: View {
    let store: ClaudeTabStore
    @Environment(\.claudeTabTheme) private var theme
    @State private var renaming: ChatThreadSummary?
    @State private var newTitle = ""
    @State private var closing: ChatThreadSummary?
    @State private var creating = false

    var body: some View {
        let tabs = store.state.strip
        ScrollViewReader { proxy in
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(Array(tabs.enumerated()), id: \.element.threadId) { i, t in
                        let selected = t.threadId == store.state.openThreadId
                        Button { Task { await store.select(t.threadId) } } label: {
                            TabCard(ordinal: i + 1, title: selected && !store.state.title.isEmpty ? store.state.title : t.displayTitle,
                                    dot: store.state.dot(for: t), selected: selected)
                        }
                        .buttonStyle(.plain)
                        .id(t.threadId)
                        .accessibilityIdentifier("chatTab-\(t.threadId)")
                        .accessibilityLabel("Tab \(i + 1), \(t.displayTitle), \(store.state.dot(for: t).label)")
                        .accessibilityAddTraits(selected ? .isSelected : [])
                        // A visible way out on every tab (long-press alone left "no way out of this chat"). It opens the same
                        // "Close this tab?" confirmation the long-press menu does.
                        .overlay(alignment: .topTrailing) {
                            Button { closing = t } label: {
                                Image(systemName: "xmark").font(.system(size: 11, weight: .bold))
                                    .foregroundStyle(selected ? theme.tabActiveText : theme.tabInactiveText)
                                    .frame(width: 32, height: 32).contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityLabel("Close tab \(i + 1)")
                            .accessibilityIdentifier("chatTabClose-\(t.threadId)")
                        }
                        .contextMenu {
                            Button { newTitle = t.title; renaming = t } label: { Label("Rename", systemImage: "pencil") }
                            Button(role: .destructive) { closing = t } label: { Label("Close", systemImage: "xmark.circle") }
                        }
                    }
                    Button {
                        guard !creating else { return }
                        creating = true
                        Task { await store.newTab(); creating = false }
                    } label: {
                        // The reference app `TmuxNewTabButtonLabel`: a 16 pt emphasised plus in white on the slate card, 44
                        // wide, the tabs' height.
                        Image(systemName: "plus").font(.system(size: 16, weight: .semibold))
                            .foregroundStyle(theme.tabInactiveText)
                            .frame(width: 44).frame(maxHeight: .infinity)
                            .padding(.vertical, 8)
                            .background(RaisedFace(fill: theme.tabInactive))
                            .opacity(creating ? 0.5 : 1)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("New tab")
                    .accessibilityIdentifier("chatTab-new")
                    .contextMenu {
                        Button {
                            guard !creating else { return }
                            creating = true
                            Task { await store.newTab(); creating = false }
                        } label: { Label("New tab", systemImage: "plus") }
                    }
                }
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
            }
            .onChange(of: store.state.openThreadId) { _, id in
                if let id { withAnimation { proxy.scrollTo(id, anchor: .center) } }
            }
            .onAppear { if let id = store.state.openThreadId { proxy.scrollTo(id, anchor: .center) } }
        }
        .accessibilityIdentifier("chatTabStrip")
        .alert("Rename tab", isPresented: Binding(get: { renaming != nil }, set: { if !$0 { renaming = nil } })) {
            TextField("Name", text: $newTitle)
            Button("Rename") { if let t = renaming { Task { await store.rename(t.threadId, to: newTitle) } }; renaming = nil }
            Button("Cancel", role: .cancel) { renaming = nil }
        }
        .confirmationDialog("Close this tab?", isPresented: Binding(get: { closing != nil }, set: { if !$0 { closing = nil } }),
                            titleVisibility: .visible) {
            Button("Close tab", role: .destructive) { if let t = closing { Task { await store.closeTab(t.threadId) } }; closing = nil }
            Button("Cancel", role: .cancel) { closing = nil }
        } message: {
            Text("Its conversation is closed for good, as closing a tab in Owlka ends it. Anything in it that was not sent goes too.")
        }
    }
}

/// One tab card: the reference app's TmuxTabPill, in the product's colours.
struct TabCard: View {
    let ordinal: Int
    let title: String
    let dot: ChatDot
    let selected: Bool
    @Environment(\.claudeTabTheme) private var theme

    var body: some View {
        let ink = selected ? theme.tabActiveText : theme.tabInactiveText
        HStack(alignment: .top, spacing: 6) {
            VStack(spacing: 3) {
                Text("\(ordinal)").font(theme.tabOrdinalFont).foregroundStyle(ink)
                StatusMark(dot: dot, selected: selected)
            }
            Text(title)
                .font(theme.tabTitleFont(selected: selected))
                .foregroundStyle(ink)
                .lineLimit(3)
                .multilineTextAlignment(.leading)
                .truncationMode(.tail)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.trailing, 14)             // room for the close x
        }
        .frame(minWidth: 140, maxWidth: 170, minHeight: 54, alignment: .topLeading)
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(RaisedFace(fill: selected ? theme.tabActive : theme.tabInactive))
    }
}

/// The status mark under a tab's number, the reference app's `TabStatusMark`: a 7 pt symbol, `circle.fill` in the working
/// colour while it works, `circle.fill` in the attention colour when a card in it needs you, and a hollow `circle` when it
/// is quiet (85% white on a slate card, 70% dark on the selected one).
struct StatusMark: View {
    let dot: ChatDot
    var selected = false
    @Environment(\.claudeTabTheme) private var theme
    var body: some View {
        let (symbol, colour): (String, Color) = {
            switch dot {
            case .working: return ("circle.fill", theme.working)
            case .waiting: return ("circle.fill", theme.attention)
            case .resting, .idle:
                return ("circle", selected ? theme.tabActiveText.opacity(0.7) : theme.tabInactiveText.opacity(0.85))
            }
        }()
        Image(systemName: symbol)
            .font(.custom("Montserrat-Regular", size: 7))
            .foregroundStyle(colour)
            .accessibilityLabel(dot.label)
    }
}

/// The reference app's `OwlkaRaisedFace`: the same opaque fill with a shallow vertical sheen, so the pills
/// read as raised.
struct RaisedFace: View {
    var cornerRadius: CGFloat = 8
    let fill: Color
    var body: some View {
        RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
            .fill(fill)
            .overlay(
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .fill(LinearGradient(stops: [.init(color: .white.opacity(AppDepth.lift), location: 0),
                                                 .init(color: .white.opacity(0), location: 0.55),
                                                 .init(color: .black.opacity(AppDepth.lift * 0.55), location: 1)],
                                         startPoint: .top, endPoint: .bottom))
            )
    }
}
#endif
