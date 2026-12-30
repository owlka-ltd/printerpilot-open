//! From meshes and the places they go to what the phone is sent: each mesh simplified once, placed, its triangles grouped by
//! colour with every vertex once, and (for a big preview) quantised and deflated. The rules are the hub's `_Scene.preview_soup`,
//! `_indexed_parts` and `pack_reply`; the hub decides how many triangles each mesh may keep and writes the reply's header.
use crate::collapse::{cluster, enough, pick, simplify, Mesh, Shape};
use crate::read::{unusual, Block, Found, Long, Res};
use rayon::prelude::*;
use rustc_hash::FxHashMap;
use std::io::Write;

/// 12 numbers, 3MF order: a point is a row, times the first nine, plus the last three.
pub type Affine = [f64; 12];

pub struct Want {
    pub vertices: usize,
    pub triangles: usize,
    /// selector index -> palette index
    pub lut: Vec<u32>,
    pub count: usize,
}

pub struct Visit {
    pub mesh: usize,
    pub to: Affine,
}

pub struct Part {
    pub colour: Option<u32>,
    pub v: Vec<[f32; 3]>,
    pub t: Vec<[u32; 3]>,
}

type Bounds = ([f64; 3], [f64; 3]);

#[inline(always)]
fn place(p: &[f64; 3], m: &Affine) -> [f64; 3] {
    [0, 1, 2].map(|c| p[0] * m[c] + p[1] * m[3 + c] + p[2] * m[6 + c] + m[9 + c])
}

type Points = Long<[f64; 3]>;
type Corners = Long<[i32; 3]>;

pub fn mesh_of(found: &Found, vertices: usize, triangles: usize) -> Res<(&Points, (&Corners, Option<&Long<u32>>))> {
    match (found.blocks.get(vertices), found.blocks.get(triangles)) {
        (Some(Block::Vertices(v)), Some(Block::Triangles(t, a))) => Ok((v, (t, a.as_ref()))),
        _ => unusual("a mesh whose blocks are not vertices and triangles"),
    }
}

#[inline(always)]
fn real(t: &[i32; 3], n: usize) -> bool {
    t.iter().all(|&v| v >= 0 && (v as usize) < n)
}

/// How many of a mesh's triangles name real vertices.
pub fn count(v: &Points, t: &Corners) -> usize {
    t.chunks().par_iter().map(|c| c.iter().filter(|t| real(t, v.len())).count()).sum()
}

/// The exact extent of every placement, of the full meshes; None when they place nothing.
pub fn bounds(found: &Found, visits: &[(usize, usize, Affine)]) -> Res<Option<Bounds>> {
    let mut by_mesh: FxHashMap<(usize, usize), Vec<Affine>> = FxHashMap::default();
    for &(v, t, m) in visits {
        by_mesh.entry((v, t)).or_default().push(m);
    }
    let mut meshes = Vec::new();
    for ((v, t), ms) in by_mesh {
        let (v, (t, _)) = mesh_of(found, v, t)?;
        meshes.push((v, t, ms));
    }
    let nothing = || ([f64::INFINITY; 3], [f64::NEG_INFINITY; 3]);
    let wider = |mut a: Bounds, b: Bounds| {
        for k in 0..3 {
            a.0[k] = a.0[k].min(b.0[k]);
            a.1[k] = a.1[k].max(b.1[k]);
        }
        a
    };
    let all = meshes
        .par_iter()
        .map(|(v, t, ms)| {
            let mut used = vec![false; v.len()];
            for t in t.iter().filter(|t| real(t, v.len())) {
                for &i in t {
                    used[i as usize] = true;
                }
            }
            // One pass per distinct turn or scale: twelve copies side by side are one, and twelve shifts.
            let mut turns: Vec<(Affine, Vec<[f64; 3]>)> = Vec::new();
            for m in ms {
                let shift = [m[9], m[10], m[11]];
                match turns.iter_mut().find(|(k, _)| k[..9] == m[..9]) {
                    Some((_, shifts)) => shifts.push(shift),
                    None => {
                        let mut turn = *m;
                        turn[9..].fill(0.0);
                        turns.push((turn, vec![shift]));
                    }
                }
            }
            turns
                .par_iter()
                .map(|(turn, shifts)| {
                    let b = v
                        .chunks()
                        .par_iter()
                        .zip(used.par_chunks(v.chunks().first().map_or(1, Vec::len)))
                        .map(|(v, used)| {
                            v.iter().zip(used).filter(|(_, &u)| u).fold(nothing(), |b, (p, _)| {
                                let p = place(p, turn);
                                wider(b, (p, p))
                            })
                        })
                        .reduce(nothing, wider);
                    shifts.iter().fold(nothing(), |all, s| {
                        wider(all, ([0, 1, 2].map(|k| b.0[k] + s[k]), [0, 1, 2].map(|k| b.1[k] + s[k])))
                    })
                })
                .reduce(nothing, wider)
        })
        .reduce(nothing, wider);
    Ok(all.0[0].is_finite().then_some(all))
}

