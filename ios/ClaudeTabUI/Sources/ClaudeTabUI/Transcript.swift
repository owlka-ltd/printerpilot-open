#if os(iOS)
// iOS only: `swift test` on macOS builds this target too, and runs ClaudeTabCore's tests.
import AVKit
import ClaudeTabCore
import SwiftUI

/// The conversation, mirroring the reference app's summary transcript (Owlka/Views/SummaryTranscriptView.swift
/// `blockRow`): one block per message, a 4 pt coloured rule down its left edge, a bold "YOU" / "CLAUDE" header with the
/// time beside it, and the words full width beneath. No bubbles. Tool steps are not rows: the status block under the
/// latest turn stands for them, with the steps one tap away.
struct TranscriptView: View {
    let store: ClaudeTabStore
    let customRow: ((ChatTurn, Bool) -> AnyView?)?
    var claudeFooter: ((ChatTurn, Bool) -> AnyView?)? = nil
    let onTap: () -> Void
    @Environment(\.claudeTabTheme) private var theme
    /// The reference app's skip-to-bottom (`SplitTerminalView.SkipToBottomOverlay`): shown once the conversation is
    /// scrolled more than 96 pt off the bottom, hidden again within 24 pt (`PaneScrollMath.scrolledUp`, the gap stops it
    /// flickering).
    @State private var scrolledUp = false
    /// His finger is on the conversation, or it is coasting from his flick (`ScrollPhase` tracking / interacting /
    /// decelerating). Never true for our own `scrollTo`, which is `.animating`.
    @State private var userScrolling = false
    /// He has dragged the conversation since this tab opened: the settle passes after opening stop for good.
    @State private var readerHasScrolled = false
    /// Drives our own scrolls: `scrollTo(edge: .bottom)` goes to the END OF THE CONTENT. `ScrollViewProxy.scrollTo("bottom")`
    /// aimed at a view in a lazy stack whose rows above were only estimated, and landed 100 to 650 pt short (measured when
    /// the transcript was a `LazyVStack`; it is a plain `VStack` now, see `body`).
    @State private var position = ScrollPosition(idType: String.self)

