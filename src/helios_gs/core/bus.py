"""Thread-safe publish/subscribe message bus.

Design goals:

* **Publishers never block.** Each subscriber owns a bounded queue. When a
  slow consumer's queue is full the *oldest* message is dropped and counted,
  so a stalled UI can never back-pressure a radio reader thread.
* **Cheap fan-out.** Topic -> subscriber matching is cached, so the hot path
  of ``publish`` is a dict lookup plus one locked ``deque.append`` per
  matching subscriber.
* **Simple patterns.** Subscriptions use shell-style wildcards
  (``telemetry.*``, ``*``, ``position.fw_*``) via :func:`fnmatch.fnmatchcase`.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from fnmatch import fnmatchcase
from typing import Any

from .messages import Message

log = logging.getLogger(__name__)


class Subscription:
    """A bounded FIFO of messages whose topic matches ``patterns``.

    Created via :meth:`MessageBus.subscribe`. Consume with :meth:`get`,
    :meth:`get_batch` or :meth:`drain` from any single consumer thread.
    """

    def __init__(self, bus: MessageBus, patterns: tuple[str, ...], maxsize: int, name: str):
        self._bus = bus
        self.patterns = patterns
        self.maxsize = maxsize
        self.name = name
        self._q: deque[Message] = deque()
        self._cv = threading.Condition(threading.Lock())
        self.dropped = 0  #: messages discarded because the queue was full
        self.received = 0  #: messages accepted into the queue
        self.closed = False

    def matches(self, topic: str) -> bool:
        return any(fnmatchcase(topic, p) for p in self.patterns)

    def _put(self, msg: Message) -> None:
        with self._cv:
            if len(self._q) >= self.maxsize:
                self._q.popleft()
                self.dropped += 1
            self._q.append(msg)
            self.received += 1
            self._cv.notify()

    def get(self, timeout: float | None = None) -> Message | None:
        """Pop one message, waiting up to ``timeout`` seconds. ``None`` on timeout/close."""
        with self._cv:
            if not self._q and not self.closed:
                self._cv.wait(timeout)
            return self._q.popleft() if self._q else None

    def get_batch(self, max_items: int = 1024, timeout: float | None = None) -> list[Message]:
        """Wait (up to ``timeout``) for at least one message, then pop up to ``max_items``."""
        with self._cv:
            if not self._q and not self.closed:
                self._cv.wait(timeout)
            n = min(len(self._q), max_items)
            return [self._q.popleft() for _ in range(n)]

    def drain(self) -> list[Message]:
        """Pop everything currently queued without waiting."""
        with self._cv:
            out = list(self._q)
            self._q.clear()
            return out

    def __len__(self) -> int:
        return len(self._q)

    def close(self) -> None:
        """Unsubscribe and wake any waiting consumer."""
        self._bus.unsubscribe(self)
        with self._cv:
            self.closed = True
            self._cv.notify_all()


class MessageBus:
    """In-process pub/sub hub shared by every plugin and the UI."""

    def __init__(self) -> None:
        self._subs: list[Subscription] = []
        self._lock = threading.Lock()
        self._route_cache: dict[str, tuple[Subscription, ...]] = {}
        self.published = 0
        # Per-topic counters, used for rate display in the UI / health checks.
        self.topic_counts: dict[str, int] = {}

    # ------------------------------------------------------------------ subscribe
    def subscribe(
        self, *patterns: str, maxsize: int = 10_000, name: str = ""
    ) -> Subscription:
        """Subscribe to one or more wildcard topic patterns."""
        if not patterns:
            raise ValueError("at least one pattern required")
        sub = Subscription(self, tuple(patterns), maxsize, name or ",".join(patterns))
        with self._lock:
            self._subs.append(sub)
            self._route_cache.clear()
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        with self._lock:
            if sub in self._subs:
                self._subs.remove(sub)
                self._route_cache.clear()

    # -------------------------------------------------------------------- publish
    def _route(self, topic: str) -> tuple[Subscription, ...]:
        subs = self._route_cache.get(topic)
        if subs is None:
            with self._lock:
                subs = tuple(s for s in self._subs if s.matches(topic))
                self._route_cache[topic] = subs
        return subs

    def publish(self, topic: str, data: Any, source: str = "") -> Message:
        """Publish ``data`` on ``topic``. Never blocks on consumers."""
        msg = Message(topic, source, data)
        self.publish_msg(msg)
        return msg

    def publish_msg(self, msg: Message) -> None:
        self.published += 1
        # Not locked: a lost increment under contention only skews a display rate.
        self.topic_counts[msg.topic] = self.topic_counts.get(msg.topic, 0) + 1
        for sub in self._route(msg.topic):
            sub._put(msg)

    # ---------------------------------------------------------------- inspection
    def subscriptions(self) -> list[Subscription]:
        with self._lock:
            return list(self._subs)

    def total_dropped(self) -> int:
        return sum(s.dropped for s in self.subscriptions())


class SubscriptionWorker(threading.Thread):
    """Daemon thread that consumes a :class:`Subscription` and calls ``handler``.

    The handler receives a *list* of messages (a batch) so high-rate consumers
    such as recorders can amortise per-call overhead. Exceptions in the handler
    are logged and counted, never fatal.
    """

    def __init__(
        self,
        sub: Subscription,
        handler: Callable[[list[Message]], None],
        name: str,
        batch: int = 1024,
        idle: Callable[[], None] | None = None,
        idle_period: float = 0.25,
    ):
        super().__init__(name=name, daemon=True)
        self.sub = sub
        self.handler = handler
        self.batch = batch
        self.idle = idle
        self.idle_period = idle_period
        self.errors = 0
        self._stop_evt = threading.Event()

    def run(self) -> None:
        last_idle = time.monotonic()
        while not self._stop_evt.is_set():
            msgs = self.sub.get_batch(self.batch, timeout=self.idle_period)
            if msgs:
                self._call(self.handler, msgs)
            if self.idle and time.monotonic() - last_idle >= self.idle_period:
                last_idle = time.monotonic()
                self._call(self.idle)
        # Flush whatever is left so recorders don't lose the tail on shutdown.
        rest = self.sub.drain()
        if rest:
            self._call(self.handler, rest)
        if self.idle:
            self._call(self.idle)

    def _call(self, fn: Callable[..., None], *args: Iterable[Any]) -> None:
        try:
            fn(*args)
        except Exception:
            self.errors += 1
            log.exception("handler error in %s", self.name)

    def stop(self, timeout: float = 30.0) -> bool:
        """Stop after processing everything already queued. Returns False on timeout.

        The generous default timeout matters: a recorder that is behind after a
        burst must be allowed to finish writing, otherwise data is lost.
        """
        self._stop_evt.set()
        self.sub.close()
        if self.is_alive() and threading.current_thread() is not self:
            self.join(timeout)
            if self.is_alive():
                log.error("%s did not finish draining within %.0fs", self.name, timeout)
                return False
        return True
