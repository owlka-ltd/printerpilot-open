// ONE wrapper and ONE lightbox for every picture in the app. An image that is drawn without going through
// `<OpensFullSize>` (or through `Picture`, which uses it) fails `__tests__/every-image-opens.test.ts`.
import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { MIN_ZOOM, panAtZoom, whatOpens, zoomAfterDoubleClick, zoomAfterPinch, zoomAfterWheel } from './openFullSize'

export function Lightbox({ src, alt, referrerPolicy, onClose }: { src: string; alt: string; referrerPolicy?: 'no-referrer'; onClose: () => void }) {
  const [zoom, setZoom] = useState(MIN_ZOOM)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const pointers = useRef(new Map<number, { x: number; y: number }>())
  const pinch = useRef<{ dist: number; zoom: number } | null>(null)
  const drag = useRef<{ x: number; y: number; px: number; py: number } | null>(null)

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        onClose()
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [onClose])

  const applyZoom = (z: number) => {
    setZoom(z)
    setPan((p) => panAtZoom(z, p))
  }
  const dist = () => {
    const [a, b] = [...pointers.current.values()]
    return Math.hypot(a.x - b.x, a.y - b.y)
  }
  const imgStyle: CSSProperties = {
    transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`,
    cursor: zoom > MIN_ZOOM ? 'grab' : 'zoom-in',
    touchAction: 'none',
    maxWidth: '96vw',
    maxHeight: '92vh',
    objectFit: 'contain',
    userSelect: 'none',
  }
  return (
    <div
      className="lightbox-back"
      role="dialog"
      aria-modal="true"
      aria-label={alt || 'Picture'}
      data-testid="lightbox"
      onClick={(e) => {
        e.stopPropagation()
        if (e.target === e.currentTarget) onClose()
      }}
      onWheel={(e) => applyZoom(zoomAfterWheel(zoom, e.deltaY))}
    >
      <button className="lightbox-close secondary" onClick={onClose} aria-label="Close picture" data-testid="lightbox-close">
        Close
      </button>
      <img
        src={src}
        alt={alt}
        referrerPolicy={referrerPolicy}
        style={imgStyle}
        draggable={false}
        onDoubleClick={() => applyZoom(zoomAfterDoubleClick(zoom))}
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture?.(e.pointerId)
          pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY })
          if (pointers.current.size === 2) pinch.current = { dist: dist(), zoom }
          else drag.current = { x: e.clientX, y: e.clientY, px: pan.x, py: pan.y }
        }}
        onPointerMove={(e) => {
          if (!pointers.current.has(e.pointerId)) return
          pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY })
          if (pointers.current.size === 2 && pinch.current) {
            applyZoom(zoomAfterPinch(pinch.current.zoom, pinch.current.dist, dist()))
          } else if (drag.current && zoom > MIN_ZOOM) {
            setPan({ x: drag.current.px + e.clientX - drag.current.x, y: drag.current.py + e.clientY - drag.current.y })
          }
        }}
        onPointerUp={(e) => {
          pointers.current.delete(e.pointerId)
          pinch.current = null
          drag.current = null
        }}
        onPointerCancel={(e) => {
          pointers.current.delete(e.pointerId)
          pinch.current = null
          drag.current = null
        }}
      />
    </div>
  )
}

/**
 * A picture that opens when clicked. `onOpen` is the screen's own way to open the 3D viewer for this thing, when it has
 * one; without it the click opens the lightbox. The click never reaches a clickable row around the picture.
 * `wrapClassName` styles the clickable shell; `className` styles the image itself.
 */
export function OpensFullSize({
  src,
  alt = '',
  className,
  wrapClassName,
  onOpen,
  resolve,
  referrerPolicy,
  loading,
  style,
  onError,
}: {
  src: string
  alt?: string
  className?: string
  wrapClassName?: string
  onOpen?: () => void
  /** Looks for the model this picture is of and opens the 3D viewer on it; answers false when none is found, and then the click opens the lightbox. */
  resolve?: () => Promise<boolean>
  referrerPolicy?: 'no-referrer'
  loading?: 'lazy'
  style?: CSSProperties
  onError?: () => void
}) {
  const [open, setOpen] = useState(false)
  const act = () => {
    if (whatOpens({ hasPicture: !!src, viewerAvailable: !!onOpen }) === 'viewer') onOpen?.()
    else if (resolve) void resolve().then((handled) => !handled && setOpen(true), () => setOpen(true))
    else setOpen(true)
  }
  return (
    <>
      <span
        role="button"
        className={`opens-full-size${wrapClassName ? ` ${wrapClassName}` : ''}`}
        aria-label={alt ? `Open picture: ${alt}` : onOpen || resolve ? 'Open this model' : 'Open this picture full size'}
        data-testid="opens-full-size"
        onClick={(e) => {
          e.stopPropagation()
          act()
        }}
      >
        {/* THE PICTURE TAKES THE FOCUS, NOT THE WRAPPER. The wrapper is `display: contents` (so it never changes the layout
            around a picture), and an element with no box can never be focused, so Tab skipped every picture and Enter
            could not open one (Mac sweep). */}
        <img
          className={className}
          src={src}
          alt={alt}
          referrerPolicy={referrerPolicy}
          loading={loading}
          style={style}
          onError={onError}
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault()
              e.stopPropagation()
              act()
            }
          }}
        />
      </span>
      {open && <Lightbox src={src} alt={alt} referrerPolicy={referrerPolicy} onClose={() => setOpen(false)} />}
    </>
  )
}
