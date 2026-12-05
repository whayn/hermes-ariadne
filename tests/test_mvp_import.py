"""Phase 4: agent-driven import into the exact archive + conversation index."""

import json
import os
import stat

import pytest

if not os.environ.get("HERMES_SOURCE"):
    pytest.skip("HERMES_SOURCE required", allow_module_level=True)

from hermes_ariadne.conversations import ArchiveReader  # noqa: E402
from hermes_ariadne.importer import MAX_MESSAGE_BYTES, Importer, conversation_id  # noqa: E402
from hermes_ariadne.memory_provider import AriadneMemoryProvider  # noqa: E402
from hermes_ariadne.notes import NoteStore, StorageRefused  # noqa: E402


@pytest.fixture
def home(tmp_path):
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    return home


def _chat(n, start=0):
    return [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"message {i}"}
        for i in range(start, start + n)
    ]


def test_batches_are_ordered_idempotent_and_private(home):
    importer = Importer(home)
    first = importer.import_batch(
        "export.json#c1",
        _chat(3),
        title="Trip",
        summary="Planned a trip.",
        source={"file": "export.json"},
    )
    assert first["id"] == conversation_id("export.json#c1") and first["id"].startswith("import-")
    assert first == {**first, "archived": 3, "already_present": 0, "next_offset": 3}
    second = importer.import_batch("export.json#c1", _chat(2, 3), offset=3)
    again = importer.import_batch("export.json#c1", _chat(3))
    assert second["archived"] == 2 and again["archived"] == 0 and again["already_present"] == 3
    page = ArchiveReader(home).page(first["id"], limit=50)
    assert [m["content"] for m in page["messages"]] == [f"message {i}" for i in range(5)]
    for path in (home / "ariadne", home / "ariadne" / "events.sqlite3"):
        assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0
    row = NoteStore(home).get_conversation(first["id"])
    assert row["origin"] == "import" and row["title"] == "Trip"
    assert row["summary"] == "Planned a trip." and row["preview"] == "message 0"
    assert row["source"] == {"file": "export.json"}


def test_reimport_with_edited_text_adds_a_version_not_an_overwrite(home):
    importer = Importer(home)
    conv = importer.import_batch("k", [{"role": "user", "content": "v1"}])["id"]
    importer.import_batch("k", [{"role": "user", "content": "v2"}])
    contents = [m["content"] for m in ArchiveReader(home).page(conv)["messages"]]
    uids = {m["message_uid"] for m in ArchiveReader(home).page(conv)["messages"]}
    assert sorted(contents) == ["v1", "v2"] and len(uids) == 1


@pytest.mark.parametrize(
    "messages",
    [
        [],
        [{"role": "robot", "content": "x"}],
        [{"role": "user", "content": {"parts": ["x"]}}],
        [{"role": "user", "content": "x" * (MAX_MESSAGE_BYTES + 1)}],
        [{"role": "user", "content": "x", "timestamp": 5}],
        "not a list",
    ],
)
def test_rejects_invalid_batches_without_writing(home, messages):
    with pytest.raises(ValueError):
        Importer(home).import_batch("k", messages)
    assert not (home / "ariadne" / "events.sqlite3").exists()


@pytest.mark.parametrize("key", ["", "   ", "x" * 501, None])
def test_rejects_bad_keys(home, key):
    with pytest.raises(ValueError):
        Importer(home).import_batch(key, _chat(1))


