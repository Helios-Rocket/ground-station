"""Post-flight export: ``uv run helios-export recordings/<session>``.

* ``telemetry.jsonl`` -> ``export/<topic>.csv`` (one CSV per topic; columns are
  the union of all keys seen, nested values JSON-encoded), first column ``t``.
* ``raw/*.hgsraw`` -> ``export/raw/<name>.bin`` (the exact byte stream, e.g.
  to feed vendor tools) when ``--raw`` is given.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

from ..core.rawlog import read_raw_log
from ..sinks.recorders import read_jsonl


def export_jsonl(jsonl: Path, out_dir: Path) -> dict[str, int]:
    rows: dict[str, list[dict]] = defaultdict(list)
    for rec in read_jsonl(jsonl):
        data = rec.get("data")
        row = {"t": rec["t"]}
        if isinstance(data, dict):
            row.update({k: json.dumps(v) if isinstance(v, dict | list) else v
                        for k, v in data.items()})
        else:
            row["value"] = data
        rows[rec["topic"]].append(row)
    out_dir.mkdir(parents=True, exist_ok=True)
    counts = {}
    for topic, rs in rows.items():
        cols = ["t"] + sorted({k for r in rs for k in r} - {"t"})
        with open(out_dir / f"{topic}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(rs)
        counts[topic] = len(rs)
    return counts


def export_raw(raw_dir: Path, out_dir: Path) -> dict[str, int]:
    out_dir.mkdir(parents=True, exist_ok=True)
    counts = {}
    for path in sorted(raw_dir.glob("*.hgsraw")):
        n = 0
        with open(out_dir / (path.stem + ".bin"), "wb") as f:
            for rec in read_raw_log(path):
                f.write(rec.data)
                n += len(rec.data)
        counts[path.stem] = n
    return counts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="helios-export", description=__doc__.splitlines()[0])
    ap.add_argument("session", type=Path, help="recordings/<session> directory")
    ap.add_argument("--raw", action="store_true", help="also dump raw byte streams")
    args = ap.parse_args(argv)
    out = args.session / "export"
    for jsonl in sorted(args.session.glob("*.jsonl")):
        for topic, n in export_jsonl(jsonl, out).items():
            print(f"{topic:32s} {n:8d} rows")
    if args.raw and (args.session / "raw").is_dir():
        for name, n in export_raw(args.session / "raw", out / "raw").items():
            print(f"raw/{name:28s} {n:8d} bytes")
    print(f"-> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
