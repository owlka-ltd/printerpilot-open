//! Ports of the phone's `BedMeshAnalysisTests` (same numbers, same sentences), plus the desktop-only parts (the compare list's
//! JSON reading, the compare load, the webview views). Each test says which mutant it catches.
use super::*;
use chrono::Utc;

/// A grid over a bed rectangle whose height is `f(x, y)` in bed millimetres.
fn grid(rows: usize, cols: usize, min: [f64; 2], max: [f64; 2], probed: Vec<Vec<f64>>, f: impl Fn(f64, f64) -> f64) -> BedMesh {
    let h = (0..rows)
        .map(|r| {
            (0..cols)
                .map(|c| f(min[0] + c as f64 / (cols - 1) as f64 * (max[0] - min[0]), min[1] + r as f64 / (rows - 1) as f64 * (max[1] - min[1])))
                .collect()
        })
        .collect();
    let mut m = BedMesh::new(h, min, max);
    m.profile = Some("t".to_string());
    m.probed = probed;
    m
}

fn near(a: f64, b: f64, eps: f64, what: &str) {
    assert!((a - b).abs() <= eps, "{what}: {a} vs {b}");
}

fn show(m: &BedMesh, source: Source, tilt: bool) -> BedMeshDisplay {
    BedMeshDisplay::make(m, source, tilt, None, None).expect("a display")
}

// ------------------------------------------------------------------------------------------------ stats

/// MUTANT: divide by n - 1 (sample deviation gives 0.1291), or drop a term from the mean.
#[test]
fn stats_are_lowest_highest_range_mean_and_population_deviation() {
    let s = BedMeshStats::of(&BedMesh::new(vec![vec![0.0, 0.1], vec![0.2, 0.3]], [0.0, 0.0], [10.0, 10.0])).unwrap();
    assert_eq!(s.lowest, 0.0);
    assert_eq!(s.highest, 0.3);
    near(s.range(), 0.3, 1e-12, "range");
    near(s.mean, 0.15, 1e-12, "mean");
    near(s.standard_deviation, 0.0125f64.sqrt(), 1e-12, "population deviation");
    assert_eq!(s.count, 4);
    assert!(BedMeshStats::of_values(&[]).is_none());
    assert_eq!(BedMeshStats::of_values(&[1.0, f64::NAN, 3.0]).unwrap().mean, 2.0, "a NaN is skipped, never spread into every number");
}

/// MUTANT: change a format to {:.2}, or drop the sign on Lowest/Highest.
#[test]
fn stat_rows_are_millimetres_to_three_decimals() {
    let m = BedMesh::new(vec![vec![-0.0671, 0.1], vec![0.2, 0.2202]], [0.0, 0.0], [10.0, 10.0]);
    let rows: std::collections::HashMap<String, String> = show(&m, Source::Smoothed, false).stat_rows().into_iter().collect();
    assert_eq!(rows["Lowest"], "-0.067 mm");
    assert_eq!(rows["Highest"], "+0.220 mm");
    assert_eq!(rows["Range"], "0.287 mm");
    assert!(rows.contains_key("Mean") && rows.contains_key("Standard deviation"));
}

/// MUTANT: drop the "rounded to the shown precision first" guard on the mean.
#[test]
fn a_mean_of_nothing_never_reads_minus_zero() {
    let m = grid(5, 5, [0.0, 0.0], [100.0, 100.0], vec![], |x, y| 0.001 * x + 0.002 * y);
    let d = show(&m, Source::Smoothed, true);
    let mean = d.stat_rows().into_iter().find(|(l, _)| l == "Mean").unwrap().1;
    assert_eq!(mean, "+0.000 mm");
}

// ------------------------------------------------------------------------------------------------ verdict bands

