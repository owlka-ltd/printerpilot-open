//! What the "Cut into or add onto" form sends and shows. The expected bodies are the iPhone's, copied from
//! `PrinterPilotTests/MeshCombineTests.swift`; the answer is that file's `resultJSON`.

use super::*;

const WIRE: &str = include_str!("../../tests/fixtures/mesh_wire.json");

fn wire() -> Value {
    serde_json::from_str(WIRE).unwrap()
}

fn cylinder_cut() -> MeshDraft {
    MeshDraft { diameter: "5".into(), through: true, ..Default::default() }
}

// ---------------------------------------------------------------- the request body is the hub's

#[test]
fn a_cut_with_a_cylinder_builds_exactly_the_body_the_hub_reads() {
    let d = MeshDraft { at_x: "3".into(), at_z: "-1.5".into(), ..cylinder_cut() };
    assert_eq!(
        request_body("m-cube", &d, "Cube with a hole").unwrap(),
        json!({
            "op": "cut", "base": {"model": "m-cube"}, "name": "Cube with a hole",
            "tool": {"shape": "cylinder", "diameter_mm": 5.0, "through": true, "axis": "z"},
            "at": {"x": 3.0, "z": -1.5},
        })
    );
}

#[test]
fn an_add_of_another_model_builds_exactly_the_body_the_hub_reads() {
    let d = MeshDraft {
        op: "add".into(),
        tool_kind: "model".into(),
        tool_model_id: "m-ring".into(),
        at_z: "2".into(),
        rest_on_top: true,
        base_scale: "1.5".into(),
        tool_scale: "0.5".into(),
        ..Default::default()
    };
    assert_eq!(
        request_body("m-cube", &d, "  ").unwrap(),
        json!({
            "op": "add", "base": {"model": "m-cube"}, "tool": {"model": "m-ring"}, "at": {"z": 2.0}, "rest_on": "top",
            "base_scale": 1.5, "tool_scale": 0.5,
        })
    );
}

#[test]
fn a_box_a_ball_and_an_open_ended_cylinder_send_only_the_sizes_their_shape_uses() {
    let b = MeshDraft { shape: "box".into(), width: "4".into(), depth: "6".into(), height: "9".into(), axis: "x".into(), ..Default::default() };
    assert_eq!(
        request_body("b", &b, "").unwrap(),
        json!({"op": "cut", "base": {"model": "b"}, "tool": {"shape": "box", "width_mm": 4.0, "depth_mm": 6.0, "height_mm": 9.0, "axis": "x"}})
    );
    // A ball has no direction and no "through"; a stale axis/through from a cylinder must not leak into it.
    let ball = MeshDraft { op: "add".into(), shape: "sphere".into(), diameter: "8".into(), through: true, axis: "y".into(), ..Default::default() };
    assert_eq!(
        request_body("b", &ball, "").unwrap(),
        json!({"op": "add", "base": {"model": "b"}, "tool": {"shape": "sphere", "diameter_mm": 8.0}})
    );
    // Not through: the length is sent and "through" is left out (the hub's default).
    let blind = MeshDraft { diameter: "3".into(), height: "7".into(), ..Default::default() };
    let t = &request_body("b", &blind, "").unwrap()["tool"];
    assert_eq!(t["height_mm"], json!(7.0));
    assert!(t.get("through").is_none());
}

#[test]
fn stand_on_top_is_dropped_for_a_cut_right_through_and_kept_otherwise() {
    let through = MeshDraft { rest_on_top: true, ..cylinder_cut() };
    assert!(request_body("b", &through, "").unwrap().get("rest_on").is_none(), "a through cut is centred for you");
    let blind = MeshDraft { rest_on_top: true, through: false, height: "4".into(), ..cylinder_cut() };
    assert_eq!(request_body("b", &blind, "").unwrap()["rest_on"], json!("top"));
    let model = MeshDraft { tool_kind: "model".into(), tool_model_id: "t".into(), rest_on_top: true, through: true, ..Default::default() };
    assert_eq!(request_body("b", &model, "").unwrap()["rest_on"], json!("top"), "a stale through must not drop it for a model");
    // tool_scale is only for a model; a stale one typed for a shape is not sent
    let shape = MeshDraft { tool_scale: "9".into(), ..cylinder_cut() };
    assert!(request_body("b", &shape, "").unwrap().get("tool_scale").is_none());
}

// ---------------------------------------------------------------- bad numbers are refused in a sentence

