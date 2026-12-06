// Render harness for desktop/plugin.js: a SYNTHETIC host, not the Electron renderer.
//
// It loads the real plugin file under node with real React and react-dom/server, but a fake
// '@hermes/plugin-sdk' (records registrations, answers useQuery from the fixtures below,
// renders SDK components as plain elements). It proves what the plugin registers and what
// it renders for given backend answers; it does not prove layout, theming, real SDK
// behaviour, clicks inside a mounted tree or the Electron loader. Needs
// ARIADNE_REACT_DIR=<node_modules holding react@19 and react-dom@19>; never installed in the repo.

import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { registerHooks } from 'node:module'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'

const FIXTURE = {
  "status": {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","messages":11,"summaries":19,"built":15,"lanes":{"live":{"conversations":1,"messages":5,"messages_built":5,"summaries":9,"built":7,"waiting":2,"asking":0,"retrying":0,"next_retry_in":null,"errors":{},"most_failures":0,"up_to_date":false},"import":{"conversations":3,"messages":6,"messages_built":5,"summaries":10,"built":8,"waiting":2,"asking":0,"retrying":1,"next_retry_in":3600,"errors":{"RuntimeError":1},"most_failures":1,"up_to_date":false}},"imports":[{"source":"{\"file\":\"export.json\"}","conversations":3,"messages":6,"messages_built":5}],"calls":{"logical_jobs":13,"request_bytes":42829}},
  "roots": {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","messages":11,"lines":[{"id":0,"n":8,"text":null,"state":"waiting"},{"id":8,"n":2,"text":"summary line 8: discussed tyres and imports","state":"built","called":true},{"id":10,"n":1,"text":"b76bcdde 2026-01-02T03:04:05Z user: live message 4 about the bike tyre 27.5x2.10","state":"built","called":false}],"conversations":[{"tag":"b76bcdde","title":null,"first":"2026-01-02T03:04:05Z","last":"2026-01-02T03:04:05Z"}]},
  "children_0_8": {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"n":8,"lines":[{"id":0,"n":4,"text":"summary line 13: discussed tyres and imports","state":"built","called":true},{"id":4,"n":4,"text":null,"state":"waiting"}],"conversations":[]},
  "children_0_4": {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"n":4,"lines":[{"id":0,"n":2,"text":"summary line 9: discussed tyres and imports","state":"built","called":true},{"id":2,"n":2,"text":"summary line 10: discussed tyres and imports","state":"built","called":true}],"conversations":[]},
  "children_0_2": {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"n":2,"lines":[{"id":0,"n":1,"text":"summary line 3: discussed tyres and imports","state":"built","called":true},{"id":1,"n":1,"text":"summary line 4: discussed tyres and imports","state":"built","called":true}],"conversations":[]},
  "children_4_2": {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":4,"n":2,"lines":[{"id":4,"n":1,"text":null,"state":"retrying","failures":1,"error":"RuntimeError","retry_in":3600},{"id":5,"n":1,"text":"summary line 12: discussed tyres and imports","state":"built","called":true}],"conversations":[]},
  "message_0": {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"conversation":"e7d2847d","date":null,"origin":"import","role":"user","at":0,"content":"imported question 0 <b>bold?</b> xxxxxxxxxxxxxxxxxxxxxxxxxxxxxx","chars":63,"has_more":false,"omitted_keys":[]},
  "message_6": {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":6,"conversation":"b76bcdde","date":"2026-01-02T03:04:05Z","origin":"live","role":"user","at":0,"content":"live message 0 about the bike tyre 27.5x2.10","chars":44,"has_more":false,"omitted_keys":[]},
  "search_tyre": {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","query":"tyre","results":[{"id":10,"conversation":"b76bcdde","date":"2026-01-02T03:04:05Z","role":"user","preview":"live message 4 about the bike tyre 27.5x2.10"},{"id":9,"conversation":"b76bcdde","date":"2026-01-02T03:04:05Z","role":"assistant","preview":"live message 3 about the bike tyre 27.5x2.10 z z z z zz"}],"truncated":true,"next_cursor":"[9, \"tyre\"]","restricted_skipped":0},
  "error_example": {"ok":false,"error":"invalid_argument"}
}

// Fixtures above are real backend answers (dashboard/plugin_api.py) from a synthetic store,
// with long filler text shortened. Everything marked "constructed" below is built by this
// harness to reach a state the small store did not produce.

// -- environment: real React, fake host SDK ---------------------------------

const reactDir = process.env.ARIADNE_REACT_DIR
if (!reactDir) {
  console.error('ARIADNE_REACT_DIR must point to a node_modules holding react and react-dom')
  process.exit(2)
}
const here = path.dirname(fileURLToPath(import.meta.url))
const pluginPath = path.resolve(here, '..', '..', 'desktop', 'plugin.js')
const reactParent = pathToFileURL(path.join(reactDir, '..', 'x.js')).href
const need = createRequire(reactParent)
const React = need('react')
const { renderToStaticMarkup } = need('react-dom/server')

const state = { fixtures: structuredClone(FIXTURE), force: null, queries: [], navigated: [], notified: [], atoms: [] }
let cur = null // the most recently booted plugin instance; tests act on it

const bundles = {}
function translate(key, args) {
  let node = bundles.en
  for (const part of key.split('.')) node = node && node[part]
  if (typeof node === 'function') return node(...args)
  return typeof node === 'string' ? node : key
}

function resolveQuery(key) {
  if (state.force) return { ok: false, error: state.force }
  const [kind, a, b, c] = key
  const fx = state.fixtures
  if (kind === 'status') return fx.status
  if (kind === 'roots') return fx.roots
  if (kind === 'children') return fx[`children_${a}_${b}`] ?? { ok: false, error: 'not_found' }
  if (kind === 'message') return b === 0 ? fx[`message_${a}`] : fx[`message_${a}_${b}`]
  if (kind === 'search') return b ? fx.search_older : fx.search_tyre
  return undefined
}

function makeAtom(initial) {
  let value = initial
  const listeners = new Set()
  const a = {
    get: () => value,
    set: next => {
      value = next
      listeners.forEach(fn => fn(value))
    },
    subscribe: fn => (listeners.add(fn), () => listeners.delete(fn))
  }
  state.atoms.push({ atom: a, initial })
  return a
}

const el = React.createElement
const sdk = {
  atom: makeAtom,
  useValue: a => a.get(),
  cn: (...parts) => parts.filter(Boolean).join(' '),
  host: { navigate: p => state.navigated.push(p), notify: n => state.notified.push(['host', n]) },
  Tip: ({ label, children }) => el(React.Fragment, null, children, el('span', { 'data-tip': '' }, label)),
  StatusDot: ({ tone }) => el('span', { 'data-tone': tone }),
  Codicon: ({ name }) => el('span', { 'data-codicon': name }),
  Button: ({ children, ...props }) => el('button', { 'data-sdk': 'Button', ...props }, children),
  Input: props => el('input', { 'data-sdk': 'Input', readOnly: true, ...props }),
  usePluginI18n: () => (key, ...args) => translate(key, args),
  useQuery: opts => {
    state.queries.push(opts)
    const data = resolveQuery(opts.queryKey.slice(1))
    return { data, isLoading: data === undefined }
  },
  ROUTES_AREA: 'routes',
  SIDEBAR_NAV_AREA: 'sidebar.nav',
  PALETTE_AREA: 'palette',
  TRANSCRIPT_DIRECTIVE_AREA: 'transcript.directives',
  STATUSBAR_AREAS: { left: 'statusBar.left', right: 'statusBar.right' }
}
globalThis.__ariadneFakeSdk = sdk

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier === '@hermes/plugin-sdk') return { url: 'ariadne-fake:sdk', shortCircuit: true }
    if (specifier === 'react' || specifier === 'react/jsx-runtime') {
      return nextResolve(specifier, { ...context, parentURL: reactParent })
    }
    return nextResolve(specifier, context)
  },
  load(url, context, nextLoad) {
    if (url !== 'ariadne-fake:sdk') return nextLoad(url, context)
    const source = Object.keys(sdk).map(name => `export const ${name} = globalThis.__ariadneFakeSdk.${name}`).join('\n')
    return { format: 'module', source, shortCircuit: true }
  }
})

