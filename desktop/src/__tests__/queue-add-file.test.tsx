// The Queue's "Add a file" and the reusable browser for the hub's Mac (the desktop mirrors the phone). Rust shapes every word and decides
// every choice; these tests pin what the screens DRAW from that shape and which commands a click sends. The rule that matters most is
// negative: looking around is reads, a check adds nothing, and nothing here ever starts a print.
//
// MUTATION lines (break the guarded code, watch this file go red, restore) are written above the test they cover.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let handlers: Record<string, (args: any) => unknown> = {}
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args?: any) => {
    calls.push({ cmd, args })
    const h = handlers[cmd]
    if (!h) {
      if (cmd === 'picture') return { dataUrl: null, source: null, reason: 'none' }
      if (cmd === 'thumbnail') return null
      throw new Error(`unexpected command ${cmd}`)
    }
    return h(args)
  },
}))

import Queue from '../Queue'
import { MacBrowser } from '../MacBrowser'
import type { CandidatesView, GcodeChoose, GcodeReview, MacFolderView, MacPlacesView, MacQuestion, MacRow, QueueView } from '../api'

const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)
const last = <T,>(xs: T[]): T => xs[xs.length - 1]
/** Commands that change something on the hub. Everything else on this screen is a read. */
const WRITES = ['mac_resolve', 'mac_answer', 'queue_candidate_add', 'queue_gcode_add', 'queue_gcode_open']
const NEVER = ['queue_start_entry', 'printer_command', 'printer_controls']

const empty = (): QueueView => ({
  ready: [], entries: [], queues: [], forecastBasis: null, oldHub: null, printersNote: null,
  empty: { title: 'Nothing lined up yet', message: 'The queue is your list of what to print next.' },
})

