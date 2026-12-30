// The model page's mismatch warning uses the hub's colour rule (colour_match.py), ported to colourNear.ts. These pin the
// port to the hub's own numbers, and the band edge to the hub's: near shades (the U1's real pairings) never warn.
import { describe, expect, it } from 'vitest'
import { clearlyDifferent, deltaE } from '../colourNear'

describe('colourNear (the hub colour_match.delta_e, ported)', () => {
  // MUTATION: drop any CIEDE2000 term (rt, sh, the G factor) -> these drift from the hub's numbers -> red.
  it.each([
    ['#FCEF01', '#F8F81C', 3.148],
    ['#D4B1DD', '#FFFFFF', 24.448],
    ['#2E7D32', '#C62828', 63.492],
    ['#C62828', '#7CB342', 64.96],
    ['#2E7D32', '#7CB342', 20.645],
    ['#012BF2', '#1E88E5', 28.68],
  ])('%s against %s is %f, as the hub measures it', (a, b, want) => {
    expect(deltaE(a, b)).toBeCloseTo(want, 2)
  })

  it('warns only on a clearly different colour, and never on a colour nobody can read', () => {
    expect(clearlyDifferent('#C62828', '#7CB342')).toBe(true) // red on the U1's green head
    expect(clearlyDifferent('#2E7D32', '#7CB342')).toBe(false) // sage green on a neon green reel: the same colour
    expect(clearlyDifferent('#012BF2', '#1E88E5')).toBe(false) // a pairing the U1 itself chose
    expect(clearlyDifferent('#C62828', null)).toBe(false) // an untagged head: unknown, no verdict
    expect(deltaE('nonsense', '#FFFFFF')).toBeNull()
  })
})
