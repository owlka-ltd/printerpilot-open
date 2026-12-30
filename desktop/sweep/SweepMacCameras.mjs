// The camera screen and every picture on the Mac, against the made-up workshop (docs/ACTIONS.md rows naming
// SweepMacCameras). Each row is claimed with covers(...) only after the assertions that prove it.
//
// The workshop is reseeded with two opt-in scenes (tools/workshop/scenarios.py): `recording:sv08-max` (the hub has 50
// minutes of pictures of the SV08 Max's print, with a pause, an older finished recording that plays, and a second
// "Nozzle camera" that the workshop can kill and bring back) and `orca-file:library` (a G-code with no picture, Orca's
// stock #F2754E colour, a skirt, brim, support and purge line, which the hub draws itself).
//
// Pixel checks (pixels.mjs) decode the real images in the page (canvas getImageData): the colour-ramp detector is
// self-tested on a synthetic height ramp first, so a detector that cannot fire cannot pass the row.
//
// NOT claimed here: none of the rows naming this script are left out.
import { sweep } from './lib.mjs'
import { objectColours, rainbow, richness, syntheticRamp } from './pixels.mjs'

const MAX = 'sv08-max'
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const card = (id) => ['printing', 'lead', 'need', 'ready'].map((k) => `[data-testid="${k}-${id}"]`).join(', ')

