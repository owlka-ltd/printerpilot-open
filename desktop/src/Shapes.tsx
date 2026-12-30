// START FROM A BASIC SHAPE: the picker (search, categories, a picture of every shape), the settings screen (every setting with its
// unit, range and default, a live 3D view and Reset), the sketch pad for the shapes that start from a drawing, and the Build it
// button that saves the result as a design. The Mac twin of the phone's `ShapePickerView`, `ShapeEditorView`, `SketchPadView` and
// `ShapesFirstSheet`.
//
// This file draws and nothing else. The settings are an opaque map the window carries between calls; Rust (`shapes.rs`) moves each
// number inside its range, hides what does not apply, says why Build it is off and builds every request body. The hub is asked in
// three places, all through Rust: the library when this opens, a preview a moment after a setting settles (a READ: nothing is
// saved), and, from the Build it button and nowhere else, the one WRITE that makes the design.

import { useCallback, useEffect, useRef, useState } from 'react'
import {
  api,
  message,
  type ShapeBuildBar,
  type ShapeBuilt,
  type ShapeEdit,
  type ShapeEditor,
  type ShapeModel,
  type ShapePoint,
  type ShapeRow,
  type ShapesBrowse,
  type ShapesLoad,
  type ShapesWords,
} from './api'
import { ShapePreview, type PreviewState } from './ShapePreview'
import { SketchPad } from './SketchPad'
import { drawPicture, pictureCache } from './shapeThumbs'
import type { MakeGo } from './Make'

/** How long a setting must hold still before the preview is asked for. A slider emits dozens of values a second; the Mac builds one preview at a time. */
export const PREVIEW_SETTLE_MS = 280

// ------------------------------------------------------------------------------------------ the picker

