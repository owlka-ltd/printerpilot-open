// SIZE VS HOW MANY FIT. The Mac mirror of the phone's sheet: a printer drop-down, a one-line insight, and one row per size.
//
// The counts arrive a few sizes at a time, current size first, so the table fills from the middle out. Time and weight are the
// slicer's own estimate for one piece, worked out in the background on the hub, so they are asked again until it says done.
// Nothing here slices a plate or touches a printer: "Prepare N at X%" writes a new file on the hub and opens it in Prepare.

import { useEffect, useMemo, useRef, useState } from 'react'
import './sizeTable.css'
import { api, message, type MakeFlow, type SizeCount, type SizeEstimateRow } from './api'
import {
  DASH, askOrder, basisNote, buildRows, deltaLabel, duration, grams, insightFor, mm, percent, sizeSteps, sweetSpotLabel,
  type SizeRow,
} from './sizeTableLogic'

export interface SizePrinter {
  printerId: string
  name: string
  /** The hub knows this printer's plate. */
  canPrepare: boolean
}

const POLL_MS = 3000
const MAX_POLLS = 60

type EstimateState = { kind: 'idle' } | { kind: 'working' } | { kind: 'done' } | { kind: 'unavailable'; why: string }

export function SizeTablePanel({ path, name, printers, onFlow, onClose, pollMs = POLL_MS }: {
  path: string
  name: string
  printers: SizePrinter[]
  /** The file "Prepare N at X%" made, opened in the Prepare flow. Left out: counts only, no Prepare button. */
  onFlow?: (flow: MakeFlow) => void
  onClose: () => void
  pollMs?: number
}) {
  const current = 1
  const known = printers.filter((p) => p.canPrepare)
  const choices = known.length > 0 ? known : printers
  const [printerId, setPrinterId] = useState(choices[0]?.printerId ?? '')
  const [counts, setCounts] = useState<SizeCount[]>([])
  const [estimates, setEstimates] = useState<SizeEstimateRow[]>([])
  const [insight, setInsight] = useState<string | null>(null)
  const [accuracy, setAccuracy] = useState<string | null>(null)
  const [counting, setCounting] = useState(false)
  const [estimate, setEstimate] = useState<EstimateState>({ kind: 'idle' })
  const [problem, setProblem] = useState<string | null>(null)
  const [selected, setSelected] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const [prepareError, setPrepareError] = useState<string | null>(null)
  const run = useRef(0)
  const scales = useMemo(() => sizeSteps(current), [])

  useEffect(() => {
    if (!printerId) return
    const mine = ++run.current
    const live = () => run.current === mine
    setCounts([])
    setEstimates([])
    setInsight(null)
    setAccuracy(null)
    setProblem(null)
    setSelected(null)
    setCounting(true)
    setEstimate({ kind: 'working' })

    const fill = async () => {
      try {
        for (const chunk of askOrder(scales, current)) {
          const t = await api.makeSizeTable(path, printerId, chunk, current)
          if (!live()) return
          if (t.hidden) {
            setProblem('This hub cannot work out sizes yet. Update the PrinterPilot hub on your Mac.')
            setEstimate({ kind: 'idle' })
            return
          }
          if (t.problem && t.rows.length === 0) {
            setProblem(t.problem)
            return
          }
          setCounts((prev) => {
            const by = new Map(prev.map((r) => [r.scale, r]))
            for (const r of t.rows) by.set(r.scale, r)
            return [...by.values()].sort((a, b) => a.scale - b.scale)
          })
        }
        // Every size is cached on the hub now, so asking for all of them again is instant and gives the one-line headline.
        const all = await api.makeSizeTable(path, printerId, scales, current)
        if (live()) setInsight(all.insight)
      } catch (e) {
        if (live()) setProblem(message(e))
      } finally {
        if (live()) setCounting(false)
      }
    }

    const wait = async () => {
      for (let polls = 0; polls < MAX_POLLS; polls++) {
        try {
          const a = await api.makeSizeEstimate(path, printerId, current, scales)
          if (!live()) return
          setEstimates(a.rows)
          setAccuracy(a.accuracy)
          if (a.state === 'running') {
            setEstimate({ kind: 'working' })
          } else if (a.state === 'done') {
            setEstimate({ kind: 'done' })
            return
          } else {
            const have = a.rows.some((r) => r.grams != null || r.seconds != null)
            setEstimate({ kind: 'unavailable', why: a.message ?? (have ? 'The slicer was not available.' : 'No time or weight estimate for this one.') })
            return
          }
        } catch {
          if (live()) setEstimate({ kind: 'unavailable', why: 'The estimate could not be reached.' })
          return
        }
        await new Promise((r) => setTimeout(r, pollMs))
        if (!live()) return
      }
      if (live()) setEstimate({ kind: 'unavailable', why: 'The slicer is taking too long, so there is no time or weight yet.' })
    }

    void fill()
    void wait()
    return () => {
      run.current += 1
    }
  }, [path, printerId, scales, pollMs])

  const rows = useMemo(() => buildRows(counts, estimates, current), [counts, estimates])
  const headline = (insight && insight.length > 0 ? insight : null) ?? (counts.length > 0 ? insightFor(counts, current) : '')
  const sweet = rows.filter((r) => r.isSweetSpot)
  const printerName = choices.find((p) => p.printerId === printerId)?.name ?? 'this printer'
  const picked = selected != null ? rows.find((r) => Math.abs(r.scale - selected) < 1e-6 && r.fits >= 1) : undefined
  const note = basisNote(rows)

  const prepare = (r: SizeRow) => {
    setBusy(true)
    setPrepareError(null)
    api
      .makeFitsPrepare(path, name, printerId, r.fits, r.scale)
      .then((f) => onFlow?.(f))
      .catch((e) => setPrepareError(message(e)))
      .finally(() => setBusy(false))
  }

  return (
    <div className="stack" data-testid="size-panel">
      <div className="row-between">
        <h3 className="group-heading" style={{ margin: 0 }}>Size vs. how many fit</h3>
        <button className="secondary" onClick={onClose}>Close</button>
      </div>
      <div className="row-between" style={{ justifyContent: 'flex-start', gap: 8 }}>
        <label className="pp-caption-semi muted" htmlFor="size-printer">Printer</label>
        <select id="size-printer" value={printerId} onChange={(e) => setPrinterId(e.target.value)} data-testid="size-printer">
          {choices.map((p) => (
            <option key={p.printerId} value={p.printerId}>{p.name}</option>
          ))}
        </select>
        {counting && <span className="spinner" data-testid="size-counting" />}
      </div>
      {headline && <div className="pp-body selectable" data-testid="size-insight">{headline}</div>}
      {sweet.length > 0 && (
        <div className="size-sweet-chips" data-testid="size-sweet">
          {sweet.map((r) => (
            <button key={r.scale} className="size-chip" onClick={() => setSelected(r.scale)} data-testid={`size-sweet-${Math.round(r.scale * 100)}`}>
              {sweetSpotLabel(r)}
            </button>
          ))}
        </div>
      )}
      {problem ? (
        <div className="notice bad pp-body selectable" role="alert" data-testid="size-problem">{problem}</div>
      ) : (
        <table className="size-table" data-testid="size-table">
          <thead>
            <tr>
              <th>Size</th>
              <th className="num">On plate</th>
              <th className="num">Plate time</th>
              <th className="num">Plate filament</th>
              <th className="num">Each: time</th>
              <th className="num">Each: filament</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const cls = [r.isCurrent ? 'size-current' : '', r.isSweetSpot ? 'size-sweet' : '', selected === r.scale ? 'size-selected' : '', r.fits === 0 ? 'size-none' : '']
                .filter(Boolean)
                .join(' ')
              const d = deltaLabel(r.delta)
              return (
                <tr key={r.scale} className={cls} onClick={() => r.fits >= 1 && setSelected(r.scale)} data-testid={`size-row-${Math.round(r.scale * 100)}`}>
                  <td>
                    <span className="pp-body-medium">{percent(r.scale)}</span> <span className="pp-caption muted">{mm(r.largestMm)}</span>
                    {r.isCurrent && <span className="pp-caption muted"> now</span>}
                  </td>
                  <td className="num">
                    <span className="pp-body-medium">{r.fits}</span>
                    {d && <span className={r.delta! > 0 ? 'size-delta-up' : 'size-delta-down'}>{d}</span>}
                  </td>
                  <td className="num">{r.fits === 0 ? DASH : duration(r.plateSeconds)}</td>
                  <td className="num">{r.fits === 0 ? DASH : grams(r.plateGrams)}</td>
                  <td className="num muted">{duration(r.perPieceSeconds)}</td>
                  <td className="num muted">{grams(r.perPieceGrams)}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
      {rows.length === 0 && counting && !problem && <div className="muted pp-body">Counting...</div>}
      {estimate.kind === 'working' && !problem && (
        <div className="muted pp-caption" data-testid="size-estimate-working"><span className="spinner" /> Working out time and weight with the slicer...</div>
      )}
      {estimate.kind === 'unavailable' && !problem && <div className="muted pp-caption selectable" data-testid="size-estimate-unavailable">{estimate.why}</div>}
      {note && <div className="muted pp-caption selectable" data-testid="size-basis">{note}</div>}
      {accuracy && <div className="muted pp-caption selectable" data-testid="size-accuracy">{accuracy}</div>}
      <div className="muted pp-caption">Counts use the same layout as Fill the plate: copies may turn, and the printer's kept-clear areas are respected.</div>
      {picked && (
        <div className="row-between" data-testid="size-picked">
          <span className="pp-caption muted">{picked.fits} at {percent(picked.scale)} on the {printerName}</span>
          {onFlow && (
            <button className="primary" disabled={busy} onClick={() => prepare(picked)} data-testid="size-prepare">
              Prepare {picked.fits} at {percent(picked.scale)}
            </button>
          )}
        </div>
      )}
      {busy && <div className="muted pp-body"><span className="spinner" /> Laying the copies out...</div>}
      {prepareError && <div className="notice bad pp-body selectable" role="alert" data-testid="size-prepare-error">{prepareError}</div>}
    </div>
  )
}
