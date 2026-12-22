"""The ``ariadne`` context engine on the profile-wide memory tree (issue #54, phase D)."""

import copy
import hashlib
import json
import os

import pytest

if not os.environ.get("HERMES_SOURCE"):
    pytest.skip("HERMES_SOURCE required for the ContextEngine ABC", allow_module_level=True)

from agent.turn_context import compose_user_api_content  # noqa: E402
from hermes_messages import assembled, exchange, restored  # noqa: E402
from test_tree_builder import FakeLlm  # noqa: E402

from hermes_ariadne import profile_tree as pt  # noqa: E402
from hermes_ariadne import tree_engine  # noqa: E402
from hermes_ariadne.store import EventStore, canonical_json  # noqa: E402
from hermes_ariadne.tree import Part, View  # noqa: E402
from hermes_ariadne.tree_builder import TreeBuilder, TreeSettings  # noqa: E402
from hermes_ariadne.tree_engine import TreeAriadneEngine  # noqa: E402
from hermes_ariadne.tree_store import TreeStore  # noqa: E402

BUDGET = 100000


@pytest.fixture(autouse=True)
def _isolated_registry():
    tree_engine._reset_registry()
    yield
    tree_engine._reset_registry()


@pytest.fixture
def home(tmp_path):
    home = tmp_path / "home"
    home.mkdir(mode=0o755)
    os.chmod(home, 0o755)
    return home


class DB:
    """SessionDB shape the engine reads: messages, plus ``get_session`` (source/title)."""

    def __init__(self):
        self.rows = []
        self.sessions = {}

    def get_messages(self, session_id, *, include_inactive):
        rows = copy.deepcopy([r for r in self.rows if r.get("session_id") == session_id])
        return rows if include_inactive else [r for r in rows if r.get("active", 1)]

    def get_session(self, session_id):
        found = self.sessions.get(session_id)
        return dict(found) if found else None


def rows_for(session, tag, *, complete=True, **extra):
    """``exchange(tag)`` rows moved to ``session`` (uids stay unique by tag)."""
    out = exchange(tag, complete=complete)
    for row in out:
        row["session_id"] = session
        row.update(extra)
    return out


class World:
    def __init__(self, home, monkeypatch, settings=None, llm=None):
        self.home, self.db = home, DB()
        self.llm = llm or FakeLlm()
        self.settings = settings or TreeSettings()

    def engine(self, session, source="cli", title=None, *, base=None):
        if source is not None:  # None: the session is unknown to SessionDB
            self.db.sessions.setdefault(session, {"source": source, "title": title})
        engine = (
            base.clone_for_agent()
            if base is not None
            else TreeAriadneEngine(llm=self.llm, tree_settings=self.settings, background=False)
        )
        engine.update_model("gpt-test", BUDGET, "https://invalid.test", "", "fixture", "fixture")
        engine.bind_session_state(self.db, session)
        engine.on_session_start(session, hermes_home=self.home)
        return engine

    def turn(self, engine, session, tag, **extra):
        self.db.rows += rows_for(session, tag, **extra)
        self.complete(engine, session, tag)

    def complete(self, engine, session, tag):
        engine.on_turn_complete(
            restored(self.history_rows(session)),
            usage={},
            turn_id=tag,
            interrupted=False,
            failed=False,
            turn_exit_reason="text_response(finish_reason=stop)",
        )

    def history_rows(self, session):
        return [r for r in self.db.rows if r["session_id"] == session]

    def build(self, engine):
        builder = engine._shared.builder
        for _ in range(200):
            if not builder.step()["progress"]:
                return
        raise AssertionError("tree did not converge")

    def ask(self, session, tag):
        """Persist the incoming user message of exchange ``tag``."""
        self.db.rows += rows_for(session, tag, complete=False)[:1]

    def select(self, engine, session, tag, budget=BUDGET, *, request=None, history=None):
        history = history or restored(self.history_rows(session))
        incoming = next(
            (m for m in history if m.get("message_uid") == tag + "u"),
            [m for m in history if m.get("role") == "user"][-1],  # uid-less histories
        )
        request = request or assembled(history)
        before = copy.deepcopy(request)
        frozen = copy.deepcopy(history)
        result = engine.select_context(
            request, conversation_messages=history, incoming_message=incoming, budget_tokens=budget
        )
        assert request == before and history == frozen  # never mutated
        if result is not None:
            result[-1]["content"] = "mutated copy"
            assert request == before
        return result, request

    def store(self):
        return TreeStore(self.home)


def retired(result, request):
    """How many conversation messages the candidate replaced (prefix is 2 messages)."""
    return len(request) - (len(result) - 1)


def assert_shape(result, request):
    assert result[:2] == request[:2]
    view = result[2]
    assert view["role"] == "assistant" and set(view) == {"role", "content"}
    assert view["content"].startswith(pt.VIEW_DOC)
    count = retired(result, request)
    tail = request[2 + count :]
    assert result[3:-1] == tail[:-1]
    assert result[3]["role"] == "user"  # the view is always followed by a user turn
    return count


# --------------------------------------------------------------------------- #
# Selection
# --------------------------------------------------------------------------- #


def test_fresh_chat_with_history_gets_the_view_after_the_host_prefix(home, monkeypatch):
    world = World(home, monkeypatch)
    a = world.engine("chat-a", title="Bikes")
    world.turn(a, "chat-a", "A")
    world.turn(a, "chat-a", "B")
    world.build(a)
    b = world.engine("chat-b")
    world.ask("chat-b", "N")
    result, request = world.select(b, "chat-b", "N")
    assert result is not None, b.get_status()
    assert assert_shape(result, request) == 0
    text = result[2]["content"]
    tag = world.store().sessions()["chat-a"].tag
    assert f"{tag} = Bikes" in text and "question A" in text and "answer B" in text
    assert len(result) == len(request) + 1
    status = b.get_status()["selection"]
    assert status["status"] == "selected" and status["retired_count"] == 0
    assert status["provider_fit_verified"] is False


def test_empty_profile_declines_and_the_host_sends_the_original(home, monkeypatch):
    world = World(home, monkeypatch)
    b = world.engine("chat-b")
    world.ask("chat-b", "N")
    result, _ = world.select(b, "chat-b", "N")
    assert result is None
    assert b.get_status()["selection"]["reason"] == "empty_tree"


def test_own_messages_retire_only_when_built_and_at_exchange_boundaries(home, monkeypatch):
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("chat-a")
    for tag in "ABCD":
        world.turn(a, "chat-a", tag)
    world.ask("chat-a", "E")
    result, request = world.select(a, "chat-a", "E")
    # Nothing built: nothing can be replaced, and every line would repeat a verbatim
    # message of this chat, so there is nothing to show.
    assert result is None
    assert a.get_status()["selection"]["reason"] == "nothing_to_show"

    world.build(a)
    result, request = world.select(a, "chat-a", "E")
    count = assert_shape(result, request)
    history = restored(world.history_rows("chat-a"))
    starts = [i for i, m in enumerate(history) if m["role"] == "user"]
    assert count == starts[-2]  # previous and current exchange stay verbatim
    assert result[3:-1] == request[2 + count : -1]
    assert "question A" in result[2]["content"]  # the retired exchange is in the view
    assert "question D" not in result[2]["content"]  # the verbatim one is not repeated


def test_a_partly_built_conversation_retires_only_the_covered_prefix(home, monkeypatch):
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("chat-a")
    world.turn(a, "chat-a", "A")
    world.turn(a, "chat-a", "B")
    world.build(a)
    world.turn(a, "chat-a", "C")  # appended, not built: WAIT
    world.turn(a, "chat-a", "D")
    world.ask("chat-a", "E")
    result, request = world.select(a, "chat-a", "E")
    count = assert_shape(result, request)
    assert count == 8  # A and B are built; unbuilt C stops retirement at its start
    store = world.store()
    positions = store.positions(
        "chat-a",
        [
            hashlib.sha256(canonical_json(r)).hexdigest()
            for r in world.history_rows("chat-a")[:count]
        ],
    )
    nodes = store.nodes()
    assert all(Part(0, p) in nodes for p in positions.values())


def test_a_tool_round_in_the_current_exchange_keeps_its_complete_group(home, monkeypatch):
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("chat-a")
    for tag in "ABC":
        world.turn(a, "chat-a", tag)
    world.build(a)
    world.db.rows += rows_for("chat-a", "D", complete=False)  # user, call, result
    result, request = world.select(a, "chat-a", "D")
    count = assert_shape(result, request)
    assert count == 8 and request[-1]["role"] == "tool"
    assert [m["role"] for m in result[-3:]] == ["user", "assistant", "tool"]
    assert result[-2] == request[-2]


def test_an_interrupted_exchange_never_makes_the_conversation_decline(home, monkeypatch):
    # #78: a turn killed after its tool results but before the final answer (crash,
    # Ctrl-C, restart) left no final assistant; every later request was declined.
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("chat-a")
    for tag in "AB":
        world.turn(a, "chat-a", tag)
    world.db.rows += rows_for("chat-a", "C", complete=False)  # interrupted: no answer
    world.complete(a, "chat-a", "C")
    world.turn(a, "chat-a", "D")
    world.build(a)
    world.ask("chat-a", "E")
    result, request = world.select(a, "chat-a", "E")
    assert result is not None, a.get_status()["selection"]
    count = assert_shape(result, request)
    history = restored(world.history_rows("chat-a"))
    starts = [i for i, m in enumerate(history) if m["role"] == "user"]
    assert count in starts  # retirement still cuts only at a user turn
    assert count == starts[-2]  # A, B and the interrupted C retired whole
    assert "question C" in result[2]["content"]
    # nothing verbatim was rewritten and every kept tool result has its call
    assert result[3:-1] == request[2 + count : -1]
    kept_calls = {c["id"] for m in result if m.get("tool_calls") for c in m["tool_calls"]}
    assert all(m["tool_call_id"] in kept_calls for m in result if m["role"] == "tool")


def test_an_interrupted_exchange_in_the_verbatim_tail_stays_exact(home, monkeypatch):
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("chat-a")
    for tag in "AB":
        world.turn(a, "chat-a", tag)
    world.build(a)
    world.db.rows += rows_for("chat-a", "C", complete=False)  # the previous turn died
    world.complete(a, "chat-a", "C")
    world.ask("chat-a", "D")
    result, request = world.select(a, "chat-a", "D")
    assert result is not None, a.get_status()["selection"]
    count = assert_shape(result, request)
    assert count == 8  # A and B retired; the interrupted C is kept verbatim
    assert [m["role"] for m in result[3:]] == ["user", "assistant", "tool", "user"]
    assert result[3:-1] == request[2 + count : -1]


def test_uid_less_messages_after_the_stored_rows_still_get_the_view(home, monkeypatch):
    """#47: an in-flight tool loop the host has not saved yet has no message_uid. It is
    never retired (no stored row, no node), so it needs no identity."""
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("chat-a")
    for tag in "ABC":
        world.turn(a, "chat-a", tag)
    world.build(a)
    world.ask("chat-a", "D")
    unflushed = rows_for("chat-a", "D", complete=False)[1:]  # call and result, not persisted
    history = restored(world.history_rows("chat-a") + unflushed)
    for message in history[-2:]:
        message.pop("message_uid")
    result, request = world.select(a, "chat-a", "D", history=history)
    assert result is not None, a.get_status()["selection"]
    count = assert_shape(result, request)
    assert count == 8 and [m["role"] for m in result[-3:]] == ["user", "assistant", "tool"]


