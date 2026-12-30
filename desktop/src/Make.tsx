// THE MAKE TAB: the phone's two doors, the Prepare flow for one model, and the arrival card after a file is added.
//
// Prepare OPENS IN MAKE and never slices unasked: choosing a printer prepares the file and shows it, and the ONE thing that
// slices is the "Slice it" button (`api.makeSlice`). Nothing here slices on load, on a poll, on a retry or on a copies change,
// and nothing here starts a print: a sliced file goes to the queue, and a print starts there.
//
// Slicer settings and CAD options are on every file view, by ROUTING to the screens that already exist: `Slice.tsx`
// ("Slice it yourself") and the Models tab ("Look inside it or change a part"). Neither is rebuilt here. The 3D view
// and the layer preview are `Viewer.tsx`, on the folder rows, the model being prepared and the prepared or sliced file.
//
// This file renders and nothing else. Every sentence, every decision (which printer asks the colour question, which
// buttons exist, what each one sends) and every request body is in Rust (`make.rs`).

import { useCallback, useEffect, useRef, useState } from 'react'
import {
  api,
  DEFAULT_SORT,
  message,
  SORTS,
  type Arrived,
  type ArrivalWords,
  type FileList,
  type FileRow,
  type MakeColour,
  type MakeFlow,
  type MakeHome,
  type MakePlan,
  type MakeTarget,
  type MakeWorking,
  type QueueChoice,
  type ModelChoice,
  type Sort,
} from './api'
import { AiSearch, DescribeIt } from './Ask'
import { ONLINE_MODELS_BLURB } from './sitesLogic'
import DesignOptions from './DesignOptions'
import Meshy from './Meshy'
import { FitsLine } from './Fits'
import { Picture } from './Picture'
import Shapes from './Shapes'
import { WorkbenchDoor, type WorkbenchStart } from './Workbench'
import Slice from './Slice'
import Sites from './Sites'
import { prefetchSites } from './sitesFeed'
import { ViewButton, ViewerSheet } from './Viewer'

export type MakeGo = 'files' | 'models' | 'queue'

const POLL_MS = 1000

function Swatch({ colour }: { colour: string | null }) {
  // A tool the printer cannot describe is HOLLOW with a "?", never the white it reports. `colour` is #RRGGBB or null:
  // Rust drops anything else, so nothing the hub sent reaches a style unchecked.
  if (!colour) return <span className="mw-swatch make-hollow" aria-label="colour not known">?</span>
  return <span className="mw-swatch" style={{ background: colour }} aria-hidden="true" />
}

function Target({ t }: { t: MakeTarget | null }) {
  return (
    <span className="make-target">
      <Swatch colour={t?.colour ?? null} />
      <span className="pp-body">{t?.label ?? 'Nothing'}</span>
    </span>
  )
}

function Working({ w }: { w: MakeWorking }) {
  return (
    <div className="card detail-card" data-testid="make-working">
      <div className="row-between">
        <span className="pp-headline">
          <span className="spinner" /> {w.title}
        </span>
        <span className="pp-caption-semi muted">{w.elapsed}</span>
      </div>
      {w.steps.map((s, i) => (
        <div key={i} className="pp-body" style={{ marginTop: 6 }}>
          {s.done ? '✓ ' : '… '}
          <span className="pp-body-medium">{s.title}</span>
          {s.detail && <div className="pp-caption muted selectable">{s.detail}</div>}
        </div>
      ))}
      {w.message && <p className="pp-caption muted selectable">{w.message}</p>}
      <p className="pp-caption muted">{w.note}</p>
    </div>
  )
}

