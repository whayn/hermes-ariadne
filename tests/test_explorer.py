"""Reading the memory tree for people (issue #101): status, browsing, exact messages
and search from the store alone, writing nothing."""

import hashlib
import json
import os
import re
import sqlite3
import stat
from pathlib import Path

import pytest
from test_tree_builder import DATE, FakeLlm, Log, builder, drain, long

from hermes_ariadne import explorer
from hermes_ariadne.conversations import RestrictedEvidence
from hermes_ariadne.private_paths import StorageRefused
from hermes_ariadne.tree import Part
from hermes_ariadne.tree_store import (
    ReadOnlyTreeStore,
    StoreNotReady,
    TreeStore,
)

SENTINEL = "SENTINEL-7f3a"


@pytest.fixture
def home(tmp_path):
    home = tmp_path / "home"
    home.mkdir(mode=0o755)
    os.chmod(home, 0o755)
    return home


@pytest.fixture
def log(home):
    return Log(home)


def ro(home):
    return ReadOnlyTreeStore(home)


def snapshot(root):
    """``{relative path: (mode, size, mtime_ns, sha256)}`` of everything under ``root``."""
    found = {}
    for path in sorted(Path(root).rglob("*")):
        info = path.lstat()
        digest = None
        if stat.S_ISREG(info.st_mode):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        found[str(path.relative_to(root))] = (info.st_mode, info.st_size, info.st_mtime_ns, digest)
    return found


def every_reader(home):
    store = ro(home)
    explorer.status(store)
    explorer.roots(store)
    count = store.count()
    if count >= 2:
        explorer.children(store, 0, 2)
        explorer.read_message(store, home, 0, at=0, max_chars=100)
    explorer.search(store, home, "x", limit=5, cursor=None, scan=100, preview_chars=50)


# -- writing nothing ---------------------------------------------------------------------


def test_readers_on_a_fresh_home_create_nothing(home):
    before = snapshot(home)
    report = explorer.status(ro(home))
    assert report["messages"] == 0 and report["built"] == report["summaries"] == 0
    assert report["imports"] == [] and report["calls"] == {"logical_jobs": 0, "request_bytes": 0}
    assert explorer.roots(ro(home))["lines"] == []
    every_reader(home)
    assert snapshot(home) == before
    assert not (home / "ariadne").exists()


def test_readers_write_nothing_to_existing_stores(home, log):
    for i in range(3):
        log.add(long(f"I{i}"), session="old", origin="import")
    log.add("short", session="live")
    drain(builder(home, FakeLlm(lambda n, m, k: "summary")))
    for name in (".tree.lock", ".notes.lock"):  # pre-existing locks would hide their creation
        (home / "ariadne" / name).unlink(missing_ok=True)
    before = snapshot(home)
    every_reader(home)
    after = snapshot(home)
    # Reading the WAL archive may create SQLite's -wal/-shm companions, as the engine's
    # own zoom/search do; they are private (created empty here). Nothing else changes.
    companions = {"ariadne", "ariadne/events.sqlite3-wal", "ariadne/events.sqlite3-shm"}
    assert {k: v for k, v in after.items() if k not in companions} == {
        k: v for k, v in before.items() if k not in companions
    }
    for name in companions - {"ariadne"}:
        if name in after:
            assert stat.S_IMODE(after[name][0]) == 0o600 and after[name][1] in (0, 32768)


def test_an_older_store_is_read_as_not_ready_and_left_unchanged(home, log):
    log.add("hello")
    path = home / "ariadne" / "tree.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA user_version=2")
    before = snapshot(home)
    with pytest.raises(StoreNotReady):
        explorer.status(ro(home))
    assert snapshot(home) == before


def test_foreign_and_linked_stores_are_refused(home, log):
    log.add("hello")
    path = home / "ariadne" / "tree.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA application_id=7")
    with pytest.raises(StorageRefused):
        explorer.status(ro(home))
    path.unlink()
    target = home / "elsewhere.sqlite3"
    target.write_bytes(b"")
    path.symlink_to(target)
    with pytest.raises(StorageRefused):
        explorer.status(ro(home))


