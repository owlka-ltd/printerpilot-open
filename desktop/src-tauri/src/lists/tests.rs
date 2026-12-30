//! What a person sees on the Lists screen, asserted on the hub's list wire (`queue_named_wire.json`, key `lists`, written
//! by hand from the contract's "Lists" section; regenerate from the hub once `feat/queues-lists-hub` merges).

use super::*;
use serde_json::json;

const NAMED: &str = include_str!("../../tests/fixtures/queue_named_wire.json");

fn doc() -> Value {
    serde_json::from_str::<Value>(NAMED).unwrap()["lists"].clone()
}

// MUTATION: count_text(0) returns "0 items"; shape drops the default flag -> fails.
#[test]
fn every_list_is_named_counted_and_the_default_is_marked() {
    let v = shape(&doc()).unwrap();
    let got: Vec<(&str, bool, &str)> = v.lists.iter().map(|l| (l.name.as_str(), l.is_default, l.count_text.as_str())).collect();
    assert_eq!(got, vec![("To print", true, "2 items"), ("Christmas", false, "1 item"), ("Gifts", false, "Nothing on it yet")]);
}

// MUTATION: build the address from `picture_url` on the wire again (or from the wrong id) -> the foreign-address and
// no-picture-url assertions fail; drop the picture_ok filter -> the odd-id assertion fails.
#[test]
fn an_item_picture_is_built_from_its_two_ids_and_is_only_ever_the_hubs_own_list_route() {
    let v = shape(&doc()).unwrap();
    assert_eq!(v.lists[0].items[0].picture_address.as_deref(), Some("/v1/lists/l-default/items/i1/picture"));
    assert_eq!(v.lists[1].items[0].picture_address.as_deref(), Some("/v1/lists/l-xmas/items/i3/picture"), "the list's OWN id, not the first list's");
    // Nothing on the wire can point the tile at another route.
    let mut d = doc();
    d["lists"][0]["items"][0]["picture_url"] = json!("https://evil.example/x.png");
    assert_eq!(shape(&d).unwrap().lists[0].items[0].picture_address.as_deref(), Some("/v1/lists/l-default/items/i1/picture"));
    // An older hub that sends no picture_url at all still gets its pictures.
    d["lists"][0]["items"][0].as_object_mut().unwrap().remove("picture_url");
    assert_eq!(shape(&d).unwrap().lists[0].items[0].picture_address.as_deref(), Some("/v1/lists/l-default/items/i1/picture"));
    // An id with a character that does not belong in a route draws no picture, never a different one.
    assert_eq!(picture_address("l-1", "../commands"), None);
    assert_eq!(picture_address("a/b", "i1"), None);
    assert_eq!(picture_address("", "i1"), None);
}

// MUTATION: set can_queue to true always -> fails.
#[test]
fn a_model_gone_from_the_library_stays_on_the_list_says_why_and_cannot_be_queued() {
    let v = shape(&doc()).unwrap();
    let gone = &v.lists[1].items[0];
    assert!(gone.missing && !gone.can_queue);
    assert!(gone.detail.starts_with("This model was removed from your Library."), "the hub's words, as sent");
    assert!(v.lists[0].items[0].can_queue);
    let err = queue_source(&doc(), "l-xmas", "i3", None).unwrap_err();
    assert!(err.starts_with("This model was removed from your Library."), "{err}");
}

// MUTATION: send library_id for a link / drop the queue -> fails.
#[test]
fn queue_this_sends_a_models_library_id_or_a_links_url_and_title_to_the_chosen_queue() {
    let m = queue_source(&doc(), "l-default", "i1", Some("q-all")).unwrap();
    assert_eq!((m.library_id.as_deref(), m.url.as_deref(), m.queue.as_deref()), (Some("lib-vase"), None, Some("q-all")));
    let l = queue_source(&doc(), "l-default", "i2", Some("q-sv08")).unwrap();
    assert_eq!((l.library_id.as_deref(), l.url.as_deref(), l.title.as_deref()), (None, Some("https://makerworld.com/en/models/55"), Some("Cable Hook")));
    assert!(queue_source(&doc(), "l-default", "nope", None).is_err());
    assert!(queue_source(&doc(), "nope", "i1", None).is_err());
}

// MUTATION: invert the created==false test -> fails.
#[test]
fn adding_says_added_and_adding_again_says_already_on_it() {
    let mut d = doc();
    d["created"] = json!(true);
    assert_eq!(shape_after_add(&d, "l-xmas").unwrap().notice.as_deref(), Some("Added to Christmas."));
    d["created"] = json!(false);
    assert_eq!(shape_after_add(&d, "l-xmas").unwrap().notice.as_deref(), Some("Already on Christmas."));
}

#[test]
fn a_create_reports_the_new_lists_id_and_an_item_add_does_not_mistake_a_bool_for_one() {
    let mut d = doc();
    d["created"] = json!("l-new");
    assert_eq!(shape(&d).unwrap().created.as_deref(), Some("l-new"));
    d["created"] = json!(true);
    assert_eq!(shape(&d).unwrap().created, None);
}

#[test]
fn item_order_is_the_lists_own_ids_in_order() {
    assert_eq!(item_order(&doc(), "l-default"), ["i1", "i2"]);
    assert!(item_order(&doc(), "nope").is_empty());
}

#[test]
fn an_answer_that_is_not_lists_is_a_sentence_and_not_an_empty_set() {
    let e = shape(&json!({"lists": "oops"})).unwrap_err();
    assert!(e.starts_with("The hub's answer about your lists could not be read"), "{e}");
}