/** `sketchOnly`: the Make tab's Sketch door, only the shapes that start from a drawing (the pencil on the tile). */
export function Picker({ words, onChoose, sketchOnly = false }: { words: ShapesWords; onChoose: (id: string) => void; sketchOnly?: boolean }) {
  const [load, setLoad] = useState<ShapesLoad | null>(null)
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState<string | null>(null)
  const [browse, setBrowse] = useState<ShapesBrowse | null>(null)
  const [pictures, setPictures] = useState(0) // bumps when a picture arrives, so a placeholder redraws
  const [pending, setPending] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [refreshed, setRefreshed] = useState(0) // bumps when the hub's library replaced the copy on screen

  // Open the library, then draw the pictures it has none of, a page at a time, as Rust says. THE PICKER OPENS FROM THE COPY KEPT ON
  // THIS COMPUTER (`fromCopy`) without waiting for the hub; the hub is asked afterwards, in the background, and a different library
  // replaces the one on screen (the phone's `ShapeLibrary.load`).
  useEffect(() => {
    let live = true
    let timer: ReturnType<typeof setTimeout> | undefined
    setLoad(null)
    const fill = async () => {
      for (;;) {
        const page = await api.shapesPictures()
        if (!live) return
        for (const p of page.pictures) {
          const address = await drawPicture(p)
          if (!live) return
          if (address) pictureCache.set(p.id, address)
          setPictures((n) => n + 1)
        }
        setPending(page.pendingText)
        if (page.next.then === 'stop') return
        if (page.next.then === 'reload') return void setAttempt((a) => a + 1)
        const wait = page.next.waitMs
        if (wait > 0) await new Promise<void>((r) => (timer = setTimeout(r, wait)))
        if (!live) return
      }
    }
    api
      .shapesLoad(pictureCache.version(), pictureCache.ids())
      .then((l) => {
        if (!live) return
        if (l.state === 'ready') pictureCache.forVersion(l.version)
        setLoad(l)
        if (l.state !== 'ready') return
        if (!l.fromCopy) return void fill().catch(() => undefined)
        void api
          .shapesRefresh(pictureCache.version(), pictureCache.ids())
          .catch(() => null) // the copy is good enough to work from
          .then(async (r) => {
            if (!live) return
            if (r?.changed && r.load?.state === 'ready') {
              pictureCache.forVersion(r.load.version)
              setLoad(r.load)
              // a category the new library no longer has would browse to nothing
              const chips = r.load.chips
              setCategory((c) => (chips.some((k) => k.id === c) ? c : null))
              setRefreshed((n) => n + 1)
            }
            await fill()
          })
          .catch(() => undefined)
      })
      .catch((e) => live && setLoad({ state: 'failed', title: "Can't load the shapes", message: message(e) }))
    return () => {
      live = false
      if (timer) clearTimeout(timer)
    }
  }, [attempt])

  const ready = load?.state === 'ready' ? load.version : null
  useEffect(() => {
    if (!ready) return
    let live = true
    api
      .shapesBrowse(query, category)
      .then((b) => live && setBrowse(b))
      .catch(() => live && setBrowse(null))
    return () => {
      live = false
    }
  }, [ready, query, category, refreshed])

  if (!load) {
    return (
      <div className="empty" data-testid="shapes-loading">
        <span className="spinner" /> <div className="pp-caption muted">{words.loading}</div>
      </div>
    )
  }
  if (load.state === 'outOfDate') {
    return (
      <div className="notice" data-testid="shapes-out-of-date">
        <div className="pp-headline">{load.title}</div>
        <div className="pp-body selectable">{load.message}</div>
      </div>
    )
  }
  if (load.state === 'failed') {
    return (
      <div className="notice bad" data-testid="shapes-failed">
        <div className="pp-headline">{load.title}</div>
        <div className="pp-body selectable">{load.message}</div>
        <button className="primary" style={{ marginTop: 10 }} onClick={() => setAttempt((a) => a + 1)}>
          {words.tryAgain}
        </button>
      </div>
    )
  }

  // The Sketch door: only the shapes that start from a drawing; a section left empty is not drawn.
  const sections = (browse?.sections ?? [])
    .map((s) => (sketchOnly ? { ...s, tiles: s.tiles.filter((t) => t.sketch) } : s))
    .filter((s) => s.tiles.length > 0)
  const tileOf = (t: ShapesBrowse['sections'][number]['tiles'][number]) => {
    const picture = pictureCache.get(t.id)
    return (
      <button key={t.id} className="shape-tile" onClick={() => onChoose(t.id)} data-testid={`shape-tile-${t.id}`} aria-label={`${t.name}. ${t.blurb}`}>
        <span className="shape-tile-art">
          {picture ? <img src={picture} alt="" draggable={false} /> : <span className="shape-tile-blank" aria-hidden="true">▣</span>}
          {t.sketch && (
            <span className="shape-tile-pencil" title="Starts from a drawing" aria-hidden="true">
              ✎
            </span>
          )}
        </span>
        <span className="pp-caption-semi">{t.name}</span>
        {t.category && <span className="pp-caption muted">{t.category}</span>}
      </button>
    )
  }

  return (
    <div className="stack" data-testid="shape-picker" data-pictures={pictures}>
      <div className="shape-search">
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={load.searchPlaceholder}
          aria-label={load.searchPlaceholder}
          data-testid="shape-search"
        />
        {query && (
          <button className="secondary" onClick={() => setQuery('')} aria-label={words.clearSearch} data-testid="shape-search-clear">
            ✕
          </button>
        )}
      </div>
      <div className="shape-chips-row" role="group" aria-label="Categories">
        {load.chips.map((c) => (
          <button
            key={c.id ?? 'all'}
            className="secondary shape-category"
            aria-pressed={category === c.id}
            onClick={() => setCategory(c.id)}
            data-testid={`shape-category-${c.id ?? 'all'}`}
          >
            {c.name} <span className="muted">{c.count}</span>
          </button>
        ))}
      </div>
      {load.unreadable && <div className="pp-caption muted">{load.unreadable}</div>}
      {sketchOnly ? (
        <div className="pp-caption muted" data-testid="shape-sketch-only">
          Shapes that start from your drawing: draw the outline, then set its size.
        </div>
      ) : (
        browse?.countText && (
          <div className="pp-caption muted" data-testid="shape-count">
            {browse.countText}
          </div>
        )
      )}
      {browse?.noMatch && (
        <div className="stack" data-testid="shapes-no-match">
          <div className="pp-body-medium">{browse.noMatch.title}</div>
          <div className="pp-caption muted">{browse.noMatch.hint}</div>
          <button className="primary" onClick={() => setQuery('')}>
            {browse.noMatch.clearLabel}
          </button>
        </div>
      )}
      {sections.map((s) => (
        <section key={s.id} className="stack" data-testid={`shape-section-${s.id}`}>
          {s.title && <h3 className="group-heading">{s.title}</h3>}
          {s.subtitle && <div className="pp-caption muted">{s.subtitle}</div>}
          <div className="shape-grid">{s.tiles.map(tileOf)}</div>
        </section>
      ))}
      {pending && (
        <div className="pp-caption muted" data-testid="shape-pictures-pending">
          <span className="spinner" /> {pending}
        </div>
      )}
    </div>
  )
}