@pytest.mark.parametrize(
    "case",
    ["hardlink", "home_parent", "ariadne_dir", "store_link", "journal_link", "fifo", "newer"],
)
def test_unsafe_storage_is_refused_before_any_read(home, log, tmp_path, case):
    log.add("hello")
    tree = home / "ariadne" / "tree.sqlite3"
    reader = ro(home)
    if case == "hardlink":
        os.link(tree, tmp_path / "other")
    elif case == "home_parent":
        (tmp_path / "via").symlink_to(tmp_path, target_is_directory=True)
        reader = ro(tmp_path / "via" / "home")
    elif case == "ariadne_dir":
        (tmp_path / "h2").mkdir(mode=0o700)
        os.rename(home / "ariadne", tmp_path / "h2" / "ariadne")
        (home / "ariadne").symlink_to(tmp_path / "h2" / "ariadne", target_is_directory=True)
    elif case == "store_link":  # a link to a VALID store: only admission can refuse it
        os.rename(tree, tmp_path / "real.sqlite3")
        tree.symlink_to(tmp_path / "real.sqlite3")
    elif case == "journal_link":
        (tmp_path / "j").write_bytes(b"")
        Path(str(tree) + "-journal").symlink_to(tmp_path / "j")
    elif case == "fifo":
        tree.unlink()
        os.mkfifo(tree, 0o600)
    elif case == "newer":
        with sqlite3.connect(tree) as conn:
            conn.execute("PRAGMA user_version=99")
    with pytest.raises(StorageRefused):
        explorer.status(reader)


def test_a_relative_home_is_refused(home, log, monkeypatch):
    log.add("hello")
    monkeypatch.chdir(home.parent)
    with pytest.raises(StorageRefused):
        explorer.status(ro(Path(home.name)))


def test_the_read_only_store_refuses_writes(home, log):
    log.add("hello")
    with pytest.raises(PermissionError):
        ro(home).put_node(Part(0, 0), "text")


# -- status ------------------------------------------------------------------------------

SHARED = (
    "conversations", "messages", "messages_built", "summaries", "built", "waiting",
    "retrying", "errors", "most_failures", "up_to_date",
)  # fmt: skip


def test_status_matches_the_builders_own_lane_counts(home, log):
    for i in range(3):
        log.add(long(f"I{i}"), session="old-a", origin="import")
    log.add(long("J"), session="old-b", origin="import")
    for i in range(2):
        log.add(long(f"l{i}"), session="live-a")
    log.add("short and verbatim", session="live-a")

    def script(n, messages, kwargs):
        user = messages[1]["content"]
        return RuntimeError("down") if re.search(r"I[0-9]I|JJJ", user) else f"summary {n}"

    b = builder(home, FakeLlm(script), retry_base=3600)
    for done in (False, True):
        if done:
            drain(b)
        expected = b.status()["lanes"]
        got = explorer.status(ro(home))["lanes"]
        for lane in ("live", "import"):
            assert {k: got[lane][k] for k in SHARED} == {k: expected[lane][k] for k in SHARED}
    imported = got["import"]
    assert imported["retrying"] >= 1 and imported["errors"] == {
        "RuntimeError": imported["retrying"]
    }
    assert 3500 < imported["next_retry_in"] <= 3600
    assert got["live"]["next_retry_in"] is None and got["live"]["up_to_date"] is True


