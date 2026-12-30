// The Mac Printers screens, driven against a fake `invoke`, for the robustness contract (workstream E). Nothing here reaches a
// hub or a printer. Each test names the change that turns it red.
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { overview, printerCards } from './homeFixtures'

type Call = { cmd: string; args: any }
const calls: Call[] = []
let ov: any
let cards: any[]
let plateAnswer: boolean | 'throw' = true

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    switch (cmd) {
      case 'printers_overview':
        return ov
      case 'printers_screen':
        return { cards, needsYou: [] }
      case 'printers':
        return cards
      case 'queue_next_up':
        return []
      case 'plate_cleared':
        if (plateAnswer === 'throw') throw 'no'
        return plateAnswer
      case 'printer_detail':
        return { id: 'sv08', name: 'x', colour: null, stateLabel: 'Printing', line: '', percent: 0, jobTitle: null, facts: [], temps: [], tempsNote: null, alerts: [], charts: [], chartsNote: null, camera: null, abilities: null, materials: [], printTools: [] }
      case 'printer_controls':
        return null
      default:
        return null
    }
  },
}))

import PrintersHome, { resetShownFailures } from '../PrintersHome'
import { resetHomeStore } from '../homeStore'
import { resetPresses } from '../Press'

const home = () => render(<PrintersHome bell={<span />} onOpenModel={() => {}} onOpenMake={() => {}} onOpenJobs={() => {}} onOpenSettings={() => {}} />)
/** The printer's own tile, wherever the layout put it (the big left slot, or a PRINTING row). */
const tile = async (id: string) => {
  await waitFor(() => expect(screen.queryByTestId(`lead-${id}`) ?? screen.queryByTestId(`printing-${id}`)).toBeTruthy())
  return (screen.queryByTestId(`lead-${id}`) ?? screen.queryByTestId(`printing-${id}`))!
}
const card = (id: string, over: Record<string, unknown>) => {
  const i = cards.findIndex((c) => c.id === id)
  cards[i] = { ...cards[i], ...over }
}
const stripCard = (printerId: string, over: Record<string, unknown> = {}) => ({
  id: `${printerId}|recording_fault|`, printerId, printerName: printerId, kind: 'recording_fault', severity: 'info', title: 'The camera is not recording',
  body: 'The recorder lost the camera.', at: null, alertId: null, short: '', buttons: [{ action: 'open_camera', label: 'Live camera', style: 'normal', confirm: null, args: null }],
  placement: 'beside', printerOnly: false, ...over,
})

beforeEach(() => {
  calls.length = 0
  plateAnswer = true
  ov = overview(Date.now(), { allFine: true })
  cards = printerCards(Date.now(), { allFine: true })
  resetHomeStore()
  resetPresses()
  resetShownFailures()
})
afterEach(cleanup)

