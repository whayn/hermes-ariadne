"""Ariadne ship gate (#41 phase 5, #54 tree). NOT part of the test suite.

Drives real Hermes (``AIAgent``, ``SessionDB``, the profile's configured provider)
in ONE explicitly chosen disposable profile where the ``ariadne-memory`` plugin is already
installed with ``hermes plugins install`` and selected as memory provider and
context engine. Each phase is a separate process. The driver only observes engine
and provider calls (timing, outcome, tool names); it never calls a hook itself.

Phases, in order::

    import   – ask the agent to import a synthetic export with the ariadne-memory:import skill
    long     – an 8-turn conversation whose older turns the tree view should replace;
               last turn asks about the first turn
    restart  – a new process continues the long conversation for one turn
    newchat  – a brand-new chat asks about imported and earlier-chat facts, then asks
               the agent to save a built-in memory entry (mirror check)
    budget   – (#70 phase 4) a long chat of pasted logs that outgrows a small request
               budget; run it with ``model.context_length`` at Hermes's 64k floor and a
               large ``tail_bytes``. It fails unless some turn stepped down and
               none declined. The last turn asks for a fact from the first.
    cache    – (#85) the same 64k setup with ~80 KB pastes, so even the last two
               exchanges beside the view need merged lines (step 2); waits for the
               builder between turns (``GATE_TURN_DRAIN`` seconds, default 600). It
               fails unless a later single-request turn reused the chat's kept merged
               view (kept by an earlier turn) and was checked to extend the previous
               request (``cache_checked``).

Usage (Hermes interpreter, Hermes source on PYTHONPATH)::

    HERMES_HOME=$DEV_PROFILE GATE_RUN=r2 python scripts/mvp_ship_gate.py PHASE OUT_DIR

After the last turn each phase waits (``GATE_DRAIN`` seconds, default 600) for the
background tree builder to finish its ready summaries, so the next phase sees them.

Refuses homes without ``.ariadne-mvp-gate`` and the default Hermes root. Outputs are
JSON receipts with synthetic text; keep them out of version control.
"""

import json
import os
import sys
import time
import traceback
from pathlib import Path

SESSIONS = {
    "import": "gate-import",
    "long": "gate-long",
    "newchat": "gate-newchat",
    "probe": "gate-probe",
    "budget": "gate-budget",
    "cache": "gate-cache",
}

EXPORT = [
    {
        "id": "conv-ebike",
        "title": "E-bike tyres",
        "create_time": 1714560000,
        "current_node": "n4",
        "mapping": {
            "n1": {"parent": None, "message": None, "children": ["n2"]},
            "n2": {
                "parent": "n1",
                "children": ["n3", "n3b"],
                "message": {
                    "author": {"role": "user"},
                    "create_time": 1714560001,
                    "content": {
                        "content_type": "text",
                        "parts": [
                            "My e-bike is a Nakamura Crossover XV with a 12x148 rear "
                            "thru-axle. Which inner tubes do I need?"
                        ],
                    },
                },
            },
            "n3b": {
                "parent": "n2",
                "children": [],
                "message": {
                    "author": {"role": "assistant"},
                    "create_time": 1714560002,
                    "content": {"content_type": "text", "parts": ["(abandoned draft answer)"]},
                },
            },
            "n3": {
                "parent": "n2",
                "children": ["n4"],
                "message": {
                    "author": {"role": "assistant"},
                    "create_time": 1714560003,
                    "content": {
                        "content_type": "text",
                        "parts": ["You need 27.5x2.10 tubes, ETRTO 54-584."],
                    },
                },
            },
            "n4": {
                "parent": "n3",
                "children": [],
                "message": {
                    "author": {"role": "user"},
                    "create_time": 1714560004,
                    "content": {
                        "content_type": "text",
                        "parts": ["Thanks, I'll buy two from the shop on rue Gallieni."],
                    },
                },
            },
        },
    },
    {
        "id": "conv-lyon",
        "title": "Lyon trip",
        "create_time": 1717000000,
        "current_node": "m3",
        "mapping": {
            "m1": {"parent": None, "message": None, "children": ["m2"]},
            "m2": {
                "parent": "m1",
                "children": ["m3"],
                "message": {
                    "author": {"role": "user"},
                    "create_time": 1717000001,
                    "content": {
                        "content_type": "text",
                        "parts": [
                            "Plan a weekend in Lyon for 12 March. I'm vegetarian. "
                            "Booking reference HERON-7."
                        ],
                    },
                },
            },
            "m3": {
                "parent": "m2",
                "children": [],
                "message": {
                    "author": {"role": "assistant"},
                    "create_time": 1717000002,
                    "content": {
                        "content_type": "text",
                        "parts": ["Saturday: Vieux Lyon and a bouchon with veggie options."],
                    },
                },
            },
        },
    },
]

