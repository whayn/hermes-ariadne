"""Hermes plugin root for Ariadne (plugin ``ariadne-memory``, installed by ``hermes plugins install``).

Registers a memory provider (``register_memory_provider``; Hermes finds it by this
directory, ``memory.provider: ariadne-memory``) and, when Hermes's LLM facade is
available, the context engine, selected by its own name (``context.engine: ariadne``).
This text must not name the engine contract: Hermes would list this directory as a
second engine choice, ``ariadne-memory``, that never selects the engine. Keep this
module free of classes: loaders scan module classes when nothing was registered.
"""


def register(ctx):
    from .src.hermes_ariadne.plugin_entry import register as _register

    return _register(ctx)
