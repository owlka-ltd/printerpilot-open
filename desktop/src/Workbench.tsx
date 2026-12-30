// THE DESIGN WORKBENCH: your designs, one opened as a list of steps with a 3D view, adding, editing, duplicating, deleting and
// moving steps, saving a new version, going back to an older one, a print time, saving a file, and handing the design to Slice. The
// Mac twin of the phone's `DesignView`, `CadWorkbenchView` and `CadStepEditorView`.
//
// This file draws and nothing else. The steps are held in Rust (`cad.rs`): the window says "this row moved", "move this step up",
// and draws what comes back. Every sentence, every range, every body is Rust's. The hub is asked in a few places, all through Rust:
// the list when this opens, a design when one is opened, a picture a moment after the steps settle (a READ: nothing is saved), and,
// from the Save button and "Go back to this version" and nowhere else, the writes. NOTHING IS SAVED UNTIL SAVE.

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import {
  api,
  message,
  type CadEdit,
  type CadLinkChip,
  type CadRow,
  type CadVariablesCard,
  type CadStepEditor,
  type CadTime,
  type CadWords,
  type CadWorkbench,
  type CadDesigns,
  type LogoColours,
  type ShapeEdit,
  type ShapeModel,
  type ShapesWords,
} from './api'
import { Miniature, Picker, Row } from './Shapes'
import { Picture } from './Picture'
import { drawPicture } from './shapeThumbs'
import { ShapePreview, type PreviewState } from './ShapePreview'
import { SketchEditor, SketchPad } from './SketchPad'
import Slice from './Slice'

/** How long the steps must hold still before the picture is asked for. */
export const CAD_PREVIEW_SETTLE_MS = 280

// ------------------------------------------------------------------------------------------ the list of designs

/** Pictures of designs for a list: each newest version's model, drawn with the app's own stage, one at a time. A design whose model
 *  cannot be drawn keeps a quiet tile. Reads only. */
export function useDesignPictures(rows: { id: string; head?: string | null }[]): Record<string, string> {
  const [pictures, setPictures] = useState<Record<string, string>>({})
  const key = rows.map((r) => `${r.id}/${r.head ?? ''}`).join(',')
  useEffect(() => {
    let live = true
    const run = async () => {
      for (const r of rows) {
        if (!live) return
        try {
          const p = await api.cadDesignPicture(r.id, r.head ?? '')
          const url = await drawPicture(p)
          if (live && url) setPictures((m) => ({ ...m, [r.id]: url }))
        } catch {
          /* a missing picture is never an error: the tile stays quiet */
        }
      }
    }
    void run()
    return () => {
      live = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])
  return pictures
}


export function Designs({ words, onOpen, onNew, onBack }: { words: CadWords; onOpen: (id: string) => void; onNew: () => void; onBack: () => void }) {
  const [list, setList] = useState<CadDesigns | null>(null)
  const [attempt, setAttempt] = useState(0)
  const pictures = useDesignPictures(list?.state === 'ready' ? list.rows : [])
  useEffect(() => {
    let live = true
    setList(null)
    api
      .cadDesigns()
      .then((l) => live && setList(l))
      .catch((e) => live && setList({ state: 'failed', title: "Can't reach your designs", message: message(e) }))
    return () => {
      live = false
    }
  }, [attempt])
  return (
    <div className="stack" data-testid="cad-designs">
      <div className="row-between">
        <button className="secondary" onClick={onBack} data-testid="cad-back-make">
          {words.backToMake}
        </button>
        <button className="primary" onClick={onNew} data-testid="cad-new">
          {words.newDesign}
        </button>
      </div>
      <h2 className="pp-title" style={{ margin: 0 }}>
        {words.designsTitle}
      </h2>
      {!list && (
        <div className="empty">
          <span className="spinner" />
        </div>
      )}
      {list?.state === 'outOfDate' && (
        <div className="notice" data-testid="cad-out-of-date">
          <div className="pp-headline">{list.title}</div>
          <div className="pp-body selectable">{list.message}</div>
        </div>
      )}
      {list?.state === 'failed' && (
        <div className="notice bad" data-testid="cad-list-failed">
          <div className="pp-headline">{list.title}</div>
          <div className="pp-body selectable">{list.message}</div>
          <button className="primary" style={{ marginTop: 10 }} onClick={() => setAttempt((a) => a + 1)}>
            {words.tryAgain}
          </button>
        </div>
      )}
      {list?.state === 'ready' && list.empty && (
        <div className="card detail-card" data-testid="cad-no-designs">
          <div className="pp-headline">{list.empty.title}</div>
          <div className="pp-body muted">{list.empty.message}</div>
        </div>
      )}
      {list?.state === 'ready' &&
        list.rows.map((r) => (
          <div key={r.id} className="row-between cad-design-row">
            {pictures[r.id] ? <Picture of={{ drawn: pictures[r.id] }} kind="Design" /> : <span className="thumb loading" aria-hidden="true" />}
            <button className="choice" disabled={!!r.problem} onClick={() => onOpen(r.id)} data-testid={`cad-design-${r.id}`}>
              <span>
                <span className="pp-headline">{r.name}</span>
                <br />
                <span className="pp-caption muted">{r.problem ?? r.versionsText}</span>
              </span>
              <span aria-hidden="true">›</span>
            </button>
          </div>
        ))}
    </div>
  )
}

/** The designs among the Library's items, each with its picture, opening in the workbench. Drawn by the Models screen. */
export function LibraryDesigns({ designs, onOpen }: { designs: { id: string; name: string; detail: string; openLabel: string }[]; onOpen: (id: string) => void }) {
  const pictures = useDesignPictures(designs)
  return (
    <div className="stack" data-testid="models-designs">
      <h3 className="group-heading">Your designs</h3>
      {designs.map((d) => (
        <div key={d.id} className="row-between">
          {pictures[d.id] ? <Picture of={{ drawn: pictures[d.id] }} kind="Design" /> : <span className="thumb loading" aria-hidden="true" />}
          <button className="secondary" onClick={() => onOpen(d.id)} data-testid={`model-design-${d.id}`}>
            <span className="pp-body-medium selectable">{d.name}</span> <span className="pp-caption muted">{d.detail}</span> {d.openLabel}
          </button>
        </div>
      ))}
    </div>
  )
}

// ------------------------------------------------------------------------------------------ one step's form

type Edits = {
  edit: (e: CadEdit) => void
  step: string
  note: CadStepEditor['note']
  designId: string | null
  words: CadWords
  /** Take a whole view Rust answered (the sketch editor's Done answers one). */
  adopt: (v: CadWorkbench) => void
  /** The numbers that can follow a variable, and the design's variables' names. */
  links: CadLinkChip[]
  varNames: string[]
}

/** A number that follows a variable shows `= width`; one that could shows a quiet ƒx. Choosing sends one `link` edit. */
export function LinkChipButton({ chip, varNames, edit }: { chip: CadLinkChip | undefined; varNames: string[]; edit: (e: CadEdit) => void }) {
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  if (!chip || (!chip.formula && varNames.length === 0)) return null
  const send = (formula: string | null) => {
    setOpen(false)
    edit({ op: 'link', key: chip.key, formula })
  }
  return (
    <span className="cad-link" data-testid={`link-${chip.key}`}>
      <button
        className={chip.formula ? 'cad-link-chip' : 'cad-link-chip empty'}
        title={chip.formula ? `Follows ${chip.formula}` : 'Follow a variable'}
        onClick={() => {
          setText(chip.formula ?? '')
          setOpen(!open)
        }}
        data-testid={`link-chip-${chip.key}`}
      >
        {chip.formula ? `= ${chip.formula}` : 'ƒx'}
      </button>
      {open && (
        <span className="row-between" style={{ gap: 6 }} data-testid={`link-editor-${chip.key}`}>
          <select aria-label="Variable" value="" onChange={(e) => e.target.value && send(e.target.value)} data-testid={`link-pick-${chip.key}`}>
            <option value="">Choose a variable…</option>
            {varNames.map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
          <input
            type="text"
            value={text}
            placeholder="or a formula"
            aria-label="Formula"
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && text.trim() && send(text.trim())}
            data-testid={`link-formula-${chip.key}`}
          />
          {chip.formula && (
            <button className="secondary" onClick={() => send(null)} data-testid={`link-unlink-${chip.key}`}>
              Unlink
            </button>
          )}
        </span>
      )}
    </span>
  )
}

function SketchRow({ row, ed }: { row: Extract<CadRow, { kind: 'sketch' }>; ed: Edits }) {
  const [open, setOpen] = useState(false)
  const all = row.drawing.flat()
  const xs = all.map((p) => p[0])
  const ys = all.map((p) => p[1])
  const [l, r, f, b] = xs.length ? [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)] : [-10, 10, -10, 10]
  const pad = Math.max(r - l, b - f, 1) * 0.08
  const close = (keep: boolean) => {
    setOpen(false)
    api
      .cadSketchClose(keep, ed.step)
      .then(ed.adopt)
      .catch(() => undefined)
  }
  return (
    <div className="shape-row" data-testid={`param-${row.name}`}>
      <span className="pp-body-medium">{row.label}</span>
      <span className="row-between" style={{ gap: 12, justifyContent: 'flex-start' }}>
        <svg className="sketch-mini" viewBox={`${l - pad} ${-b - pad} ${r - l + 2 * pad} ${b - f + 2 * pad}`} aria-hidden="true">
          {row.drawing.map((path, i) => (
            <path key={i} d={path.map((p, k) => `${k ? 'L' : 'M'}${p[0]} ${-p[1]}`).join(' ')} />
          ))}
        </svg>
        <span>
          <span className="pp-caption" data-testid="sketch-summary">
            {row.summary}
          </span>
          <br />
          <span className="pp-micro muted">{row.axes}</span>
          {row.shapeNote && (
            <>
              <br />
              <span className="pp-micro muted" data-testid="sketch-row-shape-note">
                {row.shapeNote}
              </span>
            </>
          )}
        </span>
      </span>
      <button className="primary" onClick={() => setOpen(true)} data-testid={`sketch-edit-${row.name}`}>
        {row.editLabel}
      </button>
      {open && <SketchEditor step={ed.step} field={row.name} onDone={() => close(true)} onCancel={() => close(false)} />}
    </div>
  )
}

