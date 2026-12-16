"""YAML configuration models (validated with pydantic).

A config file looks like::

    station:
      name: Helios GS
      recording_dir: recordings
      location: {lat: 32.94, lon: -106.91, alt_m: 1400}
    ui: qt
    plugins:
      - name: fw_nosecone
        type: featherweight
        port: /dev/ttyUSB0        # or COM5, or sim://featherweight
      - name: recorder
        type: raw_recorder

Any key in a plugin entry other than ``name``/``type``/``enabled`` is handed to
the plugin's own ``Options`` model, so each plugin documents and validates its
own settings.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator


class GeoPoint(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    alt_m: float = 0.0


class StationConfig(BaseModel):
    name: str = "Helios Ground Station"
    recording_dir: Path = Path("recordings")
    #: Default ground station position; trackers fall back to this.
    location: GeoPoint | None = None
    #: Launch pad position (map rings, downrange distance). Default: ``location``.
    pad: GeoPoint | None = None
    #: Mission branding (header, livestream). ``logo`` = path to a PNG/SVG.
    mission_name: str = "HELIOS"
    logo: Path | None = None
    #: Seconds between status.* publications.
    status_period: float = 1.0
    log_level: str = "INFO"


#: Which flight vehicle a plugin belongs to. ``ground`` = ground-side equipment
#: (recorders, overlay, OBS). Trackers are assigned to the vehicle they follow.
Vehicle = Literal["sustainer", "booster", "ground"]
VEHICLES: tuple[str, ...] = ("sustainer", "booster", "ground")


class PluginConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    type: str
    enabled: bool = True
    vehicle: Vehicle | None = None

    @field_validator("name")
    @classmethod
    def _valid_name(cls, v: str) -> str:
        if not v or any(c in v for c in ".*?[] "):
            raise ValueError(f"plugin name {v!r} must be non-empty without . * ? [ ] or spaces")
        return v

    @property
    def options(self) -> dict[str, Any]:
        return dict(self.model_extra or {})


class UiSettings(BaseModel):
    """Display tuning. Rendering only: never affects what is received or recorded."""

    #: UI timer rate (Hz): how often panels drain data and update widgets.
    tick_hz: float = Field(30.0, gt=0, le=120)
    #: How often plots redraw (Hz); capped by ``tick_hz``.
    plot_hz: float = Field(30.0, gt=0, le=120)
    #: Points kept per plot series (at 100 Hz, 100000 points = ~17 min of history).
    plot_points: int = Field(100_000, ge=100, le=2_000_000)
    #: Default panel options, overriding the built-in defaults, keyed by panel
    #: class or title, e.g. ``{"Video": {"columns": 3}}``. See the panel's
    #: Options dialog (right-click its title bar) for the keys. Options a user
    #: changes in the UI are saved and take precedence over these.
    panels: dict[str, dict[str, Any]] = {}
    #: Folder of shared setups (``*.json`` exported from Setups → Export),
    #: listed in the Setups menu. Relative paths are relative to the working dir.
    setups_dir: Path = Path("config/setups")
    #: Setup to start with when there is no saved layout (a name from
    #: ``setups_dir`` or a path to a ``.json`` file); ``None`` = built-in Dashboard.
    default_setup: str | None = None
    #: Units for display (ground station and livestream): ``imperial`` (ft, mph,
    #: mi) or ``metric`` (m, km/h, km). Recordings are always SI.
    units: Literal["imperial", "metric"] = "imperial"
    #: Colour theme: ``dark`` (default), ``light``, or ``sunlight`` (high contrast,
    #: for a laptop outdoors in the desert).
    theme: Literal["dark", "light", "sunlight"] = "dark"
    #: Accent colours (branding): sustainer and booster.
    sustainer_color: str = "#42a5f5"
    booster_color: str = "#ffa726"
    #: Folder of offline map files (``*.mbtiles``, see ``helios-maps``).
    maps_dir: Path = Path("maps")


class SimSettings(BaseModel):
    """Simulator settings (only affect ``sim://`` ports)."""

    #: Packet rate (Hz) for every simulated flight radio (featherweight, telebt,
    #: apro). Overrides their ``?rate=``. ``None`` = each port's own rate.
    rate_hz: float | None = Field(None, gt=0, le=10_000)
    #: Flight profile: ``far80k`` (~80,000 ft two-stage flight from FAR) or ``demo``
    #: (short, a few km).
    flight: Literal["far80k", "demo"] = "far80k"
    #: Speed up the simulated flight (2 = twice as fast). Data rates are unchanged.
    time_scale: float = Field(1.0, gt=0, le=100)
    #: Seconds on the pad before liftoff (each loop). ``None`` = the profile's default.
    pad_s: float | None = Field(None, ge=0)
    #: Launch pad position. ``None`` = Friends of Amateur Rocketry.
    pad: GeoPoint | None = None
    #: Launch rail azimuth (deg true); the rail leans this way by a few degrees.
    launch_az_deg: float = 300.0


class AppConfig(BaseModel):
    station: StationConfig = StationConfig()
    #: UI backend: qt, headless, or module:function.
    ui: str = "qt"
    ui_settings: UiSettings = UiSettings()
    sim: SimSettings = SimSettings()
    plugins: list[PluginConfig] = []

    @field_validator("plugins")
    @classmethod
    def _unique_names(cls, v: list[PluginConfig]) -> list[PluginConfig]:
        names = [p.name for p in v]
        dupes = {n for n in names if names.count(n) > 1}
        if dupes:
            raise ValueError(f"duplicate plugin names: {sorted(dupes)}")
        return v


def load_config(path: str | Path) -> AppConfig:
    """Load and validate a YAML config file."""
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    return AppConfig.model_validate(raw)
