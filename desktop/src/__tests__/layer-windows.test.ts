import { describe, expect, it } from 'vitest'
import { nextAsk } from '../layerWindows'

describe('where to go on after a window of layers', () => {
  it('stays on the same layer, asking for its next part, while parts remain', () => {
    expect(nextAsk({ next: 10, nextPart: 1 })).toEqual({ from: 10, part: 1 })
    expect(nextAsk({ next: 10, nextPart: 2 })).toEqual({ from: 10, part: 2 })
  })
  it('starts a new layer at part 0', () => {
    expect(nextAsk({ next: 11, nextPart: null })).toEqual({ from: 11, part: 0 })
  })
  it('stops when the print is loaded', () => {
    expect(nextAsk({ next: null, nextPart: null })).toBeNull()
  })
})
