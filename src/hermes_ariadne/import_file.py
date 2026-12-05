"""Import a canonical JSONL file of conversations without passing them through the model.

The agent converts any export (ChatGPT, Claude, ...) into one JSON object per line::

    {"key": "export.json#conv-123", "title": "...", "source": {"file": "export.json"},
     "messages": [{"role": "user", "content": "...", "timestamp": "2025-03-01T10:00:00Z",
                   "speaker": "..."}]}

and Ariadne reads the bytes from disk itself. Every line is validated before
anything is written: one invalid line refuses the whole file (``InvalidImportFile``,
line numbers and fixed error codes only, never text). A conversation carrying a
machine data-use restriction is refused whole and reported by line and id, never
stripped. The selected conversations are appended oldest first, by their earliest
valid ISO timestamp (UTC; naive times read as UTC), ties and undated ones in file
order with undated last. A dry run reads the archive and the tree read-only and
writes nothing; the real import goes through ``Importer.import_batch`` with the
same identities as the inline tool, so re-importing a file adds nothing. Each line
is re-read for the import and must still hash to what was planned
(``FileChanged`` otherwise).
"""

import hashlib
import json
import os
import sqlite3
import stat
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from .conversations import ArchiveReader
from .importer import (
    MAX_BATCH,
    MAX_BATCH_BYTES,
    MAX_MESSAGE_BYTES,
    MAX_POSITION,
    Importer,
    content_bytes,
    conversation_id,
    event_id,
    leaf_sizes,
    message_row,
)
from .notes import StorageRefused, conversation_fields
from .retrieval import _require_supported_data_use, _UnsupportedDataUse

MAX_FILE_BYTES = 1 << 30
MAX_LINE_BYTES = 64 << 20
MAX_CONVERSATIONS = 100_000
MAX_KEYS = 100_000
MAX_REPORTED = 50
_RESTRICTION_FIELDS = frozenset({"data_use", "display_metadata"})
CONVERSATION_FIELDS = frozenset({"key", "title", "source", "messages"}) | _RESTRICTION_FIELDS
MESSAGE_FIELDS = frozenset({"role", "content", "timestamp", "speaker"}) | _RESTRICTION_FIELDS


class FileRefused(ValueError):
    """The path is not an absolute, regular, bounded file (symlinks are refused)."""


class InvalidImportFile(ValueError):
    """Some lines are not canonical conversations; nothing was written."""

    def __init__(self, errors, count):
        super().__init__("invalid import file")
        self.errors, self.count = errors, count


class FileChanged(ValueError):
    """A line no longer matches the plan; ``imported`` conversations were written."""

    def __init__(self, imported):
        super().__init__("import file changed while importing")
        self.imported = imported


class _Line:
    __slots__ = ("number", "offset", "digest", "key", "conv_id", "count", "earliest", "latest",
                 "restricted")  # fmt: skip


def _open(path):
    if not isinstance(path, str) or not os.path.isabs(path):
        raise FileRefused("import path must be absolute")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise FileRefused("import file cannot be opened") from exc
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES:
        os.close(fd)
        raise FileRefused("import file must be a regular file within the size limit")
    return fd


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate member")
        result[key] = value
    return result


def _no_constant(_):
    raise ValueError("non-finite number")


def _parse(raw, *, first=False):
    if first and raw.startswith(b"\xef\xbb\xbf"):  # a UTF-8 byte order mark
        raw = raw[3:]
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_no_constant)


def _moment(value):
    """A valid ISO date/time as an aware UTC datetime (naive read as UTC), else None."""
    if not isinstance(value, str) or len(value) > 200:  # message_row's limit
        return None
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        return moment.astimezone(UTC)
    except (ValueError, OverflowError):
        return None


def _iso(moment):
    return moment.isoformat().replace("+00:00", "Z") if moment is not None else None


def _restricted(item):
    try:
        _require_supported_data_use(item)
    except _UnsupportedDataUse:
        return True
    return False