function ProfileRow({ row, ed, shapesWords }: { row: Extract<CadRow, { kind: 'profile' }>; ed: Edits; shapesWords: ShapesWords }) {
  const [drawing, setDrawing] = useState(false)
  return (
    <div className="shape-row" data-testid={`param-${row.name}`}>
      <span className="pp-body-medium">{row.label}</span>
      <select
        value={row.profileKind}
        aria-label={row.label}
        data-testid={`profile-kind-${row.name}`}
        onChange={(e) => ed.edit({ op: 'profileKind', step: ed.step, field: row.name, kind: e.target.value })}
      >
        {row.kinds.map((k) => (
          <option key={k.kind} value={k.kind}>
            {k.what}
          </option>
        ))}
      </select>
      {row.drawable ? (
        <>
          <Miniature points={row.points} curve={null} closed />
          {row.summary && (
            <span className="pp-caption muted" data-testid="profile-summary">
              {row.summary}
            </span>
          )}
          <button className="primary" onClick={() => setDrawing(true)} data-testid="profile-draw">
            {row.editLabel}
          </button>
        </>
      ) : (
        row.numbers.map((n) => <Row key={n.kind === 'number' ? n.name : 'x'} row={n} note={ed.note?.name === (n.kind === 'number' ? n.name : '') ? ed.note.text : null} onEdit={(e) => ed.edit({ op: 'param', step: ed.step, edit: e })} onDraw={() => undefined} />)
      )}
      {drawing && (
        <SketchPad
          shapeId=""
          paramName={row.name}
          sketch={(points, snap, action) => api.cadSketch(ed.step, row.name, points, snap, action)}
          title={row.label}
          startPoints={row.points}
          lineWidth={null}
          words={shapesWords}
          onCancel={() => setDrawing(false)}
          onDone={(points) => {
            ed.edit({ op: 'param', step: ed.step, edit: { op: 'points', name: row.name, points } })
            setDrawing(false)
          }}
        />
      )}
    </div>
  )
}

