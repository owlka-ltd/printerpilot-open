// OBJECTS: OrcaSlicer's object list on the slice screen. Each object on the plate can have its own settings (100% infill, more
// walls) and height ranges ("from 20 mm to 30 mm use these"), as Orca's right-click "Add settings" and "Height range modifier" do.
// The phone's `SliceObjectsView`.
//
// This file renders and nothing else. Every word, which settings an object (or a height range) may carry, what a change does
// and what a slice sends is decided in Rust (`slice_objects.rs`), which also HOLDS the changes: the Slice button's request reads
// them there. NOTHING HERE SLICES. Opening the screen is one read (the hub lists the file's objects and writes nothing); choosing
// a value, adding a range and undoing are checked in memory and send nothing. The hub writes the changes into a temporary copy of
// the model when the customer taps Slice, never into his file.

import { useCallback, useEffect, useRef, useState } from 'react'
import {
  api,
  message,
  type SliceObjectChanged,
  type SliceObjectsRow,
  type SliceObjectsView,
  type SliceObjectView,
  type PlateInput,
  type SettingsFor,
  type SlicerSettingsView,
} from './api'
import { Row } from './SlicerSettings'

type Page =
  | { kind: 'list' }
  | { kind: 'object'; id: number }
  | { kind: 'range'; id: number; index: number }
  | { kind: 'picker'; id: number; range: number | null; text: string }

export default function SliceObjects({
  modelPath,
  plate,
  target,
  onRow,
  onPaint,
  onClose,
}: {
  modelPath: string
  plate: PlateInput | null
  target: SettingsFor
  /** The slice screen's row, as it is after each change. */
  onRow: (row: SliceObjectsRow) => void
  /** Opens the Paint screen (`SlicePaint.tsx`). The entry is shown only when the hub says it can paint. */
  onPaint: () => void
  onClose: () => void
}) {
  const [page, setPage] = useState<Page>({ kind: 'list' })
  const [list, setList] = useState<SliceObjectsView | null>(null)
  const [error, setError] = useState<string | null>(null)
  const seq = useRef(0)

  const open = useCallback(() => {
    const n = ++seq.current
    setError(null)
    api
      .sliceObjectsOpen(modelPath, plate)
      .then((v) => {
        if (n !== seq.current) return
        setList(v)
        onRow(v.row)
      })
      .catch((e) => n === seq.current && setError(message(e)))
  }, [modelPath, plate, onRow])

  useEffect(() => {
    open()
  }, [open])

  /** Whatever a change answered, the row on the slice screen follows it. */
  const took = (r: SliceObjectChanged) => {
    onRow(r.row)
    return r
  }
  const refreshList = () => api.sliceObjectsOpen(modelPath, plate).then(setList).catch(() => undefined)

  const back = () => {
    if (page.kind === 'list') return onClose()
    if (page.kind === 'picker') return setPage(page.range === null ? { kind: 'object', id: page.id } : { kind: 'range', id: page.id, index: page.range })
    if (page.kind === 'range') return setPage({ kind: 'object', id: page.id })
    void refreshList()
    setPage({ kind: 'list' })
  }

  return (
    <div className="ss slice-objects" data-testid="slice-objects">
      <div className="row-between">
        <h3 className="group-heading" style={{ margin: 0 }}>
          {list?.title ?? 'Objects'}
        </h3>
        <button className="secondary" onClick={back} data-testid="so-back">
          {page.kind === 'list' ? 'Done' : 'Back'}
        </button>
      </div>

      {page.kind === 'list' && (
        <>
          {!list && !error && (
            <div className="muted pp-body" data-testid="so-loading">
              <span className="spinner" /> Reading the objects in this file…
            </div>
          )}
          {error && (
            <div className="card detail-card" data-testid="so-error">
              <div className="pp-headline">Couldn't list the objects</div>
              <div className="pp-body selectable" role="alert">
                {error}
              </div>
              <button className="secondary" onClick={open} data-testid="so-retry">
                Try again
              </button>
            </div>
          )}
          {list?.empty && (
            <div className="pp-caption muted" data-testid="so-empty">
              {list.empty}
            </div>
          )}
          {list?.paint && (
            <button className="choice" onClick={onPaint} data-testid="so-paint">
              <span>
                <span className="pp-body-medium">{list.paint.title}</span>
                <br />
                <span className="pp-caption muted" data-testid="so-paint-subtitle">
                  {list.paint.subtitle}
                </span>
              </span>
              {list.paint.pill && <span className="pill">{list.paint.pill}</span>}
            </button>
          )}
          <div className="stack">
            {list?.objects.map((o) => (
              <button
                key={o.id}
                className={`choice${o.changed ? ' changed' : ''}`}
                onClick={() => setPage({ kind: 'object', id: o.id })}
                data-testid={`so-object-${o.id}`}
              >
                <span>
                  <span className="pp-body-medium">{o.name}</span>
                  <br />
                  <span className="pp-caption muted">{o.summary}</span>
                  {o.parts && (
                    <>
                      <br />
                      <span className="pp-caption muted">{o.parts}</span>
                    </>
                  )}
                </span>
                {o.changed && <span className="pill">Changed</span>}
              </button>
            ))}
          </div>
          {list && (
            <div className="pp-caption muted selectable" data-testid="so-footnote">
              {list.footnote}
            </div>
          )}
        </>
      )}

      {(page.kind === 'object' || page.kind === 'range') && (
        <ObjectPage
          key={page.kind === 'range' ? `r${page.id}-${page.index}` : `o${page.id}`}
          id={page.id}
          range={page.kind === 'range' ? page.index : null}
          took={took}
          onAdd={(text) => setPage({ kind: 'picker', id: page.id, range: page.kind === 'range' ? page.index : null, text })}
          onRange={(index) => setPage({ kind: 'range', id: page.id, index })}
          onGone={(why) => {
            setError(why)
            setPage({ kind: 'list' })
          }}
        />
      )}

      {page.kind === 'picker' && <Picker target={target} id={page.id} range={page.range} start={page.text} took={took} />}
    </div>
  )
}

