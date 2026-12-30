// Which OrcaSlicer, and the 2.5 preview, on the slice screen. The Mac twin of the phone's version banner, the preview's
// settings list and "Compare with 2.5".
//
// This file renders and nothing else. Whether Slice is off, every sentence, which settings are new or changed and every figure
// of the comparison are decided in Rust (`slicer_orca.rs`) from the hub's own answer.
//
// The preview is shown ONLY when the hub says it is on: a hub without it gets no row and no screen. The settings list is read
// from the hub once and searched in Rust, so typing sends nothing. "Compare with 2.5" slices the file twice on the hub's Mac and
// sends nothing to a printer; it starts from its own button and nowhere else.
import { useEffect, useRef, useState } from 'react'
import {
  api,
  message,
  type CompareOffer,
  type CompareView,
  type OrcaStatus,
  type OrcaVersionNote,
  type PlateInput,
  type PreviewFilter,
  type PreviewList,
} from './api'

/** The note above Slice about which OrcaSlicer is installed. A mismatch is a problem notice; "could not tell" is quiet. */
export function OrcaVersionBanner({ note, testId = 'slice-orca-version' }: { note: OrcaVersionNote; testId?: string }) {
  return (
    <div className={note.blocks ? 'notice bad' : 'card detail-card'} role={note.blocks ? 'alert' : undefined} data-testid={testId}>
      <div className={note.blocks ? 'pp-caption-semi' : 'pp-caption-semi muted'}>{note.title}</div>
      <div className={note.blocks ? 'pp-caption selectable' : 'pp-caption muted selectable'}>{note.message}</div>
      {note.fix && <div className="pp-caption selectable" data-testid={`${testId}-fix`}>{note.fix}</div>}
    </div>
  )
}

/** The row that opens the 2.5 preview. Present only while the hub says the preview is on. */
export function PreviewEntry({ preview, onOpen }: { preview: NonNullable<OrcaStatus['preview']>; onOpen: () => void }) {
  return (
    <button className="secondary slice-objects-row" onClick={onOpen} data-testid="slice-orca-preview-row">
      <span>
        <span className="pp-body-medium">{preview.title}</span>
        <br />
        <span className="pp-caption muted">{preview.hint}</span>
      </span>
      <span className="pill">Preview</span>
    </button>
  )
}

const FILTERS: { id: PreviewFilter; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'new', label: 'New' },
  { id: 'changed', label: 'Changed' },
  { id: 'removed', label: 'Removed' },
]

/** How often a running comparison is asked about. */
const COMPARE_POLL_MS = 2000

export interface CompareTarget {
  printerId: string
  machine: string
  process: string
  filament: string
}

