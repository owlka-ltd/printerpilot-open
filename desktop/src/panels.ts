// The pure rules of the printer page's panels, kept out of the components so each one is a unit test
// (`panels.test.ts`). The iPhone's `PanelLogic` (PrinterPanels.swift) is the reference; the two must agree.
//
// Nothing here talks to the hub. The few words it makes (durations, the mesh summary) are plain English.

import type {
  CatalogCommand,
  CommandCatalog,
  CommandOutcome,
  PanelPrinter,
  SystemInfo,
  TempSensor,
} from './api'

// ------------------------------------------------------------------------------------------------ macros

/** The order groups of macros appear in: the things a person reaches for first. */
export const KIND_ORDER = ['filament', 'print', 'calibration', 'nozzle', 'motion', 'light', 'other'] as const

export function kindTitle(kind: string): string {
  switch (kind) {
    case 'filament': return 'Filament'
    case 'print': return 'Print'
    case 'calibration': return 'Calibration'
    case 'nozzle': return 'Nozzle'
    case 'motion': return 'Movement'
    case 'light': return 'Lights'
    default: return 'Other'
  }
}

export interface MacroGroup { kind: string; title: string; commands: CatalogCommand[] }

/** Macros worth a button: `macro` and not `hidden`, grouped in KIND_ORDER (an unknown kind is "other"), each group by name. */
export function macroGroups(catalog: CommandCatalog | null): MacroGroup[] {
  const visible = (catalog?.commands ?? []).filter((c) => c.macro && !c.hidden)
  const known = (k: string) => ((KIND_ORDER as readonly string[]).includes(k) ? k : 'other')
  const out: MacroGroup[] = []
  for (const kind of KIND_ORDER) {
    const commands = visible.filter((c) => known(c.kind) === kind).sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0))
    if (commands.length > 0) out.push({ kind, title: kindTitle(kind), commands })
  }
  return out
}

/** The sentence a macro asks before it runs: "Run NAME?" and the printer's own help text when it has one. */
/** Klipper's own filler for a macro with no description ("G-Code macro"), and the bare word some printers send. */
const FILLER_HELP = /^(g-?code )?macro\.?$/i

/** * The question before a macro that asks first. The printer's help text when it says something; Klipper's filler
 * ("G-Code macro", or just "macro") is not a description, so it says plainly what pressing does instead
 * (real-maker check: the confirm read only "macro").
 */
export function macroAsk(c: CatalogCommand): { title: string; body: string } {
  const help = c.help.trim()
  const said = help && !FILLER_HELP.test(help) ? `${help} ` : ''
  return { title: `Run ${c.name}?`, body: `${said}The printer runs its own ${c.name} macro now. PrinterPilot shows here when it has finished.`.trim() }
}

/** What to say once the printer has run a macro: Moonraker answers a macro only when it has finished. */
export function macroDone(name: string): string {
  return `${name} finished on the printer.`
}

// ------------------------------------------------------------------------------------------------ console

/**
 * Autocomplete for the console: command names that start with the first word typed (prefix, upper-cased). Nothing once a
 * space is typed. Helpers (names starting "_") only once the underscore is typed. Shortest first, then by name; at most `limit`.
 */
export function suggestions(text: string, catalog: CommandCatalog | null, limit = 6): string[] {
  const t = text.trim().toUpperCase()
  if (!t || /\s/.test(t) || !catalog) return []
  return catalog.commands
    .filter((c) => c.name.startsWith(t) && c.name !== t && (!c.hidden || t.startsWith('_')))
    .map((c) => c.name)
    .sort((a, b) => a.length - b.length || (a < b ? -1 : a > b ? 1 : 0))
    .slice(0, limit)
}

export const HISTORY_CAP = 20

/** Newest first, no repeats (a repeat moves to the front), at most 20, blanks ignored. */
export function pushHistory(history: string[], line: string, cap = HISTORY_CAP): string[] {
  const l = line.trim()
  if (!l) return history.slice(0, cap)
  return [l, ...history.filter((h) => h !== l)].slice(0, cap)
}

