import Foundation
import os

private let decodeLog = Logger(subsystem: "com.owlkaltd.printerpilot", category: "hub-decode")

/// JSON coding for the hub: snake_case keys, ISO-8601 UTC timestamps (with or without
/// fractional seconds).
enum HubCoding {
    /// Made once, never changed after (review A1/A16): every printer update is decoded with these, and a fresh
    /// formatter per date was most of the cost. `ISO8601DateFormatter` is thread-safe once configured.
    nonisolated(unsafe) private static let fractional: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()
    nonisolated(unsafe) private static let whole: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()

    private static func parse(_ s: String) -> Date? {
        fractional.date(from: s) ?? whole.date(from: s)
    }

    static func format(_ d: Date) -> String {
        fractional.string(from: d)
    }

    static func makeDecoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        d.dateDecodingStrategy = .custom { decoder in
            let c = try decoder.singleValueContainer()
            let s = try c.decode(String.self)
            guard let date = parse(s) else {
                throw DecodingError.dataCorruptedError(in: c, debugDescription: "Bad ISO-8601 date: \(s)")
            }
            return date
        }
        return d
    }

    static func makeEncoder() -> JSONEncoder {
        let e = JSONEncoder()
        e.keyEncodingStrategy = .convertToSnakeCase
        e.dateEncodingStrategy = .custom { date, encoder in
            var c = encoder.singleValueContainer()
            try c.encode(format(date))
        }
        return e
    }

    static func decode<T: Decodable>(_ type: T.Type, from data: Data) throws -> T {
        do { return try makeDecoder().decode(type, from: data) }
        catch {
            // THE DETAIL GOES TO THE LOG, NOT THE SCREEN (review C12). `keyNotFound(CodingKeys(stringValue: ...` reached the
            // phone from about 35 places; what it means to the customer is that the app and the hub are different versions.
            decodeLog.error("decode \(String(describing: T.self), privacy: .public) failed: \(String(describing: error), privacy: .public)")
            throw HubError.decoding(HubError.versionMismatchWords)
        }
    }
}

/// Server-sent events carry partial `Printer` objects. These helpers parse the line
/// protocol and fold a partial into the printer the app already holds.
enum PrinterStream {
    /// Returns the JSON payload for an SSE line, or nil for comments, `event:` lines, blanks.
    static func payload(fromLine line: String) -> Data? {
        guard line.hasPrefix("data:") else { return nil }
        var body = line.dropFirst(5)
        if body.first == " " { body = body.dropFirst() }
        guard !body.isEmpty else { return nil }
        return Data(body.utf8)
    }

    /// Deep-merges `partial` over `printer` and decodes the result. Objects merge key by key;
    /// arrays and scalars replace; an explicit null clears the field.
    static func merge(partial: Data, into printer: Printer) throws -> Printer {
        let encoder = HubCoding.makeEncoder()
        let base = try JSONSerialization.jsonObject(with: try encoder.encode(printer))
        guard var baseDict = base as? [String: Any],
              let over = try JSONSerialization.jsonObject(with: partial) as? [String: Any]
        else { throw HubError.decoding("stream update was not an object") }
        baseDict = deepMerge(baseDict, over)
        let data = try JSONSerialization.data(withJSONObject: baseDict)
        return try HubCoding.decode(Printer.self, from: data)
    }

    private static func deepMerge(_ a: [String: Any], _ b: [String: Any]) -> [String: Any] {
        var out = a
        for (k, v) in b {
            if let bv = v as? [String: Any], let av = out[k] as? [String: Any] {
                out[k] = deepMerge(av, bv)
            } else {
                out[k] = v
            }
        }
        return out
    }
}

/// Splits a multipart MJPEG byte stream into JPEG frames by scanning for the JPEG
/// start (FFD8) and end (FFD9) markers, which is robust to whatever boundary the hub uses.
struct JPEGFrameSplitter {
    private var buffer = Data()
    private static let maxBuffer = 8 * 1024 * 1024

    mutating func feed(_ chunk: Data) -> [Data] {
        buffer.append(chunk)
        var frames: [Data] = []
        while true {
            guard let start = Self.find([0xFF, 0xD8], in: buffer, from: buffer.startIndex) else {
                // no start marker: keep only a trailing 0xFF in case the marker is split
                if let last = buffer.last, last == 0xFF { buffer = Data([0xFF]) } else { buffer.removeAll() }
                break
            }
            guard let end = Self.find([0xFF, 0xD9], in: buffer, from: start + 2) else {
                if start > buffer.startIndex { buffer = buffer.subdata(in: start..<buffer.endIndex) }
                if buffer.count > Self.maxBuffer { buffer.removeAll() }
                break
            }
            frames.append(buffer.subdata(in: start..<(end + 2)))
            buffer = buffer.subdata(in: (end + 2)..<buffer.endIndex)
        }
        return frames
    }

    private static func find(_ pattern: [UInt8], in data: Data, from: Int) -> Int? {
        guard data.count >= from + 2 else { return nil }
        var i = from
        let end = data.endIndex - 1
        while i < end {
            if data[i] == pattern[0] && data[i + 1] == pattern[1] { return i }
            i += 1
        }
        return nil
    }
}
