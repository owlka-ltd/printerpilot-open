import Foundation

/// The reference app's STATUS BLOCK beneath the latest turn, as words. A faithful port of the
/// reference app iOS:
///   * `WorkingIndicator.elapsedLabel`            Owlka/Views/SummaryTranscriptModel.swift
///   * "Replied/Sent <x> ago"                     SummaryTranscriptModel.swift (`sinceLastReply`)
///   * `wireFacts` / `agentRow` / `friendlyModelName`   Owlka/Views/SummaryTranscriptView.swift (StatusFooterLines)
/// Rendered by ClaudeTabUI.StatusBlock: a "Working · 4m 48s" row while a turn runs, then a monospaced card of lines.
public enum ChatStatus {
    /// "9s", "4m 48s", "1h 05m".
    public static func elapsedLabel(since: Double, now: Double) -> String {
        let secs = max(0, Int(now - since))
        if secs < 60 { return "\(secs)s" }
        let m = secs / 60, s = secs % 60
        if m < 60 { return String(format: "%dm %02ds", m, s) }
        return String(format: "%dh %02dm", m / 60, m % 60)
    }

    /// "Working · 4m 48s" while a turn runs (nil when it is not running, or the start is unknown).
    public static func workingLine(_ a: ChatActivity?, busy: Bool, jobElapsed: Double?, now: Double) -> String? {
        guard busy || (a?.working ?? false) else { return nil }
        if let t = a?.turnStartedAt { return "Working · \(elapsedLabel(since: t, now: now))" }
        if let e = jobElapsed, e > 0 { return "Working · \(elapsedLabel(since: now - e, now: now))" }
        return "Working"
    }

    /// The card's lines, in the reference app's order: since the last reply, tasks/agents, one row per agent, the
    /// main model.
    public static func lines(_ a: ChatActivity?, lastReplyAt: Double?, lastSentAt: Double?, now: Double) -> [String] {
        var out: [String] = []
        // "Replied" only if the assistant spoke after the person last did; otherwise "Sent".
        let reply = a?.lastReplyAt ?? lastReplyAt
        let sent = a?.lastSentAt ?? lastSentAt
        if let r = reply, (sent ?? 0) <= r {
            out.append("Replied \(elapsedLabel(since: r, now: now)) ago")
        } else if let s = sent {
            out.append("Sent \(elapsedLabel(since: s, now: now)) ago")
        }
        out += facts(agents: a?.agents, tasks: a?.tasks, model: a?.model, agentDetail: a?.agentsDetail, now: now)
        return out
    }

    /// The reference app's `wireFacts`, minus the stopwatch line (the Working row says that).
    public static func facts(agents: Int?, tasks: Int?, model: String?, agentDetail: [ChatAgentDetail]?, now: Double) -> [String] {
        var lines: [String] = []
        if let tasks, tasks > 0 {
            let taskWord = tasks == 1 ? "task" : "tasks"
            if let agents, agents > 0 {
                lines.append("\(tasks) \(taskWord) running (\(agents) \(agents == 1 ? "agent" : "agents"))")
            } else {
                lines.append("\(tasks) \(taskWord) running")
            }
        } else if let agents, agents > 0 {
            lines.append("\(agents) \(agents == 1 ? "agent" : "agents") running")
        }
        lines += agentRows(agentDetail, now: now)
        let m = model?.trimmingCharacters(in: .whitespaces) ?? ""
        if !m.isEmpty { lines.append("Main agent: \(friendlyModelName(m) ?? m)") }
        return lines
    }

    public static let maxAgentRows = 5

    public static func agentRows(_ detail: [ChatAgentDetail]?, now: Double) -> [String] {
        guard let detail, !detail.isEmpty else { return [] }
        let showElapsed = detail.count > 1
        let shown = detail.prefix(maxAgentRows)
        var rows = shown.map { agentRow($0, now: now, showElapsed: showElapsed) }
        let remaining = detail.count - shown.count
        if remaining > 0 { rows.append("+\(remaining) more \(remaining == 1 ? "agent" : "agents")") }
        return rows
    }

    /// `<Family> agent: <description> · <elapsed>`.
    public static func agentRow(_ a: ChatAgentDetail, now: Double, showElapsed: Bool = true) -> String {
        let raw = a.model?.trimmingCharacters(in: .whitespaces) ?? ""
        let label: String
        if raw.isEmpty { label = "Agent" }
        else if let family = modelFamily(raw) { label = "\(family) agent" }
        else { label = "Agent (\(raw))" }
        let d = a.description.trimmingCharacters(in: .whitespacesAndNewlines)
        var line = d.isEmpty ? label : "\(label): \(d)"
        if showElapsed, let s = a.startedAt { line += " \u{00B7} \(elapsedLabel(since: s, now: now))" }
        return line
    }

    // FRIENDLY MODEL NAMES, the reference app's parser: `claude-opus-5-5[1m]` -> "Opus 5.5 (1M context)"; a bare family
    // ("opus") -> "Opus"; anything unrecognised is shown verbatim by the caller.
    static let knownModelFamilies = ["opus", "sonnet", "haiku", "fable"]

    public static func parseModelId(_ raw: String) -> (family: String, version: String?, context: String?)? {
        var id = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !id.isEmpty else { return nil }
        var context: String? = nil
        if id.hasSuffix("]") {
            guard let open = id.lastIndex(of: "[") else { return nil }
            let inner = id[id.index(after: open)..<id.index(before: id.endIndex)]
            guard let unit = inner.last, unit == "m" || unit == "k", let size = Int(inner.dropLast()), size > 0 else { return nil }
            context = "\(size)\(unit.uppercased()) context"
            id = String(id[..<open])
        }
        var tokens = id.split(separator: "-", omittingEmptySubsequences: false).map(String.init)
        if tokens.first == "claude" { tokens.removeFirst() }
        var family: String? = nil
        var versionParts: [String] = []
        for token in tokens {
            if knownModelFamilies.contains(token) {
                guard family == nil else { return nil }
                family = token
            } else if token.count <= 2, !token.isEmpty, token.allSatisfy({ $0.isASCII && $0.isNumber }) {
                versionParts.append(token)
            } else if token.count == 8, token.allSatisfy({ $0.isASCII && $0.isNumber }) {
                continue
            } else {
                return nil
            }
        }
        guard let family else { return nil }
        return (family.prefix(1).uppercased() + family.dropFirst(), versionParts.isEmpty ? nil : versionParts.joined(separator: "."), context)
    }

    public static func friendlyModelName(_ raw: String) -> String? {
        guard let p = parseModelId(raw) else { return nil }
        var name = p.family
        if let v = p.version { name += " \(v)" }
        if let c = p.context { name += " (\(c))" }
        return name
    }

    public static func modelFamily(_ raw: String) -> String? { parseModelId(raw)?.family }
}