/** Up-arrow recall: from "nothing recalled" (-1) one step older each press, stopping at the oldest. Down goes back to blank. */
export function recall(history: string[], index: number, direction: 'up' | 'down'): { index: number; text: string } {
  if (history.length === 0) return { index: -1, text: '' }
  const next = direction === 'up' ? Math.min(index + 1, history.length - 1) : index - 1
  return next < 0 ? { index: -1, text: '' } : { index: next, text: history[next] }
}

const historyKey = (printerId: string) => `pp.console.history.${printerId}`

export function loadHistory(printerId: string, store: Pick<Storage, 'getItem'> = localStorage): string[] {
  try {
    const raw = store.getItem(historyKey(printerId))
    const v = raw ? JSON.parse(raw) : []
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string').slice(0, HISTORY_CAP) : []
  } catch {
    return []
  }
}

export function saveHistory(printerId: string, history: string[], store: Pick<Storage, 'setItem'> = localStorage): void {
  try {
    store.setItem(historyKey(printerId), JSON.stringify(history.slice(0, HISTORY_CAP)))
  } catch {
    // A full or blocked store only costs the recall; nothing else depends on it.
  }
}

// ------------------------------------------------------------------------------------------------ writes

/**
 * Answer the hub's card for a decision the person has JUST made in the app (delete, run a macro that asked, save config).
 * The first send has no token; when the hub answers 428 the identical request is sent once more with the token, so one
 * decision is never asked twice. A second card for the same request is returned as it is, never answered a third time.
 */
export async function sendConfirmed(send: (token: string | null) => Promise<CommandOutcome>): Promise<CommandOutcome> {
  const first = await send(null)
  if (first.kind !== 'needsConfirm') return first
  return send(first.token)
}

export interface PresetRequest { action: 'temp'; args: { heater: 'nozzle' | 'bed'; target: number; tool?: string } }
export interface Preset { name: string; nozzle: number; bed: number }
export const PRESETS: Preset[] = [
  { name: 'PLA', nozzle: 215, bed: 60 },
  { name: 'PETG', nozzle: 240, bed: 80 },
  { name: 'ABS', nozzle: 255, bed: 100 },
  { name: 'TPU', nozzle: 230, bed: 50 },
]
export const COOL: Preset = { name: 'Cool', nozzle: 0, bed: 0 }

/** Heat presets are offered only when no job is running: one tap that sets PLA on a PETG print would pass the hub. */
export function offersPresets(p: PanelPrinter): boolean {
  return !p.offline && !p.watchOnly && !p.active && p.capabilities.includes('temps')
}

/** Every nozzle (with its tool id when there is more than one), then the bed if there is one. */
export function presetRequests(p: PanelPrinter, preset: Preset): PresetRequest[] {
  const many = p.heads.length > 1
  const out: PresetRequest[] = p.heads.map((h) => ({
    action: 'temp' as const,
    args: many && h.tool !== null ? { heater: 'nozzle' as const, tool: h.tool, target: preset.nozzle } : { heater: 'nozzle' as const, target: preset.nozzle },
  }))
  if (p.hasBed) out.push({ action: 'temp', args: { heater: 'bed', target: preset.bed } })
  return out
}

// ------------------------------------------------------------------------------------------------ files

export const FILES_PREVIEW = 5

export function deleteQuestion(file: string, printer: string): { title: string; body: string } {
  return {
    title: `Delete ${file} from ${printer}?`,
    body: `This removes it from the printer's own storage and cannot be undone from here. Any copy on your Mac is not touched.`,
  }
}

// ------------------------------------------------------------------------------------------------ bed mesh

export interface MeshStats { rows: number; cols: number; lowest: number; highest: number; range: number }

/** Null when the matrix is not a usable rectangle of at least 2 x 2: a short row is a malformed reply, never drawn. */
export function meshStats(mesh: number[][] | null | undefined): MeshStats | null {
  if (!mesh || mesh.length < 2) return null
  const cols = mesh[0]?.length ?? 0
  if (cols < 2 || !mesh.every((r) => Array.isArray(r) && r.length === cols && r.every((v) => Number.isFinite(v)))) return null
  const all = mesh.flat()
  const lowest = Math.min(...all)
  const highest = Math.max(...all)
  return { rows: mesh.length, cols, lowest, highest, range: highest - lowest }
}

