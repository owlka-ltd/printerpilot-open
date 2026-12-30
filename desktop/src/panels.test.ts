// The pure rules of the printer page's panels. Each test would fail if the rule it names were changed.
import { describe, expect, it, vi } from 'vitest'
import type { CatalogCommand, CommandCatalog, CommandOutcome, PanelPrinter } from './api'
import {
  COOL, HISTORY_CAP, PRESETS, addLocalSample, deleteQuestion, localSensors, macroAsk, macroDone, macroGroups, meshColour, meshKey, meshLegend, meshProject, MESH_HOME_VIEW, meshStats,
  isPrintingFile, offersPresets, offersSaveConfig, presetRequests, pushHistory, recall, loadHistory, saveHistory, sendConfirmed, suggestions, systemRows,
} from './panels'

const cmd = (name: string, over: Partial<CatalogCommand> = {}): CatalogCommand => ({ name, help: '', macro: true, hidden: false, kind: 'other', asks_first: false, ...over })
const cat = (commands: CatalogCommand[]): CommandCatalog => ({ commands, count: commands.length, z_offset_save: null })
const printer = (over: Partial<PanelPrinter> = {}): PanelPrinter => ({
  id: 'u1', name: 'U1', expectState: 'idle', stateLabel: 'Ready', active: false, free: true, offline: false, watchOnly: false, sourceOffered: true,
  capabilities: ['temps', 'calibrate', 'delete_files'], heads: [{ tool: '0' }, { tool: '1' }, { tool: '2' }, { tool: '3' }], hasBed: true,
  chamber: null, nozzleC: 20, bedC: 20, ...over,
})

describe('macro grouping', () => {
  it('shows only macros that are not hidden, grouped in the fixed order, each group by name', () => {
    const groups = macroGroups(cat([
      cmd('Z_LIGHT', { kind: 'light' }), cmd('LOAD', { kind: 'filament' }), cmd('ALPHA', { kind: 'print' }), cmd('_HELPER', { hidden: true, kind: 'filament' }),
      cmd('G28', { macro: false, kind: 'builtin' }), cmd('UNLOAD', { kind: 'filament' }), cmd('MYSTERY', { kind: 'weird' }), cmd('BED_MESH_CALIBRATE', { kind: 'calibration' }),
    ]))
    expect(groups.map((g) => g.kind)).toEqual(['filament', 'print', 'calibration', 'light', 'other'])
    expect(groups[0].commands.map((c) => c.name)).toEqual(['LOAD', 'UNLOAD'])
    expect(groups.flatMap((g) => g.commands.map((c) => c.name))).not.toContain('_HELPER')
    expect(groups.flatMap((g) => g.commands.map((c) => c.name))).not.toContain('G28')
    expect(groups[4].commands.map((c) => c.name)).toEqual(['MYSTERY'])
  })
  it('is empty for no catalog', () => {
    expect(macroGroups(null)).toEqual([])
  })
  it('asks "Run NAME?" with the printer\'s own help text', () => {
    expect(macroAsk(cmd('LOAD_FILAMENT', { help: 'Pulls filament in.' }))).toEqual({
      title: 'Run LOAD_FILAMENT?',
      body: 'Pulls filament in. The printer runs its own LOAD_FILAMENT macro now. PrinterPilot shows here when it has finished.',
    })
    expect(macroAsk(cmd('X')).body.length).toBeGreaterThan(0)
    // Klipper's filler is not a description (real-maker check: the confirm read only "macro").
    for (const filler of ['macro', 'G-Code macro', 'gcode macro']) {
      const body = macroAsk(cmd('LOAD_FILAMENT', { help: filler })).body
      expect(body.toLowerCase().startsWith(filler.toLowerCase())).toBe(false)
      expect(body).toContain('runs its own LOAD_FILAMENT macro')
    }
    expect(macroDone('LOAD_FILAMENT')).toBe('LOAD_FILAMENT finished on the printer.')
  })
})

