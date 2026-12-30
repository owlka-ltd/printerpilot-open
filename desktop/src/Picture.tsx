// THE PICTURE OF A PRINT OR FILE. Mirrors the phone's FilePicture: the hub decides which picture (print_picture.py: the slicer's
// thumbnail, the printer's copy, the last camera frame, else a sentence) and this only draws it.
//
// A camera frame is NEVER a row picture: an older hub that still answers source "camera" gets the neutral model placeholder, and
// there is no camera badge. Every picture opens when clicked: the 3D viewer through `onOpen` where the screen has one, else the
// full-size lightbox (`OpensFullSize`). A tile with no picture shows the kind and, where there is room, the hub's reason. Never
// an anonymous box.
import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { api, type PictureOut } from './api'
import { rowPicture } from './openFullSize'
import { OpensFullSize } from './OpensFullSize'
import { hintFromAddress, resolveModel, type ModelHint, type ResolverDeps } from './modelResolver'
import { ViewerSheet } from './Viewer'
import type { ViewerSource } from './api'

/** The two reads the resolver needs, over the Tauri commands. */
export const resolverDeps: ResolverDeps = {
  printFiles: (printerId, file, startedAt) => api.printFilesRead(printerId, file, startedAt),
  modelForPrint: (printerId, file) => api.modelForPrint(printerId, file),
}

export type PictureAddress =
  | { print: string }
  | { printerJob: string }
  | { queued: string }
  | { address: string }
  /** A picture the window has already drawn itself (a design's model): the address is the image. */
  | { drawn: string }
  | { path: string; hasThumbnail?: boolean }
  /** A file stored ON a printer (`GET /v1/printers/{id}/files/thumbnail?path=`, via Rust's `printer_file_picture`). */
  | { printerFile: { printerId: string; path: string } }

export function addressOf(a: PictureAddress): string | null {
  if ('print' in a) return `/v1/prints/${encodeURIComponent(a.print)}/picture`
  if ('printerJob' in a) return `/v1/printers/${encodeURIComponent(a.printerJob)}/job/picture`
  if ('queued' in a) return `/v1/queue/${encodeURIComponent(a.queued)}/picture`
  if ('address' in a) return a.address
  return null
}

// STABLE PICTURES. The hub decides the order -- the model render first, the camera only as a last resort -- and this only
// draws it. What this guarantees is that a tile NEVER blanks or changes source on a refresh: the last good image stays on
// screen while the next one is fetched, and a refetch that fails or comes back empty does not replace it. The last good
// answer is also remembered per address and size, so a tile that is remounted (the list re-renders, a row is reselected)
// starts from it instead of from an empty box.
/** While the hub answers 202 (fetching the file, drawing the model) the tile asks again this often, this many times. */
export const PENDING_RETRY_MS = 5000
export const PENDING_MAX_TRIES = 60
const lastGood = new Map<string, PictureOut>()

/** What a tile should show after `incoming` arrives while `previous` is on screen. Pure, so the rule is one place. */
export function keepLastGood(previous: PictureOut | null, incoming: PictureOut): PictureOut {
  return incoming.dataUrl || !previous?.dataUrl ? incoming : previous
}

