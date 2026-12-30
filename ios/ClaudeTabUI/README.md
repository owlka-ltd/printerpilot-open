# ClaudeTabUI

The reference app's iOS chat as one Swift package, for every app whose backend runs the shared `hub/claude_tab` engine: the apps
that share it.

What it draws, mirroring the reference app iOS source named in each view's comment:

| The reference app | Here |
| --- | --- |
| `TmuxTabPill` + `TerminalView+TmuxTabs` | `TabStrip`: numbered cards (ordinal bold 13, 7 pt status symbol, title up to 3 lines, 140-170 wide, 54 tall), 44 pt "+" card, long-press Rename / Close, always one tab |
| `SummaryTranscriptView.blockRow` | `TranscriptView` / `Block`: YOU / CLAUDE blocks, 4 pt left rule, name bold 3 pt under the text size, HH:mm 5 pt under, markdown, inline pictures (fit, 220 pt max, 8 pt corners, border) |
| `indicatorRow` + `statusFooter` + `StatusFooterLines` + `wireFacts` | `StatusBlock` + `ChatStatus`: "Working · 4m 48s" (still glyph), then a frosted card: "Replied 4m 37s ago", "N tasks running (M agents)", per-agent rows, "Main agent: Opus 5.5", monospace, one line each, scrolling sideways. Tool steps open on a tap of the card |
| `nothingRow` | `NothingRow`: loading, could-not-open and errors as a sentence with an info mark (spinner while opening) and a "Try again" capsule. A new tab is an empty page |
| `SkipToBottomOverlay` | `SkipToBottomButton`: 36 pt round chip, bottom right, once scrolled 96 pt up |
| `TranscriptImageViewer` | `ChatPictureViewer`: pinch to 4x, double-tap 2x, drag down to close, "Close" |
| `SplitTerminalView+Composer` | `Composer`: 56 pt staged chips (× / Sending / Ready / Didn't send), 46 x 42 paperclip (Take Photo / Photo Library / Choose File), a one-line box that grows to six lines (not the reference app's fixed 148 pt box), 44 pt round send, follow-ups while working. No Stop |
| ask cards | `CardView`: inline, Approve / Not now |

