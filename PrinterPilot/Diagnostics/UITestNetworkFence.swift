#if DEBUG
import Foundation
import ObjectiveC
import WebKit

/// UI TESTS ONLY: NOTHING LEAVES THIS MAC. The UX sweep drives the app against the made-up workshop on 127.0.0.1, and a
/// test that taps "Look again", opens a model site or loads a picture must never reach the real relay, MakerWorld,
/// Printables or anything else. Active only in a DEBUG build launched with `--uitesting` and `PP_TEST_NETWORK_FENCE`
/// naming a log file; a release build does not contain this file.
///
/// What it fences, measured against the app's code:
/// - every `URLSession` request: `URLSession.shared` through `URLProtocol.registerClass`, and every session built from
///   `URLSessionConfiguration.default` / `.ephemeral` (SiteImages, ArrivalSheet, the printer streams, RelayLink, the camera)
///   because those two getters are swapped to add the fence first;
/// - every `WKWebView.load(_:)` (the model-site browser and SiteSession's hidden pages), which shows an "offline in UI
///   tests" page instead.
/// A refused request fails as "not connected to the internet" and is written to the log as one JSON line
/// `{"t", "url", "via"}`, so a sweep can fail on it. Loopback (127.0.0.1, localhost, ::1) and non-network schemes (file,
/// data, about) pass. NOT fenced: URLSession WebSocket tasks (URLProtocol does not see them; the only one is the relay's,
/// whose address comes from the hub, which on the workshop is loopback) and sub-resources inside an allowed loopback page.
enum UITestNetworkFence {
    nonisolated(unsafe) private(set) static var logPath: String?
    private static let queue = DispatchQueue(label: "UITestNetworkFence")

    static func startIfAsked() {
        guard logPath == nil, ProcessInfo.processInfo.arguments.contains("--uitesting"),
              let p = ProcessInfo.processInfo.environment["PP_TEST_NETWORK_FENCE"], !p.isEmpty else { return }
        logPath = p
        if !FileManager.default.fileExists(atPath: p) { FileManager.default.createFile(atPath: p, contents: nil) }
        URLProtocol.registerClass(FenceProtocol.self)
        swapClassGetter(#selector(getter: URLSessionConfiguration.default), #selector(getter: URLSessionConfiguration.fenced_default))
        swapClassGetter(#selector(getter: URLSessionConfiguration.ephemeral), #selector(getter: URLSessionConfiguration.fenced_ephemeral))
        if let a = class_getInstanceMethod(WKWebView.self, #selector(WKWebView.load(_:) as (WKWebView) -> (URLRequest) -> WKNavigation?)),
           let b = class_getInstanceMethod(WKWebView.self, #selector(WKWebView.fenced_load(_:))) {
            method_exchangeImplementations(a, b)
        }
    }

    private static func swapClassGetter(_ original: Selector, _ fenced: Selector) {
        guard let a = class_getClassMethod(URLSessionConfiguration.self, original),
              let b = class_getClassMethod(URLSessionConfiguration.self, fenced) else { return }
        method_exchangeImplementations(a, b)
    }

    static func allowed(_ url: URL?) -> Bool {
        guard let url, let scheme = url.scheme?.lowercased() else { return true }
        guard ["http", "https", "ws", "wss"].contains(scheme) else { return true }
        let host = (url.host ?? "").lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
        return host == "127.0.0.1" || host == "localhost" || host == "::1"
    }

    static func record(_ url: URL?, via: String) {
        guard let path = logPath,
              let data = try? JSONSerialization.data(withJSONObject: ["t": Date().timeIntervalSince1970,
                                                                      "url": url?.absoluteString ?? "", "via": via],
                                                     options: [.sortedKeys]) else { return }
        queue.async {
            guard let h = FileHandle(forWritingAtPath: path) else { return }
            h.seekToEndOfFile(); h.write(data); h.write(Data([0x0A])); try? h.close()
        }
    }
}

final class FenceProtocol: URLProtocol {
    override class func canInit(with request: URLRequest) -> Bool { !UITestNetworkFence.allowed(request.url) }
    override class func canInit(with task: URLSessionTask) -> Bool {
        guard let r = task.currentRequest ?? task.originalRequest else { return false }
        return canInit(with: r)
    }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        UITestNetworkFence.record(request.url, via: "urlsession")
        client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet))
    }
    override func stopLoading() {}
}

extension URLSessionConfiguration {
    /// After the swap these names hold the ORIGINAL getters, so calling them here gets the real configuration.
    @objc class var fenced_default: URLSessionConfiguration { fence(Self.fenced_default) }
    @objc class var fenced_ephemeral: URLSessionConfiguration { fence(Self.fenced_ephemeral) }
    private static func fence(_ c: URLSessionConfiguration) -> URLSessionConfiguration {
        c.protocolClasses = [FenceProtocol.self] + (c.protocolClasses ?? []).filter { $0 != FenceProtocol.self }
        return c
    }
}

extension WKWebView {
    /// After the swap this name holds the ORIGINAL `load(_:)`.
    @objc func fenced_load(_ request: URLRequest) -> WKNavigation? {
        if UITestNetworkFence.allowed(request.url) { return fenced_load(request) }
        UITestNetworkFence.record(request.url, via: "webview")
        let host = request.url?.host ?? "that site"
        return loadHTMLString("<html><body style='font-family:-apple-system;padding:24px'><h2>Offline in UI tests</h2>"
                              + "<p>\(host) was not loaded: the UX sweep never leaves this Mac.</p></body></html>", baseURL: nil)
    }
}
#endif