// -- fake ctx ----------------------------------------------------------------

let loads = 0
async function boot(restImpl = async () => ({ ok: false, error: 'unavailable' })) {
  loads += 1
  state.atoms = []
  const plugin = (await import(`${pathToFileURL(pluginPath).href}?load=${loads}`)).default
  const regs = []
  const calls = []
  const os = []
  const localeListeners = []
  const disposers = []
  const ctx = {
    source: 'plugin:ariadne',
    register: c => (regs.push(c), () => {}),
    registerMany: cs => {
      cs.forEach(c => regs.push(c))
      return () => regs.push({ disposed: cs.map(c => c.id) })
    },
    onDispose: fn => disposers.push(fn),
    rest: async (p, o) => (calls.push(p), restImpl(p, o)),
    os: { notify: n => os.push(n) },
    i18n: {
      register: b => Object.assign(bundles, b),
      t: (key, ...args) => translate(key, args),
      onLocaleChange: fn => (localeListeners.push(fn), () => {})
    }
  }
  plugin.register(ctx)
  const find = area => regs.find(r => r.area === area)
  cur = { plugin, regs, calls, os, ctx, localeListeners, disposers, find, atoms: state.atoms }
  return cur
}

// -- render helpers ----------------------------------------------------------

const html = element => renderToStaticMarkup(element).replace(/<!-- -->/g, '')
const reset = () => {
  state.fixtures = structuredClone(FIXTURE)
  state.force = null
  state.queries.length = 0
  state.navigated.length = 0
  state.notified.length = 0
  for (const { atom, initial } of cur.atoms) atom.set(initial)
}
const FOCUS = () => cur.atoms.find(a => a.initial === null).atom
const SEARCH = () => cur.atoms.find(a => a.initial === '').atom
const tipText = markup => [...markup.matchAll(/<span data-tip="">(.*?)<\/span>/gs)].map(m => m[1]).join('|')