/** Diverging scale centred on ZERO, not on the middle of the data: blue below flat, red above, pale at zero (the phone's). */
export function meshColour(value: number, lowest: number, highest: number): string {
  const extreme = Math.max(Math.abs(lowest), Math.abs(highest), 0.0001)
  const t = Math.max(-1, Math.min(1, value / extreme))
  const c = (x: number) => Math.round(255 * x)
  if (t >= 0) return `rgb(255, ${c(1 - 0.75 * t)}, ${c(1 - 0.85 * t)})`
  const u = -t
  return `rgb(${c(1 - 0.85 * u)}, ${c(1 - 0.55 * u)}, 255)`
}

/** The same colour as numbers (0-255), for painting one pixel per mesh point without parsing a string per point. */
export function meshRgb(value: number, lowest: number, highest: number): [number, number, number] {
  const extreme = Math.max(Math.abs(lowest), Math.abs(highest), 0.0001)
  const t = Number.isFinite(value) ? Math.max(-1, Math.min(1, value / extreme)) : 0
  const c = (x: number) => Math.round(255 * x)
  if (t >= 0) return [255, c(1 - 0.75 * t), c(1 - 0.85 * t)]
  const u = -t
  return [c(1 - 0.85 * u), c(1 - 0.55 * u), 255]
}

/** The flat map's picture: one RGBA pixel per mesh point, the BACK row (last, highest Y) at the TOP (the phone's `BedMeshMapImage.render`). */
export function meshMapPixels(mesh: number[][], lowest: number, highest: number): Uint8ClampedArray {
  const h = mesh.length, w = mesh[0]?.length ?? 0
  const out = new Uint8ClampedArray(w * h * 4)
  for (let r = 0; r < h; r++) {
    const top = h - 1 - r
    for (let c = 0; c < w; c++) {
      const [R, G, B] = meshRgb(mesh[r][c], lowest, highest)
      const i = (top * w + c) * 4
      out[i] = R; out[i + 1] = G; out[i + 2] = B; out[i + 3] = 255
    }
  }
  return out
}

/** A measured point's dot: about a quarter of the spacing between points, never under 1.5 or over 5 (the phone's `dotDiameter`). */
export function meshDotDiameter(width: number, height: number, count: number): number {
  if (count <= 0 || width <= 0 || height <= 0) return 0
  return Math.min(Math.max(Math.sqrt((width * height) / count) * 0.28, 1.5), 5)
}

/** The colour key under the picture: lowest, flat and highest in signed millimetres (the phone's wording). `flatPosition` is where zero
 *  sits along the bar (0 = low end, 1 = high end), or null when flat is off the end of the scale: a bed that is all high or all low
 *  must not draw a marker claiming it touches flat. */
export interface MeshLegend { lowText: string; flatText: string; highText: string; flatPosition: number | null }
export function meshLegend(lowest: number, highest: number): MeshLegend {
  const span = highest - lowest
  const signed = (v: number) => `${v < 0 ? '-' : '+'}${Math.abs(v).toFixed(3)}`
  return {
    lowText: `${signed(lowest)} mm low`,
    flatText: 'pale is flat',
    highText: `${signed(highest)} mm high`,
    flatPosition: span > 0 && lowest <= 0 && highest >= 0 ? (0 - lowest) / span : null,
  }
}

/** A key that changes when, and only when, the picture would: the heights and the grid shape (FNV-1a over every value's bits).
 *  The profile name is NOT in it: renaming a mesh does not change how it looks and must not cost a re-render. */
export function meshKey(mesh: number[][]): string {
  const f = new Float64Array(1)
  const u = new Uint32Array(f.buffer)
  let h = 0x811c9dc5
  const mix = (n: number) => {
    h = Math.imul(h ^ (n >>> 0), 0x01000193) >>> 0
  }
  mix(mesh.length)
  for (const row of mesh) {
    mix(row.length)
    for (const v of row) {
      f[0] = v
      mix(u[0])
      mix(u[1])
    }
  }
  return `${mesh.length}x${mesh[0]?.length ?? 0}-${h.toString(16)}`
}