def test_provider_import_then_new_chat_sees_and_reads_it(home):
    provider = AriadneMemoryProvider()
    provider.initialize("importing-chat", hermes_home=str(home))
    assert "ariadne_import" in [s["name"] for s in provider.get_tool_schemas()]
    result = json.loads(
        provider.handle_tool_call(
            "ariadne_import",
            {
                "key": "chatgpt.json#abc",
                "title": "E-bike tyres",
                "summary": "Discussed tyre sizes for a Nakamura e-bike.",
                "messages": [
                    {"role": "user", "content": "What tyres for my Nakamura?", "timestamp": "2024"},
                    {"role": "assistant", "content": "27.5x2.10"},
                ],
            },
        )
    )
    assert result["ok"] and result["archived"] == 2
    assert result["tree"]["appended"] == 2 and result["tree"]["estimate"]["calls"] == 1
    note = json.loads(
        provider.handle_tool_call(
            "ariadne_notes",
            {
                "action": "add",
                "text": "User rides a Nakamura e-bike",
                "source": {"kind": "import", "conversation": result["id"]},
            },
        )
    )
    assert note["ok"]
    bad = json.loads(provider.handle_tool_call("ariadne_import", {"key": "k", "messages": []}))
    assert bad == {"ok": False, "error": "invalid_messages", "limit": 500}

    fresh = AriadneMemoryProvider()
    fresh.initialize("later", hermes_home=str(home))
    recall = fresh.prefetch("tell me about my e-bike tyres", session_id="later")
    # #54: the conversation is in the memory tree, not in the provider's recall.
    assert f"[{result['id']}]" not in recall and "User rides a Nakamura e-bike" in recall
    read = json.loads(
        fresh.handle_tool_call("ariadne_conversations", {"action": "read", "id": result["id"]})
    )
    assert [m["content"] for m in read["messages"]] == ["What tyres for my Nakamura?", "27.5x2.10"]


def test_skill_is_registered_and_bundled():
    from test_mvp_plugin import FullContext, load_root

    class SkillContext(FullContext):
        def __init__(self):
            super().__init__()
            self.skills = []

        def register_skill(self, name, path, description=""):
            self.skills.append((name, path))

    ctx = SkillContext()
    load_root("_ariadne_root_skill").register(ctx)
    ((name, path),) = ctx.skills
    assert name == "import" and path.is_file()
    text = path.read_text()
    assert text.startswith("---\nname: import\n") and "ariadne_import" in text


def test_hermes_profile_home_0755_is_accepted(tmp_path):
    # `hermes profile create` makes 0755 homes; Ariadne's own files stay private.
    home = tmp_path / "shared-home"
    home.mkdir()
    os.chmod(home, 0o755)
    provider = AriadneMemoryProvider()
    provider.initialize("s", hermes_home=str(home))
    batch = {"key": "k", "messages": [{"role": "user", "content": "hi"}]}
    assert json.loads(provider.handle_tool_call("ariadne_import", batch))["ok"]
    assert stat.S_IMODE((home / "ariadne" / "events.sqlite3").stat().st_mode) == 0o600


def test_symlinked_storage_reports_storage_refused_not_bad_argument(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o700)
    (home / "ariadne").symlink_to(elsewhere)
    provider = AriadneMemoryProvider()
    provider.initialize("s", hermes_home=str(home))
    batch = {"key": "k", "messages": [{"role": "user", "content": "hi"}]}
    assert json.loads(provider.handle_tool_call("ariadne_import", batch)) == {
        "ok": False,
        "error": "storage_refused",
    }
    assert list(elsewhere.iterdir()) == []


def test_store_from_v2_gains_source_column(home):
    import sqlite3

    import hermes_ariadne.notes as notes

    (home / "ariadne").mkdir(mode=0o700)
    path = home / "ariadne" / "notes.sqlite3"
    conn = sqlite3.connect(path)
    for sql in (*notes.SCHEMA[:3], *notes.MIGRATIONS[1]):
        conn.execute(sql)
    conn.execute(f"PRAGMA application_id={notes.APPLICATION_ID}")
    conn.execute("PRAGMA user_version=2")
    conn.execute("INSERT INTO conversations VALUES('old','t','p','s','live',1,1)")
    conn.commit()
    conn.close()
    os.chmod(path, 0o600)
    store = NoteStore(home)
    assert store.get_conversation("old")["source"] is None
    store.upsert_conversation("imp", origin="import", source={"file": "x"})
    assert store.get_conversation("imp")["source"] == {"file": "x"}


@pytest.mark.parametrize(
    "extra",
    [
        {"source": {"file": "x" * 3000}},
        {"source": "not a mapping"},
        {"title": 5},
        {"summary": ["x"]},
    ],
)
def test_invalid_metadata_rejects_before_archiving(home, extra):
    with pytest.raises((ValueError, TypeError)):
        Importer(home).import_batch("k", _chat(2), **extra)
    reader = ArchiveReader(home)
    assert reader.page(conversation_id("k"))["messages"] == []


