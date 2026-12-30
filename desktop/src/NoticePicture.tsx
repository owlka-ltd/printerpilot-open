// The picture the hub froze for a notice (wave 3 c): a camera frame of the plate at that moment, or the model. A 56 px thumbnail that opens
// full size. A notice picture is DELIBERATELY a camera frame when the hub says so (asked for "is it done and did it come out"), which is why
// this does not use `Picture`, whose rows drop camera frames. It never blocks its row: no picture, a failed read, or an older hub gives
// nothing at all.
import { useEffect, useState } from 'react'
import { api } from './api'
import { OpensFullSize } from './OpensFullSize'

export function NoticePicture({ address, label }: { address: string | null | undefined; label?: string }) {
  const [src, setSrc] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    setSrc(null)
    if (address) {
      api
        .picture(address, false)
        .then((o) => live && setSrc(o.dataUrl ?? null))
        .catch(() => {})
    }
    return () => {
      live = false
    }
  }, [address])
  if (!address || !src) return null
  return (
    <span className="notice-picture" data-testid="notice-picture" style={{ display: 'inline-block', width: 56, height: 56, flex: '0 0 56px' }}>
      <OpensFullSize src={src} alt={label ?? 'Picture from the moment it happened'} style={{ width: 56, height: 56, objectFit: 'cover', borderRadius: 6 }} />
    </span>
  )
}
