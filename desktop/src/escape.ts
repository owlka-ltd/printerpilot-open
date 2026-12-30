// ESCAPE CLOSES THE TOPMOST DIALOG OR OVERLAY, everywhere (real-maker check: Escape did not close the New reel box or
// the camera). One handler for the whole app instead of one per dialog: about forty dialogs had none.
//
// What it presses is that dialog's OWN close or cancel control, so it does exactly what a click on it does and nothing a
// dialog does not already offer. It never presses a confirm, a Do it, a Delete or a Start: only a control marked
// `data-escape-close`, one labelled "Close…", or one whose words are a plain way out (Close, Cancel, Not now, Don't,
// Keep it). A dialog with none of those is left open.
//
// A component that handles Escape itself (the print sheet, the panels, the viewer…) calls `preventDefault()`, and this
// handler then stands aside, so nothing is closed twice. Escape inside a text field that uses it (renaming) does too.
//
// THREAT MODEL: accidents (an overlay with no way out by keyboard). Not a focus trap or an accessibility framework.

/** The open overlays, most recent last. */
const SCOPES = '[role="dialog"], [role="alertdialog"], [data-escape-scope]'
const WAY_OUT = new Set(['close', 'cancel', 'not now', "don't", 'don’t', 'keep it', 'close camera'])

/** Closed dialogs are unmounted; one kept in the page is hidden. */
function visible(el: Element): boolean {
  return el.isConnected && !el.closest('[hidden], [aria-hidden="true"]')
}

/** The control Escape presses in this overlay, or null. Exported for the test. */
export function wayOut(scope: Element): HTMLElement | null {
  const marked = scope.querySelector<HTMLElement>('[data-escape-close]')
  if (marked) return marked
  const buttons = Array.from(scope.querySelectorAll<HTMLElement>('button, [role="button"]')).filter(
    (b) => !(b as HTMLButtonElement).disabled && b.closest(SCOPES) === scope,
  )
  const byLabel = buttons.find((b) => /^close\b/i.test(b.getAttribute('aria-label') ?? ''))
  if (byLabel) return byLabel
  return buttons.find((b) => WAY_OUT.has((b.textContent ?? '').trim().toLowerCase())) ?? null
}

/** The topmost open overlay: the last one in the page (dialogs are drawn after what they cover). */
export function topScope(doc: Document = document): Element | null {
  const all = Array.from(doc.querySelectorAll(SCOPES)).filter(visible)
  return all.length ? all[all.length - 1] : null
}

export function onEscape(e: KeyboardEvent): void {
  if (e.key !== 'Escape' || e.isComposing) return
  // The overlay is chosen NOW (before any other handler's close re-renders the page), and pressed once the event has
  // finished: a component's own handler may run later in the same event (listeners on `window` fire after this one),
  // and its `preventDefault()` means it has dealt with it.
  const scope = topScope()
  const b = scope ? wayOut(scope) : null
  if (!b) return
  setTimeout(() => {
    if (!e.defaultPrevented && b.isConnected) b.click()
  }, 0)
}

/** Installs the handler once; returns its removal. */
export function installEscape(target: Document = document): () => void {
  target.addEventListener('keydown', onEscape)
  return () => target.removeEventListener('keydown', onEscape)
}
