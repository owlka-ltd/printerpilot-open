import SwiftUI
import WebKit

/// The real MakerWorld or Printables website, inside PrinterPilot, with the download captured.
///
/// JUST THE SITE. So this is a PAGE of the app (pushed, with the system back button), not a sheet; it carries no search box of
/// ours, no sign-in narration and no sign-out button. The site's own search is the search, and the site says whether the customer
/// is signed in.
///
/// SIGN-IN IS THE SITE'S OWN. The customer types their password into the real page; this app never sees
/// it and stores nothing secret, so there is nothing to put in the Keychain. The session lives in
/// WebKit's default website data store, which survives relaunches, so they sign in once. A session cookie (one with
/// no expiry) does not survive a relaunch in WebKit, so `SiteCookieKeeper` gives the two sites' such cookies a life.
///
/// A BOT CHECK IS THE SITE'S TOO. A Cloudflare "are you a person" page is an ordinary page in this web view, which
/// fills the screen, so the customer sees it and answers it. Nothing here tries to get past one.
///
/// POLITE BY CONSTRUCTION: nothing here makes a request the customer did not cause. No crawling, no
/// background fetching, no undocumented endpoint. The User-Agent is the system browser's own, unaltered.
struct SiteBrowserView: View {
    @Environment(\.dismiss) private var dismiss
    @StateObject private var model: SiteBrowserModel
    @StateObject private var controller = SiteWebController()
    @State private var exporting = false
    /// Called with the model that reached the Library, just before this sheet closes. Make opens it.
    private let onSendToMake: (SiteBrowserModel.Handoff) -> Void
    /// True where the page is pushed on a tab's stack and the floating tab bar is drawn over its foot; sheets have no tab bar.
    private let clearsTabBar: Bool
    /// False where the receiver of the hand-over closes the screens itself (Make's site stack: `SiteNavContext`).
    private let closesItselfAfterHandoff: Bool

    /// `onSendToMake` has NO DEFAULT, on purpose. It used to default to `{ _ in }`, and Settings took the default: the
    /// download ran, the model reached the Library, the browser closed, and nothing opened. A caller has to say what
    /// "Send to Make" does where it is.
    init(site: ModelSite, search: String? = nil, open: URL? = nil, hubProvider: @escaping () -> HubAPI?,
         clearsTabBar: Bool = false, closesItselfAfterHandoff: Bool = true,
         onSendToMake: @escaping (SiteBrowserModel.Handoff) -> Void) {
        self.clearsTabBar = clearsTabBar
        self.closesItselfAfterHandoff = closesItselfAfterHandoff
        _model = StateObject(wrappedValue: SiteBrowserModel(site: site, search: search, open: open, hubProvider: hubProvider))
        self.onSendToMake = onSendToMake
    }

    /// It has no navigation container of its own: it is pushed onto Make's (or, for Search both, wrapped by that sheet), so the
    /// system back button is the way back and the page looks like part of the app.
    var body: some View {
        VStack(spacing: 0) {
            statusBar
            if !model.choices.isEmpty { choiceList }
            SiteWebView(model: model, controller: controller)
                .accessibilityIdentifier("siteWebView-\(model.site.id)")
        }
        .navigationTitle(model.site.title)
        .navigationBarTitleDisplayMode(.inline)
        // "Send to Make" MEANS Make. The model is in the Library and the hub has already said what it was
        // prepared for, so there is nothing left to do here: hand it over and close.
        .onChange(of: model.handoff?.id) { _, _ in
            guard let h = model.handoff else { return }
            onSendToMake(h)
            if closesItselfAfterHandoff { dismiss() }
        }
        // Sign-in with Google, Apple or Facebook opens a popup; it is shown here, in a second web view that
        // shares this one's website data, so the session lands where the browser can use it.
        .sheet(item: $controller.popup, onDismiss: { controller.popupDidDismiss() }) { popup in
            SitePopupSheet(popup: popup, onCancel: { controller.popup = nil })
        }
        .sheet(isPresented: $exporting) {
            if let url = model.heldCopy { ModelFileExporter(url: url) }
        }
        // Back, Forward, the add menu and Home sit in a bar of their own ABOVE the floating tab bar. As a `.bottomBar` toolbar they
        // were drawn at the same height as the tab bar, so a tap on Home landed on a tab.
        .safeAreaInset(edge: .bottom, spacing: 0) {
            HStack(spacing: 22) {
                Button { controller.webView?.goBack() } label: { Image(systemName: "chevron.backward") }
                    .accessibilityLabel("Back")
                    .accessibilityIdentifier("chevron.backward")
                Button { controller.webView?.goForward() } label: { Image(systemName: "chevron.forward") }
                    .accessibilityLabel("Forward")
                    .accessibilityIdentifier("chevron.forward")
                Spacer()
                SiteAddActions(hubProvider: model.hubProvider, webView: { [weak controller] in controller?.webView })
                Button { controller.webView?.load(URLRequest(url: model.homeURL)) } label: { Image(systemName: "house") }
                    .accessibilityLabel("\(model.site.title) home")
                    .accessibilityIdentifier("house")
            }
            .padding(.horizontal, Theme.pad).padding(.top, 10).padding(.bottom, clearsTabBar ? 96 : 10)       // clear of the floating tab bar when there is one
            .frame(maxWidth: .infinity)
            .background(.bar)
        }
    }