def _rows(conv, conv_id):
    """Validated archive rows of one unrestricted conversation, or an error code."""
    rows = []
    for position, item in enumerate(conv["messages"]):
        if not isinstance(item, dict) or not item.keys() <= MESSAGE_FIELDS:
            return "invalid_message"
        content = item.get("content")
        if isinstance(content, str) and (
            len(content.encode("utf-8", "surrogatepass")) > MAX_MESSAGE_BYTES
        ):
            return "message_too_large"
        try:
            rows.append(message_row(item, conv_id, position))
        except ValueError:
            return "invalid_message"
    return rows


def _check(conv, seen):
    """``(error code or None, key, conv_id)`` for one parsed line; records its key."""
    if not isinstance(conv, dict):
        return "not_object", None, None
    key = conv.get("key")
    try:
        conv_id = conversation_id(key)
    except ValueError:
        return "invalid_key", None, None
    if key in seen:
        return "duplicate_key", key, conv_id
    seen.add(key)
    messages = conv.get("messages")
    if not isinstance(messages, list) or not 1 <= len(messages) <= MAX_POSITION:
        return "invalid_messages", key, conv_id
    return None, key, conv_id


def _scan(fd, seen):
    """Pass 1: validate every line; keep only small per-conversation metadata."""
    lines, errors, count = [], [], 0

    def fail(number, code):
        nonlocal count
        count += 1
        if len(errors) < MAX_REPORTED:
            errors.append({"line": number, "error": code})

    total = 0
    with os.fdopen(os.dup(fd), "rb") as handle:
        number = 0
        while True:
            offset = handle.tell()
            raw = handle.readline(MAX_LINE_BYTES + 1)
            if not raw:
                break
            number += 1
            total += len(raw)
            if len(raw) > MAX_LINE_BYTES and not raw.endswith(b"\n"):
                while raw and not raw.endswith(b"\n"):  # skip the rest of the line
                    raw = handle.readline(1 << 20)
                    total += len(raw)
                fail(number, "line_too_large")
                continue
            if total > MAX_FILE_BYTES:
                raise FileRefused("import file grew beyond the size limit")
            if not raw.strip():
                continue
            if len(lines) >= MAX_CONVERSATIONS:
                fail(number, "too_many_conversations")
                break
            line = _line(raw, number, offset, seen)
            if isinstance(line, str):
                fail(number, line)
            else:
                lines.append(line)
    if count:
        raise InvalidImportFile(errors, count)
    return lines


def _line(raw, number, offset, seen):
    try:
        conv = _parse(raw, first=offset == 0)
    except (ValueError, RecursionError):
        return "not_json"
    error, key, conv_id = _check(conv, seen)
    if error:
        return error
    line = _Line()
    line.number, line.offset, line.key, line.conv_id = number, offset, key, conv_id
    line.digest = hashlib.sha256(raw).digest()
    messages = conv["messages"]
    line.count = len(messages)
    moments = [_moment(m.get("timestamp")) for m in messages if isinstance(m, dict)]
    moments = [m for m in moments if m is not None]
    line.earliest, line.latest = (min(moments), max(moments)) if moments else (None, None)
    # A restriction refuses the whole conversation, whatever else the line holds.
    line.restricted = _restricted(conv) or any(
        isinstance(m, dict) and _restricted(m) for m in messages
    )
    if line.restricted:
        return line
    if not conv.keys() <= CONVERSATION_FIELDS:
        return "unknown_field"
    title = conv.get("title")
    try:
        conversation_fields(title=title)
    except ValueError:
        return "invalid_title"
    try:
        if conv.get("source") is not None and not isinstance(conv["source"], dict):
            raise ValueError("source must be an object")
        conversation_fields(title=title, source=conv.get("source"))
    except (ValueError, TypeError):
        return "invalid_source"
    rows = _rows(conv, conv_id)
    return rows if isinstance(rows, str) else line


def _reread(fd, line):
    """The parsed conversation at ``line``, which must still hash to the planned bytes."""
    with os.fdopen(os.dup(fd), "rb") as handle:
        handle.seek(line.offset)
        raw = handle.readline(MAX_LINE_BYTES + 1)
    if hashlib.sha256(raw).digest() != line.digest:
        return None
    return _parse(raw, first=line.offset == 0)


