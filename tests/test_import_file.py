"""#91: file-based JSONL import with dry run, filters and chronological order."""

import hashlib
import json
import os
import sqlite3
import stat

import pytest

if not os.environ.get("HERMES_SOURCE"):
    pytest.skip("HERMES_SOURCE required", allow_module_level=True)

from hermes_ariadne import import_file as jf  # noqa: E402
from hermes_ariadne.conversations import ArchiveReader  # noqa: E402
from hermes_ariadne.importer import MAX_MESSAGE_BYTES, Importer, conversation_id  # noqa: E402
from hermes_ariadne.memory_provider import AriadneMemoryProvider  # noqa: E402
from hermes_ariadne.tree_store import TreeStore  # noqa: E402

SECRET = "SENTINEL-do-not-leak"


@pytest.fixture
def home(tmp_path):
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    return home


def conv(key, n=2, *, start=None, step_minutes=1, title=None, **extra):
    messages = []
    for i in range(n):
        message = {"role": "user" if i % 2 == 0 else "assistant", "content": f"{key} message {i}"}
        if start is not None:
            message["timestamp"] = f"{start}T10:{i * step_minutes:02d}:00Z"  # under an hour
        messages.append(message)
    line = {"key": key, "messages": messages}
    if title is not None:
        line["title"] = title
    line.update(extra)
    return line


def write(tmp_path, lines, name="export.jsonl"):
    path = tmp_path / name
    with open(path, "w", encoding="utf-8") as handle:
        for line in lines:
            handle.write(line if isinstance(line, str) else json.dumps(line, ensure_ascii=False))
            handle.write("\n")
    return path


def run(home, path, **kwargs):
    kwargs.setdefault("dry_run", False)
    return jf.import_file(home, str(path), **kwargs)


def session_order(home):
    return [s for s in TreeStore(home).sessions()]


def snapshot(home):
    """Name, mode, size, mtime and digest of everything under the home."""
    found = {}
    for root, dirs, files in os.walk(home):
        for name in dirs + files:
            path = os.path.join(root, name)
            info = os.lstat(path)
            digest = None
            if stat.S_ISREG(info.st_mode):
                with open(path, "rb") as handle:
                    digest = hashlib.sha256(handle.read()).hexdigest()
            found[path] = (info.st_mode, info.st_size, info.st_mtime_ns, digest)
    return found


# -- chronological order ---------------------------------------------------------------


def test_conversations_are_appended_oldest_first_whatever_the_file_order(home, tmp_path):
    lines = [
        conv("no-dates"),
        conv("newest", start="2025-03-03"),
        conv("oldest", start="2025-03-01"),
        conv("middle", start="2025-03-02"),
        conv("no-dates-2"),
    ]
    result = run(home, write(tmp_path, lines))
    assert result["conversations"]["imported"] == 5
    expected = ["oldest", "middle", "newest", "no-dates", "no-dates-2"]
    assert session_order(home) == [conversation_id(k) for k in expected]
    store = TreeStore(home)
    positions = [(e.session_id, e.message_uid) for e in store.entries(0, store.count())]
    assert [p[0] for p in positions] == [conversation_id(k) for k in expected for _ in range(2)]


@pytest.fixture
def tokyo(monkeypatch):
    """A local time zone far from UTC, so a naive time read as local would reorder."""
    import time

    monkeypatch.setenv("TZ", "Asia/Tokyo")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_order_uses_the_earliest_valid_timestamp_in_utc_with_stable_ties(home, tmp_path, tokyo):
    late_first = conv("late-first", n=2)
    late_first["messages"][0]["timestamp"] = "2025-03-01T12:00:00Z"
    late_first["messages"][1]["timestamp"] = "2025-03-01T07:00:00Z"  # earliest is not first
    offset = conv("offset", n=1)
    offset["messages"][0]["timestamp"] = "2025-03-01T09:00:00+02:00"  # 07:00Z, ties late-first
    precise = conv("precise", n=1)  # valid ISO, longer than 64 characters
    precise["messages"][0]["timestamp"] = "2025-03-01T07:30:00." + "0" * 60 + "+00:00"
    naive = conv("naive", n=1)
    naive["messages"][0]["timestamp"] = "2025-03-01T08:00:00"  # read as UTC
    garbage = conv("garbage", n=1)
    garbage["messages"][0]["timestamp"] = "yesterday"  # kept verbatim, not a date
    date_only = conv("date-only", n=1)
    date_only["messages"][0]["timestamp"] = "2025-03-01"  # midnight
    lines = [garbage, naive, late_first, offset, date_only, precise]
    run(home, write(tmp_path, lines))
    expected = ["date-only", "late-first", "offset", "precise", "naive", "garbage"]
    assert session_order(home) == [conversation_id(k) for k in expected]
    page = ArchiveReader(home).page(conversation_id("garbage"))
    assert page["messages"][0]["content"] == "garbage message 0"