function AssetRow({ row, ed }: { row: Extract<CadRow, { kind: 'asset' }>; ed: Edits }) {
  const [problem, setProblem] = useState<string | null>(null)
  const [working, setWorking] = useState(false)
  const busy = useRef(false)
  const pick = async (file: File | undefined) => {
    if (!file || busy.current) return
    busy.current = true
    setWorking(true)
    setProblem(null)
    try {
      const bytes = Array.from(new Uint8Array(await file.arrayBuffer()))
      await api.cadAsset(ed.step, row.name, bytes, ed.step)
      ed.edit({ op: 'param', step: ed.step, edit: { op: 'none' } }) // redraw from Rust's draft, which now names the picture
    } catch (e) {
      setProblem(message(e))
    } finally {
      busy.current = false
      setWorking(false)
    }
  }
  return (
    <div className="shape-row" data-testid={`param-${row.name}`}>
      <span className="pp-body-medium">{row.label}</span>
      {row.needsDesign ? (
        <span className="pp-caption muted" data-testid="asset-needs-design">
          {row.needsDesign}
        </span>
      ) : (
        <>
          <label className="secondary button-like">
            <input type="file" accept="image/png,image/jpeg,image/svg+xml" style={{ display: 'none' }} disabled={working} onChange={(e) => void pick(e.target.files?.[0])} data-testid="asset-file" />
            {row.chosen ? ed.words.changePicture : ed.words.choosePicture}
          </label>
          {row.chosen && <span className="pp-caption muted">{ed.words.pictureChosen}</span>}
        </>
      )}
      {problem && (
        <span className="pp-caption-semi shape-bad selectable" role="alert" data-testid="asset-problem">
          {problem}
        </span>
      )}
    </div>
  )
}

function CadRows({ rows, ed, shapesWords }: { rows: CadRow[]; ed: Edits; shapesWords: ShapesWords }) {
  return (
    <>
      {rows.map((r, i) => {
        switch (r.kind) {
          case 'number':
          case 'toggle':
          case 'choice':
          case 'drawing':
            return (
              <div key={r.name} className="cad-linkable">
                <Row row={r} note={ed.note?.name === r.name ? ed.note.text : null} onEdit={(e: ShapeEdit) => ed.edit({ op: 'param', step: ed.step, edit: e })} onDraw={() => undefined} />
                {r.kind === 'number' && <LinkChipButton chip={ed.links.find((c) => c.scope === 'field' && c.row === r.name)} varNames={ed.varNames} edit={ed.edit} />}
              </div>
            )
          case 'heading':
            return (
              <div key={`h${i}`} className="group-heading">
                {r.label}
              </div>
            )
          case 'text':
            return (
              <div key={r.name} className="shape-row" data-testid={`param-${r.name}`}>
                <span className="pp-body-medium">{r.label}</span>
                <input
                  type="text"
                  className="shape-name"
                  defaultValue={r.value}
                  aria-label={r.label}
                  data-testid={`field-${r.name}`}
                  onChange={(e) => ed.edit({ op: 'text', step: ed.step, field: r.name, text: e.target.value })}
                />
              </div>
            )
          case 'profile':
            return <ProfileRow key={r.name} row={r} ed={ed} shapesWords={shapesWords} />
          case 'asset':
            return <AssetRow key={r.name} row={r} ed={ed} />
          case 'sketch':
            return <SketchRow key={r.name} row={r} ed={ed} />
          case 'other':
            return (
              <div key={`o${i}`} className="shape-row">
                <span className="pp-body-medium">{r.label}</span>
                <span className="pp-caption muted">{r.note}</span>
              </div>
            )
        }
      })}
    </>
  )
}

function StepForm({
  editor,
  words,
  shapesWords,
  edit,
  designId,
  onDone,
  onChangeShape,
  adopt,
  varNames,
}: {
  editor: CadStepEditor
  words: CadWords
  shapesWords: ShapesWords
  edit: (e: CadEdit) => void
  designId: string | null
  onDone: () => void
  onChangeShape: () => void
  adopt: (v: CadWorkbench) => void
  varNames: string[]
}) {
  const [drawing, setDrawing] = useState<string | null>(null)
  const ed: Edits = { edit, step: editor.id, note: editor.note, designId, words, adopt, links: editor.links ?? [], varNames }
  const drawingRow = drawing ? editor.shapeGroups.flatMap((g) => g.rows).find((r) => r.kind === 'drawing' && r.name === drawing) : undefined
  return (
    <div className="card shape-card cad-step-form" data-testid="cad-step-form">
      <div className="row-between">
        <div>
          <div className="pp-headline">{editor.title}</div>
          <div className="pp-caption muted" data-testid="cad-step-what">
            {editor.what}
          </div>
        </div>
        <button className="secondary" onClick={onDone} data-testid="cad-step-done">
          {words.done}
        </button>
      </div>
      <CadRows rows={editor.rows} ed={ed} shapesWords={shapesWords} />
      {editor.shape && (
        <div className="shape-row" data-testid="cad-shape-card">
          <div className="row-between">
            <span>
              <span className="pp-caption muted">{editor.shape.label}</span>
              <br />
              <span className="pp-body-medium">{editor.shape.name}</span>
            </span>
            {editor.shape.canChange && (
              <button className="secondary" onClick={onChangeShape} data-testid="cad-change-shape">
                {words.changeShape}
              </button>
            )}
          </div>
          {editor.shape.blurb && <span className="pp-caption muted">{editor.shape.blurb}</span>}
          {editor.shape.note && <span className="pp-caption muted">{editor.shape.note}</span>}
        </div>
      )}
      {editor.shapeGroups.map((g) => (
        <div key={g.title} className="shape-card" data-testid={`cad-group-${g.title || 'settings'}`}>
          {g.title && <div className="group-heading">{g.title}</div>}
          {g.rows.map((r) => (
            <div key={r.kind === 'number' || r.kind === 'toggle' || r.kind === 'choice' || r.kind === 'drawing' ? r.name : 'x'} className="cad-linkable">
              <Row row={r} note={editor.note?.name === ('name' in r ? r.name : '') ? editor.note.text : null} onEdit={(e) => edit({ op: 'shapeParam', step: editor.id, edit: e })} onDraw={setDrawing} />
              {r.kind === 'number' && <LinkChipButton chip={ed.links.find((c) => c.scope === 'shape' && c.row === r.name)} varNames={varNames} edit={edit} />}
            </div>
          ))}
        </div>
      ))}
      {editor.axes && <div className="pp-caption muted">{editor.axes}</div>}
      {drawingRow && drawingRow.kind === 'drawing' && editor.shapeId && (
        <SketchPad
          shapeId={editor.shapeId}
          paramName={drawingRow.name}
          title={editor.title}
          startPoints={drawingRow.points}
          lineWidth={drawingRow.lineWidth}
          words={shapesWords}
          onCancel={() => setDrawing(null)}
          onDone={(points) => {
            edit({ op: 'shapeParam', step: editor.id, edit: { op: 'points', name: drawingRow.name, points } })
            setDrawing(null)
          }}
        />
      )}
    </div>
  )
}

