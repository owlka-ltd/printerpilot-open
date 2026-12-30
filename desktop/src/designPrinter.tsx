// Which printer a design is checked against (Describe it, several to choose from). Kept out of Ask.tsx, whose one effect is
// pinned by a source guard (lib.rs `the_asks_are_made_only_from_a_click...`): this effect reads the printers, never a model.
import { useEffect, useState } from 'react'
import { api } from './api'

/** WHICH PRINTER TO CHECK A DESIGN AGAINST. With several printers the hub keeps no part it could not check against a bed,
 *  and the screen offered no way to say which: every Describe it on a several-printer hub ended "I designed that, but I
 *  will not keep a part I could not finish checking" (Mac UX sweep). The choice is remembered on this Mac. */
const DESIGN_PRINTER_KEY = 'pp.design.printer'
export function useDesignPrinter(): { printers: { id: string; name: string }[]; printerId: string | null; setPrinterId: (id: string) => void } {
  const [printers, setPrinters] = useState<{ id: string; name: string }[]>([])
  const [printerId, setId] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    api
      .printers()
      .then((ps) => {
        if (!live) return
        const list = (ps ?? []).map((p) => ({ id: p.id, name: p.name || p.id }))
        setPrinters(list)
        let kept: string | null = null
        try {
          kept = localStorage.getItem(DESIGN_PRINTER_KEY)
        } catch {
          kept = null
        }
        setId(list.find((p) => p.id === kept)?.id ?? list[0]?.id ?? null)
      })
      .catch(() => {})
    return () => {
      live = false
    }
  }, [])
  const setPrinterId = (id: string) => {
    setId(id)
    try {
      localStorage.setItem(DESIGN_PRINTER_KEY, id)
    } catch {
      /* not remembered; the choice still holds on this screen */
    }
  }
  return { printers, printerId, setPrinterId }
}

export function DesignPrinter({ printers, printerId, onChange, disabled, testid }: {
  printers: { id: string; name: string }[]
  printerId: string | null
  onChange: (id: string) => void
  disabled?: boolean
  testid: string
}) {
  if (printers.length < 2) return null
  return (
    <label className="pp-caption muted" style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
      Check it fits on
      <select value={printerId ?? ''} disabled={disabled} onChange={(e) => onChange(e.target.value)} aria-label="Check it fits on" data-testid={testid}>
        {printers.map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
          </option>
        ))}
      </select>
    </label>
  )
}