function findClick(node) {
  if (!node || typeof node !== 'object') return null
  if (Array.isArray(node)) return node.map(findClick).find(Boolean) ?? null
  const props = node.props || {}
  if (props.onClick) return props.onClick
  if (typeof node.type === 'function') return findClick(node.type(props))
  return findClick(props.children)
}

await boot()
const route = () => cur.find('routes')
const chip = () => cur.find('statusBar.right')
const directive = () => cur.find('transcript.directives')
const page = () => html(route().render())
const chipHtml = () => html(chip().render())
const directiveHtml = attrs => html(directive().data.render({ attrs, source: '::ariadne-node{bad}', streaming: false, sessionId: null }))

// -- tests -------------------------------------------------------------------

test('registers the chip, page, nav row, palette command and directive', () => {
  assert.equal(route().data.path, '/ariadne')
  assert.equal(chip().area, 'statusBar.right')
  const nav = cur.find('sidebar.nav')
  assert.deepEqual([nav.data.path, nav.data.label], ['/ariadne', 'Memory tree'])
  const palette = cur.find('palette')
  assert.equal(palette.data.label, 'Ariadne: open memory tree')
  palette.data.run()
  assert.deepEqual(state.navigated.at(-1), '/ariadne')
  assert.equal(directive().data.name, 'ariadne-node')
  assert.equal(typeof bundles.en.chipProgress, 'function')
  // a locale switch re-registers the translated labels instead of keeping stale ones
  const before = cur.regs.length
  cur.localeListeners.forEach(fn => fn())
  assert.ok(cur.regs.slice(before).some(r => r.disposed) && cur.regs.slice(before).some(r => r.area === 'sidebar.nav'))
})

test('chip shows summary progress, import percent and a warning while a lane retries', () => {
  reset()
  const out = chipHtml()
  assert.match(out, /⚠ Memory · 1 retrying/)
  assert.match(out, /data-tone="warn"/)
  const tip = tipText(out)
  assert.match(tip, /10 of 11 messages summarized/)
  assert.doesNotMatch(tip, /RuntimeError/)
  assert.match(tip, /next automatic retry in 1h 0m/)
  for (const lane of Object.values(state.fixtures.status.lanes)) lane.retrying = 0
  assert.match(chipHtml(), /Memory · 90%/)
  for (const lane of Object.values(state.fixtures.status.lanes)) lane.messages_built = lane.messages
  assert.match(chipHtml(), /Memory · 99%/)
})

test('chip click opens the explorer and the chip is calm when everything is built', () => {
  reset()
  const click = findClick(chip().render())
  click()
  assert.equal(state.navigated.at(-1), '/ariadne')
  for (const lane of Object.values(state.fixtures.status.lanes)) Object.assign(lane, { up_to_date: true, retrying: 0, errors: {} })
  const out = chipHtml()
  assert.match(out, /data-tone="good"/)
  assert.match(out, /✓ Memory/)
  assert.doesNotMatch(tipText(out), /Retrying/)
})