/** The opening view, the phone's: three-quarters from the front-left, a little above. */
export const MESH_HOME_VIEW = { yaw: -0.6, pitch: 0.8 }
export interface MeshView { yaw: number; pitch: number }
export interface MeshQuad { depth: number; value: number; shade: number; corners: [number, number][] }

/** The mesh as screen-space quads, back to front, scaled and centred to fit a `width` x `height` box with `margin` (0-1) spare.
 *  Orthographic, Y up, the printer's front toward the viewer; height exaggerated so the tallest feature stands a sixth of the bed's
 *  width proud (the phone's rule), which is why the millimetres in the legend, not the picture, are the truth. The grid is thinned
 *  to at most `maxGrid` points a side (the last row and column are always kept), so a 175 x 166 mesh costs a few thousand quads. */
export function meshProject(mesh: number[][], stats: MeshStats, view: MeshView, width: number, height: number, margin = 0.06, maxGrid = 70): MeshQuad[] {
  return meshScene(mesh, stats, view, width, height, margin, maxGrid).quads
}

/** A measured point as the 3D view draws it: where on the screen, and how far back (same `depth` as the quads, for painter's order). */
export interface MeshDot { depth: number; x: number; y: number }
export interface MeshSceneOptions {
  /** The slider: multiplies the height exaggeration (1 = as drawn before). */
  heightScale?: number
  /** Measured points in BED millimetres (z = height), drawn on the surface; needs `extent`. */
  points?: { x: number; y: number; z: number }[]
  extent?: { min: number[]; max: number[] }
}

export function meshScene(mesh: number[][], stats: MeshStats, view: MeshView, width: number, height: number, margin = 0.06, maxGrid = 70, opts: MeshSceneOptions = {}): { quads: MeshQuad[]; dots: MeshDot[] } {
  const pick = (n: number) => {
    const step = Math.max(1, Math.ceil((n - 1) / (maxGrid - 1)))
    const out: number[] = []
    for (let i = 0; i < n - 1; i += step) out.push(i)
    out.push(n - 1)
    return out
  }
  const ys = pick(stats.rows), xs = pick(stats.cols)
  const middle = (stats.lowest + stats.highest) / 2
  const exag = (stats.range > 0 ? 1 / 6 / stats.range : 1) * (opts.heightScale ?? 1)
  const cy = Math.cos(view.yaw), sy = Math.sin(view.yaw), cp = Math.cos(view.pitch), sp = Math.sin(view.pitch)
  const pt = (yi: number, xi: number) => {
    const x = ((xs[xi] / (stats.cols - 1)) - 0.5)
    const z = ((ys[yi] / (stats.rows - 1)) - 0.5)
    const y = (mesh[ys[yi]][xs[xi]] - middle) * exag
    const x1 = x * cy + z * sy, z1 = -x * sy + z * cy
    return { sx: x1, sy: y * cp - z1 * sp, d: y * sp + z1 * cp, y, x, z }
  }
  const grid = ys.map((_, yi) => xs.map((_, xi) => pt(yi, xi)))
  // Measured points go through the same turn as the surface, so they sit on it from every angle.
  const ext = opts.extent
  const spanX = ext ? ext.max[0] - ext.min[0] : 0, spanY = ext ? ext.max[1] - ext.min[1] : 0
  const placed = ext && spanX > 0 && spanY > 0
    ? (opts.points ?? []).map((p) => {
        const x = (p.x - ext.min[0]) / spanX - 0.5
        const z = (p.y - ext.min[1]) / spanY - 0.5
        const y = (p.z - middle) * exag
        const x1 = x * cy + z * sy, z1 = -x * sy + z * cy
        return { sx: x1, sy: y * cp - z1 * sp, d: y * sp + z1 * cp }
      })
    : []
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity
  for (const r of grid) for (const p of r) {
    minX = Math.min(minX, p.sx); maxX = Math.max(maxX, p.sx); minY = Math.min(minY, p.sy); maxY = Math.max(maxY, p.sy)
  }
  const scale = Math.min((width * (1 - margin)) / Math.max(maxX - minX, 1e-9), (height * (1 - margin)) / Math.max(maxY - minY, 1e-9))
  const ox = width / 2 - ((minX + maxX) / 2) * scale, oy = height / 2 + ((minY + maxY) / 2) * scale
  const to = (p: { sx: number; sy: number }): [number, number] => [ox + p.sx * scale, oy - p.sy * scale]
  const light = [-0.4, 0.8, 0.45]
  const ll = Math.hypot(...light)
  const quads: MeshQuad[] = []
  for (let yi = 0; yi < ys.length - 1; yi++) {
    for (let xi = 0; xi < xs.length - 1; xi++) {
      const a = grid[yi][xi], b = grid[yi][xi + 1], c = grid[yi + 1][xi + 1], d = grid[yi + 1][xi]
      // Slope shading from the quad's own diagonals (world space), so the relief reads whichever way it is turned.
      const u = [c.x - a.x, c.y - a.y, c.z - a.z], v = [d.x - b.x, d.y - b.y, d.z - b.z]
      let n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
      if (n[1] < 0) n = n.map((q) => -q)
      const nl = Math.hypot(...n) || 1
      const lambert = Math.max(0, (n[0] * light[0] + n[1] * light[1] + n[2] * light[2]) / (nl * ll))
      quads.push({
        depth: (a.d + b.d + c.d + d.d) / 4,
        value: (mesh[ys[yi]][xs[xi]] + mesh[ys[yi]][xs[xi + 1]] + mesh[ys[yi + 1]][xs[xi + 1]] + mesh[ys[yi + 1]][xs[xi]]) / 4,
        shade: 0.62 + 0.38 * lambert,
        corners: [to(a), to(b), to(c), to(d)],
      })
    }
  }
  return { quads: quads.sort((p, q) => p.depth - q.depth), dots: placed.map((p) => { const [x, y] = to(p); return { depth: p.d, x, y } }) }
}