#[test]
fn a_bad_number_is_refused_in_a_sentence_and_no_request_exists() {
    let mut d = MeshDraft { diameter: "five".into(), ..cylinder_cut() };
    assert_eq!(request_body("m", &d, "").unwrap_err(), "“five” is not a number. Say how wide the cylinder is, in millimetres.");
    d.diameter = "5".into();
    d.at_y = "1,5".into();
    assert_eq!(request_body("m", &d, "").unwrap_err(), "“1,5” is not a number. Say how far to move it along y, in millimetres, or leave it empty.");
    d.at_y.clear();
    d.through = false;
    assert_eq!(request_body("m", &d, "").unwrap_err(), "Say how long the cylinder is, in millimetres, or choose right through.");
    let m = MeshDraft { tool_kind: "model".into(), ..Default::default() };
    assert_eq!(request_body("m", &m, "").unwrap_err(), "Choose the model to cut with.");
    let m = MeshDraft { op: "add".into(), ..m };
    assert_eq!(request_body("m", &m, "").unwrap_err(), "Choose the model to add.");
    for nonsense in ["inf", "NaN", "infinity", "1e999"] {
        let d = MeshDraft { diameter: nonsense.into(), ..cylinder_cut() };
        assert!(request_body("m", &d, "").unwrap_err().contains("is not a number"), "{nonsense}");
    }
    let d = MeshDraft { base_scale: "x2".into(), ..cylinder_cut() };
    assert_eq!(request_body("m", &d, "").unwrap_err(), "“x2” is not a number. Say what to multiply the model's size by, or leave it empty.");
    let d = MeshDraft { axis: "w".into(), ..cylinder_cut() };
    assert_eq!(request_body("m", &d, "").unwrap_err(), "Choose the way the shape points, x, y or z.");
    let d = MeshDraft { shape: "cone".into(), ..cylinder_cut() };
    assert!(request_body("m", &d, "").unwrap_err().starts_with("“cone” is not a shape."));
    let d = MeshDraft { diameter: "".into(), ..cylinder_cut() };
    assert_eq!(request_body("m", &d, "").unwrap_err(), "Say how wide the cylinder is, in millimetres.");
}

#[test]
fn ranges_are_not_judged_here() {
    // A hole bigger than any model, and a size over 1,000 mm: the hub judges these, in its words.
    let d = MeshDraft { diameter: "5000".into(), at_x: "-99999".into(), ..cylinder_cut() };
    assert_eq!(request_body("m", &d, "").unwrap()["tool"]["diameter_mm"], json!(5000.0));
}

// ---------------------------------------------------------------- the answer

#[test]
fn the_real_response_decodes_and_only_the_numbers_the_hub_gave_are_drawn() {
    let w = wire();
    let r = &w["response"];
    let d = done(r, "Cube").unwrap();
    assert_eq!(d.saved.name, "Cube (cut)");
    assert_eq!(d.saved.id, "m-5e1f");
    assert_eq!(d.saved.format, "STL");
    assert_eq!(d.saved.path, "/x/PrinterPilot/Cube (cut).stl", "the new model carries its path, so it has a picture");
    assert_eq!(d.text, "Saved as “Cube (cut)” in your Library. Your original, “Cube”, is untouched.");
    assert_eq!(d.hub_summary.as_deref(), r["summary"].as_str(), "the hub's sentence, verbatim");
    assert_eq!(d.notes, vec!["Cutting split the model into 2 separate pieces.".to_string()]);
    assert_eq!(d.mesh_note.as_deref(), Some(HUB_MESH_WORDS));
    assert_eq!(d.measured, ["Size: 20.0 × 20.0 × 20.0 mm", "Volume: 7.6 cm³", "Volume changed by -0.4 cm³", "2 separate pieces", "412 faces"]);
    // The hub sends only the keys it has: nothing is made up for the rest.
    let partial = json!({"model": {"id": "m-1", "name": "A"}, "measured": {"volume_change_mm3": -10.0}});
    assert_eq!(done(&partial, "B").unwrap().measured, ["Volume changed by -0.0 cm³"]);
    assert_eq!(measured_lines(None), Vec::<String>::new());
    assert_eq!(measured_lines(Some(&json!({"pieces": 1}))), ["1 piece"]);
    let bare = done(&partial, "B").unwrap();
    assert!(bare.hub_summary.is_none() && bare.mesh_note.is_none() && bare.notes.is_empty());
    assert_eq!(bare.saved.format, "STL", "combine always writes an STL");
}

#[test]
fn an_answer_that_names_no_new_model_says_it_may_still_have_saved() {
    for (raw, why) in [
        (json!({"summary": "x"}), "it did not name the new model"),
        (json!({"model": null}), "it did not name the new model"),
        (json!({"model": {"id": "", "name": "A"}}), "the new model has no id"),
        (json!({"model": {"id": "m"}}), "the new model has no name"),
        (json!([1]), "it was not an object"),
    ] {
        assert_eq!(
            done(&raw, "B").unwrap_err(),
            format!("The hub's answer could not be read ({why}). If it finished, the new model is in your Library.")
        );
    }
}

