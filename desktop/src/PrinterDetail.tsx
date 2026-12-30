// One printer in full: readings, progress, every alert, the two charts and a camera still, and the controls
// (`LiveControls.tsx`): temperatures, fans, light and the emergency stop whenever the printer is reachable, plus
// pause, cancel, speed, flow, Z offset and skip objects while a print is running or paused. The readings behind this screen are all GETs; the controls make ONE
// kind of write, to the hub's state-bound command route, and the hub decides every safety rule (a Rust test
// drives both and asserts exactly that).
//
// This file renders and nothing else. Every sentence, every reading and every chart point is
// decided in Rust (`printer_detail.rs`); the charts arrive in unit space and are only scaled here.

import PrintTools from './PrintTools'
import { OpensFullSize } from './OpensFullSize'
import { useContext, useEffect, useRef, useState } from 'react'
import { AskAbout } from './askAbout'
import ConsoleRow from './Console'
import Filament from './Filament'
import LiveControls from './LiveControls'
import PrinterManage from './PrinterManage'
import PrinterSource from './PrinterSource'
import { BedMeshSection, MacrosSection, SystemSection, TempExtras, TempGraphSection, usePanelPrinter } from './PrinterPanels'
import { Picture } from './Picture'
import { RetryButton } from './Retry'
import { NeedsYouRows } from './NeedsYou'
import StartScreen, { PrinterFiles } from './StartScreen'
import { api, message, type Abilities, type Chart, type NeedsYouItem, type PrinterDetail as Detail, type StartFrom } from './api'

/** The numbers on a running print move; the same cadence as the list. */
const POLL_MS = 5000
/** A still is a JPEG over the hub (and over the relay when away): heavier, and the Snapmaker U1
 *  only makes one every few seconds anyway. */
const SNAPSHOT_MS = 10000

function pillClass(label: string): string {
  const l = label.toLowerCase()
  if (l === 'printing') return 'pill printing'
  if (l === 'paused') return 'pill paused'
  if (l === 'error') return 'pill error'
  if (l === 'offline') return 'pill offline'
  return 'pill idle'
}

const W = 420
const H = 170
const PAD = { l: 64, r: 10, t: 8, b: 26 }

function ChartView({ c }: { c: Chart }) {
  const px = (x: number) => PAD.l + x * (W - PAD.l - PAD.r)
  const py = (y: number) => H - PAD.b - y * (H - PAD.t - PAD.b)
  return (
    <div className="chart">
      <div className="pp-headline">{c.title}</div>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={c.title} className="chart-svg">
        {c.yTicks.map((t) => (
          <g key={`y${t.label}`}>
            <line x1={PAD.l} x2={W - PAD.r} y1={py(t.at)} y2={py(t.at)} className="grid" />
            <text x={PAD.l - 6} y={py(t.at) + 3} textAnchor="end" className="tick">
              {t.label}
            </text>
          </g>
        ))}
        {c.xTicks.map((t) => (
          <text key={`x${t.label}`} x={px(t.at)} y={H - 8} textAnchor="middle" className="tick">
            {t.label}
          </text>
        ))}
        {c.reference && (
          <line x1={PAD.l} x2={W - PAD.r} y1={py(c.reference.at)} y2={py(c.reference.at)} className="ref" />
        )}
        {c.lines.map((l, i) => (
          <polyline
            key={i}
            points={l.points.map((p) => `${px(p.x)},${py(p.y)}`).join(' ')}
            className={l.dashed ? 'series dashed' : 'series'}
          />
        ))}
        {c.marker && <circle cx={px(c.marker.x)} cy={py(c.marker.y)} r={4} className="marker" />}
      </svg>
      <div className="pp-micro muted">{c.xLabel}</div>
      {c.caption && <div className="pp-caption muted">{c.caption}</div>}
    </div>
  )
}

function Camera({ id, name, note }: { id: string; name: string; note: string | null }) {
  const [src, setSrc] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    const tick = () =>
      api
        .printerSnapshot(id)
        .then((s) => {
          if (!live) return
          setSrc(s)
          setProblem(s ? null : 'The hub did not send a picture.')
        })
        // The last picture stays; the hub's own sentence goes beneath it.
        .catch((e) => live && setProblem(message(e)))
    void tick()
    const t = setInterval(tick, SNAPSHOT_MS)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [id])
  return (
    <div className="card detail-card">
      <div className="pp-headline">{name}</div>
      {src && <OpensFullSize className="camera-still" src={src} alt={`${name}, latest still`} />}
      {!src && !problem && <div className="pp-body muted">Asking the camera for a picture…</div>}
      {problem && <div className="pp-body selectable" role="alert">{problem}</div>}
      {note && <div className="pp-caption muted">{note}</div>}
    </div>
  )
}