describe('console autocomplete', () => {
  const c = cat([cmd('G28', { macro: false }), cmd('G29', { macro: false }), cmd('G1', { macro: false }), cmd('_G_HELPER', { hidden: true }), cmd('G_SECRET', { hidden: true }), cmd('GET_POSITION'), cmd('M104'), cmd('G90'), cmd('G91'), cmd('G92'), cmd('G0')])
  it('matches the first word by prefix, upper-cased, shortest first, at most six', () => {
    const s = suggestions('g', c)
    expect(s.length).toBe(6)
    expect(s.slice(0, 2)).toEqual(['G0', 'G1'])
    expect(suggestions('get_p', c)).toEqual(['GET_POSITION'])
  })
  it('offers helpers only once the underscore is typed', () => {
    expect(suggestions('g', c)).not.toContain('G_SECRET')
    expect(suggestions('_', c)).toEqual(['_G_HELPER'])
    expect(suggestions('g_', c)).toEqual([])
  })
  it('offers nothing after a space, for an exact match, for empty text or no catalog', () => {
    expect(suggestions('G28 X', c)).toEqual([])
    expect(suggestions('G28', c)).toEqual([])
    expect(suggestions('  ', c)).toEqual([])
    expect(suggestions('g', null)).toEqual([])
  })
})

describe('command history', () => {
  it('keeps the newest 20, newest first, and moves a repeat to the front instead of doubling it', () => {
    let h: string[] = []
    for (let i = 0; i < 30; i++) h = pushHistory(h, `CMD${i}`)
    expect(HISTORY_CAP).toBe(20)
    expect(h).toHaveLength(20)
    expect(h[0]).toBe('CMD29')
    expect(h[19]).toBe('CMD10')
    h = pushHistory(h, 'CMD15')
    expect(h[0]).toBe('CMD15')
    expect(h.filter((x) => x === 'CMD15')).toHaveLength(1)
    expect(h).toHaveLength(20)
  })
  it('ignores blank lines', () => {
    expect(pushHistory(['A'], '   ')).toEqual(['A'])
  })
  it('up-arrow steps older and stops at the oldest; down returns to a blank box', () => {
    const h = ['C', 'B', 'A']
    let r = recall(h, -1, 'up')
    expect(r).toEqual({ index: 0, text: 'C' })
    r = recall(h, r.index, 'up')
    r = recall(h, r.index, 'up')
    r = recall(h, r.index, 'up')
    expect(r).toEqual({ index: 2, text: 'A' })
    r = recall(h, r.index, 'down')
    expect(r.text).toBe('B')
    expect(recall(h, 0, 'down')).toEqual({ index: -1, text: '' })
    expect(recall([], -1, 'up')).toEqual({ index: -1, text: '' })
  })
  it('is stored per printer, capped when stored and when read back', () => {
    const mem: Record<string, string> = {}
    const store = { getItem: (k: string) => mem[k] ?? null, setItem: (k: string, v: string) => void (mem[k] = v) }
    saveHistory('a', Array.from({ length: 40 }, (_, i) => `L${i}`), store)
    saveHistory('b', ['ONLY'], store)
    expect(loadHistory('a', store)).toHaveLength(20)
    expect(loadHistory('b', store)).toEqual(['ONLY'])
    mem['pp.console.history.c'] = '{"not":"a list"}'
    expect(loadHistory('c', store)).toEqual([])
    mem['pp.console.history.d'] = 'not json'
    expect(loadHistory('d', store)).toEqual([])
  })
})

