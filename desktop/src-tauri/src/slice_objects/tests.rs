use super::*;

const WIRE: &str = include_str!("../../tests/fixtures/slice_objects_wire.json");

fn wire() -> Value {
    serde_json::from_str(WIRE).unwrap()
}

fn titles(k: &str) -> String {
    k.to_string()
}

/// A Held that has read the hub's own answer for the two-object project (ids 2 and 4; object 4 carries `wall_loops` 3 and a
/// 5 to 9 mm range).
fn held() -> Held {
    let mut h = Held::default();
    h.sync("/Desktop/Two parts.3mf", 0);
    h.listing = Some(parse_listing(&wire()["list"]).unwrap());
    h
}

fn v(s: &str) -> ObjVal {
    ObjVal::one(s)
}

#[test]
fn the_hubs_own_object_list_is_read_with_its_files_settings_ranges_and_key_lists() {
    let l = parse_listing(&wire()["list"]).unwrap();
    assert!(l.project);
    assert_eq!(l.objects.iter().map(|o| (o.id, o.name.as_str())).collect::<Vec<_>>(), vec![(2, "a.stl"), (4, "b.stl")]);
    let b = &l.objects[1];
    assert_eq!(b.overrides.get("wall_loops"), Some(&v("3")));
    assert_eq!(b.parts, 1);
    assert_eq!(b.ranges.len(), 1);
    assert_eq!((b.ranges[0].from_mm, b.ranges[0].to_mm), (5.0, 9.0));
    assert_eq!(b.ranges[0].overrides.get("sparse_infill_density"), Some(&v("40%")));
    // The hub's lists are what is believed: a height range may carry fewer settings than a whole object.
    let (obj, range) = (l.object_keys.unwrap(), l.range_keys.unwrap());
    assert!(obj.contains("brim_width") && !range.contains("brim_width"));
    assert!(range.contains("layer_height") && range.contains("sparse_infill_density"));
    assert!(!obj.contains("skirt_loops") && !range.contains("skirt_loops"));
    // An STL is one object with a size, so a range can be checked against its height.
    let stl = parse_listing(&wire()["list_stl"]).unwrap();
    assert!(!stl.project);
    assert_eq!(stl.objects[0].size_mm, Some(vec![10.0, 20.0, 30.0]));
}

#[test]
fn an_object_with_no_numeric_id_is_skipped_and_a_hub_that_sends_no_key_lists_offers_none() {
    let l = parse_listing(&json!({"project": true, "objects": [{"id": "x", "name": "n"}, {"id": "7", "name": "seven"}]})).unwrap();
    assert_eq!(l.objects.len(), 1);
    assert_eq!(l.objects[0].id, 7);
    assert!(l.object_keys.is_none() && l.range_keys.is_none());
    let mut h = Held::default();
    h.sync("/m.3mf", 0);
    h.listing = Some(l);
    assert_eq!(allowed_for(&h, false), Err(NO_LISTS.to_string()));
    assert_eq!(allowed_for(&h, true), Err(NO_LISTS.to_string()));
}

/// MUTANT: send an empty `objects` array (or a key) when nothing was changed.
#[test]
fn nothing_changed_sends_nothing_and_attaches_no_key() {
    let h = held();
    assert_eq!(h.request(&titles).unwrap(), None);
    let body = json!({"model_path": "/m"});
    assert_eq!(attach(body.clone(), None), body);
}

/// THE BODY, key for key, as the hub's `check_request` reads it: `{id, overrides: {key: value | null}, ranges: [{from_mm,
/// to_mm, overrides}]}`. MUTANT: send the value as a number, drop `ranges`, or name an object he did not change.
#[test]
fn an_edit_is_sent_as_the_hub_reads_it_and_only_for_the_objects_he_changed() {
    let mut h = held();
    h.set_object_setting(4, "wall_loops", v("5"));
    h.set_object_setting(4, "sparse_infill_density", v("100%"));
    h.clear_object_setting(4, "extruder"); // the file carries it: removing it is `null`
    assert_eq!(h.add_range(4, 12.0, 20.0), None);
    h.set_range_setting(4, 1, "layer_height", Some(v("0.12")));
    h.set_range_setting(4, 1, "wall_loops", Some(ObjVal { items: vec!["4".into()], list: false }));
    let got = h.request(&titles).unwrap().unwrap();
    assert_eq!(
        got.clone(),
        vec![json!({
            "id": 4,
            "overrides": {"wall_loops": "5", "sparse_infill_density": "100%", "extruder": null},
            "ranges": [
                {"from_mm": 5.0, "to_mm": 9.0, "overrides": {"layer_height": "0.12", "sparse_infill_density": "40%"}},
                {"from_mm": 12.0, "to_mm": 20.0, "overrides": {"layer_height": "0.12", "wall_loops": "4"}}
            ]
        })]
    );
    // And it is the very array the hub's own `check_request` took and wrote into a copy (the fixture's `accepted`).
    assert_eq!(Value::Array(got), wire()["accepted"], "the hub took this shape");
    // Object 2 was not touched, so it is not named. And an edit that only changes settings leaves the ranges alone.
    let mut h = held();
    h.set_object_setting(2, "wall_loops", v("6"));
    assert_eq!(h.request(&titles).unwrap().unwrap(), vec![json!({"id": 2, "overrides": {"wall_loops": "6"}})]);
}