export function CompareCard({ view }: { view: CompareView }) {
  return (
    <div className="card detail-card" data-testid="orca-compare">
      <div className="pp-headline">
        {view.state === 'running' && <span className="spinner" />} {view.title}
      </div>
      {view.message && <div className="pp-caption muted selectable">{view.message}</div>}
      {view.rows.length > 0 && (
        <table className="compare-table" style={{ width: '100%', marginTop: 8, borderCollapse: 'collapse' }}>
          <thead>
            <tr className="pp-caption muted">
              <th style={{ textAlign: 'left' }} />
              <th style={{ textAlign: 'right' }}>{view.normalTitle}</th>
              <th style={{ textAlign: 'right' }}>{view.previewTitle}</th>
              <th style={{ textAlign: 'right' }}>Change</th>
            </tr>
          </thead>
          <tbody>
            {view.rows.map((r) => (
              <tr key={r.id} className="pp-caption" data-testid={`orca-compare-${r.id}`}>
                <td>{r.label}</td>
                <td style={{ textAlign: 'right' }}>{r.normal}</td>
                <td style={{ textAlign: 'right' }}>{r.preview}</td>
                <td style={{ textAlign: 'right' }} className={r.same ? 'muted' : 'pp-caption-semi'}>
                  {r.same ? 'Same' : (r.change ?? 'Different')}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {view.sentences.length > 0 && (
        <div style={{ marginTop: 8 }} data-testid="orca-compare-sentences">
          {view.sentences.map((s, i) => (
            <div key={i} className="pp-body selectable">
              {s}
            </div>
          ))}
        </div>
      )}
      {view.settingsCount && <div className="pp-caption muted" style={{ marginTop: 8 }}>{view.settingsCount}</div>}
      {view.settings.length > 0 && (
        <details style={{ marginTop: 4 }} open data-testid="orca-compare-settings">
          <summary className="pp-caption-semi">Settings that came out different</summary>
          {view.settings.map((c, i) => (
            <div key={i} className="pp-caption selectable">
              {c.label}: {c.normal} → {c.preview}
            </div>
          ))}
        </details>
      )}
      {view.note && <div className="pp-caption muted selectable" style={{ marginTop: 8 }}>{view.note}</div>}
    </div>
  )
}

/**
 * The "Compare settings" row on the Slice screen, and the card it opens. It follows the hub's `can_compare` (not the retired
 * preview). The two slices happen on the hub's Mac, one after the other, and NOTHING goes to a printer. They start from the
 * click and nowhere else, once: a second click while one is starting or running does nothing.
 */
export function CompareSection({
  offer,
  modelPath,
  plate,
  target,
  mixChosen,
}: {
  offer: CompareOffer
  modelPath: string
  plate: PlateInput | null
  target: CompareTarget | null
  /** A mix is chosen: the hub refuses to compare it, so the row is off and says so. */
  mixChosen: boolean
}) {
  const [compare, setCompare] = useState<{ id: string; view: CompareView } | null>(null)
  const [starting, setStarting] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const startedRef = useRef(false)
  const running = compare?.view.state === 'running'

  useEffect(() => {
    if (!compare || !running) return
    let live = true
    const t = setInterval(() => {
      api
        .slicerCompareView(compare.id)
        .then((v) => live && setCompare((c) => (c && c.id === compare.id ? { ...c, view: v } : c)))
        .catch((e) => live && setProblem(message(e)))
    }, COMPARE_POLL_MS)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [compare?.id, running]) // eslint-disable-line react-hooks/exhaustive-deps

  const why = !offer.enabled
    ? offer.reason
    : !target
      ? 'Choose a printer and its profiles first.'
      : mixChosen
        ? 'A comparison cannot include a mixed colour. Turn colour mixing off to compare.'
        : null
  const busy = starting || running
  const start = () => {
    if (!target || why || busy || startedRef.current) return
    startedRef.current = true
    setStarting(true)
    setProblem(null)
    api
      .slicerCompareStart(modelPath, target.printerId, target.machine, target.process, target.filament, plate)
      .then((s) => setCompare({ id: s.compareId, view: s.view }))
      .catch((e) => setProblem(message(e)))
      .finally(() => {
        setStarting(false)
        startedRef.current = false
      })
  }
  return (
    <>
      <button className="secondary slice-objects-row" disabled={!!why || busy} onClick={start} data-testid="slice-compare-row">
        <span>
          <span className="pp-body-medium">{busy ? 'Comparing…' : offer.title}</span>
          <br />
          <span className="pp-caption muted">{offer.hint}</span>
        </span>
      </button>
      {offer.enabled && offer.note && (
        <div className="pp-caption muted selectable" data-testid="slice-compare-note">
          {offer.note}
        </div>
      )}
      {why && (
        <div className="pp-caption muted selectable" data-testid="slice-compare-reason">
          {why}
          {!offer.enabled && offer.fix && <div data-testid="slice-compare-fix">{offer.fix}</div>}
        </div>
      )}
      {problem && (
        <div className="notice bad pp-caption selectable" role="alert" data-testid="orca-compare-problem">
          {problem}
        </div>
      )}
      {compare && <CompareCard view={compare.view} />}
    </>
  )
}

/** The 2.5 preview's settings list (labelled a preview, new, removed and changed marked) and "Compare with 2.5". */
export default function OrcaPreview({
  modelPath,
  plate,
  target,
  problem,
  onClose,
}: {
  modelPath: string
  plate: PlateInput | null
  target: CompareTarget | null
  /** The preview app is not the version of its list: comparing would be refused, so the button is off and says why. */
  problem: OrcaVersionNote | null
  onClose: () => void
}) {
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<PreviewFilter>('all')
  const [list, setList] = useState<PreviewList | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [compare, setCompare] = useState<{ id: string; view: CompareView } | null>(null)
  const [comparing, setComparing] = useState(false)
  const [compareProblem, setCompareProblem] = useState<string | null>(null)
  const seq = useRef(0)

  useEffect(() => {
    const n = ++seq.current
    // A short wait so a word being typed is searched once, not per letter. The list itself is held in Rust.
    const t = setTimeout(
      () => {
        api
          .slicerPreviewList(query, filter)
          .then((l) => {
            if (n !== seq.current) return
            setList(l)
            setFailure(null)
          })
          .catch((e) => n === seq.current && setFailure(message(e)))
      },
      list ? 120 : 0,
    )
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, filter])

  const running = compare?.view.state === 'running'
  useEffect(() => {
    if (!compare || !running) return
    let live = true
    const t = setInterval(() => {
      api
        .slicerCompareView(compare.id)
        .then((v) => live && setCompare((c) => (c && c.id === compare.id ? { ...c, view: v } : c)))
        .catch((e) => live && setCompareProblem(message(e)))
    }, COMPARE_POLL_MS)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [compare?.id, running]) // eslint-disable-line react-hooks/exhaustive-deps

  const startCompare = () => {
    if (!target || comparing || running) return
    setComparing(true)
    setCompareProblem(null)
    api
      .slicerCompareStart(modelPath, target.printerId, target.machine, target.process, target.filament, plate)
      .then((s) => setCompare({ id: s.compareId, view: s.view }))
      .catch((e) => setCompareProblem(message(e)))
      .finally(() => setComparing(false))
  }
  const cannotCompare = !target ? 'Choose a printer and its profiles first.' : problem?.blocks ? problem.message : null

  return (
    <div className="slice-setup" data-testid="orca-preview">
      <div className="row-between">
        <button className="secondary" onClick={onClose}>
          ‹ Slice
        </button>
        <span className="pill">Preview</span>
      </div>
      <h2 className="pp-title" style={{ margin: '8px 0 0' }}>
        {list?.title ?? 'OrcaSlicer 2.5 settings (preview)'}
      </h2>
      {list && (
        <div className="notice" data-testid="orca-preview-message">
          <div className="pp-caption selectable">{list.message}</div>
          {list.note && <div className="pp-caption muted selectable">{list.note}</div>}
        </div>
      )}
      {list?.version && <OrcaVersionBanner note={list.version} testId="orca-preview-version" />}

      <h3 className="group-heading">Compare with 2.5</h3>
      <div className="pp-caption muted">
        Your Mac slices this file twice, once with each version, and lists what differs. Nothing is sent to a printer.
      </div>
      <button className="primary" disabled={cannotCompare !== null || comparing || running} onClick={startCompare} data-testid="orca-compare-button">
        {comparing ? 'Starting…' : running ? 'Comparing…' : 'Compare with 2.5'}
      </button>
      {cannotCompare && <div className="pp-caption muted selectable">{cannotCompare}</div>}
      {compareProblem && (
        <div className="notice bad pp-caption selectable" role="alert" data-testid="orca-compare-problem">
          {compareProblem}
        </div>
      )}
      {compare && <CompareCard view={compare.view} />}

      <h3 className="group-heading">The 2.5 settings list</h3>
      {list && <div className="pp-caption muted" data-testid="orca-preview-counts">{list.counts}</div>}
      <div className="viewer-segmented" role="group" aria-label="Show">
        {FILTERS.map((f) => (
          <button key={f.id} aria-pressed={filter === f.id} onClick={() => setFilter(f.id)} data-testid={`orca-filter-${f.id}`}>
            {f.label}
          </button>
        ))}
      </div>
      <input
        type="search"
        placeholder="Search the 2.5 settings"
        aria-label="Search the 2.5 settings"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        data-testid="orca-preview-search"
      />
      {failure && (
        <div className="notice bad pp-caption selectable" role="alert">
          {failure}
        </div>
      )}
      {!list && !failure && (
        <div className="muted pp-body">
          <span className="spinner" /> Reading the 2.5 settings list…
        </div>
      )}
      {list?.empty && <div className="pp-caption muted">{list.empty}</div>}
      <div className="lines" data-testid="orca-preview-rows">
        {list?.rows.map((r) => (
          <div key={`${r.kind}:${r.key}`} className={`row-between orca-row orca-${r.kind}`} data-testid={`orca-row-${r.key}`}>
            <span>
              <span className={r.kind === 'removed' ? 'pp-body muted' : 'pp-body'}>{r.label}</span>
              <br />
              <span className="pp-micro muted selectable">
                {r.key}
                {r.category ? ` · ${r.category}` : ''}
              </span>
            </span>
            {r.badge && <span className={`pill orca-badge-${r.kind}`}>{r.badge}</span>}
          </div>
        ))}
      </div>
      {list?.shown && <div className="pp-caption muted">{list.shown}</div>}
    </div>
  )
}
