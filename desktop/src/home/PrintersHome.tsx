// PRINTERS, THE MAC HOME (mac-01, mac-13). One line answers "is my print OK?" (the hub's words; this app counts how
// old the news is, every second), then every printer exactly once: the one that needs you in the big left slot (worst
// first), else the one printing; PRINTING / READY / Up next on the right. A problem is drawn as its card, with the
// hub's buttons. Stale news greys its own card and says "at 21:41"; buttons still work and end as Done / Refused /
// Can't tell. When the hub cannot be reached: "Can't reach your Mac. Showing 21:38."
import { PrinterOrderNotice, ReorderTile } from '../PrinterReorder'
import { applyOrder, usePrinterOrder } from '../printerOrder'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import AddPrinter from '../AddPrinter'
import { CameraScreen } from '../Cameras'
import { NoticePicture } from '../NoticePicture'
import { api, distinctPrinters, type CameraTile, type KeptPrint, type ModelChoice, type NextUp, type PrinterCard } from '../api'
import { CardActions, type HomeNav, type Section } from './CardActions'
import { clock, greyed, LIMIT_S, printerFresh, shownVerdict, type PrinterFresh } from './freshness'
import { homeApi, type HubCard, type Overview, type OverviewPrinter } from './homeApi'
import { useHomeStore } from './homeStore'
import { Icon } from './icons'
import { layoutHome, openCards } from './layout'
import { FailureAlert } from './FailureAlert'
import { CameraBox, FinishLine, Photo, Render, StatePill, Timeline, leftWords, useTimeline, type PillTone } from './Pieces'
import { PressEnding, usePress } from './Press'
import { PrintButtons } from './PrintButtons'
import { DoneWords, PlateCleared } from './PlateCleared'
import { captionOf, finishFigures, finishShown, nextPauseLine, progressFigure, reasonNotRepeated, WORKING_IT_OUT } from './truth'
import PrinterPage from './PrinterPage'
import './home.css'

export const POLL_MS = 5000
const NEXT_UP_MS = 15000

/** Ticks once a second so a printer goes "not connecting" by itself. */
export function useNow(every = 1000): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), every)
    return () => clearInterval(t)
  }, [every])
  return now
}

export interface HomeData {
  overview: Overview | null
  cards: PrinterCard[]
  failing: boolean
  lastOkMs: number | null
  loaded: boolean
  /** Every printer id in the hub's order, as last read. */
  order: string[]
  refresh: () => void
}

/**
 * The two reads the home screen and the printer page draw from, every 5 s. The last good answer stays on screen.
 *
 * A HUB THAT TAKES THE QUESTION AND NEVER ANSWERS (it froze) is unreachable too, 20 s after the first question
 * it left unanswered. Before, only a question that FAILED said so: the app gives up on one after 15 s on the home network but
 * 40 s through the relay (`hub.rs`), and the line said "Updating…" meanwhile. Only an answer ends the wait: Try again asks again but does not restart it. Nothing is cancelled. Looks far apart mean this computer was
 * asleep, which says nothing about the hub, so the wait then starts again.
 */
