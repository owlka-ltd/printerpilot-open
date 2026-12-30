// THE ONE MODEL PAGE (redesign, mockups mac-07 Model, mac-08 Settings, mac-09 Preview, mac-16 slice failed): three steps
// and ONE button top right. Opened from Make's search, a Library model, a site's "Print this", a job's "Print again" /
// "Open the model", a queue row's "Prepare again" and the chat. Always this page.
//
// The rules live in `modelPageLogic.ts` (pure, tested): no Slice before the printer and the colours it REPORTS as loaded
// are shown and confirmed; a confirmation is cleared when the printer or what it reports changes; Slice goes out once.
// Words, request bodies and the slicing run are Rust's (`model_page.rs`). The page's choices are kept on the hub per model
// (`/v1/model-page`), so the Mac picks up where the phone left off and the other way round.
//
// WHAT SENDS WHAT. Opening reads (the kept page, the file's colours, the printers, what the chosen printer has loaded,
// re-read every few seconds while it matters). Changing anything writes only the page's own state on the hub. The Slice
// button starts the one slicing run. Print opens the print sheet (`PrintSheet.tsx`), where Start goes through the queue's
// own start path and the hub's checks (the 50 degree floor among them). Nothing here reaches a printer's command route.
import { useCallback, useEffect, useMemo, useRef, useState, useContext } from 'react'
import './rd-make.css'
import {
  api,
  message,
  type Fits,
  type LoadedReport,
  type ModelChoice,
  type ModelInspected,
  type ModelPageState,
  type PrinterCard,
  type SettingEdits,
  type SettingRow,
  type SettingsFor,
  type SettingsQuery,
  type SlicerSettingsView,
  type SliceRunView,
} from './api'
import {
  button as oneButton,
  chooseFilamentPreset,
  choosePreset,
  searchPresets,
  askSignature,
  changeSettings,
  choosePrinter,
  colourRows,
  confirm,
  confirmBlocked,
  freshState,
  fromKept,
  goTo,
  isConfirmed,
  nothingToConfirm,
  maySlice,
  reconcile,
  setCopies,
  setHead,
  setOneColour,
  sliceMap,
  sliced,
  slicing,
  unconfirm,
  type Step,
} from './modelPageLogic'
import { Picture } from './Picture'
import { ViewerSheet } from './Viewer'
import { askFits } from './Fits'
import { SizeTablePanel } from './SizeTable'
import SlicerSettings, { Row } from './SlicerSettings'
import { clearlyDifferent } from './colourNear'
import PrintSheet from './PrintSheet'
import LayFlat from './LayFlat'
import { AskAbout } from './askAbout'
import { IconCopies, IconGrid, IconLayFlat, IconPencil, IconRuler } from './rdIcons'

const PHOTOS = import.meta.glob('./assets/printers/*.jpg', { eager: true, query: '?url', import: 'default' }) as Record<string, string>
const photo = (key: string | null) => (key ? (PHOTOS[`./assets/printers/${key}.jpg`] ?? null) : null)

/** How often the chosen printer is asked what it has loaded while the page needs it. */
const LOADED_MS = 5000
const RUN_MS = 1000
const KEEP_DELAY_MS = 600

const clock = (iso: string | null) => {
  if (!iso) return null
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? null : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false })
}

function Swatch({ hex, size = 26 }: { hex: string | null; size?: number }) {
  if (!hex) return <span className="swatch hollow" style={{ width: size, height: size }} aria-label="colour not known" />
  return <span className="swatch" style={{ background: hex, width: size, height: size }} aria-hidden="true" />
}

// ------------------------------------------------------------------------------------------- settings: the right pane

const LEVELS: { id: SettingsQuery['level']; label: string }[] = [
  { id: 'simple', label: 'Simple' },
  { id: 'advanced', label: 'Advanced' },
  { id: 'expert', label: 'Expert' },
]

/** Search across every setting, with the three levels, drawn from the existing settings view (`slicer_settings.rs`) and
 *  its own row (`SlicerSettings.Row`). Changing a value sends nothing to the hub: it is kept in the page and goes with Slice. */
