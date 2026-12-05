"""Archive conversations that the agent read from user-supplied files.

The agent interprets the files (any format) with Hermes's own tools and passes
plain ``role``/``content`` messages here in batches. Each imported conversation
gets a deterministic id derived from the agent-chosen ``key`` (for example the
file name plus the export's own conversation id), so re-importing the same
batch is a no-op. Messages land in the same exact archive as live chats and are
then appended to the profile memory tree's log (origin ``import``, in import
order) so they appear in every chat's view and open with ``ariadne_zoom``; the
summaries build in the background. The agent-written summary is index data
labelled as such, never canonical. The result carries an estimate of the summary
calls the batch adds (``tree_builder.estimate``, informational, never a cap).
"""

import hashlib
import json

from .conversations import RestrictedEvidence
from .notes import NoteStore, StorageRefused, conversation_fields, storable
from .private_paths import archive_path, mkdir_private
from .retrieval import _require_supported_data_use, _UnsupportedDataUse
from .store import EventStore, canonical_json

IMPORT_PREFIX = "import-"
ROLES = ("user", "assistant", "system", "tool")
MAX_KEY_CHARS = 500
MAX_BATCH = 500
MAX_MESSAGE_BYTES = 1 << 20  # real exports paste logs and files; zoom pages, summaries clip
MAX_BATCH_BYTES = 4 << 20
MAX_POSITION = 1_000_000


class InvalidImport(ValueError):
    """A refused import argument: a fixed ``code`` and safe ``fields`` (integers such as
    the message ``index`` and byte limits), never message text, titles or paths."""

    def __init__(self, code, **fields):
        super().__init__(code)
        self.code = code
        self.fields = fields


def conversation_id(key):
    if not isinstance(key, str) or not key.strip() or len(key) > MAX_KEY_CHARS or not storable(key):
        raise InvalidImport("invalid_key")
    return IMPORT_PREFIX + hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def _messages(messages, conv_id, offset):
    if not isinstance(messages, list) or not 1 <= len(messages) <= MAX_BATCH:
        raise InvalidImport("invalid_messages", limit=MAX_BATCH)
    if type(offset) is not int or not 0 <= offset <= MAX_POSITION - len(messages):
        raise InvalidImport("invalid_offset")
    rows, total = [], 0
    for index, item in enumerate(messages):
        try:
            row = message_row(item, conv_id, offset + index)
        except (InvalidImport, RestrictedEvidence) as exc:
            exc.index = index  # which message, never its content
            if isinstance(exc, InvalidImport):
                exc.fields = {"index": index, **exc.fields}
            raise
        total += content_bytes(row)
        if total > MAX_BATCH_BYTES:
            raise InvalidImport("batch_too_large", index=index, limit_bytes=MAX_BATCH_BYTES)
        rows.append(row)
    return rows


def content_bytes(row):
    return len(row["content"].encode("utf-8", "surrogatepass"))


def message_row(item, conv_id, position):
    """The archived row of one imported message at ``position`` (shared by file imports)."""
    if not isinstance(item, dict):
        raise InvalidImport("invalid_message")
    if item.get("role") not in ROLES:
        raise InvalidImport("invalid_role")
    try:  # refuse, never strip, machine data-use restrictions (same policy as retrieval)
        _require_supported_data_use(item)
    except _UnsupportedDataUse as exc:
        raise RestrictedEvidence("import message is restricted") from exc
    content = item.get("content")
    if not isinstance(content, str):
        raise InvalidImport("invalid_content")
    size = len(content.encode("utf-8", "surrogatepass"))
    if size > MAX_MESSAGE_BYTES:
        raise InvalidImport("message_too_large", limit_bytes=MAX_MESSAGE_BYTES, actual_bytes=size)
    row = {
        "message_uid": hashlib.sha256(f"{conv_id}:{position}".encode()).hexdigest()[:32],
        "role": item["role"],
        "content": content,
    }
    for optional in ("timestamp", "speaker"):
        value = item.get(optional)
        if value is not None:
            if not isinstance(value, str) or len(value) > 200 or not storable(value):
                raise InvalidImport(f"invalid_{optional}")
            row[optional] = value
    return row


