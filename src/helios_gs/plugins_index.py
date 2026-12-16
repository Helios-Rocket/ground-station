"""Imports every built-in plugin module so ``@register_plugin`` runs.

Add a line here when you add a built-in plugin module. Plugins living outside
this package don't need this: reference them as ``module.path:ClassName``.
"""

from .sinks import recorders  # noqa: F401
from .sources import radios, serial_base  # noqa: F401
