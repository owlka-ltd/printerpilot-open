import Foundation

/// The Add Printer flow as an explicit state machine, so every screen the user can be on is
/// one value of `PairingScreen` and every move between them is a method here.
///
///   scanning -> found ----select----> [bambuChoice] -> steps -> pairing -> capability -> naming -> done
///                 | ^ |
///                 +-- enterIP -> brandGrid -> modelGrid -+         +--422--> failed --retry--> steps
///                 +-- notListed -> brandGrid
@MainActor
final class PairingViewModel: ObservableObject {
    enum Screen: Equatable {
        case scanning
        case found
        case enterIP
        case brandGrid
        case modelGrid(brandId: String)
        case bambuChoice
        case steps
        case pairing
        case capability
        case naming
        case done
        case failed(PairingFailure)
    }

    enum BambuMode: String, Equatable {
        case watchOnly, fullControl
    }

    /// The printer the user picked, from discovery or from the brand/model grid.
    struct Target: Equatable {
        var family: PrinterFamily
        var brand: String
        var model: String
        var shape: PrinterShape
        var host: String?
        var serial: String?
        var nameHint: String?
        var fields: [String]
        var steps: [Catalogue.Step]
    }

    /// THE SWATCHES A PRINTER'S COLOUR IS PICKED FROM, AND THE FIRST ONE IS THE DEFAULT.
    ///
    /// **`#FF6BA0` WAS FIRST UNTIL, AND THAT IS WHY THE GLANCEABLE SURFACES WERE PINK.** It was the brand
    /// mark until the app went blue so being first was correct when it was written and became stale the
    /// moment the hue moved. Nobody noticed, because the Theme's own note on the colour change said this
    /// palette was "NOT CHANGED, deliberately: a printer's colour belongs to the customer, and a pink
    /// printer is not a branding decision". That is right about a colour the customer CHOSE and wrong
    /// about the one he never did: a default is a branding decision, and `PrinterSettingsView` uses `[0]`
    /// as its fallback too. Every printer added without touching the swatches took the old pink, the lock
    /// screen and the Dynamic Island draw the printer's colour, and that is what the user photographed.
    ///
    /// So the BRAND is first and pink is still offered, last. The three earlier fixes
    /// (`b923fca`: the hub's purple default and the widget's orange fallback) each repaired a
    /// FALLBACK — a value used when nothing was chosen at all. This is the DEFAULT, which is the one
    /// that actually ran.
    static let colourChoices = Theme.printerColourChoices

    @Published private(set) var screen: Screen = .scanning
    @Published private(set) var discovered: [DiscoveredPrinter] = []
    @Published private(set) var catalogue: Catalogue?
    @Published private(set) var target: Target?
    @Published var bambuMode: BambuMode?
    @Published var manualHost = ""
    @Published var credentials: [String: String] = [:]
    @Published private(set) var validationMessage: String?
    @Published private(set) var paired: Printer?
    @Published var name = ""
    @Published var colour = PairingViewModel.colourChoices[0]
    @Published private(set) var loadError: String?

    private(set) var history: [Screen] = []
    private let hub: HubAPI
    /// Names the customer's printers already have, so a new one defaults to a name nobody else has
    /// ("Voron 2" beside "Voron"). Empty means no clash is checked, which is what the tests use.
    var existingNames: [String] = []

    init(hub: HubAPI) { self.hub = hub }

    // MARK: Start

    func start() async {
        history = []
        paired = nil; target = nil; credentials = [:]; validationMessage = nil; loadError = nil
        bambuMode = nil; manualHost = ""
        screen = .scanning
        async let found = (try? await hub.discover())
        async let cat = (try? await hub.catalogue())
        let (f, c) = await (found, cat)
        discovered = f ?? []
        if let c { catalogue = c }
        if f == nil { loadError = "Could not search your Wi-Fi. You can still add a printer by hand." }
        screen = .found
    }

    var canGoBack: Bool {
        switch screen {
        case .pairing, .capability, .naming, .done, .failed: return false
        default: return !history.isEmpty
        }
    }

    func back() {
        guard canGoBack, let prev = history.popLast() else { return }
        screen = prev
        validationMessage = nil
    }

    private func go(_ next: Screen) {
        history.append(screen)
        screen = next
    }

    // MARK: Choosing a printer

    func select(_ d: DiscoveredPrinter) {
        guard !d.alreadyPaired else { return }
        let match = catalogueModel(brand: d.brand, model: d.model, family: d.family)
        target = Target(family: d.family, brand: d.brand, model: d.model, shape: d.shape, host: d.host,
                        serial: d.serial, nameHint: d.nameHint,
                        fields: match?.fields ?? Self.defaultFields(for: d.family),
                        steps: match?.pairingSteps ?? [])
        credentials = [:]
        if let s = d.serial { credentials["serial"] = s }
        name = PrinterRoster.defaultName(base: d.nameHint ?? "\(d.brand) \(d.model)", existing: existingNames)
        goToStepsOrBambu()
    }

    func chooseEnterIP() { manualHost = ""; go(.enterIP) }