export function SettingsPane({
  target,
  edits,
  onEdits,
  search,
  highlight,
  presetName,
  presets,
}: {
  target: SettingsFor | null
  edits: SettingEdits
  onEdits: (e: SettingEdits) => void
  /** Set from outside ("Open that setting"): what the search box holds. */
  search: { text: string; n: number } | null
  /** The setting a failed slice named: its row is drawn in red. */
  highlight: string | null
  presetName: string | null
  presets?: PresetChoice
}) {
  const [text, setText] = useState('')
  const [level, setLevel] = useState<SettingsQuery['level']>('simple')
  const [view, setView] = useState<SlicerSettingsView | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [open, setOpen] = useState<string | null>(null)
  const [rowProblems, setRowProblems] = useState<Record<string, string>>({})
  const [all, setAll] = useState(false)
  const [picking, setPicking] = useState<'process' | 'filament' | null>(null)
  const asked = useRef(0)
  useEffect(() => {
    if (search) {
      setText(search.text)
      setLevel('simple')
    }
  }, [search])
  useEffect(() => {
    if (!target) return
    const n = ++asked.current
    const query: SettingsQuery = { text, level: text ? 'all' : level, changedOnly: false, editableOnly: false, open: null }
    api
      .slicerSettingsView(target, query, edits)
      .then((v) => {
        if (n !== asked.current) return
        setView(v)
        setProblem(null)
        if (JSON.stringify(v.edits) !== JSON.stringify(edits)) onEdits(v.edits)
      })
      .catch((e) => n === asked.current && setProblem(message(e)))
  }, [target, text, level, edits, onEdits])

  const change = (key: string, values: string[]) => {
    if (!target) return
    api
      .slicerSettingsSet(target, key, values, edits)
      .then((r) => {
        setRowProblems((p) => {
          const next = { ...p }
          if (r.problem) next[key] = r.problem
          else delete next[key]
          return next
        })
        if (!r.problem) onEdits(r.edits)
      })
      .catch((e) => setRowProblems((p) => ({ ...p, [key]: message(e) })))
  }
  const reset = (key: string) => {
    api
      .slicerSettingsReset(key, edits)
      .then(onEdits)
      .catch((e) => setProblem(message(e)))
  }

  if (all && target) {
    return (
      <div className="card" data-testid="mp-all-settings">
        <SlicerSettings target={target} edits={edits} onEdits={onEdits} onClose={() => setAll(false)} activePreset={null} onSaved={() => {}} />
      </div>
    )
  }

  // SEARCHING means he typed something. Not `view.filtering`: the slicer-settings view counts any level as filtering, and
  // this page always asks with a level, so Simple never showed its presets and highlighted settings (Mac UX sweep).
  const searching = text.trim() !== ''
  const rows: SettingRow[] = searching || level !== 'simple' ? (view?.sections ?? []).flatMap((s) => s.groups.flatMap((g) => g.rows)).slice(0, 60) : []
  return (
    <div className="settings-pane" data-testid="mp-settings">
      <label className="search" style={{ width: '100%' }}>
        <svg className="ic" viewBox="0 0 24 24" aria-hidden="true">
          <circle cx="11" cy="11" r="7" />
          <path d="m20 20-3.5-3.5" />
        </svg>
        <input
          aria-label="Search every setting"
          placeholder="Search every setting"
          value={text}
          onChange={(e) => setText(e.target.value)}
          data-testid="mp-settings-search"
        />
        {text && (
          <button className="x" aria-label="Clear the search" onClick={() => setText('')}>
            ×
          </button>
        )}
      </label>
      <div className="steps" style={{ width: '100%', marginTop: 10 }} role="group" aria-label="How many settings">
        {LEVELS.map((l) => (
          <button key={l.id} aria-current={!text && level === l.id ? 'step' : undefined} onClick={() => { setText(''); setLevel(l.id) }} data-testid={`mp-level-${l.id}`}>
            {l.label}
          </button>
        ))}
      </div>
      <div className="card" style={{ marginTop: 10 }}>
        {!target && <div className="cap">Choose a printer to see its settings.</div>}
        {problem && <div className="cap" role="alert">{problem}</div>}
        {target && !view && !problem && <div className="cap">Reading the settings…</div>}
        {view && !searching && level === 'simple' && (
          <>
            <PresetRow kind="process" label="Preset" value={presetName} presets={presets} open={picking === 'process'} onToggle={() => setPicking(picking === 'process' ? null : 'process')} onDone={() => setPicking(null)} />
            <PresetRow kind="filament" label="Filament" value={presets?.chosenFilament ?? null} presets={presets} open={picking === 'filament'} onToggle={() => setPicking(picking === 'filament' ? null : 'filament')} onDone={() => setPicking(null)} />
            {view.highlights.map((h) => (
              <button
                key={h.key}
                className="kv"
                style={{ width: '100%', background: highlight === h.key ? 'var(--rd-dangerwash)' : 'none', border: 0, borderBottom: '1px solid var(--border)', cursor: 'pointer', font: 'inherit', color: highlight === h.key ? 'var(--rd-dangerink)' : 'inherit', borderRadius: highlight === h.key ? 8 : 0, padding: '10px 6px' }}
                onClick={() => {
                  setText(h.key)
                  setOpen(h.key)
                }}
                data-testid={`mp-setting-${h.key}`}
              >
                <span>
                  {h.label}
                  {highlight === h.key ? ' · the slicer refused this' : h.changed ? ' · changed' : ''}
                </span>
                <span>{h.value} ›</span>
              </button>
            ))}
          </>
        )}
        {view && (searching || level !== 'simple') && (
          <>
            {view.matchText && <div className="cap" style={{ marginBottom: 6 }}>{view.matchText}</div>}
            {rows.length === 0 && <div className="cap">{view.empty ?? 'Nothing matches.'}</div>}
            {rows.map((r) => (
              <div key={r.key} style={highlight === r.key ? { background: 'var(--rd-dangerwash)', borderRadius: 8 } : undefined}>
                <Row
                  row={r}
                  open={open === r.key}
                  epoch={0}
                  problem={rowProblems[r.key] ?? null}
                  onToggle={() => setOpen(open === r.key ? null : r.key)}
                  onChange={(v) => change(r.key, v)}
                  onReset={() => reset(r.key)}
                />
              </div>
            ))}
          </>
        )}
      </div>
      {target && (
        <button className="link cap" style={{ color: 'var(--mark-strong)', margin: '8px 4px 0' }} onClick={() => setAll(true)} data-testid="mp-every-setting">
          Every setting, and saved presets
        </button>
      )}
    </div>
  )
}

export interface PresetChoice {
  process: string[]
  filament: string[]
  chosenProcess: string | null
  chosenFilament: string | null
  hubProcess: string | null
  hubFilament: string | null
  onProcess: (name: string) => void
  onFilament: (name: string) => void
}

/** One profile row: its name, and on a click a search over every profile this printer lists. Choosing sends nothing: the
 *  name goes with Slice (`process` / `filament` on the prepare). The hub's own pick is marked as such. */
