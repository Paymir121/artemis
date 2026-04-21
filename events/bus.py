from collections.abc import Callable
from events.event_types import Event


class EventBus:
    def __init__(self, on_post: Callable[["Event"], None] | None = None):
        self._events: list[Event] = []
        self._on_post = on_post

    def post(self, event: Event) -> None:
        self._events.append(event)
        if self._on_post is not None:
            try:
                self._on_post(event)
            except Exception:
                pass

    def all(self) -> list[Event]:
        return list(self._events)

    def by_kind(self, kind: str) -> list[Event]:
        return [e for e in self._events if e.kind == kind]
