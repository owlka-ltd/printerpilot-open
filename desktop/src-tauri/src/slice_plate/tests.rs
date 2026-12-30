//! The Plate section's rules, held to the phone's own (`SlicePlateTests.swift`) and to the hub's (`runner.plate_args`).

use super::*;

fn input(f: impl FnOnce(&mut PlateOptions)) -> PlateInput {
    let mut i = PlateInput::default();
    f(&mut i.options);
    i
}

fn wire_of(f: impl FnOnce(&mut PlateOptions)) -> Value {
    wire(&input(f).options).expect("a changed option sends a plate object")
}

/// AN UNTOUCHED SCREEN SENDS NO `plate` KEY.
/// MUTANT: return `{}` instead of None when nothing changed, or always send `arrange`.
#[test]
fn an_untouched_plate_sends_nothing_and_neither_does_one_changed_and_put_back() {
    assert!(PlateOptions::default().is_default());
    assert_eq!(wire(&PlateOptions::default()), None);
    let mut o = PlateOptions::default();
    o.rotate_z = 90;
    o.rotate_z = 0;
    o.arrange = false;
    o.arrange = true;
    assert_eq!(wire(&o), None);
    assert_eq!(for_request("/m/a.3mf", None), (None, 0));
    assert_eq!(for_request("/m/a.3mf", Some(&PlateInput::default())), (None, 0));
    let body = attach(json!({"model_path": "/m/a.3mf"}), None);
    assert!(body.get("plate").is_none(), "{body}");
}

/// Each control maps to the hub's own key, in the hub's units, and ONLY that key is sent.
/// MUTANT: send scale as a percentage (150 for 1.5), map rotate X to `rotate`, or send copies as a number.
#[test]
fn each_change_sends_only_its_own_key_in_the_hubs_units() {
    assert_eq!(wire_of(|o| o.plate = 2), json!({"plate": 2}));
    assert_eq!(wire_of(|o| o.arrange = false), json!({"arrange": false}));
    assert_eq!(wire_of(|o| o.orient = true), json!({"orient": true}));
    assert_eq!(wire_of(|o| o.rotate_z = 90), json!({"rotate": 90}));
    assert_eq!(wire_of(|o| {
        o.rotate_x = -45;
        o.rotate_y = 30;
    }), json!({"rotate_x": -45, "rotate_y": 30}));
    assert_eq!(wire_of(|o| o.scale_percent = 150), json!({"scale": 1.5}));
    assert_eq!(wire_of(|o| o.copies = 4), json!({"clone_objects": "4"}), "the hub's clone_objects takes a list as text");
    // Every key the desktop can send is one the hub accepts (`runner.plate_args` known): an unknown key fails the slice there.
    let all = wire_of(|o| {
        *o = PlateOptions { plate: 1, arrange: false, orient: true, rotate_z: 15, rotate_x: 15, rotate_y: 15, scale_percent: 50, copies: 2 };
    });
    let hub_known = ["plate", "arrange", "orient", "rotate", "rotate_x", "rotate_y", "scale", "repetitions", "clone_objects", "skip_objects", "ensure_on_bed"];
    for k in all.as_object().unwrap().keys() {
        assert!(hub_known.contains(&k.as_str()), "{k}");
    }
    assert_eq!(all.as_object().unwrap().len(), 8);
}

/// MUTANT: offer a picker for an STL, or keep offering one once a slice showed a single plate.
#[test]
fn the_plate_picker_is_for_a_project_that_may_have_more_than_one_plate() {
    assert_eq!(plate_choices(false, None), None, "an STL has one plate");
    assert_eq!(plate_choices(false, Some(4)), None);
    assert_eq!(plate_choices(true, Some(1)), None, "a project shown to have one plate: nothing to pick");
    assert_eq!(plate_choices(true, Some(3)), Some(vec![0, 1, 2, 3]));
    assert_eq!(plate_choices(true, None).unwrap().first(), Some(&0));
    assert_eq!(plate_choices(true, None).unwrap().last(), Some(&12), "not yet known: up to 12 are offered");
    assert_eq!(plate_label(0), "All plates");
    assert_eq!(plate_label(2), "Plate 2 only");
    assert!(is_project("/Users/alex/benchy.3MF") && is_project("/a/b.3mf") && !is_project("/a/b.stl") && !is_project("/a/3mf.stl"));
}

#[test]
fn the_summary_says_what_will_happen() {
    assert_eq!(summary(&PlateOptions::default(), true), "As in the file");
    let o = PlateOptions { rotate_z: 90, scale_percent: 150, copies: 3, ..Default::default() };
    assert_eq!(summary(&o, false), "Turned 90°, 150% size, 3 copies");
    assert_eq!(summary(&o, true), "Turned 90°, 150% size", "copies are not offered for a project");
    let o = PlateOptions { plate: 2, arrange: false, orient: true, rotate_x: 15, rotate_y: -30, ..Default::default() };
    assert_eq!(summary(&o, true), "Plate 2 only, auto-oriented, tipped 15° on X and -30° on Y", "tipped: no 'kept where the file puts it', the hub does not arrange");
    assert_eq!(summary(&o, false), "Auto-oriented, tipped 15° on X and -30° on Y", "an STL has no plate number");
    // MUTANT: drop the `turned` test in `summary`, so his remembered Arrange-off is announced while a turn overrides it.
    let straight = PlateOptions { plate: 2, arrange: false, orient: true, ..Default::default() };
    assert_eq!(summary(&straight, true), "Plate 2 only, kept where the file puts it, auto-oriented");
    let turned = PlateOptions { arrange: false, rotate_z: 90, ..Default::default() };
    assert_eq!(summary(&turned, false), "Turned 90°", "an off Arrange is not announced while turned");
}

