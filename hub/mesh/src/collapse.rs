//! Quadric edge collapse, ported from Sven Forstmann's Fast-Quadric-Mesh-Simplification (MIT, (C) 2014 Sven Forstmann; the
//! same algorithm the hub's Python path reaches through `fast-simplification`), so both paths make the same kind of surface.
//!
//! What differs from the C++: a triangle carries its colour (the library drops it, and Python has to replay the collapses to
//! find it again), a triangle and a vertex take about 60 and 120 bytes instead of about 200 and 130, and a big mesh is cut into
//! slabs that are collapsed side by side.
//!
//! The ported algorithm is under the MIT License:
//!
//! Copyright (c) 2014 Sven Forstmann (Fast-Quadric-Mesh-Simplification)
//! Copyright (c) 2017-2021 The PyVista Developers (fast-simplification)
//!
//! Permission is hereby granted, free of charge, to any person obtaining a copy
//! of this software and associated documentation files (the "Software"), to deal
//! in the Software without restriction, including without limitation the rights
//! to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
//! copies of the Software, and to permit persons to whom the Software is
//! furnished to do so, subject to the following conditions:
//!
//! The above copyright notice and this permission notice shall be included in all
//! copies or substantial portions of the Software.
//!
//! THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
//! IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
//! FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
//! AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
//! LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
//! OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
//! SOFTWARE.
use rayon::prelude::*;
use rustc_hash::FxHashMap;

/// An indexed mesh with one colour index per triangle.
#[derive(Default, Clone)]
pub struct Mesh {
    pub v: Vec<[f32; 3]>,
    pub t: Vec<[u32; 3]>,
    pub c: Vec<u32>,
}

/// Where the triangles of a mesh come from: a `Mesh`, or the file's own arrays, so that a big one is never held twice.
pub trait Shape: Sync {
    fn points(&self) -> usize;
    fn point(&self, v: usize) -> [f32; 3];
    fn triangles(&self) -> usize;
    /// None for a triangle that is not drawn (it names a vertex that is not there).
    fn corners(&self, i: usize) -> Option<[u32; 3]>;
    fn colour(&self, i: usize) -> u32;
}

impl Shape for Mesh {
    fn points(&self) -> usize {
        self.v.len()
    }
    fn point(&self, v: usize) -> [f32; 3] {
        self.v[v]
    }
    fn triangles(&self) -> usize {
        self.t.len()
    }
    fn corners(&self, i: usize) -> Option<[u32; 3]> {
        Some(self.t[i])
    }
    fn colour(&self, i: usize) -> u32 {
        self.c[i]
    }
}

/// A mesh is cut into slabs of about this many triangles. Small enough that one slab per core stays well inside the memory
/// the hub allows itself (about 150 bytes a triangle while it works).
pub const SLAB: usize = 256 * 1024;
/// `agg` in the library: how fast the error threshold grows from pass to pass.
const AGGRESSIVENESS: i32 = 5;

/// The most triangles that still count as having reached `target`: a few hundred over on a small part (lettering, many loose
/// pieces) costs nothing, and clustering it would cost its shape. The hub's own rule in `_simplify`.
pub fn enough(target: usize) -> usize {
    (target * 3 / 2).max(2_000)
}

type P = [f64; 3];