/** Millimetres only, no verdict: what counts as flat depends on the nozzle and the job, which the app does not know. */
export function meshSummary(s: MeshStats): string {
  return `${s.range.toFixed(3)} mm between the lowest and highest point, across ${s.cols} by ${s.rows} measurements.`
}

export function meshLoadLine(name: string): string {
  return `BED_MESH_PROFILE LOAD=${name}`
}

// ------------------------------------------------------------------------------------------------ temperature graph

/** Samples the page took itself, for a printer whose hub keeps no history (404). Capped so a long session cannot grow it. */
export const LOCAL_SAMPLE_CAP = 120
export interface LocalSample { nozzle: number | null; bed: number | null }
export function addLocalSample(samples: LocalSample[], next: LocalSample, cap = LOCAL_SAMPLE_CAP): LocalSample[] {
  return [...samples, next].slice(-cap)
}
export function localSensors(samples: LocalSample[]): TempSensor[] {
  const out: TempSensor[] = []
  if (samples.some((s) => s.nozzle !== null)) out.push({ id: 'nozzle', label: 'Nozzle', kind: 'nozzle', temps: samples.map((s) => s.nozzle), targets: null })
  if (samples.some((s) => s.bed !== null)) out.push({ id: 'bed', label: 'Bed', kind: 'bed', temps: samples.map((s) => s.bed), targets: null })
  return out
}

// ------------------------------------------------------------------------------------------------ system words

