import XCTest
@testable import PrinterPilot

/// What the settings screen decides, tested as functions. The screen draws every one of Orca's settings, so the
/// properties that matter are about COMPLETENESS and ENFORCEMENT, not any one setting:
///  * nothing the schema declares can fall out of the list (sections, search, filters);
///  * a limit comes from the schema, so the same code enforces different limits for different definitions;
///  * what cannot be changed says so and is never offered as a control.
final class SlicerSettingsTests: XCTestCase {

    // MARK: A schema of Orca's size, made up

    /// 883 settings (Orca 2.4.2's own count) across every type, level and category, some with no label and some with no
    /// category, which is the real mixture. Not a copy of any real setting.
    static func bigSchema(count: Int = 883) -> SlicerSchema {
        let types = ["coBool", "coInt", "coFloat", "coPercent", "coFloatOrPercent", "coEnum", "coString", "coPoints",
                     "coFloats", "coInts", "coStrings", "coBools", "coPercents", "coEnums"]
        let cats: [String?] = ["Quality", "Strength", "Speed", "Support", nil, nil, nil, "Machine limits", nil]
        let levels = ["simple", "advanced", "advanced", "expert", "develop", nil]
        var keys: [String: SettingDef] = [:]
        for i in 0..<count {
            let type = types[i % types.count]
            let key = "setting_\(i)_\(["alpha", "beta", "gamma", "delta"][i % 4])"
            var json: [String: Any] = ["type": type, "editable": i % 7 != 0, "key": key]
            if i % 9 != 0 { json["label"] = "Label \(i) \(["wall", "infill", "speed", "fan"][i % 4])" }
            if i % 3 != 0 { json["tooltip"] = "Controls the \(["wall", "infill", "speed", "fan"][(i + 1) % 4]) behaviour number \(i)." }
            if let c = cats[i % cats.count] { json["category"] = c }
            if let l = levels[i % levels.count] { json["level"] = l }
            if type.contains("Enum") { json["enum_values"] = ["a", "b", "c"]; json["enum_labels"] = ["Option A", "Option B", "Option C"] }
            if ["coInt", "coFloat", "coPercent"].contains(type) { json["min"] = 0.0; json["max"] = 100.0 }
            if i % 5 == 0 { json["sidetext"] = "mm" }
            keys[key] = SettingDef(key: key, json: json)!
        }
        return SlicerSchema(orcaTag: "v-test", keys: keys, renameMap: [:])
    }

    static func presetHolding(_ schema: SlicerSchema, every n: Int = 1) -> SlicerPresetValues {
        var values: [String: SettingValue] = [:], source: [String: String] = [:]
        for (i, k) in schema.keys.keys.sorted().enumerated() where i % n == 0 {
            values[k] = .one("1"); source[k] = ["process", "filament", "machine"][i % 3]
        }
        return SlicerPresetValues(vendor: "V", machine: "M", process: "P", filament: "F", values: values, source: source)
    }

    // MARK: Nothing falls out

    /// THE PARITY PROPERTY. With no search and no filter the list is the schema, 883 of 883, each exactly once, in the
    /// sections. REVERT: make `matching` drop `develop` or label-less settings and this fails.
    func testEverySettingTheSchemaDeclaresIsListedOnceInExactlyOneSection() {
        let schema = Self.bigSchema()
        XCTAssertEqual(schema.count, 883)
        let cat = SettingsCatalog(schema: schema, preset: Self.presetHolding(schema))
        XCTAssertEqual(cat.total, 883)
        let all = cat.matching(SettingsQuery(), SlicerOverrides())
        XCTAssertEqual(all.count, 883)
        XCTAssertEqual(Set(all.map(\.key)), Set(schema.keys.keys))
        let sections = cat.sections(SettingsQuery(), SlicerOverrides())
        XCTAssertEqual(sections.reduce(0) { $0 + $1.rows.count }, 883)
        let flat = sections.flatMap(\.rows).map(\.key)
        XCTAssertEqual(flat.count, Set(flat).count, "a setting must not appear in two sections")
        XCTAssertGreaterThan(sections.count, 3, "883 settings need real sections")
    }

    func testEverySettingIsFoundBySearchingItsOwnKey() {
        let schema = Self.bigSchema()
        let cat = SettingsCatalog(schema: schema, preset: nil)
        for k in schema.keys.keys {
            let hits = cat.matching(SettingsQuery(text: k), SlicerOverrides()).map(\.key)
            XCTAssertTrue(hits.contains(k), "\(k) cannot be found by its own name")
        }
    }

    func testLongSectionsSplitWithoutLosingOrRepeatingAnything() {
        let schema = Self.bigSchema()
        let cat = SettingsCatalog(schema: schema, preset: nil)
        for s in cat.sections(SettingsQuery(), SlicerOverrides()) {
            let groups = SettingsCatalog.groups(of: s.rows)
            let flat = groups.flatMap(\.rows).map(\.key)
            XCTAssertEqual(Set(flat), Set(s.rows.map(\.key)), s.title)
            XCTAssertEqual(flat.count, s.rows.count, s.title)
        }
        let short = Array(cat.defs.prefix(10))
        XCTAssertEqual(SettingsCatalog.groups(of: short).count, 1, "a short section is not split")
        XCTAssertEqual(SettingsCatalog.groups(of: short)[0].title, "")
    }

    func testSettingsOrcaDidNotCategoriseAreSectionedByTheKindOfPresetThatHoldsThem() {
        let schema = SlicerSchema(orcaTag: "t", keys: [
            "a": SettingDef(key: "a", type: "coInt"), "b": SettingDef(key: "b", type: "coInt"),
            "c": SettingDef(key: "c", type: "coInt"), "d": SettingDef(key: "d", type: "coInt", category: "Speed"),
            "e": SettingDef(key: "e", type: "coInt")], renameMap: [:])
        let p = SlicerPresetValues(vendor: "", machine: "", process: "", filament: "", values: [:],
                                   source: ["a": "process", "b": "filament", "c": "machine"])
        let cat = SettingsCatalog(schema: schema, preset: p)
        XCTAssertEqual(cat.sectionTitle(schema.keys["a"]!), "More print settings")
        XCTAssertEqual(cat.sectionTitle(schema.keys["b"]!), "Filament settings")
        XCTAssertEqual(cat.sectionTitle(schema.keys["c"]!), "Printer settings")
        XCTAssertEqual(cat.sectionTitle(schema.keys["d"]!), "Speed", "Orca's own category wins")
        XCTAssertEqual(cat.sectionTitle(schema.keys["e"]!), "Other settings", "and a setting no preset holds is still listed")
        XCTAssertEqual(cat.sections(SettingsQuery(), SlicerOverrides()).last?.title, "Other settings", "the catch-all is last")
    }