/// A setting for one value per extruder goes as a list, a plain one as a string.
#[test]
fn a_per_extruder_value_is_sent_as_a_list() {
    let mut h = held();
    h.set_object_setting(2, "wall_loops", ObjVal { items: vec!["2".into(), "3".into()], list: true });
    assert_eq!(h.request(&titles).unwrap().unwrap()[0]["overrides"]["wall_loops"], json!(["2", "3"]));
}

/// THE ALLOWED KEYS. A key outside the hub's list is never sent: the click is refused in words, naming the object and the
/// setting, with nothing in the body. MUTANT: skip the list check in `request`, or check against the wrong list.
#[test]
fn a_setting_outside_the_hubs_list_is_never_sent() {
    // Skirt is a whole-plate setting: on neither list.
    let mut h = held();
    h.set_object_setting(4, "skirt_loops", v("3"));
    let e = h.request(&|k: &str| if k == "skirt_loops" { "Skirt loops".to_string() } else { k.to_string() }).unwrap_err();
    assert!(e.contains("b.stl: Skirt loops is not a setting one object can have of its own."), "{e}");
    assert!(e.starts_with("Some per-object settings cannot be sent. Nothing was sliced."), "{e}");
    // Brim width is an object setting but a height range cannot carry it: the RANGE list is the one that applies there.
    let mut h = held();
    h.set_object_setting(4, "brim_width", v("3"));
    assert!(h.request(&titles).is_ok(), "a whole object may have a brim");
    h.set_range_setting(4, 0, "brim_width", Some(v("3")));
    let e = h.request(&titles).unwrap_err();
    assert!(e.contains("b.stl, 5 to 9 mm: brim_width cannot change part-way up an object."), "{e}");
}

/// A hub that sent no lists offers nothing and sends no setting; removing a setting the file carries needs no list.
#[test]
fn without_the_hubs_lists_no_setting_is_sent_but_a_removal_still_goes() {
    let mut h = held();
    h.listing.as_mut().unwrap().object_keys = None;
    h.listing.as_mut().unwrap().range_keys = None;
    h.set_object_setting(4, "wall_loops", v("5"));
    assert!(h.request(&titles).is_err());
    let mut h = held();
    h.listing.as_mut().unwrap().object_keys = None;
    h.clear_object_setting(4, "wall_loops");
    assert_eq!(h.request(&titles).unwrap().unwrap(), vec![json!({"id": 4, "overrides": {"wall_loops": null}})]);
}

/// MUTANT: leave the edits in `sync` when the plate or the file differs.
#[test]
fn a_change_of_plate_or_file_clears_the_edits_and_the_list_and_the_same_one_keeps_them() {
    let mut h = held();
    h.set_object_setting(4, "wall_loops", v("5"));
    assert!(!h.sync("/Desktop/Two parts.3mf", 0), "same file, same plate: nothing dropped");
    assert_eq!(h.changed_count(), 1);
    assert!(h.sync("/Desktop/Two parts.3mf", 2), "another plate");
    assert_eq!(h.changed_count(), 0);
    assert!(h.listing().is_none(), "the list was for the old plate");
    assert_eq!(h.request(&titles).unwrap(), None);
    let mut h = held();
    h.set_object_setting(4, "wall_loops", v("5"));
    assert!(h.sync("/Desktop/Other.3mf", 0), "another file");
    assert_eq!(h.changed_count(), 0);
    // A first look is not a change.
    let mut fresh = Held::default();
    assert!(!fresh.sync("/m.3mf", 0));
}

#[test]
fn setting_what_the_file_has_is_no_change_and_clearing_goes_back_to_the_print() {
    let mut h = held();
    h.set_object_setting(4, "wall_loops", v("5"));
    assert_eq!(h.changed_count(), 1);
    h.set_object_setting(4, "wall_loops", v("3")); // the file's own value
    assert_eq!(h.changed_count(), 0);
    // A setting the file does not carry: clearing drops his change; there is nothing to remove from the file.
    h.set_object_setting(4, "infill_direction", v("45"));
    h.clear_object_setting(4, "infill_direction");
    assert_eq!(h.changed_count(), 0);
    // One the file carries: clearing REMOVES it (null), and putting it back is no change again.
    h.clear_object_setting(4, "wall_loops");
    assert!(!h.overrides(4).contains_key("wall_loops"));
    assert_eq!(h.changed_count(), 1);
    h.set_object_setting(4, "wall_loops", v("3"));
    assert_eq!(h.changed_count(), 0);
    h.set_object_setting(4, "wall_loops", v("9"));
    h.reset_object(4);
    assert_eq!(h.changed_count(), 0);
    assert_eq!(h.overrides(4).get("wall_loops"), Some(&v("3")));
}

