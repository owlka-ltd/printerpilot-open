// THE PRINTER PAGE (mac-02, mac-04): four fixed sections in the phone's order and words, Now and Control side by side,
// then Filament and More side by side, with a jump bar at the top. The hub's action cards for this printer sit at the
// top of Now, with the same buttons they have everywhere else.
import { useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { api, type KeptPrint, type ModelChoice, type PrinterDetail as Detail } from '../api'
import { AskAbout } from '../askAbout'
import { CameraScreen, type CameraOpenAt } from '../Cameras'
import { IssuesSheet, issuesLabel } from '../Hero'
import { usePanelPrinter } from '../PrinterPanels'
import { layersSource, liveLayersLine, useKeptLayers } from '../liveLayers'
import { Picture } from '../Picture'
import { ViewerSheet } from '../Viewer'
import type { ViewerSource } from '../api'
import { CardActions, type HomeNav, type Section } from './CardActions'
import ControlSection from './ControlSection'
import FilamentSection from './FilamentSection'
import { clock, greyed, printerFresh } from './freshness'
import { useHomeStore } from './homeStore'
import { Icon } from './icons'
import { openCards } from './layout'
import MoreSection from './MoreSection'
import { CameraBox, FinishLine, FreshLine, leftWords, Render, StatePill, Timeline, useTimeline, type PillTone } from './Pieces'
import { usePress } from './Press'
import { DoneWords, PlateCleared } from './PlateCleared'
import { finishFigures, finishShown, nextPauseLine, progressFigure, reasonNotRepeated, WORKING_IT_OUT } from './truth'
import type { HomeData } from './PrintersHome'
import './home.css'

const DETAIL_MS = 5000
/** The rows below the top sections are shown once the Control section's shape is known, or after this long whatever happens,
 *  so a hub that never answers can never hide Files, Settings or Remove. */
export const LOWER_FALLBACK_MS = 4000
const SECTIONS: { id: Section; label: string }[] = [
  { id: 'now', label: 'Now' },
  { id: 'control', label: 'Control' },
  { id: 'filament', label: 'Filament' },
  { id: 'more', label: 'More' },
]

function useDetail(printerId: string) {
  const [d, setD] = useState<Detail | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [n, setN] = useState(0)
  useEffect(() => {
    let live = true
    const tick = () =>
      api
        .printerDetail(printerId)
        .then((x) => {
          if (!live) return
          setD(x)
          setProblem(null)
        })
        .catch((e) => live && setProblem(String(e)))
    void tick()
    const t = setInterval(tick, DETAIL_MS)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [printerId, n])
  return { d, problem, reload: () => setN((x) => x + 1) }
}

function SectionHead({ children }: { children: ReactNode }) {
  return <div className="rd-sect" style={{ marginTop: 0 }}>{children}</div>
}

export default function PrinterPage({
  printerId,
  section,
  openSkip,
  openSettings,
  bell,
  data,
  now,
  onBack,
  onOpenModel,
  onOpenKept,
  onOpenLibrary,
  onOpenMake,
  onOpenSettings,
}: {
  printerId: string
  section?: Section
  openSkip?: boolean
  openSettings?: boolean
  bell: ReactNode
  data: HomeData
  now: number
  onBack: () => void
  onOpenModel: (m: ModelChoice, scale?: number | null) => void
  onOpenKept?: (k: KeptPrint) => void
  onOpenLibrary?: () => void
  onOpenMake: () => void
  onOpenSettings: () => void
}) {
  useHomeStore()
  const askAbout = useContext(AskAbout)
  const { d, problem, reload } = useDetail(printerId)
  const info = usePanelPrinter(printerId)
  const o = data.overview
  const ov = o?.printers.find((p) => p.id === printerId)
  const card = data.cards.find((c) => c.id === printerId) ?? null
  const stateKey = card?.state_key ?? info?.expectState ?? ''
  const fresh = o ? printerFresh(ov?.heardAt ?? card?.heard_at ?? null, o, now) : null
  const stale = greyed(fresh)
  const cards = openCards(ov, stateKey)
  const press = usePress(printerId, stateKey, () => {
    data.refresh()
    reload()
  })
  const t = useTimeline(printerId, !!card?.camera)
  const [current, setCurrent] = useState<Section>(section ?? 'now')
  // The camera screen: closed (null), live (true), or opened at the first problem / an issue's moment (review gap 8).
  const [camera, setCamera] = useState<boolean | { at: CameraOpenAt }>(false)
  const [issues, setIssues] = useState(false)
  const [layers, setLayers] = useState<{ source: ViewerSource; printerId: string | null } | null>(null)
  // LIVE LAYERS (review gap 4): the G-code the hub keeps of this print, opened on the layer printing now.
  const kept = useKeptLayers(printerId, card?.job_title ?? null, card?.started_at ?? null, !!card?.running)
  const refs = {
    now: useRef<HTMLDivElement | null>(null),
    control: useRef<HTMLDivElement | null>(null),
    filament: useRef<HTMLDivElement | null>(null),
    more: useRef<HTMLDivElement | null>(null),
  }
  const body = useRef<HTMLDivElement | null>(null)
  // NOTHING MOVES UNDER HIS POINTER. The Control section fills in from reads that answer after the page is drawn (66 -> 312 ->
  // 403 px), and the Filament and More rows sit under it: drawn at once, they were pushed down 87 px (up to 845 px on an idle
  // printer), so a click aimed at "Files on this printer" hit the page. They are now held, invisible but laid out, until Control
  // has its shape (or LOWER_FALLBACK_MS passes), and appear where they stay.
  const [settledFor, setSettledFor] = useState<string | null>(null)
  const onControlSettled = useCallback(() => setSettledFor(printerId), [printerId])
  useEffect(() => {
    const t = setTimeout(() => setSettledFor(printerId), LOWER_FALLBACK_MS)
    return () => clearTimeout(t)
  }, [printerId])
  const lowerShown = settledFor === printerId
  // A jump to Filament or More waits for those rows to be shown (and so in their final place).
  const jumpReady = !(section === 'filament' || section === 'more') || lowerShown
  /** Scrolls the page so the section sits just under the jump bar (which stays put). */
  const jump = (s: Section) => {
    setCurrent(s)
    const el = refs[s].current
    const box = body.current
    if (!el || !box) return
    const top = el.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop - 64
    if (typeof box.scrollTo === 'function') box.scrollTo({ top: Math.max(0, top) })
    else box.scrollTop = Math.max(0, top)
  }
  useEffect(() => {
    if (section && section !== 'now' && jumpReady) {
      const t = setTimeout(() => jump(section), 80)
      return () => clearTimeout(t)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [section, jumpReady])

  const openTile = useHeldWhileOpen(!!camera, card?.camera ?? null)
  const nav: HomeNav = {
    openPrinter: (_id, s) => s && jump(s),
    openCamera: () => card?.camera && setCamera(true),
    openSettings: onOpenSettings,
  }
  if (camera && openTile)
    return <CameraScreen tile={openTile} openAt={typeof camera === 'object' ? camera.at : undefined} onClose={() => setCamera(false)} />

  const name = d?.name ?? card?.name ?? ov?.name ?? printerId
  const running = !!card?.running
  // A recorder / camera fault is info: it sits under the print and does not change what the printer says about itself.
  const lead = cards.find((c) => !(running && c.severity === 'info')) ?? null
  const pill: { tone: PillTone; text: string } = stale
    ? { tone: 'grey', text: fresh?.fresh === 'stale' ? 'Not connecting' : fresh!.words }
    : lead && running && stateKey !== 'paused'
      ? { tone: lead.severity === 'fault' || lead.severity === 'lost' ? 'bad' : 'warn', text: 'Check needed' }
      : lead
      ? { tone: lead.severity === 'fault' || lead.severity === 'lost' ? 'bad' : 'warn', text: lead.severity === 'check' ? 'Check needed' : stateKey === 'paused' ? 'Paused' : 'Needs you' }
      : card?.group === 'offline'
        ? { tone: 'grey', text: 'Off' }
        : card?.done
          ? { tone: 'ok', text: 'Done' }
        : running
          ? { tone: 'ok', text: stateKey === 'paused' ? 'Paused' : 'On track' }
          : { tone: 'ok', text: card?.state_label ?? d?.stateLabel ?? 'Ready' }
  const runoutPause = stateKey === 'paused' && cards.some((c) => c.kind === 'paused_runout')
  const fin = finishFigures(card)
  const left = fin.unknown ? null : leftWords(fin.etaAt, now)
  // The hub's cards about this printer. While it prints or is paused they are STRIPS under the print (never in place of it); a printer
  // that is not running has them lead, as before. A card with no button this app can carry out draws its body prominently.
  const nowCards =
    cards.length === 0 && card?.done ? null : cards.length === 0 ? (
      <div className="rd-card rd-row" style={{ background: 'var(--rd-okwash)', padding: '12px 18px' }} data-testid="nothing-needs-you">
        <span style={{ width: 34, height: 34, borderRadius: '50%', background: 'var(--rd-ok)', color: '#fff', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
          <Icon name="check" size={17} strokeWidth={3} />
        </span>
        <span style={{ fontSize: 16 }}>Nothing needs you on this printer</span>
      </div>
    ) : (
      cards.map((c) => (
        <div key={c.id} className={`rd-need ${c.severity === 'fault' || c.severity === 'lost' ? 'bad' : c.severity === 'info' ? 'info' : ''}`} style={{ marginTop: running ? 14 : 0, marginBottom: running ? 0 : 12, padding: 16 }} data-testid="now-card" data-printer-only={c.printerOnly ? '1' : '0'}>
          <div style={{ fontWeight: 700, fontSize: 16 }}>{c.title}</div>
          {c.body && <div className="rd-s selectable" style={c.printerOnly ? { fontSize: 15, fontWeight: 600 } : undefined}>{c.body}</div>}
          {!c.printerOnly && <CardActions
              card={c}
              stateKey={stateKey}
              nav={nav}
              press={press}
              printer={card}
              // The print's own Pause / Resume / Stop are pinned in Control, and "Check before resuming" leads there when it paused cold.
              except={running ? ['pause', 'resume', 'stop', ...(card?.paused_cold ? ['plan_resume'] : [])] : undefined}
              onChanged={data.refresh}
            />}
        </div>
      ))
    )

  const openLayers = () => {
    if (kept?.state === 'kept') setLayers({ source: layersSource(kept), printerId })
  }

  return (
    <div className="rd rd-main" data-testid="printer-page">
      <div className="rd-top">
        <div className="rd-tt">
          <button className="rd-crumb" onClick={onBack} data-testid="back-to-printers">
            Printers
          </button>
          <span style={{ color: 'var(--muted)', display: 'flex' }}>
            <Icon name="chevron" size={18} />
          </span>
          <span>{name}</span>
        </div>
        <StatePill {...pill} />
        <FreshLine f={fresh} />
        <div style={{ flex: 1 }} />
        {askAbout && (
          <button className="rd-btn sm sec" onClick={() => askAbout({ kind: 'printer', name })}>
            Ask about this printer
          </button>
        )}
        {bell}
      </div>
      <div className="rd-body" ref={body}>
        <div className="rd-sectabs rd-sticky" role="tablist" aria-label="Sections">
          {SECTIONS.map((s) => (
            <button key={s.id} role="tab" aria-current={current === s.id} onClick={() => jump(s.id)} data-testid={`jump-${s.id}`}>
              {s.label}
            </button>
          ))}
        </div>
        {problem && !d && (
          <div className="rd-notice bad selectable" style={{ marginTop: 12 }}>
            {problem}{' '}
            <button className="rd-btn sm sec" onClick={reload}>
              Try again
            </button>
          </div>
        )}
        <div style={{ display: 'grid', gridTemplateColumns: '1.25fr 0.8fr', gap: 22, marginTop: 18, alignItems: 'start' }}>
          <div ref={refs.now} data-testid="section-now">
            <SectionHead>Now</SectionHead>
            {!running && nowCards}
            <div className={`rd-card ${stale ? 'rd-stale' : ''}`} style={{ marginTop: 14, padding: 18 }}>
              {running && card ? (
                <>
                  <div className="rd-row" style={{ alignItems: 'stretch', gap: 12 }}>
                    <Render printerId={printerId} file={card.job_title} w="35%" h={290} onOpenModel={onOpenModel} onOpenKept={onOpenKept} onOpenLibrary={onOpenLibrary} />
                    <div className="rd-grow">
                      <CameraBox tile={card.camera} h={290} stale={stale} heardMs={fresh?.heardMs ?? null} scrubFrame={t.scrub} noCamera={card.no_camera_text} onOpen={() => setCamera(true)} />
                    </div>
                  </div>
                  <div className="rd-h3" style={{ fontSize: 18, marginTop: 14 }}>{card.print_name}</div>
                  <div className="rd-cap" style={{ fontSize: 13 }}>{d?.line ?? card.line}</div>
                  {card.material_line && <div className="rd-cap" style={{ fontSize: 13 }} data-testid="material-line">{card.material_line}</div>}
                  <div className="rd-row" style={{ marginTop: 14, justifyContent: 'space-between' }}>
                    <div className="rd-stat" data-testid="progress-stat">
                      <b style={progressFigure(card).stage ? { fontSize: 18 } : undefined}>{progressFigure(card).big}</b>
                      <span>{stale ? `at ${clock(fresh?.heardMs ?? null)}` : progressFigure(card).stage ? 'now' : 'done'}</span>
                    </div>
                    {card.layer_text && (
                      <div className="rd-stat">
                        <b>{card.layer_text.replace(/^Layer\s+/, '').replace(' of ', ' / ')}</b>
                        <span>layer</span>
                      </div>
                    )}
                    {left && (
                      <div className="rd-stat">
                        <b>{left}</b>
                        <span>{stale ? `left at ${clock(fresh?.heardMs ?? null)}` : 'left'}</span>
                      </div>
                    )}
                    {fin.unknown && (
                      <div className="rd-stat" style={{ alignItems: 'flex-end' }} data-testid="finish-unknown">
                        <b style={{ fontSize: 18 }}>{WORKING_IT_OUT}</b>
                        <span>finish time</span>
                      </div>
                    )}
                    {fin.etaAt && !finishShown(fin.etaAt, now, stale).line && (
                      <div className="rd-stat" style={{ alignItems: 'flex-end' }}>
                        <b>{finishShown(fin.etaAt, now, stale).words}</b>
                        <span>{stale ? 'if still going' : 'finishes'}</span>
                      </div>
                    )}
                  </div>
                  <FinishLine etaAt={fin.etaAt} now={now} stale={stale} />
                  {(card.paused_line || nextPauseLine(card.next_pause, now)) && (
                    <div className="rd-cap" style={{ marginTop: 8, fontSize: 13 }}>
                      {card.paused_line && <div data-testid="paused-line">{card.paused_line}</div>}
                      {card.paused_line && reasonNotRepeated(card.paused_reason, cards.flatMap((k) => [k.title, k.body])) && <div data-testid="paused-reason">{reasonNotRepeated(card.paused_reason, cards.flatMap((k) => [k.title, k.body]))}</div>}
                      {stateKey === 'printing' && nextPauseLine(card.next_pause, now) && <div data-testid="next-pause-line">{nextPauseLine(card.next_pause, now)}</div>}
                    </div>
                  )}
                  <div className="rd-row" style={{ margin: '16px 0 0', justifyContent: 'space-between' }}>
                    <div className="rd-sect" style={{ margin: 0 }}>Timeline{t.tl ? ' · drag to rewind the camera' : ''}</div>
                    {t.flags.length > 0 && card.camera && (
                      <button className="rd-btn sm sec" onClick={() => setIssues(true)} data-testid="open-issues">
                        {issuesLabel(t.flags)}
                      </button>
                    )}
                  </div>
                  <Timeline percent={card.percent} t={t} paused={stateKey === 'paused'} reserve={!!card.camera} />
                  <div className="rd-row rd-cap" style={{ fontSize: 13, marginTop: 4 }} data-testid="timeline-ends">
                    <span>{card.started_at ? clock(Date.parse(card.started_at)) : ''}</span>
                    <span className="rd-grow" style={{ textAlign: 'center', color: 'var(--rd-warntext)' }}>
                      {t.scrub
                        ? t.scrub.words
                        : t.flags
                            .filter((f) => f.kind !== 'state')
                            .slice(-1)
                            .map((f) => (
                              // The newest issue opens the camera at its moment, like a row of the issues list.
                              <button key={f.atMs} className="linklike" style={{ color: 'inherit', font: 'inherit' }} onClick={() => card.camera && setCamera({ at: f.atMs })} data-testid="timeline-flag">
                                ⚑ {f.timeText} {f.text}
                              </button>
                            ))}
                    </span>
                    <span>{fin.etaAt ? finishShown(fin.etaAt, now, stale).words : ''}</span>
                  </div>
                </>
              ) : card?.done ? (
                <div data-testid="printer-done">
                  <div className="rd-h3">Done, take it off</div>
                  <DoneWords line={card.done_line} />
                  <div className="rd-acts">
                    <PlateCleared printerId={printerId} onChanged={() => { data.refresh(); reload() }} small={false} />
                  </div>
                </div>
              ) : (
                <div data-testid="nothing-printing">
                  <div className="rd-h3">Nothing printing</div>
                  <div className="rd-cap" style={{ marginTop: 4 }}>{d?.line ?? card?.line ?? ''}</div>
                  <div className="rd-acts">
                    <button className="rd-btn" onClick={onOpenMake}>
                      Print something
                    </button>
                  </div>
                </div>
              )}
            </div>
            {running && nowCards}
            {running && kept?.state !== 'none' && (
              <div className="rd-card rd-row" style={{ marginTop: 14, gap: 14 }} data-testid="live-layers-row">
                {/* The hub's job picture: the model, or the G-code drawn solid in the filament colour. Never a rainbow. */}
                <div className="rd-pic rd-render" style={{ width: 104, height: 80 }} data-testid="live-layers-picture">
                  <Picture of={{ printerJob: printerId }} kind="gcode" opensItself />
                </div>
                <div className="rd-grow">
                  <div className="rd-h3">Live layers</div>
                  <div className="rd-cap" style={{ fontSize: 13 }} data-testid="live-layers-line">{liveLayersLine(kept, card?.layer_text ?? null)}</div>
                </div>
                {kept?.state === 'kept' ? (
                  <button className="rd-btn sm sec" onClick={openLayers} data-testid="open-layers">
                    Open
                  </button>
                ) : (
                  <span className="spinner" data-testid="live-layers-coming" />
                )}
              </div>
            )}
          </div>
          <div ref={refs.control}>
            <SectionHead>Control</SectionHead>
            <div style={{ marginTop: 12 }} />
            <ControlSection
              printerId={printerId}
              card={card}
              press={press}
              openSkip={openSkip}
              onChanged={() => {
                data.refresh()
                reload()
              }}
              onOpenCamera={() => setCamera(true)}
              watchOnly={!!info?.watchOnly}
              onSettled={onControlSettled}
            />
          </div>
        </div>
        <div
          style={{ display: 'grid', gridTemplateColumns: '1fr 1.03fr', gap: 22, marginTop: 26, alignItems: 'start', visibility: lowerShown ? undefined : 'hidden' }}
          aria-hidden={lowerShown ? undefined : true}
          data-testid="printer-page-lower"
          data-shown={lowerShown ? 'true' : 'false'}
        >
          <div ref={refs.filament}>
            <SectionHead>Filament</SectionHead>
            <FilamentSection printerId={printerId} card={card} stateKey={stateKey} materials={d?.materials ?? []} palette={d?.colourPalette ?? []} ams={d?.ams} expectState={stateKey} runoutPause={runoutPause} />
          </div>
          <div ref={refs.more}>
            <SectionHead>More</SectionHead>
            <MoreSection printerId={printerId} d={d} info={info} stateKey={stateKey} openSettings={openSettings} onRemoved={onBack} onChanged={reload} />
          </div>
        </div>
      </div>
      {issues &&
        createPortal(
          <IssuesSheet
            flags={t.flags}
            name={`${name}: issues`}
            onClose={() => setIssues(false)}
            onOpenAt={(at) => {
              setIssues(false)
              setCamera({ at })
            }}
          />,
          document.body,
        )}
      {layers &&
        createPortal(
          <ViewerSheet source={layers.source} printerId={layers.printerId} live={card?.job_title ? { printerId, file: card.job_title } : null} firstScheme="filament" onClose={() => setLayers(null)} />,
          document.body,
        )}
    </div>
  )
}

/** The value to show while a screen is open: the latest one, or, if a refresh briefly has none, the last one seen since it
 * opened. An open camera screen was torn down and rebuilt when one Printers read lacked this printer's card, which reset
 * its zoom to 1x under the pointer (Mac sweep: "Zoom in left the camera at 1x"). Closed: nothing held. */
export function useHeldWhileOpen<T>(open: boolean, value: T | null): T | null {
  const held = useRef<T | null>(null)
  if (!open) held.current = null
  else if (value != null) held.current = value
  return open ? held.current : null
}