function PresetRow({
  kind,
  label,
  value,
  presets,
  open,
  onToggle,
  onDone,
}: {
  kind: 'process' | 'filament'
  label: string
  value: string | null
  presets?: PresetChoice
  open: boolean
  onToggle: () => void
  onDone: () => void
}) {
  const [q, setQ] = useState('')
  const names = presets ? presets[kind] : []
  const hub = presets ? (kind === 'process' ? presets.hubProcess : presets.hubFilament) : null
  const shown = searchPresets(names, q).slice(0, 40)
  return (
    <div>
      <button
        className="kv"
        style={{ width: '100%', background: 'none', border: 0, borderBottom: '1px solid var(--border)', cursor: names.length ? 'pointer' : 'default', font: 'inherit', color: 'inherit', padding: '10px 6px' }}
        onClick={() => names.length && onToggle()}
        aria-expanded={open}
        data-testid={`mp-preset-${kind}`}
      >
        <span>{label}</span>
        <span>
          {value ?? '—'}
          {names.length ? ' ›' : ''}
        </span>
      </button>
      {open && presets && (
        <div style={{ padding: '8px 0' }} data-testid={`mp-preset-${kind}-list`}>
          <input
            className="preset-search"
            aria-label={kind === 'process' ? 'Search print profiles' : 'Search filament profiles'}
            placeholder={kind === 'process' ? 'Search print profiles' : 'Search filament profiles'}
            value={q}
            autoFocus
            onChange={(e) => setQ(e.target.value)}
            data-testid={`mp-preset-${kind}-search`}
          />
          <div style={{ maxHeight: 260, overflow: 'auto', marginTop: 6 }} role="listbox" aria-label={label}>
            {shown.map((n) => (
              <button
                key={n}
                role="option"
                aria-selected={n === value}
                className="kv"
                style={{ width: '100%', background: n === value ? 'var(--rd-tint)' : 'none', border: 0, borderRadius: 8, cursor: 'pointer', font: 'inherit', color: 'inherit', padding: '8px 6px' }}
                onClick={() => {
                  ;(kind === 'process' ? presets.onProcess : presets.onFilament)(n)
                  setQ('')
                  onDone()
                }}
                data-testid={`mp-preset-option-${n}`}
              >
                <span style={{ fontWeight: 500, textAlign: 'left' }}>{n}</span>
                <span className="cap">{n === hub ? 'the hub’s pick' : n === value ? 'chosen' : ''}</span>
              </button>
            ))}
            {shown.length === 0 && <div className="cap">No profile matches.</div>}
          </div>
        </div>
      )}
    </div>
  )
}

// ------------------------------------------------------------------------------------------- the page