Sizes come from ONE number, the chat text size (`ClaudeTabTheme.bodySize`, the reference app's default 14), by the reference app's
`SummaryTypeScale`; see `ClaudeTabTheme.chatBody` and its neighbours.

Not carried over, on purpose: the reference app's top menu row (computer picker, inbox, search, menu), the extra-keyboard palette
and the Live (ElevenLabs) button.

Keyboard: a drag down the conversation or a tap on it dismisses the keyboard. There is no floating "Done" pill (removed: the
reference app has none).

## AppDesign: the one design system (any app, chat or not)

One look across the apps that share it, and quick to swap. The module is the `AppDesign` target (re-exported by `ClaudeTabUI`):

| File | What |
| --- | --- |
| `DesignTokens.swift` | the numbers, testable on a Mac: `AppRadius` (control 8, top-bar button 9, container 20), `AppDepth`, `AppSpace` (margin 16, top bar 12, gap 10, control 36), `AppLogo` (63, 36 beside a title), `AppTypeRole` (the type scale, Montserrat), `AppColour` (one colour, light + dark hex), `AppTheme` (an app's colour roles) |
| `Colour.swift` | `Color(AppColour)`, `AppTheme.chromeStyle` / `.controls`, `.appTheme(_:)`, `AppTabBar.install()` |
| `TopBar.swift` | `AppTopBar` / `.appTopBar(...)`: the logo bare at the left, squared 36 pt chips at the right |
| `Components.swift` | `Font.app(role)`, `AppLitFace`, `AppButtonStyle` (+ `.appPrimaryButton` / `.appSecondaryButton` / `.appSmallButton`), `AppChoiceChip`, `AppSegmentedPicker` (a drop-in for `Picker` + `.segmented`, still a segmented control to VoiceOver and UI tests), `AppTag`, `AppBanner`, `.appCard` |

**Adopting it is one values file and one line.** Put every colour in one file as `AppColour`s and gather the roles in an
`AppTheme` (another app: its own code; PrinterPilot: `PrinterPilot/Design/Theme.swift`), then at the root:

```swift
WindowGroup { RootView().appTheme(MyPalette.theme) }
```

Shapes, shading, type, spacing and components then need nothing more from the app. Each app has a colour-lint test that
fails if a hex colour is written outside its one colour file.

## Targets

* `ClaudeTabCore` — the wire models (claude_tab `/v1/chat/*`), the reducer `ChatState`, the status words `ChatStatus`, the
  attachment plan, and `ChatAPI` over an injected `ChatTransport`. No UIKit: `swift test` here runs its tests on macOS.
* `ClaudeTabUI` — `ClaudeTabStore` (observable) and `ClaudeTabScreen`. iOS only.
* `VideoPrep` — Owlka's video compression before upload (`VideoTranscoder.swift` is a copy of Owlka's at d24217e2; the
  orchestration is `VideoPrep.prepare`). A picked video is staged as a FILE, compressed (long side 1280, ~1.5 Mbit/s, HEVC),
  and is never held to the photo limit: the server's `begin` sets a video's limit. Swift 5 mode, as in Owlka: AVFoundation's
  async loads awaited from Swift 6 code crashed `swift test` here (signal 11), so the UI target calls this module for them.

## Adopting it

```swift
struct MyTransport: ChatTransport {
    func send(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data { ... }
    // optional: status(of:) and message(for:) when your client throws its own error type (default reads ChatHTTPError)
}
let store = ClaudeTabStore(transport: MyTransport(), draftsKey: "myapp.chat.drafts")
ClaudeTabScreen(store: store, customRow: { turn, isLatest in nil }, composerAccessory: nil)
    .environment(\.claudeTabTheme, ClaudeTabTheme(productName: "My App", ...))
```

Extension points: `store.customKinds` + `customRow` (turns the app draws itself, e.g. PrinterPilot's `proposal`),
`claudeFooter` (drawn inside a CLAUDE block under its words: a question's choices, a refusal's fix), `turn.payloadJSON` /
`turn.decodePayload(_:)` (any payload key the package does not model), `store.maxAttachmentBytes`,
`composerAccessory` (a view above the box), `store.extraSendBody` (extra keys on each send, e.g. `context`),
`store.prefill(_:)`, `store.open(threadId:)` (a push).

Accessibility ids (stable, UI tests rely on them): `chatTabStrip`, `chatTab-<thread id>`, `chatTab-new`, `chatTranscript`,
`chatMsgYou`, `chatMsgClaude`, `chatStatus`, `chatWorking`, `chatCard`, `chatCardApprove`, `chatCardDecline`,
`composerField`, `composerSend`, `composerStop`, `composerAttach`, `composerStaged`,
`composerStagedReady`.

## How each app references it

* **PrinterPilot**: in-repo, `ios/ClaudeTabUI`.
* **Another app in its own repo**: an `XCLocalSwiftPackageReference` with a `relativePath` to this folder.

## Server fields it reads

All optional; an absent field shows nothing, never zero. Threads: `thread_id`, `title`, `title_locked`, `created`, `updated`,
`status`, `session`, `job_id`, `activity`, and `next_from` on a size-paged thread read (the store keeps asking until it is null).
Jobs: `state`, `note`, `elapsed_s`, `live_text`, `steps`, `activity`. `activity`: `working`, `turn_started_at`, `last_reply_at`,
`last_sent_at`, `tasks`, `agents`, `agents_detail[]` (`description`, `model`, `started_at`), `model`. Customer turns:
`payload.who`, `payload.attached_files` (or `attached_file`). Sends carry `files: [{attachment_id}]` plus `file` (the first) for
older servers. Rename is `PATCH /v1/chat/threads/<id>` `{"title"}`. There are no card routes: every card goes to the owner through
the reference app. The package shows `activity.owlka_waiting` (`[{id, title, delivered}]`) as
one line, and an assistant turn with `payload.kind == "owlka"` and `event == "approved_not_run"` gets a Retry button that sends
`payload.retry_text` as an ordinary message.
