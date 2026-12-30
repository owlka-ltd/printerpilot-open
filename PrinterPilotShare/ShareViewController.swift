import UIKit
import UniformTypeIdentifiers

/// The share extension. It does the minimum and leaves: copy the payload into the App Group inbox,
/// record a typed `InboxItem`, dismiss. It never slices, uploads or talks to the hub or any site; the
/// app does all of that, after showing the customer what arrived.
final class ShareViewController: UIViewController {
    private let card = UIView()
    private let icon = UIImageView()
    private let label = UILabel()

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = UIColor.black.withAlphaComponent(0.25)
        card.backgroundColor = .secondarySystemBackground
        card.layer.cornerRadius = 18
        card.alpha = 0
        icon.tintColor = .label
        icon.preferredSymbolConfiguration = UIImage.SymbolConfiguration(pointSize: 30, weight: .semibold)
        label.font = .preferredFont(forTextStyle: .headline)
        label.textColor = .label
        label.numberOfLines = 0
        label.textAlignment = .center
        let stack = UIStackView(arrangedSubviews: [icon, label])
        stack.axis = .vertical
        stack.spacing = 10
        stack.alignment = .center
        stack.translatesAutoresizingMaskIntoConstraints = false
        card.translatesAutoresizingMaskIntoConstraints = false
        card.addSubview(stack)
        view.addSubview(card)
        NSLayoutConstraint.activate([
            card.centerXAnchor.constraint(equalTo: view.centerXAnchor),
            card.centerYAnchor.constraint(equalTo: view.centerYAnchor),
            card.widthAnchor.constraint(lessThanOrEqualToConstant: 280),
            card.widthAnchor.constraint(greaterThanOrEqualToConstant: 180),
            stack.topAnchor.constraint(equalTo: card.topAnchor, constant: 20),
            stack.bottomAnchor.constraint(equalTo: card.bottomAnchor, constant: -20),
            stack.leadingAnchor.constraint(equalTo: card.leadingAnchor, constant: 20),
            stack.trailingAnchor.constraint(equalTo: card.trailingAnchor, constant: -20),
        ])
        Task { await run() }
    }

    // MARK: Work

    private struct Outcome { var saved = 0; var unsupported = 0; var failed = 0 }

    private func run() async {
        guard let store = InboxStore.shared() else { return finish(.failure("PrinterPilot couldn't save this.")) }
        let items = (extensionContext?.inputItems as? [NSExtensionItem]) ?? []
        let providers = items.flatMap { $0.attachments ?? [] }
        let page = await pageMetadata(from: providers)
        let title = page["title"] ?? items.compactMap { $0.attributedTitle?.string ?? $0.attributedContentText?.string }.first

        var out = Outcome()
        for provider in providers where !provider.hasItemConformingToTypeIdentifier(UTType.propertyList.identifier) {
            switch await save(provider, title: title, page: page, into: store) {
            case .saved: out.saved += 1
            case .unsupported: out.unsupported += 1
            case .failed: out.failed += 1
            }
        }
        // The page script alone can name the page when Safari offered no separate URL.
        if out.saved == 0, out.unsupported == 0, out.failed == 0, let u = page["url"].flatMap(URL.init(string:)), let link = ShareIntake.link(fromURL: u) {
            let item = ShareIntake.linkItem(url: link, title: title, author: page["author"], license: page["license"], thumbnail: page["thumbnail"])
            if (try? store.add(item)) != nil { out.saved += 1 } else { out.failed += 1 }
        }
        if out.saved > 0 { finish(.success(out.saved == 1 ? "Saved to PrinterPilot" : "Saved \(out.saved) to PrinterPilot")) }
        else if out.unsupported > 0 && out.failed == 0 { finish(.failure("PrinterPilot takes 3MF, STL, STEP, G-code and zip files, or a link to a model page.")) }
        else { finish(.failure("PrinterPilot couldn't save this.")) }
    }

    private enum Saved { case saved, unsupported, failed }

    private func save(_ provider: NSItemProvider, title: String?, page: [String: String], into store: InboxStore) async -> Saved {
        // 1. A file shared from Files, Mail, AirDrop.
        if provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier),
           let url = try? await provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier) as? URL, url.isFileURL {
            return saveFile(at: url, name: url.lastPathComponent, into: store)
        }
        // 2. A web page address.
        if provider.hasItemConformingToTypeIdentifier(UTType.url.identifier),
           let url = try? await provider.loadItem(forTypeIdentifier: UTType.url.identifier) as? URL {
            if url.isFileURL { return saveFile(at: url, name: url.lastPathComponent, into: store) }
            guard let link = ShareIntake.link(fromURL: url) else { return .unsupported }
            let item = ShareIntake.linkItem(url: link, title: title, author: page["author"], license: page["license"], thumbnail: page["thumbnail"])
            return (try? store.add(item)) != nil ? .saved : .failed
        }
        // 3. Text that contains a link.
        if provider.hasItemConformingToTypeIdentifier(UTType.plainText.identifier),
           let text = try? await provider.loadItem(forTypeIdentifier: UTType.plainText.identifier) as? String {
            guard let link = ShareIntake.link(fromText: text) else { return .unsupported }
            let item = ShareIntake.linkItem(url: link, title: nil)
            return (try? store.add(item)) != nil ? .saved : .failed
        }
        // 4. File data with no file URL: the system hands over a temporary copy that is only valid
        // inside the completion handler, so the copy into the inbox happens there.
        if let type = provider.registeredTypeIdentifiers.first(where: { UTType($0)?.conforms(to: .data) == true && UTType($0)?.conforms(to: .url) != true }) {
            let ext = UTType(type)?.preferredFilenameExtension
            let name = provider.suggestedName.map { n in (n as NSString).pathExtension.isEmpty && ext != nil ? n + "." + ext! : n }
            return await withCheckedContinuation { cont in
                // THE HANDLER IS NOT THIS APP'S TO TRUST. `NSItemProvider` forwards whatever the SHARING app
                // registered, over XPC: a source app whose own load handler answers twice -- or answers after
                // its connection has already been failed -- produces two calls here, and two resumes of a
                // checked continuation is the SIGTRAP that killed build 12 in `RelayLink.ping()`. Nothing in
                // this extension can fix a third-party app's bug, so it survives it instead. The dropped
                // answer is `.failed`: the share sheet says it could not save rather than hanging on a host
                // app that went away mid-load, which is the failure the customer can actually act on.
                let once = ResumeOnce(cont, whenDropped: .success(Saved.failed))
                provider.loadFileRepresentation(forTypeIdentifier: type) { tmp, _ in
                    guard let tmp else { once.resume(returning: .failed); return }
                    once.resume(returning: self.saveFile(at: tmp, name: name ?? tmp.lastPathComponent, into: store))
                }
            }
        }
        return .unsupported
    }

    private func saveFile(at url: URL, name: String, into store: InboxStore) -> Saved {
        guard let item = ShareIntake.fileItem(originalName: name) else { return .unsupported }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        return (try? store.add(item, payload: url)) != nil ? .saved : .failed
    }

    /// What Safari's page script (PageMetadata.js) collected: title, thumbnail, author, licence, url.
    private func pageMetadata(from providers: [NSItemProvider]) async -> [String: String] {
        for p in providers where p.hasItemConformingToTypeIdentifier(UTType.propertyList.identifier) {
            if let dict = try? await p.loadItem(forTypeIdentifier: UTType.propertyList.identifier) as? [String: Any],
               let results = dict[NSExtensionJavaScriptPreprocessingResultsKey] as? [String: Any] {
                return results.compactMapValues { ($0 as? String).flatMap { $0.isEmpty ? nil : $0 } }
            }
        }
        return [:]
    }

    // MARK: Dismiss

    private enum Done { case success(String), failure(String) }

    private func finish(_ result: Done) {
        let ok: Bool, text: String
        switch result { case .success(let t): (ok, text) = (true, t); case .failure(let t): (ok, text) = (false, t) }
        icon.image = UIImage(systemName: ok ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
        label.text = text
        UIView.animate(withDuration: 0.12) { self.card.alpha = 1 }
        // Long enough to read "Saved", short enough that nobody waits on it. A failure stays a little longer.
        DispatchQueue.main.asyncAfter(deadline: .now() + (ok ? 0.5 : 2.2)) {
            if ok { self.extensionContext?.completeRequest(returningItems: nil) }
            else { self.extensionContext?.cancelRequest(withError: NSError(domain: "PrinterPilotShare", code: 1)) }
        }
    }
}