def test_refused_note_store_rejects_before_archiving(home):
    (home / "ariadne").mkdir(mode=0o700)
    (home / "ariadne" / "notes.sqlite3").symlink_to(home / "elsewhere")
    with pytest.raises(StorageRefused):
        Importer(home).import_batch("k", _chat(2))
    assert not (home / "ariadne" / "events.sqlite3").exists()


@pytest.mark.parametrize("pragma", ["application_id=1234", "user_version=99"])
def test_foreign_note_database_rejects_before_archiving(home, pragma):
    import sqlite3

    NoteStore(home).add("x")
    path = home / "ariadne" / "notes.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.execute(f"PRAGMA {pragma}")
    with pytest.raises(StorageRefused):
        Importer(home).import_batch("k", _chat(2))
    assert not (home / "ariadne" / "events.sqlite3").exists()


@pytest.mark.parametrize(
    "restriction",
    [
        {"data_use": ["no_training"]},
        {"display_metadata": json.dumps({"data_use": ["no_training"]})},
        {"display_metadata": json.dumps({"withheld_prompt": "secret"})},
    ],
)
def test_restricted_messages_are_refused_not_stripped(home, restriction):
    from hermes_ariadne.conversations import RestrictedEvidence

    batch = _chat(2)
    batch[0] = {**batch[0], **restriction}
    with pytest.raises(RestrictedEvidence):
        Importer(home).import_batch("k", batch)
    assert not (home / "ariadne" / "events.sqlite3").exists()
    provider = AriadneMemoryProvider()
    provider.initialize("s", hermes_home=str(home))
    out = provider.handle_tool_call("ariadne_import", {"key": "k", "messages": batch})
    assert json.loads(out) == {"ok": False, "error": "restricted", "index": 0}


def test_import_guidance_no_longer_asks_for_an_agent_summary():
    """#93: the summary is only stored in the legacy index, which nothing reads."""
    from pathlib import Path

    from hermes_ariadne.memory_provider import AriadneMemoryProvider

    schemas = {s["name"]: s for s in AriadneMemoryProvider().get_tool_schemas()}
    tool = schemas["ariadne_import"]
    assert "summary" not in tool["description"].lower().replace("summary model", "")
    assert "summary" not in tool["parameters"]["properties"]
    skill = Path(__file__).resolve().parents[1] / "src/hermes_ariadne/skills/import/SKILL.md"
    text = skill.read_text()
    assert "`summary`" not in text and "your own summary" not in text


# -- #92: a practical size limit and structured, content-free errors -------------------


def _import(home, **args):
    provider = AriadneMemoryProvider()
    provider.initialize("s", hermes_home=str(home))
    return json.loads(provider.handle_tool_call("ariadne_import", args))


def test_messages_well_over_64_kib_import(home):
    big = "y" * (MAX_MESSAGE_BYTES - 1) + "Z"
    assert MAX_MESSAGE_BYTES >= 1 << 20
    reply = _import(home, key="k", messages=[{"role": "user", "content": big}])
    assert reply["ok"] and reply["archived"] == 1, reply
    stored = ArchiveReader(home).page(reply["id"])["messages"][0]
    assert stored["truncated"]  # the page clips; the archive keeps it whole:
    reader = ArchiveReader(home)
    tail = reader.event(reply["id"], stored["event_id"], char_offset=len(big) - 1, max_chars=10)
    assert tail["content"] == "Z"


SECRET = "SENTINEL-private-text"