/// One mesh as the file has it, its colours looked up and its vertices measured from `centre` (float32 keeps its precision near
/// zero).
struct Part3mf<'a> {
    v: &'a Points,
    t: &'a Corners,
    a: Option<&'a Long<u32>>,
    lut: &'a [u32],
    centre: [f64; 3],
}

impl Shape for Part3mf<'_> {
    fn points(&self) -> usize {
        self.v.len()
    }
    fn point(&self, v: usize) -> [f32; 3] {
        let p = self.v.get(v);
        [0, 1, 2].map(|k| (p[k] - self.centre[k]) as f32)
    }
    fn triangles(&self) -> usize {
        self.t.len()
    }
    fn corners(&self, i: usize) -> Option<[u32; 3]> {
        let t = self.t.get(i);
        real(&t, self.v.len()).then(|| t.map(|v| v as u32))
    }
    fn colour(&self, i: usize) -> u32 {
        self.lut[self.a.map_or(0, |a| a.get(i)) as usize]
    }
}

/// One mesh with at most about `w.count` triangles, and the point its vertices are measured from.
fn cut(found: &Found, w: &Want, slab: usize) -> Res<(Mesh, [f64; 3])> {
    let (v, (t, a)) = mesh_of(found, w.vertices, w.triangles)?;
    if w.lut.is_empty() || a.is_some_and(|a| a.iter().any(|&k| k as usize >= w.lut.len())) {
        return unusual("a triangle with a colour nobody resolved");
    }
    let (mut lo, mut hi, mut n) = ([f64::INFINITY; 3], [f64::NEG_INFINITY; 3], 0);
    for t in t.iter().filter(|t| real(t, v.len())) {
        n += 1;
        for &i in t {
            let p = v.get(i as usize);
            for k in 0..3 {
                lo[k] = lo[k].min(p[k]);
                hi[k] = hi[k].max(p[k]);
            }
        }
    }
    let centre = if n == 0 { [0.0; 3] } else { [0, 1, 2].map(|k| (lo[k] + hi[k]) / 2.0) };
    let m = Part3mf { v, t, a, lut: &w.lut, centre };
    if n <= w.count {
        return Ok((pick(&m, 0..t.len()), centre));
    }
    let span = [lo, hi].map(|p| [0, 1, 2].map(|k| (p[k] - centre[k]) as f32));
    let less = simplify(&m, n, (span[0], span[1]), w.count, slab);
    let left = less.t.len();
    if left > 0 && left <= enough(w.count) {
        return Ok((less, centre));
    }
    drop(less);
    // Said on the error output, which the hub logs.
    eprintln!("edge collapse left {left} triangles of {} asked for; clustering instead", w.count);
    Ok((cluster(&pick(&m, 0..t.len()), w.count), centre))
}

pub struct Drawn {
    pub coloured: bool,
    pub triangles: usize,
    pub parts: Vec<Part>,
}