# -- dry run -----------------------------------------------------------------------------


def test_dry_run_on_a_fresh_home_creates_nothing(home, tmp_path):
    path = write(tmp_path, [conv("a", start="2025-01-01"), conv("b", n=3)])
    before = snapshot(home)
    report = run(home, path, dry_run=True)
    assert snapshot(home) == before
    assert report["dry_run"] is True
    assert report["conversations"]["selected"] == 2
    assert report["messages"] == {"selected": 5, "already_archived": 0, "new": 5}
    assert "imported" not in report["conversations"]


def test_dry_run_writes_nothing_to_existing_stores(home, tmp_path):
    run(home, write(tmp_path, [conv("old", start="2024-01-01")], "old.jsonl"))
    (home / "ariadne" / ".tree.lock").unlink()  # not even a lock file is created
    path = write(tmp_path, [conv("old", start="2024-01-01"), conv("new", n=7)])
    before = snapshot(home)
    report = run(home, path, dry_run=True)
    assert snapshot(home) == before
    assert report["conversations"]["already_archived"] == 1
    assert report["messages"] == {"selected": 9, "already_archived": 2, "new": 7}


def test_dry_run_does_not_upgrade_an_older_tree_store(home, tmp_path):
    run(home, write(tmp_path, [conv("old", start="2024-01-01")], "old.jsonl"))
    with sqlite3.connect(home / "ariadne" / "tree.sqlite3") as conn:
        conn.execute("PRAGMA user_version=2")  # v2 -> v3 only adds jobs columns again
    before = snapshot(home)
    report = run(
        home, write(tmp_path, [conv("old", start="2024-01-01"), conv("new")]), dry_run=True
    )
    assert snapshot(home) == before
    assert report["messages"] == {"selected": 4, "already_archived": 2, "new": 2}
    assert report["estimate"]["leaves"] == 2


def test_a_partly_archived_conversation_is_not_already_archived(home, tmp_path):
    run(home, write(tmp_path, [conv("a", n=2)], "first.jsonl"))
    report = run(home, write(tmp_path, [conv("a", n=3)]), dry_run=True)
    assert report["conversations"]["already_archived"] == 0
    assert report["messages"] == {"selected": 3, "already_archived": 2, "new": 1}
    done = run(home, write(tmp_path, [conv("a", n=3)]))
    assert done["conversations"]["imported"] == 1
    assert run(home, write(tmp_path, [conv("a", n=3)]))["conversations"]["imported"] == 0


def test_dry_run_report_matches_what_the_import_then_does(home, tmp_path):
    TreeStore(home).prepare()
    # Some already-logged history so the estimate's internal calls depend on it.
    Importer(home).import_batch("earlier", [{"role": "user", "content": "x"}] * 1)
    long = conv("long", n=4, start="2025-02-01")
    long["messages"][1]["content"] = "long answer " * 200  # a leaf call
    lines = [long, conv("short", n=3, start="2025-01-15"), conv("undated", n=2)]
    path = write(tmp_path, lines)
    plan = run(home, path, dry_run=True)
    assert plan["dates"] == {"earliest": "2025-01-15T10:00:00Z", "latest": "2025-02-01T10:03:00Z"}
    assert plan["estimate"]["leaf_calls"] == 1 and plan["estimate"]["leaves"] == 9
    done = run(home, path)
    assert done["estimate"] == plan["estimate"]
    assert done["messages"] == plan["messages"] and done["dates"] == plan["dates"]
    assert done["archived"] == 9 and done["appended"] == 9
    assert TreeStore(home).count() == 10


