import Compression
import Foundation

/// A MINIMAL ZIP READER, for the "ALL MODEL FILES (12 MB)" bundle MakerWorld offers.
///
/// Reads the central directory and extracts stored (0) and deflated (8) entries, which is what every common
/// zip tool writes. Not supported, and said in words rather than guessed at: encrypted entries, ZIP64
/// (archives over 4 GB), and other compression methods.
///
/// THREAT MODEL: ordinary files from a model site. Every size is bounded (`maxEntryBytes`), every offset is
/// range-checked so a damaged archive throws instead of crashing, and an entry's name never chooses a path (the
/// caller reduces it to one plain file name). It does not verify the CRC; a corrupt entry is caught by the size
/// check on inflate.
struct ZipArchive {
    struct Entry: Equatable, Identifiable {
        let name: String
        let method: UInt16
        let compressedSize: Int
        let size: Int
        let localHeaderOffset: Int
        var id: Int { localHeaderOffset }
        /// The last path component, which is what the customer sees and what is stored.
        var fileName: String { SiteDownload.cleanFilename(name) }
    }

    enum ZipError: Error, Equatable {
        case notAZip, unsupported(String), tooLarge, damaged, implausible
        /// A plain sentence for the status bar.
        var words: String {
            switch self {
            case .notAZip: return "That file is not a readable zip."
            case .unsupported(let why): return "That zip uses \(why), which PrinterPilot can't open."
            case .tooLarge: return "A file inside that zip is too large to open on a phone."
            case .damaged, .implausible: return "That zip looks damaged. Try the download again."
            }
        }
    }

    static let maxEntryBytes = 100 * 1024 * 1024
    /// A declared size more than this many times the compressed size is refused, once it is big enough to matter.
    /// A real mesh or G-code file never compresses that far; a declared size that does is simply wrong, and
    /// believing it would allocate that much memory for nothing. Small entries are exempt: a few KB of repeated
    /// text can honestly shrink past 1000x and costs nothing to inflate.
    static let maxRatio = 1000
    static let ratioFloor = 1_000_000

    private let data: Data
    let entries: [Entry]

    init(url: URL) throws {
        guard let d = try? Data(contentsOf: url, options: .mappedIfSafe) else { throw ZipError.notAZip }
        try self.init(data: d)
    }

    init(data: Data) throws {
        self.data = data
        self.entries = try ZipArchive.readDirectory(data)
    }

    // MARK: reading

    private static func u16(_ d: Data, _ o: Int) -> Int { Int(d[d.startIndex + o]) | Int(d[d.startIndex + o + 1]) << 8 }
    private static func u32(_ d: Data, _ o: Int) -> Int { u16(d, o) | u16(d, o + 2) << 16 }

    private static func readDirectory(_ d: Data) throws -> [Entry] {
        guard d.count >= 22 else { throw ZipError.notAZip }
        // The end-of-central-directory record is within the last 22 + 65535 bytes.
        var eocd = -1
        var i = d.count - 22
        let stop = max(0, d.count - 22 - 65535)
        while i >= stop {
            if u32(d, i) == 0x06054b50 { eocd = i; break }
            i -= 1
        }
        guard eocd >= 0 else { throw ZipError.notAZip }
        let count = u16(d, eocd + 10), dirSize = u32(d, eocd + 12), dirOffset = u32(d, eocd + 16)
        if count == 0xFFFF || dirSize == 0xFFFFFFFF || dirOffset == 0xFFFFFFFF { throw ZipError.unsupported("ZIP64") }
        guard dirOffset >= 0, dirOffset + dirSize <= d.count else { throw ZipError.damaged }
        var out: [Entry] = []
        var p = dirOffset
        for _ in 0..<count {
            guard p + 46 <= d.count, u32(d, p) == 0x02014b50 else { throw ZipError.damaged }
            let flags = u16(d, p + 8), method = u16(d, p + 10)
            let csize = u32(d, p + 20), size = u32(d, p + 24)
            let nameLen = u16(d, p + 28), extraLen = u16(d, p + 30), commentLen = u16(d, p + 32)
            let offset = u32(d, p + 42)
            guard p + 46 + nameLen <= d.count else { throw ZipError.damaged }
            let nameData = d.subdata(in: (d.startIndex + p + 46)..<(d.startIndex + p + 46 + nameLen))
            let name = String(data: nameData, encoding: .utf8) ?? String(decoding: nameData, as: UTF8.self)
            if flags & 1 != 0 { throw ZipError.unsupported("a password") }
            out.append(Entry(name: name, method: UInt16(method), compressedSize: csize, size: size, localHeaderOffset: offset))
            p += 46 + nameLen + extraLen + commentLen
        }
        return out
    }

    /// Entries a person would call a file: not a folder, not Mac metadata (`__MACOSX/`, `._x`).
    var files: [Entry] {
        entries.filter { e in
            !e.name.hasSuffix("/") && !e.name.hasPrefix("__MACOSX/") && !e.fileName.hasPrefix("._") && !e.fileName.isEmpty
        }
    }

    /// Entries the Library takes.
    var models: [Entry] { files.filter { SiteDownload.isModelFile($0.fileName) } }

    // MARK: extracting

    /// Safe to call off the main actor: the archive is a value and nothing here touches UI state.
    nonisolated func extract(_ e: Entry) throws -> Data {
        guard e.size <= ZipArchive.maxEntryBytes else { throw ZipError.tooLarge }
        if e.size > ZipArchive.ratioFloor, e.size > ZipArchive.maxRatio * e.compressedSize { throw ZipError.implausible }
        let o = e.localHeaderOffset
        guard o >= 0, o + 30 <= data.count, ZipArchive.u32(data, o) == 0x04034b50 else { throw ZipError.damaged }
        let start = o + 30 + ZipArchive.u16(data, o + 26) + ZipArchive.u16(data, o + 28)
        guard start >= 0, start + e.compressedSize <= data.count else { throw ZipError.damaged }
        let raw = data.subdata(in: (data.startIndex + start)..<(data.startIndex + start + e.compressedSize))
        switch e.method {
        case 0:
            guard raw.count == e.size else { throw ZipError.damaged }
            return raw
        case 8:
            if e.size == 0 { return Data() }
            var out = Data(count: e.size)
            let written: Int = out.withUnsafeMutableBytes { dst in
                raw.withUnsafeBytes { src in
                    guard let d = dst.bindMemory(to: UInt8.self).baseAddress,
                          let s = src.bindMemory(to: UInt8.self).baseAddress else { return 0 }
                    // Apple's COMPRESSION_ZLIB is raw deflate, which is what a zip entry holds.
                    return compression_decode_buffer(d, e.size, s, raw.count, nil, COMPRESSION_ZLIB)
                }
            }
            guard written == e.size else { throw ZipError.damaged }
            return out
        default:
            throw ZipError.unsupported("a compression method (\(e.method))")
        }
    }
}