    /// What is happening with a download, and the Bambu-phone-app warning. NOTHING ELSE: no sign-in state (the site
    /// shows that), and no row at all when there is nothing to say.
    @ViewBuilder private var statusBar: some View {
        let status = model.statusSentence
        let warning = model.promo.warning
        if status != nil || warning != nil {
            let failed: Bool = { if case .failed = model.phase { return true } else { return false } }()
            VStack(alignment: .leading, spacing: 4) {
                if let status {
                    HStack(spacing: 8) {
                        Text(status)
                            .font(.ppCaption)
                            .foregroundStyle(failed ? Theme.text : Theme.muted)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("siteStatus")
                        Spacer(minLength: 0)
                        if model.heldCopy != nil, !isBusy { saveCopyMenu }
                        if !isBusy {
                            Button("OK") { model.dismissStatus() }.font(.ppCaptionSemi)
                        }
                    }
                }
                // LOUD, NOT SILENT: when the Bambu-phone-app check could not run, or saw something it could not deal
                // with, say so. There is no matching "all clear" line: the check cannot prove a page is clean.
                if let warning {
                    Text(warning).font(.ppCaption).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("sitePromoWarning")
                }
            }
            .padding(.horizontal, Theme.pad).padding(.vertical, 8)
            .background(failed ? Theme.tintMark : Theme.surface)
        }
    }

    /// SECONDARY: the file is already in PrinterPilot. This is for also keeping a copy somewhere else. "Save to Files"
    /// reaches iCloud Drive (and so the Mac) and Google Drive when its app is installed; Share reaches AirDrop.
    private var saveCopyMenu: some View {
        Menu {
            Button { exporting = true } label: { Label("Save to Files, iCloud Drive or Google Drive", systemImage: "folder") }
            if let url = model.heldCopy {
                ShareLink(item: url) { Label("Share or AirDrop to a Mac", systemImage: "square.and.arrow.up") }
            }
        } label: {
            Text("Save a copy").font(.ppCaption)
        }
        .accessibilityIdentifier("siteSaveCopy")
    }

    /// A zip with several models: one row each. Tapping adds that model; the list stays so another can follow.
    private var choiceList: some View {
        ScrollView {
            VStack(spacing: 0) {
                ForEach(model.choices) { entry in
                    Button { Task { await model.addFromArchive(entry) } } label: {
                        HStack {
                            Text(entry.fileName).font(.ppCaption).foregroundStyle(Theme.text).lineLimit(1)
                            Spacer(minLength: 8)
                            Text(ByteCountFormatter.string(fromByteCount: Int64(entry.size), countStyle: .file))
                                .font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                        .padding(.horizontal, Theme.pad).padding(.vertical, 10)
                        .contentShape(Rectangle())
                    }
                    .disabled(isBusy)
                    .accessibilityIdentifier("siteZipChoice")
                    Divider()
                }
            }
        }
        .frame(maxHeight: 220)
        .background(Theme.surface)
    }

    private var isBusy: Bool { model.isBusy }
}

/// Holds the web view so the toolbar can drive it.
@MainActor
final class SiteWebController: ObservableObject {
    weak var webView: WKWebView?
    /// The sign-in popup, while one is open.
    @Published var popup: SitePopup?

    /// Called when the popup sheet goes away by any route (Cancel, swipe, or the page closing it).
    func popupDidDismiss() { popup?.web.stopLoading(); popup = nil }
}

struct SiteWebView: UIViewRepresentable {
    let model: SiteBrowserModel
    let controller: SiteWebController

