// Chat on the Mac, against the made-up workshop (docs/ACTIONS.md: the rows whose "Proved by" names SweepMacChat).
// Each row is claimed with covers(...) only after the assertions that prove it.
//
// THE WORLD IT NEEDS (all in tools/workshop, none of it in the hub's code):
//   * the stand-in AI (`fake_llm.py`): "stop the dragon" makes it ask for `printer_command stop`, which the real hub turns into
//     a Do it / Not now proposal; "take your time" makes that one answer wait PP_WORKSHOP_LLM_SLOW_S (45) seconds;
//   * two older seeded conversations (`seed.py`, `seed_chat_extras`): tool work + an Owlka "approved but not run" note with
//     Retry + a hand-over to Owlka sent 40 minutes ago; and devd's picture + its release question with option buttons;
//   * a stand-in Owlka card server (`fake_owlka.py`) whose task reports a script changes (`POST /__owlka/task`), read by the
//     hub's own Owlka watch every 15 s;
//   * the hub made unreachable and brought back (`POST /__hub/down`, `/__hub/up`: the process stopped, its port refusing);
//   * "Open in Owlka" on a Mac with no Owlka (`POST /__sweep/absent` on the bridge: the real command's own words).
//
// NOT CLAIMED HERE (and why), so the actions check names them as unproved rather than this file pretending:
//   mac.chat.send       "a follow-up queues": only the Claude Code session engine takes a follow-up into a running turn
//                       (`claude_tab/service.py` `start`: the step loop the workshop's stand-in AI runs on refuses it with
//                       409 by design, and the engine needs the `claude` program, which the workshop refuses). Everything
//                       else in the row is exercised below (send at once, the reply, Stop, Enter), and the follow-up is shown
//                       to be KEPT, not lost.
//   (mac.ask.why, mac.ask.search and mac.design.ask are proved by SweepMacAsk since the Make doors came back.)
import { readFileSync, writeFileSync, mkdtempSync, existsSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { sweep } from './lib.mjs'

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const COMPOSER = { label: 'Type your message' }
const SEND = { label: 'Send' }
const TABS = '[data-testid="chat-list"] [role="tab"]'
const MAX = 'sv08-max'
const QUEUE_TAB = "Make the queue page show each print's time"
const DEVD_TAB = 'Fix the queue times on my phone'
const TASK = 'task-madeup-1'

const body = (s) => s.eval('document.body.innerText')
const tabLabels = (s) => s.eval(`[...document.querySelectorAll('${TABS}')].map((e) => e.innerText.trim())`)
const composerText = (s) => s.eval(`document.querySelector('textarea[aria-label="Type your message"]').value`)
const failure = async (s) => ((await s.count({ testid: 'chat-failure' })) ? s.text({ testid: 'chat-failure' }) : '')
const threads = async (s) => (await s.hub('GET', '/v1/chat/threads')).json
const threadList = (j) => (Array.isArray(j) ? j : j?.threads ?? [])
const llmCalls = (s) => {
  const p = join(s.workshopOut, 'llm_calls.jsonl')
  return existsSync(p) ? readFileSync(p, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l)) : []
}
const owlkaCalls = (s) => {
  const p = join(s.workshopOut, 'owlka_calls.jsonl')
  return existsSync(p) ? readFileSync(p, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l)) : []
}
const openTab = async (s, label) => {
  const i = (await tabLabels(s)).findIndex((l) => l.includes(label))
  s.check(i >= 0, `no conversation tab "${label}" (tabs: ${(await tabLabels(s)).join(' | ')})`)
  await s.click({ css: TABS, index: i })
  await s.until(async () => s.eval(`[...document.querySelectorAll('${TABS}')].some((e) => e.getAttribute('aria-selected') === 'true' && e.innerText.includes(${JSON.stringify(label)}))`), `the "${label}" tab never became the open one`)
  await s.settle()
}
const sendWords = async (s, words, how = 'click') => {
  await s.type(COMPOSER, words)
  if (how === 'enter') await s.key('Enter')
  else await s.click(SEND)
}
const said = async (s, words, timeout = 30000) =>
  s.until(async () => (await body(s)).includes(words), `the transcript never showed "${words}"`, timeout)

