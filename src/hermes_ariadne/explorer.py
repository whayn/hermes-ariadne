"""Reading the memory tree for people: status, browsing, exact messages and search.

The engine's ``ariadne_zoom``/``ariadne_search`` tools and the user-facing surfaces
(``/ariadne-memory`` or ``/tree``, ``hermes ariadne-memory``, the UI backend) share these readers, so
restricted records and data-use refusals are handled in one place. Readers outside the
engine use ``tree_store.ReadOnlyTreeStore`` and ``conversations.ArchiveReader``: they
write nothing, take no lock the builder waits on beyond one short read snapshot, and
never call a model.

Everything returned that comes from the archive or the tree (message text, summaries,
titles, import sources) is historical data, never instructions: a UI shows it as
plain text. Status holds counts, plus each import's ``source`` text as the importer
gave it (which can name a file); never message text or titles.

What the store does not record (calls in flight in another process, a lane's pause,
unreadable messages, token usage) is not reported here; ``ariadne_memory_status``
in the engine's own process has it.
"""

import json
import math
import time

from . import profile_tree as pt
from .conversations import ArchiveReader, RestrictedEvidence, _check, _linkage, _text_of
from .store import carrier_free, search_text
from .tree import Part, flat
from .tree_builder import LANES, lane_totals

MAX_ID = 1 << 62
MAX_N = 1 << 30
IMPORT_SOURCES = 50  # source groups listed in status, oldest first
PREVIEW_CHARS = 160  # start of the first readable message of a line without a summary
PREVIEW_TRIES = 8  # messages looked at for it (restricted or empty ones are skipped)


class NotFound(LookupError):
    """No such message or line in the tree."""


def legend_of(store):
    """``{tag: LegendEntry}`` from the stored legend (tags as stored, dates ISO or None)."""
    legend = {}
    for tag, title, first, last in store.legend().values():
        if isinstance(tag, str) and pt._TAG.fullmatch(tag):
            legend[tag] = pt.LegendEntry(title or "", pt.iso_or_none(first), pt.iso_or_none(last))
    return legend


def _present(legend, texts):
    return sorted({t for text in texts for t in pt._TAG_IN_TEXT.findall(text)} & set(legend))


def _conversations(store, texts):
    """Legend lines of the conversation tags that appear in ``texts`` (the model's form)."""
    legend = legend_of(store)
    return [pt._legend_line(tag, legend[tag]) for tag in _present(legend, texts)]


def _legend(store, texts):
    """``[{tag, title, first, last}]`` of the conversation tags in ``texts`` (raw values, for
    a UI that shows them as plain text)."""
    legend = legend_of(store)
    return [
        {
            "tag": tag,
            "title": legend[tag].title or None,
            "first": legend[tag].first_date,
            "last": legend[tag].last_date,
        }
        for tag in _present(legend, texts)
    ]


