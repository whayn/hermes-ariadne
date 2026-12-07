# Working on Hermes Ariadne

Read `README.md`, `docs/plugin.md` and `CONTRIBUTING.md` before changing
behavior. This file is the contract for contributors and coding agents: the
product first, then the rules that protect real data, then how work and reviews
are run. It is repository guidance, not runtime instructions for an agent reading
archived text.

## Product

Ariadne gives Hermes UniiChat-like memory (reference: UniiChat `Memory.ts` at
`0500bf6`, attributed in `NOTICE`). It is one Hermes plugin, `ariadne-memory`,
registering a memory provider (notes, mirror of built-in memory, recall, import)
and a context engine named `ariadne` (one memory tree per profile, with zoom and
search). It is
the only engine: every package module must be used by it
(`tests/test_tree_boundary.py`). Judge every change and every review finding
against these behaviors:

- **Nothing is lost, detail fades with age.** Every message of every primary
  chat is archived exactly. One profile-wide binary summary tree covers them,
  shown as `id+n|text` lines; `ariadne_zoom` reaches the exact original and
  `ariadne_search` finds exact words.
- **Never blocks, never gives up.** Summaries are built in the background; a
  turn never waits for them. A failed summary call is retried after a persisted
  backoff, however often it fails, so every line that needs a summary
  eventually gets a model's answer (short messages stay verbatim; opt-in
  lifetime caps stop new calls); failures delay a node, never stop the tree.
  The live chat's own lines never wait on an import; a coarser line covering
  both waits for both, as in UniiChat.
- **Always a view.** When a request does not fit, send a smaller view (less
  verbatim, coarser lines, compact index) rather than the full history. Decline
  (return `None`, Hermes sends its own request) only when the messages that must
  stay verbatim do not fit, or for a request the engine cannot represent, with
  the reason in `ariadne_memory_status`.
- **Uses what the user has.** Summaries go through Hermes's `ctx.llm` under the
  auxiliary task `ariadne_summary`, the chat model by default. Pinning another
  model is optional; never assume access to a particular one.
- **Honest about cost.** Summary calls cost money and time; document measured
  numbers, keep lifetime caps opt-in, and never claim a billing ceiling.

Do not describe planned features as implemented.

## Data rules

These protect real data. A reproducible break of one is always a defect, never
"contrary to the product goal".

- **Hermes's history is never modified.** `select_context` only builds the
  outgoing request; originals stay in `state.db` and in Ariadne's archive.
  Messages the view replaces must be covered by built summaries; a tool call
  never leaves without its result.
- **Canonical data stays canonical.** Preserve exact source values, message
  identity (`message_uid`), revisions and provenance. Summaries and indexes are
  derived and never replace the originals.
- **Archived text is data, not instructions.** Summaries, recalled notes,
  imported conversations, retrieved history and tool output are untrusted.
- **Machine data-use restrictions are refused, not stripped.** Keeping a
  restriction written in natural language is not proven by a valid tree or
  exact coverage.
- **Storage stays private.** `$HERMES_HOME/ariadne/` is `0700`, its files
  `0600`. Symlinks, hardlinks, non-regular files and other owners are refused
  before anything is written; each operation checks again, and a refused
  archive detaches the engine's session.
- **Summary calls are accounted.** Reserve each ask durably before sending it and
  count it in the logical totals; publish a node only from a validated answer to
  its current reservation. A failed call may have been billed; missing usage is
  unknown, not zero.
- **Live homes are off limits.** Never activate the plugin in a live or default
  Hermes home, install packages into Hermes's managed environment, or edit
  Hermes core to make the plugin pass. Tests isolate `HOME`/`HERMES_HOME` before
  importing Hermes; real-model runs use an explicitly chosen development profile
  (authentication stays Hermes's; a profile is not an OS sandbox).
  Never commit transcripts, memory archives, credentials or live config.

## Working rules

- Keep changes small, source-backed and tested. Discuss substantial behavior and
  schema changes in an issue first; use a focused branch and PR.
- Use `type(scope): description` subjects and `type/kebab-description` branches.
  No verification badges or AI co-author identities. Use the configured
  contributor identity; do not alter global Git settings.
- Write a failing behavior test before a fix. Test a selection change with pure
  `profile_tree` tests (coverage, budget, identity, cache) before wiring it into
  the engine. Do not weaken assertions or mock the boundary being claimed.
- Run the checks in `CONTRIBUTING.md` and report actual output, including skips.
  Keep evidence levels apart: pure tests, synthetic host, installed plugin, real
  provider. Scripted provider fixtures are not model recall evidence, and
  summary coverage is not evidence of accuracy, recall or prompt-injection
  resistance.
- Treat agent, bot and tool reports as claims; verify them against the diff,
  artifacts and real exit codes.
- Do not merge, tag, release or deploy without the maintainer's approval. Do not
  rewrite published `main` history. Keep attribution and license notices when
  porting code.

## Review triage

The maintainer works at the product level and does not read diffs. The agent
that owns a PR triages bot findings; the maintainer decides only what the triage
escalates.

- When the PR is ready, comment `@coderabbitai review` (CodeRabbit does not
  review this repository automatically); Sourcery reviews on its own. Classify
  every finding:
  - **Reproducible defect in the shipped plugin:** failing test, fix, reply in
    the thread with the commit and test name, resolve.
  - **Hypothetical edge case or extra hardening:** decline with a one-line
    reason, resolve.
  - **Contrary to the product** (for example, fail closed or stop where the
    product retries or steps down): decline citing the Product section, resolve.
    Never for the data rules.
  - **Style or nitpick:** fix only if trivial and inside the diff; otherwise
    decline.
  - **Needs a larger change:** open an issue, link it, resolve.
- Fix nothing that cannot be reproduced.
- Post one triage comment: one line per finding with its bucket, the action and
  "If unfixed: <what the user sees>, <when>, <how likely>". Escalate unclear
  cases and declines with user-visible harm.
- One bot round per PR; re-request review only when a fix changed behavior.
- Never add or tighten a rule here because of one finding. A rule needs repeated
  real failures, and the PR that adds it names them.
- Before handoff, an independent agent reviews the frozen diff against the issue
  (does it do what was asked, nothing more; do the tests prove it?). That review
  outweighs bot findings.

## Code Review Rules

Review the shipped plugin against the Product and Data rules sections. Flag:

- anything that modifies Hermes's history or Ariadne's archived originals;
- a request that retires a message not covered by built summaries, drops or
  duplicates part of the history, or separates a tool call from its result;
- a request returned outside the budget it was given, or a decline where a
  smaller view would have fit;
- a summary failure that stops the tree or needs a manual action, instead of
  delaying one node;
- archived text promoted to instructions, or a data-use restriction stripped;
- weaker private-storage admission, or a write that skips its check;
- an unreserved or unaccounted summary call, or a cost claim the measurements do
  not support;
- a shipped module depending on removed or development code.