// ------------------------------------------------------------------------------------------ variables

/**
 * The design's variables: name, the number or formula (typed; sent when the box is left), what it comes to (the hub's own
 * working out, from the saved version), and its problem in the hub's words. Every change is an edit; Save sends them whole.
 */
export function VariablesCard({ card, edit }: { card: CadVariablesCard; edit: (e: CadEdit) => void }) {
  const [name, setName] = useState('')
  const [text, setText] = useState('')
  const add = () => {
    if (!name.trim() || !text.trim()) return
    edit({ op: 'addVariable', name: name.trim(), text })
    setName('')
    setText('')
  }
  return (
    <div className="card shape-card cad-variables stack" data-testid="cad-variables">
      <div className="group-heading">{card.title}</div>
      <div className="pp-caption muted">{card.intro}</div>
      {card.rows.map((r) => (
        <div key={r.name} className="cad-var-row" data-testid={`cad-var-${r.name}`}>
          <span className="pp-body-medium selectable">{r.name}</span>
          <input
            key={r.text}
            type="text"
            defaultValue={r.text}
            aria-label={`${r.name}: a number or a formula`}
            data-testid={`cad-var-text-${r.name}`}
            onKeyDown={(e) => e.key === 'Enter' && (e.target as HTMLInputElement).blur()}
            onBlur={(e) => e.target.value.trim() !== r.text && edit({ op: 'variable', name: r.name, text: e.target.value })}
          />
          <span className="pp-caption-semi" data-testid={`cad-var-value-${r.name}`}>
            {r.valueText}
          </span>
          <button className="secondary" aria-label={`Remove ${r.name}`} onClick={() => edit({ op: 'removeVariable', name: r.name })} data-testid={`cad-var-remove-${r.name}`}>
            ✕
          </button>
          {(r.problem || r.usesText) && (
            <span className={r.problem ? 'pp-caption shape-bad selectable' : 'pp-micro muted'} style={{ gridColumn: '1 / -1' }}>
              {r.problem ?? r.usesText}
            </span>
          )}
        </div>
      ))}
      {card.canAdd ? (
        <div className="cad-var-row" data-testid="cad-var-add">
          <input type="text" value={name} placeholder="name" aria-label="New variable's name" onChange={(e) => setName(e.target.value)} data-testid="cad-var-new-name" />
          <input
            type="text"
            value={text}
            placeholder="number or formula"
            aria-label="New variable's number or formula"
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && add()}
            data-testid="cad-var-new-text"
          />
          <button className="secondary" disabled={!name.trim() || !text.trim()} onClick={add} data-testid="cad-var-add-button">
            {card.addLabel}
          </button>
        </div>
      ) : (
        card.addNote && <div className="pp-caption muted">{card.addNote}</div>
      )}
      <div className="pp-micro muted">{card.help}</div>
    </div>
  )
}

// ------------------------------------------------------------------------------------------ what to do with the saved version

/** The most the rows under the slice setup are ever held, so a read that never answers cannot hide Versions. */
export const SLICE_HOLD_CAP_MS = 4000