    func makeCoordinator() -> Coordinator { Coordinator(model: model) }

    /// Whether a response is a file to download or a page to show. ONE function for the main web view and the popup
    /// (`SitePopup`), because the popup once had no answer at all and a download opened there vanished.
    /// A page that merely LOOKS like a download (an image, a script) is `.page` and is shown.
    nonisolated static func responsePolicy(_ response: URLResponse, canShow: Bool) -> WKNavigationResponsePolicy {
        let http = response as? HTTPURLResponse
        let disposition = http?.value(forHTTPHeaderField: "Content-Disposition")?.lowercased() ?? ""
        let kind = SiteDownload.classify(url: response.url,
                                         suggestedFilename: response.suggestedFilename,
                                         isAttachment: disposition.hasPrefix("attachment"),
                                         canShow: canShow)
        return kind == .page ? .allow : .download
    }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        // The DEFAULT store persists cookies and local storage across launches. That is the whole of
        // "stay signed in".
        config.websiteDataStore = .default()
        // No User-Agent suffix: see `ModelSite.homeURL` for the measurement that showed one stops
        // Printables loading behind its Cloudflare check.
        // Hides MakerWorld's "Open in Bambu Handy" upsell. Cosmetic; see `SitePromoSuppression`.
        config.userContentController.addUserScript(SitePromoSuppression.userScript())
        config.userContentController.add(context.coordinator, name: SitePromoSuppression.messageName)
        config.userContentController.add(context.coordinator, name: SitePromoSuppression.reportMessageName)
        config.userContentController.add(context.coordinator, name: SitePromoSuppression.tapMessageName)
        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = context.coordinator
        web.uiDelegate = context.coordinator
        context.coordinator.controller = controller
        web.allowsBackForwardNavigationGestures = true
        context.coordinator.attach(web)
        controller.webView = web
        web.load(URLRequest(url: model.startURL))
        return web
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {}

    /// The page was left: stop what is running and remove the temp folders.
    static func dismantleUIView(_ uiView: WKWebView, coordinator: Coordinator) {
        MainActor.assumeIsolated { coordinator.teardown() }
    }

    @MainActor
    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate, WKScriptMessageHandler, WKHTTPCookieStoreObserver {
        weak var controller: SiteWebController?
        let model: SiteBrowserModel
        private let tracker: SiteDownloadTracker<ObjectIdentifier>
        private var live: [ObjectIdentifier: WKDownload] = [:]
        private weak var web: WKWebView?

        init(model: SiteBrowserModel) {
            self.model = model
            self.tracker = SiteDownloadTracker(site: model.site)
        }

        /// Keeps the two sites' session cookies alive across relaunches (see `SiteCookieKeeper`).
        func attach(_ web: WKWebView) {
            self.web = web
            let store = web.configuration.websiteDataStore.httpCookieStore
            store.add(self)
            Task { @MainActor in await SiteCookieKeeper.keepAll(in: store) }
        }

        nonisolated func cookiesDidChange(in cookieStore: WKHTTPCookieStore) {
            Task { @MainActor in await SiteCookieKeeper.keepAll(in: cookieStore) }
        }

        func teardown() {
            web?.configuration.websiteDataStore.httpCookieStore.remove(self)
            web?.configuration.userContentController.removeScriptMessageHandler(forName: SitePromoSuppression.messageName)
            web?.configuration.userContentController.removeScriptMessageHandler(forName: SitePromoSuppression.reportMessageName)
            web?.configuration.userContentController.removeScriptMessageHandler(forName: SitePromoSuppression.tapMessageName)
            let keys = tracker.cancelAll()
            for k in keys { live[k]?.cancel { _ in } }
            live.removeAll()
            // The held copy and any open zip go with the page, on the NEXT main-actor turn: this runs inside SwiftUI's
            // own teardown (dismantleUIView), and setting the model's @Published properties there is a simultaneous
            // access that aborts the app (crash, UX sweep: closing the browser after a download).
            let model = self.model
            Task { @MainActor in model.cleanUp() }
        }

        // MARK: Navigation

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                     decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
            // Only web addresses, and never an App Store page. A deep link into another app (Bambu Handy, Bambu
            // Studio) or an App Store link would take the customer out of PrinterPilot, so it is not followed.
            switch SiteNavigationPolicy.decide(action.request.url) {
            case .allow: break
            case .cancel:
                decisionHandler(.cancel)
                // SAY SO. A refused tap that printed nothing was indistinguishable from a dead button.
                if SiteNavigationPolicy.shouldDivert(isLinkTap: action.navigationType == .linkActivated,
                                                     isMainFrame: action.targetFrame?.isMainFrame == true),
                   let say = SiteNavigationPolicy.refusalSentence(for: action.request.url, site: model.site) {
                    model.downloadFailed(say)
                }
                return
            case .divertToMake:
                // A link to Bambu Handy. Not followed, and not a dead tap: it does the Send-to-Make action.
                decisionHandler(.cancel)
                // ONLY a real tap in the main frame starts a download. The same refusal also fires for iframes,
                // redirects and scripted `location=` changes, which the customer never made; those are just
                // cancelled. Genuine taps are also covered by the page script's click path.
                if SiteNavigationPolicy.shouldDivert(isLinkTap: action.navigationType == .linkActivated,
                                                    isMainFrame: action.targetFrame?.isMainFrame == true) {
                    divertToMake(webView)
                }
                return
            }
            decisionHandler(action.shouldPerformDownload ? .download : .allow)
        }