async function mouse(s, type, x, y, extra = {}) {
  await s.cdp.send('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: type === 'mouseMoved' ? 0 : 1, ...extra })
}
async function drag(s, x0, y0, x1, y1, steps = 8) {
  await mouse(s, 'mouseMoved', x0, y0, { button: 'none' })
  await mouse(s, 'mousePressed', x0, y0)
  for (let i = 1; i <= steps; i++) await mouse(s, 'mouseMoved', x0 + ((x1 - x0) * i) / steps, y0 + ((y1 - y0) * i) / steps, { buttons: 1 })
  await mouse(s, 'mouseReleased', x1, y1)
}
async function wheel(s, x, y, deltaY) {
  await s.cdp.send('Input.dispatchMouseEvent', { type: 'mouseWheel', x, y, deltaX: 0, deltaY })
}
async function dblclick(s, x, y) {
  await mouse(s, 'mouseMoved', x, y, { button: 'none' })
  for (const c of [1, 2]) {
    await mouse(s, 'mousePressed', x, y, { clickCount: c })
    await mouse(s, 'mouseReleased', x, y, { clickCount: c })
  }
}
/** A click at an element's place WITHOUT scrolling it into view first: the helper's scrollIntoView would scroll the
 *  overflow-hidden picture frame itself, which no person can do. */
async function clickInPlace(s, spec) {
  const p = mid(await s.box(spec))
  for (const type of ['mouseMoved', 'mousePressed', 'mouseReleased']) await mouse(s, type, p.x, p.y, type === 'mouseMoved' ? { button: 'none' } : {})
}
const mid = (b) => ({ x: (b.left + b.right) / 2, y: (b.top + b.bottom) / 2 })
/** Average colour of the visible live picture (to tell two cameras apart). */
const avg = (px) => {
  let r = 0
  let g = 0
  let b = 0
  const n = px.data.length / 4
  for (let i = 0; i < px.data.length; i += 4) (r += px.data[i]), (g += px.data[i + 1]), (b += px.data[i + 2])
  return [r / n, g / n, b / n].map(Math.round)
}

/** Every visible picture img on screen, outside any 3D/Layers viewer: [css index, data-source, testid of its holder]. */
const PICS = `[...document.querySelectorAll('[data-testid="file-picture"] img, [data-testid="rd-photo"] img')]`
async function rainbowCheck(s, where) {
  const n = await s.eval(`${PICS}.filter((i) => __sw.visible(i) && !i.closest('.viewer-canvas')).length`)
  let checked = 0
  for (let i = 0; i < n; i++) {
    const px = await s.eval(`(async () => {
      const img = ${PICS}.filter((i) => __sw.visible(i) && !i.closest('.viewer-canvas'))[${i}]
      if (!img.complete) await new Promise((r) => { img.onload = r; img.onerror = r })
      const k = Math.min(1, 140 / Math.max(img.naturalWidth, img.naturalHeight))
      const w = Math.max(1, Math.round(img.naturalWidth * k)), h = Math.max(1, Math.round(img.naturalHeight * k))
      const c = document.createElement('canvas'); c.width = w; c.height = h
      c.getContext('2d').drawImage(img, 0, 0, w, h)
      return { w, h, data: [...c.getContext('2d').getImageData(0, 0, w, h).data] }
    })()`)
    const r = rainbow(px)
    s.check(!r.ramp, `${where}: picture ${i + 1} of ${n} is a height-coloured ramp (${JSON.stringify({ covered: r.covered, along: r.along })})`)
    checked++
  }
  return checked
}

await sweep(import.meta.url, async (s) => {
  await s.resetWith(`recording:${MAX},orca-file:library`)
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })
  await s.waitFor({ css: card(MAX) })
  await s.settle()

  // ================================================================ printer photos: the real photo, never the line drawing
  for (const id of [MAX, 'snapmaker-u1', 'bambu-a1']) {
    const sel = `${card(id).split(', ').map((c) => `${c} [data-testid="rd-photo"] img`).join(', ')}`
    await s.waitFor({ css: sel })
    const src = await s.eval(`document.querySelector(${JSON.stringify(sel)}).getAttribute('src')`)
    s.check(/\/assets\/(sovol-sv08-max|snapmaker-u1|bambu-a1)[^/]*\.jpe?g$/.test(src), `${id}'s photo is not its printer photo: ${src}`)
    const px = await s.imagePixels(sel)
    s.check(px && px.w > 20, `${id}'s photo did not load`)
    const rich = richness(px)
    console.log(`  ${id} photo: ${px.w}x${px.h}, ${rich} brightness levels`)
    s.check(rich >= 100, `${id}'s picture has only ${rich} brightness levels: a drawing, not a photograph`)
  }
  await s.shot('printer-photos')
  s.covers('user.pic.printer-photos')

  // ================================================================ the SV08 Max's picture keeps its source across refreshes
  const hero = `${card(MAX).split(', ').map((c) => `${c} [data-testid="hero-render"]`).join(', ')}`
  await s.waitFor({ css: `${hero} [data-testid="file-picture"] img` }, { timeout: 30000 })
  const seen = []
  const t0 = Date.now()
  while (Date.now() - t0 < 27000) {
    // 27 s is more than five of the home screen's 5 s refreshes.
    seen.push(
      await s.eval(`(() => { const h = document.querySelector(${JSON.stringify(hero)}); const p = h && h.querySelector('[data-testid^="file-picture"]');
        const i = p && p.querySelector('img'); return { tid: p && p.getAttribute('data-testid'), source: p && p.getAttribute('data-source'), src: i ? i.src.length + ':' + i.src.slice(-40) : null } })()`),
    )
    await sleep(500)
  }
  s.check(seen.every((x) => x.tid === 'file-picture' && x.src), `the SV08 Max's picture went blank or loading during refreshes: ${JSON.stringify(seen.find((x) => x.tid !== 'file-picture' || !x.src))}`)
  s.check(new Set(seen.map((x) => x.source)).size === 1 && new Set(seen.map((x) => x.src)).size === 1, `the SV08 Max's picture changed source: ${[...new Set(seen.map((x) => `${x.source} ${x.src}`))].join(' | ')}`)
  s.check(seen[0].source !== 'camera', 'the SV08 Max row picture is a camera frame')
  s.covers('user.pic.no-source-flip')

  // ================================================================ the colour-ramp detector: proved able to fire, then run on every picture
  s.check(rainbow(syntheticRamp()).ramp, 'the colour-ramp detector does not fire on a real height ramp, so it proves nothing')
  let checked = await rainbowCheck(s, 'Printers')

  // ================================================================ printer page: the model render first; G-code only on purpose
  await s.click({ css: `${card(MAX).split(', ').map((c) => `${c} .rd-cardlink`).join(', ')}` })
  await s.waitFor({ testid: 'printer-page' })
  await s.settle()
  await s.waitFor({ css: '[data-testid="printer-page"] [data-testid="file-picture"] img' }, { timeout: 30000 })
  const pageSources = await s.eval(`[...document.querySelectorAll('[data-testid="printer-page"] [data-testid="file-picture"]')].map((p) => p.getAttribute('data-source'))`)
  s.check(pageSources.length > 0 && pageSources.every((x) => x && x !== 'camera'), `the printer page's pictures are not model renders: ${pageSources}`)
  s.check((await s.count({ testid: 'viewer-canvas' })) === 0, 'a G-code / 3D view is open on the printer page before anything was pressed')
  checked += await rainbowCheck(s, 'Printer page')
  await s.shot('printer-page-render-first')
  const layersT0 = Date.now()
  await s.waitFor({ testid: 'open-layers' }, { timeout: 180000 })
  console.log(`  Live layers ready after ${Math.round((Date.now() - layersT0) / 1000)} s`)
  await s.click({ testid: 'open-layers' })
  await s.waitFor({ testid: 'viewer-canvas' }, { timeout: 30000 })
  await s.shot('layers-after-asking')
  s.covers('user.pic.model-first-gcode-opt-in')
  await s.key('Escape')
  await s.waitFor({ testid: 'viewer-canvas' }, { gone: true, timeout: 5000 }).catch(async () => {
    await s.click({ label: 'Close' })
  })
  await s.click({ testid: 'back-to-printers' })
  await s.waitFor({ testid: 'printers-home' })

  // ================================================================ the camera screen: live, the second camera, a failure, zoom, close
  const camBox = `${card(MAX).split(', ').map((c) => `${c} [data-testid="rd-camera"]`).join(', ')}`
  await s.click({ css: camBox })
  await s.waitFor({ testid: 'camera-screen' })
  await s.until(() => s.eval(`document.querySelector('[data-testid="live-camera"]')?.getAttribute('data-state') === 'live'`), 'the live picture never went live', 20000)
  s.check((await s.text({ css: '[data-testid="camera-screen"] .rd-tt' })).includes('SV08 Max'), 'the camera screen is not the SV08 Max')
  const mainAvg = avg(await s.imagePixels('[data-testid="live-camera"] img'))
  await s.shot('camera-live')

  // The second camera dies before it is picked: the screen says so in words, then shows it by itself when it is back.
  await s.workshopControl(`/__camera/${MAX}`, { second: 'off' })
  await s.waitFor({ testid: 'camera-switcher' })
  s.check((await s.count({ css: '[data-testid="camera-switcher"] button' })) === 2, 'the camera switch does not offer two cameras')
  await s.click({ testid: `camera-choice-${MAX}-cam2` })
  await s.until(() => s.eval(`document.querySelector('[data-testid="live-camera"]')?.getAttribute('data-state') === 'unavailable'`), 'a dead camera never said it could not show a picture', 30000)
  const why = await s.text({ testid: 'camera-unavailable' })
  s.check(/Can.t show this camera\./.test(why) && why.length > 30, `the dead camera's words: "${why}"`)
  await s.shot('camera-second-dead')
  await s.workshopControl(`/__camera/${MAX}`, { second: 'on' })
  await s.until(() => s.eval(`document.querySelector('[data-testid="live-camera"]')?.getAttribute('data-state') === 'live'`), 'the second camera came back but the screen never showed it (no retry)', 30000)
  const nozzleAvg = avg(await s.imagePixels('[data-testid="live-camera"] img'))
  s.check(Math.abs(nozzleAvg[2] - nozzleAvg[0]) > 8 || nozzleAvg.some((v, i) => Math.abs(v - mainAvg[i]) > 6), `switching camera did not change the picture (${mainAvg} vs ${nozzleAvg})`)
  await s.shot('camera-second-back')
  await s.click({ testid: `camera-choice-${MAX}-cam` })
  await s.until(() => s.eval(`document.querySelector('[data-testid="live-camera"]')?.getAttribute('data-state') === 'live'`), 'back on the first camera, no live picture', 20000)

  // Zoom: wheel, buttons, drag to pan, double-click to fit.
  const box = await s.box({ testid: 'live-camera' })
  const c = mid(box)
  const zoom = () => s.eval(`Number(document.querySelector('[data-testid="live-camera"]').getAttribute('data-zoom'))`)
  const transform = () => s.eval(`document.querySelector('[data-testid="live-camera"] img').style.transform`)
  await wheel(s, c.x, c.y, -300)
  await s.until(async () => (await zoom()) > 1.2, 'the wheel did not zoom the live picture')
  const z1 = await zoom()
  await clickInPlace(s, { label: 'Zoom in' })
  await s.until(async () => (await zoom()) > z1 + 0.1, 'Zoom in did not zoom in')
  s.check((await s.text({ testid: 'zoom-text' })).endsWith('×'), 'the zoom readout is missing')
  const c2 = mid(await s.center({ testid: 'live-camera' }).then(() => s.box({ testid: 'live-camera' })))
  c.x = c2.x
  c.y = c2.y
  const before = await transform()
  await s.eval(`(() => { window.__pe = []; const b = document.querySelector('[data-testid="live-camera"]'); for (const t of ['pointerdown', 'pointermove', 'pointerup']) b.addEventListener(t, (e) => window.__pe.push(t + ':' + e.buttons + ':' + (e.target.tagName)), true) })()`)
  await drag(s, c.x, c.y, c.x - 120, c.y - 60)
  console.log(`  drag on the live picture: ${await s.eval('window.__pe.slice(0, 6).join(" ")')} (${before} -> ${await transform()}, zoom ${await zoom()})`)
  await s.until(async () => (await transform()) !== before, 'dragging did not move the zoomed picture')
  await clickInPlace(s, { label: 'Zoom out' })
  await s.until(async () => (await zoom()) < z1 + 0.5, 'Zoom out did not zoom out')
  await dblclick(s, c.x, c.y)
  await s.until(async () => (await zoom()) === 1, 'double-click did not fit the picture')
  await s.shot('camera-zoom-fit')

  // ================================================================ the recording: timeline, previous / next, layer, earlier / later
  // The range input is drawn invisible over the painted track (.rd-tl); a person drags the track.
  await s.waitFor({ css: '[data-testid="camera-screen"] .rd-tl' }, { timeout: 30000 })
  await s.center({ css: '[data-testid="camera-screen"] .rd-tl' })
  const tl = await s.box({ css: '[data-testid="camera-screen"] .rd-tl' })
  await drag(s, tl.right - 6, (tl.top + tl.bottom) / 2, tl.left + tl.width * 0.4, (tl.top + tl.bottom) / 2)
  await s.waitFor({ testid: 'recorded-tag' })
  await s.waitFor({ css: '.rd-camwrap img' }, { timeout: 15000 })
  const tag1 = await s.text({ testid: 'recorded-tag' })
  s.check(/\d{1,2}:\d{2}/.test(tag1) && /Layer \d+/.test(tag1), `scrubbing does not show the moment's time and layer: "${tag1}"`)
  await s.shot('timeline-scrubbed')
  await s.click({ label: 'Previous picture' })
  await s.until(async () => (await s.text({ testid: 'recorded-tag' })) !== tag1, 'Previous picture did not move')
  const tag2 = await s.text({ testid: 'recorded-tag' })
  await s.click({ label: 'Next picture' })
  await s.until(async () => (await s.text({ testid: 'recorded-tag' })) === tag1, `Next picture did not come back to ${tag1} (from ${tag2})`)
  const layers = (await s.eval(`document.querySelector('[aria-label="Layer number"]').placeholder`)).match(/(\d+) to (\d+)/)
  s.check(layers, 'Jump to layer gives no range')
  const want = Math.round((Number(layers[1]) + Number(layers[2])) / 2)
  await s.type({ label: 'Layer number' }, String(want))
  await s.click('Jump to layer')
  await s.until(async () => {
    const m = (await s.text({ testid: 'recorded-tag' })).match(/Layer (\d+)/)
    return m && Math.abs(Number(m[1]) - want) <= 3
  }, `Jump to layer ${want} did not land near it`)
  await s.shot('timeline-layer')
  const firstTime = () => s.eval(`document.querySelector('[data-testid="timeline"]').closest('.rd-cambox').querySelectorAll('.rd-row.rd-cap span')[0]?.textContent`)
  const startText = await firstTime()
  await s.click('Earlier')
  await s.until(async () => (await firstTime()) !== startText, 'Earlier did not show earlier pictures')
  const earlierText = await firstTime()
  await s.click('Later')
  await s.until(async () => (await firstTime()) !== earlierText, 'Later did not move back')
  await s.shot('timeline-earlier-later')
  s.covers('mac.cameras.timeline')

  // First problem and the flag rows jump to their moment; Back to live returns.
  await s.click({ testid: 'first-problem' })
  await s.waitFor({ testid: 'recorded-tag' })
  const pauseFlag = await s.eval(`[...document.querySelectorAll('.rd-flagrow')].map((b) => b.getAttribute('aria-label')).find((l) => /paused/.test(l))`)
  s.check(pauseFlag, 'the recording shows no pause flag row')
  const pauseTime = pauseFlag.match(/Go to (.*?):\s/)[1]
  await s.until(async () => (await s.text({ testid: 'recorded-tag' })).includes(pauseTime.split(' ').pop().slice(0, 5)), `First problem did not land on the pause at ${pauseTime}`)
  const resumedFlag = await s.eval(`[...document.querySelectorAll('.rd-flagrow')].map((b) => b.getAttribute('aria-label')).find((l) => /paused -> printing/.test(l))`)
  s.check(resumedFlag, 'no "paused -> printing" flag row')
  await s.click({ label: resumedFlag })
  const resumedTime = resumedFlag.match(/Go to (.*?):\s/)[1]
  await s.until(async () => (await s.text({ testid: 'recorded-tag' })).includes(resumedTime.split(' ').pop().slice(0, 5)), `the flag row did not jump to ${resumedTime}`)
  await s.shot('flag-row')
  await s.click({ testid: 'back-to-live' })
  await s.waitFor({ testid: 'live-camera' })
  await s.waitFor({ testid: 'back-to-live' }, { gone: true })

  // The recording picker: an older recording plays its own pictures; Back to live returns to the running print.
  await s.waitFor({ testid: 'recording-picker' })
  const options = await s.eval(`[...document.querySelectorAll('[data-testid="recording-picker"] option')].map((o) => ({ v: o.value, t: o.textContent }))`)
  const older = options.find((o) => /Complete|Finished|Done/i.test(o.t) && /Newt|newt/.test(o.t)) ?? options.find((o) => /Complete|Finished|Done/i.test(o.t))
  s.check(older, `the picker has no finished recording: ${JSON.stringify(options)}`)
  await s.eval(`(() => { const sel = document.querySelector('[data-testid="recording-picker"]'); sel.focus(); })()`)
  await s.cdp.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'ArrowDown', code: 'ArrowDown', windowsVirtualKeyCode: 40 }).catch(() => {})
  // A <select> cannot be opened headless; picking an option is setting it and firing change, as the menu does.
  await s.eval(`(() => { const sel = document.querySelector('[data-testid="recording-picker"]');
    const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set; set.call(sel, ${JSON.stringify(older.v)});
    sel.dispatchEvent(new Event('change', { bubbles: true })) })()`)
  await s.until(() => s.eval(`document.querySelector('[data-testid="recording-picker"]').value === ${JSON.stringify(older.v)}`), 'the picker did not take the older recording')
  await s.waitFor({ testid: 'recorded-tag' }, { timeout: 20000 })
  await s.waitFor({ css: '.rd-camwrap img' }, { timeout: 15000 })
  await s.shot('older-recording')
  await s.click({ testid: 'back-to-live' })
  await s.until(() => s.eval(`document.querySelector('[data-testid="recording-picker"]').value !== ${JSON.stringify(older.v)}`), 'Back to live did not return to the running print')
  await s.waitFor({ testid: 'live-camera' })
  s.covers('mac.cameras.recording')

  // Close returns in under a second (the live mark of the row) and the zoom/switch above: mac.cameras.live.
  const closeMs = await s.tapLatency({ testid: 'close-camera' })
  await s.waitFor({ testid: 'printers-home' }, { timeout: 1000 })
  s.check(closeMs <= 1000, `Close camera took ${closeMs} ms`)
  s.covers('mac.cameras.live')

  // ================================================================ Close with a long recording still loading: under 100 ms, gone in 1 s
  await s.bridgeControl('/__sweep/delay', { cmd: 'camera_playback', ms: 8000 })
  await s.click({ css: camBox })
  await s.waitFor({ testid: 'camera-screen' })
  s.check(!(await s.eval(`!!document.querySelector('[data-testid="timeline"]')`)), 'the recording was not still loading')
  const fast = await s.tapFast({ testid: 'close-camera' })
  const goneBy = Date.now()
  await s.waitFor({ testid: 'camera-screen' }, { gone: true, timeout: 1000 })
  s.check(Date.now() - goneBy < 1000, 'the camera screen was not gone within 1 s')
  await s.bridgeControl('/__sweep/delay', { cmd: 'camera_playback', ms: 0 })
  await s.shot('closed-while-loading')
  s.covers('user.resp.camera-close-100ms')
  console.log(`  close camera while loading: ${fast} ms`)

  // ================================================================ Escape closes the camera (real-maker check)
  await s.click({ css: camBox })
  await s.waitFor({ testid: 'camera-screen' })
  await s.key('Escape')
  await s.waitFor({ testid: 'camera-screen' }, { gone: true, timeout: 3000 })
  s.covers('mac.maker.escape-camera')

  // ================================================================ Jobs: every job row shows the model render; no camera frame, no generic tile
  await s.click({ testid: 'nav-jobs' })
  await s.waitFor({ testid: 'jobs-board' })
  await s.eval(`(() => { window.__sawLoading = false; const o = new MutationObserver(() => { if (document.querySelector('[data-testid="file-picture-loading"]')) window.__sawLoading = true }); o.observe(document.body, { subtree: true, childList: true }); window.__loadObs = o })()`)
  await s.waitFor({ testid: 'jobs-history' }, { timeout: 30000 })
  // The History card is drawn at once and filled when the hub's history read returns: wait for its rows, not the card.
  await s.until(() => s.eval(`!/Reading what the hub recorded/.test(document.querySelector('[data-testid="jobs-history"]')?.innerText ?? '')`),
    'Jobs history was never read', 60000)
  await s.until(() => s.eval(`document.querySelectorAll('[data-testid="file-picture-loading"]').length === 0`), 'Jobs pictures never finished loading', 60000)
  const rows = await s.eval(`[...document.querySelectorAll('[data-testid^="jobs-now-"], [data-testid^="jobs-next-"], [data-testid^="jobs-history-"]')].filter(__sw.visible).map((r) => ({
    id: r.getAttribute('data-testid'), pic: r.querySelector('[data-testid^="file-picture"]')?.getAttribute('data-testid') ?? null,
    source: r.querySelector('[data-testid="file-picture"]')?.getAttribute('data-source') ?? null,
    camera: !!r.querySelector('[data-testid="rd-camera"], [data-testid="live-camera"]'), text: r.innerText.slice(0, 60) }))`)
  const jobRows = rows.filter((r) => !/Nothing|idle|Ready|Off\b/i.test(r.text) || r.pic)
  s.check(jobRows.some((r) => r.id.startsWith('jobs-history-')) && jobRows.some((r) => r.id.startsWith('jobs-next-')) && jobRows.some((r) => r.id.startsWith('jobs-now-')), `Jobs does not show printing, queued and finished rows: ${JSON.stringify(rows.map((r) => r.id))}`)
  const bad = jobRows.filter((r) => r.pic !== 'file-picture' || r.camera || !r.source || r.source === 'camera' || r.source === 'none')
  s.check(bad.length === 0, `job rows without a model render: ${JSON.stringify(bad)}`)
  s.check(rows.filter((r) => r.id.startsWith('jobs-now-') && /U1|newt/i.test(r.text)).every((r) => r.source === 'printer' || r.source === 'embedded' || r.source === 'drawn'), 'the U1 job (file only on the printer) has no render')
  const a1 = rows.find((r) => r.id.startsWith('jobs-history-') && /egg/i.test(r.text))
  s.check(a1 && a1.pic === 'file-picture', `the Bambu A1 job has no picture: ${JSON.stringify(a1)}`)
  await s.shot('jobs-pictures')
  checked += await rainbowCheck(s, 'Jobs')
  s.covers('user.pic.render-for-every-job', 'user.pic.no-generic-icon')

  // ================================================================ a picture opens large: click, Enter, wheel zoom, drag pan, Close
  const queued = rows.find((r) => r.id.startsWith('jobs-next-'))
  await s.click({ testid: queued.id })
  const bigPic = '[data-testid="jobs-entry-detail"] [data-testid="file-picture"] img'
  await s.waitFor({ css: bigPic }, { timeout: 20000 })
  await s.click({ css: bigPic })
  await sleep(800)
  console.log(`  lightbox after the click: ${await s.eval(`(() => { const l = document.querySelector('[data-testid="lightbox"]'); if (!l) return 'none'; const r = l.getBoundingClientRect(); const cs = getComputedStyle(l); return JSON.stringify({ w: r.width, h: r.height, pos: cs.position, vis: cs.visibility, op: cs.opacity, disp: cs.display }) })()`)}`)
  await s.waitFor({ testid: 'lightbox' })
  await s.shot('lightbox')
  const lbImg = '[data-testid="lightbox"] img'
  const lbTransform = () => s.eval(`document.querySelector('${lbImg}').style.transform`)
  const t1 = await lbTransform()
  const lb = mid(await s.box({ css: lbImg }))
  await wheel(s, lb.x, lb.y, -400)
  await s.until(async () => /scale\((?!1\))/.test(await lbTransform()) && (await lbTransform()) !== t1, 'the wheel did not zoom the lightbox')
  const t2 = await lbTransform()
  await drag(s, lb.x, lb.y, lb.x + 80, lb.y + 40)
  await s.until(async () => (await lbTransform()) !== t2, 'dragging did not pan the zoomed picture')
  await s.click({ testid: 'lightbox-close' })
  await s.waitFor({ testid: 'lightbox' }, { gone: true })
  await s.eval(`document.querySelector('[data-testid="jobs-entry-detail"] [data-testid="opens-full-size"] img').focus()`)
  await s.key('Enter')
  await s.waitFor({ testid: 'lightbox' })
  await s.key('Escape')
  await s.waitFor({ testid: 'lightbox' }, { gone: true })
  s.covers('mac.picture.lightbox')

  // ================================================================ Make: the Orca file the hub drew is the block alone, in neutral grey
  await s.click({ testid: 'nav-make' })
  await s.waitFor({ testid: 'make-files' })
  await s.click({ testid: 'make-files' })
  await s.waitForText('Orca_default_block', { timeout: 20000 })
  // The picture in the row whose name is the Orca file: the nearest ancestor that also holds the name.
  const orcaRow = `(() => { let e = [...document.querySelectorAll('body *')].find((x) => x.childElementCount === 0 && (x.textContent ?? '').trim() === 'Orca_default_block.gcode'); for (let k = 0; k < 6 && e; k++, e = e.parentElement) { const p = e.querySelector('[data-testid^="file-picture"]'); if (p) return p } return null })()`
  await s.until(() => s.eval(`(${orcaRow})?.getAttribute('data-testid') === 'file-picture'`), 'the hub never drew the Orca file (no picture after 90 s)', 90000)
  const src = await s.eval(`(${orcaRow}).getAttribute('data-source')`)
  // (The folder route sends no source header; the pixels below are the proof of what was drawn.)
  s.check(src !== 'camera', `the Orca file's picture is a camera frame`)
  await s.eval(`(${orcaRow}).querySelector('img').setAttribute('data-orca', '1')`)
  const op = await s.imagePixels('img[data-orca="1"]', 0, 200)
  const oc = objectColours(op)
  s.check(oc.share > 0.05, `the Orca picture is empty (${JSON.stringify(oc)})`)
  s.check(oc.orange === 0, `the Orca picture is painted in Orca's orange (${oc.orange} orange pixels)`)
  s.check(oc.grey / oc.obj > 0.9, `the Orca picture is not neutral grey (${Math.round((100 * oc.grey) / oc.obj)}% grey)`)
  // A skirt ring, a brim, a support pillar 45 mm away or a purge line along the front would make the drawing a sparse,
  // wide shape; the block alone fills its own box.
  s.check(oc.fill > 0.5 && oc.aspect > 0.6 && oc.aspect < 1.7, `the Orca picture has more than the block in it (fill ${oc.fill.toFixed(2)}, aspect ${oc.aspect.toFixed(2)})`)
  await s.shot('orca-file-neutral-grey')
  s.covers('user.pic.neutral-grey-no-orca-orange')
  checked += await rainbowCheck(s, 'Make files')
  console.log(`  colour-ramp detector ran on ${checked} pictures`)
  s.check(checked >= 10, `only ${checked} pictures were checked for a colour ramp`)
  s.covers('user.pic.no-rainbow')

  // ================================================================ every picture shows, with a loading state and a stated gap
  s.check(await s.eval('window.__sawLoading === true'), 'no picture ever showed its loading state')
  // A file with no picture at all (an export that went wrong, in the Library): its tile says why, never a blank box.
  // (Still on the Files list from the Orca check above.)
  await s.waitForText('Broken_export.gcode', { timeout: 20000 })
  const broken = `(() => { let e = [...document.querySelectorAll('body *')].find((x) => x.childElementCount === 0 && (x.textContent ?? '').trim() === 'Broken_export.gcode'); for (let k = 0; k < 6 && e; k++, e = e.parentElement) { const p = e.querySelector('[data-testid^="file-picture"]'); if (p) return p } return null })()`
  await s.until(() => s.eval(`(${broken})?.getAttribute('data-testid') === 'file-picture-missing'`), 'the file with no picture never showed a stated gap', 90000)
  const said = await s.eval(`(${broken}).getAttribute('title')`)
  s.check(said && said.length > 10, `the missing picture does not say why: "${said}"`)
  s.check((await s.eval(`(${broken}).innerText`)).trim().length > 0, 'the missing tile is anonymous (no kind)')
  console.log(`  missing picture says: ${said}`)
  await s.shot('picture-missing-says-why')
  s.covers('mac.picture.show')

  const errors = await s.pageErrors()
  if (errors.length) console.log(`  page errors (not failing the run): ${errors.join(' | ')}`)
})
