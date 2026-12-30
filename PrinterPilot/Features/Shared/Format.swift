import Foundation

enum Format {
    static func percent(_ progress: Double) -> String { "\(Int((min(max(progress, 0), 1) * 100).rounded()))%" }

    static func duration(_ seconds: TimeInterval) -> String {
        let s = max(0, Int(seconds.rounded()))
        let h = s / 3600, m = (s % 3600) / 60
        if h > 0 { return "\(h)h \(m)m" }
        if m > 0 { return "\(m)m" }
        return "<1m"
    }

    static func clock(_ date: Date, calendar: Calendar = .current) -> String {
        formatter("HH:mm", calendar: calendar).string(from: date)
    }
    /// `clock` as a plain function value (the verdict line takes one, so a test can fix the time zone).
    static func clockTime(_ date: Date) -> String { clock(date) }
    /// "21:42:33": when the printer confirmed a command.
    static func clockSeconds(_ date: Date, calendar: Calendar = .current) -> String {
        formatter("HH:mm:ss", calendar: calendar).string(from: date)
    }

    /// FORMATTERS ARE MADE ONCE (review finding). A `DateFormatter` is expensive to create, and these were made
    /// on every call, which is every row of every list on every redraw. One per format, calendar and time zone, kept
    /// for the life of the app; formatting with a shared one is thread-safe.
    static func formatter(_ format: String, calendar: Calendar) -> DateFormatter {
        let key = "\(format)|\(calendar.identifier)|\(calendar.timeZone.identifier)|\(calendar.locale?.identifier ?? "-")"
        formatterLock.lock(); defer { formatterLock.unlock() }
        if let f = formatters[key] { return f }
        let f = DateFormatter()
        f.calendar = calendar
        f.timeZone = calendar.timeZone
        f.dateFormat = format
        formatters[key] = f
        return f
    }
    private static let formatterLock = NSLock()
    nonisolated(unsafe) private static var formatters: [String: DateFormatter] = [:]
    nonisolated(unsafe) private static let relativeFormatter: RelativeDateTimeFormatter = {
        let f = RelativeDateTimeFormatter()
        f.unitsStyle = .short
        return f
    }()

    /// "Done 14:32 (2h 14m left)", or with the weekday when it is not today.
    static func eta(_ eta: Date, now: Date = Date(), calendar: Calendar = .current) -> String {
        let left = eta.timeIntervalSince(now)
        if left <= 0 { return "Finishing" }
        let day = calendar.isDate(eta, inSameDayAs: now) ? "" : weekday(eta, calendar: calendar) + " "
        return "Done \(day)\(clock(eta, calendar: calendar)) (\(duration(left)) left)"
    }

    static func weekday(_ d: Date, calendar: Calendar = .current) -> String {
        formatter("EEE", calendar: calendar).string(from: d)
    }

    /// "Fri 04:04"
    static func weekdayTime(_ d: Date, calendar: Calendar = .current) -> String {
        "\(weekday(d, calendar: calendar)) \(clock(d, calendar: calendar))"
    }

    static func temp(_ c: Double) -> String { "\(Int(c.rounded()))°" }

    static func heater(_ h: Printer.Heater) -> String {
        h.target > 0 ? "\(temp(h.current)) / \(temp(h.target))" : temp(h.current)
    }

    static func relative(_ date: Date, now: Date = Date()) -> String {
        relativeFormatter.localizedString(for: date, relativeTo: now)
    }

    /// "7 of 75 objects skipped", or nil when nothing was skipped (or the printer cannot skip objects).
    static func skippedObjects(_ job: Printer.Job) -> String? {
        guard let o = job.objects, o.skipped > 0, o.total >= o.skipped else { return nil }
        return "\(o.skipped) of \(o.total) objects skipped"
    }

    /// WHICH objects were skipped, in the words the object list uses ("Object 4"), or nil when the hub sent no names (the
    /// count line above still says how many). Shows at most `limit` and says how many more, so skipping 60 of 75 is not a wall.
    static func skippedNames(_ job: Printer.Job, limit: Int = 8) -> String? {
        guard let names = job.objects?.skippedNames, !names.isEmpty else { return nil }
        let shown = names.prefix(limit).map { PrintObject.shortName(of: $0) }
        let more = names.count - shown.count
        if more > 0 { return shown.joined(separator: ", ") + " and \(more) more" }
        if shown.count > 1 { return shown.dropLast().joined(separator: ", ") + " and " + shown[shown.count - 1] }
        return shown[0]
    }

    static func layer(_ job: Printer.Job) -> String? {
        guard let l = job.layer else { return nil }
        if let t = job.totalLayers { return "Layer \(l) / \(t)" }
        return "Layer \(l)"
    }
}
