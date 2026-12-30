// Made-up but realistic answers for the redesigned screens, the same three printers the mockups were drawn with. Used by
// the screen tests and by the render harness (scripts/render/harness-home.tsx). NOTHING here reaches a hub or printer:
// it is the data a fake `invoke` answers with.
import type { Overview } from '../homeApi'

export const T0 = Date.parse('2025-10-26T21:42:07Z')
export const iso = (msAgo: number, now = T0) => new Date(now - msAgo).toISOString()

export function overview(now = T0, opts: { svStaleS?: number; u1StaleS?: number; check?: boolean; allFine?: boolean; dealtWith?: boolean } = {}): Overview {
  const runout = {
    id: 'h3c|paused_runout|',
    printerId: 'h3c',
    printerName: 'Bambu H3C',
    kind: 'paused_runout',
    severity: 'paused',
    title: 'Paused: tray 2 ran out',
    body: 'Purple PLA is empty at 41%. The bed is holding at 60°, so the part stays stuck while you load more.',
    at: iso(11 * 60_000, now),
    alertId: null,
    short: 'paused, filament ran out',
    buttons: [
      { action: 'load_filament' as const, label: 'Load filament', style: 'primary', confirm: null, args: null },
      { action: 'resume' as const, label: 'Resume', style: 'normal', confirm: null, args: null },
      { action: 'stop' as const, label: 'Stop', style: 'danger', confirm: 'Stop the print on Bambu H3C and lose 2 h 30 m of printing? It cannot be resumed.', args: null },
    ],
  }
  const check = {
    id: 'sv08|plate_empty|plate-empty',
    printerId: 'sv08',
    printerName: 'Sovol SV08 Max',
    kind: 'plate_empty',
    severity: 'check',
    title: 'Plastic is piling up beside one tree. This print may be failing.',
    body: 'Seen in 3 frames in a row since. The other five trees look fine.',
    at: iso(2 * 60_000, now),
    alertId: 'plate-empty',
    short: 'check needed',
    buttons: [
      { action: 'pause' as const, label: 'Pause', style: 'primary', confirm: null, args: null },
      { action: 'stop' as const, label: 'Stop print', style: 'danger', confirm: 'Stop the print on Sovol SV08 Max and lose 3 h 28 m of printing? It cannot be resumed.', args: null },
      { action: 'skip_object' as const, label: 'Skip that tree', style: 'normal', confirm: null, args: null },
      { action: 'open_camera' as const, label: 'Live camera', style: 'normal', confirm: null, args: null },
      { action: 'its_fine' as const, label: 'It’s fine', style: 'normal', confirm: null, args: { alert_id: 'plate-empty' } },
    ],
  }
  // `dealtWith`: the check card also offers "Mark as dealt with", which sends nothing (only this computer hides it).
  if (opts.dealtWith) check.buttons.push({ action: 'dealt_with' as any, label: 'Mark as dealt with', style: 'normal', confirm: null, args: null })
  const svCards = opts.check ? [check] : []
  return {
    at: new Date(now).toISOString(),
    skewMs: 0,
    thresholds: { amberS: 10, staleS: 30, lostS: 120 },
    verdict: opts.allFine
      ? { tone: 'fine', headline: 'All 3 printers are fine', detail: null, firstPrinter: null }
      : { tone: 'needs', headline: '1 needs you: Bambu H3C paused, filament ran out', detail: 'The other 2 are fine', firstPrinter: 'h3c' },
    printers: [
      { id: 'h3c', name: 'Bambu H3C', group: opts.allFine ? 'on_track' : 'needs_you', heardAt: iso(3000, now), stale: false, rank: 2, short: 'paused, filament ran out', cards: opts.allFine ? [] : [runout] },
      { id: 'sv08', name: 'Sovol SV08 Max', group: opts.check ? 'check_needed' : 'on_track', heardAt: iso((opts.svStaleS ?? 3) * 1000, now), stale: (opts.svStaleS ?? 0) > 30, rank: opts.check ? 3 : 9, short: '', cards: svCards },
      { id: 'u1', name: 'Snapmaker U1', group: 'ready', heardAt: iso((opts.u1StaleS ?? 2) * 1000, now), stale: (opts.u1StaleS ?? 0) > 30, rank: 9, short: '', cards: [] },
    ],
    cards: [...(opts.allFine ? [] : [runout]), ...svCards],
  }
}