    /// WITH NO PRESET LOADED, the schema's own `scope` still gives an uncategorised setting a section. 546 of the 858
    /// settings carry no Orca category, and the preset only arrives after a slice has been run, so before this the
    /// first thing a customer opening "All settings" saw was one heap of 546 called "Other settings". Remove the
    /// `?? def.scope` in `sectionTitle` and every assertion below but the last two goes back to "Other settings".
    func testWithNoPresetTheSchemasOwnScopeStillGivesAnUncategorisedSettingASection() {
        let schema = SlicerSchema(orcaTag: "t", keys: [
            "a": SettingDef(key: "a", type: "coInt", scope: "process"),
            "b": SettingDef(key: "b", type: "coInt", scope: "filament"),
            "c": SettingDef(key: "c", type: "coInt", scope: "machine"),
            "d": SettingDef(key: "d", type: "coInt", category: "Speed", scope: "process"),
            "e": SettingDef(key: "e", type: "coInt")], renameMap: [:])
        let cat = SettingsCatalog(schema: schema, preset: nil)
        XCTAssertEqual(cat.sectionTitle(schema.keys["a"]!), "More print settings")
        XCTAssertEqual(cat.sectionTitle(schema.keys["b"]!), "Filament settings")
        XCTAssertEqual(cat.sectionTitle(schema.keys["c"]!), "Printer settings")
        XCTAssertEqual(cat.sectionTitle(schema.keys["d"]!), "Speed", "Orca's own category still wins over the scope")
        XCTAssertEqual(cat.sectionTitle(schema.keys["e"]!), "Other settings", "no category and no scope is still listed")
    }

    /// The loaded preset is this printer's ACTUAL arrangement, so it outranks the schema's general answer.
    func testALoadedPresetOutranksTheSchemasScope() {
        let schema = SlicerSchema(orcaTag: "t", keys: [
            "a": SettingDef(key: "a", type: "coInt", scope: "machine")], renameMap: [:])
        let p = SlicerPresetValues(vendor: "", machine: "", process: "", filament: "", values: [:],
                                   source: ["a": "filament"])
        XCTAssertEqual(SettingsCatalog(schema: schema, preset: p).sectionTitle(schema.keys["a"]!), "Filament settings")
    }

    func testTheSchemaDecoderReadsScope() {
        let def = SettingDef(key: "layer_height", json: ["type": "coFloat", "scope": "process"])
        XCTAssertEqual(def?.scope, "process")
        XCTAssertNil(SettingDef(key: "x", json: ["type": "coFloat"])?.scope, "absent stays absent, never guessed")
    }

    // MARK: Search

    func testSearchNeedsEveryWordAndRanksTheNameFirst() {
        let schema = SlicerSchema(orcaTag: "t", keys: [
            "wall_loops": SettingDef(key: "wall_loops", type: "coInt", label: "Wall loops", tooltip: "Number of walls of every layer."),
            "outer_wall_speed": SettingDef(key: "outer_wall_speed", type: "coFloat", label: "Outer wall", tooltip: "Speed of the outermost wall.", unitsForTest: "mm/s"),
            "infill_note": SettingDef(key: "infill_note", type: "coString", label: "Infill note", tooltip: "Mentions the wall in passing."),
            "fan": SettingDef(key: "fan", type: "coInt", label: "Fan", tooltip: "Cooling.")], renameMap: [:])
        let cat = SettingsCatalog(schema: schema, preset: nil)
        let hits = cat.matching(SettingsQuery(text: "wall"), SlicerOverrides()).map(\.key)
        XCTAssertEqual(hits.first, "wall_loops", "a name that starts with the word comes first")
        XCTAssertEqual(Set(hits), ["wall_loops", "outer_wall_speed", "infill_note"], "a match in the description counts, last")
        XCTAssertEqual(hits.last, "infill_note")
        XCTAssertEqual(cat.matching(SettingsQuery(text: "wall speed"), SlicerOverrides()).map(\.key), ["outer_wall_speed"], "all words are required")
        XCTAssertEqual(cat.matching(SettingsQuery(text: "WALL LOOPS"), SlicerOverrides()).map(\.key), ["wall_loops"], "case does not matter")
        XCTAssertTrue(cat.matching(SettingsQuery(text: "zzzz"), SlicerOverrides()).isEmpty)
        XCTAssertEqual(cat.matching(SettingsQuery(text: "outer wall speed"), SlicerOverrides()).map(\.key), ["outer_wall_speed"], "the key spelled with spaces matches")
    }

    func testSearchReadsTheChoicesAndTheCategoryToo() {
        let schema = SlicerSchema(orcaTag: "t", keys: [
            "pat": SettingDef(key: "pat", type: "coEnum", label: "Pattern", enumValues: ["gyroid"], enumLabels: ["Gyroid"]),
            "x": SettingDef(key: "x", type: "coInt", label: "X", category: "Strength")], renameMap: [:])
        let cat = SettingsCatalog(schema: schema, preset: nil)
        XCTAssertEqual(cat.matching(SettingsQuery(text: "gyroid"), SlicerOverrides()).map(\.key), ["pat"])
        XCTAssertEqual(cat.matching(SettingsQuery(text: "strength"), SlicerOverrides()).map(\.key), ["x"])
    }

    // MARK: Filters

    func testLevelFiltersFollowOrcasOwnLevels() {
        let schema = Self.bigSchema()
        let cat = SettingsCatalog(schema: schema, preset: nil)
        func count(_ l: SettingsLevelFilter) -> Int { cat.matching(SettingsQuery(level: l), SlicerOverrides()).count }
        XCTAssertEqual(count(.all), 883)
        XCTAssertTrue(count(.simple) < count(.advanced) && count(.advanced) < count(.expert) && count(.expert) < count(.all))
        XCTAssertTrue(cat.matching(SettingsQuery(level: .simple), SlicerOverrides()).allSatisfy { $0.level == .simple })
        XCTAssertFalse(cat.matching(SettingsQuery(level: .expert), SlicerOverrides()).contains { $0.level == .develop })
    }

    func testChangedOnlyShowsExactlyWhatWasChanged() {
        let schema = Self.bigSchema()
        let preset = Self.presetHolding(schema)
        let cat = SettingsCatalog(schema: schema, preset: preset)
        var ov = SlicerOverrides()
        XCTAssertTrue(cat.matching(SettingsQuery(changedOnly: true), ov).isEmpty)
        let keys = Array(schema.keys.keys.sorted().prefix(3))
        for k in keys { ov.set(k, to: .one("2"), preset: preset.values[k]) }
        XCTAssertEqual(Set(cat.matching(SettingsQuery(changedOnly: true), ov).map(\.key)), Set(keys))
        ov.set(keys[0], to: .one("1"), preset: preset.values[keys[0]])      // back to the preset's own value
        XCTAssertEqual(Set(cat.matching(SettingsQuery(changedOnly: true), ov).map(\.key)), Set(keys.dropFirst()),
                       "setting a value back to the preset's is not a change")
    }

    func testFiltersCombineWithSearch() {
        let schema = Self.bigSchema()
        let cat = SettingsCatalog(schema: schema, preset: nil)
        let wide = cat.matching(SettingsQuery(text: "wall"), SlicerOverrides()).count
        let narrow = cat.matching(SettingsQuery(text: "wall", level: .simple), SlicerOverrides())
        XCTAssertTrue(narrow.count < wide && narrow.allSatisfy { $0.level == .simple })
    }

    func testTypingASearchIsFastEnoughToDoOnEveryKeystroke() {
        let cat = SettingsCatalog(schema: Self.bigSchema(), preset: nil)
        let t0 = Date()
        for q in ["w", "wa", "wal", "wall", "wall inf", "wall infill beh"] { _ = cat.matching(SettingsQuery(text: q), SlicerOverrides()) }
        XCTAssertLessThan(Date().timeIntervalSince(t0), 0.5, "six keystrokes over 883 settings")
    }

    // MARK: What can be done with a setting

