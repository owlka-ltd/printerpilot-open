//! A BINARY STL, read for what the hub's live preview and shape pictures send. The Mac twin of the phone's `STLStats` and
//! `STLMesh`: the size and the volume are MEASURED from the mesh that arrived, never read from a response header, because a
//! request that goes through the relay carries a body and nothing else (`ShapePreview` in `HubModelsShapes.swift`).
//!
//! The 3D view (`scene3d.ts`) draws indexed triangles, so a triangle soup is welded here into the same `vertices`/`indices`
//! buffers the viewer already takes, and handed over as base64 exactly as `viewer::DrawPart` carries them.

use base64::engine::general_purpose::STANDARD as B64;
use base64::Engine;
use std::collections::HashMap;

use crate::viewer::{DrawPart, Extent, PLAIN_HEX};

/// A mesh the viewer can draw, and its measurements.
#[derive(Debug, Clone, PartialEq)]
pub struct Mesh {
    pub vertices: Vec<f32>,
    pub indices: Vec<u32>,
    pub triangles: usize,
    pub min: [f64; 3],
    pub max: [f64; 3],
    pub volume_mm3: f64,
}

impl Mesh {
    /// Width, depth, height in millimetres.
    pub fn size(&self) -> [f64; 3] {
        [self.max[0] - self.min[0], self.max[1] - self.min[1], self.max[2] - self.min[2]]
    }

    pub fn volume_cm3(&self) -> f64 {
        self.volume_mm3 / 1000.0
    }

    pub fn extent(&self) -> Extent {
        let s = self.size();
        Extent { width: s[0], depth: s[1], height: s[2], min_x: self.min[0], min_y: self.min[1], min_z: self.min[2] }
    }

    /// The viewer's own part, in the plain colour a model with none of its own gets.
    pub fn draw_part(&self) -> DrawPart {
        let mut v = Vec::with_capacity(self.vertices.len() * 4);
        for f in &self.vertices {
            v.extend_from_slice(&f.to_le_bytes());
        }
        let mut i = Vec::with_capacity(self.indices.len() * 4);
        for n in &self.indices {
            i.extend_from_slice(&n.to_le_bytes());
        }
        DrawPart {
            hex: PLAIN_HEX.to_string(),
            file_colour: None,
            label: "Whole model".to_string(),
            vertex_count: self.vertices.len() / 3,
            triangle_count: self.triangles,
            vertices: B64.encode(v),
            indices: B64.encode(i),
        }
    }
}

/// nil when the bytes are not a binary STL: a preview that cannot be read is a failure, not a blank picture. The phone's rule:
/// at least the 84-byte header, at least one triangle, and exactly 50 bytes for each one the header counts.
pub fn parse(data: &[u8]) -> Option<Mesh> {
    if data.len() < 84 {
        return None;
    }
    let n = u32::from_le_bytes([data[80], data[81], data[82], data[83]]) as usize;
    if n == 0 || data.len() != 84 + 50 * n {
        return None;
    }
    let f = |off: usize| f32::from_le_bytes([data[off], data[off + 1], data[off + 2], data[off + 3]]);
    let (mut lo, mut hi) = ([f64::INFINITY; 3], [f64::NEG_INFINITY; 3]);
    let mut volume = 0.0f64;
    let mut vertices: Vec<f32> = Vec::new();
    let mut indices: Vec<u32> = Vec::with_capacity(n * 3);
    let mut seen: HashMap<[u32; 3], u32> = HashMap::new();
    for t in 0..n {
        let base = 84 + 50 * t + 12; // skip the 12-byte normal
        let mut corner = [[0.0f64; 3]; 3];
        for (k, c) in corner.iter_mut().enumerate() {
            let at = base + 12 * k;
            let p = [f(at), f(at + 4), f(at + 8)];
            if p.iter().any(|x| !x.is_finite()) {
                return None;
            }
            for a in 0..3 {
                lo[a] = lo[a].min(p[a] as f64);
                hi[a] = hi[a].max(p[a] as f64);
                c[a] = p[a] as f64;
            }
            let key = [p[0].to_bits(), p[1].to_bits(), p[2].to_bits()];
            let next = (vertices.len() / 3) as u32;
            let id = *seen.entry(key).or_insert_with(|| {
                vertices.extend_from_slice(&p);
                next
            });
            indices.push(id);
        }
        // signed volume of the tetrahedron from the origin to this triangle
        let (v0, v1, v2) = (corner[0], corner[1], corner[2]);
        volume += (v0[0] * (v1[1] * v2[2] - v1[2] * v2[1]) - v0[1] * (v1[0] * v2[2] - v1[2] * v2[0])
            + v0[2] * (v1[0] * v2[1] - v1[1] * v2[0]))
            / 6.0;
    }
    Some(Mesh { vertices, indices, triangles: n, min: lo, max: hi, volume_mm3: volume.abs() })
}

/// A binary STL of triangles, for tests and fixtures.
#[cfg(test)]
pub fn encode(triangles: &[[[f32; 3]; 3]]) -> Vec<u8> {
    let mut out = vec![0u8; 80];
    out.extend_from_slice(&(triangles.len() as u32).to_le_bytes());
    for t in triangles {
        out.extend_from_slice(&[0u8; 12]);
        for v in t {
            for c in v {
                out.extend_from_slice(&c.to_le_bytes());
            }
        }
        out.extend_from_slice(&[0u8; 2]);
    }
    out
}

/// An axis-aligned box as 12 triangles, corner at `lo`: a real closed mesh, so its volume is the box's.
#[cfg(test)]
pub fn cuboid(lo: [f32; 3], size: [f32; 3]) -> Vec<u8> {
    let (x0, y0, z0) = (lo[0], lo[1], lo[2]);
    let (x1, y1, z1) = (x0 + size[0], y0 + size[1], z0 + size[2]);
    let p = |x, y, z| [x, y, z];
    let q = [p(x0, y0, z0), p(x1, y0, z0), p(x1, y1, z0), p(x0, y1, z0), p(x0, y0, z1), p(x1, y0, z1), p(x1, y1, z1), p(x0, y1, z1)];
    let faces: [[usize; 3]; 12] =
        [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]];
    let tris: Vec<[[f32; 3]; 3]> = faces.iter().map(|f| [q[f[0]], q[f[1]], q[f[2]]]).collect();
    encode(&tris)
}