describe('heat presets', () => {
  it('are the four materials plus Cool', () => {
    expect(PRESETS.map((p) => [p.name, p.nozzle, p.bed])).toEqual([['PLA', 215, 60], ['PETG', 240, 80], ['ABS', 255, 100], ['TPU', 230, 50]])
    expect(COOL).toMatchObject({ nozzle: 0, bed: 0 })
  })
  it('set every head with its tool id when there are several, then the bed', () => {
    const r = presetRequests(printer(), PRESETS[1])
    expect(r).toHaveLength(5)
    expect(r[0]).toEqual({ action: 'temp', args: { heater: 'nozzle', tool: '0', target: 240 } })
    expect(r[3].args).toEqual({ heater: 'nozzle', tool: '3', target: 240 })
    expect(r[4]).toEqual({ action: 'temp', args: { heater: 'bed', target: 80 } })
  })
  it('send no tool id for a single nozzle, and no bed command without a bed', () => {
    const r = presetRequests(printer({ heads: [{ tool: '0' }], hasBed: false }), PRESETS[0])
    expect(r).toEqual([{ action: 'temp', args: { heater: 'nozzle', target: 215 } }])
  })
  it('Cool sends zero to everything', () => {
    expect(presetRequests(printer({ heads: [{ tool: null }] }), COOL).map((r) => r.args.target)).toEqual([0, 0])
  })
  it('are offered only when nothing is printing or paused', () => {
    expect(offersPresets(printer())).toBe(true)
    expect(offersPresets(printer({ active: true, free: false }))).toBe(false)
    expect(offersPresets(printer({ offline: true }))).toBe(false)
    expect(offersPresets(printer({ watchOnly: true }))).toBe(false)
    expect(offersPresets(printer({ capabilities: [] }))).toBe(false)
  })
})

describe('answering the hub\'s card for a decision the person just made', () => {
  const card = { title: 'Delete?', whatHappens: 'x', whyRisky: 'y' }
  it('resends the identical request once, with the token, when the hub answers 428', async () => {
    const send = vi.fn<(t: string | null) => Promise<CommandOutcome>>()
      .mockResolvedValueOnce({ kind: 'needsConfirm', token: 'tok-1', card, expiresInS: 60 })
      .mockResolvedValueOnce({ kind: 'sent', response: null })
    const out = await sendConfirmed(send)
    expect(out).toEqual({ kind: 'sent', response: null })
    expect(send.mock.calls).toEqual([[null], ['tok-1']])
  })
  it('sends only once when the hub does not ask', async () => {
    const send = vi.fn<(t: string | null) => Promise<CommandOutcome>>().mockResolvedValue({ kind: 'sent', response: 'ok' })
    await sendConfirmed(send)
    expect(send).toHaveBeenCalledTimes(1)
  })
  it('never sends a third time if the hub asks again, and does not resend after a refusal', async () => {
    const again = vi.fn<(t: string | null) => Promise<CommandOutcome>>().mockResolvedValue({ kind: 'needsConfirm', token: 't', card, expiresInS: 60 })
    expect((await sendConfirmed(again)).kind).toBe('needsConfirm')
    expect(again).toHaveBeenCalledTimes(2)
    const refused = vi.fn<(t: string | null) => Promise<CommandOutcome>>().mockResolvedValue({ kind: 'refused', message: 'no' })
    expect((await sendConfirmed(refused)).kind).toBe('refused')
    expect(refused).toHaveBeenCalledTimes(1)
  })
})

describe('delete words', () => {
  it('names the file and the printer, and says what is and is not removed', () => {
    const q = deleteQuestion('benchy.gcode', 'SV08 Max')
    expect(q.title).toBe('Delete benchy.gcode from SV08 Max?')
    expect(q.body).toContain("removes it from the printer's own storage")
    expect(q.body).toContain('cannot be undone from here')
    expect(q.body).toContain('Any copy on your Mac is not touched.')
    expect(`${q.title}${q.body}`).not.toContain('—')
  })
})

