// "Cut into or add onto": pick cut or add, a shape (with sizes) or another Library model, where it goes, and "Make it". The
// result is a NEW Library model (one STL mesh); the original is never touched. Works for an STL and a 3MF. It touches no printer.
//
// This file draws and nothing else. Every sentence is Rust's (`meshcombine.rs`, handed over as `words`); the form holds what
// was typed as TEXT and sends it, and Rust reads the numbers. A refusal is the hub's own sentence, shown whole. The hub is
// asked in ONE place, the "Make it" click, which lives in `Models.tsx` (this file receives `onMake` and calls no hub route).
// The flattening is said BEFORE that button, in the file as on the screen.

import { useEffect, useState } from 'react'
import { api, message, type MeshDone, type MeshDraft, type MeshWords, type ModelChoice } from './api'
import { Picture } from './Picture'

/** What the form starts as. These are the form's own starting TEXT, not computed values. */
export const blankMesh = (): MeshDraft => ({
  op: 'cut',
  toolKind: 'shape',
  shape: 'cylinder',
  diameter: '',
  width: '',
  depth: '',
  height: '',
  through: false,
  axis: 'z',
  toolModelId: '',
  atX: '',
  atY: '',
  atZ: '',
  restOnTop: false,
  baseScale: '',
  toolScale: '',
})

export function MeshDoneCard({ d }: { d: MeshDone }) {
  return (
    <div className="notice good" data-testid="mesh-done">
      {d.saved.path && <Picture of={{ path: d.saved.path }} kind={d.saved.format} large />}
      <div className="pp-headline">{d.title}</div>
      <div className="pp-body selectable" style={{ marginTop: 6 }}>
        {d.text}
      </div>
      {d.hubSummary && (
        <div className="pp-body selectable" style={{ marginTop: 8 }} data-testid="mesh-hub-summary">
          {d.hubSummary}
        </div>
      )}
      {d.measured.map((m, i) => (
        <div key={i} className="pp-caption muted" data-testid="mesh-measured">
          {m}
        </div>
      ))}
      {d.notes.map((n, i) => (
        <div key={i} className="pp-body tone-warning selectable" style={{ marginTop: 8 }}>
          {n}
        </div>
      ))}
      {d.meshNote && (
        <div className="pp-caption muted selectable" style={{ marginTop: 8 }} data-testid="mesh-note">
          {d.meshNote}
        </div>
      )}
    </div>
  )
}

