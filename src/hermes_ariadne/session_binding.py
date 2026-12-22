"""Session binding, archive admission and request correspondence for the tree engine.

Issue #70, phase 1: what ``TreeAriadneEngine`` used from the development engines
(``engine.AriadneEngine`` and ``rolling_engine.RollingAriadneEngine``), without the
rolling journal, pins and preparation state; their request proof was replaced by a
shape check in #83:

* binding and revocation scopes (``_capture``/``_current``/``_guard``): every host
  callback captures the binding first and re-checks it before writing, so a session
  switch or an archive refusal revokes in-flight work;
* archive admission (``private_paths.archive_path``) before EventStore opens or creates SQLite
  files, and observation of the session's canonical SessionDB rows into the archive;
* the request correspondence check ``_validated_anchor`` (``host_request.correspond``:
  roles, tool-call ids and stored uids line up; every other field is opaque, #83);
* declines (``_decline``), judged per request: nothing disables selection for a session;
* diagnostics: ``_note`` only queues (names and exception types, never content);
  ``_flushing`` public entry points emit them after the engine lock is released.

Declines return None: the host sends its original request.
"""

import copy
import functools
import logging
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from threading import Lock, RLock
from typing import Any

from agent.context_engine import ContextEngine

from .host_request import correspond
from .private_paths import archive_path

logger = logging.getLogger(__name__)
_NOTE_TOKEN = re.compile(r"[^A-Za-z0-9_.=-]")
_MAX_PENDING_NOTES = 64


def _flushing(method):
    """Emit queued diagnostics once the public entry point has left the engine lock."""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        finally:
            self._flush_notes()

    return wrapper


@dataclass(frozen=True)
class _Scope:
    epoch: int
    revision: int
    home: Any
    store: Any
    db: Any
    session_id: Any