    var body: some View {
        let s = store.state
        let rows = ChatRow.rows(s.turns, customKinds: store.customKinds)
        // REQUESTS HANDED TO OWLKA, as job cards that update in place (redesign, section 7), each AT ITS PLACE IN THE CONVERSATION,
        // under the turn that handed it over, never pinned under the newest message. See `ChatJobPlacement`.
        let placed = ChatJobPlacement.place(s.activity?.owlkaJobs ?? [], turns: s.turns, drawn: rows.map(\.id))
        ScrollView {
            // NO EMPTY-TAB SENTENCE. The reference app's Summary draws a new tab as an empty page; the "Ask <app> anything." line
            // was ours alone, so it is gone. A PLAIN VStack, NOT LAZY (screen recording: "text skipping up"). A `LazyVStack`
            // builds rows only as they come near the screen and guesses the height of every row it has not built; each time a
            // guessed row is built (scrolling, the skip-to-bottom button, a card's "2 min so far" re-laying it out) the guess is
            // swapped for the real height and everything below moves: the reply he was reading slid up, and "skip to bottom"
            // landed on a reply with the cards still below it. Every row measured for real means the end is the real end and
            // nothing moves unless its content did. A conversation is tens to a few hundred rows.
            VStack(alignment: .leading, spacing: 0) {
                ForEach(placed.leading) { job in jobCard(job) }
                ForEach(rows) { row in
                    rowView(row, isLatest: row.id == rows.last?.id).id("row-\(row.id)")
                    ForEach(placed.after[row.id] ?? []) { job in jobCard(job) }
                }
                ForEach(s.pending) { p in
                    PendingBlock(store: store, pending: p)
                }
                if let live = s.job?.liveText, !live.isEmpty, s.isBusy {
                    // The reference app `partialRow`: drawn by the finished block's own row, "Still writing…" in the
                    // time's place and the words in the dimmed ink, so the swap to the finished reply moves nothing.
                    Block(speaker: theme.assistantLabel, time: "Still writing…", bar: theme.accent, dim: true) {
                        MarkdownText(text: live)
                    }
                    .accessibilityElement(children: .contain).accessibilityIdentifier("chatLivePartial")
                }
                StatusBlock(store: store)
                // A hand-off still under way: ONE small line here (the card itself stays where it was handed over), a
                // button that goes to the card.
                if let progress = ChatOwlkaJob.progressLine(s.activity?.owlkaJobs, now: Date().timeIntervalSince1970) {
                    Button { withAnimation { position.scrollTo(id: "owlkaJob-\(progress.jobId)", anchor: .top) } } label: {
                        HStack(spacing: 6) {
                            Circle().fill(theme.working).frame(width: 8, height: 8)
                            Text(progress.line).font(theme.caption).foregroundStyle(theme.text).underline()
                        }
                    }
                    .buttonStyle(.plain)
                    .padding(.bottom, 8)
                    .accessibilityIdentifier("chatJobProgress")
                }
                // "1 request waiting for you" is a button that jumps to that card.
                if let waiting = ChatOwlkaJob.waitingLine(s.activity?.owlkaJobs),
                   let first = s.activity?.owlkaJobs?.first(where: { $0.stage == .waitingForYou }) {
                    Button { withAnimation { position.scrollTo(id: "owlkaJob-\(first.id)", anchor: .top) } } label: {
                        HStack(spacing: 6) {
                            Circle().fill(theme.attention).frame(width: 8, height: 8)
                            Text(waiting).font(theme.caption).foregroundStyle(theme.text).underline()
                        }
                    }
                    .buttonStyle(.plain)
                    .padding(.bottom, 8)
                    .accessibilityIdentifier("chatJobWaiting")
                }
                if let line = ChatOwlkaWaiting.line(s.activity?.owlkaWaiting) {
                    OwlkaWaitingLine(text: line).padding(.bottom, 8)
                }
                if let e = store.error ?? store.notice {
                    // The reference app's `nothingRow` look: a small info mark and the sentence in the dimmed ink.
                    NothingRow(sentence: e).padding(.bottom, 8)
                        .accessibilityIdentifier("chatError")
                }
                // The end marker carries the bottom inset (8 pt + itself), so `scrollTo("bottom")` lands on the true end
                // and not 8 pt short of it.
                Color.clear.frame(height: 9).id("bottom")
            }
            // The reference app's Summary insets (`SummaryTranscriptView.body`: horizontal 10, vertical 8; the bottom 8 is
            // the marker).
            .padding(.horizontal, 10).padding(.top, 8)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        // The reference app hides the scroll bar in Summary.
        .scrollIndicators(.hidden)
        .scrollPosition($position)
        // Opens at the newest line, and stays pinned there while pictures load in and the keyboard moves the view.
        .defaultScrollAnchor(.bottom)
        .defaultScrollAnchor(.bottom, for: .sizeChanges)
        // THE KEYBOARD, as PrinterPilot fixed it (27ea80e1, the user build 28): dragging the conversation puts it away, the
        // bounce is always on so a short conversation can still be dragged, and a tap anywhere on the conversation
        // (simultaneous, so buttons inside still work) puts it away. The tab strip and the app's tab bar are then always
        // reachable. IMMEDIATELY, NOT INTERACTIVELY (audit). With `.interactively` the keyboard is only let go once the finger
        // is dragged down onto the keyboard itself, and in this shared screen a drag down the conversation stopped putting it
        // away (`testDraggingTheConversationDownPutsTheKeyboardAway`, red for some time). `.immediately` lets go as soon as the
        // conversation is dragged, wherever the finger is, which is what the test and the user ask for.
        .scrollDismissesKeyboard(.immediately)
        .scrollBounceBehavior(.always)
        .simultaneousGesture(TapGesture().onEnded { onTap() })
        // named BEFORE the skip-to-bottom overlay, so the button does not also answer to "chatTranscript"
        .accessibilityIdentifier("chatTranscript")
        .onScrollGeometryChange(for: CGFloat.self) { g in
            Self.distanceFromBottom(g)
        } action: { _, distance in
            let up = TranscriptScroll.scrolledUp(distance: Double(distance), wasScrolledUp: scrolledUp)
            if up != scrolledUp { scrolledUp = up }
        }
        .onScrollPhaseChange { _, phase in
            let user = phase == .tracking || phase == .interacting || phase == .decelerating
            if user != userScrolling { userScrolling = user }
            if user && !readerHasScrolled { readerHasScrolled = true }
        }
        .overlay(alignment: .bottomTrailing) {
            if scrolledUp {
                // In a view of its own: a SwiftUI button drawn over the selectable messages never got the touch
                // (`TouchableOverlay`). The theme is passed in, as the hosted view starts a fresh environment.
                TouchableOverlay(content: SkipToBottomButton { go(.skipToBottom) }.environment(\.claudeTabTheme, theme))
                    .fixedSize()
            }
        }
        // FOLLOWING THE REPLY. Not on WHAT changed (every `turns.count` / `liveText` change used to `scrollTo`, three
        // more times after each, whoever was reading) but on WHERE HE WAS: when the content or the pane changes height, a
        // reader who was at the newest line a moment before is kept there; anyone higher up is left exactly where he is.
        // See `TranscriptScroll`.
        .onScrollGeometryChange(for: ScrollFacts.self) { g in
            ScrollFacts(content: g.contentSize.height, container: g.containerSize.height, distance: Self.distanceFromBottom(g))
        } action: { old, new in
            guard new.content != old.content || new.container != old.container else { return }
            go(.resized(distanceBefore: Double(old.distance), distanceNow: Double(new.distance)))
        }
        .onChange(of: s.openThreadId) { _, _ in
            readerHasScrolled = false
            go(.opened)
        }
        .onChange(of: s.pending.count) { old, new in if new > old { go(.sent) } }
        .task(id: "\(s.openThreadId ?? "")-\(s.turns.isEmpty)") {
            // a tab's turns land in one go and pictures arrive after: settle on the bottom once they have, unless he
            // has started reading
            guard !s.turns.isEmpty else { return }
            go(.landed)
            var waited = 0
            for ms in TranscriptScroll.settleAfterMs {
                try? await Task.sleep(for: .milliseconds(ms - waited))
                waited = ms
                if Task.isCancelled { return }
                go(.settle)
            }
        }
    }

    /// How far the end of the conversation is below the bottom of the pane, by `TranscriptScroll.distanceFromBottom`.
    static func distanceFromBottom(_ g: ScrollGeometry) -> CGFloat {
        CGFloat(TranscriptScroll.distanceFromBottom(contentHeight: g.contentSize.height, offsetY: g.contentOffset.y,
                                                     containerHeight: g.containerSize.height,
                                                     topInset: g.contentInsets.top, bottomInset: g.contentInsets.bottom))
    }

    private struct ScrollFacts: Equatable { var content: CGFloat; var container: CGFloat; var distance: CGFloat }

    /// The one place the conversation scrolls itself, and only when `TranscriptScroll.move` says so.
    private func go(_ event: TranscriptScroll.Event) {
        switch TranscriptScroll.move(event, readerHasScrolled: readerHasScrolled, userScrolling: userScrolling) {
        case .stay: return
        case .jump:
            // Never animated, as `TranscriptScroll.Move.jump` says: a resize after a tap made `withAnimation` (opening a
            // hand-over card) would otherwise inherit that animation, and an animated scroll in the `LazyVStack` aims at an
            // end computed from estimated rows (UX sweep).
            var t = Transaction()
            t.disablesAnimations = true
            withTransaction(t) { position.scrollTo(edge: .bottom) }
        }
    }

    private func jobCard(_ job: ChatOwlkaJob) -> some View {
        OwlkaJobCard(job: job, onResend: { Task { await store.resendOwlkaJob(job.id) } })
            .padding(.bottom, 12)
            .id("owlkaJob-\(job.id)")
    }

    @ViewBuilder private func rowView(_ row: ChatRow, isLatest: Bool) -> some View {
        switch row {
        case .you(_, let t):
            let mine = t.payload?.who == nil || t.payload?.who == theme.me
            Block(speaker: mine ? theme.youLabel : (t.payload?.who ?? theme.youLabel).uppercased(), time: Self.time(t.at),
                  bar: theme.personColour(t.payload?.who)) {
                if let files = t.payload?.attachedFiles, !files.isEmpty {
                    FileRow(files: files, threadId: store.state.openThreadId ?? "", store: store)
                }
                MarkdownText(text: t.text)
            }
            .accessibilityElement(children: .contain).accessibilityIdentifier("chatMsgYou")
        case .claude(let index, let t):
            // One rule colour for every CLAUDE block, refusals included: the reference app's rule is the
            // speaker's colour and nothing else (`SummaryTranscriptView.accent`). A refusal says so in its words
            // and its fix.
            Block(speaker: theme.assistantLabel, time: Self.time(t.at), bar: theme.accent) {
                if let p = t.payload, p.kind == "shown_file", !p.shown.isEmpty {
                    // What the assistant chose to SHOW (claude_tab `show_file`): tap opens QuickLook, long-press shares.
                    ShownFileRow(files: p.shown, threadId: store.state.openThreadId ?? "", store: store)
                } else if let imgs = t.payload?.images, !imgs.isEmpty {
                    FileRow(files: imgs, threadId: store.state.openThreadId ?? "", store: store)
                }
                MarkdownText(text: t.text)
                if let footer = claudeFooter?(t, isLatest) { footer }
                if t.payload?.kind == "owlka", store.state.retryableOwlkaNote == index, let words = t.payload?.retryText {
                    OwlkaRetryButton { Task { await store.sendNote(words) } }
                }
            }
            .accessibilityElement(children: .contain).accessibilityIdentifier("chatMsgClaude")
        case .custom(_, let t):
            if let v = customRow?(t, isLatest) { v.padding(.bottom, 12) }
        }
    }

    /// The reference app's block time (`TranscriptTimestamp.timeLabel`): always "HH:mm", today or not.
    static func time(_ at: Double) -> String {
        guard at > 0 else { return "" }
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_GB")
        f.dateFormat = "HH:mm"
        return f.string(from: Date(timeIntervalSince1970: at))
    }
}

/// The reference app's skip-to-bottom thresholds (`PaneScrollMath`): shows above 96 pt from the bottom, hides within 24
/// pt. The rule lives in `ClaudeTabCore.TranscriptScroll` so `swift test` checks it on a Mac.
enum SkipToBottom {
    static let showsAbove = CGFloat(TranscriptScroll.showsAbove)
    static let hidesBelow = CGFloat(TranscriptScroll.hidesBelow)
    static func scrolledUp(distance: CGFloat, wasScrolledUp: Bool) -> Bool {
        TranscriptScroll.scrolledUp(distance: Double(distance), wasScrolledUp: wasScrolledUp)
    }
}

/// The reference app's `SkipToBottomOverlay` button: a 36 pt round chip in the pale brand (`OwlkaTheme.iconChip`) with a
/// lit edge, an 18 pt semibold down arrow in the text ink, 12 pt in from the bottom-right corner.
struct SkipToBottomButton: View {
    let action: () -> Void
    @Environment(\.claudeTabTheme) private var theme
    var body: some View {
        Button(action: action) {
            Image(systemName: "arrow.down")
                .font(.custom("Montserrat-SemiBold", size: 18))
                .fontWeight(.semibold)
                .foregroundStyle(theme.text)
                .frame(width: 36, height: 36)
                .background(AppLitFace(cornerRadius: 18, fill: theme.tabActive))
        }
        .buttonStyle(.plain)
        .padding(.trailing, 12).padding(.bottom, 12)
        .accessibilityIdentifier("chatSkipToBottom")
        .accessibilityLabel("Skip to the bottom of the conversation")
    }
}

/// The reference app's `nothingRow`: why there is nothing (or not everything) to show, as a sentence: a small info mark
/// (or a small spinner while asking) and the words in the dimmed ink, with a "Try again" capsule when the sentence
/// offers one.
struct NothingRow: View {
    let sentence: String
    var spinner = false
    var retry: (() -> Void)? = nil
    @Environment(\.claudeTabTheme) private var theme
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top, spacing: 6) {
                if spinner {
                    ProgressView().scaleEffect(0.6).frame(width: 14, height: 14)
                } else {
                    Image(systemName: "info.circle").font(.system(size: 11))
                }
                Text(sentence).font(theme.chatBody).fixedSize(horizontal: false, vertical: true)
            }
            .foregroundStyle(theme.dimText)
            if let retry {
                Button(action: retry) {
                    Text("Try again")
                        .font(.custom("Montserrat-SemiBold", size: theme.bodySize, relativeTo: .body))
                        .foregroundStyle(theme.tabActiveText)
                        .padding(.horizontal, 14).padding(.vertical, 7)
                        // squared, like every button (a round end means a label, never a button)
                        .background(RoundedRectangle(cornerRadius: AppRadius.control, style: .continuous).fill(theme.tabActive))
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("chatRetryOpen")
            }
        }
        .padding(.top, 4)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// One message block, the reference app's `blockRow`: a 4 pt rule in the speaker's colour down the left edge, 8 pt to the
/// words, the name in bold Montserrat 3 smaller than the text and in the text's own ink, the time beside it 5 smaller in the
/// faded ink, the words full width beneath, 12 pt to the next block.
struct Block<Content: View>: View {
    let speaker: String
    let time: String
    let bar: Color
    var dim = false
    @ViewBuilder let content: () -> Content
    @Environment(\.claudeTabTheme) private var theme

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Rectangle().fill(bar).frame(width: 4)
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(speaker).font(theme.chatSpeaker).foregroundStyle(theme.text)
                    if !time.isEmpty { Text(time).font(theme.chatCaption).foregroundStyle(theme.fadedText) }
                }
                // `dim`: words not final yet (still being written, still sending), the reference app's `dimText`
                // (70%).
                content().opacity(dim ? 0.7 : 1)
            }
            Spacer(minLength: 0)
        }
        .fixedSize(horizontal: false, vertical: true)
        .padding(.bottom, 12)
    }
}

