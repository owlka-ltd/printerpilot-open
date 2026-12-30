// Settings and Add a printer on the Mac, against the made-up workshop (docs/ACTIONS.md, rows proved by SweepMacSettings).
//
// The world this needs, all on loopback: the workshop hub is connected to the workshop's stand-in relay
// (tools/workshop/fake_relay.py), so "Show a code for another phone" makes a real code, and that code pairs this
// "computer" with the workshop hub through the relay (which is the only way "Forget this hub" is offered). The assistant's
// three remembered notes are seeded by tools/workshop/seed.py. "Add a printer" scans through the hub's discovery, which the
// workshop stubs (no multicast, no subnet scan, nothing on the LAN): it "finds" the workshop's spare printer, a fake
// Moonraker on loopback the hub has not been given (world.spare_printers), and the Voron it already has. The failure is a
// typed address where nothing listens (world.NO_PRINTER_PORT).
//
// NOT claimed here, and why:
//   mac.settings.ai-model: every part of it needs Claude Code installed and signed in on the hub's Mac (the hub's AI
//   helper rows that can be chosen, saved, tested and removed are the subscription Claude; "Use" and "Finish" switch
//   Claude sign-ins via the `claude` program). The workshop refuses to start `claude` (it would reach Anthropic), and its
//   only AI helper is a stand-in model that needs a key, which this app deliberately cannot change. Faking a Claude
//   install would be faking the hub's own Mac, not a printer, so this row stays unproved here.
import { sweep } from './lib.mjs'

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const body = (s) => s.eval('document.body.innerText')
const CODE = /^[A-HJKMNP-Z2-9]{4}-[A-HJKMNP-Z2-9]{4}-[A-HJKMNP-Z2-9]{4}$/

async function openSettings(s) {
  await s.click({ testid: 'nav-settings' })
  await s.waitFor({ testid: 'settings-look' }, { timeout: 20000 })
  await s.settle()
}

// Choose an option of a <select> as the keyboard does: focus it and type the option's first letters (type-ahead), which
// changes a closed select without opening its menu, as on a Mac.
async function choose(s, css, value) {
  const label = await s.eval(`[...document.querySelector(${JSON.stringify(css)}).options].find((o) => o.value === ${JSON.stringify(value)})?.text ?? null`)
  if (label === null) throw new Error(`${css} has no option ${value}`)
  await s.eval(`document.querySelector(${JSON.stringify(css)}).focus()`)
  for (const ch of label) {
    await s.cdp.send('Input.dispatchKeyEvent', { type: 'keyDown', key: ch, text: ch, unmodifiedText: ch })
    await s.cdp.send('Input.dispatchKeyEvent', { type: 'keyUp', key: ch })
  }
  await s.until(async () => (await s.eval(`document.querySelector(${JSON.stringify(css)}).value`)) === value, `typing "${label}" did not choose ${value} in ${css}`, 3000)
}

