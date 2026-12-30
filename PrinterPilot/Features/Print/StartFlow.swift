import Foundation

/// The ONE place that decides whether starting a file needs the colour screen. Every route that starts a file
/// (the file list, "Print again" on a past job, and the reprint sheet) asks this and nothing else.
///
/// Why it exists: a multi-colour file addresses its colours as T0, T1... which are positions in a mapping, not head
/// numbers. Started without one, the printer maps T0 to head 0, which held black when the file wanted yellow.
///
/// THE SINGLE-COLOUR PATH KEEPS ITS BEHAVIOUR. A one-head printer and a single-tool file reach the printer with no
/// extra screen and no extra tap, and the start command carries no `mapping` at all. Anything that goes wrong in
/// asking (an older hub, a printer that is not Moonraker, a dropped connection, a payload nobody can read) also
/// means "start as before", never a refusal: this is the customer's printer.
///
/// IT IS NOT, HOWEVER, FREE. Every start now makes ONE extra read-only `GET /files/tools` first, including on the
/// single-colour path, so a one-colour start costs one more round trip to the hub before anything is sent. Nothing
/// is written and a failure is indistinguishable from "no mapping needed", but saying "no new command" would be
/// claiming something this code does not do.
enum StartFlow {
    /// A colour screen waiting to be shown: the file, the printer, and what the hub said about it.
    struct Ask: Identifiable, Equatable {
        let id = UUID()
        var path: String
        var printerId: String
        var tools: FileTools
        /// The name to show: the hub's, or the path when the hub gave none.
        var displayName: String { tools.file.isEmpty ? path : tools.file }
    }

    enum Plan: Equatable {
        /// Start exactly as always: no mapping argument, no new screen.
        case startNow
        /// Ask which head prints which colour first.
        case askColours(FileTools)
        /// The hub could not READ the file's colours (a dropped connection, a hub error), even after trying again. Nothing is
        /// started: a multi-colour file started with no mapping prints each colour on whatever head is in that position (the
        /// green body on the white head). The caller says so in `cantReadWords`.
        case cantReadHeads
    }

    /// What the screen says when the heads could not be read. The print was NOT started.
    static let cantReadWords = "Couldn't read which colours this file needs and which are loaded, so nothing was started. Check the connection and try again."

    /// Whether a failure is worth another try and, if it persists, worth refusing the start for. A hub that has no such route
    /// (`notFound`: an older hub, a printer that is not Moonraker) or refuses us (`unauthorized`) is a real answer, not a
    /// failure to read: the start goes ahead exactly as it always did.
    static func isTransient(_ error: Error) -> Bool {
        guard let e = error as? HubError else { return !HubError.isCancellation(error) }
        switch e {
        case .transport, .decoding: return true
        case .server(let status, _): return status >= 500
        default: return false
        }
    }

    /// Asks the hub for the file's tools. A transient failure is tried again (three tries in all, `retryDelayNs` apart) and then
    /// ends as `.cantReadHeads`, never as a start with no mapping.
    static func plan(hub: HubAPI, printerId: String, path: String, retryDelayNs: UInt64 = 400_000_000) async -> Plan {
        var lastTransient = false
        for attempt in 0..<3 {
            if attempt > 0 { try? await Task.sleep(nanoseconds: retryDelayNs) }
            do {
                return plan(for: try await hub.fileTools(printerId: printerId, path: path))
            } catch {
                if HubError.isCancellation(error) { return .startNow }
                lastTransient = isTransient(error)
                if !lastTransient { return .startNow }
            }
        }
        return lastTransient ? .cantReadHeads : .startNow
    }

    /// Pure, so the branch is testable without a hub. `needsMapping` is the only flag consulted. A file that says it
    /// needs a mapping but lists no colours leaves nothing to ask, so it starts as before and the hub answers.
    static func plan(for tools: FileTools) -> Plan {
        tools.needsMapping && !tools.tools.isEmpty ? .askColours(tools) : .startNow
    }

    /// The `start` arguments. `mapping` is nil on the single-colour path and then the key is ABSENT, not empty.
    ///
    /// When present, `mapping` is one physical head per ROW the hub asked about, in the hub's own row order, and
    /// `tools` names those rows back. The hub pairs the two up and REFUSES if the rows it recomputes are no longer
    /// the ones we answered about -- which happens if the file is replaced under the same name between opening the
    /// screen and pressing start. Sending `tools` is what turns that from a silent wrong-colour print into a
    /// sentence the customer can act on; the positional contract alone could not detect it.
    ///
    /// `fileKey` exists only because the reprint sheet has always spelled its key `filename`; callers keep their own.
    static func args(path: String, mapping: [Int]?, tools: [Int]? = nil,
                     fileKey: String = "file") -> [String: JSONValue] {
        var a: [String: JSONValue] = [fileKey: .string(path)]
        if let mapping {
            a["mapping"] = .array(mapping.map { .number(Double($0)) })
            if let tools { a["tools"] = .array(tools.map { .number(Double($0)) }) }
        }
        return a
    }

    static func request(path: String, mapping: [Int]?, tools: [Int]? = nil,
                        fileKey: String = "file") -> CommandRequest {
        CommandRequest(action: "start",
                       args: args(path: path, mapping: mapping, tools: tools, fileKey: fileKey),
                       expectState: .idle)
    }
}