# -- filters -----------------------------------------------------------------------------


def _bound(value, name, *, end):
    """``(moment, inclusive)``; a date-only ``until`` covers that whole day."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{name} must be an ISO date or date-time")
    moment = _moment(value)
    if moment is None:
        raise ValueError(f"{name} must be an ISO date or date-time")
    if end and _date_only(value):
        return moment + timedelta(days=1), False
    return moment, True


def _date_only(value):
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _filters(since, until, min_messages, keys):
    since, until = _bound(since, "since", end=False), _bound(until, "until", end=True)
    if type(min_messages) is not int or min_messages < 1:
        raise ValueError("min_messages must be a positive integer")
    if keys is not None:
        if not isinstance(keys, list) or len(keys) > MAX_KEYS:
            raise ValueError("keys must be a bounded list")
        if not all(isinstance(key, str) for key in keys):
            raise ValueError("keys must be strings")
        keys = set(keys)

    def reason(line):
        if keys is not None and line.key not in keys:
            return "keys"
        if line.count < min_messages:
            return "min_messages"
        if since is None and until is None:
            return None
        if line.earliest is None:
            return "no_timestamp"
        if since is not None and line.earliest < since[0]:
            return "since"
        if until is not None and (
            line.earliest > until[0] or (not until[1] and line.earliest == until[0])
        ):
            return "until"
        return None

    return reason


# -- planning ----------------------------------------------------------------------------


@contextmanager
def _tree_snapshot(home):
    """One read-only snapshot of the tree log, or None without a store.

    Unlike ``TreeStore`` reads it creates no lock file and never upgrades an older
    store, so a dry run writes nothing; the admission checks are the same.
    """
    from .tree_store import APPLICATION_ID, MIGRATIONS, SCHEMA_VERSION, _admit_archive

    path = Path(home).absolute() / "ariadne" / "tree.sqlite3"
    _admit_archive(path)
    if not path.is_file():
        yield None
        return
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=30)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        identity = conn.execute("PRAGMA application_id").fetchone()[0]
        if identity != APPLICATION_ID or (version != SCHEMA_VERSION and version not in MIGRATIONS):
            raise StorageRefused("not an ariadne tree store")
        conn.execute("BEGIN")
        yield conn
    finally:
        conn.close()


def _tree_state(conn):
    """``(log count, {session_id: tag})`` of the snapshot."""
    from .tree_store import _text

    if conn is None:
        return 0, {}
    count = conn.execute("SELECT coalesce(max(position) + 1, 0) FROM log").fetchone()[0]
    tags = {_text(s): tag for s, tag in conn.execute("SELECT session_id, tag FROM sessions")}
    return count, tags


def _logged(conn, conv_id):
    from .tree_store import _bind

    if conn is None:
        return set()
    rows = conn.execute("SELECT event_id FROM log WHERE session_id=?", (_bind(conv_id),))
    return {row[0] for row in rows}


def _measure(fd, selected, archive, tree, existing_count, tags):
    """Archived/new message counts and the new leaves' sizes, in append order."""
    from .tree_store import log_entry_for

    used = set(tags.values())
    sizes, messages, archived, whole = [], 0, 0, 0
    for line in selected:
        conv = _reread(fd, line)
        if conv is None:
            raise FileChanged(0)
        rows = _rows(conv, line.conv_id)
        ids = [event_id(row) for row in rows]
        observed = archive.observed(line.conv_id) & set(ids)
        messages += len(rows)
        archived += len(observed)
        whole += len(observed) == len(set(ids))
        logged = _logged(tree, line.conv_id)
        fresh = [(i, r) for i, r in zip(ids, rows) if i not in logged]
        if not fresh:
            continue
        tag = tags.get(line.conv_id)
        if tag is None:  # tree_store._tag: lengthened by 4 on a collision
            digest = hashlib.sha256(line.conv_id.encode("utf-8", "surrogatepass")).hexdigest()
            tag = next(digest[:n] for n in range(8, 65, 4) if digest[:n] not in used)
            tags[line.conv_id] = tag
            used.add(tag)
        start = existing_count + len(sizes)
        new = [(start + k, log_entry_for(i, r), r) for k, (i, r) in enumerate(fresh)]
        sizes.extend(leaf_sizes(line.conv_id, new, tag))
    return sizes, messages, archived, whole


