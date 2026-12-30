// THE MAC AS THE BROWSER, for MakerWorld's "Mine" lists (likes, collections, downloads). The Mac mirror of the phone's
// `SiteSession.run`: when the hub answers 409 `fetch_via_client`, the ONE request it names is made in the customer's own
// MakerWorld web session (a hidden page of the site's own origin, Rust side: `site_session.rs`), and the raw answer goes
// back to the hub's `/normalise` to become the same cards / collections the hub makes for everything else.
//
// WHAT THIS NEVER DOES: see or store a password (the customer signs in on MakerWorld's own page in its own window), answer a
// bot check, or retry one. A 401/403 or an answer that is not data means the site wants a PERSON: the caller shows a sign-in
// button. Nothing here is required to use the app: without it MakerWorld is browsed exactly as before.

import { api, message } from './api'
import { answerIsJson, answerNeedsPerson, interpret, type SessionAnswer, type SiteResult } from './sitesLogic'

export type MineOutcome<T> =
  | { kind: 'ok'; data: T }
  /** The site wants the customer signed in. Never "nothing here": a signed-out session is not an empty list. */
  | { kind: 'signIn'; sentence: string }
  | Exclude<SiteResult<T>, { kind: 'ok' } | { kind: 'viaClient' }>

export interface SessionRequest {
  site: string
  origin: string
  method: string
  path: string
  body: string | null
}

export interface SessionDeps {
  /** One request in the site's own session. Rejects with a sentence when the page could not be loaded or did not answer. */
  fetch: (req: SessionRequest) => Promise<SessionAnswer>
  /** `POST /v1/sites/{site}/normalise`. */
  normalise: (site: string, kind: string, payload: unknown, context: unknown) => Promise<SiteResult<unknown>>
}

export const liveDeps: SessionDeps = {
  fetch: (req) => api.siteSessionFetch(req.site, req.origin, req.method, req.path, req.body),
  normalise: async (site, kind, payload, context) => {
    const r = await api.sitesCall('POST', `/v1/sites/${site}/normalise`, { kind, payload, context: context ?? {} })
    return interpret(r.status, r.body, site)
  },
}

export const signInSentence = (title: string, what: string) => `Sign in to ${title} to see your ${what}.`

/** Runs a hub answer, making the `fetch_via_client` request in the customer's own session when the hub asked for it. */
export async function runViaSession<T>(
  title: string,
  what: string,
  r: SiteResult<T>,
  deps: SessionDeps = liveDeps,
): Promise<MineOutcome<T>> {
  if (r.kind === 'ok') return r
  if (r.kind !== 'viaClient') return r
  const f = r.fetch
  if (!f || !r.normalise) return { kind: 'error', sentence: `${title} gave an answer this app doesn't know how to read. Open it on ${title} instead.` }
  let answer: SessionAnswer
  try {
    answer = await deps.fetch({ site: f.site, origin: f.origin, method: f.method || 'GET', path: f.path, body: f.body ?? null })
  } catch (e) {
    return { kind: 'error', sentence: message(e) }
  }
  if (answer.status === 0) return { kind: 'error', sentence: `${title} didn't load. Check this computer's connection.` }
  if (answerNeedsPerson(answer)) return { kind: 'signIn', sentence: signInSentence(title, what) }
  // Not a person question (a 404 or a 5xx from the site): said as the site's error.
  if (!answerIsJson(answer)) return { kind: 'error', sentence: `${title} answered with an error (${answer.status}).` }
  const normalised = await deps.normalise(f.site, r.normalise, JSON.parse(answer.text), r.context)
  if (normalised.kind === 'viaClient') return { kind: 'error', sentence: `${title} wants this fetched again, which this app does not do twice.` }
  return normalised as MineOutcome<T>
}

/** What "Print this" / "Add to Library" gets back from the customer's own MakerWorld session: the file's signed link, a
 *  sign-in the site wants first, or a sentence. */
export type DownloadLink = { kind: 'ok'; url: string } | { kind: 'signIn'; sentence: string } | { kind: 'error'; sentence: string }

export const downloadSignInSentence = (title: string) =>
  `${title} only lets a signed-in account download. Sign in to ${title} once here and PrinterPilot adds the file.`

/** THE DOWNLOAD HAND-OVER, the Mac mirror of the phone's `SiteSession.makerWorldDownloadURL`. The hub answered `/add` with a
 *  409 `fetch_via_client` of kind `download`: make that ONE request in the customer's own MakerWorld session and read the
 *  signed file link out of the answer (straight from it, or through the hub's `/normalise` kind `download` when it is
 *  wrapped). The caller then asks `/add` once more with `download_url`. Never retried; a signed-out session is a sign-in
 *  button, never a failed add. The hub still checks the link is on MakerWorld's own file hosts before downloading it. */
export async function downloadLinkViaSession(
  title: string,
  r: Extract<SiteResult<unknown>, { kind: 'viaClient' }>,
  deps: SessionDeps = liveDeps,
): Promise<DownloadLink> {
  const f = r.fetch
  if (!f) return { kind: 'error', sentence: `${title} gave an answer this app doesn't know how to read. Open it on ${title} instead.` }
  let answer: SessionAnswer
  try {
    answer = await deps.fetch({ site: f.site, origin: f.origin, method: f.method || 'GET', path: f.path, body: f.body ?? null })
  } catch (e) {
    return { kind: 'error', sentence: message(e) }
  }
  if (answer.status === 0) return { kind: 'error', sentence: `${title} didn't load. Check this computer's connection.` }
  if (answerNeedsPerson(answer)) return { kind: 'signIn', sentence: downloadSignInSentence(title) }
  if (!answerIsJson(answer)) return { kind: 'error', sentence: `${title} answered with an error (${answer.status}).` }
  const raw = JSON.parse(answer.text) as unknown
  const direct = raw && typeof raw === 'object' ? (raw as Record<string, unknown>).url : undefined
  if (typeof direct === 'string' && direct.startsWith('https://')) return { kind: 'ok', url: direct }
  const noFile = `${title} didn't give a file for that print profile. Open it on ${title} to download it there.`
  const n = await deps.normalise(f.site, 'download', raw, r.context)
  if (n.kind === 'unavailable' || n.kind === 'error') return { kind: 'error', sentence: n.sentence || noFile }
  if (n.kind !== 'ok') return { kind: 'error', sentence: noFile }
  const d = (n.data ?? {}) as Record<string, unknown>
  const url = d.download_url ?? d.url
  return typeof url === 'string' && url.startsWith('https://') ? { kind: 'ok', url } : { kind: 'error', sentence: noFile }
}