/// Markdown as the reference app's `SummaryBlockBody` shows it: Montserrat at the chat size, `#` headings bold and
/// larger by level (+6 / +4 / +2 / +1), bullet and numbered lists, fenced code in monospace, and inline bold, italics,
/// code and links. Selectable by range (a UITextView underneath).
struct MarkdownText: View {
    let text: String
    var ink: Color? = nil
    @Environment(\.claudeTabTheme) private var theme

    var body: some View {
        // ONE UITextView for the whole message (SelectableText.swift), so a reader can press, drag the handles over a range
        // (across paragraphs too) and Copy, as in Owlka. SwiftUI's `.textSelection` only copies the whole Text on iOS.
        SelectableAttributedText(attributed: MarkdownAttributed.build(text, style: theme.markdownStyle(ink: ink)),
                                 linkColour: UIColor(theme.accent))
            .frame(maxWidth: .infinity, alignment: .leading)
    }
}

enum MarkdownBlocks {
    enum B { case paragraph(String), heading(Int, String), bullet(String, String), code(String) }

    /// The reference app `SummaryBlockBody.headingFont`: level 1 is 6 larger than the text, 2 is 4, 3 is 2, 4 is 1, deeper
    /// is the same.
    static func headingStep(_ level: Int) -> CGFloat { [1: 6, 2: 4, 3: 2, 4: 1][level] ?? 0 }

