import Foundation
import os
import SwiftUI
import WebKit

/// THE PHONE AS THE BROWSER, for the requests only the customer's own session can make.
///
/// When the hub has no cleared browser for a site, or the call needs the customer's own sign-in (a MakerWorld download, either
/// site's likes / collections / downloads), it answers `409 fetch_via_client` (contract: "Model sites, native"). The phone then
/// makes that ONE request from the site's own origin in a hidden web view that shares `WKWebsiteDataStore.default()` with the
/// in-app browser and `SiteCookieKeeper`, so a sign-in or a Cloudflare check the customer completed there is the session used
/// here. The raw answer goes back to the hub's `/normalise`.
///
/// WHAT THIS NEVER DOES: change the User-Agent (it is the system web view's own), answer a bot check, or retry one. A 401, a 403
/// or an answer that is not JSON means the site wants a PERSON: the caller shows the site's own page for them, and asks once
/// more only after they close it.
///
/// THREAT MODEL: accidents (a site changes shape, a session expires, a loop). The origin and path come from the paired hub,
/// which already holds everything this request could reach; the guard below only keeps an ordinary mistake (a hub bug naming
/// another host) from loading a page that is neither site.
struct SiteClientAnswer: Equatable {
    var status: Int
    var body: Data
    var contentType: String

    /// The site answered with data. Anything else (401/403, a challenge page, a sign-in page) needs the customer.
    var isJSON: Bool {
        guard (200..<300).contains(status) else { return false }
        if contentType.lowercased().contains("json") { return true }
        return (try? JSONSerialization.jsonObject(with: body, options: [.fragmentsAllowed])) != nil
    }

    var needsPerson: Bool { status == 401 || status == 403 || ((200..<300).contains(status) && !isJSON) }
}

/// Makes one request in the customer's own web session for a site. A protocol so the orchestration can be tested without WebKit.
@MainActor
protocol SiteClientFetching: AnyObject {
    func fetch(_ request: SiteClientFetch) async throws -> SiteClientAnswer
}

enum SiteFetchError: Error, Equatable {
    /// The hub named an origin that is neither site. Never loaded.
    case notASite(String)
    /// The page could not be loaded at all (offline, or it never finished).
    case couldNotLoad(String)
}

/// The real one: a hidden `WKWebView` per site, kept for the life of the app so the origin is loaded once.
@MainActor
final class WKSiteSessionFetcher: NSObject, SiteClientFetching, WKNavigationDelegate {
    static let shared = WKSiteSessionFetcher()

    private var webs: [ModelSite: WKWebView] = [:]
    private var waiting: [ObjectIdentifier: CheckedContinuation<Void, Error>] = [:]
    private static let log = Logger(subsystem: "com.owlkaltd.printerpilot", category: "site-session")

    func fetch(_ request: SiteClientFetch) async throws -> SiteClientAnswer {
        guard let origin = URL(string: request.origin), origin.scheme == "https", let site = ModelSite.owning(origin) else {
            throw SiteFetchError.notASite(request.origin)
        }
        let web = try await page(for: site, origin: origin)
        // `credentials: 'include'` sends the session cookies; the request is same-origin with the page, so the site sees
        // exactly what its own page would send. The body is passed as an argument, never spliced into the script.
        let script = """
        const init = { method: method, credentials: 'include', headers: { 'Accept': 'application/json' } };
        if (body !== null) { init.body = body; init.headers['Content-Type'] = 'application/json'; }
        const r = await fetch(path, init);
        const text = await r.text();
        return { status: r.status, type: r.headers.get('content-type') || '', text: text };
        """
        let path = request.path.hasPrefix("/") ? request.path : "/" + request.path
        let args: [String: Any] = ["method": (request.method ?? "GET").uppercased(), "path": path,
                                   "body": request.body.map { $0 as Any } ?? NSNull()]
        let raw = try await web.callAsyncJavaScript(script, arguments: args, in: nil, contentWorld: .defaultClient)
        guard let dict = raw as? [String: Any] else { throw SiteFetchError.couldNotLoad("The page did not answer.") }
        let status = (dict["status"] as? NSNumber)?.intValue ?? 0
        let text = dict["text"] as? String ?? ""
        Self.log.info("site session \(site.rawValue, privacy: .public) \(path, privacy: .public) -> \(status)")
        return SiteClientAnswer(status: status, body: Data(text.utf8), contentType: dict["type"] as? String ?? "")
    }