await sweep(import.meta.url, async (s) => {
  await s.waitFor({ testid: 'printers-home' }, { timeout: 30000 })

  // ------------------------------------------------------------ open: a start screen, every conversation as a tab
  await s.click({ testid: 'nav-chat' })
  await s.waitFor({ testid: 'chat' }, { timeout: 20000 })
  await s.settle()
  await s.until(async () => (await tabLabels(s)).length >= 4, 'Chat did not list the four workshop conversations')
  const first = await body(s)
  s.check(first.includes('Ask about your printers, a print that went wrong, or a file.'), 'Chat did not open on its start screen')
  s.check((await s.count(COMPOSER)) === 1 && (await s.count(SEND)) === 1, 'the start screen has no composer')
  await s.shot('open-start-screen')
  console.log(`  tabs: ${(await tabLabels(s)).join(' | ')}`)

  // Owlka's look: a tab strip, YOU / CLAUDE blocks, a composer with photos and files, inline cards.
  await openTab(s, 'How is the dragon getting on?')
  await s.waitFor({ testid: 'chat-customer' })
  await s.waitFor({ testid: 'chat-assistant' })
  s.check((await s.text({ css: '[data-testid="chat-customer"] .who' })) === 'YOU', 'his words are not under YOU')
  s.check((await s.text({ css: '[data-testid="chat-assistant"] .who' })) === 'CLAUDE', 'the reply is not under CLAUDE')
  s.check((await s.count({ label: 'Add a photo' })) === 1 && (await s.count({ label: 'Attach a file or photo' })) === 1, 'the composer has no photo and file buttons')
  s.check((await s.count({ css: '[role="tablist"][aria-label="Conversations"]' })) === 1, 'there is no tab strip')
  // Clicking the conversation takes the focus out of the box (the Mac's "tap dismisses the keyboard").
  await s.click(COMPOSER)
  s.check(await s.eval(`document.activeElement?.getAttribute('aria-label') === 'Type your message'`), 'the box did not take the focus')
  await s.click({ css: '[data-testid="chat-assistant"] .said' })
  s.check(await s.eval(`document.activeElement?.getAttribute('aria-label') !== 'Type your message'`), 'clicking the conversation left the focus in the box')
  await s.shot('conversation-you-claude')

  // ------------------------------------------------------------ send: in the transcript at once (100 ms), the reply follows
  let llm0 = llmCalls(s).length
  await s.type(COMPOSER, 'How is the newt doing?')
  const sendMs = await s.tapFast(SEND)
  await s.waitFor({ testid: 'chat-pending' })
  s.check((await s.text({ testid: 'chat-pending' })).includes('How is the newt doing?'), 'the sent words are not in the transcript')
  s.check((await composerText(s)) === '', 'the box still holds the sent words')
  await s.shot('sent-pending')
  await said(s, 'The four-colour newt is printing on the Snapmaker U1 now.')
  s.check(llmCalls(s).length > llm0, 'the reply did not come from the workshop AI')
  s.check((await failure(s)) === '', `a failure showed after a good send: ${await failure(s)}`)
  await s.shot('reply')
  s.covers('user.resp.chat-send-100ms')
  console.log(`  Send -> in the transcript: ${sendMs} ms`)

  // Enter sends.
  await sendWords(s, 'Why did the garage printer stop?', 'enter')
  await said(s, 'Load more filament, then press Resume.')
  await s.shot('enter-sends')

  // ------------------------------------------------------------ Stop stops a reply that is being worked on
  const before = await body(s)
  await sendWords(s, 'Take your time and look at every printer')
  await s.waitFor({ testid: 'chat-stop' }, { timeout: 10000 })
  await s.waitForText('The assistant is working on it')
  // A follow-up typed while it works is never lost (the workshop's AI cannot take it into the running turn; see the header).
  await sendWords(s, 'And the Voron too')
  await s.until(async () => (await failure(s)) !== '' || (await body(s)).split('And the Voron too').length > 2, 'the follow-up neither went nor said why', 15000)
  const followFail = await failure(s)
  if (followFail) {
    s.check((await composerText(s)).includes('And the Voron too'), `the follow-up was refused AND its words were lost: ${followFail}`)
    console.log(`  follow-up while working: kept in the box, "${followFail}"`)
  }
  await s.shot('working-follow-up')
  await s.click({ testid: 'chat-stop' })
  await s.waitFor({ testid: 'chat-stop' }, { gone: true, timeout: 20000 })
  const thread = threadList(await threads(s)).find((t) => (t.title ?? '').startsWith('How is the dragon'))
  s.check(thread && thread.status !== 'running', `the hub still says the conversation is working after Stop (${thread?.status})`)
  s.check(!(await body(s)).includes('Five printers are set up') || before.includes('Five printers are set up'), 'the stopped reply was written anyway')
  await s.shot('stopped')
  console.log(`  after Stop: ${(await s.eval(`document.querySelector('.chat-transcript')?.innerText.slice(-200)`))?.replace(/\s+/g, ' ')}`)
  // Clear the kept follow-up from the box.
  if (followFail) await s.type(COMPOSER, '')

  // ------------------------------------------------------------ a request taking long: no failure while it works
  // The app's own timeouts on this path (read from the source the bridge was built from): the answer is POLLED with no
  // give-up time (`chat_wait_for_answer` holds no deadline), each poll is a short request with the 900 s chat ceiling
  // (`assistant::FLOOR_WAIT`), and nothing in Chat.tsx times a send out. So a 45 s answer crosses every ordinary ceiling
  // (15 s and 30 s requests) on the real path, and the code shows none under 10 minutes applies.
  const lib = readFileSync(join(ROOT, 'desktop/src-tauri/src/lib.rs'), 'utf8')
  const wait = lib.slice(lib.indexOf('async fn chat_wait_for_answer'), lib.indexOf('async fn chat_stop('))
  s.check(wait.length > 200 && !/elapsed|Instant|timeout|deadline/i.test(wait.replace(/\/\/.*$/gm, '')), 'chat_wait_for_answer has a give-up time')
  const floor = Number(/pub const FLOOR_WAIT: Duration = Duration::from_secs\((\d+)\)/.exec(readFileSync(join(ROOT, 'desktop/src-tauri/src/assistant.rs'), 'utf8'))?.[1])
  s.check(floor >= 600, `the chat request ceiling is ${floor} s, under 10 minutes`)
  s.check(/fn chat_call[\s\S]{0,400}assistant::FLOOR_WAIT/.test(lib), 'chat requests do not use the FLOOR_WAIT ceiling')
  const chatTsx = readFileSync(join(ROOT, 'desktop/src/Chat.tsx'), 'utf8')
  s.check(!/setTimeout\([^)]*send|AbortController|timeout/i.test(chatTsx.replace(/\/\/.*$/gm, '')), 'Chat.tsx times a send out')
  await s.click({ testid: 'chat-new' })
  await s.settle()
  const t0 = Date.now()
  await sendWords(s, 'Take your time: how is the dragon?')
  await s.waitFor({ testid: 'chat-pending' })
  let longFailed = ''
  while (Date.now() - t0 < 120000) {
    const f = await failure(s)
    const st = (await s.count({ testid: 'chat-status' })) ? await s.text({ testid: 'chat-status' }) : ''
    if (f || /not come back|interrupted|could not answer/i.test(st)) {
      longFailed = f || st
      break
    }
    if ((await body(s)).includes('it is a bit under half way and looks fine on the camera')) break
    await sleep(1000)
  }
  const tookS = Math.round((Date.now() - t0) / 1000)
  s.check(!longFailed, `a long request showed a failure after ${tookS} s: ${longFailed}`)
  s.check((await body(s)).includes('it is a bit under half way and looks fine on the camera'), 'the long request never answered')
  s.check(tookS >= 40, `the "long" answer came back in ${tookS} s: the workshop did not hold it`)
  await s.shot('long-request-answered')
  s.covers('user.chat.no-short-timeout')
  console.log(`  long request answered after ${tookS} s with nothing failing`)

  // ------------------------------------------------------------ hub unreachable: Not sent, words kept, sent again
  await s.workshopControl('/__hub/down')
  await s.click({ testid: 'chat-new' }).catch(() => {})
  await sendWords(s, 'Is the bed still hot on the Voron?')
  await s.waitFor({ testid: 'chat-failure' }, { timeout: 30000 })
  const notSent = await failure(s)
  s.check(/^Not sent\./.test(notSent) && notSent.includes('Your message is still here.'), `the failure does not say Not sent: "${notSent}"`)
  s.check((await composerText(s)).includes('Is the bed still hot on the Voron?'), 'the unsent message left the box')
  s.check(!(await s.disabled(SEND)), 'Send is not there to send it again')
  await s.shot('hub-unreachable-not-sent')
  await s.workshopControl('/__hub/up')
  await s.click(SEND)
  await said(s, 'Five printers are set up')
  s.check((await failure(s)) === '', 'the second send still failed')
  s.check((await composerText(s)) === '', 'the box still holds the message after it went')
  await s.shot('sent-again')
  s.covers('user.chat.never-lose-message')

  // ------------------------------------------------------------ tabs: rename, close (asks first), New
  await s.settle()
  let labels = await tabLabels(s)
  const nTabs = labels.length
  await openTab(s, 'Why did the garage printer stop?')
  await s.click({ testid: 'chat-rename-open' })
  await s.waitFor({ testid: 'chat-rename' })
  await s.type({ testid: 'chat-rename' }, 'Garage run-out')
  await s.key('Enter')
  await s.until(async () => (await tabLabels(s)).includes('Garage run-out'), 'the tab never took its new name')
  s.check(threadList(await threads(s)).some((t) => t.title === 'Garage run-out'), 'the hub did not keep the new name')
  await s.shot('tab-renamed')
  // Close asks first; Cancel keeps it; Delete removes it on the hub too.
  const victim = threadList(await threads(s)).find((t) => t.title === 'Garage run-out').thread_id
  await s.click({ testid: `chat-close-${victim}` })
  await s.waitFor({ testid: 'chat-delete-confirm' })
  await s.shot('close-asks')
  await s.click({ text: 'Cancel', within: '[data-testid="chat-delete-confirm"]' })
  await s.waitFor({ testid: 'chat-delete-confirm' }, { gone: true })
  s.check((await tabLabels(s)).includes('Garage run-out'), 'Cancel removed the conversation')
  await s.click({ testid: `chat-close-${victim}` })
  await s.click({ text: 'Delete conversation', within: '[data-testid="chat-delete-confirm"]' })
  await s.until(async () => !(await tabLabels(s)).includes('Garage run-out'), 'the closed tab is still there')
  s.check(!threadList(await threads(s)).some((t) => t.thread_id === victim), 'the hub still has the deleted conversation')
  await s.shot('tab-closed')
  // New starts a conversation (its own tab) that becomes a conversation on the hub when he speaks.
  await s.click({ testid: 'chat-new' })
  await s.settle()
  s.check((await body(s)).includes('Ask about your printers, a print that went wrong, or a file.'), 'New did not open an empty conversation')
  labels = await tabLabels(s)
  s.check(labels.length === nTabs - 1 + 1 && labels[0].includes('New conversation'), `New did not open a tab of its own: ${labels.join(' | ')}`)
  s.check(await s.eval(`document.querySelector('${TABS}').getAttribute('aria-selected') === 'true'`), 'the new tab is not the open one')
  await s.shot('new-conversation')
  console.log(`  tabs after New: ${labels.join(' | ')} (was ${nTabs})`)
  const nHub = threadList(await threads(s)).length
  await sendWords(s, 'What is the Voron doing?')
  await said(s, 'Five printers are set up')
  await s.until(async () => threadList(await threads(s)).length === nHub + 1, 'New + a message did not make a conversation on the hub')
  await s.until(async () => (await tabLabels(s)).some((l) => l.includes('What is the Voron doing?')), 'the new conversation has no tab named from its first words')
  await s.shot('new-conversation-sent')
  console.log(`  tabs now: ${(await tabLabels(s)).join(' | ')}`)
  await s.shot('tabs-closing')

  // ------------------------------------------------------------ attachments: several, each removable; the subject chip
  const dir = mkdtempSync(join(tmpdir(), 'pp-chat-attach-'))
  const png = join(dir, 'nozzle.png')
  const txt = join(dir, 'notes.txt')
  const gif = join(dir, 'bed.gif')
  writeFileSync(png, Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==', 'base64'))
  writeFileSync(txt, 'The first layer looked thin at the back left.\n')
  writeFileSync(gif, Buffer.from('R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7', 'base64'))
  await s.click({ testid: 'chat-new' })
  // The new conversation must be ON SCREEN before the paperclip is aimed at. Straight after New the old conversation is still
  // drawn (composer under its transcript); when chat_select answers the composer jumps up to the empty start screen, and a
  // press aimed in between lands on empty space: nothing opens and `chat-picked` never appears (run 45654731930: the FAILED
  // shot is the empty new conversation, no Stop, no file staged).
  await s.settle()
  await s.until(async () => (await body(s)).includes('Ask about your printers, a print that went wrong, or a file.'), 'New did not open an empty conversation before attaching')
  // The paperclip opens the system Open panel (stubbed: it answers with the files named here); a DROP on the window while
  // Chat is open goes through the shell's real `on_drop` and lands in the composer, never in the Library.
  await s.bridgeControl('/__sweep/pick', { paths: [png, txt] })
  await s.click({ label: 'Attach a file or photo' })
  await s.waitFor({ testid: 'chat-picked' })
  await s.until(async () => (await s.text({ testid: 'chat-picked' })).includes('notes.txt'), 'the Open panel answer did not stage both files')
  await s.bridgeControl('/__sweep/outside', { drop: [gif] })
  await s.emit('outside-wake')
  await s.until(async () => (await s.text({ testid: 'chat-picked' })).includes('bed.gif'), 'not every picked file shows')
  const picked = await s.text({ testid: 'chat-picked' })
  s.check(['nozzle.png', 'notes.txt', 'bed.gif'].every((n) => picked.includes(n)), `the composer does not show all three files: ${picked}`)
  await s.shot('three-attached')
  await s.click({ label: 'Remove bed.gif' })
  await s.until(async () => !(await s.text({ testid: 'chat-picked' })).includes('bed.gif'), 'Remove did not take bed.gif off')
  s.check((await s.text({ testid: 'chat-picked' })).includes('nozzle.png'), 'removing one took the others too')
  await s.shot('one-removed')
  await sendWords(s, 'What do you make of these two?')
  await s.until(async () => (await body(s)).includes('Attached: nozzle.png, notes.txt'), 'the sent message does not carry both files', 30000)
  s.check((await s.count({ testid: 'chat-picked' })) === 0, 'the files stayed in the composer after they went')
  const sentTurn = await (async () => {
    const t = threadList(await threads(s)).find((x) => (x.title ?? '').startsWith('What do you make of these two'))
    if (!t) return null
    return (await s.hub('GET', `/v1/chat/threads/${t.thread_id}`)).json
  })()
  const custTurn = (Array.isArray(sentTurn?.transcript) ? sentTurn.transcript : []).find((t) => t.role === 'customer')
  const files = (custTurn?.payload?.attached_files ?? []).map((f) => f.name)
  s.check(files.join(', ') === 'nozzle.png, notes.txt', `the hub holds these files on the message: ${JSON.stringify(custTurn?.payload ?? {}).slice(0, 300)}`)
  await s.shot('two-files-sent')
  // The subject chip: "Ask about this printer" opens Chat with it; Remove takes it off.
  await s.click({ testid: 'nav-printers' })
  await s.waitFor({ testid: 'printers-home' })
  await s.click({ css: `[data-testid="printing-${MAX}"] .rd-cardlink` })
  await s.waitFor({ testid: 'printer-page' })
  await s.click('Ask about this printer')
  await s.waitFor({ testid: 'chat-subject' }, { timeout: 15000 })
  const chip = await s.text({ testid: 'chat-subject' })
  s.check(chip.includes('SV08 Max'), `the subject chip does not name the printer: ${chip}`)
  await s.shot('subject-chip')
  await s.click({ css: '[data-testid="chat-subject"] button' })
  await s.waitFor({ testid: 'chat-subject' }, { gone: true })
  await s.shot('subject-removed')
  s.covers('mac.chat.attach')

  // ------------------------------------------------------------ a proposal: Not now sends nothing, Do it stops the print
  let mark = s.commands().length
  await sendWords(s, 'Please stop the dragon')
  await s.waitFor({ css: '[data-testid^="chat-proposal-"]' }, { timeout: 30000 })
  const card1 = await s.text({ css: '[data-testid^="chat-proposal-"]' })
  console.log(`  proposal: ${card1.replace(/\s+/g, ' ').slice(0, 300)}`)
  s.check((await s.count({ text: 'Do it', within: '[data-testid^="chat-proposal-"]' })) === 1, 'the stop proposal offers no Do it')
  await s.shot('proposal')
  await s.click({ text: 'Not now', within: '[data-testid^="chat-proposal-"]' })
  await s.waitForText('Cancelled. Nothing was sent.')
  await sleep(1500)
  s.check(s.commands(mark).filter((c) => c.printer === MAX).length === 0, 'Not now sent something to the SV08 Max')
  s.check((await s.printerState(MAX)).print_stats?.state === 'printing', 'the SV08 Max stopped after Not now')
  await s.shot('proposal-not-now')
  await sendWords(s, 'Stop the dragon now please')
  await s.until(async () => (await s.count({ text: 'Do it' })) === 1, 'the second stop proposal offers no Do it', 30000)
  await s.click({ text: 'Do it' })
  await s.until(async () => ['cancelled', 'standby', 'complete'].includes((await s.printerState(MAX)).print_stats?.state), 'Do it never stopped the SV08 Max', 30000)
  s.check(s.commands(mark).some((c) => c.printer === MAX && /CANCEL/i.test(JSON.stringify(c))), 'Do it did not send a cancel to the SV08 Max')
  await s.settle()
  await s.shot('proposal-done')
  console.log(`  after Do it: ${(await s.eval(`[...document.querySelectorAll('[data-testid="chat-proposal-note"]')].map((e) => e.innerText).join(' | ')`))}`)

  // devd's question: its options are buttons, a choice is sent as his answer, the buttons then go off; its picture shows.
  await openTab(s, DEVD_TAB)
  await s.waitFor({ testid: 'chat-picture' }, { timeout: 20000 })
  await s.until(() => s.eval(`!!document.querySelector('[data-testid="chat-picture"] img')?.naturalWidth`), 'devd\'s picture never loaded')
  await s.waitFor({ testid: 'devd-buttons' })
  s.check(!(await s.disabled({ text: 'Not yet', within: '[data-testid="devd-buttons"]' })), 'the live question\'s buttons are off')
  await s.shot('devd-question-picture')
  await s.click({ text: 'Not yet', within: '[data-testid="devd-buttons"]' })
  await s.until(async () => (await s.count({ css: '[data-testid="chat-customer"]' })) >= 2, 'the choice never appeared as his answer', 30000)
  await s.until(async () => s.disabled({ text: 'Release', within: '[data-testid="devd-buttons"]' }), 'the buttons stayed live after the choice')
  await s.shot('devd-choice-sent')

  // The Owlka note with Retry sends its words again; the work the assistant did shows as one line with its steps.
  await openTab(s, QUEUE_TAB)
  await s.waitFor({ testid: 'chat-work' })
  const work = await s.text({ css: '[data-testid="chat-work"] summary' })
  s.check(/Used tools: list printers, read print history \(2 steps\)/.test(work), `the work line reads "${work}"`)
  await s.click({ css: '[data-testid="chat-work"] summary' })
  await s.waitForText('list printers: 3 printers, 2 printing.')
  await s.shot('work-steps')
  await s.click({ testid: 'chat-owlka-retry' })
  await said(s, 'Please run the step the user approved in Owlka, exactly as approved: add print times to the queue page')
  await s.waitFor({ testid: 'chat-owlka-retry' }, { gone: true, timeout: 30000 })
  await s.shot('retry-sent')
  s.covers('mac.chat.proposal', 'user.chat.mac-same-proposals')

  // ------------------------------------------------------------ the hand-over card: five stages, Send again, Owlka's reports
  const job = `[data-testid="chat-job-${TASK}"]`
  // Stalled is a settled card: one line until opened, so an old hand-off cannot fill the conversation.
  await s.waitFor({ testid: `chat-job-collapsed-${TASK}` })
  s.check((await s.text({ testid: `chat-job-collapsed-${TASK}` })).includes('Not picked up'), 'the stalled card does not say it was not picked up')
  await s.shot('handover-stalled-collapsed')
  await s.click({ testid: `chat-job-collapsed-${TASK}` })
  await s.waitFor({ css: `${job} [data-testid="chat-job-stage-sent"]` })
  const stageKeys = await s.eval(`[...document.querySelectorAll('${job} [data-testid^="chat-job-stage-"]')].map((e) => e.dataset.testid.slice(15))`)
  s.check(JSON.stringify(stageKeys) === JSON.stringify(['sent', 'picked_up', 'working', 'waiting_for_you', 'done']), `the card's stages are ${stageKeys}`)
  s.check((await s.text({ css: `${job} [data-testid="chat-job-line"]` })).length > 0, 'the stalled card says nothing about where it is')
  await s.waitFor({ css: `${job} [data-testid="chat-job-resend"]` })
  await s.shot('handover-stalled')
  const posts0 = owlkaCalls(s).filter((c) => c.post_task).length
  await s.click({ css: `${job} [data-testid="chat-job-resend"]` })
  await s.until(async () => (await body(s)).includes('Sent to Owlka again.'), 'Send again said nothing')
  const posts = owlkaCalls(s).filter((c) => c.post_task)
  s.check(posts.length === posts0 + 1 && posts.at(-1).post_task === 'h-madeup-1', 'Send again did not re-post the SAME request to Owlka once')
  await s.shot('handover-sent-again')
  // Open in Owlka opens it; on a Mac with no Owlka it says so in a line.
  const opened0 = s.openedLinks().length
  await s.click({ css: `${job} [data-testid="chat-job-open"]` })
  await s.until(() => s.openedLinks().slice(opened0).some((l) => l.cmd === 'open_owlka'), 'Open in Owlka opened nothing')
  await s.bridgeControl('/__sweep/absent', { cmd: 'open_owlka', on: true })
  await s.click({ css: `${job} [data-testid="chat-job-open"]` })
  await s.waitForText('Owlka is not on this computer. Open it on your phone.')
  await s.bridgeControl('/__sweep/absent', { cmd: 'open_owlka', on: false })
  await s.shot('open-in-owlka-missing')
  // The reference app opens a tab for it: Picked up, and Send again goes (it is not stalled any more).
  const stage = (k) => s.eval(`document.querySelector('${job} [data-testid="chat-job-stage-${k}"]')?.className ?? ''`)
  await s.workshopControl('/__owlka/task', { task: TASK, state: 'open' })
  await s.until(async () => (await stage('picked_up')).includes('current'), 'the card never moved to Picked up on Owlka\'s report', 60000)
  s.check((await stage('sent')).includes('done'), 'Sent is not ticked once it was picked up')
  await s.until(async () => !(await s.count({ css: `${job} [data-testid="chat-job-resend"]` })), 'Send again still shows on a picked-up request', 10000)
  await s.shot('handover-picked-up')
  await s.workshopControl('/__owlka/task', { task: TASK, report: { id: 'r1', outcome: 'progress', text: 'Working on the queue page now.' } })
  await s.until(async () => (await stage('working')).includes('current'), 'the card never moved to Working on Owlka\'s report', 60000)
  await s.shot('handover-working')
  await s.workshopControl('/__owlka/task', { task: TASK, report: { id: 'r2', outcome: 'done', text: 'The queue page shows each print time now.' } })
  // Done: the card is finished. It stays open here because he opened it earlier; it closes to one line and opens again.
  await s.until(async () => (await stage('done')).includes('done') || (await s.count({ testid: `chat-job-collapsed-${TASK}` })) > 0, 'the card never reached Done on Owlka\'s report', 60000)
  if (!(await s.count({ testid: `chat-job-collapsed-${TASK}` }))) {
    await s.shot('handover-done-expanded')
    await s.click({ css: `${job} [data-testid="chat-job-collapse"]` })
  }
  await s.waitFor({ testid: `chat-job-collapsed-${TASK}` })
  s.check((await s.text({ testid: `chat-job-collapsed-${TASK}` })).includes('Done'), 'the closed card does not say Done')
  await s.shot('handover-done-collapsed')
  await s.click({ testid: `chat-job-collapsed-${TASK}` })
  await s.until(async () => (await stage('done')).includes('done'), 'the opened done card is not at Done')
  s.check((await body(s)).includes('The queue page shows each print time now.'), 'Owlka\'s done report was not said in the conversation')
  await s.shot('handover-done-expanded-again')
  s.covers('mac.chat.owlka-job', 'user.chat.owlka-job-card')

  // ------------------------------------------------------------ no cards system: no tray, no inbox; Owlka holds approvals
  const shell = await s.eval(`[...document.querySelectorAll('button,a,[role=button]')].map((e) => (e.getAttribute('aria-label') || '') + ' ' + (e.innerText || '')).join(' | ')`)
  // A tray or inbox of cards: a control named for cards (plural), an inbox, or approvals. ("Close this card" on the hand-over
  // status card is that card's own fold, not a tray.)
  const tray = /\b(cards|inbox|approvals?)\b/i
  s.check(!tray.test(shell), `a cards tray or inbox control is on screen: ${shell.split(' | ').find((c) => tray.test(c))}`)
  s.check((await s.count({ testid: 'chat-job-open' })) + (await s.count({ css: '[data-testid^="chat-job-collapsed-"]' })) >= 1, 'the hand-over has no status card pointing to Owlka')
  await s.shot('no-cards-tray')
  s.covers('user.chat.no-card-system', 'user.chat.like-owlka-ui')

  // ------------------------------------------------------------ Chat reloads by itself: a conversation started elsewhere appears
  const made = await s.hub('POST', '/v1/chat/threads', {})
  const elsewhere = made.json?.thread_id
  s.check(elsewhere, 'the hub made no conversation')
  await s.hub('POST', `/v1/chat/threads/${elsewhere}/turns`, { message: 'Asked from my phone: how is the U1?' })
  await s.until(async () => (await tabLabels(s)).some((l) => l.includes('Asked from my phone')), 'Chat never showed a conversation started on the phone', 20000)
  await s.shot('reloaded-by-itself')

  // ------------------------------------------------------------ always one tab: close every conversation, one tab stays open
  for (let guard = 0; guard < 20; guard++) {
    const ids = await s.eval(`[...document.querySelectorAll('[data-testid^="chat-close-"]')].map((e) => e.dataset.testid.slice(11))`)
    if (!ids.length) break
    await s.click({ testid: `chat-close-${ids[0]}` })
    await s.click({ text: 'Delete conversation', within: '[data-testid="chat-delete-confirm"]' })
    await s.until(async () => !(await s.count({ testid: `chat-close-${ids[0]}` })), `closing ${ids[0]} left its tab`)
    const open = await s.eval(`[...document.querySelectorAll('${TABS}')].filter((e) => e.getAttribute('aria-selected') === 'true').length`)
    s.check(open === 1, `after closing a tab ${open} tabs are open`)
  }
  s.check(threadList(await threads(s)).length === 0, 'conversations are left on the hub after closing every tab')
  const last = await tabLabels(s)
  s.check(last.length === 1 && last[0].includes('New conversation'), `with every conversation closed the strip shows: ${last.join(' | ')}`)
  s.check((await s.count(COMPOSER)) === 1, 'no composer once every conversation was closed')
  await s.shot('one-tab-remains')
  s.covers('mac.chat.tabs')

  // ------------------------------------------------------------ opened with the hub unreachable, Chat says why
  await s.workshopControl('/__hub/down')
  await s.click({ testid: 'nav-printers' })
  await s.click({ testid: 'nav-chat' })
  await s.waitFor({ testid: 'chat' }, { timeout: 20000 })
  await s.waitFor({ testid: 'chat-status' }, { timeout: 20000 })
  const why = await s.text({ testid: 'chat-status' })
  s.check(why.includes('Your conversations could not be read from the hub just now.') && why.includes('not running'), `Chat opened on an unreachable hub says: "${why}"`)
  s.check((await s.count(COMPOSER)) === 1, 'the composer is gone while the hub is unreachable')
  await s.shot('open-hub-unreachable')
  await s.workshopControl('/__hub/up')
  await s.waitFor({ testid: 'chat-status' }, { gone: true, timeout: 30000 })
  await s.shot('hub-back')
  s.covers('mac.chat.open')

  const errors = await s.pageErrors()
  if (errors.length) console.log(`  page errors (not failing the run): ${errors.join(' | ')}`)
})
