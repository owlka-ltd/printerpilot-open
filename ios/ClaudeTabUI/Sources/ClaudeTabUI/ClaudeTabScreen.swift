#if os(iOS)
// iOS only: `swift test` on macOS builds this target too, and runs ClaudeTabCore's tests.
import AppDesign
import ClaudeTabCore
import SwiftUI

/// The whole chat: the reference app's iOS chat minus its top menu row, extra keyboard and Live button. The tab strip, the
/// open tab's conversation with its status block and cards, and the composer. ALWAYS one tab open.
///
/// Usage (the app owns the store so a push can open a tab):
///
///     ClaudeTabScreen(store: store)
///         .environment(\.claudeTabTheme, myTheme)
///
/// Extension points: `customRow` draws turns whose payload kind is in `store.customKinds` (return nil to skip);
/// `composerAccessory` sits above the message box (a subject chip, file tools). `store.extraSendBody` adds keys to each send;
/// `store.prefill(_:)` puts words in the box.
public struct ClaudeTabScreen: View {
    let store: ClaudeTabStore
    let customRow: ((ChatTurn, Bool) -> AnyView?)?
    let claudeFooter: ((ChatTurn, Bool) -> AnyView?)?
    let composerAccessory: AnyView?
    @Environment(\.claudeTabTheme) private var theme
    @Environment(\.scenePhase) private var phase
    @FocusState private var focused: Bool

    /// `claudeFooter`: drawn inside a CLAUDE block, under its words (PrinterPilot: a question's choices, a refusal's fix,
    /// a printer proposal). `isLatest` is true for the newest row.
    public init(store: ClaudeTabStore, customRow: ((ChatTurn, Bool) -> AnyView?)? = nil,
                claudeFooter: ((ChatTurn, Bool) -> AnyView?)? = nil, composerAccessory: AnyView? = nil) {
        self.store = store; self.customRow = customRow; self.claudeFooter = claudeFooter; self.composerAccessory = composerAccessory
    }

    public var body: some View {
        VStack(spacing: 0) {
            // THE TAB STRIP IS ITS OWN ROW, ABOVE THE CONVERSATION (screen recording: message text showed through and under the tab
            // chips). It used to be a bar pinned OVER the top of the conversation, so the transcript scrolled up behind the chips. Now
            // the conversation starts below the strip: nothing is ever drawn under the tabs.
            VStack(spacing: 0) {
                TabStrip(store: store)
                if store.state.killSwitch {
                    Label("Chat is paused on the computer for now: it can read, not change anything.", systemImage: "pause.circle")
                        .font(theme.caption).foregroundStyle(theme.attention)
                        .padding(.horizontal, 16).padding(.vertical, 6)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            .fixedSize(horizontal: false, vertical: true)
            .background(theme.background)
            .zIndex(1)
            // The conversation's frame now starts below the strip and is clipped there. (Without `.clipped()` a drag down an
            // almost empty conversation stopped putting the keyboard away: ChatUITests
            // testDraggingTheConversationDownPutsTheKeyboardAway failed 2 of 2 runs without it and passed with it.)
            pane
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .clipped()
            Composer(store: store, focused: $focused, accessory: composerAccessory)
        }
        .background(theme.background)
        .task { await store.land() }
        .task { await store.listLoop() }
        .onAppear { if !store.landing { store.resume() } }
        .onDisappear { store.pause() }
        .onChange(of: phase) { _, p in if p == .active { Task { await store.foreground() } } }
    }

    /// The open tab's conversation, or the sentence that says why there is none yet.
    @ViewBuilder private var pane: some View {
            if store.state.openThreadId == nil {
                // LOADING AND FAILING TO OPEN, as the reference app's `nothingRow` says them: a sentence at the top of the
                // pane, never a bare spinner in the middle (a small spinner beside the words while asking, an info mark
                // and a "Try again" capsule when it could not).
                VStack(alignment: .leading, spacing: 0) {
                    if store.landing {
                        NothingRow(sentence: "Opening your conversation…", spinner: true)
                    } else {
                        NothingRow(sentence: store.error ?? "Could not open a tab.") { Task { await store.ensureOneTab() } }
                            .accessibilityIdentifier("chatOpenFailed")
                    }
                    Spacer(minLength: 0)
                }
                .padding(.horizontal, 10).padding(.vertical, 8)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                .contentShape(Rectangle())
                .onTapGesture { focused = false }
            } else {
                TranscriptView(store: store, customRow: customRow, claudeFooter: claudeFooter, onTap: { focused = false })
            }
    }

}
#endif
