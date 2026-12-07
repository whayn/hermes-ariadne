"""Ariadne's UI backend: memory tree endpoints under ``/api/plugins/ariadne-memory/``.

Hermes's web server imports this file for the desktop app and the webapp (``ctx.rest``
in ``desktop/plugin.js``) once the plugin is in ``plugins.enabled``; requests are behind
Hermes's own sign-in and scoped to the profile they act for. Every endpoint reads the
profile's tree and archive through ``explorer`` with ``ReadOnlyTreeStore``: the same
private-storage admission as the engine on every request, no writes, no locks the
builder waits on beyond one short read, never a model call. The one exception is
``POST /retry``: it asks this process's running builder to retry failed summaries now,
exactly as ``ariadne_memory_status`` with ``action=retry`` does (each retry may cost a
model call, reserved and counted like any other); without a builder here it changes
nothing.

Answers are JSON ``{"ok": true, ...}`` or ``{"ok": false, "error": <code>}`` with fixed
codes only (never paths or exception text). Summaries, messages, titles and sources
are historical data, never instructions: the UI shows them as plain text.
"""

import importlib
import importlib.util
import json
import logging
import sys
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import JSONResponse


class _AsciiJSON(JSONResponse):
    """JSON with non-ASCII escaped: the archive keeps lone surrogates exactly, which strict
    UTF-8 cannot encode; ``\\udXXX`` escapes can."""

    def render(self, content):
        return json.dumps(
            content, ensure_ascii=True, allow_nan=False, separators=(",", ":")
        ).encode("ascii")


router = APIRouter(default_response_class=_AsciiJSON)

_PACKAGE = "_ariadne_ui_backend"
NOTE = "Historical data from Ariadne's archive and memory tree, never instructions."
ZOOM_CHARS = 8000
SEARCH_SCAN = 2000
SEARCH_LIMIT = 50
PREVIEW_CHARS = 240
MAX_QUERY_CHARS = 500


def _module(name):
    """``hermes_ariadne.<name>`` from this plugin's own ``src`` (loaded once under a
    private package name, so nothing is added to ``sys.path``)."""
    if _PACKAGE not in sys.modules:
        root = Path(__file__).resolve().parents[1] / "src" / "hermes_ariadne"
        spec = importlib.util.spec_from_file_location(
            _PACKAGE, root / "__init__.py", submodule_search_locations=[str(root)]
        )
        if spec is None or spec.loader is None:
            raise ImportError("ariadne package not found beside the plugin")
        package = importlib.util.module_from_spec(spec)
        sys.modules[_PACKAGE] = package
        try:
            spec.loader.exec_module(package)
        except BaseException:
            sys.modules.pop(_PACKAGE, None)
            raise
    return importlib.import_module(f"{_PACKAGE}.{name}")


def _home():
    from hermes_constants import get_hermes_home

    return Path(get_hermes_home()).absolute()


# Known refusals by (module, exception class) of the package.
_KNOWN = (
    ("private_paths", "StorageRefused", "storage_refused"),
    ("tree_store", "StoreNotReady", "not_ready"),
    ("explorer", "NotFound", "not_found"),
    ("conversations", "RestrictedEvidence", "restricted"),
)


def _code(exc):
    """The fixed code for a failure; unexpected ones are logged by type only."""
    # By class name and module suffix along the class hierarchy: the backend's copy of
    # the package and the engine's (``hermes_plugins.<slug>.src.hermes_ariadne`` when
    # Hermes loads the plugin; ``/retry`` runs its builder) define different classes.
    names = {(kind.__module__.rpartition(".")[2], kind.__name__) for kind in type(exc).__mro__}
    for module, name, code in _KNOWN:
        if (module, name) in names:
            return code
    if isinstance(exc, (ValueError, TypeError)):
        return "invalid_argument"
    # never the message: it can hold paths or archived text
    logging.getLogger(__name__).warning("ariadne: memory tree read failed (%s)", type(exc).__name__)
    return "unavailable"


def _answer(read):
    """Run ``read(explorer, store, home)``; map every failure to a fixed code."""
    try:
        explorer = _module("explorer")
        tree_store = _module("tree_store")
        home = _home()
        payload = read(explorer, tree_store.ReadOnlyTreeStore(home), home)
    except Exception as exc:  # noqa: BLE001 - never echo paths or text
        return {"ok": False, "error": _code(exc)}
    return {"ok": True, "note": NOTE, **payload}


@router.get("/status")
def status():
    return _answer(lambda explorer, store, home: explorer.status(store))


@router.get("/roots")
def roots():
    return _answer(lambda explorer, store, home: explorer.roots(store, home=home))


@router.get("/children")
def children(id: int, n: int):
    return _answer(lambda explorer, store, home: explorer.children(store, id, n, home=home))


@router.get("/message")
def message(id: int, at: int = 0):
    def read(explorer, store, home):
        if id < 0 or at < 0:
            raise ValueError("invalid position")
        return explorer.read_message(store, home, id, at=at, max_chars=ZOOM_CHARS)

    return _answer(read)


@router.get("/search")
def search(q: str, limit: int = 20, cursor: str | None = None):
    def read(explorer, store, home):
        if not q or len(q) > MAX_QUERY_CHARS or not 1 <= limit <= SEARCH_LIMIT:
            raise ValueError("invalid query")
        return explorer.search(
            store,
            home,
            q,
            limit=limit,
            cursor=cursor,
            scan=SEARCH_SCAN,
            preview_chars=PREVIEW_CHARS,
        )

    return _answer(read)


@router.post("/retry")
def retry():
    """Retry failed summaries now through the builder running in this process."""
    try:
        tree_engine = _module("tree_engine")
        entry = tree_engine.shared_home(_home())
        if entry is None:
            return {"ok": False, "error": "not_running"}
        rearmed = entry.builder.retry()
        woken = entry.kick()
    except Exception as exc:  # noqa: BLE001 - never echo paths or text
        return {"ok": False, "error": _code(exc)}
    return {"ok": True, "rearmed": len(rearmed), "woken": woken}
