"""Helios rocket ground station.

Run ``uv run helios-gs --help``. Architecture overview: ``docs/ARCHITECTURE.md``.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
from pathlib import Path

__version__ = "0.1.0"

DEFAULT_CONFIG = Path("config/sim.yaml")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="helios-gs", description="Helios ground station")
    parser.add_argument("config", nargs="?", default=str(DEFAULT_CONFIG),
                        help="YAML config (default: %(default)s)")
    parser.add_argument("--ui", help="UI backend: qt, headless, or module:function "
                                     "(default: from config)")
    parser.add_argument("--session", help="session directory name (default: timestamp)")
    parser.add_argument("--list-plugins", action="store_true", help="list plugin types and exit")
    parser.add_argument("--list-ports", action="store_true", help="list serial ports and exit")
    parser.add_argument("--sim-rate", type=float, metavar="HZ",
                        help="packet rate for all simulated flight radios (overrides config)")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    args = parser.parse_args(argv)

    from .core.plugin import registered_plugins
    from .core.transport import describe_ports

    if args.list_plugins:
        for name, cls in sorted(registered_plugins().items()):
            doc = (cls.__doc__ or "").strip().splitlines()
            print(f"{name:16s} {doc[0] if doc else ''}")
        return 0
    if args.list_ports:
        from .core.ports import summary

        for p in describe_ports():
            print(f"{p['device']:28s} {summary(p)}" + (f"  @ {p['location']}" if p.get("location") else ""))
        return 0

    from .core.app import GroundStation
    from .core.config import load_config
    from .ui.api import StationAPI, load_ui

    cfg = load_config(args.config)
    if args.sim_rate:
        cfg.sim.rate_hz = args.sim_rate
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else getattr(logging, cfg.station.log_level.upper()),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%H:%M:%S")
    station = GroundStation(cfg, session_name=args.session)
    station.config_path = args.config  # the Devices panel can write chosen ports back
    # Also keep a log file inside the session for post-flight analysis.
    station.session_dir.mkdir(parents=True, exist_ok=True)
    fh = logging.FileHandler(station.session_dir / "groundstation.log", encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    logging.getLogger().addHandler(fh)

    _install_debug_signals()
    ui = load_ui(args.ui or cfg.ui)
    # SIGTERM (service manager, OS shutdown) behaves like Ctrl+C: graceful stop.
    signal.signal(signal.SIGTERM, _raise_keyboard_interrupt)
    station.start()
    try:
        return ui(StationAPI(station))
    except KeyboardInterrupt:
        return 0
    finally:
        # A second Ctrl+C (or uv forwarding the first one again) must not abort
        # shutdown: recorders are flushing the tail of the flight to disk.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        logging.getLogger(__name__).info("shutting down…")
        station.stop()
        logging.getLogger(__name__).info("stopped cleanly; data in %s", station.session_dir)
        logging.getLogger().removeHandler(fh)
        fh.close()


def _raise_keyboard_interrupt(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


def _install_debug_signals() -> None:
    """``kill -USR1 <pid>`` dumps all thread stacks to stderr (POSIX only)."""
    import faulthandler

    if hasattr(signal, "SIGUSR1"):
        faulthandler.register(signal.SIGUSR1, all_threads=True)


if __name__ == "__main__":
    sys.exit(main())