describe('a problem sits BESIDE the print', () => {
  it('a running printer with a card keeps its percent, finish and Pause, with the card as a strip under it', async () => {
    // MUTANT: draw the card in place of the print again (the old LeadCard/NeedSmall) and the progress stat disappears.
    ov.printers[1].group = 'check_needed'
    ov.printers[1].cards = [stripCard('sv08', { severity: 'check', title: 'Plastic is piling up' })]
    home()
    const lead = await screen.findByTestId('lead-sv08')
    expect(within(lead).getByTestId('progress-stat').textContent).toContain('62%')
    expect(within(lead).getByTestId('print-buttons')).toBeTruthy()
    const strip = within(lead).getByTestId('strip-sv08|recording_fault|')
    expect(strip.textContent).toContain('Plastic is piling up')
    // Pill says where to look, not that the print stopped.
    // A check-severity strip on a printing printer: the hub's own verdict words. (Every strip on a printing printer says "Check needed".)
    expect(within(lead).getByTestId('rd-pill').textContent).toBe('Check needed')
  })

  it('an info strip (the recorder lost its camera) shows under a printing card that still says On track', async () => {
    // The hub marks recorder/camera faults info: they never make the headline say "needs you", and the pill keeps saying On track.
    ov.printers[1].cards = [stripCard('sv08')]
    home()
    const tile = await screen.findByTestId('printing-sv08')
    expect(within(tile).getByTestId('strip-sv08|recording_fault|').textContent).toContain('The camera is not recording')
    expect(within(tile).getByTestId('rd-pill').textContent).toBe('On track')
  })

  it('a second printer that needs you is drawn as its print too, with the strip', async () => {
    ov.printers[0].group = 'needs_you'
    ov.printers[0].cards = [stripCard('h3c', { severity: 'paused', kind: 'paused_colour', title: 'Paused for a colour change' })]
    ov.printers[1].group = 'check_needed'
    ov.printers[1].cards = [stripCard('sv08')]
    ov.printers[1].rank = 1
    home()
    const small = await screen.findByTestId('need-h3c')
    expect(within(small).getByTestId('printing-h3c')).toBeTruthy()
    expect(within(small).getByTestId('progress-stat').textContent).toContain('41%')
    expect(within(small).getByTestId('strip-h3c|recording_fault|').textContent).toContain('Paused for a colour change')
  })

  it('a card for an idle printer still replaces (nothing is printing to sit beside)', async () => {
    ov.printers[2].group = 'needs_you'
    ov.printers[2].rank = 0
    ov.printers[2].cards = [stripCard('u1', { placement: 'replace', title: 'Heater fault', severity: 'fault' })]
    home()
    const lead = await screen.findByTestId('lead-u1')
    expect(within(lead).getByTestId('lead-title').textContent).toBe('Heater fault')
  })

  it('a card whose only way out is on the printer says so prominently and draws no buttons', async () => {
    // MUTANT: draw the hub's buttons for a printer_only card and a dead button appears.
    ov.printers[1].group = 'check_needed'
    ov.printers[1].cards = [stripCard('sv08', { printerOnly: true, body: 'On the printer or in Bambu Handy: use filament from another slot, then Resume.', buttons: [{ action: 'resume', label: 'Resume', style: 'primary', confirm: null, args: null }] })]
    home()
    const strip = await screen.findByTestId('strip-sv08|recording_fault|')
    expect(strip.getAttribute('data-printer-only')).toBe('1')
    expect(within(strip).getByTestId('strip-body').textContent).toContain('Bambu Handy')
    expect(strip.querySelector('button')).toBeNull()
  })

  it('a hub that sends no placement still draws a running printer\'s card as a strip', async () => {
    ov.printers[1].group = 'check_needed'
    const c = stripCard('sv08')
    delete (c as any).placement
    delete (c as any).printerOnly
    ov.printers[1].cards = [c]
    home()
    expect(await screen.findByTestId('strip-sv08|recording_fault|')).toBeTruthy()
  })
})