#[test]
fn a_stopped_wait_and_an_old_hub_are_said_in_words_and_a_refusal_is_not_touched() {
    assert_eq!(failed(crate::hub::NO_ANSWER_IN_TIME.to_string()), NO_ANSWER);
    assert!(NO_ANSWER.contains("Look in your Library before trying again"));
    assert_eq!(failed(crate::hub::HUB_ROUTE_MISSING.to_string()), TOO_OLD);
    let w = wire();
    let b = &w["refused"]["nothing_changed"]["body"];
    let said = format!("{} {}", b["reason"].as_str().unwrap(), b["fix"].as_str().unwrap());
    assert_eq!(failed(said.clone()), said);
    // a 404 that carries the hub's own sentence is that sentence, not "too old"
    assert_eq!(failed("No such model.".into()), "No such model.");
}

// ---------------------------------------------------------------- words that must not drift

#[test]
fn the_hub_words_shown_before_the_click_are_the_hubs_own() {
    // MUTATION: change one word of HUB_MESH_WORDS, or of MESH_WORDS in the hub.
    let src = std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/../../hub/printerpilot_hub/cad/meshwork.py"))
        .expect("the hub's meshwork.py");
    let start = src.find("MESH_WORDS = (").expect("MESH_WORDS in the hub") + "MESH_WORDS = (".len();
    let rest = &src[start..];
    let end = rest.find(")\n").unwrap();
    // The Python is two adjacent string literals; join them the way Python does.
    let literal: String = rest[..end]
        .lines()
        .filter_map(|l| {
            let (a, b) = (l.find('"')?, l.rfind('"')?);
            (a < b).then(|| l[a + 1..b].to_string())
        })
        .collect();
    assert_eq!(HUB_MESH_WORDS, literal);
    assert_eq!(wire()["response"]["mesh_note"].as_str(), Some(literal.as_str()));
}

#[test]
fn the_words_are_the_iphones_word_for_word() {
    let swift = std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/../../PrinterPilot/Features/Make/MeshCombine.swift"))
        .expect("the iPhone's mesh words");
    for w in [HUB_MESH_WORDS, FLATTEN_WARNING, POSITION_HELP, SLOW_NOTE, TOO_OLD, NO_ANSWER] {
        assert!(swift.contains(&format!("\"{w}\"")), "the iPhone does not say {w:?}");
    }
    for l in ["Cylinder", "Box", "Ball"] {
        assert!(swift.contains(&format!("label: \"{l}\"")), "{l}");
    }
}

#[test]
fn the_flattening_is_said_before_the_button_that_commits() {
    assert!(FLATTEN_WARNING.contains("single mesh") && FLATTEN_WARNING.contains("colours") && FLATTEN_WARNING.contains("original stays exactly as it is"));
    let w = words();
    assert_eq!(w.flatten_warning, FLATTEN_WARNING);
    assert_eq!(w.hub_mesh_words, HUB_MESH_WORDS);
    // The form draws both from `words` and the button is not enabled until they have arrived; both come before it in the file.
    let tsx = include_str!("../../../src/MeshCombine.tsx");
    let warn = tsx.find("words.flattenWarning").expect("the form draws the flatten warning");
    let hub = tsx.find("words.hubMeshWords").expect("the form draws the hub's mesh words");
    let make = tsx.find("data-testid=\"mesh-make\"").expect("the Make it button");
    assert!(warn < make && hub < make, "the warning must come before the button that commits");
    assert!(tsx.contains("disabled={!words"), "Make it is disabled until the words have arrived");
}

// ---------------------------------------------------------------- one call site, no timers

#[test]
fn the_hub_is_called_only_from_the_make_click() {
    let models = include_str!("../../../src/Models.tsx");
    let form = include_str!("../../../src/MeshCombine.tsx");
    assert_eq!(models.matches(".meshcombineMake(").count(), 1, "one call site");
    assert_eq!(form.matches(".meshcombineMake(").count(), 0, "the form only draws");
    for src in [models, form] {
        assert!(!src.contains("setInterval") && !src.contains("setTimeout"));
        for chunk in src.split("useEffect(").skip(1) {
            let end = chunk.find("}, [").or_else(|| chunk.find("[loadLibrary]")).expect("an effect ends with its dependency list");
            assert!(!chunk[..end].contains("meshcombineMake") && !chunk[..end].contains("makeMesh"), "an effect reaches the mesh call");
        }
    }
    let rs = include_str!("../meshcombine.rs");
    assert_eq!(include_str!("../hub.rs").matches("\"/v1/cad/mesh\"").count(), 1);
    assert!(!rs.contains("\"/v1/"), "this module names no route in code; hub.rs owns the one");
}