        // MARK: Is the Bambu-phone-app suppression actually running here?

        func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
            if ModelSite.owning(webView.url) == model.site { model.pageStarted() }
        }

        /// ASKS THE PAGE, a moment after it settles (the site draws its promos after load), for the script's report.
        /// An answer of nothing means the script is not running on this page, which is said, never assumed fine.
        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            guard model.site == .makerworld, ModelSite.owning(webView.url) == .makerworld else { return }
            Task { @MainActor [weak self, weak webView] in
                // A slow page is waited for, up to about 15 s. One that is STILL loading by then was not checked, and
                // that is said (as "could not check"), never left to read as fine.
                for _ in 0..<6 {
                    try? await Task.sleep(nanoseconds: 2_500_000_000)
                    guard let self, let webView, ModelSite.owning(webView.url) == .makerworld else { return }
                    if webView.isLoading { continue }
                    let answer = try? await webView.evaluateJavaScript(SitePromoSuppression.reportJS)
                    self.model.promoReport(PromoReport.parse(answer))
                    return
                }
                self?.model.promoReport(nil)
            }
        }

        func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                     decisionHandler: @escaping @MainActor (WKNavigationResponsePolicy) -> Void) {
            decisionHandler(SiteWebView.responsePolicy(response.response, canShow: response.canShowMIMEType))
        }

        func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
            adopt(download, from: webView)
        }

        func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
            adopt(download, from: webView)
        }

        fileprivate func adopt(_ d: WKDownload, from web: WKWebView) {
            d.delegate = self
            live[ObjectIdentifier(d)] = d
            tracker.begin(ObjectIdentifier(d), page: web.url, title: web.title)
        }

        // MARK: Diverting Bambu Handy links

        /// Starts the page's own download (which `decidePolicyFor response` / the download delegate import), or SAYS
        /// that it could not. A tap never does nothing. Does not depend on recognising their markup: the search for
        /// a download control is a best effort, and failing it produces a sentence, not silence.
        func divertToMake(_ webView: WKWebView) {
            webView.evaluateJavaScript("window.\(SitePromoSuppression.hook) ? window.\(SitePromoSuppression.hook).send() : false") { [weak self] result, _ in
                if (result as? Bool) != true { Task { @MainActor in self?.model.downloadFailed(SiteDivert.notFoundSentence(site: self?.model.site ?? .makerworld)) } }
            }
        }

        func userContentController(_ c: WKUserContentController, didReceive message: WKScriptMessage) {
            if message.name == SitePromoSuppression.messageName { model.downloadFailed(SiteDivert.notFoundSentence(site: model.site)) }
            if message.name == SitePromoSuppression.reportMessageName { model.promoReport(PromoReport.parse(message.body)) }
            if message.name == SitePromoSuppression.tapMessageName { model.sendTapped((message.body as? String) ?? "") }
        }

        // MARK: Popups (sign in with Google, Apple, Facebook)

        /// `window.open` and `target=_blank` land here. A web view with no answer drops them silently, which is
        /// why "log in with other accounts" did nothing. The popup is built from the configuration WebKit hands
        /// us, which carries this web view's website data store, so a session made in the popup is the browser's.
        func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                     for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
            guard let controller, SiteNavigationPolicy.allows(navigationAction.request.url) else { return nil }
            // A popup opened from inside a popup is not offered a third window.
            controller.popup?.web.stopLoading()
            // A file the page sends to the popup (`window.open(signedUrl)`, `target=_blank`) is taken by THIS coordinator,
            // which owns the download delegate, the tracker and the hub import. The popup is closed: it would be blank.
            let popup = SitePopup(configuration: configuration, onDownload: { [weak controller, weak self] d, popupWeb in
                guard let self else { d.cancel { _ in }; return }
                self.adopt(d, from: self.web ?? popupWeb)
                Task { @MainActor in controller?.popup = nil }
            }) { [weak controller, weak self] in
                controller?.popup = nil
            }
            controller.popup = popup
            return popup.web
        }

        // MARK: Downloads

        func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                      suggestedFilename: String, completionHandler: @escaping @MainActor (URL?) -> Void) {
            switch tracker.decide(ObjectIdentifier(download), suggestedFilename: suggestedFilename, url: response.url) {
            case .save(let dest):
                model.downloadStarted(dest.lastPathComponent)
                completionHandler(dest)
            case .refuse(let message):
                if !message.isEmpty { model.downloadFailed(message) }
                completionHandler(nil)          // nil cancels the download: nothing is written
            }
        }

        func downloadDidFinish(_ download: WKDownload) {
            let key = ObjectIdentifier(download)
            live[key] = nil
            guard let e = tracker.finished(key), let file = e.file else { return }
            let model = self.model
            Task { await model.captured(file: file, filename: e.name, pageURL: e.page, pageTitle: e.title) }
        }

        func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
            let key = ObjectIdentifier(download)
            live[key] = nil
            if let say = tracker.failed(key, error: error) { model.downloadFailed(say) }
        }
    }
}

