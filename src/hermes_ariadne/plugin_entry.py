"""Combined Ariadne plugin registration (memory provider + context engine).

Hermes runs ``register(ctx)`` through three loaders, each with a different
context (verified against the installed host; see docs/plugin.md):

* the general plugin manager's full ``PluginContext`` (has ``ctx.llm``):
  registers the context engine; its memory registration is recorded inertly;
* the memory-provider loader's collector (no ``llm``): takes the provider;
* the context-engine directory collector (no ``llm``): no longer reaches this
  plugin, whose root is not marked as an engine directory (#104); should it,
  it must register nothing so the host falls back to the general manager's engine.

The plugin is named ``ariadne-memory`` (#104); the engine keeps the name
``ariadne`` that ``context.engine`` selects, so existing configs keep working.

The engine needs Hermes's LLM facade for summaries, so it is registered only
when that facade is present. Import and construction perform no I/O.

The ``ariadne`` engine is the profile memory-tree engine (``tree_engine``, issue
#54), configured by one plugin setting per limit (a v0.3 ``tree`` block still
works, see ``_tree_config``); summary calls run under the
plugin-owned auxiliary task ``ariadne_summary``. A ``rolling`` block left in the
config by v0.2.x/v0.3.0 is ignored (#70): the rolling engine no longer exists.
"""


def _facade(ctx):
    try:
        llm = getattr(ctx, "llm", None)
    except Exception:  # collectors may raise for unknown attributes
        return None
    return llm if callable(getattr(llm, "complete", None)) else None


def _register_skill(ctx):
    from pathlib import Path

    register_skill = getattr(ctx, "register_skill", None)
    if not callable(register_skill):
        return
    path = Path(__file__).parent / "skills" / "import" / "SKILL.md"
    try:
        register_skill("import", path, "Import supplied files into Ariadne memory")
    except Exception:  # a skill problem must never cost the provider or engine
        pass


def _tree_config(ctx):
    """The tree settings mapping: one plugin setting per limit (#89), over a legacy
    ``tree`` block (v0.3 configs), which still works; a flat setting wins. None when
    neither is set, so every default applies."""
    import logging
    from collections.abc import Mapping
    from dataclasses import fields

    from .tree_builder import TreeSettings

    legacy = ctx.get_config("tree", None)
    if legacy is not None and not isinstance(legacy, Mapping):
        raise ValueError("tree settings must be a mapping")
    config = dict(legacy or {})
    for spec in fields(TreeSettings):
        value = ctx.get_config(spec.name, None)
        if value is not None:
            config[spec.name] = value
    if legacy is not None:
        logging.getLogger(__name__).info(
            "ariadne: the legacy 'tree' settings block is in use; see docs/plugin.md"
        )
    return config if legacy is not None or config else None


def _status_report(home=None):
    """``(text, report)`` for the profile's tree, read from disk without writing; the report
    is None when it could not be read (the text says why, without paths or contents)."""
    from pathlib import Path

    from .explorer import status, status_text
    from .private_paths import StorageRefused
    from .tree_store import ReadOnlyTreeStore, StoreNotReady

    if home is None:
        from hermes_constants import get_hermes_home

        home = get_hermes_home()
    try:
        report = status(ReadOnlyTreeStore(Path(home).absolute()))
    except StorageRefused:
        return "Ariadne: its private storage was refused (see Storage permissions).", None
    except StoreNotReady:
        return "Ariadne: the memory tree is upgraded at the next chat; try again then.", None
    except Exception as exc:  # noqa: BLE001 - never echo paths or text
        import logging

        logging.getLogger(__name__).warning("ariadne: status unavailable (%s)", type(exc).__name__)
        return "Ariadne: status is unavailable right now.", None
    return status_text(report), report


USAGE = (
    "Usage: /ariadne-memory [status] (or /tree) - memory tree progress"
    " (summaries built, imports, retries)."
)
# ``ariadne`` is another community plugin's name and command (#104): never register it.
COMMANDS = ("ariadne-memory", "tree")
CLI_COMMAND = "ariadne-memory"


def _slash_command(raw_args=""):
    if (raw_args or "").strip() not in ("", "status"):
        return USAGE
    return _status_report()[0]


def _cli_setup(parser):
    commands = parser.add_subparsers(dest="ariadne_command")
    status = commands.add_parser("status", help="Memory tree progress")
    status.add_argument("--json", action="store_true", help="Print the counts as JSON")


def _cli_command(args):
    import json

    if getattr(args, "ariadne_command", None) not in (None, "status"):
        print(USAGE)
        return 2
    text, report = _status_report()
    if getattr(args, "json", False) and report is not None:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(text)
    return 0 if report is not None else 1


def _register_commands(ctx):
    """``/ariadne-memory`` and its alias ``/tree`` (one handler) in every chat surface,
    and ``hermes ariadne-memory status``; a host without either keeps the plugin working."""
    calls = [
        ("register_command", lambda f, n=name: f(n, _slash_command, "Memory tree progress"))
        for name in COMMANDS
    ]
    calls.append(
        (
            "register_cli_command",
            lambda f: f(CLI_COMMAND, "Ariadne memory tree", _cli_setup, _cli_command),
        )
    )
    for name, call in calls:
        register = getattr(ctx, name, None)
        if callable(register):
            try:
                call(register)
            except Exception as exc:  # a command problem must never cost the provider or engine
                import logging

                logging.getLogger(__name__).warning(
                    "ariadne: %s failed (%s)", name, type(exc).__name__
                )


def register(ctx):
    from .memory_provider import AriadneMemoryProvider

    llm = _facade(ctx)
    ctx.register_memory_provider(AriadneMemoryProvider())
    _register_skill(ctx)
    if llm is None:
        return None
    _register_commands(ctx)
    from .tree_builder import TreeSettings, register_summary_task
    from .tree_engine import TreeAriadneEngine

    tree = TreeSettings.from_config(_tree_config(ctx))
    register_task = getattr(ctx, "register_auxiliary_task", None)
    if callable(register_task):
        register_summary_task(ctx)
    engine = TreeAriadneEngine(llm=llm, tree_settings=tree)
    registration = ctx.register_context_engine(engine)
    register_idle = getattr(ctx, "register_idle_task", None)
    if callable(register_idle):

        def resume(_run):
            # Hermes invokes idle tasks in the registering profile's scope.
            from hermes_cli.config import load_config
            from hermes_constants import get_hermes_home

            if (load_config().get("context") or {}).get("engine") == engine.name:
                engine.resume_backlog(get_hermes_home())

        register_idle(
            "resume-tree", resume, interval_hours=1, min_idle_hours=0, first_run="immediate"
        )
    return registration
