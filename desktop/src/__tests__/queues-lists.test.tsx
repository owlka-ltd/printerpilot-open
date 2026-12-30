// Named queues and lists on the Mac. Rust shapes every word and number; these tests pin what the screens DRAW from that shape
// and which commands a click sends. Every test records the commands it sent, because the rule that matters most here is
// negative: adding, moving, reordering, renaming, managing and refreshing NEVER start a print. The only start is
// `queue_start_entry`, and it is sent by the Start button on a Ready card and nowhere else.
//
// MUTATION lines (each: break the guarded code, watch this file go red, restore) are written above the test they cover.
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let handlers: Record<string, (args: any) => unknown> = {}
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args?: any) => {
    calls.push({ cmd, args })
    // The Printers screen reads cards and Needs-you rows in one call; these tests only supply the cards.
    if (cmd === 'printers_screen' && handlers.printers && !handlers.printers_screen) return { cards: await handlers.printers(args), needsYou: [] }
    const h = handlers[cmd]
    if (!h) {
      if (cmd === 'picture') return { dataUrl: null, source: null, reason: 'none' }
      throw new Error(`unexpected command ${cmd}`)
    }
    return h(args)
  },
}))

import Queue from '../Queue'
import Lists from '../Lists'
import Printers from '../Printers'
import { AddTo } from '../AddTo'
import type { ListsView, PrinterCard, QueueEntry, QueueSection, QueueView } from '../api'

const sent = (cmd: string) => calls.filter((c) => c.cmd === cmd)
const OLD_HUB = 'Your hub is older than this version of PrinterPilot and does not have named queues and lists yet. Update the hub on your hub computer, then try again.'

const plan = (over: Partial<NonNullable<QueueEntry['plan']>> = {}) => ({
  printerName: 'SV08 Max', timeText: '3h 21m on SV08 Max', timeBasis: "The slicer's estimate.", gramsText: '164 g', doneText: 'Done by Wed 21 Oct, 11:21',
  colours: [
    { needHex: '#FF0000', needType: 'PLA', loadedHex: '#EE1111', loadedName: 'Red PLA', fits: true },
    { needHex: '#00FF00', needType: 'PLA', loadedHex: '#0000FF', loadedName: 'Blue PLA', fits: false },
  ],
  colourNote: null, warnings: ['Colour 2 wants green; Blue PLA is loaded.'], ...over,
})
const entry = (id: string, name: string, q: string, position: number, over: Partial<QueueEntry> = {}): QueueEntry => ({
  id, position, name, target: 'Prints on any printer that can take it', sizeText: '3.4 MB', transfer: null, problem: null,
  canMoveUp: position > 1, canMoveDown: true, canRemove: true, queueId: q, kind: 'file', startable: true, needs: null,
  libraryId: null, url: null, site: null, plan: null, ...over,
})
const section = (id: string, name: string, feeds: string, ids: string[], done: string | null = null): QueueSection => ({
  id, name, feedsText: feeds, allPrinters: feeds === 'Feeds all printers', printerIds: [], doneText: done, implicit: true, entryIds: ids,
})
const named = (over: Partial<QueueView> = {}): QueueView => ({
  ready: [],
  entries: [
    entry('E1', 'Owl Nightlight', 'q-sv08', 1, { plan: plan() }),
    entry('E2', 'Dragon Wing', 'q-sv08', 2, { canMoveDown: false }),
    entry('E3', 'Desk Vase', 'q-all', 1, { kind: 'model', startable: false, libraryId: 'lib-vase', needs: 'Not prepared yet. Prepare it for SV08 Max and the prepared file takes this place in the queue.', canMoveUp: false, canMoveDown: true }),
    entry('E4', 'Cable Hook', 'q-all', 2, { kind: 'link', startable: false, url: 'https://makerworld.com/en/models/55', site: 'MakerWorld', needs: 'A link only. Download it and prepare it.', canMoveDown: false }),
  ],
  queues: [
    section('q-sv08', 'SV08 Max', 'Feeds SV08 Max', ['E1', 'E2'], 'Everything done by Wed 21 Oct, 14:20'),
    section('q-all', 'All printers', 'Feeds all printers', ['E3', 'E4'], 'Done by Thu 22 Oct, 09:00. Not counting 2 jobs not prepared or not timed yet.'),
    section('q-gifts', 'Gifts', 'Feeds SV08 Max and Snapmaker U1', []),
  ],
  forecastBasis: 'If each job is started as soon as the one before it finishes. Nothing in a queue starts on its own.',
  oldHub: null, empty: null, printersNote: null, ...over,
})

beforeEach(() => {
  calls.length = 0
  handlers = {}
})
afterEach(() => cleanup())