test('chip is greyed with a reason when the backend answers an error or is missing', () => {
  const reasons = {
    not_ready: 'No memory tree yet',
    storage_refused: 'storage folder was refused',
    unavailable: 'could not read its memory tree',
    unreachable: 'backend does not answer'
  }
  for (const [code, text] of Object.entries(reasons)) {
    reset()
    state.force = code
    const out = chipHtml()
    assert.match(out, /opacity-50/, code)
    assert.match(tipText(out), new RegExp(`Ariadne memory is unavailable: .*${text}`), code)
    assert.doesNotMatch(out, /15\/19/)
  }
  reset()
  state.fixtures.status = undefined
  assert.equal(chipHtml(), '')
})

test('every query polls no faster than every 5 s and the status poll speeds up only while work is pending', () => {
  reset()
  chipHtml()
  page()
  const status = state.queries.find(q => q.queryKey[1] === 'status')
  const idle = { state: { data: { ok: true, lanes: { live: { asking: 0, waiting: 0 } } } } }
  const working = { state: { data: { ok: true, lanes: { live: { asking: 1, waiting: 0 } } } } }
  assert.equal(status.refetchInterval(idle), 10000)
  assert.equal(status.refetchInterval(working), 5000)
  assert.equal(status.refetchInterval({ state: { data: { ok: false, error: 'unreachable' } } }), 10000)
  for (const q of state.queries) {
    const every = typeof q.refetchInterval === 'function' ? q.refetchInterval(idle) : q.refetchInterval
    assert.ok(every === false || every >= 5000, JSON.stringify(q.queryKey))
  }
})

test('page shows progress, lanes, the import source file and the tree lines with their states', () => {
  reset()
  const out = page()
  assert.match(out, /15 of 19 summary lines built over 11 archived messages/)
  assert.match(out, /Live chats/)
  assert.match(out, /Imported conversations/)
  assert.match(out, /5\/6 messages have their line, 3 conversations/)
  assert.match(out, /8\/10 summary lines built/)
  assert.match(out, /1 retrying \(RuntimeError ×1\), next retry in 1h 0m/)
  assert.match(out, /export\.json: 3 conversations, 5\/6 messages have their line/)
  assert.doesNotMatch(out, /&quot;file&quot;/)
  assert.match(out, /summary line 8: discussed tyres and imports/)
  assert.match(out, />0\+8</)
  assert.match(out, /not summarized yet/)
  assert.match(out, /kept verbatim/)
  assert.match(out, /b76bcdde: untitled conversation \(2026-01-02T03:04:05Z to 2026-01-02T03:04:05Z\)/)
  assert.match(out, /Summary calls so far: 13 jobs, 42\.8 KB/)
  assert.match(out, /role="progressbar"/)
})

test('every line state has its own badge', () => {
  reset()
  state.fixtures.roots.lines = [
    { id: 0, n: 8, text: null, state: 'asking' },
    { id: 8, n: 2, text: null, state: 'queued' },
    { id: 10, n: 1, text: null, state: 'retrying', failures: 3, error: 'TimeoutError', retry_in: 90 },
    { id: 11, n: 1, text: 'built text', state: 'built', called: true },
    { id: 12, n: 1, text: null, state: 'something-new' }
  ]
  const out = page()
  for (const text of ['being summarized', 'queued', 'retrying in 1m 30s: TimeoutError (3×)', 'built', 'not summarized yet', 'no text yet']) {
    assert.ok(out.includes(text), text)
  }
})

test('a focused line opens the path down to the exact message, escaped', () => {
  reset()
  FOCUS().set({ id: 0, n: 1, seq: 1 })
  const out = page()
  assert.match(out, /Showing line 0\+1/)
  for (const text of ['summary line 13', 'summary line 9', 'summary line 3', 'summary line 4']) assert.ok(out.includes(text), text)
  assert.match(out, /imported question 0 &lt;b&gt;bold\?&lt;\/b&gt; x+/)
  assert.doesNotMatch(out, /<b>/)
  assert.match(out, /<pre /)
  assert.match(out, /user · e7d2847d · no date · import/)
})

test('a focus the tree does not cover says so, and a missing child fetch shows its error', () => {
  reset()
  FOCUS().set({ id: 64, n: 1, seq: 2 })
  assert.match(page(), /That line is not in the tree \(yet\)\./)
  reset()
  FOCUS().set({ id: 0, n: 1, seq: 3 })
  state.fixtures.children_0_2 = { ok: false, error: 'not_found' }
  assert.match(page(), /That message or line was not found\./)
})