    static func parse(_ s: String) -> [B] {
        var out: [B] = []
        var para: [String] = []
        var code: [String]? = nil
        func flush() { if !para.isEmpty { out.append(.paragraph(para.joined(separator: "\n"))); para = [] } }
        for raw in s.components(separatedBy: "\n") {
            let line = raw.trimmingCharacters(in: .whitespaces)
            if line.hasPrefix("```") {
                if let c = code { out.append(.code(c.joined(separator: "\n"))); code = nil } else { flush(); code = [] }
                continue
            }
            if code != nil { code!.append(raw); continue }
            if line.isEmpty { flush(); continue }
            if line.hasPrefix("#") {
                let level = line.prefix(while: { $0 == "#" }).count
                flush(); out.append(.heading(level, String(line.dropFirst(level)).trimmingCharacters(in: .whitespaces))); continue
            }
            if line.hasPrefix("- ") || line.hasPrefix("* ") || line.hasPrefix("• ") {
                flush(); out.append(.bullet("•", String(line.dropFirst(2)))); continue
            }
            if let dot = line.firstIndex(of: "."), line[..<dot].allSatisfy(\.isNumber), !line[..<dot].isEmpty,
               line[line.index(after: dot)...].hasPrefix(" ") {
                flush(); out.append(.bullet(String(line[...dot]), String(line[line.index(dot, offsetBy: 2)...]))); continue
            }
            para.append(raw)
        }
        if let c = code { out.append(.code(c.joined(separator: "\n"))) }
        flush()
        return out
    }

    static func inline(_ s: String) -> AttributedString {
        (try? AttributedString(markdown: s, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))) ?? AttributedString(s)
    }
}

/// Pictures (and file chips) on a message, inline as thumbnails.
struct FileRow: View {
    let files: [ChatAttachedFile]
    let threadId: String
    let store: ClaudeTabStore
    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                // never two of one id: `ForEach` with a repeated id draws it twice (and SwiftUI warns of undefined results)
                ForEach(ChatAttachedFile.once(files), id: \.attachmentId) { f in TurnPicture(file: f, threadId: threadId, store: store) }
            }
        }
        .padding(.vertical, 4)
    }
}

struct TurnPicture: View {
    let file: ChatAttachedFile
    let threadId: String
    let store: ClaudeTabStore
    @State private var image: UIImage?
    @State private var tried = false
    @State private var open = false
    @Environment(\.claudeTabTheme) private var theme
    /// The reference app `SummaryBlockBody.maxPictureSide`.
    static let maxSide: CGFloat = 220
    var body: some View {
        Group {
            if file.isImage, let image {
                // The reference app's inline picture: the whole picture (fit, not cropped) up to 220 pt a side, 8 pt
                // corners and a 1 pt border; a tap opens it full screen.
                Button { open = true } label: {
                    Image(uiImage: image).resizable().scaledToFit()
                        .frame(maxWidth: Self.maxSide, maxHeight: Self.maxSide, alignment: .leading)
                        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                        .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).stroke(theme.border, lineWidth: 1))
                }
                .buttonStyle(.plain)
                .accessibilityLabel(file.name)
                .accessibilityHint("Opens a larger version")
                .accessibilityIdentifier("chatPicture")
            } else if file.isVideo {
                // A video is its first picture with a play mark, never a file chip; a tap plays it.
                ChatVideoTile(file: file, threadId: threadId, store: store)
            } else if file.isImage && !tried {
                // the picture's own size, so the conversation does not jump (and lose the bottom) when it arrives
                RoundedRectangle(cornerRadius: 8, style: .continuous).fill(theme.fadedText.opacity(0.08))
                    .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).stroke(theme.border, lineWidth: 1))
                    .overlay { ProgressView() }
                    .frame(width: Self.maxSide, height: Self.maxSide)
            } else {
                FileChip(name: file.name, isImage: file.isImage)
            }
        }
        .task(id: file.attachmentId) {
            guard file.isImage, !threadId.isEmpty else { return }
            image = await store.image(thread: threadId, file: file)
            tried = true
        }
        .fullScreenCover(isPresented: $open) {
            if let image { ChatPictureViewer(image: image, label: file.name) { open = false } }
        }
    }
}

/// A video on a sent message: its first picture (`ClaudeTabStore.videoPoster`), the whole frame fitted up to 220 pt a side
/// like a photo, with a play mark in the middle; a plain tile with the mark until the picture is had (or if it cannot
/// be). A tap reads the video back if it is not on the phone yet and plays it full screen.
struct ChatVideoTile: View {
    let file: ChatAttachedFile
    let threadId: String
    let store: ClaudeTabStore
    @State private var poster: UIImage?
    @State private var loading = false
    @State private var playURL: URL?
    @State private var failed = false
    @Environment(\.claudeTabTheme) private var theme

