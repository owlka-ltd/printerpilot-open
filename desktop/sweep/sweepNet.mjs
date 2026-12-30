// Loopback only, in the sweep's browser too. Site cards carry the sites' own picture addresses (a CDN on the internet);
// the made-up workshop answers the hub's site calls from recorded pages, but Chrome would still try to fetch those
// pictures. `loopbackOnly(s)` makes Chrome refuse every request that is not to 127.0.0.1 / localhost (or a data:/blob:
// URL), and returns the list of what it refused, so a script can say how many it stopped.
export async function loopbackOnly(s) {
  const refused = []
  s.cdp.on((m) => {
    if (m.method !== 'Fetch.requestPaused') return
    const { requestId, request } = m.params
    let local = false
    try {
      const u = new URL(request.url)
      local = ['127.0.0.1', 'localhost', '[::1]'].includes(u.hostname) || ['data:', 'blob:'].includes(u.protocol)
    } catch {
      local = false
    }
    if (local) void s.cdp.send('Fetch.continueRequest', { requestId }).catch(() => {})
    else {
      refused.push(request.url)
      void s.cdp.send('Fetch.failRequest', { requestId, errorReason: 'BlockedByClient' }).catch(() => {})
    }
  })
  await s.cdp.send('Fetch.enable', { patterns: [{ urlPattern: '*' }] })
  return refused
}
