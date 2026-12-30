// The redesigned Mac screens, driven as a person would, against a fake `invoke` (no hub, no printer). Each test names
// the mutation that turns it red.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { alertsScreen, controlsView, detail, overview, panelPrinter, printerCards } from './homeFixtures'

type Call = { cmd: string; args: any }
const calls: Call[] = []
let opts: { svStaleS?: number; u1StaleS?: number; check?: boolean; allFine?: boolean; dealtWith?: boolean } = {}
let sendAnswers: any[] = []
let stateAfterSend: Record<string, string> = {}
let catalog: string[] = ['UNLOAD_FILAMENT']
let zOffsetSave: string | null = null
let controlsIdle = false
let h3cState = 'paused'
let overviewFails = false
let hang = false
let objects = 6
let objectsFail = false
let restoreAnswer = true
let watchOnly = false
let heroTl: unknown = null
/** When set, the controls read waits for it (a hub slow to answer). */
let controlsGate: Promise<void> | null = null
let alertsOverride: unknown = null
let printFilesAnswer: unknown = { gcode: { state: 'kept', path: '/hub/kept/corkscrew.gcode', name: 'Corkscrew tree x6.gcode' } }

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    const now = Date.now()
    if (hang && cmd !== 'pair') return new Promise(() => {})
    switch (cmd) {
      case 'pair':
        return { paired: true, base: '', problem: null, needsACode: false, viaRelay: false }
      case 'alerts_tick':
        return { unread: 1, shown: 0 }
      case 'alerts_unread':
        return 0
      case 'alerts_view':
        return alertsOverride ?? alertsScreen()
      case 'printers_overview':
        if (overviewFails) throw 'PrinterPilot\u2019s hub is not running on this computer.'
        return overview(now, opts)
      case 'printers_screen':
        if (overviewFails) throw 'no'
        return { cards: printerCards(now, opts).map((c) => (c.id === 'h3c' ? { ...c, state_key: h3cState } : c)), needsYou: [] }
      case 'printers':
        return printerCards(now, opts).map((c) => ({ ...c, state_key: stateAfterSend[c.id] ?? (c.id === 'h3c' ? h3cState : c.state_key) }))
      case 'queue_next_up':
        return [{ printerId: 'sv08', name: 'Fidget spinner ×12' }]
      case 'printer_send':
      case 'needs_you_send':
        return sendAnswers.shift() ?? new Promise(() => {})
      case 'alert_clear_one':
        return null
      case 'alert_restore':
        return restoreAnswer
      case 'printer_detail':
        return detail()
      case 'panel_printer':
        return { ...panelPrinter(), watchOnly }
      case 'printer_controls':
        if (controlsGate) await controlsGate
        return controlsView(controlsIdle ? 'idle' : 'printing')
      case 'printer_filament':
        return null
      case 'panel_get':
        if (args.route === 'catalog') return { ok: true, found: true, status: 200, body: { commands: catalog.map((name) => ({ name })), count: catalog.length, z_offset_save: zOffsetSave }, message: null }
        return { ok: false, found: false, status: 404, body: null, message: null }
      case 'printer_objects':
        if (objectsFail) throw new Error('The hub does not have this print’s file yet.')
        return { aspect: 1, note: null, objects: Array.from({ length: objects }, (_, i) => ({ name: `tree_${i}`, label: `Tree ${i + 1}`, number: i + 1, points: '', cx: 0, cy: 0, skipped: false, current: false })) }
      case 'picture':
        return { dataUrl: null, source: null, reason: 'none' }
      case 'hero_timeline':
        return heroTl ?? { phase: 'empty', frames: [], flags: [] }
      case 'print_files_read':
        return printFilesAnswer
      default:
        return null
    }
  },
}))

import App from '../../App'
import PrintersHome, { resetShownFailures } from '../PrintersHome'
import { resetHomeStore } from '../homeStore'
import { resetPresses } from '../Press'
import Bell from '../Bell'
import { CameraBox } from '../Pieces'

const sent = (cmd = 'printer_send') => calls.filter((c) => c.cmd === cmd)
const home = (props: Partial<Parameters<typeof PrintersHome>[0]> = {}) =>
  render(<PrintersHome bell={<span />} onOpenModel={() => {}} onOpenMake={() => {}} onOpenJobs={() => {}} onOpenSettings={() => {}} {...props} />)

