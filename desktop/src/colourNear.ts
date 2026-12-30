// HOW FAR A FILE'S COLOUR IS FROM THE REEL ON THE HEAD IT WILL PRINT FROM: the hub's own rule (`hub/printerpilot_hub/
// colour_match.py`), CIEDE2000 under D65, ported so the model page can warn at the moment he chooses a head. The band
// edge is the hub's: up to 50 is "the same colour, maybe a different shade" (the U1's own correct pairings measure 28.7
// and 38.8, so a lower edge would warn on right answers); over 50 is "a different colour -- worth a look before you
// start". A colour nobody can read gives NO verdict (null), never a match and never a clash.
//
// A clear mismatch shows a warning and needs an explicit confirm.
export const LOOK_ABOVE = 50.0

function rgb(v: string | null | undefined): [number, number, number] | null {
  const s = (v ?? '').trim().replace(/^#/, '')
  if (s.length !== 6 && s.length !== 8) return null
  const n = [0, 2, 4].map((i) => parseInt(s.slice(i, i + 2), 16))
  return n.some((x) => Number.isNaN(x)) ? null : (n as [number, number, number])
}

function lab(v: string | null | undefined): [number, number, number] | null {
  const c = rgb(v)
  if (!c) return null
  const lin = (x: number) => (x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4)
  const [r, g, b] = c.map((x) => lin(x / 255))
  const x = (r * 0.4124564 + g * 0.3575761 + b * 0.1804375) / 0.95047
  const y = r * 0.2126729 + g * 0.7151522 + b * 0.072175
  const z = (r * 0.0193339 + g * 0.119192 + b * 0.9503041) / 1.08883
  const f = (t: number) => (t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116)
  const [fx, fy, fz] = [f(x), f(y), f(z)]
  return [116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)]
}

const rad = (d: number) => (d * Math.PI) / 180
const deg = (r: number) => (r * 180) / Math.PI

/** CIEDE2000 between two hex colours; null when either cannot be read. */
export function deltaE(a: string | null | undefined, b: string | null | undefined): number | null {
  const la = lab(a), lb = lab(b)
  if (!la || !lb) return null
  const [l1, a1, b1] = la, [l2, a2, b2] = lb
  const c1 = Math.hypot(a1, b1), c2 = Math.hypot(a2, b2)
  const cbar = (c1 + c2) / 2
  const g = cbar > 0 ? 0.5 * (1 - Math.sqrt(cbar ** 7 / (cbar ** 7 + 25 ** 7))) : 0.5
  const a1p = (1 + g) * a1, a2p = (1 + g) * a2
  const c1p = Math.hypot(a1p, b1), c2p = Math.hypot(a2p, b2)
  const hp = (aa: number, bb: number) => (aa || bb ? ((deg(Math.atan2(bb, aa)) % 360) + 360) % 360 : 0)
  const h1p = hp(a1p, b1), h2p = hp(a2p, b2)
  const dlp = l2 - l1, dcp = c2p - c1p
  let dhp = 0
  if (c1p * c2p !== 0) dhp = Math.abs(h2p - h1p) <= 180 ? h2p - h1p : h2p - h1p > 180 ? h2p - h1p - 360 : h2p - h1p + 360
  const dhhp = 2 * Math.sqrt(c1p * c2p) * Math.sin(rad(dhp) / 2)
  const lbar = (l1 + l2) / 2, cbarp = (c1p + c2p) / 2
  let hbar = h1p + h2p
  if (c1p * c2p !== 0) hbar = Math.abs(h1p - h2p) <= 180 ? (h1p + h2p) / 2 : h1p + h2p < 360 ? (h1p + h2p + 360) / 2 : (h1p + h2p - 360) / 2
  const t = 1 - 0.17 * Math.cos(rad(hbar - 30)) + 0.24 * Math.cos(rad(2 * hbar)) + 0.32 * Math.cos(rad(3 * hbar + 6)) - 0.2 * Math.cos(rad(4 * hbar - 63))
  const sl = 1 + (0.015 * (lbar - 50) ** 2) / Math.sqrt(20 + (lbar - 50) ** 2)
  const sc = 1 + 0.045 * cbarp, sh = 1 + 0.015 * cbarp * t
  const rt = cbarp > 0 ? -2 * Math.sqrt(cbarp ** 7 / (cbarp ** 7 + 25 ** 7)) * Math.sin(rad(60 * Math.exp(-(((hbar - 275) / 25) ** 2)))) : 0
  return Math.sqrt((dlp / sl) ** 2 + (dcp / sc) ** 2 + (dhhp / sh) ** 2 + rt * (dcp / sc) * (dhhp / sh))
}

/** True only when both colours are known and they are clearly different colours (the hub's "worth a look" band). */
export function clearlyDifferent(file: string | null | undefined, head: string | null | undefined): boolean {
  const d = deltaE(file, head)
  return d !== null && d > LOOK_ABOVE
}
