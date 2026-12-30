// The 3D viewer on the Mac, against the made-up workshop (docs/ACTIONS.md, ## Mac, rows proved by SweepMacViewer, and the user's rows
// naming it). Each row is claimed with covers(...) only after the assertions that prove it.
//
// WebGL is real here (headless Chrome draws with ANGLE on Metal), so what the viewer DRAWS is measured from the pixels of
// the canvas: the two part colours of the dragon, the plate, the red rim of a too-big model, and that dragging, the wheel and
// Reset view move the camera. Nothing here slices.
import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { inflateSync } from 'node:zlib'
import { sweep } from './lib.mjs'
import { body, choose, drag, hub, sleep, wheel } from './sweepHub.mjs'

const DIALOG = '[role=dialog]'
// A printer's card wherever the Printers screen put it (printing, the lead needs-you card, a needs-you card).
const cardLink = (id) => ['printing', 'lead', 'need'].map((k) => `[data-testid="${k}-${id}"] .rd-cardlink`).join(', ')

// ------------------------------------------------------------------------------------------------ pixels
/** Decode a PNG (8-bit RGB/RGBA, as Chrome writes them) into {w, h, px: Uint8Array RGBA}. */
function decodePng(buf) {
  let p = 8, w = 0, h = 0, type = 0
  const idat = []
  while (p < buf.length) {
    const len = buf.readUInt32BE(p), kind = buf.toString('ascii', p + 4, p + 8), data = buf.subarray(p + 8, p + 8 + len)
    if (kind === 'IHDR') { w = data.readUInt32BE(0); h = data.readUInt32BE(4); type = data[9] }
    if (kind === 'IDAT') idat.push(data)
    p += 12 + len
  }
  const bpp = type === 6 ? 4 : 3
  const raw = inflateSync(Buffer.concat(idat))
  const out = new Uint8Array(w * h * 4)
  const stride = w * bpp
  let prev = new Uint8Array(stride)
  for (let y = 0; y < h; y++) {
    const f = raw[y * (stride + 1)]
    const line = raw.subarray(y * (stride + 1) + 1, (y + 1) * (stride + 1))
    const cur = new Uint8Array(stride)
    for (let i = 0; i < stride; i++) {
      const a = i >= bpp ? cur[i - bpp] : 0, b = prev[i], c = i >= bpp ? prev[i - bpp] : 0
      const pa = Math.abs(b - c), pb = Math.abs(a - c), pc = Math.abs(a + b - 2 * c)
      const pred = f === 0 ? 0 : f === 1 ? a : f === 2 ? b : f === 3 ? (a + b) >> 1 : pa <= pb && pa <= pc ? a : pb <= pc ? b : c
      cur[i] = (line[i] + pred) & 255
    }
    for (let x = 0; x < w; x++) {
      const o = (y * w + x) * 4
      out[o] = cur[x * bpp]; out[o + 1] = cur[x * bpp + 1]; out[o + 2] = cur[x * bpp + 2]; out[o + 3] = bpp === 4 ? cur[x * bpp + 3] : 255
    }
    prev = cur
  }
  return { w, h, px: out }
}

/** The canvas's pixels as drawn now (a screenshot of its box at 1x). */
async function canvasPixels(s, sel = '[data-testid="viewer-canvas"]') {
  const r = await s.eval(`(() => { const e = document.querySelector('${sel}'); const b = e.getBoundingClientRect(); return { x: b.left, y: b.top, width: b.width, height: b.height } })()`)
  const { data } = await s.cdp.send('Page.captureScreenshot', { format: 'png', clip: { ...r, scale: 1 } })
  return decodePng(Buffer.from(data, 'base64'))
}
/** Share of pixels that look like the colour (r, g, b), allowing for lighting: same hue family, saturated. */
function share(img, test) {
  let n = 0
  for (let i = 0; i < img.px.length; i += 4) if (test(img.px[i], img.px[i + 1], img.px[i + 2])) n++
  return n / (img.w * img.h)
}
const greenish = (r, g, b) => g > 60 && g > r * 1.5 && g > b * 1.5
const reddish = (r, g, b) => r > 90 && r > g * 2 && r > b * 2
/** Fraction of pixels that differ between two pictures of the same size. */
function differ(a, b) {
  let n = 0
  for (let i = 0; i < a.px.length; i += 4)
    if (Math.abs(a.px[i] - b.px[i]) + Math.abs(a.px[i + 1] - b.px[i + 1]) + Math.abs(a.px[i + 2] - b.px[i + 2]) > 30) n++
  return n / (a.w * a.h)
}
const settleDraw = () => sleep(700)
const canvasCentre = (s) => s.center({ testid: 'viewer-canvas' })
/** Choose a plate printer and wait until the viewer has finished switching to it: the picker shows it and is enabled again
 *  (it is disabled while the hub answers), and the fit sentence, if any, belongs to it. Then let the canvas draw. */