def test_estimate_follows_lengthened_conversation_tags(home, tmp_path):
    """A tag collision lengthens the stored tag, which the leaf sizes include."""
    taken = hashlib.sha256(conversation_id("x").encode()).hexdigest()[:8]
    TreeStore(home).prepare()
    with sqlite3.connect(home / "ariadne" / "tree.sqlite3") as conn:
        conn.execute("INSERT INTO sessions VALUES('other', ?, NULL, NULL, 'live', 0, 0)", (taken,))
    long = "long answer " * 200
    first = conv("x", n=2)
    first["messages"][1]["content"] = long
    path = write(tmp_path, [first], "one.jsonl")
    plan = run(home, path, dry_run=True)
    assert run(home, path)["estimate"] == plan["estimate"]
    assert len(TreeStore(home).sessions()[conversation_id("x")].tag) == 12
    more = conv("x", n=4)
    more["messages"][:2] = first["messages"]
    more["messages"][3]["content"] = long + "more"
    path = write(tmp_path, [more], "two.jsonl")
    plan = run(home, path, dry_run=True)
    assert plan["estimate"]["leaves"] == 2 and plan["estimate"]["leaf_calls"] == 1
    assert run(home, path)["estimate"] == plan["estimate"]


# -- filters -----------------------------------------------------------------------------


def _filter_lines():
    mar_end = conv("mar-end", n=4, start="2025-03-31")
    mar_end["messages"][0]["timestamp"] = "2025-03-31T00:00:00Z"  # exactly a day's start
    mar_end["messages"][3]["timestamp"] = "2025-03-31T23:59:59Z"
    return [
        conv("jan", n=4, start="2025-01-10"),
        conv("feb", n=1, start="2025-02-10"),
        conv("mar", n=4, start="2025-03-10"),
        mar_end,
        conv("undated", n=4),
    ]


@pytest.mark.parametrize(
    "filters, kept",
    [
        ({"since": "2025-02-01"}, ["feb", "mar", "mar-end"]),
        ({"until": "2025-03-10"}, ["jan", "feb", "mar"]),  # a date-only until is the whole day
        ({"until": "2025-03-10T09:59:59Z"}, ["jan", "feb"]),
        ({"since": "2025-02-01", "until": "2025-03-30"}, ["feb", "mar"]),
        ({"min_messages": 2}, ["jan", "mar", "mar-end", "undated"]),
        ({"keys": ["undated", "feb", "missing"]}, ["feb", "undated"]),
        ({"since": "2025-01-01T00:00:00+00:00", "min_messages": 4}, ["jan", "mar", "mar-end"]),
        ({"until": "20250310"}, ["jan", "feb", "mar"]),  # compact dates cover the day too
        ({"until": "2025-03-30"}, ["jan", "feb", "mar"]),  # the next day's start is out
        ({"since": "2025-03-31T10:00:30Z"}, []),  # the EARLIEST timestamp is compared
    ],
)
def test_filters_select_the_same_conversations_in_dry_run_and_import(home, tmp_path, filters, kept):
    path = write(tmp_path, _filter_lines())
    plan = run(home, path, dry_run=True, **filters)
    assert plan["conversations"]["selected"] == len(kept)
    done = run(home, path, **filters)
    assert done["conversations"]["selected"] == len(kept)
    assert done["conversations"]["filtered"] == plan["conversations"]["filtered"]
    assert set(session_order(home)) == {conversation_id(k) for k in kept}


def test_filter_report_counts_each_reason(home, tmp_path):
    path = write(tmp_path, _filter_lines())
    report = run(home, path, dry_run=True, since="2025-02-01", min_messages=2)
    assert report["conversations"]["filtered"] == {"since": 1, "no_timestamp": 1, "min_messages": 1}


@pytest.mark.parametrize(
    "filters",
    [
        {"since": "last week"},
        {"until": 2025},
        {"min_messages": 0},
        {"min_messages": True},
        {"keys": "a"},
        {"keys": [1]},
    ],
)
def test_invalid_filters_are_refused(home, tmp_path, filters):
    with pytest.raises(ValueError):
        run(home, write(tmp_path, [conv("a")]), dry_run=True, **filters)