/// The bands are 0.05 / 0.10 / 0.20 / 0.40 mm. MUTANT: move any boundary, or swap two band sentences.
#[test]
fn flatness_bands() {
    assert_eq!(flatness(0.18, "Range"), "Range 0.180 mm: flat enough for most prints.");
    assert!(flatness(0.049, "Range").contains("very flat"));
    assert!(flatness(0.05, "Range").contains("flat, fine for any print"));
    assert!(flatness(0.099, "Range").contains("fine for any print"));
    assert!(flatness(0.10, "Range").contains("flat enough for most prints"));
    assert!(flatness(0.20, "Range").contains("uneven"));
    assert!(!flatness(0.20, "Range").contains("very uneven"));
    assert!(flatness(0.40, "Range").contains("very uneven"));
    assert!(flatness(0.12, "Range without tilt").starts_with("Range without tilt 0.120 mm:"));
}

/// MUTANT: move a change boundary (0.02 / 0.05 / 0.10).
#[test]
fn change_bands() {
    assert!(change(0.019).contains("hardly changed"));
    assert!(change(0.02).contains("small change"));
    assert!(change(0.05).contains("noticeable"));
    assert!(change(0.10).contains("large change"));
    assert!(change(0.031).starts_with("Largest change 0.031 mm:"));
}

// ------------------------------------------------------------------------------------------------ tilt

/// A pure tilt is recovered exactly, and taking it away leaves a flat bed.
/// MUTANT: swap the slope numerators in `BedPlane::fit`, or forget to re-add `mean`.
#[test]
fn a_plane_is_fitted_exactly_and_removing_it_leaves_nothing() {
    let m = grid(7, 9, [20.0, 30.0], [420.0, 380.0], vec![], |x, y| 0.05 + 0.0004 * x - 0.0002 * y);
    let p = BedPlane::fit(&m.points()).unwrap();
    near(p.slope_x, 0.0004, 1e-12, "slope x");
    near(p.slope_y, -0.0002, 1e-12, "slope y");
    near(p.z(100.0, 200.0), 0.05 + 0.04 - 0.04, 1e-12, "z");
    let d = show(&m, Source::Smoothed, true);
    assert!(d.stats.range() < 1e-9, "a bed that is only tilted is flat once the tilt is taken away");
    assert!(d.verdict.starts_with("Range without tilt"));
    assert!(
        d.notes.iter().any(|n| n.contains("0.160 mm from left to right") && n.contains("-0.070 mm from front to back")),
        "the lean is said in millimetres across the mesh: {:?}",
        d.notes
    );
}

/// A bowl on a tilt: the tilt goes, the bowl stays.
/// MUTANT: subtract the plane from the measured points but not the surface (or the reverse).
#[test]
fn removing_tilt_keeps_the_shape_and_moves_the_points_with_it() {
    let bowl = |x: f64, y: f64| {
        let (dx, dy) = ((x - 200.0) / 200.0, (y - 200.0) / 200.0);
        0.1 * (dx * dx + dy * dy)
    };
    let tilted = |x: f64, y: f64| bowl(x, y) + 0.001 * x;
    let probed: Vec<Vec<f64>> = (0..5).map(|r| (0..5).map(|c| tilted(c as f64 * 100.0, r as f64 * 100.0)).collect()).collect();
    let m = grid(9, 9, [0.0, 0.0], [400.0, 400.0], probed, tilted);
    let raw = show(&m, Source::Smoothed, false);
    let flat = show(&m, Source::Smoothed, true);
    assert!(raw.stats.range() > 0.4, "tilt of 0.4 mm plus the bowl");
    near(flat.stats.range(), 0.2, 0.03, "the bowl itself is about 0.2 mm corner to middle");
    assert_eq!(flat.points.len(), 25);
    // The front-left measured point sits on the surface's front-left point, before and after.
    near(flat.points[0].z, flat.mesh.heights[0][0], 1e-9, "flat first");
    near(raw.points[0].z, raw.mesh.heights[0][0], 1e-9, "raw first");
    near(flat.points[24].z, flat.mesh.heights[8][8], 1e-9, "flat last");
}

