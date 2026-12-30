import Foundation
import WebKit

// MAKERWORLD AND PRINTABLES: KEEPING THE CUSTOMER SIGNED IN.
//
// WHAT WAS MEASURED (iOS 26.3 simulator, real launches of the real app), not assumed:
//  * The browser already used WebKit's DEFAULT website data store, which is the persistent one. A cookie with an
//    expiry date written there survives the app being quit and launched again (`cf_clearance`, the Cloudflare
//    "I am a person" pass, did, with an expiry a year out).
//  * A cookie with NO expiry date -- a "session cookie" -- does NOT survive. After a quit and relaunch it is gone.
//    Nothing in this app clears anything; that is how WebKit treats a cookie the site did not give a life to.
// So a site that keeps its login in a session cookie signs the customer out every time the app is quit, and the
// app cannot tell whether MakerWorld or Printables does, because that needs a real signed-in account to look at.
// What it CAN do is give such a cookie a life, which is what `SiteCookieKeeper` does for the two sites' own
// domains. It touches the cookie's expiry and nothing else: it reads no value into the app, stores nothing
// elsewhere, and the site still decides whether its own session is valid.
//
// There is deliberately NO sign-out here, and no "do we think they are signed in" guess. The site shows whether
// the customer is signed in and the customer signs out on the site, as in any browser.

/// How long a session cookie on one of the two sites is kept alive. Long, because "stay signed in" is the request;
/// the site's own server still ends a session it considers expired.
enum SiteCookieKeeper {
    static let lifetime: TimeInterval = 180 * 24 * 3600

    /// Cloudflare's cookies by name: `cf_*`, `__cf*` (`__cf_bm`, `__cflb`, ...) and the clearance cookie.
    static func isCloudflare(_ name: String) -> Bool {
        let n = name.lowercased()
        return n.hasPrefix("cf_") || n.hasPrefix("__cf") || n == "cf_clearance"
    }

    /// The same cookie with an expiry, or nil when it should be left alone: it already has an expiry, or it does not
    /// belong to MakerWorld, Printables or their account providers (so Cloudflare's and everyone else's are untouched).
    static func persistentCopy(of cookie: HTTPCookie, now: Date = Date()) -> HTTPCookie? {
        guard cookie.expiresDate == nil else { return nil }
        // NEVER CLOUDFLARE'S. A bot-check pass scoped to a session is Cloudflare's own decision about how long to trust
        // the visitor; extending it would override a security choice we have committed not to touch (we surface checks,
        // never circumvent them). `cf_clearance` carries its own expiry anyway, so excluding these loses nothing.
        if isCloudflare(cookie.name) { return nil }
        let host = cookie.domain.trimmingCharacters(in: CharacterSet(charactersIn: "."))
        guard ModelSite.allCases.contains(where: { $0.ownsRecord(named: host) }) else { return nil }
        guard var p = cookie.properties else { return nil }
        p.removeValue(forKey: .discard)
        p.removeValue(forKey: .maximumAge)
        p[.expires] = now.addingTimeInterval(lifetime)
        return HTTPCookie(properties: p)
    }

    /// Gives every session cookie in `store` that belongs to the two sites a life. Safe to call as often as cookies
    /// change: the copy has an expiry, so it is not picked up again.
    @MainActor static func keepAll(in store: WKHTTPCookieStore) async {
        for cookie in await store.allCookies() {
            if let kept = persistentCopy(of: cookie) { await store.setCookie(kept) }
        }
    }
}
