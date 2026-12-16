"""``helios-maps``: download offline map tiles for the launch site.

Examples::

    uv run helios-maps providers                 # list map sources
    uv run helios-maps plan                      # what 'fetch' would download (FAR)
    uv run helios-maps fetch                     # FAR imagery -> maps/far-usgs_imagery.mbtiles
    uv run helios-maps fetch --provider usgs_imagery_topo   # roads/labels layer too
    uv run helios-maps fetch --center 35.35,-117.81 --radius-km 30 --max-zoom 15 --out maps/x.mbtiles
    uv run helios-maps info maps/far-usgs_imagery.mbtiles

Re-running ``fetch`` resumes: tiles already in the file are skipped.
The ground station's Map panel and the livestream mini-map read ``maps/*.mbtiles``.
"""

from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path

from ..maps.tiles import (
    PRESETS,
    PROVIDERS,
    FetchResult,
    Ring,
    TileStore,
    fetch_tiles,
    meters_per_pixel,
    plan_tiles,
)

MAPS_DIR = Path("maps")


def _rings(args: argparse.Namespace) -> tuple[tuple[float, float], tuple[Ring, ...]]:
    center, rings = PRESETS[args.preset]
    if args.center:
        lat, lon = (float(v) for v in args.center.split(","))
        center = (lon, lat)
    if args.radius_km:
        scale = args.radius_km / max(r.radius_km for r in rings if r.z_max >= 13)
        rings = tuple(Ring(r.z_min, r.z_max, r.radius_km * scale) for r in rings)
    return center, rings


def _human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def cmd_providers(_args: argparse.Namespace) -> int:
    for p in PROVIDERS.values():
        print(f"{p.name:20s} max z{p.max_zoom:<3d} {p.description}\n{'':20s} {p.attribution}")
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    center, rings = _rings(args)
    prov = PROVIDERS[args.provider]
    tiles = list(plan_tiles(center, rings, max_zoom=min(args.max_zoom, prov.max_zoom)))
    by_z: dict[int, int] = {}
    for z, _, _ in tiles:
        by_z[z] = by_z.get(z, 0) + 1
    print(f"center {center[1]:.5f}, {center[0]:.5f}  provider {prov.name}")
    for z, n in sorted(by_z.items()):
        print(f"  z{z:<3d} {n:6d} tiles   {meters_per_pixel(center[1], z):7.1f} m/pixel")
    print(f"total {len(tiles)} tiles, roughly {_human(len(tiles) * 25 * 1024)} (25 KB/tile typical)")
    return 0


def cmd_fetch(args: argparse.Namespace) -> int:
    center, rings = _rings(args)
    prov = PROVIDERS[args.provider]
    url = args.url or prov.url
    tiles = list(plan_tiles(center, rings, max_zoom=min(args.max_zoom, prov.max_zoom)))
    out = Path(args.out or MAPS_DIR / f"{args.preset}-{prov.name}.mbtiles")
    store = TileStore(out, create=True)
    zs = [z for z, _, _ in tiles]
    store.set_metadata(name=f"{args.preset} {prov.name}", format=prov.format, type="baselayer",
                       attribution=prov.attribution, minzoom=min(zs), maxzoom=max(zs),
                       center=f"{center[0]},{center[1]},{max(zs) - 3}", provider=prov.name)
    print(f"fetching {len(tiles)} tiles from {prov.name} into {out} (resumable; Ctrl+C to stop)")

    def progress(r: FetchResult) -> None:
        done = r.skipped + r.downloaded + r.missing + r.failed
        sys.stdout.write(f"\r  {done}/{r.planned}  new {r.downloaded}  have {r.skipped}  "
                         f"none {r.missing}  failed {r.failed}  {_human(r.bytes)}   ")
        sys.stdout.flush()

    stop = threading.Event()
    try:
        res = fetch_tiles(store, url, tiles, workers=args.workers, max_rps=args.rps,
                          progress=progress, stop=stop)
    except KeyboardInterrupt:
        stop.set()
        print("\nstopped; run the same command again to resume")
        return 130
    finally:
        store.close()
    print(f"\ndone: {res.downloaded} downloaded, {res.skipped} already present, "
          f"{res.missing} without coverage, {res.failed} failed")
    return 1 if res.failed else 0


def cmd_info(args: argparse.Namespace) -> int:
    store = TileStore(args.file)
    meta = store.metadata()
    for k in ("name", "provider", "format", "minzoom", "maxzoom", "center", "attribution"):
        if k in meta:
            print(f"{k:12s} {meta[k]}")
    total_n = total_b = 0
    for z, (n, b) in store.stats().items():
        total_n, total_b = total_n + n, total_b + b
        print(f"  z{z:<3d} {n:6d} tiles  {_human(b)}")
    print(f"total {total_n} tiles, {_human(total_b)}")
    store.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="helios-maps", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("providers", help="list map sources").set_defaults(fn=cmd_providers)
    for name, fn, help_ in (("plan", cmd_plan, "show what fetch would download"),
                            ("fetch", cmd_fetch, "download tiles (resumable)")):
        p = sub.add_parser(name, help=help_)
        p.set_defaults(fn=fn)
        p.add_argument("--preset", default="far", choices=sorted(PRESETS))
        p.add_argument("--provider", default="usgs_imagery", choices=sorted(PROVIDERS))
        p.add_argument("--center", help="lat,lon (default: the preset's, FAR)")
        p.add_argument("--radius-km", type=float, help="scale the preset's detail radius")
        p.add_argument("--max-zoom", type=int, default=22)
        if name == "fetch":
            p.add_argument("--out", help="MBTiles file (default maps/<preset>-<provider>.mbtiles)")
            p.add_argument("--url", help="custom tile URL template with {z} {x} {y}")
            p.add_argument("--workers", type=int, default=4)
            p.add_argument("--rps", type=float, default=15.0, help="max requests per second")
    p = sub.add_parser("info", help="describe an MBTiles file")
    p.add_argument("file")
    p.set_defaults(fn=cmd_info)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    raise SystemExit(main())