describe('the Queue tab, one section per queue', () => {
  // MUTATION: render `view.entries` flat again (drop the view.queues.map) -> the section assertions fail.
  it('draws his queues in his order with what they feed, when they finish, the basis once, and each job numbered inside its queue', async () => {
    handlers.queue_view = () => named()
    render(<Queue />)
    const first = await screen.findByTestId('queue-section-q-sv08')
    const heads = screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)
    expect(heads).toEqual(['SV08 Max', 'All printers', 'Gifts'])
    expect(within(first).getByText('Feeds SV08 Max')).toBeTruthy()
    expect(screen.getByTestId('queue-done-q-sv08').textContent).toBe('Everything done by Wed 21 Oct, 14:20')
    expect(screen.getByTestId('queue-done-q-all').textContent).toBe('Done by Thu 22 Oct, 09:00. Not counting 2 jobs not prepared or not timed yet.')
    expect(screen.getAllByTestId('queue-basis')).toHaveLength(1)
    expect(screen.getByTestId('queue-basis').textContent).toContain('as soon as the one before it finishes')
    // numbered inside their own queue: the first job of "All printers" is number 1, not 3
    expect(within(screen.getByTestId('queue-entry-E3')).getByLabelText('Number 1')).toBeTruthy()
    expect(within(screen.getByTestId('queue-entry-E2')).getByLabelText('Number 2')).toBeTruthy()
    expect(screen.getByTestId('queue-section-empty-q-gifts')).toBeTruthy()
  })

  // MUTATION: drop the plan block in Row (meta / Swatches) -> fails.
  it('shows time, weight, the colour needed against what is loaded, and the hub warning on a row', async () => {
    handlers.queue_view = () => named()
    render(<Queue />)
    const plan1 = await screen.findByTestId('queue-plan-E1')
    expect(plan1.textContent).toContain('3h 21m on SV08 Max')
    expect(plan1.textContent).toContain('164 g')
    const sw = screen.getByTestId('queue-colours-E1')
    expect(sw.querySelectorAll('.mw-swatch')).toHaveLength(4)
    expect((sw.querySelectorAll('.mw-swatch')[0] as HTMLElement).style.background).toBe('rgb(255, 0, 0)')
    expect(sw.querySelectorAll('.queue-pair.poor')).toHaveLength(1)
    expect(screen.getByTestId('queue-warning-E1').textContent).toBe('Colour 2 wants green; Blue PLA is loaded.')
    // a job with no plan from the hub shows its size and nothing invented: no time, no weight, no colours
    expect(screen.getByTestId('queue-plan-E2').textContent).toBe('3.4 MB')
    expect(screen.queryByTestId('queue-colours-E2')).toBeNull()
  })

  // MUTATION: show Prepare for every row, or draw needs for startable ones -> fails.
  it('a model or link says it needs preparing and offers Prepare, never Start', async () => {
    handlers.queue_view = () => named()
    render(<Queue />)
    await screen.findByTestId('queue-needs-E3')
    expect(screen.getByTestId('queue-needs-E3').textContent).toContain('Needs preparing.')
    expect(screen.getByTestId('queue-prepare-E3').textContent).toBe('Prepare')
    expect(screen.getByTestId('queue-prepare-E4').textContent).toBe('Open page')
    expect(screen.queryByTestId('queue-needs-E1')).toBeNull()
    expect(screen.queryByTestId('queue-prepare-E1')).toBeNull()
    expect(screen.queryByText('Start')).toBeNull()
  })

  // MUTATION: drop `replaces` from onQueue in PrepareSheet/Prepare (pass null) -> the make_queue assertion fails.
  it('Prepare opens the existing Make flow on the model and queues the sliced file in the model rows place (replaces)', async () => {
    const flow = {
      session: 7, name: 'Desk Vase', path: '/lib/Desk Vase.3mf', phase: 'plan', loading: null, sentence: null, noOrigin: null, rows: [], colour: null,
      working: null, refusal: null, failure: null, unavailable: null, canGoBack: false,
      tools: { canSliceYourself: false, sliceLabel: '', sliceNote: '', modelsLabel: 'Open in Models', modelsNote: '' },
      plan: { title: 'Desk Vase', prepared: true, notSlicedYet: null, picture: { path: null, address: null, caption: '' }, metrics: [], changeCount: null, bigChanges: [], warnings: [], sections: [], slicing: null, sliceProblem: null, canSlice: false, copies: null, queue: { label: 'Add to the queue', done: false, note: null, problem: null }, viewModel: null, viewLayers: null, printerId: 'sv08' },
    }
    handlers.queue_view = () => named()
    handlers.modelwork_library = () => ({ models: [{ id: 'lib-vase', name: 'Desk Vase', format: '3MF', detail: '', problem: null, path: '/lib/Desk Vase.3mf' }], countText: '1', empty: null, stepFiles: [], designs: [], othersNote: null, unreadableNote: null })
    handlers.make_open = () => flow
    handlers.make_queue = () => ({ ...flow, plan: { ...flow.plan, queue: { label: 'Added', done: true, note: null, problem: null } } })
    handlers.make_close = () => null
    handlers.queue_choices = () => []
    render(<Queue />)
    fireEvent.click(await screen.findByTestId('queue-prepare-E3'))
    expect(sent('make_open')).toHaveLength(0)
    fireEvent.click(await screen.findByTestId('make-queue'))
    await waitFor(() => expect(sent('make_queue')).toHaveLength(1))
    expect(sent('make_open')[0].args).toEqual({ path: '/lib/Desk Vase.3mf', name: 'Desk Vase' })
    expect(sent('make_queue')[0].args).toEqual({ session: 7, replaces: 'E3', queue: null })
    expect(screen.queryByTestId('make-queue-pick')).toBeNull() // the row already has its queue
  })

  it('a Ready card keeps Start as a button press, and nothing starts until the press', async () => {
    const v = named({ ready: [{ entryId: 'E1', printerId: 'sv08', busy: false, message: 'SV08 Max is free. Start Owl Nightlight?', transfer: null, notes: [], problem: null, caption: 'Check the bed is clear first.', queueName: 'SV08 Max' }] })
    handlers.queue_view = () => v
    handlers.queue_start_entry = () => ({ view: v, problem: null })
    render(<Queue />)
    await screen.findByTestId('queue-ready-E1')
    expect(sent('queue_start_entry')).toHaveLength(0)
    fireEvent.click(screen.getByTestId('queue-start-E1'))
    await waitFor(() => expect(sent('queue_start_entry')).toHaveLength(1))
    expect(sent('queue_start_entry')[0].args).toEqual({ entryId: 'E1', printerId: 'sv08', sendAnyway: false })
  })
})