def test_a_line_spanning_both_lanes_counts_in_the_lane_of_its_last_message(home, log):
    for i in range(4):
        log.add(long(str(i)), session=f"s{i}", origin="import" if i % 2 == 0 else "live")
    store = TreeStore(home)
    for idx in range(4):
        store.put_node(Part(0, idx), f"leaf {idx}")
    store.put_node(Part(1, 0), "pair")  # positions 0 (import) and 1 (live)
    attempt = store.reserve(Part(1, 1), 1, "o", max_jobs=0, max_total_bytes=0)
    store.mark(Part(1, 1), "uncertain", "Boom", owner="o", attempt=attempt)
    store.reserve(Part(2, 0), 1, "o", max_jobs=0, max_total_bytes=0)
    lanes = explorer.status(ro(home), now=0)["lanes"]
    assert lanes["live"]["built"] == 3 and lanes["live"]["messages_built"] == 2
    assert lanes["import"]["built"] == 2 and lanes["import"]["summaries"] == 2
    assert lanes["live"]["retrying"] == 1 and lanes["live"]["asking"] == 1
    assert lanes["import"]["retrying"] == lanes["import"]["asking"] == 0


def test_status_reads_only_open_jobs_inside_its_frontier(home, log):
    for text in "abcd":
        log.add(long(text))
    store = TreeStore(home)
    for idx in range(4):
        store.reserve(Part(0, idx), 1, "o", max_jobs=0, max_total_bytes=0)
    store.finish(Part(0, 0), "done", owner="o", attempt=1)
    store.mark(Part(0, 1), "refused", None, owner="o", attempt=1)
    store.mark(Part(0, 2), "uncertain", None, owner="o", attempt=1)
    store.mark(Part(0, 3), "uncertain", None, owner="o", attempt=1)
    store.retry([Part(0, 3)])  # armed
    store.reserve(Part(1, 1), 1, "o", max_jobs=0, max_total_bytes=0)  # covers positions 2-3
    assert set(ro(home).open_jobs(4)) == {Part(0, 2), Part(1, 1)}
    assert set(ro(home).open_jobs(3)) == {Part(0, 2)}  # a part past the frontier waits


def test_status_reports_reserved_calls_as_asking_and_counts_calls(home, log):
    log.add(long("a"))
    log.add(long("b"), session="old", origin="import")
    store = TreeStore(home)
    assert store.reserve(Part(0, 1), 100, "owner-x", max_jobs=0, max_total_bytes=0)
    report = explorer.status(ro(home))
    assert report["lanes"]["import"]["asking"] == 1 and report["lanes"]["live"]["asking"] == 0
    assert report["calls"] == {"logical_jobs": 1, "request_bytes": 100}


def test_next_retry_is_the_earliest_and_due_now_without_a_time(home, log):
    for text in ("a", "b", "c"):
        log.add(long(text))
    store = TreeStore(home)
    for idx, at in ((0, 1000.0 + 50), (1, 1000.0 + 20), (2, None)):
        attempt = store.reserve(Part(0, idx), 1, "o", max_jobs=0, max_total_bytes=0)
        store.mark(
            Part(0, idx), "uncertain", "Boom:503", owner="o", attempt=attempt,
            schedule=lambda failures, at=at: at,
        )  # fmt: skip
    live = explorer.status(ro(home), now=1000.0)["lanes"]["live"]
    assert live["retrying"] == 3 and live["errors"] == {"Boom:503": 3}
    assert live["next_retry_in"] == 0 and live["most_failures"] == 1
    store.retry([Part(0, 2)])  # re-armed: no longer retrying
    assert explorer.status(ro(home), now=1000.0)["lanes"]["live"]["next_retry_in"] == 20


def test_status_groups_imports_by_source_and_holds_no_message_text(home):
    from hermes_ariadne.importer import Importer

    imp = Importer(home)
    two = [{"role": "user", "content": SENTINEL}, {"role": "assistant", "content": "ok"}]
    imp.import_batch("a.json#1", two, title=SENTINEL, source={"file": "a.json"})
    imp.import_batch("a.json#2", two, source={"file": "a.json"})
    imp.import_batch("b.json#1", two[:1], source={"file": "b.json"})
    imp.import_batch("loose", two[:1])
    report = explorer.status(ro(home))
    assert report["imports"] == [
        {"source": '{"file":"a.json"}', "conversations": 2, "messages": 4, "messages_built": 0},
        {"source": '{"file":"b.json"}', "conversations": 1, "messages": 1, "messages_built": 0},
        {"source": None, "conversations": 1, "messages": 1, "messages_built": 0},
    ]
    assert report["lanes"]["import"]["conversations"] == 4
    assert SENTINEL not in json.dumps(report)
    assert SENTINEL not in explorer.status_text(report)


