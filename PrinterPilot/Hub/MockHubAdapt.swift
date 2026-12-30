import Foundation

/// Fixtures for the adapt flow, written as the JSON the REAL engine returns (`hub/printerpilot_hub/adapt/engine.py`:
/// `inspect`, `AdaptResult.to_dict`, `Job.to_dict`) and decoded through the same `HubCoding` as a real hub, so the
/// demo exercises the real wire shapes and not a Swift shortcut.
///
/// What the mock models, by the model's file name:
/// * `.stl`           no origin; every printer can take it.
/// * name has `tall`  the U1 cannot (the engine's own height sentence, no option); the SV08 Max can.
/// * anything else    a 4-colour Bambu A1 project: the U1 can; the SV08 Max (one extruder) refuses and offers
///                    `one_colour`, the one option the real API takes.
enum MockAdapt {
    /// How the mock behaves when `apply` is called.
    enum Mode: Equatable {
        case normal
        /// The job reaches the slice step and stays there, for screenshots and tests of the progress state.
        case hold
        /// Inspect says the Max is fine, then apply refuses it (a printer's state changed in between): the only
        /// way a refusal reaches the customer AFTER the click.
        case refuseAfterClick
        /// The U1 cannot say what is loaded (untagged spools), so the inspect answer carries the colour question with the
        /// file's order as the suggestion. The real hub's shape (`AdaptEngine._colour_mapping`).
        case colours
    }