describe('moving, reordering and managing never start a print', () => {
  // MUTATION: make onDropOn ignore the same-queue check -> the cross-queue drop sends a command and this fails.
  it('arrows and drag reorder inside a queue, a drop across queues sends nothing, and none of it starts a print', async () => {
    handlers.queue_view = () => named()
    handlers.queue_move_entry = () => named()
    handlers.queue_move_entry_to = () => named()
    handlers.queue_edit_entry = () => named()
    render(<Queue />)
    await screen.findByTestId('queue-entry-E1')
    fireEvent.click(screen.getByLabelText('Move Owl Nightlight down'))
    await waitFor(() => expect(sent('queue_move_entry')).toHaveLength(1))
    expect(sent('queue_move_entry')[0].args).toEqual({ entryId: 'E1', up: false })
    // drag E2 onto E1 (same queue)
    fireEvent.dragStart(screen.getByTestId('queue-entry-E2'))
    fireEvent.drop(screen.getByTestId('queue-entry-E1'))
    await waitFor(() => expect(sent('queue_move_entry_to')).toHaveLength(1))
    expect(sent('queue_move_entry_to')[0].args).toEqual({ entryId: 'E2', targetId: 'E1' })
    // drag E2 onto E3 (a different queue): nothing is sent
    fireEvent.dragStart(screen.getByTestId('queue-entry-E2'))
    fireEvent.drop(screen.getByTestId('queue-entry-E3'))
    await new Promise((r) => setTimeout(r, 20))
    expect(sent('queue_move_entry_to')).toHaveLength(1)
    expect(sent('queue_start_entry')).toHaveLength(0)
  })

  // MUTATION: change the select's onChange to call queueMove instead of queueEdit -> fails.
  it('moves a job to another queue and renames it', async () => {
    handlers.queue_view = () => named()
    handlers.queue_edit_entry = () => named()
    render(<Queue />)
    const sel = await screen.findByTestId('queue-move-to-E2')
    fireEvent.change(sel, { target: { value: 'q-gifts' } })
    await waitFor(() => expect(sent('queue_edit_entry')).toHaveLength(1))
    expect(sent('queue_edit_entry')[0].args).toEqual({ entryId: 'E2', queue: 'q-gifts', name: null })
    fireEvent.click(screen.getByTestId('queue-rename-E2'))
    fireEvent.change(screen.getByTestId('queue-rename-input-E2'), { target: { value: 'Dragon Wing v2' } })
    fireEvent.click(screen.getByTestId('queue-rename-save-E2'))
    await waitFor(() => expect(sent('queue_edit_entry')).toHaveLength(2))
    expect(sent('queue_edit_entry')[1].args).toEqual({ entryId: 'E2', queue: null, name: 'Dragon Wing v2' })
  })

  // MUTATION: drop the `disabled` on the confirm button for a queue with jobs -> the first click sends a delete with no move_to.
  it('adds, relinks and deletes queues; a queue with jobs asks where they go before anything is sent', async () => {
    handlers.queue_view = () => named()
    handlers.printers = () => [{ id: 'sv08', name: 'SV08 Max' }, { id: 'u1', name: 'Snapmaker U1' }]
    handlers.queues_create = () => named()
    handlers.queues_edit = () => named()
    handlers.queues_delete = () => named()
    handlers.queues_move = () => named()
    render(<Queue />)
    fireEvent.click(await screen.findByTestId('queue-manage-toggle'))
    await screen.findByTestId('queue-manage')
    // add: name + two printers
    fireEvent.change(screen.getByTestId('manage-new-name'), { target: { value: 'Fast ones' } })
    await screen.findByLabelText('Snapmaker U1', { selector: 'input' }).catch(() => null)
    const boxes = within(screen.getByRole('group', { name: 'Printers the new queue feeds' })).getAllByRole('checkbox')
    fireEvent.click(boxes[1])
    fireEvent.click(boxes[2])
    fireEvent.click(screen.getByTestId('manage-new-add'))
    await waitFor(() => expect(sent('queues_create')).toHaveLength(1))
    expect(sent('queues_create')[0].args).toEqual({ name: 'Fast ones', links: { all: false, printers: ['sv08', 'u1'] } })
    // delete a queue that has jobs: must pick where they go first
    fireEvent.click(screen.getByTestId('manage-delete-q-sv08'))
    const confirm = screen.getByTestId('manage-confirm-delete-q-sv08') as HTMLButtonElement
    expect(confirm.disabled).toBe(true)
    fireEvent.click(confirm)
    expect(sent('queues_delete')).toHaveLength(0)
    fireEvent.change(screen.getByTestId('manage-move-jobs-q-sv08'), { target: { value: 'q-all' } })
    expect(confirm.disabled).toBe(false)
    fireEvent.click(confirm)
    await waitFor(() => expect(sent('queues_delete')).toHaveLength(1))
    expect(sent('queues_delete')[0].args).toEqual({ id: 'q-sv08', moveTo: 'q-all' })
    // delete an empty one: no destination asked
    fireEvent.click(screen.getByTestId('manage-delete-q-gifts'))
    fireEvent.click(screen.getByTestId('manage-confirm-delete-q-gifts'))
    await waitFor(() => expect(sent('queues_delete')).toHaveLength(2))
    expect(sent('queues_delete')[1].args).toEqual({ id: 'q-gifts', moveTo: null })
    // reorder a queue (his order is the priority)
    fireEvent.click(screen.getByLabelText('Move queue Gifts up'))
    await waitFor(() => expect(sent('queues_move')).toHaveLength(1))
    expect(sent('queues_move')[0].args).toEqual({ id: 'q-gifts', up: true })
    // relink + rename
    fireEvent.click(screen.getByTestId('manage-edit-q-all'))
    fireEvent.change(screen.getByTestId('manage-name-q-all'), { target: { value: 'Everything' } })
    fireEvent.click(screen.getByTestId('manage-save-q-all'))
    await waitFor(() => expect(sent('queues_edit')).toHaveLength(1))
    expect(sent('queues_edit')[0].args).toEqual({ id: 'q-all', name: 'Everything', links: { all: true, printers: [] } })
    expect(sent('queue_start_entry')).toHaveLength(0)
  })

  // MUTATION: make the poll call `queueStart` -> fails (this is the guard on "refresh never starts").
  it('refreshing the queue on its timer only ever reads it', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      handlers.queue_view = () => named()
      render(<Queue />)
      await screen.findByTestId('queue-entry-E1')
      await vi.advanceTimersByTimeAsync(16000)
      expect(sent('queue_view').length).toBeGreaterThanOrEqual(3)
      expect(calls.filter((c) => c.cmd !== 'queue_view' && c.cmd !== 'picture')).toEqual([])
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('a hub from before named queues', () => {
  // MUTATION: hide the banner, or show Manage on an old hub -> fails.
  it('says to update the hub, still draws the jobs it has, and offers no queue management', async () => {
    const e = entry('O1', 'Old job', '', 1)
    handlers.queue_view = () =>
      named({ oldHub: OLD_HUB, queues: [{ ...section('', 'Up next', '', ['O1']), id: '' }], entries: [{ ...e, queueId: null }], forecastBasis: null })
    render(<Queue />)
    expect((await screen.findByTestId('queue-old-hub')).textContent).toBe(OLD_HUB)
    expect(screen.getByTestId('queue-entry-O1')).toBeTruthy()
    expect(screen.queryByTestId('queue-manage-toggle')).toBeNull()
    expect(screen.queryByTestId('queue-move-to-O1')).toBeNull()
  })

  it('an old hub that has nothing queued is still told to update and is not drawn as an empty set of queues', async () => {
    handlers.queue_view = () =>
      named({ oldHub: OLD_HUB, queues: [], entries: [], forecastBasis: null, empty: { title: 'Nothing lined up yet', message: 'The queue is your list.' } })
    render(<Queue />)
    expect((await screen.findByTestId('queue-old-hub')).textContent).toBe(OLD_HUB)
    expect(screen.getByTestId('queue-empty')).toBeTruthy()
  })
})

const listsView = (over: Partial<ListsView> = {}): ListsView => ({
  notice: null, created: null,
  lists: [
    { id: 'l-def', name: 'To print', isDefault: true, countText: '2 items', items: [
      { id: 'i1', kind: 'library', title: 'Desk Vase', detail: '3MF file, 4 MB.', missing: false, pictureAddress: '/v1/lists/l-def/items/i1/picture', libraryId: 'lib-vase', url: null, site: null, canQueue: true },
      { id: 'i2', kind: 'link', title: 'Cable Hook', detail: 'A link to MakerWorld. Not downloaded yet.', missing: false, pictureAddress: '/v1/lists/l-def/items/i2/picture', libraryId: null, url: 'https://makerworld.com/en/models/55', site: 'MakerWorld', canQueue: true },
    ] },
    { id: 'l-xmas', name: 'Christmas', isDefault: false, countText: '1 item', items: [
      { id: 'i3', kind: 'library', title: 'A model no longer in your Library', detail: 'This model was removed from your Library. Remove it here too, or add it again.', missing: true, pictureAddress: null, libraryId: 'lib-gone', url: null, site: null, canQueue: false },
    ] },
  ],
  ...over,
})

describe('Lists', () => {
  // MUTATION: render a count other than the hub's countText, or drop the picture address -> fails.
  it('shows each list with its count and a picture grid whose pictures come from the hub', async () => {
    handlers.lists_view = () => listsView()
    render(<Lists />)
    await screen.findByTestId('list-grid')
    expect(screen.getByTestId('list-tab-l-def').textContent).toContain('To print')
    expect(screen.getByTestId('list-tab-l-def').textContent).toContain('2 items')
    expect(screen.getByTestId('list-tab-l-xmas').textContent).toContain('1 item')
    expect(screen.getByTestId('list-item-i1').textContent).toContain('Desk Vase')
    await waitFor(() => expect(sent('picture').map((c) => c.args.address)).toEqual(expect.arrayContaining(['/v1/lists/l-def/items/i1/picture', '/v1/lists/l-def/items/i2/picture'])))
  })

  // MUTATION: offer Delete for the default list -> fails.
  it('the default list has no Delete, another list can be deleted, and a hub refusal is shown as it came', async () => {
    handlers.lists_view = () => listsView()
    handlers.lists_delete = () => {
      throw new Error('That list has gone already. Pull down to refresh your lists.')
    }
    render(<Lists />)
    await screen.findByTestId('list-grid')
    expect(screen.queryByTestId('list-delete')).toBeNull()
    fireEvent.click(screen.getByTestId('list-tab-l-xmas'))
    // Delete asks first (as every other delete on the Mac does); Keep it sends nothing. MUTATION: delete on the first press -> red.
    fireEvent.click(screen.getByTestId('list-delete'))
    expect(screen.getByTestId('list-delete-question').textContent).toContain('Nothing on it is deleted')
    expect(sent('lists_delete')).toHaveLength(0)
    fireEvent.click(screen.getByTestId('list-delete-no'))
    expect(screen.queryByTestId('list-delete-question')).toBeNull()
    expect(sent('lists_delete')).toHaveLength(0)
    fireEvent.click(screen.getByTestId('list-delete'))
    fireEvent.click(screen.getByTestId('list-delete-yes'))
    expect((await screen.findByTestId('lists-action-error')).textContent).toContain('That list has gone already.')
    expect(sent('lists_delete')[0].args).toEqual({ id: 'l-xmas' })
  })

  // MUTATION: pass the list id as the item id, or send `queue: null` always -> fails.
  it('Queue this sends the list, the item and the chosen queue, and starts nothing; a missing model cannot be queued', async () => {
    handlers.lists_view = () => listsView()
    handlers.queue_choices = () => [{ id: 'q-all', name: 'All printers', feedsText: 'Feeds all printers' }, { id: 'q-gifts', name: 'Gifts', feedsText: 'Feeds SV08 Max' }]
    handlers.lists_queue_item = () => ({ text: 'Added Desk Vase to Gifts.' })
    render(<Lists />)
    await screen.findByTestId('list-grid')
    fireEvent.click(screen.getByTestId('list-queue-i1-queue'))
    fireEvent.click(await screen.findByTestId('list-queue-i1-queue-q-gifts'))
    await waitFor(() => expect(sent('lists_queue_item')).toHaveLength(1))
    expect(sent('lists_queue_item')[0].args).toEqual({ listId: 'l-def', itemId: 'i1', queue: 'q-gifts' })
    expect((await screen.findByTestId('list-queue-i1-said')).textContent).toBe('Added Desk Vase to Gifts.')
    expect(sent('queue_start_entry')).toHaveLength(0)
    fireEvent.click(screen.getByTestId('list-tab-l-xmas'))
    expect(screen.queryByTestId('list-queue-i3')).toBeNull()
    expect(screen.getByTestId('list-item-i3').textContent).toContain('This model was removed from your Library.')
  })

  // MUTATION: swap the argument order of listsReorderItem (up/target) or listsMoveItemToList -> fails.
  it('creates, renames, reorders and moves items, and removing an item only removes the reference', async () => {
    handlers.lists_view = () => listsView()
    handlers.lists_create = () => listsView({ created: 'l-new' })
    handlers.lists_rename = () => listsView()
    handlers.lists_reorder_item = () => listsView()
    handlers.lists_move_item_to_list = () => listsView()
    handlers.lists_remove_item = () => listsView()
    render(<Lists />)
    await screen.findByTestId('list-grid')
    fireEvent.change(screen.getByTestId('lists-new-name'), { target: { value: 'Gifts' } })
    fireEvent.click(screen.getByTestId('lists-new'))
    await waitFor(() => expect(sent('lists_create')).toHaveLength(1))
    expect(sent('lists_create')[0].args).toEqual({ name: 'Gifts' })
    fireEvent.click(screen.getByTestId('list-rename'))
    fireEvent.change(screen.getByTestId('list-rename-input'), { target: { value: 'Soon' } })
    fireEvent.click(screen.getByTestId('list-rename-save'))
    await waitFor(() => expect(sent('lists_rename')).toHaveLength(1))
    expect(sent('lists_rename')[0].args).toEqual({ id: 'l-def', name: 'Soon' })
    fireEvent.click(screen.getByLabelText('Move Desk Vase later'))
    await waitFor(() => expect(sent('lists_reorder_item')).toHaveLength(1))
    expect(sent('lists_reorder_item')[0].args).toEqual({ listId: 'l-def', itemId: 'i1', up: false, targetId: null })
    fireEvent.dragStart(screen.getByTestId('list-item-i2'))
    fireEvent.drop(screen.getByTestId('list-item-i1'))
    await waitFor(() => expect(sent('lists_reorder_item')).toHaveLength(2))
    expect(sent('lists_reorder_item')[1].args).toEqual({ listId: 'l-def', itemId: 'i2', up: null, targetId: 'i1' })
    fireEvent.change(screen.getByTestId('list-move-i1'), { target: { value: 'l-xmas' } })
    await waitFor(() => expect(sent('lists_move_item_to_list')).toHaveLength(1))
    expect(sent('lists_move_item_to_list')[0].args).toEqual({ listId: 'l-def', itemId: 'i1', to: 'l-xmas' })
    fireEvent.click(screen.getByTestId('list-remove-i1'))
    await waitFor(() => expect(sent('lists_remove_item')).toHaveLength(1))
    expect(sent('lists_remove_item')[0].args).toEqual({ listId: 'l-def', itemId: 'i1' })
    expect(calls.map((c) => c.cmd).filter((c) => /start|queue_add|queue_view/.test(c))).toEqual([])
  })

  it('an older hub is told to update and is not drawn as an empty set of lists', async () => {
    handlers.lists_view = () => {
      throw new Error(OLD_HUB)
    }
    render(<Lists />)
    expect((await screen.findByTestId('lists-error')).textContent).toBe(OLD_HUB)
    expect(screen.queryByTestId('list-grid')).toBeNull()
    expect(screen.queryByTestId('list-empty')).toBeNull()
  })
})

describe('Add to queue and Add to list, from anywhere', () => {
  // MUTATION: drop `queue: q.id` from the spread in addToQueue -> fails.
  it('adding a Library model to a picked queue sends exactly that source and queue, and says what happened', async () => {
    handlers.queue_choices = () => [{ id: 'q-sv08', name: 'SV08 Max', feedsText: 'Feeds SV08 Max' }]
    handlers.queue_add_item = () => ({ text: 'Added Desk Vase to SV08 Max.' })
    render(<AddTo testId="t" queue={{ libraryId: 'lib-vase' }} list={{ libraryId: 'lib-vase' }} />)
    fireEvent.click(screen.getByTestId('t-queue'))
    fireEvent.click(await screen.findByTestId('t-queue-q-sv08'))
    await waitFor(() => expect(sent('queue_add_item')).toHaveLength(1))
    expect(sent('queue_add_item')[0].args).toEqual({ source: { libraryId: 'lib-vase', queue: 'q-sv08' } })
    expect((await screen.findByTestId('t-said')).textContent).toBe('Added Desk Vase to SV08 Max.')
    expect(sent('queue_start_entry')).toHaveLength(0)
  })

  it('a file on a printer and a site link are added with their own shape', async () => {
    handlers.queue_choices = () => [{ id: 'q1', name: 'One', feedsText: 'Feeds all printers' }]
    handlers.queue_add_item = () => ({ text: 'ok' })
    const { unmount } = render(<AddTo testId="f" queue={{ printerFile: { printer: 'sv08', path: 'gcodes/Owl.gcode' } }} />)
    fireEvent.click(screen.getByTestId('f-queue'))
    fireEvent.click(await screen.findByTestId('f-queue-q1'))
    await waitFor(() => expect(sent('queue_add_item')).toHaveLength(1))
    expect(sent('queue_add_item')[0].args.source).toEqual({ printerFile: { printer: 'sv08', path: 'gcodes/Owl.gcode' }, queue: 'q1' })
    unmount()
    render(<AddTo testId="u" queue={{ url: 'https://printables.com/model/1', title: 'Vase' }} />)
    fireEvent.click(screen.getByTestId('u-queue'))
    fireEvent.click(await screen.findByTestId('u-queue-q1'))
    await waitFor(() => expect(sent('queue_add_item')).toHaveLength(2))
    expect(sent('queue_add_item')[1].args.source).toEqual({ url: 'https://printables.com/model/1', title: 'Vase', queue: 'q1' })
  })

  // MUTATION: ignore the `created` id when making a new list -> fails (nothing is added to the new list).
  it('adding to a list can start a new list, and an item already there is reported by the hub notice', async () => {
    handlers.lists_view = () => listsView()
    handlers.lists_create = () => listsView({ created: 'l-new' })
    handlers.lists_add_item = () => listsView({ notice: 'Already on Gifts.' })
    render(<AddTo testId="l" list={{ libraryId: 'lib-vase' }} />)
    fireEvent.click(screen.getByTestId('l-list'))
    fireEvent.change(await screen.findByTestId('l-new-name'), { target: { value: 'Gifts' } })
    fireEvent.click(screen.getByTestId('l-new'))
    await waitFor(() => expect(sent('lists_add_item')).toHaveLength(1))
    expect(sent('lists_create')[0].args).toEqual({ name: 'Gifts' })
    expect(sent('lists_add_item')[0].args).toEqual({ listId: 'l-new', source: { libraryId: 'lib-vase' } })
    expect((await screen.findByTestId('l-said')).textContent).toBe('Already on Gifts.')
  })

  it('an older hub refuses in its own words, which are shown; nothing is added', async () => {
    handlers.queue_choices = () => {
      throw new Error(OLD_HUB)
    }
    render(<AddTo testId="o" queue={{ libraryId: 'x' }} />)
    fireEvent.click(screen.getByTestId('o-queue'))
    expect((await screen.findByTestId('o-problem')).textContent).toBe(OLD_HUB)
    expect(sent('queue_add_item')).toHaveLength(0)
  })
})

describe('Printers: Next up', () => {
  const card = (id: string, name: string): PrinterCard =>
    ({ id, name, group: 'ready', state_label: 'Ready', line: 'Ready', percent: null, job_title: null, can_start_now: true, why_not_startable: null, nozzle_c: 25, bed_c: 25, colour: null, running: false, print_name: null, layer_text: null, eta_text: null, camera: null, no_camera_text: null, photo_key: 'x', can_control: false }) as PrinterCard

  // MUTATION: draw "Next up" for a printer the forecast gave nothing -> fails; drop the line -> fails.
  it('shows one Next up line under each printer the forecast names a job for, and none for the rest', async () => {
    handlers.printers = () => [card('sv08', 'SV08 Max'), card('u1', 'Snapmaker U1')]
    handlers.queue_next_up = () => [{ printerId: 'sv08', name: 'Owl Nightlight' }]
    render(<Printers onOpenModel={() => {}} onOpenLibrary={() => {}} />)
    const line = await screen.findByTestId('next-up-sv08')
    expect(line.textContent).toBe('Next up: Owl Nightlight')
    expect(screen.queryByTestId('next-up-u1')).toBeNull()
    expect(sent('queue_start_entry')).toHaveLength(0)
  })

  it('an older hub (the read fails) leaves the cards without the line instead of breaking them', async () => {
    handlers.printers = () => [card('sv08', 'SV08 Max')]
    handlers.queue_next_up = () => {
      throw new Error(OLD_HUB)
    }
    render(<Printers onOpenModel={() => {}} onOpenLibrary={() => {}} />)
    await screen.findAllByText('SV08 Max')
    await waitFor(() => expect(sent('queue_next_up').length).toBeGreaterThan(0))
    expect(screen.queryByTestId('next-up-sv08')).toBeNull()
  })
})

describe('Add to queue / list where models are shown', () => {
  const lib = (id = 'lib-vase') => ({ models: [{ id, name: 'Desk Vase', format: '3MF', detail: '3MF file, 4 MB.', problem: null, path: '/lib/Desk Vase.3mf' }], countText: '1 model', empty: null, stepFiles: [], designs: [], othersNote: null, unreadableNote: null })

  // MUTATION: remove the AddTo from the Library row in Models.tsx -> fails. Make it send `path` -> fails.
  it('every Library model row can be added to a queue or a list without opening (inspecting) it', async () => {
    handlers.modelwork_library = () => lib()
    handlers.lists_view = () => listsView()
    handlers.queue_choices = () => [{ id: 'q-all', name: 'All printers', feedsText: 'Feeds all printers' }]
    handlers.queue_add_item = () => ({ text: 'Added Desk Vase to All printers.' })
    const Models = (await import('../Models')).default
    render(<Models />)
    fireEvent.click(await screen.findByTestId('model-addto-lib-vase-queue'))
    fireEvent.click(await screen.findByTestId('model-addto-lib-vase-queue-q-all'))
    await waitFor(() => expect(sent('queue_add_item')).toHaveLength(1))
    expect(sent('queue_add_item')[0].args).toEqual({ source: { libraryId: 'lib-vase', queue: 'q-all' } })
    expect(sent('modelwork_inspect')).toHaveLength(0) // adding is not "look inside": no heavy read on the hub
    expect(screen.getByTestId('lists')).toBeTruthy() // the Lists section lives on this screen: no new tab
  })

  // MUTATION: drop the `queue` argument (pass null always) from makeQueue in Make.tsx -> fails.
  it('a finished slice can be queued to a chosen queue, and the default stays the default', async () => {
    const flow = {
      session: 9, name: 'Vase', path: '/lib/Vase.3mf', phase: 'plan', loading: null, sentence: null, noOrigin: null, rows: [], colour: null, working: null, refusal: null, failure: null, unavailable: null, canGoBack: false,
      tools: { canSliceYourself: false, sliceLabel: '', sliceNote: '', modelsLabel: 'Open in Models', modelsNote: '' },
      plan: { title: 'Vase', prepared: true, notSlicedYet: null, picture: { path: null, address: null, caption: '' }, metrics: [], changeCount: null, bigChanges: [], warnings: [], sections: [], slicing: null, sliceProblem: null, canSlice: false, copies: null, queue: { label: 'Add to the queue', done: false, note: null, problem: null }, viewModel: null, viewLayers: null, printerId: 'sv08' },
    }
    handlers.make_open = () => flow
    handlers.make_close = () => null
    handlers.make_queue = () => flow
    handlers.queue_choices = () => [{ id: 'q-gifts', name: 'Gifts', feedsText: 'Feeds SV08 Max' }]
    const { Prepare } = await import('../Make')
    render(<Prepare path="/lib/Vase.3mf" title="Vase" start={null} onClose={() => {}} onGo={() => {}} />)
    const pick = (await screen.findByTestId('make-queue-pick')) as HTMLSelectElement
    fireEvent.click(await screen.findByTestId('make-queue'))
    await waitFor(() => expect(sent('make_queue')).toHaveLength(1))
    expect(sent('make_queue')[0].args).toEqual({ session: 9, replaces: null, queue: null })
    fireEvent.change(pick, { target: { value: 'q-gifts' } })
    fireEvent.click(screen.getByTestId('make-queue'))
    await waitFor(() => expect(sent('make_queue')).toHaveLength(2))
    expect(sent('make_queue')[1].args).toEqual({ session: 9, replaces: null, queue: 'q-gifts' })
  })
})

describe('a queue name is not said twice', () => {
  const flowWithQueue = {
    session: 9, name: 'Vase', path: '/lib/Vase.3mf', phase: 'plan', loading: null, sentence: null, noOrigin: null, rows: [], colour: null, working: null, refusal: null, failure: null, unavailable: null, canGoBack: false,
    tools: { canSliceYourself: false, sliceLabel: '', sliceNote: '', modelsLabel: 'Open in Models', modelsNote: '' },
    plan: { title: 'Vase', prepared: true, notSlicedYet: null, picture: { path: null, address: null, caption: '' }, metrics: [], changeCount: null, bigChanges: [], warnings: [], sections: [], slicing: null, sliceProblem: null, canSlice: false, copies: null, queue: { label: 'Add to the queue', done: false, note: null, problem: null }, viewModel: null, viewLayers: null, printerId: 'sv08' },
  }

  // MUTATION: in AddTo.tsx render the caption span and <br /> unconditionally -> the empty caption span comes back, red.
  it('the Add to queue menu draws no caption line for an empty caption, and still draws a real one', async () => {
    handlers.queue_choices = () => [{ id: 'q-sv08', name: 'SV08 Max', feedsText: '' }, { id: 'q-gifts', name: 'Gifts', feedsText: 'Feeds SV08 Max and Snapmaker U1' }]
    render(<AddTo testId="t" queue={{ libraryId: 'lib-vase' }} />)
    fireEvent.click(screen.getByTestId('t-queue'))
    const bare = await screen.findByTestId('t-queue-q-sv08')
    expect(bare.textContent).toBe('SV08 Max')
    expect(bare.querySelector('.pp-caption')).toBeNull()
    expect(bare.querySelector('br')).toBeNull()
    expect(screen.getByTestId('t-queue-q-gifts').textContent).toBe('GiftsFeeds SV08 Max and Snapmaker U1')
  })

  // MUTATION: in Make.tsx go back to `{q.name} · {q.feedsText}` -> "SV08 Max · " with a stray dot, red.
  it('the which-queue picker shows just the name for an empty caption, name · caption otherwise', async () => {
    handlers.make_open = () => flowWithQueue
    handlers.make_close = () => null
    handlers.queue_choices = () => [{ id: 'q-sv08', name: 'SV08 Max', feedsText: '' }, { id: 'q-gifts', name: 'Gifts', feedsText: 'Feeds SV08 Max and Snapmaker U1' }]
    const { Prepare } = await import('../Make')
    render(<Prepare path="/lib/Vase.3mf" title="Vase" start={null} onClose={() => {}} onGo={() => {}} />)
    const pick = (await screen.findByTestId('make-queue-pick')) as HTMLSelectElement
    const labels = Array.from(pick.options).map((o) => o.textContent)
    expect(labels).toContain('SV08 Max')
    expect(labels).toContain('Gifts · Feeds SV08 Max and Snapmaker U1')
    expect(labels.some((l) => (l ?? '').includes('SV08 Max ·'))).toBe(false)
  })

  // MUTATION: in Queue.tsx's manage row render the caption span unconditionally -> an empty caption span, red.
  it('the manage list and the section head draw no caption for an empty one', async () => {
    handlers.queue_view = () =>
      named({ queues: [section('q-sv08', 'SV08 Max', '', ['E1', 'E2'], 'Everything done by Wed 21 Oct, 14:20'), section('q-gifts', 'Gifts', 'Feeds SV08 Max and Snapmaker U1', [])] })
    handlers.printers = () => [{ id: 'sv08', name: 'SV08 Max' }]
    render(<Queue />)
    fireEvent.click(await screen.findByTestId('queue-manage-toggle'))
    await screen.findByTestId('queue-manage')
    expect(screen.getByTestId('manage-q-sv08').querySelector('.pp-caption')).toBeNull()
    expect(screen.getByTestId('manage-q-gifts').querySelector('.pp-caption')?.textContent).toBe('Feeds SV08 Max and Snapmaker U1')
    expect(screen.getByTestId('queue-section-q-sv08').querySelector('.queue-section-head .pp-caption.muted')).toBeNull()
  })
})