const cell = (r: Partial<MacRow> & { name: string }): MacRow => ({
  path: `/Users/alex/Downloads/${r.name}`, isDir: false, kind: null, tappable: true, dimmed: false, wantsPicture: false, detail: null, modified: null, ...r,
})
const places = (): MacPlacesView => ({
  searchPrompt: 'Search this folder',
  places: [
    { id: 'printerpilot', name: 'PrinterPilot', path: '/Users/alex/PrinterPilot', cloud: false },
    { id: 'downloads', name: 'Downloads', path: '/Users/alex/Downloads', cloud: false },
    { id: 'dropbox', name: 'Dropbox', path: '/Users/alex/Dropbox', cloud: true },
  ],
  sections: [
    { title: 'Your PrinterPilot folder', note: 'Everything you open, download or make is kept here until you delete it.', places: [{ id: 'printerpilot', name: 'PrinterPilot', path: '/Users/alex/PrinterPilot', cloud: false }] },
    { title: 'On your Mac', note: null, places: [{ id: 'downloads', name: 'Downloads', path: '/Users/alex/Downloads', cloud: false }] },
    { title: 'Cloud drives on your Mac', note: 'No folder for Google Drive, OneDrive or iCloud Drive was found on your Mac. A drive shows up here only when its app is installed on the Mac and syncing.', places: [{ id: 'dropbox', name: 'Dropbox', path: '/Users/alex/Dropbox', cloud: true }] },
  ],
})
const downloads = (): MacFolderView => ({
  path: '/Users/alex/Downloads', name: 'Downloads', up: null, crumbs: [{ name: 'Downloads', path: '/Users/alex/Downloads' }], truncated: null, empty: null,
  sorts: [{ id: 'name', label: 'Name' }, { id: 'date', label: 'Date modified' }],
  rows: [
    cell({ name: 'Wyverns', isDir: true }),
    cell({ name: 'plain.gcode', kind: 'gcode', wantsPicture: true, detail: '594 bytes · 2 hr. ago' }),
    cell({ name: 'Dragon Egg.3mf', kind: '3mf', wantsPicture: true }),
    cell({ name: 'notes.txt', tappable: false, dimmed: true, detail: '11 bytes' }),
  ],
})
const wyverns = (): MacFolderView => ({
  path: '/Users/alex/Downloads/Wyverns', name: 'Wyverns', up: '/Users/alex/Downloads', truncated: null, empty: null, sorts: downloads().sorts,
  crumbs: [{ name: 'Downloads', path: '/Users/alex/Downloads' }, { name: 'Wyverns', path: '/Users/alex/Downloads/Wyverns' }],
  rows: [cell({ name: 'wing.gcode', path: '/Users/alex/Downloads/Wyverns/wing.gcode', kind: 'gcode', wantsPicture: true })],
})
const question = (): MacQuestion => ({
  path: '/Users/alex/Downloads/plain.gcode', name: 'plain.gcode', title: 'Where should it live?', note: null,
  intro: 'This file is not in your PrinterPilot folder. What should happen to it?',
  options: [
    { choice: 'move', title: 'Move it to your PrinterPilot folder', consequence: 'The file leaves Downloads and lives in your PrinterPilot folder from now on.' },
    { choice: 'copy', title: 'Put a copy in your PrinterPilot folder', consequence: 'The original in Downloads is left untouched.' },
    { choice: 'leave', title: 'Leave it where it is', consequence: 'Nothing is moved or copied.' },
  ],
  footer: 'Your answer is remembered for this file. You can change it later from the Make tab.', notNow: 'Not now',
})
const ready = (): CandidatesView => ({
  heading: 'Ready to print', empty: null, chooseTitle: 'Choose a file', chooseDetail: 'From your Mac, or its Google Drive, Dropbox, OneDrive or iCloud Drive.',
  rows: [{ adaptJob: 'j1', name: 'owl nightlight', printerId: 'sv08-max', printerName: 'SV08 Max', sizeBytes: 2_700_004, detail: 'Prepared for SV08 Max, 2.7 MB', picture: '/v1/queue/candidates/j1/picture' }],
})
const choose = (): GcodeChoose => {
  const words = (n: string) => ({ text: `Checking this file against ${n}.`, hint: 'A big file can take a minute. You can add it now and the hub checks again when you press Start.', skip: 'Add without checking' })
  return {
    path: '/Users/alex/Downloads/plain.gcode', name: 'plain.gcode', title: 'Which printer?', headline: 'This file does not say which printer it was sliced for.', empty: null, failedAction: 'Choose a printer',
    rows: [
      { printerId: 'sv08-max', printerName: 'SV08 Max', madeForThis: null, warning: null, checking: words('SV08 Max') },
      { printerId: 'u1', printerName: 'Snapmaker U1', madeForThis: null, warning: null, checking: words('Snapmaker U1') },
    ],
  }
}
const review = (stop = false): GcodeReview => ({
  printerId: 'u1', printerName: 'Snapmaker U1', headline: 'This should print. 1 thing is worth a look first.', wouldBeStopped: stop,
  findings: [{ sentence: 'This file says it was prepared for Sovol SV08 MAX, and you are sending it to a Snapmaker U1.', fix: 'If that is deliberate, carry on.' }],
  note: 'Adding it only puts it in your queue. Nothing is sent to Snapmaker U1 until you press Start.', addAnyway: 'Add it anyway', chooseAnother: 'Choose another printer',
})

beforeEach(() => {
  calls.length = 0
  handlers = {
    queue_view: () => empty(),
    queue_candidates: () => ready(),
    mac_places: () => places(),
    mac_folder: (a) => (a.path === '/Users/alex/Downloads/Wyverns' ? wyverns() : downloads()),
    mac_arrange: (a) => ({ rows: a.rows, empty: null }),
    queue: () => empty(),
  }
})
afterEach(() => cleanup())

async function openAdd() {
  render(<Queue />)
  fireEvent.click(await screen.findByTestId('queue-add-file-open'))
  await screen.findByTestId('queue-add-file')
}

async function browseTo(file: string) {
  await openAdd()
  fireEvent.click(await screen.findByTestId('queue-choose-file'))
  fireEvent.click(await screen.findByTestId('mac-place-downloads'))
  fireEvent.click(await screen.findByTestId(`mac-row-${file}`))
}

