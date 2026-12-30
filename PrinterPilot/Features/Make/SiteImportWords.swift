import Foundation

/// What the site browser says when the hub would not take a downloaded file. Pure, so it is run in tests.
enum SiteImportWords {
    static func words(for error: Error) -> String {
        switch error as? HubError {
        case .notFound:
            return "Your hub can't take models from here yet. Update the PrinterPilot hub on your Mac."
        case .transport:
            return "Couldn't reach your hub, so the file wasn't added. Check it is running and try the download again."
        case .needsDirectConnection(let sentence):
            // The hub is fine and retrying changes nothing: the sentence says what WILL work (join the home network).
            return sentence
        case .unprocessable, .server:
            // The hub's own words say what was wrong with the file; do not paraphrase them.
            return (error as? HubError)?.message ?? ""
        default:
            return "The file downloaded but your hub didn't accept it. Try the download again."
        }
    }
}