/// The Slice button carries the plate; a project never sends copies, an STL never a plate number, and a plate past the
/// file's last is not sent.
/// MUTANT: let `sendable` pass copies through for a 3MF, or a plate number for an STL, or skip the known-count check.
#[test]
fn what_may_be_sent_depends_on_the_file() {
    let changed = PlateInput { options: PlateOptions { rotate_z: 90, copies: 5, plate: 2, ..Default::default() }, known_count: None };
    let project = sendable(&changed, true);
    assert_eq!((project.rotate_z, project.copies, project.plate), (90, 1, 2));
    let stl = sendable(&changed, false);
    assert_eq!((stl.rotate_z, stl.copies, stl.plate), (90, 5, 0));
    let one_plate = PlateInput { known_count: Some(1), ..changed.clone() };
    assert_eq!(sendable(&one_plate, true).plate, 0, "the file was shown to have ONE plate, so plate 2 is not sent");
    let three = PlateInput { known_count: Some(3), ..changed.clone() };
    assert_eq!(sendable(&three, true).plate, 2);
    // And the request body carries exactly that.
    let (p, asked) = for_request("/Desktop/benchy.3mf", Some(&changed));
    assert_eq!(p, Some(json!({"rotate": 90, "plate": 2})));
    assert_eq!(asked, 2);
    let (p, asked) = for_request("/Desktop/hook.stl", Some(&changed));
    assert_eq!(p, Some(json!({"rotate": 90, "clone_objects": "5"})));
    assert_eq!(asked, 0);
}

/// MUTANT: believe the count of a one-plate slice, or ignore an all-plates slice's.
#[test]
fn only_an_all_plates_slice_teaches_the_plate_count() {
    let none = PlateInput::default();
    assert_eq!(learn(&none, 0, Some(3)).known_count, Some(3));
    assert_eq!(learn(&none, 2, Some(3)).known_count, None, "a slice of plate 2 reports only plate 2's file");
    assert_eq!(learn(&none, 0, None).known_count, None);
    assert_eq!(learn(&none, 0, Some(0)).known_count, None);
    let known = PlateInput { known_count: Some(4), ..Default::default() };
    assert_eq!(learn(&known, 3, Some(1)).known_count, Some(4), "a later one-plate slice does not unlearn it");
    let v = view("/m/benchy.3mf", Some(&learn(&none, 0, Some(1))));
    assert!(v.picker.is_none(), "a one-plate project has nothing to choose");
}

#[test]
fn the_view_offers_what_the_phone_offers_and_a_project_gets_no_copies_stepper() {
    let v = view("/m/a.stl", None);
    assert_eq!(v.title, "Plate");
    assert_eq!(v.summary, "As in the file");
    assert!(v.picker.is_none() && v.reset.is_none());
    assert_eq!(v.hint_closed, "Click to arrange, orient, rotate or resize");
    assert_eq!(v.hint_open, "Arrange, orient, rotate, size and copies");
    let ids: Vec<&str> = v.steppers.iter().map(|s| s.id.as_str()).collect();
    assert_eq!(ids, ["rotateZ", "rotateX", "rotateY", "scalePercent", "copies"]);
    assert!(v.copies_note.is_none());
    assert_eq!(v.toggles.iter().map(|t| t.title.as_str()).collect::<Vec<_>>(), ["Arrange on the plate", "Auto-orient"]);
    assert_eq!(v.toggles[0].note, "Orca packs the objects onto the plate.");
    let size = v.steppers.iter().find(|s| s.id == "scalePercent").unwrap();
    assert_eq!((size.min, size.max, size.step, size.value, size.text.as_str()), (10, 1000, 5, 100, "100%"));
    let z = &v.steppers[0];
    assert_eq!((z.title.as_str(), z.min, z.max, z.step, z.text.as_str()), ("Turn on the plate", -180, 180, 15, "0°"));

    let p = view("/m/a.3mf", None);
    assert_eq!(p.hint_open, "Arrange, orient, rotate, size and which plate");
    assert!(p.steppers.iter().all(|s| s.id != "copies"));
    assert_eq!(p.copies_note.as_deref(), Some(PROJECT_COPIES_NOTE));
    let pick = p.picker.expect("a project whose plate count is not known yet offers a picker");
    assert_eq!(pick.title, "Which plate");
    assert_eq!(pick.note, UNKNOWN_COUNT_NOTE);
    assert_eq!(pick.options[0].label, "All plates");
    assert_eq!(pick.options[2].label, "Plate 2 only");
    let three = view("/m/a.3mf", Some(&PlateInput { known_count: Some(3), ..Default::default() }));
    assert_eq!(three.picker.unwrap().note, "This file has 3 plates. All plates sends the first to the queue.");
}

