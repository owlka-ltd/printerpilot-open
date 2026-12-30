// Handy's "Customize colours", the screen's half: Reset, and what is remembered per file and printer.
// Every test names the one-line break that turns it red (each was run).
import { describe, expect, it } from 'vitest'
import { KEEP, STORE_KEY, isChanged, load, normalise, reset, resolved, save, setChoice, type Store } from '../viewerColours'

const memory = (): Store & { data: Record<string, string> } => {
  const data: Record<string, string> = {}
  return { data, getItem: (k) => data[k] ?? null, setItem: (k, v) => void (data[k] = v) }
}
const file = ['#FF0000', '#0000FF']
const defaults = ['#D81B1B', '#1E4FD8']

describe('Reset', () => {
  // MUTATION: make `resolved` fall back to the file's colour before the printer default -> the untouched and Reset rows
  // show the file's colours instead of the loaded filament, red.
  it('restores the printers default, not the file colours', () => {
    expect(resolved(file, {}, defaults)).toEqual(['#D81B1B', '#1E4FD8'])
    let e = setChoice({}, 0, '#00ff00')
    expect(resolved(file, e, defaults)).toEqual(['#00FF00', '#1E4FD8'])
    expect(isChanged(e)).toBe(true)
    e = reset()
    expect(isChanged(e)).toBe(false)
    expect(resolved(file, e, defaults)).toEqual(['#D81B1B', '#1E4FD8'])
  })
  it('falls back to the files own colour, then plain, when there is no default', () => {
    expect(resolved(['#abcdef', null], {})).toEqual(['#ABCDEF', null])
    expect(resolved(['#abcdef', null], {}, [null, null])).toEqual(['#ABCDEF', null])
  })
  it('ignores a choice that is not a colour', () => {
    expect(setChoice({}, 0, 'nope')).toEqual({})
    expect(normalise('1e4fd8ff')).toBe('#1E4FD8')
  })
})

describe('remembered per file and printer', () => {
  // MUTATION: drop `printer` from `key()` -> another printer inherits the choice, red. Same for `file`.
  it('is kept per file and per printer', () => {
    const m = memory()
    save(m, setChoice({}, 1, '#00FF00'), '/a.3mf', 'sv08', file)
    expect(load(m, '/a.3mf', 'sv08', file)).toEqual({ 1: '#00FF00' })
    expect(load(m, '/a.3mf', 'a1', file)).toEqual({})
    expect(load(m, '/b.3mf', 'sv08', file)).toEqual({})
  })
  // MUTATION: store by part index instead of the file colour -> comes back on the wrong part, red.
  it('follows the colour when the parts come back in another order', () => {
    const m = memory()
    save(m, setChoice({}, 1, '#00FF00'), 'f', 'p', ['#FF0000', '#0000FF'])
    expect(load(m, 'f', 'p', ['#0000FF', '#FF0000'])).toEqual({ 0: '#00FF00' })
  })
  // MUTATION: make `save` keep an empty edit as an entry -> the choice survives Reset then Confirm, red.
  it('Reset then Confirm forgets the choice', () => {
    const m = memory()
    save(m, setChoice({}, 0, '#00FF00'), 'f', 'p', ['#FF0000'])
    expect(load(m, 'f', 'p', ['#FF0000'])).toEqual({ 0: '#00FF00' })
    save(m, reset(), 'f', 'p', ['#FF0000'])
    expect(load(m, 'f', 'p', ['#FF0000'])).toEqual({})
  })
  // MUTATION: remove the KEEP trimming -> 225 entries stored, red.
  it('is bounded, keeping the newest', () => {
    const m = memory()
    for (let i = 0; i < KEEP + 25; i++) save(m, { 0: '#00FF00' }, `f${i}`, 'p', ['#FF0000'], i)
    expect(Object.keys(JSON.parse(m.data[STORE_KEY])).length).toBe(KEEP)
    expect(load(m, `f${KEEP + 24}`, 'p', ['#FF0000'])).toEqual({ 0: '#00FF00' })
    expect(load(m, 'f0', 'p', ['#FF0000'])).toEqual({})
  })
  it('survives a corrupt store', () => {
    const m = memory()
    m.data[STORE_KEY] = '{not json'
    expect(load(m, 'f', 'p', file)).toEqual({})
  })
})