    func testAvailabilityNamesWhyASettingCannotBeChanged() {
        let ok = SettingDef(key: "ok", type: "coInt")
        let unsure = SettingDef(key: "unsure", type: "coBool", editable: false, reasons: ["no label"])
        let absent = SettingDef(key: "absent", type: "coInt")
        let schema = SlicerSchema(orcaTag: "t", keys: ["ok": ok, "unsure": unsure, "absent": absent], renameMap: [:])
        let p = SlicerPresetValues(vendor: "", machine: "", process: "", filament: "", values: ["ok": .one("1"), "unsure": .one("0")], source: [:])
        let cat = SettingsCatalog(schema: schema, preset: p)
        XCTAssertEqual(cat.availability(ok), .editable)
        XCTAssertEqual(cat.availability(unsure), .viewOnly(reasons: ["no label"]), "the hub's low confidence is respected, with its words")
        XCTAssertEqual(cat.availability(absent), .notInPreset, "a slice would be refused for a setting no preset holds")
        let blind = SettingsCatalog(schema: schema, preset: nil, hubReportsValues: false)
        XCTAssertEqual(blind.availability(ok), .hubCannotSay, "a hub that cannot say what presets hold: nothing is offered as editable")
        XCTAssertEqual(blind.availability(unsure), .viewOnly(reasons: ["no label"]))
    }

    // MARK: Limits come from the schema

    /// THE ENFORCEMENT PROPERTY. One validator, two definitions, two sets of limits: nothing is hardcoded. REVERT: compare
    /// against a literal range in `SettingValidator` and one of these two fails.
    func testTheSameValueIsAcceptedOrRefusedByWhatTheSchemaSays() {
        let narrow = SettingDef(key: "n", type: "coFloat", label: "Speed", min: 5, max: 7, sidetext: "mm/s")
        let wide = SettingDef(key: "w", type: "coFloat", label: "Speed", min: 0, max: 1000, sidetext: "mm/s")
        XCTAssertNotNil(SettingValidator.problem(narrow, element: "50"))
        XCTAssertNil(SettingValidator.problem(wide, element: "50"))
        XCTAssertNil(SettingValidator.problem(narrow, element: "6"))
        XCTAssertEqual(SettingValidator.problem(narrow, element: "4"), "Speed must be at least 5 mm/s.")
        XCTAssertEqual(SettingValidator.problem(narrow, element: "7.5"), "Speed can be at most 7 mm/s.")
        XCTAssertNil(SettingValidator.problem(SettingDef(key: "u", type: "coFloat", label: "Open"), element: "-9999"), "no limit in the schema, no limit here")
    }

    func testEachKindRefusesWhatItCannotBe() {
        let int = SettingDef(key: "i", type: "coInt", label: "Walls", min: 0, max: 10)
        XCTAssertNil(SettingValidator.problem(int, element: "3"))
        XCTAssertEqual(SettingValidator.problem(int, element: "2.5"), "Enter a whole number.")
        XCTAssertEqual(SettingValidator.problem(int, element: "abc"), "Enter a whole number.")
        XCTAssertEqual(SettingValidator.problem(int, element: ""), "Enter a whole number.")
        let pct = SettingDef(key: "p", type: "coPercent", label: "Infill", min: 0, max: 100, sidetext: "%")
        XCTAssertNil(SettingValidator.problem(pct, element: "15%"))
        XCTAssertNil(SettingValidator.problem(pct, element: "15"))
        XCTAssertEqual(SettingValidator.problem(pct, element: "150%"), "Infill can be at most 100%.")
        XCTAssertNotNil(SettingValidator.problem(pct, element: "lots"))
        let choice = SettingDef(key: "c", type: "coEnum", enumValues: ["grid", "gyroid"], enumLabels: ["Grid", "Gyroid"])
        XCTAssertNil(SettingValidator.problem(choice, element: "gyroid"))
        XCTAssertNotNil(SettingValidator.problem(choice, element: "honeycomb"))
        XCTAssertNil(SettingValidator.problem(SettingDef(key: "b", type: "coBool"), element: "1"))
        XCTAssertNotNil(SettingValidator.problem(SettingDef(key: "b", type: "coBool"), element: "yes"))
        XCTAssertNil(SettingValidator.problem(SettingDef(key: "s", type: "coString"), element: "anything\nat all"))
        XCTAssertNil(SettingValidator.problem(SettingDef(key: "pt", type: "coPoints"), element: "120x0"))
        XCTAssertNotNil(SettingValidator.problem(SettingDef(key: "pt", type: "coPoints"), element: "north"))
    }

    func testAMillimetreOrPercentSettingHasTwoLimitsOneForEach() {
        let d = SettingDef(key: "b", type: "coFloatOrPercent", label: "Bridge", min: 0, max: 100, maxLiteral: 10, sidetext: "mm or %")
        XCTAssertNil(SettingValidator.problem(d, element: "8"))
        XCTAssertEqual(SettingValidator.problem(d, element: "12"), "Bridge can be at most 10 mm.")
        XCTAssertNil(SettingValidator.problem(d, element: "80%"))
        XCTAssertEqual(SettingValidator.problem(d, element: "120%"), "Bridge can be at most 100%.")
        XCTAssertNotNil(SettingValidator.problem(d, element: "wide"))
    }

    func testEveryValueOfAPerExtruderSettingIsChecked() {
        let d = SettingDef(key: "t", type: "coInts", label: "Temperature", min: 0, max: 400, sidetext: "℃")
        XCTAssertNil(SettingValidator.problem(d, value: .many(["220", "225"])))
        XCTAssertEqual(SettingValidator.problem(d, value: .many(["220", "500"])), "Temperature can be at most 400 ℃.")
    }

    func testTheRangeIsStatedBeforeItIsHit() {
        XCTAssertEqual(SettingValidator.rangeNote(SettingDef(key: "a", type: "coInt", min: 0, max: 90, sidetext: "°")), "Between 0 and 90 °")
        XCTAssertEqual(SettingValidator.rangeNote(SettingDef(key: "a", type: "coFloat", min: 0.05, sidetext: "mm")), "At least 0.05 mm")
        XCTAssertEqual(SettingValidator.rangeNote(SettingDef(key: "a", type: "coPercent", min: 0, max: 100)), "Between 0 and 100%")
        XCTAssertNil(SettingValidator.rangeNote(SettingDef(key: "a", type: "coFloat")), "no limit stated, none claimed")
        XCTAssertNil(SettingValidator.rangeNote(SettingDef(key: "a", type: "coString")))
    }

    func testAPercentIsStoredTheWayOrcaWritesIt() {
        let pct = SettingDef(key: "p", type: "coPercent")
        XCTAssertEqual(SettingValidator.normalised(pct, element: " 20 "), "20%")
        XCTAssertEqual(SettingValidator.normalised(pct, element: "20%"), "20%")
        XCTAssertEqual(SettingValidator.normalised(SettingDef(key: "f", type: "coFloat"), element: " 0.2 "), "0.2")
    }

    func testAMillimetreValueFallsBackToTheSettingsOnlyLimitWhenThereIsNoSeparateOne() {
        let d = SettingDef(key: "b", type: "coFloatOrPercent", label: "Width", min: 0, max: 50, sidetext: "mm or %")
        XCTAssertNil(SettingValidator.problem(d, element: "40"))
        XCTAssertEqual(SettingValidator.problem(d, element: "60"), "Width can be at most 50 mm.", "the one limit Orca states applies to both")
        XCTAssertEqual(SettingValidator.problem(d, element: "60%"), "Width can be at most 50%.")
    }

    // MARK: Settings the schema does not define

