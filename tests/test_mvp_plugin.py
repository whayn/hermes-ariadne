"""Combined plugin registration across the three host loader contexts."""

import ast
import importlib.util
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

if not os.environ.get("HERMES_SOURCE"):
    pytest.skip("set HERMES_SOURCE for host registration contracts", allow_module_level=True)

from agent.context_engine import ContextEngine  # noqa: E402
from agent.memory_provider import MemoryProvider  # noqa: E402


def load_root(name="_ariadne_root_under_test"):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class Facade:
    def complete(self, *args, **kwargs):  # never called during registration
        raise AssertionError("registration must not call the model")


class FullContext:
    """Shape of the general manager's PluginContext that registration uses."""

    def __init__(self, config=None):
        self.llm = Facade()
        self.config = config or {}
        self.engines, self.providers = [], []

    def get_config(self, key, default=None):
        return self.config.get(key, default)

    def register_context_engine(self, engine):
        self.engines.append(engine)

    def register_memory_provider(self, provider):
        self.providers.append(provider)


class CollectorContext:
    """Like the memory loader's collector: unknown non-register_ attributes raise."""

    def __init__(self):
        self.providers, self.engines = [], []

    def register_memory_provider(self, provider):
        self.providers.append(provider)

    def register_context_engine(self, engine):
        self.engines.append(engine)

    def __getattr__(self, attr):
        raise AttributeError(attr)


def test_root_shim_markers_and_no_classes():
    source = (ROOT / "__init__.py").read_text()
    assert "register_memory_provider" in source
    tree = ast.parse(source)
    assert not [n for n in tree.body if isinstance(n, ast.ClassDef)]
    assert not [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]


def test_root_is_a_memory_provider_directory_but_not_a_context_engine_one():
    """#104: Hermes finds a memory provider by its directory (``ariadne-memory``) and
    lists every directory that looks like a context engine as a choice. The engine is
    selected by its registered name (``ariadne``), so a listed ``ariadne-memory``
    engine would be a choice that silently falls back to the built-in compressor."""
    from plugins.context_engine import _is_context_engine_dir
    from plugins.memory import _is_memory_provider_dir

    assert _is_memory_provider_dir(ROOT)
    assert not _is_context_engine_dir(ROOT)


def test_manifest_is_explicit_standalone(tmp_path):
    import shutil

    from hermes_cli.plugins_manifest import parse_manifest_file

    manifest = parse_manifest_file(ROOT / "plugin.yaml", ROOT, "user", "")
    assert manifest.name == "ariadne-memory" and manifest.kind == "standalone"
    # Without the explicit kind, Hermes would route it to memory-only discovery.
    shutil.copy(ROOT / "__init__.py", tmp_path / "__init__.py")
    stripped = [
        ln for ln in (ROOT / "plugin.yaml").read_text().splitlines() if ln != "kind: standalone"
    ]
    (tmp_path / "plugin.yaml").write_text("\n".join(stripped) + "\n")
    assert parse_manifest_file(tmp_path / "plugin.yaml", tmp_path, "user", "").kind == "exclusive"


def test_full_context_registers_both():
    ctx = FullContext()
    load_root().register(ctx)
    (provider,), (engine,) = ctx.providers, ctx.engines
    assert isinstance(provider, MemoryProvider) and provider.name == "ariadne"
    assert isinstance(engine, ContextEngine) and engine.name == "ariadne"
    clone = engine.clone_for_agent()
    assert clone.name == "ariadne" and clone._llm is engine._llm


class CommandContext(FullContext):
    def __init__(self):
        super().__init__()
        self.commands, self.cli = {}, {}

    def register_command(self, name, handler, description=""):
        assert name not in self.commands
        self.commands[name] = handler

    def register_cli_command(self, name, help, setup_fn, handler_fn=None, description=""):
        self.cli[name] = (setup_fn, handler_fn)


