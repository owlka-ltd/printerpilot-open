import Foundation

/// Subject words from a sentence, with no AI. A sentence in a site's keyword box finds nothing. This keeps the words that name the
/// thing. Twin of `hub/printerpilot_hub/ask/keywords.py`: same stop list, same sample sentence pinned on both sides.
enum SearchKeywords {
    static let maxKeywords = 8

    static let stopwords: Set<String> = Set("""
    a about above after again all also am an and any are as at be because been before being below between both but by can
    cannot could did do does doing down during each else few for from further get give had has have having he her here hers
    him his how i if in into is it its just like looking make me more most much my need needs no nor not now of off on once
    only or other our ours out over own please same she should so some such than that the their theirs them then there these
    they this those through to too under until up us very want wanted was we were what when where which while who whom why will
    with would you your yours find finding search show something anything things thing stuff
    can't don't i'd i'll i'm i've let lets see seen see's good nice great cool
    """.split(whereSeparator: { $0 == " " || $0 == "\n" }).map(String.init))

    static func extract(_ text: String) -> [String] {
        var out: [String] = []
        var word = ""
        func flush() {
            var w = word.lowercased()
            word = ""
            while let c = w.last, c == "'" || c == "-" { w.removeLast() }
            guard w.count >= 2, !stopwords.contains(w), !out.contains(w) else { return }
            out.append(w)
        }
        for ch in text {
            if (ch.isASCII && (ch.isLetter || ch.isNumber)) || ((ch == "'" || ch == "-") && !word.isEmpty) {
                word.append(ch)
            } else {
                flush()
                if out.count >= maxKeywords { return out }
            }
        }
        flush()
        return Array(out.prefix(maxKeywords))
    }

    /// The words to put in a site's search box: the subject words joined by spaces; if the sentence has none (all stop
    /// words), the trimmed sentence itself, because searching nothing is worse than searching that.
    static func terms(_ text: String) -> String {
        let w = extract(text)
        return w.isEmpty ? text.trimmingCharacters(in: .whitespacesAndNewlines) : w.joined(separator: " ")
    }
}