    /// Measured on a real Snapmaker U1 preset: it holds 30 settings the hub's schema has no definition for (the
    /// per-filament retraction overrides among them). They are the customer's settings, so they are listed, with their
    /// values, view-only. REVERT: build the catalog from the schema alone and these vanish.
    func testASettingThePresetHoldsButTheSchemaDoesNotDefineIsStillListedAndViewOnly() {
        let schema = SlicerSchema(orcaTag: "t", keys: ["known": SettingDef(key: "known", type: "coInt", label: "Known")], renameMap: [:])
        let p = SlicerPresetValues(vendor: "", machine: "", process: "", filament: "",
                                   values: ["known": .one("1"), "filament_retraction_length": .many(["0.8"]), "wall_infill_order": .one("inner wall/outer wall/infill")],
                                   source: ["filament_retraction_length": "filament", "wall_infill_order": "process"])
        let cat = SettingsCatalog(schema: schema, preset: p)
        XCTAssertEqual(cat.total, 3)
        XCTAssertEqual(cat.undeclaredCount, 2)
        let extra = cat.defs.first { $0.key == "filament_retraction_length" }!
        XCTAssertEqual(extra.title, "Filament retraction length", "no label: the key, made readable")
        guard case .viewOnly(let why) = cat.availability(extra) else { return XCTFail("must be view-only") }
        XCTAssertTrue(why.joined().contains("not in the hub's settings list"))
        XCTAssertEqual(cat.current(extra, SlicerOverrides()), .many(["0.8"]), "its value is shown")
        XCTAssertEqual(cat.sectionTitle(extra), "Filament settings")
        XCTAssertEqual(cat.matching(SettingsQuery(text: "retraction"), SlicerOverrides()).map(\.key), ["filament_retraction_length"], "and it is searchable")
    }

    /// The count was computed and no screen said it: a customer could not tell that some of what they were looking at was only
    /// partly understood. REVERT: return nil from `undeclaredSentence` and the first two assertions fail.
    func testTheCountOfUndeclaredSettingsIsSaidInWordsAndOnlyWhenThereAreSome() {
        let schema = SlicerSchema(orcaTag: "t", keys: ["known": SettingDef(key: "known", type: "coInt", label: "Known")], renameMap: [:])
        func catalog(_ extra: [String]) -> SettingsCatalog {
            var values: [String: SettingValue] = ["known": .one("1")]
            for k in extra { values[k] = .one("1") }
            return SettingsCatalog(schema: schema, preset: SlicerPresetValues(vendor: "", machine: "", process: "", filament: "", values: values, source: [:]))
        }
        XCTAssertEqual(catalog(["a", "b"]).undeclaredSentence, "2 settings in your presets aren't in the hub's settings list, so they are shown view-only.")
        XCTAssertEqual(catalog(["a"]).undeclaredSentence, "1 setting in your presets isn't in the hub's settings list, so it is shown view-only.")
        XCTAssertNil(catalog([]).undeclaredSentence, "nothing is claimed when nothing is missing")
    }

    func testOnlyWhatICanChangeHidesWhatAPresetDoesNotSet() {
        let schema = SlicerSchema(orcaTag: "t", keys: [
            "can": SettingDef(key: "can", type: "coInt"), "cannot": SettingDef(key: "cannot", type: "coInt"),
            "unsure": SettingDef(key: "unsure", type: "coInt", editable: false)], renameMap: [:])
        let p = SlicerPresetValues(vendor: "", machine: "", process: "", filament: "",
                                   values: ["can": .one("1"), "unsure": .one("1")], source: [:])
        let cat = SettingsCatalog(schema: schema, preset: p)
        XCTAssertEqual(cat.matching(SettingsQuery(editableOnly: true), SlicerOverrides()).map(\.key), ["can"])
        XCTAssertEqual(cat.matching(SettingsQuery(), SlicerOverrides()).count, 3, "off, everything is there")
        let c = cat.availabilityCounts()
        XCTAssertEqual(c, .init(editable: 1, viewOnly: 1, notASliceSetting: 0, other: 1), "`cannot` is an old hub's unknown, not a verdict")
        XCTAssertTrue(SettingsQuery(editableOnly: true).isFiltering)
    }

    /// Measured on a real U1 preset: the 13 per-filament retraction overrides are stored as "nil" ("use the printer's own").
    /// The validator called every one of them a mistake. REVERT: drop the nullable check and these fail.
    func testNilIsALegalValueForANullableSettingAndOnlyForThose() {
        let nullable = SettingDef(key: "filament_retraction_length", type: "coFloats", label: "Retraction length", min: 0, sidetext: "mm", nullable: true)
        XCTAssertNil(SettingValidator.problem(nullable, value: .many(["nil"])))
        XCTAssertEqual(SettingText.display(nullable, value: .many(["nil"])), "Printer's own")
        XCTAssertEqual(SettingText.display(nullable, value: .many(["0.8"])), "0.8 mm")
        XCTAssertNotNil(SettingValidator.problem(nullable, element: "-1"), "limits still apply to a number")
        let plain = SettingDef(key: "x", type: "coFloats", label: "X")
        XCTAssertNotNil(SettingValidator.problem(plain, element: "nil"), "a setting that is not nullable has no such value")
        let bool = SettingDef(key: "filament_wipe", type: "coBools", nullable: true)
        XCTAssertNil(SettingValidator.problem(bool, element: "nil"))
    }

    // MARK: Settings the presets never mention (the 496 that could not be changed)

    private func silentCatalog(defaults: [String: SettingValue]?, error: String? = nil, unrecognised: Set<String> = []) -> (SettingsCatalog, [String: SettingDef]) {
        // `silent` carries a SCOPE, which is what makes a setting no preset mentions changeable: it is how the
        // runner knows which of the three preset files to write the change into. `cli` is what the hub now calls
        // not-a-setting (a command-line option), stated by the hub rather than inferred from Orca's silence.
        let k: [String: SettingDef] = [
            "held": SettingDef(key: "held", type: "coInt"),
            "silent": SettingDef(key: "silent", type: "coBool", scope: "process"),
            "cli": SettingDef(key: "cli", type: "coBool", settable: false, unsettableClass: "commandline"),
            "unsure": SettingDef(key: "unsure", type: "coInt", confident: false, reasons: ["no label"], scope: "process"),
            "fork": SettingDef(key: "fork", type: "coString"), "ro": SettingDef(key: "ro", type: "coInt", editable: false)]
        let p = SlicerPresetValues(vendor: "", machine: "", process: "", filament: "", values: ["held": .one("1"), "fork": .one("x")],
                                   source: ["silent": "process"], defaults: defaults, defaultsError: error, unrecognised: unrecognised)
        return (SettingsCatalog(schema: SlicerSchema(orcaTag: "t", keys: k, renameMap: [:]), preset: p), k)
    }

