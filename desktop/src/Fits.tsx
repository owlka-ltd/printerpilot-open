// HOW MANY FIT ON EACH PRINTER. The Mac mirror of the phone: one line under a model file, and behind it a panel with a to-scale
// picture of each printer's plate.
//
// This file DRAWS. The hub's words (the headline, each reason, the estimate, the long-plate warning) and every number
// (numbering, the estimate line, can-prepare) arrive decided from Rust (`make/fits.rs`). Nothing here slices and nothing
// here touches a printer: "Prepare N" writes a new file on the hub with N copies and opens it in the Prepare flow.

import { useEffect, useState } from 'react'
import { api, message, type Fits, type FitsPoint, type FitsPrinter, type MakeFlow } from './api'
import { SizeTablePanel } from './SizeTable'

/** A model the hub can lay out: 3MF or STL. Nothing else is asked about. */
export function isFitsModel(name: string): boolean {
  return /\.(3mf|stl)$/i.test(name)
}

// ONE ASK PER FILE. The answer for a big model can take ~10 s on the hub, so a folder of rows must not fire them all at
// once: two at a time, and an answer (even "older hub", null) is remembered. A failure is NOT remembered, so the next
// look asks again.
const answers = new Map<string, Promise<Fits | null>>()
const waiting: (() => void)[] = []
let running = 0
const AT_ONCE = 2

function next() {
  while (running < AT_ONCE && waiting.length > 0) waiting.shift()?.()
}

export function askFits(path: string): Promise<Fits | null> {
  const known = answers.get(path)
  if (known) return known
  const p = new Promise<Fits | null>((resolve, reject) => {
    waiting.push(() => {
      running += 1
      api
        .makeFits(path)
        .then(resolve, reject)
        .finally(() => {
          running -= 1
          next()
        })
    })
    next()
  })
  answers.set(path, p)
  p.catch(() => {
    if (answers.get(path) === p) answers.delete(path)
  })
  return p
}

/** For tests: forget every remembered answer. */
export function forgetFits() {
  answers.clear()
  waiting.length = 0
  running = 0
}

// ------------------------------------------------------------------------------------------------ the plate preview

const pts = (poly: FitsPoint[], maxY: number, minX: number) => poly.map(([x, y]) => `${(x - minX).toFixed(2)},${(maxY - y).toFixed(2)}`).join(' ')
const centre = (poly: FitsPoint[]): FitsPoint => [
  poly.reduce((a, p) => a + p[0], 0) / poly.length,
  poly.reduce((a, p) => a + p[1], 0) / poly.length,
]

/** The plate to scale: the bed outline, keep-out areas shaded and captioned, each copy numbered in layout order. The front
 * of the bed is at the bottom (the printer's y runs front to back, the picture's runs top to bottom). */
export function PlatePreview({ printer }: { printer: FitsPrinter }) {
  const bed = printer.bed
  if (!bed || bed.polygon.length < 3) return null
  const xs = bed.polygon.map((p) => p[0])
  const ys = bed.polygon.map((p) => p[1])
  const [minX, maxX, minY, maxY] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)]
  const [w, h] = [maxX - minX, maxY - minY]
  const font = Math.max(w, h) / 26
  return (
    <svg
      viewBox={`0 0 ${w} ${h}`}
      role="img"
      aria-label={`${printer.name} plate with ${printer.fits} ${printer.fits === 1 ? 'copy' : 'copies'}`}
      data-testid={`fits-plate-${printer.printerId}`}
      style={{ width: '100%', maxWidth: 360, background: 'var(--surface-2, #f3f3f3)', borderRadius: 6 }}
    >
      <polygon points={pts(bed.polygon, maxY, minX)} fill="none" stroke="currentColor" strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
      {bed.keptClear.map((k, i) => {
        const [cx, cy] = centre(k.polygon)
        return (
          <g key={i} data-testid={`fits-keepout-${printer.printerId}-${i}`}>
            <polygon points={pts(k.polygon, maxY, minX)} fill="rgba(200,80,60,0.28)" stroke="rgba(200,80,60,0.8)" strokeWidth={1} vectorEffect="non-scaling-stroke" />
            <text x={cx - minX} y={maxY - cy} fontSize={font * 0.8} textAnchor="middle" dominantBaseline="middle" fill="currentColor">
              {k.what}
            </text>
          </g>
        )
      })}
      {printer.copies.map((c) => {
        if (c.polygon.length < 3) return null
        const [cx, cy] = centre(c.polygon)
        return (
          <g key={c.number} data-testid={`fits-copy-${printer.printerId}-${c.number}`}>
            <polygon points={pts(c.polygon, maxY, minX)} fill="rgba(60,120,220,0.35)" stroke="rgba(60,120,220,0.9)" strokeWidth={1} vectorEffect="non-scaling-stroke" />
            <text x={cx - minX} y={maxY - cy} fontSize={font} textAnchor="middle" dominantBaseline="middle" fill="currentColor">
              {c.number}
            </text>
          </g>
        )
      })}
    </svg>
  )
}

// ------------------------------------------------------------------------------------------------ the panel