export function Picture({
  of,
  kind,
  large = false,
  onReason,
  onOpen,
  hint,
  opensItself = false,
}: {
  of: PictureAddress
  kind?: string | null
  large?: boolean
  onReason?: (why: string | null) => void
  /** The screen's own way to open the 3D viewer for this picture; absent means the lightbox. */
  onOpen?: () => void
  /** What this picture is a picture of, when the screen knows (a print: its printer and file name). Without one, the address
   *  gives it where it can (a `path`, a `printerFile`); the rest open the lightbox. `null` says "nothing to look for". */
  hint?: ModelHint | null
  /** True ONLY where the picture sits inside a control that already opens something bigger (Hero's render button). */
  opensItself?: boolean
}) {
  const key = JSON.stringify(of) + (large ? 'L' : 'S')
  const [out, setOut] = useState<PictureOut | null>(() => lastGood.get(key) ?? null)
  const [viewing, setViewing] = useState<{ source: ViewerSource; printerId: string | null } | null>(null)
  const effectiveHint = hint !== undefined ? hint : hintFromAddress('path' in of ? { path: of.path } : 'printerFile' in of ? { printerFile: of.printerFile } : {})
  // ONE rule for "does this open the 3D viewer" (modelResolver.ts). A screen with its own `onOpen` keeps it.
  const resolve =
    !onOpen && effectiveHint
      ? async () => {
          const r = await resolveModel(effectiveHint, resolverDeps)
          if (r.kind !== 'viewer') return false
          setViewing({ source: r.source, printerId: r.printerId })
          return true
        }
      : undefined

  useEffect(() => {
    let live = true
    let timer: ReturnType<typeof setTimeout> | undefined
    // Never setOut(null) here: keep whatever is showing (for this same tile) until the answer is in.
    setOut(lastGood.get(key) ?? null)
    const address = addressOf(of)
    const askOnce = (): Promise<PictureOut> =>
      'drawn' in of
        ? Promise.resolve({ dataUrl: of.drawn, source: 'drawn', reason: null })
        : address
        ? api.picture(address, large)
        : 'printerFile' in of
          ? api.printerFilePicture(of.printerFile.printerId, of.printerFile.path)
          : 'path' in of && of.hasThumbnail !== false
            ? // The picture inside the file, else the one the hub DRAWS of the model (an STL, an unsliced 3MF): the hub
              // answers `pending` while drawing, and the retry below asks again until the render lands.
              api.filePicture(of.path, large)
            : Promise.resolve({ dataUrl: null, source: null, reason: 'This kind of file cannot carry a picture.' })
    const attempt = (n: number) => {
      askOnce()
        .then((raw) => {
          if (!live) return
          const o = rowPicture(raw)
          const shown = keepLastGood(lastGood.get(key) ?? null, o)
          if (shown.dataUrl) lastGood.set(key, shown)
          setOut(shown)
          // 202: the hub is still getting the file or drawing the model. Show its reason, keep any good picture, ask again.
          if (o.pending && !o.dataUrl && n < PENDING_MAX_TRIES) {
            onReason?.(o.reason)
            timer = setTimeout(() => attempt(n + 1), PENDING_RETRY_MS)
            return
          }
          onReason?.(shown.dataUrl ? null : shown.reason)
        })
        .catch(() => {
          if (!live) return
          // A failed refresh leaves a good picture alone; only a tile with nothing says the hub could not.
          const good = lastGood.get(key)
          if (good) {
            setOut(good)
            return
          }
          const o = { dataUrl: null, source: null, reason: 'The hub could not give a picture just now.' }
          setOut(o)
          onReason?.(o.reason)
        })
    }
    attempt(1)
    return () => {
      live = false
      if (timer) clearTimeout(timer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])

  const cls = `thumb${large ? ' large' : ''}`
  if (out?.dataUrl) {
    return (
      <span className={`${cls} has-picture`} data-testid="file-picture" data-source={out.source ?? ''}>
        {opensItself ? <img src={out.dataUrl} alt="" /> : <OpensFullSize src={out.dataUrl} onOpen={onOpen} resolve={resolve} />}
        {viewing &&
          createPortal(
            <div onClick={(e) => e.stopPropagation()}>
              <ViewerSheet source={viewing.source} printerId={viewing.printerId} onClose={() => setViewing(null)} />
            </div>,
            document.body,
          )}
      </span>
    )
  }
  // Still asking: a quiet empty tile, no kind icon (that is only for when the hub says there is no picture).
  // The hub is still getting it (202, and nothing good to show yet): a quiet tile, never the kind icon or "missing".
  if (!out || (out.pending && !out.dataUrl)) return <span className={`${cls} loading`} data-testid="file-picture-loading" aria-busy="true" title={out?.reason ?? ""} />
  return (
    <span className={`${cls} kind`} data-testid="file-picture-missing" title={out?.reason ?? ''}>
      <svg className="cube" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
        <path d="M12 2.5 3.5 7v10L12 21.5 20.5 17V7zM3.5 7 12 11.5 20.5 7M12 11.5v10" />
      </svg>
      {kind ?? '?'}
      {large && out.reason && <span className="pp-caption muted reason">{out.reason}</span>}
    </span>
  )
}