    var body: some View {
        Button { Task { await play() } } label: {
            ZStack {
                if let poster {
                    Image(uiImage: poster).resizable().scaledToFit()
                        .frame(maxWidth: TurnPicture.maxSide, maxHeight: TurnPicture.maxSide, alignment: .leading)
                } else {
                    RoundedRectangle(cornerRadius: 8, style: .continuous).fill(theme.fadedText.opacity(0.08))
                        .frame(width: TurnPicture.maxSide, height: TurnPicture.maxSide * 9 / 16)
                }
                if loading {
                    ProgressView().padding(14).background(.ultraThinMaterial, in: Circle())
                } else {
                    PlayMark()
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).stroke(theme.border, lineWidth: 1))
            .overlay(alignment: .bottomLeading) {
                if failed {
                    Text("Couldn't load the video").font(theme.chatCaption).foregroundStyle(theme.danger)
                        .padding(6).background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 6)).padding(6)
                }
            }
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Video, \(file.name)")
        .accessibilityHint("Plays the video")
        .accessibilityIdentifier("chatVideo")
        .task(id: "\(threadId)/\(file.attachmentId)") {     // a thread id that arrives later still loads it
            guard !threadId.isEmpty else { return }
            poster = await store.videoPoster(thread: threadId, file: file)
        }
        .fullScreenCover(item: Binding(get: { playURL.map(PlayableURL.init) }, set: { playURL = $0?.url })) { p in
            ChatVideoViewer(url: p.url, label: file.name) { playURL = nil }
        }
    }

    private func play() async {
        guard !loading, !threadId.isEmpty else { return }
        loading = true; failed = false
        defer { loading = false }
        guard let url = await store.videoFile(thread: threadId, file: file) else { failed = true; return }
        if poster == nil { poster = await store.videoPoster(thread: threadId, file: file, fetch: true) }
        playURL = url
    }
}

private struct PlayableURL: Identifiable { let url: URL; var id: String { url.path } }

/// The play mark on a video's picture: a white triangle on a dark frosted circle, as Photos draws it.
struct PlayMark: View {
    var size: CGFloat = 44
    var body: some View {
        Image(systemName: "play.fill")
            .font(.system(size: size * 0.4, weight: .semibold))
            .foregroundStyle(.white)
            .frame(width: size, height: size)
            .background(Circle().fill(.black.opacity(0.45)))
            .accessibilityHidden(true)
    }
}

/// A video full screen: the system player (play, pause, scrub, sound) on black, playing at once; the shared viewer Close.
struct ChatVideoViewer: View {
    let url: URL
    let label: String
    let onClose: () -> Void
    @Environment(\.claudeTabTheme) private var theme
    @State private var player: AVPlayer?

    var body: some View {
        ZStack(alignment: .topTrailing) {
            Color.black.ignoresSafeArea()
            VideoPlayer(player: player).ignoresSafeArea(edges: .bottom)
                .accessibilityLabel(label)
                .accessibilityIdentifier("chatVideoViewerPlayer")
            AppViewerCloseButton(ink: theme.viewerCloseInk) { onClose() }
                .padding(.horizontal, 10).padding(.top, 4)
                .accessibilityIdentifier("videoViewerClose")
        }
        .onAppear { let p = AVPlayer(url: url); player = p; p.play() }
        .onDisappear { player?.pause() }
        .accessibilityAction(.escape) { onClose() }
        // A CONTAINER, so the viewer itself is an element: without it SwiftUI only hands the id down to children that have
        // none, every child here has its own, and nothing answered to "chatVideoViewer" with the video on screen.
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("chatVideoViewer")
    }
}

/// A chat picture full screen, on the page colour: the shared zoomable viewer (AppDesign `PhotoViewerScreen`, the same engine
/// as every other full-screen photo in the apps): pinch to 5x where the fingers are, double-tap in and back, pan while zoomed,
/// swipe down to close; "Close" top right.
struct ChatPictureViewer: View {
    let image: UIImage
    let label: String
    let onClose: () -> Void
    @Environment(\.claudeTabTheme) private var theme

    var body: some View {
        PhotoViewerScreen(photos: [ZoomablePhoto(id: "chat-picture", preview: image, caption: label)],
                          closeInk: theme.viewerCloseInk, background: theme.background, showsCaptions: false,
                          darkChrome: false,
                          ids: PhotoViewerIDs(screen: "chatPictureViewer", close: "pictureViewerClose",
                                              image: "chatPictureViewerImage"),
                          onClose: onClose)
    }
}

struct FileChip: View {
    let name: String
    let isImage: Bool
    @Environment(\.claudeTabTheme) private var theme
    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: isImage ? "photo" : "doc").foregroundStyle(theme.fadedText)
            Text(name).font(theme.chatCaption).foregroundStyle(theme.text).lineLimit(1)
        }
        .padding(.horizontal, 10).padding(.vertical, 8)
        .background(theme.surface, in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(theme.border))
    }
}

/// A message on its way: a YOU block in faded ink, its pictures, and, if it failed, why and what to do.
struct PendingBlock: View {
    let store: ClaudeTabStore
    let pending: PendingSend
    @Environment(\.claudeTabTheme) private var theme
    /// Accepted by the server and waiting for the transcript to hold it: it reads as his sent message (HH:mm), not an error.
    private var timeWords: String {
        if pending.failed != nil { return "Not sent" }
        guard let at = pending.acceptedAt else { return "Sending…" }
        let f = DateFormatter(); f.dateFormat = "HH:mm"
        return f.string(from: Date(timeIntervalSince1970: at))
    }
    var body: some View {
        Block(speaker: theme.youLabel, time: timeWords, bar: theme.personColour(theme.me), dim: pending.failed == nil && pending.acceptedAt == nil) {
            if !pending.attachments.isEmpty {
                HStack(spacing: 8) {
                    ForEach(pending.attachments) { a in
                        if let img = store.localImage(a.localId) ?? (a.looksLikeImage ? UIImage(data: a.data) : nil) {
                            Image(uiImage: img).resizable().scaledToFill().frame(width: 80, height: 80)
                                .clipShape(RoundedRectangle(cornerRadius: 8))
                                .overlay { if ChatVideo.looksLikeVideo(a.name) { PlayMark(size: 30) } }
                        } else { FileChip(name: a.name, isImage: false) }
                    }
                }
                if pending.failed == nil, let p = store.uploadProgress[pending.clientId] { ProgressView(value: p).frame(width: 120) }
            }
            MarkdownText(text: pending.text)
            if let why = pending.failed {
                Text(why).font(theme.caption).foregroundStyle(theme.danger)
                HStack(spacing: 14) {
                    Button("Retry") { Task { await store.retry(pending.clientId) } }.accessibilityIdentifier("chatRetry")
                    if !pending.attachments.isEmpty { Button("Send without the files") { Task { await store.sendWithoutFiles(pending.clientId) } } }
                    Button("Remove", role: .destructive) { store.discard(pending.clientId) }
                }
                .font(theme.caption)
            }
        }
        .accessibilityElement(children: .contain).accessibilityIdentifier("chatMsgPending")
    }
}