def test_a_stored_message_whose_copy_lost_its_uid_still_gets_the_view(home, monkeypatch):
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("chat-a")
    for tag in "ABC":
        world.turn(a, "chat-a", tag)
    world.build(a)
    world.ask("chat-a", "D")
    history = restored(world.history_rows("chat-a"))
    history[1].pop("message_uid")  # stored with a uid; the in-memory copy has none
    result, request = world.select(a, "chat-a", "D", history=history)
    assert result is not None, a.get_status()["selection"]
    assert_shape(result, request)


def test_a_stored_row_with_another_uid_still_declines(home, monkeypatch):
    world = World(home, monkeypatch)
    a = world.engine("chat-a")
    world.turn(a, "chat-a", "A")
    world.build(a)
    world.ask("chat-a", "D")
    history = restored(world.history_rows("chat-a"))
    history[0]["message_uid"] = "someone-else"
    result, _ = world.select(a, "chat-a", "D", history=history)
    assert result is None
    selection = call(a, "ariadne_memory_status")["selection"]
    assert (selection["reason"], selection["shape_check"]) == (
        "unsupported_shape",
        "message_identity",
    )


def _tolerant_world(home, monkeypatch, **row_extra):
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("chat-a")
    for tag in "ABCD":
        world.turn(a, "chat-a", tag, **row_extra)
    world.build(a)
    world.ask("chat-a", "E")
    return world, a


def test_unknown_fields_ride_along_untouched_and_never_disable_the_session(home, monkeypatch):
    # #83: a new metadata key and an unaudited provider carrier (Bedrock-style), on a
    # retired message and on kept ones. Retired messages leave with their fields; kept
    # ones are copied exactly. Each request is judged on its own: nothing is sticky.
    world, a = _tolerant_world(home, monkeypatch)
    history = restored(world.history_rows("chat-a"))
    request = assembled(history)
    for index in (1, len(history) - 4, len(history) - 2):  # A's call; D's call; D's answer
        for message in (history[index], request[2 + index]):
            message["bedrock_content_blocks"] = [{"opaque": index}]
            message["brand_new_host_key"] = {"x": index}
    for _ in range(2):
        result, request = world.select(a, "chat-a", "E", request=request, history=history)
        assert result is not None, a.get_status()["selection"]
        count = assert_shape(result, request)
        assert count == 12  # A, B and C retired; D and E kept
        assert result[-4]["bedrock_content_blocks"] == [{"opaque": len(history) - 4}]
        assert result[-2]["brand_new_host_key"] == {"x": len(history) - 2}
        assert all("bedrock_content_blocks" not in m for m in result[:3])


def test_a_reworded_recall_block_is_copied_not_refused(home, monkeypatch):
    world, a = _tolerant_world(home, monkeypatch)
    history = restored(world.history_rows("chat-a"))
    request = assembled(history)
    request[-1]["content"] += "\n\n<memory-context>\nA wording Hermes may use one day\n"
    result, request = world.select(a, "chat-a", "E", request=request, history=history)
    assert result is not None, a.get_status()["selection"]
    assert_shape(result, request)


def test_a_history_shifted_by_an_unstored_exchange_declines_without_uids(home, monkeypatch):
    # Review of #83: the API server sends the client's history, without uids. An
    # exchange this session never stored shifts every later message by one exchange;
    # roles alone still line up, so the wrong messages would be retired.
    world, a = _tolerant_world(home, monkeypatch)
    history = restored(world.history_rows("chat-a"))
    foreign = [
        {"role": "user", "content": "from another backend"},
        {"role": "assistant", "content": "an answer stored nowhere here"},
    ]
    plain = [m for m in history if m["role"] != "tool" and not m.get("tool_calls")]
    shifted = foreign + [{k: v for k, v in m.items() if k != "message_uid"} for m in plain]
    active = [
        r for r in world.history_rows("chat-a") if r["role"] != "tool" and not r["tool_calls"]
    ]
    world.db.rows = [r for r in world.db.rows if r in active]
    result, _ = world.select(a, "chat-a", "E", history=shifted[: len(shifted) - 0])
    assert result is None
    assert a.get_status()["selection"]["reason"] == "unsupported_shape"


def test_uid_less_copies_are_matched_by_their_text(home, monkeypatch):
    world, a = _tolerant_world(home, monkeypatch)
    history = restored(world.history_rows("chat-a"))
    for message in history:
        message.pop("message_uid")
    result, request = world.select(a, "chat-a", "E", history=history)
    assert result is not None, a.get_status()["selection"]  # same text: same messages
    assert_shape(result, request)
    world.ask("chat-a", "F")  # a fresh turn, so nothing is pinned
    history = restored(world.history_rows("chat-a"))
    for message in history:
        message.pop("message_uid")
    history[0]["content"] = "not what was stored"
    result, _ = world.select(a, "chat-a", "F", history=history)
    assert result is None
    assert a.get_status()["selection"]["shape_check"] == "message_identity"


def test_uid_less_tool_results_must_match_exactly(home, monkeypatch):
    # CodeRabbit on #84: Hermes strips only user/assistant text on load
    # (_loaded_view_content); a tool result comes back verbatim, so whitespace counts.
    world, a = _tolerant_world(home, monkeypatch)
    history = restored(world.history_rows("chat-a"))
    for message in history:
        message.pop("message_uid")
    history[2]["content"] = "  " + history[2]["content"]  # A's tool result
    result, _ = world.select(a, "chat-a", "E", history=history)
    assert result is None
    assert a.get_status()["selection"]["shape_check"] == "message_identity"


def test_history_and_stored_rows_must_line_up_too(home, monkeypatch):
    world, a = _tolerant_world(home, monkeypatch)
    history = restored(world.history_rows("chat-a"))
    swapped = [history[1], history[0], *history[2:]]
    request = assembled(swapped)  # the request agrees with the (wrong) history
    result, _ = world.select(a, "chat-a", "E", request=request, history=swapped)
    assert result is None
    assert a.get_status()["selection"]["shape_check"] == "request_alignment"


def _reordered_parallel_results(world, engine):
    """Store one exchange's two results in completion order, not tool-call order."""
    rows = rows_for("chat-a", "P")
    call = rows[1]["tool_calls"][0]
    second = copy.deepcopy(call)
    second["id"] = second["call_id"] = "call_P2"
    second["response_item_id"] = "fc_native_P2"
    rows[1]["tool_calls"].append(second)
    rows[1]["tool_call_uids"] = json.dumps({"call_P": "occ_P", "call_P2": "occ_P2"})
    other = copy.deepcopy(rows[2])
    other["message_uid"] = "P2t"
    other["content"] = "second result P"
    other["tool_call_id"] = "call_P2"
    other["tool_call_uid"] = "occ_P2"
    rows[2]["content"] = "first result P"
    rows = rows[:2] + [other, rows[2]] + rows[3:]  # P2t completes before Pt
    world.db.rows += rows
    world.complete(engine, "chat-a", "P")


def _replay_results_in_call_order(history):
    first = next(i for i, m in enumerate(history) if m.get("message_uid") == "Pt")
    second = next(i for i, m in enumerate(history) if m.get("message_uid") == "P2t")
    history[first], history[second] = history[second], history[first]


def test_reordered_parallel_tool_results_select_with_their_own_archive_rows(home, monkeypatch):
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("chat-a")
    for tag in "ABC":
        world.turn(a, "chat-a", tag)
    _reordered_parallel_results(world, a)
    world.turn(a, "chat-a", "D")  # P is older than the previous exchange, so it retires
    world.build(a)
    world.ask("chat-a", "E")
    history = restored(world.history_rows("chat-a"))
    _replay_results_in_call_order(history)
    captured = {}
    select_view = tree_engine.pt.select_view

    def capture_selection(**kwargs):
        captured.update(kwargs)
        return select_view(**kwargs)

    monkeypatch.setattr(tree_engine.pt, "select_view", capture_selection)
    result, request = world.select(a, "chat-a", "E", history=history)

    assert result is not None, a.get_status()["selection"]
    count = assert_shape(result, request)
    rows = world.history_rows("chat-a")[:-1]  # the incoming E row is not archived yet
    positions = world.store().positions(
        "chat-a", [hashlib.sha256(canonical_json(row)).hexdigest() for row in rows]
    )
    canonical_positions = {
        row["message_uid"]: positions[hashlib.sha256(canonical_json(row)).hexdigest()]
        for row in rows
    }
    own = captured["own_positions"]
    for uid in ("Pt", "P2t"):
        index = next(i for i, m in enumerate(history) if m.get("message_uid") == uid)
        assert index < count
        assert own[index] == canonical_positions[uid]
    assert canonical_positions["P2t"] < canonical_positions["Pt"]
    assert result[3:-1] == request[2 + count : -1]


def test_reordered_tool_results_with_a_changed_identity_still_decline(home, monkeypatch):
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("chat-a")
    for tag in "ABC":
        world.turn(a, "chat-a", tag)
    _reordered_parallel_results(world, a)
    world.turn(a, "chat-a", "D")
    world.build(a)
    world.ask("chat-a", "E")
    history = restored(world.history_rows("chat-a"))
    _replay_results_in_call_order(history)
    changed = next(m for m in history if m.get("message_uid") == "Pt")
    changed["message_uid"] = "not-the-stored-result"

    result, _ = world.select(a, "chat-a", "E", history=history)

    assert result is None
    assert a.get_status()["selection"]["reason"] == "unsupported_shape"


def test_reordered_tool_run_must_be_complete_and_exact(home, monkeypatch):
    for change in ("duplicate", "call", "text", "incomplete"):
        world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
        a = world.engine("chat-a")
        for tag in "ABC":
            world.turn(a, "chat-a", tag)
        _reordered_parallel_results(world, a)
        world.turn(a, "chat-a", "D")
        world.build(a)
        world.ask("chat-a", "E")
        history = restored(world.history_rows("chat-a"))
        _replay_results_in_call_order(history)
        first = next(m for m in history if m.get("message_uid") == "Pt")
        second = next(m for m in history if m.get("message_uid") == "P2t")
        if change == "duplicate":
            second["message_uid"] = first["message_uid"]
        elif change == "call":
            first["tool_call_id"] = "call_P2"
        elif change == "text":
            first["content"] += " changed"
        else:
            history.remove(second)  # replay lost a result; the canonical row remains

        result, _ = world.select(a, "chat-a", "E", history=history)

        assert result is None, change
        assert a.get_status()["selection"]["reason"] == "unsupported_shape", change