// ------------------------------------------------------------------------------------------ the settings screen

/** A drawing, small. */
export function Miniature({ points, curve, closed }: { points: ShapePoint[]; curve: ShapePoint[] | null; closed: boolean }) {
  const pts = curve ?? points
  if (pts.length < 2) return <svg className="shape-miniature" viewBox="0 0 100 60" aria-hidden="true" />
  const xs = points.map((p) => p[0])
  const ys = points.map((p) => p[1])
  const [minX, maxX, minY, maxY] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)]
  const w = Math.max(maxX - minX, 1)
  const h = Math.max(maxY - minY, 1)
  const s = Math.min(80 / w, 40 / h)
  const at = (p: ShapePoint) => `${(50 + (p[0] - (minX + maxX) / 2) * s).toFixed(1)},${(30 - (p[1] - (minY + maxY) / 2) * s).toFixed(1)}`
  const list = pts.map(at).join(' ')
  return (
    <svg className="shape-miniature" viewBox="0 0 100 60" aria-hidden="true">
      {closed ? <polygon points={list} className="sk-line filled" /> : <polyline points={list} className="sk-line" />}
    </svg>
  )
}

function NumberRow({
  row,
  note,
  onEdit,
}: {
  row: Extract<ShapeRow, { kind: 'number' }>
  note: string | null
  onEdit: (e: ShapeEdit) => void
}) {
  const [local, setLocal] = useState<number | null>(null)
  const [typing, setTyping] = useState<string | null>(null)
  useEffect(() => setLocal(null), [row.value])
  const shown = local ?? row.value
  const commit = () => {
    if (typing === null) return
    onEdit({ op: 'typed', name: row.name, text: typing })
    setTyping(null)
  }
  return (
    <div className="shape-row" data-testid={`param-${row.name}`}>
      <div className="row-between">
        <span className="pp-body-medium">{row.label}</span>
        <span className="shape-value">
          {!row.isDefault && (
            <button className="secondary shape-reset" onClick={() => onEdit({ op: 'reset', name: row.name })} aria-label={row.resetLabel} title={row.resetLabel} data-testid={`reset-${row.name}`}>
              ↺
            </button>
          )}
          {typing === null ? (
            <button className="secondary shape-chip-button" onClick={() => setTyping(row.editText)} data-testid={`value-${row.name}`}>
              {local === null ? row.valueText : String(local)}
            </button>
          ) : (
            <input
              className="shape-number-input"
              autoFocus
              inputMode="decimal"
              value={typing}
              aria-label={row.label}
              data-testid={`field-${row.name}`}
              onChange={(e) => setTyping(e.target.value)}
              onBlur={commit}
              onKeyDown={(e) => e.key === 'Enter' && commit()}
            />
          )}
        </span>
      </div>
      <input
        type="range"
        min={row.min}
        max={row.max}
        step={row.step}
        value={shown}
        aria-label={row.label}
        data-testid={`slider-${row.name}`}
        onChange={(e) => {
          const v = Number(e.target.value)
          setLocal(v)
          onEdit({ op: 'number', name: row.name, value: v })
        }}
      />
      <div className="row-between pp-caption muted">
        <span>{row.minText}</span>
        {note && (
          <span className="shape-bad" data-testid={`note-${row.name}`}>
            {note}
          </span>
        )}
        <span>{row.maxText}</span>
      </div>
      {row.help && <div className="pp-caption muted">{row.help}</div>}
    </div>
  )
}