/** One object, or one height range of it: its own settings, its height ranges, and adding either. */
function ObjectPage({
  id,
  range,
  took,
  onAdd,
  onRange,
  onGone,
}: {
  id: number
  range: number | null
  took: (r: SliceObjectChanged) => SliceObjectChanged
  onAdd: (text: string) => void
  onRange: (index: number) => void
  onGone: (why: string) => void
}) {
  const [view, setView] = useState<SliceObjectView | null>(null)
  const [adding, setAdding] = useState(false)
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [problem, setProblem] = useState<string | null>(null)

  // The parent's callback changes on every render; reading it through a ref keeps `look` (and the effect) steady.
  const gone = useRef(onGone)
  gone.current = onGone
  const look = useCallback(() => {
    api
      .sliceObjectView(id, range)
      .then(setView)
      .catch((e) => gone.current(message(e)))
  }, [id, range])
  useEffect(() => {
    look()
  }, [look])

  const run = (call: Promise<SliceObjectChanged>, then?: (r: SliceObjectChanged) => void) =>
    call
      .then((r) => {
        took(r)
        setProblem(r.problem)
        if (!r.problem) then?.(r)
        look()
      })
      .catch((e) => setProblem(message(e)))

  if (!view) return null
  return (
    <div className="stack" data-testid="so-object">
      <div className="pp-headline" data-testid="so-title">
        {view.title}
      </div>

      <div className="card detail-card">
        <div className="pp-caption-semi muted">{view.ownHeader}</div>
        {view.own.length === 0 && (
          <div className="pp-caption muted" data-testid="so-own-none">
            {view.ownNone}
          </div>
        )}
        {view.own.map((l) => (
          <div key={l.key} className="ss-saved-row" data-testid={`so-own-${l.key}`}>
            <button className="ss-row-head" onClick={() => onAdd(l.key)} data-testid={`so-own-open-${l.key}`}>
              <span className="pp-body-medium">{l.title}</span>
              <span className="pp-caption muted">{l.valueText}</span>
            </button>
            <button className="secondary" onClick={() => run(api.sliceObjectClear(id, range, l.key))} data-testid={`so-own-clear-${l.key}`}>
              Remove
            </button>
          </div>
        ))}
        <button className="secondary" onClick={() => onAdd('')} data-testid="so-add-setting">
          {view.addOwn}
        </button>
        {view.ownFooter && <div className="pp-caption muted selectable">{view.ownFooter}</div>}
      </div>

      {view.ranges && (
        <div className="card detail-card">
          <div className="pp-caption-semi muted">{view.ranges.header}</div>
          {view.ranges.lines.length === 0 && (
            <div className="pp-caption muted" data-testid="so-ranges-none">
              {view.ranges.none}
            </div>
          )}
          {view.ranges.lines.map((r) => (
            <div key={r.index} className="ss-saved-row">
              <button className="ss-row-head" onClick={() => onRange(r.index)} data-testid={`so-range-${r.index}`}>
                <span className="pp-body-medium">{r.title}</span>
                <span className="pp-caption muted">{r.summary}</span>
              </button>
              <button className="secondary" onClick={() => run(api.sliceObjectRemoveRange(id, r.index))} data-testid={`so-range-remove-${r.index}`}>
                Remove
              </button>
            </div>
          ))}
          {adding ? (
            <div className="toolbar">
              <input type="text" inputMode="decimal" placeholder="From mm" aria-label="From mm" value={from} data-testid="so-range-from" onChange={(e) => setFrom(e.target.value)} />
              <input type="text" inputMode="decimal" placeholder="To mm" aria-label="To mm" value={to} data-testid="so-range-to" onChange={(e) => setTo(e.target.value)} />
              <button
                className="primary"
                data-testid="so-range-add"
                onClick={() =>
                  run(api.sliceObjectAddRange(id, from, to), () => {
                    setAdding(false)
                    setFrom('')
                    setTo('')
                  })
                }
              >
                Add
              </button>
            </div>
          ) : (
            <button className="secondary" onClick={() => setAdding(true)} data-testid="so-add-range">
              {view.ranges.add}
            </button>
          )}
          <div className="pp-caption muted selectable">{view.ranges.footer}</div>
        </div>
      )}

      {problem && (
        <div className="pp-caption-semi queue-problem selectable" role="alert" data-testid="so-problem">
          {problem}
        </div>
      )}

      {view.undo && (
        <button className="secondary danger" onClick={() => run(api.sliceObjectReset(id))} data-testid="so-reset">
          {view.undo}
        </button>
      )}
    </div>
  )
}