#[test]
fn a_plane_needs_three_points_not_on_a_line() {
    assert!(BedPlane::fit(&[BedPoint { x: 0.0, y: 0.0, z: 0.0 }, BedPoint { x: 1.0, y: 0.0, z: 1.0 }]).is_none());
    let line: Vec<BedPoint> = (0..5).map(|i| BedPoint { x: i as f64, y: i as f64, z: 0.0 }).collect();
    assert!(BedPlane::fit(&line).is_none(), "all on one line");
}

// ------------------------------------------------------------------------------------------------ resampling

/// Bilinear sampling reproduces any surface of the form a + bx + cy + dxy exactly, and never extrapolates.
/// MUTANT: swap tx/ty, or let `height_at` clamp instead of returning None outside.
#[test]
fn bilinear_sampling_is_exact_on_a_bilinear_surface_and_none_outside() {
    let f = |x: f64, y: f64| 0.01 + 0.0003 * x - 0.0007 * y + 0.000001 * x * y;
    let m = grid(5, 4, [10.0, 20.0], [310.0, 420.0], vec![], f);
    for (x, y) in [(10.0, 20.0), (310.0, 420.0), (123.4, 56.7), (250.0, 400.0), (11.0, 419.0)] {
        near(height_at(&m, x, y).unwrap(), f(x, y), 1e-12, &format!("at {x}, {y}"));
    }
    assert!(height_at(&m, 9.0, 100.0).is_none());
    assert!(height_at(&m, 100.0, 421.0).is_none());
    assert!(height_at(&m, 310.005, 100.0).is_some(), "float noise on the reported extent still counts as inside");
}

// ------------------------------------------------------------------------------------------------ difference

/// Same grid: plain subtraction, no resampling claimed. MUTANT: subtract the other way round.
#[test]
fn difference_on_the_same_grid_is_subtraction() {
    let now = BedMesh::new(vec![vec![0.1, 0.2], vec![0.3, 0.4]], [0.0, 0.0], [100.0, 100.0]);
    let then = BedMesh::new(vec![vec![0.0, 0.25], vec![0.3, 0.1]], [0.0, 0.0], [100.0, 100.0]);
    let d = BedMeshDifference::between(&now, &then).unwrap();
    assert!(!d.resampled && !d.cropped);
    near(d.mesh.heights[0][0], 0.1, 1e-12, "higher now: positive");
    near(d.mesh.heights[0][1], -0.05, 1e-12, "lower now: negative");
    near(d.mesh.heights[1][1], 0.3, 1e-12, "last");
}

/// Different grids over different rectangles (the real case: two adaptive meshes). The earlier mesh is sampled at TODAY's points
/// by bed position, and only the overlap is kept. MUTANT: subtract by index instead of resampling, or keep columns outside the
/// earlier extent.
#[test]
fn difference_across_grids_resamples_by_bed_position_and_crops_to_the_overlap() {
    let then = |x: f64, y: f64| 0.002 * x - 0.001 * y;
    let earlier = grid(6, 11, [0.0, 0.0], [300.0, 250.0], vec![], then);
    // Today: a finer grid over X 100-400, Y 50-300, 0.05 mm higher everywhere than it was.
    let current = grid(11, 13, [100.0, 50.0], [400.0, 300.0], vec![], |x, y| then(x, y) + 0.05);
    let d = BedMeshDifference::between(&current, &earlier).unwrap();
    assert!(d.resampled && d.cropped);
    near(d.mesh.min_x(), 100.0, 1e-9, "min x");
    near(d.mesh.max_x(), 300.0, 1e-9, "today's columns past X 300 have no earlier height");
    near(d.mesh.min_y(), 50.0, 1e-9, "min y");
    near(d.mesh.max_y(), 250.0, 1e-9, "max y");
    assert_eq!((d.mesh.cols(), d.mesh.rows()), (9, 9));
    for row in &d.mesh.heights {
        for v in row {
            near(*v, 0.05, 1e-9, "every point 0.05 higher");
        }
    }
    let shown = BedMeshDisplay::make(&current, Source::Smoothed, false, Some(&earlier), Some("then")).unwrap();
    assert!(shown.is_difference);
    assert!(shown.points.is_empty(), "no measured dots on a difference");
    assert!(shown.verdict.starts_with("Largest change 0.050 mm"));
    assert!(shown.notes.iter().any(|n| n.contains("bilinear")), "says it resampled");
    assert!(shown.notes.iter().any(|n| n.contains("X 100 to 300 mm")), "says which part is shown");
}