/// The reference app's STATUS BLOCK beneath the latest turn (SummaryTranscriptView `indicatorRow` + `statusFooter` +
/// `StatusFooterLines`). While a turn runs, the working row: a still `ellipsis.circle.fill` (11 pt in a 14 pt frame, the
/// reference app chose a static glyph over a spinner), "Working ·" and the elapsed count in the faded ink, all 2 smaller
/// than the text. Under it the status card: "Replied 4m 37s ago" / "Sent …", "1 task running (1 agent)", one line per
/// agent, "Main agent: Opus 5.5", each one line of monospace 2 smaller than the text at 55% ink, scrolling sideways rather
/// than wrapping, on a frosted card, 12 / 10 pt inside. It ticks every second.
///
/// What it did (the tool steps) opens on a tap of the card. The reference app's card has no words saying so, so neither
/// does this one (the "N steps · tap to see" line was ours alone and is gone); VoiceOver still announces it as a button.
struct StatusBlock: View {
    let store: ClaudeTabStore
    @Environment(\.claudeTabTheme) private var theme
    @State private var showSteps = false

    var body: some View {
        let s = store.state
        TimelineView(.periodic(from: TimelineAnchor.start, by: 1)) { ctx in
            let now = ctx.date.timeIntervalSince1970
            let working = ChatStatus.workingLine(s.activity, busy: s.isBusy, jobElapsed: s.job?.elapsedS, now: now)
            let lines = ChatStatus.lines(s.activity, lastReplyAt: s.lastReplyAt, lastSentAt: s.lastSentAt, now: now)
            let steps = ChatRow.latestSteps(s.turns)
            if working != nil || !lines.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    if let working { workingRow(working) }
                    if !lines.isEmpty {
                        ScrollView(.horizontal, showsIndicators: false) {
                            VStack(alignment: .leading, spacing: 2) {
                                ForEach(Array(lines.enumerated()), id: \.offset) { _, l in
                                    Text(l).font(theme.chatMono).foregroundStyle(theme.statusInk)
                                        .lineLimit(1).fixedSize(horizontal: true, vertical: false)
                                }
                            }
                        }
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, 12).padding(.vertical, 10)
                        .background(StatusCardFace())
                        // a tap, not a Button: the lines scroll sideways and a Button around a ScrollView loses its taps to
                        // the scroll view
                        .contentShape(Rectangle())
                        .onTapGesture { if !steps.isEmpty { showSteps = true } }
                        .accessibilityElement(children: .combine)
                        .accessibilityAddTraits(steps.isEmpty ? [] : .isButton)
                        .accessibilityHint(steps.isEmpty ? "" : "Shows what it did")
                        .accessibilityAction { if !steps.isEmpty { showSteps = true } }
                        .accessibilityIdentifier("chatStatus")
                    }
                }
                .padding(.bottom, 12)
                .sheet(isPresented: $showSteps) { StepsSheet(steps: steps) }
            }
        }
    }

    /// `workingRow`: the glyph and the words in the dimmed ink, the count in the faded ink with steady digits.
    private func workingRow(_ line: String) -> some View {
        let parts = line.components(separatedBy: " · ")
        return HStack(spacing: 6) {
            Image(systemName: "ellipsis.circle.fill").font(.system(size: 11)).frame(width: 14, height: 14)
            Text(parts.count > 1 ? "Working ·" : line).font(theme.chatIndicator)
            if parts.count > 1 {
                Text(parts[1]).font(theme.chatIndicator.monospacedDigit()).foregroundStyle(theme.fadedText)
            }
        }
        .foregroundStyle(theme.dimText)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(parts.count > 1 ? "Working. \(parts[1])" : line)
        .accessibilityIdentifier("chatWorking")
    }
}

/// The reference app's frosted status card (`OwlkaGlassBackground`, not elevated): the thin material at 55%, a faint
/// white wash from top to bottom, and a soft lit sweep from the top-left corner, 10 pt corners, no border.
struct StatusCardFace: View {
    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 10, style: .continuous)
        ZStack {
            shape.fill(.ultraThinMaterial)
            shape.fill(LinearGradient(colors: [.white.opacity(0.12), .white.opacity(0.05), .white.opacity(0.09)],
                                      startPoint: .top, endPoint: .bottom))
            shape.fill(LinearGradient(stops: [.init(color: .white.opacity(0.20), location: 0),
                                              .init(color: .white.opacity(0.0), location: 0.42),
                                              .init(color: .white.opacity(0.0), location: 0.62),
                                              .init(color: .white.opacity(0.18), location: 1)],
                                      startPoint: .topLeading, endPoint: .bottomTrailing))
                .blendMode(.screen)
        }
        .opacity(0.55)
        .shadow(color: .black.opacity(0.06), radius: 6, y: 2)
        .allowsHitTesting(false)
    }
}

