// The printers screen: what every machine is doing, grouped the way the phone groups it.
//
// This file renders and nothing else. The grouping, the ordering, the state words, the time-left
// sentence and whether a print can start are all decided in Rust (`status.rs`), so the phone and
// the desktop cannot drift apart by someone changing a string here.

import { useEffect, useState } from 'react'
import AddPrinter from './AddPrinter'
import { NeedsYouRows } from './NeedsYou'
import { RetryButton } from './Retry'
import PrinterDetail from './PrinterDetail'
import { CameraScreen } from './Cameras'
import { PrinterPhoto, RunningCard, StateChip } from './Hero'
import {
  api,
  cardKey,
  GROUP_HEADING_OR_NONE,
  GROUP_ORDER,
  message,
  type CameraTile,
  type Group,
  type KeptPrint,
  type ModelChoice,
  type NeedsYouItem,
  type PrinterCard,
} from './api'

/** How often to ask. The phone keeps a live stream per printer and polls every 30 seconds behind
 *  it; this app polls at 5 seconds, which is frequent enough to watch a layer counter move and
 *  cheap enough that it is not worth a second code path on day one. The hub's own stream route is
 *  the upgrade, and it is named in the README as the next thing. */
const POLL_MS = 5000
/** How often the "Next up" lines are read: the hub works out the whole queue plan for each read. */
const NEXT_UP_MS = 15000

/** A printer with nothing running: its photo as the hero, its state in a word. No camera box. */
function PlainCard({ p, onOpen }: { p: PrinterCard; onOpen: (id: string) => void }) {
  return (
    <div
      className="card printer-card openable plain-card"
      role="button"
      tabIndex={0}
      data-testid="plain-card"
      onClick={() => onOpen(p.id)}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          onOpen(p.id)
        }
      }}
    >
      <div className="hero-left">
        <PrinterPhoto p={p} />
      </div>
      <div>
        <div className="hero-head">
          <div className="printer-name">
            {p.colour && <span className="swatch" style={{ background: p.colour }} />}
            <span className="pp-headline">{p.name}</span>
          </div>
          <StateChip label={p.state_label} />
        </div>
        <div className="pp-body muted" style={{ marginTop: 3 }}>
          {p.line}
        </div>
      </div>
    </div>
  )
}

function Card(props: {
  p: PrinterCard
  onOpen: (id: string) => void
  onOpenCamera: (t: CameraTile) => void
  onOpenModel: (m: ModelChoice, scale?: number | null) => void
  onOpenKept?: (k: KeptPrint) => void
  onOpenLibrary: () => void
}) {
  const { p } = props
  return p.running ? (
    <RunningCard p={p} onOpenDetail={props.onOpen} onOpenCamera={props.onOpenCamera} onOpenModel={props.onOpenModel} onOpenKept={props.onOpenKept} onOpenLibrary={props.onOpenLibrary} />
  ) : (
    <PlainCard p={p} onOpen={props.onOpen} />
  )
}