# -- idempotency -------------------------------------------------------------------------


def _archive_counts(home):
    with sqlite3.connect(home / "ariadne" / "events.sqlite3") as conn:
        return tuple(
            conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            for t in ("events", "observations")
        )


def test_reimporting_the_same_file_adds_nothing(home, tmp_path):
    path = write(tmp_path, [conv("a", n=3, start="2025-01-01"), conv("b", n=600)])
    first = run(home, path)
    assert first["archived"] == 603 and first["appended"] == 603
    counts, log = _archive_counts(home), TreeStore(home).count()
    again = run(home, path)
    assert again["archived"] == 0 and again["appended"] == 0
    assert again["estimate"]["calls"] == 0
    assert _archive_counts(home) == counts and TreeStore(home).count() == log
    assert run(home, path, dry_run=True)["messages"]["new"] == 0


def test_file_import_uses_the_inline_identities(home, tmp_path):
    line = conv("export.json#c1", n=3, title="Trip", source={"file": "export.json"})
    run(home, write(tmp_path, [line]))
    inline = Importer(home).import_batch("export.json#c1", line["messages"])
    assert inline["archived"] == 0 and inline["already_present"] == 3
    assert inline["tree"]["appended"] == 0
    session = TreeStore(home).sessions()[conversation_id("export.json#c1")]
    assert session.origin == "import" and session.title == "Trip"


# -- data-use restrictions ---------------------------------------------------------------


@pytest.mark.parametrize(
    "where, restriction",
    [
        ("message", {"data_use": ["no_training"]}),
        ("message", {"display_metadata": json.dumps({"data_use": ["no_training"]})}),
        ("message", {"display_metadata": {"withheld_prompt": SECRET}}),
        ("conversation", {"data_use": ["no_training"]}),
        ("conversation", {"withheld_prompt": SECRET}),
    ],
)
def test_restricted_conversations_are_refused_and_reported_without_text(
    home, tmp_path, where, restriction
):
    restricted = conv("restricted", n=2, start="2025-01-02")
    restricted["messages"][1]["content"] = SECRET
    if where == "message":
        restricted["messages"][0].update(restriction)
    else:
        restricted.update(restriction)
    path = write(tmp_path, [conv("fine", start="2025-01-01"), restricted])
    for dry_run in (True, False):
        report = run(home, path, dry_run=dry_run)
        assert report["conversations"]["restricted"] == 1
        assert report["skipped"] == [
            {"line": 2, "id": conversation_id("restricted"), "reason": "restricted"}
        ]
        assert SECRET not in json.dumps(report)
    assert session_order(home) == [conversation_id("fine")]
    assert ArchiveReader(home).page(conversation_id("restricted"))["messages"] == []


def test_empty_data_use_is_admitted_like_the_inline_import(home, tmp_path):
    line = conv("ok", data_use=[])
    line["messages"][0]["data_use"] = []
    report = run(home, write(tmp_path, [line]))
    assert report["conversations"]["imported"] == 1 and report["archived"] == 2