def test_status_text_names_progress_and_failures(home, log):
    log.add(long("a"))
    log.add(long("b"))
    store = TreeStore(home)
    attempt = store.reserve(Part(0, 0), 1, "o", max_jobs=0, max_total_bytes=0)
    store.mark(Part(0, 0), "uncertain", "APIError:429", owner="o", attempt=attempt)
    text = explorer.status_text(explorer.status(ro(home), now=0))
    assert "2 messages" in text and "0 of 3 lines built" in text
    assert "Chats: 1 conversations, 0/2 messages" in text and "Imports" not in text
    assert "1 failed and retried in 0s" in text and "APIError:429 x1" in text


# -- browsing ----------------------------------------------------------------------------


def test_roots_are_the_complete_blocks_covering_every_message(home, log):
    for i in range(13):
        log.add(f"m{i}")
    lines = explorer.roots(ro(home))["lines"]
    assert [(line["id"], line["n"]) for line in lines] == [(0, 8), (8, 4), (12, 1)]
    assert explorer.roots(ro(home))["messages"] == 13


def test_lines_carry_their_build_state(home, log):
    for i in range(8):
        log.add(long(str(i)))
    store = TreeStore(home)
    store.put_node(Part(0, 0), "first\nline")
    store.put_node(Part(0, 1), "second")
    store.reserve(Part(0, 2), 1, "o", max_jobs=0, max_total_bytes=0)
    attempt = store.reserve(Part(0, 4), 1, "o", max_jobs=0, max_total_bytes=0)
    store.mark(
        Part(0, 4), "uncertain", "Boom", owner="o", attempt=attempt, schedule=lambda f: 160.0
    )
    attempt = store.reserve(Part(0, 6), 1, "o", max_jobs=0, max_total_bytes=0)
    store.mark(Part(0, 6), "uncertain", None, owner="o", attempt=attempt)
    store.retry([Part(0, 6)])
    attempt = store.reserve(Part(1, 0), 1, "o", max_jobs=0, max_total_bytes=0)
    store.finish(Part(1, 0), "pair", owner="o", attempt=attempt)

    span = {
        "first": DATE, "last": DATE, "imported": 0, "undated": 0,
        "conversations": 1, "titles": [], "sources": [],
    }  # fmt: skip

    def states(position, n):
        return explorer.children(ro(home), position, n, now=100.0)["lines"]

    first, second = states(0, 2)
    assert first == {
        "id": 0, "n": 1, "text": "first line", "state": "built", "called": False, **span
    }  # fmt: skip
    assert second["text"] == "second" and second["called"] is False
    asking, waiting = states(2, 2)
    assert asking["state"] == "asking" and asking["text"] is None
    assert waiting["state"] == "waiting"
    retrying, _ = states(4, 2)
    assert retrying == {
        "id": 4, "n": 1, "text": None, "state": "retrying",
        "failures": 1, "error": "Boom", "retry_in": 60, "retry_at": 160.0, **span,
    }  # fmt: skip
    queued, _ = states(6, 2)
    assert queued["state"] == "queued"
    pair, pending = states(0, 4)
    assert pair == {"id": 0, "n": 2, "text": "pair", "state": "built", "called": True, **span}
    assert pending["state"] == "waiting"


class FinishingStore(ReadOnlyTreeStore):
    """Finishes ``part``'s reserved call right after the first node or job read, as the
    builder can between two reads of one report."""

    def __init__(self, home, part):
        super().__init__(home)
        self.part, self.pending = part, True

    def _finish(self):
        if self.pending:
            self.pending = False
            TreeStore(self.home).finish(self.part, "fresh summary", owner="o", attempt=1)

    def nodes_for(self, parts):
        try:
            return super().nodes_for(parts)
        finally:
            self._finish()

    def jobs_for(self, parts):
        try:
            return super().jobs_for(parts)
        finally:
            self._finish()

    def lane_node_counts(self, count):
        try:
            return super().lane_node_counts(count)
        finally:
            self._finish()

    def open_jobs(self, count):
        try:
            return super().open_jobs(count)
        finally:
            self._finish()