describe('Ready to print', () => {
  // MUTATION: drop the `view.rows` map in QueueAdd, or call queue_candidate_add with the row's printerId instead of the chosen option.
  it('lists the prepared files, asks which queue, adds with exactly that queue and starts nothing', async () => {
    handlers.queue_candidate_options = () => ({
      mode: 'queue', heading: 'Which queue?', selected: 'q-sv08', none: null, confirm: 'Add to the queue', working: 'Adding...', footer: 'Adding it does not start anything. When a printer is free, the app asks first.',
      options: [{ id: 'q-sv08', label: 'SV08 Max', detail: null }, { id: 'q-all', label: 'All printers', detail: 'Feeds all printers' }],
    })
    handlers.queue_candidate_add = () => ({ text: 'Added Owl Nightlight to All printers.' })
    await openAdd()
    expect(screen.getByText('Ready to print')).toBeTruthy()
    const row = await screen.findByTestId('queue-candidate-j1')
    expect(row.textContent).toContain('owl nightlight')
    expect(row.textContent).toContain('Prepared for SV08 Max, 2.7 MB')
    // its picture is the hub's own picture route for that prepared file
    await waitFor(() => expect(sent('picture').some((c) => c.args.address === '/v1/queue/candidates/j1/picture')).toBe(true))
    fireEvent.click(row)
    expect(await screen.findByText('Which queue?')).toBeTruthy()
    // the first queue is chosen until he picks another; he picks the second
    fireEvent.click(screen.getByTestId('queue-target-q-all'))
    fireEvent.click(screen.getByTestId('queue-candidate-confirm'))
    expect((await screen.findByTestId('queue-added')).textContent).toBe('Added Owl Nightlight to All printers.')
    expect(sent('queue_candidate_options')[0].args).toEqual({ printerId: 'sv08-max', printerName: 'SV08 Max' })
    expect(sent('queue_candidate_add')).toEqual([{ cmd: 'queue_candidate_add', args: { adaptJob: 'j1', mode: 'queue', choice: 'q-all' } }])
    for (const never of NEVER) expect(sent(never)).toHaveLength(0)
    expect(sent('queue_view').length).toBeGreaterThan(1)
  })

  it('says why when there is nothing ready, and when the hub cannot add it', async () => {
    handlers.queue_candidates = () => ({ ...ready(), rows: [], empty: 'Files you have already prepared for a printer will be listed here, ready to add.' })
    await openAdd()
    expect((await screen.findByTestId('queue-add-empty')).textContent).toContain('Files you have already prepared')
    cleanup()
    calls.length = 0
    handlers.queue_candidates = () => ready()
    handlers.queue_candidate_options = () => ({ mode: 'printer', heading: 'Where can it print?', selected: 'any', none: null, confirm: 'Add to the queue', working: 'Adding...', footer: 'x', options: [{ id: 'any', label: 'Any Sovol SV08 Max', detail: 'Whichever one is free first.' }] })
    handlers.queue_candidate_add = () => {
      throw new Error('That prepared file is not available any more. Prepare it again, then add it to the queue.')
    }
    await openAdd()
    fireEvent.click(await screen.findByTestId('queue-candidate-j1'))
    await screen.findByText('Where can it print?')
    fireEvent.click(screen.getByTestId('queue-candidate-confirm'))
    expect((await screen.findByTestId('queue-candidate-problem')).textContent).toContain('not available any more')
    expect(sent('queue_candidate_add')[0].args).toEqual({ adaptJob: 'j1', mode: 'printer', choice: 'any' })
    // C8: the message says "Prepare it again", so the button is there and takes him to choosing the file to prepare.
    // MUTATION: drop the Prepare again button from CandidateAdd -> red.
    fireEvent.click(screen.getByTestId('queue-candidate-prepare-again'))
    await waitFor(() => expect(screen.queryByTestId('queue-candidate-problem')).toBeNull())
  })

  it('a queue that cannot take the file is not offered; the screen says what to do instead of an empty list', async () => {
    handlers.queue_candidate_options = () => ({ mode: 'queue', heading: 'Which queue?', selected: null, confirm: 'Add to the queue', working: 'Adding...', footer: 'x', options: [], none: 'None of your queues feeds a printer this file was prepared for. Add a queue for SV08 Max in Manage queues.' })
    await openAdd()
    fireEvent.click(await screen.findByTestId('queue-candidate-j1'))
    expect((await screen.findByTestId('queue-candidate-none')).textContent).toContain('Add a queue for SV08 Max')
    expect((screen.getByTestId('queue-candidate-confirm') as HTMLButtonElement).disabled).toBe(true)
  })
})