#[test]
fn ranges_edited_back_to_the_files_are_no_change_and_removing_one_sends_the_rest() {
    let mut h = held();
    assert_eq!(h.add_range(4, 12.0, 20.0), None);
    assert_eq!(h.changed_count(), 1);
    h.remove_range(4, 1);
    assert_eq!(h.changed_count(), 0, "back to what the file had");
    h.remove_range(4, 0);
    assert_eq!(h.request(&titles).unwrap().unwrap(), vec![json!({"id": 4, "ranges": []})], "`[]` removes them all");
}

#[test]
fn a_height_range_is_checked_before_it_is_added() {
    let r = |a: f64, b: f64| Range { from_mm: a, to_mm: b, overrides: BTreeMap::new() };
    let one = [r(5.0, 9.0)];
    assert_eq!(range_problem(f64::NAN, 3.0, &[], None).unwrap(), "Give the range a start and an end in millimetres, from 0 up.");
    assert!(range_problem(-1.0, 3.0, &[], None).unwrap().starts_with("Give the range"));
    assert_eq!(range_problem(5.0, 5.0, &[], None).unwrap(), "The end of the range has to be above its start.");
    assert_eq!(range_problem(31.0, 40.0, &[], Some(30.0)).unwrap(), "The range starts above the top of the object (30 mm).");
    assert_eq!(range_problem(8.0, 12.0, &one, None).unwrap(), "It overlaps another range on this object. Ranges cannot overlap.");
    assert_eq!(range_problem(9.0, 12.0, &one, None), None, "ranges that only touch are separate");
    assert_eq!(range_problem(0.0, 5.0, &one, None), None);
    // Through the held state, with the STL's height known.
    let mut h = Held::default();
    h.sync("/Desktop/Box.stl", 0);
    h.listing = Some(parse_listing(&wire()["list_stl"]).unwrap());
    assert_eq!(h.add_range(1, 35.0, 40.0).unwrap(), "The range starts above the top of the object (30 mm).");
    assert_eq!(h.add_range(1, 10.0, 20.0), None);
    assert_eq!(h.add_range(1, 15.0, 25.0).unwrap(), "It overlaps another range on this object. Ranges cannot overlap.");
    assert_eq!(h.ranges(1).len(), 1);
}

#[test]
fn ranges_are_kept_in_order_of_height() {
    let mut h = held();
    h.add_range(4, 0.0, 2.0);
    let t: Vec<String> = h.ranges(4).iter().map(Range::title).collect();
    assert_eq!(t, vec!["0 to 2 mm", "5 to 9 mm"]);
}

#[test]
fn millimetres_and_the_row_words_read_like_the_phone() {
    assert_eq!(mm(20.0), "20");
    assert_eq!(mm(20.5), "20.5");
    assert_eq!(mm(0.25), "0.25");
    assert_eq!(summary(0, 0), "Uses the print's settings");
    assert_eq!(summary(1, 0), "1 own setting");
    assert_eq!(summary(2, 1), "2 own settings \u{00B7} 1 height range");
    assert_eq!(summary(0, 3), "3 height ranges");
}

#[test]
fn the_views_say_what_the_phone_says() {
    let h = held();
    let v = objects_view(&h);
    assert_eq!(v.row.subtitle, "2 objects. Give one its own settings, or settings for a range of heights.");
    assert_eq!(v.row.pill, None);
    assert_eq!(v.objects[0].summary, "1 own setting"); // the file's `extruder`
    assert_eq!(v.objects[1].summary, "2 own settings \u{00B7} 1 height range");
    assert!(!v.objects[1].changed);
    assert_eq!(v.objects[0].parts.as_deref(), None, "one part is not worth saying");
    let mut h = held();
    h.set_object_setting(4, "wall_loops", ObjVal::one("5"));
    let v = objects_view(&h);
    assert!(v.objects[1].changed);
    assert_eq!(v.row.pill.as_deref(), Some("1 changed"));
    assert_eq!(objects_view(&Held::default()).row.subtitle, SUBTITLE_UNREAD);
    assert_eq!(setting_count(0), "No settings yet");
    assert_eq!(setting_count(2), "2 settings");
}

#[test]
fn the_words_never_call_this_computer_this_mac() {
    for s in [HUB_TOO_OLD, FOOTNOTE, NO_LISTS, SUBTITLE_UNREAD, OWN_FOOTER, RANGES_FOOTER, NO_OBJECTS] {
        assert!(!s.contains("this Mac"), "{s}");
    }
}