class SessionBoundEngine(ContextEngine):
    """Per-agent binding state; host reads never hold the engine lock.

    Subclasses provide ``name``, ``_initialize(scope)`` (attach the archive and their
    own state), ``select_context``, the tools and ``get_status``.
    """

    def __init__(self):
        self._store = None
        self._session_id = None
        self._session_db = None
        self._archive_error = None
        self._skipped = 0
        self._lock = RLock()
        self._generation = self._route_revision = 0
        self._profile_home = self._home = None
        self._selection = {
            "status": "not_initialized",
            "provider_fit_verified": False,
            "host_fallback": "original_request_on_decline",
        }
        self._selected_incoming = None  # uid of the user turn whose request was last selected
        self._notes = []
        self._notes_lock = Lock()
        self._last_note = None

    # -- binding scopes ----------------------------------------------------------------

    def _capture(self):
        with self._lock:
            return _Scope(
                self._generation,
                self._route_revision,
                self._home,
                self._store,
                self._session_db,
                self._session_id,
            )

    def _current(self, scope):
        return scope.epoch == self._generation and scope.revision == self._route_revision

    def _guard(self, scope):
        with self._lock:
            if not self._current(scope):
                raise ValueError("rolling capture changed")

    def update_model(
        self, model, context_length, base_url="", api_key="", provider="", api_mode=""
    ):
        with self._lock:
            self._route_revision += 1  # a new route revokes in-flight selections
            super().update_model(model, context_length, base_url, api_key, provider, api_mode)

    # -- diagnostics -------------------------------------------------------------------

    def _note(self, level, event, **fields):
        """Queue a back-out diagnostic; names and exception types only.

        Never include messages, payloads or paths: histories are private. Values are
        reduced to a fixed-token alphabet so caller-supplied text cannot reach a log
        line or forge one. The record is only queued: handlers may block, so it is
        emitted by ``_flush_notes`` after the public entry point has released the
        engine lock. The engine is otherwise silent, so this is the only trace of why
        a host turn selected nothing.
        """
        exc = sys.exc_info()[0]
        if exc is not None:
            fields["error"] = exc.__name__
        text = " ".join(f"{k}={_NOTE_TOKEN.sub('?', str(v))[:64]}" for k, v in fields.items())
        with self._notes_lock:
            if len(self._notes) >= _MAX_PENDING_NOTES:
                del self._notes[0]
            self._notes.append((level, event, text))

    def _flush_notes(self):
        with self._notes_lock:
            pending, self._notes = self._notes, []
            emit = []
            for level, event, text in pending:
                key = (event, text)
                if key != self._last_note:
                    self._last_note = key
                    emit.append((level, event, text))
        for level, event, text in emit:  # Outside every engine lock.
            logger.log(level, "Ariadne %s%s", event, f" ({text})" if text else "")

    def _mid_turn(self, incoming):
        """Whether this user turn already had a selected request (caller holds the lock)."""
        uid = incoming.get("message_uid") if type(incoming) is dict else None
        return uid is not None and uid == self._selected_incoming

    def _decline(self, reason, scope, *, incoming=None, shape_check=None):
        with self._lock:
            if self._current(scope):
                # A decline after this turn already selected makes the host switch the
                # in-flight tool loop back to the full original history.
                mid_turn = self._mid_turn(incoming)
                fields = {"reason": reason}
                if reason == "unsupported_shape" and shape_check:
                    fields["shape_check"] = shape_check
                if mid_turn:
                    fields["mid_turn"] = 1
                self._note(logging.INFO, "declined", **fields)
                self._selection = {
                    "status": "declined",
                    **fields,
                    "mid_turn": mid_turn,
                    "provider_fit_verified": False,
                    "host_fallback": "original_request_on_decline",
                }
        return None

    # -- session lifecycle -------------------------------------------------------------

    def _detach(self):
        self._generation += 1
        self._home = self._store = None
        self._selected_incoming = None
        self._selection = {
            "status": "not_initialized",
            "provider_fit_verified": False,
            "host_fallback": "original_request_on_decline",
        }

    def _initialize(self, scope):
        raise NotImplementedError

    @_flushing
    def bind_session_state(self, session_db=None, session_id=None):
        with self._lock:
            if (
                session_db is self._session_db
                and session_id == self._session_id
                and self._home is not None
            ):
                return
            self._detach()
            self._session_db, self._session_id = session_db, session_id
            if self._profile_home is None:
                return
            self._home = self._profile_home
            scope = self._capture()
        self._initialize(scope)

    @_flushing
    def on_session_start(self, session_id, **kwargs):
        # Explicit initial home only: never resolve an ambient/live profile here.
        with self._lock:
            home = kwargs.get("hermes_home") or self._profile_home
            self._detach()
            self._session_id = session_id
            if home is None:
                return
            self._profile_home = self._home = Path(home).absolute()
            scope = self._capture()
        self._initialize(scope)

    def on_session_reset(self):
        with self._lock:
            super().on_session_reset()
            self._archive_error = None
            self._skipped = 0
            self._detach()
            self._session_db = self._session_id = None

    def on_session_end(self, session_id, messages):
        with self._lock:
            if session_id == self._session_id:
                self._detach()
                self._session_db = self._session_id = None

    # -- archive -----------------------------------------------------------------------

    def _admit_archive(self, scope):
        with self._lock:
            self._guard(scope)
            try:
                if scope.store is None or scope.store is not self._store:
                    raise ValueError("rolling archive attachment changed")
                archive_path(scope.home, store=scope.store)
            except Exception:
                self._refuse_archive(scope)
                raise

    def _refuse_archive(self, scope):
        with self._lock:
            if self._current(scope):
                self._note(logging.WARNING, "archive refused; engine detached")
                # Revoke captured writers as well as the current attachment.
                self._detach()

    def _read(self, scope, inactive):
        self._admit_archive(scope)
        rows = scope.db.get_messages(scope.session_id, include_inactive=inactive)
        self._admit_archive(scope)
        if type(rows) is not list or any(
            type(r) is not dict or r.get("session_id", scope.session_id) != scope.session_id
            for r in rows
        ):
            raise ValueError("unsupported canonical binding")
        # Raw SQLite BLOB columns (``display_identity``) are host presentation data that
        # JSON cannot hold; a message never carries bytes. Drop them so one such column
        # cannot stop archiving and selection (#107). Rows without them are unchanged,
        # so their event ids stay the same.
        return [
            {k: v for k, v in row.items() if not isinstance(v, (bytes, bytearray, memoryview))}
            for row in copy.deepcopy(rows)
        ]

    def _observe_scope(self, scope):
        rows = self._read(scope, True)
        with self._lock:
            self._admit_archive(scope)
            outcome = scope.store.ingest(scope.session_id, rows, origin="hermes_db")
            self._guard(scope)
            self._skipped = outcome["skipped"]
        return rows

    # -- request correspondence --------------------------------------------------------

    def _validated_anchor(self, request, history, active):
        return correspond(request, history, active)

    @staticmethod
    def _measure(messages):
        from agent.model_metadata import estimate_request_tokens_rough

        return estimate_request_tokens_rough(messages)

    # -- ContextEngine: never compresses -----------------------------------------------

    def update_from_response(self, usage):
        self.last_prompt_tokens = usage.get("prompt_tokens", 0)
        self.last_completion_tokens = usage.get("completion_tokens", 0)
        self.last_total_tokens = usage.get("total_tokens", 0)

    def should_compress(self, prompt_tokens=None):
        return False

    def compress(
        self, messages, current_tokens=None, focus_topic=None, force=False, memory_context=""
    ):
        return messages

    def get_status(self):
        return {
            **super().get_status(),
            "archive_error": self._archive_error,
            "archive_skipped_last_scan": self._skipped,
            "archive_bound_to_durable_store": self._session_db is not None,
        }