beforeEach(() => {
  calls.length = 0
  opts = {}
  sendAnswers = []
  stateAfterSend = {}
  catalog = ['UNLOAD_FILAMENT']
  zOffsetSave = null
  controlsGate = null
  controlsIdle = false
  h3cState = 'paused'
  overviewFails = false
  hang = false
  objects = 6
  objectsFail = false
  restoreAnswer = true
  resetHomeStore()
  resetPresses()
  resetShownFailures()
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('the sidebar has the four places', () => {
  it('Printers, Make, Jobs, Chat, then Settings at the foot, and the bell; the old tabs are gone', async () => {
    render(<App />)
    const nav = await screen.findByRole('navigation', { name: 'PrinterPilot' })
    const buttons = within(nav).getAllByRole('button').map((b) => b.textContent?.replace(/\d+$/, '').trim())
    expect(buttons).toEqual(['Printers', 'Make', 'Jobs', 'Chat', 'Settings'])
    expect(await screen.findByTestId('bell')).toBeTruthy()
    for (const gone of ['Alerts', 'Queue', 'Files', 'Models']) expect(within(nav).queryByRole('button', { name: gone })).toBeNull()
  })

  it('nothing reachable is lost: Models and Files inside Make, Queue inside Jobs, Alerts in the bell', async () => {
    render(<App />)
    fireEvent.click(await screen.findByTestId('nav-make'))
    // One way in to each, under Make's search: "Files on your Mac" and "All your models".
    fireEvent.click(await screen.findByTestId('make-files'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'files')).toBe(true))
    fireEvent.click(screen.getByTestId('make-back'))
    fireEvent.click(await screen.findByTestId('make-all-models'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'modelwork_library' || c.cmd === 'library')).toBe(true))
    expect(screen.getByTestId('nav-make').getAttribute('aria-current')).toBe('true')
    fireEvent.click(screen.getByTestId('nav-jobs'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'queue_view')).toBe(true))
    // The queue's own screen (named queues, moving, renaming) is "Manage queues" inside Jobs.
    fireEvent.click(await screen.findByTestId('jobs-manage'))
    expect(await screen.findByTestId('jobs-back')).toBeTruthy()
    fireEvent.click(screen.getByTestId('bell'))
    expect(await screen.findByTestId('bell-popover')).toBeTruthy()
    await waitFor(() => expect(calls.some((c) => c.cmd === 'alerts_view')).toBe(true))
  })
})