#[test]
fn meshes_that_do_not_overlap_have_no_difference() {
    let a = grid(3, 3, [0.0, 0.0], [100.0, 100.0], vec![], |_, _| 0.0);
    let b = grid(3, 3, [200.0, 200.0], [300.0, 300.0], vec![], |_, _| 0.0);
    assert!(BedMeshDifference::between(&a, &b).is_none());
    assert!(BedMeshDisplay::make(&a, Source::Smoothed, false, Some(&b), None).is_none());
}

// ------------------------------------------------------------------------------------------------ probed points

/// MUTANT: draw the probed matrix with the smoothed grid's spacing, or ignore `source`.
#[test]
fn probed_points_span_the_mesh_and_probed_only_draws_them() {
    let probed = vec![vec![0.0, 0.1, 0.2], vec![0.3, 0.4, 0.5]];
    let m = grid(5, 7, [100.0, 50.0], [400.0, 250.0], probed, |_, _| 0.25);
    let pts = m.probed_points();
    assert_eq!(pts.len(), 6);
    assert_eq!(pts[0], BedPoint { x: 100.0, y: 50.0, z: 0.0 });
    assert_eq!(pts[2], BedPoint { x: 400.0, y: 50.0, z: 0.2 });
    assert_eq!(pts[5], BedPoint { x: 400.0, y: 250.0, z: 0.5 });
    let smooth = show(&m, Source::Smoothed, false);
    assert_eq!(smooth.mesh.cols(), 7);
    assert_eq!(smooth.points.len(), 6);
    let only = show(&m, Source::Probed, false);
    assert_eq!((only.mesh.cols(), only.mesh.rows()), (3, 2));
    near(only.stats.range(), 0.5, 1e-12, "probed range");
    // No probed matrix: falls back to the smoothed surface, and says so.
    let none = show(&grid(3, 3, [0.0, 0.0], [1.0, 1.0], vec![], |x, _| x), Source::Probed, false);
    assert_eq!(none.mesh.cols(), 3);
    assert!(none.notes.iter().any(|n| n.contains("did not send its measured points")));
}

/// The hub's `probed` key reaches the model; an older reply without it still reads.
/// MUTANT: drop `probed` from `from_value`.
#[test]
fn the_probed_matrix_is_read() {
    let m = BedMesh::from_value(&json!({"profile":"adaptive","mesh":[[0,0.1],[0.2,0.3]],"probed":[[0,0.3],[0.1,0.2]],"min":[1,2],"max":[3,4]})).unwrap();
    assert_eq!(m.probed, vec![vec![0.0, 0.3], vec![0.1, 0.2]]);
    assert_eq!(m.min_xy, vec![1.0, 2.0]);
    let old = BedMesh::from_value(&json!({"mesh":[[0,1],[2,3]]})).unwrap();
    assert!(old.probed.is_empty());
    assert!(old.probed_mesh().is_none());
    assert!(BedMesh::from_value(&json!({"nothing": 1})).is_none());
    assert!(!BedMesh::from_value(&json!({"mesh":[[0,1],[2]]})).unwrap().is_usable(), "a short row is never drawn");
}

// ------------------------------------------------------------------------------------------------ the flat map