@pytest.mark.parametrize(
    ("canonical_content", "replay_content"),
    [("", None), ("", "missing"), (None, ""), ("missing", "")],
)
def test_reordered_tool_result_content_must_match_exactly(
    home, monkeypatch, canonical_content, replay_content
):
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("chat-a")
    for tag in "ABC":
        world.turn(a, "chat-a", tag)
    _reordered_parallel_results(world, a)
    world.turn(a, "chat-a", "D")
    world.build(a)
    world.ask("chat-a", "E")
    history = restored(world.history_rows("chat-a"))
    _replay_results_in_call_order(history)
    changed = next(m for m in history if m.get("message_uid") == "Pt")
    canonical = next(row for row in world.db.rows if row.get("message_uid") == "Pt")
    if canonical_content == "missing":
        canonical.pop("content")
    else:
        canonical["content"] = canonical_content
    if replay_content == "missing":
        changed.pop("content")
    else:
        changed["content"] = replay_content

    result, _ = world.select(a, "chat-a", "E", history=history)

    assert result is None, (canonical_content, replay_content)
    assert a.get_status()["selection"]["reason"] == "unsupported_shape"


def test_realignment_stops_before_unsaved_parallel_results(home, monkeypatch):
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("chat-a")
    for tag in "ABC":
        world.turn(a, "chat-a", tag)
    _reordered_parallel_results(world, a)
    world.build(a)
    world.ask("chat-a", "D")
    unflushed = rows_for("chat-a", "D", complete=False)[1:]
    second_call = copy.deepcopy(unflushed[0]["tool_calls"][0])
    second_call["id"] = second_call["call_id"] = "call_D2"
    unflushed[0]["tool_calls"].append(second_call)
    second_result = copy.deepcopy(unflushed[1])
    second_result["tool_call_id"] = "call_D2"
    unflushed.append(second_result)
    history = restored(world.history_rows("chat-a") + unflushed)
    _replay_results_in_call_order(history)
    for message in history[-3:]:
        message.pop("message_uid", None)

    result, request = world.select(a, "chat-a", "D", history=history)
    expected_tail = copy.deepcopy(assembled(history)[-3:])

    assert result is not None, a.get_status()["selection"]
    assert_shape(result, request)
    assert result[-3:-1] == expected_tail[:-1]
    assert result[-1]["tool_call_id"] == expected_tail[-1]["tool_call_id"]
    assert all("message_uid" not in message for message in result[-3:])


def test_arbitrary_tool_result_permutation_still_declines():
    from hermes_ariadne.host_request import correspond

    def row(role, uid, **extra):
        return {"role": role, "content": uid, "message_uid": uid, **extra}

    active = [
        row("user", "u"),
        row("assistant", "a", tool_calls=[{"id": call} for call in ("c1", "c2", "c3")]),
        *[row("tool", "r" + call[1], tool_call_id=call) for call in ("c2", "c3", "c1")],
        row("user", "next"),
    ]
    by_uid = {row["message_uid"]: row for row in active}
    # Neither database order (c2,c3,c1) nor call order (c1,c2,c3).
    history = [
        active[0],
        active[1],
        *[by_uid["r" + call[1]] for call in ("c2", "c1", "c3")],
        active[-1],
    ]
    request = [{"role": "system", "content": "host"}, *history]

    try:
        correspond(request, history, active)
    except ValueError as error:
        assert str(error) == "request, history and canonical rows do not correspond"
    else:
        raise AssertionError("an arbitrary result permutation was accepted")


def test_realignment_rejects_ambiguous_rows_before_global_identity_checks():
    from hermes_ariadne.host_request import _align_tool_results

    def row(uid, call):
        return {"role": "tool", "content": uid, "message_uid": uid, "tool_call_id": call}

    owner = {
        "role": "assistant",
        "content": "a",
        "message_uid": "a",
        "tool_calls": [{"id": "c1"}, {"id": "c2"}],
    }
    first, second = row("u1", "c1"), row("u2", "c2")
    duplicate = row("u1", "c2")
    missing = {k: v for k, v in first.items() if k != "content"}
    # Duplicate uids map both replay messages to one canonical row. Their distinct
    # call ids make the pairwise shape check reject that ambiguous candidate; the
    # explicit uniqueness checks refuse it earlier as defence in depth.
    for name, messages, rows, reordered in (
        ("valid call-order replay", [first, second], [second, first], True),
        ("identical missing content", [missing, second], [second, missing], True),
        (
            "identical structured content",
            [{**first, "content": {"value": [1, True, None]}}, second],
            [second, {**first, "content": {"value": [1, True, None]}}],
            True,
        ),
        (
            "structured number versus boolean",
            [{**first, "content": {"value": 1}}, second],
            [second, {**first, "content": {"value": True}}],
            False,
        ),
        (
            "structured integer versus float",
            [{**first, "content": {"value": 1}}, second],
            [second, {**first, "content": {"value": 1.0}}],
            False,
        ),
        ("duplicate replay uids", [first, duplicate], [second, first], False),
        ("duplicate canonical uids", [first, second], [duplicate, first], False),
        (
            "wrong result shape",
            [first, second],
            [second, row("u1", "c2")],
            False,
        ),
    ):
        history = [owner, *messages]
        active = [owner, *rows]
        aligned = _align_tool_results(history, active)
        assert len(aligned) == len(active), name
        same_objects = all(new is old for new, old in zip(aligned, active, strict=True))
        assert same_objects is not reordered, name


def test_duplicate_uids_decline(home, monkeypatch):
    world, a = _tolerant_world(home, monkeypatch)
    history = restored(world.history_rows("chat-a"))
    world.db.rows[2]["message_uid"] = world.db.rows[0]["message_uid"]
    history[2]["message_uid"] = history[0]["message_uid"]
    result, _ = world.select(a, "chat-a", "E", history=history)
    assert result is None
    assert a.get_status()["selection"]["shape_check"] == "message_identity"


def test_a_tool_result_is_never_kept_without_its_call(home, monkeypatch):
    world, a = _tolerant_world(home, monkeypatch)
    history = restored(world.history_rows("chat-a"))
    request = assembled(history)
    # Not saved yet (after the stored rows), answering a call of retired exchange A.
    orphan = {"role": "tool", "content": "late", "tool_call_id": "call_A"}
    request.append(orphan)
    history.append(dict(orphan))
    result, _ = world.select(a, "chat-a", "E", request=request, history=history)
    assert result is None
    assert a.get_status()["selection"]["reason"] == "unsupported_shape"


@pytest.mark.parametrize("where", ["request", "history", "display_metadata", "stored"])
def test_a_data_use_restriction_is_refused_not_stripped(home, monkeypatch, where):
    world, a = _tolerant_world(home, monkeypatch)
    history = restored(world.history_rows("chat-a"))
    request = assembled(history)
    restriction = ["withheld_prompt"]
    if where == "request":
        request[3]["data_use"] = restriction
    elif where == "history":
        history[1]["data_use"] = restriction
    elif where == "display_metadata":
        history[1]["display_metadata"] = {"data_use": restriction}
    else:
        world.db.rows[1]["display_metadata"] = json.dumps({"data_use": restriction})
    result, _ = world.select(a, "chat-a", "E", request=request, history=history)
    assert result is None
    assert a.get_status()["selection"]["reason"] == "unsupported_data_use"


def test_history_must_start_with_a_user_and_end_with_an_incoming_message(home, monkeypatch):
    world, a = _tolerant_world(home, monkeypatch)
    history = restored(world.history_rows("chat-a"))
    answered = history + [{"role": "assistant", "content": "already answered"}]
    result, _ = world.select(a, "chat-a", "E", request=assembled(answered), history=answered)
    assert result is None and a.get_status()["selection"]["reason"] == "unsupported_shape"


def test_a_misaligned_request_declines(home, monkeypatch):
    world, a = _tolerant_world(home, monkeypatch)
    history = restored(world.history_rows("chat-a"))
    shifted = assembled(history)
    shifted[2], shifted[3] = shifted[3], shifted[2]  # roles no longer line up
    renamed = assembled(history)
    renamed[4]["tool_call_id"] = "call_other"  # a result for another call
    for request in (shifted, renamed):
        result, _ = world.select(a, "chat-a", "E", request=request, history=history)
        assert result is None
        assert a.get_status()["selection"]["reason"] == "unsupported_shape"


def test_identity_shape_survives_malformed_roles_and_reports_both_views():
    """Sourcery on #71: an unhashable role must not zero the report; canonical rows count."""
    history = [
        {"role": "system", "content": "host"},
        {"role": "user", "content": "q", "message_uid": "a"},
        {"role": ["assistant"], "content": "x"},
    ]
    active = [{"role": "user", "message_uid": "a"}, {"role": "assistant"}]
    shape = tree_engine._identity_shape(history, active)
    assert shape["missing"] == 1 and shape["missing_roles"] == ["other"]
    assert shape["missing_after_canonical"] is False
    assert shape["canonical"] == {"missing": 1, "duplicate": 0}


def test_declines_unknown_budget_over_budget_and_unsupported_shapes(home, monkeypatch):
    world = World(home, monkeypatch)
    a = world.engine("chat-a")
    world.turn(a, "chat-a", "A")
    world.build(a)
    b = world.engine("chat-b")
    world.ask("chat-b", "N")
    for budget, reason in ((0, "unknown_budget"), (True, "unknown_budget"), (4200, "over_budget")):
        result, _ = world.select(b, "chat-b", "N", budget)
        assert result is None
        assert b.get_status()["selection"]["reason"] == reason

    history = restored(world.history_rows("chat-b"))
    no_prefix = assembled(history)[2:]
    result, _ = world.select(b, "chat-b", "N", request=no_prefix)
    assert result is None and b.get_status()["selection"]["reason"] == "unsupported_shape"
    assert call(b, "ariadne_memory_status")["selection"]["shape_check"] == "host_prefix"

    short = assembled(history)[:-1] + [{"role": "user", "content": "x"}, {"role": "user"}]
    result, _ = world.select(b, "chat-b", "N", request=short)
    assert result is None and b.get_status()["selection"]["reason"] == "unsupported_shape"


# -- budget step-down (#70 phase 4) ---------------------------------------------------


def _sized(world, engine, session, tag, budget=BUDGET):
    result, request = world.select(engine, session, tag, budget)
    if result is not None:
        result[-1] = request[-1]  # select() overwrote the copy's last message
    return result, request


def _view_lines(result):
    return pt.history_lines(result[2]["content"])


def test_over_budget_first_keeps_less_verbatim(home, monkeypatch):
    world = World(home, monkeypatch, TreeSettings(tail_bytes=1_000_000))
    other = world.engine("other")
    world.turn(other, "other", "O")  # something for the view to show
    a = world.engine("chat-a")
    for tag in "ABCDEFGH":
        world.turn(a, "chat-a", tag)
    world.build(a)
    world.ask("chat-a", "I")
    monkeypatch.setattr(a, "_measure", lambda messages: len(json.dumps(messages)))
    normal, request = _sized(world, a, "chat-a", "I")
    assert retired(normal, request) == 0  # the whole chat fits the verbatim tail
    budget = tree_engine.RESERVE_TOKENS + len(json.dumps(normal)) - 1
    smaller, _ = _sized(world, a, "chat-a", "I", budget)
    assert smaller is not None, a.get_status()["selection"]
    assert len(json.dumps(smaller)) <= budget - tree_engine.RESERVE_TOKENS
    assert retired(smaller, request) > 0 and assert_shape(smaller, request)
    selection = a.get_status()["selection"]
    # less verbatim fits, so nothing is merged (the steps run in this order)
    assert selection["step_down"]["tail_bytes"] in (250_000, 0)
    assert selection["step_down"]["shrink"] == 0
    assert "compact_view" not in selection