test('message pages offer load more only when the backend has more', () => {
  reset()
  FOCUS().set({ id: 0, n: 1, seq: 4 })
  assert.doesNotMatch(page(), /Load more/)
  Object.assign(state.fixtures.message_0, { has_more: true, next_at: 8000, omitted_keys: ['reasoning', 'tool_calls'] })
  const out = page()
  assert.match(out, /Load more/)
  assert.match(out, /Other fields not shown: reasoning, tool_calls/)
})

test('search lists exact hits, offers older results and opens a hit as an n=1 line', () => {
  reset()
  SEARCH().set('tyre')
  const out = page()
  assert.match(out, /live message 4 about the bike tyre 27\.5x2\.10/)
  assert.match(out, /10\+1 · b76bcdde · 2026-01-02T03:04:05Z · user/)
  assert.match(out, /Older results/)
  const part = state.queries.find(q => q.queryKey[1] === 'search')
  assert.deepEqual(part.queryKey.slice(2), ['tyre', ''])
  state.fixtures.search_tyre = { ok: true, query: 'tyre', results: [], truncated: false, next_cursor: null, restricted_skipped: 2 }
  const empty = page()
  assert.match(empty, /No matching messages\./)
  assert.match(empty, /2 restricted messages are not shown\./)
  assert.doesNotMatch(empty, /Older results/)
  reset()
  SEARCH().set('tyre')
  const hit = page().match(/<button[^>]*title="Open this message in the tree"/g)
  assert.equal(hit.length, 2)
})

test('error codes show their fixed human message', () => {
  const messages = {
    storage_refused: /storage folder was refused/,
    not_ready: /No memory tree yet/,
    not_found: /was not found/,
    restricted: /This message is restricted and is not shown\./,
    invalid_argument: /request was not valid/,
    unavailable: /could not read its memory tree/,
    unreachable: /Enable the ariadne plugin/,
    made_up_code: /answered something unexpected/
  }
  for (const [code, pattern] of Object.entries(messages)) {
    reset()
    state.force = code
    assert.match(page(), pattern, code)
  }
  reset()
  FOCUS().set({ id: 0, n: 1, seq: 5 })
  state.fixtures.message_0 = { ok: false, error: 'restricted' }
  const out = page()
  assert.match(out, /This message is restricted and is not shown\./)
  assert.doesNotMatch(out, /imported question 0/)
})