describe('bed mesh', () => {
  it('colours zero pale, below flat blue, above flat red, centred on zero not on the data', () => {
    expect(meshColour(0, -0.1, 0.4)).toBe('rgb(255, 255, 255)')
    const [r1, , b1] = meshColour(-0.1, -0.1, 0.4).match(/\d+/g)!.map(Number)
    const [r2, , b2] = meshColour(0.4, -0.1, 0.4).match(/\d+/g)!.map(Number)
    expect(b1).toBe(255)
    expect(r1).toBeLessThan(255)
    expect(r2).toBe(255)
    expect(b2).toBeLessThan(255)
    // A bed that is entirely high is entirely warm: its lowest point is not painted blue.
    expect(meshColour(0.1, 0.1, 0.4).match(/\d+/g)!.map(Number)[2]).toBeLessThan(255)
  })
  it('refuses a ragged or tiny matrix instead of drawing it', () => {
    expect(meshStats([[0, 1], [0]])).toBeNull()
    expect(meshStats([[0, 1]])).toBeNull()
    expect(meshStats(null)).toBeNull()
    expect(meshStats([[0, Number.NaN], [0, 1]])).toBeNull()
    expect(meshStats([[0, -0.2], [0.3, 0.1]])).toMatchObject({ rows: 2, cols: 2, lowest: -0.2, highest: 0.3 })
    expect(meshStats([[0, -0.2], [0.3, 0.1]])!.range).toBeCloseTo(0.5)
  })
})

describe('bed mesh picture', () => {
  it('keys the cache on the heights and the grid shape, not on anything else', () => {
    const a = [[0, 0.1, 0.2], [0.3, 0.4, 0.5]]
    expect(meshKey(a)).toBe(meshKey(a.map((r) => [...r])))
    expect(meshKey(a)).not.toBe(meshKey([[0, 0.1, 0.2], [0.3, 0.4, 0.5000001]]))
    expect(meshKey([[0, 0.1], [0.2, 0.3], [0.4, 0.5]])).not.toBe(meshKey([[0, 0.1, 0.2], [0.3, 0.4, 0.5]]))
  })
  it('says low, flat and high in signed millimetres, and draws no flat marker when flat is off the scale', () => {
    const live = meshLegend(-0.077, 0.366)
    expect(live.lowText).toBe('-0.077 mm low')
    expect(live.highText).toBe('+0.366 mm high')
    expect(live.flatText).toContain('flat')
    expect(live.flatPosition).toBeCloseTo(0.077 / 0.443, 9)
    expect(meshLegend(0.1, 0.4).lowText).toBe('+0.100 mm low')
    expect(meshLegend(0.1, 0.4).flatPosition).toBeNull()
    expect(meshLegend(0, 0).flatPosition).toBeNull()
  })
  it('projects a real-size mesh into a bounded number of quads that fit the box, back to front', () => {
    const mesh = Array.from({ length: 166 }, (_, y) => Array.from({ length: 175 }, (_, x) => Math.sin(x / 20) * Math.cos(y / 20) * 0.3))
    const stats = meshStats(mesh)!
    const quads = meshProject(mesh, stats, MESH_HOME_VIEW, 1000, 460)
    expect(quads.length).toBeGreaterThan(1000)
    expect(quads.length).toBeLessThanOrEqual(70 * 70)
    const xs = quads.flatMap((q) => q.corners.map((c) => c[0])), ys = quads.flatMap((q) => q.corners.map((c) => c[1]))
    expect(Math.min(...xs)).toBeGreaterThanOrEqual(0)
    expect(Math.max(...xs)).toBeLessThanOrEqual(1000)
    expect(Math.min(...ys)).toBeGreaterThanOrEqual(0)
    expect(Math.max(...ys)).toBeLessThanOrEqual(460)
    expect(Math.max(...xs) - Math.min(...xs) > 500 || Math.max(...ys) - Math.min(...ys) > 250).toBe(true)
    for (let i = 1; i < quads.length; i++) expect(quads[i].depth).toBeGreaterThanOrEqual(quads[i - 1].depth)
  })
  it('turns when the view turns', () => {
    const mesh = [[0, 0.1, 0.2], [0.1, 0.3, 0.2], [0, 0.1, 0.4]]
    const stats = meshStats(mesh)!
    const a = meshProject(mesh, stats, { yaw: 0, pitch: 0.8 }, 400, 300)
    const b = meshProject(mesh, stats, { yaw: 1.2, pitch: 0.8 }, 400, 300)
    expect(JSON.stringify(a.map((q) => q.corners))).not.toBe(JSON.stringify(b.map((q) => q.corners)))
  })
})