def test_lines_name_their_dates_and_how_many_of_their_messages_are_imported(home, log):
    for i in range(5):
        log.add(f"m{i}", session=f"s{i}", origin="import" if i < 3 else "live")
    with sqlite3.connect(home / "ariadne" / "tree.sqlite3") as conn:
        # log order is not date order: an import keeps its own, older dates
        for i, date in enumerate(["2026-03-02", "2026-01-02", "2026-02-02", "2026-04-02", None]):
            conn.execute("UPDATE log SET date=? WHERE position=?", (date, i))
    (block, single) = explorer.roots(ro(home))["lines"]
    assert (block["first"], block["last"], block["imported"]) == ("2026-01-02", "2026-04-02", 3)
    assert (single["first"], single["last"], single["imported"]) == (None, None, 0)
    left, right = explorer.children(ro(home), 0, 4)["lines"]
    assert (left["imported"], right["imported"]) == (2, 1)
    assert (left["first"], left["last"]) == ("2026-01-02", "2026-03-02")


def test_a_summary_finishing_mid_read_is_never_shown_as_waiting(home, log):
    log.add(long("a"))
    log.add(long("b"))
    TreeStore(home).reserve(Part(0, 0), 1, "o", max_jobs=0, max_total_bytes=0)
    first, _ = explorer.children(FinishingStore(home, Part(0, 0)), 0, 2)["lines"]
    assert first["state"] in ("asking", "built")
    TreeStore(home).reserve(Part(0, 1), 1, "o", max_jobs=0, max_total_bytes=0)
    live = explorer.status(FinishingStore(home, Part(0, 1)))["lanes"]["live"]
    assert live["built"] + live["asking"] >= 2  # in flight or built, never only waiting


def test_children_refuse_messages_lines_off_the_tree_and_unknown_ranges(home, log):
    for i in range(4):
        log.add(f"m{i}")
    store = ro(home)
    for position, n in ((0, 1), (1, 2), (0, 3), (-2, 2), (True, 2)):
        with pytest.raises(ValueError):
            explorer.children(store, position, n)
    with pytest.raises(explorer.NotFound):
        explorer.children(store, 4, 4)
    with pytest.raises(explorer.NotFound):
        explorer.children(store, 0, 8)


def test_children_list_the_legend_of_tags_in_their_text(home, log):
    log.add("hello", session="s1")
    log.add("there", session="s1")
    store = TreeStore(home)
    store.append("s1", [], origin="live", title="Tyres & <tubes>")
    tag = store.tag("s1")
    store.put_node(Part(0, 0), f"{tag} said hello")
    (entry,) = explorer.children(ro(home), 0, 2)["conversations"]
    assert entry == {"tag": tag, "title": "Tyres & <tubes>", "first": DATE, "last": DATE}
    assert explorer.roots(ro(home))["conversations"] == []  # no built line mentions it


# -- messages and search -----------------------------------------------------------------


def test_read_message_pages_the_exact_original(home):
    from hermes_ariadne.importer import Importer

    text = "word " * 50
    Importer(home).import_batch("k", [{"role": "user", "content": text}])
    page = explorer.read_message(ro(home), home, 0, at=0, max_chars=100)
    assert page["content"] == text[:100] and page["has_more"] and page["next_at"] == 100
    assert page["origin"] == "import" and page["role"] == "user" and page["chars"] == len(text)
    rest = explorer.read_message(ro(home), home, 0, at=100, max_chars=1000)
    assert page["content"] + rest["content"] == text and not rest["has_more"]
    with pytest.raises(explorer.NotFound):
        explorer.read_message(ro(home), home, 1, at=0, max_chars=100)