def _source_text(source):
    if source is None:
        return None
    return json.dumps(source, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def event_id(row):
    """The archive identity of one row (``EventStore.ingest`` derives the same)."""
    return hashlib.sha256(canonical_json(row)).hexdigest()


def leaf_sizes(conv_id, new, tag):
    """Leaf source bytes of ``new`` ``(position, log entry, row)`` items of one conversation."""
    from . import profile_tree as pt
    from .tree import utf8_size

    return [
        utf8_size(
            pt.leaf_source(
                pt.LogEntry(
                    position=p,
                    session_id=conv_id,
                    event_id=e["event_id"],
                    message_uid=e["message_uid"],
                    role=e["role"],
                    date=pt.iso_or_none(e["date"]),
                    origin="import",
                    restricted=e["restricted"],
                ),
                r,
                tag,
            )
        )
        for p, e, r in new
    ]


class Importer:
    def __init__(self, home, node_bytes=None):
        self.home = home
        self.node_bytes = node_bytes

    def append_to_tree(self, conv_id, rows, *, title=None, source=None):
        """Append archived import rows to the profile log; returns appended + estimate."""
        from . import profile_tree as pt
        from .tree_builder import estimate
        from .tree_store import TreeStore, log_entry_for

        node_bytes = self.node_bytes or pt.NODE_BYTES
        store = TreeStore(self.home)
        before = store.count()
        entries = [log_entry_for(event_id(r), r) for r in rows]
        positions = store.append(
            conv_id, entries, origin="import", title=title, source=_source_text(source)
        )
        new = [(p, e, r) for p, e, r in zip(positions, entries, rows) if p >= before]
        tag = store.sessions()[conv_id].tag
        sizes = leaf_sizes(conv_id, new, tag)
        existing = min((p for p, _, _ in new), default=before)
        return {
            "appended": len(new),
            "estimate": estimate(sizes, node_bytes, existing=existing),
            "summaries": "built in the background; the view shows new lines at once",
        }

    def import_batch(self, key, messages, *, offset=0, title=None, summary=None, source=None):
        conv_id = conversation_id(key)
        rows = _messages(messages, conv_id, offset)
        preview = next(
            (r["content"] for r in rows if r["role"] == "user" and isinstance(r["content"], str)),
            None,
        )
        preview = preview if offset == 0 else None
        if preview is not None and not storable(preview):  # derived index text: the archive
            # keeps the exact original (lone surrogates included), the preview replaces them
            preview = preview.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
        # Every refusal happens before the archive is written: metadata, then storage.
        for name, value in (("title", title), ("summary", summary), ("source", source)):
            try:
                conversation_fields(**{name: value})
            except (ValueError, TypeError) as exc:
                raise InvalidImport(f"invalid_{name}") from exc
        conversation_fields(title=title, preview=preview, summary=summary, source=source)
        notes = NoteStore(self.home)
        try:
            notes.prepare()
            archive = archive_path(self.home)  # admission before any file is created
            mkdir_private(archive.parent)
            archive = archive_path(self.home)
        except ValueError as exc:
            raise StorageRefused(str(exc)) from exc
        outcome = EventStore(archive).ingest(conv_id, rows, origin="import", start=offset)
        notes.upsert_conversation(
            conv_id,
            title=title,
            preview=preview,
            summary=summary,
            origin="import",
            source=source,
        )
        try:
            tree = self.append_to_tree(conv_id, rows, title=title, source=source)
        except StorageRefused:
            tree = {"error": "storage_refused"}
        except Exception:  # noqa: BLE001 - archived; resending the batch appends it
            tree = {"error": "unavailable"}
        return {
            "id": conv_id,
            "archived": outcome["inserted"],
            "already_present": len(rows) - outcome["inserted"],
            "next_offset": offset + len(rows),
            "tree": tree,
        }
