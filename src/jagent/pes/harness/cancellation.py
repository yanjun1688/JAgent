"""Cooperative cancellation bridge for PES tool execution."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_CANCEL_EVENT: ContextVar[threading.Event | None] = ContextVar("jagent_cancel_event", default=None)


def current_cancel_event() -> threading.Event | None:
    """Return the active cooperative cancellation event for the current context."""
    return _CANCEL_EVENT.get()


def is_cancelled(cancel: threading.Event | None = None) -> bool:
    """Return True if the explicit or context-bound cancellation event is set."""
    ev = cancel if cancel is not None else _CANCEL_EVENT.get()
    return ev is not None and ev.is_set()


@contextmanager
def bind_cancel_event(cancel: threading.Event | None) -> Iterator[None]:
    """Bind a cancellation event to the current execution context."""
    if cancel is None:
        yield
        return
    token = _CANCEL_EVENT.set(cancel)
    try:
        yield
    finally:
        _CANCEL_EVENT.reset(token)