    /// THE BAR: a setting the preset is silent about is changeable when the hub knows what Orca uses for it.
    /// REVERT: return `.notInPreset` for any key not in `values` and `silent` stops being editable.
    func testASettingThePresetIsSilentAboutIsEditableOnceTheHubKnowsOrcasValue() {
        let (cat, k) = silentCatalog(defaults: ["silent": .one("0"), "unsure": .one("5")])
        XCTAssertEqual(cat.availability(k["held"]!), .editable)
        XCTAssertEqual(cat.availability(k["silent"]!), .editable)
        XCTAssertEqual(cat.baseValue(k["silent"]!), .one("0"), "its value is Orca's own")
        XCTAssertEqual(cat.availability(k["cli"]!), .notASliceSetting(kind: "commandline"),
                       "known to the hub as no preset setting: said, and said WHICH sort")
        XCTAssertEqual(cat.availability(k["unsure"]!), .editable, "the hub's doubt does not lock the customer out")
        XCTAssertFalse(k["unsure"]!.confident)
        guard case .viewOnly = cat.availability(k["ro"]!) else { return XCTFail("Orca's own read-only stays read-only") }
        XCTAssertEqual(cat.matching(SettingsQuery(editableOnly: true), SlicerOverrides()).map(\.key).sorted(), ["fork", "held", "silent", "unsure"])
    }

    func testAChangeToASilentSettingIsAChangeAgainstOrcasValueAndCountsAsOne() {
        let (cat, k) = silentCatalog(defaults: ["silent": .one("0")])
        var ov = SlicerOverrides()
        ov.set("silent", to: .one("1"), preset: cat.baseValue(k["silent"]!))
        XCTAssertEqual(ov.count, 1)
        ov.set("silent", to: .one("0"), preset: cat.baseValue(k["silent"]!))
        XCTAssertTrue(ov.isEmpty, "back at Orca's own value is no change")
    }

    func testNewPresetsKeepAChangeToASilentSettingAndDropOneTheyCannotCarry() {
        var ov = SlicerOverrides()
        ov.set("silent", to: .one("1"), preset: .one("0"))
        ov.set("gone", to: .one("1"), preset: .one("0"))
        let p = SlicerPresetValues(vendor: "", machine: "", process: "", filament: "", values: [:], source: [:], defaults: ["silent": .one("0")])
        XCTAssertEqual(ov.reconcile(with: p), ["gone"])
        XCTAssertEqual(ov.values.keys.sorted(), ["silent"])
    }

    func testWhenOrcaCouldNotBeAskedASilentSettingSaysWhyAndIsNotOffered() {
        let (cat, k) = silentCatalog(defaults: nil, error: "OrcaSlicer failed with exit code 232.")
        // A setting with a SCOPE is unaffected: the runner knows which preset file to write it into, so not
        // knowing Orca's current value costs the customer a "was" to compare against, not the edit itself.
        XCTAssertEqual(cat.availability(k["silent"]!), .editable)
        // With no scope there is nowhere to write it and no value to show, so the hub's own words are shown.
        let noScope = SettingDef(key: "nowhere", type: "coBool")
        XCTAssertEqual(cat.availability(noScope), .defaultsUnavailable("OrcaSlicer failed with exit code 232."))
        XCTAssertEqual(cat.availability(k["held"]!), .editable, "what the preset holds is still changeable")
    }

    func testAnOldHubStillSaysTheSettingCannotBeChangedRatherThanOfferingIt() {
        let (cat, k) = silentCatalog(defaults: nil)
        XCTAssertEqual(cat.availability(k["silent"]!), .editable,
                       "a scope is enough on its own: the runner knows where to write it without asking Orca")
        let noScope = SettingDef(key: "silent", type: "coBool")
        XCTAssertEqual(cat.availability(noScope), .notInPreset, "with no scope and no defaults, nothing is claimed")
    }

    // MARK: Agreeing with the runner about what can be changed

    /// THE BAR: the screen must not offer an edit the hub's runner will refuse.
    ///
    /// The runner writes an override into the preset file that holds the setting, and when none does it uses the
    /// setting's `scope`; with no scope it refuses the WHOLE SLICE. Measured on a real Snapmaker U1 against
    /// OrcaSlicer 2.4.2, the old rule ("does Orca report a value for it") offered 21 settings that would have
    /// done exactly that.
    ///
    /// REVERT: put `if let d = p.defaults { return d[key] != nil ? .editable : .notASliceSetting }` back in
    /// `availability` and `testRunnerRefuses` fails on `reported` -- it is in Orca's dump, so it reads as
    /// editable, while the runner has nowhere to write it.
    func testASettingOrcaReportsButFilesNowhereIsNotOfferedBecauseTheRunnerWouldRefuseTheSlice() {
        let reported = SettingDef(key: "reported", type: "coBool")      // no scope
        let filed = SettingDef(key: "filed", type: "coBool", scope: "process")
        let k = ["reported": reported, "filed": filed]
        let p = SlicerPresetValues(vendor: "", machine: "", process: "", filament: "", values: [:], source: [:],
                                   defaults: ["reported": .one("1"), "filed": .one("1")])
        let cat = SettingsCatalog(schema: SlicerSchema(orcaTag: "t", keys: k, renameMap: [:]), preset: p)
        XCTAssertEqual(cat.availability(reported), .noPresetHoldsIt,
                       "Orca reports it but keeps it in no preset, so there is nowhere to write a change")
        XCTAssertEqual(cat.availability(filed), .editable)
    }

    /// THE BAR: a setting upstream marks `nocli` is never offered, because Orca ignores it when the hub sends it.
    /// That also keeps every credential out of the list: upstream marks the whole print-host block `nocli`.
    /// REVERT: drop the `if !def.settable` line from `availability` and both assertions below fail.
    func testASettingOrcaRefusesOnTheCommandLineIsNotOfferedAndSaysWhichSortItIs() {
        let apikey = SettingDef(key: "printhost_apikey", type: "coString", scope: "machine",
                                settable: false, unsettableClass: "bookkeeping")
        let result = SettingDef(key: "print_time", type: "coString", settable: false, unsettableClass: "result")
        let k = ["printhost_apikey": apikey, "print_time": result]
        let p = SlicerPresetValues(vendor: "", machine: "", process: "", filament: "",
                                   values: ["printhost_apikey": .one("secret")], source: [:], defaults: [:])
        let cat = SettingsCatalog(schema: SlicerSchema(orcaTag: "t", keys: k, renameMap: [:]), preset: p)
        XCTAssertEqual(cat.availability(apikey), .notASliceSetting(kind: "bookkeeping"),
                       "a preset holding it is not a reason to offer it: Orca refuses it on the command line")
        XCTAssertEqual(cat.availability(result), .notASliceSetting(kind: "result"))
    }

    /// Every sort of unchangeable setting says what it IS, never that the app failed to understand it.
    /// REVERT: make `SettingWhy.cannotChange` return one string for all kinds and the distinctness check fails.
    func testEverySortOfUnchangeableSettingHasItsOwnPlainSentence() {
        let kinds = ["result", "commandline", "transform", "state", "placeholder", "resin", "bookkeeping"]
        var seen = Set<String>()
        for kind in kinds {
            let s = SettingWhy.cannotChange(kind: kind, title: "Thing")
            XCTAssertFalse(s.isEmpty, kind)
            XCTAssertFalse(s.lowercased().contains("could not read"), "\(kind): not an apology about the hub")
            XCTAssertFalse(s.lowercased().contains("not sure"), "\(kind): not an apology about the hub")
            XCTAssertTrue(seen.insert(s).inserted, "\(kind) must not reuse another sort's sentence")
        }
        // A kind the hub has not taught this app about still says something true rather than nothing.
        XCTAssertFalse(SettingWhy.cannotChange(kind: "something_new", title: "Thing").isEmpty)
    }

    /// An older hub sends no `settable`, and must behave exactly as it did rather than hiding 221 settings.
    func testAnOlderHubThatNeverHeardOfSettableStillOffersEverythingItDidBefore() {
        let d = SettingDef(key: "x", json: ["type": "coBool"])
        XCTAssertTrue(d?.settable ?? false, "absent means settable, not unsettable")
        XCTAssertNil(d?.unsettableClass)
    }

