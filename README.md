# Hermes Ariadne

Long-term memory for [Hermes Agent](https://hermes-agent.nousresearch.com/docs),
following the design of [UniiChat](https://github.com/VictorTaelin/uniichat)'s
memory. Every conversation in a profile goes into one tree of summaries. The
agent sees the whole history at a glance, with older parts in less detail, and
can zoom any summary back down to the exact original messages. It is a plugin:
no Hermes core patches.

> [!WARNING]
> Experimental prerelease. Use a dedicated development profile, never your live
> or default Hermes home. Read the [limitations](docs/plugin.md#limitations) and
> [rollback steps](docs/plugin.md#rollback) before installing.

## What you get

- **Nothing is lost.** Hermes's own history is never modified. Ariadne keeps an
  exact copy of every message of every primary chat, live or imported (not
  subagents or cron jobs). Summaries only add a way to navigate them.
- **Detail fades with age.** Each request carries one view of the profile's
  history as `id+n|summary` lines (coarser for older parts), plus the current
  chat's recent messages verbatim. Every chat sees the others.
- **Zoom and search.** `ariadne_zoom` opens a summary line into the lines it was
  made from, down to one message in full. `ariadne_search` finds exact words in
  any archived message.
- **Notes.** The agent saves durable facts as notes you can list, edit and
  delete; relevant notes are recalled each turn. Writes to Hermes's built-in
  memory are copied into them.
- **Import.** The agent can turn chat exports you hand it (any format) into
  archived conversations and notes.

## What never blocks

- **Summaries are written in the background.** A turn never waits for them.
- **Failures only delay.** A failed summary call (outage, timeout) is asked
  again on its own, after 30 s at first and doubling up to an
  hour, across restarts too. A failing import never holds up the live chat.
- **Always a view.** When a request would be too big, Ariadne sends a smaller
  view instead of the full history: less verbatim, then coarser lines, then a
  navigation-only index. It falls back to the full history when the messages
  that must stay verbatim (the last two exchanges, and older ones not
  summarized yet) do not fit on their own, and for requests it cannot represent
  (a new profile with nothing summarized yet, subagents, unusual message
  shapes); `ariadne_memory_status` shows the reason.

## What it costs

Summaries are model calls. By default they use your chat model, through Hermes's
auxiliary task `ariadne_summary`; you can pin another model there. In the real
runs (Mistral `mistral-large-4`), it took about one call and 10k tokens per
archived message, at 60-120 s per call and about four calls a minute, so a large
import or first backfill takes hours and costs accordingly. Importing a chat
export starts with a dry run that writes nothing and reports the number of calls
the import adds. A failed call may still be
billed, and a summary that keeps failing is retried hourly. Lifetime caps
(`max_jobs`, `max_total_request_bytes`) exist but are off by default. Details:
[summaries: cost and latency](docs/plugin.md#summaries-cost-and-latency).

## Install

```bash
export HERMES_HOME=/path/to/dev-profile          # never your live/default home
hermes plugins install whayn/hermes-ariadne
hermes plugins enable ariadne-memory
hermes config set memory.provider ariadne-memory
hermes config set context.engine ariadne
```

The plugin is named `ariadne-memory` (the engine keeps the name `ariadne`). It
used to be called `ariadne`: if `hermes plugins list` shows `ariadne`, follow the
[upgrade steps](docs/plugin.md#upgrading-from-the-ariadne-plugin-name). An
unrelated plugin named `ariadne` exists; do not install it by mistake.
`/ariadne-memory` (or `/tree`) in a chat and `hermes ariadne-memory status` in a
terminal show the tree's progress.

To pin a release, add `--ref <full commit SHA>` from the
[releases page](https://github.com/whayn/hermes-ariadne/releases). The
[plugin guide](docs/plugin.md) covers settings, storage, importing, upgrading
(from the `ariadne` name or from v0.2.x), and the real-model test results.

Each setting (summary calls at once, history view size, and so on) has its own
labelled field in Hermes's plugin settings, or in `hermes plugins config ariadne-memory`.

## Status

Tested with one provider (Mistral) on a small archive, on Hermes 0.23. Other
providers and very large archives are unverified. Archives, notes and the tree
are stored unencrypted under `$HERMES_HOME/ariadne/`, and there is no erasure
command yet. Releases are prereleases; there is no stable release or PyPI
package.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) for branches, commits, tests and review.
[AGENTS.md](AGENTS.md) holds the product contract and the data rules for coding
agents. Report vulnerabilities through [SECURITY.md](SECURITY.md), not a public
issue. Use synthetic data only in reports and fixtures, never real chat
transcripts or memory archives.

Earlier development engines (passive archive, prepared and rolling context,
simulator, offline kernel, native compactor) were removed in #70; they remain in
the git history and the `v0.2.1` tag.

Maintained by [Whayn](https://github.com/whayn) under [Apache-2.0](LICENSE). The
UniiChat tree/view port is attributed in [NOTICE](NOTICE); repository conventions
and their references are in [repository-conventions.md](docs/repository-conventions.md).