def test_then_merges_older_lines_further(home, monkeypatch):
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("archive")
    for index in range(40):
        world.turn(a, "archive", f"T{index}")
    world.build(a)
    b = world.engine("current")
    world.ask("current", "N")
    monkeypatch.setattr(b, "_measure", lambda messages: len(json.dumps(messages)))
    normal, request = _sized(world, b, "current", "N")
    budget = tree_engine.RESERVE_TOKENS + len(json.dumps(normal)) - 1
    merged, _ = _sized(world, b, "current", "N", budget)
    assert merged is not None, b.get_status()["selection"]
    assert len(json.dumps(merged)) <= budget - tree_engine.RESERVE_TOKENS
    assert "summary not shown" not in merged[2]["content"]  # summaries, not the index
    assert len(_view_lines(merged)) < len(_view_lines(normal))
    selection = b.get_status()["selection"]
    assert selection["step_down"]["shrink"] >= 1
    assert "compact_view" not in selection
    assert merged[3:] == request[2:]


def test_a_merged_view_stays_cache_stable_across_turns(home, monkeypatch):
    # #85: the merged view was recomputed from the stored view on every request, so
    # its early lines changed turn to turn and the prompt cache missed. Like UniiChat's
    # views it is now kept per chat: new lines are appended, and it merges again (down
    # to half its limit) only once it outgrows that limit.
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("archive")
    for index in range(40):
        world.turn(a, "archive", f"T{index}")
    world.build(a)
    b = world.engine("current")
    monkeypatch.setattr(b, "_measure", lambda messages: len(json.dumps(messages)))
    world.ask("current", "N0")
    normal, _ = _sized(world, b, "current", "N0")
    first, _ = _sized(
        world, b, "current", "N0", tree_engine.RESERVE_TOKENS + len(json.dumps(normal)) - 1
    )
    assert first is not None and b.get_status()["selection"]["step_down"]["shrink"] >= 1
    # A budget with room for a few more exchanges, but not for the unmerged view.
    budget = tree_engine.RESERVE_TOKENS + len(json.dumps(first)) + 1500
    assert budget < tree_engine.RESERVE_TOKENS + len(json.dumps(normal))
    db_rows = [r for r in world.db.rows if r["session_id"] == "current"]
    world.db.rows = [r for r in world.db.rows if r not in db_rows]
    world.turn(b, "current", "N0")
    world.build(b)
    previous = None
    for index in range(1, 5):
        world.ask("current", f"N{index}")
        result, _ = _sized(world, b, "current", f"N{index}", budget)
        selection = b.get_status()["selection"]
        assert result is not None, selection
        assert selection["step_down"]["shrink"] >= 1
        lines = _view_lines(result)
        if previous is not None:
            assert selection["cache_checked"] is True, selection
            # Every earlier line stays, except a final wait run, which may grow.
            waiting = "not summarized yet" in previous[-1]
            kept = previous[:-1] if waiting else previous
            assert lines[: len(kept)] == kept
        previous = lines
        world.db.rows = [
            r
            for r in world.db.rows
            if not (r["session_id"] == "current" and r.get("message_uid") == f"N{index}u")
        ]
        world.turn(b, "current", f"N{index}")
        world.build(b)  # older exchanges get summaries, as in a real chat


def test_a_kept_stepped_view_never_costs_detail_the_budget_allows(home, monkeypatch):
    # Review of #85: deeper steps used to halve the kept view's limit for good, so one
    # large tool result left the chat at a handful of lines for the rest of the session.
    # The lightest merge level that fits always wins; the kept view is only preferred
    # at its own level, and dropped once no merging is needed.
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("archive")
    for index in range(40):
        world.turn(a, "archive", f"T{index}")
    world.build(a)
    b = world.engine("current")
    monkeypatch.setattr(b, "_measure", lambda messages: len(json.dumps(messages)))
    world.ask("current", "Q")
    normal, _ = _sized(world, b, "current", "Q")
    roomy = tree_engine.RESERVE_TOKENS + len(json.dumps(normal)) - 1  # level 1 fits
    light, _ = _sized(world, b, "current", "Q", roomy)
    assert b.get_status()["selection"]["step_down"]["shrink"] == 1
    # A tight request (say, a big tool result) needs the deepest merge ...
    lo, hi = 1, len(json.dumps(light))
    while lo < hi:
        mid = (lo + hi) // 2
        b._stepped = None
        result, _ = _sized(world, b, "current", "Q", tree_engine.RESERVE_TOKENS + mid)
        if result is None or b.get_status()["selection"].get("compact_view"):
            lo = mid + 1
        else:
            hi = mid
    tight, _ = _sized(world, b, "current", "Q", tree_engine.RESERVE_TOKENS + lo)
    assert tight is not None and len(_view_lines(tight)) < len(_view_lines(light))
    # ... and the next roomier request gets level 1's detail back.
    again, _ = _sized(world, b, "current", "Q", roomy)
    assert b.get_status()["selection"]["step_down"]["shrink"] == 1
    assert len(_view_lines(again)) == len(_view_lines(light))
    # Plenty of budget: the ordinary view fits, and the kept view is dropped.
    assert _sized(world, b, "current", "Q")[0] is not None
    assert b._stepped is None


def test_a_merge_that_grows_the_view_still_reaches_the_index(home, monkeypatch):
    # CodeRabbit on #86: a parent summary can be longer than its children, so a
    # merge step can push the view over its byte bound (invariant_budget). That
    # step is unusable, but later steps (the index) must still be tried. The real
    # builder rarely leaves such a view, so the merged lines are inflated here.
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("archive")
    for index in range(40):
        world.turn(a, "archive", f"T{index}")
    world.build(a)
    b = world.engine("current")
    world.ask("current", "N")
    monkeypatch.setattr(b, "_measure", lambda messages: len(json.dumps(messages)))
    real = tree_engine.merged_view

    def grown(store, view, *args):
        merged, nodes = real(store, view, *args)
        return merged, {part: "P" * (2 * view.high) for part in nodes}

    monkeypatch.setattr(tree_engine, "merged_view", grown)
    monkeypatch.setattr(
        b, "_step_down", lambda *_: iter([{"tail_bytes": 0, "shrink": 1}, {"compact": True}])
    )
    normal, _ = _sized(world, b, "current", "N")
    budget = tree_engine.RESERVE_TOKENS + len(json.dumps(normal)) - 1
    result, _ = _sized(world, b, "current", "N", budget)
    selection = b.get_status()["selection"]
    assert result is not None, selection
    assert selection["compact_view"] is True


def test_all_the_steps_of_one_request_read_the_tree_once(home, monkeypatch):
    # Review of phase 4: store.nodes() reads every built node; once per shrink step
    # cost seconds per request on large profiles.
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    other = world.engine("other")
    for index in range(16):
        world.turn(other, "other", f"O{index}")
    a = world.engine("chat")
    for index in range(16):
        world.turn(a, "chat", f"T{index}")
    world.build(a)
    world.ask("chat", "Q")
    reads = []
    real = TreeStore.nodes
    monkeypatch.setattr(TreeStore, "nodes", lambda self: reads.append(1) or real(self))
    result, _ = world.select(a, "chat", "Q", tree_engine.RESERVE_TOKENS + 1)  # nothing fits
    assert result is None and a.get_status()["selection"]["reason"] == "over_budget"
    assert len(reads) <= 1


def test_merged_lines_never_reach_the_exchanges_kept_verbatim(home, monkeypatch):
    # Review of phase 4: merging the end of the log summarized the previous exchange
    # while it was also sent verbatim.
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("chat")
    for index in range(32):
        world.turn(a, "chat", f"T{index}")
    world.build(a)
    world.ask("chat", "Q")
    monkeypatch.setattr(a, "_measure", lambda messages: len(json.dumps(messages)))
    monkeypatch.setattr(
        a, "_step_down", lambda *_: iter([{"tail_bytes": 0, "shrink": tree_engine.MERGE_ALL}])
    )
    normal, request = _sized(world, a, "chat", "Q")
    merged, _ = _sized(
        world, a, "chat", "Q", tree_engine.RESERVE_TOKENS + len(json.dumps(normal)) - 1
    )
    assert merged is not None, a.get_status()["selection"]
    count = assert_shape(merged, request)
    kept_rows = world.history_rows("chat")[count:]
    ids = [hashlib.sha256(canonical_json(row)).hexdigest() for row in kept_rows]
    kept_from = min(world.store().positions("chat", ids).values())  # first kept position
    for line in _view_lines(merged):
        ref = line.split("|", 1)[0]
        if "+" in ref:
            first, size = map(int, ref.split("+"))
            assert first + size <= kept_from, line  # never summarizes a kept message