    func testASettingThisOrcaDoesNotDefineIsViewOnlyWithTheReasonAndNeverOffered() {
        let (cat, k) = silentCatalog(defaults: [:], unrecognised: ["fork"])
        guard case .viewOnly(let why) = cat.availability(k["fork"]!) else { return XCTFail("must be view-only") }
        XCTAssertTrue(why.joined().contains("does not define this setting"), why.joined())
        XCTAssertEqual(cat.availabilityCounts().viewOnly, 2, "the fork's one and Orca's read-only one")
    }

    // MARK: Showing values

    func testValuesAreShownWithTheirUnitsAndChoicesWithTheirLabels() {
        let mm = SettingDef(key: "a", type: "coFloat", sidetext: "mm")
        XCTAssertEqual(SettingText.display(mm, value: .one("0.2")), "0.2 mm")
        XCTAssertEqual(SettingText.display(SettingDef(key: "b", type: "coBool"), value: .one("1")), "On")
        XCTAssertEqual(SettingText.display(SettingDef(key: "b", type: "coBool"), value: .one("0")), "Off")
        XCTAssertEqual(SettingText.display(SettingDef(key: "p", type: "coPercent"), value: .one("15")), "15%")
        XCTAssertEqual(SettingText.display(SettingDef(key: "e", type: "coEnum", enumValues: ["g"], enumLabels: ["Gyroid"]), value: .one("g")), "Gyroid")
        XCTAssertEqual(SettingText.display(SettingDef(key: "t", type: "coInts", sidetext: "℃"), value: .many(["220", "225"])), "220 ℃ · 225 ℃")
        XCTAssertEqual(SettingText.display(mm, value: .one("")), "—")
        XCTAssertEqual(SettingText.display(SettingDef(key: "g", type: "coString", multiline: true), value: .one("G28\nG1 Z0.3")), "G28", "G-code shows its first line in a row")
        let either = SettingDef(key: "f", type: "coFloatOrPercent", sidetext: "mm or %")
        XCTAssertEqual(SettingText.display(either, value: .one("0.4")), "0.4 mm")
        XCTAssertEqual(SettingText.display(either, value: .one("150%")), "150%")
    }

    func testANumberReadsWithoutATrailingPointZero() {
        XCTAssertEqual(SettingText.number(100), "100"); XCTAssertEqual(SettingText.number(0.2), "0.2"); XCTAssertEqual(SettingText.number(0.05), "0.05")
    }

    // MARK: The customer's changes

    func testASettingBackAtThePresetsValueIsNoLongerAChange() {
        var ov = SlicerOverrides()
        ov.set("layer_height", to: .one("0.12"), preset: .one("0.2"))
        XCTAssertEqual(ov.count, 1)
        ov.set("layer_height", to: .one("0.20"), preset: .one("0.2"))
        XCTAssertTrue(ov.isEmpty, "0.20 is the preset's 0.2")
        ov.set("sparse_infill_density", to: .one("15"), preset: .one("15%"))
        XCTAssertTrue(ov.isEmpty, "15 is the preset's 15%")
        ov.set("nozzle_temperature", to: .many(["215", "215"]), preset: .many(["220", "220"]))
        XCTAssertEqual(ov.count, 1)
        ov.resetAll()
        XCTAssertTrue(ov.isEmpty)
    }

    func testChoosingOtherPresetsDropsChangesThatNoLongerApplyAndSaysWhich() {
        var ov = SlicerOverrides()
        ov.set("a", to: .one("9"), preset: .one("1"))
        ov.set("b", to: .one("9"), preset: .one("1"))
        ov.set("c", to: .one("9"), preset: .one("1"))
        let newPreset = SlicerPresetValues(vendor: "", machine: "", process: "", filament: "",
                                           values: ["a": .one("1"), "c": .one("9")], source: [:])
        let dropped = ov.reconcile(with: newPreset)
        XCTAssertEqual(dropped, ["b"], "the new presets hold no `b`: a slice would be refused for it")
        XCTAssertEqual(ov.values.keys.sorted(), ["a"], "`c` now equals the new preset, so it is no change at all")
        let text = SliceFlowModel.droppedText(["b"], schema: SlicerSchema(orcaTag: "", keys: ["b": SettingDef(key: "b", type: "coInt", label: "Bee")], renameMap: [:]))
        XCTAssertTrue(text.contains("Bee"), text)
    }

    // MARK: A printer's credentials are never put on screen

    /// THE BAR: a printer's API key must never be rendered, even on a row that is refusing to let you edit it.
    ///
    /// Found by review. Making the print-host block `settable: false` stopped it being OFFERED and was
    /// mistaken for stopping it being SHOWN -- the view-only row draws the value it will not let you change. A
    /// Snapmaker U1's presets hold none of these keys so nothing appeared in testing, but OrcaSlicer writes
    /// `printhost_apikey` into a user's own printer preset as soon as they set up a network printer in Orca,
    /// and it would then have been on the phone in plain text.
    ///
    /// REVERT: delete the `if def.hidesValue` line from `SettingText.display` and the first assertion fails
    /// with the key itself in the message.
    func testAPrintersApiKeyIsNeverRenderedAnywhereOnTheSettingsScreen() {
        let secret = "ak_live_31f9c2b7d4e6"
        let apikey = SettingDef(key: "printhost_apikey", type: "coString", label: "API Key", scope: "machine",
                                settable: false, unsettableClass: "connection")
        let host = SettingDef(key: "print_host", type: "coString", scope: "machine",
                              settable: false, unsettableClass: "connection")
        let agent = SettingDef(key: "printer_agent", type: "coString", scope: "machine",
                               settable: false, unsettableClass: "connection")

        // EVERY way the screen turns a value into text, for each of the three shapes a value can take.
        for def in [apikey, host, agent] {
            for value: SettingValue in [.one(secret), .many([secret]), .many([secret, secret])] {
                let shown = SettingText.display(def, value: value)
                XCTAssertFalse(shown.contains(secret), "\(def.key) leaked through display(value:): \(shown)")
                XCTAssertEqual(shown, SettingText.withheld, "and it says what it is withholding")
            }
            XCTAssertFalse(SettingText.display(def, element: secret).contains(secret),
                           "\(def.key) leaked through display(element:)")
        }

        // And through the catalog, with the secret really sitting in a preset the way Orca saves it.
        let k = ["printhost_apikey": apikey, "layer_height": SettingDef(key: "layer_height", type: "coFloat",
                                                                        scope: "process")]
        let p = SlicerPresetValues(vendor: "V", machine: "M", process: "P", filament: "F",
                                   values: ["printhost_apikey": .one(secret), "layer_height": .one("0.2")],
                                   source: ["printhost_apikey": "machine"], defaults: [:])
        let cat = SettingsCatalog(schema: SlicerSchema(orcaTag: "t", keys: k, renameMap: [:]), preset: p)
        let current = try? XCTUnwrap(cat.current(apikey, SlicerOverrides()))
        XCTAssertEqual(current, .one(secret), "the hub did send it, so this test is exercising the real case")
        XCTAssertFalse(SettingText.display(apikey, value: current!).contains(secret))

        // It is still VISIBLE as a setting, with a sentence: hiding the row would be the other failure.
        XCTAssertEqual(cat.availability(apikey), .notASliceSetting(kind: "connection"))
        let why = SettingWhy.cannotChange(kind: "connection", title: apikey.title)
        XCTAssertFalse(why.isEmpty)
        XCTAssertFalse(why.contains(secret))
        XCTAssertTrue(cat.matching(SettingsQuery(), SlicerOverrides()).contains { $0.key == "printhost_apikey" },
                      "the setting is listed; only its value is withheld")
        // An ordinary setting is unaffected -- this is not a blanket blanking of values.
        XCTAssertEqual(SettingText.display(k["layer_height"]!, value: .one("0.2")), "0.2")
    }