export default function Printers({
  initialOpen = null,
  onOpenModel,
  onOpenKept,
  onOpenLibrary,
}: {
  initialOpen?: string | null
  /** A card's model render was clicked and exactly one Library model matched: open it in Make (the Models screen). */
  onOpenModel: (m: ModelChoice, scale?: number | null) => void
  /** The hub kept the print's G-code but no model is linked: open the kept file in Make. */
  onOpenKept?: (k: KeptPrint) => void
  /** "Open Make anyway": the Models screen with nothing chosen. */
  onOpenLibrary: () => void
}) {
  const [cards, setCards] = useState<PrinterCard[] | null>(null)
  const [needsYou, setNeedsYou] = useState<NeedsYouItem[]>([])
  // Bumped by a Needs-you button that changed something, so the screen reads the printers again straight away.
  const [refresh, setRefresh] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [open, setOpen] = useState<string | null>(initialOpen)
  const [adding, setAdding] = useState(false)
  const [camera, setCamera] = useState<CameraTile | null>(null)
  // "Next up: <job>" per printer, from the hub's forecast. A READ, slower than the cards because the hub works the
  // whole plan out for it; an older hub or a failed read leaves the line off (never a made-up one).
  const [nextUp, setNextUp] = useState<Record<string, string>>({})
  useEffect(() => {
    let live = true
    const tick = () =>
      api
        .queueNextUp()
        .then((rows) => live && setNextUp(Object.fromEntries(rows.map((r) => [r.printerId, r.name]))))
        .catch(() => {})
    void tick()
    const id = setInterval(tick, NEXT_UP_MS)
    return () => {
      live = false
      clearInterval(id)
    }
  }, [])

  useEffect(() => {
    let live = true
    const tick = async () => {
      try {
        const next = await api.printersScreen()
        if (!live) return
        setCards(next.cards)
        setNeedsYou(next.needsYou)
        setError(null)
      } catch (e) {
        if (!live) return
        // KEEP THE LAST GOOD ANSWER ON SCREEN. A hiccup in one poll must not blank a screen he
        // is watching a print on -- the error goes above the list and the numbers stay put,
        // going stale rather than going away.
        setError(message(e))
      }
    }
    void tick()
    const id = setInterval(tick, POLL_MS)
    return () => {
      live = false
      clearInterval(id)
    }
  }, [refresh])

  if (camera) return <CameraScreen tile={camera} onClose={() => setCamera(null)} />
  if (adding) return <AddPrinter onClose={() => setAdding(false)} />
  if (open !== null) return <PrinterDetail printerId={open} onBack={() => setOpen(null)} />

  if (cards === null && error === null) {
    return (
      <div className="empty muted pp-body">
        <span className="spinner" /> <div style={{ marginTop: 10 }}>Asking your hub what the printers are doing…</div>
      </div>
    )
  }

  const byGroup = (g: Group) => (cards ?? []).filter((c) => c.group === g)

  return (
    <>
      <div className="page-head">
        <h1 className="pp-large-title" style={{ margin: 0 }}>
          Printers
        </h1>
        <div className="ask-actions">
        {cards && (
          <span className="pp-caption muted">
            {/* DISTINCT ids, not cards. A printer in two groups has two cards, so counting
                cards would tell him he owns four printers when he owns three. */}
            {(() => {
              const n = new Set(cards.map((c) => c.id)).size
              return n === 1 ? '1 printer' : `${n} printers`
            })()}
          </span>
        )}
          <button className="secondary" onClick={() => setAdding(true)} data-testid="add-printer">
            Add printer
          </button>
        </div>
      </div>

      {error && (
        <div className="notice bad pp-body" style={{ marginBottom: 16 }} role="alert">
          {error}
          {cards && cards.length > 0 && (
            <div className="pp-caption muted" style={{ marginTop: 6 }}>
              The numbers below are the last ones your hub sent.
            </div>
          )}
          <RetryButton onRetry={() => setRefresh((n) => n + 1)} testId="printers-retry" />
        </div>
      )}

      {cards && cards.length === 0 && (
        <div className="empty muted pp-body">
          No printers are set up on this hub yet.
          <div className="pp-caption" style={{ marginTop: 8 }}>
            Add one with “Add printer”, or on your phone, and it will appear here.
          </div>
        </div>
      )}

      {GROUP_ORDER.map((g) => {
        // NEEDS YOU, AS ON THE PHONE: a row per problem with the buttons that fix it, then the full card for a print that
        // has stopped with its job still loaded (paused, or failed). A printer printing with a warning keeps its card
        // under On track, and a problem with no print (an idle printer's alert, a lost contact) is a row alone.
        const rows = g === 'needsYou' ? byGroup(g).filter((c) => c.stopped_with_job) : byGroup(g)
        const items = g === 'needsYou' ? needsYou : []
        if (rows.length === 0 && items.length === 0) return null
        const heading = GROUP_HEADING_OR_NONE[g]
        return (
          <section key={g}>
            {/* "Offline" has no heading of its own: the phone puts offline printers under the
                "Ready" heading as a different-looking row, and because `offline` is last in
                GROUP_ORDER it lands directly beneath Ready's rows here too. */}
            {heading && (
              <h2 className={`group-heading${g === 'needsYou' ? ' needs-you' : ''}`}>{heading}</h2>
            )}
            {items.length > 0 && (
              <NeedsYouRows
                items={items}
                cameraOf={(id) => (cards ?? []).find((c) => c.id === id && c.camera)?.camera ?? null}
                onOpen={setOpen}
                onOpenCamera={setCamera}
                onChanged={() => setRefresh((n) => n + 1)}
              />
            )}
            <div className="stack" style={items.length > 0 && rows.length > 0 ? { marginTop: 12 } : undefined}>
              {rows.map((p) => (
                // Keyed by group AND id: a printing printer carrying a warning appears in both
                // "Needs you" and "On track", so the same id legitimately shows up twice.
                <div key={cardKey(p)}>
                  <Card p={p} onOpen={setOpen} onOpenCamera={setCamera} onOpenModel={onOpenModel} onOpenKept={onOpenKept} onOpenLibrary={onOpenLibrary} />
                  {nextUp[p.id] && (
                    <div className="pp-caption muted next-up selectable" data-testid={`next-up-${p.id}`}>
                      Next up: {nextUp[p.id]}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </section>
        )
      })}
    </>
  )
}