describe('the Printers home', () => {
  it('draws the hub’s verdict and every printer exactly once, the one that needs you in the big slot', async () => {
    home()
    expect((await screen.findByTestId('verdict-headline')).textContent).toBe('1 needs you: Bambu H3C paused, filament ran out')
    expect(screen.getByTestId('lead-h3c')).toBeTruthy()
    expect(screen.getByTestId('printing-sv08')).toBeTruthy()
    expect(screen.getByTestId('ready-u1')).toBeTruthy()
    for (const id of ['h3c', 'sv08', 'u1']) expect(document.querySelectorAll(`[data-testid$="-${id}"]`).length).toBe(1)
    expect(within(screen.getByTestId('lead-h3c')).getByRole('button', { name: /Load filament/ })).toBeTruthy()
  })

  it('with nothing needing him, the printing printer takes the big slot', async () => {
    opts = { allFine: true }
    home()
    expect(await screen.findByTestId('lead-h3c')).toBeTruthy()
    expect(screen.getByTestId('printing-sv08')).toBeTruthy()
  })

  it('greys a stale printer’s own card, says when it last heard, and keeps the others live', async () => {
    opts = { svStaleS: 48 }
    home()
    const sv = await screen.findByTestId('printing-sv08')
    expect(sv.className).toContain('rd-stale')
    expect(within(sv).getByTestId('rd-pill').textContent).toMatch(/^Not connecting · last heard 4\d s ago$/)
    expect(within(sv).getAllByText(/^at \d\d:\d\d$/).length).toBeGreaterThan(0)
    expect(screen.getByTestId('lead-h3c').className).not.toContain('rd-stale')
    expect(screen.getByTestId('verdict-headline').textContent).toBe('1 needs you: Bambu H3C paused, filament ran out')
  })

  // MUTANT: the green "Ready" kept, with the words after it.
  it('an idle printer that has gone quiet says so in place of a green Ready', async () => {
    opts = { u1StaleS: 48 }
    home()
    const row = await screen.findByTestId('ready-u1')
    expect(row.textContent).not.toContain('Ready')
    const words = within(row).getByText(/^● Not connecting · last heard 4\d s ago$/)
    expect(words.style.color).toBe('var(--muted)')
  })

  it('an idle printer heard from just now is a green Ready', async () => {
    home()
    expect(within(await screen.findByTestId('ready-u1')).getByText('● Ready').style.color).toBe('var(--rd-oktext)')
  })

  it('a press says Sending… at once, and Done only once the printer shows it', async () => {
    sendAnswers = [{ kind: 'answered', outcome: { kind: 'sent', response: null } }]
    stateAfterSend = { sv08: 'paused' }
    home()
    const sv = await screen.findByTestId('printing-sv08')
    fireEvent.click(within(sv).getByRole('button', { name: /Pause/ }))
    expect(within(sv).getByText('Sending…')).toBeTruthy()
    expect((await within(sv).findByTestId('press-ending')).textContent).toMatch(/Paused\. The printer confirmed at \d\d:\d\d:\d\d\./)
    expect(sent()[0].args).toMatchObject({ printerId: 'sv08', request: { kind: 'pause' }, customerConfirmed: false })
  })

  it('ends as Refused with the printer’s reason, or Not sent when the hub cannot be reached', async () => {
    sendAnswers = [{ kind: 'answered', outcome: { kind: 'refused', message: 'It is homing.' } }, { kind: 'notSent', message: 'x' }]
    home()
    const sv = await screen.findByTestId('printing-sv08')
    fireEvent.click(within(sv).getByRole('button', { name: /Pause/ }))
    const e = await within(sv).findByTestId('press-ending')
    expect(e.textContent).toContain('Not paused. The printer refused.')
    expect(e.textContent).toContain('It is homing.')
    fireEvent.click(within(sv).getByRole('button', { name: /Pause/ }))
    await waitFor(() => expect(within(sv).getByTestId('press-ending').textContent).toContain('Not connected. Pause was not sent.'))
  })

  it('Can’t tell offers Ask the printer again, which only READS', async () => {
    sendAnswers = [{ kind: 'cantTell', message: 'The hub did not answer in time.' }]
    home()
    const sv = await screen.findByTestId('printing-sv08')
    fireEvent.click(within(sv).getByRole('button', { name: /Pause/ }))
    await within(sv).findByText(/Can't tell if it paused/)
    const before = sent().length
    stateAfterSend = { sv08: 'paused' }
    fireEvent.click(within(sv).getByTestId('ask-again'))
    await waitFor(() => expect(within(sv).getByTestId('press-ending').textContent).toMatch(/^Paused\./))
    expect(sent().length).toBe(before)
  })

  it('Stop always asks first, naming what is lost, and sends nothing until he says so', async () => {
    home()
    const sv = await screen.findByTestId('printing-sv08')
    fireEvent.click(within(sv).getByRole('button', { name: /Stop/ }))
    const ask = await screen.findByTestId('confirm')
    expect(ask.getAttribute('aria-label')).toBe('Stop the print on Sovol SV08 Max and lose 3 h 20 m of printing? It cannot be resumed.')
    expect(sent()).toHaveLength(0)
    fireEvent.click(screen.getByTestId('confirm-no'))
    expect(sent()).toHaveLength(0)
    fireEvent.click(within(sv).getByRole('button', { name: /Stop/ }))
    fireEvent.click(await screen.findByTestId('confirm-yes'))
    await waitFor(() => expect(sent()).toHaveLength(1))
    expect(sent()[0].args).toMatchObject({ request: { kind: 'stop' }, customerConfirmed: true })
  })

  it('the hub card’s Stop asks with the hub’s own words', async () => {
    home()
    const lead = await screen.findByTestId('lead-h3c')
    fireEvent.click(within(lead).getByRole('button', { name: /Stop/ }))
    expect((await screen.findByTestId('confirm')).getAttribute('aria-label')).toBe('Stop the print on Bambu H3C and lose 2 h 30 m of printing? It cannot be resumed.')
    expect(sent()).toHaveLength(0)
  })

  it('Load filament opens that printer’s page at Filament, where Load is enabled during the run-out pause', async () => {
    catalog = ['UNLOAD_FILAMENT']
    home()
    fireEvent.click(within(await screen.findByTestId('lead-h3c')).getByRole('button', { name: /Load filament/ }))
    expect(await screen.findByTestId('printer-page')).toBeTruthy()
  })

  it('the hub cannot be reached: says so, and offers Try again', async () => {
    overviewFails = true
    home()
    expect((await screen.findByTestId('verdict-headline')).textContent).toMatch(/^Can't reach your Mac\./)
    expect(screen.getByTestId('verdict').getAttribute('data-tone')).toBe('offline')
    expect(screen.getByText('Try again')).toBeTruthy()
  })
})

describe('the failure alert', () => {
  it('opens by itself for a check-needed card, with Pause and Stop first; Stop asks', async () => {
    opts = { check: true }
    home()
    const alert = await screen.findByTestId('failure-alert')
    await within(alert).findByRole('button', { name: 'Skip that tree' })
    const names = within(alert).getAllByRole('button').map((b) => b.textContent?.trim())
    expect(names.indexOf('Pause')).toBeLessThan(names.indexOf('Skip that tree'))
    expect(names).toContain('It’s fine')
    fireEvent.click(within(alert).getByRole('button', { name: /Stop print/ }))
    expect(await screen.findByTestId('confirm')).toBeTruthy()
    expect(sent()).toHaveLength(0)
  })

  // Mac sweep: the frames strip appeared late and pushed Pause under a click aimed at Open camera.
  // MUTATION: draw the strip only once frames exist -> the first render has no strip, red.
  it('keeps the frames strip in place from the first moment, so the buttons never move under the pointer', async () => {
    opts = { check: true }
    let release: (v: unknown) => void = () => {}
    heroTl = new Promise((r) => (release = r))
    home()
    const alert = await screen.findByTestId('failure-alert')
    const strip = within(alert).getByTestId('failure-frames')
    expect(strip.children).toHaveLength(4)
    const T0 = Date.now() - 20_000
    release({
      phase: 'ready', selectedJob: 'job-1', running: true, recordings: [], selectedIndex: 0, firstProblem: null, layerAxis: [], layerRange: null,
      frames: [0, 1].map((i) => ({ at: `f${i}`, atMs: T0 + i * 10_000, timeText: '18:0' + i, layer: i, stateWord: null })),
      flags: [], noFrameText: '', noLiveText: '',
    })
    await waitFor(() => expect(within(alert).queryAllByTestId('failure-frame-slot').length).toBeLessThan(4))
    expect(within(alert).getByTestId('failure-frames').children).toHaveLength(4)
    heroTl = null
  })

  it('opens ONCE per card: closed, it does not open again when the Printers screen is shown again', async () => {
    opts = { check: true }
    home()
    fireEvent.click(within(await screen.findByTestId('failure-alert')).getByTestId('failure-close'))
    await waitFor(() => expect(screen.queryByTestId('failure-alert')).toBeNull())
    cleanup()
    home()
    await screen.findByTestId('printers-home')
    await new Promise((r) => setTimeout(r, 300))
    expect(screen.queryByTestId('failure-alert')).toBeNull()
  })

  it('Skip that object shows only when the card offers it AND the file names its objects', async () => {
    opts = { check: true }
    objects = 0
    home()
    const alert = await screen.findByTestId('failure-alert')
    await waitFor(() => expect(calls.some((c) => c.cmd === 'printer_objects')).toBe(true))
    expect(within(alert).queryByRole('button', { name: 'Skip that tree' })).toBeNull()
    expect(within(alert).getByText('Plastic is piling up beside one tree. This print may be failing.')).toBeTruthy()
    cleanup()
    resetShownFailures() // a fresh app session: the alert opens once per card per session
    objects = 6
    home()
    expect(await within(await screen.findByTestId('failure-alert')).findByRole('button', { name: 'Skip that tree' })).toBeTruthy()
  })

  it('It’s fine is sent at once, and the bell keeps Undo, which asks the hub to restore it', async () => {
    opts = { check: true }
    home()
    const alert = await screen.findByTestId('failure-alert')
    fireEvent.click(within(alert).getByRole('button', { name: 'It’s fine' }))
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'alert_clear_one')).toHaveLength(1))
    expect(calls.find((c) => c.cmd === 'alert_clear_one')!.args).toEqual({ printerId: 'sv08', alertId: 'plate-empty' })
    await waitFor(() => expect(screen.queryByTestId('failure-alert')).toBeNull())
    cleanup()
    render(<Bell nav={{ openPrinter: () => {}, openCamera: () => {}, openSettings: () => {} }} onClose={() => {}} onUnread={() => {}} />)
    const row = await screen.findByTestId('bell-fine-sv08|plate-empty')
    expect(within(row).getByText(/You said it’s fine/)).toBeTruthy()
    fireEvent.click(within(row).getByTestId('bell-undo'))
    await waitFor(() => expect(screen.queryByTestId('bell-fine-sv08|plate-empty')).toBeNull())
    expect(calls.find((c) => c.cmd === 'alert_restore')!.args).toEqual({ printerId: 'sv08', alertId: 'plate-empty' })
  })

  it('Mark as dealt with moves its printer back to Printing at once, not at the next read (MUTATION: drop `answered` from the layout memo)', async () => {
    opts = { check: true, dealtWith: true }
    home()
    fireEvent.click(within(await screen.findByTestId('failure-alert')).getByTestId('failure-close'))
    const need = await screen.findByTestId('need-sv08')
    const reads = calls.filter((c) => c.cmd === 'printers_overview').length
    fireEvent.click(within(need).getByRole('button', { name: 'Mark as dealt with' }))
    // Nothing is sent and the hub is not read again; the printer must already be under Printing.
    await waitFor(() => expect(screen.getByTestId('printing-sv08')).toBeTruthy(), { timeout: 1000 })
    expect(calls.filter((c) => c.cmd === 'printers_overview').length).toBe(reads)
  })

  it('Undo on an alert the printer no longer reports says so and keeps Look again', async () => {
    opts = { check: true }
    restoreAnswer = false
    home()
    fireEvent.click(within(await screen.findByTestId('failure-alert')).getByRole('button', { name: 'It’s fine' }))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'alert_clear_one')).toBe(true))
    cleanup()
    render(<Bell nav={{ openPrinter: () => {}, openCamera: () => {}, openSettings: () => {} }} onClose={() => {}} onUnread={() => {}} />)
    const row = await screen.findByTestId('bell-fine-sv08|plate-empty')
    fireEvent.click(within(row).getByTestId('bell-undo'))
    await waitFor(() => expect(within(row).getByTestId('bell-fine-words').textContent).toContain('The printer no longer reports this.'))
    expect(within(row).queryByTestId('bell-undo')).toBeNull()
    expect(within(row).getByRole('button', { name: 'Look again' })).toBeTruthy()
  })

  it('a bell row says the print it is about and what to do, beside its kind, printer and time', async () => {
    const base = alertsScreen()
    alertsOverride = { ...base, rows: [{ ...base.rows[0], jobName: 'Dragon_SV08.gcode', advice: 'Load more filament.' }] }
    render(<Bell nav={{ openPrinter: () => {}, openCamera: () => {}, openSettings: () => {} }} onClose={() => {}} onUnread={() => {}} />)
    const row = await screen.findByTestId('bell-row-h3c|tray4-low')
    expect(row.textContent).toContain('H3C: tray 4 is nearly empty')
    expect(row.textContent).toContain('Yesterday 18:20')
    expect(within(row).getByTestId('bell-row-file').textContent).toBe('Dragon_SV08.gcode')
    expect(within(row).getByTestId('bell-row-advice').textContent).toBe('Load more filament.')
    alertsOverride = null
  })

  it('a printer not answering has Open printer but no Dismiss (the hub cannot dismiss it, so Undo would lie)', async () => {
    const base = alertsScreen()
    alertsOverride = { ...base, rows: [{ ...base.rows[0], id: 'h3c|offline', category: 'printerOffline', title: 'Printer offline', canDismiss: false }] }
    render(<Bell nav={{ openPrinter: () => {}, openCamera: () => {}, openSettings: () => {} }} onClose={() => {}} onUnread={() => {}} />)
    const row = await screen.findByTestId('bell-row-h3c|offline')
    expect(within(row).getByRole('button', { name: 'Open printer' })).toBeTruthy()
    expect(within(row).queryByRole('button', { name: 'Dismiss' })).toBeNull()
    alertsOverride = null
  })

  it('the bell’s Look again opens that printer’s CAMERA, not just its page (never a dead end)', async () => {
    home({ initialOpen: 'sv08', initialCamera: 'sv08' })
    expect(await screen.findByTestId('camera-screen')).toBeTruthy()
    fireEvent.click(screen.getByTestId('close-camera'))
    expect(await screen.findByTestId('printer-page')).toBeTruthy()
  })

  it('a card’s Dismiss is sent at once and also keeps Undo in the bell', async () => {
    opts = { check: true }
    home()
    await screen.findByTestId('failure-alert')
    fireEvent.click(screen.getByTestId('failure-close'))
    // The bell row for a feed alert has Dismiss; it goes through the same answer.
    cleanup()
    render(<Bell nav={{ openPrinter: () => {}, openCamera: () => {}, openSettings: () => {} }} onClose={() => {}} onUnread={() => {}} />)
    const row = await screen.findByTestId('bell-row-h3c|tray4-low')
    fireEvent.click(within(row).getByRole('button', { name: 'Dismiss' }))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'alert_clear_one' && c.args.alertId === 'tray4-low')).toBe(true))
    const answered = await screen.findByTestId('bell-fine-h3c|tray4-low')
    expect(within(answered).getByTestId('bell-undo')).toBeTruthy()
  })
})

