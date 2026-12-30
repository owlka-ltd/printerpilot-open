// Pixel checks for the picture rows (SweepMacCameras): pure functions over { w, h, data: RGBA[] } from `s.imagePixels`.

function hsv(r, g, b) {
  const mx = Math.max(r, g, b)
  const mn = Math.min(r, g, b)
  const d = mx - mn
  let h = 0
  if (d > 0) {
    if (mx === r) h = ((g - b) / d) % 6
    else if (mx === g) h = (b - r) / d + 2
    else h = (r - g) / d + 4
    h *= 60
    if (h < 0) h += 360
  }
  return { h, s: mx === 0 ? 0 : d / mx, v: mx / 255 }
}

/**
 * THE COLOUR-RAMP DETECTOR (user.pic.no-rainbow): a height-coloured G-code picture paints the model in a blue -> cyan ->
 * green -> yellow -> red ramp that changes steadily along one direction. It fires when the colourful pixels cover at
 * least five of twelve hue sectors, including blue, green AND red, AND their position along the ramp follows the picture's
 * height (or width) closely. A model in its own one to four filament colours never covers five sectors.
 */
export function rainbow(px) {
  if (!px) return { ramp: false, why: 'no pixels' }
  const sectors = new Array(12).fill(0)
  const pts = []
  for (let y = 0; y < px.h; y++)
    for (let x = 0; x < px.w; x++) {
      const i = (y * px.w + x) * 4
      if (px.data[i + 3] < 128) continue
      const { h, s, v } = hsv(px.data[i], px.data[i + 1], px.data[i + 2])
      if (s < 0.4 || v < 0.25) continue
      sectors[Math.floor(h / 30) % 12]++
      if (h <= 250) pts.push({ x, y, t: (250 - h) / 250 })
    }
  const n = sectors.reduce((a, b) => a + b, 0)
  if (n < px.w * px.h * 0.03) return { ramp: false, why: `only ${n} colourful pixels`, sectors }
  const share = (i) => sectors[i] / n
  const covered = sectors.filter((c) => c / n >= 0.03).length
  const blue = share(7) + share(8)
  const green = share(3) + share(4)
  const red = share(0) + share(11)
  const corr = (k) => {
    const m = pts.length
    if (m < 20) return 0
    const mk = pts.reduce((a, p) => a + p[k], 0) / m
    const mt = pts.reduce((a, p) => a + p.t, 0) / m
    let sxy = 0
    let sxx = 0
    let syy = 0
    for (const p of pts) {
      sxy += (p[k] - mk) * (p.t - mt)
      sxx += (p[k] - mk) ** 2
      syy += (p.t - mt) ** 2
    }
    return sxx && syy ? sxy / Math.sqrt(sxx * syy) : 0
  }
  const along = Math.max(Math.abs(corr('y')), Math.abs(corr('x')))
  const ramp = covered >= 5 && blue >= 0.03 && green >= 0.03 && red >= 0.03 && along >= 0.5
  return { ramp, covered, along: Math.round(along * 100) / 100, sectors }
}

/** A synthetic height ramp (for the detector's own self-test): a block whose colour runs blue at the bottom to red at the top. */
export function syntheticRamp(w = 120, h = 120) {
  const data = []
  for (let y = 0; y < h; y++)
    for (let x = 0; x < w; x++) {
      const inside = x > w * 0.2 && x < w * 0.8 && y > h * 0.1 && y < h * 0.9
      if (!inside) {
        data.push(30, 32, 36, 255)
        continue
      }
      const hue = 240 * ((y - h * 0.1) / (h * 0.8)) // top red (0) ... bottom blue (240)
      const c = (n) => {
        const k = (n + hue / 60) % 6
        return Math.round(255 * (1 - Math.max(0, Math.min(k, 4 - k, 1))))
      }
      data.push(c(5), c(3), c(1), 255)
    }
  return { w, h, data }
}

/** Distinct brightness levels (0..255): a photograph is continuous-tone and uses well over a hundred, a line drawing or a
 *  flat icon a handful (its ink, its paper and their anti-aliased edge). Colour count would mislead: product photos of
 *  grey printers on white have few hues. */
export function richness(px) {
  const seen = new Set()
  for (let i = 0; i < px.data.length; i += 4) seen.add(Math.round(0.299 * px.data[i] + 0.587 * px.data[i + 1] + 0.114 * px.data[i + 2]))
  return seen.size
}

/** The share of non-background pixels that are a given hue family, plus how grey the object is. Background = the corner colour. */
export function objectColours(px) {
  const bg = px.data.slice(0, 3)
  let obj = 0
  let orange = 0
  let grey = 0
  let minx = px.w
  let miny = px.h
  let maxx = -1
  let maxy = -1
  for (let y = 0; y < px.h; y++)
    for (let x = 0; x < px.w; x++) {
      const i = (y * px.w + x) * 4
      const [r, g, b] = [px.data[i], px.data[i + 1], px.data[i + 2]]
      if (Math.abs(r - bg[0]) + Math.abs(g - bg[1]) + Math.abs(b - bg[2]) < 40) continue
      obj++
      const { h, s } = hsv(r, g, b)
      if (s >= 0.35 && (h <= 30 || h >= 345)) orange++
      if (s < 0.15) grey++
      minx = Math.min(minx, x)
      miny = Math.min(miny, y)
      maxx = Math.max(maxx, x)
      maxy = Math.max(maxy, y)
    }
  const box = maxx >= 0 ? (maxx - minx + 1) * (maxy - miny + 1) : 0
  return { obj, orange, grey, fill: box ? obj / box : 0, aspect: box ? (maxx - minx + 1) / (maxy - miny + 1) : 0, share: obj / (px.w * px.h) }
}