@pytest.mark.parametrize(
    "args, expected",
    [
        ({"key": "", "messages": _chat(1)}, {"error": "invalid_key"}),
        ({"key": "k\ud800", "messages": _chat(1)}, {"error": "invalid_key"}),
        ({"key": "k", "messages": []}, {"error": "invalid_messages", "limit": 500}),
        ({"key": "k", "messages": SECRET}, {"error": "invalid_messages", "limit": 500}),
        ({"key": "k", "messages": _chat(1), "offset": -1}, {"error": "invalid_offset"}),
        (
            {"key": "k", "messages": [*_chat(2), SECRET]},
            {"error": "invalid_message", "index": 2},
        ),
        (
            {"key": "k", "messages": [*_chat(1), {"role": SECRET, "content": "x"}]},
            {"error": "invalid_role", "index": 1},
        ),
        (
            {"key": "k", "messages": [{"role": "user", "content": {"parts": [SECRET]}}]},
            {"error": "invalid_content", "index": 0},
        ),
        (
            {"key": "k", "messages": [*_chat(3), {"role": "user", "content": SECRET * 70000}]},
            {
                "error": "message_too_large",
                "index": 3,
                "limit_bytes": MAX_MESSAGE_BYTES,
                "actual_bytes": len(SECRET) * 70000,
            },
        ),
        (
            {"key": "k", "messages": [{"role": "user", "content": "x", "timestamp": [SECRET]}]},
            {"error": "invalid_timestamp", "index": 0},
        ),
        (
            {"key": "k", "messages": [{"role": "user", "content": "x", "speaker": SECRET * 20}]},
            {"error": "invalid_speaker", "index": 0},
        ),
        ({"key": "k", "messages": _chat(1), "title": [SECRET]}, {"error": "invalid_title"}),
        ({"key": "k", "messages": _chat(1), "source": SECRET}, {"error": "invalid_source"}),
        ({"key": "k", "messages": _chat(1), "summary": [SECRET]}, {"error": "invalid_summary"}),
    ],
)
def test_invalid_imports_name_the_field_and_message_without_content(home, args, expected):
    reply = _import(home, **args)
    assert reply == {"ok": False, **expected}
    assert SECRET not in json.dumps(reply)
    assert not (home / "ariadne" / "events.sqlite3").exists()


def test_a_batch_between_2_and_4_mib_imports(home):
    chunk = "x" * (1 << 20)
    reply = _import(home, key="k", messages=[{"role": "user", "content": chunk}] * 3)
    assert reply["ok"] and reply["archived"] == 3, reply


def test_a_batch_over_its_byte_limit_names_where_it_overflowed(home):
    from hermes_ariadne.importer import MAX_BATCH_BYTES

    assert MAX_BATCH_BYTES == 4 << 20
    chunk = "x" * MAX_MESSAGE_BYTES
    count = MAX_BATCH_BYTES // MAX_MESSAGE_BYTES + 1
    reply = _import(home, key="k", messages=[{"role": "user", "content": chunk}] * count)
    assert reply == {
        "ok": False,
        "error": "batch_too_large",
        "index": count - 1,
        "limit_bytes": MAX_BATCH_BYTES,
    }


def test_restricted_refusal_names_the_message(home):
    batch = _chat(3)
    batch[2] = {**batch[2], "data_use": ["no_training"]}
    assert _import(home, key="k", messages=batch) == {
        "ok": False,
        "error": "restricted",
        "index": 2,
    }
    assert not (home / "ariadne" / "events.sqlite3").exists()


@pytest.mark.parametrize(
    "args, expected",
    [
        ({"title": "t\udc80"}, {"error": "invalid_title"}),
        ({"summary": "s\ud800"}, {"error": "invalid_summary"}),
        (
            {"messages": [*_chat(1), {"role": "user", "content": "x", "speaker": "\udfff"}]},
            {"error": "invalid_speaker", "index": 1},
        ),
    ],
)  # fmt: skip
def test_metadata_that_cannot_be_stored_is_refused_before_archiving(home, args, expected):
    """A lone surrogate (a truncated emoji in an export) cannot be stored as UTF-8: it is
    refused up front, never archived and then reported as a failure (review of #92)."""
    reply = _import(home, **{"key": "k", "messages": _chat(2), **args})
    assert reply == {"ok": False, **expected}
    assert not (home / "ariadne" / "events.sqlite3").exists()


def test_message_text_with_a_lone_surrogate_is_archived_exactly(home):
    """The archive keeps lone surrogates losslessly (as for live chats); only the derived
    preview replaces them so the index can store it (review of #92)."""
    text = "cut emoji \ud83d here"
    reply = _import(home, key="k", messages=[{"role": "user", "content": text}], title="T")
    assert reply["ok"] and reply["archived"] == 1, reply
    assert "error" not in reply["tree"]
    stored = ArchiveReader(home).page(reply["id"])["messages"][0]
    assert stored["content"] == text
    preview = NoteStore(home).get_conversation(reply["id"])["preview"]
    assert preview == "cut emoji \ufffd here"