describe('browsing the hub\'s Mac', () => {
  // MUTATION: call mac_resolve when a FOLDER row is clicked, or call it while rendering a file row.
  it('shows the places, opens a folder and goes into another, asking the hub only to read', async () => {
    await openAdd()
    fireEvent.click(await screen.findByTestId('queue-choose-file'))
    const first = await screen.findByTestId('mac-section-Your PrinterPilot folder')
    expect(first.textContent).toContain('Everything you open, download or make is kept here until you delete it.')
    expect(screen.getByTestId('mac-section-Cloud drives on your Mac').textContent).toContain('No folder for Google Drive, OneDrive or iCloud Drive was found on your Mac.')
    fireEvent.click(screen.getByTestId('mac-place-downloads'))
    await screen.findByTestId('mac-row-Wyverns')
    expect(sent('mac_folder')[0].args.path).toBe('/Users/alex/Downloads')
    expect(sent('mac_folder')[0].args.accepts).toEqual(['gcode', '3mf', 'stl'])
    expect(sent('mac_folder')[0].args.places).toHaveLength(3)
    fireEvent.click(screen.getByTestId('mac-row-Wyverns'))
    await screen.findByTestId('mac-row-wing.gcode')
    expect(sent('mac_folder')[1].args.path).toBe('/Users/alex/Downloads/Wyverns')
    expect(screen.getByTestId('mac-crumbs').textContent).toContain('Downloads')
    expect(screen.getByTestId('mac-crumbs').textContent).toContain('Wyverns')
    // Back goes up one folder, to the path Rust named
    fireEvent.click(screen.getByTestId('mac-back'))
    await waitFor(() => expect(sent('mac_folder')).toHaveLength(3))
    expect(sent('mac_folder')[2].args.path).toBe('/Users/alex/Downloads')
    // Looking is reading: not one write was sent.
    for (const w of WRITES) expect(sent(w), w).toHaveLength(0)
  })

  it('a file the screen cannot use is shown dimmed and cannot be pressed; search and sort are Rust\'s', async () => {
    handlers.mac_arrange = (a) => ({ rows: a.rows.filter((r: MacRow) => r.name.toLowerCase().includes(a.query.toLowerCase())), empty: null })
    await openAdd()
    fireEvent.click(await screen.findByTestId('queue-choose-file'))
    fireEvent.click(await screen.findByTestId('mac-place-downloads'))
    const notes = (await screen.findByTestId('mac-row-notes.txt')) as HTMLButtonElement
    expect(notes.disabled).toBe(true)
    expect(notes.getAttribute('data-dimmed')).toBe('true')
    expect((screen.getByTestId('mac-row-plain.gcode') as HTMLButtonElement).disabled).toBe(false)
    fireEvent.change(screen.getByTestId('mac-search'), { target: { value: 'egg' } })
    await waitFor(() => expect(screen.queryByTestId('mac-row-plain.gcode')).toBeNull())
    expect(screen.getByTestId('mac-row-Dragon Egg.3mf')).toBeTruthy()
    expect(last(sent('mac_arrange')).args).toMatchObject({ sort: 'name', query: 'egg' })
    fireEvent.change(screen.getByTestId('mac-sort'), { target: { value: 'date' } })
    await waitFor(() => expect(last(sent('mac_arrange')).args.sort).toBe('date'))
    // the hub was not asked for the folder again to re-sort it
    expect(sent('mac_folder')).toHaveLength(1)
    // the rows go to Rust as Rust made them: the pressed state is Rust's, not computed here
    expect(last(sent('mac_arrange')).args.rows).toHaveLength(4)
  })

  it('says it in words when the hub cannot show the files, and Try again asks again', async () => {
    let n = 0
    handlers.mac_places = () => {
      n += 1
      if (n === 1) throw new Error("This hub can't show the files on your Mac yet. Update the hub on your Mac to browse them.")
      return places()
    }
    await openAdd()
    fireEvent.click(await screen.findByTestId('queue-choose-file'))
    const msg = await screen.findByTestId('mac-unavailable')
    expect(msg.textContent).toContain("Your Mac's files aren't available")
    expect(msg.textContent).toContain('Update the hub on your Mac')
    fireEvent.click(within(msg).getByText('Try again'))
    expect(await screen.findByTestId('mac-section-On your Mac')).toBeTruthy()
  })

  it('a folder the hub refuses keeps the last folder on screen under the hub\'s own words', async () => {
    await openAdd()
    fireEvent.click(await screen.findByTestId('queue-choose-file'))
    fireEvent.click(await screen.findByTestId('mac-place-downloads'))
    await screen.findByTestId('mac-row-Wyverns')
    handlers.mac_folder = () => {
      throw new Error('That folder is not there any more. Go back and pick it again.')
    }
    fireEvent.click(screen.getByTestId('mac-row-Wyverns'))
    expect((await screen.findByTestId('mac-problem')).textContent).toBe('That folder is not there any more. Go back and pick it again.')
    expect(screen.getByTestId('mac-row-plain.gcode')).toBeTruthy()
  })
})