    /// TWO MORE PLACES THE RAW VALUE REACHED THE SCREEN, found by sweeping every render site rather than
    /// trusting the one the review named. Neither consulted a `SettingDef` at all, so neither was covered by
    /// the def-based rule:
    ///
    ///   * the slice result's "Orca did not use your change to X: you asked for Y" sentence, and
    ///   * the plan card's fallback for a key the schema does not define.
    ///
    /// Both now use the key-only form of the rule.
    ///
    /// REVERT: drop the `SettingDef.hidesValue(key:)` guard from `SliceResultText.notApplied` and the first
    /// assertion fails with the key in the message.
    func testTheSliceResultNeverPrintsACredentialEither() {
        let secret = "ak_live_31f9c2b7d4e6"
        let sentence = SliceResultText.notApplied(key: "printhost_apikey", label: "API Key",
                                                  requested: .one(secret), resolved: .one("something else"))
        XCTAssertFalse(sentence.contains(secret), sentence)
        XCTAssertTrue(sentence.contains("API Key"), "it still says WHICH setting did not take")
        XCTAssertTrue(sentence.lowercased().contains("connection"), "and why the value is not shown")

        // An ordinary setting still says exactly what was asked for and what Orca used.
        let ordinary = SliceResultText.notApplied(key: "layer_height", label: "Layer height",
                                                  requested: .one("0.3"), resolved: .one("0.2"))
        XCTAssertTrue(ordinary.contains("0.3") && ordinary.contains("0.2"), ordinary)
    }

    /// The key-only form must agree with the def-based one, or a value could be withheld in one place and
    /// printed in another.
    func testTheKeyOnlyAndDefinitionBasedCredentialRulesAgree() {
        for key in ["printhost_apikey", "print_host", "printer_agent", "layer_height", "printable_area"] {
            XCTAssertEqual(SettingDef.hidesValue(key: key), SettingDef(key: key, type: "coString").hidesValue, key)
        }
    }

    /// The rule is keyed on the name, and it must cover the whole block rather than the three keys that are
    /// obviously secret -- a narrower list would be one upstream rename away from leaking.
    func testTheWholePrintHostBlockWithholdsItsValueNotJustTheObviousSecrets() {
        for key in ["printhost_apikey", "printhost_password", "printhost_user", "printhost_port",
                    "printhost_cafile", "printhost_authorization_type", "printhost_ssl_ignore_revoke",
                    "print_host", "printer_agent", "bbl_use_printhost"] {
            XCTAssertTrue(SettingDef(key: key, type: "coString").hidesValue, key)
        }
        for key in ["layer_height", "wall_loops", "printable_area", "printer_model", "host_type"] {
            XCTAssertFalse(SettingDef(key: key, type: "coString").hidesValue, "\(key) is not a credential")
        }
    }

    /// Every unchangeable sort says something true of its own members. "Preset bookkeeping" was being said of
    /// an API key, which is simply false, so connection details are their own sort now.
    func testAConnectionDetailIsNotDescribedAsPresetBookkeeping() {
        let connection = SettingWhy.cannotChange(kind: "connection", title: "API Key")
        let bookkeeping = SettingWhy.cannotChange(kind: "bookkeeping", title: "Inherits")
        XCTAssertNotEqual(connection, bookkeeping)
        XCTAssertFalse(connection.lowercased().contains("bookkeeping"))
        XCTAssertTrue(connection.lowercased().contains("keychain"), "it says where the sign-in really lives")
    }

    // MARK: Points

    /// THE BAR: a point value keeps the separator OrcaSlicer used for it. Measured on a real Snapmaker U1, a
    /// `coPoint` is comma separated ("3,3") and a `coPoints` is x separated ("270.5x271"), so normalising to one
    /// favourite would hand Orca a shape it did not use for that setting.
    /// REVERT: make `SettingPoint.text` always join with "x" and the `bed_mesh_min` assertion fails.
    func testAPointKeepsTheSeparatorOrcaUsedForIt() {
        let comma = SettingPoint("3,3")
        XCTAssertEqual(comma?.separator, ",")
        XCTAssertEqual(comma?.text, "3,3")
        let ex = SettingPoint("270.5x271")
        XCTAssertEqual(ex?.separator, "x")
        XCTAssertEqual(ex?.text, "270.5x271")
        var edited = comma
        edited?.x = "4"
        XCTAssertEqual(edited?.text, "4,3", "editing X must not switch the separator to x")
        XCTAssertEqual(SettingPoint("  12 , 7 ")?.text, "12,7", "whitespace is trimmed, not kept")
    }

    /// THE BAR: clearing one coordinate of a point must NEVER change the other one.
    ///
    /// Found by review. The editor kept only the joined "12x271" and re-read it on every keystroke. Backspace
    /// the X and it became "x271", which cannot be parsed, so the fields fell back to a blank 0/0 -- and the
    /// next digit typed landed on that blank, so the 271 the customer had already entered silently became 0.
    /// On `printable_area` that moves a corner of the bed outline without saying so.
    ///
    /// Pure functions, so this needs no simulator to prove.
    ///
    /// REVERT: have `join` substitute `blank` for an unparseable point instead of returning a problem, and the
    /// "Y survived" assertion fails with y == "0".
    func testClearingXLeavesYExactlyAsTheCustomerTypedIt() {
        let def = SettingDef(key: "printable_area", type: "coPoints", min: 0, max: 300)

        // Start from a real value, then clear the X as a backspace would.
        var axes = SettingPointList.axes(of: ["12x271"], def: def)
        XCTAssertEqual(axes, [["12", "271"]])
        axes[0][0] = ""

        let (elements, problem) = SettingPointList.join(def, axes: axes)
        XCTAssertNil(elements, "a half-written point must not be stored at all")
        XCTAssertNotNil(problem)
        XCTAssertTrue(problem!.contains("X") && problem!.contains("Y"), problem!)
        XCTAssertEqual(axes[0][1], "271", "Y survived: it is not rewritten by the failure to parse X")

        // And the next keystroke lands on the typed Y, not on a zero.
        axes[0][0] = "4"
        let (after, stillWrong) = SettingPointList.join(def, axes: axes)
        XCTAssertNil(stillWrong)
        XCTAssertEqual(after, ["4x271"], "not 4x0")
    }

    /// The same for a list: one incomplete point withholds the whole value and names which point, and none of
    /// the other points is touched.
    func testOneIncompletePointInAListWithholdsTheChangeAndNamesIt() {
        let def = SettingDef(key: "printable_area", type: "coPoints", min: 0, max: 300)
        var axes = SettingPointList.axes(of: ["0x0", "270x0", "270x270", "0x270"], def: def)
        axes[2][1] = ""                                     // clear the Y of the third corner

        let (elements, problem) = SettingPointList.join(def, axes: axes)
        XCTAssertNil(elements)
        XCTAssertEqual(problem?.contains("point 3"), true, problem ?? "nil")
        XCTAssertEqual(axes[3], ["0", "270"], "the fourth corner is untouched")
        XCTAssertEqual(axes[2][0], "270", "and the third corner's X is untouched")

        axes[2][1] = "270"
        XCTAssertEqual(SettingPointList.join(def, axes: axes).elements, ["0x0", "270x0", "270x270", "0x270"])
    }