/// Back of the bed at the top: a click in the top-left corner is the BACK-left point.
/// MUTANT: drop the `rows - 1 -` flip in `pick`.
#[test]
fn the_map_puts_the_back_of_the_bed_at_the_top() {
    let m = BedMesh::new(vec![vec![1.0, 2.0, 3.0], vec![4.0, 5.0, 6.0]], [0.0, 0.0], [200.0, 100.0]);
    let tl = pick(&m, 0.01, 0.01).unwrap();
    assert_eq!(tl.point, BedPoint { x: 0.0, y: 100.0, z: 4.0 });
    let br = pick(&m, 0.99, 0.99).unwrap();
    assert_eq!(br.point, BedPoint { x: 200.0, y: 0.0, z: 3.0 });
    let mid = position(&m, 100.0, 100.0);
    near(mid.0, 0.5, 1e-12, "mid x");
    near(mid.1, 0.25, 1e-12, "mid y");
    // Round trip: a point's position picks that point.
    let back = pick(&m, mid.0, mid.1).unwrap();
    assert_eq!(back.point, BedPoint { x: 100.0, y: 100.0, z: 5.0 });
    assert_eq!(readout(&tl.point, true, false), "X 0.0 mm, Y 100.0 mm: +4.000 mm (measured)");
    assert_eq!(readout(&tl.point, false, false), "X 0.0 mm, Y 100.0 mm: +4.000 mm (smoothed)");
    assert!(readout(&tl.point, true, true).ends_with("(change)"));
    // A click past the edge lands on the edge cell, never off the grid.
    assert_eq!(pick(&m, 1.5, -0.2).unwrap().point.z, 6.0, "past the top-right is the back-right cell");
    assert!(pick(&m, f64::NAN, 0.5).is_none());
}

// ------------------------------------------------------------------------------------------------ compare list

fn attempt(id: &str, started: &str, status: Option<&str>, file: Option<&str>) -> Value {
    let mut a = json!({"attempt_id": id, "printer_id": "p", "started_at": started});
    if let Some(s) = status {
        a["bed_mesh_status"] = json!(s);
    }
    if let Some(f) = file {
        a["printer_file"] = json!(f);
    }
    a
}

/// Only prints with a captured mesh are offered, newest first, named by time and file.
/// MUTANT: drop the `captured` filter, or sort oldest first.
#[test]
fn earlier_meshes_are_captured_ones_newest_first() {
    let list = earlier_from(
        &[
            attempt("old", "2025-04-02T10:00:00Z", Some("captured"), Some("a.gcode")),
            attempt("none", "2025-04-03T10:00:00Z", Some("unsupported"), None),
            attempt("new", "2025-04-09T23:22:44Z", Some("captured"), Some("Saxons_Helmet_120pct_SV08Max_PLA_0.2_17h.gcode")),
        ],
        12,
    );
    assert_eq!(list.iter().map(|e| e.attempt_id.as_str()).collect::<Vec<_>>(), vec!["new", "old"]);
    let title = list[0].title_in(&Utc);
    assert_eq!(title, "9 Apr 23:22 · Saxons_Helmet_120pct_SV08Ma…");
    assert!(!title.contains(".gcode"));
    assert_eq!(list[1].title_in(&Utc), "2 Apr 10:00 · a");
    // No file: the date alone.
    let bare = earlier_from(&[attempt("b", "2025-04-09T23:22:44Z", Some("captured"), None)], 12);
    assert_eq!(bare[0].title_in(&Utc), "9 Apr 23:22");
}

/// The light read: a record whose OTHER fields are garbage still reads, and the list is capped at twelve.
/// MUTANT: decode the whole record, or drop the cap.
#[test]
fn the_compare_list_reads_four_keys_and_stops_at_twelve() {
    let heavy = json!({"attempt_id":"y","printer_id":"p","started_at":"2025-04-08T17:28:36Z","bed_mesh_status":"captured","printer_file":"g.gcode",
                       "eta_predictions":[{"at":"not a date"}],"interventions":"many"});
    assert_eq!(earlier_from(&[heavy], 12)[0].attempt_id, "y");
    let many: Vec<Value> = (0..20).map(|i| attempt(&format!("a{i}"), &format!("2025-10-{:02}T10:00:00Z", i + 1), Some("captured"), None)).collect();
    let l = earlier_from(&many, 12);
    assert_eq!(l.len(), 12);
    assert_eq!(l[0].attempt_id, "a19");
}