describe('the truth of the figures', () => {
  it('an unknown finish says "Working it out" and draws no finish time or time left', async () => {
    // MUTANT: ignore finish_unknown and the 23 h header guess is drawn.
    card('sv08', { finish_unknown: true, eta_at: null })
    home()
    const lead = await tile('sv08')
    expect(within(lead).getByTestId('finish-unknown').textContent).toContain('Working it out')
    expect(lead.textContent).not.toContain('finishes')
    expect(lead.textContent).not.toMatch(/\d+ h \d+ m/)
  })

  it('the stage is said instead of 0%', async () => {
    card('sv08', { stage: 'Heating the bed', percent: 0 })
    home()
    const lead = await tile('sv08')
    const stat = within(lead).getByTestId('progress-stat')
    expect(stat.textContent).toContain('Heating the bed')
    expect(stat.textContent).not.toContain('0%')
  })

  it('a paused print says how long and what is hot, and the next pause is a line while printing', async () => {
    card('h3c', { state_key: 'paused', paused_line: 'Paused 3 h · nozzle cold, bed off', paused_reason: 'Paused for a colour change', paused_cold: true })
    card('sv08', { next_pause: { label: 'Colour change', at: new Date(Date.now() + 3_600_000).toISOString(), text: 'The colour change should come about 22:30.' } })
    ov.printers[0].cards = []
    home()
    const lead = await tile('sv08')
    expect(within(lead).getByTestId('next-pause-line').textContent).toBe('The colour change should come about 22:30.')
    const h3c = await tile('h3c')
    expect(within(h3c).getByTestId('paused-line').textContent).toBe('Paused 3 h · nozzle cold, bed off')
  })

  it('a paused print only says its bed is holding when the hub says the bed is hot', async () => {
    // MUTANT: say 'bed, holding' for every paused print. The U1 idles its bed OFF in a pause and the card claimed it was holding.
    card('h3c', { state_key: 'paused', bed_c: 26, paused_bed_hot: false, paused_line: 'Paused 3 h · nozzle cold, bed off', paused_cold: true })
    ov.printers[0].cards = []
    home()
    const off = await tile('h3c')
    expect(off.textContent).not.toContain('holding')
    expect(off.textContent).toContain('bed, off')
  })

  it('a paused print whose bed the hub says is hot says the bed is holding', async () => {
    card('h3c', { state_key: 'paused', bed_c: 60, paused_bed_hot: true, paused_line: 'Paused 3 h · nozzle cold, bed hot' })
    ov.printers[0].cards = []
    home()
    expect((await tile('h3c')).textContent).toContain('bed, holding')
  })

  it('a printer that cannot pause, resume or stop from the app is not offered those buttons on its own card', async () => {
    // MUTANT: drop `capabilities` from PrintButtons. The H3C (status, camera, files only) shows Resume and Stop and both fail.
    card('h3c', { state_key: 'paused', capabilities: ['status', 'camera', 'files'] })
    ov.printers[0].cards = []
    home()
    const h3c = await tile('h3c')
    expect(h3c.querySelector('[data-action="resume"]')).toBeNull()
    expect(h3c.querySelector('[data-action="stop"]')).toBeNull()
  })

  it('the reason line is not said again when the strip beneath already says it', async () => {
    // MUTANT: draw paused_reason whatever the cards say. The U1 says "Paused for a colour change" three times.
    card('h3c', { state_key: 'paused', paused_line: 'Paused 3 h · nozzle cold, bed off', paused_reason: 'Paused for a colour change. Swap the filament, then resume.' })
    ov.printers[0].cards = [stripCard('h3c', { severity: 'paused', kind: 'paused_colour', title: 'H3C paused for a colour change', body: 'Paused for a colour change. Swap the filament, then resume.' })]
    home()
    const h3c = await tile('h3c')
    expect(within(h3c).getByTestId('paused-line')).toBeTruthy()
    expect(within(h3c).queryByTestId('paused-reason')).toBeNull()
  })

  it('paused cold: "Check before resuming" leads and Resume steps back (secondary)', async () => {
    // MUTANT: drop `cold` from PrintButtons and Resume is the primary button of a print that cannot safely resume.
    card('sv08', { state_key: 'paused', paused_cold: true, paused_line: 'Paused 3 h · nozzle cold, bed off' })
    home()
    const lead = await tile('sv08')
    const buttons = within(within(lead).getByTestId('print-buttons')).getAllByRole('button')
    expect(buttons[0].textContent).toBe('Check before resuming')
    const resume = buttons.find((b) => b.textContent === 'Resume')!
    expect(resume.className).toContain('sec')
  })

  it('the material words are said once under the print name', async () => {
    card('sv08', { material_line: '3 colours' })
    home()
    const lead = await tile('sv08')
    expect(lead.textContent).toContain('Corkscrew tree ×6 · 3 colours')
  })
})