# -- invalid files -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad, code",
    [
        ("{not json", "not_json"),
        ('{"key": "a", "key": "b", "messages": []}', "not_json"),
        ("[1, 2]", "not_object"),
        (json.dumps({**conv("x"), "colour": "red"}), "unknown_field"),
        (json.dumps({"key": "", "messages": conv("x")["messages"]}), "invalid_key"),
        (json.dumps(conv("good")), "duplicate_key"),
        (json.dumps({"key": "x", "messages": []}), "invalid_messages"),
        (json.dumps({"key": "x"}), "invalid_messages"),
        (json.dumps({"key": "x", "messages": [{"role": "robot", "content": "x"}]}), "invalid_message"),
        (json.dumps({"key": "x", "messages": [{"role": "user", "content": ["x"]}]}), "invalid_message"),
        (json.dumps({"key": "x", "messages": [{"role": "user", "content": "x", "text": "y"}]}),
         "invalid_message"),
        (json.dumps({"key": "x", "messages": [{"role": "user", "content": "x", "timestamp": 5}]}),
         "invalid_message"),
        (json.dumps({"key": "x", "messages": [{"role": "user", "content": "x" * (MAX_MESSAGE_BYTES + 1)}]}),
         "message_too_large"),
        (json.dumps({**conv("x"), "title": 5}), "invalid_title"),
        (json.dumps({**conv("x"), "source": "export.json"}), "invalid_source"),
        (json.dumps({**conv("x"), "title": "t\udc80"}), "invalid_title"),
    ],
)  # fmt: skip
def test_an_invalid_line_refuses_the_whole_file_in_both_modes(home, tmp_path, bad, code):
    path = write(tmp_path, [conv("good"), "", bad])
    for dry_run in (True, False):
        with pytest.raises(jf.InvalidImportFile) as caught:
            run(home, path, dry_run=dry_run)
        assert caught.value.errors == [{"line": 3, "error": code}]
        assert caught.value.count == 1
    assert not (home / "ariadne").exists()


def test_a_byte_order_mark_is_accepted(home, tmp_path):
    path = tmp_path / "bom.jsonl"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps(conv("a")).encode() + b"\n")
    assert run(home, path)["archived"] == 2


