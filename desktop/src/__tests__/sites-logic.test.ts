// The pure parts of the MakerWorld / Printables screens: filters -> the query string, the chips, the answers.
import { describe, expect, it } from 'vitest'
import { bestChoice, emptyFilters, interpret, modelsQuery, safeImage, visibleChips, type FilterDef, type ModelPage } from '../sitesLogic'

const schema: FilterDef[] = [
  { id: 'tag', title: 'Model tags', kind: 'chips', options: [{ id: 'featured', title: 'Featured' }] },
  { id: 'printers', title: 'My printers', kind: 'printers' },
  { id: 'nozzle', title: 'Nozzle', kind: 'chips', options: [{ id: '0.4', title: '0.4' }, { id: '0.6', title: '0.6' }] },
  { id: 'colour', title: 'Colour', kind: 'single', options: [{ id: 'single', title: 'Single' }, { id: 'multi', title: 'Multi' }] },
  { id: 'time', title: 'Print time', kind: 'range', min: 0, max: 600, unit: 'min' },
  { id: 'weight', title: 'Weight', kind: 'range', min: 0, max: 1000, unit: 'g' },
  { id: 'licence', title: 'Licence', kind: 'chips', options: [{ id: 'CC0', title: 'CC0' }, { id: 'BY', title: 'BY' }] },
  { id: 'filament', title: 'My filament', kind: 'filament' },
]
const base = { q: '', chip: null, sort: null, cursor: null }

describe('modelsQuery', () => {
  it('sends nothing for an untouched search', () => {
    expect(modelsQuery({ ...base, filters: emptyFilters() }, schema)).toBe('')
  })
  it('writes comma lists, a single, ranges and the filament mode under the contract names', () => {
    const f = emptyFilters()
    f.lists = { printers: ['sv08max', 'a1'], nozzle: ['0.4', '0.6'], licence: ['CC0', 'BY'], tag: ['featured'] }
    f.singles = { colour: 'multi' }
    f.ranges = { time: { lo: 30, hi: 120 }, weight: { lo: null, hi: 250 } }
    f.filament = 'both'
    const qs = modelsQuery({ q: 'dragon wing', chip: 'trending', sort: 'hotScore', cursor: 'c2', filters: f }, schema)
    expect(qs).toBe(
      'q=dragon%20wing&chip=trending&sort=hotScore&cursor=c2&tag=featured&printers=sv08max,a1&nozzle=0.4,0.6&colour=multi' +
        '&time_min=30&time_max=120&weight_max=250&licence=CC0,BY&my_filament=both',
    )
  })
  it('leaves an open end out, never sends it as zero', () => {
    const f = emptyFilters()
    f.ranges = { time: { lo: null, hi: null }, weight: { lo: 20, hi: null } }
    expect(modelsQuery({ ...base, filters: f }, schema)).toBe('weight_min=20')
  })
  it('drops a choice for a filter the site does not list', () => {
    const f = emptyFilters()
    f.filament = 'material'
    f.lists = { licence: ['BY'] }
    const onlyLicence = schema.filter((s) => s.id === 'licence')
    expect(modelsQuery({ ...base, filters: f }, onlyLicence)).toBe('licence=BY')
  })
})

describe('chips, pictures and answers', () => {
  it('never offers Laser & Cut', () => {
    const chips = [
      { id: 't', title: 'Trending', kind: 'feed' as const },
      { id: 'laser', title: 'Laser & Cut', kind: 'category' as const },
      { id: 'toys', title: 'Toys', kind: 'category' as const },
    ]
    expect(visibleChips(chips).map((c) => c.id)).toEqual(['t', 'toys'])
  })
  it('only https pictures are used', () => {
    expect(safeImage('https://cdn.example/a.jpg')).toBe('https://cdn.example/a.jpg')
    expect(safeImage('javascript:alert(1)')).toBeNull()
    expect(safeImage('data:image/png;base64,AA')).toBeNull()
    expect(safeImage('/local/path')).toBeNull()
  })
  it('sorts a hub answer', () => {
    expect(interpret(200, { items: [] }, 'X').kind).toBe('ok')
    expect(interpret(409, { fetch_via_client: { site: 'makerworld', origin: 'o', method: 'GET', path: '/p' }, kind: 'cards' }, 'X').kind).toBe('viaClient')
    const off = interpret(503, { error: 'Backed off.', fix: 'Try later.', fallback_url: 'https://makerworld.com/en' }, 'X')
    expect(off).toEqual({ kind: 'unavailable', sentence: 'Backed off. Try later.', fallbackUrl: 'https://makerworld.com/en' })
    expect(interpret(500, {}, 'X').kind).toBe('error')
  })
  it('Print this picks the profile that fits his printer and filament, else a 3MF', () => {
    const page = {
      profiles: [
        { id: 'a', matches: { printer_id: null, filament: null } },
        { id: 'b', matches: { printer_id: 'sv08max', filament: true } },
        { id: 'c', matches: { printer_id: 'sv08max', filament: false } },
      ],
      files: [],
    } as unknown as ModelPage
    expect(bestChoice(page)).toEqual({ profile_id: 'b' })
    const files = { profiles: [], files: [{ id: 's', kind: 'stl' }, { id: 'm', kind: '3mf' }] } as unknown as ModelPage
    expect(bestChoice(files)).toEqual({ file_id: 'm' })
    expect(bestChoice({ profiles: [], files: [] } as unknown as ModelPage)).toBeNull()
  })
})