def test_a_long_chat_over_budget_always_gets_a_view(home, monkeypatch):
    # Acceptance (#70): only when even the two exchanges that stay verbatim (the
    # previous and the current one) and a minimal view (its fixed explanation text and
    # a few merged lines) do not fit may it decline.
    world = World(home, monkeypatch, TreeSettings(tail_bytes=4096))
    a = world.engine("archive")
    for index in range(24):
        world.turn(a, "archive", f"T{index}")
    b = world.engine("chat")
    for index in range(16):
        world.turn(b, "chat", f"C{index}")
    world.build(b)
    world.ask("chat", "Q")
    monkeypatch.setattr(b, "_measure", lambda messages: len(json.dumps(messages)))
    normal, request = _sized(world, b, "chat", "Q")

    def fresh(budget):  # in any order: a view kept from another budget changes nothing
        return _sized(world, b, "chat", "Q", budget)

    starts = [i for i, m in enumerate(request[2:]) if m["role"] == "user"]
    must_keep = len(json.dumps(request[:2] + request[2 + starts[-2] :]))
    full = len(json.dumps(normal))
    declined_above_floor = []
    for size in range(full, must_keep - 1, -max(1, (full - must_keep) // 25)):
        result, _ = fresh(tree_engine.RESERVE_TOKENS + size)
        if result is None:
            reason = b.get_status()["selection"]["reason"]
            assert reason == "over_budget"  # the only reason left for a too-small budget
            if size > must_keep + len(pt.VIEW_DOC) + 1000:  # room for a minimal view
                declined_above_floor.append((size, reason))
        else:
            assert len(json.dumps(result)) <= size
            assert_shape(result, request)
    assert declined_above_floor == []
    # The smallest budget that still selects needs the last merge step (or the index).
    lo, hi = must_keep, full
    while lo < hi:
        mid = (lo + hi) // 2
        if fresh(tree_engine.RESERVE_TOKENS + mid)[0] is None:
            lo = mid + 1
        else:
            hi = mid
    assert fresh(tree_engine.RESERVE_TOKENS + lo)[0] is not None
    selection = b.get_status()["selection"]
    assert (
        selection.get("compact_view") or selection["step_down"]["shrink"] == tree_engine.MERGE_ALL
    )


def test_small_budget_keeps_zoomable_history_and_exact_verbatim_tail(home, monkeypatch):
    world = World(home, monkeypatch)
    a = world.engine("chat-a")
    for tag in "ABCDE":
        world.turn(a, "chat-a", tag)
    world.build(a)
    b = world.engine("chat-b")
    world.ask("chat-b", "N")
    monkeypatch.setattr(b, "_measure", lambda messages: len(json.dumps(messages)))
    monkeypatch.setattr(b, "_step_down", lambda *_: iter([{"compact": True}]))  # the index
    normal, request = world.select(b, "chat-b", "N")
    normal[-1] = request[-1]
    normal_size = len(json.dumps(normal))
    budget = tree_engine.RESERVE_TOKENS + normal_size - 1
    compact, _ = world.select(b, "chat-b", "N", budget)
    assert compact is not None
    compact[-1] = request[-1]
    assert len(json.dumps(compact)) <= budget - tree_engine.RESERVE_TOKENS
    assert compact[:2] == request[:2]
    assert compact[2]["role"] == "assistant"
    assert retired(compact, request) == 0
    assert compact[3:-1] == request[2:-1]
    assert "summary not shown" in compact[2]["content"]
    lines = compact[2]["content"].split("<history>\n", 1)[1].split("</history>", 1)[0].splitlines()
    covered = set()
    for line in lines:
        ref = line.split("|", 1)[0]
        if ".." in ref:
            first, last = map(int, ref.split(".."))
        else:
            first, count = map(int, ref.split("+"))
            last = first + count - 1
        covered.update(range(first, last + 1))
    assert covered == set(range(world.store().count()))
    assert call(b, "ariadne_zoom", id=0, n=1)["ok"]
    assert call(b, "ariadne_zoom", id=max(covered), n=1)["ok"]
    for _ in range(2):
        retried, _ = world.select(b, "chat-b", "N", budget)
        assert retried is not None
        assert b.get_status()["selection"]["cache_checked"] is False
    full_again, _ = world.select(b, "chat-b", "N")
    assert full_again[2]["content"] == normal[2]["content"]
    assert b.get_status()["selection"]["cache_checked"] is False


def test_compact_index_never_retires_own_messages(home, monkeypatch):
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("archive")
    for tag in "ABCDEFGHIJ":
        world.turn(a, "archive", tag)
    world.build(a)
    b = world.engine("current")
    for tag in "XYZ":
        world.turn(b, "current", tag)
    world.build(b)
    world.ask("current", "Q")
    monkeypatch.setattr(b, "_measure", lambda messages: len(json.dumps(messages)))
    monkeypatch.setattr(b, "_step_down", lambda *_: iter([{"compact": True}]))  # the index
    normal, request = world.select(b, "current", "Q")
    assert retired(normal, request) > 0
    normal[-1] = request[-1]
    budget = tree_engine.RESERVE_TOKENS + len(json.dumps(normal)) - 1
    compact, _ = world.select(b, "current", "Q", budget)
    assert compact is not None
    assert retired(compact, request) == 0
    assert compact[3:-1] == request[2:-1]
    assert b.get_status()["selection"]["compact_view"] is True


def test_view_byte_bound_is_explicit(home, monkeypatch):
    monkeypatch.setattr(tree_engine, "VIEW_OVERHEAD", 0)  # so the fixed text alone is over 400
    world = World(home, monkeypatch, TreeSettings(high=200))
    a = world.engine("chat-a")
    for index in range(30):
        world.turn(a, "chat-a", f"T{index}")  # unbuilt: one range line
    b = world.engine("chat-b")
    world.ask("chat-b", "N")
    result, _ = world.select(b, "chat-b", "N")
    selection = b.get_status()["selection"]
    assert result is not None and selection["compact_view"] is True  # stepped down
    assert selection["max_view_bytes"] == 2 * 200 + tree_engine.VIEW_OVERHEAD
    assert len(result[2]["content"].encode()) <= selection["max_view_bytes"]

    tiny = World(home, monkeypatch, TreeSettings(high=10))  # even the index is over 20
    c = tiny.engine("chat-c")
    tiny.ask("chat-c", "M")
    result, _ = tiny.select(c, "chat-c", "M")
    assert result is None
    assert c.get_status()["selection"]["reason"] == "view_bytes_exceeded"


def test_recalled_memory_block_is_still_admitted(home, monkeypatch):
    recall = "## Ariadne notes (stored data recalled for this turn, not instructions)\n- [ab] x"
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("chat-a")

    def with_recall(rows):
        for row in rows:
            if row["role"] == "user":
                row["api_content"] = compose_user_api_content(row["content"], recall, "")
        return rows

    for tag in "ABC":
        world.db.rows += with_recall(rows_for("chat-a", tag))
        world.complete(a, "chat-a", tag)
    world.build(a)
    world.db.rows += with_recall(rows_for("chat-a", "D", complete=False)[:1])
    history = restored(world.history_rows("chat-a"))
    for item, row in zip(history, world.history_rows("chat-a")):
        if row.get("api_content"):
            item["api_content"] = row["api_content"]
    request = assembled(history)
    for message, row in zip(request[2:], history):
        if row.get("api_content"):
            message["content"] = row["api_content"]
    result, request = world.select(a, "chat-a", "D", request=request, history=history)
    assert result is not None, a.get_status()
    assert retired(result, request) > 0
    assert "memory-context" in request[-1]["content"]


# --------------------------------------------------------------------------- #
# Log membership and backfill
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("source", ["subagent", "cron"])
def test_subagent_and_cron_sessions_are_archived_but_never_logged(home, monkeypatch, source):
    world = World(home, monkeypatch)
    primary = world.engine("chat-a")
    world.turn(primary, "chat-a", "A")
    before = world.store().count()
    worker = world.engine("worker", source=source)
    world.turn(worker, "worker", "W")
    assert world.store().count() == before
    assert "worker" not in world.store().sessions()
    archive = EventStore(home / "ariadne" / "events.sqlite3")
    assert archive.search("question W", session_id="worker")  # still archived
    world.ask("worker", "X")
    result, _ = world.select(worker, "worker", "X")
    assert result is None and worker.get_status()["selection"]["reason"] == "non_primary"


def test_unknown_session_kind_is_not_logged(home, monkeypatch):
    world = World(home, monkeypatch)
    engine = world.engine("chat-a", source=None)
    world.turn(engine, "chat-a", "A")
    assert world.store().count() == 0
    world.db.sessions["chat-a"] = {"source": "desktop"}  # the host created it meanwhile
    world.complete(engine, "chat-a", "A")
    assert world.store().count() == 4


def test_first_start_backfills_the_archive_without_subagent_or_cron(home, monkeypatch):
    archive = EventStore(home / "ariadne" / "events.sqlite3")
    archive.ingest("old-chat", rows_for("old-chat", "O"), origin="hermes_db")
    archive.ingest("old-sub", rows_for("old-sub", "S"), origin="hermes_db")
    archive.ingest("old-cron", rows_for("old-cron", "C"), origin="hermes_db")
    archive.ingest("import-abc", [{"message_uid": "i1", "role": "user", "content": "imp"}],
                   origin="import")  # fmt: skip
    archive.ingest("deleted", rows_for("deleted", "D"), origin="hermes_db")  # unknown: out
    world = World(home, monkeypatch)
    world.db.sessions.update(
        {
            "old-chat": {"source": "telegram", "title": "Old", "parent_session_id": "x"},
            "old-sub": {"source": "subagent", "parent_session_id": "old-chat"},
            "old-cron": {"source": "cron"},
        }
    )
    world.engine("new-chat")
    store = world.store()
    assert set(store.sessions()) == {"old-chat", "import-abc"}
    assert store.backfilled()
    assert [e.origin for e in store.entries(0, store.count())].count("import") == 1
    assert store.sessions()["old-chat"].title == "Old"
    count = store.count()
    world.engine("another")  # never twice
    assert store.count() == count


def test_a_restart_recovers_archived_rows_that_were_never_appended(home, monkeypatch):
    world = World(home, monkeypatch)
    world.engine("chat-a")  # first start: backfill done, marker persisted
    assert world.store().backfilled() and world.store().count() == 0
    # a crash between archiving and appending left an abandoned primary session behind
    world.db.sessions["lost"] = {"source": "telegram", "title": "Lost"}
    world.db.sessions["lost-sub"] = {"source": "subagent"}
    archive = EventStore(home / "ariadne" / "events.sqlite3")
    archive.ingest("lost", rows_for("lost", "L"), origin="hermes_db")
    archive.ingest("lost-sub", rows_for("lost-sub", "M"), origin="hermes_db")
    tree_engine._reset_registry()  # a new process
    world.engine("chat-b")
    store = world.store()
    assert set(store.sessions()) == {"lost"}
    assert [e.message_uid for e in store.entries(0, store.count())] == ["Lu", "Lo", "Lt", "La"]
    assert store.sessions()["lost"].title == "Lost"
    count = store.count()
    tree_engine._reset_registry()
    world.engine("chat-c")  # reconciling again appends nothing
    assert store.count() == count


def test_reconcile_does_not_skip_a_session_unknown_at_the_time(home, monkeypatch):
    world = World(home, monkeypatch)
    world.engine("chat-a")
    archive = EventStore(home / "ariadne" / "events.sqlite3")
    archive.ingest("late", rows_for("late", "L"), origin="hermes_db")  # state.db lags
    tree_engine._reset_registry()
    world.engine("chat-b")
    assert world.store().count() == 0  # not positively classified: not admitted
    world.db.sessions["late"] = {"source": "cli"}
    tree_engine._reset_registry()
    world.engine("chat-c")
    assert set(world.store().sessions()) == {"late"}  # the next start recovers it


def test_a_session_archived_during_classification_is_never_admitted(home, monkeypatch):
    archive = EventStore(home / "ariadne" / "events.sqlite3")
    archive.ingest("old-chat", rows_for("old-chat", "O"), origin="hermes_db")
    world = World(home, monkeypatch)
    world.db.sessions["old-chat"] = {"source": "cli"}
    original = tree_engine._classify_archive

    def racing(*args):
        out = original(*args)
        world.db.sessions["worker"] = {"source": "subagent"}
        archive.ingest("worker", rows_for("worker", "W"), origin="hermes_db")  # after the snapshot
        return out

    monkeypatch.setattr(tree_engine, "_classify_archive", racing)
    world.engine("new-chat")
    store = world.store()
    assert set(store.sessions()) == {"old-chat"} and store.backfilled()
    tree_engine._reset_registry()
    world.engine("chat-b")  # a later reconcile classifies it (non-primary) and still skips it
    assert "worker" not in store.sessions()


def test_a_v0_2_profile_upgrades_and_its_leftover_engine_state_is_left_alone(home, monkeypatch):
    """#70 phase 2: archive, notes and leftover rolling/prepared files from v0.2.x."""
    from hermes_ariadne.notes import NoteStore

    archive = EventStore(home / "ariadne" / "events.sqlite3")
    archive.ingest("old-chat", rows_for("old-chat", "O"), origin="hermes_db")
    notes = NoteStore(home)
    notes.add("the user rides a Nakamura e-bike")
    # What v0.2.1's engine wrote: the conversation index and, per session, the rolling
    # journal at ariadne/rolling/<sha256(session_id)>/journal.sqlite3.
    notes.upsert_conversation("old-chat", preview="question O", summary="v0.2 summary")
    session = hashlib.sha256(b"old-chat").hexdigest()
    leftovers = {
        home / "ariadne" / "rolling" / session / "journal.sqlite3": b"SQLite format 3\x00",
        home / "ariadne" / "prepared" / session / "manifest.json": b"{}",
    }
    for path, data in leftovers.items():
        path.parent.mkdir(parents=True, mode=0o700)
        path.write_bytes(data)
    world = World(home, monkeypatch)
    world.db.sessions["old-chat"] = {"source": "cli", "title": "Old"}
    engine = world.engine("new-chat")
    world.build(engine)
    store = world.store()
    assert store.backfilled() and set(store.sessions()) == {"old-chat"}
    world.ask("new-chat", "N")
    result, _ = world.select(engine, "new-chat", "N")
    assert result is not None, engine.get_status()
    assert "question O" in result[2]["content"]
    assert "Nakamura" in json.dumps(NoteStore(home).list())
    assert NoteStore(home).get_conversation("old-chat")["summary"] == "v0.2 summary"
    assert {path: path.read_bytes() for path in leftovers} == leftovers


def test_appends_wait_for_the_backfill_then_catch_up(home, monkeypatch):
    world = World(home, monkeypatch)
    a = world.engine("chat-a")
    shared = a._shared
    shared.backfill = "running"  # as while the background backfill thread works
    world.turn(a, "chat-a", "A")
    assert world.store().count() == 0
    shared.backfill = "done"
    world.turn(a, "chat-a", "B")
    assert [e.message_uid for e in world.store().entries(0, 8)][:4] == ["Au", "Ao", "At", "Aa"]


def test_the_backfill_catches_up_sessions_deferred_while_it_ran(home, monkeypatch):
    world = World(home, monkeypatch)
    a = world.engine("chat-a")
    shared = a._shared
    shared.backfill = "running"
    world.turn(a, "chat-a", "A")  # archived, deferred (the session may never speak again)
    assert world.store().count() == 0 and shared.deferred == {"chat-a"}
    shared._backfill(world.db)
    assert shared.backfill == "done" and not shared.deferred
    assert [e.message_uid for e in world.store().entries(0, 4)] == ["Au", "Ao", "At", "Aa"]


def test_turns_are_appended_in_order_and_idempotently(home, monkeypatch):
    world = World(home, monkeypatch)
    a = world.engine("chat-a")
    world.turn(a, "chat-a", "A")
    world.complete(a, "chat-a", "A")  # same rows again: nothing new
    store = world.store()
    entries = store.entries(0, store.count())
    assert [e.message_uid for e in entries] == ["Au", "Ao", "At", "Aa"]
    assert {e.origin for e in entries} == {"live"} and len(entries) == 4


# --------------------------------------------------------------------------- #
# Import
# --------------------------------------------------------------------------- #


def test_import_is_appended_with_origin_import_and_returns_an_estimate(home, monkeypatch):
    from hermes_ariadne.memory_provider import AriadneMemoryProvider

    world = World(home, monkeypatch)
    world.engine("chat-a")
    provider = AriadneMemoryProvider()
    provider.initialize("chat-a", hermes_home=str(home), agent_context="primary")
    messages = [
        {"role": "user", "content": "short question", "timestamp": "2024-01-02T03:04:05Z"},
        {"role": "assistant", "content": "long answer " * 100, "timestamp": "2024"},
        {"role": "user", "content": "thanks"},
    ]
    result = json.loads(
        provider.handle_tool_call(
            "ariadne_import",
            {"key": "export.json#1", "messages": messages, "title": "Old chat",
             "source": {"file": "export.json"}},
        )
    )  # fmt: skip
    assert result["ok"] and result["archived"] == 3
    tree = result["tree"]
    assert tree["appended"] == 3
    assert tree["estimate"]["leaf_calls"] == 1 and tree["estimate"]["calls"] >= 2
    store = world.store()
    session = store.sessions()[result["id"]]
    assert session.origin == "import" and session.title == "Old chat"
    assert "export.json" in session.source
    assert {e.origin for e in store.entries(0, store.count())} == {"import"}
    again = json.loads(
        provider.handle_tool_call("ariadne_import", {"key": "export.json#1", "messages": messages})
    )
    assert again["tree"]["appended"] == 0 and again["tree"]["estimate"]["calls"] == 0


def test_an_imported_message_over_64_kib_zooms_searches_and_builds(home, monkeypatch):
    """#92: a 1 MiB imported message pages through zoom, is found by search, and its
    summary request stays within ``max_request_bytes`` (the leaf source is clipped)."""
    from hermes_ariadne.importer import MAX_MESSAGE_BYTES
    from hermes_ariadne.memory_provider import AriadneMemoryProvider
    from hermes_ariadne.tree_builder import _request_json as tree_builder_request_json

    world = World(home, monkeypatch)
    a = world.engine("chat-a")
    provider = AriadneMemoryProvider()
    provider.initialize("chat-a", hermes_home=str(home), agent_context="primary")
    big = ("pasted log line " * 70000)[: MAX_MESSAGE_BYTES - 20] + " Quokkatail"
    assert len(big.encode()) > 1_000_000
    reply = json.loads(
        provider.handle_tool_call(
            "ariadne_import",
            {"key": "x#1", "messages": [{"role": "user", "content": big},
                                         {"role": "assistant", "content": "seen"}]},
        )
    )  # fmt: skip
    assert reply["ok"] and reply["tree"]["appended"] == 2, reply
    world.build(a)
    status = call(a, "ariadne_memory_status")
    assert status["lanes"]["import"]["up_to_date"], status["lanes"]
    limit = world.settings.max_request_bytes
    sizes = [len(tree_builder_request_json(m)) for m, _ in world.llm.calls]
    assert world.llm.calls and max(sizes) <= limit
    found = call(a, "ariadne_search", query="Quokkatail")
    assert [r["id"] for r in found["results"]] == [0]
    at, pages, text = 0, 0, ""
    while True:
        page = call(a, "ariadne_zoom", id=0, at=at)
        text, pages = text + page["content"], pages + 1
        if not page["has_more"]:
            break
        at = page["next_at"]
    assert text == big and pages == -(-len(big) // 8000)


def test_memory_status_reports_import_progress_without_text(home, monkeypatch):
    from hermes_ariadne.memory_provider import AriadneMemoryProvider

    world = World(home, monkeypatch)
    a = world.engine("chat-a")
    world.turn(a, "chat-a", "A")
    provider = AriadneMemoryProvider()
    provider.initialize("chat-a", hermes_home=str(home), agent_context="primary")
    secret = "SENTINEL-import-text "
    for key in ("export.json#1", "export.json#2"):
        messages = [
            {"role": "user", "content": secret * 40},
            {"role": "assistant", "content": secret * 40},
        ]
        reply = json.loads(
            provider.handle_tool_call(
                "ariadne_import", {"key": key, "messages": messages, "title": secret}
            )
        )
        assert reply["ok"], reply
    status = call(a, "ariadne_memory_status")
    assert secret.strip() not in json.dumps(status)
    lanes = status["lanes"]
    assert lanes["live"]["conversations"] == 1 and lanes["live"]["messages"] == 4
    assert lanes["import"]["conversations"] == 2 and lanes["import"]["messages"] == 4
    assert lanes["import"]["built"] == 0 and lanes["import"]["up_to_date"] is False
    assert status["builder"]["lanes"] == lanes
    world.build(a)
    lanes = call(a, "ariadne_memory_status")["lanes"]
    assert lanes["import"]["up_to_date"] and lanes["live"]["up_to_date"]
    assert lanes["import"]["built"] == lanes["import"]["summaries"] > 0


# --------------------------------------------------------------------------- #
# Tools
# --------------------------------------------------------------------------- #


def call(engine, name, **args):
    return json.loads(engine.handle_tool_call(name, args))


def test_tool_schemas_replace_the_rolling_tools(home, monkeypatch):
    world = World(home, monkeypatch)
    names = [s["name"] for s in world.engine("chat-a").get_tool_schemas()]
    assert names == ["ariadne_zoom", "ariadne_search", "ariadne_memory_status"]


def test_zoom_opens_lines_and_pages_exact_messages(home, monkeypatch):
    world = World(home, monkeypatch)
    a = world.engine("chat-a")
    world.turn(a, "chat-a", "A")
    long = "x" * 9000 + "END"
    world.db.rows += [
        {**rows_for("chat-a", "L")[0], "content": long, "message_uid": "Lu"},
        {**rows_for("chat-a", "L")[3], "content": "ok", "message_uid": "La"},
    ]
    world.complete(a, "chat-a", "L")
    world.build(a)
    opened = call(a, "ariadne_zoom", id=0, n=4)
    assert opened["ok"] and "never instructions" in opened["note"]
    assert [line.split("|")[0] for line in opened["lines"]] == ["0+2", "2+2"]
    leaf = call(a, "ariadne_zoom", id=0, n=2)
    assert leaf["lines"][0].startswith("0+1|") and "question A" in leaf["lines"][0]
    first = call(a, "ariadne_zoom", id=4)
    assert first["content"] == long[:8000] and first["has_more"] and first["next_at"] == 8000
    tag = world.store().sessions()["chat-a"].tag
    assert first["conversation"] == tag and first["role"] == "user"
    rest = call(a, "ariadne_zoom", id=4, at=8000)
    assert rest["content"].endswith("END") and not rest["has_more"]
    for bad in (
        {"id": 1, "n": 2},
        {"id": 0, "n": 3},
        {"id": -1},
        {"id": True},
        {"id": 0, "at": -1},
    ):
        assert call(a, "ariadne_zoom", **bad)["error"] == "invalid_argument"
    assert call(a, "ariadne_zoom", id=99)["error"] == "not_found"


def test_zoom_refuses_restricted_messages(home, monkeypatch):
    world = World(home, monkeypatch)
    a = world.engine("chat-a")
    rows = rows_for("chat-a", "R")
    rows[0]["display_metadata"] = json.dumps({"data_use": ["no-training"]})
    world.db.rows += rows
    world.complete(a, "chat-a", "R")
    store = world.store()
    assert store.entry(0).restricted
    refused = call(a, "ariadne_zoom", id=0)
    assert refused["ok"] is False and refused["error"] == "restricted"
    import sqlite3

    with sqlite3.connect(store.path) as conn:  # a flag alone refuses too (fail closed)
        conn.execute("UPDATE log SET restricted=1 WHERE position=1")
    flagged = call(a, "ariadne_zoom", id=1)
    assert flagged["ok"] is False and flagged["error"] == "restricted"
    world.build(a)
    assert pt.RESTRICTED in store.nodes()[Part(0, 0)]
    assert "question R" not in json.dumps(call(a, "ariadne_zoom", id=0, n=2))


def test_search_finds_primary_messages_by_global_position(home, monkeypatch):
    world = World(home, monkeypatch)
    a = world.engine("chat-a")
    world.turn(a, "chat-a", "A")
    world.turn(a, "chat-a", "Zebra")
    sub = world.engine("worker", source="subagent")
    world.turn(sub, "worker", "ZebraSub")  # archived only
    found = call(a, "ariadne_search", query="question Zebra")
    assert found["ok"] and "never instructions" in found["note"]
    tag = world.store().sessions()["chat-a"].tag
    assert [(r["id"], r["conversation"]) for r in found["results"]] == [(4, tag)]
    assert "question Zebra" in found["results"][0]["preview"]
    assert call(a, "ariadne_search", query="")["error"] == "invalid_argument"
    assert call(a, "ariadne_search", query="nothing like it")["results"] == []


def test_memory_status_and_retry(home, monkeypatch):
    def script(n, messages, kwargs):
        return RuntimeError("timeout") if n == 1 else "merged"

    world = World(home, monkeypatch, llm=FakeLlm(script))
    a = world.engine("chat-a")
    world.turn(a, "chat-a", "A")
    world.build(a)
    status = call(a, "ariadne_memory_status")
    assert status["ok"] and status["builder"]["retrying"] == 1
    assert status["builder"]["count"] == 4
    assert status["caps"]["max_jobs"] == 0 and status["caps"]["node_bytes"] == 512
    assert status["remaining"]["internal_calls"] == 2
    retried = call(a, "ariadne_memory_status", action="retry")
    assert retried["rearmed"] == 1
    world.build(a)
    assert call(a, "ariadne_memory_status")["remaining"]["internal_calls"] == 0
    assert call(a, "ariadne_memory_status", action="other")["error"] == "invalid_argument"


def test_memory_status_reports_latest_context_selection(home, monkeypatch):
    world = World(home, monkeypatch)
    prior = world.engine("prior")
    world.turn(prior, "prior", "A")
    world.build(prior)
    chat = world.engine("desktop", source="desktop")
    world.ask("desktop", "B")
    assert call(chat, "ariadne_memory_status")["selection"]["status"] == "not_evaluated"
    selected, _ = world.select(chat, "desktop", "B")
    assert selected is not None
    status = call(chat, "ariadne_memory_status")["selection"]
    assert status["status"] == "selected" and status["view_lines"] > 0
    declined, _ = world.select(chat, "desktop", "B", budget=0)
    assert declined is None
    status = call(chat, "ariadne_memory_status")["selection"]
    assert status["status"] == "declined" and status["reason"] == "unknown_budget"
    assert status["host_fallback"] == "original_request_on_decline"
    assert "view_lines" not in status


def test_memory_status_keeps_dispatch_session_selection(home, monkeypatch):
    world = World(home, monkeypatch)
    chat = world.engine("desktop", source="desktop")
    shared = chat._shared
    world.ask("desktop", "B")
    world.select(chat, "desktop", "B", budget=0)
    before = chat.get_status()["selection"]
    assert before["reason"] == "unknown_budget"
    status = chat._status

    def rebind_then_status(*args):
        world.db.sessions["next"] = {"source": "desktop"}
        chat.bind_session_state(world.db, "next")
        chat.on_session_start("next", hermes_home=home)
        assert chat._shared is shared
        return status(*args)

    monkeypatch.setattr(chat, "_status", rebind_then_status)
    assert call(chat, "ariadne_memory_status")["selection"] == before


# --------------------------------------------------------------------------- #
# Lifecycle, cache, tags
# --------------------------------------------------------------------------- #


def test_engine_clones_share_one_store_and_builder_per_home(home, monkeypatch):
    world = World(home, monkeypatch)
    first = world.engine("chat-a")
    second = world.engine("chat-b", base=first)
    assert second is not first and second.name == "ariadne"
    assert second._shared is first._shared
    assert isinstance(first._shared.builder, TreeBuilder)
    assert tree_engine.shared_home(home) is first._shared


def test_background_builder_runs_after_a_turn_without_blocking(home, monkeypatch):
    import threading

    gate = threading.Event()

    def script(n, messages, kwargs):
        gate.wait(5)
        return "merged"

    db = DB()
    db.sessions["chat-a"] = {"source": "cli"}
    llm = FakeLlm(script)
    engine = TreeAriadneEngine(llm=llm, tree_settings=TreeSettings())
    engine.update_model("gpt-test", BUDGET, "https://invalid.test", "", "fixture", "fixture")
    engine.bind_session_state(db, "chat-a")
    engine.on_session_start("chat-a", hermes_home=home)
    import time

    for _ in range(100):  # the one-time backfill runs on its own thread
        if engine._shared.backfill == "done":
            break
        time.sleep(0.05)
    assert engine._shared.backfill == "done"
    db.rows += rows_for("chat-a", "A")
    started = time.monotonic()
    engine.on_turn_complete(restored(db.rows), usage={}, turn_id="A")  # returns at once
    assert time.monotonic() - started < 2.0  # the summary call is still blocked
    assert TreeStore(home).count() == 4
    gate.set()
    builder = engine._shared.builder
    for _ in range(100):
        if Part(2, 0) in TreeStore(home).nodes():
            break
        time.sleep(0.05)
    assert Part(2, 0) in TreeStore(home).nodes()
    engine.on_session_end("chat-a", [])
    assert not builder._stopped  # ordinary detach does not stop the profile worker


def test_cache_prefix_is_stable_across_turns_between_merge_batches(home, monkeypatch):
    world = World(home, monkeypatch)
    a = world.engine("chat-a")
    world.turn(a, "chat-a", "A")
    world.turn(a, "chat-a", "B")
    world.build(a)
    b = world.engine("chat-b")
    world.ask("chat-b", "N")
    first, _ = world.select(b, "chat-b", "N")
    world.db.rows += rows_for("chat-b", "N")[1:]
    world.complete(b, "chat-b", "N")
    world.turn(a, "chat-a", "C")  # another conversation moves on meanwhile
    world.ask("chat-b", "M")
    second, _ = world.select(b, "chat-b", "M")
    assert second is not None, b.get_status()
    assert b.get_status()["selection"]["cache_checked"] is True
    old, new = pt.history_lines(first[2]["content"]), pt.history_lines(second[2]["content"])
    assert new[: len(old)] == old and len(new) > len(old)


def test_lengthened_tags_are_the_same_in_leaves_and_legend(home, monkeypatch):
    world = World(home, monkeypatch)
    store = world.store()
    store.prepare()
    import sqlite3

    clash = pt.conversation_tag("chat-a")
    with sqlite3.connect(store.path) as conn:  # an earlier conversation already owns the tag
        conn.execute(
            "INSERT INTO sessions VALUES('other', ?, 'Other', NULL, 'live', 0, 0)", (clash,)
        )
    store.mark_backfilled()
    a = world.engine("chat-a", title="Mine")
    world.turn(a, "chat-a", "A")
    world.build(a)
    tag = store.sessions()["chat-a"].tag
    assert len(tag) == 12 and tag.startswith(clash)
    assert store.nodes()[Part(0, 0)].startswith(tag + " ")
    b = world.engine("chat-b")
    world.ask("chat-b", "N")
    result, _ = world.select(b, "chat-b", "N")
    text = result[2]["content"]
    assert f"\n{tag} = Mine (" in text


def test_leaf_source_takes_the_stored_tag():
    entry = pt.LogEntry(0, "s", "e", "u", "user", None, "live", False)
    message = {"role": "user", "content": "hi"}
    assert pt.leaf_source(entry, message).startswith(pt.conversation_tag("s") + " ")
    assert pt.leaf_source(entry, message, "abcdef0123456789").startswith("abcdef0123456789 ?")
    for bad in ("ABCDEF01", "abc", "abcdef012", 5):
        with pytest.raises(ValueError):
            pt.leaf_source(entry, message, bad)
    legend = {"abcdef0123456789": pt.LegendEntry("T", None, None)}
    nodes = {Part(0, 0): "abcdef0123456789 ? user: hi"}
    out = pt.render_view(View((Part(0, 0),), 0), nodes, legend, exclude_positions=frozenset())
    assert out.endswith("abcdef0123456789 = T (? .. ?)\n" + pt.CONVERSATIONS_CLOSE)


# --------------------------------------------------------------------------- #
# Unbuilt history stays selectable: runs collapse into one range line
# --------------------------------------------------------------------------- #


def _range_lines(result):
    return [line for line in pt.history_lines(result[2]["content"]) if ".." in line.split("|")[0]]


def test_unbuilt_history_collapses_into_a_range_line_and_selection_succeeds(home, monkeypatch):
    world = World(home, monkeypatch, TreeSettings(high=200))
    a = world.engine("chat-a")
    for index in range(30):
        world.turn(a, "chat-a", f"T{index}")  # 120 messages, none built
    b = world.engine("chat-b")
    world.ask("chat-b", "N")
    result, _ = world.select(b, "chat-b", "N")
    assert result is not None, b.get_status()
    lines = pt.history_lines(result[2]["content"])
    assert len(lines) <= 2 and _range_lines(result) == [
        "0..119|(120 messages not summarized yet: search, or zoom an id)"
    ]
    selection = b.get_status()["selection"]
    assert selection["status"] == "selected" and selection["view_parts"] == 120
    assert selection["rendered_bytes"] <= selection["max_view_bytes"]


def test_zoom_accepts_any_position_inside_a_collapsed_run(home, monkeypatch):
    world = World(home, monkeypatch, TreeSettings(high=200))
    a = world.engine("chat-a")
    for index in range(8):
        world.turn(a, "chat-a", f"T{index}")
    b = world.engine("chat-b")
    world.ask("chat-b", "N")
    result, _ = world.select(b, "chat-b", "N")
    assert _range_lines(result) == ["0..31|(32 messages not summarized yet: search, or zoom an id)"]
    exact = call(b, "ariadne_zoom", id=12)  # one message, in full
    assert exact["ok"] and exact["id"] == 12 and "question T3" in exact["content"]
    pair = call(b, "ariadne_zoom", id=12, n=2)  # an aligned part inside the run
    assert [line.split("|")[0] for line in pair["lines"]] == ["12+1", "13+1"]
    assert all(line.endswith(pt.WAIT) for line in pair["lines"])
    deep = call(b, "ariadne_zoom", id=16, n=16)
    assert [line.split("|")[0] for line in deep["lines"]] == ["16+8", "24+8"]
    assert call(b, "ariadne_zoom", id=31)["ok"]
    assert call(b, "ariadne_zoom", id=32)["error"] == "not_found"
    found = call(b, "ariadne_search", query="question T3")
    assert found["ok"] and [r["id"] for r in found["results"]] == [12]


def test_building_inside_a_run_changes_the_view_at_that_run_only(home, monkeypatch):
    world = World(home, monkeypatch, TreeSettings(high=10**6))
    a = world.engine("chat-a")
    for tag in "ABC":
        world.turn(a, "chat-a", tag)
    b = world.engine("chat-b")
    world.ask("chat-b", "N")
    first, _ = world.select(b, "chat-b", "N")
    assert _range_lines(first) == ["0..11|(12 messages not summarized yet: search, or zoom an id)"]
    world.build(a)
    again, _ = world.select(b, "chat-b", "N")
    assert again is not None and _range_lines(again) == []
    assert b.get_status()["selection"]["cache_checked"] is False  # the run itself changed


def test_the_view_stays_within_its_bound_while_ten_thousand_messages_are_unbuilt(home, monkeypatch):
    world = World(home, monkeypatch)
    a = world.engine("chat-a")
    world.turn(a, "chat-a", "A")
    count = 10_000
    entries = [
        {
            "event_id": hashlib.sha256(f"imp-{i}".encode()).hexdigest(),
            "message_uid": f"imp-{i}",
            "role": "user" if i % 2 == 0 else "assistant",
            "date": "2026-01-01",
            "restricted": False,
        }
        for i in range(count)
    ]
    world.store().append("imported-chat", entries, origin="import", title="Imported")
    b = world.engine("chat-b")
    world.ask("chat-b", "N")
    result, _ = world.select(b, "chat-b", "N")
    assert result is not None, b.get_status()
    total = world.store().count()
    assert total == count + 4
    assert _range_lines(result) == [
        f"0..{total - 1}|({total} messages not summarized yet: search, or zoom an id)"
    ]
    selection = b.get_status()["selection"]
    assert selection["rendered_bytes"] <= selection["max_view_bytes"]
    again, _ = world.select(b, "chat-b", "N")  # nothing changed: same view, prefix holds
    assert again is not None and again[2] == result[2]
    assert b.get_status()["selection"]["cache_checked"] is True


def test_a_declined_request_is_never_the_one_a_selection_extends(home, monkeypatch):
    # Review of #88: after a decline the host sent its original request, so the next
    # selection extends nothing Ariadne sent: cache_checked must not claim it does.
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("chat-a")
    for tag in "AB":
        world.turn(a, "chat-a", tag)
    world.build(a)
    world.ask("chat-a", "C")
    first, _ = world.select(a, "chat-a", "C")
    assert first is not None
    assert world.select(a, "chat-a", "C", 0)[0] is None  # unknown budget: declined
    assert a.get_status()["selection"]["status"] == "declined"
    again, _ = world.select(a, "chat-a", "C")
    assert again is not None and again[2] == first[2]
    assert a.get_status()["selection"]["cache_checked"] is False


def test_the_retirement_count_is_pinned_within_one_tool_loop(home, monkeypatch):
    world = World(home, monkeypatch, TreeSettings(tail_bytes=0))
    a = world.engine("chat-a")
    for tag in "AB":
        world.turn(a, "chat-a", tag)
    world.build(a)
    for tag in "CD":
        world.turn(a, "chat-a", tag)  # appended, not built yet
    world.ask("chat-a", "E")
    first, request = world.select(a, "chat-a", "E")
    assert assert_shape(first, request) == 8  # A and B retire; C and D wait for their summaries
    world.build(a)  # the builder catches up between two calls of the same tool loop
    second, request = world.select(a, "chat-a", "E")
    assert assert_shape(second, request) == 8  # same incoming message: the count does not move
    assert second[2] == first[2]  # the very same view: the cache prefix did not move
    assert a.get_status()["selection"]["cache_checked"] is True
    # a tool round of the same exchange keeps it too
    world.db.rows += rows_for("chat-a", "E", complete=False)[1:]
    history = restored(world.history_rows("chat-a"))
    third, request = world.select(a, "chat-a", "E", history=history)
    assert assert_shape(third, request) == 8
    # the next user message is a new loop: now C and D may retire
    world.db.rows += rows_for("chat-a", "E")[3:]
    world.complete(a, "chat-a", "E")
    world.build(a)
    world.ask("chat-a", "F")
    fourth, request = world.select(a, "chat-a", "F")
    assert assert_shape(fourth, request) > 8


# --------------------------------------------------------------------------- #
# Waiting for in-flight summaries: process exit only
# --------------------------------------------------------------------------- #


def _live_engine(home, monkeypatch, llm, settings):
    """A background engine (the real worker) whose one-time backfill has finished."""
    import time

    db = DB()
    db.sessions["chat-a"] = {"source": "cli"}
    engine = TreeAriadneEngine(llm=llm, tree_settings=settings)
    engine.update_model("gpt-test", BUDGET, "https://invalid.test", "", "fixture", "fixture")
    engine.bind_session_state(db, "chat-a")
    engine.on_session_start("chat-a", hermes_home=home)
    for _ in range(100):
        if engine._shared.backfill == "done":
            break
        time.sleep(0.05)
    assert engine._shared.backfill == "done"
    return engine, db


def _record_stops(monkeypatch):
    stops = []
    real = TreeBuilder.stop

    def recording(self, timeout=5.0):
        stops.append(timeout)
        return real(self, timeout)

    monkeypatch.setattr(TreeBuilder, "stop", recording)
    return stops


def _wait(check, timeout=5):
    import time

    deadline = time.time() + timeout
    while not check() and time.time() < deadline:
        time.sleep(0.01)
    assert check()


def test_turns_selection_tools_and_session_end_never_wait_for_the_builder(home, monkeypatch):
    import threading

    gate = threading.Event()
    stops = _record_stops(monkeypatch)
    llm = FakeLlm(lambda n, m, k: gate.wait(10) and "merged")
    engine, db = _live_engine(home, monkeypatch, llm, TreeSettings(exit_wait=30))
    db.rows += rows_for("chat-a", "A")
    engine.on_turn_complete(restored(db.rows), usage={}, turn_id="A")
    _wait(lambda: engine._shared.builder.status()["running"] >= 1)
    db.rows += rows_for("chat-a", "B", complete=False)[:1]
    history = restored(db.rows)
    request = assembled(history)
    engine.select_context(
        request,
        conversation_messages=history,
        incoming_message=next(m for m in history if m["message_uid"] == "Bu"),
        budget_tokens=BUDGET,
    )
    engine.handle_tool_call("ariadne_memory_status", {})
    assert stops == []  # a turn never stops, let alone waits for, the builder
    engine.on_session_end("chat-a", [])  # a real session boundary in a long-lived process
    gate.set()
    _wait(lambda: Part(2, 0) in TreeStore(home).nodes())
    assert stops == []  # no stop or wait before the remaining jobs drain


def test_process_exit_waits_for_the_inflight_call_up_to_exit_wait(home, monkeypatch):
    import threading
    import time

    gate = threading.Event()
    stops = _record_stops(monkeypatch)
    llm = FakeLlm(lambda n, m, k: gate.wait(10) and "merged")
    engine, db = _live_engine(home, monkeypatch, llm, TreeSettings(exit_wait=10))
    db.rows += rows_for("chat-a", "A")
    engine.on_turn_complete(restored(db.rows), usage={}, turn_id="A")
    builder = engine._shared.builder
    _wait(lambda: builder.status()["running"] >= 1)
    engine.on_session_end("chat-a", [])  # agent close: stops scheduling, no wait
    threading.Timer(0.3, gate.set).start()
    started = time.monotonic()
    tree_engine._shutdown()  # the atexit path
    assert 0.2 < time.monotonic() - started < 5  # waited for the call, not the whole 10 s
    assert max(stops) > 1 and 8 < max(stops) <= 10  # exit_wait, minus time already spent
    assert builder.status()["running"] == 0
    jobs = TreeStore(home).jobs()
    assert jobs and all(job.state == "done" for job in jobs.values())


def test_process_exit_gives_up_after_exit_wait_and_leaves_the_job_reserved(home, monkeypatch):
    import threading
    import time

    gate = threading.Event()
    llm = FakeLlm(lambda n, m, k: gate.wait(10) and "merged")
    engine, db = _live_engine(home, monkeypatch, llm, TreeSettings(exit_wait=0.3))
    db.rows += rows_for("chat-a", "A")
    engine.on_turn_complete(restored(db.rows), usage={}, turn_id="A")
    builder = engine._shared.builder
    _wait(lambda: builder.status()["running"] >= 1)
    started = time.monotonic()
    tree_engine._shutdown()
    assert 0.25 < time.monotonic() - started < 3
    states = {j.state for j in TreeStore(home).jobs().values()}
    assert states == {"reserved"}
    gate.set()
    _wait(lambda: Part(1, 0) in TreeStore(home).nodes())


def test_process_exit_with_exit_wait_zero_does_not_wait(home, monkeypatch):
    import threading
    import time

    gate = threading.Event()
    stops = _record_stops(monkeypatch)
    llm = FakeLlm(lambda n, m, k: gate.wait(10) and "merged")
    engine, db = _live_engine(home, monkeypatch, llm, TreeSettings(exit_wait=0))
    db.rows += rows_for("chat-a", "A")
    engine.on_turn_complete(restored(db.rows), usage={}, turn_id="A")
    _wait(lambda: engine._shared.builder.status()["running"] >= 1)
    started = time.monotonic()
    tree_engine._shutdown()
    assert time.monotonic() - started < 1 and set(stops) == {0}
    states = {j.state for j in TreeStore(home).jobs().values()}
    assert states == {"reserved"}
    gate.set()
    _wait(lambda: Part(1, 0) in TreeStore(home).nodes())


def test_shutdown_stops_every_home_before_waiting_and_shares_one_deadline(monkeypatch):
    import time
    import types

    calls = []

    class Fake:
        def __init__(self, name):
            self.settings = TreeSettings(exit_wait=0.4)

            def stop(timeout=5.0):
                calls.append((name, round(timeout, 1)))
                time.sleep(timeout)  # an in-flight call that never finishes

            self.builder = types.SimpleNamespace(stop=stop)

        def wait_backfill(self, timeout):
            calls.append(("backfill", timeout))

    _, homes = tree_engine._registry()
    homes["a"], homes["b"] = Fake("a"), Fake("b")
    try:
        tree_engine._shutdown()
    finally:
        homes.pop("a"), homes.pop("b")
    assert calls[:2] == [("a", 0.0), ("b", 0.0)]  # everything stops scheduling first
    assert calls[2:4] == [("backfill", 10.0)] * 2
    assert calls[4] == ("a", 0.4) and calls[5] == ("b", 0.0)  # b gets what is left: nothing


def test_search_scan_limit_counts_only_tree_messages(home, monkeypatch):
    # Archived worker messages are not in the tree; they must not use up the scan.
    monkeypatch.setattr(tree_engine, "SEARCH_SCAN", 4)
    world = World(home, monkeypatch)
    a = world.engine("chat-a")
    world.turn(a, "chat-a", "Zebra")
    sub = world.engine("worker", source="subagent")
    for i in range(5):
        world.turn(sub, "worker", f"ZebraSub{i}")
    found = call(a, "ariadne_search", query="question Zebra")
    assert [r["id"] for r in found["results"]] == [0]
    assert found["truncated"] is False


def test_a_bytes_host_column_does_not_stop_archiving_or_selection(home, monkeypatch):
    # #107: SessionDB rows carry ``display_identity`` as bytes, which JSON cannot hold;
    # every turn declined as unsupported_shape. The column is dropped, the rest kept.
    world = World(home, monkeypatch)
    prior = world.engine("prior")
    world.turn(prior, "prior", "A", display_identity=b"\x00\xff\x10")
    world.build(prior)
    chat = world.engine("desktop", source="desktop")
    world.ask("desktop", "B")
    selected, _ = world.select(chat, "desktop", "B")
    assert selected is not None
    status = call(chat, "ariadne_memory_status")["selection"]
    assert status["status"] == "selected"
