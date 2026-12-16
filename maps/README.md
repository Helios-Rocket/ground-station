# Offline maps

Map tiles live here as `*.mbtiles` files (git-ignored: they are large). Download them once,
with internet, before going to the launch site:

    uv run helios-maps fetch                               # FAR satellite imagery (6,108 tiles, ~105 MB)
    uv run helios-maps fetch --provider usgs_imagery_topo  # + roads/names layer (optional)

See docs/OPERATIONS.md → "Offline maps".