#[test]
fn the_compare_list_says_why_it_is_empty() {
    let l = earlier_list(Ok(vec![attempt("n", "2025-04-03T10:00:00Z", Some("failed"), None)]), &Utc);
    assert!(l.items.is_empty());
    assert_eq!(l.problem.as_deref(), Some(NO_EARLIER));
    let l = earlier_list(Err("boom".to_string()), &Utc);
    assert_eq!(l.problem.as_deref(), Some(LIST_FAILED));
    let l = earlier_list(Ok(vec![attempt("n", "2025-04-03T10:00:00Z", Some("captured"), None)]), &Utc);
    assert!(l.problem.is_none());
    assert_eq!(l.items[0].attempt_id, "n");
}

// ------------------------------------------------------------------------------------------------ choosing one to compare

fn record(mesh: &BedMesh) -> Value {
    json!({"attempt_id": "x", "status": "captured", "mesh": mesh.to_value()})
}

/// MUTANT: accept a record whose status is not captured, or skip the overlap check.
#[test]
fn choosing_an_earlier_print_hands_back_its_mesh_or_says_what_is_wrong() {
    let now = grid(4, 4, [0.0, 0.0], [100.0, 100.0], vec![], |x, _| 0.001 * x);
    let then = grid(4, 4, [0.0, 0.0], [100.0, 100.0], vec![], |x, _| 0.001 * x + 0.03);
    let ok = compare_load(&now, Source::Smoothed, false, Ok(record(&then)));
    assert!(ok.problem.is_none() && ok.note.is_none());
    let back = BedMesh::from_value(ok.earlier.as_ref().unwrap()).unwrap();
    assert_eq!(back.heights, then.heights);
    // Handed back to `display`, it makes the difference.
    let shown = BedMeshDisplay::make(&now, Source::Smoothed, false, Some(&back), None).unwrap();
    near(shown.stats.highest, -0.03, 1e-12, "now is 0.03 lower");

    // The same measurement the printer holds now.
    let same = compare_load(&now, Source::Smoothed, false, Ok(record(&now)));
    assert_eq!(same.note.as_deref(), Some(SAME_MESH));
    assert!(same.earlier.is_some());

    // Elsewhere on the bed.
    let far = grid(3, 3, [200.0, 200.0], [300.0, 300.0], vec![], |_, _| 0.0);
    let c = compare_load(&now, Source::Smoothed, false, Ok(record(&far)));
    assert_eq!(c.problem.as_deref(), Some(NO_OVERLAP));
    assert!(c.earlier.is_none());

    // Not captured, no mesh, or the hub could not be asked.
    let not = compare_load(&now, Source::Smoothed, false, Ok(json!({"status": "unsupported", "mesh": null})));
    assert_eq!(not.problem.as_deref(), Some(LOAD_FAILED));
    let bare = compare_load(&now, Source::Smoothed, false, Ok(json!({"status": "captured"})));
    assert_eq!(bare.problem.as_deref(), Some(LOAD_FAILED));
    let down = compare_load(&now, Source::Smoothed, false, Err("no".to_string()));
    assert_eq!(down.problem.as_deref(), Some(LOAD_FAILED));
}

// ------------------------------------------------------------------------------------------------ what the webview gets

#[test]
fn the_view_carries_every_word_the_screen_shows() {
    let probed = vec![vec![0.0, 0.1, 0.2], vec![0.3, 0.4, 0.5]];
    let m = grid(5, 7, [100.0, 50.0], [400.0, 250.0], probed, |_, _| 0.25);
    let v = display_view(&m, Source::Smoothed, false, None, None).unwrap();
    assert!(v.has_probed);
    assert_eq!(v.source_note.as_deref(), Some("Smoothed: the printer's surface between the 6 points it measured (7 × 5)."));
    assert_eq!(v.points_line, "Over 35 points (7 × 5).");
    assert_eq!(v.scale_labels.len(), 5);
    assert_eq!(v.scale_note, "Millimetres from flat. Blue is below flat, red is above, pale is flat.");
    assert!(!v.measured_surface);
    let p = display_view(&m, Source::Probed, false, None, None).unwrap();
    assert_eq!(p.source_note.as_deref(), Some("Probed only: just the 6 points the probe touched (3 × 2)."));
    assert!(p.measured_surface);
    assert_eq!(p.points.len(), 6);
    // A mesh with no measured points offers no surface choice.
    let plain = display_view(&grid(3, 3, [0.0, 0.0], [1.0, 1.0], vec![], |x, _| x), Source::Smoothed, false, None, None).unwrap();
    assert!(!plain.has_probed && plain.source_note.is_none());
    assert_eq!(plain.summary, "1.000 mm between the lowest and highest point, across 3 × 3 measurements.");
    // A difference says so in its scale words too.
    let d = display_view(&m, Source::Smoothed, false, Some(&m), Some("then")).unwrap();
    assert!(d.is_difference);
    assert!(d.scale_note.starts_with("Millimetres of change."));
    assert!(display_view(&BedMesh::new(vec![vec![1.0]], [0.0, 0.0], [1.0, 1.0]), Source::Smoothed, false, None, None).is_none());
}