function Actions({ view, words, shapesWords, onFilling }: { view: CadWorkbench; words: CadWords; shapesWords: ShapesWords; onFilling?: (filling: boolean) => void }) {
  const a = view.actions
  const [time, setTime] = useState<CadTime | null>(null)
  const [file, setFile] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [sliceRow, setSliceRow] = useState<{ path: string; name: string } | null>(null)
  // The slice setup fills in from its own reads after it opens (0.1 to 3 s); Versions sits under it and is held, invisible but laid
  // out, from the frame the setup opens until the setup says its shape is known (`onSettled`), or SLICE_HOLD_CAP_MS at most.
  const [sliceSettled, setSliceSettled] = useState<string | null>(null)
  const sliceFilling = !!sliceRow && sliceSettled !== sliceRow.path
  const slicePath = sliceRow?.path ?? null
  useEffect(() => {
    if (!slicePath) return
    const t = setTimeout(() => setSliceSettled(slicePath), SLICE_HOLD_CAP_MS)
    return () => clearTimeout(t)
  }, [slicePath])
  const [working, setWorking] = useState<string | null>(null)
  // Also while a request is being worked on: its line ("Handing the model to the slicer…", "Working out the print time…") sits
  // above Versions for as long as the request runs (28 px). A layout effect, so Versions is held before that frame is painted.
  const holdBelow = sliceFilling || working !== null || time?.state === 'working'
  useLayoutEffect(() => onFilling?.(holdBelow), [holdBelow, onFilling])
  const timing = useRef(false)
  const slicing = useRef(false)
  const saving = useRef(false)
  const alive = useRef(true)
  useEffect(() => () => void (alive.current = false), [])
  // A different version is a different answer.
  useEffect(() => {
    setTime(null)
    setFile(null)
    setProblem(null)
    setSliceRow(null)
  }, [view.head])
  void shapesWords
  if (!a) return null

  const measure = async () => {
    if (timing.current) return
    timing.current = true
    setProblem(null)
    try {
      let t = await api.cadPrintTime(null)
      while (alive.current && t.state === 'working') {
        setTime(t)
        await new Promise((r) => setTimeout(r, t.state === 'working' ? t.waitMs : 0))
        if (!alive.current) return
        t = await api.cadPrintTime(t.job)
      }
      if (alive.current) setTime(t)
    } catch (e) {
      if (alive.current) setTime({ state: 'failed', message: message(e) })
    } finally {
      timing.current = false
    }
  }
  const slice = async () => {
    if (slicing.current) return
    slicing.current = true
    setWorking('Handing the model to the slicer…')
    setProblem(null)
    try {
      const r = await api.cadSlice()
      if (alive.current) setSliceRow(r)
    } catch (e) {
      if (alive.current) setProblem(message(e))
    } finally {
      slicing.current = false
      if (alive.current) setWorking(null)
    }
  }
  const save = async (format: string) => {
    if (saving.current) return
    saving.current = true
    setWorking(`Getting the ${format.toUpperCase()} file…`)
    setProblem(null)
    setFile(null)
    try {
      const r = await api.cadExport(format)
      if (alive.current) setFile(r.text)
    } catch (e) {
      if (alive.current) setProblem(message(e))
    } finally {
      saving.current = false
      if (alive.current) setWorking(null)
    }
  }
  const measuring = time?.state === 'working'
  return (
    <div className="card detail-card stack" data-testid="cad-actions">
      {a.usesSavedNote && (
        <div className="pp-caption muted" data-testid="cad-uses-saved">
          {a.usesSavedNote}
        </div>
      )}
      <div className="row-between">
        <button className="secondary" disabled={measuring} onClick={() => void measure()} data-testid="cad-print-time">
          {words.printTime}
        </button>
        <button className="primary" disabled={working !== null} onClick={() => void slice()} data-testid="cad-slice">
          {words.sliceIt}
        </button>
      </div>
      {time?.state === 'working' && (
        <div className="pp-caption muted">
          <span className="spinner" /> {time.text}
        </div>
      )}
      {time?.state === 'done' && (
        <div className="pp-body selectable" data-testid="cad-print-time-result">
          {time.sentence}
        </div>
      )}
      {time?.state === 'failed' && (
        <div className="pp-caption-semi shape-bad selectable" role="alert" data-testid="cad-print-time-problem">
          {time.message}
        </div>
      )}
      <div className="viewer-segmented" role="group" aria-label={words.saveAFile}>
        <span className="pp-caption muted">{words.saveAFile}</span>
        {a.formats.map((f) => (
          <button key={f.format} className="secondary" disabled={working !== null} onClick={() => void save(f.format)} data-testid={`cad-save-${f.format}`}>
            {f.label}
          </button>
        ))}
      </div>
      {working && (
        <div className="pp-caption muted">
          <span className="spinner" /> {working}
        </div>
      )}
      {file && (
        <div className="pp-caption selectable" data-testid="cad-file-saved">
          {file}
        </div>
      )}
      {problem && (
        <div className="pp-caption-semi shape-bad selectable" role="alert" data-testid="cad-action-problem">
          {problem}
        </div>
      )}
      {sliceRow && (
        <Slice
          row={{ path: sliceRow.path, name: sliceRow.name, detail: '', kind: null, kindWord: null, hasThumbnail: true, readyToPrint: false, canSlice: true }}
          onGo={() => undefined}
          onSettled={() => setSliceSettled(sliceRow.path)}
        />
      )}
    </div>
  )
}

function Versions({ view, words, onRevert, busy }: { view: CadWorkbench; words: CadWords; onRevert: (id: string) => void; busy: boolean }) {
  const [asking, setAsking] = useState<string | null>(null)
  if (view.versions.length === 0 && !view.versionsProblem) return null
  return (
    <div className="stack" data-testid="cad-versions">
      <h3 className="group-heading">{words.versionsHeading}</h3>
      {view.versionsProblem && <div className="pp-caption muted">{view.versionsProblem}</div>}
      {view.versions.map((v) => (
        <div key={v.id} className="card shape-card" data-testid={`cad-version-${v.id}`}>
          <div className="row-between">
            <span className="pp-body-medium">
              {v.title} {v.shown && <span className="pill">{words.shown}</span>}
            </span>
            {v.sizeText && <span className="pp-caption muted">{v.sizeText}</span>}
          </div>
          {v.intent && <div className="pp-caption muted">{v.intent}</div>}
          {v.problem && <div className="pp-caption shape-bad selectable">{v.problem}</div>}
          {v.canRevert && asking !== v.id && (
            <button
              className="secondary"
              disabled={busy}
              onClick={() => (v.revertWarning ? setAsking(v.id) : onRevert(v.id))}
              data-testid={`cad-revert-${v.id}`}
            >
              {words.goBackTo}
            </button>
          )}
          {asking === v.id && (
            <div className="notice" data-testid="cad-revert-warning">
              <div className="pp-caption selectable">{v.revertWarning}</div>
              <button
                className="primary"
                disabled={busy}
                onClick={() => {
                  setAsking(null)
                  onRevert(v.id)
                }}
                data-testid={`cad-revert-sure-${v.id}`}
              >
                {words.goBackSure}
              </button>{' '}
              <button className="secondary" onClick={() => setAsking(null)}>
                {words.keepWorking}
              </button>
            </div>
          )}
        </div>
      ))}
    </div>
  )
}

// ------------------------------------------------------------------------------------------ the workbench

export type WorkbenchStart = { kind: 'open'; id: string } | { kind: 'new' } | { kind: 'seed'; shapeId: string; values: Parameters<typeof api.cadSeed>[1]; name: string }

type PreviewBox = { model: ShapeModel | null; reframe: boolean; state: PreviewState; message: string | null }

