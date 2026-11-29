"""How a host request lines up with its conversation, for the tree engine (#83).

The engine replaces an archived prefix of whole exchanges with one view message and
copies everything else of the request unchanged. So it needs to know only:

* where the host prefix ends (``_leading``: leading system/developer messages);
* that the request tail, the conversation history and the canonical SessionDB rows
  line up one-to-one (``correspond``): same roles and tool-call identities position by
  position, and each history message is its stored row (same ``message_uid``, or
  without both uids the same text). Each retired message then maps to the log
  position of its own archived row. Messages after the stored rows (not saved yet)
  are never retired, so they need no identity (#47);
* that the kept tail keeps every tool result with its call (``_tool_sequence``).

Anything else in a message (provider reasoning carriers, new host keys, the recalled
``<memory-context>`` block) is opaque: kept messages carry it unchanged, retired ones
leave the request with it. The originals stay in Hermes's history and Ariadne's
archive. Only an unsupported machine data-use restriction is refused, never stripped.
"""

import hashlib
import json

from .retrieval import _require_supported_data_use
from .store import canonical_json


def ascii_json_units(messages):
    """Canonical ASCII-JSON byte count, NOT a provider token estimate."""
    return len(
        json.dumps(
            messages, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("ascii")
    )


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _leading(messages):
    split = 0
    while split < len(messages) and messages[split].get("role") in {"system", "developer"}:
        split += 1
    return split


def _call_ids(message):
    """The tool-call ids a message opens, in order (empty for none)."""
    calls = message.get("tool_calls")
    if not calls:  # None, or an empty list/string from a stored row
        return ()
    if message.get("role") != "assistant" or not isinstance(calls, list):
        raise ValueError("tool calls must be an assistant list")
    ids = tuple(call.get("id") if isinstance(call, dict) else None for call in calls)
    if any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("parallel tool call identities must be nonempty and unique")
    return ids


def _tool_sequence(messages):
    """Every tool result answers an earlier open call of these messages, all answered.

    Only pairing: role order is the host's (it sent these messages as they are).
    """
    pending = set()
    for message in messages:
        if message.get("role") == "tool":
            call_id = message.get("tool_call_id")
            if not isinstance(call_id, str) or call_id not in pending:
                raise ValueError("orphan, duplicate or mismatched tool result")
            pending.remove(call_id)
            continue
        if pending:
            raise ValueError("pending tool results cannot be skipped")
        pending.update(_call_ids(message))
    if pending:
        raise ValueError("missing tool results at the provider-request boundary")


def _shape(message):
    """What must agree between two copies of one message: role and tool identity."""
    role = message.get("role")
    if not isinstance(role, str):
        raise ValueError("unsupported message role")
    return role, _call_ids(message), message.get("tool_call_id") if role == "tool" else None


def _text(value, role):
    """A message text as Hermes restores it; None is empty.

    Hermes strips user/assistant strings on load (``_loaded_view_content``); other
    roles, tool results included, come back verbatim, so they are compared exactly.
    """
    if value is None:
        return ""
    if not isinstance(value, str):
        return canonical_json(value)
    return value.strip() if role in {"user", "assistant"} else value


def _same_message(message, row):
    """Whether a history message is the stored ``row``: same uid, or without both
    uids the same text (the row's typed ``content`` or its sent ``api_content``)."""
    uid, stored = message.get("message_uid"), row.get("message_uid")
    if uid and stored:
        return uid == stored
    role = row.get("role")
    text = _text(message.get("content"), role)
    return text == _text(row.get("content"), role) or (
        row.get("api_content") is not None and text == _text(row.get("api_content"), role)
    )


def correspond(request, history, active):
    """Raise ``ValueError`` unless the request tail, history and stored rows line up.

    ``request``: what the host is about to send; ``history``: its conversation
    messages; ``active``: the session's canonical SessionDB rows (a prefix of
    ``history``: messages the host has not saved yet come last and may lack a uid).
    """
    for messages in (request, history, active):
        if type(messages) is not list or not messages or any(type(m) is not dict for m in messages):
            raise ValueError("nonempty message lists required")
        for message in messages:
            _require_supported_data_use(message)
    split = _leading(request)
    if not split:
        raise ValueError("explicit host prefix required")
    tail, history = request[split:], history[_leading(history) :]
    if len(tail) != len(history) or len(active) > len(history):
        raise ValueError("request, history and canonical rows do not correspond")
    for sent, message in zip(tail, history, strict=True):
        if _shape(sent) != _shape(message):
            raise ValueError("request, history and canonical rows do not correspond")
    seen = set()
    for message, row in zip(history, active, strict=False):
        if _shape(message) != _shape(row):
            raise ValueError("request, history and canonical rows do not correspond")
        uid = message.get("message_uid")
        if not _same_message(message, row) or (uid and uid in seen):
            raise ValueError("missing or duplicate logical identity")
        if uid:
            seen.add(uid)
    if history[0]["role"] != "user":
        raise ValueError("history must start with a user exchange")
    if history[-1]["role"] not in {"user", "tool"}:
        raise ValueError("not an incoming request")