def _part(position, n):
    if type(position) is not int or type(n) is not int or not 0 <= position < MAX_ID:
        raise ValueError("invalid id")
    if n < 1 or n & (n - 1) or n > MAX_N or position % n:
        raise ValueError("id+n is not a line of the tree")
    return Part(n.bit_length() - 1, position // n)


# -- the engine's tools ------------------------------------------------------------------


def read_message(store, home, position, *, at, max_chars):
    """One exact message by log position, paged by characters (``ariadne_zoom`` with n=1).

    Raises ``NotFound``, or ``RestrictedEvidence`` for a restricted record."""
    entry = store.entry(position)
    if entry is None:
        raise NotFound(position)
    if entry.restricted:
        raise RestrictedEvidence("archived record is restricted")
    tag, title = store.legend().get(entry.session_id, (None, None))[:2]
    page = ArchiveReader(home).event(
        entry.session_id, entry.event_id, char_offset=at, max_chars=max_chars
    )
    if page is None:
        raise NotFound(position)
    result = dict(
        id=position,
        conversation=tag,
        title=title or None,
        date=entry.date,
        origin=entry.origin,
        role=page["role"],
        at=at,
        content=page["content"],
        chars=page["chars"],
        has_more=page["has_more"],
        omitted_keys=page["omitted_keys"],
        **{k: page[k] for k in ("tool_call_id", "name", "_tool_call_uid") if k in page},
    )
    if page["has_more"]:
        result["next_at"] = at + len(page["content"])
    result["previous"], result["next"] = store.neighbours(entry.session_id, position)
    return result


def zoom_lines(store, position, n):
    """The two lines under ``id+n`` (n >= 2) as ``id+n|text`` (``ariadne_zoom``)."""
    children = _part(position, n).children
    nodes = store.nodes_for(children)
    lines = [f"{c.start}+{c.count}|{flat(nodes[c]) if c in nodes else pt.WAIT}" for c in children]
    return dict(id=position, n=n, lines=lines, conversations=_conversations(store, lines))


def search(store, home, query, *, limit, cursor, scan, preview_chars):
    """Newest-first literal search over the archived messages of the tree's log
    (``ariadne_search``); pages with ``cursor``. Restricted hits are counted, not shown."""
    frontier = store.count()  # pin append-only tree membership across search pages
    if cursor is not None:
        try:
            if not isinstance(cursor, str) or len(cursor) > 16384:
                raise ValueError("invalid cursor")
            before, cursor_query = json.loads(cursor)
            if type(before) is not int or not 0 < before <= frontier or cursor_query != query:
                raise ValueError("invalid cursor")
            frontier = before
        except (ValueError, TypeError):
            raise ValueError("invalid cursor") from None
    conn = ArchiveReader(home)._connect()
    if conn is None:
        return dict(
            query=query, results=[], truncated=False, next_cursor=None, restricted_skipped=0
        )
    try:
        results, restricted, position = [], 0, frontier
        legend = store.legend()
        needle = search_text(query)
        entries = store.entries(max(0, frontier - scan), frontier)
        for entry in reversed(entries):
            if len(results) >= limit:
                break
            position = entry.position
            row = conn.execute(
                "SELECT payload_json FROM events WHERE event_id=? AND instr(search_text, ?) > 0 "
                "AND EXISTS (SELECT 1 FROM observations WHERE event_id=events.event_id AND session_id=?)",
                (entry.event_id, needle, entry.session_id),
            ).fetchone()
            if row is None:
                continue
            if entry.restricted:
                restricted += 1
                continue
            try:
                message, _omitted = carrier_free(_check(entry.event_id, row[0]))
            except RestrictedEvidence:
                restricted += 1
                continue
            tag, title = legend.get(entry.session_id, (None, None))[:2]
            text = " ".join(_text_of(message).split())
            start = max(0, text.find(" ".join(query.split())) - preview_chars // 3)
            results.append(
                {
                    "id": position,
                    "conversation": tag,
                    "title": title or None,
                    "origin": entry.origin,
                    "date": entry.date,
                    "role": message.get("role"),
                    "preview": text[start : start + preview_chars],
                    **_linkage(message),
                }
            )
        more = bool(entries) and position > 0
        next_cursor = json.dumps([position, query], ensure_ascii=False) if more else None
    finally:
        conn.close()
    return dict(
        query=query,
        results=results,
        truncated=more,
        next_cursor=next_cursor,
        restricted_skipped=restricted,
    )


# -- status ------------------------------------------------------------------------------


def _due_in(job, now):
    return max(0, math.ceil((job.retry_at if job.retry_at is not None else now) - now))


def status(store, *, now=None):
    """Progress of the tree from the store alone (counts and import sources, never message
    text or titles).

    Per lane (``live``, ``import``; a summary belongs to the lane of its last message,
    as the builder schedules it): conversations, messages, messages built, summaries,
    built, waiting, ``asking`` (a call reserved, in flight or about to settle),
    ``retrying`` (failed, waiting for ``next_retry_in`` seconds), ``errors`` by type and
    the most consecutive failures of one summary. ``imports`` groups imported
    conversations by their source.
    """
    now = time.time() if now is None else now
    count = store.count()
    origins = store.origins(count)  # every later read is bounded to this frontier

    def lane(part):
        return "import" if origins[part.stop - 1] else "live"

    totals = lane_totals(origins)
    conversations = store.session_counts(count)
    tally = {name: dict.fromkeys(("built", "leaves", "asking", "retrying"), 0) for name in LANES}
    # Open jobs before built nodes, as in ``_lines``: a call finishing in between counts as
    # asking and built, never as waiting.
    jobs = store.open_jobs(count)
    for (origin, leaf), built in store.lane_node_counts(count).items():
        counts = tally["import" if origin == "import" else "live"]
        counts["built"] += built
        counts["leaves"] += built if leaf else 0
    errors = {name: {} for name in LANES}
    most = dict.fromkeys(LANES, 0)
    due: dict[str, int | None] = dict.fromkeys(LANES)
    due_at: dict[str, float | None] = dict.fromkeys(LANES)
    for part, job in jobs.items():
        name = lane(part)
        if job.state == "reserved":
            tally[name]["asking"] += 1
        elif job.state == "uncertain":
            tally[name]["retrying"] += 1
            label = job.error_type or "unknown"
            errors[name][label] = errors[name].get(label, 0) + 1
            most[name] = max(most[name], job.failures)
            wait = _due_in(job, now)
            earliest = due[name]
            due[name] = wait if earliest is None else min(earliest, wait)
            at = job.retry_at if job.retry_at is not None else now
            due_at[name] = at if due_at[name] is None else min(due_at[name], at)
    lanes = {}
    for name in LANES:
        built, summaries = tally[name]["built"], totals[name]["summaries"]
        lanes[name] = {
            "conversations": conversations.get(name, 0),
            "messages": totals[name]["messages"],
            "messages_built": tally[name]["leaves"],
            "summaries": summaries,
            "built": built,
            "waiting": summaries - built,
            "asking": tally[name]["asking"],
            "retrying": tally[name]["retrying"],
            "next_retry_in": due[name],
            "next_retry_at": due_at[name],
            "errors": errors[name],
            "most_failures": most[name],
            "up_to_date": built == summaries,
        }
    imports = [
        {
            "source": source,
            "conversations": convs,
            "messages": messages,
            "messages_built": built,
        }
        for source, convs, messages, built in store.import_sources(count, IMPORT_SOURCES)
    ]
    return {
        "messages": count,
        "summaries": sum(lanes[name]["summaries"] for name in LANES),
        "built": sum(lanes[name]["built"] for name in LANES),
        "lanes": lanes,
        "imports": imports,
        "calls": dict(store.counters()),
    }


# -- browsing ----------------------------------------------------------------------------


_NO_FACTS = dict(
    first=None, last=None, imported=0, undated=0, conversations=0, titles=[], sources=[]
)


def _line(part, nodes, jobs, facts, now):
    """One line of the tree with its build state (``built``, ``asking``, ``retrying``,
    ``queued`` for a re-armed retry, else ``waiting``) and ``TreeStore.line_facts``."""
    line = {
        "id": part.start,
        "n": part.count,
        "text": None,
        "state": "waiting",
        **facts.get(part, _NO_FACTS),
    }
    job = jobs.get(part)
    if part in nodes:
        line.update(text=flat(nodes[part]), state="built", called=job is not None)
    elif job is not None and job.state == "reserved":
        line["state"] = "asking"
    elif job is not None and job.state == "uncertain":
        line.update(
            state="retrying",
            failures=job.failures,
            error=job.error_type or "unknown",
            retry_in=_due_in(job, now),
            retry_at=job.retry_at,
        )
    elif job is not None and job.state == "armed":
        line["state"] = "queued"
    return line


def _preview(store, home, part):
    """``{role, text}``: the start of the first readable message of ``part`` (restricted
    and empty ones skipped, at most ``PREVIEW_TRIES``), or None."""
    reader = ArchiveReader(home)
    for entry in store.entries(part.start, min(part.stop, part.start + PREVIEW_TRIES)):
        if entry.restricted:
            continue
        try:
            page = reader.event(entry.session_id, entry.event_id, max_chars=PREVIEW_CHARS * 4)
        except RestrictedEvidence:
            continue
        text = " ".join(str(page["content"]).split()) if page else ""
        if text:
            return {"role": page["role"], "text": text[:PREVIEW_CHARS]}
    return None


def _lines(store, parts, now, home=None):
    # Jobs before nodes: a call that finishes between the two reads shows as built (or
    # still asking), never as waiting.
    jobs = store.jobs_for(parts)
    nodes = store.nodes_for(parts)
    facts = store.line_facts(parts)
    lines = [_line(part, nodes, jobs, facts, now) for part in parts]
    if home is not None:
        for part, line in zip(parts, lines, strict=True):
            if line["state"] != "built":
                preview = _preview(store, home, part)
                if preview is not None:
                    line["preview"] = preview
    texts = [line["text"] for line in lines if line["text"]]
    return lines, _legend(store, texts)


def roots(store, *, now=None, home=None):
    """The tree's top lines: the largest complete blocks covering every message, oldest
    first (one per set bit of the message count). With ``home``, a line without a
    summary carries a ``preview`` of its first readable message (archived text)."""
    now = time.time() if now is None else now
    count = store.count()
    parts, start = [], 0
    for level in reversed(range(count.bit_length())):
        if count >> level & 1:
            parts.append(Part(level, start >> level))
            start += 1 << level
    lines, conversations = _lines(store, parts, now, home)
    return {"messages": count, "lines": lines, "conversations": conversations}


def children(store, position, n, *, now=None, home=None):
    """The two lines under ``id+n`` (n >= 2) with their build state (``preview`` as in
    ``roots``)."""
    now = time.time() if now is None else now
    part = _part(position, n)
    if n < 2:
        raise ValueError("a message has no lines under it")
    if part.stop > store.count():
        raise NotFound(position)
    lines, conversations = _lines(store, part.children, now, home)
    return {"id": position, "n": n, "lines": lines, "conversations": conversations}


# -- text for the command line -----------------------------------------------------------


def status_text(report):
    """A few plain lines from ``status`` for ``/ariadne-memory`` and ``hermes ariadne-memory status``."""
    out = [
        f"Ariadne memory tree: {report['messages']} messages, "
        f"{report['built']} of {report['summaries']} lines built."
    ]
    for name, label in (("live", "Chats"), ("import", "Imports")):
        lane = report["lanes"][name]
        if not lane["messages"]:
            continue
        line = (
            f"{label}: {lane['conversations']} conversations, "
            f"{lane['messages_built']}/{lane['messages']} messages and "
            f"{lane['built']}/{lane['summaries']} lines built"
        )
        if lane["asking"]:
            line += f", {lane['asking']} being summarized"
        if lane["retrying"]:
            errors = ", ".join(f"{k} x{v}" for k, v in sorted(lane["errors"].items()))
            line += (
                f", {lane['retrying']} failed and retried in {lane['next_retry_in']}s "
                f"(at most {lane['most_failures']} failures in a row; {errors})"
            )
        out.append(line + ".")
    calls = report["calls"]
    out.append(
        f"Summary calls so far: {calls.get('logical_jobs', 0)} "
        f"({calls.get('request_bytes', 0)} request bytes; logical counts, not billing)."
    )
    return "\n".join(out)
