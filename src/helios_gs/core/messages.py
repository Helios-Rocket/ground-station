"""Message type carried on the :class:`~helios_gs.core.bus.MessageBus`.

Topic conventions (``<category>.<plugin name>[.<sub>]``):

=================  ==========================================================
``raw.<src>``      ``bytes`` chunk exactly as read from the device (lossless,
                   this is what the raw recorder stores and replay re-feeds).
``frame.<src>``    One framed unit (a text line or a binary packet) for the
                   debug console. ``data`` is ``str`` or ``bytes``.
``telemetry.<src>`` Parsed packet as a flat-ish ``dict``. Always contains
                   ``"type"`` (packet kind) and may contain ``"crc_ok"``.
``position.<src>`` Normalised GPS fix: ``{"lat", "lon", "alt_m", ...}``. Used
                   by auto-aim, the overlay and the UI regardless of which
                   radio produced it.
``video.<src>``    A video frame (``numpy`` BGR array). Only latest matters.
``tracker.<id>``   Tracker state ``{"az", "el", "enabled", ...}``.
``cmd.<target>``   A command addressed to a plugin (e.g. ``cmd.tracker_a``).
``status.<name>``  Plugin health snapshot (see :class:`PluginStatus`).
``log``            Log records forwarded to the UI.
=================  ==========================================================
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True, frozen=True)
class Message:
    """An immutable message on the bus.

    Attributes:
        topic: Dotted topic string, see module docstring for conventions.
        source: Name of the plugin (or component) that published it.
        data: Payload. Treat as read-only once published; it is shared
            between all subscribers without copying.
        t_mono_ns: ``time.monotonic_ns()`` at publish time; use for ordering
            and rate calculations.
        t_wall: ``time.time()`` at publish time; use for display/recording.
    """

    topic: str
    source: str
    data: Any
    t_mono_ns: int = field(default_factory=time.monotonic_ns)
    t_wall: float = field(default_factory=time.time)