export default function ModelPage({
  path,
  name,
  onBack,
  onOpenJobs,
  onChangeModel,
  onOpenPage,
  printerId,
}: {
  path: string
  name: string
  /** "Print on a different printer" / "Print again" from Jobs: open on THIS printer, at Settings, whatever the page last
   *  had. Its colours must still be confirmed against what that printer reports before Slice appears. */
  printerId?: string
  onBack: () => void
  onOpenJobs?: () => void
  /** "Change it": the Library screen, where a part can be looked inside, stretched or cut. */
  onChangeModel?: () => void
  /** "Prepare N at X%" from the size table made a new file: open the page on it. */
  onOpenPage?: (path: string, name: string) => void
}) {
  const key = path
  const [state, setState] = useState<ModelPageState>(freshState)
  const [keptAt, setKeptAt] = useState<string | null>(null)
  const [ready, setReady] = useState(false)
  const [inspected, setInspected] = useState<ModelInspected | null>(null)
  const [inspectProblem, setInspectProblem] = useState<string | null>(null)
  const [printers, setPrinters] = useState<PrinterCard[]>([])
  const [loaded, setLoaded] = useState<LoadedReport | null>(null)
  const [loadedProblem, setLoadedProblem] = useState<string | null>(null)
  const [readAt, setReadAt] = useState<number | null>(null)
  const [fits, setFits] = useState<Fits | null>(null)
  const [run, setRun] = useState<SliceRunView | null>(null)
  const [pressing, setPressing] = useState(false)
  const pressingRef = useRef(false)
  // What the running slice was asked for (`askSignature`), and the page as it is now, for `took` to compare.
  const runSig = useRef<string | null>(null)
  const stateRef = useRef<ModelPageState>(freshState())
  const rowsRef = useRef<ReturnType<typeof colourRows>>([])
  const loadedRef = useRef<LoadedReport | null>(null)
  const [target, setTarget] = useState<SettingsFor | null>(null)
  // The print and filament profiles this printer lists (the preset search chooses among them).
  const [presetLists, setPresetLists] = useState<{ process: string[]; filament: string[]; hubProcess: string | null; hubFilament: string | null }>({ process: [], filament: [], hubProcess: null, hubFilament: null })
  const [search, setSearch] = useState<{ text: string; n: number } | null>(null)
  const [panel, setPanel] = useState<'size' | 'printers' | 'layflat' | null>(null)
  // The Library model this file is (Lay flat saves a new one from it). null: not in the Library, so no Lay flat.
  const [libModel, setLibModel] = useState<ModelChoice | null>(null)
  const [viewing, setViewing] = useState<'model' | 'layers' | null>(null)
  const [sheet, setSheet] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const [offline, setOffline] = useState(false)
  const askAbout = useContext(AskAbout)

  // ---- open: the kept page, the file, the printers. Reads only.
  useEffect(() => {
    let live = true
    api
      .modelPageGet(key)
      .then((k) => {
        if (!live) return
        if (k) {
          setState(fromKept(k.state))
          setKeptAt(k.updatedAt)
        }
      })
      .catch(() => live && setOffline(true))
      .finally(() => live && setReady(true))
    api
      .modelPageInspect(path)
      .then((i) => live && setInspected(i))
      .catch((e) => live && setInspectProblem(message(e)))
    api
      .printers()
      .then((p) => live && setPrinters(p))
      .catch(() => {})
    askFits(path)
      .then((f) => live && setFits(f))
      .catch(() => {})
    api
      .modelworkLibrary()
      .then((l) => live && setLibModel(l.models.find((m) => m.path === path) ?? null))
      .catch(() => {})
    return () => {
      live = false
    }
  }, [key, path])

  // ---- opened for a chosen printer: once the kept page is read and the file inspected (or could not be), choose it, so the
  // hub's suggested heads for that printer are used. Once only: after that he can change it as usual.
  const chose = useRef(false)
  useEffect(() => {
    if (!printerId || chose.current || !ready || (!inspected && !inspectProblem)) return
    chose.current = true
    const fit = inspected?.printers.find((p) => p.printerId === printerId) ?? null
    setState((s) => (s.printer_id === printerId && s.step !== 'model' ? s : goTo(choosePrinter(s, printerId, fit), 'settings')))
  }, [printerId, ready, inspected, inspectProblem])

  // ---- keep the page on the hub, a moment after it last changed. Only after the kept one was read, so it is not overwritten.
  // A change not yet sent when he leaves the page (Ask, Back, another tab within the pause) is sent as the page closes, not
  // dropped: a preset chosen just before pressing Ask used to be gone when he came back (Mac UX sweep).
  const unsaved = useRef<{ key: string; state: ModelPageState } | null>(null)
  useEffect(() => {
    if (!ready) return
    unsaved.current = { key, state }
    const t = setTimeout(() => {
      unsaved.current = null
      api
        .modelPagePut(key, state)
        .then(() => setOffline(false))
        .catch(() => setOffline(true))
    }, KEEP_DELAY_MS)
    return () => clearTimeout(t)
  }, [ready, key, state])
  useEffect(
    () => () => {
      const last = unsaved.current
      unsaved.current = null
      if (last) void api.modelPagePut(last.key, last.state).catch(() => {})
    },
    [],
  )

  // ---- what the chosen printer reports is loaded, read again while it matters. A changed report clears the confirmation.
  useEffect(() => {
    const id = state.printer_id
    if (!id) {
      setLoaded(null)
      return
    }
    let live = true
    let timer: ReturnType<typeof setTimeout> | undefined
    const tick = async () => {
      try {
        const l = await api.modelPageLoaded(id)
        if (!live) return
        setLoaded(l)
        setLoadedProblem(null)
        setReadAt(Date.now())
        setState((s) => reconcile(s, l))
      } catch (e) {
        if (live) setLoadedProblem(message(e))
      }
      if (live && state.step !== 'model') timer = setTimeout(tick, LOADED_MS)
    }
    void tick()
    return () => {
      live = false
      if (timer) clearTimeout(timer)
    }
  }, [state.printer_id, state.step])

  // ---- the settings the pane shows: the printer's presets as the hub will slice them.
  useEffect(() => {
    const id = state.printer_id
    if (!id) {
      setTarget(null)
      return
    }
    let live = true
    const fit = inspected?.printers.find((p) => p.printerId === id) ?? null
    api
      .slicingSetup(id, null)
      .then((setup) => {
        if (!live) return
        const list = (k: 'machine' | 'process' | 'filament') => setup.presets.find((l) => l.id === k)
        const chosen = (k: 'machine' | 'process' | 'filament') => list(k)?.chosen ?? ''
        const machine = fit?.machine ?? chosen('machine')
        const hubProcess = fit?.process ?? (chosen('process') || null)
        const hubFilament = chosen('filament') || null
        const process = state.preset ?? hubProcess ?? ''
        const filament = state.filament_preset ?? hubFilament ?? ''
        setPresetLists({
          process: (list('process')?.options ?? []).map((o) => o.name),
          filament: (list('filament')?.options ?? []).map((o) => o.name),
          hubProcess,
          hubFilament,
        })
        setTarget(machine && process && filament ? { printerId: id, machine, process, filament } : null)
      })
      .catch(() => live && setTarget(null))
    return () => {
      live = false
    }
  }, [state.printer_id, inspected, state.preset, state.filament_preset])

  /** A run's answer: kept, and a finished slice moves the page to Preview, but ONLY if the page still asks for what the
   *  slice was made from. Anything changed while it sliced (printer, colours, a setting, copies, a profile): the finished
   *  slice is dropped and he slices again, so a Print never offers a slice of something he has since changed. */
  const took = (v: SliceRunView) => {
    if (v.stage === 'done' && v.preview) {
      const now = askSignature(stateRef.current, sliceMap(rowsRef.current, loadedRef.current, stateRef.current))
      if (runSig.current !== null && runSig.current !== now) {
        runSig.current = null
        setRun(null)
        setNote('Something changed while it was slicing, so that slice was not kept. Slice again.')
        return
      }
      setRun(v)
      setState((s) => sliced(s, v.preview!.slicedJob, new Date().toISOString()))
      return
    }
    setRun(v)
  }

  // ---- a running slice is followed every second; its end moves the page on.
  useEffect(() => {
    if (!run || !slicing(run)) return
    let live = true
    const t = setTimeout(() => {
      api
        .modelPagePoll(run.run)
        .then((v) => live && took(v))
        .catch((e) => live && setRun({ ...run, stage: 'failed', failure: message(e), failedSetting: null, preview: null, line: null }))
    }, RUN_MS)
    return () => {
      live = false
      clearTimeout(t)
    }
  }, [run])

  const fit = inspected?.printers.find((p) => p.printerId === state.printer_id) ?? null
  const rows = useMemo(() => colourRows(inspected, loaded, state), [inspected, loaded, state])
  stateRef.current = state
  rowsRef.current = rows
  loadedRef.current = loaded
  const blocked = confirmBlocked(rows, loaded, state)
  const confirmed = isConfirmed(state, loaded)
  const unasked = nothingToConfirm(inspected, loaded, state)
  // No Slice until the file's colours are read: before that the rows are one made-up colour (ButtonCtx.readingColours).
  const ctx = { loaded, run, pressing, slicedClock: clock(state.sliced_at), offline, nothingToConfirm: unasked, readingColours: !inspected && !inspectProblem }
  // Until the kept page is read, there is no button: pressing Next on a page the phone left at Settings would be undone.
  const one = ready ? oneButton(state, ctx) : { kind: 'none' as const, label: null, caption: 'Opening…', enabled: false, cancel: false }
  const card = printers.find((p) => p.id === state.printer_id) ?? null
  const failed = run?.stage === 'failed' && state.step !== 'preview'
  const preview = run?.stage === 'done' && run.preview && run.preview.slicedJob === state.slice_job ? run.preview : null

  const press = () => {
    if (one.kind === 'next') {
      setState((s) => goTo(s, 'settings'))
      return
    }
    if (one.kind === 'print') {
      setSheet(true)
      return
    }
    if (one.kind !== 'slice' || !maySlice(state, ctx) || pressingRef.current || !loaded) return
    // ONCE ONLY: the ref stops a second click before React has drawn the first one's answer.
    pressingRef.current = true
    runSig.current = askSignature(state, sliceMap(rows, loaded, state))
    setPressing(true)
    setNote(null)
    api
      .modelPageSlice({
        path,
        name,
        printerId: loaded.printerId,
        printerName: loaded.printerName,
        colourMap: sliceMap(rows, loaded, state),
        told: state.told,
        edits: state.settings,
        copies: state.copies,
        fill: state.fill,
        oneColour: state.one_colour,
        process: state.preset,
        filament: state.filament_preset,
      })
      .then(took)
      .catch((e) => setRun({ run: 0, stage: 'failed', line: null, elapsed: '', failure: message(e), failedSetting: null, preview: null }))
      .finally(() => {
        pressingRef.current = false
        setPressing(false)
      })
  }

  const cancel = () => {
    if (!run) return
    // The hub stops the real slicer (`POST /v1/slicer/jobs/{id}/cancel`), as the phone's Cancel does; the run is dropped.
    const id = run.run
    setRun(null)
    void api
      .modelPageCancel(id)
      .then((v) => setNote(v.line ?? 'Slicing stopped. Nothing was sent to the printer.'))
      .catch(() => setNote('Slicing stopped here. Nothing was sent to the printer.'))
  }

  const step = (s: Step) => setState((st) => goTo(st, s))
  const onEdits = useCallback((e: SettingEdits) => setState((s) => changeSettings(s, e)), [])
  const maxFit = fits?.printers.find((p) => p.printerId === state.printer_id)?.fits ?? null
  const roomFor = maxFit ?? (fits ? Math.max(0, ...fits.printers.map((p) => p.fits)) : null)
  const readAgo = readAt === null ? null : Math.round((Date.now() - readAt) / 1000)

  // ------------------------------------------------------------------------------------------- pieces

  const stepsBar = (
    <div className="steps" role="group" aria-label="Steps">
      {(['model', 'settings', 'preview'] as Step[]).map((s, i) => {
        const done = (s === 'model' && state.step !== 'model') || (s === 'settings' && state.step === 'preview')
        const label = ['Model', 'Settings', 'Preview'][i]
        return (
          <button
            key={s}
            className={done ? 'done' : ''}
            aria-current={state.step === s ? 'step' : undefined}
            disabled={s === 'preview' && !state.slice_job}
            onClick={() => step(s)}
            data-testid={`mp-step-${s}`}
          >
            {done ? `✓ ${label}` : `${i + 1}. ${label}`}
          </button>
        )
      })}
    </div>
  )

  const picture = (height: number) => (
    <div className="stage" style={{ height }} data-testid="mp-render">
      <Picture of={{ path }} large hint={null} onOpen={() => setViewing('model')} />
      <button className="btn sec sm stage-act" onClick={() => setViewing('model')} data-testid="mp-view-3d">
        View in 3D
      </button>
    </div>
  )

  const printerCard = (
    <div className="card" data-testid="mp-printer">
      <div className="printer-card">
        <div className="photo">{photo(card?.photo_key ?? null) && <img src={photo(card?.photo_key ?? null)!} alt="" />}</div>
        <div className="grow">
          <div className="micro">Printer</div>
          <div style={{ fontWeight: 600, fontSize: 17 }}>{loaded?.printerName ?? card?.name ?? 'Choose a printer'}</div>
          <div className="cap" style={{ fontSize: 13 }}>
            {loaded ? (loaded.canStartNow ? loaded.stateWord : (loaded.whyNotNow ?? loaded.stateWord)) : card?.state_label ?? 'Pick the printer it is for.'}
          </div>
        </div>
        <button className="btn sec sm" onClick={() => setPanel(panel === 'printers' ? null : 'printers')} data-testid="mp-printer-change">
          {state.printer_id ? 'Change' : 'Choose'}
        </button>
      </div>
      {(panel === 'printers' || !state.printer_id) && (
        <div style={{ marginTop: 12 }} role="list" aria-label="Printers">
          {printers.map((p) => {
            const f = inspected?.printers.find((x) => x.printerId === p.id) ?? null
            return (
              <button
                key={p.id}
                className="kv"
                role="listitem"
                style={{ width: '100%', background: p.id === state.printer_id ? 'var(--rd-tint)' : 'none', border: 0, borderRadius: 10, padding: '10px 8px', cursor: 'pointer', font: 'inherit', color: 'inherit' }}
                onClick={() => {
                  setState((s) => choosePrinter(s, p.id, f))
                  setPanel(null)
                }}
                data-testid={`mp-printer-${p.id}`}
              >
                <span>
                  {p.name}
                  <span className="cap" style={{ display: 'block' }}>
                    {f ? (f.fits ? p.state_label : (f.note ?? 'Cannot print this as it is.')) : p.state_label}
                  </span>
                </span>
                <span>{p.id === state.printer_id ? '✓' : '›'}</span>
              </button>
            )
          })}
          {printers.length === 0 && <div className="cap">No printers yet.</div>}
        </div>
      )}
      {fit && !fit.fits && fit.note && (
        <div className="cap" style={{ marginTop: 10, color: 'var(--rd-dangerink)' }} role="status">
          {fit.note}
        </div>
      )}
    </div>
  )

  // A clear mismatch (the hub's "different colour, worth a look" band) is warned on its row and the confirm says so, after a green
  // body printed on a white head (user.prep.colours-match-heads).
  const mismatched = rows.some((r) => r.head && clearlyDifferent(r.colour, r.head.colour))
  const coloursCard = state.printer_id && (
    <div className="card" data-testid="mp-colours">
      <div className="row" style={{ marginBottom: 4 }}>
        <div className="h3 grow">Colours</div>
        <span className="cap">
          {unasked
            ? ''
            : loaded
            ? `read from the ${loaded.shortName} ${readAgo !== null && readAgo < 8 ? 'just now' : readAgo !== null ? `${readAgo} s ago` : ''}`
            : (loadedProblem ?? 'reading…')}
        </span>
      </div>
      {(unasked && !state.one_colour && inspected?.onlyColour != null ? rows.filter((r) => r.number === inspected.onlyColour) : rows).map((r) => (
        <div className="colour-row" key={r.number} data-testid={`mp-colour-${r.number}`}>
          <Swatch hex={r.colour} />
          <div className="grow">
            <div style={{ fontWeight: 500, fontSize: 16 }}>{r.name}</div>
            <div className="cap" style={{ fontSize: 13 }}>Colour {r.number}</div>
          </div>
          {loaded && loaded.heads.length > 1 ? (
            <select
              aria-label={`${r.name} prints from`}
              className={r.head ? '' : 'unset'}
              value={r.head ? String(r.head.tool) : ''}
              onChange={(e) => setState((s) => setHead(s, r.number, Number(e.target.value)))}
              data-testid={`mp-head-${r.number}`}
            >
              {!r.head && <option value="">Choose a head</option>}
              {loaded.heads.map((h) => (
                <option key={h.tool} value={String(h.tool)}>
                  {h.text}
                </option>
              ))}
            </select>
          ) : r.head ? (
            <span className="head-pill">
              <Swatch hex={r.head.colour} size={20} /> {r.head.text}
            </span>
          ) : null}
          {r.head && clearlyDifferent(r.colour, r.head.colour) && (
            <div className="cap" role="alert" style={{ flexBasis: '100%', color: 'var(--rd-dangerink)', fontSize: 13 }} data-testid={`mp-mismatch-${r.number}`}>
              {r.name} would print in {r.head.colourName ?? 'the colour'} loaded on {r.head.label.toLowerCase()}: a different colour from the file's.
            </div>
          )}
        </div>
      ))}
      {loaded?.sentence && (
        <div className="cap" style={{ fontSize: 13, color: 'var(--dark-grey)', marginTop: 8 }} data-testid="mp-reported">
          {loaded.sentence} Matching follows what the printer reports, not the model’s colour order.
        </div>
      )}
      {fit?.basisSentence && rows.length > 1 && !state.one_colour && (
        // The hub's own words on how it matched (or that it cannot tell what is in a slot and kept the designer's order).
        <div className="cap" style={{ fontSize: 13, marginTop: 6 }} data-testid="mp-basis">
          {fit.basisSentence}
        </div>
      )}
      {fit?.oneColourOffered && (
        <label className="row cap" style={{ marginTop: 8, fontSize: 13 }}>
          <input type="checkbox" checked={state.one_colour} onChange={(e) => setState((s) => setOneColour(s, e.target.checked))} data-testid="mp-one-colour" />
          Print it in one colour
        </label>
      )}
      {unasked ? (
        <div className="cap" style={{ fontSize: 13, marginTop: 8 }} data-testid="mp-nothing-to-confirm">
          The {loaded?.shortName} doesn’t say what filament is loaded, so there is nothing to match.{' '}
          {state.filament_preset
            ? `It will be sliced for ${state.filament_preset.split(' @')[0]}. Load that before you print, in any colour.`
            : inspected?.material
              ? `It will be sliced for ${inspected.material}. Load that before you print, in any colour.`
              : 'Slice now, and load the filament before you print.'}
        </div>
      ) : confirmed ? (
        <div className="confirmed" data-testid="mp-confirmed">
          <span aria-hidden="true">✓</span>
          <span className="grow">You confirmed printer and colours at {clock(state.confirmed?.at ?? null)}</span>
          <button className="link" onClick={() => setState(unconfirm)} data-testid="mp-unconfirm">
            Change
          </button>
        </div>
      ) : (
        <div className="confirm-ask" data-testid="mp-confirm-ask">
          <span className="grow">
            {blocked ??
              (mismatched
                ? 'A colour would print from a head loaded with a different colour. Confirm only if that is what you want.'
                : 'Check the printer and which head each colour prints from.')}
          </span>
          <button
            className="btn sm"
            disabled={!!blocked || !loaded}
            onClick={() => loaded && setState((s) => confirm(s, loaded, new Date().toISOString()))}
            data-testid="mp-confirm"
          >
            {mismatched ? 'Use these colours anyway' : 'Confirm printer and colours'}
          </button>
        </div>
      )}
    </div>
  )

  const failure = failed && run && (
    <div className="needs bad" style={{ marginBottom: 12 }} role="alert" data-testid="mp-slice-failed">
      <div className="t">Slicing failed. Nothing was sent to the printer.</div>
      <div className="s selectable">{run.failure}</div>
      <div className="acts">
        {run.failedSetting && (
          <button className="btn wide" onClick={() => setSearch({ text: run.failedSetting!.search, n: Date.now() })} data-testid="mp-open-setting">
            Open that setting
          </button>
        )}
        <button
          className="btn sec wide"
          onClick={() => askAbout?.({ kind: 'file', path, name })}
          disabled={!askAbout}
          data-testid="mp-ask-chat"
        >
          Ask the chat
        </button>
      </div>
    </div>
  )

  // ------------------------------------------------------------------------------------------- the screen

  return (
    <div data-testid="model-page">
      <div className="top">
        <div className="crumb grow">
          <button onClick={onBack} data-testid="mp-back">
            Make
          </button>
          <span className="sep" aria-hidden="true">
            ›
          </span>
          <span className="ell">{name}</span>
        </div>
      </div>
      <div className="bar-row">
        {stepsBar}
        <div className="grow" />
        <span className="cap" data-testid="mp-caption">
          {one.caption}
        </span>
        {one.cancel && (
          <button className="btn sec" onClick={cancel} data-testid="mp-cancel">
            Cancel
          </button>
        )}
        {one.label && (
          <button className="btn big" disabled={!one.enabled} onClick={press} data-testid="mp-button">
            {one.label}
          </button>
        )}
      </div>
      {keptAt && state.step !== 'model' && (
        <div className="cap" style={{ margin: '-6px 0 10px' }} data-testid="mp-kept">
          Picked up where you left off at {clock(keptAt)}.
        </div>
      )}
      {note && (
        <div className="cap" role="status" style={{ margin: '-6px 0 10px' }}>
          {note}
        </div>
      )}
      {inspectProblem && !inspected && (
        <div className="needs bad" role="alert" style={{ marginBottom: 12 }}>
          <div className="t">Couldn't open this model</div>
          <div className="s selectable">{inspectProblem}</div>
          <div className="acts">
            <button className="btn" onClick={() => { setInspectProblem(null); api.modelPageInspect(path).then(setInspected).catch((e) => setInspectProblem(message(e))) }}>
              Try again
            </button>
            <button className="btn sec" disabled={!askAbout} onClick={() => askAbout?.({ kind: 'file', path, name })}>
              Ask the chat
            </button>
          </div>
        </div>
      )}

      {state.step === 'model' && (
        <div className="g2">
          {picture(610)}
          <div>
            <div className="sect" style={{ marginTop: 0 }}>Change the model</div>
            <div className="change">
              <button
                aria-pressed={panel === 'layflat'}
                disabled={!libModel}
                title={libModel ? 'Click the face that should sit on the bed' : 'Lay flat works on a model in your Library'}
                onClick={() => setPanel(panel === 'layflat' ? null : 'layflat')}
                data-testid="mp-lay-flat"
              >
                <IconLayFlat />
                Lay flat
              </button>
              <button aria-pressed={panel === 'size'} onClick={() => setPanel(panel === 'size' ? null : 'size')} disabled={!fits || fits.printers.length === 0} data-testid="mp-size">
                <IconRuler />
                Size
              </button>
              <button onClick={() => setState((s) => setCopies(s, s.copies + 1))} data-testid="mp-copies">
                <IconCopies />
                Copies
              </button>
              <button aria-pressed={state.fill} onClick={() => setState((s) => setCopies(s, s.copies, !s.fill))} data-testid="mp-fill">
                <IconGrid />
                Fill plate
              </button>
              <button onClick={onChangeModel} disabled={!onChangeModel} data-testid="mp-change-it">
                <IconPencil />
                Change it
              </button>
            </div>
            {panel === 'layflat' && libModel && (
              <div style={{ marginTop: 12 }}>
                <LayFlat
                  model={libModel}
                  onClose={() => setPanel(null)}
                  onDone={(saved) => {
                    setPanel(null)
                    if (saved.path) onOpenPage?.(saved.path, saved.name.replace(/\.(3mf|stl|step|stp|obj)$/i, ''))
                  }}
                />
              </div>
            )}
            {panel === 'size' && fits && (
              <div className="card" style={{ marginTop: 12 }}>
                <SizeTablePanel
                  path={path}
                  name={name}
                  printers={fits.printers}
                  onClose={() => setPanel(null)}
                  onFlow={(flow) => {
                    void api.makeClose(flow.session).catch(() => {})
                    onOpenPage?.(flow.path, flow.name)
                  }}
                />
              </div>
            )}
            <div className="card" style={{ marginTop: 12 }}>
              <div className="kv">
                <span>Size of one</span>
                <span>{inspected?.sizeText ?? '—'}</span>
              </div>
              <div className="kv">
                <span>Copies</span>
                <span className="stepper">
                  <button aria-label="One fewer" onClick={() => setState((s) => setCopies(s, s.copies - 1))} disabled={state.fill || state.copies <= 1}>
                    −
                  </button>
                  <span data-testid="mp-copies-text">
                    {state.fill ? 'Fill the plate' : `${state.copies} on the plate`}
                    {roomFor !== null && roomFor > 0 ? ` · room for ${roomFor}` : ''}
                  </span>
                  <button aria-label="One more" onClick={() => setState((s) => setCopies(s, s.copies + 1))} disabled={state.fill}>
                    +
                  </button>
                </span>
              </div>
              <div className="kv">
                <span>Colours</span>
                <span className="row" style={{ justifyContent: 'flex-end', flexWrap: 'wrap' }}>
                  {(inspected?.colours ?? []).map((c) => (
                    <span key={c.number} className="row" style={{ gap: 6 }}>
                      <Swatch hex={c.colour} size={18} />
                      {c.name}
                    </span>
                  ))}
                  {inspected && inspected.colours.length === 0 && 'One colour'}
                </span>
              </div>
              <div className="kv">
                <span>Fits</span>
                <span>{inspected?.fitsText ?? '—'}</span>
              </div>
            </div>
            {inspected?.designer && (
              <div className="card">
                <div className="h3">Worth knowing</div>
                <div className="cap" style={{ marginTop: 4, fontSize: 13, lineHeight: 1.5 }}>
                  Designed by {inspected.designer}.
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {state.step === 'settings' && (
        <div className="g2">
          <div>
            {failure}
            {picture(failed ? 300 : 330)}
            <div style={{ height: 12 }} />
            {printerCard}
            {coloursCard}
          </div>
          <div>
            <SettingsPane
              target={target}
              edits={state.settings}
              onEdits={onEdits}
              search={search}
              highlight={failed ? (run?.failedSetting?.key ?? null) : null}
              presetName={state.preset ?? presetLists.hubProcess}
              presets={{
                process: presetLists.process,
                filament: presetLists.filament,
                chosenProcess: state.preset ?? presetLists.hubProcess,
                chosenFilament: state.filament_preset ?? presetLists.hubFilament,
                hubProcess: presetLists.hubProcess,
                hubFilament: presetLists.hubFilament,
                onProcess: (n) => setState((s) => choosePreset(s, n === presetLists.hubProcess ? null : n)),
                onFilament: (n) => setState((s) => chooseFilamentPreset(s, n === presetLists.hubFilament ? null : n)),
              }}
            />
            <div className="card" style={{ marginTop: 12 }}>
              <div className="row">
                <div className="grow">
                  <div className="h3">Ask for a change</div>
                  <div className="cap" style={{ fontSize: 13 }}>“Make it stronger”, “faster”, “use less red”</div>
                </div>
                <button className="btn sm sec" disabled={!askAbout} onClick={() => askAbout?.({ kind: 'file', path, name })} data-testid="mp-ask">
                  Ask
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {state.step === 'preview' && (
        <div className="g2">
          <div>
            <div className="stage" style={{ height: 600 }} data-testid="mp-preview">
              {state.slice_job ? <Picture of={{ address: `/v1/queue/candidates/${state.slice_job}/picture` }} large hint={null} /> : null}
              <span className="stage-tag">The plate as sliced</span>
              {preview?.layers && (
                <button className="btn sec sm stage-act" onClick={() => setViewing('layers')} data-testid="mp-layers">
                  See the layers
                </button>
              )}
            </div>
          </div>
          <div>
            <div className="sect" style={{ marginTop: 0 }}>This slice</div>
            <div className="card">
              {preview ? (
                <div className="figures" data-testid="mp-figures">
                  {preview.figures.map((f) => (
                    <div className="f" key={f.label}>
                      <b>{f.value}</b>
                      <span>{f.label}</span>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="cap">Sliced {clock(state.sliced_at) ?? ''}. Slice again to see its numbers here.</div>
              )}
            </div>
            {preview && preview.checks.length > 0 && (
              <>
                <div className="sect">Checks</div>
                <div className="card" data-testid="mp-checks">
                  {preview.checks.map((c, i) => (
                    <div key={i} className={`check ${c.tone}`}>
                      <span className="mark" aria-hidden="true">
                        {c.tone === 'good' ? '✓' : '!'}
                      </span>
                      <div>
                        <div style={{ fontWeight: 500 }}>{c.text}</div>
                        {c.sub && <div className="su">{c.sub}</div>}
                      </div>
                    </div>
                  ))}
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {viewing === 'model' && <ViewerSheet source={{ kind: 'path', path, name }} printerId={state.printer_id} onClose={() => setViewing(null)} />}
      {viewing === 'layers' && preview?.layers && <ViewerSheet source={preview.layers} printerId={state.printer_id} onClose={() => setViewing(null)} />}
      {sheet && preview && loaded && (
        <PrintSheet
          name={name}
          copies={state.fill ? null : state.copies}
          preview={preview}
          loaded={loaded}
          colours={rows}
          onClose={() => setSheet(false)}
          onDifferentPrinter={() => {
            setSheet(false)
            setState((s) => ({ ...unconfirm(s), step: 'settings' }))
            setPanel('printers')
          }}
          onOpenJobs={onOpenJobs}
          onSent={(words) => {
            setSheet(false)
            setNote(words)
          }}
        />
      )}
      {sheet && (!preview || !loaded) && (
        <div className="rdm-scrim" onClick={() => setSheet(false)}>
          <div className="rdm">
            <div className="dialog" role="dialog" aria-label="Print" onClick={(e) => e.stopPropagation()}>
              <div className="h3">Slice again first</div>
              <div className="cap" style={{ fontSize: 13, marginTop: 6 }}>
                This slice was made earlier and its numbers are not on this computer. Slice it again to print it from here.
              </div>
              <button className="btn" style={{ marginTop: 14 }} onClick={() => { setSheet(false); setState((s) => ({ ...s, slice_job: null, sliced_at: null, step: 'settings' })) }}>
                Back to Settings
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