async function chooseAndSettle(s, id) {
  await choose(s, { testid: 'viewer-printer' }, id)
  await s.until(async () => s.eval(`(() => { const e = document.querySelector('[data-testid="viewer-printer"]'); return !!e && !e.disabled && e.value === ${JSON.stringify(id)} })()`),
    `the viewer never finished switching to ${id}`, 30000)
  await settleDraw()
}

async function setRange(s, testid, value) {
  const ok = await s.eval(`(() => { const e = document.querySelector('[data-testid="${testid}"]'); if (!e) return false;
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, '${value}');
    e.dispatchEvent(new Event('input', { bubbles: true })); e.dispatchEvent(new Event('change', { bubbles: true })); return true })()`)
  s.check(ok, `no slider ${testid}`)
}
const rangeValue = (s, testid) => s.eval(`Number(document.querySelector('[data-testid="${testid}"]').value)`)

async function openDragonPage(s) {
  await s.click({ testid: 'nav-make' })
  if (await s.count({ testid: 'make-back' })) await s.click({ testid: 'make-back' })
  if (await s.count({ testid: 'mp-back' })) await s.click({ testid: 'mp-back' })
  await s.waitFor({ text: 'Borealis dragon' }, { timeout: 20000 })
  await s.click({ text: 'Borealis dragon' })
  await s.waitFor({ testid: 'model-page' })
  await s.settle()
}

/** The layer view is open and drawn for a G-code: rail, readout and a coloured canvas. */
async function layersOpen(s, where) {
  await s.waitFor({ testid: 'viewer-layer-slider' }, { timeout: 60000 })
  const n = await s.eval(`Number(document.querySelector('[data-testid="viewer-layer-slider"]').max)`)
  s.check(n > 1, `${where}: the layer view has ${n} layers`)
  await settleDraw()
  const img = await canvasPixels(s)
  s.check(share(img, (r, g, b) => Math.max(r, g, b) - Math.min(r, g, b) > 40) > 0.002, `${where}: the layer view drew nothing coloured`)
  return n
}
/** If this viewer has Layers and Model tabs, switch to Model and back; true when it did. */
async function tryTabs(s) {
  if (!(await s.count({ testid: 'viewer-tab-model' }))) return false
  await s.click({ testid: 'viewer-tab-model' })
  await s.until(async () => (await s.count({ testid: 'viewer-layer-slider' })) === 0, 'the Model tab still shows the layer rail')
  await s.waitFor({ testid: 'viewer-canvas' })
  await s.click({ testid: 'viewer-tab-layers' })
  await s.waitFor({ testid: 'viewer-layer-slider' }, { timeout: 60000 })
  return true
}
async function closeViewer(s) {
  await s.click({ testid: 'viewer-close' })
  await s.waitFor({ testid: 'viewer-canvas' }, { gone: true })
}