def test_status_command_and_cli_read_the_profile_tree(tmp_path, monkeypatch, capsys):
    import argparse
    import json

    from hermes_ariadne.importer import Importer

    home = tmp_path / "profile"
    home.mkdir(mode=0o700)
    monkeypatch.setattr("hermes_constants.get_hermes_home", lambda: home)
    ctx = CommandContext()
    load_root().register(ctx)
    status = ctx.commands["ariadne-memory"]
    assert status("") == status("status")
    assert status("").startswith("Ariadne memory tree: 0 messages")
    assert status("bogus").startswith("Usage: /ariadne-memory [status] (or /tree)")
    assert not (home / "ariadne").exists()  # reading never creates the store

    Importer(home).import_batch("k", [{"role": "user", "content": "SENTINEL-c0de"}])
    assert "Imports: 1 conversations, 0/1 messages" in status("")
    setup, handler = ctx.cli["ariadne-memory"]
    parser = argparse.ArgumentParser()
    setup(parser)
    assert handler(parser.parse_args(["status", "--json"])) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["messages"] == 1 and report["lanes"]["import"]["messages"] == 1
    assert "SENTINEL-c0de" not in json.dumps(report)
    assert handler(parser.parse_args([])) == 0
    assert capsys.readouterr().out.startswith("Ariadne memory tree: 1 messages")

    with open(home / "ariadne" / "tree.sqlite3", "r+b") as f:
        f.seek(68)  # PRAGMA application_id lives at offset 68
        f.write(b"\0\0\0\7")
    assert status("") == "Ariadne: its private storage was refused (see Storage permissions)."
    assert handler(parser.parse_args(["status"])) == 1


def test_commands_are_ariadne_memory_and_tree_never_the_other_plugins_names():
    """#104: ``/ariadne`` and ``hermes ariadne`` belong to an unrelated plugin named
    ``ariadne``; ``/tree`` is a short alias of ``/ariadne-memory`` (same handler)."""
    import hermes_cli.commands as commands

    # the pinned CI Hermes has no retired commands; newer ones check those too
    retired = getattr(commands, "retired_command", lambda name: None)
    ctx = CommandContext()
    load_root().register(ctx)
    assert set(ctx.commands) == {"ariadne-memory", "tree"}
    assert ctx.commands["tree"] is ctx.commands["ariadne-memory"]
    assert set(ctx.cli) == {"ariadne-memory"}
    for name in ctx.commands:  # Hermes skips a plugin command that shadows a built-in one
        assert commands.resolve_command(name) is None and retired(name) is None


def test_commands_need_the_full_context():
    calls = []

    class Collector(CollectorContext):
        def register_command(self, *args, **kwargs):
            calls.append(args)

        register_cli_command = register_command

    load_root().register(Collector())
    assert calls == []


@pytest.mark.parametrize("start_fails", [False, True])
def test_idle_task_resumes_existing_tree_without_a_chat(tmp_path, monkeypatch, start_fails):
    import os
    import sqlite3
    import threading
    from types import SimpleNamespace

    from hermes_ariadne.importer import Importer
    from hermes_ariadne.tree import Part
    from hermes_ariadne.tree_store import TreeStore

    class IdleContext(FullContext):
        def register_idle_task(self, name, callback, **schedule):
            assert name == "resume-tree"
            assert schedule == dict(interval_hours=1, min_idle_hours=0, first_run="immediate")
            self.idle = callback

    home = tmp_path / "profile"
    home.mkdir(mode=0o700)
    monkeypatch.setattr("hermes_constants.get_hermes_home", lambda: home)
    config = {"context": {"engine": "compressor"}}
    monkeypatch.setattr("hermes_cli.config.load_config", lambda: config)
    ctx = IdleContext()
    started = threading.Event()

    class RecordingFacade(Facade):
        def complete(self, *args, **kwargs):
            started.set()
            return SimpleNamespace(text="summary")

    ctx.llm = RecordingFacade()
    Importer(home).import_batch(
        key="synthetic", title="Synthetic", messages=[{"role": "user", "content": "a" * 800}]
    )
    root = load_root()
    root.register(ctx)
    engine = ctx.engines[0]
    module = sys.modules[type(engine).__module__]
    assert engine._shared is None and not started.is_set()
    ctx.idle(None)
    assert module.shared_home(home) is None
    config["context"]["engine"] = "ariadne"
    store = TreeStore(home)
    part = Part(0, 0)
    assert store.reserve(part, 10, f"{os.getpid()}:old", max_jobs=0, max_total_bytes=0)
    if start_fails:

        def unavailable(*args):
            raise sqlite3.OperationalError("database is locked")

        with monkeypatch.context() as patch:
            patch.setattr(module.TreeStore, "stale_reserved", unavailable)
            with pytest.raises(sqlite3.OperationalError, match="database is locked"):
                ctx.idle(None)
        assert not started.is_set()
        assert module.shared_home(home).users == 0
    ctx.idle(None)
    assert started.wait(5)
    builder = module.shared_home(home).builder
    builder.stop(timeout=5)
    assert part in store.nodes()
    assert store.jobs()[part].attempts == 2  # the lost call was asked again
    assert engine._shared is None


def test_collector_without_llm_registers_provider_only():
    ctx = CollectorContext()
    load_root().register(ctx)
    assert len(ctx.providers) == 1 and ctx.engines == []


