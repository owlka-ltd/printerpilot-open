import ClaudeTabUI
import SwiftUI

/// "Search both": one set of words, searched on Printables AND MakerWorld, one tab each.
///
/// Each tab is the site's own browser opened straight on the site's own results page (`ModelSite.searchURL`), so
/// sign-in, downloads and "Send to Make" are exactly what they are in the single-site browsers. Nothing is scraped and
/// nothing is requested that the customer's own search did not cause. Both tabs stay alive while one is showing, so
/// switching does not reload a results page.
///
/// THE WORDS ARE THE CUSTOMER'S OWN, and nothing here is curated. The AI shortlist lives in `AISearchSheet`; this view
/// is what that screen falls back to, with `notice` saying why, so an uncurated list is never shown as a chosen one.
struct SearchBothSheet: View {
    @EnvironmentObject private var app: AppModel
    @Environment(\.dismiss) private var dismiss
    let onSendToMake: (SiteBrowserModel.Handoff) -> Void
    /// Why the AI shortlist is not being shown, when this is the fallback for it. nil for a search the customer typed here.
    private let notice: String?
    @State private var draft = ""
    /// What was actually searched. nil until the customer asks.
    @State private var searched: String?
    @State private var shown: ModelSite = .printables

    /// `terms` skips the input box and searches at once (the AI-search fallback). `notice` is shown above the results.
    init(terms: String? = nil, notice: String? = nil, onSendToMake: @escaping (SiteBrowserModel.Handoff) -> Void) {
        self.onSendToMake = onSendToMake
        self.notice = notice
        _searched = State(initialValue: terms.flatMap(Self.terms))
    }

    var body: some View {
        if let terms = searched {
            VStack(spacing: 0) {
                if let notice {
                    Text(notice)
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, Theme.pad).padding(.top, Theme.pad)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("searchBothNotice")
                }
                AppSegmentedPicker("Site", selection: $shown) {
                    ForEach(ModelSite.standard) { Text($0.title).tag($0) }
                }
                .padding(Theme.pad)
                .accessibilityIdentifier("searchBothPicker")
                ZStack {
                    ForEach(ModelSite.standard) { site in
                        // The browser has no navigation stack of its own now (it is a pushed page elsewhere), so this
                        // sheet gives each tab one, and the way out the Done button used to be.
                        NavigationStack {
                            SiteBrowserView(site: site, search: terms, hubProvider: { [weak app] in app?.hub },
                                            onSendToMake: onSendToMake)
                                .toolbar {
                                    ToolbarItem(placement: .cancellationAction) {
                                        Button("Close") { dismiss() }.accessibilityIdentifier("searchBothClose")
                                    }
                                }
                        }
                            .opacity(shown == site ? 1 : 0)
                            .allowsHitTesting(shown == site)
                            .accessibilityHidden(shown != site)
                    }
                }
            }
        } else {
            NavigationStack {
                VStack(alignment: .leading, spacing: 14) {
                    Text("Type what you are after. PrinterPilot searches Printables and MakerWorld with the same words.")
                        .font(.ppBody).foregroundStyle(Theme.muted)
                    TextField("For example: dragon", text: $draft)
                        .font(.ppBody).textInputAutocapitalization(.never).autocorrectionDisabled()
                        .submitLabel(.search).onSubmit(go)
                        .padding(.horizontal, 14).padding(.vertical, 12)
                        .background(Capsule().fill(Theme.chartSurface))
                        .accessibilityIdentifier("searchBothField")
                    Button("Search both") { go() }
                        .ppPrimary()
                        .disabled(Self.terms(draft) == nil)
                        .accessibilityIdentifier("searchBothGo")
                    Spacer(minLength: 0)
                }
                .padding(Theme.pad)
                .ppScreen()
                .navigationTitle("Search both")
                .navigationBarTitleDisplayMode(.inline)
                // A visible way out before the first search; a gesture alone is not one.
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Close") { dismiss() }.accessibilityIdentifier("searchBothClose")
                    }
                }
            }
        }
    }

    private func go() { searched = Self.terms(draft) }

    /// The trimmed words, or nil when there is nothing to search for.
    static func terms(_ raw: String) -> String? {
        let t = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return t.isEmpty ? nil : t
    }
}