/// While a tip or a turn is set the hub slices unarranged, so Arrange is shown off and disabled with one line. His own choice
/// is held in the options, so it is back when the angle is 0. The wire is untouched by the display.
/// MUTANT: compute `turned` from rotate_z only, drop `disabled`, or make `on` ignore `turned` / write the shown value back.
#[test]
fn arrange_is_off_and_disabled_while_turned_and_his_choice_comes_back() {
    for (field, name) in [("rotateZ", "z"), ("rotateX", "x"), ("rotateY", "y")] {
        let v = set("/m/a.stl", None, field, 15);
        let a = &v.toggles[0];
        assert_eq!((a.id.as_str(), a.on, a.disabled, a.note.as_str()), ("arrange", false, true, ARRANGE_OFF_NOTE), "{name}");
        assert!(!v.toggles[1].disabled, "only Arrange is disabled");
        let back = set("/m/a.stl", Some(&v.input), field, 0);
        assert_eq!((back.toggles[0].on, back.toggles[0].disabled), (true, false), "{name}: back at 0 it is enabled and on again");
        assert_eq!(back.toggles[0].note, "Orca packs the objects onto the plate.");
    }
    // He had turned it OFF himself, then turns the model: shown off, disabled; the turn back restores OFF (not forced on).
    let off = set("/m/a.stl", None, "arrange", 0);
    let turned = set("/m/a.stl", Some(&off.input), "rotateZ", 90);
    assert!(turned.input.options.arrange == false && turned.toggles[0].disabled && !turned.toggles[0].on);
    let back = set("/m/a.stl", Some(&turned.input), "rotateZ", 0);
    assert_eq!((back.toggles[0].on, back.toggles[0].disabled), (false, false));
    // He cannot change it while it is disabled from the UI, but even so the wire is only what he chose.
    let on_turned = set("/m/a.stl", None, "rotateZ", 90);
    assert_eq!(wire(&on_turned.input.options), Some(json!({"rotate": 90})));
}

/// MUTANT: drop a clamp (rotation past 180, size under 10 %, copies under 1) or make a field name set the wrong option.
#[test]
fn setting_a_field_changes_only_that_field_and_stops_at_the_end_of_its_range() {
    let m = "/m/a.stl";
    let v = set(m, None, "rotateZ", 90);
    assert_eq!(v.input.options, PlateOptions { rotate_z: 90, ..Default::default() });
    assert_eq!(v.summary, "Turned 90°");
    assert!(v.reset.is_some());
    let v = set(m, Some(&v.input), "rotateZ", 999);
    assert_eq!(v.input.options.rotate_z, 180);
    assert_eq!(set(m, Some(&v.input), "rotateX", -999).input.options.rotate_x, -180);
    assert_eq!(set(m, None, "scalePercent", 3).input.options.scale_percent, 10);
    assert_eq!(set(m, None, "scalePercent", 5000).input.options.scale_percent, 1000);
    assert_eq!(set(m, None, "copies", 0).input.options.copies, 1);
    assert_eq!(set(m, None, "copies", 250).input.options.copies, 100);
    assert_eq!(set(m, None, "arrange", 0).input.options.arrange, false);
    assert_eq!(set(m, None, "orient", 1).input.options.orient, true);
    assert_eq!(set(m, None, "rotateY", 15).input.options.rotate_y, 15);
    // A plate cannot be chosen past the last one the file is known to have, or past the 12 offered while unknown.
    assert_eq!(set(m, None, "plate", 40).input.options.plate, 12);
    let three = PlateInput { known_count: Some(3), ..Default::default() };
    assert_eq!(set(m, Some(&three), "plate", 5).input.options.plate, 3);
    // A field it does not know changes nothing.
    assert_eq!(set(m, None, "brim", 1).input, PlateInput::default());
}

#[test]
fn putting_the_plate_back_keeps_what_is_known_about_the_file() {
    let i = PlateInput { options: PlateOptions { orient: true, plate: 2, ..Default::default() }, known_count: Some(3) };
    let v = reset("/m/a.3mf", Some(&i));
    assert!(v.input.options.is_default());
    assert_eq!(v.input.known_count, Some(3));
    assert!(v.reset.is_none(), "nothing to put back");
    assert_eq!(v.summary, "As in the file");
}

#[test]
fn no_brim_anywhere_in_the_plate_options() {
    // Brim is a setting, and the customer's. The plate object has no key that could carry one.
    let everything = wire_of(|o| *o = PlateOptions { plate: 1, arrange: false, orient: true, rotate_z: 1, rotate_x: 1, rotate_y: 1, scale_percent: 1, copies: 9 });
    assert!(everything.as_object().unwrap().keys().all(|k| !k.contains("brim")));
}
