// CONNECTIONS: the sites this Mac signs in to, with a status that is MEASURED and a Sign in button that opens the same sign-in
// window the MakerWorld page uses (`api.siteSignIn`). The sign-in stays on the site's own page too.
//
// The status is one real request in the Mac's own MakerWorld web session, the same session the hub's downloads use
// (`chat_fetch.rs`). A 401, a 403 or an answer that is not JSON is "Not signed in"; a request that could not be made is "Couldn't
// check"; "Signed in" needs a successful JSON answer. MakerWorld `GET /api/v1/design-service/my/favorites/listlite` answers 401
// JSON with no account (measured in a real Chrome). It is the one row: MyMiniFactory downloads are signed in to on its own page.

import { useCallback, useEffect, useState } from 'react'
import { api, message } from './api'
import { answerIsJson, answerNeedsPerson, type SessionAnswer } from './sitesLogic'

export type ConnectionState = 'checking' | 'signedIn' | 'notSignedIn' | 'couldntCheck'

export const CONNECTION_LABEL: Record<ConnectionState, string> = {
  checking: 'Checking',
  signedIn: 'Signed in',
  notSignedIn: 'Not signed in',
  couldntCheck: "Couldn't check",
}

export const MAKERWORLD_CHECK = { site: 'makerworld', origin: 'https://makerworld.com', path: '/api/v1/design-service/my/favorites/listlite' }

/** Pure: what an answer says about the sign-in. Status 0 is a request that never got an answer. */
export function classifyConnection(a: SessionAnswer): ConnectionState {
  if (a.status === 0) return 'couldntCheck'
  if (answerNeedsPerson(a)) return 'notSignedIn'
  return answerIsJson(a) ? 'signedIn' : 'couldntCheck'
}

export const DOWNLOADS_NOTE = "The assistant's downloads from MakerWorld use this computer's sign-in."
export const LAPSED_NOTE = `MakerWorld downloads will fail until you sign in again. ${DOWNLOADS_NOTE}`

export default function SiteConnections({ check = api.siteSessionFetch }: { check?: typeof api.siteSessionFetch } = {}) {
  const [state, setState] = useState<ConnectionState>('checking')
  const [signing, setSigning] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)

  const measure = useCallback(async () => {
    setState('checking')
    try {
      const a = await check(MAKERWORLD_CHECK.site, MAKERWORLD_CHECK.origin, 'GET', MAKERWORLD_CHECK.path, null)
      setState(classifyConnection(a))
    } catch {
      setState('couldntCheck')
    }
  }, [check])

  useEffect(() => {
    void measure()
  }, [measure])

  const signIn = async () => {
    if (signing) return
    setSigning(true)
    setFailure(null)
    try {
      await api.siteSignIn(MAKERWORLD_CHECK.site)
    } catch (e) {
      setFailure(message(e))
    } finally {
      setSigning(false)
    }
    void measure()
  }

  return (
    <section className="card settings-section stack" data-testid="settings-site-connections">
      <h2 className="pp-title" style={{ margin: 0 }}>
        Connections
      </h2>
      <p className="pp-caption muted" style={{ margin: 0 }}>
        The sites this computer signs in to. You sign in on the site's own page, and PrinterPilot never sees your password.
      </p>
      <div className="row-between" data-testid="connection-row-makerworld">
        <div>
          <div className="pp-body-medium">MakerWorld</div>
          <div className="pp-caption muted" data-testid="connection-status-makerworld">
            {CONNECTION_LABEL[state]}
          </div>
        </div>
        <button className="secondary" onClick={() => void signIn()} disabled={signing} data-testid="connection-signin-makerworld">
          {state === 'signedIn' ? 'Sign in again' : 'Sign in'}
        </button>
      </div>
      {state === 'notSignedIn' && (
        <div className="notice bad pp-body" role="alert" data-testid="connection-lapsed-makerworld">
          {LAPSED_NOTE}
        </div>
      )}
      {state !== 'notSignedIn' && (
        <div className="pp-caption muted" data-testid="connection-downloads-note">
          {DOWNLOADS_NOTE}
        </div>
      )}
      {state === 'couldntCheck' && <div className="pp-caption muted">Couldn't reach MakerWorld just now.</div>}
      {failure && (
        <div className="pp-caption-semi" style={{ color: 'var(--danger)' }} role="alert">
          {failure}
        </div>
      )}
      <div className="pp-caption muted">Browsing Printables, Thingiverse and MyMiniFactory needs no sign-in. MyMiniFactory downloads do need one, on its own page.</div>
    </section>
  )
}