export function duration(s: number | null | undefined): string | null {
  if (!s || s <= 0) return null
  const h = Math.floor(s / 3600)
  if (h >= 48) return `${Math.floor(h / 24)} days`
  if (h >= 1) return `${h} h ${Math.floor((s % 3600) / 60)} min`
  return `${Math.floor(s / 60)} min`
}
export function hours(s: number | null | undefined): string | null {
  return s && s > 0 ? `${Math.round(s / 3600)} h` : null
}
export function filament(m: number | null | undefined): string | null {
  if (!m || m <= 0) return null
  return m >= 1000 ? `${(m / 1000).toFixed(1)} km` : `${Math.floor(m)} m`
}
export function shaperLine(s: { type?: string; freq_hz?: number } | undefined | null): string | null {
  if (!s || typeof s.freq_hz !== 'number') return null
  return `${s.type ? s.type.toUpperCase() : 'Shaper'} at ${s.freq_hz.toFixed(1)} Hz`
}
export function endstopLine(endstops: Record<string, string>): string {
  return Object.keys(endstops)
    .sort()
    .map((k) => `${k.toUpperCase()}: ${endstops[k].toUpperCase() === 'TRIGGERED' ? 'triggered' : 'open'}`)
    .join('   ')
}

export interface SystemRow { label: string; value: string }
/** The System section's rows, only for what the printer reported. */
export function systemRows(s: SystemInfo): SystemRow[] {
  const rows: SystemRow[] = []
  const add = (label: string, value: string | null | undefined) => value && rows.push({ label, value })
  if (s.klipper) add('Firmware', [s.klipper.state, s.klipper.version].filter(Boolean).join(', '))
  if (s.host) {
    const h = s.host
    add('Computer', [
      typeof h.cpu_temp_c === 'number' ? `CPU ${Math.round(h.cpu_temp_c)}°C` : null,
      typeof h.cpu_usage_pct === 'number' ? `${Math.round(h.cpu_usage_pct)}% busy` : null,
      typeof h.memory_used_pct === 'number' ? `${Math.round(h.memory_used_pct)}% memory` : null,
    ].filter(Boolean).join(', '))
    add('Running for', duration(h.uptime_s))
  }
  if (s.mcus.length > 0) add('Boards', s.mcus.map((m) => (typeof m.load_pct === 'number' ? `${m.name} (${Math.round(m.load_pct)}% load)` : m.name)).join(', '))
  if (s.totals) {
    const t = s.totals
    add('Lifetime', [
      typeof t.jobs === 'number' ? `${t.jobs} prints` : null,
      hours(t.print_time_s) ? `${hours(t.print_time_s)} printing` : null,
      filament(t.filament_m) ? `${filament(t.filament_m)} of filament` : null,
    ].filter(Boolean).join(', '))
  }
  if (s.input_shaper) {
    const x = shaperLine(s.input_shaper.x)
    const y = shaperLine(s.input_shaper.y)
    if (x) add('Input shaper X', x)
    if (y) add('Input shaper Y', y)
  }
  if (s.updates && s.updates.length > 0) {
    add('Updates', s.updates.map((u) => `${u.name}${u.update_available ? ' (update available)' : ' (up to date)'}`).join(', '))
  }
  if (s.power_devices && s.power_devices.length > 0) {
    add('Power devices', s.power_devices.map((d) => `${d.device}: ${d.status ?? 'unknown'}`).join(', '))
  }
  return rows
}

/** "Save changed settings and restart" is offered only when the printer says a change is waiting AND it is not busy. */
export function offersSaveConfig(s: SystemInfo | null, p: PanelPrinter): boolean {
  return s?.save_config_pending === true && p.free
}

/** A printer file's name with its folder and print-file extensions removed, lower case: `/cache/Dragon.gcode.3mf` -> `dragon`. */
export function fileStem(path: string): string {
  const last = (path.split('/').pop() ?? path).toLowerCase()
  return last.replace(/(\.gcode\.3mf|\.3mf|\.gcode|\.gco|\.gc)$/, '')
}

/**
 * Is this the file the printer is printing (or has paused) right now? Delete is not offered for it: the printer is reading
 * it, and the hub refuses anyway. Compared by name without folder or extension, because a Bambu reports its job without the
 * `.3mf` and a Klipper file list and job can differ by folder.
 */
export function isPrintingFile(path: string, p: PanelPrinter | null | undefined): boolean {
  if (!p || !p.active || !p.jobFile) return false
  return fileStem(path) === fileStem(p.jobFile)
}