function PrinterFits({ p, estimateNote, busy, onPrepare }: {
  p: FitsPrinter
  estimateNote: string | null
  busy: boolean
  /** Absent = counts only: no "Prepare N" and no count box (a model that is not in the Library, or a screen with no
   * route into the Prepare flow). */
  onPrepare?: (printerId: string, count: number) => void
}) {
  const [count, setCount] = useState(p.fits)
  useEffect(() => setCount(p.fits), [p.fits])
  const n = Math.max(1, Math.min(p.fits, count || 1))
  return (
    <div className="card detail-card" data-testid={`fits-printer-${p.printerId}`}>
      <div className="row-between">
        <span className="pp-body-medium">{p.name}</span>
        <span className="pp-headline" data-testid={`fits-count-${p.printerId}`}>Fits {p.fits}</span>
      </div>
      {p.reason && <div className="pp-body muted selectable">{p.reason}</div>}
      <PlatePreview printer={p} />
      {p.estimateLine ? (
        <div className="pp-caption selectable" data-testid={`fits-estimate-${p.printerId}`}>{p.estimateLine}</div>
      ) : (
        p.fits > 0 && estimateNote && <div className="pp-caption muted selectable" data-testid={`fits-estimate-note-${p.printerId}`}>{estimateNote}</div>
      )}
      {p.long && (
        <div className="notice pp-body selectable" data-testid={`fits-long-${p.printerId}`}>
          <div>{p.long.why}</div>
          {p.long.suggest !== null && (
            <div style={{ marginTop: 6 }}>
              <button className="secondary" disabled={busy} onClick={() => setCount(p.long?.suggest ?? p.fits)} data-testid={`fits-use-${p.printerId}`}>
                Use {p.long.suggest}
              </button>
            </div>
          )}
        </div>
      )}
      {p.canPrepare && onPrepare && (
        <div className="row-between" style={{ marginTop: 8 }}>
          <input
            type="number"
            min={1}
            max={p.fits}
            value={count}
            disabled={busy}
            onChange={(e) => setCount(Math.max(1, Math.min(p.fits, Number(e.target.value) || 1)))}
            aria-label={`How many for the ${p.name}`}
            data-testid={`fits-input-${p.printerId}`}
            style={{ width: 90 }}
          />
          <button className="primary" disabled={busy} onClick={() => onPrepare(p.printerId, n)} data-testid={`fits-prepare-${p.printerId}`}>
            Prepare {n} for the {p.name}
          </button>
        </div>
      )}
    </div>
  )
}

export function FitsPanel({ fits, busy, error, onPrepare, onClose }: {
  fits: Fits
  busy: boolean
  error: string | null
  onPrepare?: (printerId: string, count: number) => void
  onClose: () => void
}) {
  return (
    <div className="stack" data-testid="fits-panel">
      <div className="row-between">
        <h3 className="group-heading" style={{ margin: 0 }}>How many fit</h3>
        <button className="secondary" onClick={onClose}>Close</button>
      </div>
      {fits.printers.map((p) => (
        <PrinterFits key={p.printerId} p={p} estimateNote={fits.estimateNote} busy={busy} onPrepare={onPrepare} />
      ))}
      {busy && (
        <div className="muted pp-body"><span className="spinner" /> Laying the copies out...</div>
      )}
      {error && (
        <div className="notice bad pp-body selectable" role="alert">{error}</div>
      )}
    </div>
  )
}

// ------------------------------------------------------------------------------------------------ the line

/** The one line under a model file, and the panel behind it. Nothing at all on an older hub. `onFlow` gets the file
 * "Prepare N" made, already opened in the Prepare flow for that printer. Leave `onFlow` out and the panel shows counts
 * only, with no Prepare controls (a model from MakerWorld/Printables is not in the Library yet: the licence question is
 * asked by "Print this", so it is not skipped here; the Files sheet has no route into Prepare either). */
export function FitsLine({ path, name, onFlow }: { path: string; name: string; onFlow?: (flow: MakeFlow) => void }) {
  const [fits, setFits] = useState<Fits | null | undefined>(undefined)
  const [open, setOpen] = useState(false)
  const [sizes, setSizes] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const asks = isFitsModel(path) || isFitsModel(name)
  useEffect(() => {
    if (!asks) return
    let live = true
    setFits(undefined)
    askFits(path).then(
      (f) => live && setFits(f),
      () => live && setFits(null),
    )
    return () => {
      live = false
    }
  }, [path, asks])
  if (!asks || fits === null) return null
  if (fits === undefined) {
    return (
      <span className="pp-caption muted" data-testid="fits-waiting">
        <span className="spinner" /> Working out how many fit...
      </span>
    )
  }
  if (fits.problem) return <span className="pp-caption muted selectable" data-testid="fits-problem">{fits.problem}</span>
  if (!fits.headline) return null
  const prepare = (printerId: string, count: number) => {
    setBusy(true)
    setError(null)
    api
      .makeFitsPrepare(path, name, printerId, count)
      .then((f) => onFlow?.(f))
      .catch((e) => setError(message(e)))
      .finally(() => setBusy(false))
  }
  return (
    <div className="stack" data-testid="fits">
      <button className="secondary" onClick={() => setOpen((v) => !v)} aria-expanded={open} data-testid="fits-line" style={{ textAlign: 'left' }}>
        {fits.headline}
      </button>
      {fits.printers.some((p) => p.canPrepare) && (
        <div>
          <button className="secondary" onClick={() => setSizes((v) => !v)} aria-expanded={sizes} data-testid="size-open">
            Size vs. how many fit
          </button>
        </div>
      )}
      {sizes && (
        <SizeTablePanel
          path={path}
          name={name}
          printers={fits.printers.map((p) => ({ printerId: p.printerId, name: p.name, canPrepare: p.canPrepare }))}
          onFlow={onFlow}
          onClose={() => setSizes(false)}
        />
      )}
      {open && <FitsPanel fits={fits} busy={busy} error={error} onPrepare={onFlow ? prepare : undefined} onClose={() => setOpen(false)} />}
    </div>
  )
}