def test_real_engine_directory_collector_registers_nothing():
    from plugins.context_engine import _EngineCollector

    collector = _EngineCollector(engine_name="ariadne")
    load_root().register(collector)
    assert collector.engine is None


def test_engine_is_the_tree_engine_and_registers_the_summary_task():
    from hermes_ariadne.tree_builder import TASK

    class AuxContext(FullContext):
        def __init__(self, config=None):
            super().__init__(config)
            self.tasks = []

        def register_auxiliary_task(self, key, **kwargs):
            self.tasks.append((key, kwargs))

    ctx = AuxContext({"tree": {"high": 64000, "tail_bytes": 1024}})
    load_root().register(ctx)
    (engine,) = ctx.engines
    assert type(engine).__name__ == "TreeAriadneEngine"
    assert engine._tree_settings.high == 64000 and engine._tree_settings.tail_bytes == 1024
    assert [key for key, _ in ctx.tasks] == [TASK]
    names = [s["name"] for s in engine.get_tool_schemas()]
    assert names == ["ariadne_zoom", "ariadne_search", "ariadne_memory_status"]


def _settings(config):
    ctx = FullContext(config)
    load_root().register(ctx)
    (engine,) = ctx.engines
    return engine._tree_settings


def test_each_setting_is_its_own_labelled_field():
    """#89: one ``tree`` dict rendered as a JSON box; Hermes renders flat keys as fields."""
    from dataclasses import asdict, fields

    from hermes_cli.plugins_manifest import parse_manifest_file

    from hermes_ariadne.tree_builder import TreeSettings

    schema = parse_manifest_file(ROOT / "plugin.yaml", ROOT, "user", "").config_schema
    defaults = asdict(TreeSettings())
    assert sorted(schema) == sorted(f.name for f in fields(TreeSettings))
    assert list(schema)[:3] == ["tail_bytes", "high", "jobs"]  # most used first
    for key, spec in schema.items():
        assert spec["type"] == ("number" if key == "exit_wait" else "int"), key
        assert spec["default"] == defaults[key], key
        assert spec["label"] and spec["label"] != key, key
        assert spec["description"], key
    labels = [spec["label"] for spec in schema.values()]
    assert len(set(labels)) == len(labels)  # each field can be told apart


def test_hermes_shows_the_saved_value_of_each_field(monkeypatch):
    import hermes_cli.config
    from hermes_cli.plugins_settings import plugin_settings_fields  # a package since 0.23.5

    config = {"plugins": {"entries": {"ariadne-memory": {"settings": {"jobs": 16}}}}}
    monkeypatch.setattr(hermes_cli.config, "load_config_readonly", lambda: config)
    shown = {f["key"]: f for f in plugin_settings_fields("ariadne-memory", ROOT)}
    assert shown["jobs"]["type"] == "number" and shown["jobs"]["value"] == 16
    assert shown["jobs"]["label"] == "Summary calls at once"
    assert shown["high"]["value"] == 128000  # unset: its default


def test_flat_settings_configure_the_engine():
    settings = _settings({"jobs": 16, "tail_bytes": 0, "exit_wait": 2.5})
    assert (settings.jobs, settings.tail_bytes, settings.exit_wait) == (16, 0, 2.5)


def test_a_legacy_tree_block_still_works_and_flat_settings_win():
    settings = _settings({"tree": {"jobs": 8, "high": 64000}, "jobs": 16})
    assert (settings.jobs, settings.high) == (16, 64000)


@pytest.mark.parametrize("value", [0, 65, True, "8", 4.5])
def test_an_invalid_flat_setting_refuses_the_engine_and_names_it(value):
    with pytest.raises((TypeError, ValueError), match="jobs"):
        load_root().register(FullContext({"jobs": value}))


@pytest.mark.parametrize("tree", [{"unknown_limit": 1}, {"high": 0}, {"jobs": True}, "x"])
def test_invalid_tree_config_refuses_engine(tree):
    with pytest.raises((TypeError, ValueError)):
        load_root().register(FullContext({"tree": tree}))


def test_a_leftover_rolling_config_block_is_ignored():
    """v0.2.x/v0.3.0 configs may still carry ``rolling``; the engine no longer has one."""
    ctx = FullContext({"rolling": {"unknown_limit": 1, "timeout": 0}})
    load_root().register(ctx)
    assert len(ctx.engines) == 1


def test_each_registration_builds_fresh_instances():
    a, b = FullContext(), FullContext()
    load_root().register(a)
    load_root("_ariadne_root_second").register(b)
    assert a.providers[0] is not b.providers[0]
    assert a.engines[0] is not b.engines[0]