/// What it did, on tap: each tool step in plain words, newest last.
struct StepsSheet: View {
    let steps: [ChatTurn]
    /// `mcp__sample__create` reads as "create"; built-in tools keep their names (Bash, Read, Agent).
    static func toolName(_ raw: String?) -> String {
        guard let raw, !raw.isEmpty else { return "Step" }
        if raw.hasPrefix("mcp__"), let last = raw.components(separatedBy: "__").last, !last.isEmpty {
            return last.replacingOccurrences(of: "_", with: " ")
        }
        return raw
    }
    @Environment(\.claudeTabTheme) private var theme
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        NavigationStack {
            List(Array(steps.enumerated()), id: \.offset) { _, t in
                VStack(alignment: .leading, spacing: 3) {
                    HStack {
                        Image(systemName: t.payload?.ok == false ? "xmark.circle" : "checkmark.circle")
                            .foregroundStyle(t.payload?.ok == false ? theme.danger : theme.muted)
                        Text(StepsSheet.toolName(t.tool)).font(theme.headline).foregroundStyle(theme.text)
                        Spacer()
                        Text(TranscriptView.time(t.at)).font(theme.caption).foregroundStyle(theme.muted)
                    }
                    SelectableAttributedText(attributed: NSAttributedString(string: t.text, attributes: [
                        .font: UIFont.monospacedSystemFont(ofSize: theme.bodySize - 1, weight: .regular),
                        .foregroundColor: UIColor(theme.muted)]))
                }
            }
            .navigationTitle("What it did")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }
        .presentationDetents([.medium, .large])
    }
}

/// The one line under the conversation while steps wait for the user in Owlka: plain text in the caption style behind the small
/// attention dot. The card itself is in Owlka, so the line carries "Open in Owlka" (review C10: it used to name the place with no way
/// to get there). Owlka registers the `owlka` URL scheme; on a phone without Owlka the open is refused and the line says the step is
/// waiting on the phone that has it, instead of a button that does nothing.
struct OwlkaWaitingLine: View {
    let text: String
    @Environment(\.claudeTabTheme) private var theme
    @Environment(\.openURL) private var openURL
    @State private var notOnThisPhone = false

    static let owlkaURL = URL(string: "owlka://")!

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                Circle().fill(theme.attention).frame(width: 8, height: 8)
                Text(text).font(theme.caption).foregroundStyle(theme.text)
                Spacer(minLength: 0)
                if !notOnThisPhone {
                    Button("Open in Owlka") {
                        openURL(Self.owlkaURL) { accepted in if !accepted { notOnThisPhone = true } }
                    }
                    .font(theme.caption)
                    .accessibilityIdentifier("chatOpenInOwlka")
                }
            }
            if notOnThisPhone {
                Text("Owlka isn't on this phone. The step is waiting in Owlka on the phone that has it.")
                    .font(theme.caption).foregroundStyle(theme.text)
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("chatOwlkaWaiting")
    }
}

/// A REQUEST HANDED TO OWLKA (phone-12): "HANDED TO OWLKA", the request in his words, the five stages with their times, one
/// line for the current stage, Open in Owlka, and Send again when the server offers it. Status only: the approval is in Owlka.
public struct OwlkaJobCard: View {
    let job: ChatOwlkaJob
    var now: Date? = nil
    let onResend: () -> Void
    @Environment(\.claudeTabTheme) private var theme
    @Environment(\.openURL) private var openURL
    @State private var notOnThisPhone = false
    /// A settled card (done, failed, never picked up) starts as one line; a tap opens it, a tap on its title shuts it again.
    @State private var expanded = false

    public init(job: ChatOwlkaJob, now: Date? = nil, onResend: @escaping () -> Void) {
        self.job = job; self.now = now; self.onResend = onResend
    }

    static let green = Color(red: 0.2, green: 0.70, blue: 0.40)
    static let amber = Color(red: 0.89, green: 0.64, blue: 0.0)
    static func clock(_ t: Double) -> String {
        let f = DateFormatter(); f.dateFormat = "HH:mm"
        return f.string(from: Date(timeIntervalSince1970: t))
    }

    public var body: some View {
        if job.isSettled && !expanded {
            collapsed
        } else {
            full
        }
    }

