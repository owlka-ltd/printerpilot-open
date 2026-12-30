//! The hub's fast model reader. `printerpilot-mesh serve` answers one JSON line per request on its standard input with one JSON
//! line, followed by `payload` raw bytes when it says so. It holds the file it last read, opens it for reading only, writes
//! nothing, and ends when its input does. Whatever it cannot do it says (`why`), and the hub does that file in Python.
//!
//! THREAT MODEL: ordinary files and ordinary mistakes, as in preview3mf.py. It is a separate program so that running out of
//! memory or crashing on a file costs one preview its speed and nothing else.
mod collapse;
mod preview;
mod read;

use preview::{Affine, Visit, Want};
use read::{unusual, Entry, Found, Res, Stop};
use serde_json::{json, Value};
use std::io::{BufRead, Write};

/// What the hub asks and how (PROTOCOL in fast_mesh.py). Said first, so that a program and a hub of different ages do not talk.
const PROTOCOL: u32 = 1;

fn num(v: &Value, k: &str) -> Res<u64> {
    v[k].as_u64().map_or_else(|| unusual(format!("the request has no {k}")), Ok)
}

fn list<'a>(v: &'a Value, k: &str) -> Res<&'a Vec<Value>> {
    v[k].as_array().map_or_else(|| unusual(format!("the request has no {k}")), Ok)
}

fn index(v: &Value) -> Res<usize> {
    v.as_u64().map_or_else(|| unusual("the request has something other than a number"), |n| Ok(n as usize))
}

fn affine(v: &Value) -> Res<Affine> {
    let n: Vec<f64> = v.as_array().into_iter().flatten().filter_map(Value::as_f64).collect();
    n.try_into().or_else(|_| unusual("a placement that is not 12 numbers"))
}

fn answer(found: &mut Found, q: &Value) -> Res<(Value, Vec<u8>)> {
    match q["op"].as_str().unwrap_or("") {
        "read" => {
            *found = Found::default(); // before the next file is held, not after
            let mut entries = Vec::new();
            for e in list(q, "entries")? {
                entries.push(Entry {
                    start: num(e, "start")?,
                    packed: num(e, "packed")?,
                    size: num(e, "size")?,
                    crc: num(e, "crc")? as u32,
                    deflated: e["deflated"] == true,
                });
            }
            *found = read::read(q["path"].as_str().unwrap_or(""), &entries, num(q, "limit")? as usize)?;
            let blocks: Vec<Value> = found
                .blocks
                .iter()
                .map(|b| match b {
                    read::Block::Vertices(v) => json!({"kind": "vertices", "count": v.len()}),
                    read::Block::Triangles(t, a) => {
                        let mut used = vec![false; found.attrs.len()];
                        match a {
                            Some(a) => a.iter().for_each(|&k| used[k as usize] = true),
                            None => used[0] = t.len() > 0,
                        }
                        let used: Vec<usize> = (0..used.len()).filter(|&k| used[k]).collect();
                        json!({"kind": "triangles", "count": t.len(), "used": used})
                    }
                })
                .collect();
            let rest = std::mem::take(&mut found.rest);
            let sizes: Vec<usize> = rest.iter().map(Vec::len).collect();
            let attrs: Vec<Value> = found.attrs.iter().map(|a| json!(a.each_ref().map(|s| s.as_deref()))).collect();
            Ok((json!({"blocks": blocks, "attrs": attrs, "rest": sizes}), rest.concat()))
        }
        "count" => {
            let mut counts = Vec::new();
            for m in list(q, "meshes")? {
                let (v, (t, _)) = preview::mesh_of(found, index(&m[0])?, index(&m[1])?)?;
                counts.push(preview::count(v, t));
            }
            Ok((json!({"counts": counts}), Vec::new()))
        }
        "bounds" => Ok((json!({"bounds": bounds(found, q)?}), Vec::new())),
        "draw" => {
            let mut wants = Vec::new();
            for w in list(q, "meshes")? {
                let pairs = list(w, "lut")?;
                let mut lut = Vec::new();
                for p in pairs {
                    let (selector, colour) = (index(&p[0])?, index(&p[1])?);
                    if selector >= found.attrs.len() {
                        return unusual("a selector nobody uses");
                    }
                    if lut.len() <= selector {
                        lut.resize(selector + 1, 0);
                    }
                    lut[selector] = colour as u32;
                }
                wants.push(Want {
                    vertices: num(w, "vertices")? as usize,
                    triangles: num(w, "triangles")? as usize,
                    lut,
                    count: num(w, "want")? as usize,
                });
            }
            let mut visits = Vec::new();
            for v in list(q, "visits")? {
                visits.push(Visit { mesh: index(&v[0])?, to: affine(&v[1])? });
            }
            let plain: Vec<bool> = list(q, "plain")?.iter().map(|b| b == true).collect();
            if visits.iter().any(|v| v.mesh >= wants.len()) || wants.iter().any(|w| w.lut.iter().any(|&c| c as usize >= plain.len())) {
                return unusual("the request names something it does not have");
            }
            let slab = q["slab"].as_u64().map_or(collapse::SLAB, |n| n.max(1) as usize);
            let d = preview::draw(found, &wants, &visits, &plain, q["coloured_file"] == true, slab)?;
            let parts: Vec<Value> = d
                .parts
                .iter()
                .map(|p| {
                    let (lo, hi) = p.span();
                    json!({"colour": p.colour, "vertex_count": p.v.len(), "triangle_count": p.t.len(),
                           "box_min": lo.map(f64::from), "box_max": hi.map(f64::from)})
                })
                .collect();
            let payload = if q["packed"] == true {
                preview::packed(&d.parts)
            } else {
                let mut out = Vec::new();
                d.parts.iter().for_each(|p| p.raw(&mut out));
                out
            };
            Ok((json!({"coloured": d.coloured, "triangles": d.triangles, "parts": parts}), payload))
        }
        other => unusual(format!("it does not know how to {other:?}")),
    }
}

fn bounds(found: &Found, q: &Value) -> Res<Value> {
    let mut visits = Vec::new();
    for v in list(q, "visits")? {
        visits.push((index(&v[0])?, index(&v[1])?, affine(&v[2])?));
    }
    Ok(preview::bounds(found, &visits)?.map_or(Value::Null, |(lo, hi)| json!([lo, hi])))
}

fn serve() -> std::io::Result<()> {
    let mut found = Found::default();
    let mut out = std::io::stdout().lock();
    writeln!(out, "{}", json!({"protocol": PROTOCOL}))?;
    out.flush()?;
    for line in std::io::stdin().lock().lines() {
        let said = serde_json::from_str::<Value>(&line?)
            .map_err(|e| Stop::Unusual(format!("the request is not JSON: {e}")))
            .and_then(|q| answer(&mut found, &q));
        let (mut head, payload) = match said {
            Ok((head, payload)) => (head, payload),
            Err(Stop::TooMany) => (json!({"too_many": true}), Vec::new()),
            Err(Stop::Unusual(why)) => (json!({"why": why}), Vec::new()),
        };
        head["payload"] = json!(payload.len());
        writeln!(out, "{head}")?;
        out.write_all(&payload)?;
        out.flush()?;
    }
    Ok(())
}

fn main() {
    match std::env::args().nth(1).as_deref() {
        Some("serve") => {
            if let Err(e) = serve() {
                eprintln!("{e}");
                std::process::exit(1);
            }
        }
        _ => {
            eprintln!("usage: printerpilot-mesh serve");
            std::process::exit(2);
        }
    }
}
