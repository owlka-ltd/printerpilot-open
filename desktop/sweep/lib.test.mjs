// The DevTools socket: every question is answered or fails. No browser: a WebSocket server of a few lines stands in for one.
//   node --test desktop/sweep/lib.test.mjs   (Node 22)
import { createHash } from 'node:crypto'
import { createServer } from 'node:http'
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { Cdp } from './lib.mjs'

const server = async () => {
  const socks = []
  const srv = createServer().on('upgrade', (q, sock) => {
    const key = createHash('sha1').update(`${q.headers['sec-websocket-key']}258EAFA5-E914-47DA-95CA-C5AB0DC85B11`).digest('base64')
    sock.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${key}\r\n\r\n`)
    sock.on('error', () => {}).on('data', () => {})
    socks.push(sock)
  })
  await new Promise((ok) => srv.listen(0, '127.0.0.1', ok))
  return { srv, socks, url: `ws://127.0.0.1:${srv.address().port}` }
}

test('a connection that closes fails the open question and every later one', { timeout: 10000 }, async () => {
  const { srv, socks, url } = await server()
  const cdp = await Cdp.open(url)
  const asked = cdp.send('Runtime.evaluate')
  socks[0].destroy()
  await assert.rejects(asked, /DevTools connection .*waiting for Runtime.evaluate/)
  await assert.rejects(cdp.send('Page.enable'), /DevTools connection .*before Page.enable/)
  srv.close()
})

test('a page that never answers fails, naming the question', { timeout: 10000 }, async () => {
  const { srv, socks, url } = await server()
  const cdp = await Cdp.open(url, 200)
  await assert.rejects(cdp.send('Page.captureScreenshot'), /did not answer Page.captureScreenshot within 0.2 s/)
  socks[0].destroy()
  srv.close()
})
