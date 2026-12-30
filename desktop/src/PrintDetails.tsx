// The three cards on a print's detail that the phone's "Print details" screen has (`JobDetailView.swift`): how many parts came
// out usable, the slicer settings it was sliced with, and the bed it printed on.
//
// This file renders and nothing else. Which steppers are offered, their limits, what they start at, every sentence, which
// settings lead and what a missing record says are decided in Rust (`printdetails.rs`). The bed is drawn with the printer
// page's own mesh picture (`MeshPreview` / `MeshDialog` in `PrinterPanels.tsx`), not a copy of it.
//
// The only write here is the usable count, a note in the hub's ledger. It addresses no printer.

import { useCallback, useEffect, useState } from 'react'
import { api, message, type BedHint, type BedView, type SettingsView, type UsableView } from './api'
import { MeshDialog, MeshPreview } from './PrinterPanels'
import { meshStats } from './panels'

// ------------------------------------------------------------------------------ how many came out usable

export function UsableCard({
  printerId,
  printId,
  start,
  onSaved,
}: {
  printerId: string
  printId: string
  start: UsableView
  /** The screen reads the print again so what it shows is what the hub now holds. */
  onSaved: () => void
}) {
  const [v, setV] = useState<UsableView>(start)
  const [saving, setSaving] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  // A fresh answer from the hub (after a save, or a different print) starts the steppers again from it.
  useEffect(() => setV(start), [start])

  const step = (field: 'attempted' | 'usable', to: number) => {
    setProblem(null)
    api.usableAdjust(v.attempted, v.usable, field, to).then(setV).catch((e) => setProblem(message(e)))
  }

  const save = async () => {
    if (saving) return
    setSaving(true)
    setProblem(null)
    try {
      await api.jobUsableSave(printerId, printId, v.usable, v.attempted)
      onSaved()
    } catch (e) {
      setProblem(message(e))
    } finally {
      setSaving(false)
    }
  }

  return (
    <section className="card detail-card" data-testid="usable-card">
      <h3 className="pp-headline" style={{ margin: '0 0 10px' }}>
        {v.question}
      </h3>
      <div className="lines">
        <Stepper
          testId="usable-attempted"
          label={v.attemptedLabel}
          value={v.attempted}
          min={v.attemptedMin}
          max={v.attemptedMax}
          onChange={(n) => step('attempted', n)}
        />
        <Stepper
          testId="usable-usable"
          label={v.usableLabel}
          value={v.usable}
          min={v.usableMin}
          max={v.usableMax}
          onChange={(n) => step('usable', n)}
        />
      </div>
      {problem && (
        <div className="notice bad pp-caption" role="alert" style={{ marginTop: 10 }}>
          {problem}
        </div>
      )}
      <div style={{ marginTop: 10 }}>
        <button disabled={saving} onClick={() => void save()} data-testid="usable-save">
          {saving ? 'Saving...' : v.saveLabel}
        </button>
      </div>
    </section>
  )
}

function Stepper({
  testId,
  label,
  value,
  min,
  max,
  onChange,
}: {
  testId: string
  label: string
  value: number
  min: number
  max: number
  onChange: (n: number) => void
}) {
  const name = label.split(':')[0]
  return (
    <div className="row-between" data-testid={testId}>
      <span className="pp-body">{label}</span>
      <span className="ctl-buttons">
        <button className="secondary" aria-label={`One fewer ${name.toLowerCase()}`} disabled={value <= min} onClick={() => onChange(value - 1)}>
          -
        </button>
        <button className="secondary" aria-label={`One more ${name.toLowerCase()}`} disabled={value >= max} onClick={() => onChange(value + 1)}>
          +
        </button>
      </span>
    </div>
  )
}

// ------------------------------------------------------------------------------------ sliced with

