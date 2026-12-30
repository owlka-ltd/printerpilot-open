// Colour mixing on the slice screen: two or three loaded filaments printed as thin alternating layers that read as a colour in
// between (OrcaSlicer 2.5's mixed colour, an ordinary slice on the hub's 2.5.1; offered while the hub reports `can_mix`). The Mac
// twin of the phone's mixing card.
//
// This file renders and nothing else. The mix is held in Rust (`slice_mix.rs`): every choice here is one `sliceMixChange`, which
// sends NOTHING to the hub. The predicted colour and the extra tool changes are two reads of arithmetic on the hub (no slicer,
// no printer), asked again a moment after each change, so the cost is on screen BEFORE Slice is pressed. The mix itself goes only
// with the next Slice click.
import { useEffect, useRef, useState } from 'react'
import { api, message, type MixChange, type MixCheck, type MixMatch, type MixReport, type MixView, type OrcaMixing, type PlateInput } from './api'

function Dot({ colour, size = 14, label }: { colour: string | null; size?: number; label?: string }) {
  return (
    <span
      className="swatch"
      role={label ? 'img' : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      style={{ background: colour ?? 'transparent', width: size, height: size, border: '1px solid var(--border)' }}
    />
  )
}

/** The row on the slice screen: what will be mixed and what it costs, or nothing to say. Opens the mixing screen. */
export function MixRow({ view, check, onOpen }: { view: MixView; check: MixCheck | null; onOpen: () => void }) {
  return (
    <button className="secondary slice-objects-row" onClick={onOpen} data-testid="slice-mix-row">
      <span>
        <span className="pp-body-medium">{view.title}</span>
        <br />
        <span className="pp-caption muted" data-testid="slice-mix-row-text">
          {view.on ? (view.summary ?? view.problem ?? view.intro) : (view.unavailable ?? view.intro)}
        </span>
        {view.on && check?.estimate && (
          <>
            <br />
            <span className="pp-caption" data-testid="slice-mix-row-estimate">
              {check.estimate}
            </span>
          </>
        )}
      </span>
      {view.on && view.predictedLocal && <Dot colour={view.predictedLocal} size={22} label={`Predicted colour ${view.predictedLocal}`} />}
      <span className="pill">{view.on ? 'Mixing' : view.badge}</span>
    </button>
  )
}

/** The hub cannot mix now (set back to OrcaSlicer 2.4.2): said in the hub's words, never hidden in silence. */
export function MixUnavailableRow({ mixing }: { mixing: OrcaMixing }) {
  return (
    <div className="card slice-objects-row" data-testid="slice-mix-unavailable">
      <span>
        <span className="pp-body-medium">Colour mixing</span>
        <br />
        <span className="pp-caption muted selectable" data-testid="slice-mix-unavailable-reason">
          {mixing.reason}
        </span>
        {mixing.fix && (
          <>
            <br />
            <span className="pp-caption selectable" data-testid="slice-mix-unavailable-fix">
              {mixing.fix}
            </span>
          </>
        )}
      </span>
    </div>
  )
}

/** After the slice: the predicted colours and what the finished file says mixing added. */
export function MixReportCard({ report }: { report: MixReport }) {
  return (
    <div className="card detail-card" data-testid="slice-mix-report">
      <div className="pp-headline">{report.title}</div>
      {report.swatches.map((s, i) => (
        <div key={i} style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <Dot colour={s.colour} size={18} />
          <span className="pp-caption">{s.label}</span>
        </div>
      ))}
      {report.lines.map((l, i) => (
        <div key={i} className="pp-caption selectable">
          {l}
        </div>
      ))}
    </div>
  )
}

/** A switch row as the rest of the app draws settings: the name on the left, the switch on the right, what it does underneath. */
function ToggleRow({ label, explain, on, onChange, testId }: { label: string; explain: string; on: boolean; onChange: (on: boolean) => void; testId: string }) {
  return (
    <label className="card mix-toggle">
      <span className="mix-toggle-head">
        <span className="pp-body-medium">{label}</span>
        <input type="checkbox" role="switch" className="pp-switch" checked={on} aria-label={label} onChange={(e) => onChange(e.target.checked)} data-testid={testId} />
      </span>
      <span className="pp-caption muted">{explain}</span>
    </label>
  )
}

/**
 * The mix, drawn: each filament's real colour with its share, and the colour they make, large. The predicted colour is Rust's
 * (`predictedLocal`, the hub's arithmetic, worked out on every change), so it moves with the slider with no hub call. A gradient
 * is drawn as its bottom and top colours with the blend between them.
 */
export function MixVisual({ view }: { view: MixView }) {
  if (view.shares.length < 2) return null
  return (
    <div className="mix-visual" data-testid="slice-mix-visual">
      <div className="mix-parts">
        {view.shares.map((s, i) => (
          <div key={s.index} className="mix-part">
            {i > 0 && <span className="mix-op" aria-hidden="true">+</span>}
            <span className="mix-chip" style={{ background: s.colour ?? 'transparent' }} title={s.label} />
            <span className="pp-caption-semi">{view.gradient ? '' : s.valueText}</span>
            <span className="pp-micro muted">{s.place ?? `Head ${s.number}`}</span>
          </div>
        ))}
        <span className="mix-op" aria-hidden="true">=</span>
      </div>
      {view.predictedGradient ? (
        <div className="mix-result">
          <span
            className="mix-big mix-gradient"
            role="img"
            aria-label={`Gradient from ${view.predictedGradient.bottom} at the bottom to ${view.predictedGradient.top} at the top`}
            style={{ background: `linear-gradient(to top, ${view.predictedGradient.bottom}, ${view.predictedGradient.top})` }}
            data-testid="slice-mix-gradient-swatch"
          />
          <span className="pp-caption">Bottom {view.predictedGradient.bottom} · top {view.predictedGradient.top}</span>
        </div>
      ) : view.predictedLocal ? (
        <div className="mix-result">
          <span className="mix-big" role="img" aria-label={`Predicted colour ${view.predictedLocal}`} style={{ background: view.predictedLocal }} data-testid="slice-mix-swatch" />
          <span className="pp-caption-semi">Predicted {view.predictedLocal}</span>
        </div>
      ) : (
        <div className="mix-result">
          <span className="mix-big mix-unknown" aria-hidden="true">?</span>
          <span className="pp-caption muted">No colour to predict</span>
        </div>
      )}
    </div>
  )
}

/** A moment after the last change before the cost and the colour are asked for again. */
const CHECK_WAIT_MS = 250

export default function SliceMix({
  modelPath,
  plate,
  view,
  check,
  onView,
  onClose,
}: {
  modelPath: string
  plate: PlateInput | null
  view: MixView
  check: MixCheck | null
  /** Every answer from Rust goes back to the slice screen, which holds the row and asks for the cost. */
  onView: (v: MixView) => void
  onClose: () => void
}) {
  const [problem, setProblem] = useState<string | null>(null)
  const [target, setTarget] = useState('#8E7CC3')
  const [match, setMatch] = useState<MixMatch | null>(null)
  const [matching, setMatching] = useState(false)
  const [loadingObjects, setLoadingObjects] = useState(false)
  const seq = useRef(0)

  const change = (c: MixChange) => {
    const n = ++seq.current
    api
      .sliceMixChange(c)
      .then((v) => {
        if (n !== seq.current) return
        setProblem(null)
        onView(v)
      })
      .catch((e) => setProblem(message(e)))
  }
  const findMixes = () => {
    setMatching(true)
    setProblem(null)
    api
      .sliceMixMatch(target)
      .then(setMatch)
      .catch((e) => setProblem(message(e)))
      .finally(() => setMatching(false))
  }
  const chooseObjects = () => {
    if (view.objects.length > 0) return
    setLoadingObjects(true)
    api
      .sliceMixObjects(modelPath, plate)
      .then(onView)
      .catch((e) => setProblem(message(e)))
      .finally(() => setLoadingObjects(false))
  }

  return (
    <div className="slice-setup" data-testid="slice-mix">
      <div className="row-between">
        <button className="secondary" onClick={onClose} data-testid="slice-mix-done">
          ‹ Slice
        </button>
        <span className="pill">{view.badge}</span>
      </div>
      <h2 className="pp-title" style={{ margin: '8px 0 0' }}>
        {view.title}
      </h2>
      <div className="pp-caption muted">{view.intro}</div>
      {view.unavailable && (
        <div className="card detail-card pp-body selectable" data-testid="slice-mix-unavailable">
          {view.unavailable}
        </div>
      )}
      {!view.unavailable && (
        <button className={view.on ? 'secondary' : 'primary'} onClick={() => change({ op: view.on ? 'off' : 'on' })} data-testid="slice-mix-toggle">
          {view.on ? 'Stop mixing' : 'Mix colours'}
        </button>
      )}

      {view.on && (
        <>
          <h3 className="group-heading">Filaments to mix</h3>
          <div className="stack">
            {view.filaments.map((f) => (
              <button
                key={f.number}
                className="choice"
                aria-pressed={f.chosen}
                disabled={!f.chosen && f.disabled !== null}
                onClick={() => change({ op: 'filament', number: f.number })}
                data-testid={`slice-mix-filament-${f.number}`}
              >
                <span style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                  <Dot colour={f.colour} size={26} label={`${f.label}, ${f.colourText}`} />
                  <span>
                    <span className="pp-body-medium">{f.label}</span>
                    <span className="pp-caption muted"> · {f.colourText}</span>
                    {f.disabled && !f.chosen && (
                      <>
                        <br />
                        <span className="pp-caption muted">{f.disabled}</span>
                      </>
                    )}
                  </span>
                </span>
                {f.chosen && <span aria-hidden="true">✓</span>}
              </button>
            ))}
          </div>

          {view.shares.length >= 2 && !view.gradient && (
            <>
              <h3 className="group-heading">Ratio</h3>
              {view.shares.map((s) => (
                <label key={s.index} className="card slice-preset" data-testid={`slice-mix-share-${s.index}`}>
                  <span className="row-between">
                    <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <Dot colour={s.colour} />
                      <span className="pp-caption">{s.label}</span>
                    </span>
                    <span className="pp-caption-semi">{s.valueText}</span>
                  </span>
                  {s.adjustable && (
                    <input
                      type="range"
                      min={10}
                      max={90}
                      step={1}
                      value={s.value}
                      aria-label={`${s.label} share`}
                      onChange={(e) => change({ op: 'share', index: s.index, value: Number(e.target.value) })}
                    />
                  )}
                </label>
              ))}
            </>
          )}

          <div className="card detail-card" data-testid="slice-mix-prediction">
            <MixVisual view={view} />
            {view.predictedMissing && <div className="pp-caption queue-problem selectable">{view.predictedMissing}</div>}
            {check?.predictedNote && <div className="pp-caption muted selectable">{check.predictedNote}</div>}
            {check?.estimate && (
              <div className="pp-body selectable" style={{ marginTop: 8 }} data-testid="slice-mix-estimate">
                {check.estimate}
              </div>
            )}
            {check?.estimateNotes.map((n, i) => (
              <div key={i} className="pp-caption muted selectable">
                {n}
              </div>
            ))}
            {check?.assumption && <div className="pp-micro muted selectable">{check.assumption}</div>}
            {check?.problem && <div className="pp-caption muted selectable">{check.problem}</div>}
          </div>

          <h3 className="group-heading">Match a colour</h3>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <input type="color" value={target} onChange={(e) => setTarget(e.target.value)} aria-label="Colour to match" data-testid="slice-mix-target" />
            <input type="text" value={target} onChange={(e) => setTarget(e.target.value)} aria-label="Colour to match, as hex" style={{ width: 110 }} />
            <button className="secondary" disabled={matching} onClick={findMixes} data-testid="slice-mix-match">
              {matching ? 'Finding…' : 'Find mixes'}
            </button>
          </div>
          {match?.basis && (
            <div className="pp-caption muted selectable" data-testid="slice-mix-basis">
              {match.basis}
            </div>
          )}
          {match?.note && match.suggestions.length > 0 && <div className="pp-caption muted selectable">{match.note}</div>}
          {match?.empty && <div className="pp-caption muted">{match.empty}</div>}
          {match && match.suggestions.length > 0 && (
            <div className="stack" data-testid="slice-mix-suggestions">
              {match.suggestions.map((s, i) => (
                <button key={i} className="choice mix-suggestion" onClick={() => change({ op: 'use', components: s.components, ratio: s.ratio })} data-testid={`slice-mix-suggestion-${i}`}>
                  <span style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                    <span className="mix-mini">
                      {s.swatches.map((c, j) => (
                        <span key={j} className="mix-chip mix-chip-sm" style={{ background: c ?? 'transparent' }} />
                      ))}
                      <span className="mix-op mix-op-sm" aria-hidden="true">=</span>
                      <span className="mix-chip" style={{ background: s.predicted ?? 'transparent' }} aria-label={s.predicted ? `Gives ${s.predicted}` : undefined} role="img" />
                    </span>
                    <span>
                      <span className="pp-body-medium">{s.recipe}</span>
                      {s.closeness && <span className="pp-caption-semi"> · {s.closeness}</span>}
                      {s.sentence && (
                        <>
                          <br />
                          <span className="pp-caption muted">{s.sentence}</span>
                        </>
                      )}
                    </span>
                  </span>
                  <span className="pp-caption-semi mix-use">Use this</span>
                </button>
              ))}
              {match.assumption && <div className="pp-micro muted selectable">{match.assumption}</div>}
            </div>
          )}

          <h3 className="group-heading">Layers</h3>
          {view.canGradient && (
            <ToggleRow
              label="Gradient"
              explain="Blend from one filament at the bottom to the other at the top. Needs fine layers."
              on={view.gradient !== null}
              onChange={(on) => change({ op: 'gradient', on })}
              testId="slice-mix-gradient"
            />
          )}
          {view.gradient && (
            <div className="card slice-preset" data-testid="slice-mix-gradient-ends">
              <span className="pp-caption">{view.gradient.fromText}</span>
              <input type="range" min={10} max={90} step={1} value={view.gradient.from} aria-label="Share at the bottom" onChange={(e) => change({ op: 'gradientEnd', end: 'from', value: Number(e.target.value) })} />
              <span className="pp-caption">{view.gradient.toText}</span>
              <input type="range" min={10} max={90} step={1} value={view.gradient.to} aria-label="Share at the top" onChange={(e) => change({ op: 'gradientEnd', end: 'to', value: Number(e.target.value) })} />
            </div>
          )}
          <ToggleRow label="Fine layers" explain={view.fineNote} on={view.fineLayers} onChange={(on) => change({ op: 'fineLayers', on })} testId="slice-mix-fine" />

          <h3 className="group-heading">Where</h3>
          <div className="viewer-segmented" role="group" aria-label="Mix where">
            <button aria-pressed={view.wholeModel} onClick={() => change({ op: 'wholeModel' })} data-testid="slice-mix-whole">
              The whole model
            </button>
            {!view.wholeModelOnly && (
              <button
                aria-pressed={!view.wholeModel}
                onClick={() => {
                  chooseObjects()
                  change({ op: 'chosenObjects' })
                }}
                data-testid="slice-mix-chosen"
              >
                Chosen objects
              </button>
            )}
          </div>
          {view.wholeModelOnly && (
            <div className="pp-caption muted" data-testid="slice-mix-whole-only">
              This file is a single model, so on this printer a mixed colour colours all of it.
            </div>
          )}
          {loadingObjects && (
            <div className="muted pp-caption">
              <span className="spinner" /> Your Mac is reading the objects…
            </div>
          )}
          {view.objectsProblem && <div className="pp-caption queue-problem selectable">{view.objectsProblem}</div>}
          {view.objects.length > 0 && (
            <div className="stack" data-testid="slice-mix-objects">
              {view.objects.map((o) => (
                <label key={String(o.id)} className="row-between card slice-preset">
                  <span className="pp-caption">{o.name}</span>
                  <input type="checkbox" checked={o.chosen} onChange={(e) => change({ op: 'object', id: o.id, on: e.target.checked })} />
                </label>
              ))}
            </div>
          )}
        </>
      )}

      {view.note && <div className="pp-caption selectable" data-testid="slice-mix-note">{view.note}</div>}
      {view.problem && (
        <div className="pp-caption queue-problem selectable" data-testid="slice-mix-problem">
          {view.problem}
        </div>
      )}
      {problem && (
        <div className="notice bad pp-caption selectable" role="alert">
          {problem}
        </div>
      )}
    </div>
  )
}

/** Ask for the predicted colour and the cost a moment after the mix last changed. A failed ask keeps the screen working. */
export function useMixCheck(view: MixView | null, modelPath: string, printerId: string | null, machine: string | null) {
  const [check, setCheck] = useState<MixCheck | null>(null)
  const key = view?.on ? JSON.stringify([view.shares, view.gradient, view.fineLayers, view.wholeModel, view.objects.filter((o) => o.chosen).map((o) => o.id)]) : null
  useEffect(() => {
    if (!key || !printerId || !machine) {
      setCheck(null)
      return
    }
    let live = true
    const t = setTimeout(() => {
      api
        .sliceMixCheck(modelPath, printerId, machine)
        .then((c) => live && setCheck(c))
        .catch((e) => live && setCheck({ predicted: null, predictedNote: null, assumption: null, estimate: null, estimateNotes: [], problem: message(e) }))
    }, CHECK_WAIT_MS)
    return () => {
      live = false
      clearTimeout(t)
    }
  }, [key, modelPath, printerId, machine])
  return check
}