test('backend text is rendered as text: no element, markup or markdown from data', () => {
  reset()
  const evil = '<b>bold?</b><img src=x onerror=alert(1)>**md** [x](javascript:alert(1))'
  const fx = state.fixtures
  fx.status.imports = [{ source: `{"file":"${evil}"}`, conversations: 1, messages: 2, messages_built: 1 }, { source: evil, conversations: 1, messages: 1, messages_built: 1 }]
  fx.status.lanes.import.errors = { '<i>E</i>': 1 }
  fx.roots.lines[1].text = evil
  fx.roots.conversations = [{ tag: '<u>tag</u>', title: evil, first: '<s>1</s>', last: null }]
  const out = page() + chipHtml()
  assert.ok(out.includes('&lt;b&gt;bold?&lt;/b&gt;&lt;img src=x onerror=alert(1)&gt;**md**'))
  assert.doesNotMatch(out, /<(b|i|u|s|img|a)[ >]/)
  assert.doesNotMatch(out, /href=|javascript:\w*\)[^&]*"|style="[^"]*(javascript|<)/)
  FOCUS().set({ id: 0, n: 1, seq: 6 })
  assert.doesNotMatch(page(), /<b>/)
})

test('the directive renders a memory chip for valid ids and navigates to the explorer', () => {
  reset()
  const out = directiveHtml({ id: '12', n: '4' })
  assert.match(out, /<button[^>]*>memory 12\+4<\/button>/)
  const click = findClick(directive().data.render({ attrs: { id: '12', n: '4' }, source: '' }))
  click()
  assert.equal(state.navigated.at(-1), '/ariadne')
  assert.deepEqual({ id: FOCUS().get().id, n: FOCUS().get().n }, { id: 12, n: 4 })
  assert.match(page(), /Showing line 12\+4/)
  for (const attrs of [{ id: '0', n: '1' }, { id: '8', n: '8' }, { id: '0', n: '1024' }]) {
    assert.match(directiveHtml(attrs), /<button/, JSON.stringify(attrs))
  }
})

test('the directive renders no link for invalid attributes', () => {
  const bad = [
    {},
    { id: '12' },
    { n: '4' },
    { id: '12', n: '3' },
    { id: '13', n: '4' },
    { id: '-4', n: '4' },
    { id: '4', n: '0' },
    { id: '1.5', n: '1' },
    { id: '1e3', n: '1' },
    { id: '12 ', n: '4' },
    { id: '<b>1</b>', n: '1' },
    { id: '1', n: '1; drop' },
    { id: '1234567890123456789', n: '1' },
    { id: '0', n: '1180591620717411303424' }
  ]
  for (const attrs of bad) {
    const out = directiveHtml(attrs)
    assert.doesNotMatch(out, /<button|<a |memory \d/, JSON.stringify(attrs))
  }
  // the model's own text is shown as plain text, never as markup
  const out = html(directive().data.render({ attrs: { id: 'x' }, source: '::ariadne-node{id="<b>x</b>"}' }))
  assert.match(out, /&lt;b&gt;x&lt;\/b&gt;/)
})

test('requests go through ctx.rest with the documented paths and parameters', async () => {
  const seen = await boot(async p => ({ ok: true, path: p }))
  reset()
  chipHtml()
  FOCUS().set({ id: 0, n: 1, seq: 7 })
  SEARCH().set('tyre')
  page()
  const paths = []
  for (const q of state.queries) paths.push((await q.queryFn()).path)
  assert.ok(paths.includes('/status') && paths.includes('/roots'))
  assert.ok(paths.includes('/children?id=0&n=8'))
  assert.ok(paths.includes('/message?at=0&id=0'))
  const search = new URL(`http://x${paths.find(p => p.startsWith('/search'))}`)
  assert.deepEqual([search.searchParams.get('q'), search.searchParams.get('limit'), search.searchParams.has('cursor')], ['tyre', '20', false])
  assert.equal(seen.calls.length, state.queries.length)
})

test('a failing backend call becomes a fixed error state, never an exception', async () => {
  await boot(async () => {
    throw new Error('404 plugin backend not enabled')
  })
  reset()
  chipHtml()
  assert.deepEqual(await state.queries.at(-1).queryFn(), { ok: false, error: 'unreachable' })
  await boot(async () => ({ ok: false, error: 'storage_refused' }))
  reset()
  chipHtml()
  assert.deepEqual(await state.queries.at(-1).queryFn(), { ok: false, error: 'storage_refused' })
  await boot(async () => '<html>not json</html>')
  reset()
  chipHtml()
  assert.deepEqual(await state.queries.at(-1).queryFn(), { ok: false, error: 'unexpected' })
  const gone = await boot(async () => ({ ok: true }))
  reset()
  chipHtml()
  const poll = state.queries.at(-1).queryFn
  gone.disposers.forEach(fn => fn())
  assert.deepEqual(await poll(), { ok: false, error: 'unreachable' })
})

test('notifies once when the import lane finishes, not on the first poll after a reload', async () => {
  const answers = []
  const status = (built, total) => {
    const s = structuredClone(FIXTURE.status)
    Object.assign(s.lanes.import, { messages: total, messages_built: built })
    return s
  }
  const run = await boot(async () => answers.shift())
  reset()
  chipHtml()
  const poll = state.queries.find(q => q.queryKey[1] === 'status').queryFn
  answers.push(status(3, 6), status(5, 6), status(6, 6), status(6, 6), status(6, 6))
  await poll()
  await poll()
  assert.equal(state.notified.length, 0, 'still importing')
  await poll()
  assert.equal(state.notified.length, 1)
  assert.equal(state.notified[0][1].kind, 'success')
  assert.match(state.notified[0][1].message, /All 6 imported messages now have their own line/)
  assert.equal(run.os.length, 1)
  assert.equal(run.os[0].title, 'Ariadne: import finished')
  await poll()
  await poll()
  assert.equal(state.notified.length, 1, 'finished stays finished')

  // a reload starts a fresh module: the first poll only sets the baseline
  reset()
  const again = await boot(async () => status(6, 6))
  chipHtml()
  await state.queries.find(q => q.queryKey[1] === 'status').queryFn()
  assert.equal(state.notified.length, 0)
  assert.equal(again.os.length, 0)

  // an error answer in between neither notifies nor forgets that the import was running
  const queue = [status(3, 6), { ok: false, error: 'not_ready' }, status(6, 6)]
  await boot(async () => queue.shift())
  reset()
  chipHtml()
  const next = state.queries.find(q => q.queryKey[1] === 'status').queryFn
  await next()
  await next()
  assert.equal(state.notified.length, 0)
  await next()
  assert.equal(state.notified.length, 1)
})
