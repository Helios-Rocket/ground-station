"""No-GUI frontend: prints a health line periodically until Ctrl+C.

Useful on a headless field computer, over SSH, or for soak tests.
"""

from __future__ import annotations

import time

from .api import StationAPI


def run(api: StationAPI, period: float = 5.0) -> int:
    print(f"{api.station_name}: recording to {api.session_dir}  (Ctrl+C to stop)")
    if api.overlay_url():
        print(f"overlay: {api.overlay_url()}")
    try:
        while True:
            time.sleep(period)
            parts = []
            for name, s in api.snapshot().items():
                age = s["data_age"]
                parts.append(f"{name}:{s['state']}" + (f"({age:.0f}s)" if age is not None else ""))
            stats = api.bus_stats()
            print(time.strftime("%H:%M:%S"), " ".join(parts),
                  f"| msgs {stats['published']} dropped {stats['dropped']}", flush=True)
    except KeyboardInterrupt:
        return 0