/** The colour question: a shortfall (three real answers), a suggestion (take it or choose), or the hand sorter. */
function ColourQuestion({ c, busy, onAnswer, onHand }: {
  c: MakeColour
  busy: boolean
  onAnswer: (a: string) => void
  onHand: (colour: number, tool: number) => void
}) {
  if (c.mode === 'hand') {
    return (
      <div className="card detail-card" data-testid="make-hand">
        <div className="pp-body-medium">{c.title}</div>
        {c.rows.map((r) => (
          <div key={r.slot} className="row-between" style={{ marginTop: 8 }}>
            <span className="make-target">
              <Swatch colour={r.colour} />
              <span className="pp-body">{r.label}</span>
            </span>
            <select
              value={r.target?.slot ?? ''}
              onChange={(e) => onHand(r.slot, Number(e.target.value))}
              aria-label={`Which tool for ${r.label}`}
              data-testid={`make-hand-${r.slot}`}
            >
              {c.targets.map((t) => (
                <option key={t.slot} value={t.slot}>
                  {t.label}
                </option>
              ))}
            </select>
          </div>
        ))}
        {c.handNote && <p className="pp-caption muted">{c.handNote}</p>}
        <div className="stack">
          <button className="primary" disabled={busy} onClick={() => onAnswer('hand_open')} data-testid="make-hand-open">
            Open with these colours
          </button>
          <button className="secondary" disabled={busy} onClick={() => onAnswer('hand_back')}>
            Back
          </button>
        </div>
      </div>
    )
  }
  if (c.mode === 'suggestion') {
    return (
      <div className="card detail-card" data-testid="make-suggestion">
        <div className="pp-headline">{c.title}</div>
        {c.basis && <p className="pp-body selectable">{c.basis}</p>}
        <div className="pp-micro muted">{c.suggestionLabel}</div>
        {c.rows.map((r) => (
          <div key={r.slot} style={{ marginTop: 8 }}>
            <span className="make-target">
              <Swatch colour={r.colour} />
              <span className="pp-body">{r.label}</span>
              <span className="muted" aria-hidden="true">→</span>
              <Target t={r.target} />
            </span>
            {r.reason && <div className="pp-caption muted selectable">{r.reason}</div>}
          </div>
        ))}
        <div className="stack" style={{ marginTop: 12 }}>
          <button className="primary" disabled={busy} onClick={() => onAnswer('suggested')} data-testid="make-use-suggestion">
            Use my suggestion
          </button>
          {c.canSort && (
            <button className="secondary" disabled={busy} onClick={() => onAnswer('hand')} data-testid="make-sort">
              {c.sortLabel}
            </button>
          )}
          <button className="secondary" disabled={busy} onClick={() => onAnswer('back')}>
            Choose a different printer
          </button>
        </div>
      </div>
    )
  }
  return (
    <div className="card detail-card" data-testid="make-shortfall">
      <div className="pp-body-medium">{c.title}</div>
      <p className="pp-body selectable">{c.sentence}</p>
      {c.stateNote && <p className="pp-caption muted">{c.stateNote}</p>}
      {c.paintedNote && <p className="pp-caption muted">{c.paintedNote}</p>}
      <div className="stack">
        {c.canMerge && (
          <>
            <button className="primary" disabled={busy} onClick={() => onAnswer('merge')} data-testid="make-merge">
              Merge to the colours it has
            </button>
            <span className="pp-caption muted">{c.mergeCaption}</span>
          </>
        )}
        {c.canSort && (
          <button className="secondary" disabled={busy} onClick={() => onAnswer('hand')} data-testid="make-sort">
            {c.sortLabel}
          </button>
        )}
        <button
          className={c.oneColour ? 'primary' : 'secondary'}
          disabled={busy}
          onClick={() => onAnswer('one_colour')}
          data-testid="make-one-colour"
        >
          Open it in one colour
        </button>
        <button className="secondary" disabled={busy} onClick={() => onAnswer('back')}>
          Choose a different printer
        </button>
      </div>
    </div>
  )
}