    /// 4 colours onto 4 tools, none of which the printer can describe: the suggestion is the file's order and says so.
    static let colourMappingJSON = #"""
    {"sources":[{"slot":1,"colour":"#AE96D4","type":"PLA"},{"slot":2,"colour":"#E8AFCF","type":"PLA"},
                {"slot":3,"colour":"#000000","type":"PLA"},{"slot":4,"colour":"#FFFFFF","type":"PLA"}],
     "targets":[{"slot":0,"name":"PLA","colour":null,"type":"PLA","source":"unknown"},
                {"slot":1,"name":"PLA","colour":null,"type":"PLA","source":"unknown"},
                {"slot":2,"name":"PLA","colour":null,"type":"PLA","source":"unknown"},
                {"slot":3,"name":"PLA","colour":null,"type":"PLA","source":"unknown"}],
     "suggested":{"1":0,"2":1,"3":2,"4":3},
     "reasons":{"1":"Kept the file's order, so Tool 1. I don't know what is in it.","2":"Kept the file's order, so Tool 2. I don't know what is in it.",
                "3":"Kept the file's order, so Tool 3. I don't know what is in it.","4":"Kept the file's order, so Tool 4. I don't know what is in it."},
     "basis":"file_order",
     "basis_sentence":"I can't tell what is loaded in Tool 1, Tool 2, Tool 3, Tool 4: the printer doesn't report it. So I kept the order the designer used. Check each one, or tell me.",
     "warnings":[]}
    """#

    static let stepNames: [(String, String)] = [
        ("start", "Owl nightlight L35.3mf"),
        ("read_origin", "This was prepared for a Bambu Lab A1."),
        ("fit", "fits"),
        ("materials", "4 colour(s) mapped"),
        ("intent", "3 setting(s) carried (the author's own departures)"),
        ("memory", "no earlier print of this model on this printer has a usable count recorded"),
        ("ai", "not used"),
        ("project", "Owl nightlight L35.3mf-adapted.3mf"),
        ("slice", "running"),
    ]

    // MARK: inspect

    static func inspection(forPath path: String, mode: Mode) -> AdaptInspection {
        let lower = path.lowercased()
        let isStl = lower.hasSuffix(".stl")
        let tall = lower.contains("tall")
        let sentence: String
        let origin: String
        if isStl {
            sentence = "STL files are just a shape and carry no printer settings, so I cannot tell what this was prepared for. You have a Snapmaker U1 and an SV08 Max."
            origin = "null"
        } else {
            sentence = "This was prepared for a Bambu Lab A1. You have a Snapmaker U1 and an SV08 Max."
            origin = #"{"kind":"3mf","printer_model":"Bambu Lab A1","quality_id":"0.20mm Standard @BBL A1","nozzle_mm":0.4,"filament_count":4}"#
        }
        let u1: String
        let max: String
        if tall {
            u1 = refusal(id: "u1", name: "Snapmaker U1", reason: "This is 340 mm tall and your Snapmaker U1 tops out at 335 mm.", options: [])
            max = ready(id: "sv08-max", name: "SV08 Max", from: "Bambu Lab A1")
        } else if isStl {
            u1 = ready(id: "u1", name: "Snapmaker U1", from: nil)
            max = ready(id: "sv08-max", name: "SV08 Max", from: nil)
        } else {
            u1 = ready(id: "u1", name: "Snapmaker U1", from: "Bambu Lab A1", colourMapping: mode == .colours ? colourMappingJSON : nil)
            max = mode == .refuseAfterClick
                ? ready(id: "sv08-max", name: "SV08 Max", from: "Bambu Lab A1")
                : refusal(id: "sv08-max", name: "SV08 Max",
                          reason: "This uses 4 colours and your printer has one. I can print it in one colour instead.",
                          options: ["one_colour"],
                          measurement: #"{"colours_needed":4,"colours_available":1,"printer_holds":"single"}"#)
        }
        let json = """
        {"path":"\(path)","name":"\((path as NSString).lastPathComponent)","kind":"\((path as NSString).pathExtension.lowercased())",
         "origin":\(origin),"origin_known":\(isStl ? "false" : "true"),
         "why_no_origin":\(isStl ? "\"STL files are just a shape and carry no printer settings, so I cannot tell what this was prepared for.\"" : "null"),
         "model":{"objects":1,"tallest_mm":62.4,"widest_mm":96.0},
         "sentence":"\(sentence)","printers":[\(u1),\(max)]}
        """
        return decode(AdaptInspection.self, json)
    }

    // GAP: no mock printer has two or more loaded colours, so the merge and sort-by-hand screens cannot be driven from a
    // UI test. Only AdaptFlowTests.OpenInMakeColourTests covers them.
    private static func ready(id: String, name: String, from source: String?, colourMapping: String? = nil) -> String {
        let offer = source.map { "Adapt it for your \(name): made for \(article($0)) \($0), so I swap in your \(name)'s own settings." }
            ?? "Adapt it for your \(name): made for another printer, so I swap in your \(name)'s own settings."
        let cm = colourMapping.map { #","colour_mapping":\#($0)"# } ?? ""
        return #"{"id":"\#(id)","name":"\#(name)","status":"ready_to_adapt","reason":null,"measurement":{},"options":[],"already_native":false,"offer":"\#(offer)"\#(cm)}"#
    }

    private static func refusal(id: String, name: String, reason: String, options: [String], measurement: String = "{}") -> String {
        let opts = options.map { "\"\($0)\"" }.joined(separator: ",")
        return #"{"id":"\#(id)","name":"\#(name)","status":"cannot","reason":"\#(reason)","measurement":\#(measurement),"options":[\#(opts)],"already_native":false}"#
    }

    private static func article(_ s: String) -> String { "aeiou".contains(s.prefix(1).lowercased()) ? "an" : "a" }

    // MARK: apply and job

    /// The engine's refusal for this request, if it would give one: the height sentence for a tall model on the
    /// U1, and the colour sentence (with its one option) for a 4-colour model on the one-extruder Max.
    private static func refusal(for request: AdaptApplyRequest) -> (printer: String, reason: String, options: [String])? {
        let lower = request.path.lowercased()
        if lower.contains("tall"), request.printer == "u1" {
            return ("Snapmaker U1", "This is 340 mm tall and your Snapmaker U1 tops out at 335 mm.", [])
        }
        if !lower.hasSuffix(".stl"), !lower.contains("tall"), request.printer == "sv08-max", request.option != "one_colour" {
            return ("SV08 Max", "This uses 4 colours and your printer has one. I can print it in one colour instead.", ["one_colour"])
        }
        return nil
    }

    /// `poll` is how many times the job has been fetched (0 = the 202 from apply).
    static func job(id: String, request: AdaptApplyRequest, poll: Int, mode: Mode) -> AdaptJob {
        let refused = refusal(for: request)
        let finishAt = 3
        let held = mode == .hold
        let done = !held && poll >= finishAt
        let visible = min(stepNames.count, 3 + poll * 2)
        let steps = stepNames.prefix(done || held ? stepNames.count : visible).map {
            #"{"step":"\#($0.0)","detail":"\#($0.1)"}"#
        }.joined(separator: ",")
        let state = done ? (refused != nil ? "failed" : "done") : "running"
        let stage = done ? state : (held ? "slice" : stepNames[visible - 1].0)
        var json = """
        {"job_id":"\(id)","state":"\(state)","printer":"\(request.printer)",
         "progress":{"stage":"\(stage)","message":"\(stage)","elapsed_s":\(Double(poll) * 4.5)},"steps":[\(steps)]
        """
        if done { json += #","result":\#(result(for: request, refusal: refused))"# }
        json += "}"
        var job = decode(AdaptJob.self, json)
        // An ask or a replay: apply it to the finished slice the way the real engine would (MockHubAsk.swift).
        if done, refused == nil, (request.request != nil || request.asked != nil), var r = job.result {
            MockAsk.apply(request, to: &r)
            job.result = r
        }
        // slice: false is a PREPARED file, as the real engine returns it: no numbers, no G-code, no slice job, and the setup the
        // settings open with.
        if done, refused == nil, request.slice == false, var r = job.result {
            r.status = "prepared"
            r.numbers = nil
            r.gcodePath = nil
            r.sliceJobId = nil
            r.headline = "Prepared for your \(r.printerName ?? "printer"). Not sliced yet."
            r.sliceSetup = AdaptSliceSetup(vendor: "Snapmaker", machine: "Snapmaker U1 (0.4 nozzle)", process: "0.20 Standard @Snapmaker U1 (0.4 nozzle)",
                                           filament: ["Generic PLA", "Generic PLA", "Generic PLA", "Generic PLA"],
                                           overrides: [.init(key: "wall_loops", value: .string("4"))], arrange: false)
            job.result = r
        }
        return job
    }

    private static func result(for request: AdaptApplyRequest, refusal: (printer: String, reason: String, options: [String])?) -> String {
        if let r = refusal {
            let opts = r.options.map { "\"\($0)\"" }.joined(separator: ",")
            return #"""
            {"ok":false,"status":"cannot","printer_id":"\#(request.printer)","printer_name":"\#(r.printer)","source_name":"Owl nightlight L35.3mf",
             "headline":"\#(r.reason)","reason":"\#(r.reason)","options":[\#(opts)],"changes":[],"warnings":[],"steps":[]}
            """#
        }
        return request.printer == "sv08-max" ? maxResult : u1Result
    }

    private static let u1Result = #"""
    {"ok":true,"status":"ready","printer_id":"u1","printer_name":"Snapmaker U1","source_name":"Owl nightlight L35.3mf",
     "headline":"Ready for your Snapmaker U1: 9 h 45 min, 24 on the plate, 198 g. I changed 6 things. The big ones: your Snapmaker U1's start and end G-code instead of the Bambu Lab A1's; 4 colours mapped to your loaded spools; 2 value(s) pulled inside what your printer allows.",
     "reason":null,"options":[],
     "origin":{"kind":"3mf","printer_model":"Bambu Lab A1","quality_id":"0.20mm Standard @BBL A1","filament_count":4},
     "numbers":{"time_s":35100,"time_text":"9 h 45 min","filament_g":198.0,"layers":312,"height_mm":62.4,"objects_on_plate":24,"plates":1},
     "changes":[
      {"kind":"gcode","weight":100,"text":"your Snapmaker U1's start and end G-code instead of the Bambu Lab A1's"},
      {"kind":"colours","weight":90,"text":"4 colours mapped to your loaded spools"},
      {"kind":"clamped","weight":55,"text":"2 value(s) pulled inside what your printer allows"},
      {"kind":"machine","weight":50,"text":"212 speed, motion and temperature settings replaced with your Snapmaker U1's own"},
      {"kind":"intent","weight":60,"text":"kept the designer's wall loops, sparse infill density"},
      {"kind":"quality","weight":40,"text":"Your printer's own 0.20 Standard profile."}],
     "diff":{
      "identity_swaps":[{"key":"printer_model","from_value":"Bambu Lab A1","to_value":"Snapmaker U1"},
                        {"key":"print_settings_id","from_value":"0.20mm Standard @BBL A1","to_value":"0.20 Standard @Snapmaker U1 (0.4 nozzle)"}],
      "gcode_swaps":[{"key":"machine_start_gcode","from_bytes":1840,"to_bytes":2210},{"key":"machine_end_gcode","from_bytes":620,"to_bytes":540}],
      "keys_dropped":[{"key":"bbl_use_printhost","reason":"not in your printer's profile"},
                      {"key":"timelapse_type","reason":"your printer's profile has no such setting"}],
      "values_clamped":[{"key":"outer_wall_speed","from_value":"300","to_value":200,"ceiling":200},
                        {"key":"default_acceleration","from_value":"10000","to_value":5000,"ceiling":5000}],
      "rules_matched":[{"rule_name":"quality_tier","priority":0},{"rule_name":"author_departures","priority":5}],
      "machine_values_replaced":[{"key":"machine_max_acceleration_x","group":"motion","from_value":"20000","to_value":"10000"},
                                 {"key":"nozzle_temperature_range_high","group":"temperature","from_value":"290","to_value":"300"}],
      "unknown_preserved":["bbl_calib_mark_logo","filament_notes","support_chamber_temp_control"],
      "slot_remaps":[{"source_slot":1,"source_colour":"#FFFFFF","target_colour":"#F5F5F5","target_name":"Generic PLA","match":"exact","note":""},
                     {"source_slot":2,"source_colour":"#1A1A1F","target_colour":"#222222","target_name":"Generic PLA","match":"close","note":""},
                     {"source_slot":3,"source_colour":"#E04848","target_colour":"#D83A3A","target_name":"Generic PLA","match":"close","note":""},
                     {"source_slot":4,"source_colour":"#F2C433","target_colour":"#E8B820","target_name":"Generic PLA","match":"poor","note":"the nearest loaded spool is not very close"}]},
     "warnings":["Nothing loaded is close to colour 4 (yellow); I used the nearest loaded spool (orange)."],
     "materials":{"warning_colours":[{"text":"Nothing loaded is close to colour 4 (yellow); I used the nearest loaded spool (orange).","colours":["#F2C433","#E8B820"]}]},
     "steps":[],"adapted_path":"adapt/mockjob/Owl nightlight L35-snapmakeru1.3mf","gcode_path":"adapt/mockjob/plate_1.gcode"}
    """#

    private static let maxResult = #"""
        {"ok":true,"status":"ready","printer_id":"sv08-max","printer_name":"SV08 Max","source_name":"Owl nightlight L35.3mf",
         "headline":"Ready for your SV08 Max: 11 h 20 min, 24 on the plate, 176 g.",
         "reason":null,"options":[],
         "numbers":{"time_s":40800,"time_text":"11 h 20 min","filament_g":176.0,"layers":312,"height_mm":62.4,"objects_on_plate":24,"plates":1},
         "changes":[
          {"kind":"gcode","weight":100,"text":"your SV08 Max's start and end G-code instead of the Bambu Lab A1's"},
          {"kind":"machine","weight":50,"text":"198 speed, motion and temperature settings replaced with your SV08 Max's own"},
          {"kind":"quality","weight":40,"text":"Your printer's own 0.20 Standard profile."}],
         "diff":{"identity_swaps":[{"key":"printer_model","from_value":"Bambu Lab A1","to_value":"Sovol SV08 MAX"}],
                 "gcode_swaps":[{"key":"machine_start_gcode","from_bytes":1840,"to_bytes":1760}],
                 "keys_dropped":[],"values_clamped":[],"machine_values_replaced":[],"unknown_preserved":["filament_notes"],
                 "slot_remaps":[{"source_slot":1,"source_colour":"#FFFFFF","target_colour":"#1A1A1F","target_name":"Generic PLA","match":"poor","note":""},
                                {"source_slot":2,"source_colour":"#1A1A1F","target_colour":"#1A1A1F","target_name":"Generic PLA","match":"one_colour","note":"printed in the chosen single colour"},
                                {"source_slot":3,"source_colour":"#E04848","target_colour":"#1A1A1F","target_name":"Generic PLA","match":"one_colour","note":"printed in the chosen single colour"},
                                {"source_slot":4,"source_colour":"#F2C433","target_colour":"#1A1A1F","target_name":"Generic PLA","match":"one_colour","note":"printed in the chosen single colour"}]},
         "warnings":["Printing all 4 colours in one: Generic PLA."],
         "steps":[],"adapted_path":"adapt/mockjob2/Owl nightlight L35-sv08max.3mf","gcode_path":"adapt/mockjob2/plate_1.gcode"}
    """#

    private static func decode<T: Decodable>(_ type: T.Type, _ json: String) -> T {
        do { return try HubCoding.decode(type, from: Data(json.utf8)) }
        catch { preconditionFailure("MockAdapt fixture does not decode as \(T.self): \(error)") }
    }
}