// MARK: - Sign-in popup

/// The second web view for a sign-in popup. Built from the configuration WebKit passes to
/// `createWebViewWith`, which carries the opener's website data store: the same cookies and storage, so a
/// sign-in finished here is the browser's. `webViewDidClose` (the page calling `window.close()`, which is how
/// these flows end) dismisses it.
@MainActor
final class SitePopup: NSObject, Identifiable, WKNavigationDelegate, WKUIDelegate {
    let id = UUID()
    let web: WKWebView
    private let onClose: () -> Void
    private let onDownload: @MainActor (WKDownload, WKWebView) -> Void

    /// `onDownload` receives a download the popup's page turned into a file. Without it the file is dropped without a
    /// word, which is what the popup did until every hook below existed.
    init(configuration: WKWebViewConfiguration,
         onDownload: @escaping @MainActor (WKDownload, WKWebView) -> Void = { d, _ in d.cancel { _ in } },
         onClose: @escaping () -> Void) {
        self.web = WKWebView(frame: .zero, configuration: configuration)
        self.onClose = onClose
        self.onDownload = onDownload
        super.init()
        web.navigationDelegate = self
        web.uiDelegate = self
    }

    func webViewDidClose(_ webView: WKWebView) { onClose() }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
        guard SiteNavigationPolicy.allows(action.request.url) else { decisionHandler(.cancel); return }
        decisionHandler(action.shouldPerformDownload ? .download : .allow)
    }

    /// A file served to the popup (a signed address opened with `window.open`) is a download, as in the main view.
    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping @MainActor (WKNavigationResponsePolicy) -> Void) {
        decisionHandler(SiteWebView.responsePolicy(response.response, canShow: response.canShowMIMEType))
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        onDownload(download, webView)
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        onDownload(download, webView)
    }

    /// No further windows from inside a sign-in popup.
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? { nil }
}

private struct SitePopupSheet: View {
    let popup: SitePopup
    let onCancel: () -> Void

    var body: some View {
        NavigationStack {
            PopupWebHost(web: popup.web)
                .navigationTitle("Sign in")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Cancel", action: onCancel).accessibilityIdentifier("sitePopupCancel")
                    }
                }
        }
    }
}

private struct PopupWebHost: UIViewRepresentable {
    let web: WKWebView
    func makeUIView(context: Context) -> WKWebView { web }
    func updateUIView(_ uiView: WKWebView, context: Context) {}
}

// The "save to" picker is `ModelFileExporter` in `AdaptFlowView.swift`: the same control follows the file when
// the browser hands a model to Make, so there is one of it rather than two that can drift apart.