describe('choosing a file: where should it live?', () => {
  // MUTATION: call mac_answer on the file press instead of on a choice, or hand the file on before the answer.
  it('asks first, moves nothing until a choice is pressed, then hands the file on at the place the hub says', async () => {
    handlers.mac_resolve = () => ({ kind: 'ask', question: question() })
    handlers.mac_answer = () => ({ kind: 'done', path: '/Users/alex/PrinterPilot/plain.gcode', name: 'plain.gcode', notes: [] })
    handlers.queue_gcode_open = () => ({ kind: 'choose', choose: choose() })
    await browseTo('plain.gcode')
    const q = await screen.findByTestId('mac-question')
    expect(q.textContent).toContain('This file is not in your PrinterPilot folder. What should happen to it?')
    expect(screen.getByTestId('mac-choice-move').textContent).toContain('The file leaves Downloads')
    expect(screen.getByTestId('mac-question-not-now').textContent).toBe('Not now')
    expect(sent('mac_resolve')).toEqual([{ cmd: 'mac_resolve', args: { path: '/Users/alex/Downloads/plain.gcode', name: 'plain.gcode' } }])
    expect(sent('mac_answer')).toHaveLength(0)
    expect(sent('queue_gcode_open')).toHaveLength(0)
    fireEvent.click(screen.getByTestId('mac-choice-copy'))
    await screen.findByTestId('queue-gcode-flow')
    expect(sent('mac_answer')).toEqual([{ cmd: 'mac_answer', args: { path: '/Users/alex/Downloads/plain.gcode', name: 'plain.gcode', choice: 'copy' } }])
    // the G-code flow works on the file where it NOW lives
    // Waited for: the G-code screen asks for its file in an effect just after it is drawn (a loaded run lost this race).
    await waitFor(() => expect(sent('queue_gcode_open')).toEqual([{ cmd: 'queue_gcode_open', args: { path: '/Users/alex/PrinterPilot/plain.gcode', name: 'plain.gcode' } }]))
  })

  it('"Not now" leaves everything as it was, and a name clash is said before moving on', async () => {
    handlers.mac_resolve = () => ({ kind: 'ask', question: question() })
    handlers.mac_answer = () => ({ kind: 'done', path: '/Users/alex/PrinterPilot/plain (2).gcode', name: 'plain (2).gcode', notes: ['A file called plain.gcode was already in the folder, so this one was saved as plain (2).gcode. Nothing was replaced.'] })
    handlers.queue_gcode_open = () => ({ kind: 'choose', choose: choose() })
    await browseTo('plain.gcode')
    fireEvent.click(await screen.findByTestId('mac-question-not-now'))
    expect(await screen.findByTestId('mac-row-plain.gcode')).toBeTruthy()
    expect(sent('mac_answer')).toHaveLength(0)
    fireEvent.click(screen.getByTestId('mac-row-plain.gcode'))
    fireEvent.click(await screen.findByTestId('mac-choice-copy'))
    expect((await screen.findByTestId('mac-question-note')).textContent).toContain('Nothing was replaced.')
    expect(sent('queue_gcode_open')).toHaveLength(0)
    fireEvent.click(screen.getByTestId('mac-question-continue'))
    await screen.findByTestId('queue-gcode-flow')
    expect(sent('queue_gcode_open')[0].args).toEqual({ path: '/Users/alex/PrinterPilot/plain (2).gcode', name: 'plain (2).gcode' })
  })

  it('a refused answer shows the hub\'s words and stays on the question', async () => {
    handlers.mac_resolve = () => ({ kind: 'ask', question: question() })
    handlers.mac_answer = () => ({ kind: 'failed', message: 'You already chose what to do with this file. Reset that choice for the file first, then choose again.' })
    await browseTo('plain.gcode')
    fireEvent.click(await screen.findByTestId('mac-choice-leave'))
    expect((await screen.findByTestId('mac-question-problem')).textContent).toContain('You already chose')
    expect(screen.getByTestId('mac-question')).toBeTruthy()
  })

  it('a refusal to open the file shows on the folder, and nothing is handed on', async () => {
    handlers.mac_resolve = () => ({ kind: 'failed', message: 'That file is not there any more. Go back and pick it again.' })
    await browseTo('plain.gcode')
    expect((await screen.findByTestId('mac-problem')).textContent).toContain('not there any more')
    expect(sent('queue_gcode_open')).toHaveLength(0)
  })

  it('a 3MF is prepared first: the Prepare flow opens on the file, and nothing is queued by choosing it', async () => {
    handlers.mac_resolve = () => ({ kind: 'use', path: '/Users/alex/PrinterPilot/Dragon Egg.3mf', name: 'Dragon Egg.3mf' })
    handlers.make_open = () => new Promise(() => {})
    await browseTo('Dragon Egg.3mf')
    await screen.findByTestId('queue-prepare-chosen')
    await waitFor(() => expect(sent('make_open')).toHaveLength(1))
    expect(sent('make_open')[0].args).toMatchObject({ path: '/Users/alex/PrinterPilot/Dragon Egg.3mf' })
    expect(sent('queue_gcode_open')).toHaveLength(0)
    for (const w of ['queue_gcode_add', 'queue_candidate_add']) expect(sent(w)).toHaveLength(0)
  })
})

