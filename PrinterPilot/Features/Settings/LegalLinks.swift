import Foundation

/// The legal pages and the support address of whoever publishes this build. They are SETTINGS with no default: the keys
/// `PPPrivacyURL`, `PPTermsURL` and `PPSupportEmail` in `Info.plist`. A blank one hides its row in Settings.
enum LegalLinks {
    static var privacy: URL? { page(Bundle.main.object(forInfoDictionaryKey: "PPPrivacyURL")) }
    static var terms: URL? { page(Bundle.main.object(forInfoDictionaryKey: "PPTermsURL")) }
    static var supportEmail: String? { email(Bundle.main.object(forInfoDictionaryKey: "PPSupportEmail")) }

    /// Only an https page opens; anything else counts as not set.
    static func page(_ value: Any?) -> URL? {
        guard let s = (value as? String)?.trimmingCharacters(in: .whitespaces), let u = URL(string: s),
              u.scheme == "https", u.host?.isEmpty == false else { return nil }
        return u
    }

    static func email(_ value: Any?) -> String? {
        guard let s = (value as? String)?.trimmingCharacters(in: .whitespaces), s.contains("@") else { return nil }
        return s
    }

    /// Opens the Mail app with the address and a subject already filled in.
    static func mail(to address: String) -> URL {
        var c = URLComponents()
        c.scheme = "mailto"
        c.path = address
        c.queryItems = [URLQueryItem(name: "subject", value: "PrinterPilot")]
        return c.url!
    }
}