    /// Out of range is reported per axis and per point, from the schema's own min and max, and nothing is
    /// stored -- the same rule the number fields follow.
    func testAPointOutsideTheSchemasRangeIsNotStoredAndSaysWhichPoint() {
        let def = SettingDef(key: "printable_area", type: "coPoints", min: 0, max: 300)
        let axes = [["0", "0"], ["301", "10"]]
        let (elements, problem) = SettingPointList.join(def, axes: axes)
        XCTAssertNil(elements)
        XCTAssertEqual(problem?.contains("Point 2"), true, problem ?? "nil")
        XCTAssertEqual(problem?.contains("300"), true, "names the limit")
    }

    /// Joining keeps the separator the value arrived with, for a list and for a single comma-separated point.
    func testJoinKeepsTheSeparatorTheValueArrivedWith() {
        let points = SettingDef(key: "printable_area", type: "coPoints")
        XCTAssertEqual(SettingPointList.join(points, axes: SettingPointList.axes(of: ["1x2"], def: points)).elements,
                       ["1x2"])
        let point = SettingDef(key: "bed_mesh_min", type: "coPoint")
        XCTAssertEqual(SettingPointList.join(point, axes: SettingPointList.axes(of: ["3,3"], def: point)).elements,
                       ["3,3"], "a coPoint is comma separated and must stay so")
    }

    /// A value we cannot read is never reshaped into one we can: nil, so the caller leaves it alone.
    func testSomethingThatIsNotTwoNumbersIsNotReadAsAPoint() {
        for raw in ["", "12", "axb", "1x2x3", "1,2,3", "x", "1x"] {
            XCTAssertNil(SettingPoint(raw), raw)
        }
    }

    /// THE BAR: both numbers of a point are checked against the setting's OWN min and max from the schema, which
    /// is the same source the float fields use -- never a second list kept by hand.
    /// REVERT: drop the min/max loop from `pointProblem` and the out-of-range assertions fail.
    func testBothNumbersOfAPointAreCheckedAgainstTheSchemasOwnRange() {
        let def = SettingDef(key: "printable_area", type: "coPoints", min: 0, max: 300)
        XCTAssertNil(SettingValidator.pointProblem(def, element: "10x20"))
        XCTAssertNil(SettingValidator.pointProblem(def, element: "0x300"))
        XCTAssertEqual(SettingValidator.pointProblem(def, element: "-1x20")?.contains("X") , true)
        XCTAssertEqual(SettingValidator.pointProblem(def, element: "10x301")?.contains("Y"), true)
        XCTAssertTrue(SettingValidator.pointProblem(def, element: "10x301")!.contains("300"), "names the limit")
        XCTAssertNotNil(SettingValidator.pointProblem(def, element: "wat"))
        // The same answer through the general entry point the screen uses.
        XCTAssertNotNil(SettingValidator.problem(def, element: "-1x20"))
        XCTAssertNil(SettingValidator.problem(def, element: "10x20"))
    }

    /// THE BAR: the one point-GROUPS setting Orca has could be edited but never SAVED -- its value was checked
    /// against the single-point pattern, which rejects every group of them, so the override was never stored.
    /// REVERT: remove the `coPointsGroups` early return from `SettingValidator.problem` and this fails.
    func testAPointGroupsValueIsAcceptedVerbatimRatherThanRejectedByThePointPattern() {
        let groups = SettingDef(key: "extruder_printable_area", type: "coPointsGroups")
        XCTAssertNil(SettingValidator.problem(groups, element: "0x0,220x0,220x220,0x220"),
                     "a group of points is not one point and must not be judged as one")
        XCTAssertNil(SettingValidator.problem(groups, element: ""))
        // A plain points setting is still checked properly, so this is not a blanket amnesty.
        XCTAssertNotNil(SettingValidator.problem(SettingDef(key: "printable_area", type: "coPoints"),
                                                 element: "0x0,220x0"))
    }

    /// THE BAR: an EMPTY point list must still be editable. `head_wrap_detect_zone` and `wrapping_exclude_area`
    /// arrive from a real Orca as `[]`; the screen drew one field per existing value, so it drew none and there
    /// was no way to add the first point.
    /// REVERT: return `[]` from `startingDraft` and the non-empty assertions fail.
    func testAnEmptyPointListStillGetsAFieldToTypeTheFirstPointInto() {
        let k = ["zone": SettingDef(key: "zone", type: "coPoints", scope: "machine")]
        let p = SlicerPresetValues(vendor: "", machine: "", process: "", filament: "", values: [:], source: [:],
                                   defaults: ["zone": .many([])])
        let cat = SettingsCatalog(schema: SlicerSchema(orcaTag: "t", keys: k, renameMap: [:]), preset: p)
        XCTAssertEqual(cat.availability(k["zone"]!), .editable)
        let draft = cat.startingDraft(k["zone"]!)
        XCTAssertEqual(draft.count, 1, "one empty point to type into")
        XCTAssertNotNil(SettingPoint(draft[0]), "and it must be a readable point, not an empty string")
        XCTAssertEqual(SettingPointList.separator(k["zone"]!, elements: []), "x", "a coPoints uses x, measured")
        XCTAssertEqual(SettingPointList.separator(SettingDef(key: "m", type: "coPoint"), elements: []), ",",
                       "a coPoint uses a comma, measured")
    }

    /// A setting with no value at all still gets a field of the right SHAPE for its type. 22 settings are in
    /// that position: changeable, with nothing to show, because no preset mentions them and Orca reports none.
    func testASettingWithNoValueGetsAStartingFieldOfTheRightShape() {
        let k = ["b": SettingDef(key: "b", type: "coBool", scope: "process"),
                 "c": SettingDef(key: "c", type: "coEnum", enumValues: ["a", "z"], scope: "process"),
                 "f": SettingDef(key: "f", type: "coFloat", scope: "process"),
                 "g": SettingDef(key: "g", type: "coPointsGroups", scope: "machine")]
        let p = SlicerPresetValues(vendor: "", machine: "", process: "", filament: "", values: [:], source: [:],
                                   defaults: [:])
        let cat = SettingsCatalog(schema: SlicerSchema(orcaTag: "t", keys: k, renameMap: [:]), preset: p)
        XCTAssertEqual(cat.startingDraft(k["b"]!), ["0"], "a switch starts off, not blank")
        XCTAssertEqual(cat.startingDraft(k["c"]!), ["a"], "a picker starts on a choice Orca offers")
        XCTAssertEqual(cat.startingDraft(k["f"]!), [""], "a number starts empty, never at a made-up default")
        XCTAssertEqual(cat.startingDraft(k["g"]!), [""], "point groups are text: no single point would fit")
        XCTAssertNil(cat.baseValue(k["b"]!), "and none of this is a value: nothing is sent until it is typed")
    }
}

private extension SettingDef {
    /// Test shorthand for a definition with units.
    init(key: String, type: String, label: String? = nil, tooltip: String? = nil, unitsForTest: String) {
        self.init(key: key, type: type, label: label, tooltip: tooltip, sidetext: unitsForTest)
    }
}
