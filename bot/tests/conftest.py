"""Shared pytest fixtures for the bot test suite."""

import importlib
import pkgutil

import pytest


@pytest.fixture(autouse=True)
def _detach_handler_routers():
    """Detach handler routers from their Dispatcher after each test.

    ``bot.handlers.*`` modules define module-level singleton ``router``
    objects, and aiogram only allows a ``Router`` to be attached to a single
    parent for its whole lifetime (see ``Router.parent_router``'s setter,
    which raises once ``_parent_router`` is set). Several tests call
    ``build_dispatcher()``, which attaches these same singletons to a fresh
    ``Dispatcher`` every time; without detaching between tests, the second
    call in the process raises
    "RuntimeError: Router is already attached to <Dispatcher ...>".

    The package is walked rather than listed by hand: a hand-written list goes
    stale the moment a handler module is added, and the failure it produces
    ("Router is already attached") points at the wrong file.

    aiogram exposes no public "detach" API, so this resets the private
    ``_parent_router`` link directly; production code (``bot/factory.py``)
    is unaffected since it only ever builds one Dispatcher per process.
    """
    yield
    import bot.handlers as handlers_pkg

    for info in pkgutil.iter_modules(handlers_pkg.__path__):
        router = getattr(importlib.import_module(f"bot.handlers.{info.name}"), "router", None)
        parent = getattr(router, "parent_router", None)
        if parent is not None:
            parent.sub_routers.remove(router)
            router._parent_router = None  # noqa: SLF001 - aiogram has no public detach API