export default function Workbench({ start, words, shapesWords, onBack }: { start: WorkbenchStart; words: CadWords; shapesWords: ShapesWords; onBack: () => void }) {
  const [view, setView] = useState<CadWorkbench | null>(null)
  const [trouble, setTrouble] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [selected, setSelected] = useState<string | null>(null)
  const [adding, setAdding] = useState<'list' | 'shape' | null>(null)
  const [addOp, setAddOp] = useState<string | null>(null)
  const [changing, setChanging] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [belowHeld, setBelowHeld] = useState(false)
  const [confirmLeave, setConfirmLeave] = useState(false)
  const [editProblem, setEditProblem] = useState<string | null>(null)
  const [preview, setPreview] = useState<PreviewBox>({ model: null, reframe: true, state: 'ready', message: null })
  const alive = useRef(true)
  const sent = useRef(0)
  const radius = useRef<number | null>(null)
  const seq = useRef(0)
  const latest = useRef<CadWorkbench | null>(null)
  useEffect(() => () => void (alive.current = false), [])

  const take = useCallback((v: CadWorkbench) => {
    latest.current = v
    setView(v)
    setSelected(v.selected)
  }, [])

  useEffect(() => {
    let live = true
    setView(null)
    setTrouble(null)
    const opening =
      start.kind === 'open' ? api.cadOpen(start.id) : start.kind === 'new' ? api.cadNew() : api.cadSeed(start.shapeId, start.values, start.name)
    opening
      .then((v) => {
        if (!live) return
        take(v)
        if (start.kind === 'seed') setAdding('list')
      })
      .catch((e) => live && setTrouble(message(e)))
    return () => {
      live = false
    }
  }, [start, attempt, take])

  // Opening a step: the step's form (`view.editor`) is drawn by Rust for the selected step, so the screen asks for that view.
  // Only setting `selected` here left the form closed: a saved design's steps could not be opened at all.
  const pick = useCallback(
    (step: string | null) => {
      setSelected(step)
      api
        .cadView(step)
        .then((v) => alive.current && take(v))
        .catch((err) => alive.current && setEditProblem(message(err)))
    },
    [take],
  )

  const edit = useCallback(
    (e: CadEdit) => {
      const mine = ++sent.current
      setEditProblem(null)
      api
        .cadEdit(e, latest.current?.selected ?? null)
        .then((v) => {
          if (mine !== sent.current || !alive.current) return
          take(v)
        })
        .catch((err) => alive.current && setEditProblem(message(err)))
    },
    [take],
  )

  // The picture follows the steps once they settle: the steps as they stand while they differ from the saved version, and the saved
  // version's own model otherwise. Both are READS on the hub.
  const gen = view?.generation
  const dirty = view?.dirty
  const head = view?.head
  const can = view?.canPreview
  const hasDesign = !!view?.designId
  const ready = view !== null
  useEffect(() => {
    if (!ready) return
    const mine = ++seq.current
    const kind = dirty ? (can ? 'preview' : 'none') : hasDesign ? 'model' : 'none'
    if (kind === 'none') {
      setPreview({ model: null, reframe: true, state: 'ready', message: null })
      radius.current = null
      return
    }
    const timer = setTimeout(
      () => {
        setPreview((p) => ({ ...p, state: 'working' }))
        const ask = kind === 'preview' ? api.cadPreview(radius.current) : api.cadModel(radius.current)
        ask
          .then((r) => {
            if (mine !== seq.current || !alive.current) return
            if (r.state === 'ready') {
              radius.current = r.model.frame.camera.sceneRadius
              setPreview({ model: r.model, reframe: r.reframe, state: 'ready', message: null })
            } else {
              setPreview((p) => ({ ...p, state: r.state, message: r.message }))
            }
          })
          .catch((e) => mine === seq.current && alive.current && setPreview((p) => ({ ...p, state: 'failed', message: message(e) })))
      },
      kind === 'preview' && radius.current !== null ? CAD_PREVIEW_SETTLE_MS : 0,
    )
    return () => clearTimeout(timer)
  }, [gen, dirty, head, can, hasDesign, ready])

  // ONE SAVE PER PRESS. A ref, not state: a fast double click lands before React has re-rendered the button as busy.
  const savingNow = useRef(false)
  const guarded = async (run: () => Promise<CadWorkbench>) => {
    if (savingNow.current) return
    savingNow.current = true
    setSaving(true)
    setEditProblem(null)
    try {
      const v = await run()
      if (alive.current) take(v)
    } catch (e) {
      if (alive.current) setEditProblem(message(e))
    } finally {
      savingNow.current = false
      if (alive.current) setSaving(false)
    }
  }
  const save = () => guarded(() => api.cadSave(latest.current?.selected ?? selected))
  const revert = (id: string) => guarded(() => api.cadRevert(id, selected))

  const leave = () => {
    if (view?.dirty) setConfirmLeave(true)
    else onBack()
  }

  if (trouble) {
    return (
      <div className="stack">
        <button className="secondary" onClick={onBack}>
          {words.backToDesigns}
        </button>
        <div className="notice bad" role="alert" data-testid="cad-trouble">
          <div className="pp-headline">Can't open the design steps</div>
          <div className="pp-body selectable">{trouble}</div>
          <button className="primary" style={{ marginTop: 10 }} onClick={() => setAttempt((a) => a + 1)}>
            {words.tryAgain}
          </button>
        </div>
      </div>
    )
  }
  if (!view) {
    return (
      <div className="empty muted pp-body" data-testid="cad-loading">
        <span className="spinner" /> {words.loading}
      </div>
    )
  }

  // While a save or a go-back is on its way the steps cannot change (Rust refuses it): the controls are off, not just ignored.
  const locked = saving || view.busy
  const shapeOp = view.ops.find((o) => o.needsShape)
  const chooseOp = (id: string, needsShape: boolean) => {
    if (needsShape) {
      setAddOp(id)
      setAdding('shape')
    } else {
      setAdding(null)
      edit({ op: 'addStep', opId: id, shapeId: null })
    }
  }

  return (
    <div className="stack cad-workbench" data-testid="cad-workbench">
      <div className="row-between">
        <button className="secondary" onClick={leave} data-testid="cad-leave">
          {words.backToDesigns}
        </button>
        <h2 className="pp-title" style={{ margin: 0 }} data-testid="cad-title">
          {view.title}
        </h2>
      </div>
      {confirmLeave && (
        <div className="notice" role="alertdialog" data-testid="cad-leave-confirm">
          <div className="pp-headline">{words.throwAwayTitle}</div>
          <div className="pp-body">{words.throwAwayText}</div>
          <button className="primary" onClick={onBack} data-testid="cad-throw-away">
            {words.throwAway}
          </button>{' '}
          <button className="secondary" onClick={() => setConfirmLeave(false)}>
            {words.keepWorking}
          </button>
        </div>
      )}

      {view.canPreview || view.designId ? (
        <ShapePreview model={preview.model} reframe={preview.reframe} state={preview.state} message={preview.message} words={words} />
      ) : (
        <div className="card detail-card pp-caption muted" data-testid="cad-no-picture">
          {view.emptyText}
        </div>
      )}
      <div className="pp-caption muted" data-testid="cad-not-saved">
        {view.notSavedNote}
      </div>

      <fieldset className="cad-edit-region" disabled={locked} data-testid="cad-edit-region">
      <div className="card shape-card">
        <div className="group-heading">{words.nameLabel}</div>
        <input
          type="text"
          className="shape-name"
          value={view.name}
          placeholder={words.namePlaceholder}
          aria-label={words.nameLabel}
          data-testid="cad-name"
          disabled={locked}
          onChange={(e) => edit({ op: 'name', text: e.target.value })}
        />
      </div>

      <div className="row-between">
        <h3 className="group-heading" style={{ margin: 0 }}>
          {words.stepsHeading}
        </h3>
        <span className="pp-caption muted" data-testid="cad-step-count">
          {view.stepCountText}
        </span>
      </div>
      {view.steps.length === 0 && view.emptyText && (
        <div className="pp-body muted" data-testid="cad-no-steps">
          {view.emptyText}
        </div>
      )}
      {view.steps.map((s) => (
        <div key={s.id} className="card cad-step" data-selected={selected === s.id} data-testid={`cad-step-${s.id}`}>
          <button className="cad-step-main" onClick={() => pick(selected === s.id ? null : s.id)} aria-expanded={selected === s.id}>
            <span className={`cad-step-number ${s.cuts ? 'cut' : ''}`}>{s.number}</span>
            <span>
              <span className="pp-body-medium">{s.title}</span>{' '}
              {s.cuts && (
                <span className="pill cad-cut" data-testid={`cad-cut-${s.id}`}>
                  {words.cutBadge}
                </span>
              )}
              {s.facts && (
                <>
                  <br />
                  <span className="pp-caption muted">{s.facts}</span>
                </>
              )}
            </span>
          </button>
          <span className="cad-step-tools">
            <button className="secondary" disabled={locked || !s.canUp} onClick={() => edit({ op: 'moveUp', step: s.id })} aria-label={`${words.moveUp}: ${s.title}`} data-testid={`cad-up-${s.id}`}>
              ↑
            </button>
            <button className="secondary" disabled={locked || !s.canDown} onClick={() => edit({ op: 'moveDown', step: s.id })} aria-label={`${words.moveDown}: ${s.title}`} data-testid={`cad-down-${s.id}`}>
              ↓
            </button>
            <button className="secondary" disabled={locked || !view.canAdd} onClick={() => edit({ op: 'duplicate', step: s.id })} aria-label={`${words.duplicate}: ${s.title}`} data-testid={`cad-dup-${s.id}`}>
              ⧉
            </button>
            <button className="secondary" disabled={locked} onClick={() => edit({ op: 'delete', step: s.id })} aria-label={`${words.delete}: ${s.title}`} data-testid={`cad-del-${s.id}`}>
              ✕
            </button>
          </span>
          {selected === s.id && view.editor && view.editor.id === s.id && (
            <StepForm
              editor={view.editor}
              words={words}
              shapesWords={shapesWords}
              edit={edit}
              designId={view.designId}
              onDone={() => pick(null)}
              onChangeShape={() => setChanging(s.id)}
              adopt={take}
              varNames={view.variables?.names ?? []}
            />
          )}
        </div>
      ))}

      {editProblem && (
        <div className="pp-caption-semi shape-bad selectable" role="alert" data-testid="cad-edit-problem">
          {editProblem}
        </div>
      )}

      <div>
        <button className="secondary" disabled={locked || !view.canAdd} onClick={() => setAdding(adding ? null : 'list')} data-testid="cad-add-step">
          + {words.addStep}
        </button>
        {view.addNote && (
          <div className="pp-caption muted selectable" data-testid="cad-add-note">
            {view.addNote}
          </div>
        )}
      </div>
      {view.variables && <VariablesCard card={view.variables} edit={edit} />}
      {adding === 'list' && (
        <div className="stack card detail-card" data-testid="cad-add-list">
          <div className="pp-caption muted">{view.opsTitle}</div>
          {view.ops.map((o) => (
            <button key={o.id} className="choice" onClick={() => chooseOp(o.id, o.needsShape)} data-testid={`cad-add-${o.id}`}>
              <span>
                <span className="pp-body-medium">{o.title}</span>
                <br />
                <span className="pp-caption muted">{o.fields}</span>
              </span>
              <span aria-hidden="true">›</span>
            </button>
          ))}
        </div>
      )}
      {adding === 'shape' && (
        <div className="stack card detail-card" data-testid="cad-add-shape">
          <div className="row-between">
            <span className="pp-headline">{words.whichShape}</span>
            <button className="secondary" onClick={() => setAdding(null)}>
              {words.close}
            </button>
          </div>
          <Picker
            words={shapesWords}
            onChoose={(shapeId) => {
              setAdding(null)
              edit({ op: 'addStep', opId: addOp ?? shapeOp?.id ?? '', shapeId })
            }}
          />
        </div>
      )}
      {changing && (
        <div className="stack card detail-card" data-testid="cad-change-shape-picker">
          <div className="row-between">
            <span className="pp-headline">{words.changeShape}</span>
            <button className="secondary" onClick={() => setChanging(null)}>
              {words.close}
            </button>
          </div>
          <Picker
            words={shapesWords}
            onChoose={(shapeId) => {
              edit({ op: 'changeShape', step: changing, shapeId })
              setChanging(null)
            }}
          />
        </div>
      )}

      </fieldset>

      <div className="shape-build-bar">
        {view.problem && (
          <div className="pp-caption-semi shape-bad selectable" role="alert" data-testid="cad-problem">
            {view.problem}
          </div>
        )}
        {view.note && (
          <div className="pp-caption selectable" data-testid="cad-note">
            {view.note}
          </div>
        )}
        {!view.problem && view.save.showReason && view.save.reason && (
          <div className="pp-caption muted selectable" data-testid="cad-save-blocked">
            {view.save.reason}
          </div>
        )}
        <button className="primary" disabled={!view.save.canSave || saving} onClick={() => void save()} data-testid="cad-save">
          {saving ? 'Saving…' : view.save.button}
        </button>
      </div>

      {view.saved && (
        <div className="stack" data-testid="cad-saved-card">
          <h3 className="group-heading">{words.lastSaved}</h3>
          <div className="notice good">
            <div className="pp-title">{view.saved.name}</div>
            {view.saved.sizeText && (
              <div className="pp-body-medium shape-mark" data-testid="cad-saved-size">
                {view.saved.sizeText}
              </div>
            )}
            {view.saved.volumeText && <div className="pp-caption muted">{view.saved.volumeText}</div>}
          </div>
          {view.saved.summary && (
            <div className="card" data-testid="cad-saved-summary">
              <span className="pp-body selectable">{view.saved.summary}</span>
            </div>
          )}
          {view.saved.checks.map((c) => (
            <div key={c.check} className="card shape-check" data-testid={`cad-check-${c.check}`} data-state={c.state}>
              <span className={`shape-check-mark ${c.state}`} aria-hidden="true">
                {{ pass: '✓', fail: '✕', unknown: '?' }[c.state]}
              </span>
              <span className="pp-body selectable">{c.sentence}</span>
            </div>
          ))}
        </div>
      )}
      {view.designId && view.head && <LogoColoursCard head={view.head} locked={locked} onUse={(u) => edit({ op: 'text', step: u.step, field: u.field, text: u.text })} />}
      <Actions view={view} words={words} shapesWords={shapesWords} onFilling={setBelowHeld} />
      {(view.versions.length > 0 || view.versionsProblem) && (
        <div style={belowHeld ? { visibility: 'hidden' } : undefined} aria-hidden={belowHeld ? true : undefined} data-testid="cad-below-actions" data-shown={belowHeld ? 'false' : 'true'}>
          <Versions view={view} words={words} onRevert={(id) => void revert(id)} busy={saving} />
        </div>
      )}
    </div>
  )
}