#[test]
fn an_unknown_surface_is_refused_in_words() {
    assert_eq!(Source::parse("probed"), Ok(Source::Probed));
    assert_eq!(Source::parse("smoothed"), Ok(Source::Smoothed));
    assert!(Source::parse("both").unwrap_err().contains("both"));
}

#[test]
fn a_pick_names_the_cell_and_says_what_it_is() {
    let m = BedMesh::new(vec![vec![1.0, 2.0, 3.0], vec![4.0, 5.0, 6.0]], [0.0, 0.0], [200.0, 100.0]);
    let p = pick_view(&m, 0.01, 0.01, true, false).unwrap();
    assert_eq!((p.row, p.col, p.z), (1, 0, 4.0));
    assert_eq!(p.readout, "X 0.0 mm, Y 100.0 mm: +4.000 mm (measured)");
}

/// The ring and the dots sit where the cell is drawn: cell centres, back row on top. MUTANT: drop the +0.5 or the y flip in `position`.
#[test]
fn dots_and_the_picked_ring_carry_their_map_positions() {
    let m = BedMesh::new(vec![vec![1.0, 2.0, 3.0], vec![4.0, 5.0, 6.0]], [0.0, 0.0], [200.0, 100.0]);
    let p = pick_view(&m, 0.01, 0.01, true, false).unwrap();
    near(p.mx, 0.5 / 3.0, 1e-12, "left column centre");
    near(p.my, 0.25, 1e-12, "back row is the top row");
    let mut probed = grid(3, 3, [0.0, 0.0], [100.0, 100.0], vec![vec![0.0, 0.0], vec![0.0, 0.0]], |_, _| 0.0);
    probed.profile = None;
    let v = display_view(&probed, Source::Smoothed, false, None, None).unwrap();
    // Probed point (x 0, y 100) = back-left, on the 3 x 3 map: first column, top row.
    let back_left = v.points.iter().find(|q| q.x == 0.0 && q.y == 100.0).unwrap();
    near(back_left.mx, 0.5 / 3.0, 1e-12, "mx");
    near(back_left.my, 0.5 / 3.0, 1e-12, "my");
    assert_eq!((v.map_left.as_str(), v.map_right.as_str()), ("X 0 mm", "X 100 mm"));
}

/// MUTANT: change the sixth, or use the wrong width.
#[test]
fn the_height_exaggeration_is_a_sixth_of_the_bed_width_over_the_range() {
    let m = grid(3, 3, [0.0, 0.0], [300.0, 300.0], vec![], |x, _| x / 300.0 * 0.5);
    near(exaggeration(&m), 100.0, 1e-9, "300 / 6 / 0.5");
    assert_eq!(height_words(100.0, 1.0), "heights drawn 100× real");
    assert_eq!(height_words(100.0, 0.25), "heights drawn 25× real");
    assert_eq!(height_words(2.0, 1.0), "heights drawn 2.0× real");
    assert_eq!(exaggeration(&grid(3, 3, [0.0, 0.0], [300.0, 300.0], vec![], |_, _| 0.1)), 1.0, "a flat bed: no division by zero");
}
