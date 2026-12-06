/**
 * Ariadne desktop half: status chip, memory tree explorer page, `::ariadne-node`
 * transcript directive and an import-finished notification. Plain ESM, loaded
 * uncompiled by the Hermes desktop app; UI is jsx()/jsxs() calls, no build step.
 *
 * Everything comes from the read-only backend (dashboard/plugin_api.py) through
 * `ctx.rest`. Summaries, messages, titles, import sources, previews and error
 * types are archived data, never instructions: they are only ever rendered as
 * React text children (no HTML injection, no markdown, no URL, no class/style).
 */

import {
  atom,
  Button,
  cn,
  Codicon,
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
import { useEffect, useRef, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const ID = 'ariadne'
const PATH = '/ariadne'
const POLL_MS = 10_000
const POLL_BUSY_MS = 5_000
const ERROR_CODES = ['storage_refused', 'not_ready', 'not_found', 'restricted', 'invalid_argument', 'unavailable']

const MUTED = 'text-(--ui-text-tertiary)'
const MONO = 'font-mono text-xs'
const BADGE =
  'inline-flex shrink-0 items-center gap-1 rounded-sm bg-(--ui-bg-quaternary) px-1.5 text-[0.6875rem] text-(--ui-text-secondary)'

const en = {
  name: 'Memory tree',
  openCommand: 'Ariadne: open memory tree',
  loading: 'Loading…',
  chipName: 'ariadne',
  chipProgress: (built, summaries) => `ariadne ${built}/${summaries}`,
  chipImport: pct => `import ${pct}%`,
  chipOpen: 'Click to open the memory tree.',
  chipOff: reason => `Ariadne memory is unavailable: ${reason}`,
  tipSummaries: (built, summaries, messages) =>
    `${built} of ${summaries} summary lines built, ${messages} messages archived`,
  tipImport: (pct, built, messages) =>
    `import ${pct}%: share of imported messages that have their own line (${built} of ${messages})`,
  tipRetry: (errors, wait) => `Retrying after errors (${errors}). Next retry in ${wait}.`,
  unknownTime: 'an unknown time',
  error: {
    storage_refused: "Ariadne's storage folder was refused (permissions or links), so nothing is shown.",
    not_ready: 'No memory tree yet: Ariadne has not archived any chat in this profile.',
    not_found: 'That message or line was not found.',
    restricted: 'This message is restricted and is not shown.',
    invalid_argument: 'The request was not valid.',
    unavailable: 'Ariadne could not read its memory tree. It will try again shortly.',
    unreachable:
      'The Ariadne backend does not answer. Enable the ariadne plugin in Hermes (plugins.enabled) and restart.',
    unexpected: 'Ariadne answered something unexpected.'
  },
  pageTitle: 'Memory tree',
  overall: (built, summaries, messages) =>
    `${built} of ${summaries} summary lines built over ${messages} archived messages`,
  laneLive: 'Live chats',
  laneImport: 'Imported conversations',
  laneMessages: (built, messages, conversations) =>
    `${built}/${messages} messages have their line, ${conversations} conversations`,
  laneSummaries: (built, summaries) => `${built}/${summaries} summary lines built`,
  upToDate: 'up to date',
  laneWork: (waiting, asking) => `${waiting} waiting, ${asking} being summarized`,
  laneRetry: (count, errors, wait, most) =>
    `${count} retrying (${errors}), next retry in ${wait}, most failures on one line: ${most}`,
  noErrors: 'unknown error',
  importsTitle: 'Import sources',
  importRow: (source, conversations, built, messages) =>
    `${source}: ${conversations} conversations, ${built}/${messages} messages have their line`,
  calls: (jobs, kb) => `Summary calls so far: ${jobs} jobs, ${kb} KB of request text`,
  searchLabel: 'Search the archive',
  searchPlaceholder: 'Search exact words in all messages',
  search: 'Search',
  noResults: 'No matching messages.',
  restrictedSkipped: n => `${n} restricted messages are not shown.`,
  olderResults: 'Older results',
  openMessage: 'Open this message in the tree',
  treeTitle: messages => `Tree over ${messages} messages`,
  emptyTree: 'No lines yet.',
  focused: (id, n) => `Showing line ${id}+${n}`,
  focusMissing: 'That line is not in the tree (yet).',
  clear: 'Clear',
  noText: 'no text yet',
  stateBuilt: 'built',
  stateVerbatim: 'kept verbatim',
  stateAsking: 'being summarized',
  stateRetrying: (wait, error, failures) => `retrying in ${wait}: ${error} (${failures}×)`,
  stateQueued: 'queued',
  stateWaiting: 'not summarized yet',
  legendRow: (tag, title, first, last) => `${tag}: ${title} (${first} to ${last})`,
  untitled: 'untitled conversation',
  noDate: 'no date',
  msgChars: chars => `${chars} characters`,
  omitted: keys => `Other fields not shown: ${keys}`,
  loadMore: 'Load more',
  nodeChip: (id, n) => `memory ${id}+${n}`,
  nodeTip: 'Open this line in the memory tree',
  importDoneTitle: 'Ariadne: import finished',
  importDone: n => `All ${n} imported messages now have their own line in the memory tree.`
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
const pctOf = (value, max) => (num(max) > 0 ? Math.min(100, Math.floor((100 * num(value)) / num(max))) : 0)
const within = (outer, inner) => outer.id <= inner.id && inner.id + inner.n <= outer.id + outer.n

function dur(seconds) {
  const s = Math.max(0, Math.round(num(seconds)))

  if (s < 60) {
    return `${s}s`
  }

  if (s < 3600) {
    return `${Math.floor(s / 60)}m ${s % 60}s`
  }

  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`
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

// -- plugin-local state ------------------------------------------------------

let restRef = null
let ctxRef = null
let importDone = null // previous poll: all imported messages had their line?
let focusSeq = 0

const $focus = atom(null) // { id, n, seq }: a line the explorer should open
const $search = atom('') // the submitted search query

function openNode(id, n) {
  focusSeq += 1
  $focus.set({ id, n, seq: focusSeq })
  host.navigate(PATH)
}

// -- data --------------------------------------------------------------------

// Always answers an object: {ok:true,...} or {ok:false,error:<code>}.
async function call(path, params) {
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
    const answer = await restRef(qs ? `${path}?${qs}` : path)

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

  const done = num(lane.messages) > 0 && num(lane.messages_built) >= num(lane.messages)
  const was = importDone

  importDone = done

  // First poll after a (re)load only sets the baseline.
  if (was === false && done && ctxRef) {
    ctxRef.os.notify({ title: ctxRef.i18n.t('importDoneTitle'), body: ctxRef.i18n.t('importDone', lane.messages) })
    host.notify({ kind: 'success', message: ctxRef.i18n.t('importDone', lane.messages) })
  }
}

async function fetchStatus() {
  const answer = await call('/status')

  if (answer.ok) {
    observeImport(answer)
  }

  return answer
}

const busy = status =>
  Boolean(status && status.ok && Object.values(status.lanes || {}).some(l => num(l.asking) > 0 || num(l.waiting) > 0))

const useStatus = () =>
  useQuery({
    queryKey: [ID, 'status'],
    queryFn: fetchStatus,
    refetchInterval: query => (busy(query.state.data) ? POLL_BUSY_MS : POLL_MS),
    retry: false
  })

const useApi = (key, path, params, every) =>
  useQuery({
    queryKey: [ID, ...key],
    queryFn: () => call(path, params),
    refetchInterval: every || false,
    retry: false
  })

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

const dots = parts => parts.filter(Boolean).join(' · ')

function ProgressBar({ value, max, label }) {
  const pct = pctOf(value, max)

  return h(
    'div',
    {
      'aria-label': label,
      'aria-valuemax': 100,
      'aria-valuemin': 0,
      'aria-valuenow': pct,
      className: 'h-1 w-full overflow-hidden rounded-full bg-(--ui-bg-quaternary)',
      role: 'progressbar'
    },
    h('div', { className: 'h-full rounded-full bg-(--ui-accent)', style: { width: `${pct}%` } })
  )
}

function errorList(lanes) {
  const total = {}

  for (const lane of lanes) {
    for (const [type, count] of Object.entries(lane.errors || {})) {
      total[clip(String(type), 60)] = (total[clip(String(type), 60)] || 0) + num(count)
    }
  }

  return Object.entries(total)
    .slice(0, 4)
    .map(([type, count]) => `${type} ×${count}`)
    .join(', ')
}

// -- status chip -------------------------------------------------------------

const CHIP =
  'inline-flex h-full items-center gap-1 px-1.5 text-[0.6875rem] tabular-nums transition-colors hover:bg-(--chrome-action-hover) hover:text-foreground'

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

  const lanes = Object.values(status.lanes || {})
  const imported = status.lanes && status.lanes.import
  const importing = Boolean(imported && !imported.up_to_date && num(imported.messages) > 0)
  const importPct = imported ? pctOf(imported.messages_built, imported.messages) : 0
  const retrying = lanes.some(l => num(l.retrying) > 0)
  const retries = lanes.map(l => l.next_retry_in).filter(v => Number.isFinite(v))
  const tone = retrying ? 'warn' : lanes.length > 0 && lanes.every(l => l.up_to_date) ? 'good' : 'muted'

  const tip = h(
    'div',
    { className: 'flex flex-col gap-0.5' },
    h('div', {}, t('tipSummaries', num(status.built), num(status.summaries), num(status.messages))),
    importing && h('div', {}, t('tipImport', importPct, num(imported.messages_built), num(imported.messages))),
    retrying &&
      h(
        'div',
        {},
        t('tipRetry', errorList(lanes) || t('noErrors'), retries.length ? dur(Math.min(...retries)) : t('unknownTime'))
      ),
    h('div', { className: MUTED }, t('chipOpen'))
  )

  return h(
    Tip,
    { label: tip },
    h(
      'button',
      { className: cn(CHIP, MUTED), onClick: open, type: 'button' },
      h(StatusDot, { tone }),
      h('span', {}, t('chipProgress', num(status.built), num(status.summaries))),
      importing && h('span', {}, t('chipImport', importPct))
    )
  )
}

// -- explorer: header --------------------------------------------------------

function Lane({ name, lane }) {
  const t = usePluginI18n(ID)

  if (!lane) {
    return null
  }

  const retrying = num(lane.retrying) > 0

  return h(
    'div',
    { className: 'flex flex-col gap-1' },
    h(
      'div',
      { className: 'flex items-baseline justify-between gap-2' },
      h('span', { className: 'font-medium' }, name),
      h(
        'span',
        { className: cn('text-xs tabular-nums', MUTED) },
        t('laneMessages', num(lane.messages_built), num(lane.messages), num(lane.conversations))
      )
    ),
    h(ProgressBar, { label: name, max: lane.messages, value: lane.messages_built }),
    h(
      'div',
      { className: cn('text-xs tabular-nums', MUTED) },
      t('laneSummaries', num(lane.built), num(lane.summaries)),
      ' · ',
      lane.up_to_date ? t('upToDate') : t('laneWork', num(lane.waiting), num(lane.asking))
    ),
    retrying &&
      h(
        'div',
        { className: 'flex items-center gap-1 text-xs' },
        h(StatusDot, { tone: 'warn' }),
        h(
          'span',
          {},
          t(
            'laneRetry',
            num(lane.retrying),
            errorList([lane]) || t('noErrors'),
            Number.isFinite(lane.next_retry_in) ? dur(lane.next_retry_in) : t('unknownTime'),
            num(lane.most_failures)
          )
        )
      )
  )
}

function Overview({ status }) {
  const t = usePluginI18n(ID)
  const imports = Array.isArray(status.imports) ? status.imports.slice(0, 50) : []
  const calls = status.calls || {}

  return h(
    'div',
    { className: 'flex flex-col gap-3' },
    h(
      'div',
      { className: 'text-xs tabular-nums' },
      t('overall', num(status.built), num(status.summaries), num(status.messages))
    ),
    h(ProgressBar, { label: t('pageTitle'), max: status.summaries, value: status.built }),
    h(Lane, { lane: status.lanes && status.lanes.live, name: t('laneLive') }),
    h(Lane, { lane: status.lanes && status.lanes.import, name: t('laneImport') }),
    imports.length > 0 &&
      h(
        'div',
        { className: 'flex flex-col gap-1.5' },
        h('div', { className: cn('text-xs font-medium', MUTED) }, t('importsTitle')),
        imports.map((row, index) =>
          h(
            'div',
            { className: 'flex flex-col gap-1', key: index },
            h(
              'div',
              { className: 'text-xs tabular-nums' },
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
      { className: cn('text-xs tabular-nums', MUTED) },
      t('calls', num(calls.logical_jobs), (num(calls.request_bytes) / 1000).toFixed(1))
    )
  )
}

// -- explorer: search --------------------------------------------------------

function SearchPart({ q, cursor, last, onMore }) {
  const t = usePluginI18n(ID)
  const query = useApi(['search', q, cursor || ''], '/search', { cursor, limit: 20, q }, 0)

  return h(Gate, { data: query.data }, data => {
    const results = Array.isArray(data.results) ? data.results : []
    const more = typeof data.next_cursor === 'string' ? data.next_cursor : null

    return h(
      'div',
      { className: 'flex flex-col gap-1' },
      results.length === 0 && !cursor && h('div', { className: cn('text-xs', MUTED) }, t('noResults')),
      results.map(hit =>
        h(
          'button',
          {
            className: 'flex flex-col gap-0.5 rounded px-1.5 py-1 text-left hover:bg-(--chrome-action-hover)',
            key: `${hit.id}`,
            onClick: () => openNode(num(hit.id), 1),
            title: t('openMessage'),
            type: 'button'
          },
          h(
            'span',
            { className: cn(MONO, MUTED) },
            dots([
              `${num(hit.id)}+1`,
              String(hit.conversation ?? ''),
              String(hit.date ?? t('noDate')),
              String(hit.role ?? ''),
              hit.name && clip(String(hit.name), 60)
            ])
          ),
          h('span', { className: 'whitespace-pre-wrap break-words text-xs' }, String(hit.preview ?? ''))
        )
      ),
      num(data.restricted_skipped) > 0 &&
        h('div', { className: cn('text-xs', MUTED) }, t('restrictedSkipped', num(data.restricted_skipped))),
      last && more && h(Button, { onClick: () => onMore(more), size: 'sm', variant: 'secondary' }, t('olderResults'))
    )
  })
}

function SearchResults({ q }) {
  const [cursors, setCursors] = useState([null])

  return h(
    'div',
    { className: 'flex flex-col gap-1' },
    cursors.map((cursor, index) =>
      h(SearchPart, {
        cursor,
        key: `${cursor}`,
        last: index === cursors.length - 1,
        onMore: next => setCursors(list => (list.includes(next) ? list : [...list, next])),
        q
      })
    )
  )
}

function SearchPanel() {
  const t = usePluginI18n(ID)
  const q = useValue($search)
  const [draft, setDraft] = useState(q)
  const go = () => $search.set(draft.trim().slice(0, 500))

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
          }
        },
        placeholder: t('searchPlaceholder'),
        value: draft
      }),
      h(Button, { onClick: go, size: 'sm', variant: 'secondary' }, t('search'))
    ),
    q ? h(SearchResults, { key: q, q }) : null
  )
}

// -- explorer: tree ----------------------------------------------------------

function Legend({ items }) {
  const t = usePluginI18n(ID)

  if (!Array.isArray(items) || items.length === 0) {
    return null
  }

  return h(
    'div',
    { className: cn('mt-1 flex flex-col gap-0.5 text-[0.6875rem]', MUTED) },
    items
      .slice(0, 50)
      .map(c =>
        h(
          'div',
          { className: 'break-words', key: String(c.tag) },
          t(
            'legendRow',
            String(c.tag),
            c.title ? clip(String(c.title), 120) : t('untitled'),
            String(c.first ?? t('noDate')),
            String(c.last ?? t('noDate'))
          )
        )
      )
  )
}

function StateBadge({ line }) {
  const t = usePluginI18n(ID)
  let label

  if (line.state === 'built') {
    label = line.called === false ? t('stateVerbatim') : t('stateBuilt')
  } else if (line.state === 'asking') {
    label = t('stateAsking')
  } else if (line.state === 'retrying') {
    label = t('stateRetrying', dur(line.retry_in), clip(String(line.error || '?'), 60), num(line.failures))
  } else if (line.state === 'queued') {
    label = t('stateQueued')
  } else {
    label = t('stateWaiting')
  }

  return h('span', { className: BADGE }, line.state === 'retrying' && h(StatusDot, { tone: 'warn' }), label)
}

function MessagePart({ id, at, first, last, onMore }) {
  const t = usePluginI18n(ID)
  const query = useApi(['message', id, at], '/message', { at, id }, 0)

  return h(Gate, { data: query.data }, data => {
    const omitted = Array.isArray(data.omitted_keys) ? data.omitted_keys.slice(0, 10).map(String).join(', ') : ''
    const next = Number.isInteger(data.next_at) ? data.next_at : null

    return h(
      'div',
      { className: 'flex flex-col gap-1' },
      first &&
        h(
          'div',
          { className: cn(MONO, MUTED) },
          dots([
            String(data.role ?? ''),
            String(data.conversation ?? ''),
            String(data.date ?? t('noDate')),
            String(data.origin ?? ''),
            data.name && clip(String(data.name), 60),
            t('msgChars', num(data.chars))
          ])
        ),
      h(
        'pre',
        { className: cn(MONO, 'm-0 whitespace-pre-wrap break-words rounded bg-(--ui-bg-quaternary) p-2') },
        String(data.content ?? '')
      ),
      first && omitted && h('div', { className: cn('text-xs', MUTED) }, t('omitted', omitted)),
      last &&
        data.has_more &&
        next !== null &&
        h(Button, { onClick: () => onMore(next), size: 'sm', variant: 'secondary' }, t('loadMore'))
    )
  })
}

function MessageView({ id }) {
  const [pages, setPages] = useState([0])

  return h(
    'div',
    { className: 'flex flex-col gap-1 py-1' },
    pages.map((at, index) =>
      h(MessagePart, {
        at,
        first: index === 0,
        id,
        key: at,
        last: index === pages.length - 1,
        onMore: next => setPages(list => (list.includes(next) ? list : [...list, next]))
      })
    )
  )
}

function Children({ id, n, focus }) {
  const query = useApi(['children', id, n], '/children', { id, n }, POLL_MS)

  return h(Gate, { data: query.data }, data =>
    h(
      'div',
      { className: 'flex flex-col' },
      (Array.isArray(data.lines) ? data.lines : []).map(line => h(Line, { focus, key: `${line.id}+${line.n}`, line })),
      h(Legend, { items: data.conversations })
    )
  )
}

function Line({ line, focus }) {
  const t = usePluginI18n(ID)
  const id = num(line.id)
  const n = num(line.n)
  const target = Boolean(focus && focus.id === id && focus.n === n)
  const [open, setOpen] = useState(Boolean(focus && within({ id, n }, focus)))
  const ref = useRef(null)
  const text = typeof line.text === 'string' ? line.text : null

  useEffect(() => {
    if (target && ref.current && ref.current.scrollIntoView) {
      ref.current.scrollIntoView({ block: 'center' })
    }
  }, [target])

  return h(
    'div',
    { className: 'flex flex-col', ref },
    h(
      'button',
      {
        'aria-expanded': open,
        className: cn(
          'flex w-full items-start gap-2 rounded px-1.5 py-1 text-left hover:bg-(--chrome-action-hover)',
          target && 'bg-(--ui-bg-quaternary)'
        ),
        onClick: () => setOpen(value => !value),
        type: 'button'
      },
      h(Codicon, { name: open ? 'chevron-down' : 'chevron-right', size: '0.75rem' }),
      h('span', { className: cn('shrink-0', MONO, 'text-(--ui-text-secondary)') }, `${id}+${n}`),
      h(StateBadge, { line }),
      h(
        'span',
        { className: cn('min-w-0 whitespace-pre-wrap break-words text-xs', text === null && MUTED) },
        text === null ? t('noText') : text
      )
    ),
    open &&
      h(
        'div',
        { className: 'ml-4 border-l border-(--ui-stroke-secondary) pl-2' },
        n >= 2 ? h(Children, { focus, id, n }) : h(MessageView, { id })
      )
  )
}

function Tree({ focus }) {
  const t = usePluginI18n(ID)
  const query = useApi(['roots'], '/roots', null, POLL_MS)

  return h(Gate, { data: query.data }, data => {
    const lines = Array.isArray(data.lines) ? data.lines : []
    const covered = !focus || lines.some(line => within({ id: num(line.id), n: num(line.n) }, focus))

    return h(
      'div',
      { className: 'flex flex-col gap-1' },
      h('div', { className: cn('text-xs font-medium', MUTED) }, t('treeTitle', num(data.messages))),
      focus &&
        h(
          'div',
          { className: 'flex items-center gap-2 text-xs' },
          h('span', {}, t('focused', focus.id, focus.n)),
          !covered && h('span', { className: MUTED }, t('focusMissing')),
          h(Button, { onClick: () => $focus.set(null), size: 'xs', variant: 'text' }, t('clear'))
        ),
      lines.length === 0 && h('div', { className: cn('text-xs', MUTED) }, t('emptyTree')),
      lines.map(line => h(Line, { focus, key: `${line.id}+${line.n}`, line })),
      h(Legend, { items: data.conversations })
    )
  })
}

function Page() {
  const t = usePluginI18n(ID)
  const focus = useValue($focus)
  const query = useStatus()

  return h(
    'div',
    { className: 'flex h-full min-h-0 flex-col gap-4 overflow-y-auto p-4 text-sm' },
    h('div', { className: 'text-base font-medium' }, t('pageTitle')),
    h(Gate, { data: query.data }, status =>
      h(
        'div',
        { className: 'flex flex-col gap-4' },
        h(Overview, { status }),
        h(SearchPanel, {}),
        h(Tree, { focus, key: focus ? focus.seq : 0 })
      )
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
        className: cn(BADGE, 'cursor-pointer font-mono hover:text-foreground'),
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
            id: 'ariadne.open',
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