describe('the printer page', () => {
  const openSv08 = async () => {
    home({ initialOpen: 'sv08' })
    return screen.findByTestId('printer-page')
  }

  // MUTANT: draw the Filament and More rows at once -> they are pushed down as Control fills in (87 px on the U1, 845 px idle).
  it('holds the Filament and More rows, invisible, until Control has its shape, so nothing he can click moves', async () => {
    let answer = () => {}
    controlsGate = new Promise<void>((r) => (answer = r))
    await openSv08()
    const lower = screen.getByTestId('printer-page-lower')
    expect(lower.dataset.shown).toBe('false')
    expect(lower.style.visibility).toBe('hidden')
    expect(lower.contains(screen.getByTestId('more-files'))).toBe(true)
    answer()
    await waitFor(() => expect(screen.getByTestId('printer-page-lower').dataset.shown).toBe('true'))
    expect(screen.getByTestId('printer-page-lower').style.visibility).toBe('')
  })

  it('has the four sections in the phone’s order', async () => {
    await openSv08()
    const tabs = screen.getAllByRole('tab').map((t) => t.textContent)
    expect(tabs).toEqual(['Now', 'Control', 'Filament', 'More'])
  })

  it('refuses a bed of 1 to 49° while printing and sends nothing; Off asks first, naming the cost', async () => {
    await openSv08()
    fireEvent.click(await screen.findByTestId('bed-change'))
    fireEvent.change(screen.getByTestId('bed-input'), { target: { value: '45' } })
    fireEvent.click(screen.getByTestId('bed-set'))
    expect(screen.getByTestId('bed-refused').textContent).toContain('Not under 50° while printing')
    expect(sent()).toHaveLength(0)
    fireEvent.click(screen.getByTestId('bed-off'))
    const ask = await screen.findByTestId('confirm')
    expect(ask.textContent).toContain('this print may fail')
    expect(sent()).toHaveLength(0)
    fireEvent.click(screen.getByTestId('confirm-yes'))
    await waitFor(() => expect(sent()).toHaveLength(1))
    expect(sent()[0].args.request).toEqual({ kind: 'bed', target: 0 })
  })

  it('a bed of 60° goes straight through', async () => {
    await openSv08()
    fireEvent.click(await screen.findByTestId('bed-change'))
    fireEvent.change(screen.getByTestId('bed-input'), { target: { value: '60' } })
    fireEvent.click(screen.getByTestId('bed-set'))
    await waitFor(() => expect(sent()).toHaveLength(1))
    expect(sent()[0].args.request).toEqual({ kind: 'bed', target: 60 })
  })

  it('Keep offset sends the printer’s own save command once (the phone’s ZOffsetCard), and only when it has one', async () => {
    zOffsetSave = 'Z_OFFSET_APPLY_PROBE'
    await openSv08()
    fireEvent.click(await screen.findByTestId('keep-offset'))
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'panel_command')).toHaveLength(1))
    expect(calls.find((c) => c.cmd === 'panel_command')!.args.args).toEqual({ line: 'Z_OFFSET_APPLY_PROBE' })
    cleanup()
    zOffsetSave = null
    await openSv08()
    await screen.findByTestId('bed-change')
    expect(screen.queryByTestId('keep-offset')).toBeNull()
  })

  it('an idle printer’s Light shows its ending under the controls (Done, Refused or Can’t tell), not nowhere', async () => {
    controlsIdle = true
    sendAnswers = [{ kind: 'answered', outcome: { kind: 'sent', response: null } }]
    home({ initialOpen: 'u1' })
    fireEvent.click(await screen.findByTestId('light-switch'))
    const end = await screen.findByTestId('control-ending')
    expect(end.getAttribute('data-ending')).toBe('done')
    expect(sent()[0].args.request).toEqual({ kind: 'light', on: false })
  })

  // TWO TAPS, NEVER A CARD. MUTATION: send on the first tap, or drop customerConfirmed -> red.
  it('Emergency stop asks at once, Cancel sends nothing, Yes sends it confirmed in the app', async () => {
    sendAnswers = [{ kind: 'answered', outcome: { kind: 'sent', response: null } }]
    await openSv08()
    fireEvent.click(await screen.findByTestId('estop'))
    expect(screen.getByTestId('confirm').textContent).toContain('Emergency stop?')
    fireEvent.click(screen.getByTestId('confirm-no'))
    expect(sent()).toHaveLength(0)
    fireEvent.click(screen.getByTestId('estop'))
    fireEvent.click(screen.getByTestId('confirm-yes'))
    await waitFor(() => expect(sent()).toHaveLength(1))
    expect(sent()[0].args).toMatchObject({ request: { kind: 'emergencyStop' }, customerConfirmed: true })
  })

  it('Unlock one lets ONE command through ONCE, then locks again', async () => {
    await openSv08()
    fireEvent.click(await screen.findByTestId('unlock-one'))
    fireEvent.click(screen.getByTestId('unlock-raise'))
    expect(screen.getByText(/This lets through one “Raise the head 10 mm”, on this printer, once/)).toBeTruthy()
    fireEvent.click(screen.getByTestId('unlock-confirm'))
    expect(sent()).toHaveLength(0)
    fireEvent.click(await screen.findByTestId('send-unlocked'))
    await waitFor(() => expect(sent()).toHaveLength(1))
    expect(sent()[0].args.request).toEqual({ kind: 'jog', axis: 'Z', distance: 10 })
    expect(screen.queryByTestId('send-unlocked')).toBeNull()
    expect(screen.getByTestId('unlock-one')).toBeTruthy()
  })

  it('the SV08 Max gets the ordinary single-extruder filament section, with no feeder panel', async () => {
    await openSv08()
    expect(await screen.findByTestId('filament-section')).toBeTruthy()
    expect(screen.queryByTestId('feeders')).toBeNull()
    expect(screen.queryAllByTestId(/^feeder-\d$/)).toHaveLength(0)
    expect(screen.queryByRole('button', { name: /feeder/i })).toBeNull()
  })

  it('Now: the print’s own name, the timeline’s start and finish, and Live layers with the hub’s job picture', async () => {
    await openSv08()
    expect(await screen.findByText('Corkscrew tree ×6')).toBeTruthy()
    expect((await screen.findByTestId('timeline-ends')).textContent).toMatch(/^\d\d:\d\d.*\d\d:\d\d$/)
    expect(await screen.findByTestId('live-layers-picture')).toBeTruthy()
    await waitFor(() => expect(calls.some((c) => c.cmd === 'picture' && String(c.args.address).includes('/v1/printers/sv08/job/picture'))).toBe(true))
  })

  it('Live layers opens the G-code the hub keeps of the print, following the printer (not the model)', async () => {
    await openSv08()
    fireEvent.click(await screen.findByTestId('open-layers'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'viewer_open')).toBe(true))
    const open = calls.find((c) => c.cmd === 'viewer_open')!.args
    expect(open.source).toEqual({ kind: 'path', path: '/hub/kept/corkscrew.gcode', name: 'Corkscrew tree x6.gcode' })
    expect(open.printerId).toBe('sv08')
  })

  it('Live layers waits while the hub is still getting the G-code, and is not shown when it keeps none', async () => {
    printFilesAnswer = { gcode: { state: 'fetching' } }
    await openSv08()
    expect((await screen.findByTestId('live-layers-line')).textContent).toBe('Getting the layers from the printer…')
    expect(screen.getByTestId('live-layers-coming')).toBeTruthy()
    expect(screen.queryByTestId('open-layers')).toBeNull()
    cleanup()
    printFilesAnswer = { gcode: { state: 'gone' } }
    await openSv08()
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'print_files_read').length).toBeGreaterThan(1))
    await waitFor(() => expect(screen.queryByTestId('live-layers-row')).toBeNull())
    printFilesAnswer = { gcode: { state: 'kept', path: '/hub/kept/corkscrew.gcode', name: 'Corkscrew tree x6.gcode' } }
  })

  it('Skip an object says how many the file names, and is not offered when it names none', async () => {
    await openSv08()
    expect((await screen.findByTestId('skip-row')).textContent).toContain('6 on the plate')
    cleanup()
    objects = 0
    await openSv08()
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'printer_objects').length).toBeGreaterThan(1))
    expect(screen.queryByTestId('skip-row')).toBeNull()
  })

  it('Skip an object is STILL offered when the objects read fails (Bambu: the hub has no file yet); only a read of zero hides it', async () => {
    objectsFail = true
    await openSv08()
    const row = await screen.findByTestId('skip-row')
    expect(row.textContent).toContain('Pick it on a plate map')
    expect(row.textContent).not.toContain('on the plate ·')
    expect(within(row).getByTestId('skip-choose')).toBeTruthy()
  })

  it('a running printer’s home card has a Controls button that opens its Control section', async () => {
    home()
    const card = await screen.findByTestId('printing-sv08')
    fireEvent.click(within(card).getByTestId('sv08-controls-button'))
    expect(await screen.findByTestId('printer-page')).toBeTruthy()
    expect(screen.getByTestId('jump-control').getAttribute('aria-current')).toBe('true')
  })

  it('a watch-only printer says why there are no controls, in the same words as the phone', async () => {
    watchOnly = true
    await openSv08()
    const note = await screen.findByTestId('watch-only')
    expect(note.textContent).toBe('Watch onlyThis printer is paired for status and camera only, so there are no controls.')
    expect(screen.queryByTestId('bed-change')).toBeNull()
    watchOnly = false
  })

  it('Issues on the timeline open the camera at the first problem', async () => {
    const T0 = Date.now() - 3_600_000
    heroTl = {
      phase: 'ready', selectedJob: 'job-1', running: true, recordings: [], selectedIndex: 2, firstProblem: 0, layerAxis: [], layerRange: null,
      frames: [0, 1, 2].map((i) => ({ at: `f${i}`, atMs: T0 + i * 60_000, timeText: '18:0' + i, layer: i, stateWord: null })),
      flags: [{ kind: 'ai', kindLabel: 'CAMERA', layerText: null, timeText: '18:01', text: 'May be failing', atMs: T0 + 60_000, index: 1, tick: 0.5, isProblem: true }],
      noFrameText: '', noLiveText: '',
    }
    await openSv08()
    fireEvent.click(await screen.findByTestId('open-issues'))
    expect(screen.getByTestId('open-issues').textContent).toBe('Issues (1)')
    fireEvent.click(await screen.findByTestId('issues-first-problem'))
    expect(await screen.findByTestId('close-camera')).toBeTruthy()
    await waitFor(() => expect(calls.some((c) => c.cmd === 'camera_playback')).toBe(true))
    heroTl = null
  })

  it('a camera the hub says to keep the top of (the A1) is cropped from the bottom, every other one round the middle', () => {
    const tile = { printerId: 'a1', printerName: 'A1', cameraId: 'a1-cam', name: 'Camera', note: null, offline: false, stateWord: 'Printing', extra: false, choices: [] }
    const { rerender } = render(<CameraBox tile={{ ...tile, keepTop: true }} h={100} stale={false} heardMs={null} />)
    expect(screen.getByTestId('rd-camera').classList.contains('keep-top')).toBe(true)
    rerender(<CameraBox tile={tile} h={100} stale={false} heardMs={null} />)
    expect(screen.getByTestId('rd-camera').classList.contains('keep-top')).toBe(false)
    // The class does nothing without its rules: the live picture's, the recorded frame's (a box of its own) and the plate check's.
    const css = (f: string) => readFileSync(resolve(process.cwd(), 'src', f), 'utf8')
    expect(css('home/home.css')).toMatch(/\.rd-cam\.keep-top img \{ object-position: top; \}/)
    expect(css('home/home.css')).toMatch(/\.rd-cam\.keep-top \.rewind-frame \{ align-self: flex-start; \}/)
    expect(css('rd-make.css')).toMatch(/\.camshot\.keep-top img \{ object-position: top; \}/)
  })

  it('dragging a card’s timeline says the rewound frame’s time and layer (MUTATION: drop the scrub tag in CameraBox)', async () => {
    const T0 = Date.now() - 3_600_000
    heroTl = {
      phase: 'ready', selectedJob: 'job-1', running: true, recordings: [], selectedIndex: 2, firstProblem: null, layerAxis: [], layerRange: null,
      frames: [0, 1, 2].map((i) => ({ at: `f${i}`, atMs: T0 + i * 60_000, timeText: '18:0' + i, layer: 40 + i, stateWord: null })),
      flags: [], noFrameText: '', noLiveText: '',
    }
    home()
    const sliders = await screen.findAllByLabelText('Timeline. Drag to rewind the camera')
    expect(screen.queryByTestId('scrub-tag')).toBeNull()
    fireEvent.change(sliders[0], { target: { value: '0' } })
    expect((await screen.findByTestId('scrub-tag')).textContent).toBe('18:00 · Layer 40')
    fireEvent.pointerUp(sliders[0])
    await waitFor(() => expect(screen.queryByTestId('scrub-tag')).toBeNull())
    heroTl = null
  })

  it('More reaches everything the old printer page had', async () => {
    await openSv08()
    for (const r of ['files', 'mesh', 'calibration', 'macros', 'console', 'charts', 'config', 'settings', 'remove'])
      expect(await screen.findByTestId(`more-${r}`)).toBeTruthy()
  })
})

describe('every tap answers at once, however much is still loading', () => {
  it('a printer page whose every read hangs still draws its frame, and Back works', async () => {
    hang = true
    const t0 = performance.now()
    home({ initialOpen: 'sv08' })
    expect(screen.getByTestId('printer-page')).toBeTruthy()
    expect(screen.getAllByRole('tab')).toHaveLength(4)
    fireEvent.click(screen.getByTestId('back-to-printers'))
    expect(screen.getByTestId('printers-home')).toBeTruthy()
    expect(performance.now() - t0).toBeLessThan(1000)
  })
})