    /// One line: the owl mark, the request, how it ended, and a chevron. Nothing is dropped: the tap shows the whole card.
    private var collapsed: some View {
        // OPENED WITHOUT ANIMATION. An animated open froze the app for good: the card grew frame by frame inside the
        // conversation's lazy, bottom-anchored list, and the main thread never left that update (a sample of the hung app:
        // 100% in one SwiftUI transaction placing the list's rows). Proven on the simulator: the same sweep test froze with
        // `withAnimation` and ran to the end without it; an earlier stay in `TranscriptScroll.move` was not enough. Closing
        // is instant too, for the same reason.
        Button { expanded = true } label: {
            HStack(spacing: 10) {
                Text("O").font(.custom("Montserrat-Bold", size: 14)).foregroundStyle(Color(red: 0.85, green: 0.15, blue: 0.4))
                    .frame(width: 28, height: 28)
                    .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(Color(red: 1, green: 0.9, blue: 0.93)))
                VStack(alignment: .leading, spacing: 1) {
                    Text("\u{201C}\(job.title)\u{201D}").font(.custom("Montserrat-SemiBold", size: 14)).foregroundStyle(theme.text).lineLimit(1)
                    Text("Handed to Owlka. \(job.settledWord)").font(theme.caption).foregroundStyle(theme.muted)
                }
                Spacer(minLength: 4)
                Image(systemName: "chevron.down").font(.system(size: 12, weight: .semibold)).foregroundStyle(theme.muted)
            }
            .padding(.horizontal, 12).padding(.vertical, 8)
            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(theme.surface))
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(theme.border, lineWidth: 1))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Handed to Owlka: \(job.title). \(job.settledWord). Tap to open.")
        .accessibilityIdentifier("chatJobCardCollapsed-\(job.id)")
    }

    private var full: some View {
        TimelineView(.periodic(from: TimelineAnchor.start, by: 30)) { ctx in
            let at = (now ?? ctx.date).timeIntervalSince1970
            VStack(alignment: .leading, spacing: 14) {
                HStack(alignment: .top, spacing: 12) {
                    Text("O").font(.custom("Montserrat-Bold", size: 18)).foregroundStyle(Color(red: 0.85, green: 0.15, blue: 0.4))
                        .frame(width: 36, height: 36)
                        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(Color(red: 1, green: 0.9, blue: 0.93)))
                    VStack(alignment: .leading, spacing: 2) {
                        Text("HANDED TO OWLKA").font(.custom("Montserrat-SemiBold", size: 11)).tracking(1).foregroundStyle(theme.muted)
                        Text("\u{201C}\(job.title)\u{201D}").font(.custom("Montserrat-SemiBold", size: 16)).foregroundStyle(theme.text)
                            .lineLimit(expanded ? nil : 6)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if job.isSettled {
                        Spacer(minLength: 4)
                        Button { expanded = false } label: {      // instant, as opening (see `collapsed`)
                            Image(systemName: "chevron.up").font(.system(size: 13, weight: .semibold)).foregroundStyle(theme.muted)
                                .frame(width: 36, height: 36).contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("Close this card")
                        .accessibilityIdentifier("chatJobCollapse")
                    }
                }
                stages(job.steps(now: at, clock: Self.clock))
                if !job.line.isEmpty || job.failed != nil {
                    Text(job.failed ?? job.line).font(.custom("Montserrat-Regular", size: 14)).foregroundStyle(theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(12).frame(maxWidth: .infinity, alignment: .leading)
                        .background(RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .fill(job.stage == .waitingForYou || job.failed != nil || job.stalled ? Self.amber.opacity(0.15) : theme.border.opacity(0.35)))
                        .accessibilityIdentifier("chatJobLine")
                }
                if notOnThisPhone {
                    Text("Owlka isn't on this phone. The request is in Owlka on the phone that has it.")
                        .font(theme.caption).foregroundStyle(theme.text)
                } else {
                    Button { openURL(OwlkaWaitingLine.owlkaURL) { ok in if !ok { notOnThisPhone = true } } } label: {
                        Label("Open in Owlka", systemImage: "arrow.up.forward.square")
                            .font(.custom("Montserrat-SemiBold", size: 16)).foregroundStyle(theme.tabActiveText)
                            .frame(maxWidth: .infinity).padding(.vertical, 12)
                            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(theme.tabActive))
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("chatJobOpenInOwlka")
                }
                if job.resend {
                    Button(action: onResend) {
                        Text("Send again").font(.custom("Montserrat-SemiBold", size: 15)).foregroundStyle(theme.text)
                            .frame(maxWidth: .infinity).padding(.vertical, 10)
                            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(theme.border, lineWidth: 1.5))
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("chatJobResend")
                }
            }
            .padding(16)
            .background(RoundedRectangle(cornerRadius: 18, style: .continuous).fill(theme.surface))
            .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous).stroke(theme.accent.opacity(0.45), lineWidth: 1.5))
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("chatJobCard-\(job.id)")
    }

    private func stages(_ steps: [(ChatOwlkaJob.Stage, ChatOwlkaJob.StepState)]) -> some View {
        HStack(alignment: .top, spacing: 0) {
            ForEach(Array(steps.enumerated()), id: \.offset) { i, step in
                VStack(spacing: 6) {
                    ZStack {
                        HStack(spacing: 0) {
                            Rectangle().fill(i == 0 ? .clear : lineColour(steps[i - 1].1, step.1)).frame(height: 2)
                            Rectangle().fill(i == steps.count - 1 ? .clear : lineColour(step.1, steps[i + 1].1)).frame(height: 2)
                        }
                        dot(step.1)
                    }
                    .frame(height: 30)
                    Text(step.0.title).font(.custom("Montserrat-SemiBold", size: 12)).foregroundStyle(ink(step.1))
                        .multilineTextAlignment(.center).lineLimit(2).minimumScaleFactor(0.8)
                    switch step.1 {
                    case .done(let t), .current(let t):
                        Text(t).font(.custom("Montserrat-Regular", size: 11)).foregroundStyle(ink(step.1)).multilineTextAlignment(.center)
                    case .toCome: EmptyView()
                    }
                }
                .frame(maxWidth: .infinity)
                .accessibilityElement(children: .combine)
            }
        }
        .accessibilityIdentifier("chatJobStages")
    }

    @ViewBuilder private func dot(_ s: ChatOwlkaJob.StepState) -> some View {
        switch s {
        case .done:
            Circle().fill(Self.green).frame(width: 26, height: 26)
                .overlay(Image(systemName: "checkmark").font(.system(size: 12, weight: .bold)).foregroundStyle(.white))
        case .current:
            Circle().fill(Self.amber).frame(width: 26, height: 26)
                .background(Circle().fill(Self.amber.opacity(0.2)).frame(width: 34, height: 34))
        case .toCome:
            Circle().stroke(theme.border, lineWidth: 2).frame(width: 24, height: 24).background(Circle().fill(theme.surface))
        }
    }

    private func lineColour(_ a: ChatOwlkaJob.StepState, _ b: ChatOwlkaJob.StepState) -> Color {
        if case .done = a { if case .toCome = b { return theme.border }; return Self.green }
        return theme.border
    }

    private func ink(_ s: ChatOwlkaJob.StepState) -> Color {
        switch s { case .done: return Self.green; case .current: return Color(red: 0.55, green: 0.42, blue: 0.0); case .toCome: return theme.muted }
    }
}

/// "Retry" under an Owlka note whose step was approved but did not run. Chip tier with dark ink, like the other buttons.
struct OwlkaRetryButton: View {
    let action: () -> Void
    @Environment(\.claudeTabTheme) private var theme
    var body: some View {
        Button(action: action) {
            Text("Retry")
                .font(.custom("Montserrat-SemiBold", size: theme.bodySize, relativeTo: .body))
                .foregroundStyle(theme.tabActiveText)
                .padding(.horizontal, 14).padding(.vertical, 7)
                .background(RoundedRectangle(cornerRadius: AppRadius.control, style: .continuous).fill(theme.tabActive))
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("chatOwlkaRetry")
    }
}

/// A FIXED start for the transcript's ticking timelines. `.periodic(from: .now, ...)` written in a view body makes a NEW
/// schedule, starting at a new "now", on every render; after the Owlka hand-over card was opened in the UX sweep the app
/// answered nothing for 110 s. Ticks are the same either way: every N seconds.
enum TimelineAnchor {
    static let start = Date(timeIntervalSinceReferenceDate: 0)
}
#endif
