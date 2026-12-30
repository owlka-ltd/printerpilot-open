// THE FAILURE ALERT IS ONE SCREEN (mac-05): the camera frame that triggered it, when it started, and the card's own
// buttons: Pause and Stop first (Stop always asks, naming what is lost), then Skip that object / the camera / It's fine.
// The buttons are the hub's (overview.py); this screen only lays them out. Opened for a "check needed" card.
import type { CameraTile, PrinterCard } from '../api'
import { Recorded } from '../Cameras'
import { CardActions, type HomeNav } from './CardActions'
import { greyed, ageWords, clock, parseMs, type PrinterFresh } from './freshness'
import type { HubCard } from './homeApi'
import { Icon } from './icons'
import { CameraBox, FreshLine, useTimeline } from './Pieces'
import { PressEnding, usePress } from './Press'

const FIRST_ROW = ['pause', 'stop']

export function FailureAlert({
  card,
  printer,
  fresh,
  nav,
  onClose,
  onChanged,
}: {
  card: HubCard
  printer: PrinterCard | null
  fresh: PrinterFresh | null
  nav: HomeNav
  onClose: () => void
  onChanged?: () => void
}) {
  const press = usePress(card.printerId ?? '', printer?.state_key, onChanged)
  const t = useTimeline(card.printerId ?? '', !!printer?.camera)
  const atMs = parseMs(card.at)
  // The frames around the moment it was first seen: the last four the recorder kept up to now.
  const frames = t.tl ? t.tl.frames.filter((f) => atMs === null || f.atMs >= atMs - 4 * 60_000).slice(-4) : []
  const trigger = t.tl && atMs !== null ? t.tl.frames.reduce((best, f) => (Math.abs(f.atMs - atMs) < Math.abs(best.atMs - atMs) ? f : best), t.tl.frames[0]) : null
  const tile: CameraTile | null = printer?.camera ?? null
  return (
    <div className="rd-scrim" onClick={onClose}>
      <div className="rd-dialog wide" role="dialog" aria-modal="true" aria-label={card.title} onClick={(e) => e.stopPropagation()} data-testid="failure-alert">
        <div className="rd-row">
          <div className="rd-h3 rd-grow" style={{ fontSize: 17 }}>
            Alert
          </div>
          <FreshLine f={fresh} />
          <button className="rd-x" aria-label="Close" onClick={onClose} data-testid="failure-close">
            <Icon name="cross" size={14} />
          </button>
        </div>
        <div className="rd-row" style={{ marginTop: 10 }}>
          <span className="rd-pill warn">
            <Icon name="warn" size={14} />
            Check needed
          </span>
          <span className="rd-cap rd-ell" style={{ fontSize: 13 }}>
            {[card.printerName, printer?.print_name].filter(Boolean).join(' · ')}
          </span>
        </div>
        <h2 style={{ marginTop: 12, fontSize: 24 }}>{card.title}</h2>
        <div style={{ marginTop: 14 }}>
          {trigger && t.tl?.selectedJob ? (
            <div className={`rd-pic rd-cam${tile?.keepTop ? ' keep-top' : ''}`} style={{ width: '100%', height: 320 }}>
              <Recorded job={t.tl.selectedJob} at={trigger.at} thumb={false} noFrame={t.tl.noFrameText} />
              <div className="rd-camtag">
                <i />
                Frame from {ageWords((Date.now() - trigger.atMs) / 1000)} ago{trigger.layer != null ? ` · layer ${trigger.layer}` : ''}
              </div>
            </div>
          ) : (
            <CameraBox tile={tile} h={320} stale={greyed(fresh)} heardMs={fresh?.heardMs ?? null} onOpen={() => nav.openCamera(card.printerId ?? '')} />
          )}
        </div>
        {/* THE STRIP'S PLACE IS KEPT FROM THE FIRST FRAME OF THE ALERT. It used to appear only once the recording had loaded,
            which pushed Pause, Stop and Open camera down under a pointer already on its way: a click aimed at Open camera
            paused a live print (Mac sweep). Four fixed slots, filled as the pictures arrive. */}
        {tile && (
          <div className="rd-frames" data-testid="failure-frames" aria-busy={!t.tl}>
            {[0, 1, 2, 3].map((i) => {
              const f = t.tl?.selectedJob ? frames[i] : undefined
              return f ? (
                <div key={f.at} className={`rd-pic rd-cam${tile?.keepTop ? ' keep-top' : ''}`}>
                  <Recorded job={t.tl!.selectedJob!} at={f.at} thumb noFrame="" />
                  <div className="rd-camtag grey">
                    <i />
                    {f.timeText}
                  </div>
                </div>
              ) : (
                <div key={`slot-${i}`} className="rd-pic rd-cam" data-testid="failure-frame-slot">
                  {!t.tl && <span className="spinner" />}
                </div>
              )
            })}
          </div>
        )}
        <div className="rd-cap selectable" style={{ fontSize: 13, marginTop: 10 }}>
          {[atMs !== null ? `First seen ${clock(atMs)}.` : null, card.body].filter(Boolean).join(' ')}
        </div>
        <CardActions card={card} stateKey={printer?.state_key} nav={nav} press={press} only={FIRST_ROW} solidStop onChanged={onChanged} />
        <CardActions card={card} stateKey={printer?.state_key} nav={nav} press={press} except={FIRST_ROW} ghost={['its_fine']} onChanged={() => {
          onChanged?.()
        }} />
        <PressEnding p={press} onOpenCamera={() => nav.openCamera(card.printerId ?? '')} />
      </div>
    </div>
  )
}