def test_read_message_refuses_restricted_records(home, log):
    log.add("hello")
    log.add("secret " + SENTINEL)
    with sqlite3.connect(home / "ariadne" / "tree.sqlite3") as conn:
        conn.execute("UPDATE log SET restricted=1 WHERE position=1")
    with pytest.raises(RestrictedEvidence):
        explorer.read_message(ro(home), home, 1, at=0, max_chars=100)
    result = explorer.search(
        ro(home), home, SENTINEL, limit=5, cursor=None, scan=100, preview_chars=50
    )
    assert result["results"] == [] and result["restricted_skipped"] == 1


def test_search_from_the_read_only_store_finds_exact_words(home, log):
    log.add("alpha beta")
    log.add("gamma " + SENTINEL)
    result = explorer.search(
        ro(home), home, SENTINEL, limit=5, cursor=None, scan=100, preview_chars=50
    )
    (hit,) = result["results"]
    assert hit["id"] == 1 and SENTINEL in hit["preview"] and not result["truncated"]


def test_search_hits_and_messages_name_their_conversation_and_lane(home, log):
    from hermes_ariadne.importer import Importer

    Importer(home).import_batch(
        "k", [{"role": "user", "content": "trip " + SENTINEL}], title="Trip"
    )
    hit = explorer.search(
        ro(home), home, SENTINEL, limit=5, cursor=None, scan=100, preview_chars=50
    )["results"][0]
    assert (hit["title"], hit["origin"]) == ("Trip", "import")
    page = explorer.read_message(ro(home), home, hit["id"], at=0, max_chars=100)
    assert page["title"] == "Trip"


def test_lines_name_their_conversations_sources_and_undated_messages(home, log):
    from hermes_ariadne.importer import Importer

    imp = Importer(home)
    one, two = {"file": "one.json"}, {"file": "two.json"}
    imp.import_batch(
        "a", [{"role": "user", "content": f"a{i}"} for i in range(3)], title="Alpha", source=one
    )
    imp.import_batch("b", [{"role": "user", "content": "b"}], title="Beta", source=two)
    imp.import_batch("c", [{"role": "user", "content": "c"}], title="Gamma", source=two)
    log.add("live", session="live-1")
    log.add("other", session="live-2")
    log.add("other again", session="live-2")
    (block,) = explorer.roots(ro(home))["lines"]  # 8 messages, one line
    assert block["conversations"] == 5 and block["undated"] == 5  # imports had no timestamps
    # titled conversations, most messages first, ties in log order (Beta before Gamma)
    assert block["titles"] == ["Alpha", "Beta"]
    assert block["sources"] == ['{"file":"one.json"}', '{"file":"two.json"}']
    left, right = explorer.children(ro(home), 0, 8)["lines"]
    assert (left["conversations"], left["undated"], left["titles"]) == (2, 4, ["Alpha", "Beta"])
    assert left["sources"] == ['{"file":"one.json"}', '{"file":"two.json"}']
    assert (right["conversations"], right["undated"]) == (3, 1)
    assert (right["titles"], right["sources"]) == (["Gamma"], ['{"file":"two.json"}'])


def test_lines_without_a_summary_preview_their_first_readable_message(home, log):
    log.add("first <b>words</b>   of the archive " + "x" * 400)
    log.add("second")
    log.add("third")
    log.add("fourth")
    with sqlite3.connect(home / "ariadne" / "tree.sqlite3") as conn:
        conn.execute("UPDATE log SET restricted=1 WHERE position=2")
    TreeStore(home).put_node(Part(0, 1), "built leaf")
    (block,) = explorer.roots(ro(home), home=home)["lines"]
    assert block["preview"]["role"] == "user"
    assert block["preview"]["text"].startswith("first <b>words</b> of the archive x")
    assert len(block["preview"]["text"]) <= explorer.PREVIEW_CHARS
    first, second = explorer.children(ro(home), 0, 2, home=home)["lines"]
    assert first["preview"]["text"].startswith("first") and "preview" not in second
    restricted, fourth = explorer.children(ro(home), 2, 2, home=home)["lines"]
    assert "preview" not in restricted and fourth["preview"]["text"] == "fourth"
    (pair, _) = explorer.children(ro(home), 0, 4, home=home)["lines"]
    assert pair["preview"]["text"].startswith("first")
    assert "preview" not in explorer.roots(ro(home))["lines"][0]  # no archive, no preview
    (skipping,) = [explorer.children(ro(home), 2, 2, home=home)["lines"][0]]
    assert "preview" not in skipping