await sweep(import.meta.url, async (s) => {
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })

  // ======================================================= open from a model: the parts in their colours, true-scale plate
  await openDragonPage(s)
  await s.click({ testid: 'mp-view-3d' })
  await s.waitFor({ testid: 'viewer-canvas' })
  await s.waitFor({ testid: 'viewer-parts' })
  // Escape closes it and the model page is where he was; View in 3D opens it again.
  await s.key('Escape')
  await s.waitFor({ testid: 'viewer-canvas' }, { gone: true })
  await s.waitFor({ testid: 'model-page' })
  await s.click({ testid: 'mp-view-3d' })
  await s.waitFor({ testid: 'viewer-parts' })
  let t = await s.text({ css: DIALOG })
  s.check(/Borealis dragon/.test(t) && /Size 120 × 80 × 90 mm/.test(t), 'the viewer does not name the model and its size')
  s.check(/Part 1 \(#2E7D32\)/.test(t) && /Part 2 \(#C62828\)/.test(t), 'the parts legend does not list both parts with their colours')
  s.check((await s.count({ testid: 'viewer-tab-layers' })) === 0, 'a 3MF offers a Layers tab (only G-code has layers)')
  await settleDraw()
  const first = await canvasPixels(s)
  s.check(share(first, greenish) > 0.002 && share(first, reddish) > 0.002,
    `the 3MF is not drawn in its two colours (green ${share(first, greenish).toFixed(4)}, red ${share(first, reddish).toFixed(4)})`)
  await s.shot('viewer-dragon-colours')

  // The plate for a chosen printer, true scale, from Orca's own profile.
  await choose(s, { testid: 'viewer-printer' }, 'bambu-a1')
  await s.waitForText('Bed 256 × 256 mm')
  await choose(s, { testid: 'viewer-printer' }, 'sv08-max')
  await s.waitForText(/Bed 50\d × 50\d mm|Bed 500 × 500 mm/)
  await settleDraw()
  const maxPlate = await canvasPixels(s)
  await choose(s, { testid: 'viewer-printer' }, 'bambu-a1')
  await s.waitForText('Bed 256 × 256 mm')
  await settleDraw()
  const a1Plate = await canvasPixels(s)
  s.check(differ(maxPlate, a1Plate) > 0.03, 'changing the printer did not redraw the plate')
  await s.shot('viewer-plate-a1')

  // Orbit (drag), zoom (wheel), Reset view.
  const c = await canvasCentre(s)
  await drag(s, c, { x: c.x + 220, y: c.y + 60 })
  await settleDraw()
  const turned = await canvasPixels(s)
  s.check(differ(a1Plate, turned) > 0.05, 'dragging the canvas did not turn the view')
  await wheel(s, c, -600)
  await settleDraw()
  const zoomed = await canvasPixels(s)
  s.check(differ(turned, zoomed) > 0.05, 'the wheel did not zoom')
  await s.shot('viewer-turned-zoomed')
  await s.click({ testid: 'viewer-reset' })
  await settleDraw()
  const reset = await canvasPixels(s)
  s.check(differ(reset, a1Plate) < 0.02, `Reset view did not return to the standard view (${differ(reset, a1Plate).toFixed(3)} differ)`)

  // ======================================================= copies bar: step, fill, size, offer
  const count = () => s.text({ testid: 'viewer-copies-count' })
  s.check(/^1 copy/.test(await count()), `copies start at "${await count()}"`)
  await s.click({ label: 'One copy more' })
  await s.until(async () => /^2 copies/.test(await count()), 'One copy more did not make 2')
  await s.until(async () => (await s.count({ testid: 'viewer-copies' })) > 0 || (await s.count({ testid: 'viewer-copies-note' })) > 0, 'two copies were never laid out on the plate')
  await settleDraw()
  const two = await canvasPixels(s)
  s.check(differ(two, reset) > 0.05, 'two copies did not redraw the plate')
  s.check(/Borealis dragon ×2/.test(await s.text({ css: DIALOG })), 'the viewer heading does not say ×2')
  await s.waitForText(/2 copies on Bambu A1's 256 x 256 mm bed/)
  // The dragon is 120 x 80 and 90 mm tall, taller than its narrow side, so the two stand their own height apart: one that
  // comes loose cannot reach the other. 80 + 90 + 80 = 250 mm.
  await s.waitForText(/with 90 mm between them, so one that falls over cannot reach the next/)
  s.check(/Size 120 × 250 × 90 mm/.test(await s.text({ css: DIALOG })), `the two copies do not stand 90 mm apart (120 × 250 mm): "${(await s.text({ css: DIALOG })).match(/Size [^\n]*/)?.[0]}"`)
  await s.shot('viewer-two-copies')
  await s.click({ label: 'One copy fewer' })
  await s.until(async () => /^1 copy/.test(await count()), 'One copy fewer did not go back to 1')
  await s.click({ testid: 'viewer-fill' })
  await s.until(async () => Number((await count()).match(/\d+/)?.[0]) > 2, 'Fill the plate did not fill it with more than two')
  const filled = Number((await count()).match(/\d+/)[0])
  await s.shot('viewer-fill')
  await s.click({ label: 'Bigger' })
  await s.until(async () => (await s.text({ testid: 'viewer-size' })) === '110%', 'Bigger did not make it 110%')
  await s.waitForText('132 × 88 × 99 mm')
  await s.until(async () => !/Laying out/.test(await s.text({ testid: 'viewer-copies-bar' })), 'the 110% plate never finished laying out', 30000)
  s.check(Number((await count()).match(/\d+/)?.[0]) === filled, `a size change threw away his ${filled} copies: "${await count()}"`)
  await s.click({ label: 'Smaller' })
  await s.click({ label: 'Smaller' })
  await s.until(async () => (await s.text({ testid: 'viewer-size' })) === '90%', 'Smaller did not make it 90%')
  await s.until(async () => (await s.count({ testid: 'viewer-copies-offer' })) > 0 || Number((await count()).match(/\d+/)?.[0]) >= filled, 'a smaller size neither fits more nor offers more')
  if (await s.count({ testid: 'viewer-copies-offer' })) {
    const offer = await s.text({ testid: 'viewer-copies-offer' })
    await s.click({ testid: 'viewer-copies-offer' })
    await s.until(async () => (await count()).includes(offer.match(/\d+/)[0]), `using the offer (${offer}) did not set the count`)
  }
  await s.shot('viewer-size-offer')
  await s.click({ testid: 'viewer-size-reset' })
  await s.until(async () => (await s.text({ testid: 'viewer-size' })) === '100%', 'Original size did not return to 100%')
  // Back to one copy: the viewer shows the model itself again.
  while (!/^1 copy/.test(await count())) await s.click({ label: 'One copy fewer' })
  await s.waitForText(/^Borealis dragon$/m)
  await s.until(async () => !/Laying out/.test(await s.text({ testid: 'viewer-copies-bar' })), 'one copy never laid out', 30000)
  await s.settle()
  await s.waitFor({ testid: 'viewer-parts' })
  await s.until(async () => /Size 120 × 80 × 90 mm/.test(await s.text({ css: DIALOG })), 'the viewer did not return to the one model')
  await s.settle()
  await settleDraw()
  s.covers('mac.viewer.copies')

  // ======================================================= colours: open, a row, a swatch, Reset, Confirm, Close
  await s.click({ testid: 'viewer-colours' })
  await s.waitFor({ testid: 'viewer-colour-panel' })
  await s.click({ testid: 'viewer-colour-row-0' })
  await s.click({ css: '[data-testid="viewer-colour-palette"] [aria-label^="Blue"]' })
  await settleDraw()
  const blue = await canvasPixels(s)
  const bluish = (r, g, b) => b > 90 && b > r * 1.5 && b > g * 1.1
  s.check(share(blue, bluish) > 0.002, 'choosing Blue for part 1 did not draw it blue')
  s.check(share(blue, greenish) < share(reset, greenish) / 3, 'part 1 is still drawn green after choosing Blue')
  await s.shot('viewer-colour-blue')
  await s.click({ testid: 'viewer-colour-reset' })
  await settleDraw()
  s.check(share(await canvasPixels(s), greenish) > 0.002, 'Reset did not put the file colour back')
  await s.click({ testid: 'viewer-colour-row-1' })
  await s.click({ css: '[data-testid="viewer-colour-palette"] [aria-label^="Yellow"]' })
  await s.click({ testid: 'viewer-colour-confirm' })
  await s.click({ testid: 'viewer-colour-close' }).catch(() => {})
  await s.waitFor({ testid: 'viewer-colour-panel' }, { gone: true })
  await settleDraw()
  const yellowish = (r, g, b) => r > 120 && g > 100 && b < r * 0.6
  s.check(share(await canvasPixels(s), yellowish) > 0.002, 'the confirmed Yellow for part 2 is not kept after Close')
  await s.shot('viewer-colour-confirmed')

  // Tools: the slicer opens on this model, CAD look opens the model in Models, New design opens Make.
  await s.click({ testid: 'viewer-tools-slicer' })
  await s.waitFor({ testid: 'slice-setup' })
  s.check((await s.count({ testid: 'slice-button' })) === 1, 'the slicer tool did not open the slicer')
  await s.click({ testid: 'viewer-tools-slicer' })
  await s.waitFor({ testid: 'slice-setup' }, { gone: true })
  await s.click({ testid: 'viewer-tools-cad' })
  await s.waitFor({ testid: 'viewer-cad-look' })
  await s.shot('viewer-cad-tools')
  await s.click({ testid: 'viewer-cad-look' })
  await s.waitFor({ testid: 'viewer-canvas' }, { gone: true })
  // Models marks the model he was looking at and waits for his click (reading a model is heavy work on the hub's Mac).
  await s.waitForText('The model you were looking at is marked in the list. Choose it to look inside and change it.')
  await s.click({ css: '[data-testid^="model-m-"][aria-current="true"]' })
  await s.waitFor({ testid: 'model-measure-open' }, { timeout: 60000 })
  await s.waitForText('120.0 × 80.0 × 90.0 mm')
  s.check(/Parts\s*2/.test(await body(s)), 'looking inside the dragon does not show its two parts')
  await s.shot('cad-look-models')
  s.covers('mac.viewer.colours')

  // ======================================================= measure (Models): two points, snap, distance
  await s.click({ testid: 'model-measure-open' })
  await s.waitFor({ testid: 'measure-panel' })
  await s.waitFor({ testid: 'measure-note' }, { timeout: 30000 })
  await s.until(async () => (await s.count({ css: '[data-testid="measure-panel"] canvas' })) > 0, 'the measure panel drew no model')
  await settleDraw()
  const startNote = await s.text({ testid: 'measure-note' })
  const mc = await s.eval(`(() => { const b = document.querySelector('[data-testid="measure-panel"] [data-testid="viewer-canvas"]').getBoundingClientRect(); return { x: b.left + b.width / 2, y: b.top + b.height / 2, w: b.width, h: b.height } })()`)
  const tap = async (x, y) => {
    for (const type of ['mouseMoved', 'mousePressed', 'mouseReleased'])
      await s.cdp.send('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: type === 'mouseMoved' ? 0 : 1 })
  }
  await tap(mc.x - mc.w * 0.04, mc.y)
  await s.until(async () => (await s.count({ testid: 'measure-note' })) === 0 || (await s.text({ testid: 'measure-note' })) !== startNote, 'the first click on the model picked no point')
  await tap(mc.x + mc.w * 0.04, mc.y + mc.h * 0.03)
  await s.waitFor({ testid: 'measure-distance' }, { timeout: 20000 })
  const dist = await s.text({ testid: 'measure-distance' })
  s.check(/\d+(\.\d+)?\s*mm/.test(dist), `the measure shows no distance: "${dist}"`)
  const snapBefore = await s.eval(`document.querySelector('[data-testid="measure-snap"]').checked`)
  await s.click({ testid: 'measure-snap' })
  await s.until(async () => (await s.eval(`document.querySelector('[data-testid="measure-snap"]').checked`)) !== snapBefore, 'Snap did not toggle')
  await s.shot('measure')
  await s.click({ testid: 'model-measure-open' })
  await s.waitFor({ testid: 'measure-panel' }, { gone: true })

  // Size table (the model page): printers, sweet spot, rows, Prepare uses one, Close.
  await openDragonPage(s)
  await s.click({ testid: 'mp-size' })
  await s.waitFor({ testid: 'size-table' })
  await choose(s, { testid: 'size-printer' }, (await s.eval(`[...document.querySelector('[data-testid="size-printer"]').options].find((o) => /A1/.test(o.text)).value`)))
  await s.until(async () => (await s.count({ css: '[data-testid^="size-row-"]' })) >= 5, 'the size table for the A1 lists fewer than five sizes', 60000)
  const sweet = await s.eval(`[...document.querySelectorAll('[data-testid^="size-sweet-"]')].map((e) => e.dataset.testid)`)
  s.check(sweet.length >= 1, 'the size table shows no sweet spot')
  await s.click({ testid: sweet[0] })
  await s.waitFor({ testid: 'size-prepare' })
  const prep = await s.text({ testid: 'size-prepare' })
  s.check(/Prepare \d+ at \d+%/.test(prep), `the size table's Prepare does not say how many at what size: "${prep}"`)
  await s.shot('size-table')
  await s.click({ testid: 'size-prepare' })
  await s.until(async () => (await s.count({ testid: 'size-table' })) === 0 || (await s.count({ testid: 'size-prepare-error' })) > 0, 'Prepare from the size table did nothing')
  s.check((await s.count({ testid: 'size-prepare-error' })) === 0, `Prepare from the size table failed: ${await body(s)}`)
  await s.shot('size-prepared')
  s.covers('mac.viewer.measure')

  // ======================================================= lay flat (model page): pick a face, Go, Close
  await openDragonPage(s)
  await s.click({ testid: 'mp-lay-flat' })
  await s.waitFor({ testid: 'lay-flat' })
  s.check(await s.eval(`document.querySelector('[data-testid="lay-flat-go"]').disabled`), 'Lay this face flat is enabled before a face is picked')
  await s.until(async () => (await s.count({ css: '[data-testid="lay-flat"] canvas' })) > 0, 'Lay flat drew no model')
  await s.settle()
  await settleDraw()
  const lf = await s.center({ css: '[data-testid="lay-flat"] [data-testid="viewer-canvas"]' })
  let picked = false
  for (const [dx, dy] of [[0, 0], [0, -30], [-30, 10], [30, 10]]) {
    await tap(lf.x + dx, lf.y + dy)
    await sleep(500)
    if (!(await s.eval(`document.querySelector('[data-testid="lay-flat-go"]').disabled`))) { picked = true; break }
  }
  s.check(picked, 'clicking the model picked no face')
  await s.shot('lay-flat-picked')
  await s.click({ testid: 'lay-flat-go' })
  await s.until(async () => /flat|laid|turned|already/i.test(await s.text({ testid: 'lay-flat' })), 'Lay this face flat said nothing')
  s.check(!/error|could not/i.test(await s.text({ testid: 'lay-flat' })) || /already/i.test(await s.text({ testid: 'lay-flat' })), `lay flat failed: ${await s.text({ testid: 'lay-flat' })}`)
  await s.shot('lay-flat-done')
  await s.click({ testid: 'lay-flat-close' })
  await s.waitFor({ testid: 'lay-flat' }, { gone: true })
  s.covers('mac.viewer.lay-flat')

  // ======================================================= too big: a 300 mm part is red-rimmed on the A1, not on the Max
  // Test SETUP: a 300 x 40 x 20 mm bar dropped into his PrinterPilot folder (the workshop is reseeded before every script).
  const folder = join(s.workshopOut, 'hub', 'folder')
  writeFileSync(join(folder, 'Shelf_bracket_300mm.stl'), barStl(300, 40, 20))
  await s.click({ testid: 'mp-back' })
  await s.click({ testid: 'make-files' })
  await s.waitFor({ text: 'Shelf_bracket_300mm.stl' }, { timeout: 20000 })
  await s.click({ text: 'Shelf_bracket_300mm.stl' })
  await s.click({ testid: 'file-open-viewer' })
  await s.waitFor({ testid: 'viewer-canvas' })
  // Wait for the switch itself to finish (the picker is disabled while "Changing printer…" and the plate's answer comes from
  // the hub), not a fixed 700 ms: the bracket opens on the printer the viewer remembered, and under CI load (8 on 12 cores,
  // run 49337795904) the canvas was read while the previous printer's red rim was still drawn.
  await chooseAndSettle(s, 'sv08-max')
  const fitsMax = await canvasPixels(s)
  const rim = (r, g, b) => r > 200 && g < 80 && b < 80
  s.check(share(fitsMax, rim) < 0.0005, 'a part that fits the SV08 Max is drawn with a red rim')
  await chooseAndSettle(s, 'bambu-a1')
  await s.waitFor({ testid: 'viewer-fit' })
  const tooBig = await canvasPixels(s)
  s.check(share(tooBig, rim) > 0.001, `a 300 mm part on the A1's 256 mm bed has no red rim (${share(tooBig, rim).toFixed(5)})`)
  s.check(await s.eval(`document.querySelector('[data-testid="viewer-fit"]').classList.contains('bad-text')`), 'the too-big sentence is not marked as a problem')
  await s.shot('too-big-red-rim')
  s.covers('user.view.3d-plate-colours')
  await closeViewer(s)
  await s.click({ text: 'Close' }) // the bracket's file sheet
  await s.waitFor({ testid: 'file-open-viewer' }, { gone: true })

  // ======================================================= layers: a Library G-code, then every control on the rail
  if (!(await s.count({ text: 'Newt_four_colour_U1_6h12m.gcode' }))) {
    await s.click({ testid: 'nav-make' })
    if (await s.count({ testid: 'make-back' })) await s.click({ testid: 'make-back' })
    await s.click({ testid: 'make-files' })
  }
  await s.click({ text: 'Newt_four_colour_U1_6h12m.gcode' })
  await s.click({ testid: 'file-open-viewer' })
  const layers = await layersOpen(s, 'a Library G-code')
  let tabsSeen = await tryTabs(s)
  await s.shot('layers-library-gcode')
  const top = () => s.text({ testid: 'viewer-rail-top' })
  const before = await top()
  await setRange(s, 'viewer-layer-slider', Math.max(2, Math.floor(layers / 2)))
  await s.until(async () => (await top()) !== before, 'moving the top handle did not change the layer shown')
  const halfway = await canvasPixels(s)
  await s.click({ label: 'One layer down' })
  await s.until(async () => (await rangeValue(s, 'viewer-layer-slider')) === Math.max(2, Math.floor(layers / 2)) - 1, 'One layer down did not step')
  await s.click({ label: 'One layer up' })
  await s.until(async () => (await rangeValue(s, 'viewer-layer-slider')) === Math.max(2, Math.floor(layers / 2)), 'One layer up did not step')
  await setRange(s, 'viewer-layer-low', 2)
  await s.until(async () => (await rangeValue(s, 'viewer-layer-low')) === 2, 'the low handle did not move')
  await s.settle()
  const only = () => s.eval(`document.querySelector('[data-testid="viewer-layer-only"]').checked`)
  await s.click({ testid: 'viewer-layer-only' })
  await s.until(only, 'This layer only did not tick', 5000).catch(async () => s.click({ testid: 'viewer-layer-only' }))
  await s.until(only, 'This layer only did not tick')
  await s.until(() => s.eval(`document.querySelector('[data-testid="viewer-layer-low"]').disabled`), 'This layer only did not lock the low handle')
  await settleDraw()
  s.check(differ(halfway, await canvasPixels(s)) > 0.01, 'This layer only did not change the picture')
  await s.click({ testid: 'viewer-layer-only' })
  await s.type({ label: 'Go to layer' }, '3')
  await s.key('Enter')
  await s.until(async () => (await rangeValue(s, 'viewer-layer-slider')) === 3, 'Go to layer 3 did not go to layer 3')
  await setRange(s, 'viewer-layer-slider', layers)
  await s.shot('layers-rail')
  // Colour scheme, travel and a legend row isolating one colour.
  const schemes = await s.eval(`[...document.querySelectorAll('[data-testid="viewer-scheme-picker"] button, select[data-testid="viewer-scheme-picker"] option')].map((e) => e.textContent.trim())`)
  s.check(schemes.length >= 2, `fewer than two colour schemes: ${schemes}`)
  const look1 = await canvasPixels(s)
  if (await s.count({ css: '[data-testid="viewer-scheme-picker"] button' })) await s.click({ css: '[data-testid="viewer-scheme-picker"] button', index: 1 })
  else await choose(s, { testid: 'viewer-scheme-picker' }, await s.eval(`document.querySelector('select[data-testid="viewer-scheme-picker"]').options[1].value`))
  await settleDraw()
  s.check(differ(look1, await canvasPixels(s)) > 0.005, 'changing the colour scheme did not recolour the layers')
  if (await s.count({ text: 'Show travel moves' })) await s.click({ text: 'Show travel moves' })
  const legend = await s.eval(`[...document.querySelectorAll('button[data-testid^="viewer-legend-"]')].map((e) => e.dataset.testid)`)
  s.check(legend.length >= 1, 'no legend row to isolate a colour')
  const look2 = await canvasPixels(s)
  await s.click({ testid: legend[0] })
  await settleDraw()
  s.check(differ(look2, await canvasPixels(s)) > 0.003, 'isolating a legend row did not change the picture')
  await s.shot('layers-scheme-legend')
  await closeViewer(s)

  await s.click({ text: 'Close' }) // the G-code's file sheet
  await s.waitFor({ testid: 'file-open-viewer' }, { gone: true })

  // Live: the layer view of a printing printer's own file follows the print.
  await s.click({ testid: 'nav-printers' })
  let live = null
  for (const id of ['snapmaker-u1', 'sv08-max']) {
    await s.waitFor({ testid: 'printers-home' })
    await s.click({ css: cardLink(id) })
    await s.waitFor({ testid: 'printer-page' })
    await s.settle()
    await s.until(async () => (await s.count({ testid: 'live-layers-row' })) > 0, `no live layers row on ${id}`)
    await s.until(async () => (await s.count({ testid: 'live-layers-coming' })) === 0 || (await s.count({ text: 'See the layers' })) > 0, `${id}: live layers never ready`, 30000).catch(() => {})
    if (await s.count({ css: '[data-testid="live-layers-row"] button' })) { live = id; break }
    await s.click({ testid: 'back-to-printers' })
  }
  s.check(live, 'neither printing printer offers its live layers (the hub keeps none of their files)')
  await s.click({ css: '[data-testid="live-layers-row"] button' })
  await layersOpen(s, `${live}'s live print`)
  await s.waitFor({ testid: 'layers-live' })
  if (await s.count({ testid: 'layers-follow' })) await s.click({ testid: 'layers-follow' })
  await s.waitFor({ testid: 'layers-live-sentence' })
  const liveLayer = (await s.text({ testid: 'layers-live-sentence' })).match(/layer (\d+)/i)?.[1]
  s.check(liveLayer, `the live sentence names no layer: "${await s.text({ testid: 'layers-live-sentence' })}"`)
  await s.until(async () => Math.abs((await rangeValue(s, 'viewer-layer-slider')) - Number(liveLayer)) <= 1, 'Follow the print did not put the rail on the printing layer')
  await s.shot('layers-follow-live')
  await closeViewer(s)
  s.covers('mac.viewer.layers')

  // ======================================================= layers anywhere: queue job, history print, printer file
  await s.click({ testid: 'nav-jobs' })
  await s.click({ testid: 'jobs-manage' })
  await s.click({ css: '[data-testid^="queue-open-viewer-"]' })
  await layersOpen(s, 'a queued job')
  tabsSeen = (await tryTabs(s)) || tabsSeen
  await s.shot('layers-queue-job')
  await closeViewer(s)
  await s.click({ testid: 'jobs-back' })
  let hist = false
  for (const key of await s.eval(`[...document.querySelectorAll('[data-testid^="jobs-history-"]')].map((e) => e.dataset.testid)`)) {
    await s.click({ testid: key })
    await s.settle()
    await s.until(async () => (await s.count({ testid: 'print-layers' })) + (await s.count({ testid: 'print-layers-coming' })) > 0, `${key}: no layers line`).catch(() => {})
    if (await s.count({ testid: 'print-layers' })) { hist = key; break }
  }
  s.check(hist, 'no finished print in History offers See the layers')
  await s.click({ testid: 'print-layers' })
  await layersOpen(s, 'a history print')
  tabsSeen = (await tryTabs(s)) || tabsSeen
  await s.shot('layers-history-print')
  await closeViewer(s)
  // A G-code he kept beside its model (Test SETUP: Corkscrew_tree.gcode next to Corkscrew_tree.3mf in his folder) opens with
  // Layers and Model tabs: the Model tab draws the Library model, Layers comes back.
  writeFileSync(join(s.workshopOut, 'hub', 'folder', 'Corkscrew_tree.gcode'), readFileSync(join(s.workshopOut, 'hub', 'folder', 'Spring_newt_print_in_place_SV08Max.gcode')))
  await s.click({ testid: 'nav-make' })
  if (await s.count({ testid: 'make-back' })) await s.click({ testid: 'make-back' })
  await s.click({ testid: 'make-files' })
  await s.click({ text: 'Corkscrew_tree.gcode' })
  await s.click({ testid: 'file-open-viewer' })
  await layersOpen(s, 'a G-code kept beside its model')
  tabsSeen = (await tryTabs(s)) || tabsSeen
  await s.shot('layers-and-model-tabs')
  await closeViewer(s)
  await s.click({ text: 'Close' }) // its file sheet
  await s.waitFor({ testid: 'file-open-viewer' }, { gone: true })
  await s.click({ testid: 'nav-printers' })
  await s.waitFor({ testid: 'printers-home' })
  await s.click({ css: cardLink('snapmaker-u1') })
  await s.waitFor({ testid: 'printer-page' })
  // The printer page is still filling in when it first appears: its Control section grows as its reads arrive and pushes the More
  // rows down ~87 px. Pressing before that ends hit the page background (runs 49326441975, 49377705734; reproduced locally with
  // the press target logged: `rd-body`, not `more-files`). So wait for the row to stop moving, then press it.
  await s.waitStill({ testid: 'more-files' })
  await s.clickStill({ testid: 'more-files' })
  await s.waitFor({ css: '[data-testid^="printer-file-"]' }, { timeout: 20000 })
  await s.click({ text: 'Layers', index: 0 }) // the first file's own Layers button in the printer's file list
  await layersOpen(s, "a printer's own file")
  tabsSeen = (await tryTabs(s)) || tabsSeen
  await s.shot('layers-printer-file')
  await closeViewer(s)
  s.covers('user.view.layers-on-any-gcode')

  // A G-code whose model is known offers Layers and Model tabs that switch views (a G-code with no model has no tabs).
  s.check(tabsSeen, 'no G-code anywhere offered the Layers and Model tabs')
  s.covers('mac.viewer.open')
})

/** A closed box w x d x h mm as a binary STL. */
function barStl(w, d, h) {
  const v = [[0, 0, 0], [w, 0, 0], [w, d, 0], [0, d, 0], [0, 0, h], [w, 0, h], [w, d, h], [0, d, h]]
  const f = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]]
  const b = Buffer.alloc(84 + f.length * 50)
  b.write('PrinterPilot sweep shelf bracket', 0)
  b.writeUInt32LE(f.length, 80)
  f.forEach((tri, k) => tri.forEach((vi, n) => v[vi].forEach((c, m) => b.writeFloatLE(c, 84 + k * 50 + 12 + n * 12 + m * 4))))
  return b
}