describe('temperature samples taken by the page', () => {
  it('are capped and only make lines for sensors that were read', () => {
    let s: { nozzle: number | null; bed: number | null }[] = []
    for (let i = 0; i < 200; i++) s = addLocalSample(s, { nozzle: i, bed: null })
    expect(s).toHaveLength(120)
    expect(s[119].nozzle).toBe(199)
    expect(localSensors(s).map((x) => x.kind)).toEqual(['nozzle'])
  })
})

describe('system rows', () => {
  const base = { save_config_pending: null, klipper: null, host: null, mcus: [], totals: null, input_shaper: null, updates: null, power_devices: null, spoolman: false }
  it('shows only what the printer reported', () => {
    expect(systemRows(base)).toEqual([])
    const rows = systemRows({
      ...base,
      klipper: { state: 'ready', version: 'v0.12' },
      host: { cpu_temp_c: 51.2, cpu_usage_pct: 12, memory_used_pct: 40, uptime_s: 90000 },
      mcus: [{ name: 'mcu', load_pct: 3 }],
      totals: { jobs: 12, print_time_s: 7200 * 5, filament_m: 2500 },
      input_shaper: { x: { type: 'mzv', freq_hz: 54.2 }, y: { type: 'ei', freq_hz: 41 } },
    })
    const by = Object.fromEntries(rows.map((r) => [r.label, r.value]))
    expect(by.Firmware).toBe('ready, v0.12')
    expect(by.Computer).toBe('CPU 51°C, 12% busy, 40% memory')
    expect(by.Lifetime).toBe('12 prints, 10 h printing, 2.5 km of filament')
    expect(by['Input shaper X']).toBe('MZV at 54.2 Hz')
    expect(by['Input shaper Y']).toBe('EI at 41.0 Hz')
    expect(by.Updates).toBeUndefined()
    expect(by['Power devices']).toBeUndefined()
  })
  it('offers Save only when a change is waiting and the printer is free', () => {
    expect(offersSaveConfig({ ...base, save_config_pending: true }, printer())).toBe(true)
    expect(offersSaveConfig({ ...base, save_config_pending: true }, printer({ active: true, free: false }))).toBe(false)
    expect(offersSaveConfig({ ...base, save_config_pending: false }, printer())).toBe(false)
    expect(offersSaveConfig({ ...base, save_config_pending: null }, printer())).toBe(false)
    expect(offersSaveConfig(null, printer())).toBe(false)
  })
})

describe('the file being printed', () => {
  it('is never offered for delete while printing or paused, and is once the job ends', () => {
    const printing = printer({ active: true, free: false, jobFile: '16x_Wyverns_60pct_SV08Max.gcode' })
    expect(isPrintingFile('16x_Wyverns_60pct_SV08Max.gcode', printing)).toBe(true)
    expect(isPrintingFile('old/16x_Wyverns_60pct_SV08Max.gcode', printing)).toBe(true)
    expect(isPrintingFile('benchy.gcode', printing)).toBe(false)
    // A Bambu names its job without the .3mf.
    expect(isPrintingFile('/cache/Dragon.gcode.3mf', printer({ active: true, free: false, jobFile: 'Dragon' }))).toBe(true)
    expect(isPrintingFile('16x_Wyverns_60pct_SV08Max.gcode', printer({ active: false, free: true, jobFile: '16x_Wyverns_60pct_SV08Max.gcode' }))).toBe(false)
    expect(isPrintingFile('x.gcode', null)).toBe(false)
  })
})