def test_a_restricted_first_message_is_skipped_in_a_group_preview(home, log):
    for text in ("secret " + SENTINEL, "open text"):
        log.add(text)
    with sqlite3.connect(home / "ariadne" / "tree.sqlite3") as conn:
        conn.execute("UPDATE log SET restricted=1 WHERE position=0")
    (pair,) = explorer.roots(ro(home), home=home)["lines"]
    assert pair["preview"]["text"] == "open text" and SENTINEL not in json.dumps(pair)


def test_messages_link_the_previous_and_next_message_of_their_conversation(home, log):
    log.add("a1", session="a")
    log.add("b1", session="b")
    log.add("a2", session="a")
    log.add("a3", session="a")
    middle = explorer.read_message(ro(home), home, 2, at=0, max_chars=100)
    assert (middle["previous"], middle["next"]) == (0, 3)
    first = explorer.read_message(ro(home), home, 0, at=0, max_chars=100)
    assert (first["previous"], first["next"]) == (None, 2)
    alone = explorer.read_message(ro(home), home, 1, at=0, max_chars=100)
    assert (alone["previous"], alone["next"]) == (None, None)


def test_previous_and_next_skip_restricted_messages(home, log):
    for i in range(3):
        log.add(f"a{i}", session="a")
    with sqlite3.connect(home / "ariadne" / "tree.sqlite3") as conn:
        conn.execute("UPDATE log SET restricted=1 WHERE position=1")
    assert explorer.read_message(ro(home), home, 0, at=0, max_chars=100)["next"] == 2
    assert explorer.read_message(ro(home), home, 2, at=0, max_chars=100)["previous"] == 0


def test_line_dates_compare_instants_not_text(home, log):
    """Imports keep their own UTC offsets: the range is chosen by instant, shown as stored."""
    dates = ["2026-01-01T00:30:00+02:00", "2025-12-31T23:00:00Z", "2026-01-01T00:00:00Z", None]
    for i in range(4):
        log.add(f"m{i}")
    with sqlite3.connect(home / "ariadne" / "tree.sqlite3") as conn:
        for position, date in enumerate(dates):
            conn.execute("UPDATE log SET date=? WHERE position=?", (date, position))
    (line,) = explorer.roots(ro(home))["lines"]
    assert (line["first"], line["last"]) == ("2026-01-01T00:30:00+02:00", "2026-01-01T00:00:00Z")
    assert line["undated"] == 1


def test_retries_carry_their_time_as_well_as_the_wait(home, log):
    for i in range(2):
        log.add(long(str(i)))
    store = TreeStore(home)
    attempt = store.reserve(Part(0, 0), 1, "o", max_jobs=0, max_total_bytes=0)
    store.mark(Part(0, 0), "uncertain", "E", owner="o", attempt=attempt, schedule=lambda f: 1000.0)
    lane = explorer.status(ro(home), now=400.0)["lanes"]["live"]
    assert (lane["next_retry_in"], lane["next_retry_at"]) == (600, 1000.0)
    overdue = explorer.status(ro(home), now=5000.0)["lanes"]["live"]
    assert (overdue["next_retry_in"], overdue["next_retry_at"]) == (0, 1000.0)
    (line, _) = explorer.children(ro(home), 0, 2, now=400.0)["lines"]
    assert (line["retry_in"], line["retry_at"]) == (600, 1000.0)
