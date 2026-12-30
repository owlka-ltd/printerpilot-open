// THE DESKTOP MIRRORS THE PHONE, and this is what stops it drifting. The desktop is a port, not a share, so a new phone screen,
// hub route or printer action must not land without a row in desktop/parity/ios-parity.json saying what the desktop does about it.
//
// Three grains, because a screen-level map alone let the missing jog/home/extrude through: they live inside an
// already-mirrored Swift file.
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  DESKTOP,
  desktopActions,
  desktopRoutes,
  hubActions,
  iosRoutes,
  iosScreens,
  isSwiftScreen,
  normaliseRoute,
  productionRust,
  swiftRoutesIn,
  withoutTestModules,
} from './iosParityScan'

type Row = { status: string; files?: string[]; reason?: string; slice?: string; evidence?: string; gaps?: { what: string; slice: string }[] }
type Manifest = { screens: Record<string, Row>; routes: Record<string, Row>; actions: Record<string, Row> }

const manifest: Manifest = JSON.parse(readFileSync(join(DESKTOP, 'parity', 'ios-parity.json'), 'utf8'))
const rust = productionRust()
const rustText = rust.map((r) => r.text).join('\n')
const reached = desktopRoutes(rust)
const sendable = desktopActions(rust)

const STATUSES = ['desktop', 'make', 'phone-only', 'not-needed', 'unused', 'gap']
/** A reason has to say something: at least four words. */
const realWords = (s: string | undefined) => (s ?? '').trim().split(/\s+/).filter(Boolean).length >= 4

function rowProblems(kind: string, key: string, row: Row): string[] {
  const bad: string[] = []
  if (!STATUSES.includes(row.status)) bad.push(`${kind} ${key}: unknown status "${row.status}"`)
  if (/[*?]/.test(key)) bad.push(`${kind} ${key}: one row per thing, no wildcards`)
  if (['phone-only', 'not-needed', 'unused'].includes(row.status) && !realWords(row.reason))
    bad.push(`${kind} ${key}: "${row.status}" needs a reason in words`)
  if (row.status === 'gap' && !row.slice) bad.push(`${kind} ${key}: a gap names the plan slice that closes it`)
  for (const g of row.gaps ?? []) if (!realWords(g.what) || !g.slice) bad.push(`${kind} ${key}: a listed gap needs what and a slice`)
  return bad
}