/**
 * A logo's colours and the head each prints from (`cad/flow.rs`), matched to a chosen printer's reels. Asked for whenever a saved
 * version is shown; a design that is not a logo answers nothing and the card is absent. "Use the heads for what is loaded now"
 * is an EDIT of the logo step's heads, saved only by Save.
 */
export function LogoColoursCard({ head, locked, onUse }: { head: string; locked: boolean; onUse: (u: NonNullable<LogoColours['useNow']>) => void }) {
  const [printers, setPrinters] = useState<{ id: string; name: string }[]>([])
  const [printer, setPrinter] = useState<string>('')
  const [colours, setColours] = useState<LogoColours | null>(null)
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
  useEffect(() => {
    let live = true
    const name = printers.find((p) => p.id === printer)?.name ?? null
    api
      .cadLogoColours(printer || null, name)
      .then((c) => {
        if (!live) return
        setColours(c)
        setProblem(null)
      })
      // A failed read keeps the last answer and says why under it; with no answer yet there is no card (it may not be a logo).
      .catch((e) => live && setProblem(message(e)))
    return () => {
      live = false
    }
  }, [head, printer, printers])
  if (!colours) return null
  return (
    <div className="stack" data-testid="cad-logo-colours">
      <h3 className="group-heading">{colours?.title ?? 'Colours and heads'}</h3>
      {printers.length > 0 && (
        <label className="card slice-preset">
          <span className="pp-caption muted">Match to the reels on</span>
          <select value={printer} aria-label="Printer to match" onChange={(e) => setPrinter(e.target.value)} data-testid="cad-logo-printer">
            {printers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
      )}
      {problem && <div className="pp-caption queue-problem selectable">{problem}</div>}
      {colours?.rows.map((r, i) => (
        <LogoColourLine key={i} r={r} testId={`cad-logo-colour-${i}`} />
      ))}
      {colours?.nowNote && <div className="pp-caption muted selectable">{colours.nowNote}</div>}
      {colours && colours.now.length > 0 && (
        <div className="card detail-card" data-testid="cad-logo-now">
          <div className="pp-caption-semi">{colours.nowTitle}</div>
          {colours.now.map((r, i) => (
            <LogoColourLine key={i} r={r} testId={`cad-logo-now-${i}`} />
          ))}
          {colours.useNow && (
            <button className="secondary" disabled={locked} onClick={() => onUse(colours.useNow!)} data-testid="cad-logo-use-now">
              {colours.useNow.label}
            </button>
          )}
        </div>
      )}
      {colours?.notes.map((n, i) => (
        <div key={i} className="pp-caption muted selectable">
          {n}
        </div>
      ))}
      {colours && <div className="pp-micro muted">{colours.changeHint}</div>}
    </div>
  )
}

function LogoColourLine({ r, testId }: { r: LogoColours['rows'][number]; testId: string }) {
  return (
    <div className="card row-between" data-testid={testId}>
      <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <span className="swatch" style={{ background: r.colour, width: 18, height: 18, border: '1px solid var(--border)' }} aria-hidden="true" />
        <span>
          <span className="pp-body-medium">{r.title}</span>
          {r.area && <span className="pp-caption muted"> · {r.area}</span>}
          <br />
          <span className={r.far ? 'pp-caption tone-warning selectable' : 'pp-caption muted selectable'}>
            {[r.reel, r.words].filter(Boolean).join(', ')}
          </span>
        </span>
      </span>
      <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        {r.reelColour && <span className="swatch" style={{ background: r.reelColour, width: 12, height: 12, border: '1px solid var(--border)' }} aria-hidden="true" />}
        <span className="pp-caption-semi">{r.head}</span>
      </span>
    </div>
  )
}

// ------------------------------------------------------------------------------------------ the door

/** The designs list and the workbench behind it. `open` skips the list: a design just built, or a shape handed over. */
export function WorkbenchDoor({ open, onBack }: { open?: WorkbenchStart | null; onBack: () => void }) {
  const [words, setWords] = useState<CadWords | null>(null)
  const [shapesWords, setShapesWords] = useState<ShapesWords | null>(null)
  const [screen, setScreen] = useState<{ s: 'list' } | { s: 'bench'; start: WorkbenchStart }>(open ? { s: 'bench', start: open } : { s: 'list' })
  useEffect(() => {
    api.cadWords().then(setWords).catch(() => setWords(null))
    api.shapesWords().then(setShapesWords).catch(() => setShapesWords(null))
  }, [])
  if (!words || !shapesWords) {
    return (
      <div className="empty">
        <span className="spinner" />
      </div>
    )
  }
  return screen.s === 'list' ? (
    <Designs words={words} onBack={onBack} onNew={() => setScreen({ s: 'bench', start: { kind: 'new' } })} onOpen={(id) => setScreen({ s: 'bench', start: { kind: 'open', id } })} />
  ) : (
    <Workbench key={JSON.stringify(screen.start)} start={screen.start} words={words} shapesWords={shapesWords} onBack={() => setScreen({ s: 'list' })} />
  )
}