#[inline(always)]
fn sub(a: &P, b: &P) -> P {
    [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
}
#[inline(always)]
fn dot(a: &P, b: &P) -> f64 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}
#[inline(always)]
fn cross(a: &P, b: &P) -> P {
    [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
}
#[inline(always)]
fn unit(a: P) -> P {
    let l = dot(&a, &a).sqrt();
    [a[0] / l, a[1] / l, a[2] / l]
}

#[derive(Clone, Copy)]
struct Vertex {
    p: P,
    q: [f64; 10],
    start: u32,
    count: u32,
    border: bool,
}

#[derive(Clone, Copy)]
struct Tri {
    err: [f64; 3],
    n: [f32; 3],
    v: [u32; 3],
    colour: u32,
    deleted: bool,
    dirty: bool,
}

impl Tri {
    #[inline(always)]
    fn least(&self) -> f64 {
        self.err[0].min(self.err[1].min(self.err[2]))
    }
}

struct Work {
    tris: Vec<Tri>,
    verts: Vec<Vertex>,
    /// triangle * 4 + which corner
    refs: Vec<u32>,
}

#[inline(always)]
fn det(m: &[f64; 10], i: [usize; 9]) -> f64 {
    m[i[0]] * m[i[4]] * m[i[8]] + m[i[2]] * m[i[3]] * m[i[7]] + m[i[1]] * m[i[5]] * m[i[6]]
        - m[i[2]] * m[i[4]] * m[i[6]]
        - m[i[0]] * m[i[5]] * m[i[7]]
        - m[i[1]] * m[i[3]] * m[i[8]]
}

#[inline(always)]
fn vertex_error(q: &[f64; 10], p: &P) -> f64 {
    let [x, y, z] = *p;
    q[0] * x * x + 2.0 * q[1] * x * y + 2.0 * q[2] * x * z + 2.0 * q[3] * x + q[4] * y * y + 2.0 * q[5] * y * z + 2.0 * q[6] * y
        + q[7] * z * z
        + 2.0 * q[8] * z
        + q[9]
}

/// What joining the two vertices costs, and where the joined vertex goes.
#[inline(always)]
fn edge(a: &Vertex, b: &Vertex) -> (f64, P) {
    let mut q = [0.0; 10];
    for k in 0..10 {
        q[k] = a.q[k] + b.q[k];
    }
    let d = det(&q, [0, 1, 2, 1, 4, 5, 2, 5, 7]);
    if d != 0.0 && !(a.border && b.border) {
        let p = [
            -1.0 / d * det(&q, [1, 2, 3, 4, 5, 6, 5, 7, 8]),
            1.0 / d * det(&q, [0, 2, 3, 1, 5, 6, 2, 7, 8]),
            -1.0 / d * det(&q, [0, 1, 3, 1, 4, 6, 2, 5, 8]),
        ];
        return (vertex_error(&q, &p), p);
    }
    let mid = [(a.p[0] + b.p[0]) / 2.0, (a.p[1] + b.p[1]) / 2.0, (a.p[2] + b.p[2]) / 2.0];
    let (e1, e2, e3) = (vertex_error(&q, &a.p), vertex_error(&q, &b.p), vertex_error(&q, &mid));
    let e = e1.min(e2.min(e3));
    let p = if e3 == e {
        mid
    } else if e2 == e {
        b.p
    } else {
        a.p
    };
    (e, p)
}

impl Work {
    fn new(m: &Mesh) -> Work {
        let mut verts: Vec<Vertex> = m
            .v
            .iter()
            .map(|p| Vertex { p: [p[0] as f64, p[1] as f64, p[2] as f64], q: [0.0; 10], start: 0, count: 0, border: false })
            .collect();
        let mut tris: Vec<Tri> = Vec::with_capacity(m.t.len());
        for (t, &colour) in m.t.iter().zip(&m.c) {
            let p = [verts[t[0] as usize].p, verts[t[1] as usize].p, verts[t[2] as usize].p];
            let n = unit(cross(&sub(&p[1], &p[0]), &sub(&p[2], &p[0])));
            let d = -dot(&n, &p[0]);
            let [a, b, c] = n;
            let q = [a * a, a * b, a * c, a * d, b * b, b * c, b * d, c * c, c * d, d * d];
            for &v in t {
                let into = &mut verts[v as usize].q;
                for k in 0..10 {
                    into[k] += q[k];
                }
            }
            let n = [a as f32, b as f32, c as f32];
            tris.push(Tri { err: [0.0; 3], n, v: *t, colour, deleted: false, dirty: false });
        }
        // Before the borders are known, as the library does it.
        for t in &mut tris {
            for j in 0..3 {
                t.err[j] = edge(&verts[t.v[j] as usize], &verts[t.v[(j + 1) % 3] as usize]).0;
            }
        }
        let mut w = Work { tris, verts, refs: Vec::new() };
        w.index();
        w.find_borders();
        w
    }

    /// Drops the deleted triangles and lists again which triangles each vertex is in.
    fn index(&mut self) {
        self.tris.retain(|t| !t.deleted);
        for v in &mut self.verts {
            v.count = 0;
        }
        for t in &self.tris {
            for &v in &t.v {
                self.verts[v as usize].count += 1;
            }
        }
        let mut at = 0;
        for v in &mut self.verts {
            v.start = at;
            at += v.count;
            v.count = 0;
        }
        self.refs.clear();
        self.refs.resize(self.tris.len() * 3, 0);
        for (i, t) in self.tris.iter().enumerate() {
            for (j, &v) in t.v.iter().enumerate() {
                let v = &mut self.verts[v as usize];
                self.refs[(v.start + v.count) as usize] = (i * 4 + j) as u32;
                v.count += 1;
            }
        }
    }

    /// A vertex on an edge that only one triangle has.
    fn find_borders(&mut self) {
        let mut seen: Vec<(u32, u32)> = Vec::new();
        for i in 0..self.verts.len() {
            seen.clear();
            let v = self.verts[i];
            for &r in &self.refs[v.start as usize..(v.start + v.count) as usize] {
                for &id in &self.tris[(r / 4) as usize].v {
                    match seen.iter_mut().find(|s| s.0 == id) {
                        Some(s) => s.1 += 1,
                        None => seen.push((id, 1)),
                    }
                }
            }
            for &(id, n) in &seen {
                if n == 1 {
                    self.verts[id as usize].border = true;
                }
            }
        }
    }

    /// Would moving `v0` to `p` turn one of its triangles over? `gone[k]` is set for the triangles that have `i1` too.
    #[inline(always)]
    fn flipped(&self, p: &P, i1: u32, v0: &Vertex, gone: &mut Vec<bool>) -> bool {
        gone.clear();
        for &r in &self.refs[v0.start as usize..(v0.start + v0.count) as usize] {
            let t = &self.tris[(r / 4) as usize];
            if t.deleted {
                gone.push(false);
                continue;
            }
            let s = (r % 4) as usize;
            let (a, b) = (t.v[(s + 1) % 3], t.v[(s + 2) % 3]);
            if a == i1 || b == i1 {
                gone.push(true);
                continue;
            }
            let d1 = unit(sub(&self.verts[a as usize].p, p));
            let d2 = unit(sub(&self.verts[b as usize].p, p));
            if dot(&d1, &d2).abs() > 0.999 {
                return true;
            }
            let n = unit(cross(&d1, &d2));
            if n[0] * t.n[0] as f64 + n[1] * t.n[1] as f64 + n[2] * (t.n[2] as f64) < 0.2 {
                return true;
            }
            gone.push(false);
        }
        false
    }

    /// The triangles of `v` now belong to vertex `i0`; the ones marked `gone` are deleted. Returns how many were.
    #[inline(always)]
    fn take_over(&mut self, i0: u32, v: &Vertex, gone: &[bool]) -> usize {
        let mut deleted = 0;
        for k in 0..v.count {
            let r = self.refs[(v.start + k) as usize];
            let t = &mut self.tris[(r / 4) as usize];
            if t.deleted {
                continue;
            }
            if gone[k as usize] {
                t.deleted = true;
                deleted += 1;
                continue;
            }
            let s = (r % 4) as usize;
            t.v[s] = i0;
            t.dirty = true;
            // Only the two edges at this corner changed; the third joins two vertices that did not.
            let v0 = &self.verts[i0 as usize];
            t.err[s] = edge(v0, &self.verts[t.v[(s + 1) % 3] as usize]).0;
            t.err[(s + 2) % 3] = edge(&self.verts[t.v[(s + 2) % 3] as usize], v0).0;
            self.refs.push(r);
        }
        deleted
    }

    fn run(&mut self, target: usize, hold_border: bool) {
        let mut left = self.tris.len();
        let (mut gone0, mut gone1) = (Vec::new(), Vec::new());
        let (mut ten_ago, mut slower_than) = (left, 0);
        for pass in 0..100 {
            if left <= target {
                break;
            }
            // A mesh of loose or torn pieces stalls far above the target, and the passes left would take seconds to say so: stop
            // when each ten passes take out less than the ten before and even that pace would not get there.
            if pass % 10 == 0 && pass > 0 {
                let took = ten_ago - left;
                if took < slower_than && left > enough(target) + took * (100 - pass) / 10 {
                    break;
                }
                (ten_ago, slower_than) = (left, took);
            }
            if pass % 5 == 0 && pass > 0 {
                self.index();
            }
            for t in &mut self.tris {
                t.dirty = false;
            }
            let threshold = 1e-9 * ((pass + 3) as f64).powi(AGGRESSIVENESS);
            for i in 0..self.tris.len() {
                let t = self.tris[i];
                if t.deleted || t.dirty || t.least() > threshold {
                    continue;
                }
                for j in 0..3 {
                    if !(t.err[j] < threshold) {
                        continue;
                    }
                    let (i0, i1) = (t.v[j], t.v[(j + 1) % 3]);
                    let (v0, v1) = (self.verts[i0 as usize], self.verts[i1 as usize]);
                    if if hold_border { v0.border || v1.border } else { v0.border != v1.border } {
                        continue;
                    }
                    let (_, p) = edge(&v0, &v1);
                    if self.flipped(&p, i1, &v0, &mut gone0) || self.flipped(&p, i0, &v1, &mut gone1) {
                        continue;
                    }
                    let into = &mut self.verts[i0 as usize];
                    into.p = p;
                    for k in 0..10 {
                        into.q[k] += v1.q[k];
                    }
                    let start = self.refs.len();
                    left -= self.take_over(i0, &v0, &gone0);
                    left -= self.take_over(i0, &v1, &gone1);
                    let count = self.refs.len() - start;
                    let into = &mut self.verts[i0 as usize];
                    if count <= v0.count as usize {
                        self.refs.copy_within(start.., v0.start as usize);
                        self.refs.truncate(start);
                    } else {
                        into.start = start as u32;
                    }
                    into.count = count as u32;
                    break;
                }
                if left <= target {
                    break;
                }
            }
        }
    }

    fn finish(self) -> Mesh {
        let mut to = vec![u32::MAX; self.verts.len()];
        for t in self.tris.iter().filter(|t| !t.deleted) {
            for &v in &t.v {
                to[v as usize] = 0;
            }
        }
        let mut out = Mesh::default();
        for (slot, v) in to.iter_mut().zip(&self.verts) {
            if *slot == 0 {
                *slot = out.v.len() as u32;
                out.v.push([v.p[0] as f32, v.p[1] as f32, v.p[2] as f32]);
            }
        }
        for t in self.tris.iter().filter(|t| !t.deleted) {
            out.t.push(t.v.map(|v| to[v as usize]));
            out.c.push(t.colour);
        }
        out
    }
}

/// `m` cut to about `target` triangles, in one go on this thread. `hold_border`: open edges stay exactly where they are.
pub fn collapse(m: Mesh, target: usize, hold_border: bool) -> Mesh {
    if m.t.len() <= target {
        return m;
    }
    let mut w = Work::new(&m);
    drop(m);
    w.run(target, hold_border);
    w.finish()
}

/// `m` cut to about `target` triangles, using every core when it is big: cut across its longest side into slabs of about equal
/// triangle count, each collapsed part of the way with its border held, so neighbouring slabs still meet exactly and weld; then
/// once more over the whole, which tidies the joins. The slabs depend on the mesh alone, never on the machine, so the same file
/// always gives the same result.
///
/// `n` is how many triangles are drawn, `lo` and `hi` the box they are in.
pub fn simplify<S: Shape>(m: &S, n: usize, (lo, hi): ([f32; 3], [f32; 3]), target: usize, slab: usize) -> Mesh {
    let halfway = (target * 14 / 10).max((2 * target).min(750_000));
    let slabs = n.div_ceil(slab);
    if slabs < 2 || halfway * 5 > n * 4 {
        return collapse(pick(m, 0..m.triangles()), target, false);
    }
    let axis = (0..3).fold(0, |a, k| if hi[k] - lo[k] > hi[a] - lo[a] { k } else { a });
    const BINS: usize = u16::MAX as usize;
    const NOT_DRAWN: u16 = u16::MAX;
    let scale = (BINS as f32 - 1.0) / (3.0 * (hi[axis] - lo[axis])).max(f32::MIN_POSITIVE);
    let mut bin = vec![NOT_DRAWN; m.triangles()];
    bin.par_iter_mut().enumerate().with_min_len(1 << 16).for_each(|(i, b)| {
        if let Some(t) = m.corners(i) {
            let along: f32 = t.iter().map(|&v| m.point(v as usize)[axis] - lo[axis]).sum();
            *b = ((along * scale) as u16).min(BINS as u16 - 1);
        }
    });
    let mut count = vec![0usize; BINS + 1];
    for &b in &bin {
        count[b as usize] += 1;
    }
    let mut before = 0;
    let mut which: Vec<usize> = count
        .iter()
        .map(|&count| {
            let s = (before + count / 2) * slabs / n;
            before += count;
            s.min(slabs - 1)
        })
        .collect();
    which[NOT_DRAWN as usize] = usize::MAX;
    let parts: Vec<Mesh> = (0..slabs)
        .into_par_iter()
        .with_max_len(1)
        .map(|s| {
            let part = pick(m, bin.iter().enumerate().filter(|(_, &b)| which[b as usize] == s).map(|(i, _)| i));
            let want = (part.t.len() as u64 * halfway as u64 / n as u64).max(1) as usize;
            collapse(part, want, true)
        })
        .collect();
    drop(bin);
    collapse(weld(parts), target, false)
}

/// The listed triangles as a mesh of their own, vertices in the order they had.
pub fn pick<S: Shape>(m: &S, tris: impl Iterator<Item = usize> + Clone) -> Mesh {
    // Which vertices are used, as bits, and how many are before each 64 of them: a vertex's new number is then a count of bits. A
    // plain table would be the size of the whole mesh for every slab.
    let mut used = vec![0u64; m.points().div_ceil(64)];
    let mut n = 0;
    for v in tris.clone().filter_map(|i| m.corners(i)).inspect(|_| n += 1).flatten() {
        used[v as usize / 64] |= 1 << (v % 64);
    }
    let mut kept = 0;
    let before: Vec<u32> = used
        .iter()
        .map(|w| {
            kept += w.count_ones();
            kept - w.count_ones()
        })
        .collect();
    let mut out = Mesh { v: Vec::with_capacity(kept as usize), t: Vec::with_capacity(n), c: Vec::with_capacity(n) };
    for (i, &word) in used.iter().enumerate() {
        let mut w = word;
        while w != 0 {
            out.v.push(m.point(i * 64 + w.trailing_zeros() as usize));
            w &= w - 1;
        }
    }
    for i in tris {
        if let Some(t) = m.corners(i) {
            out.t.push(t.map(|v| {
                let (word, bit) = (v as usize / 64, v % 64);
                before[word] + (used[word] & ((1 << bit) - 1)).count_ones()
            }));
            out.c.push(m.colour(i));
        }
    }
    out
}

/// The parts as one mesh: vertices at exactly the same place become one.
fn weld(parts: Vec<Mesh>) -> Mesh {
    let mut out = Mesh::default();
    let mut at: FxHashMap<[u32; 3], u32> = FxHashMap::default();
    at.reserve(parts.iter().map(|p| p.v.len()).sum());
    for part in parts {
        let to: Vec<u32> = part
            .v
            .iter()
            .map(|p| {
                let p = p.map(|x| x + 0.0); // -0.0 and 0.0 are one point
                *at.entry(p.map(f32::to_bits)).or_insert_with(|| {
                    out.v.push(p);
                    out.v.len() as u32 - 1
                })
            })
            .collect();
        out.t.extend(part.t.iter().map(|t| t.map(|v| to[v as usize])));
        out.c.extend(part.c);
    }
    out
}

/// The hub's `_cluster_np`, for a mesh that will not collapse far enough (thousands of loose or torn pieces): every vertex goes
/// to the mean of the cell it is in, and triangles that vanish, or repeat in the same colour, are dropped. Rougher, but it always
/// arrives. The cell size is the one that keeps about `target` of a fixed sample of the triangles.
pub fn cluster(m: &Mesh, target: usize) -> Mesh {
    let (mut lo, mut hi) = ([f32::INFINITY; 3], [f32::NEG_INFINITY; 3]);
    for p in &m.v {
        for k in 0..3 {
            lo[k] = lo[k].min(p[k]);
            hi[k] = hi[k].max(p[k]);
        }
    }
    let cell_of = |v: u32, cell: f64| -> [i32; 3] {
        let p = &m.v[v as usize];
        [0, 1, 2].map(|k| ((p[k] - lo[k]) as f64 / cell) as i32)
    };
    let n = m.t.len();
    // The same scattered 20,000 every time (a fixed step through a full-length cycle): a regular stride can land on one kind of
    // triangle only.
    let gcd = |mut a: u64, mut b: u64| {
        while b > 0 {
            (a, b) = (b, a % b);
        }
        a
    };
    let step = (n as u64 * 618 / 1000 + 1..).find(|&s| gcd(s, n as u64) == 1).unwrap_or(1);
    let sample: Vec<[u32; 3]> = (0..n.min(20_000) as u64).map(|i| m.t[(i * step % n as u64) as usize]).collect();
    let alive = |cell: f64| {
        let left = sample.par_iter().filter(|t| {
            let [a, b, c] = t.map(|v| cell_of(v, cell));
            a != b && b != c && a != c
        });
        left.count() as f64 * n as f64 / sample.len() as f64
    };
    let size = (0..3).map(|k| (hi[k] - lo[k]) as f64).fold(1e-6, f64::max);
    let (mut small, mut large) = (size / 20_000.0, size / 2.0);
    for _ in 0..24 {
        let middle = (small * large).sqrt();
        if alive(middle) > target as f64 {
            small = middle;
        } else {
            large = middle;
        }
    }
    let mut cells: FxHashMap<[i32; 3], u32> = FxHashMap::default();
    let mut sums: Vec<([f64; 3], f64)> = Vec::new();
    let to: Vec<u32> = (0..m.v.len() as u32)
        .map(|v| {
            let c = *cells.entry(cell_of(v, large)).or_insert_with(|| {
                sums.push(([0.0; 3], 0.0));
                sums.len() as u32 - 1
            });
            let (sum, count) = &mut sums[c as usize];
            for k in 0..3 {
                sum[k] += m.v[v as usize][k] as f64;
            }
            *count += 1.0;
            c
        })
        .collect();
    drop(cells);
    let all = Mesh { v: sums.iter().map(|(s, n)| s.map(|x| (x / n) as f32)).collect(), ..Mesh::default() };
    let mut seen: rustc_hash::FxHashSet<([u32; 3], u32)> = Default::default();
    let mut kept = all;
    for (t, &c) in m.t.iter().zip(&m.c) {
        let t = t.map(|v| to[v as usize]);
        let mut sorted = t;
        sorted.sort_unstable();
        if sorted[0] != sorted[1] && sorted[1] != sorted[2] && seen.insert((sorted, c)) {
            kept.t.push(t);
            kept.c.push(c);
        }
    }
    pick(&kept, 0..kept.t.len())
}