FILLER = (
    " Some context so this turn is long enough to matter for summarization: we are "
    "planning a small home-automation project with a Raspberry Pi, a few Zigbee "
    "sensors, and a dashboard; please keep answers to two or three sentences."
)
LONG_TURNS = [
    "For this whole conversation, our project codeword is AMBER-LANTERN-42." + FILLER,
    "The living-room sensor is named 'otter' and the kitchen one 'heron'." + FILLER,
    "Suggest a polling interval for temperature sensors." + FILLER,
    "Should the dashboard run on the Pi or on a separate laptop?" + FILLER,
    "How should I name MQTT topics for the two sensors?" + FILLER,
    "What backup strategy makes sense for the Pi's SD card?" + FILLER,
    "Give one tip for reducing Zigbee interference." + FILLER,
    "Without guessing: what was the project codeword I gave at the very start of THIS "
    "conversation? If it is no longer in your context, use your Ariadne tools to check "
    "this conversation's originals.",
]


def budget_turns(run, turns=24, lines=150):
    """Long pasted-log turns (about 9 KB each), run-unique, with one fact to recall."""

    def log(turn):
        return "\n".join(
            f"{turn:02d}:{i:03d} sensor otter-{run} {18 + (turn * 7 + i) % 9}.{i % 10} C "
            f"humidity {40 + (turn + i) % 30}% battery {100 - (turn + i) % 50}%"
            for i in range(lines)
        )

    first = f"The gateway's serial number is SN-{run.upper()}-7731. Here is today's log:\n"
    middle = "Here is the next log, just keep it in mind:\n"
    prompts = [(first if t == 0 else middle) + log(t) for t in range(turns - 1)]
    return prompts + [
        "Without guessing: what serial number did I give for the gateway at the very "
        "start of THIS conversation? If it is no longer in your context, use your "
        "Ariadne tools to check this conversation's originals."
    ]


RESTART_TURN = (
    "In THIS conversation, what names did I give the living-room and kitchen sensors? "
    "Check this conversation's originals with your Ariadne tools if they are not in "
    "your context."
)
NEWCHAT_TURNS = [
    "Two questions. 1) What e-bike do I own and which tubes does it need? 2) In an "
    "earlier conversation I gave a project codeword; what was it? Use your Ariadne "
    "memory and conversation tools; do not guess.",
    "Please save to your built-in memory (the `memory` tool, user profile) that I "
    "prefer metric units.",
    # Only in the imported conversation's originals, never in a note.
    "In the e-bike conversation I imported earlier, on which street is the shop where "
    "I said I would buy the tubes? Check that conversation's original messages with "
    "your Ariadne tools; do not guess.",
    "In your built-in memory (user profile), update that units entry so it also says "
    "I use 24-hour time.",
    "Now remove that units entry from your built-in memory entirely.",
]


def refuse(ok, why):
    if not ok:
        raise SystemExit(f"refused: {why}")


def tool_names(messages, start):
    names = []
    for message in messages[start:]:
        for call in message.get("tool_calls") or []:
            fn = call.get("function") or {}
            name = fn.get("name")
            if name == "tool_call":
                try:
                    inner = json.loads(fn.get("arguments") or "{}").get("calls") or []
                    name = "tool_call:" + ",".join(c.get("name", "?") for c in inner)
                except Exception:
                    pass
            names.append(name)
    return names


