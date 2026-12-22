# Ariadne plugin guide

What the plugin does for you is summarized in the [README](../README.md). This
guide is the reference: how the view and tools work, what summaries cost,
settings, install details, storage and the real-model test results.

One Hermes plugin, `ariadne-memory` (formerly `ariadne`, see
[Upgrading from the `ariadne` plugin name](#upgrading-from-the-ariadne-plugin-name)),
that you select in **both** settings slots:

| Slot | Setting | What it does now |
|---|---|---|
| Memory provider | `memory.provider: ariadne-memory` | Profile notes (`ariadne_notes`), one-way mirror of built-in memory writes, recall of relevant notes each turn, `ariadne_import_file` and `ariadne_import` for archiving conversations |
| Context engine | `context.engine: ariadne` (the engine's own name) | One summary tree per profile over all primary conversations; each request carries the tree view plus this chat's recent messages; tools `ariadne_zoom`, `ariadne_search`, `ariadne_memory_status` |

Status: **experimental prerelease (v0.4.0); use a dedicated development profile**. The
tree replaces the v0.2 rolling summary and past-conversation index. The
dev-profile results with a real model (one provider) are in
[Ship gate](#ship-gate); read [Limitations](#limitations) and
[Rollback](#rollback) before installing.

## The memory tree

Ariadne keeps one chronological tree per profile over **every primary
conversation**, live chats and imported ones. Subagent and cron sessions are
not included. There is no per-source rule: every chat in the profile can see
every other chat's summaries and exact messages.

Every request the engine sends is:

1. the host prefix (system messages), unchanged;
2. the **view**: one assistant message of `id+n|text` lines (each line a
   summary of `n` messages starting at message `id`), followed by a user message;
3. this chat's most recent messages verbatim (`tail_bytes`, default 32768).

This chat's older messages are dropped from the request only once built
summaries cover them. A stretch not yet summarized collapses into one range line
(`first..last|(N messages not summarized yet ...)`), so the view stays small
right after a big import.

When the request does not fit the budget, Ariadne sends a smaller view instead of
the full history, trying in turn:

1. less of this chat verbatim (`tail_bytes` down to a quarter, then 0; the
   previous and the current exchange always stay verbatim);
2. older lines merged further into their built summaries (fewer, coarser lines,
   down to every line merged as far as built summaries allow);
3. a navigation-only index (`compact_view`): zoomable ranges instead of
   summary text, with all of this chat's messages verbatim.

The first that fits is sent; memory status shows which (`step_down`,
`compact_view`). Only when the messages that must stay verbatim do not fit beside
even the smallest view does Ariadne decline (`over_budget`), and Hermes sends
the original request. Those are the previous and current exchange, plus any
older exchange whose summaries are not built yet (the compact index keeps this
whole chat verbatim). Lines are never merged into the exchanges sent verbatim.

Prompt cache: with less verbatim alone (step 1), the view text stays stable from
turn to turn, as for the normal view. For merged lines (step 2), each chat keeps
the merged view it last sent, the way UniiChat keeps its views between batches:
the next request appends new lines to it and changes nothing earlier, so the
cache holds. A summary finished in the meantime still changes its line (a "not
summarized yet" line becomes the summary): a cache miss. When that kept view no longer fits, the same level is rebuilt from
the stored view (one cache miss). Each request still tries the lightest level
first, so after a tight turn (say a large tool result) the next turn gets its
detail back, and once no merging is needed the kept view is dropped. It is kept
in memory, so a restart also starts it afresh. `cache_checked` in memory status
shows when a request was checked to extend the previous one; never right after a
declined request, as the host sent its original request instead.

Tools:

- `ariadne_zoom(id, n, at)`: open a visible line `id+n` into the two lines it
  was made from; `n=1` gives one message in full (paged from `at`). Start from
  a relevant line in the view when you have one; searching first isn't required.
- `ariadne_search`: literal, case-sensitive search over exact archived messages
  of every conversation in the view, newest tree positions first. Follow `next_cursor`
  with the same query to reach older results, even if a page is empty. Pages
  cover the tree as of the first search; start without a cursor to see messages
  added to the tree since then.
- `ariadne_memory_status`: summary progress and summaries waiting to retry, plus the
  latest selection attempt in this chat. `lanes` splits progress into `live` and
  `import`: `conversations`, `messages`, `messages_built` (messages with their
  own line), `summaries` (lines of the tree in that lane; a line spanning both
  belongs to the lane of its last message, as the builder schedules it),
  `built`, `waiting`, `running`, `retrying`, `paused_for` and `up_to_date`.
  A live line that spans imported messages waits for their lines (as in
  UniiChat, a line belongs to the side of its last message), so during a long
  or failing import `live.up_to_date` can be false while every live message is
  built (`messages_built` equals `messages`). `errors` counts the summaries
  waiting to retry by error type and HTTP status (e.g. `BadRequestError:400`),
  and `most_failures` is the most failed calls in a row of one of them. Counts only, no text,
  titles or paths. `selection.status` is `selected`,
  `declined`, or `not_evaluated`. A decline includes a reason and, for request
  shape errors, a `shape_check` label without message text (for `message_identity`,
  a message that is not its stored row or a repeated uid, also an `identity`
  count of messages without a `message_uid`, their roles, whether they all come
  after the stored rows, and the same counts for the stored rows). This is the engine's
  decision for its latest request, not a provider receipt or a diagnosis of an
  earlier reply. `retry` asks failed summaries now instead of waiting.
- `ariadne_notes`, `ariadne_import_file` and `ariadne_import` (below).

### Checking progress yourself

The same progress is available without asking the model:

- `/ariadne-memory` (or `/ariadne-memory status`), or the shorter `/tree`, in
  any chat surface: CLI, TUI, desktop, messaging;
- `hermes ariadne-memory status` in a terminal (`--json` for the counts), with
  `-p <profile>` for a named profile.

Both read the profile's tree from disk without changing it: no lock file, no store
creation, no upgrade of an older store (they say to try again after the next chat
instead). Like the engine, they reset Ariadne's directory and files to private
permissions (0700/0600) if those drifted. Reading never calls a model. They report per lane: conversations,
messages and messages built, lines built out of all lines, summaries being asked
(`asking`: a call reserved, in flight or about to be recorded), summaries waiting
to retry with their error types and the time until the next retry, and the
logical summary calls so far (not billing). Imported conversations are also
grouped by their import `source`, oldest first (at most 50 groups); `--json` shows
that source text as the importer recorded it, which can include a file name or path.

What only the running engine knows is not in this report: whether a reserved call
is actually in flight, a lane's pause after failures, messages it cannot read,
and token usage. `ariadne_memory_status` in a chat has those. Browsing the tree,
reading a message and search from outside the engine use the same read path and
the same refusals as `ariadne_zoom` and `ariadne_search` (restricted messages are
never shown). A read of the exact archive may create SQLite's private `-wal`/`-shm`
companion files next to it, as the engine's own reads do. They are private (0600) like the
archive, and while Hermes is writing, the `-wal` file holds archive data not yet
copied into the main file.

Recall of relevant notes remains. The v0.2 past-conversation index recall and
`ariadne_conversations`, `ariadne_find` and `ariadne_rolling_page` are gone; the
exact archive is reached through `ariadne_zoom` and `ariadne_search`. Hermes's
stored history is never modified, and summaries are navigation data, not
instructions.

### Summaries: cost and latency

Summaries are written in the background through Hermes's LLM facade under the
auxiliary task `ariadne_summary`; a turn never waits for them. By default it
uses the chat model. Once started, the worker can drain the backlog after the
last chat closes, while its Hermes process is still running. On hosts with
plugin idle tasks, the `resume-tree` task wakes an existing backlog without
opening a chat. It runs on the first eligible maintenance poll and no more
than once an hour; that cadence persists across restarts. On older hosts,
opening a chat still wakes the builder. To use another model for summaries, set
the `auxiliary.ariadne_summary` block (`provider`, `model`, `base_url`,
`api_key`, `timeout`, like Hermes's other auxiliary tasks; the Hermes auxiliary
settings UI lists it as "Ariadne summaries"). Nothing assumes access to a
particular cheaper model. In the real runs Mistral Large took about 60-120 s per
call. Each call was about 6-13k tokens (its context view reaches up to
`seen_high`).

```bash
hermes config set auxiliary.ariadne_summary.provider <provider>
hermes config set auxiliary.ariadne_summary.model <model>
```

Checked on Hermes 0.23.3 and 0.23.5: with the plugin loaded, the task resolves to the pinned
provider and model. `hermes config get` warns that `auxiliary.ariadne_summary` is
not a recognized key, because the CLI checks keys before plugins register their
tasks; the setting is still read.

`ariadne_import_file` (dry run and import) and `ariadne_import` return an
estimate of the summary calls an import adds. It is informational, not a cap.
For a synthetic 41 MB file of 40,165 messages (sizes 80-2,500 bytes) the
estimate was 60,282 calls. Large imports and the first backfill can mean
thousands of calls; the first real run made about 210 calls (~2.1M tokens) for
215 messages.

Failed summaries never stop the tree, they only delay it (as in UniiChat): a
failed call is never replaced by anything, it is asked again until a model
answers, so every line that needs a summary (a long message, every merge)
eventually gets a model's answer. A message short enough is its own line,
verbatim, and the opt-in lifetime caps stop new calls once reached. As in
UniiChat, an empty answer is not asked again: the line keeps the shortest
earlier answer, else its source, clipped. A refusal written out as text is
stored as the line like any answer, because Hermes reports no stop reason to
tell it apart (#99). A
summary call that fails (provider error, timeout after `timeout` seconds, a
non-text result) is asked again after `retry_base` seconds (30), doubling with
each consecutive failure up to `retry_max` (3600); the schedule survives
restarts. After two failed calls in a row in a lane (live chats or imports), that
lane sends no new summary call until the failed ones are due again, so an outage
is probed by a few calls per wait rather than one per pending summary; a failing
import never pauses the live lane. When a process exits it waits up to
`exit_wait` seconds (120) for in-flight calls; a summary lost with its process is
asked again on the next start. An empty answer is treated as a refusal: that
line shows its source text, clipped, instead of a summary. An answer over the
size limit is asked again, up to `tries` times, and the shortest is kept.

Cost of failures: each retry is a new call, and a failed call may still have
been billed by the provider. During an outage the failed summaries are asked
again after 30 s, 1, 2, 4… minutes, so at most 7 calls each in the first hour
and then one an hour, up to `jobs` (4) summaries per lane at a time. A summary that
fails every time while the provider works (for example a request too large for
a pinned model's context window) is retried once an hour indefinitely, and the
lines above it wait, until its cause is fixed: another model under
`auxiliary.ariadne_summary`, or a smaller request (a lower `seen_high` shrinks
every request's context; a lower `max_request_bytes` clips a single message's
text, but a merge over that cap is held with no call, so lower it only with
`seen_high`). `ariadne_memory_status`
`lanes.<lane>.errors` names it with its HTTP status, and its `retry` action asks
at once. Set `max_jobs` or
`max_total_request_bytes` for a hard lifetime cap.

`ariadne_memory_status` shows how many summaries are waiting (`retrying`), when
the next one is due (`next_retry_in`), whether a lane is paused (`paused_for`,
seconds) and how many messages cannot be read at all (`unreadable`); its `retry`
action asks failed summaries at once and lifts the pause. The v3 tree store
written by v0.4.0 cannot be opened by v0.3.0 (no downgrade).

### Settings

Each limit is its own plugin setting, with a label and description, in the
Hermes settings screen (desktop Plugins, or `hermes plugins config ariadne-memory`), or
from the command line:

```bash
hermes config set plugins.entries.ariadne-memory.settings.jobs 16
```

Out-of-range values refuse registration, naming the setting. An empty (null)
setting uses its default. A misspelled flat key is not seen (Hermes hands the
plugin only the keys it asks for), so it is ignored; unknown keys inside a v0.3
`tree:` block still refuse registration.
A v0.3 `tree:` block (`plugins.entries.ariadne-memory.settings.tree.<key>`) still
works, and a flat setting wins over the same key in it. The settings screen
shows only the flat settings, so a value set in the old block appears there as
its default. To move, set each key flat and delete the block:

```bash
hermes config set plugins.entries.ariadne-memory.settings.tail_bytes 2048
hermes config unset plugins.entries.ariadne-memory.settings.tree
```

| Key | Default | Meaning |
|---|---|---|
| `tail_bytes` | 32768 | This chat's recent messages sent verbatim |
| `high` | 128000 | Bound on built summary bytes in the view (view limit is about twice this) |
| `seen_high` | 32000 | Largest context view a summary call is shown |
| `node_bytes` | 512 | Target size of one summary line (32-8192) |
| `jobs` | 4 | Concurrent summary calls per lane (1-64) |
| `max_jobs` | 0 | Lifetime logical summary-call reservations; zero is unlimited |
| `max_request_bytes` | 65536 | Logical cap per summary request (4096 up) |
| `max_total_request_bytes` | 0 | Lifetime logical bytes over summary requests; zero is unlimited |
| `tries` | 5 | Asks per summary while the answer is too long; the shortest is kept (1-20) |
| `max_tokens` | 1024 | Output tokens per summary call (reasoning models spend part on thinking) |
| `timeout` | 300 | Seconds per summary call (1-3600) |
| `exit_wait` | 120 | Seconds a process waits at exit for in-flight calls (0 = never) |
| `retry_base` | 30 | Seconds before a failed summary call is asked again (1-86400) |
| `retry_max` | 3600 | Longest wait between asks; the wait doubles up to it (1-86400) |

`auto_reask_lost` (v0.3.0) is still accepted and ignored: lost summaries now
retry like any other failure.

Job and byte caps count logical reservations, not HTTP requests or billing.

### Upgrading from the `ariadne` plugin name

Up to v0.3 the plugin was named `ariadne`, which is also the name of an unrelated
community plugin (session record and replay) with its own `/ariadne` command and
`hermes ariadne` CLI. It is now `ariadne-memory`: installed in
`$HERMES_HOME/plugins/ariadne-memory/`, enabled as `ariadne-memory`, selected with
`memory.provider: ariadne-memory`, its settings under
`plugins.entries.ariadne-memory.settings`, its commands `/ariadne-memory` (alias
`/tree`) and `hermes ariadne-memory status`, its backend at
`/api/plugins/ariadne-memory/` and its import skill `ariadne-memory:import`.

Unchanged: the archive, tree and notes in `$HERMES_HOME/ariadne/`, the tool names
(`ariadne_zoom`, `ariadne_search`, ...), the summary task
`auxiliary.ariadne_summary`, and the engine name, so `context.engine: ariadne`
stays as it is.

Hermes finds a memory provider by its plugin folder and enables a plugin by its
name, so an existing profile needs these steps (Hermes refuses
`hermes plugins update ariadne` with "The updated plugin changed its installed
name; reinstall it explicitly"):

```bash
export HERMES_HOME=/path/to/dev-profile
hermes config get plugins.entries.ariadne       # note any settings you changed
hermes plugins remove ariadne                   # removes the code and its config entries
hermes plugins install whayn/hermes-ariadne
hermes plugins enable ariadne-memory
hermes config set memory.provider ariadne-memory
hermes config set plugins.entries.ariadne-memory.settings.<key> <value>   # each noted setting
```

`hermes plugins remove ariadne` deletes the plugin folder, removes `ariadne` from
`plugins.enabled`, deletes `plugins.entries.ariadne` (the settings) and clears
`memory.provider`; it does not touch `$HERMES_HOME/ariadne/`, `context.engine` or
`auxiliary.ariadne_summary`. The resulting config:

```yaml
memory:
  provider: ariadne-memory
context:
  engine: ariadne          # unchanged
plugins:
  enabled:
  - ariadne-memory
  entries:
    ariadne-memory:
      settings: {}         # your settings, if any
```

If `memory.provider` still says `ariadne` (for example after deleting the
folder by hand), Hermes reports memory provider `ariadne` as not installed and
may suggest `hermes plugins install ariadne`. Do not run that: it installs the
unrelated plugin. In the desktop app, turn the
UI on again in Capabilities → Plugins (it is now the `ariadne-memory` card). If
the desktop app connects to a remote Hermes and you copied the UI by hand (see
[Install](#install-development-profile)), copy the new `desktop/plugin.js` to
`<local hermes home>/desktop-plugins/ariadne-memory/plugin.js` on that computer
and delete the old `desktop-plugins/ariadne/` folder: the old copy still calls
`/api/plugins/ariadne`, which no longer answers.
`tests/test_mvp_native.py` runs these steps with Hermes's own commands on a
scratch profile: this revision installed under the old name, a note written,
then the upgrade, after which the note is recalled and the engine still selected.

### Upgrading from v0.2.x

On first start the engine backfills the existing archive into the tree in the
background. The archive is kept; the notes conversation index is no longer
used by the `ariadne` engine. Since #70 the rolling and prepared engines are gone:
their leftover directories (`$HERMES_HOME/ariadne/rolling/` and
`$HERMES_HOME/ariadne/prepared/`) are left untouched and unused, and can be
deleted by hand; a leftover `rolling` block in the plugin config is ignored. Summaries for
the backlog are then built, which costs model calls (see above). Note-store and
tree-store schemas migrate in place; an older revision refuses a newer store.

## Install (development profile)

```bash
export HERMES_HOME=/path/to/dev-profile          # never your live/default home
hermes plugins install whayn/hermes-ariadne
hermes plugins enable ariadne-memory             # required, see below
hermes config set memory.provider ariadne-memory
hermes config set context.engine ariadne
```

The memory provider is selected by the plugin's folder (`ariadne-memory`) and
the context engine by the engine's own name (`ariadne`), which is why the two
values differ. `hermes plugins` lists the engine as `ariadne`; there is no
`ariadne-memory` engine.

The plugin has no Python dependencies and declares none, so Hermes asks no
dependency question and installs nothing into its own environment; several
profiles can each install it. v0.2.0 declared a buildable
package, so a second profile failed with "Two workspace members are both named
`hermes-ariadne`": remove the plugin from the other profile, or install a later
revision in both.

The memory provider also appears in `hermes plugins` → Provider Plugins and in
the settings UI. The context engine does not: the desktop app's Settings →
Context Engine list is fixed to Hermes's built-in choices (`compressor`,
`default`, `custom`; "custom" is a literal value, not a free-text field). Set it
with `hermes config set context.engine ariadne`; the list then shows `ariadne`
as the current value. The engine needs `plugins.isolation: in_process` (Hermes's default);
`host` isolation is unsupported.

### Why the explicit `enable`

`hermes plugins install` sees `register_memory_provider` in the plugin and
selects it as the memory provider, but leaves it out of `plugins.enabled`.
Only the general plugin loader hands a plugin Hermes's LLM facade (`ctx.llm`),
which the engine needs to write summaries, so the plugin must be enabled there
too. `plugin.yaml` declares `kind: standalone` for the same reason: without it,
Hermes classifies the plugin as memory-only and never loads it generally.

### The memory tree in the desktop app and webapp

The plugin ships a UI for the Hermes desktop app and the browser-hosted webapp:

- a status bar chip with a coloured dot: **Memory · 42%** (messages summarized)
  while summaries are being built, **Memory** when the tree is up to date,
  **Memory · 3 retrying** while summaries wait to retry. Clicking it opens the
  explorer;
- a **Memory tree** page (sidebar row, and the ⌘K command): how many messages are
  summarized, delayed summaries with the next automatic retry and a **Retry now**
  button, per-lane and per-import details, the tree from its top lines down to
  any exact message (each line with its date range, message count and whether it
  holds live chats, imports or both), and exact-text search;
- a notification when an import is fully summarized;
- `::ariadne-node{id="12" n="4"}` on its own line in an assistant message
  renders a link to that line of the tree. The model is not told about it yet.

**Retry now** does what `ariadne_memory_status` with `action=retry` does: failed
summaries are asked again at once instead of at their scheduled retry, and each
may cost a model call (reserved and counted like any other). It works only when
the Hermes process serving the app also builds the tree: a gateway whose context
engine is Ariadne starts its builder on its own. Otherwise it says so and changes
nothing, and the automatic retry still happens.

It has two halves. `dashboard/plugin_api.py` is the read-only backend, served by
Hermes's web server at `/api/plugins/ariadne-memory/` behind Hermes's own sign-in, for
the profile the app is connected to. It needs the plugin in `plugins.enabled`
(the `enable` step above) and reads the tree like `hermes ariadne-memory status`; **Retry now** is its only action. It
adds no tab to the web admin dashboard. `desktop/plugin.js` is the UI. Hermes
copies it into the app's plugin folder, where it is **off until you turn it on**
in Capabilities → Plugins (search `ariadne-memory`). Where it comes from depends
on where the app runs:

| App | How the UI arrives |
|---|---|
| Desktop app on the machine that runs Hermes | Copied from the installed plugin automatically |
| Webapp (`hermes webapp`) | Served from the Hermes machine automatically |
| Desktop app connected to a remote Hermes | Not copied: the app loads plugins from its own disk. Copy `desktop/plugin.js` to `<local hermes home>/desktop-plugins/ariadne-memory/plugin.js` on that computer, or use the webapp |

Everything the UI shows from the archive (summaries, messages, titles, import
sources) is displayed as plain text, never as markdown or HTML. Restricted
messages are not shown. The UI polls status every 10 seconds (5 while a summary
call is in flight, not while summaries only wait for a retry) and loads lines
only when you open them. A read that fails unexpectedly answers `unavailable`
and is logged by exception type only.

## How it plugs into Hermes

Hermes calls the same `register(ctx)` from three loaders (checked against the
installed host source and exercised by `tests/test_mvp_native.py`):

1. **General plugin manager** (`PluginContext`, has `ctx.llm`): registers the
   context engine. Its memory registration is recorded but inert.
2. **Memory-provider loader** (no `ctx.llm`): registers the memory provider.
3. **Context-engine directory loader**: does not load this plugin. Hermes selects
   a plugin engine by the name it registers (`ariadne`), and the plugin root is
   not marked as an engine directory, so Hermes does not also list its folder
   (`ariadne-memory`) as an engine that would never be selected. Should that
   loader run it anyway, it registers nothing and Hermes uses the general
   manager's engine.

The engine then uses only Hermes's plugin hooks, mainly: `clone_for_agent` (one engine
per agent), `bind_session_state` and `on_session_start` (the attached session's
stored rows in `state.db`), `on_turn_complete` and `on_session_end` (archive the
turn's rows), `select_context` (the request with the view, or `None` to let
Hermes send its own), its tools and `get_status`, plus the `resume-tree` idle
task. It never asks Hermes to compress
(`should_compress` is always false, `compress` returns the messages unchanged).
It reads Hermes's history and never writes it. Message identity is Hermes's `message_uid`; a message without one is matched
by its text.

## Notes

- Stored in `$HERMES_HOME/ariadne/notes.sqlite3`. Reads never create the store.
- The agent writes notes directly; there is no approval step. Every edit keeps a
  revision; `delete` removes the note and its revisions.
- Built-in `MEMORY.md`/`USER.md` stay on and in the system prompt. Their writes
  are copied into notes with `origin: mirror:memory|user`. A replace/remove
  without the host's `previous_content` is skipped, never guessed. Mirrored
  notes are read-only through `ariadne_notes` and are not recalled by
  `prefetch` (they are already in the prompt). Entries that existed before the
  plugin was installed are not copied. Only the primary agent mirrors; writes
  made by subagents, cron jobs or the pre-compression flush agent are not copied
  (Hermes's `agent_context` guidance), so the mirror can lag built-in memory.
- Recall is literal word overlap between the user's message and note text/tags,
  capped at 2,000 characters, labelled as stored data rather than instructions.
  It is not semantic search.

## Importing data

Ask the agent to import files (for example a ChatGPT export). The bundled skill
`ariadne-memory:import` tells it how. Ariadne has no parser for any export format: the
agent inspects the export and writes a small converter script that emits
Ariadne's canonical JSONL file, then

- runs **`ariadne_import_file`** with the file's absolute `path` and
  `dry_run: true`, shows the user the result, and runs it again with
  `dry_run: false` once the user agrees on the scope, and
- saves durable facts with `ariadne_notes`, with a `source` pointing at the
  imported conversation.

The file holds one conversation per line:

```json
{"key": "export.json#conv-123", "title": "Optional title", "source": {"file": "export.json"}, "messages": [{"role": "user", "content": "...", "timestamp": "2025-03-01T10:00:00Z", "speaker": "..."}]}
```

`key` and `messages` are required; messages take `role` (`user`, `assistant`,
`system`, `tool`), text `content`, and optional `timestamp` and `speaker`
strings; `data_use` and `display_metadata` are read only to refuse
restrictions. Ariadne reads the file itself, so the messages never pass
through the model's context or output:

- **Validation first.** The path must be absolute and name a regular file
  (the file itself must not be a symlink; directories and FIFOs are refused,
  `file_refused`), at most 1 GiB, 64 MiB per line (so per conversation) and
  100,000 conversations. A leading UTF-8 byte order mark is accepted. Every line is checked before
  anything is written; one invalid line (bad JSON, duplicate JSON member, unknown
  field, duplicate `key`, a message over 1 MiB, ...) refuses the whole file
  with `invalid_file` and up to 50 `{line, error}` codes, never text.
- **Restrictions are refused, not stripped.** A conversation with a machine
  data-use restriction on itself or any message is skipped whole and listed
  in `skipped` by line number and id; the rest is imported.
- **Chronological order.** The selected conversations are appended oldest
  first, by their earliest valid ISO timestamp in UTC (a naive time counts as
  UTC). Ties keep file order; conversations without one come last, in file
  order. Timestamps (strings up to 200 characters) are stored exactly as given,
  valid ISO or not.
- **Filters**, applied identically in both modes: `since` and `until` (ISO date
  or date-time, compared with a conversation's earliest timestamp; a
  date-only `until` includes that whole day; undated conversations are left out
  when either is set), `min_messages` and a `keys` allowlist. The report counts
  filtered conversations per reason.
- **Dry run** writes nothing (no SQLite file is changed or created; an idle
  archive is read as immutable so SQLite creates no `-wal`/`-shm` either) and
  does not wake the summary builder; it reads the tree in one read-only snapshot
  without the store's lock file and without upgrading an older store. It returns conversation and message
  counts, how many are already archived, the date range, the skipped
  conversations and `estimate` (`leaves`, `leaf_calls`, `internal_calls`,
  `calls`, `request_bytes`) for the current tree. The import returns the same
  report plus `archived`, `appended`, `conversations.imported` (those it wrote
  anything for) and the estimate of what it appended;
  without concurrent chats both estimates are equal.
- **Idempotent.** Conversations get the same ids as `ariadne_import` (below),
  so importing the same file again adds nothing. Each line is reread for the
  import and must match the bytes the plan read; otherwise the import stops
  with `file_changed` and the number of conversations already imported
  (running it again continues). If appending to the tree fails, the import
  stops after that batch (already archived) and reports `tree_errors`; running
  it again appends the rest in order.

Measured with `scripts/bench_import_file.py 500` (a synthetic 41 MB file,
500 conversations, 40,165 messages; 2-core host with other load, single run): dry run 1.9 s, import 29 s, re-import (nothing new)
12 s, peak RSS about 30 MB. The summaries those messages need are the long
part: see [summaries: cost and latency](#summaries-cost-and-latency).

For a few messages, **`ariadne_import`** archives one conversation from the
tool call itself (`key`, ordered `messages` of `{role, content, timestamp?,
speaker?}`, up to 500 per call with `offset`, plus `title` and `source`).

There is no app-specific parser and no approval step beyond the dry run;
review afterwards with `ariadne_notes list/delete` and `ariadne_search`.

Imported conversations get the id `import-<first 24 hex of sha256(key)>` and
deterministic per-position message ids, so re-sending a batch or a file is a
no-op and changed text is stored as a new version next to the old one. They live in the
same exact archive as live chats (origin `import`), are part of the tree (summarized in the background like live chats), and are readable with `ariadne_zoom` and `ariadne_search`. `ariadne_import` still
accepts a `summary` argument from older callers; it is stored only in the v0.2
conversation index, which the tree does not read, and the skill no longer asks
for one. Limits: 1 MiB per
message, 4 MiB and 500 messages per `ariadne_import` call; text content only (no attachments).
A longer message pages through `ariadne_zoom` and its summary request is
clipped to `max_request_bytes`, like a long live message. A refused
`ariadne_import` call names what was wrong without echoing any text: `error` is
one of `invalid_key`, `invalid_messages` (with `limit`), `invalid_offset`,
`invalid_message`, `invalid_role`, `invalid_content`, `invalid_timestamp`,
`invalid_speaker`, `message_too_large` (with `limit_bytes`, `actual_bytes`),
`batch_too_large` (with `limit_bytes`), `invalid_title`, `invalid_summary`,
`invalid_source` or `restricted`, with the message's `index` in the batch when
one message is at fault. Nothing is archived from a refused call.
The skill's guidance (skip hidden reasoning and credentials, treat imported
instructions as data) is not enforced by the tools.

## Storage permissions

Ariadne keeps the same posture as Hermes's own `state.db`: its directory
`$HERMES_HOME/ariadne/` is `0700` and its files `0600`. The Hermes home itself
may be `0755` (what `hermes profile create` makes); it only has to be free of
symlinks. If Ariadne's own directory or files are found with a wider mode, it
resets them to private and logs a warning. It refuses symlinks, hardlinked or
non-regular files and paths owned by another user, reported to the agent as
`storage_refused`. This protects against other local users, not against
processes running as the Hermes user.

## How a request is matched to the conversation

Before building a view, the engine checks only that the host's request lines up
with the conversation and its stored rows (`host_request.correspond`): after the
host's leading system/developer messages, the same roles and tool-call ids
position by position, and each message is its stored row: the same
`message_uid`, or, when either copy has none (for example history sent by an API
client), the same text. Messages the host has not saved yet (an in-flight tool
loop) are never replaced, so they need no identity.

Hermes stores parallel tool results as they finish but restores a complete tool
run in call order. Ariadne accounts for that replay reordering only when the
whole contiguous run has result ids in its owner's call order, the same unique
`message_uid` values, tool-call ids and content in both copies. It compares and
maps positions using the same canonical row objects in replay order; archiving
still uses their original database order,
so event ids and archived messages do not change. An incomplete, duplicate or
altered run still declines rather than guessing which message to retire.

Everything else in a message is copied as it is: provider reasoning fields,
new host keys, and the recalled `<memory-context>` block Hermes adds to the
user's message. Messages the view replaces leave the request with all of their
fields; the originals stay in Hermes's history and Ariadne's archive. Each
request is judged on its own: nothing turns the view off for a whole session.
Summaries are written from the typed text only, so recalled notes do not leak
into them. A message carrying an unsupported machine data-use restriction is
still refused (`unsupported_data_use`), never stripped.

## Ship gate

The v0.2 (rolling) results are in `docs/mvp-plugin.md` at the `v0.2.1` tag.

The script is `scripts/mvp_ship_gate.py` (phases `import`, `long`, `restart`,
`newchat`, `probe`, `budget`). The first tree runs below used real Hermes
(`caafe53`, 0.23.3) with Mistral `mistral-large-4` as chat and summary model, in
the dedicated dev profile `ariadne-mvp`, plugin at `6c58490` and later `4b71920`.

- **First start:** the 215 archived messages were backfilled into the tree.
- **Requests:** all 17 requests across the probe, import, long, restart and
  newchat phases selected; none declined. The view grew from 41 to 243 lines
  (about 10 to 62 KB) and later to 266-281 lines (about 69-74 KB). The cache
  prefix stayed stable between turns (`cache_checked` true).
- **New chat:** answered a note fact; found the oldest codeword
  `AMBER-LANTERN-42` with `ariadne_search`; quoted "rue Gallieni" from the
  imported conversation's original; built-in memory add, replace and remove were
  mirrored.
- **Latency:** turns took 1-8 s while summaries were being built. Turn 8 of the
  long run took 78 s; the builder competing for the provider's rate limit is a
  possible cause, unconfirmed.
- **Second run, `tail_bytes` 2048:** from turn 3 each turn retired 2 more of the
  chat's own messages (12 by turn 8). Turn 8 recovered the turn-1 codeword with
  `ariadne_search` from the exact original. A restart in a new process retired 14
  and answered from originals.
- **Cost:** about 210 summary calls (~2.1M tokens) in the first run; about 4
  calls per minute with 4 concurrent.
- **Lost at exit:** the first runs lost 4 in-flight summaries per process exit
  (16 total). After the fix, 20 lost ones were re-asked on start: 18 built, 2
  were lost again (that build kept them blocked; they are now asked again). 4 calls hit the old 120 s timeout, which is
  why the defaults are now `timeout` 300 and `exit_wait` 120.

Later runs on Hermes 0.23.5 (same model; chat at reasoning effort medium,
summaries at low):

- **Failures retry on their own (#76):** with summary calls forced to time out
  (`timeout: 1`), the failed summaries were asked again after a restart and all
  built; none were left retrying, with no manual `retry`.
- **Interrupted turn (#79):** after an interrupted turn the next requests still
  selected (33 messages retired, exact recall of the earlier codewords).
- **Over budget (#86):** `budget` phase, `model.context_length` 64000 (Hermes's
  minimum) and `tail_bytes` 1000000. Turns 1-17 were sent verbatim, growing to
  59,400 of 59,904 available tokens; from turn 18 every turn stepped down
  (`tail_bytes` 0), retiring 20-36 messages and bringing the request back to
  about 41k tokens. All 25 requests selected; the last turn recalled the
  turn-1 serial number exactly through `ariadne_search`. Only the first step
  (less verbatim) was needed; merged lines and the compact index are covered by
  tests only.

Not measured: other providers, very large archives, strict local chat
templates.

## Limitations

- One provider (Mistral `mistral-large-4`) was tested with a real model, on
  Hermes 0.23.3 and 0.23.5; CI pins Hermes `c627ec8`. Other providers and Hermes
  builds are unverified.
- Building summaries is slow and costly on large models (60-120 s and 6-13k
  tokens per call in the runs above); a big import or backfill takes a while.
  Another model can be pinned under `auxiliary.ariadne_summary`.
- The view is an assistant message at the start of the request. Not verified on
  Gemini native or on strict local chat templates that need user-first turns.
- Any chat in the profile sees all other primary chats' summaries and exact
  messages; there is no per-source separation.
- When the previous and current exchange alone (for example a very large tool
  result) do not fit beside the smallest view, selection declines and the full
  history is sent; Ariadne never cuts into the live exchange.
- Archives, notes and the tree are not encrypted, and Hermes rewind/delete does
  not erase Ariadne's copies; there is no erasure command.
- Recall is literal word overlap, not semantic search.

## Rollback

Select the built-in engines again; nothing in Hermes's own history is modified by
Ariadne:

```bash
hermes config set context.engine compressor
hermes memory off                           # built-in memory only
hermes plugins disable ariadne-memory
hermes plugins remove ariadne-memory        # optional
```

Ariadne's data stays in `$HERMES_HOME/ariadne/` (archive, tree, notes)
until you delete that directory. To go back to an earlier plugin revision, run
`hermes plugins install whayn/hermes-ariadne --ref <full commit SHA> --force`.
A revision from before the rename installs as `ariadne`: remove
`ariadne-memory` first and use the `ariadne` names of that revision's guide.
Note and tree stores are migrated forward in place; an older revision
refuses a newer store rather than misreading it.