export function Row({ row, note, onEdit, onDraw }: { row: ShapeRow; note: string | null; onEdit: (e: ShapeEdit) => void; onDraw: (name: string) => void }) {
  switch (row.kind) {
    case 'number':
      return <NumberRow row={row} note={note} onEdit={onEdit} />
    case 'toggle':
      return (
        <label className="shape-row shape-toggle" data-testid={`param-${row.name}`}>
          <span className="row-between">
            <span className="pp-body-medium">{row.label}</span>
            <input type="checkbox" checked={row.on} onChange={(e) => onEdit({ op: 'flag', name: row.name, on: e.target.checked })} aria-label={row.label} data-testid={`toggle-${row.name}`} />
          </span>
          {row.help && <span className="pp-caption muted">{row.help}</span>}
        </label>
      )
    case 'choice':
      return (
        <div className="shape-row" data-testid={`param-${row.name}`}>
          <span className="pp-body-medium">{row.label}</span>
          {row.segmented ? (
            <span className="viewer-segmented" role="group" aria-label={row.label}>
              {row.choices.map((c) => (
                <button key={c.value} className="secondary" aria-pressed={row.value === c.value} onClick={() => onEdit({ op: 'choice', name: row.name, value: c.value })} data-testid={`choice-${row.name}-${c.value}`}>
                  {c.label}
                </button>
              ))}
            </span>
          ) : (
            <select value={row.value} aria-label={row.label} data-testid={`select-${row.name}`} onChange={(e) => onEdit({ op: 'choice', name: row.name, value: e.target.value })}>
              {row.choices.map((c) => (
                <option key={c.value} value={c.value}>
                  {c.label}
                </option>
              ))}
            </select>
          )}
          {row.help && <span className="pp-caption muted">{row.help}</span>}
        </div>
      )
    case 'drawing':
      return (
        <div className="shape-row" data-testid={`param-${row.name}`}>
          <span className="pp-body-medium">{row.label}</span>
          <Miniature points={row.points} curve={row.curve} closed={row.closed} />
          {row.summary && (
            <span className="pp-caption muted" data-testid="drawing-summary">
              {row.summary}
            </span>
          )}
          {row.help && <span className="pp-caption muted">{row.help}</span>}
          <button className="primary" onClick={() => onDraw(row.name)} data-testid="edit-drawing">
            {row.editLabel}
          </button>
        </div>
      )
  }
}