export function MeshCombine({
  tools,
  busy,
  working,
  error,
  onMake,
}: {
  /** Every other usable Library model: cutting a model with itself is never what was meant. */
  tools: ModelChoice[]
  /** Any hub job is running, this one or another. */
  busy: boolean
  /** THIS job is running. */
  working: boolean
  error: string | null
  onMake: (name: string, draft: MeshDraft) => void
}) {
  const [open, setOpen] = useState(false)
  const [d, setD] = useState<MeshDraft>(blankMesh())
  const [name, setName] = useState('')
  const [words, setWords] = useState<MeshWords | null>(null)
  const [wordsError, setWordsError] = useState<string | null>(null)
  const set = <K extends keyof MeshDraft>(k: K, v: MeshDraft[K]) => setD((x) => ({ ...x, [k]: v }))

  // The words are Rust's and need no hub: they are read once, when the form is first opened.
  useEffect(() => {
    if (!open || words) return
    api
      .meshcombineWords()
      .then(setWords)
      .catch((e) => setWordsError(message(e)))
  }, [open, words])

  const num = (label: string, k: keyof MeshDraft, id: string) => (
    <label>
      <span className="pp-caption muted">{label}</span>
      <input value={d[k] as string} disabled={busy} inputMode="decimal" onChange={(e) => set(k, e.target.value as never)} data-testid={id} />
    </label>
  )

  const shape = d.toolKind === 'shape'
  const verb = d.op === 'cut' ? 'Cut with' : 'Add'
  return (
    <div className="mw-edit" data-testid="mesh-section">
      <div className="mw-actions">
        <button className="secondary" disabled={busy} onClick={() => setOpen(!open)} data-testid="mesh-toggle">
          {open ? 'Hide cut into or add onto' : 'Cut into or add onto'}
        </button>
      </div>
      {error && !open && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="mesh-error">
          {error}
        </div>
      )}
      {open && (
        <div className="card mw-step" data-testid="mesh-form">
          <div className="mw-fields">
            <label>
              <span className="pp-caption muted">What to do</span>
              <select value={d.op} disabled={busy} onChange={(e) => set('op', e.target.value)} data-testid="mesh-op">
                <option value="cut">Cut into it</option>
                <option value="add">Add onto it</option>
              </select>
            </label>
            <label>
              <span className="pp-caption muted">{verb}</span>
              <select value={d.toolKind} disabled={busy} onChange={(e) => set('toolKind', e.target.value)} data-testid="mesh-tool-kind">
                <option value="shape">A shape</option>
                <option value="model">Another model</option>
              </select>
            </label>
            {shape ? (
              <>
                <label>
                  <span className="pp-caption muted">Shape</span>
                  <select value={d.shape} disabled={busy} onChange={(e) => set('shape', e.target.value)} data-testid="mesh-shape">
                    {(words?.shapes ?? []).map((s) => (
                      <option key={s.value} value={s.value}>
                        {s.label}
                      </option>
                    ))}
                  </select>
                </label>
                {d.shape === 'box' ? (
                  <>
                    {num('Width (mm)', 'width', 'mesh-width')}
                    {num('Depth (mm)', 'depth', 'mesh-depth')}
                  </>
                ) : (
                  num(d.shape === 'sphere' ? 'Width of the ball (mm)' : 'Diameter (mm)', 'diameter', 'mesh-diameter')
                )}
                {d.shape !== 'sphere' && (
                  <>
                    <label>
                      <span className="pp-caption muted">How far</span>
                      <select value={d.through ? 'through' : 'length'} disabled={busy} onChange={(e) => set('through', e.target.value === 'through')} data-testid="mesh-through">
                        <option value="length">A length I give</option>
                        <option value="through">Right through the model</option>
                      </select>
                    </label>
                    {!d.through && num('Length along its direction (mm)', 'height', 'mesh-height')}
                    <label>
                      <span className="pp-caption muted">Points along</span>
                      <select value={d.axis} disabled={busy} onChange={(e) => set('axis', e.target.value)} data-testid="mesh-axis">
                        <option value="x">x</option>
                        <option value="y">y</option>
                        <option value="z">z (height)</option>
                      </select>
                    </label>
                  </>
                )}
              </>
            ) : (
              <label>
                <span className="pp-caption muted">Model</span>
                <select value={d.toolModelId} disabled={busy} onChange={(e) => set('toolModelId', e.target.value)} data-testid="mesh-tool-model">
                  <option value="">{tools.length === 0 ? 'No other model in your Library' : 'Choose a model'}</option>
                  {tools.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.name}
                      {m.format && ` · ${m.format}`}
                    </option>
                  ))}
                </select>
                {/* The chosen model's own picture beside the choice (the one-picture rule): a dropdown row cannot carry one. */}
                {(() => {
                  const chosen = tools.find((m) => m.id === d.toolModelId)
                  return chosen && chosen.path ? <Picture of={{ path: chosen.path }} kind={chosen.format} /> : null
                })()}
              </label>
            )}
            {num('Along x from the middle (mm)', 'atX', 'mesh-at-x')}
            {num('Along y from the middle (mm)', 'atY', 'mesh-at-y')}
            {num('Along z from the middle (mm)', 'atZ', 'mesh-at-z')}
            {!(shape && d.through) && (
              <label>
                <span className="pp-caption muted">Position</span>
                <select value={d.restOnTop ? 'top' : 'middle'} disabled={busy} onChange={(e) => set('restOnTop', e.target.value === 'top')} data-testid="mesh-rest-on-top">
                  <option value="middle">From the middle of the model</option>
                  <option value="top">Stand it on top of the model</option>
                </select>
              </label>
            )}
            {num('Resize your model first (a multiple, optional)', 'baseScale', 'mesh-base-scale')}
            {!shape && num('Resize the other model first (a multiple, optional)', 'toolScale', 'mesh-tool-scale')}
          </div>
          {words && <div className="pp-caption muted selectable">{words.positionHelp}</div>}
          <input
            className="mw-name"
            value={name}
            disabled={busy}
            placeholder="Name for the new model (optional)"
            aria-label="Name for the new model"
            onChange={(e) => setName(e.target.value)}
            data-testid="mesh-name"
          />
          {words && (
            <div className="notice selectable" data-testid="mesh-flatten-warning">
              <div className="pp-body">{words.flattenWarning}</div>
              <div className="pp-caption muted" style={{ marginTop: 4 }}>
                {words.hubMeshWords}
              </div>
            </div>
          )}
          {wordsError && (
            <div className="notice bad pp-body selectable" role="alert">
              {wordsError}
            </div>
          )}
          <div className="mw-actions">
            <button className="primary" disabled={!words || busy} onClick={() => onMake(name, d)} data-testid="mesh-make">
              {working ? 'Working…' : 'Make it'}
            </button>
          </div>
          {words && <div className="pp-caption muted selectable">{words.slowNote}</div>}
          {working && (
            <div className="pp-caption muted" data-testid="mesh-working">
              <span className="spinner" /> Your Mac is working on this. It can take up to two minutes.
            </div>
          )}
          {error && (
            <div className="notice bad pp-body selectable" role="alert" data-testid="mesh-error">
              {error}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