await sweep(import.meta.url, async (s) => {
  // Keyboard events reach the page only while Chrome thinks it has focus; headless Chrome can drop that between steps.
  await s.cdp.send('Emulation.setFocusEmulationEnabled', { enabled: true })
  const base = Number(new URL(process.env.PP_WORKSHOP_CTL).port) - 41
  await s.bridgeControl('/__sweep/connection', { mode: 'here', forget: true })
  await s.workshopControl('/__relay/mute', { on: false })
  await s.reload()
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })

  // ------------------------------------------------------------------------------------------- Settings opens
  await openSettings(s)
  s.check(await s.eval(`document.querySelector('[data-testid="nav-settings"]').getAttribute('aria-current') === 'true'`), 'Settings is not lit')
  for (const t of ['ai-helpers', 'settings-pair-phone', 'settings-connection', 'assistant-memory', 'settings-notifications', 'settings-camera-check', 'settings-look'])
    await s.waitFor({ testid: t })
  await s.waitFor({ testid: 'settings-recording-space' })
  s.check(/GB/.test(await s.text({ testid: 'settings-recording-space' })), 'Print recordings does not say how much room they take')
  await s.shot('settings')

  // Look: the theme and text size change at once and are kept.
  const lookSelects = '[data-testid="settings-look"] select'
  await choose(s, '[data-testid="settings-look"] label:nth-of-type(1) select', 'dark')
  s.check((await s.eval('document.documentElement.dataset.theme')) === 'dark', 'choosing Dark did not change the window at once')
  const sizes = await s.eval(`[...document.querySelectorAll('[data-testid="settings-look"] label:nth-of-type(2) select option')].map((o) => o.value)`)
  const bigger = sizes[sizes.length - 1]
  await choose(s, '[data-testid="settings-look"] label:nth-of-type(2) select', bigger)
  const zoom = await s.eval('document.documentElement.style.zoom')
  s.check(zoom && zoom !== '1', `choosing text size ${bigger} did not change the window (zoom ${zoom})`)
  await s.shot('look-dark-large')
  // Notifications: a switch is saved and kept.
  const firstSwitch = '[data-testid="settings-notifications"] input[type=checkbox]'
  const before = await s.eval(`document.querySelector('${firstSwitch}').checked`)
  await s.click({ css: firstSwitch })
  await s.until(async () => (await s.eval(`document.querySelector('${firstSwitch}').checked`)) === !before, 'the notification switch did not change')
  // The camera check: a switch goes to the hub and shows its answer.
  const camSwitch = '[data-testid="settings-camera-check"] input[role=switch]'
  const camName = await s.eval(`document.querySelector('${camSwitch}').getAttribute('aria-label')`)
  const camWas = await s.eval(`document.querySelector('${camSwitch}').checked`)
  await s.click({ css: camSwitch })
  await s.until(async () => (await s.eval(`(() => { const e = document.querySelector('${camSwitch}'); return e.checked === ${!camWas} && !e.disabled })()`)), `${camName} did not change`)
  const prefs = await s.hub('GET', '/v1/notification-prefs')
  s.check(prefs.status === 200, `the hub's notification prefs answered ${prefs.status}`)
  await s.shot('switches-changed')
  // Reload the whole app: everything chosen is still chosen.
  await s.reload()
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })
  s.check((await s.eval('document.documentElement.dataset.theme')) === 'dark', 'Dark was not kept after a restart')
  s.check((await s.eval('document.documentElement.style.zoom')) === zoom, 'the text size was not kept after a restart')
  await openSettings(s)
  s.check((await s.eval(`document.querySelector('${firstSwitch}').checked`)) === !before, 'the notification switch was not kept')
  await s.until(async () => (await s.eval(`document.querySelector('${camSwitch}').checked`)) === !camWas, `${camName} was not kept by the hub`)
  // Legal pages open in the browser (shown only when the build sets them).
  if (await s.eval(`!!document.querySelector('[data-testid="settings-legal"]')`)) {
    const opened = s.openedLinks().length
    await s.click({ css: '[data-testid="settings-legal"] button.tile' })
    await s.until(() => s.openedLinks().length > opened, 'a legal page did not open')
    s.check(s.openedLinks().at(-1).cmd === 'settings_open_link', 'the legal page was not opened through settings_open_link')
  }
  s.check(/\d/.test(await s.text({ css: '.ask-screen > .pp-micro' })), 'Settings does not show the app version')
  await s.shot('settings-kept-after-restart')
  // Put the look back.
  await choose(s, '[data-testid="settings-look"] label:nth-of-type(1) select', 'system')
  await choose(s, '[data-testid="settings-look"] label:nth-of-type(2) select', sizes.includes('standard') ? 'standard' : sizes[0])
  s.covers('mac.settings.open')

  // ------------------------------------------------------------------------------------------- pairing, connection, memory
  await s.click({ testid: 'pair-code-show' })
  await s.waitFor({ testid: 'pair-code' }, { timeout: 20000 })
  const code = await s.text({ testid: 'pair-code' })
  s.check(CODE.test(code), `the pairing code "${code}" is not twelve characters in three groups`)
  s.check((await s.text({ testid: 'settings-pair-phone' })).includes('15 minutes'), 'the code does not say it lasts fifteen minutes')
  await s.shot('pair-code')

  // Test, on the hub of this computer: the answer is a sentence.
  await s.click({ css: '[data-testid="settings-connection"] .ctl-buttons button' })
  await s.waitFor({ css: '[data-testid="settings-connection"] [role=status]' })
  const tested = await s.text({ css: '[data-testid="settings-connection"] [role=status]' })
  // An HTTP status code (404, 502) means the raw error leaked through. "102 GB free" is not one: the disk crossed 100 GB
  // and this check failed on every run from then on.
  s.check(tested.length > 10 && !/HTTP|\b[1-5]\d\d\b(?!\s*[GMKT]B)|error/i.test(tested), `the connection test says "${tested}"`)
  s.check(!(await s.text({ testid: 'settings-connection' })).includes('Forget'), 'Forget is offered for the hub on this computer')

  // Through the relay: this computer has no hub of its own and pairs with the code Settings showed.
  await s.bridgeControl('/__sweep/connection', { mode: 'none', forget: true })
  await s.reload()
  await s.waitFor({ label: 'Pairing code' }, { timeout: 20000 })
  await s.type({ label: 'Pairing code' }, code)
  await s.click({ text: 'Connect' })
  await s.waitFor({ testid: 'printers-home' }, { timeout: 40000 })
  await s.waitForText('Connected to your hub through PrinterPilot.')
  await openSettings(s)
  const conn = await s.text({ testid: 'settings-connection' })
  await s.click({ css: '[data-testid="settings-connection"] .ctl-buttons button' })
  await s.waitFor({ css: '[data-testid="settings-connection"] [role=status]' }, { timeout: 20000 })
  const relayTest = await s.text({ css: '[data-testid="settings-connection"] [role=status]' })
  s.check(relayTest.length > 10 && !/HTTP|error/i.test(relayTest), `the relay connection test says "${relayTest}"`)
  await s.shot('connection-via-relay')
  const forget = await s.eval(`[...document.querySelectorAll('[data-testid="settings-connection"] .ctl-buttons button')].at(-1).innerText`)
  s.check(forget !== (await s.eval(`document.querySelector('[data-testid="settings-connection"] .ctl-buttons button').innerText`)), `no Forget button through the relay: "${conn}"`)
  await s.click({ text: forget, within: '[data-testid="settings-connection"]' })
  await s.waitFor({ css: '[data-testid="settings-connection"] [role=dialog]' })
  await s.shot('forget-asks')
  // The question's No keeps the pairing.
  await s.click({ css: '[data-testid="settings-connection"] [role=dialog] button.secondary' })
  await s.waitFor({ css: '[data-testid="settings-connection"] [role=dialog]' }, { gone: true })
  s.check((await body(s)).includes('Connected to your hub through PrinterPilot.'), 'No on the Forget question still forgot')
  await s.click({ text: forget, within: '[data-testid="settings-connection"]' })
  await s.click({ css: '[data-testid="settings-connection"] [role=dialog] button.primary' })
  await s.waitFor({ label: 'Pairing code' }, { timeout: 15000 })
  await s.waitForText('Connect to your hub')
  // It stays forgotten (the app asks every 5 seconds through the relay).
  await sleep(6000)
  s.check((await s.count({ label: 'Pairing code' })) === 1, 'the forgotten hub came back by itself')
  await s.shot('forgotten-back-to-pairing')
  await s.bridgeControl('/__sweep/connection', { mode: 'here', forget: true })
  await s.reload()
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })
  await openSettings(s)

  // What the assistant remembers: delete one (gone once the hub confirms), Forget everything asks first.
  await s.waitFor({ css: '[data-testid^="memory-row-"]' })
  const rows = await s.count({ css: '[data-testid^="memory-row-"]' })
  s.check(rows === 3, `the assistant remembers ${rows} notes, not the workshop's 3`)
  const firstId = await s.eval(`document.querySelector('[data-testid^="memory-row-"]').dataset.testid.replace('memory-row-', '')`)
  await s.click({ testid: `memory-delete-${firstId}` })
  await s.waitFor({ testid: `memory-row-${firstId}` }, { gone: true })
  s.check((await s.hub('GET', '/v1/chat/memory')).json.count === 2, 'the hub still has the deleted note')
  await s.click({ testid: 'memory-forget-all' })
  await s.waitFor({ testid: 'memory-confirm' })
  await s.shot('memory-forget-all-asks')
  await s.click({ testid: 'memory-confirm-cancel' })
  await s.waitFor({ testid: 'memory-confirm' }, { gone: true })
  s.check((await s.count({ css: '[data-testid^="memory-row-"]' })) === 2, 'Cancel on Forget everything removed notes')
  s.check((await s.hub('GET', '/v1/chat/memory')).json.count === 2, 'Cancel on Forget everything reached the hub')
  await s.click({ testid: 'memory-forget-all' })
  await s.click({ testid: 'memory-confirm-yes' })
  await s.waitFor({ testid: 'memory-empty' })
  s.check((await s.hub('GET', '/v1/chat/memory')).json.count === 0, 'the hub still has notes after Forget everything')
  await s.shot('memory-empty')
  s.covers('mac.settings.pair')

  // ------------------------------------------------------------------------------------------- Add a printer
  await s.click({ testid: 'nav-printers' })
  await s.waitFor({ testid: 'printers-home' })
  await s.click({ testid: 'add-printer' })
  await s.waitForText('Found on your network', { timeout: 30000 })
  await s.waitForText('Voron Voron Trident')
  const tiles = await s.eval(`[...document.querySelectorAll('.tile-grid button.tile')].map((b) => ({ t: b.innerText.replace(/\\s+/g, ' '), d: b.disabled }))`)
  const trident = tiles.find((t) => t.t.includes('Voron Trident'))
  const voron = tiles.find((t) => t.t.includes('Voron 2.4'))
  s.check(trident && !trident.d, 'the spare Trident is not offered')
  s.check(voron && voron.d && voron.t.includes('Already added'), 'the Voron already on the hub is not shown as already added')
  await s.shot('add-found')
  // Enter an address, and Back.
  await s.click({ text: 'Enter IP address' })
  await s.waitForText('Printer address')
  await s.click({ css: '.page-head .ask-actions button.secondary' })
  await s.waitForText('Found on your network')
  // Not listed: brand, model, and the Bambu choice with its fields.
  await s.click({ text: "My printer isn't listed" })
  await s.waitForText('Which brand?')
  await s.shot('add-brands')
  const brands = await s.eval(`[...document.querySelectorAll('.tile-grid button.tile .pp-headline')].map((e) => e.innerText)`)
  s.check(brands.includes('Bambu Lab') && brands.includes('Voron'), `the brand grid is ${brands}`)
  const back = { css: '.page-head .ask-actions button.secondary' }
  // A Bambu: its models, the mode choice, then the steps with the code fields; Back walks out again.
  await s.click({ text: 'Bambu Lab', within: '.tile-grid' })
  await s.waitForText('Pick your model.')
  await s.click({ css: '.tile-grid button.tile' })
  await s.waitForText('How do you want to use your Bambu?')
  await s.shot('add-bambu-mode')
  await s.click({ text: 'Full control (LAN mode)' })
  await s.waitFor({ css: 'form .pp-field' })
  const fields = await s.eval(`[...document.querySelectorAll('form .field-label .pp-caption-semi')].map((e) => e.innerText)`)
  s.check(fields.some((f) => /access code/i.test(f)), `the Bambu steps ask for ${fields}, not an access code`)
  s.check((await s.text({ css: '.pill' })).length > 0, 'the steps do not say which mode was chosen')
  await s.click({ text: 'Pair' })
  await s.waitFor({ css: 'form [role=alert]' })
  s.check(/^Fill in /.test(await s.text({ css: 'form [role=alert]' })), 'Pair with empty fields did not say what to fill in')
  await s.type({ css: 'form .pp-field' }, 'typed-not-sent')
  await s.shot('add-bambu-steps')
  await s.click(back)
  await s.waitForText('How do you want to use your Bambu?')
  await s.click(back)
  await s.waitForText('Pick your model.')
  await s.click(back)
  await s.waitForText('Which brand?')
  await s.click(back)
  await s.waitForText('Found on your network')
  // Close returns to the list; nothing was added.
  await s.click({ text: 'Close' })
  await s.waitFor({ testid: 'printers-home' })
  const listed = (await s.hub('GET', '/v1/printers')).json
  const count = (Array.isArray(listed) ? listed : listed.printers).length
  s.check(!s.commands().some((c) => /trident/i.test(c.printer ?? '')), 'something reached the spare printer before Pair')
  s.covers('mac.addprinter.find')

  // A printer that is not there: an address where nothing listens fails in a box with Try again.
  await s.click({ testid: 'add-printer' })
  await s.waitForText('Found on your network', { timeout: 30000 })
  await s.click({ text: 'Enter IP address' })
  await s.type({ css: 'form .pp-field' }, `127.0.0.1:${base + 8}`)
  await s.key('Enter')
  await s.waitForText('Which brand?')
  await s.click({ text: 'Voron', within: '.tile-grid' })
  await s.waitForText('Pick your model.')
  await s.click({ css: '.tile-grid button.tile' })
  await s.waitFor({ text: 'Pair' })
  await s.click({ text: 'Pair' })
  await s.waitForText("That didn't work", { timeout: 60000 })
  await s.waitFor({ text: 'Try again' })
  await s.shot('add-failed')
  await s.click({ text: 'Try again' })
  // Try again returns to the form with what was typed (pairing.rs `Action::Retry`); it does not pair again by itself. The old
  // wait for "That didn't work" here only passed while the previous failure was still drawn for a poll or two, and failed
  // when the form came back first (SweepMacSettings: the failure picture is the Pair form). Pair again, and the second
  // refusal is the one waited for.
  await s.waitFor({ text: 'Pair' })
  await s.click({ text: 'Pair' })
  await s.waitForText("That didn't work", { timeout: 60000 })
  await s.click({ text: 'Close' })
  await s.waitFor({ testid: 'printers-home' })

  // The spare printer: pick it, Pair (the hub checks it), Continue, name and colour, Done, Back to Printers.
  await s.click({ testid: 'add-printer' })
  await s.waitForText('Voron Voron Trident', { timeout: 30000 })
  await s.click({ text: 'Voron Voron Trident' })
  await s.waitFor({ text: 'Pair' })
  await s.click({ text: 'Pair' })
  await s.waitFor({ text: 'Continue' }, { timeout: 60000 })
  await s.shot('add-paired')
  await s.click({ text: 'Continue' })
  await s.waitForText('Name it')
  const name = 'Trident (study)'
  await s.type({ css: 'form .pp-field' }, name)
  const colour = await s.eval(`document.querySelectorAll('.swatch-pick')[2].getAttribute('aria-label').replace('Colour ', '')`)
  await s.click({ label: `Colour ${colour}` })
  s.check(await s.eval(`document.querySelector('[aria-label="Colour ${colour}"]').getAttribute('aria-pressed') === 'true'`), 'the colour picked is not shown as picked')
  await s.shot('add-naming')
  await s.click({ text: 'Done' })
  await s.waitForText(`${name} is on your Printers screen`, { timeout: 30000 })
  await s.click({ text: 'Back to Printers' })
  await s.waitFor({ testid: 'printers-home' })
  await s.waitForText(name, { timeout: 30000 })
  const after = (await s.hub('GET', '/v1/printers')).json
  const list = Array.isArray(after) ? after : after.printers
  const added = list.find((p) => p.name === name)
  s.check(list.length === count + 1 && added, `the hub does not have ${name}`)
  s.check((added.colour ?? '').toLowerCase() === colour.toLowerCase(), `the hub has ${name} in ${added.colour}, not ${colour}`)
  await s.shot('add-done-in-list')
  s.covers('mac.addprinter.finish')
})
