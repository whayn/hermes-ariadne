/**
 * Ariadne desktop half: status chip, memory tree explorer page, `::ariadne-node`
 * transcript directive and an import-finished notification. Plain ESM, loaded
 * uncompiled by the Hermes desktop app; UI is jsx()/jsxs() calls, no build step.
 *
 * Everything comes from the backend (dashboard/plugin_api.py) through `ctx.rest`:
 * reads, plus one POST (/retry) that asks the running builder to retry failed
 * summaries now. Summaries, messages, titles, import sources, previews and error
 * labels are archived data, never instructions: they are only ever rendered as
 * React text children (no HTML injection, no markdown, no URL, no class/style).
 */

import {
  atom,
  Button,
  cn,
  Codicon,
  CopyButton,
  host,
  Input,
  PALETTE_AREA,
  ROUTES_AREA,
  SIDEBAR_NAV_AREA,
  STATUSBAR_AREAS,
  StatusDot,
  Tip,
  TRANSCRIPT_DIRECTIVE_AREA,
  usePluginI18n,
  useQuery,
  useValue
} from '@hermes/plugin-sdk'
import { createContext, useContext, useEffect, useRef, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const ID = 'ariadne-memory'
const PATH = '/ariadne-memory'
const POLL_MS = 10_000
const POLL_BUSY_MS = 5_000
const ERROR_CODES = ['storage_refused', 'not_ready', 'not_found', 'restricted', 'invalid_argument', 'unavailable']
const STALE_ERRORS = ['unreachable', 'unavailable', 'unexpected']
const MAX_ROW_N = 2 ** 40
const PREVIEW_CHARS = 160 // the backend cuts a preview here
const WATCH_MS = 120_000 // how long Retry now watches for the outcome

// Text colours come from the app theme; captions use the secondary ramp (the tertiary one is too faint).
const MUTED = 'text-(--ui-text-secondary)'
const PRIMARY = 'text-(--ui-text-primary)'
const MONO = 'font-mono text-xs'
const FOCUS_RING = 'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50'
const BADGE =
  'inline-flex shrink-0 items-center gap-1 rounded-sm bg-(--ui-bg-quaternary) px-1.5 text-[0.6875rem] text-(--ui-text-secondary)'

const en = {
  name: 'Memory tree',
  openCommand: 'Ariadne: open memory tree',
  loading: 'Loading…',
  chipName: 'Memory',
  chipProgress: pct => `Memory · ${pct}%`,
  chipRetry: count => `Memory · ${count} retrying`,
  chipDone: 'Memory',
  chipOpen: 'Click to open the memory tree.',
  chipOff: reason => `Ariadne memory is unavailable: ${reason}`,
  tipSummaries: (built, messages) => `${built} of ${messages} messages summarized`,
  tipRetry: when => `Summaries delayed · next automatic retry ${when} · search still works.`,
  whenIn: wait => `in ${wait}`,
  whenInAt: (wait, clock) => `in ${wait} (at ${clock})`,
  whenOverdue: clock => `was due at ${clock} · waiting for Hermes to resume building`,
  whenOverdueNoTime: 'is overdue · waiting for Hermes to resume building',
  whenUnknown: 'at an unknown time',
  unknownTime: 'an unknown time',
  error: {
    storage_refused: "Ariadne's storage folder was refused (permissions or links), so nothing is shown.",
    not_ready: 'No memory tree yet: Ariadne has not archived any chat in this profile.',
    not_found: 'That message or line was not found.',
    restricted: 'This message is restricted and is not shown.',
    invalid_argument: 'The request was not valid.',
    unavailable: 'Ariadne could not read its memory tree. It tries again on the next refresh.',
    unreachable:
      'The Ariadne backend does not answer. Enable the ariadne-memory plugin in Hermes (plugins.enabled) and restart.',
    unexpected: 'Ariadne answered something unexpected.'
  },
  pageTitle: 'Memory tree',
  unreachableShort: "Couldn't reach Hermes",
  staleBanner: (reason, time) => `${reason} · showing data from ${time}`,
  emptyMemory: 'No messages yet. Chat with Hermes or import a conversation and the memory tree fills in here.',
  progress: (built, messages) => `${built} of ${messages} messages summarized`,
  percent: pct => `${pct}%`,
  upToDate: messages => `✓ Memory tree up to date · ${messages} ${messages === 1 ? 'message' : 'messages'}`,
  delayed: (count, when) =>
    `${count} ${count === 1 ? 'summary' : 'summaries'} delayed · next automatic retry ${when} · search still works`,
  retryNow: 'Retry now',
  retryBusy: 'Retrying…',
  retryTitle: 'Retry the delayed summaries now. Each retry may cost a model call.',
  retryOk: count => (count === 1 ? 'Retrying 1 summary now' : `Retrying ${count} summaries now`),
  retryNothing: 'Nothing to retry',
  retryNotRunning: when => `Retry now needs Hermes running here; it retries automatically ${when}`,
  retryNotRunningLate: when => `Retry now needs Hermes running here; the next automatic retry ${when}`,
  retriedNone: count => `Retried ${count} — none failing now`,
  retriedBusy: count => `Retried ${count} — still working; it continues in the background`,
  retriedSome: (count, failing) => `Retried ${count} — ${failing} still failing`,
  retryError: {
    storage_refused: "Retry was refused: Ariadne's storage folder failed its checks.",
    unavailable: "Couldn't ask for a retry. It retries automatically.",
    other: 'Retry did not work. It retries automatically.'
  },
  errorDetails: 'Error details',
  errorLine: (type, status, meaning, count) =>
    status ? `${type} · HTTP ${status}${meaning ? ` (${meaning})` : ''} ×${count}` : `${type} ×${count}`,
  httpRateLimited: 'rate limited by the provider',
  httpNotAuthorized: 'not authorized (check the API key)',
  httpRefused: 'access refused by the provider',
  httpRejected: 'request rejected',
  httpNotFound: 'model or endpoint not found',
  httpTimedOut: 'timed out',
  httpProviderError: 'provider error',
  httpOverloaded: 'provider overloaded',
  errorOnce: 'Each delayed summary has failed once',
  errorMost: count => `Some have failed up to ${count} times in a row`,
  noErrors: 'unknown error',
  details: 'Details',
  laneLive: 'Live chats',
  laneImport: 'Imported conversations',
  laneLiveLine: (built, messages, conversations) =>
    `${built} of ${messages} live messages summarized · ${conversations} ${conversations === 1 ? 'conversation' : 'conversations'}`,
  laneImportLine: (built, messages, conversations) =>
    `${built} of ${messages} imported messages summarized · ${conversations} ${conversations === 1 ? 'conversation' : 'conversations'}`,
  laneUpToDate: 'Up to date',
  laneQueue: (queued, asking, delayed) => `${queued} queued · ${asking} being summarized · ${delayed} delayed`,
  laneEntries: (built, entries) => `Tree entries: ${built} of ${entries} built`,
  importsTitle: 'Import sources',
  importRow: (source, conversations, built, messages) =>
    `${source} · ${conversations} ${conversations === 1 ? 'conversation' : 'conversations'} · ${built} of ${messages} messages summarized`,
  calls: (jobs, size) => `Summary calls so far: ${jobs} (${size} sent; counts, not billing)`,
  searchLabel: 'Search the archive',
  searchPlaceholder: 'Search exact text (case-sensitive)…',
  search: 'Search',
  clearSearch: 'Clear search',
  matches: (count, more) => `${count}${more ? '+' : ''} ${count === 1 && !more ? 'match' : 'matches'}`,
  noResults: 'No matching messages. Search is exact and case-sensitive.',
  noResultsYet: 'No matches in the latest messages searched so far.',
  restrictedSkipped: count => `${count} restricted messages are not shown.`,
  olderResults: 'Older results',
  openMessage: 'Open this message',
  emptyTree: 'No messages yet. Lines appear here as chats are archived.',
  collapseAll: 'Collapse all',
  breadcrumb: 'Breadcrumb',
  crumbRoot: messages => `All messages · ${messages}`,
  focusMissing: 'That line is not in the tree (yet).',
  msgs: count => `${count} ${count === 1 ? 'message' : 'messages'}`,
  convs: count => `${count} ${count === 1 ? 'conversation' : 'conversations'}`,
  undated: 'Undated',
  undatedCount: count => `${count} undated`,
  hintBrowse: 'Expand to browse',
  hintRead: 'Open to read',
  noDate: 'No date',
  pillLive: 'Live',
  pillImported: 'Imported',
  pillMixed: 'Mixed',
  badgeVerbatim: 'Kept verbatim',
  badgeAsking: 'Summarizing',
  badgePending: 'Summary pending',
  badgeGroupPending: 'Group summary pending',
  badgeRetrying: when => `Retrying ${when}`,
  badgeRetryingNoTime: 'Retrying',
  badgeOverdue: 'Retry overdue',
  copyId: id => `Copy id ${id}`,
  readerTitle: 'Original message',
  closeReader: 'Close',
  untitled: 'Untitled conversation',
  copyMessage: 'Copy message',
  conversationLabel: 'Conversation',
  previous: '↑ Previous',
  next: 'Next ↓',
  previousTitle: 'Previous message in this conversation (↑ or k)',
  nextTitle: 'Next message in this conversation (↓ or j)',
  msgChars: chars => `${chars} characters`,
  omitted: keys => `Other fields not shown: ${keys}`,
  loadMore: 'Load more',
  nodeChip: (id, n) => `memory ${id}+${n}`,
  nodeTip: 'Open this line in the memory tree',
  importDoneTitle: 'Ariadne: import finished',
  importDone: count => `Import summarized: ${count} messages ready`,
  view: 'View'
}

// -- small helpers -----------------------------------------------------------

const h = (type, props, ...kids) => {
  const { key, ...rest } = props || {}

  return kids.length === 0
    ? jsx(type, rest, key)
    : kids.length === 1
      ? jsx(type, { ...rest, children: kids[0] }, key)
      : jsxs(type, { ...rest, children: kids }, key)
}

const num = value => (Number.isFinite(value) ? value : 0)
const clip = (text, max) => (text.length > max ? `${text.slice(0, max)}…` : text)
const cap = text => text.charAt(0).toUpperCase() + text.slice(1)
const pctOf = (value, max) => (num(max) > 0 ? Math.min(100, Math.floor((100 * num(value)) / num(max))) : 0)
const within = (outer, inner) => outer.id <= inner.id && inner.id + inner.n <= outer.id + outer.n
const dots = parts => parts.filter(Boolean).join(' · ')
const keyOf = (id, n) => `${id}+${n}`

// "47 min", "2 h 5 min": a wait a person can plan around.
function wait(seconds) {
  const s = Math.max(0, Math.round(num(seconds)))

  if (s < 60) {
    return `${s} s`
  }

  const minutes = Math.round(s / 60)

  if (minutes < 60) {
    return `${minutes} min`
  }

  return minutes % 60 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min` : `${minutes / 60} h`
}

function bytes(count) {
  const n = num(count)

  return n >= 1e6 ? `${(n / 1e6).toFixed(2)} MB` : n >= 1e3 ? `${(n / 1e3).toFixed(1)} KB` : `${n} B`
}

// Dates arrive as ISO text (or null) and are shown in the reader's own locale and time zone.
const DATE = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' })
const DATE_TIME = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' })
const CLOCK = new Intl.DateTimeFormat(undefined, { timeStyle: 'short' })

function fmt(format, value) {
  const date = new Date(typeof value === 'number' ? value : String(value ?? ''))

  return Number.isNaN(date.getTime()) ? null : format.format(date)
}

function dateRange(first, last) {
  const a = new Date(String(first ?? ''))
  const b = new Date(String(last ?? ''))

  if (Number.isNaN(a.getTime()) || Number.isNaN(b.getTime())) {
    return fmt(DATE, first) || fmt(DATE, last)
  }

  return a <= b ? DATE.formatRange(a, b) : DATE.formatRange(b, a)
}

// A conversation title for a row: short, cut at a word.
function shortTitle(title, max) {
  const text = String(title).replace(/\s+/g, ' ').trim()

  if (text.length <= max) {
    return text
  }

  const cut = text.slice(0, max)
  const space = cut.lastIndexOf(' ')

  return `${(space > 8 ? cut.slice(0, space) : cut).trimEnd()}…`
}

// A leaf line of a kept-verbatim message reads `4561f0c4 2026-01-02T03:04:05Z user: text`.
const LEAF = /^([0-9a-f]{8}) (\S+) ([^\s:]{1,32}): ([\s\S]*)$/

function parseLeaf(text) {
  const found = LEAF.exec(text)

  return found ? { tag: found[1], date: found[2], role: found[3], body: found[4] } : null
}

// An error label is a type with an optional HTTP status: `RuntimeError:429`.
function parseErrorLabel(label) {
  const raw = clip(String(label ?? ''), 80)
  const found = /^(.*):(\d{3})$/.exec(raw)

  return found ? { type: found[1], status: found[2] } : { type: raw, status: '' }
}

// An import source is untrusted JSON text such as {"file":"export.json"}.
function sourceLabel(source) {
  const raw = String(source ?? '')

  try {
    const value = JSON.parse(raw)

    if (value && typeof value.file === 'string') {
      return clip(value.file, 120)
    }
  } catch {
    // not JSON: show it as it is
  }

  return clip(raw, 120)
}

const INT = /^\d{1,15}$/

// `::ariadne-node{id="12" n="4"}`: attrs are model output, so validate them.
function parseNode(attrs) {
  if (!attrs || !INT.test(attrs.id) || !INT.test(attrs.n)) {
    return null
  }

  const id = Number(attrs.id)
  const n = Number(attrs.n)

  if (n < 1 || !Number.isInteger(Math.log2(n)) || id % n !== 0) {
    return null
  }

  return { id, n }
}

// The lines from the one of size `top` down to `id+n`, each halving the size.
function ancestry(id, n, top) {
  const path = []

  for (let size = Math.max(top, n); size >= n; size /= 2) {
    path.push({ id: Math.floor(id / size) * size, n: size })
  }

  return path
}

const lanesOf = status => Object.values((status && status.lanes) || {})
const sum = (items, field) => items.reduce((total, item) => total + num(item[field]), 0)

const earliest = values => {
  const found = values.filter(Number.isFinite)

  return found.length ? Math.min(...found) : null
}

// The next automatic retry over all lanes: seconds left (0 when overdue) and epoch seconds.
const nextRetry = lanes => ({
  at: earliest(lanes.map(lane => lane.next_retry_at)),
  left: earliest(lanes.map(lane => lane.next_retry_in))
})

// When a retry happens: in N (with the clock time beyond an hour), overdue, or unknown.
function schedule({ at, left }) {
  const atMs = Number.isFinite(at) ? at * 1000 : null
  const seconds = Number.isFinite(left) ? left : atMs !== null ? (atMs - Date.now()) / 1000 : null
  const clock = atMs !== null ? fmt(CLOCK, atMs) : null

  if (seconds === null) {
    return { kind: 'unknown' }
  }

  return seconds > 0 ? { kind: 'future', seconds, clock: seconds > 3600 ? clock : null } : { kind: 'overdue', clock }
}

function whenText(t, when) {
  if (when.kind === 'future') {
    return when.clock ? t('whenInAt', wait(when.seconds), when.clock) : t('whenIn', wait(when.seconds))
  }

  if (when.kind === 'overdue') {
    return when.clock ? t('whenOverdue', when.clock) : t('whenOverdueNoTime')
  }

  return t('whenUnknown')
}

const HTTP_MEANING = {
  400: 'httpRejected',
  401: 'httpNotAuthorized',
  403: 'httpRefused',
  404: 'httpNotFound',
  408: 'httpTimedOut',
  429: 'httpRateLimited',
  500: 'httpProviderError',
  502: 'httpProviderError',
  503: 'httpProviderError',
  504: 'httpTimedOut',
  529: 'httpOverloaded'
}

// -- plugin-local state ------------------------------------------------------

let restRef = null
let ctxRef = null
let importSeen = null // previous poll: { done, messages } of the import lane
let focusSeq = 0

// Created in this order (the render harness finds them by it).
const $focus = atom(null) // { id, n, seq }: a line the explorer should open
const $search = atom('') // the submitted search query
const $reader = atom(null) // id of the message open in the reader
const $onPage = atom(false) // the explorer page is on screen
const $lastGood = atom(null) // { status, at }: the last status the backend answered
const $retry = atom(null) // the Retry now run: { phase: 'posting' | 'watching' | 'done', ... }

function openNode(id, n) {
  focusSeq += 1
  $focus.set({ id, n, seq: focusSeq })

  if (n === 1) {
    $reader.set(id)
  }

  host.navigate(PATH)
}

// -- data --------------------------------------------------------------------

// Always answers an object: {ok:true,...} or {ok:false,error:<code>}.
async function call(path, params, options) {
  if (!restRef) {
    return { ok: false, error: 'unreachable' }
  }

  const query = new URLSearchParams()

  for (const [key, value] of Object.entries(params || {})) {
    if (value !== null && value !== undefined) {
      query.set(key, String(value))
    }
  }

  try {
    const qs = query.toString()
    const answer = await restRef(qs ? `${path}?${qs}` : path, options)

    if (answer && answer.ok === true) {
      return answer
    }

    return { ok: false, error: answer && typeof answer.error === 'string' ? answer.error : 'unexpected' }
  } catch {
    return { ok: false, error: 'unreachable' }
  }
}

function observeImport(status) {
  const lane = status.lanes && status.lanes.import

  if (!lane) {
    return
  }

  const messages = num(lane.messages)
  const done = messages > 0 && num(lane.messages_built) >= messages
  const was = importSeen

  importSeen = { done, messages }

  // First poll after a (re)load only sets the baseline. An import can also start and
  // finish between two polls: more imported messages, all summarized again.
  if (was && done && (!was.done || messages > was.messages) && ctxRef) {
    const t = ctxRef.i18n.t
    const message = t('importDone', lane.messages)

    ctxRef.os.notify({ title: t('importDoneTitle'), body: message })

    // On the page the user already sees it finish: no toast.
    if (!$onPage.get()) {
      host.notify({ kind: 'success', message, action: { label: t('view'), onClick: () => host.navigate(PATH) } })
    }
  }
}

async function fetchStatus() {
  const answer = await call('/status')

  if (answer.ok) {
    observeImport(answer)
    $lastGood.set({ status: answer, at: Date.now() })
  }

  return answer
}

// Poll faster only while a summary call is in flight: summaries merely waiting (for a
// retry backoff, or for a builder that is not running here) change nothing sooner.
const busy = status => Boolean(status && status.ok && lanesOf(status).some(l => num(l.asking) > 0))

const useStatus = () =>
  useQuery({
    queryKey: [ID, 'status'],
    queryFn: fetchStatus,
    refetchInterval: query => (busy(query.state.data) ? POLL_BUSY_MS : POLL_MS),
    retry: false
  })

// While the backend does not answer, a poll keeps showing the last good answer.
function useApi(key, path, params, every) {
  const query = useQuery({
    queryKey: [ID, ...key],
    queryFn: () => call(path, params),
    refetchInterval: every || false,
    retry: false
  })

  // The last good answer is kept per query key: another key never shows it.
  const kept = useRef({ key: '', data: null })
  const data = query.data
  const keyText = JSON.stringify(key)

  if (data && data.ok) {
    kept.current = { key: keyText, data }
  }

  const reuse = data && data.error === 'unreachable' && kept.current.key === keyText

  return { data: reuse ? kept.current.data : data }
}

// -- shared pieces -----------------------------------------------------------

const errorKey = code => `error.${ERROR_CODES.includes(code) || code === 'unreachable' ? code : 'unexpected'}`

function ErrorNote({ code }) {
  const t = usePluginI18n(ID)

  return h('div', { className: cn('text-xs', MUTED), role: 'status' }, t(errorKey(code)))
}

// Loading / error / answer for a query result; `children` renders the answer.
function Gate({ data, children }) {
  const t = usePluginI18n(ID)

  if (!data) {
    return h('div', { className: cn('text-xs', MUTED) }, t('loading'))
  }

  return data.ok ? children(data) : h(ErrorNote, { code: data.error })
}

function ProgressBar({ value, max, label, thick }) {
  const pct = pctOf(value, max)

  return h(
    'div',
    {
      'aria-label': label,
      'aria-valuemax': 100,
      'aria-valuemin': 0,
      'aria-valuenow': pct,
      className: cn(thick ? 'h-2.5' : 'h-1', 'w-full overflow-hidden rounded-full bg-(--ui-bg-quaternary)'),
      role: 'progressbar'
    },
    h('div', { className: 'h-full rounded-full bg-(--ui-accent)', style: { width: `${pct}%` } })
  )
}

function Disclosure({ label, children }) {
  const [open, setOpen] = useState(false)

  return h(
    'div',
    { className: 'flex flex-col gap-2' },
    h(
      'button',
      {
        'aria-expanded': open,
        className: cn('flex w-fit items-center gap-1 rounded text-xs font-medium', MUTED, FOCUS_RING),
        onClick: () => setOpen(value => !value),
        type: 'button'
      },
      h(Codicon, { name: open ? 'chevron-down' : 'chevron-right', size: '0.75rem' }),
      label
    ),
    open && h('div', { className: 'flex flex-col gap-3 pl-4' }, children)
  )
}

// Where messages came from, as a pill: Live / Imported / Mixed (`imported` of `n` messages).
function originOf(imported, n) {
  if (!Number.isFinite(imported)) {
    return null
  }

  return imported <= 0 ? 'Live' : imported >= n ? 'Imported' : 'Mixed'
}

const hitOrigin = origin => (origin === 'live' ? 'Live' : origin === 'import' ? 'Imported' : null)

function Pill({ kind }) {
  const t = usePluginI18n(ID)

  return kind ? h('span', { className: BADGE }, t(`pill${kind}`)) : null
}

// -- status chip -------------------------------------------------------------

const CHIP = cn(
  'inline-flex h-full items-center gap-1 px-1.5 text-[0.6875rem] tabular-nums transition-colors hover:bg-(--chrome-action-hover) hover:text-foreground',
  FOCUS_RING
)

function Chip() {
  const t = usePluginI18n(ID)
  const query = useStatus()
  const status = query.data
  const open = () => host.navigate(PATH)

  if (!status) {
    return null
  }

  if (!status.ok) {
    return h(
      Tip,
      { label: t('chipOff', t(errorKey(status.error))) },
      h('button', { className: cn(CHIP, 'opacity-50', MUTED), onClick: open, type: 'button' }, t('chipName'))
    )
  }

  const lanes = lanesOf(status)
  const built = sum(lanes, 'messages_built')
  const messages = sum(lanes, 'messages')
  const retrying = sum(lanes, 'retrying')
  const done = lanes.length > 0 && lanes.every(l => l.up_to_date)
  const tone = retrying ? 'warn' : done ? 'good' : 'muted'
  const percent = Math.min(99, pctOf(built, messages))

  const tip = h(
    'div',
    { className: 'flex flex-col gap-0.5' },
    h('div', {}, t('tipSummaries', built, messages)),
    retrying > 0 && h('div', {}, t('tipRetry', whenText(t, schedule(nextRetry(lanes))))),
    h('div', {}, t('chipOpen'))
  )

  return h(
    Tip,
    { label: tip },
    h(
      'button',
      { className: cn(CHIP, MUTED), onClick: open, type: 'button' },
      h(StatusDot, { tone }),
      h('span', {}, retrying ? t('chipRetry', retrying) : done ? t('chipDone') : t('chipProgress', percent))
    )
  )
}

// -- explorer: progress ------------------------------------------------------

function Lane({ name, line, lane }) {
  const t = usePluginI18n(ID)

  if (!lane) {
    return null
  }

  const asking = num(lane.asking)
  const delayed = num(lane.retrying)
  const queued = Math.max(0, num(lane.waiting) - asking - delayed) // `waiting` includes both

  return h(
    'div',
    { className: 'flex flex-col gap-1' },
    h('div', { className: 'text-xs font-medium' }, name),
    h(
      'div',
      { className: cn('text-xs tabular-nums', MUTED) },
      t(line, num(lane.messages_built), num(lane.messages), num(lane.conversations))
    ),
    h(ProgressBar, { label: name, max: lane.messages, value: lane.messages_built }),
    h(
      'div',
      { className: cn('text-xs tabular-nums', MUTED) },
      lane.up_to_date ? t('laneUpToDate') : t('laneQueue', queued, asking, delayed),
      ' · ',
      t('laneEntries', num(lane.built), num(lane.summaries))
    )
  )
}

function DetailsBody({ status }) {
  const t = usePluginI18n(ID)
  const imports = Array.isArray(status.imports) ? status.imports.slice(0, 50) : []
  const calls = status.calls || {}

  return [
    h(Lane, { key: 'live', lane: status.lanes && status.lanes.live, line: 'laneLiveLine', name: t('laneLive') }),
    h(Lane, {
      key: 'import',
      lane: status.lanes && status.lanes.import,
      line: 'laneImportLine',
      name: t('laneImport')
    }),
    imports.length > 0 &&
      h(
        'div',
        { className: 'flex flex-col gap-1.5', key: 'sources' },
        h('div', { className: 'text-xs font-medium' }, t('importsTitle')),
        imports.map((row, index) =>
          h(
            'div',
            { className: 'flex flex-col gap-1', key: index },
            h(
              'div',
              { className: cn('text-xs tabular-nums', MUTED) },
              t(
                'importRow',
                sourceLabel(row.source),
                num(row.conversations),
                num(row.messages_built),
                num(row.messages)
              )
            ),
            h(ProgressBar, { label: sourceLabel(row.source), max: row.messages, value: row.messages_built })
          )
        )
      ),
    h(
      'div',
      { className: cn('text-xs tabular-nums', MUTED), key: 'calls' },
      t('calls', num(calls.logical_jobs), bytes(calls.request_bytes))
    )
  ]
}

// Error labels over all lanes, as `RuntimeError · HTTP 429 ×3`.
function ErrorDetails({ lanes }) {
  const t = usePluginI18n(ID)
  const total = {}

  for (const lane of lanes) {
    for (const [label, count] of Object.entries(lane.errors || {})) {
      const key = clip(String(label), 80)

      total[key] = (total[key] || 0) + num(count)
    }
  }

  const rows = Object.entries(total).slice(0, 16)
  const most = Math.max(0, ...lanes.map(lane => num(lane.most_failures)))

  return h(
    Disclosure,
    { label: t('errorDetails') },
    rows.length === 0
      ? h('div', { className: cn('text-xs', MUTED), key: 'none' }, t('noErrors'))
      : rows.map(([label, count]) => {
          const { type, status } = parseErrorLabel(label)
          const meaning = HTTP_MEANING[status] ? t(HTTP_MEANING[status]) : ''

          return h('div', { className: cn(MONO, MUTED), key: label }, t('errorLine', type, status, meaning, count))
        }),
    most > 0 &&
      h('div', { className: cn('text-xs', MUTED), key: 'most' }, most === 1 ? t('errorOnce') : t('errorMost', most))
  )
}

// Retry now: POST /retry, then watch the status until nothing is being asked, and say how it went.
function RetryNow({ lanes, refresh }) {
  const t = usePluginI18n(ID)
  const run = useValue($retry)
  const asking = sum(lanes, 'asking')
  const retrying = sum(lanes, 'retrying')
  const waiting = sum(lanes, 'waiting')
  const latest = useRef({ asking: 0, retrying: 0 })
  const watching = Boolean(run && run.phase === 'watching')
  const busyNow = Boolean(run && (run.phase === 'posting' || watching))

  latest.current = { asking, retrying }

  // `settled`: the status showed the builder asking, and now nothing is asked or delayed.
  const finish = outcome => {
    const now = $retry.get()

    if (now && now.phase === 'watching') {
      $retry.set({ phase: 'done', rearmed: now.rearmed, ...outcome })
    }
  }

  useEffect(() => {
    if (!watching) {
      return
    }

    if (asking > 0 && !run.saw) {
      $retry.set({ ...run, saw: true })
    } else if (asking === 0 && (run.saw || (retrying === 0 && waiting === 0))) {
      finish({ failing: Math.min(retrying, run.rearmed) })
    }
  }, [run, asking, retrying, waiting])

  // After two minutes the outcome is only claimed if the status shows the work settled.
  useEffect(() => {
    if (!watching) {
      return undefined
    }

    const id = setTimeout(
      () => {
        const now = $retry.get()
        const { asking: askingNow, retrying: retryingNow } = latest.current
        const settled = Boolean(now && now.saw && askingNow === 0 && retryingNow === 0)

        finish(settled ? { failing: 0 } : { unsettled: true })
      },
      Math.max(0, WATCH_MS - (Date.now() - run.startedAt))
    )

    return () => clearTimeout(id)
  }, [watching])

  const retry = async () => {
    $retry.set({ phase: 'posting' })

    const answer = await call('/retry', null, { method: 'POST', body: {} })
    const rearmed = answer.ok ? num(answer.rearmed) : 0

    $retry.set(
      rearmed > 0 ? { phase: 'watching', rearmed, saw: false, startedAt: Date.now() } : { phase: 'done', answer }
    )

    if (answer.ok && refresh) {
      refresh()
    }
  }

  const answer = run && run.answer
  let message = ''

  if (watching) {
    message = t('retryOk', run.rearmed)
  } else if (run && run.phase === 'done' && !answer) {
    message = run.unsettled
      ? t('retriedBusy', run.rearmed)
      : run.failing > 0
        ? t('retriedSome', run.rearmed, run.failing)
        : t('retriedNone', run.rearmed)
  } else if (answer && answer.ok) {
    message = t('retryNothing')
  } else if (answer && answer.error === 'not_running') {
    const when = schedule(nextRetry(lanes))

    message = t(when.kind === 'overdue' ? 'retryNotRunningLate' : 'retryNotRunning', whenText(t, when))
  } else if (answer) {
    const known = answer.error === 'storage_refused' || answer.error === 'unavailable'

    message = t(`retryError.${known ? answer.error : 'other'}`)
  }

  return h(
    'div',
    { className: 'flex flex-wrap items-center gap-2' },
    (retrying > 0 || busyNow) &&
      h(
        Button,
        { disabled: busyNow, onClick: retry, size: 'sm', title: t('retryTitle'), variant: 'secondary' },
        busyNow ? t('retryBusy') : t('retryNow')
      ),
    h('span', { 'aria-live': 'polite', className: cn('text-xs', PRIMARY), role: 'status' }, message)
  )
}

function Overview({ status, refresh }) {
  const t = usePluginI18n(ID)
  const lanes = lanesOf(status)
  const built = sum(lanes, 'messages_built')
  const messages = sum(lanes, 'messages')
  const retrying = sum(lanes, 'retrying')
  const done = lanes.length > 0 && lanes.every(l => l.up_to_date)
  const retryRun = useValue($retry)

  if (messages === 0) {
    return h('div', { className: cn('text-xs', MUTED) }, t('emptyMemory'))
  }

  return h(
    'div',
    { className: 'flex flex-col gap-3' },
    done
      ? h('div', { className: cn('text-sm font-medium', PRIMARY) }, t('upToDate', messages))
      : h(
          'div',
          { className: 'flex flex-col gap-2' },
          h(
            'div',
            { className: 'flex items-baseline justify-between gap-2' },
            h('span', { className: cn('text-sm font-medium tabular-nums', PRIMARY) }, t('progress', built, messages)),
            h('span', { className: cn('text-xs tabular-nums', MUTED) }, t('percent', pctOf(built, messages)))
          ),
          h(ProgressBar, { label: t('progress', built, messages), max: messages, thick: true, value: built })
        ),
    (retrying > 0 || retryRun) &&
      h(
        'div',
        { className: 'flex flex-col gap-2' },
        retrying > 0 &&
          h(
            'div',
            { className: cn('flex items-center gap-1.5 text-sm', PRIMARY) },
            h(Codicon, { name: 'warning', size: '0.875rem' }),
            t('delayed', retrying, whenText(t, schedule(nextRetry(lanes))))
          ),
        h(RetryNow, { lanes, refresh }),
        retrying > 0 && h(ErrorDetails, { lanes })
      ),
    h(Disclosure, { label: t('details') }, h(DetailsBody, { status }))
  )
}

// -- explorer: search --------------------------------------------------------

function Hit({ hit }) {
  const t = usePluginI18n(ID)
  const id = num(hit.id)

  return h(
    'button',
    {
      className: cn('flex flex-col gap-0.5 rounded px-1.5 py-1 text-left hover:bg-(--chrome-action-hover)', FOCUS_RING),
      onClick: () => openNode(id, 1),
      title: t('openMessage'),
      type: 'button'
    },
    h(
      'span',
      { className: cn('flex flex-wrap items-center gap-1.5 text-xs', MUTED) },
      h('span', { className: cn('font-medium', PRIMARY) }, hit.title ? clip(String(hit.title), 80) : t('untitled')),
      dots([fmt(DATE_TIME, hit.date) || t('noDate'), hit.role && cap(clip(String(hit.role), 24))]),
      h(Pill, { kind: hitOrigin(hit.origin) })
    ),
    h('span', { className: cn('whitespace-pre-wrap break-words text-xs', PRIMARY) }, String(hit.preview ?? ''))
  )
}

// One page of hits; "Older results" renders the next page below it, so the last page knows the total.
function SearchPart({ q, cursor, before }) {
  const t = usePluginI18n(ID)
  const [older, setOlder] = useState(null)
  const query = useApi(['search', q, cursor || ''], '/search', { cursor, limit: 20, q }, 0)

  return h(Gate, { data: query.data }, data => {
    const results = Array.isArray(data.results) ? data.results : []
    const more = typeof data.next_cursor === 'string' ? data.next_cursor : null
    const total = before + results.length
    const count = text => h('div', { className: cn('text-xs', MUTED), role: 'status' }, text)

    return h(
      'div',
      { className: 'flex flex-col gap-1' },
      // an empty page is only "no matches" when nothing older is left to search
      before === 0 &&
        results.length === 0 &&
        (more === null || older === null) &&
        h('div', { className: cn('text-xs', MUTED) }, t(more === null ? 'noResults' : 'noResultsYet')),
      before === 0 && older === null && results.length > 0 && count(t('matches', total, Boolean(more))),
      results.map(hit => h(Hit, { hit, key: `${hit.id}` })),
      num(data.restricted_skipped) > 0 &&
        h('div', { className: cn('text-xs', MUTED) }, t('restrictedSkipped', num(data.restricted_skipped))),
      older === null && more
        ? h(
            Button,
            { className: 'w-fit', onClick: () => setOlder(more), size: 'sm', variant: 'secondary' },
            t('olderResults')
          )
        : null,
      older !== null && h(SearchPart, { before: total, cursor: older, q }),
      before > 0 && older === null && count(t('matches', total, Boolean(more)))
    )
  })
}

function SearchPanel() {
  const t = usePluginI18n(ID)
  const q = useValue($search)
  const [draft, setDraft] = useState(q)
  const go = () => $search.set(draft.trim().slice(0, 500))

  const clear = () => {
    setDraft('')
    $search.set('')
  }

  return h(
    'div',
    { className: 'flex flex-col gap-2' },
    h(
      'div',
      { className: 'flex items-center gap-2' },
      h(Input, {
        'aria-label': t('searchLabel'),
        maxLength: 500,
        onChange: event => setDraft(event.target.value),
        onKeyDown: event => {
          if (event.key === 'Enter') {
            go()
          } else if (event.key === 'Escape') {
            clear()
          }
        },
        placeholder: t('searchPlaceholder'),
        value: draft
      }),
      h(Button, { onClick: go, size: 'sm', variant: 'secondary' }, t('search')),
      (draft || q) && h(Button, { onClick: clear, size: 'sm', variant: 'text' }, t('clearSearch'))
    ),
    q ? h(SearchPart, { before: 0, cursor: null, key: q, q }) : null
  )
}

// -- explorer: reader --------------------------------------------------------

function MessagePart({ id, at, first, last, loaded, onMore }) {
  const t = usePluginI18n(ID)
  const query = useApi(['message', id, at], '/message', { at, id }, 0)

  return h(Gate, { data: query.data }, data => {
    const omitted = Array.isArray(data.omitted_keys) ? data.omitted_keys.slice(0, 10).map(String).join(', ') : ''
    const next = Number.isInteger(data.next_at) ? data.next_at : null
    const content = String(data.content ?? '')

    loaded.current[at] = content

    return h(
      'div',
      { className: 'flex flex-col gap-2' },
      first &&
        h(
          'div',
          { className: 'flex flex-col gap-1' },
          h(
            'div',
            { className: cn('text-[0.6875rem] font-medium uppercase tracking-wide', MUTED) },
            t('conversationLabel')
          ),
          h(
            'div',
            { className: cn('text-base font-semibold', PRIMARY) },
            data.title ? clip(String(data.title), 160) : t('untitled')
          ),
          h(
            'div',
            { className: cn('flex flex-wrap items-center gap-1.5 text-xs', MUTED) },
            dots([cap(clip(String(data.role ?? ''), 24)), fmt(DATE_TIME, data.date) || t('noDate')]),
            h(Pill, { kind: hitOrigin(data.origin) }),
            h('span', { className: cn(MONO, MUTED) }, clip(String(data.conversation ?? ''), 16)),
            h(CopyButton, {
              appearance: 'inline',
              label: t('copyMessage'),
              text: () =>
                Object.keys(loaded.current)
                  .map(Number)
                  .sort((a, b) => a - b)
                  .map(key => loaded.current[key])
                  .join('')
            })
          )
        ),
      h(
        'div',
        {
          className: cn('font-sans text-sm leading-relaxed whitespace-pre-wrap break-words', PRIMARY),
          style: { maxWidth: '70ch' }
        },
        content
      ),
      first && h('div', { className: cn('text-xs', MUTED) }, t('msgChars', num(data.chars))),
      first && omitted && h('div', { className: cn('text-xs', MUTED) }, t('omitted', omitted)),
      last &&
        data.has_more &&
        next !== null &&
        h(Button, { className: 'w-fit', onClick: () => onMore(next), size: 'sm', variant: 'secondary' }, t('loadMore'))
    )
  })
}

function ReaderBody({ id }) {
  const [pages, setPages] = useState([0])
  const loaded = useRef({})

  return pages.map((at, index) =>
    h(MessagePart, {
      at,
      first: index === 0,
      id,
      key: at,
      last: index === pages.length - 1,
      loaded,
      onMore: next => setPages(list => (list.includes(next) ? list : [...list, next]))
    })
  )
}

// A neighbour's position, or null at the end of the conversation.
const neighbour = value => (Number.isInteger(value) && value >= 0 ? value : null)

function Reader({ id }) {
  const t = usePluginI18n(ID)
  const query = useApi(['message', id, 0], '/message', { at: 0, id }, 0)
  const data = query.data && query.data.ok ? query.data : null
  const previous = data ? neighbour(data.previous) : null
  const next = data ? neighbour(data.next) : null

  // ↑ / k and ↓ / j step through the conversation while the reader has focus.
  const onKeyDown = event => {
    if (event.altKey || event.ctrlKey || event.metaKey) {
      return
    }

    const back = event.key === 'ArrowUp' || event.key === 'k'
    const forward = event.key === 'ArrowDown' || event.key === 'j'
    const target = back ? previous : forward ? next : null

    if ((back || forward) && target !== null) {
      event.preventDefault()
      $reader.set(target)
    }
  }

  const step = (label, title, target) =>
    h(
      Button,
      { disabled: target === null, onClick: () => $reader.set(target), size: 'xs', title, variant: 'secondary' },
      label
    )

  return h(
    'section',
    {
      'aria-label': t('readerTitle'),
      className: cn('flex flex-col gap-3 rounded border border-(--ui-stroke-secondary) p-3', FOCUS_RING),
      onKeyDown,
      style: { alignSelf: 'start', maxHeight: '85vh', overflowY: 'auto', position: 'sticky', top: 0 },
      tabIndex: 0
    },
    h(
      'div',
      { className: 'flex flex-wrap items-center justify-between gap-2' },
      h('span', { className: cn('text-xs font-medium', MUTED) }, t('readerTitle')),
      h(
        'div',
        { className: 'flex items-center gap-1' },
        step(t('previous'), t('previousTitle'), previous),
        step(t('next'), t('nextTitle'), next),
        h(Button, { onClick: () => $reader.set(null), size: 'xs', variant: 'text' }, t('closeReader'))
      )
    ),
    h(ReaderBody, { id, key: id })
  )
}

// -- explorer: tree ----------------------------------------------------------

const TreeContext = createContext(null)

// Arrow keys walk the rows of the tree; Enter and Space press the focused row (it is a button).
function treeKey(event, { ctx, key, leaf, level, open }) {
  const root = ctx.treeRef.current
  const items = root ? Array.from(root.querySelectorAll('[role="treeitem"]')) : []
  const index = items.indexOf(event.currentTarget)
  const levelOf = item => Number(item.getAttribute('aria-level'))

  const go = target => {
    event.preventDefault()

    if (items[target]) {
      items[target].focus()
    }
  }

  if (event.key === 'ArrowDown') {
    go(Math.min(index + 1, items.length - 1))
  } else if (event.key === 'ArrowUp') {
    go(Math.max(index - 1, 0))
  } else if (event.key === 'Home') {
    go(0)
  } else if (event.key === 'End') {
    go(items.length - 1)
  } else if (event.key === 'ArrowRight' && !leaf) {
    event.preventDefault()

    if (!open) {
      ctx.toggle(key)
    } else if (items[index + 1] && levelOf(items[index + 1]) === level + 1) {
      go(index + 1)
    }
  } else if (event.key === 'ArrowLeft') {
    if (open) {
      event.preventDefault()
      ctx.toggle(key)
    } else {
      go(items.findLastIndex((item, i) => i < index && levelOf(item) < level))
    }
  }
}

function StateBadge({ line }) {
  const t = usePluginI18n(ID)

  if (line.state === 'built') {
    return line.called === false ? h('span', { className: BADGE }, t('badgeVerbatim')) : null
  }

  if (line.state === 'retrying') {
    const when = schedule({ at: line.retry_at, left: line.retry_in })

    return h(
      'span',
      { className: BADGE },
      h(StatusDot, { tone: 'warn' }),
      when.kind === 'future'
        ? t('badgeRetrying', whenText(t, when))
        : t(when.kind === 'overdue' ? 'badgeOverdue' : 'badgeRetryingNoTime')
    )
  }

  // A group's own summary can be pending while the messages under it are summarized.
  return h(
    'span',
    { className: BADGE },
    line.state === 'asking' ? t('badgeAsking') : num(line.n) > 1 ? t('badgeGroupPending') : t('badgePending')
  )
}

// What a row says about its messages: when, how many, which conversations and, for undated ones, from where.
function rowMeta(t, line, { date, leaf, n, role, title }) {
  const undated = num(line.undated)
  const sources = (Array.isArray(line.sources) ? line.sources : []).slice(0, 2).map(sourceLabel).join(', ')

  if (leaf) {
    return dots([
      date || (undated > 0 ? t('undated') : t('noDate')),
      undated > 0 && sources,
      role || t('msgs', n),
      title
    ])
  }

  const count = num(line.conversations)

  const titles = (Array.isArray(line.titles) ? line.titles : [])
    .filter(name => typeof name === 'string' && name.trim())
    .slice(0, 2)

  const names = titles.map(name => shortTitle(name, titles.length > 1 ? 24 : 48)).join(', ')
  const more = count - titles.length

  const conversations = [count > 0 && t('convs', count), names && (more > 0 ? `${names} +${more}` : names)]

  return undated >= n
    ? dots([t('undated'), sources, t('msgs', n), ...conversations])
    : dots([
        dateRange(line.first, line.last) || t('noDate'),
        t('msgs', n),
        undated > 0 && t('undatedCount', undated),
        undated > 0 && sources,
        ...conversations
      ])
}

// The start of a pending row's first message, as a quotation (archive text, shown as text only).
function Preview({ preview }) {
  const text = String(preview.text).replace(/\s+/g, ' ').trim()
  const role = preview.role ? cap(clip(String(preview.role), 24)) : ''

  return h(
    'span',
    { className: MUTED },
    role && h('span', { className: 'mr-1 text-[0.6875rem]' }, role),
    `“${text}${String(preview.text).length >= PREVIEW_CHARS ? '…' : ''}”`
  )
}

function Line({ line, level, parentText, parentPreview, titles }) {
  const t = usePluginI18n(ID)
  const ctx = useContext(TreeContext)
  const id = num(line.id)
  const n = num(line.n)
  const key = keyOf(id, n)
  const leaf = n < 2
  const open = !leaf && ctx.open.has(key)
  const target = Boolean(ctx.focus && ctx.focus.id === id && ctx.focus.n === n)
  const selected = target || (leaf && ctx.reader === id)
  const [hot, setHot] = useState(target)
  const ref = useRef(null)
  const text = typeof line.text === 'string' ? line.text : null
  const verbatim = leaf && text !== null ? parseLeaf(text) : null
  const body = verbatim ? verbatim.body : text
  const repeat = body !== null && body === parentText
  const named = Array.isArray(line.titles) ? line.titles.find(name => typeof name === 'string' && name) : null
  const legend = verbatim && titles[verbatim.tag] ? titles[verbatim.tag] : named
  const quoted = line.preview && typeof line.preview.text === 'string' ? line.preview : null
  // a group starts with its first child's first message: quote it once, at the top (a leaf
  // is that message, so it always shows it)
  const preview = quoted && (leaf || quoted.text !== parentPreview) ? quoted : null

  const meta = rowMeta(t, line, {
    date: leaf ? fmt(DATE_TIME, line.first || (verbatim && verbatim.date)) : null,
    leaf,
    n,
    role: verbatim ? cap(clip(verbatim.role, 24)) : '',
    title: legend ? shortTitle(legend, 48) : null
  })

  useEffect(() => {
    if (target && ref.current && ref.current.scrollIntoView) {
      ref.current.scrollIntoView({ block: 'center' })
    }
  }, [target])

  return h(
    'div',
    { className: 'flex flex-col', ref },
    h(
      'div',
      {
        className: cn(
          'flex items-start gap-1 rounded hover:bg-(--chrome-action-hover)',
          selected && 'bg-(--ui-bg-quaternary)'
        ),
        onBlur: event => {
          if (!event.currentTarget.contains(event.relatedTarget)) {
            setHot(target)
          }
        },
        onFocus: () => setHot(true),
        onMouseEnter: () => setHot(true),
        onMouseLeave: () => setHot(target)
      },
      h(
        'button',
        {
          'aria-expanded': leaf ? undefined : open,
          'aria-level': level,
          'aria-selected': selected,
          className: cn('flex min-w-0 flex-1 items-start gap-2 rounded px-1.5 py-1 text-left', FOCUS_RING),
          onClick: () => (leaf ? ctx.read(id, key) : ctx.toggle(key)),
          onFocus: () => ctx.setActive(key),
          onKeyDown: event => treeKey(event, { ctx, key, leaf, level, open }),
          role: 'treeitem',
          tabIndex: ctx.stop === key ? 0 : -1,
          type: 'button'
        },
        h(Codicon, { name: leaf ? 'comment' : open ? 'chevron-down' : 'chevron-right', size: '0.75rem' }),
        h(
          'span',
          { className: 'flex min-w-0 flex-col gap-0.5' },
          h(
            'span',
            { className: cn('flex flex-wrap items-center gap-1.5 text-xs', MUTED) },
            h(Pill, { kind: originOf(line.imported, n) }),
            meta,
            h(StateBadge, { line })
          ),
          h(
            'span',
            {
              className: cn('whitespace-pre-wrap break-words text-xs', repeat ? cn('italic', MUTED) : PRIMARY)
            },
            body !== null ? body : preview ? h(Preview, { preview }) : t(leaf ? 'hintRead' : 'hintBrowse')
          )
        )
      ),
      hot
        ? h(CopyButton, {
            appearance: 'inline',
            children: key,
            className: cn(MONO, MUTED),
            label: t('copyId', key),
            text: key
          })
        : h('span', { className: cn('shrink-0 px-1.5 py-0.5', MONO, MUTED) }, key)
    ),
    open &&
      h(
        'div',
        { className: 'ml-4 border-l border-(--ui-stroke-secondary) pl-2' },
        h(Children, { id, level, n, preview: quoted ? quoted.text : null, text })
      )
  )
}

const titlesOf = conversations => {
  const titles = {}

  for (const c of Array.isArray(conversations) ? conversations : []) {
    titles[String(c.tag)] = c.title
  }

  return titles
}

function Children({ id, n, level, preview, text }) {
  const query = useApi(['children', id, n], '/children', { id, n }, POLL_MS)

  return h(Gate, { data: query.data }, data => {
    const titles = titlesOf(data.conversations)

    return h(
      'div',
      { className: 'flex flex-col', role: 'none' },
      (Array.isArray(data.lines) ? data.lines : []).map(line =>
        h(Line, {
          key: keyOf(line.id, line.n),
          level: level + 1,
          line,
          parentPreview: preview,
          parentText: text,
          titles
        })
      )
    )
  })
}

function Breadcrumb({ lines, current, onReveal, onRoot, total }) {
  const t = usePluginI18n(ID)
  const here = current ? { id: Number(current.split('+')[0]), n: Number(current.split('+')[1]) } : null
  const root = here && lines.find(line => within({ id: num(line.id), n: num(line.n) }, here))
  const crumbs = here ? ancestry(here.id, here.n, root ? num(root.n) : here.n) : []

  return h(
    'nav',
    { 'aria-label': t('breadcrumb'), className: 'flex min-w-0 flex-wrap items-center gap-1 text-xs' },
    h(
      'button',
      {
        className: cn('rounded px-1', crumbs.length ? MUTED : PRIMARY, FOCUS_RING),
        onClick: onRoot,
        type: 'button'
      },
      t('crumbRoot', total)
    ),
    crumbs.map((crumb, index) =>
      h(
        'span',
        { className: 'flex items-center gap-1', key: keyOf(crumb.id, crumb.n) },
        h(Codicon, { name: 'chevron-right', size: '0.625rem' }),
        h(
          'button',
          {
            'aria-current': index === crumbs.length - 1 ? 'location' : undefined,
            className: cn('rounded px-1', MONO, index === crumbs.length - 1 ? PRIMARY : MUTED, FOCUS_RING),
            onClick: () => onReveal(crumb),
            type: 'button'
          },
          keyOf(crumb.id, crumb.n)
        )
      )
    )
  )
}

// Is the row `key` on screen? A root line is; any other is when its parent line is open and on screen.
function shown(key, roots, open) {
  const [id, n] = key.split('+').map(Number)

  if (roots.has(key)) {
    return true
  }

  const size = n * 2

  return (
    size <= MAX_ROW_N &&
    open.has(keyOf(Math.floor(id / size) * size, size)) &&
    shown(keyOf(Math.floor(id / size) * size, size), roots, open)
  )
}

const openPath = (id, n) => new Set(ancestry(id, n, MAX_ROW_N).map(c => keyOf(c.id, c.n)))

function Tree({ focus }) {
  const t = usePluginI18n(ID)
  const query = useApi(['roots'], '/roots', null, POLL_MS)
  const reader = useValue($reader)
  const treeRef = useRef(null)
  const [open, setOpen] = useState(() => (focus ? openPath(focus.id, focus.n) : new Set()))
  const [current, setCurrent] = useState(focus ? keyOf(focus.id, focus.n) : null)
  const [active, setActive] = useState(null)

  const toggle = key => {
    const next = new Set(open)

    if (!next.delete(key)) {
      next.add(key)
      setCurrent(key)
    }

    setOpen(next)
  }

  const read = (id, key) => {
    setCurrent(key)
    $reader.set(id)
  }

  const collapse = () => {
    setOpen(new Set())
    setCurrent(null)

    if ($focus.get()) {
      $focus.set(null)
    }
  }

  // A breadcrumb shows a line: open the way down to it, and read it when it is a message.
  const reveal = crumb => {
    setOpen(openPath(crumb.id, crumb.n))
    setCurrent(keyOf(crumb.id, crumb.n))

    if (crumb.n === 1) {
      $reader.set(crumb.id)
    }
  }

  return h(Gate, { data: query.data }, data => {
    const lines = Array.isArray(data.lines) ? data.lines : []
    const first = lines.length ? keyOf(lines[0].id, lines[0].n) : null
    const covered = !focus || lines.some(line => within({ id: num(line.id), n: num(line.n) }, focus))
    const titles = titlesOf(data.conversations)
    const roots = new Set(lines.map(line => keyOf(line.id, line.n)))
    // the tab stop stays on a row that exists; otherwise on the first root
    const stop = active !== null && shown(active, roots, open) ? active : first

    return h(
      TreeContext.Provider,
      { value: { first, focus, open, read, reader, setActive, stop, toggle, treeRef } },
      h(
        'div',
        { className: 'flex min-w-0 flex-col gap-1' },
        h(
          'div',
          { className: 'flex items-start justify-between gap-2' },
          h(Breadcrumb, { current, lines, onReveal: reveal, onRoot: collapse, total: num(data.messages) }),
          h(Button, { className: 'shrink-0', onClick: collapse, size: 'xs', variant: 'text' }, t('collapseAll'))
        ),
        focus && !covered && h('div', { className: cn('text-xs', MUTED) }, t('focusMissing')),
        lines.length === 0 && h('div', { className: cn('text-xs', MUTED) }, t('emptyTree')),
        h(
          'div',
          { className: 'flex flex-col', ref: treeRef, role: 'tree' },
          lines.map(line =>
            h(Line, { key: keyOf(line.id, line.n), level: 1, line, parentPreview: null, parentText: null, titles })
          )
        )
      )
    )
  })
}

// -- explorer: page ----------------------------------------------------------

function Page() {
  const t = usePluginI18n(ID)
  const focus = useValue($focus)
  const reader = useValue($reader)
  const last = useValue($lastGood)
  const query = useStatus()
  const answer = query.data

  useEffect(() => {
    $onPage.set(true)

    return () => {
      $onPage.set(false)

      // A finished Retry now outcome is not shown again on the next visit.
      const run = $retry.get()

      if (run && run.phase === 'done') {
        $retry.set(null)
      }
    }
  }, [])

  // While Hermes does not answer, keep showing the last status, labelled with when it was true.
  const stale = Boolean(answer && !answer.ok && last && STALE_ERRORS.includes(answer.error))
  const status = answer && answer.ok ? answer : stale ? last.status : null

  return h(
    'div',
    { className: 'h-full min-h-0 overflow-y-auto p-4 text-sm' },
    h(
      'div',
      { className: 'mx-auto flex w-full flex-col gap-4', style: { maxWidth: '60rem' } },
      h('h1', { className: 'text-base font-medium' }, t('pageTitle')),
      stale &&
        h(
          'div',
          { className: cn('flex items-center gap-1.5 text-xs', PRIMARY), role: 'status' },
          h(Codicon, { name: 'warning', size: '0.75rem' }),
          t(
            'staleBanner',
            answer.error === 'unreachable' ? t('unreachableShort') : t(errorKey(answer.error)),
            fmt(CLOCK, last.at) || t('unknownTime')
          )
        ),
      status
        ? h(
            'div',
            { className: 'flex flex-col gap-4' },
            h(Overview, { refresh: query.refetch, status }),
            h(SearchPanel, {}),
            h(
              'div',
              {
                className: 'grid gap-4',
                style: {
                  gridTemplateColumns: `repeat(auto-fit, minmax(${reader === null ? '0' : '22rem'}, 1fr))`
                }
              },
              h(Tree, { focus, key: focus ? focus.seq : 0 }),
              reader !== null && h(Reader, { id: reader })
            )
          )
        : h(Gate, { data: answer }, () => null)
    )
  )
}

// -- transcript directive ----------------------------------------------------

function NodeLink({ attrs, source }) {
  const t = usePluginI18n(ID)
  const node = parseNode(attrs)

  if (!node) {
    return h('span', { className: MUTED }, clip(String(source ?? ''), 200))
  }

  return h(
    Tip,
    { label: t('nodeTip') },
    h(
      'button',
      {
        className: cn(BADGE, 'cursor-pointer font-mono hover:text-foreground', FOCUS_RING),
        onClick: () => openNode(node.id, node.n),
        type: 'button'
      },
      t('nodeChip', node.id, node.n)
    )
  )
}

// -- plugin ------------------------------------------------------------------

export default {
  id: ID,
  name: 'Ariadne',
  register(ctx) {
    restRef = (path, opts) => ctx.rest(path, opts)
    ctxRef = ctx
    ctx.onDispose(() => {
      restRef = null
      ctxRef = null
    })
    ctx.i18n.register({ en })

    ctx.registerMany([
      { id: 'page', area: ROUTES_AREA, data: { path: PATH }, render: () => jsx(Page, {}) },
      { id: 'chip', area: STATUSBAR_AREAS.right, order: 90, render: () => jsx(Chip, {}) },
      {
        id: 'node',
        area: TRANSCRIPT_DIRECTIVE_AREA,
        data: { name: 'ariadne-node', render: ({ attrs, source }) => jsx(NodeLink, { attrs, source }) }
      }
    ])

    const labels = () =>
      ctx.registerMany([
        {
          id: 'nav',
          area: SIDEBAR_NAV_AREA,
          order: 60,
          data: { codicon: 'type-hierarchy', label: ctx.i18n.t('name'), path: PATH }
        },
        {
          id: 'open',
          area: PALETTE_AREA,
          data: {
            id: 'ariadne-memory.open',
            keywords: ['ariadne', 'memory', 'tree', 'summary'],
            label: ctx.i18n.t('openCommand'),
            run: () => host.navigate(PATH)
          }
        }
      ])

    let disposeLabels = labels()

    ctx.i18n.onLocaleChange(() => {
      disposeLabels()
      disposeLabels = labels()
    })
  }
}