    /// The site's origin loaded in a hidden web view, so a fetch from it is same-origin with the site's own pages.
    private func page(for site: ModelSite, origin: URL) async throws -> WKWebView {
        if let web = webs[site], ModelSite.owning(web.url) == site, !web.isLoading { return web }
        let web = webs[site] ?? {
            let config = WKWebViewConfiguration()
            config.websiteDataStore = .default()      // THE SAME STORE as the in-app browser: its sign-in is ours.
            let w = WKWebView(frame: CGRect(x: 0, y: 0, width: 390, height: 844), configuration: config)
            w.navigationDelegate = self
            return w
        }()
        webs[site] = web
        try await withCheckedThrowingContinuation { (c: CheckedContinuation<Void, Error>) in
            waiting[ObjectIdentifier(web)] = c
            web.load(URLRequest(url: origin, timeoutInterval: 30))
        }
        return web
    }

    private func finish(_ web: WKWebView, _ error: Error?) {
        guard let c = waiting.removeValue(forKey: ObjectIdentifier(web)) else { return }
        if let error { c.resume(throwing: SiteFetchError.couldNotLoad(error.localizedDescription)) } else { c.resume() }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { finish(webView, nil) }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { finish(webView, error) }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        finish(webView, error)
    }
}

/// The demo hub's stand-in: answers as a signed-in session would, without touching either site.
@MainActor
final class MockSiteSessionFetcher: SiteClientFetching {
    var answers: [SiteClientAnswer] = []
    private(set) var calls: [SiteClientFetch] = []
    func fetch(_ request: SiteClientFetch) async throws -> SiteClientAnswer {
        calls.append(request)
        if !answers.isEmpty { return answers.removeFirst() }
        if request.path.contains("/f3mf") {
            return SiteClientAnswer(status: 200, body: Data(#"{"name":"model.3mf","url":"https://makerworld.bblmw.com/mock/model.3mf"}"#.utf8),
                                    contentType: "application/json")
        }
        return SiteClientAnswer(status: 200, body: Data(#"{"hits":[]}"#.utf8), contentType: "application/json")
    }
}

/// UI tests on the made-up workshop only: never reaches a site. Every request is "could not load".
@MainActor
final class OfflineSiteSessionFetcher: SiteClientFetching {
    /// "Not signed in" (a 401), as a site answers a session with no account: the app then shows the site's sign-in page, which under
    /// test is the workshop's made-up one, and says "sign in" where he has to.
    func fetch(_ request: SiteClientFetch) async throws -> SiteClientAnswer {
        SiteClientAnswer(status: 401, body: Data(), contentType: "")
    }
}

/// Something went wrong, as ONE sentence and a way through. Every refusal on these screens is one of these, and every one of them
/// carries a web page to open instead: never a dead end.
struct SiteProblem: Equatable, Identifiable {
    var id: String { sentence }
    var sentence: String
    var webURL: URL
    /// True when the hub could not be reached at all, so saved copies are worth offering.
    var offline: Bool = false
    /// The site wants the customer signed in (or to show it a person). The "Mine" lists turn this into a sign-in button.
    var needsSignIn: Bool = false

    static func from(_ error: Error, site: ModelSite) -> SiteProblem {
        let home = site.homeURL
        if let b = error as? SiteBackedOff {
            return SiteProblem(sentence: b.sentence.isEmpty ? "\(site.title) is busy right now." : b.sentence,
                               webURL: b.fallbackUrl.flatMap(URL.init(string:)) ?? home)
        }
        if error is SiteNeedsPerson {
            return SiteProblem(sentence: "\(site.title) wants you to sign in, or to show it you are a person, before it will answer. "
                                + "Open it on \(site.title) to do that.", webURL: site.signInURL, needsSignIn: true)
        }
        if let f = error as? SiteFetchError {
            switch f {
            case .notASite: return SiteProblem(sentence: "Your hub asked for a page that isn't on \(site.title), so it was not opened.", webURL: home)
            case .couldNotLoad: return SiteProblem(sentence: "\(site.title) didn't load. Check this phone's connection.", webURL: home, offline: true)
            }
        }
        if let h = error as? HubError {
            switch h {
            case .notFound:
                return SiteProblem(sentence: "Your hub can't show \(site.title) here yet. Update the PrinterPilot hub on your Mac.", webURL: home)
            case .transport, .notConfigured:
                return SiteProblem(sentence: "Can't reach your hub, so \(site.title) can't be shown here.", webURL: home, offline: true)
            case .decoding:
                return SiteProblem(sentence: "Your hub's answer about this wasn't in a shape this app knows. Update PrinterPilot, or open it on \(site.title).",
                                   webURL: home)
            case .killSwitch:
                return SiteProblem(sentence: "Your hub has paused PrinterPilot's work, so it isn't fetching \(site.title) right now.", webURL: home)
            default:
                let words = h.message
                return SiteProblem(sentence: words.isEmpty ? "\(site.title) didn't answer." : words, webURL: home)
            }
        }
        if error is DecodingError {
            return SiteProblem(sentence: "Your hub's answer about \(site.title) wasn't in a shape this app knows. Update the app or the hub.", webURL: home)
        }
        return SiteProblem(sentence: "\(site.title) didn't answer.", webURL: home)
    }
}

/// The site still wanted a person after the customer was shown its page once. Not retried again.
struct SiteNeedsPerson: Error, Equatable { var site: ModelSite }

extension ModelSite {
    /// The site's own sign-in page, shown in the in-app browser when a session request is refused.
    ///
    /// MEASURED in a real Chrome window (DevTools port), not guessed. The earlier version of this comment said "NOT
    /// MEASURED", and the MakerWorld path it carried was wrong: `makerworld.com/en/sign-in` loads MakerWorld's "404".
    ///  * MakerWorld: the site's own "Log In" button goes to the Bambu Lab account page with a `ticket` return address on
    ///    makerworld.com. This is that exact address (`/en/` instead of `/en-gb/`); it loads "Sign In | Bambu Lab".
    ///    The way back (MakerWorld's own ticket address, then its home page) is the site's own; it was not exercised with
    ///    a real account.
    ///  * Printables: `/login` is only the return address of its sign-in, and ends on the home page. The real sign-in is
    ///    a button that builds a one-off address on account.prusa3d.com (PKCE, state), so the home page, where "Login"
    ///    sits, is what opens.
    ///  * Thingiverse `/login` and MyMiniFactory `/login`: load their own sign-in forms.
    var signInURL: URL {
        switch self {
        case .makerworld:
            return URL(string: "https://bambulab.com/en/sign-in?ticket=1&to=https%3A%2F%2Fmakerworld.com%2Fapi%2Fsign-in%2Fticket%3Fto%3Dhttps%253A%252F%252Fmakerworld.com%252Fen")!
        case .printables: return URL(string: "https://www.printables.com/")!
        case .thingiverse: return URL(string: "https://www.thingiverse.com/login")!
        case .myminifactory: return URL(string: "https://www.myminifactory.com/login")!
        }
    }

    var origin: String {
        switch self {
        case .makerworld: return "https://makerworld.com"
        case .printables: return "https://www.printables.com"
        case .thingiverse: return "https://www.thingiverse.com"
        case .myminifactory: return "https://www.myminifactory.com"
        }
    }
}

/// A sign-in the customer is being asked for. The sheet shows the site's own page; closing it resumes the request once.
struct SiteSignInRequest: Identifiable, Equatable {
    let id = UUID()
    var site: ModelSite
}

/// Runs a hub call that may come back as `fetch_via_client`, and owns the sign-in sheet. One per site screen stack.
@MainActor
final class SiteSession: ObservableObject {
    let hubProvider: () -> HubAPI?
    let fetcher: SiteClientFetching
    @Published var signIn: SiteSignInRequest?
    private var signInWaiter: CheckedContinuation<Void, Never>?
    /// How many times the sign-in sheet was shown. Read by tests.
    private(set) var signInCount = 0
    private let defaults: UserDefaults

    init(hubProvider: @escaping () -> HubAPI?, fetcher: SiteClientFetching? = nil, defaults: UserDefaults = .standard) {
        self.hubProvider = hubProvider
        let hub = hubProvider()
        // UI TESTS against the made-up workshop (`--uitesting --seed-live-hub`): the phone must never load a real site, so a
        // `fetch_via_client` answer is met by an offline fetcher (the site "didn't load") instead of a hidden web view.
        let args = ProcessInfo.processInfo.arguments
        let sandboxed = args.contains("--uitesting") && args.contains("--seed-live-hub")
        let chosen: SiteClientFetching
        if let fetcher { chosen = fetcher }
        else if hub?.isMock ?? false { chosen = MockSiteSessionFetcher() }
        else if sandboxed { chosen = OfflineSiteSessionFetcher() }
        else { chosen = WKSiteSessionFetcher.shared }
        self.fetcher = chosen
        self.defaults = defaults
    }

    var hub: HubAPI? { hubProvider() }

    /// Shows the site's own sign-in page and waits until the customer closes it. `signInClosed` resumes.
    func askToSignIn(_ site: ModelSite) async {
        signInWaiter?.resume()
        signInCount += 1
        await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
            signInWaiter = c
            signIn = SiteSignInRequest(site: site)
        }
    }

    func signInClosed() {
        signIn = nil
        let w = signInWaiter
        signInWaiter = nil
        w?.resume()
    }

    /// The phone's session answered at least once for this site, so "Mine" can be offered (it would work).
    func sessionWorks(_ site: ModelSite) -> Bool { defaults.bool(forKey: "siteSessionWorked.\(site.rawValue)") }
    private func noteSessionWorked(_ site: ModelSite) { defaults.set(true, forKey: "siteSessionWorked.\(site.rawValue)") }

    /// THE 409 PATH. Calls `call`; if the hub answers `fetch_via_client`, makes that request in the phone's session, shows
    /// the sign-in page ONCE if the site wants a person, and posts the raw answer to `/normalise`, decoding it as `T`.
    func run<T: Decodable>(_ site: ModelSite, as type: T.Type, context: [String: String] = [:],
                           _ call: (HubAPI) async throws -> T) async throws -> T {
        guard let hub else { throw HubError.notConfigured }
        do {
            return try await call(hub)
        } catch let instruction as SiteClientFetch {
            let answer = try await sessionAnswer(site, instruction)
            let kind = SiteNormaliseKind(rawValue: instruction.kind ?? "") ?? Self.defaultKind(for: T.self)
            let data = try await hub.siteNormalise(site: site.rawValue, kind: kind, payload: answer.body,
                                                   context: SitesWire.mergedContext(hub: instruction.context, caller: context))
            return try HubCoding.decode(T.self, from: data)
        }
    }

    /// One request in the phone's session, with at most ONE sign-in in between. `quietly` never shows the sign-in page: a site
    /// that wants a person throws `SiteNeedsPerson` instead, for a caller that was not asked for (the "how many fit" line).
    func sessionAnswer(_ site: ModelSite, _ instruction: SiteClientFetch, quietly: Bool = false) async throws -> SiteClientAnswer {
        var answer = try await fetcher.fetch(instruction)
        if answer.needsPerson {
            if quietly { throw SiteNeedsPerson(site: site) }
            await askToSignIn(site)
            answer = try await fetcher.fetch(instruction)
            if answer.needsPerson { throw SiteNeedsPerson(site: site) }
        }
        // Not a person question (a 404 or a 5xx from the site): said as the site's error, with the web page as the way through.
        guard answer.isJSON else {
            throw HubError.server(status: answer.status, message: "\(site.title) answered with an error (\(answer.status)).")
        }
        noteSessionWorked(site)
        return answer
    }

    /// MakerWorld's signed file address for one print profile, fetched in the phone's own session (a download needs a
    /// signed-in MakerWorld account). Read from the site's `url`; when the site's shape is not that, the hub's `/normalise`
    /// is asked to find it.
    /// `quietly`: never open the sign-in page (see `sessionAnswer`).
    func makerWorldDownloadURL(profileId: String, quietly: Bool = false) async throws -> String {
        let instruction = SiteClientFetch(site: ModelSite.makerworld.rawValue, origin: ModelSite.makerworld.origin, method: "GET",
                                          path: "/api/v1/design-service/instance/\(SitesWire.seg(profileId))/f3mf?type=download",
                                          body: nil, kind: SiteNormaliseKind.download.rawValue)
        let answer = try await sessionAnswer(.makerworld, instruction, quietly: quietly)
        if let obj = try? JSONSerialization.jsonObject(with: answer.body) as? [String: Any],
           let url = obj["url"] as? String, url.hasPrefix("https://") { return url }
        guard let hub else { throw HubError.notConfigured }
        let data = try await hub.siteNormalise(site: ModelSite.makerworld.rawValue, kind: .download, payload: answer.body,
                                               context: SitesWire.mergedContext(hub: nil, caller: ["profile_id": profileId]))
        let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any]
        guard let url = (obj?["download_url"] ?? obj?["url"]) as? String, url.hasPrefix("https://") else {
            throw HubError.server(status: 422, message: "MakerWorld didn't give a file for that print profile. Open it on MakerWorld to download it there.")
        }
        return url
    }

    private static func defaultKind<T>(for type: T.Type) -> SiteNormaliseKind {
        if T.self == SiteModelPage.self { return .model }
        if T.self == SiteCommentPage.self { return .comments }
        return .cards
    }
}