def test_invalid_utf8_is_not_json(home, tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_bytes(json.dumps(conv("a")).encode() + b"\n" + b'{"key": "\xff"}\n')
    with pytest.raises(jf.InvalidImportFile) as caught:
        run(home, path, dry_run=True)
    assert caught.value.errors == [{"line": 2, "error": "not_json"}]


def test_errors_are_capped_and_counted(home, tmp_path):
    path = write(tmp_path, ["nope"] * (jf.MAX_REPORTED + 5))
    with pytest.raises(jf.InvalidImportFile) as caught:
        run(home, path, dry_run=True)
    assert len(caught.value.errors) == jf.MAX_REPORTED and caught.value.count == jf.MAX_REPORTED + 5


def test_a_line_over_the_limit_is_refused(home, tmp_path, monkeypatch):
    monkeypatch.setattr(jf, "MAX_LINE_BYTES", 200)
    path = write(tmp_path, [conv("a"), conv("b", n=20)])
    with pytest.raises(jf.InvalidImportFile) as caught:
        run(home, path, dry_run=True)
    assert caught.value.errors == [{"line": 2, "error": "line_too_large"}]


def test_a_file_changed_after_planning_stops_the_import(home, tmp_path, monkeypatch):
    path = write(tmp_path, [conv("a", start="2025-01-01"), conv("b", start="2025-01-02")])
    real_plan = jf._plan

    def plan_then_edit(*args, **kwargs):
        planned = real_plan(*args, **kwargs)
        text = path.read_text().replace("b message 1", "B MESSAGE 1")
        path.write_text(text)
        return planned

    monkeypatch.setattr(jf, "_plan", plan_then_edit)
    with pytest.raises(jf.FileChanged) as caught:
        run(home, path)
    assert caught.value.imported == 1
    assert session_order(home) == [conversation_id("a")]


def test_a_failed_tree_append_stops_so_a_retry_keeps_the_order(home, tmp_path, monkeypatch):
    lines = [conv("new", start="2025-01-03"), conv("old", start="2025-01-01")]
    path = write(tmp_path, lines)
    real, calls = Importer.append_to_tree, []

    def flaky(self, conv_id, rows, **kwargs):
        calls.append(conv_id)
        if len(calls) == 1:
            raise OSError("transient")
        return real(self, conv_id, rows, **kwargs)

    monkeypatch.setattr(Importer, "append_to_tree", flaky)
    first = run(home, path)
    assert first["tree_errors"] == 1 and first["conversations"]["imported"] == 1
    assert calls == [conversation_id("old")] and TreeStore(home).count() == 0
    again = run(home, path)
    assert again["appended"] == 4 and "tree_errors" not in again
    assert session_order(home) == [conversation_id("old"), conversation_id("new")]


# -- the file itself ---------------------------------------------------------------------


def test_relative_paths_symlinks_and_special_files_are_refused(home, tmp_path, monkeypatch):
    real = write(tmp_path, [conv("a")])
    monkeypatch.chdir(tmp_path)  # the relative name exists here
    link = tmp_path / "link.jsonl"
    link.symlink_to(real)
    fifo = tmp_path / "fifo.jsonl"
    os.mkfifo(fifo)
    for path in ("export.jsonl", str(link), str(tmp_path), str(fifo), str(tmp_path / "gone")):
        with pytest.raises(jf.FileRefused):
            jf.import_file(home, path, dry_run=False)
    assert not (home / "ariadne").exists()


def test_a_file_over_the_size_limit_is_refused(home, tmp_path, monkeypatch):
    monkeypatch.setattr(jf, "MAX_FILE_BYTES", 100)
    with pytest.raises(jf.FileRefused):
        run(home, write(tmp_path, [conv("a", n=5)]), dry_run=True)


# -- larger files ------------------------------------------------------------------------


def test_many_conversations_with_long_ones_keep_exact_order_and_content(home, tmp_path):
    lines = []
    for i in range(120):
        day = 1 + (i * 37) % 28
        lines.append(conv(f"c{i:03d}", n=1 + i % 9, start=f"2024-{1 + i % 12:02d}-{day:02d}"))
    big = conv("big", n=1300, start="2023-12-31", step_minutes=0)  # more than two batches
    for index in range(700, 740):  # 2.4 MB within 40 messages: batches count bytes too
        big["messages"][index]["content"] = "é" * 30000
    lines.insert(60, big)
    path = write(tmp_path, lines)
    plan = run(home, path, dry_run=True)
    done = run(home, path)
    total = sum(len(line["messages"]) for line in lines)
    assert done["messages"]["selected"] == total == plan["messages"]["new"]
    assert done["archived"] == total and TreeStore(home).count() == total
    assert done["estimate"] == plan["estimate"]
    assert session_order(home)[0] == conversation_id("big")
    reader = ArchiveReader(home)
    page = reader.page(conversation_id("big"), offset=695, limit=10)
    for message in page["messages"]:
        original = big["messages"][message["position"]]["content"]
        text, offset = "", 0
        while True:
            found = reader.event(conversation_id("big"), message["event_id"], char_offset=offset)
            text += found["content"]
            offset += len(found["content"])
            if not found["has_more"]:
                break
        assert text == original
    assert [m["position"] for m in page["messages"]] == list(range(695, 705))


# -- the tool ----------------------------------------------------------------------------


def test_provider_tool_dry_run_does_not_kick_and_import_does(home, tmp_path, monkeypatch):
    import hermes_ariadne.tree_engine as te

    kicks = []
    monkeypatch.setattr(te, "kick_home", lambda h: kicks.append(h))
    provider = AriadneMemoryProvider()
    provider.initialize("s", hermes_home=str(home))
    assert "ariadne_import_file" in [s["name"] for s in provider.get_tool_schemas()]
    path = str(write(tmp_path, [conv("a", start="2025-01-01")]))

    def call(**args):
        return json.loads(provider.handle_tool_call("ariadne_import_file", args))

    plan = call(path=path, dry_run=True)
    assert plan["ok"] and plan["dry_run"] and plan["estimate"]["leaves"] == 2
    assert kicks == [] and not (home / "ariadne").exists()
    done = call(path=path, dry_run=False)
    assert done["ok"] and done["appended"] == 2 and kicks == [str(home)]
    assert call(path=path, dry_run=False)["appended"] == 0 and len(kicks) == 1
    assert call(path="relative.jsonl", dry_run=True) == {"ok": False, "error": "file_refused"}
    assert call(path=path) == {"ok": False, "error": "invalid_argument"}  # dry_run is required
    assert call(path=path, dry_run=True, min_messages=0) == {
        "ok": False,
        "error": "invalid_argument",
    }
    bad = str(write(tmp_path, [conv("x"), "{"], "bad.jsonl"))
    assert call(path=bad, dry_run=True) == {
        "ok": False,
        "error": "invalid_file",
        "lines": [{"line": 2, "error": "not_json"}],
        "line_errors": 1,
    }
