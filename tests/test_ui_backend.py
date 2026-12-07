"""The UI backend (``dashboard/plugin_api.py``, issue #101): read-only tree endpoints
mounted by Hermes's web server, answering fixed error codes and never writing."""

import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from test_explorer import snapshot  # noqa: E402
from test_tree_builder import Log  # noqa: E402

from hermes_ariadne.tree import Part  # noqa: E402
from hermes_ariadne.tree_store import TreeStore  # noqa: E402

SENTINEL = "SENTINEL-b4ck"


def load_api():
    """Import the file the way Hermes's web server does (``spec_from_file_location`` under
    ``hermes_dashboard_plugin_<name>``, registered while its body runs)."""
    import importlib.util

    name = "hermes_dashboard_plugin_ariadne-memory"
    spec = importlib.util.spec_from_file_location(name, ROOT / "dashboard" / "plugin_api.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    home.mkdir(mode=0o700)
    monkeypatch.setattr("hermes_constants.get_hermes_home", lambda: home)
    return home


@pytest.fixture
def client(home):
    api = load_api()
    app = fastapi.FastAPI()
    app.include_router(api.router, prefix="/api/plugins/ariadne-memory")
    with TestClient(app) as client:
        yield client
    sys.modules.pop("hermes_dashboard_plugin_ariadne-memory", None)


def get(client, path, **params):
    response = client.get("/api/plugins/ariadne-memory" + path, params=params)
    assert response.status_code == 200
    return response.json()


def test_manifest_declares_the_api_and_no_visible_tab():
    manifest = json.loads((ROOT / "dashboard" / "manifest.json").read_text())
    assert manifest["name"] == "ariadne-memory" and manifest["api"] == "plugin_api.py"
    assert manifest["tab"]["hidden"] is True
    assert (ROOT / "dashboard" / manifest["entry"]).is_file()


def test_hermes_discovers_the_backend_from_the_plugin_layout(tmp_path):
    from hermes_cli.web_server_dashboard import _dashboard_plugin_entry

    data = json.loads((ROOT / "dashboard" / "manifest.json").read_text())
    entry = _dashboard_plugin_entry(data, "ariadne-memory", ROOT / "dashboard", "user")
    assert entry["has_api"] is True and entry["_api_file"] == "plugin_api.py"
    assert entry["tab"]["hidden"] is True


def test_an_empty_profile_answers_and_creates_nothing(client, home):
    before = snapshot(home)
    status = get(client, "/status")
    assert status["ok"] is True and status["messages"] == 0
    assert get(client, "/roots")["lines"] == []
    assert get(client, "/message", id=0) == {"ok": False, "error": "not_found"}
    assert get(client, "/search", q="x")["results"] == []
    assert snapshot(home) == before and not (home / "ariadne").exists()


def test_endpoints_browse_read_and_search_the_tree(client, home):
    log = Log(home)
    for i in range(3):
        log.add(f"message {i} {SENTINEL}", session="s1")
    status = get(client, "/status")
    assert status["ok"] and status["lanes"]["live"]["messages"] == 3
    assert SENTINEL not in json.dumps(status)
    roots = get(client, "/roots")
    assert [(line["id"], line["n"]) for line in roots["lines"]] == [(0, 2), (2, 1)]
    assert roots["note"].startswith("Historical data")
    lines = get(client, "/children", id=0, n=2)["lines"]
    assert [line["state"] for line in lines] == ["waiting", "waiting"]
    assert lines[1]["preview"] == {"role": "user", "text": f"message 1 {SENTINEL}"}
    page = get(client, "/message", id=1)
    assert (page["previous"], page["next"]) == (0, 2)
    page = get(client, "/message", id=1)
    assert page["ok"] and page["content"] == f"message 1 {SENTINEL}"
    hits = get(client, "/search", q=SENTINEL, limit=2)
    assert [hit["id"] for hit in hits["results"]] == [2, 1] and hits["next_cursor"]
    more = get(client, "/search", q=SENTINEL, limit=2, cursor=hits["next_cursor"])
    assert [hit["id"] for hit in more["results"]] == [0]


@pytest.mark.parametrize(
    "path, params",
    [
        ("/children", {"id": 0, "n": 1}),
        ("/children", {"id": 1, "n": 2}),
        ("/message", {"id": -1}),
        ("/message", {"id": 0, "at": -5}),
        ("/search", {"q": "x" * 501}),
        ("/search", {"q": "x", "limit": 51}),
        ("/search", {"q": "x", "cursor": "not json"}),
    ],
)
def test_invalid_requests_answer_a_fixed_code(client, home, path, params):
    Log(home).add("hello")
    Log(home).add("there", session="s2")
    assert get(client, path, **params) == {"ok": False, "error": "invalid_argument"}


def test_restricted_messages_are_refused(client, home):
    Log(home).add("secret " + SENTINEL)
    with sqlite3.connect(home / "ariadne" / "tree.sqlite3") as conn:
        conn.execute("UPDATE log SET restricted=1 WHERE position=0")
    assert get(client, "/message", id=0) == {"ok": False, "error": "restricted"}
    hits = get(client, "/search", q=SENTINEL)
    assert hits["results"] == [] and hits["restricted_skipped"] == 1


def test_refused_and_older_stores_answer_without_paths(client, home):
    Log(home).add("hello")
    tree = home / "ariadne" / "tree.sqlite3"
    with sqlite3.connect(tree) as conn:
        conn.execute("PRAGMA user_version=2")
    for path in ("/status", "/roots"):
        assert get(client, path) == {"ok": False, "error": "not_ready"}
    os.link(tree, home / "extra-link")  # a second hard link is refused before any read
    for path in ("/status", "/roots"):
        assert get(client, path) == {"ok": False, "error": "storage_refused"}


def test_an_unexpected_failure_is_a_fixed_code(client, home, monkeypatch, caplog):
    Log(home).add("hello")
    explorer = sys.modules["hermes_dashboard_plugin_ariadne-memory"]._module("explorer")

    def boom(store, **kwargs):
        raise RuntimeError(f"{home} {SENTINEL}")

    monkeypatch.setattr(explorer, "status", boom)
    with caplog.at_level("WARNING"):
        answer = get(client, "/status")
    assert answer == {"ok": False, "error": "unavailable"}
    # logged for the operator by type only: never the path or archive text
    assert "RuntimeError" in caplog.text
    assert SENTINEL not in caplog.text and str(home) not in caplog.text


@pytest.mark.parametrize("path", ["/status", "/roots", "/message", "/search"])
def test_a_failure_before_the_read_is_a_fixed_code_too(client, home, monkeypatch, path):
    """Resolving the profile home runs before the read: it is mapped all the same."""

    def no_home():
        raise RuntimeError(f"{home} {SENTINEL}")

    monkeypatch.setattr("hermes_constants.get_hermes_home", no_home)
    response = client.get("/api/plugins/ariadne-memory" + path, params={"id": 0, "q": "x"})
    assert (response.status_code, response.json()) == (200, {"ok": False, "error": "unavailable"})
    assert post(client, "/retry") == {"ok": False, "error": "unavailable"}


def test_archived_text_with_a_lone_surrogate_is_read_exactly(client, home):
    """The archive keeps lone surrogates exactly; the answer escapes them as JSON does."""
    Log(home).add("half \ud83d of an emoji")
    response = client.get("/api/plugins/ariadne-memory/message", params={"id": 0})
    assert response.status_code == 200
    assert json.loads(response.text)["content"] == "half \ud83d of an emoji"
    # a live title with one is stored as its exact bytes (SQLite cannot bind it as text)
    with sqlite3.connect(home / "ariadne" / "tree.sqlite3") as conn:
        conn.execute("UPDATE sessions SET title=?", ("t\udc80".encode("utf-8", "surrogatepass"),))
    message = client.get("/api/plugins/ariadne-memory/message", params={"id": 0})
    found = client.get("/api/plugins/ariadne-memory/search", params={"q": "half"})
    assert (message.status_code, found.status_code) == (200, 200)
    assert json.loads(message.text)["title"] == "t\udc80"
    assert json.loads(found.text)["results"][0]["title"] == "t\udc80"


def post(client, path):
    response = client.post("/api/plugins/ariadne-memory" + path)
    assert response.status_code == 200
    return response.json()


def failed_job(home):
    log = Log(home)
    for i in range(2):
        log.add(f"m{i}")
    store = TreeStore(home)
    attempt = store.reserve(Part(0, 0), 1, "o", max_jobs=0, max_total_bytes=0)
    store.mark(Part(0, 0), "uncertain", "Boom", owner="o", attempt=attempt, schedule=lambda f: 1e12)
    return store


def test_retry_without_a_builder_here_answers_not_running_and_writes_nothing(client, home):
    failed_job(home)
    before = sorted((p, p.stat().st_mtime_ns) for p in (home / "ariadne").iterdir())
    assert post(client, "/retry") == {"ok": False, "error": "not_running"}
    assert sorted((p, p.stat().st_mtime_ns) for p in (home / "ariadne").iterdir()) == before


def test_a_storage_refusal_from_the_running_builder_is_named(client, home, monkeypatch):
    """The engine's builder raises its own package's StorageRefused, not the backend copy's;
    Hermes loads that package as ``hermes_plugins.<slug>.src.hermes_ariadne``."""
    from hermes_ariadne import tree_engine
    from hermes_ariadne.tree_builder import TreeSettings

    StorageRefused = type("StorageRefused", (ValueError,), {})
    StorageRefused.__module__ = "hermes_plugins.ariadne.src.hermes_ariadne.private_paths"

    failed_job(home)
    entry = tree_engine._shared(home, None, TreeSettings(), False)
    try:

        def refuse():
            raise StorageRefused(f"{home} {SENTINEL}")

        monkeypatch.setattr(entry.builder, "retry", refuse)
        assert post(client, "/retry") == {"ok": False, "error": "storage_refused"}
    finally:
        tree_engine._reset_registry()


def test_retry_asks_the_running_builder_to_retry_now(client, home):
    from hermes_ariadne import tree_engine
    from hermes_ariadne.tree_builder import TreeSettings

    store = failed_job(home)
    tree_engine._shared(home, None, TreeSettings(), False)
    try:
        answer = post(client, "/retry")  # a builder without background work is not woken
        assert answer == {"ok": True, "rearmed": 1, "woken": False}
        job = store.jobs()[Part(0, 0)]
        assert (job.state, job.failures, job.retry_at) == ("armed", 0, None)
    finally:
        tree_engine._reset_registry()