const tile = (printerId: string, printerName: string, cameraId: string) => ({
  printerId, printerName, cameraId, name: 'Camera', note: null, offline: false, stateWord: 'Printing', extra: false, choices: [],
})

export function printerCards(now = T0, opts: { svStaleS?: number; u1StaleS?: number; allFine?: boolean } = {}) {
  return [
    {
      id: 'h3c', name: 'Bambu H3C', group: opts.allFine ? 'onTrack' : 'needsYou', state_label: opts.allFine ? 'Printing' : 'Paused', line: 'Paused: tray 2 ran out',
      percent: 41, job_title: 'Borealis_horns.gcode.3mf', can_start_now: false, why_not_startable: null, nozzle_c: 220, bed_c: 60, colour: null,
      running: true, print_name: 'Borealis horns', layer_text: 'Layer 212 of 518', eta_text: '2h 40m left',
      camera: tile('h3c', 'Bambu H3C', 'cam-h3c'), no_camera_text: null, photo_key: 'bambu-h3c', can_control: true, stopped_with_job: true,
      heard_at: iso(3000, now), eta_at: new Date(now + 160 * 60_000).toISOString(), state_key: opts.allFine ? 'printing' : 'paused',
      started_at: new Date(now - 150 * 60_000).toISOString(), stop_confirm: 'Stop the print on Bambu H3C and lose 2 h 30 m of printing? It cannot be resumed.',
    },
    {
      id: 'sv08', name: 'Sovol SV08 Max', group: 'onTrack', state_label: 'Printing', line: 'Printing · layer 187 of 302',
      percent: 62, job_title: 'Corkscrew_tree_x6.gcode', can_start_now: false, why_not_startable: null, nozzle_c: 220, bed_c: 60, colour: null,
      running: true, print_name: 'Corkscrew tree ×6', layer_text: 'Layer 187 of 302', eta_text: '1h 48m left',
      camera: tile('sv08', 'Sovol SV08 Max', 'cam-sv08'), no_camera_text: null, photo_key: 'sovol-sv08-max', can_control: true, stopped_with_job: false,
      heard_at: iso((opts.svStaleS ?? 3) * 1000, now), eta_at: new Date(now + 108 * 60_000).toISOString(), state_key: 'printing',
      started_at: new Date(now - 200 * 60_000).toISOString(), stop_confirm: 'Stop the print on Sovol SV08 Max and lose 3 h 20 m of printing? It cannot be resumed.',
    },
    {
      id: 'u1', name: 'Snapmaker U1', group: 'ready', state_label: 'Ready', line: 'plate clear',
      percent: null, job_title: null, can_start_now: true, why_not_startable: null, nozzle_c: 25, bed_c: 24, colour: null,
      running: false, print_name: null, layer_text: null, eta_text: null, camera: tile('u1', 'Snapmaker U1', 'cam-u1'), no_camera_text: null,
      photo_key: 'snapmaker-u1', can_control: true, stopped_with_job: false, heard_at: iso((opts.u1StaleS ?? 2) * 1000, now), eta_at: null, state_key: 'idle',
    },
  ]
}