describe('a G-code file', () => {
  const choice = async () => {
    handlers.mac_resolve = () => ({ kind: 'use', path: '/Users/alex/Downloads/plain.gcode', name: 'plain.gcode' })
    handlers.queue_gcode_open = () => ({ kind: 'choose', choose: choose() })
    await browseTo('plain.gcode')
    await screen.findByTestId('gcode-made-for-u1')
  }

  // MUTATION: call queue_gcode_add when the file is opened even though it named a printer's worth of choices, or ask when it said.
  it('that names one of your printers goes in without a question', async () => {
    handlers.mac_resolve = () => ({ kind: 'use', path: '/Users/alex/Downloads/plain.gcode', name: 'plain.gcode' })
    handlers.queue_gcode_open = () => ({ kind: 'added', text: 'This file says it was made for SV08 Max, so it went into the queue for SV08 Max.' })
    await browseTo('plain.gcode')
    expect((await screen.findByTestId('queue-added')).textContent).toBe('This file says it was made for SV08 Max, so it went into the queue for SV08 Max.')
    expect(sent('queue_gcode_check')).toHaveLength(0)
    expect(sent('queue_gcode_add')).toHaveLength(0)
    expect(screen.queryByTestId('queue-gcode-flow')).toBeNull()
  })

  it('that does not say asks which printer, with the hub\'s sentence, and adds nothing by asking', async () => {
    await choice()
    expect(screen.getByTestId('gcode-headline').textContent).toBe('This file does not say which printer it was sliced for.')
    expect(screen.getByTestId('gcode-made-for-sv08-max').textContent).toContain('SV08 Max')
    expect(sent('queue_gcode_add')).toHaveLength(0)
    expect(sent('queue_gcode_check')).toHaveLength(0)
  })

  // MUTATION: add the file when the review is shown, or show nothing when the report has a finding.
  it('picking a printer runs the check; a warning is shown with the hub\'s words and nothing is added until "Add it anyway"', async () => {
    handlers.queue_gcode_check = () => ({ kind: 'review', review: review() })
    handlers.queue_gcode_add = () => ({ text: 'Added plain.gcode to the queue for Snapmaker U1.' })
    await choice()
    fireEvent.click(screen.getByTestId('gcode-made-for-u1'))
    expect((await screen.findByTestId('gcode-review-headline')).textContent).toBe('This should print. 1 thing is worth a look first.')
    expect(screen.getByTestId('gcode-review').textContent).toContain('If that is deliberate, carry on.')
    expect(screen.getByTestId('gcode-review').textContent).toContain('Nothing is sent to Snapmaker U1 until you press Start.')
    expect(sent('queue_gcode_check')).toEqual([{ cmd: 'queue_gcode_check', args: { path: '/Users/alex/Downloads/plain.gcode', printerId: 'u1' } }])
    expect(sent('queue_gcode_add')).toHaveLength(0)
    fireEvent.click(screen.getByTestId('gcode-add-anyway'))
    expect((await screen.findByTestId('queue-added')).textContent).toBe('Added plain.gcode to the queue for Snapmaker U1.')
    expect(sent('queue_gcode_add')).toEqual([{ cmd: 'queue_gcode_add', args: { path: '/Users/alex/Downloads/plain.gcode', name: 'plain.gcode', printerId: 'u1' } }])
    for (const never of NEVER) expect(sent(never)).toHaveLength(0)
  })

  it('"Choose another printer" goes back to the list and adds nothing; the next printer is checked on its own', async () => {
    handlers.queue_gcode_check = (a) => (a.printerId === 'u1' ? { kind: 'review', review: review() } : { kind: 'clean' })
    handlers.queue_gcode_add = () => ({ text: 'Added plain.gcode to the queue for SV08 Max.' })
    await choice()
    fireEvent.click(screen.getByTestId('gcode-made-for-u1'))
    fireEvent.click(await screen.findByTestId('gcode-choose-another'))
    expect(await screen.findByTestId('gcode-made-for-sv08-max')).toBeTruthy()
    expect(sent('queue_gcode_add')).toHaveLength(0)
    // the right one is clean: it is added at once, for that printer
    fireEvent.click(screen.getByTestId('gcode-made-for-sv08-max'))
    await screen.findByTestId('queue-added')
    expect(sent('queue_gcode_check').map((c) => c.args.printerId)).toEqual(['u1', 'sv08-max'])
    expect(sent('queue_gcode_add')).toHaveLength(1)
    expect(sent('queue_gcode_add')[0].args.printerId).toBe('sv08-max')
  })

  // MUTATION: drop the `pick.current` guard in GcodeFlow.check -> the late clean check adds a second time.
  it('"Add without checking" while the check is still running adds once, and the late check cannot add it again', async () => {
    let finish: (v: unknown) => void = () => {}
    handlers.queue_gcode_check = () => new Promise((r) => (finish = r))
    handlers.queue_gcode_add = () => ({ text: 'Added plain.gcode to the queue for Snapmaker U1.' })
    await choice()
    fireEvent.click(screen.getByTestId('gcode-made-for-u1'))
    expect((await screen.findByTestId('gcode-checking')).textContent).toContain('Checking this file against Snapmaker U1.')
    expect(screen.getByTestId('gcode-checking').textContent).toContain('A big file can take a minute.')
    fireEvent.click(screen.getByTestId('gcode-skip-check'))
    await screen.findByTestId('queue-added')
    // the check comes back clean AFTER the file was added
    await act(async () => finish({ kind: 'clean' }))
    expect(sent('queue_gcode_add')).toHaveLength(1)
  })

  it('a refused add says why in the hub\'s words and offers to choose a printer again', async () => {
    handlers.queue_gcode_check = () => ({ kind: 'clean' })
    handlers.queue_gcode_add = () => {
      throw new Error('The hub could not add that file.')
    }
    await choice()
    fireEvent.click(screen.getByTestId('gcode-made-for-sv08-max'))
    expect((await screen.findByTestId('gcode-problem')).textContent).toBe('The hub could not add that file.')
    fireEvent.click(screen.getByTestId('gcode-failed-action'))
    expect(await screen.findByTestId('gcode-made-for-u1')).toBeTruthy()
    expect(screen.queryByTestId('queue-added')).toBeNull()
  })
})