/** What the tier chip says when you tap it, built from the printer's own capabilities (`abilities.rs`). The tier word is the title and
 *  nothing else leans on it. */
export function AbilitiesSheet({ a, onClose }: { a: Abilities; onClose: () => void }) {
  return (
    <div className="sheet-back" role="dialog" aria-modal="true" aria-label={a.title} data-testid="abilities-sheet">
      <div className="sheet">
        <h2 className="pp-title" style={{ margin: 0 }}>
          {a.title}
        </h2>
        <div className="pp-caption muted">{a.pairedFor}</div>
        {a.can && (
          <div style={{ marginTop: 14 }}>
            <div className="pp-caption-semi">{a.canHeading}</div>
            <div className="pp-body" data-testid="abilities-can">
              {a.can}
            </div>
          </div>
        )}
        {a.cannot && (
          <div style={{ marginTop: 14 }}>
            <div className="pp-caption-semi">{a.cannotHeading}</div>
            <div className="pp-body muted" data-testid="abilities-cannot">
              {a.cannot}
            </div>
            {a.cannotReason && <div className="pp-caption muted">{a.cannotReason}</div>}
          </div>
        )}
        <button style={{ marginTop: 16 }} onClick={onClose}>
          Done
        </button>
      </div>
    </div>
  )
}