export function controlsView(stateKey = 'printing') {
  const active = stateKey === 'printing' || stateKey === 'paused'
  return {
    printerId: 'sv08', expectState: stateKey, offered: true, note: null,
    canPause: stateKey === 'printing', canResume: stateKey === 'paused', canStop: active, canEmergencyStop: true,
    speed: active ? { kind: 'slider', currentPct: 100, min: 50, max: 150, step: 5, levels: [] } : null,
    flow: active ? { currentPct: 100, min: 80, max: 120 } : null,
    heaters: [
      { label: 'Nozzle', heater: 'nozzle', tool: null, current: 219, target: 220, max: 300 },
      { label: 'Bed', heater: 'bed', tool: null, current: 60, target: 60, max: 120 },
    ],
    fans: [
      { name: 'fan', label: 'Part', pct: 100, controllable: true },
      { name: 'chamber', label: 'Chamber', pct: 40, controllable: true },
    ],
    light: { on: true, canFlash: false },
    zOffset: active ? { line: '+0.02', steps: [0.01, 0.05] } : null,
    canSkipObjects: active,
    motion: active ? null : { xySteps: [1, 10, 50], xyDefault: 10, zSteps: [0.1, 1, 10], zDefault: 1 },
    extrude: active ? null : { retracts: [5], lengthMin: 1, lengthMax: 50, lengthDefault: 10, speeds: [1, 3, 5, 10], speedDefault: 5 },
    calibrations: [],
    idleOnlyNote: active ? 'Moving, extruding and calibrating wait until the print is finished.' : null,
  }
}

export const detail = (stateLabel = 'Printing') => ({
  id: 'sv08', name: 'Sovol SV08 Max', colour: null, stateLabel, line: 'Green PLA · 0.20 mm · started 18:14', percent: 62,
  jobTitle: 'Corkscrew_tree_x6.gcode', facts: [], temps: [{ label: 'Nozzle', text: '219° → 220°', heaterOff: false }], tempsNote: null,
  alerts: [], charts: [], chartsNote: null, camera: null, abilities: null,
  materials: [
    { colour: '#F4F4F0', active: false, text: 'White PLA', low: null, spoken: 'white' },
    { colour: '#2E9E4F', active: true, text: 'Green PLA', low: null, spoken: 'green' },
    { colour: '#D93B3B', active: false, text: 'Red PLA', low: 'about 90 g', spoken: 'red' },
  ],
  printTools: [],
})

export const panelPrinter = (stateKey = 'printing') => ({
  id: 'sv08', name: 'Sovol SV08 Max', expectState: stateKey, stateLabel: 'Printing', active: stateKey === 'printing' || stateKey === 'paused',
  free: !(stateKey === 'printing' || stateKey === 'paused'), offline: false, watchOnly: false, sourceOffered: true,
  capabilities: ['gcode_console'], heads: [{ tool: null }], hasBed: true, chamber: null, nozzleC: 219, bedC: 60, jobFile: 'Corkscrew_tree_x6.gcode',
})

export const alertsScreen = () => ({
  rows: [
    { id: 'h3c|tray4-low', printerId: 'h3c', printerName: 'H3C', jobName: null, jobPictureOf: null, category: 'note', title: 'tray 4 is nearly empty', advice: null, text: 'About 40 g of white left.', tone: 'warning', unread: false, recovered: false, atText: 'Yesterday 18:20', whenText: 'Yesterday 18:20', canDismiss: true },
  ],
  earlier: [
    { id: 'u1|done', printerId: 'u1', printerName: 'Snapmaker U1', jobName: null, jobPictureOf: null, category: 'note', title: 'Spring newt ×4 finished', advice: null, text: 'Plate cleared 16:20.', tone: 'good', unread: false, recovered: true, atText: 'Today 16:05', whenText: 'Today 16:05', canDismiss: false },
    { id: 'sv08|shutdown-incident', printerId: 'sv08', printerName: 'SV08 Max', jobName: null, jobPictureOf: null, category: 'note', title: 'shut down and was restarted', advice: null, text: 'Bed back at 60°, nozzle left cold. You resumed it.', tone: 'good', unread: false, recovered: true, atText: '19 Oct', whenText: '19 Oct', canDismiss: false },
  ],
  unread: 0, canClear: true, emptyTitle: null, emptyMessage: null,
})
void T0