describe('done, take it off', () => {
  const makeDone = () => {
    ov.printers[2].group = 'done'
    card('u1', { done: true, done_line: 'Done: Spring newt · finished 2 h ago', state_key: 'complete' })
  }
  it('a finished print with the part still on the plate says so and offers Plate cleared, not Print something', async () => {
    // MUTANT: ignore `done` and the printer reads "Ready" with a Print something button, the next print landing on the part.
    makeDone()
    home()
    const row = await screen.findByTestId('ready-u1')
    expect(within(row).getByTestId('done-line').textContent).toBe('Done: Spring newt · finished 2 h ago')
    expect(within(row).getByTestId('done-instruction').textContent).toBe('Take the part off, then tap Plate cleared.')
    expect(within(row).queryByText('Print something')).toBeNull()
    expect(within(row).getByTestId('plate-cleared-u1')).toBeTruthy()
  })

  it('Plate cleared answers at once, tells the hub (not a printer) and refreshes', async () => {
    makeDone()
    home()
    const btn = await screen.findByTestId('plate-cleared-u1')
    fireEvent.click(btn)
    expect(btn.textContent).toBe('Sending…')
    await waitFor(() => expect(calls.some((c) => c.cmd === 'plate_cleared' && c.args.printerId === 'u1')).toBe(true))
    expect(calls.some((c) => c.cmd === 'printer_send' || c.cmd === 'printer_command')).toBe(false)
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'printers_overview').length).toBeGreaterThan(1))
  })

  it('an older hub (no route) is told plainly and nothing changes', async () => {
    plateAnswer = false
    makeDone()
    home()
    fireEvent.click(await screen.findByTestId('plate-cleared-u1'))
    expect((await screen.findByTestId('plate-note')).textContent).toBe('Your Mac needs updating before it can do this. Nothing changed.')
    expect(screen.getByTestId('plate-cleared-u1').textContent).toBe('Plate cleared')
    expect((screen.getByTestId('plate-cleared-u1') as HTMLButtonElement).disabled).toBe(false)
  })

  it('a failure says nothing changed and can be tried again', async () => {
    plateAnswer = 'throw'
    makeDone()
    home()
    fireEvent.click(await screen.findByTestId('plate-cleared-u1'))
    expect((await screen.findByTestId('plate-note')).textContent).toBe('Could not tell your Mac. Nothing changed. Try again.')
  })
})