export default function PrinterDetail({ printerId, onBack }: { printerId: string; onBack: () => void }) {
  const askAbout = useContext(AskAbout)
  const [d, setD] = useState<Detail | null>(null)
  const [error, setError] = useState<string | null>(null)
  // Lets the controls ask for a fresh read of everything else on the screen after a send.
  const refresh = useRef<() => void>(() => {})
  // The start screen, when a file's Start was pressed. Opening it sends nothing.
  const [starting, setStarting] = useState<StartFrom | null>(null)
  // What the panels need (state, capabilities, heads), and a nudge that opens the console from the Macros card.
  const info = usePanelPrinter(printerId)
  const [consoleSignal, setConsoleSignal] = useState(0)
  const [showAbilities, setShowAbilities] = useState(false)
  const [showSource, setShowSource] = useState(false)
  // C3 / C4 / C37: the SAME "Needs you" rows the Printers list shows, for this printer, so a message that says "restart it"
  // has its Restart button on the printer's own page too. A read; the buttons go through the list's own path.
  const [needsYou, setNeedsYou] = useState<NeedsYouItem[]>([])
  useEffect(() => {
    let live = true
    const tick = () =>
      api
        .printersScreen()
        .then((s) => live && setNeedsYou(s.needsYou.filter((i) => i.printerId === printerId)))
        .catch(() => {})
    void tick()
    const t = setInterval(tick, POLL_MS)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [printerId])

  useEffect(() => {
    let live = true
    setD(null)
    const tick = () =>
      api
        .printerDetail(printerId)
        .then((x) => {
          if (!live) return
          setD(x)
          setError(null)
        })
        // KEEP THE LAST GOOD ANSWER ON SCREEN, as the list does.
        .catch((e) => live && setError(message(e)))
    refresh.current = () => void tick()
    void tick()
    const t = setInterval(tick, POLL_MS)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [printerId])

  if (showSource && info)
    return <PrinterSource printerId={printerId} printerName={info.name} onClose={() => setShowSource(false)} />

  return (
    <>
      <div className="page-head">
        <button className="secondary" onClick={onBack}>
          ‹ Printers
        </button>
        <div className="ask-actions">
          {d && askAbout && (
            <button className="secondary" onClick={() => askAbout({ kind: 'printer', name: d.name })}>
              Ask about this printer
            </button>
          )}
          {d && <span className={pillClass(d.stateLabel)}>{d.stateLabel}</span>}
          {d?.abilities && (
            // TAPPING IT EXPLAINS IT: a chip that looks tappable and does nothing is worse than plain text.
            <button
              className={`pill tier ${d.abilities.chip.tone}`}
              onClick={() => setShowAbilities(true)}
              aria-label={d.abilities.chip.label}
              data-testid="tier-chip"
            >
              {d.abilities.chip.word}
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="notice bad pp-body selectable" role="alert" style={{ marginBottom: 14 }}>
          {error}
          {d && <div className="pp-caption muted">What is below is the last answer your hub sent.</div>}
          <RetryButton onRetry={() => refresh.current()} testId="printer-retry" />
        </div>
      )}

      {!d && !error && (
        <div className="empty muted pp-body">
          <span className="spinner" /> <div style={{ marginTop: 10 }}>Asking your hub about this printer…</div>
        </div>
      )}

      {d && needsYou.length > 0 && (
        <div style={{ marginBottom: 14 }} data-testid="printer-needs-you">
          <NeedsYouRows
            items={needsYou}
            cameraOf={() => null}
            onOpen={() => {}}
            onOpenCamera={() => {}}
            onChanged={() => {
              refresh.current()
              void api.printersScreen().then((s) => setNeedsYou(s.needsYou.filter((i) => i.printerId === printerId))).catch(() => {})
            }}
          />
        </div>
      )}

      {d && (
        <div className="detail">
          <div className="card detail-card">
            <div className="printer-name">
              {d.colour && <span className="swatch" style={{ background: d.colour }} />}
              <h1 className="pp-large-title" style={{ margin: 0 }}>
                {d.name}
              </h1>
            </div>
            <div className="pp-body muted" style={{ marginTop: 4 }}>
              {d.line}
            </div>
            {d.jobTitle && (
              <div className="job-line" style={{ marginTop: 6 }}>
                <Picture of={{ printerJob: d.id }} kind="gcode" large hint={{ kind: 'print', printerId: d.id, file: d.jobTitle }} />
                <div className="pp-caption muted job-title" title={d.jobTitle}>{d.jobTitle}</div>
              </div>
            )}
            {d.percent !== null && (
              <div className="bar" aria-label={`${d.percent}% done`}>
                <span style={{ width: `${d.percent}%` }} />
              </div>
            )}
            {d.percent !== null && <div className="pp-caption-semi" style={{ marginTop: 6 }}>{d.percent}%</div>}
            {d.facts.length > 0 && (
              <div className="lines" style={{ marginTop: 12 }}>
                {d.facts.map((f) => (
                  <div className="fact" key={f.label}>
                    <span className="pp-caption muted">{f.label}</span>
                    <span className="pp-body selectable">{f.value}</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          <Filament printerId={printerId} printerName={d.name} stateKey={d.stateLabel} materials={d.materials} />
          <PrintTools tools={d.printTools} />

          <LiveControls printerId={printerId} onChanged={() => refresh.current()} />

          <TempGraphSection printerId={printerId} info={info} />
          <BedMeshSection printerId={printerId} info={info} />
          <PrinterFiles printerId={printerId} stateKey={d.stateLabel} info={info} onStart={setStarting} />
          <MacrosSection printerId={printerId} info={info} onOpenConsole={() => setConsoleSignal((n) => n + 1)} onOpenSource={() => setShowSource(true)} />
          <SystemSection printerId={printerId} info={info} />
          <ConsoleRow printerId={printerId} openSignal={consoleSignal} />

          <div className="card detail-card">
            <div className="pp-headline">Temperatures</div>
            {d.temps.length > 0 ? (
              <div className={d.temps.length > 4 ? 'lines temps-grid' : 'lines'} style={{ marginTop: 8 }}>
                {d.temps.map((t) => (
                  <div className="fact" key={t.label}>
                    <span className="pp-caption muted">{t.label}</span>
                    <span className={`pp-body${t.heaterOff ? ' heater-off' : ''}`}>{t.text}</span>
                  </div>
                ))}
              </div>
            ) : (
              <div className="pp-body muted" style={{ marginTop: 6 }}>{d.tempsNote}</div>
            )}
            <TempExtras printerId={printerId} info={info} />
          </div>

          <div className="card detail-card">
            <div className="pp-headline">Alerts</div>
            {d.alerts.length === 0 ? (
              <div className="pp-body muted" style={{ marginTop: 6 }}>The printer has no alerts.</div>
            ) : (
              <div className="lines" style={{ marginTop: 8 }}>
                {d.alerts.map((a, i) => (
                  <div className={`event tone-${a.tone}`} key={i}>
                    <span className="pp-caption muted">{a.atText ?? a.levelWord}</span>
                    <span className="pp-body selectable">
                      {a.atText && <strong>{a.levelWord}. </strong>}
                      {a.text}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>

          {d.camera && <Camera id={d.camera.id} name={d.camera.name} note={d.camera.note} />}

          {d.charts.length > 0 && (
            <div className="card detail-card charts">
              {d.charts.map((c) => (
                <ChartView key={c.title} c={c} />
              ))}
            </div>
          )}
          {d.charts.length === 0 && d.chartsNote && (
            <div className="card detail-card">
              <div className="pp-headline">Charts</div>
              <div className="pp-body selectable" style={{ marginTop: 6 }}>{d.chartsNote}</div>
            </div>
          )}

          <PrinterManage printerId={printerId} onRemoved={onBack} />
        </div>
      )}
      {showAbilities && d?.abilities && <AbilitiesSheet a={d.abilities} onClose={() => setShowAbilities(false)} />}
      {starting && <StartScreen from={starting} onClose={() => setStarting(null)} onDone={() => refresh.current()} />}
    </>
  )
}
