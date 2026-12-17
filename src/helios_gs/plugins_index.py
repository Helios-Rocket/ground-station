"""Imports every built-in plugin module so ``@register_plugin`` runs.

Add a line here when you add a built-in plugin module. Plugins living outside
this package don't need this: reference them as ``module.path:ClassName``.
"""

from .services import announcer, flight, gonogo, milestones, report, system, tracker  # noqa: F401
from .sinks import (  # noqa: F401
    obs,
    overlay,
    recorders,  # noqa: F401
)
from .sources import (  # noqa: F401
    radios,
    serial_base,
    video,  # noqa: F401
)