describe('the browser is reusable', () => {
  it('hands the chosen file to whatever the caller passed in, and only accepts what the caller asked for', async () => {
    handlers.mac_resolve = () => ({ kind: 'use', path: '/Users/alex/Downloads/Dragon Egg.3mf', name: 'Dragon Egg.3mf' })
    const chose = vi.fn()
    render(<MacBrowser title="Open a file" accepts={['3mf']} onChoose={chose} onClose={() => {}} />)
    fireEvent.click(await screen.findByTestId('mac-place-downloads'))
    fireEvent.click(await screen.findByTestId('mac-row-Dragon Egg.3mf'))
    await waitFor(() => expect(chose).toHaveBeenCalledTimes(1))
    expect(chose).toHaveBeenCalledWith({ path: '/Users/alex/Downloads/Dragon Egg.3mf', name: 'Dragon Egg.3mf', kind: '3mf' })
    expect(sent('mac_folder')[0].args.accepts).toEqual(['3mf'])
    expect(sent('queue_view')).toHaveLength(0)
  })
})

describe('the words', () => {
  it('never calls the computer the app runs on "this Mac"', async () => {
    handlers.mac_resolve = () => ({ kind: 'ask', question: question() })
    await browseTo('plain.gcode')
    await screen.findByTestId('mac-question')
    expect(document.body.textContent).not.toMatch(/this Mac/)
    expect(document.body.textContent).toContain('Make tab')
  })
})
