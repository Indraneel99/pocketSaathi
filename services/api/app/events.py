"""In-process pub/sub that fans realtime events out to each user's open WebSockets.

Single API process (D012), so no broker. Events are best-effort: a client that falls
behind or reconnects resyncs over REST.
"""

import asyncio
import logging
import uuid
from collections import defaultdict

from pydantic import BaseModel

from app.schemas import Event, EventType

log = logging.getLogger(__name__)

QUEUE_SIZE = 500


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[uuid.UUID, set[asyncio.Queue[Event]]] = defaultdict(set)

    def subscribe(self, user_id: uuid.UUID) -> asyncio.Queue[Event]:
        q: asyncio.Queue[Event] = asyncio.Queue(maxsize=QUEUE_SIZE)
        self._subs[user_id].add(q)
        return q

    def unsubscribe(self, user_id: uuid.UUID, q: asyncio.Queue[Event]) -> None:
        subs = self._subs.get(user_id)
        if subs is None:
            return
        subs.discard(q)
        if not subs:
            del self._subs[user_id]

    def publish(self, user_id: uuid.UUID, type_: EventType, payload: BaseModel) -> None:
        event = Event(type=type_, data=payload.model_dump(mode="json"))
        for q in list(self._subs.get(user_id, ())):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                log.warning("Dropping %s event for a slow client of user %s", type_, user_id)


bus = EventBus()