/** "Sliced with": read-only. The hub's answer, or the sentence that it holds none. */
export function SlicedWithCard({ printerId, printId }: { printerId: string; printId: string }) {
  const [view, setView] = useState<SettingsView | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const [search, setSearch] = useState('')

  const load = useCallback(() => {
    let live = true
    setView(null)
    setFailed(null)
    api
      .jobSettings(printerId, printId)
      .then((v) => live && setView(v))
      .catch((e) => live && setFailed(message(e)))
    return () => {
      live = false
    }
  }, [printerId, printId])
  useEffect(load, [load])

  if (failed) {
    return (
      <section className="card detail-card" data-testid="settings-card">
        <h3 className="pp-headline" style={{ margin: '0 0 10px' }}>Sliced with</h3>
        <div className="notice bad pp-caption" role="alert">
          This print's settings couldn't be loaded. {failed}
          <div style={{ marginTop: 8 }}>
            <button className="secondary" onClick={load}>Try again</button>
          </div>
        </div>
      </section>
    )
  }
  if (!view) return null

  const q = search.trim().toLowerCase()
  const shown = q ? view.entries.filter((e) => e.haystack.includes(q)) : view.entries
  return (
    <section className="card detail-card" data-testid="settings-card">
      <h3 className="pp-headline" style={{ margin: '0 0 10px' }}>{view.title}</h3>
      {!view.recorded ? (
        <p className="pp-body muted" style={{ margin: 0 }} data-testid="settings-none">{view.noneWords}</p>
      ) : (
        <>
          <p className="pp-caption muted" style={{ margin: '0 0 10px' }}>{view.note}</p>
          {view.keyLines.length > 0 && !q && (
            <div className="lines" data-testid="settings-key">
              {view.keyLines.map((l) => (
                <div className="fact" key={l.key}>
                  <span className="pp-body muted">{l.label}</span>
                  <span className="pp-body-medium selectable">{l.value}</span>
                </div>
              ))}
            </div>
          )}
          <details style={{ marginTop: 10 }}>
            <summary className="pp-caption-semi">{view.allHeading}</summary>
            <input
              type="search"
              placeholder={view.searchPrompt}
              aria-label={view.searchPrompt}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              style={{ margin: '8px 0', width: '100%' }}
            />
            <div className="lines" data-testid="settings-all">
              {shown.map((e) => (
                <div className="fact" key={e.key}>
                  <span className="pp-caption muted selectable">{e.key}</span>
                  <span className="pp-caption selectable">{e.value}</span>
                </div>
              ))}
            </div>
          </details>
        </>
      )}
    </section>
  )
}

// ------------------------------------------------------------------------------------ the bed

/** "The bed it printed on". Only a captured bed has a picture; everything else is said in words, and never drawn flat. */
export function BedCard({ printerId, printId, hint }: { printerId: string; printId: string; hint: BedHint }) {
  const [view, setView] = useState<BedView | null>(null)
  const [open, setOpen] = useState(false)

  useEffect(() => {
    let live = true
    setView(null)
    setOpen(false)
    api
      .jobBed(printerId, printId)
      .then((v) => live && setView(v))
      .catch(
        () =>
          live &&
          setView({ title: hint.title, state: 'couldNotLoad', words: "The bed reading for this print couldn't be loaded just now.", mesh: null, profile: null, whenNote: null }),
      )
    return () => {
      live = false
    }
  }, [printerId, printId, hint.title])

  const stats = view?.mesh ? meshStats(view.mesh) : null
  return (
    <section className="card detail-card" data-testid="bed-card">
      <h3 className="pp-headline" style={{ margin: '0 0 10px' }}>{hint.title}</h3>
      {!view ? (
        hint.words ? (
          <p className="pp-body" style={{ margin: 0 }} data-testid="bed-words">{hint.words}</p>
        ) : (
          <div className="muted pp-caption"><span className="spinner" /> Loading the bed…</div>
        )
      ) : view.mesh && stats ? (
        <>
          <MeshPreview mesh={view.mesh} stats={stats} onOpen={() => setOpen(true)} />
          <div className="pp-caption muted" style={{ marginTop: 6 }}>
            {view.whenNote} {view.profile && `Profile: ${view.profile}.`}
          </div>
          <div style={{ marginTop: 8 }}>
            <button className="secondary" onClick={() => setOpen(true)} data-testid="bed-open">Turn it over</button>
          </div>
          {open && <MeshDialog data={view.meshData ?? { mesh: view.mesh }} printerId={printerId} onClose={() => setOpen(false)} />}
        </>
      ) : (
        <p className="pp-body" style={{ margin: 0 }} data-testid="bed-words">{view.words}</p>
      )}
    </section>
  )
}