/** The prepared (or sliced) file: the render first, what changed, then the explicit acts. */
export function Plan({ p, busy, onSlice, onCopies, onUseCopies, onQueue, replacing, onGo }: {
  p: MakePlan
  busy: boolean
  onSlice: () => void
  onCopies: (count: number | null, fill: boolean) => void
  onUseCopies: (count: number) => void
  onQueue: (queue: string | null) => void
  /** True when this model already has a row in a queue (Prepare from the Queue tab): the file takes that row's place. */
  replacing?: boolean
  onGo: (to: MakeGo) => void
}) {
  const [count, setCount] = useState(p.copies?.placed ?? 1)
  // His queues, to pick where the slice goes. An older hub has none to offer: the picker is simply not shown.
  const [queues, setQueues] = useState<QueueChoice[]>([])
  const [queue, setQueue] = useState('')
  useEffect(() => {
    api.queueChoices().then(setQueues).catch(() => setQueues([]))
  }, [])
  useEffect(() => setCount(p.copies?.placed ?? 1), [p.copies?.placed])
  /** The prepared model in 3D, or the sliced file's layers, over this screen. Reads only. */
  const [viewing, setViewing] = useState<'model' | 'layers' | null>(null)
  const viewSource = viewing === 'layers' ? p.viewLayers : viewing === 'model' ? p.viewModel : null
  const pic = p.picture.address ? { address: p.picture.address } : { path: p.picture.path ?? '' }
  return (
    <div className="stack" data-testid="make-plan">
      <div className="card detail-card">
        <h2 className="pp-title" style={{ margin: 0 }}>
          {p.title}
        </h2>
        {p.notSlicedYet && <p className="pp-body muted">{p.notSlicedYet}</p>}
        {p.metrics.length > 0 && (
          <div className="slice-tiles">
            {p.metrics.map((m) => (
              <div key={m.label} className="slice-tile">
                <div className="pp-headline">{m.value}</div>
                <div className="pp-micro muted">{m.label.toUpperCase()}</div>
              </div>
            ))}
          </div>
        )}
        {/* THE RENDER FIRST. */}
        <div style={{ marginTop: 12 }} data-testid="make-render">
          <Picture of={pic} kind="3MF" large onOpen={p.viewModel ? () => setViewing('model') : undefined} />
          <div className="pp-caption muted">{p.picture.caption}</div>
          <div className="row-wrap" style={{ marginTop: 8, display: 'flex', gap: 8 }}>
            {p.viewModel && <ViewButton gcode={false} onClick={() => setViewing('model')} testId="make-view-model" />}
            {p.viewLayers && <ViewButton gcode onClick={() => setViewing('layers')} testId="make-view-layers" />}
          </div>
          {viewSource && <ViewerSheet source={viewSource} printerId={p.printerId} onClose={() => setViewing(null)} />}
        </div>
        {p.changeCount && <p className="pp-body-medium">{p.changeCount}</p>}
        <ul className="pp-body selectable ask-facts">
          {p.bigChanges.map((c, i) => (
            <li key={i}>{c}</li>
          ))}
        </ul>
      </div>

      {p.warnings.length > 0 && (
        <div className="notice pp-body selectable" data-testid="make-warnings">
          <div className="pp-micro muted">WORTH KNOWING</div>
          {p.warnings.map((w, i) => {
            const dots = p.warningColours?.find((c) => c.text === w)?.colours ?? []
            return (
              <div key={i}>
                {dots.map((hex, k) => (
                  <span
                    key={k}
                    className="colour-dot"
                    data-testid="make-warning-dot"
                    style={{ display: 'inline-block', width: 12, height: 12, borderRadius: '50%', background: hex, border: '1px solid currentColor', opacity: 0.9, marginRight: 4, verticalAlign: 'middle' }}
                  />
                ))}
                {w}
              </div>
            )
          })}
        </div>
      )}

      {p.copies && (
        <div className="card detail-card" data-testid="make-copies">
          <div className="pp-body-medium">Copies on the plate</div>
          <div className="row-between" style={{ marginTop: 8 }}>
            <input
              type="number"
              min={1}
              max={p.copies.max}
              value={count}
              disabled={busy}
              onChange={(e) => setCount(Math.max(1, Math.min(p.copies?.max ?? 400, Number(e.target.value) || 1)))}
              aria-label="How many copies"
              style={{ width: 90 }}
            />
            <button className="secondary" disabled={busy || count === p.copies.placed} onClick={() => onCopies(count, false)}>
              Lay out {count === 1 ? '1 copy' : `${count} copies`}
            </button>
            <button className="secondary" disabled={busy} onClick={() => onCopies(null, true)} data-testid="make-fill">
              Fill the plate
            </button>
          </div>
          <div className="pp-caption muted" style={{ marginTop: 6 }}>
            On the plate now: {p.copies.label}.
          </div>
          {p.copies.note && <div className="pp-caption muted selectable">{p.copies.note}</div>}
          {p.copies.plateNote && <div className="pp-caption muted">{p.copies.plateNote}</div>}
          {p.copies.problem && (
            <div className="notice bad pp-body selectable" role="alert">
              {p.copies.problem}
              {p.copies.offer !== null && (
                <div style={{ marginTop: 6 }}>
                  <button className="secondary" disabled={busy} onClick={() => onCopies(p.copies?.offer ?? 1, false)}>
                    Use {p.copies.offer}
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {p.longPlate && (
        <div className="notice pp-body selectable" data-testid="make-long-plate">
          <div>{p.longPlate.sentence}</div>
          {p.longPlate.offer !== null && (
            <div style={{ marginTop: 6 }}>
              <button className="secondary" disabled={busy} onClick={() => onUseCopies(p.longPlate?.offer ?? 1)} data-testid="make-use-copies">
                {p.longPlate.offerLabel ?? `Use ${p.longPlate.offer}`}
              </button>
            </div>
          )}
        </div>
      )}

      {p.sections.length > 0 && (
        <details className="card detail-card">
          <summary className="pp-headline">See all changes</summary>
          {p.sections.map((s) => (
            <div key={s.title} style={{ marginTop: 10 }}>
              <div className="pp-micro muted">{s.title.toUpperCase()}</div>
              {s.rows.map((r, i) => (
                <div key={i} className="selectable" style={{ marginTop: 4 }}>
                  <div className="pp-body">{r.title}</div>
                  {r.why && <div className="pp-caption muted">{r.why}</div>}
                </div>
              ))}
            </div>
          ))}
        </details>
      )}

      {p.slicing && <Working w={p.slicing} />}
      {p.sliceProblem && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="make-slice-problem">
          {p.sliceProblem}
        </div>
      )}

      <div className="stack">
        {/* SLICING IS AN ACT, NOT A SIDE EFFECT. Nothing on this screen slices a prepared file but this button. */}
        {p.prepared && (
          <button className="primary" disabled={!p.canSlice || busy} onClick={onSlice} data-testid="make-slice">
            Slice it
          </button>
        )}
        {p.queue && (
          <>
            {!replacing && !p.queue.done && queues.length > 0 && (
              <label className="pp-caption">
                Which queue{' '}
                <select value={queue} onChange={(e) => setQueue(e.target.value)} data-testid="make-queue-pick">
                  <option value="">All printers (the default)</option>
                  {queues.map((q) => (
                    <option key={q.id} value={q.id}>
                      {q.feedsText ? `${q.name} · ${q.feedsText}` : q.name}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <button className="primary" disabled={p.queue.done || busy} onClick={() => onQueue(queue || null)} data-testid="make-queue">
              {p.queue.label}
            </button>
            {p.queue.problem && (
              <div className="notice bad pp-body selectable" role="alert">
                {p.queue.problem}
              </div>
            )}
            {p.queue.done && (
              <>
                {p.queue.note && <div className="pp-caption muted selectable">{p.queue.note}</div>}
                <button className="secondary" onClick={() => onGo('queue')} data-testid="make-go-queue">
                  Open the queue to print it
                </button>
              </>
            )}
          </>
        )}
      </div>
    </div>
  )
}

/** The Prepare flow for one model. `start` is a flow already opened (an arrival); otherwise it is opened here. */
export function Prepare({ path, title, start, askFits = true, onClose, onGo, onFlow, replaces = null, backLabel = '‹ Make' }: {
  path: string
  title: string
  start: MakeFlow | null
  /** False for a file "Prepare N" made: it already holds its copies, so "how many fit" would be asked of the wrong thing. */
  askFits?: boolean
  onClose: () => void
  onGo: (to: MakeGo) => void
  onFlow?: (flow: MakeFlow) => void
  /** A queue row this model was sitting in as "not prepared yet": the sliced file is queued in ITS place and queue. */
  replaces?: string | null
  backLabel?: string
}) {
  const [flow, setFlow] = useState<MakeFlow | null>(start)
  /** The model being prepared, in 3D. Reads only. */
  const [viewing, setViewing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [slicingYourself, setSlicingYourself] = useState(false)
  const session = useRef<number | null>(start?.session ?? null)

  useEffect(() => {
    let live = true
    if (!start) {
      api
        .makeOpen(path, title)
        .then((f) => {
          session.current = f.session
          if (live) setFlow(f)
          else void api.makeClose(f.session)
        })
        .catch((e) => live && setError(message(e)))
    }
    return () => {
      live = false
      if (session.current !== null) void api.makeClose(session.current)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path])

  const act = useCallback((p: Promise<MakeFlow>) => {
    setBusy(true)
    setError(null)
    p.then((f) => {
      // "Use M copies" on a plate made by "Prepare N" opens a NEW session: close the one it replaces.
      if (session.current !== null && session.current !== f.session) void api.makeClose(session.current)
      session.current = f.session
      setFlow(f)
    })
      .catch((e) => setError(message(e)))
      .finally(() => setBusy(false))
  }, [])

  // A read, while something on the hub is running. Never a slice: polling only asks where a job is.
  const waiting = flow?.phase === 'working' || !!flow?.plan?.slicing
  useEffect(() => {
    if (!waiting || !flow) return
    const id = flow.session
    const t = setInterval(() => {
      api
        .makePoll(id)
        .then(setFlow)
        .catch((e) => setError(message(e)))
    }, POLL_MS)
    return () => clearInterval(t)
  }, [waiting, flow?.session]) // eslint-disable-line react-hooks/exhaustive-deps

  const s = flow?.session ?? 0
  const tools = flow?.tools
  return (
    <div className="stack make-prepare" data-testid="make-prepare">
      <div className="row-between">
        <button className="secondary" onClick={onClose}>
          {backLabel}
        </button>
      </div>
      <div className="row-between" style={{ alignItems: 'flex-start' }}>
        <Picture of={{ path }} kind={path.split('.').pop()?.toUpperCase() ?? null} large onOpen={() => setViewing(true)} />
        <div style={{ flex: 1, marginLeft: 14, minWidth: 0 }}>
          <h2 className="pp-title selectable" style={{ margin: 0 }}>
            {title}
          </h2>
          <div className="pp-caption muted selectable">{path}</div>
          <div style={{ marginTop: 8 }}>
            <ViewButton gcode={false} onClick={() => setViewing(true)} testId="make-prepare-view" />
          </div>
          {askFits && onFlow && (
            <div style={{ marginTop: 8 }}>
              <FitsLine path={path} name={title} onFlow={onFlow} />
            </div>
          )}
        </div>
      </div>
      {viewing && <ViewerSheet source={{ kind: 'path', path, name: title }} onClose={() => setViewing(false)} />}

      {/* Slicer settings and CAD options on the model itself, routed to the screens that already exist. */}
      {tools && (
        <div className="card detail-card" data-testid="make-tools">
          <div className="stack">
            {tools.canSliceYourself && (
              <button className="secondary" onClick={() => setSlicingYourself((v) => !v)} data-testid="make-slice-yourself">
                {tools.sliceLabel}
              </button>
            )}
            {tools.canSliceYourself && <span className="pp-caption muted">{tools.sliceNote}</span>}
            <button className="secondary" onClick={() => onGo('models')} data-testid="make-look-inside">
              {tools.modelsLabel}
            </button>
            <span className="pp-caption muted">{tools.modelsNote}</span>
          </div>
          {slicingYourself && (
            <div style={{ marginTop: 14 }}>
              <Slice
                row={{ path, name: title, detail: '', kind: null, kindWord: null, hasThumbnail: true, readyToPrint: false, canSlice: true }}
              />
            </div>
          )}
        </div>
      )}

      {error && (
        <div className="notice bad pp-body selectable" role="alert">
          {error}
        </div>
      )}
      {!flow && !error && (
        <div className="muted pp-body">
          <span className="spinner" /> Checking what this was prepared for...
        </div>
      )}

      {flow?.phase === 'loading' && <div className="muted pp-body">{flow.loading}</div>}
      {flow?.phase === 'unavailable' && <div className="notice pp-body">{flow.unavailable}</div>}

      {flow?.phase === 'offer' && (
        <>
          <div className="card detail-card">
            <div className="pp-headline selectable" data-testid="make-sentence">
              {flow.sentence}
            </div>
            {flow.noOrigin && <div className="pp-caption muted selectable">{flow.noOrigin}</div>}
          </div>
          {flow.colour ? (
            <ColourQuestion
              c={flow.colour}
              busy={busy}
              onAnswer={(a) => act(api.makeColour(s, a))}
              onHand={(colour, tool) => act(api.makeHand(s, colour, tool))}
            />
          ) : (
            flow.rows.map((r) => (
              <div key={r.printerId} className="card detail-card" data-testid={`make-row-${r.printerId}`}>
                <div className="pp-body-medium">{r.name}</div>
                {r.note && <div className={`pp-body selectable ${r.noteIsTheAnswer ? '' : 'muted'}`}>{r.note}</div>}
                <div className="stack" style={{ marginTop: 8 }}>
                  {r.actions.map((a) => (
                    <button key={a.id} className="primary" disabled={busy} onClick={() => act(api.makePress(s, a.id))}>
                      {a.label}
                    </button>
                  ))}
                </div>
              </div>
            ))
          )}
          <button className="secondary" onClick={onClose}>
            Leave it alone
          </button>
        </>
      )}

      {flow?.phase === 'working' && flow.working && <Working w={flow.working} />}

      {flow?.phase === 'plan' && flow.plan && (
        <Plan
          p={flow.plan}
          busy={busy}
          onSlice={() => act(api.makeSlice(s))}
          onCopies={(count, fill) => act(api.makeCopies(s, count, fill))}
          onUseCopies={(count) => act(api.makeUseCopies(s, count))}
          onQueue={(q) => act(api.makeQueue(s, replaces, q))}
          replacing={!!replaces}
          onGo={onGo}
        />
      )}

      {flow?.phase === 'refused' && flow.refusal && (
        <div className="stack" data-testid="make-refusal">
          <div className="card detail-card">
            <div className="pp-headline">{flow.refusal.title}</div>
            <p className="pp-body selectable">{flow.refusal.sentence}</p>
          </div>
          {flow.refusal.options.map((o) => (
            <button key={o.option} className="primary" disabled={busy} onClick={() => act(api.makeOption(s, o.option))}>
              {o.label}
            </button>
          ))}
          <button className="secondary" disabled={busy} onClick={() => act(api.makeBack(s))}>
            Back to your printers
          </button>
        </div>
      )}

      {flow?.phase === 'failed' && (
        <div className="stack" data-testid="make-failed">
          <div className="notice bad pp-body selectable" role="alert">
            {flow.failure}
          </div>
          <button className="primary" disabled={busy} onClick={() => act(api.makeRetry(s))}>
            Try again
          </button>
          {flow.canGoBack && (
            <button className="secondary" disabled={busy} onClick={() => act(api.makeBack(s))}>
              Back to your printers
            </button>
          )}
        </div>
      )}
    </div>
  )
}

/** The PrinterPilot folder, behind the "open" door: every file, with a way into Prepare for a model. */
function FolderList({ onPrepare, onGo, onFlow }: { onPrepare: (row: FileRow) => void; onGo: (to: MakeGo) => void; onFlow: (flow: MakeFlow) => void }) {
  const [list, setList] = useState<FileList | null>(null)
  /** One folder file in 3D (a model) or its layers (G-code), over this screen. Reads only. */
  const [viewing, setViewing] = useState<FileRow | null>(null)
  const [sort, setSort] = useState<Sort>(DEFAULT_SORT)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    api
      .files(sort, '')
      .then((l) => live && setList(l))
      .catch((e) => live && setError(message(e)))
    return () => {
      live = false
    }
  }, [sort])
  return (
    <div className="stack" data-testid="make-folder">
      <div className="row-between">
        <span className="pp-caption muted">{list?.countText}</span>
        <select value={sort} onChange={(e) => setSort(e.target.value as Sort)} aria-label="Sort files by">
          {SORTS.map((x) => (
            <option key={x.value} value={x.value}>
              {x.label}
            </option>
          ))}
        </select>
      </div>
      {error && (
        <div className="notice bad pp-body selectable" role="alert">
          {error}
        </div>
      )}
      <div className="file-rows">
        {list?.rows.map((r) => (
          <div key={r.path} className="file-row">
            <Picture of={{ path: r.path, hasThumbnail: r.hasThumbnail }} kind={r.kind} />
            <span style={{ minWidth: 0 }}>
              <span className="pp-body-medium file-name" title={r.name}>
                {r.name}
              </span>
              <br />
              <span className="pp-caption muted">{r.detail}</span>
              <br />
              <ViewButton gcode={r.readyToPrint} onClick={() => setViewing(r)} testId={`make-view-${r.name}`} />
              {r.canSlice && !r.readyToPrint && <FitsLine path={r.path} name={r.name} onFlow={onFlow} />}
            </span>
            {r.readyToPrint ? (
              <span className="stack">
                <span className="pp-caption muted">Already sliced.</span>
                <button className="secondary" onClick={() => onGo('files')}>
                  Print it from Files
                </button>
              </span>
            ) : r.canSlice ? (
              <button className="primary" onClick={() => onPrepare(r)} data-testid={`make-prepare-${r.name}`}>
                Get it ready for a printer
              </button>
            ) : (
              <span className="pp-caption muted">{r.kindWord ?? 'Not a model this hub can prepare'}</span>
            )}
          </div>
        ))}
      </div>
      {viewing && (
        <ViewerSheet source={{ kind: 'path', path: viewing.path, name: viewing.name }} onClose={() => setViewing(null)} />
      )}
    </div>
  )
}

/** The arrival card: what we know about the file before it is added, then the flow on what arrived. */
export function Arrival({
  file,
  onDone,
  onGo,
  onFlow,
  onArrived,
}: {
  file: File
  onDone: () => void
  onGo: (to: MakeGo) => void
  onFlow: (flow: MakeFlow) => void
  /** The redesign: once the file is in the Library, open THE model page on it instead of the older Prepare flow here. */
  onArrived?: (path: string, name: string) => void
}) {
  const [words, setWords] = useState<ArrivalWords | null>(null)
  const [adding, setAdding] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [arrived, setArrived] = useState<Arrived | null>(null)
  useEffect(() => {
    api.makeArrival(file.name).then(setWords).catch((e) => setProblem(message(e)))
  }, [file])

  const add = () => {
    setAdding(true)
    setProblem(null)
    const reader = new FileReader()
    reader.onload = () => {
      const data = String(reader.result ?? '').replace(/^data:[^,]*,/, '')
      api
        .makeImport(file.name, data)
        .then(setArrived)
        .catch((e) => setProblem(message(e)))
        .finally(() => setAdding(false))
    }
    reader.onerror = () => {
      setProblem('That file could not be read on this computer.')
      setAdding(false)
    }
    reader.readAsDataURL(file)
  }

  useEffect(() => {
    if (!onArrived || !arrived?.path) return
    // The import opened a Prepare session for the older flow; the model page does its own reading, so close it.
    if (arrived.flow) void api.makeClose(arrived.flow.session).catch(() => {})
    onArrived(arrived.path, arrived.name)
  }, [arrived, onArrived])
  if (onArrived && arrived?.path) return null
  if (arrived?.flow && arrived.path) {
    return (
      <div className="stack" data-testid="make-arrived">
        <div className="notice good pp-body">{arrived.addedLine}</div>
        <Prepare path={arrived.path} title={arrived.flow.name} start={arrived.flow} onClose={onDone} onGo={onGo} onFlow={onFlow} />
      </div>
    )
  }
  return (
    <div className="card detail-card" data-testid="make-arrival">
      <div className="row-between" style={{ alignItems: 'flex-start' }}>
        {/* Not on the hub yet, so there is no picture of it to ask for: its kind, until it is added. */}
        <span className="thumb kind">{file.name.split('.').pop()?.toUpperCase()}</span>
        <div style={{ flex: 1, marginLeft: 14 }}>
          <div className="pp-title selectable">{words?.name}</div>
          <div className="pp-caption muted">{words?.subtitle}</div>
        </div>
      </div>
      {arrived && <div className="notice good pp-body">{arrived.addedLine}</div>}
      {words && !arrived && (
        <>
          <div className="pp-micro muted" style={{ marginTop: 12 }}>WHAT I KNOW</div>
          {words.known.map((k) => (
            <p key={k} className="pp-body" style={{ margin: '4px 0' }}>{k}</p>
          ))}
          <div className="pp-micro muted" style={{ marginTop: 8 }}>WHAT I DON'T</div>
          {words.unknown.map((k) => (
            <p key={k} className="pp-body muted" style={{ margin: '4px 0' }}>{k}</p>
          ))}
          {words.refused ? (
            <div className="notice bad pp-body" role="alert">{words.refused}</div>
          ) : (
            <div className="stack" style={{ marginTop: 12 }}>
              <button className="primary" disabled={adding} onClick={add} data-testid="make-arrival-add">
                {adding ? 'Adding...' : words.addLabel}
              </button>
              <button className="secondary" disabled={adding} onClick={onDone}>
                {words.notNowLabel}
              </button>
            </div>
          )}
        </>
      )}
      {problem && (
        <div className="notice bad pp-body selectable" role="alert">
          {problem}
        </div>
      )}
      {arrived && (
        <button className="secondary" onClick={onDone}>
          Done
        </button>
      )}
    </div>
  )
}

type Screen = { s: 'home' } | { s: 'meshy' } | { s: 'ask' } | { s: 'options'; request: string } | { s: 'findboth'; text?: string } | { s: 'shapes'; sketch?: boolean } | { s: 'designs'; open?: WorkbenchStart } | { s: 'sites' } | { s: 'prepare'; path: string; name: string; start?: MakeFlow; askFits?: boolean } | { s: 'arrival'; file: File } | { s: 'logo' }

/** The Make tab. Two doors first, as on the phone; behind each, the ways in that this computer has. */
/**
 * "Logo from a picture": an SVG, or a PNG of a few flat colours, becomes a design whose one step is the logo (each colour its own
 * part, each on the head whose reel is closest). The Make the logo click is the only write: Rust makes the design, keeps the
 * picture with it and puts the logo step in (`cad/flow.rs` `logo_in`), then the design opens in the workbench, where its colours
 * and heads are shown. Nothing is sliced or printed.
 */
export function LogoFromPicture({ onBack, onMade }: { onBack: () => void; onMade: (designId: string) => void }) {
  const [file, setFile] = useState<File | null>(null)
  const [name, setName] = useState('')
  const [width, setWidth] = useState(80)
  const [printers, setPrinters] = useState<{ id: string; name: string }[]>([])
  const [printer, setPrinter] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    api
      .printers()
      .then((ps) => {
        if (!live) return
        setPrinters(ps.map((p) => ({ id: p.id, name: p.name })))
        setPrinter((cur) => cur || ps[0]?.id || '')
      })
      .catch(() => undefined)
    return () => {
      live = false
    }
  }, [])
  const make = async () => {
    if (!file || busy) return
    setBusy(true)
    setProblem(null)
    try {
      const bytes = Array.from(new Uint8Array(await file.arrayBuffer()))
      const v = await api.cadMakeLogo(name, bytes, width, printer || null)
      if (v.designId) onMade(v.designId)
    } catch (e) {
      setProblem(message(e))
      setBusy(false)
    }
  }
  return (
    <div className="stack" data-testid="make-logo">
      <button className="secondary" onClick={onBack}>
        ‹ Make
      </button>
      <h2 className="pp-title" style={{ margin: 0 }}>
        Logo from a picture
      </h2>
      <div className="pp-body muted">
        Each colour in the picture becomes its own part, printed from the head whose loaded reel is closest. An SVG works best; a PNG
        should have a few flat colours.
      </div>
      <label className="card slice-preset">
        <span className="pp-caption muted">Picture</span>
        <input
          type="file"
          accept="image/svg+xml,image/png,.svg,.png"
          onChange={(e) => {
            const f = e.target.files?.[0] ?? null
            setFile(f)
            if (f && !name.trim()) setName(f.name.replace(/\.[^.]+$/, ''))
          }}
          data-testid="make-logo-file"
        />
      </label>
      <label className="card slice-preset">
        <span className="pp-caption muted">Name</span>
        <input type="text" value={name} onChange={(e) => setName(e.target.value)} aria-label="Name" data-testid="make-logo-name" />
      </label>
      <label className="card slice-preset">
        <span className="row-between">
          <span className="pp-caption muted">Width</span>
          <span className="pp-caption-semi">{width} mm</span>
        </span>
        <input type="range" min={10} max={300} step={1} value={width} aria-label="Width" onChange={(e) => setWidth(Number(e.target.value))} data-testid="make-logo-width" />
      </label>
      {printers.length > 0 && (
        <label className="card slice-preset">
          <span className="pp-caption muted">Choose heads for the reels on</span>
          <select value={printer} onChange={(e) => setPrinter(e.target.value)} aria-label="Printer" data-testid="make-logo-printer">
            {printers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
      )}
      <button className="primary" disabled={!file || !name.trim() || busy} onClick={() => void make()} data-testid="make-logo-go">
        {busy ? 'Making the logo…' : 'Make the logo'}
      </button>
      {problem && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="make-logo-problem">
          {problem}
        </div>
      )}
    </div>
  )
}

/** The doors on the Make tab's "Bring your own" (and "Search with AI"): greyed "Later" redesign and brought back on. Each opens its
 *  existing screen. */
export type MakeDoorId = 'shapes' | 'sketch' | 'describe' | 'findboth' | 'meshy'

export function doorScreen(d: MakeDoorId, text?: string): Screen {
  switch (d) {
    case 'shapes':
      return { s: 'shapes' }
    case 'sketch':
      return { s: 'shapes', sketch: true }
    case 'describe':
      return { s: 'ask' }
    case 'findboth':
      return { s: 'findboth', text: text?.trim() || undefined }
    case 'meshy':
      return { s: 'meshy' }
  }
}

/** The Make tab before the redesign: still the home of the design workbench (a design opened from the
 *  Library) and kept whole for its tests. The tab itself is now `MakeFind.tsx`. */
export function MakeClassic({
  onGo,
  onOpenModel,
  onOpenLibrary,
  openDesign,
  onLeave,
  start,
  startText,
}: {
  onGo: (to: MakeGo) => void
  /** A door on the Make tab (the user's "1a"): open straight on that screen; its Back returns to the Make tab. */
  start?: MakeDoorId
  /** AI search: the words already in the Make tab's search box, put in the description field (not run). */
  startText?: string
  /** Opened from the Make tab's Library (a saved design): its home gets a "‹ Make" back to the Make tab's search. */
  onLeave?: () => void
  /** A design chosen on the Models screen: opens in the workbench. */
  openDesign?: string | null
  /** A model added from MakerWorld / Printables: opens in Make with its render. */
  onOpenModel?: (m: ModelChoice) => void
  onOpenLibrary?: (id?: string) => void
}) {
  const [home, setHome] = useState<MakeHome | null>(null)
  const [door, setDoor] = useState<string | null>(null)
  const [screen, setScreen] = useState<Screen>(
    openDesign ? { s: 'designs', open: { kind: 'open', id: openDesign } } : start ? doorScreen(start, startText) : { s: 'home' },
  )
  const picker = useRef<HTMLInputElement>(null)
  useEffect(() => {
    api.makeHome().then(setHome).catch(() => setHome(null))
    // Online models opens with its options and first page already fetched (it was laggy to start).
    void prefetchSites()
  }, [])

  const choose = (id: string) => {
    switch (id) {
      case 'ask':
        setScreen({ s: 'ask' })
        break
      case 'findboth':
        setScreen({ s: 'findboth' })
        break
      case 'meshy':
        setScreen({ s: 'meshy' })
        break
      case 'cad':
        setScreen({ s: 'shapes' })
        break
      case 'designs':
        setScreen({ s: 'designs' })
        break
      case 'logo':
        setScreen({ s: 'logo' })
        break
      case 'import':
        picker.current?.click()
        break
      case 'models':
        onGo('models')
        break
    }
  }

  // Opened from a Make-tab door: Back goes back to the Make tab, not to this older home.
  const back = () => (start && onLeave ? onLeave() : setScreen({ s: 'home' }))
  /** A file "Prepare N for the X" made, already opened in the Prepare flow for that printer. */
  const openFlow = (flow: MakeFlow) => setScreen({ s: 'prepare', path: flow.path, name: flow.name, start: flow, askFits: false })
  const open = home?.doors.find((d) => d.id === door) ?? null

  return (
    <>
      <div className="page-head">
        <h1 className="pp-large-title" style={{ margin: 0 }}>
          Make
        </h1>
      </div>
      <input
        ref={picker}
        type="file"
        accept=".3mf,.stl,.step,.stp,.zip"
        style={{ display: 'none' }}
        onChange={(e) => {
          const f = e.target.files?.[0]
          e.target.value = ''
          if (f) setScreen({ s: 'arrival', file: f })
        }}
      />
      {screen.s === 'ask' && (
        <div className="ask-screen">
          <button className="secondary" onClick={back}>‹ Make</button>
          <DescribeIt onSeveral={(request) => setScreen({ s: 'options', request })} />
        </div>
      )}
      {screen.s === 'options' && <DesignOptions request={screen.request} onBack={back} />}
      {screen.s === 'meshy' && <Meshy onBack={back} onOpenLibrary={(id) => (onOpenLibrary ? onOpenLibrary(id) : onGo('models'))} />}
      {screen.s === 'findboth' && (
        <div className="ask-screen">
          <button className="secondary" onClick={back}>‹ Make</button>
          <AiSearch initial={screen.text} />
        </div>
      )}
      {screen.s === 'shapes' && (
        <Shapes
          sketchOnly={screen.sketch}
          onBack={back}
          onGo={onGo}
          onOpenDesign={(id) => setScreen({ s: 'designs', open: { kind: 'open', id } })}
          onSeed={(shapeId, values, name) => setScreen({ s: 'designs', open: { kind: 'seed', shapeId, values, name } })}
        />
      )}
      {screen.s === 'designs' && <WorkbenchDoor key={screen.open ? JSON.stringify(screen.open) : 'list'} open={screen.open} onBack={back} />}
      {screen.s === 'sites' && (
        <Sites
          onBack={back}
          onOpenModel={(m) => (onOpenModel ? onOpenModel(m) : onGo('models'))}
          onOpenLibrary={(id) => (onOpenLibrary ? onOpenLibrary(id) : onGo('models'))}
        />
      )}
      {screen.s === 'prepare' && (
        <Prepare
          key={screen.start?.session ?? screen.path}
          path={screen.path}
          title={screen.name}
          start={screen.start ?? null}
          askFits={screen.askFits}
          onClose={back}
          onGo={onGo}
          onFlow={openFlow}
        />
      )}
      {screen.s === 'arrival' && <Arrival file={screen.file} onDone={back} onGo={onGo} onFlow={openFlow} />}
      {screen.s === 'logo' && <LogoFromPicture onBack={back} onMade={(id) => setScreen({ s: 'designs', open: { kind: 'open', id } })} />}
      {screen.s === 'home' && home && !open && (
        <div className="stack" data-testid="make-home">
          {onLeave && (
            <button className="secondary" onClick={onLeave} data-testid="make-classic-leave">
              ‹ Make
            </button>
          )}
          <h3 className="group-heading">{home.title}</h3>
          <button className="choice" onClick={() => setScreen({ s: 'sites' })} data-testid="make-sites">
            <span>
              <span className="pp-headline">Browse online models</span>
              <br />
              <span className="pp-body muted">{ONLINE_MODELS_BLURB}</span>
            </span>
            <span aria-hidden="true">›</span>
          </button>
          {home.doors.map((d) => (
            <button key={d.id} className="choice" onClick={() => setDoor(d.id)} data-testid={`make-door-${d.id}`}>
              <span>
                <span className="pp-headline">{d.title}</span>
                <br />
                <span className="pp-body muted">{d.blurb}</span>
              </span>
              <span aria-hidden="true">›</span>
            </button>
          ))}
        </div>
      )}
      {screen.s === 'home' && open && (
        <div className="stack" data-testid={`make-open-${open.id}`}>
          <button className="secondary" onClick={() => setDoor(null)}>
            ‹ {open.title}
          </button>
          {open.options.map((o) =>
            o.comingNext ? (
              // NOT A BUTTON: this computer does not have it yet, and says so.
              <div key={o.id} className="card detail-card make-soon" data-testid={`make-soon-${o.id}`}>
                <div className="row-between">
                  <span className="pp-body-medium muted">{o.title}</span>
                  <span className="pill">Coming next</span>
                </div>
                <div className="pp-caption muted">{o.comingNext}</div>
              </div>
            ) : (
              <button key={o.id} className="choice" onClick={() => choose(o.id)} data-testid={`make-option-${o.id}`}>
                <span>
                  <span className="pp-body-medium">{o.title}</span>
                  <br />
                  <span className="pp-caption muted">{o.blurb}</span>
                </span>
                <span aria-hidden="true">›</span>
              </button>
            ),
          )}
          {open.id === 'open' && <FolderList onPrepare={(r) => setScreen({ s: 'prepare', path: r.path, name: r.name })} onGo={onGo} onFlow={openFlow} />}
        </div>
      )}
    </>
  )
}

// THE MAKE TAB (redesign): one search, the one model page. `MakeFind.tsx`.
export { default } from './MakeFind'