    func chooseNotListed() { manualHost = ""; go(.brandGrid) }

    /// From "Enter IP": needs a plausible host, then picks the brand.
    func submitManualHost() {
        let h = manualHost.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !h.isEmpty, !h.contains(" ") else {
            validationMessage = "Type the printer's address, for example 192.168.1.x."
            return
        }
        validationMessage = nil
        manualHost = h
        go(.brandGrid)
    }

    func selectBrand(_ brand: Catalogue.Brand) { go(.modelGrid(brandId: brand.id)) }

    func selectModel(_ model: Catalogue.Model, of brand: Catalogue.Brand) {
        let host = manualHost.isEmpty ? nil : manualHost
        target = Target(family: model.family, brand: brand.name, model: model.name, shape: model.shape,
                        host: host, serial: nil, nameHint: nil,
                        fields: model.fields, steps: model.pairingSteps)
        credentials = [:]
        name = PrinterRoster.defaultName(base: "\(brand.name) \(model.name)", existing: existingNames)
        goToStepsOrBambu()
    }

    private func goToStepsOrBambu() {
        if target?.family == .bambu { go(.bambuChoice) } else { go(.steps) }
    }

    func chooseBambuMode(_ mode: BambuMode) {
        bambuMode = mode
        go(.steps)
    }

    // MARK: Credentials -> pair

    /// Fields the user still has to fill in. `host` is omitted when it is already known.
    var fieldsToAsk: [String] {
        guard let t = target else { return [] }
        return t.fields.filter { $0 != "host" || (t.host ?? "").isEmpty }
    }

    func submitCredentials() async {
        guard let t = target else { return }
        for f in fieldsToAsk where (credentials[f] ?? "").trimmingCharacters(in: .whitespaces).isEmpty {
            validationMessage = "Fill in \(Self.fieldTitle(f).lowercased()) first."
            return
        }
        validationMessage = nil
        let host = t.host ?? credentials["host"]?.trimmingCharacters(in: .whitespaces) ?? ""
        guard !host.isEmpty else { validationMessage = "Type the printer's address first."; return }
        var creds = credentials.mapValues { $0.trimmingCharacters(in: .whitespaces) }
        creds["host"] = nil
        if creds["serial"] == nil, let s = t.serial { creds["serial"] = s }

        go(.pairing)
        let req = AddPrinterRequest(family: t.family, host: host, credentials: creds,
                                    name: name.isEmpty ? "\(t.brand) \(t.model)" : name, colour: colour)
        do {
            let printer = try await hub.addPrinter(req)
            paired = printer
            name = printer.name
            if let c = printer.colour { colour = c }
            replaceTop(with: .capability)
        } catch HubError.unprocessable(let failure) {
            replaceTop(with: .failed(failure))
        } catch {
            replaceTop(with: .failed(PairingFailure(reason: (error as? HubError)?.message ?? error.localizedDescription,
                                                    fix: "Check the hub is reachable and try again.")))
        }
    }

    /// `.pairing` is transient. History keeps the screen before it (the form), which is
    /// where "Try again" returns to.
    private func replaceTop(with next: Screen) { screen = next }

    func retryAfterFailure() {
        guard case .failed = screen else { return }
        screen = history.popLast() ?? .steps
    }

    func continueFromCapability() {
        guard paired != nil else { return }
        screen = .naming
        history = []   // paired already: nothing to go back to
    }

    // MARK: Name + colour

    func finishNaming() async {
        guard let p = paired else { return }
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { validationMessage = "Give it a name."; return }
        validationMessage = nil
        if trimmed != p.name || colour != p.colour {
            do {
                paired = try await hub.updatePrinter(id: p.id, patch: PrinterPatch(name: trimmed, colour: colour))
            } catch {
                validationMessage = (error as? HubError)?.message ?? error.localizedDescription
                return
            }
        }
        screen = .done
    }

    // MARK: Helpers

    func catalogueModel(brand: String, model: String, family: PrinterFamily) -> Catalogue.Model? {
        guard let cat = catalogue else { return nil }
        let brands = cat.brands.filter { $0.name.caseInsensitiveCompare(brand) == .orderedSame }
        return brands.flatMap(\.models).first { $0.name.caseInsensitiveCompare(model) == .orderedSame }
            ?? cat.brands.flatMap(\.models).first { $0.family == family && $0.name.caseInsensitiveCompare(model) == .orderedSame }
    }

    static func defaultFields(for family: PrinterFamily) -> [String] {
        switch family {
        case .bambu: return ["access_code", "serial"]
        case .octoprint, .prusalink: return ["api_key"]
        default: return []
        }
    }

    static func fieldTitle(_ field: String) -> String {
        switch field {
        case "access_code": return "Access code"
        case "serial": return "Serial number"
        case "api_key": return "API key"
        case "host": return "Printer address"
        default: return field.replacingOccurrences(of: "_", with: " ").capitalized
        }
    }

    var brandForGrid: [Catalogue.Brand] { catalogue?.brands ?? [] }

    func brand(id: String) -> Catalogue.Brand? { catalogue?.brands.first { $0.id == id } }
}