/** The settings editor's list, cut to the settings one object (or one height range) may carry, with the same search, in Orca's
 *  sections. Rust cuts it; this draws it with the same row as "All settings". */
function Picker({
  target,
  id,
  range,
  start,
  took,
}: {
  target: SettingsFor
  id: number
  range: number | null
  start: string
  took: (r: SliceObjectChanged) => SliceObjectChanged
}) {
  const [text, setText] = useState(start)
  const [view, setView] = useState<SlicerSettingsView | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [openKey, setOpenKey] = useState<string | null>(start || null)
  const [problems, setProblems] = useState<Record<string, string>>({})
  const [epoch, setEpoch] = useState(0)
  const [pickerTitle, setPickerTitle] = useState('')
  const asked = useRef(0)

  const look = useCallback(() => {
    const n = ++asked.current
    api
      .sliceObjectSettingsView(target, id, range, text)
      .then((v) => {
        if (n !== asked.current) return
        setView(v)
        setError(null)
      })
      .catch((e) => n === asked.current && setError(message(e)))
  }, [target, id, range, text])
  useEffect(() => {
    look()
  }, [look])
  useEffect(() => {
    api
      .sliceObjectView(id, range)
      .then((v) => setPickerTitle(v.pickerTitle))
      .catch(() => undefined)
  }, [id, range])

  const change = (key: string, values: string[]) =>
    api
      .sliceObjectSet(target, id, range, key, values)
      .then((r) => {
        took(r)
        setProblems((p) => {
          const next = { ...p }
          if (r.problem) next[key] = r.problem
          else delete next[key]
          return next
        })
        if (!r.problem) look()
      })
      .catch((e) => setProblems((p) => ({ ...p, [key]: message(e) })))

  const clear = (key: string) =>
    api
      .sliceObjectClear(id, range, key)
      .then((r) => {
        took(r)
        setProblems({})
        setEpoch((n) => n + 1)
        look()
      })
      .catch((e) => setProblems((p) => ({ ...p, [key]: message(e) })))

  if (error && !view) {
    return (
      <div className="notice bad pp-body selectable" role="alert" data-testid="so-picker-error">
        {error}
      </div>
    )
  }
  if (!view) {
    return (
      <div className="muted pp-body" data-testid="so-picker-loading">
        <span className="spinner" /> Asking your Mac what each setting is…
      </div>
    )
  }
  return (
    <div className="stack" data-testid="so-picker">
      <div className="pp-headline">{pickerTitle}</div>
      <input
        type="search"
        placeholder="Search settings"
        aria-label="Search settings"
        value={text}
        data-testid="so-search"
        onChange={(e) => setText(e.target.value)}
      />
      <div className="pp-caption muted" data-testid="so-match">
        {view.matchText}
      </div>
      {view.empty && (
        <div className="pp-caption muted" data-testid="so-picker-empty">
          {view.empty}
        </div>
      )}
      {view.sections.map((s) => (
        <div key={s.id} className="card detail-card ss-section" data-testid={`so-section-${s.id}`}>
          <div className="ss-section-head">
            <span className="pp-headline">{s.title}</span>
            <span className="pp-caption muted">{s.count}</span>
          </div>
          {s.groups.map((g) => (
            <div key={g.id || 'none'}>
              {g.title && <div className="pp-caption-semi muted ss-group-title">{g.title}</div>}
              {g.rows.map((r) => (
                <Row
                  key={r.key}
                  row={r}
                  open={openKey === r.key}
                  epoch={epoch}
                  problem={problems[r.key] ?? null}
                  resetLabel={range === null ? 'Take it off this object' : 'Take it off this range'}
                  onToggle={() => setOpenKey(openKey === r.key ? null : r.key)}
                  onChange={(v) => void change(r.key, v)}
                  onReset={() => void clear(r.key)}
                />
              ))}
            </div>
          ))}
        </div>
      ))}
    </div>
  )
}