/// `plain[c]`: palette entry c is "no colour". `coloured_file`: one plate of a coloured file keeps even a single colour.
pub fn draw(found: &Found, wants: &[Want], visits: &[Visit], plain: &[bool], coloured_file: bool, slab: usize) -> Res<Drawn> {
    let meshes: Vec<(Mesh, [f64; 3])> =
        wants.par_iter().with_max_len(1).map(|w| cut(found, w, slab)).collect::<Res<_>>()?;
    let placed: Vec<Vec<[f64; 3]>> = visits
        .par_iter()
        .map(|v| {
            let (m, c) = &meshes[v.mesh];
            m.v.iter().map(|p| place(&[0, 1, 2].map(|k| p[k] as f64 + c[k]), &v.to).map(|x| x + 0.0)).collect()
        })
        .collect();
    // The colours in the order they first appear.
    let mut looks: Vec<u32> = Vec::new();
    let mut seen = vec![false; plain.len()];
    for v in visits {
        for &c in &meshes[v.mesh].0.c {
            if !std::mem::replace(&mut seen[c as usize], true) {
                looks.push(c);
            }
        }
    }
    let coloured = looks.len() >= 2 || (coloured_file && looks.iter().any(|&c| !plain[c as usize]));
    let groups: Vec<Option<u32>> = if coloured { looks.into_iter().map(Some).collect() } else { vec![None] };
    let parts: Vec<Part> = groups
        .into_par_iter()
        .with_max_len(1)
        .map(|colour| {
            let mut part = Part { colour, v: Vec::new(), t: Vec::new() };
            // Two vertices at one place are one, across meshes too.
            let mut at: FxHashMap<[u64; 3], u32> = FxHashMap::default();
            let mut to: Vec<u32> = Vec::new();
            for (visit, points) in visits.iter().zip(&placed) {
                let m = &meshes[visit.mesh].0;
                to.clear();
                to.resize(points.len(), u32::MAX);
                for (t, &c) in m.t.iter().zip(&m.c) {
                    if colour.is_some_and(|k| k != c) {
                        continue;
                    }
                    part.t.push(t.map(|v| {
                        let slot = &mut to[v as usize];
                        if *slot == u32::MAX {
                            let p = points[v as usize];
                            *slot = *at.entry(p.map(f64::to_bits)).or_insert_with(|| {
                                part.v.push(p.map(|x| x as f32));
                                part.v.len() as u32 - 1
                            });
                        }
                        *slot
                    }));
                }
            }
            part
        })
        .collect();
    Ok(Drawn { coloured, triangles: parts.iter().map(|p| p.t.len()).sum(), parts })
}

impl Part {
    /// The part's own box, which the packed form measures its vertices across.
    pub fn span(&self) -> ([f32; 3], [f32; 3]) {
        if self.v.is_empty() {
            return ([0.0; 3], [0.0; 3]);
        }
        let mut b = (self.v[0], self.v[0]);
        for p in &self.v {
            for k in 0..3 {
                b.0[k] = b.0[k].min(p[k]);
                b.1[k] = b.1[k].max(p[k]);
            }
        }
        b
    }

    /// x, y, z as uint16 planes (low bytes, then high bytes), then the indices as four byte planes.
    fn planes(&self) -> Vec<u8> {
        let (lo, hi) = self.span();
        let (n, corners) = (self.v.len(), self.t.len() * 3);
        let mut out = vec![0u8; 6 * n + 4 * corners];
        let (xyz, idx) = out.split_at_mut(6 * n);
        for (axis, planes) in xyz.chunks_mut((2 * n).max(1)).enumerate() {
            let (lo, hi) = (lo[axis] as f64, hi[axis] as f64);
            let scale = if hi > lo { 65535.0 / (hi - lo) } else { 0.0 };
            let (low, high) = planes.split_at_mut(n);
            for ((l, h), p) in low.iter_mut().zip(high).zip(&self.v) {
                let q = (((p[axis] as f64 - lo) * scale + 0.5) as u32).min(65535);
                *l = q as u8;
                *h = (q >> 8) as u8;
            }
        }
        for (k, plane) in idx.chunks_mut(corners.max(1)).enumerate() {
            for (b, i) in plane.iter_mut().zip(self.t.iter().flatten()) {
                *b = (i >> (8 * k)) as u8;
            }
        }
        out
    }

    pub fn raw(&self, out: &mut Vec<u8>) {
        out.extend(self.v.iter().flatten().flat_map(|x| x.to_le_bytes()));
        out.extend(self.t.iter().flatten().flat_map(|x| x.to_le_bytes()));
    }
}

/// The body of the packed container, raw-deflated. It is the END of a stream: the hub puts the deflated header in front. Cut
/// into blocks of a fixed size, so the bytes do not depend on how many cores there are.
pub fn packed(parts: &[Part]) -> Vec<u8> {
    const BLOCK: usize = 1 << 20;
    let body = parts.par_iter().map(Part::planes).collect::<Vec<_>>().concat();
    let blocks: Vec<&[u8]> = if body.is_empty() { vec![&[]] } else { body.chunks(BLOCK).collect() };
    let last = blocks.len() - 1;
    blocks
        .par_iter()
        .enumerate()
        .with_max_len(1)
        .map(|(i, block)| {
            let mut z = flate2::write::DeflateEncoder::new(Vec::with_capacity(BLOCK / 2), flate2::Compression::new(6));
            // Writing to a Vec cannot fail.
            z.write_all(block).unwrap();
            if i == last {
                z.finish().unwrap()
            } else {
                z.flush().unwrap(); // ends on a whole byte, so the next block can follow
                std::mem::take(z.get_mut())
            }
        })
        .collect::<Vec<_>>()
        .concat()
}