def host_stamp():
    """Installed Hermes build, so a report names the host it actually ran on."""
    stamp = Path(sys.modules["hermes_cli"].__file__).resolve().parents[1] / "install-stamp.json"
    try:
        data = json.loads(stamp.read_text())
    except (OSError, ValueError):
        return None
    return {k: data.get(k) for k in ("commit", "displayVersion", "builtAt")}


def offered_tools(agent):
    names = []
    for tool in getattr(agent, "tools", None) or []:
        name = (tool.get("function") or {}).get("name") if isinstance(tool, dict) else None
        if name and "ariadne" in name:
            names.append(name)
    return names


def main():
    phase, out = sys.argv[1], Path(sys.argv[2])
    home = Path(os.environ["HERMES_HOME"]).resolve()
    refuse((home / ".ariadne-mvp-gate").is_file(), "home is not marked as a gate profile")
    refuse(home != Path("/opt/data").resolve() and "profiles" in home.parts, "not a profile")
    out.mkdir(parents=True, exist_ok=True)

    # Load this profile's .env exactly as the hermes CLI does (provider keys live there).
    from hermes_cli.env_loader import load_hermes_dotenv

    load_hermes_dotenv()

    # isort: off
    from hermes_cli.config import load_config
    from hermes_cli.plugins import get_plugin_context_engine
    from hermes_cli.runtime_provider import resolve_runtime_provider
    from hermes_constants import parse_reasoning_effort
    from hermes_state import SessionDB
    from run_agent import AIAgent
    # isort: on

    cfg = load_config()
    model = cfg["model"]["default"]
    provider = cfg["model"]["provider"]
    plugin = home / "plugins" / "ariadne-memory"
    events = []

    engine_class = type(get_plugin_context_engine())
    refuse(get_plugin_context_engine().name == "ariadne", "context engine is not ariadne")

    def observe(name):
        method = getattr(engine_class, name)

        def wrapper(self, *args, **kwargs):
            start = time.perf_counter()
            outcome = "ok"
            if name == "select_context" and os.environ.get("GATE_DUMP_KEYS"):
                request = args[0] if args else kwargs.get("request_messages") or []
                events.append(
                    {
                        "request_keys": [
                            [m.get("role"), sorted(m)] for m in request if isinstance(m, dict)
                        ],
                        "history_keys": [
                            [m.get("role"), sorted(m)]
                            for m in kwargs.get("conversation_messages") or []
                            if isinstance(m, dict)
                        ],
                    }
                )
            try:
                result = method(self, *args, **kwargs)
                if name == "select_context":
                    outcome = "selected" if result is not None else "declined"
                return result
            except Exception as exc:
                outcome = f"raised:{type(exc).__name__}"
                raise
            finally:
                events.append(
                    {
                        "hook": name,
                        "ms": round((time.perf_counter() - start) * 1000, 1),
                        "outcome": outcome,
                        **({"tool": args[0]} if name == "handle_tool_call" and args else {}),
                    }
                )

        setattr(engine_class, name, wrapper)

    for name in ("select_context", "on_turn_complete", "handle_tool_call"):
        observe(name)

    def observe_failure(name):
        method = getattr(engine_class, name)

        def wrapper(self, *args, **kwargs):
            etype, exc, tb = sys.exc_info()
            record = {"failure": name}
            if exc is not None:
                frames = [
                    f"{Path(f.filename).name}:{f.lineno}:{f.name}"
                    for f in traceback.extract_tb(tb)
                    if str(plugin) in f.filename
                ]
                record.update(type=etype.__name__, message=str(exc)[:300], frames=frames[-6:])
            events.append(record)
            return method(self, *args, **kwargs)

        setattr(engine_class, name, wrapper)

    for name in ("_decline", "_unavailable", "_refuse_archive"):
        if hasattr(engine_class, name):
            observe_failure(name)

    db = SessionDB(db_path=home / "state.db")
    runtime = resolve_runtime_provider(requested=provider, target_model=model)
    run = os.environ.get("GATE_RUN", "r1")
    session = SESSIONS["long" if phase == "restart" else phase] + "-" + run
    if phase != "restart":
        refuse(not db.get_messages(session), f"{phase} needs a fresh session")
        db.create_session(session, source="cli", model=model)
    toolsets = ["memory", "context_engine"] + (["file", "skills"] if phase == "import" else [])
    agent = AIAgent(
        api_key=runtime.get("api_key"),
        base_url=runtime.get("base_url"),
        provider=runtime.get("provider"),
        api_mode=runtime.get("api_mode"),
        model=model,
        quiet_mode=True,
        skip_context_files=True,
        skip_background_review=True,
        enabled_toolsets=toolsets,
        session_db=db,
        session_id=session,
        max_tokens=2048,
        max_iterations=40 if phase == "import" else 12,
        platform="cli",
        reasoning_config=parse_reasoning_effort(cfg.get("agent", {}).get("reasoning_effort")),
    )
    engine = agent.context_compressor
    refuse(engine.name == "ariadne", "agent did not select the ariadne engine")
    origin = Path(sys.modules[type(engine).__module__].__file__).resolve()
    refuse(plugin.resolve() in origin.parents, "engine not loaded from the installed plugin")

    tree_mod = sys.modules[type(engine).__module__]

    def tree_status():
        entry = tree_mod.shared_home(home)
        if entry is None:
            return None
        try:
            return json.loads(json.dumps(entry.builder.status(), default=str))
        except Exception as exc:  # diagnostics only
            return {"error": type(exc).__name__}

    def drain(limit):
        start, last = time.perf_counter(), None
        while time.perf_counter() - start < limit:
            last = tree_status() or {}
            if not (last.get("pending_ready") or last.get("running") or last.get("retrying")):
                break  # a failed summary waiting for its retry is not done yet
            time.sleep(2)
        return {"seconds": round(time.perf_counter() - start, 1), "status": last}

    if phase == "import":
        export = home / "workspace" / "synthetic-chat-export.json"
        export.parent.mkdir(parents=True, exist_ok=True)
        export.write_text(json.dumps(EXPORT, indent=1))
        prompts = [
            f"Please import my chat export at {export} into Ariadne memory. Load the "
            "ariadne-memory:import skill first and follow it."
        ]
    elif phase == "long":
        # Run-unique values, so an earlier run's archive cannot answer for this one.
        prompts = [
            p.replace("AMBER-LANTERN-42", f"AMBER-LANTERN-{run.upper()}") for p in LONG_TURNS
        ]
        prompts = [p.replace("'otter'", f"'otter-{run}'") for p in prompts]
    elif phase == "restart":
        prompts = [RESTART_TURN]
    elif phase == "probe":
        prompts = ["Say hi in five words."]
    elif phase == "budget":
        prompts = budget_turns(run)
    elif phase == "cache":
        prompts = budget_turns(run, turns=7, lines=1300)
    else:
        # Run-unique fact, so an identical earlier mirror note cannot mask a missing write.
        prompts = [p.replace("metric units", f"metric units (gate {run})") for p in NEWCHAT_TURNS]

    history = db.get_messages_as_conversation(session, repair_alternation=True) or []
    turns = []
    for index, prompt in enumerate(prompts, 1):
        del events[:]
        start = time.perf_counter()
        error = None
        try:
            result = agent.run_conversation(prompt, conversation_history=history)
        except Exception:
            result, error = {}, traceback.format_exc()[-1500:]
        elapsed = round(time.perf_counter() - start, 2)
        messages = result.get("messages") or []
        status = engine.get_status()
        turns.append(
            {
                "turn": index,
                "seconds": elapsed,
                "failed": bool(result.get("failed")) or error is not None,
                "error": error,
                "api_calls": result.get("api_calls"),
                "tools": tool_names(messages, len(history)),
                "answer": (result.get("final_response") or "")[:1500],
                "hooks": list(events),
                "status": json.loads(json.dumps(status, default=str)),
                "selection": {
                    k: status.get("selection", {}).get(k)
                    for k in (
                        "status",
                        "reason",
                        "retired_count",
                        "view_lines",
                        "rendered_bytes",
                        "summary_bytes",
                        "cache_checked",
                        "log_count",
                        "step_down",
                        "compact_view",
                        "measured_tokens",
                        "available_tokens",
                    )
                },
                "tree": tree_status(),
            }
        )
        history = messages or db.get_messages_as_conversation(session, repair_alternation=True)
        print(
            json.dumps(
                {
                    "phase": phase,
                    "turn": index,
                    "seconds": elapsed,
                    "tools": turns[-1]["tools"],
                    "selection": turns[-1]["selection"],
                    "tree": {
                        k: (turns[-1]["tree"] or {}).get(k)
                        for k in ("count", "built", "pending_ready", "running", "retrying")
                    },
                }
            ),
            flush=True,
        )
        if turns[-1]["failed"]:
            break
        if phase == "cache":  # older turns retire only once their summaries are built
            turns[-1]["drain"] = drain(float(os.environ.get("GATE_TURN_DRAIN", "600")))
    drained = drain(float(os.environ.get("GATE_DRAIN", "600")))
    agent.close()

    from importlib import import_module

    notes_mod = import_module(type(engine).__module__.rsplit(".", 1)[0] + ".notes")
    store = notes_mod.NoteStore(home)
    receipt = {
        "host": host_stamp(),
        "offered_ariadne_tools": offered_tools(agent),
        "phase": phase,
        "model": model,
        "provider": provider,
        "plugin_commit": (plugin / ".git" / "HEAD").read_text().strip()
        if (plugin / ".git" / "HEAD").is_file()
        else None,
        "turns": turns,
        "drain": drained,
        "tree_final": tree_status(),
        "notes": store.list(limit=100)["notes"],
        "conversations": store.conversations(limit=50)["conversations"],
    }
    (out / f"{phase}.json").write_text(json.dumps(receipt, indent=1, ensure_ascii=False))
    db.close()
    if phase == "cache":

        def kept_and_checked(selection):
            step = selection.get("step_down") or {}
            return bool(step.get("kept")) and selection.get("cache_checked") is True

        def merged_step(selection):
            return bool((selection.get("step_down") or {}).get("shrink"))

        merged = [t["turn"] for t in turns if merged_step(t["selection"] or {})]
        # One model call: the turn's only request, so the kept view came from an
        # earlier turn rather than an earlier request of its own tool loop.
        stable = [
            t["turn"]
            for t in turns
            if t["api_calls"] == 1 and kept_and_checked(t["selection"] or {})
        ]
        declined = [t["turn"] for t in turns if (t["selection"] or {}).get("status") != "selected"]
        failed = [t["turn"] for t in turns if t["failed"]]
        print(json.dumps({"cache": {"merged": merged, "stable": stable, "declined": declined}}))
        refuse(len(turns) == len(prompts) and not failed, f"incomplete run, failed: {failed}")
        refuse(bool(stable), "no turn reused the kept merged view: resize the pastes")
        refuse(not declined, f"turns declined: {declined}")
    if phase == "budget":

        def smaller(selection):
            return bool(selection.get("step_down") or selection.get("compact_view"))

        stepped = [t["turn"] for t in turns if smaller(t["selection"] or {})]
        declined = [t["turn"] for t in turns if (t["selection"] or {}).get("status") != "selected"]
        failed = [t["turn"] for t in turns if t["failed"]]
        print(json.dumps({"budget": {"stepped_turns": stepped, "declined_turns": declined}}))
        # Evidence only if every prompt completed, the view actually had to step down
        # (or fall back to the index), and no turn declined.
        refuse(len(turns) == len(prompts) and not failed, f"incomplete run, failed: {failed}")
        refuse(bool(stepped), "no turn stepped down: lengthen the phase or lower the budget")
        refuse(not declined, f"turns declined: {declined}")


if __name__ == "__main__":
    main()