function Editor({ words, shapeId, onBuilt, onAnother }: { words: ShapesWords; shapeId: string; onBuilt: (b: ShapeBuilt) => void; onAnother: (values: ShapeEditor['values'], name: string) => void }) {
  const [view, setView] = useState<ShapeEditor | null>(null)
  const [trouble, setTrouble] = useState<string | null>(null)
  const [name, setName] = useState('')
  const [preview, setPreview] = useState<{ model: ShapeModel | null; reframe: boolean; state: PreviewState; message: string | null }>({
    model: null,
    reframe: true,
    state: 'working',
    message: null,
  })
  const [bar, setBar] = useState<ShapeBuildBar | null>(null)
  const [building, setBuilding] = useState(false)
  const [buildProblem, setBuildProblem] = useState<string | null>(null)
  const [drawing, setDrawing] = useState<string | null>(null)
  const latest = useRef<ShapeEditor | null>(null)
  const sent = useRef(0)
  const radius = useRef<number | null>(null)
  const alive = useRef(true)
  useEffect(() => () => void (alive.current = false), [])

  useEffect(() => {
    let live = true
    api
      .shapesOpen(shapeId)
      .then((v) => {
        if (!live) return
        latest.current = v
        setView(v)
        setName(v.defaultName)
      })
      .catch((e) => live && setTrouble(message(e)))
    return () => {
      live = false
    }
  }, [shapeId])

  const edit = useCallback(
    (e: ShapeEdit) => {
      const base = latest.current
      if (!base) return
      const mine = ++sent.current
      api
        .shapesEdit(shapeId, base.values, e)
        .then((v) => {
          if (mine !== sent.current || !alive.current) return
          latest.current = v
          setView(v)
        })
        .catch((err) => alive.current && setTrouble(message(err)))
    },
    [shapeId],
  )

  // The live view follows the settings once they settle. A READ on the hub: nothing is saved by looking.
  const values = view?.values
  useEffect(() => {
    if (!values) return
    let live = true
    const timer = setTimeout(
      () => {
        setPreview((p) => ({ ...p, state: 'working' }))
        api
          .shapesPreview(shapeId, values, radius.current)
          .then((r) => {
            if (!live) return
            if (r.state === 'ready') {
              radius.current = r.model.frame.camera.sceneRadius
              setPreview({ model: r.model, reframe: r.reframe, state: 'ready', message: null })
            } else {
              setPreview((p) => ({ ...p, state: r.state, message: r.message }))
            }
          })
          .catch((e) => live && setPreview((p) => ({ ...p, state: 'failed', message: message(e) })))
      },
      radius.current === null ? 0 : PREVIEW_SETTLE_MS,
    )
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [shapeId, values])

  const refusal = preview.state === 'refused' ? preview.message : null
  useEffect(() => {
    if (!values) return
    let live = true
    api
      .shapesBuildBar(shapeId, values, name, refusal, building)
      .then((b) => live && setBar(b))
      .catch(() => undefined)
    return () => {
      live = false
    }
  }, [shapeId, values, name, refusal, building])

  // ONE DESIGN PER PRESS. A ref, not state: a fast double click lands before React has re-rendered the button as busy.
  const buildingNow = useRef(false)
  const build = async () => {
    if (!view || buildingNow.current) return
    buildingNow.current = true
    setBuilding(true)
    setBuildProblem(null)
    try {
      const b = await api.shapesBuild(shapeId, view.values, name)
      if (alive.current) onBuilt(b)
    } catch (e) {
      // The editor STAYS OPEN with the hub's reason on it: the usual fix is one number.
      if (alive.current) setBuildProblem(message(e))
    } finally {
      buildingNow.current = false
      if (alive.current) setBuilding(false)
    }
  }

  if (trouble) {
    return (
      <div className="notice bad" role="alert" data-testid="shape-trouble">
        {trouble}
      </div>
    )
  }
  if (!view) return <div className="empty"><span className="spinner" /></div>

  const drawingRow = drawing ? view.groups.flatMap((g) => g.rows).find((r) => r.kind === 'drawing' && r.name === drawing) : undefined
  return (
    <div className="shape-editor" data-testid="shape-editor">
      <div className="row-between">
        <div>
          <h2 className="pp-title" style={{ margin: 0 }}>
            {view.title}
          </h2>
          <div className="pp-caption muted">{view.blurb}</div>
        </div>
        <span>
          <button className="secondary" onClick={() => onAnother(view.values, name)} data-testid="shape-add-another">
            {words.addAnotherShape}
          </button>{' '}
          <button className="secondary" disabled={view.allDefault} onClick={() => edit({ op: 'resetAll' })} data-testid="shape-reset-all">
            {words.reset}
          </button>
        </span>
      </div>
      <ShapePreview model={preview.model} reframe={preview.reframe} state={preview.state} message={preview.message} words={words} />
      <div className="pp-caption muted" data-testid="shape-not-saved">
        {view.notSavedNote}
      </div>
      <div className="card shape-card">
        <div className="group-heading">{words.nameLabel}</div>
        <input
          type="text"
          className="shape-name"
          value={name}
          placeholder={words.namePlaceholder}
          aria-label={words.nameLabel}
          data-testid="design-name"
          onChange={(e) => setName(e.target.value)}
        />
      </div>
      {view.groups.map((g) => (
        <div key={g.title} className="card shape-card" data-testid={`group-${g.title || 'settings'}`}>
          {g.title && <div className="group-heading">{g.title}</div>}
          {g.rows.map((r) => (
            <Row key={r.name} row={r} note={view.note?.name === r.name ? view.note.text : null} onEdit={edit} onDraw={setDrawing} />
          ))}
        </div>
      ))}
      {buildProblem && (
        <div className="pp-caption-semi shape-bad selectable" role="alert" data-testid="build-problem">
          {buildProblem}
        </div>
      )}
      <div className="shape-build-bar">
        {bar?.showReason && bar.reason && (
          <div className="pp-caption shape-bad selectable" data-testid="build-blocked-reason">
            {bar.reason}
          </div>
        )}
        <button className="primary" disabled={!bar?.canBuild || building} onClick={() => void build()} data-testid="build-it">
          {bar?.button ?? 'Build it'}
        </button>
      </div>
      {drawingRow && drawingRow.kind === 'drawing' && (
        <SketchPad
          shapeId={shapeId}
          paramName={drawingRow.name}
          title={view.title}
          startPoints={drawingRow.points}
          lineWidth={drawingRow.lineWidth}
          words={words}
          onCancel={() => setDrawing(null)}
          onDone={(points) => {
            edit({ op: 'points', name: drawingRow.name, points })
            setDrawing(null)
          }}
        />
      )}
    </div>
  )
}

// ------------------------------------------------------------------------------------------ the result

function BuiltCard({ built, words, onGo, onAnother, onDone, onOpenDesign }: { built: ShapeBuilt; words: ShapesWords; onGo: (to: MakeGo) => void; onAnother: () => void; onDone: () => void; onOpenDesign: (id: string) => void }) {
  const mark = { pass: '✓', fail: '✕', unknown: '?' } as const
  return (
    <div className="stack" data-testid="shape-built">
      <div className="notice good">
        <div className="pp-title">{built.name}</div>
        {built.sizeText && <div className="pp-body-medium shape-mark">{built.sizeText}</div>}
        {built.volumeText && <div className="pp-caption muted">{built.volumeText}</div>}
      </div>
      {built.summary && (
        <div className="card" data-testid="design-summary">
          <span className="pp-body selectable">{built.summary}</span>
        </div>
      )}
      {built.checksTitle && <h3 className="group-heading">{built.checksTitle}</h3>}
      {built.checks.map((c) => (
        <div key={c.check} className="card shape-check" data-testid={`check-${c.check}`} data-state={c.state}>
          <span className={`shape-check-mark ${c.state}`} aria-hidden="true">
            {mark[c.state]}
          </span>
          <span className="pp-body selectable">{c.sentence}</span>
        </div>
      ))}
      <div className="pp-caption muted selectable" data-testid="saved-where">
        {built.savedWhere}
      </div>
      <div className="row-between">
        <span>
          <button className="primary" onClick={() => onOpenDesign(built.design)} data-testid="built-open-steps">
            {words.built.openSteps}
          </button>{' '}
          <button className="secondary" onClick={() => onGo('models')} data-testid="built-look-in-models">
            {words.built.lookInModels}
          </button>
        </span>
        <span>
          <button className="secondary" onClick={onAnother} data-testid="built-another">
            {words.built.makeAnother}
          </button>{' '}
          <button className="primary" onClick={onDone} data-testid="built-done">
            {words.built.done}
          </button>
        </span>
      </div>
    </div>
  )
}

// ------------------------------------------------------------------------------------------ the door

type Screen = { s: 'picker' } | { s: 'editor'; id: string } | { s: 'built'; built: ShapeBuilt }

/** "Start from a basic shape": the shapes, immediately, with nothing behind them. */
export default function Shapes({ onBack, onGo, onOpenDesign, onSeed, sketchOnly = false }: { sketchOnly?: boolean; onBack: () => void; onGo: (to: MakeGo) => void; onOpenDesign: (id: string) => void; onSeed: (shapeId: string, values: ShapeEditor['values'], name: string) => void }) {
  const [words, setWords] = useState<ShapesWords | null>(null)
  const [screen, setScreen] = useState<Screen>({ s: 'picker' })
  useEffect(() => {
    api.shapesWords().then(setWords).catch(() => setWords(null))
  }, [])
  if (!words) return <div className="empty"><span className="spinner" /></div>
  const back = screen.s === 'editor' ? () => setScreen({ s: 'picker' }) : onBack
  return (
    <div className="stack shapes-door" data-testid="shapes-door">
      <button className="secondary" onClick={back} data-testid="shapes-back">
        {screen.s === 'editor' ? `‹ ${words.title}` : words.back}
      </button>
      {screen.s === 'picker' && <Picker words={words} sketchOnly={sketchOnly} onChoose={(id) => setScreen({ s: 'editor', id })} />}
      {screen.s === 'editor' && <Editor key={screen.id} words={words} shapeId={screen.id} onBuilt={(built) => setScreen({ s: 'built', built })} onAnother={(values, name) => onSeed(screen.id, values, name)} />}
      {screen.s === 'built' && <BuiltCard built={screen.built} words={words} onGo={onGo} onAnother={() => setScreen({ s: 'picker' })} onDone={onBack} onOpenDesign={onOpenDesign} />}
    </div>
  )
}