export function useHomeData(): HomeData {
  const [overview, setOverview] = useState<Overview | null>(null)
  const [cards, setCards] = useState<PrinterCard[]>([])
  const [order, setOrder] = useState<string[]>([])
  const [failing, setFailing] = useState(false)
  const [lastOkMs, setLastOkMs] = useState<number | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [n, setN] = useState(0)
  const unanswered = useRef<{ since: number; lastLook: number } | null>(null)
  useEffect(() => {
    let live = true
    const tick = async () => {
      const at = Date.now()
      const w = unanswered.current
      if (w && at - w.lastLook <= 2 * POLL_MS) {
        w.lastLook = at
        if (at - w.since >= LIMIT_S * 1000) {
          setFailing(true)
          setLoaded(true) // never answered since this window opened: say so instead of asking for ever
        }
      } else unanswered.current = { since: at, lastLook: at }
      const [o, c] = await Promise.allSettled([homeApi.overview(), api.printersScreen()])
      if (!live) return
      if (o.status === 'fulfilled') setOverview(o.value)
      if (c.status === 'fulfilled') {
        setCards(distinctPrinters(c.value.cards))
        setOrder(c.value.order ?? [])
      }
      const ok = o.status === 'fulfilled' || c.status === 'fulfilled'
      setFailing(!ok)
      if (ok) {
        unanswered.current = null
        setLastOkMs(Date.now())
      }
      setLoaded(true)
    }
    void tick()
    const t = setInterval(tick, POLL_MS)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [n])
  const refresh = useCallback(() => setN((x) => x + 1), [])
  const shown = useMemo(() => overview && { ...overview, failing }, [overview, failing])
  return { overview: shown, cards, failing, lastOkMs, loaded, order, refresh }
}

const EMPTY_OVERVIEW: Overview = {
  at: null,
  skewMs: 0,
  thresholds: { amberS: 20, staleS: 20, lostS: 120 },
  verdict: { tone: 'unknown', headline: 'Asking your hub…', detail: null, firstPrinter: null },
  printers: [],
  cards: [],
}

function Verdict({ o, now, data, onOpen }: { o: Overview; now: number; data: HomeData; onOpen: (id: string) => void }) {
  const v = shownVerdict(o, now, { failing: data.failing, lastOkMs: data.lastOkMs })
  const icon = v.tone === 'fine' || v.tone === 'empty' ? 'check' : v.tone === 'needs' ? 'warn' : 'info'
  return (
    <button className={`rd-verdict ${v.tone}`} onClick={() => v.firstPrinter && onOpen(v.firstPrinter)} data-testid="verdict" data-tone={v.tone}>
      <div className="rd-vi">
        <Icon name={icon} size={20} />
      </div>
      <div className="rd-grow">
        <div className="rd-vt" data-testid="verdict-headline">
          {v.headline}
        </div>
        <div className="rd-row" style={{ marginTop: 3 }}>
          {v.detail && (
            <span className="rd-cap rd-vd" data-testid="verdict-detail">
              {v.detail}
            </span>
          )}
          {v.fresh && v.tone !== 'offline' && (
            <span style={{ marginLeft: 'auto' }}>
              <span className={`rd-fresh ${v.fresh.fresh}`} data-testid="verdict-fresh">
                <i />
                {v.fresh.words}
              </span>
            </span>
          )}
        </div>
        {v.tone === 'offline' && (
          <div className="rd-acts" onClick={(e) => e.stopPropagation()}>
            <span className="rd-btn sm" role="button" tabIndex={0} onClick={data.refresh}>
              Try again
            </span>
          </div>
        )}
      </div>
    </button>
  )
}

export function pillFor(p: OverviewPrinter | undefined, c: PrinterCard | undefined, f: PrinterFresh, card: HubCard | null): { tone: PillTone; text: string } {
  if (greyed(f)) return { tone: 'grey', text: f.words }
  // A recorder / camera fault is info: it sits under the print and never changes what the printer says about itself.
  if (card?.severity === 'info' && c?.running) card = null
  if (card && c?.running && c.state_key !== 'paused') {
    // A problem sits BESIDE the print, never in place of it: the print is drawn in full and the card is a strip under it.
    const fault = card.severity === 'fault' || card.severity === 'lost'
    return { tone: fault ? 'bad' : 'warn', text: card.pill ?? 'Check needed' }
  }
  if (card) {
    // The hub's own words when it has them: a printer it restarted for you reads "Restarted for you · bed held at 65°C",
    // never "Stopped · needs you". Amber: it needs a look, but it is safe.
    if (card.pill) return { tone: 'warn', text: card.pill }
    if (card.severity === 'check') return { tone: 'warn', text: 'Check needed' }
    const fault = card.severity === 'fault' || card.severity === 'lost'
    const word = c?.state_key === 'paused' ? 'Paused' : c?.state_key === 'error' ? 'Stopped' : fault ? 'Stopped' : c?.state_label ?? 'Needs you'
    return { tone: fault ? 'bad' : 'warn', text: `${word} · needs you` }
  }
  if (p?.group === 'off' || c?.group === 'offline') return { tone: 'grey', text: 'Off' }
  if (c?.running) return { tone: 'ok', text: c.state_key === 'paused' ? 'Paused' : 'On track' }
  return { tone: 'ok', text: c?.state_label ?? 'Ready' }
}

interface Ctx {
  o: Overview
  now: number
  data: HomeData
  nav: HomeNav
  onOpenModel: (m: ModelChoice, scale?: number | null) => void
  onOpenKept?: (k: KeptPrint) => void
  onOpenMake: () => void
  onOpenLibrary?: () => void
}

function useRow(ctx: Ctx, id: string) {
  const p = ctx.o.printers.find((x) => x.id === id)
  const c = ctx.data.cards.find((x) => x.id === id)
  const f = printerFresh(p?.heardAt ?? c?.heard_at ?? null, ctx.o, ctx.now)
  const cards = openCards(p, c?.state_key)
  return { p, c, f, cards, name: p?.name ?? c?.name ?? id, stale: greyed(f) }
}

/** "at 21:41" under a number whose news is stale; the ordinary label otherwise. */
const under = (stale: boolean, f: PrinterFresh, plain: string) => (stale ? `${plain === 'left' ? 'left ' : ''}at ${clock(f.heardMs)}` : plain)

/** A card about a printer that is PRINTING or PAUSED, drawn as a strip under the print (never in place of it). The buttons are
 *  the ones that work on this printer; a card with none (the real way out is on the printer or in Bambu Handy) says so in its
 *  body, drawn prominently. */
export function Strip({ card, c, nav, onChanged, press }: { card: HubCard; c: PrinterCard | undefined; nav: HomeNav; onChanged: () => void; press?: ReturnType<typeof usePress> }) {
  const fault = card.severity === 'fault' || card.severity === 'lost'
  return (
    <div className={`rd-notice ${fault ? 'bad' : card.severity === 'info' ? 'plain' : 'warn'}`} style={{ marginTop: 12 }} data-testid={`strip-${card.id}`} data-printer-only={card.printerOnly ? '1' : '0'}>
      <div style={{ fontWeight: 700 }}>{card.title}</div>
      {card.body && (
        <div className="rd-s selectable" style={card.printerOnly ? { fontSize: 15, fontWeight: 600, marginTop: 4 } : undefined} data-testid="strip-body">
          {card.body}
        </div>
      )}
      {card.pictureUrl && <div style={{ marginTop: 6 }}><NoticePicture address={card.pictureUrl} label={card.title} /></div>}
      {!card.printerOnly && (
        <CardActions
          card={card}
          stateKey={c?.state_key}
          nav={nav}
          press={press}
          printer={c}
          small
          // The print's own Pause / Resume / Stop sit above it already (and "Check before resuming" when it paused cold).
          except={c?.running ? ['pause', 'resume', 'stop', ...(c.paused_cold ? ['plan_resume'] : [])] : undefined}
          onChanged={onChanged}
        />
      )}
    </div>
  )
}

/** The big number of a running print: the stage while it has not really started, else the percent. */
function ProgressStat({ c, stale, f }: { c: PrinterCard; stale: boolean; f: PrinterFresh }) {
  const g = progressFigure(c)
  return (
    <div className="rd-stat" data-testid="progress-stat">
      <b style={g.stage ? { fontSize: 18 } : undefined}>{g.big}</b>
      <span>{stale ? under(true, f, '') : g.stage ? (c.layer_text ?? 'starting').replace(/^Layer/, 'layer') : (c.layer_text ?? 'done').replace(/^Layer/, 'layer')}</span>
    </div>
  )
}

/** "Paused 3 h · nozzle cold, bed off" and the next planned pause: one caption line each, under the figures. */
function TruthLines({ c, now, cards }: { c: PrinterCard; now: number; cards: HubCard[] }) {
  const next = c.state_key === 'printing' ? nextPauseLine(c.next_pause, now) : null
  const reason = reasonNotRepeated(c.paused_reason, cards.flatMap((k) => [k.title, k.body]))
  if (!c.paused_line && !next) return null
  return (
    <div className="rd-cap" style={{ marginTop: 8, fontSize: 13 }}>
      {c.paused_line && <div data-testid="paused-line">{c.paused_line}</div>}
      {c.paused_line && reason && <div data-testid="paused-reason">{reason}</div>}
      {next && <div data-testid="next-pause-line">{next}</div>}
    </div>
  )
}

/** The big left slot: the printer that needs you, drawn as its card (or the printing one when nothing needs you). */
/** One click from a running print to its Control section (speed, temperatures, fans, light, skip an object). */
function ControlsButton({ ctx, id }: { ctx: Ctx; id: string }) {
  return (
    <button className="rd-btn sm sec" style={{ marginTop: 10 }} onClick={() => ctx.nav.openPrinter(id, 'control')} data-testid={`${id}-controls-button`}>
      Controls
    </button>
  )
}

/** The big left tile: the printer that needs him most, or, when none does, the first one printing. `needsYou` says which, so the
 *  tile can say so to anything reading the screen (data-needs-you): a printing printer with only a notice on it (notifications
 *  not arriving) shows that notice here too, but it does not count on the Printers entry, and nothing should count it. */
function LeadCard({ ctx, id, needsYou }: { ctx: Ctx; id: string; needsYou: boolean }) {
  const { p, c, f, cards, name, stale } = useRow(ctx, id)
  const card = cards[0] ?? null
  const press = usePress(id, c?.state_key, ctx.data.refresh)
  const t = useTimeline(id, !!c?.camera)
  const fault = card && (card.severity === 'fault' || card.severity === 'lost')
  const pill = pillFor(p, c, f, card)
  const paused = c?.state_key === 'paused'
  const fin = finishFigures(c)
  return (
    <div className={`rd-need ${fault && !c?.running ? 'bad' : ''} ${card && !c?.running ? '' : 'printing'} ${stale ? 'rd-stale' : ''}`} style={card && !c?.running ? undefined : { borderLeftColor: 'var(--mark)' }} data-testid={`lead-${id}`} data-needs-you={needsYou ? '1' : '0'}>
      <div className="rd-row rd-cardlink" onClick={() => ctx.nav.openPrinter(id)}>
        <div className="rd-grow">
          <div className="rd-h3" style={{ fontSize: 18 }}>{name}</div>
          <div className="rd-cap rd-ell" style={{ fontSize: 13 }}>{c ? captionOf(c) : ''}</div>
        </div>
        <StatePill {...pill} />
      </div>
      <div className="rd-row" style={{ marginTop: 12, alignItems: 'stretch', gap: 10 }}>
        <div className="rd-col" style={{ gap: 8 }}>
          {c && <Photo p={c} w={150} h={146} />}
          {c?.running && <Render printerId={id} file={c.job_title} w={150} h={146} onOpenModel={ctx.onOpenModel} onOpenKept={ctx.onOpenKept} onOpenLibrary={ctx.onOpenLibrary} />}
        </div>
        <div className="rd-grow">
          <CameraBox tile={c?.camera ?? null} h={c?.running ? 300 : 146} stale={stale} heardMs={f.heardMs} scrubFrame={t.scrub} noCamera={c?.no_camera_text} onOpen={() => ctx.nav.openCamera(id)} />
        </div>
      </div>
      {card && !c?.running ? (
        <>
          <div className="rd-t" data-testid="lead-title">{card.title}</div>
          {card.body && <div className="rd-s selectable">{card.body}</div>}
        </>
      ) : null}
      {c?.running && (
        <>
          <div className="rd-row" style={{ marginTop: 12, gap: 34 }}>
            <ProgressStat c={c} stale={stale} f={f} />
            {fin.unknown ? (
              <div className="rd-stat" data-testid="finish-unknown">
                <b style={{ fontSize: 18 }}>{WORKING_IT_OUT}</b>
                <span>finish time</span>
              </div>
            ) : paused && card?.at ? (
              <div className="rd-stat">
                <b>{clock(Date.parse(card.at))}</b>
                <span>paused</span>
              </div>
            ) : (
              fin.etaAt &&
              !finishShown(fin.etaAt, ctx.now, stale).line && (
                <div className="rd-stat">
                  <b>{finishShown(fin.etaAt, ctx.now, stale).words}</b>
                  <span>{stale ? 'if still going' : 'finishes'}</span>
                </div>
              )
            )}
            {c.bed_c !== null && (
              <div className="rd-stat">
                <b>{Math.round(c.bed_c)}°</b>
                <span>{paused && c.paused_bed_hot === true ? 'bed, holding' : paused && c.paused_bed_hot === false ? 'bed, off' : 'bed'}</span>
              </div>
            )}
            {!fin.unknown && leftWords(fin.etaAt, ctx.now) && (
              <div className="rd-stat">
                <b>{leftWords(fin.etaAt, ctx.now)}</b>
                <span>{stale ? under(true, f, 'left') : paused ? 'left once resumed' : 'left'}</span>
              </div>
            )}
          </div>
          {!(paused && card?.at) && <FinishLine etaAt={fin.etaAt} now={ctx.now} stale={stale} />}
          <TruthLines c={c} now={ctx.now} cards={cards} />
          <Timeline percent={c.percent} t={t} paused={paused} />
        </>
      )}
      {/* While it prints or is paused EVERY card about it is a strip under the print's figures, ABOVE its own buttons (the card's action leads, as it always did); otherwise the first card was the headline above
          and the rest are notices, as before. */}
      {(c?.running ? cards : cards.slice(1)).map((k) => (
        <Strip key={k.id} card={k} c={c} nav={ctx.nav} onChanged={ctx.data.refresh} press={c?.running ? press : undefined} />
      ))}
      {card && !c?.running ? (
        <CardActions card={card} stateKey={c?.state_key} nav={ctx.nav} press={press} printer={c} onChanged={ctx.data.refresh} />
      ) : (
        c?.running && <PrintButtons press={press} stateKey={c.state_key} printerId={id} printerName={name} stopConfirm={c.stop_confirm} big cold={!!c.paused_cold} capabilities={c.capabilities} />
      )}
      {c?.running && <ControlsButton ctx={ctx} id={id} />}
      <PressEnding p={press} onOpenCamera={() => ctx.nav.openCamera(id)} />
    </div>
  )
}

/** Another printer that needs you, in the right column: the same card, smaller. */
function NeedSmall({ ctx, id }: { ctx: Ctx; id: string }) {
  const { p, c, f, cards, name, stale } = useRow(ctx, id)
  const card = cards[0]
  if (!card) return null
  // A printer that is printing or paused is drawn as its print with the card as a strip under it, never as the card alone.
  if (c?.running)
    return (
      <div data-testid={`need-${id}`}>
        <PrintingCard ctx={ctx} id={id} compact />
      </div>
    )
  const fault = card.severity === 'fault' || card.severity === 'lost'
  return (
    <div className={`rd-need ${fault ? 'bad' : ''} ${stale ? 'rd-stale' : ''}`} style={{ padding: 14, marginBottom: 12 }} data-testid={`need-${id}`}>
      <div className="rd-row rd-cardlink" onClick={() => ctx.nav.openPrinter(id)}>
        <div className="rd-grow">
          <div className="rd-h3">{name}</div>
          <div className="rd-cap rd-ell">{c?.print_name ?? ''}</div>
        </div>
        <StatePill {...pillFor(p, c, f, card)} />
      </div>
      <div style={{ fontWeight: 700, marginTop: 8 }}>{card.title}</div>
      {card.body && <div className="rd-s selectable">{card.body}</div>}
      <CardActions card={card} stateKey={c?.state_key} nav={ctx.nav} small onChanged={ctx.data.refresh} />
    </div>
  )
}

/** `compact`: the card of a printer that needs you, in the right column. It had no picture, render or camera before this card drew its
 *  print (and the sweep's first "hero-render" is the Printing list's), so it keeps none: header, figures, buttons and the strips. */
function PrintingCard({ ctx, id, compact = false }: { ctx: Ctx; id: string; compact?: boolean }) {
  const { p, c, f, name, stale, cards: strips } = useRow(ctx, id)
  const press = usePress(id, c?.state_key, ctx.data.refresh)
  const t = useTimeline(id, !compact && !!c?.camera)
  if (!c) return null
  const fin = finishFigures(c)
  const left = fin.unknown ? null : leftWords(fin.etaAt, ctx.now)
  return (
    <div className={`rd-card ${stale ? 'rd-stale' : ''}`} data-testid={`printing-${id}`}>
      <div className="rd-row rd-cardlink" onClick={() => ctx.nav.openPrinter(id)}>
        <div className="rd-grow">
          <div className="rd-h3">{name}</div>
          <div className="rd-cap rd-ell">{captionOf(c)}</div>
        </div>
        <StatePill {...pillFor(p, c, f, strips[0] ?? null)} />
      </div>
      {!compact && (
      <div className="rd-row" style={{ marginTop: 12, alignItems: 'stretch', gap: 10 }}>
        <div className="rd-col" style={{ gap: 8 }}>
          <Photo p={c} w={70} h={71} />
          <Render printerId={id} file={c.job_title} w={70} h={71} onOpenModel={ctx.onOpenModel} onOpenKept={ctx.onOpenKept} onOpenLibrary={ctx.onOpenLibrary} />
        </div>
        <div className="rd-grow">
          <CameraBox tile={c.camera} h={150} stale={stale} heardMs={f.heardMs} scrubFrame={t.scrub} noCamera={c.no_camera_text} onOpen={() => ctx.nav.openCamera(id)} />
        </div>
      </div>
      )}
      <div className="rd-row" style={{ marginTop: 12, gap: 8, justifyContent: 'space-between' }}>
        <ProgressStat c={c} stale={stale} f={f} />
        {fin.unknown && (
          <div className="rd-stat" data-testid="finish-unknown">
            <b style={{ fontSize: 18 }}>{WORKING_IT_OUT}</b>
            <span>finish time</span>
          </div>
        )}
        {left && (
          <div className="rd-stat">
            <b>{left}</b>
            <span>{under(stale, f, 'left')}</span>
          </div>
        )}
        {fin.etaAt && !finishShown(fin.etaAt, ctx.now, stale).line && (
          <div className="rd-stat">
            <b>{finishShown(fin.etaAt, ctx.now, stale).words}</b>
            <span>{stale ? 'if still going' : 'finishes'}</span>
          </div>
        )}
        {(c.bed_c !== null || c.nozzle_c !== null) && (
          <div className="rd-stat">
            <b>
              {c.bed_c !== null ? `${Math.round(c.bed_c)}°` : '–'} / {c.nozzle_c !== null ? `${Math.round(c.nozzle_c)}°` : '–'}
            </b>
            <span>{stale ? `at ${clock(f.heardMs)}` : 'bed / nozzle'}</span>
          </div>
        )}
      </div>
      <FinishLine etaAt={fin.etaAt} now={ctx.now} stale={stale} />
      <TruthLines c={c} now={ctx.now} cards={strips} />
      <Timeline percent={c.percent} t={t} paused={c.state_key === 'paused'} />
      {strips.map((k) => (
        <Strip key={k.id} card={k} c={c} nav={ctx.nav} onChanged={ctx.data.refresh} press={press} />
      ))}
      <PrintButtons press={press} stateKey={c.state_key} printerId={id} printerName={name} stopConfirm={c.stop_confirm} cold={!!c.paused_cold} capabilities={c.capabilities} />
      <ControlsButton ctx={ctx} id={id} />
      <PressEnding p={press} onOpenCamera={() => ctx.nav.openCamera(id)} />
    </div>
  )
}

function ReadyRow({ ctx, id }: { ctx: Ctx; id: string }) {
  const { p, c, f, name } = useRow(ctx, id)
  const off = p?.group === 'off' || c?.group === 'offline'
  const done = !off && (c?.done || p?.group === 'done')
  // A press that ended with this printer here (Stop, a restart): its ending is shown here, not lost with the card it was
  // pressed on (presses belong to the printer, Press.tsx).
  const press = usePress(id, c?.state_key, ctx.data.refresh)
  return (
    <div className="rd-card" data-testid={`ready-${id}`}>
      <div className="rd-row" style={{ gap: 12 }}>
        <div className="rd-cardlink" onClick={() => ctx.nav.openPrinter(id)}>{c && <Photo p={c} w={58} h={52} />}</div>
        <div className="rd-grow rd-cardlink" onClick={() => ctx.nav.openPrinter(id)}>
          <div className="rd-h3 rd-nowrap">{name}</div>
          {done ? (
            <DoneWords line={c?.done_line} />
          ) : (
            <div className="rd-cap rd-ell">
              {/* Never a green "Ready" while its news is behind: the words take its place, as on the phone. */}
              <span style={{ color: off || greyed(f) ? 'var(--muted)' : 'var(--rd-oktext)', fontWeight: 600 }}>
                ● {off ? 'Off' : greyed(f) ? f.words : (c?.state_label ?? 'Ready')}
              </span>
              {c?.line ? ` · ${c.line}` : ''}
            </div>
          )}
        </div>
        {done && <PlateCleared printerId={id} onChanged={ctx.data.refresh} />}
        {!off && !done && c?.can_start_now !== false && (
          <button className="rd-btn sm" onClick={ctx.onOpenMake}>
            Print something
          </button>
        )}
      </div>
      <PressEnding p={press} onOpenCamera={() => ctx.nav.openCamera(id)} />
    </div>
  )
}


/** The check-needed cards whose alert has already opened by itself in this app session. Module-wide, not per screen: the
 *  alert opens ONCE for a card, so going to Jobs and back (which remounts this screen) must not open it again. */
const shownFailures = { current: new Set<string>() }
/** Tests only. */
export const resetShownFailures = () => shownFailures.current.clear()

export default function PrintersHome({
  initialOpen = null,
  initialSection,
  initialCamera = null,
  bell,
  onOpenModel,
  onOpenKept,
  onOpenMake,
  onOpenJobs,
  onOpenSettings,
  onOpenLibrary,
  onCount,
}: {
  initialOpen?: string | null
  /** Which section of that printer's page to open on (Jobs' "Load filament" opens Filament). */
  initialSection?: Section
  /** Open this printer's camera screen as soon as its camera is known (the bell's "Look again"), once. */
  initialCamera?: string | null
  /** The bell, drawn top right of every screen (App owns it). */
  bell: ReactNode
  onOpenModel: (m: ModelChoice, scale?: number | null) => void
  onOpenKept?: (k: KeptPrint) => void
  onOpenMake: () => void
  onOpenJobs: () => void
  onOpenSettings: () => void
  /** "Open Make anyway" under a render no model matched: the Models screen with nothing picked. */
  onOpenLibrary?: () => void
  /** How many printers need him: the number on the sidebar's Printers. */
  onCount?: (n: number) => void
}) {
  const data = useHomeData()
  const now = useNow()
  // What this computer has answered (It's fine, Dismiss, Mark as dealt with): the layout must follow it at once, not at the
  // next read of the hub (Mac sweep: a dealt-with Ender kept the big slot, as a green "Error", for up to 5 s).
  const answered = useHomeStore()
  const [open, setOpen] = useState<{ id: string; section?: Section; skip?: boolean; settings?: boolean } | null>(
    initialOpen ? { id: initialOpen, section: initialSection } : null,
  )
  const [camera, setCamera] = useState<CameraTile | null>(null)
  const [adding, setAdding] = useState(false)
  const [nextUp, setNextUp] = useState<NextUp[]>([])
  const [failure, setFailure] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    const tick = () =>
      api
        .queueNextUp()
        .then((r) => live && setNextUp(r))
        .catch(() => {})
    void tick()
    const t = setInterval(tick, NEXT_UP_MS)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [])

  const o = data.overview ?? EMPTY_OVERVIEW
  const { pending } = usePrinterOrder()
  // A dropped order stays on screen until the hub's NEXT read carries it. The hub confirms the save before this screen
  // reads the printers again, and drawing the old order in between put the tile back where it was for up to 5 s, so a
  // second drag in that window was worked out against the wrong order (Mac sweep).
  const saved = useRef<{ order: string[]; readBefore: string[] } | null>(null)
  if (pending) saved.current = { order: pending, readBefore: data.order }
  else if (saved.current && saved.current.readBefore !== data.order) saved.current = null
  const shown = pending ?? saved.current?.order ?? data.order
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const layout = useMemo(() => layoutHome(o.printers, data.cards, shown), [o.printers, data.cards, shown, answered])
  // The order on screen, every printer once: what a drop is worked out against.
  const allIds = useMemo(() => [...layout.needs, ...(layout.lead ? [layout.lead] : []), ...layout.printing, ...layout.ready], [layout])
  const shownIds = useMemo(() => applyOrder(allIds.map((id) => ({ id })), shown).map((x) => x.id), [allIds, shown])
  const allOpen = o.printers.flatMap((p) => openCards(p, data.cards.find((c) => c.id === p.id)?.state_key))
  const needCount = o.printers.filter((p) => ['needs_you', 'check_needed'].includes(p.group) && openCards(p, data.cards.find((c) => c.id === p.id)?.state_key).length > 0).length
  useEffect(() => onCount?.(needCount), [needCount, onCount])

  // A new "check needed" (the camera thinks the print may be failing) opens the failure alert once, by itself.
  useEffect(() => {
    const check = allOpen.find((c) => c.severity === 'check' && !shownFailures.current.has(c.id))
    if (check && !failure) {
      shownFailures.current.add(check.id)
      setFailure(check.id)
    }
  }, [allOpen, failure])
  const failureCard = failure ? allOpen.find((c) => c.id === failure) ?? null : null
  useEffect(() => {
    if (failure && !failureCard) setFailure(null)
  }, [failure, failureCard])

  const nav: HomeNav = {
    openPrinter: (id, section, extra) => setOpen({ id, section, ...extra }),
    openCamera: (pid) => {
      const tile = data.cards.find((c) => c.id === pid)?.camera
      if (tile) setCamera(tile)
    },
    openSettings: onOpenSettings,
  }
  // The bell asked for this printer's camera: open it the moment the printer's camera is known. Not a dead end.
  const cameraAsked = useRef(initialCamera)
  useEffect(() => {
    const pid = cameraAsked.current
    const tile = pid ? data.cards.find((c) => c.id === pid)?.camera : null
    if (!tile) return
    cameraAsked.current = null
    setCamera(tile)
  }, [data.cards])
  const ctx: Ctx = { o, now, data, nav, onOpenModel, onOpenKept, onOpenMake, onOpenLibrary }

  if (camera) return <CameraScreen tile={camera} onClose={() => setCamera(null)} />
  if (adding) return <AddPrinter onClose={() => setAdding(false)} />
  if (open)
    return (
      <PrinterPage
        printerId={open.id}
        section={open.section}
        openSkip={open.skip}
        openSettings={open.settings}
        bell={bell}
        data={data}
        now={now}
        onBack={() => setOpen(null)}
        onOpenModel={onOpenModel}
        onOpenKept={onOpenKept}
        onOpenLibrary={onOpenLibrary}
        onOpenMake={onOpenMake}
        onOpenSettings={onOpenSettings}
      />
    )

  const nameOf = (pid: string) => o.printers.find((p) => p.id === pid)?.name ?? data.cards.find((c) => c.id === pid)?.name ?? pid
  const anyPrinter = layout.lead || layout.needs.length || layout.printing.length || layout.ready.length

  return (
    <div className="rd rd-main" data-testid="printers-home">
      <div className="rd-top">
        <div className="rd-tt">Printers</div>
        <div style={{ flex: 1 }} />
        <button className="rd-btn sm sec" onClick={() => setAdding(true)} data-testid="add-printer">
          <Icon name="plus" size={17} />
          Add a printer
        </button>
        {bell}
      </div>
      <div className="rd-body">
        {!data.loaded ? (
          <div className="rd-cap" style={{ padding: 20 }}>
            <span className="spinner" /> Asking your hub what the printers are doing…
          </div>
        ) : !anyPrinter && !data.failing ? (
          <div className="rd-card" data-testid="no-printers" style={{ maxWidth: 520 }}>
            <div className="rd-h3">No printers yet</div>
            <div className="rd-cap" style={{ marginTop: 4 }}>Add one here or on your phone and it appears here.</div>
            <div className="rd-acts">
              <button className="rd-btn" onClick={() => setAdding(true)}>
                Add a printer
              </button>
            </div>
          </div>
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: '1.55fr 1fr', gap: 14, alignItems: 'start' }}>
            <div>
              <PrinterOrderNotice />
              <Verdict o={o} now={now} data={data} onOpen={(id) => nav.openPrinter(id)} />
              <div style={{ height: 14 }} />
              {layout.lead ? (
                <ReorderTile id={layout.lead} shown={shownIds}>
                  <LeadCard ctx={ctx} id={layout.lead} needsYou={layout.leadNeedsYou} />
                </ReorderTile>
              ) : (
                <div className="rd-card" data-testid="nothing-printing">
                  <div className="rd-h3">Nothing is printing</div>
                  <div className="rd-cap" style={{ marginTop: 4 }}>Every printer is free.</div>
                  <div className="rd-acts">
                    <button className="rd-btn" onClick={onOpenMake}>
                      Print something
                    </button>
                  </div>
                </div>
              )}
            </div>
            <div>
              {layout.needs.length > 0 && (
                <>
                  <div className="rd-sect" style={{ marginTop: 2 }}>Needs you</div>
                  {layout.needs.map((id) => (
                    <ReorderTile key={id} id={id} shown={shownIds}>
                      <NeedSmall ctx={ctx} id={id} />
                    </ReorderTile>
                  ))}
                </>
              )}
              {layout.printing.length > 0 && (
                <>
                  <div className="rd-sect" style={{ marginTop: layout.needs.length ? 18 : 2 }}>
                    Printing{layout.printing.some((id) => printerFresh(o.printers.find((p) => p.id === id)?.heardAt ?? data.cards.find((c) => c.id === id)?.heard_at, o, now).fresh === 'stale') ? ' · Not connecting' : ''}
                  </div>
                  {layout.printing.map((id) => (
                    <ReorderTile key={id} id={id} shown={shownIds}>
                      <PrintingCard ctx={ctx} id={id} />
                    </ReorderTile>
                  ))}
                </>
              )}
              {layout.ready.length > 0 && (
                <>
                  <div className="rd-sect" style={layout.needs.length || layout.printing.length ? undefined : { marginTop: 2 }}>Ready</div>
                  {layout.ready.map((id) => (
                    <ReorderTile key={id} id={id} shown={shownIds}>
                      <ReadyRow ctx={ctx} id={id} />
                    </ReorderTile>
                  ))}
                </>
              )}
              <div className="rd-card" style={{ marginTop: 12 }} data-testid="up-next">
                <div className="rd-row">
                  <div className="rd-grow">
                    <div className="rd-h3">Up next</div>
                    <div className="rd-cap" style={{ fontSize: 13 }}>
                      {nextUp.length === 0
                        ? 'Nothing queued.'
                        : nextUp
                            .slice(0, 2)
                            .map((r) => {
                              const busy = data.cards.find((c) => c.id === r.printerId)
                              const after = busy?.running ? `, after this print${busy.eta_at ? ` · about ${finishShown(busy.eta_at, now, false).words}` : ''}` : ''
                              return `${r.name} on ${nameOf(r.printerId)}${after}`
                            })
                            .join(' · ')}
                    </div>
                  </div>
                  <button className="rd-btn sm sec" onClick={onOpenJobs}>
                    Open Jobs
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}
      </div>
      {failureCard && (
        <FailureAlert
          card={failureCard}
          printer={data.cards.find((c) => c.id === failureCard.printerId) ?? null}
          fresh={printerFresh(o.printers.find((p) => p.id === failureCard.printerId)?.heardAt ?? null, o, now)}
          nav={{ ...nav, openCamera: (pid) => { setFailure(null); nav.openCamera(pid) } }}
          onClose={() => setFailure(null)}
          onChanged={data.refresh}
        />
      )}
    </div>
  )
}