def _plan(fd, home, reason, node_bytes):
    """Select, order and measure the conversations; reads storage read-only."""
    from . import profile_tree as pt
    from .tree_builder import estimate

    lines = _scan(fd, set())
    filtered, skipped, restricted, selected = {}, [], 0, []
    for line in lines:
        why = reason(line)
        if why:
            filtered[why] = filtered.get(why, 0) + 1
        elif line.restricted:
            restricted += 1
            if len(skipped) < MAX_REPORTED:
                skipped.append({"line": line.number, "id": line.conv_id, "reason": "restricted"})
        else:
            selected.append(line)
    selected.sort(key=lambda line: (line.earliest is None, line.earliest or 0, line.number))

    archive = ArchiveReader(home)
    with _tree_snapshot(home) as tree:
        existing_count, tags = _tree_state(tree)
        sizes, messages, archived, whole = _measure(
            fd, selected, archive, tree, existing_count, tags
        )
    node_bytes = node_bytes or pt.NODE_BYTES
    report = {
        "conversations": {
            "in_file": len(lines),
            "selected": len(selected),
            "already_archived": whole,
            "restricted": restricted,
            "filtered": filtered,
        },
        "messages": {
            "selected": messages,
            "already_archived": archived,
            "new": messages - archived,
        },
        "dates": {
            "earliest": _iso(min((x.earliest for x in selected if x.earliest), default=None)),
            "latest": _iso(max((x.latest for x in selected if x.latest), default=None)),
        },
        "estimate": estimate(sizes, node_bytes, existing=existing_count),
        "skipped": skipped,
    }
    return selected, report


def _batches(messages):
    """Consecutive ``(offset, messages)`` slices within the inline tool's batch limits."""
    start, size = 0, 0
    for index, item in enumerate(messages):
        bytes_ = content_bytes(item)
        if index > start and (index - start >= MAX_BATCH or size + bytes_ > MAX_BATCH_BYTES):
            yield start, messages[start:index]
            start, size = index, 0
        size += bytes_
    yield start, messages[start:]


def _add(total, part):
    for key, value in part.items():
        total[key] = total.get(key, 0) + value


def import_file(
    home, path, *, dry_run, since=None, until=None, min_messages=1, keys=None, node_bytes=None
):
    """Plan (``dry_run``) or run the import of one canonical JSONL file; returns a report."""
    if type(dry_run) is not bool:
        raise ValueError("dry_run must be true or false")
    reason = _filters(since, until, min_messages, keys)
    fd = _open(path)
    try:
        selected, report = _plan(fd, home, reason, node_bytes)
        report = {"dry_run": dry_run, **report}
        if dry_run:
            return report
        importer = Importer(home, node_bytes)
        estimate = dict.fromkeys(report["estimate"], 0)
        archived, appended, tree_errors, imported = 0, 0, 0, 0
        for line in selected:
            if tree_errors:
                break
            conv = _reread(fd, line)
            if conv is None:
                raise FileChanged(imported)
            wrote = False
            messages = conv["messages"]  # empty data_use is admitted and dropped, as inline
            for offset, batch in _batches(messages):
                first = offset == 0
                result = importer.import_batch(
                    line.key,
                    batch,
                    offset=offset,
                    title=conv.get("title") if first else None,
                    source=conv.get("source") if first else None,
                )
                archived += result["archived"]
                wrote = wrote or result["archived"] > 0
                tree = result["tree"]
                if "error" in tree:
                    # Archived, not in the tree: stop so a retry appends this batch
                    # before anything newer and the tree keeps the file's time order.
                    tree_errors += 1
                    break
                appended += tree["appended"]
                wrote = wrote or tree["appended"] > 0
                _add(estimate, tree["estimate"])
            imported += wrote
        report["conversations"]["imported"] = imported
        report.update(archived=archived, appended=appended, estimate=estimate)
        if tree_errors:
            report["tree_errors"] = tree_errors
        return report
    finally:
        os.close(fd)
