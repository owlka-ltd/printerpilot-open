// Small helpers shared by the Make, Sites and Design sweeps: the hub's own answer (read with the workshop's token), the
// made-up sites' call log, what the hub started (spawned.jsonl), and the two gestures lib.mjs has no verb for.
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const lines = (p) => (existsSync(p) ? readFileSync(p, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l)) : [])

/** GET (or POST) the workshop hub directly, as the app's hub sees it: the check behind "it really happened". */
export async function hub(s, path, { method = 'GET', body } = {}) {
  const addr = readFileSync(join(s.workshopOut, 'hub_address'), 'utf8').trim()
  const token = readFileSync(join(s.workshopOut, 'hub_token'), 'utf8').trim()
  const r = await fetch(`http://${addr}${path}`, {
    method,
    headers: { Authorization: `Bearer ${token}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  })
  const text = await r.text()
  let json = null
  try {
    json = JSON.parse(text)
  } catch {
    json = null
  }
  return { status: r.status, json, text }
}

/** Every request the made-up model sites answered (tools/workshop/fake_model_sites.py): {kind, what}. */
export const siteCalls = (s, since = 0) => lines(join(s.workshopOut, 'site_calls.jsonl')).slice(since)

/** Every program the workshop hub started: {argv, allowed}. A slice is an OrcaSlicer / Bambu Studio run. */
export const spawned = (s, since = 0) => lines(join(s.workshopOut, 'spawned.jsonl')).slice(since)
export const slicerRuns = (s, since = 0) =>
  spawned(s, since).filter((x) => x.argv.some((a) => /OrcaSlicer|BambuStudio|Snapmaker Orca|--slice/i.test(a)))

/**
 * Pick an option of a <select>, as the browser's own drop-down list does once he chooses: the list itself is drawn by
 * macOS, outside the page, so the choice is made on the element and the page's change handler runs exactly as it would.
 */
export async function choose(s, spec, value) {
  await s.waitFor(spec)
  const ok = await s.eval(`(() => { const e = __sw.pick(${JSON.stringify(typeof spec === 'string' ? { text: spec } : spec)});
    if (!e || e.tagName !== 'SELECT') return 'not a select';
    if (![...e.options].some((o) => o.value === ${JSON.stringify(value)})) return 'no option ' + ${JSON.stringify(value)} + ' in ' + [...e.options].map((o) => o.value).join(',');
    const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set; set.call(e, ${JSON.stringify(value)});
    e.dispatchEvent(new Event('change', { bubbles: true })); return 'ok' })()`)
  s.check(ok === 'ok', `could not choose ${value}: ${ok}`)
}

/** The options of a <select>: [{value, text}]. */
export async function options(s, spec) {
  await s.waitFor(spec)
  return s.eval(`[...__sw.pick(${JSON.stringify(spec)}).options].map((o) => ({ value: o.value, text: o.text }))`)
}

/** A real right click (secondary button press and release), which is what opens a context menu. */
export async function rightClick(s, spec) {
  const { x, y } = await s.center(spec)
  for (const type of ['mouseMoved', 'mousePressed', 'mouseReleased'])
    await s.cdp.send('Input.dispatchMouseEvent', { type, x, y, button: 'right', buttons: type === 'mousePressed' ? 2 : 0, clickCount: type === 'mouseMoved' ? 0 : 1 })
}

/** A real drag with the mouse from one point to another, in steps. */
export async function drag(s, from, to, steps = 12) {
  await s.cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: from.x, y: from.y })
  await s.cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: from.x, y: from.y, button: 'left', buttons: 1, clickCount: 1 })
  for (let i = 1; i <= steps; i++) {
    const x = from.x + ((to.x - from.x) * i) / steps
    const y = from.y + ((to.y - from.y) * i) / steps
    await s.cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, button: 'left', buttons: 1 })
    await sleep(16)
  }
  await s.cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: to.x, y: to.y, button: 'left', buttons: 0, clickCount: 1 })
}

/** The wheel, over a point. */
export async function wheel(s, at, deltaY) {
  await s.cdp.send('Input.dispatchMouseEvent', { type: 'mouseWheel', x: at.x, y: at.y, deltaX: 0, deltaY })
}

/** Give a hidden <input type=file> a file from disk, as the Finder dialog does once he picks one (the dialog is macOS's). */
export async function pickFile(s, spec, path) {
  await s.eval('0')
  const { root } = await s.cdp.send('DOM.getDocument', { depth: 0 })
  const css = spec.testid ? `[data-testid="${spec.testid}"]` : spec.css
  const { nodeId } = await s.cdp.send('DOM.querySelector', { nodeId: root.nodeId, selector: css })
  s.check(nodeId, `no file input ${css}`)
  await s.cdp.send('DOM.setFileInputFiles', { nodeId, files: [path] })
}

/** The page's visible text. */
export const body = (s) => s.eval('document.body.innerText')
export { sleep }

/** A closed 20 mm block as a binary STL: a real model file for a test to put somewhere on this Mac. */
export function blockStl(size = 20) {
  const v = [[0, 0, 0], [size, 0, 0], [size, size, 0], [0, size, 0], [0, 0, size], [size, 0, size], [size, size, size], [0, size, size]]
  const f = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]]
  const b = Buffer.alloc(84 + f.length * 50)
  b.write('PrinterPilot sweep block', 0)
  b.writeUInt32LE(f.length, 80)
  f.forEach((tri, k) => {
    const o = 84 + k * 50
    tri.forEach((vi, n) => v[vi].forEach((c, m) => b.writeFloatLE(c, o + 12 + n * 12 + m * 4)))
  })
  return b
}

/** * A design he saved before (a 120 x 60 x 30 mm desk tray), put on the hub the way the workbench's Save puts one there
 * (`POST /v1/cad/designs`). Test SETUP, not a proof: the Make tab draws Shapes, Sketch and Describe as "Later" (the user's
 * redesign), so the design screens are reached through a saved design opened from the Library.
 */
export async function seedDesign(s, name = 'Desk tray') {
  const r = await hub(s, '/v1/cad/designs', {
    method: 'POST',
    body: { part: { schema: 1, name, ops: [{ id: 'base', op: 'tray', size: [120, 60, 30], wall: 2.4, floor: 2.0, corner_radius: 6, at: [0, 0, 0] }] } },
  })
  s.check(r.status === 201, `the hub did not keep the seeded design: ${r.status} ${r.text.slice(0, 200)}`)
  return r.json.design
}