describe('the printer page', () => {
  it('a done printer says take it off, offers Plate cleared, and does not claim nothing needs you', async () => {
    // MUTANT: drop the `done` branch and the page says "Nothing printing" with Print something over a part still on the plate.
    ov.printers[2].group = 'done'
    card('u1', { done: true, done_line: 'Done: Spring newt · finished 2 h ago', state_key: 'complete' })
    home()
    fireEvent.click((await screen.findByTestId('ready-u1')).querySelector('.rd-cardlink')!)
    const done = await screen.findByTestId('printer-done')
    expect(within(done).getByTestId('done-instruction').textContent).toBe('Take the part off, then tap Plate cleared.')
    expect(within(done).getByTestId('plate-cleared-u1')).toBeTruthy()
    expect(screen.queryByTestId('nothing-needs-you')).toBeNull()
    expect(screen.queryByTestId('nothing-printing')).toBeNull()
    expect(within(screen.getByTestId('printer-page')).getAllByTestId('rd-pill')[0].textContent).toBe('Done')
  })

  it('a running printer\'s card sits under the print, with the stage / pause / finish truth on the print itself', async () => {
    card('sv08', { finish_unknown: true, eta_at: null, stage: 'Auto bed levelling', percent: 0 })
    ov.printers[1].cards = [stripCard('sv08', { printerOnly: true, body: 'Open Bambu Handy and tap Resume.' })]
    home()
    fireEvent.click((await tile('sv08')).querySelector('.rd-cardlink')!)
    const page = await screen.findByTestId('printer-page')
    const stat = within(page).getByTestId('progress-stat')
    expect(stat.textContent).toContain('Auto bed levelling')
    expect(within(page).getByTestId('finish-unknown').textContent).toContain('Working it out')
    const strip = within(page).getByTestId('now-card')
    expect(strip.getAttribute('data-printer-only')).toBe('1')
    expect(strip.textContent).toContain('Open Bambu Handy and tap Resume.')
    expect(strip.querySelector('button')).toBeNull()
    // The strip comes AFTER the print in the page, never before it.
    expect(stat.compareDocumentPosition(strip) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    // An info strip leaves the pill on On track.
    expect(within(page).getAllByTestId('rd-pill')[0].textContent).toBe('On track')
  })
})

describe('what the sweeps pin (CI mac-sweep, 14 Dec)', () => {
  it('a paused printer with a card says Paused, never "Check needed", and still has a Resume with data-action="resume"', async () => {
    // MUTANT: drop the `paused` exception in pillFor -> the pill reads "Check needed"; drop data-action on Resume -> the sweep never finds it.
    card('sv08', { state_key: 'paused', paused_line: 'Paused 5 min' })
    ov.printers[1].group = 'needs_you'
    ov.printers[1].cards = [stripCard('sv08', { severity: 'paused', kind: 'paused_colour', title: 'Paused for a colour change' })]
    home()
    const lead = await screen.findByTestId('lead-sv08')
    expect(within(lead).getByTestId('rd-pill').textContent).toMatch(/^Paused/)
    expect(lead.querySelector('[data-action="resume"]')).toBeTruthy()
    expect(lead.querySelector('[data-action="stop"]')).toBeTruthy()
  })

  it('a printer in the needs-you column is drawn compact: no second picture, render or camera beside the Printing list', async () => {
    ov.printers[0].group = 'needs_you'
    ov.printers[0].cards = [stripCard('h3c', { severity: 'paused', title: 'Paused' })]
    ov.printers[0].rank = 5
    ov.printers[1].group = 'needs_you'
    ov.printers[1].cards = [stripCard('sv08', { severity: 'check', title: 'Check' })]
    ov.printers[1].rank = 1
    home()
    const small = await screen.findByTestId('need-h3c')
    expect(within(small).queryByTestId('hero-render')).toBeNull()
    expect(within(small).getByTestId('progress-stat')).toBeTruthy()
  })

  it('a paused printer\'s card still leads with its own action and says why in .rd-s (the Printers sweep reads both)', async () => {
    // MUTANT: put the print buttons before the strip, or drop rd-s from the strip body, and the sweep finds Resume first / no text.
    card('sv08', { state_key: 'paused' })
    ov.printers[1].group = 'needs_you'
    ov.printers[1].cards = [stripCard('sv08', { severity: 'paused', title: 'SV08 paused: filament ran out', body: 'Load more filament.', buttons: [{ action: 'load_filament', label: 'Load filament', style: 'primary', confirm: null, args: null }] })]
    home()
    const lead = await screen.findByTestId('lead-sv08')
    expect((lead.querySelector('[data-action]') as HTMLElement).dataset.action).toBe('load_filament')
    expect(lead.querySelector('.rd-s')!.textContent).toContain('Load more filament.')
  })
})

// A finish two or more days off leaves the row of figures for a line of its own. Dates are built from local calendar days,
// so the answer does not depend on the hour the test runs at.
describe('a finish on a later day has its own line', () => {
  const dayAt = (ahead: number, h: number, m: number) => {
    const d = new Date()
    d.setDate(d.getDate() + ahead)
    d.setHours(h, m, 0, 0)
    return d.toISOString()
  }
  const figures = (el: HTMLElement) => Array.from(el.querySelectorAll('.rd-stat:not([data-testid="finish-line"]) > span')).map((s) => s.textContent)

  for (const [ahead, words] of [[0, '23:59'], [1, '23:59 +1']] as const) {
    it(`${ahead === 0 ? 'today' : 'tomorrow'}: the finish stays in the row on the card and the page`, async () => {
      // MUTANT: draw the line for any finish, or drop the "+1", and this fails.
      card('sv08', { eta_at: dayAt(ahead, 23, 59) })
      home()
      const t = await tile('sv08')
      expect(figures(t)).toContain('finishes')
      expect(t.textContent).toContain(words)
      expect(within(t).queryByTestId('finish-line')).toBeNull()
      fireEvent.click(t.querySelector('.rd-cardlink')!)
      const page = await screen.findByTestId('printer-page')
      expect(figures(page)).toContain('finishes')
      expect(within(page).queryByTestId('finish-line')).toBeNull()
    })
  }

  it('three days off: the card and the page drop the figure and say the day on one line', async () => {
    // MUTANT: keep the finish figure in the row, or draw a bare time for a later day, and this fails.
    card('sv08', { eta_at: dayAt(3, 21, 38) })
    home()
    const t = await tile('sv08')
    expect(within(t).getByTestId('finish-line').textContent).toMatch(/^Finishes [A-Z][a-z]+day \d{1,2}(st|nd|rd|th) at 21:38$/)
    expect(figures(t)).not.toContain('finishes')
    fireEvent.click(t.querySelector('.rd-cardlink')!)
    const page = await screen.findByTestId('printer-page')
    expect(within(page).getByTestId('finish-line').textContent).toMatch(/^Finishes .+ at 21:38$/)
    expect(figures(page)).not.toContain('finishes')
    expect(within(page).getByTestId('timeline-ends').textContent).toContain(' at 21:38')
  })
})
