// An open camera screen survives a Printers read that briefly lacks the printer's card (Mac sweep: the screen was
// rebuilt and its zoom reset to 1x under the pointer). MUTATION: return `open ? value : null` -> red.
import { renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { useHeldWhileOpen } from '../PrinterPage'

describe('useHeldWhileOpen', () => {
  it('keeps the last value while open, takes a new one, and forgets it when closed', () => {
    const { result, rerender } = renderHook(({ open, v }: { open: boolean; v: string | null }) => useHeldWhileOpen(open, v), {
      initialProps: { open: false, v: 'cam-a' as string | null },
    })
    expect(result.current).toBeNull()
    rerender({ open: true, v: 'cam-a' })
    expect(result.current).toBe('cam-a')
    rerender({ open: true, v: null })            // a read without the card
    expect(result.current).toBe('cam-a')
    rerender({ open: true, v: 'cam-b' })
    expect(result.current).toBe('cam-b')
    rerender({ open: false, v: null })
    expect(result.current).toBeNull()
    rerender({ open: true, v: null })            // reopened with no card: nothing stale
    expect(result.current).toBeNull()
  })
})
