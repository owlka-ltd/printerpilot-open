import SwiftUI

/// What the phone KNOWS about its sign-in to one model site. Only a real signed request earns `.signedIn`.
enum ConnectionStatus: Equatable {
    case checking
    case signedIn
    case notSignedIn
    /// The request could not be made or the site answered something that says nothing about the sign-in (no network, a 5xx).
    case couldntCheck
    /// PrinterPilot has no signed request for this site, so there is nothing to measure. Shown as "Couldn't check" and says why.
    case noCheck

    var label: String {
        switch self {
        case .checking: return "Checking"
        case .signedIn: return "Signed in"
        case .notSignedIn: return "Not signed in"
        case .couldntCheck, .noCheck: return "Couldn't check"
        }
    }
}

/// THE CONNECTIONS LIST (a Connections list in Settings AND the sign-in kept on each site's own page). One row per site this phone signs
/// in to. The status is MEASURED: one cheap signed request per site, made in the same web session the site pages use
/// (`SiteSession.fetcher`). A 401, a 403 or an answer that is not JSON is "Not signed in"; a failed request is "Couldn't check"; "Signed
/// in" needs a successful answer that proves an account.
///
/// Requests, measured unsigned in a real Chrome:
///  * MakerWorld `GET /api/v1/design-service/my/favorites/listlite` answers 401 JSON with no account.
///  * Printables `POST api.printables.com/graphql/ {me{id}}` answers 401 `user_is_not_authenticated`. (Its liked-models list
///    answers 200 with models to anyone, so that request proves nothing and is NOT used.)
///  * Thingiverse and MyMiniFactory: the app makes no signed request for them, so there is nothing to measure.
@MainActor
final class ConnectionsModel: ObservableObject {
    @Published private(set) var status: [ModelSite: ConnectionStatus] = [:]
    @Published private(set) var sites: [ModelSite] = ModelSite.standard
    let session: SiteSession

    init(session: SiteSession) { self.session = session }

    nonisolated static func probe(for site: ModelSite) -> SiteClientFetch? {
        switch site {
        case .makerworld:
            return SiteClientFetch(site: site.rawValue, origin: site.origin, method: "GET",
                                   path: "/api/v1/design-service/my/favorites/listlite")
        case .printables:
            let body = #"{"operationName":"Me","query":"query Me { me { id } }","variables":{}}"#
            return SiteClientFetch(site: site.rawValue, origin: "https://api.printables.com", method: "POST", path: "/graphql/", body: body)
        case .thingiverse, .myminifactory:
            return nil
        }
    }

    /// Pure: what an answer says about the sign-in.
    nonisolated static func classify(_ site: ModelSite, _ answer: SiteClientAnswer) -> ConnectionStatus {
        if answer.needsPerson { return .notSignedIn }
        guard answer.isJSON else { return .couldntCheck }
        switch site {
        case .makerworld:
            return .signedIn
        case .printables:
            guard let obj = try? JSONSerialization.jsonObject(with: answer.body) as? [String: Any],
                  let data = obj["data"] as? [String: Any] else { return .couldntCheck }
            if let me = data["me"] as? [String: Any], let id = me["id"], "\(id)".isEmpty == false { return .signedIn }
            return data["me"] is NSNull ? .notSignedIn : .couldntCheck
        default:
            return .couldntCheck
        }
    }

    func refresh() async {
        // Every row is truthful at once: a site with nothing to measure says so now, the others say "Checking", and the
        // checks run side by side so one slow site cannot hold the rest.
        for site in sites { status[site] = Self.probe(for: site) == nil ? .noCheck : .checking }
        await withTaskGroup(of: Void.self) { group in
            for site in sites { group.addTask { @MainActor in await self.check(site) } }
            group.addTask { @MainActor in
                // A site switched off on the hub is not listed.
                guard let overview = try? await self.session.hub?.sitesOverview() else { return }
                self.sites = ModelSite.visible(in: overview)
            }
        }
    }

    func check(_ site: ModelSite) async {
        guard let request = Self.probe(for: site) else { status[site] = .noCheck; return }
        status[site] = .checking
        do {
            status[site] = Self.classify(site, try await session.fetcher.fetch(request))
        } catch {
            status[site] = .couldntCheck
        }
    }

    func signIn(_ site: ModelSite) async {
        await session.askToSignIn(site)
        await check(site)
    }

    /// The words under a row, or nil.
    func note(for site: ModelSite) -> String? {
        let s = status[site] ?? .checking
        switch (site, s) {
        case (.makerworld, .notSignedIn):
            let lapsed = session.sessionWorks(.makerworld)
            return (lapsed ? "Your MakerWorld sign-in has lapsed. " : "")
                + "Downloads from MakerWorld will fail until you sign in again. The assistant's downloads use the Mac app's own MakerWorld sign-in, not this phone's."
        case (.makerworld, _):
            return "The assistant's downloads use the Mac app's own MakerWorld sign-in, not this phone's."
        case (_, .noCheck):
            return "PrinterPilot can't check this one yet."
        case (_, .couldntCheck):
            return "Couldn't reach \(site.title) just now. Try again in a moment."
        default:
            return nil
        }
    }
}

struct ConnectionsView: View {
    @EnvironmentObject private var app: AppModel
    @StateObject private var model: ConnectionsModel
    private let hubProvider: () -> HubAPI?

    init() {
        let box = HubBox()
        let provider: () -> HubAPI? = { box.app?.hub }
        _box = State(initialValue: box)
        _model = StateObject(wrappedValue: ConnectionsModel(session: SiteSession(hubProvider: provider)))
        hubProvider = provider
    }
    final class HubBox { weak var app: AppModel? }
    @State private var box: HubBox

    var body: some View {
        ScrollView {
            VStack(spacing: 14) {
                Text("The sites PrinterPilot signs in to for you. You sign in on each site's own page, and PrinterPilot never sees your password.")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
                    .frame(maxWidth: .infinity, alignment: .leading)
                ForEach(model.sites) { site in row(site) }
            }
            .padding(Theme.pad)
        }
        .ppScreen()
        .navigationTitle("Connections")
        .navigationBarTitleDisplayMode(.inline)
        .siteSignInSheet(session: model.session, hubProvider: hubProvider, onSendToMake: { _ in })
        .task {
            box.app = app
            await model.refresh()
        }
    }

    private func row(_ site: ModelSite) -> some View {
        let s = model.status[site] ?? .checking
        return Card(padding: 14) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 12) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(site.title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                        Text(s.label).font(.ppCaption).foregroundStyle(s == .signedIn ? Theme.text : Theme.muted)
                            .accessibilityIdentifier("connectionStatus-\(site.rawValue)")
                    }
                    Spacer(minLength: 0)
                    Button(s == .signedIn ? "Sign in again" : "Sign in") { Task { await model.signIn(site) } }
                        .ppSmall()
                        .accessibilityIdentifier("connectionSignIn-\(site.rawValue)")
                }
                if let note = model.note(for: site) {
                    Text(note).font(.ppCaption).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("connectionRow-\(site.rawValue)")
    }
}