describe('the scanner reads the code the way it is written', () => {
  it('knows a SwiftUI screen from a helper type', () => {
    expect(isSwiftScreen('struct AlertsView: View {')).toBe(true)
    expect(isSwiftScreen('private struct Row: Identifiable, View {')).toBe(true)
    expect(isSwiftScreen('struct AppearanceRoot<Content: View>: View {')).toBe(true)
    expect(isSwiftScreen('struct AlertsModel: Codable {')).toBe(false)
    expect(isSwiftScreen('enum ViewMode { case a }')).toBe(false)
  })
  it('spells a route the same whichever language built it', () => {
    expect(swiftRoutesIn('get("/v1/printers/\\(printerId)/commands")')).toEqual(['/v1/printers/{}/commands'])
    expect(swiftRoutesIn('"/v1/prints/\\(key.addingPercentEncoding(withAllowedCharacters: .x) ?? key)/answer"')).toEqual(['/v1/prints/{}/answer'])
    expect(normaliseRoute('/v1/printers/{id}/commands')).toBe('/v1/printers/{}/commands')
    expect(normaliseRoute('/v1/files/thumbnail?path=')).toBe('/v1/files/thumbnail')
    expect(normaliseRoute('/v1/adapt/jobs/')).toBe('/v1/adapt/jobs')
  })
  it('counts an action only where the desktop really sends it', () => {
    const fake = [
      { file: 'controls.rs', text: 'ControlRequest::Pause => ("pause", json!({})),\n  X => {\n    ("fan", json!({ "pct": 1 }))\n  }' },
      { file: 'other.rs', text: 'let pair = ("home", json!({}));' },
      { file: 'panels.rs', text: 'pub const ACTIONS: [&str; 2] = ["gcode", "calibrate"];' },
      { file: 'lib.rs', text: 'controls::request_body("start", &a, s, None); let label = "home";' },
    ]
    expect([...desktopActions(fake)].sort()).toEqual(['calibrate', 'fan', 'gcode', 'pause', 'start'])
  })
  it('drops inline test modules and keeps the code after them', () => {
    const src = 'fn a() { "/v1/real" }\n#[cfg(test)]\nmod tests {\n    fn t() { "/v1/only-a-test" }\n}\nfn b() { "/v1/after" }\n'
    const kept = withoutTestModules(src)
    expect(kept).toContain('/v1/real')
    expect(kept).toContain('/v1/after')
    expect(kept).not.toContain('/v1/only-a-test')
  })
  it('ignores a route that only a test spells', () => {
    const files = rust.map((r) => r.file)
    expect(files).toContain('controls.rs')
    expect(files.filter((f) => /(^|\/)(tests|wire_contract|end_to_end)\.rs$/.test(f))).toEqual([])
    expect(rust.every((r) => !/#\[cfg\(test\)\]\s*mod\s+\w+\s*\{/.test(r.text))).toBe(true)
  })
  it('finds a real amount of the phone, so an empty scan cannot pass', () => {
    expect(iosScreens().length).toBeGreaterThan(80)
    expect(iosRoutes().length).toBeGreaterThan(100)
    expect(hubActions()).toContain('jog')
    expect(reached.has('/v1/printers/{}/commands')).toBe(true)
  })
})

describe('every iPhone screen has a row', () => {
  const screens = iosScreens()
  it('no phone screen is unaccounted for', () => {
    const missing = screens.filter((s) => !(s in manifest.screens))
    expect(missing, `New iPhone screen(s) with no desktop decision. Add a row to desktop/parity/ios-parity.json: ${missing.join(', ')}`).toEqual([])
  })
  it('no row names a phone screen that is gone', () => {
    expect(Object.keys(manifest.screens).filter((k) => !screens.includes(k))).toEqual([])
  })
  it('every row is well formed and every desktop file it names exists', () => {
    const bad: string[] = []
    for (const [k, row] of Object.entries(manifest.screens)) {
      bad.push(...rowProblems('screen', k, row))
      if (row.status === 'desktop') {
        if (!row.files?.length) bad.push(`screen ${k}: "desktop" names the desktop file(s)`)
        for (const f of row.files ?? []) if (!existsSync(join(DESKTOP, f))) bad.push(`screen ${k}: ${f} does not exist`)
      }
    }
    expect(bad).toEqual([])
  })
})

describe('every hub route the phone calls is reached by the desktop or has a row', () => {
  const routes = iosRoutes()
  it('no phone route is unaccounted for', () => {
    const missing = routes.filter((r) => !reached.has(r) && !(r in manifest.routes))
    expect(missing, `The phone calls route(s) the desktop does not, with no row in ios-parity.json: ${missing.join(', ')}`).toEqual([])
  })
  it('rows are well formed, evidence is really in the desktop, and no row outlives its route', () => {
    const bad: string[] = []
    for (const [k, row] of Object.entries(manifest.routes)) {
      bad.push(...rowProblems('route', k, row))
      if (!routes.includes(k)) bad.push(`route ${k}: the phone no longer calls it; delete the row`)
      if (row.status === 'desktop' && !(row.evidence && rustText.includes(row.evidence)))
        bad.push(`route ${k}: "desktop" needs evidence text that appears in the desktop's shipping Rust`)
    }
    expect(bad).toEqual([])
  })
  it('a gap that has closed is noticed: the row must be updated', () => {
    const closed = Object.entries(manifest.routes).filter(([k, r]) => r.status === 'gap' && reached.has(k)).map(([k]) => k)
    expect(closed, 'The desktop now reaches these; remove their gap rows').toEqual([])
  })
})

describe('every printer action the hub takes is sent by the desktop or has a row', () => {
  const actions = hubActions()
  it('no action is unaccounted for', () => {
    const missing = actions.filter((a) => !sendable.has(a) && !(a in manifest.actions))
    expect(missing, `Hub action(s) the desktop never sends, with no row in ios-parity.json: ${missing.join(', ')}`).toEqual([])
  })
  it('rows are well formed, name real actions, and a closed gap is noticed', () => {
    const bad: string[] = []
    for (const [k, row] of Object.entries(manifest.actions)) {
      bad.push(...rowProblems('action', k, row))
      if (!actions.includes(k)) bad.push(`action ${k}: the hub has no such action`)
      if (row.status === 'gap' && sendable.has(k)) bad.push(`action ${k}: the desktop now sends it; remove the gap row`)
    }
    expect(bad).toEqual([])
  })
})
