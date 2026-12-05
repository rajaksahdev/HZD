"""The data catalogue (Stage 27 on): `catalog.yaml` at the repo root, committed to git.

One entry per source: where it comes from, its licence, the dates and variables it covers, and
every raw file downloaded for it with its size, SHA-256 and download time (the same hash as
data/raw/manifest.jsonl). Adapters call `record()` after a download; nothing edits the file by
hand. `docs/data_log.md` keeps its older rows and gets a generated table from this file between
the CATALOG markers (`render_data_log()`).
"""

from datetime import UTC, datetime
from pathlib import Path

import yaml

from api.config import ROOT, settings
from pipelines import store

PATH = ROOT / "catalog.yaml"
DATA_LOG = ROOT / "docs" / "data_log.md"
START = "<!-- CATALOG START: generated from catalog.yaml by pipelines/catalog.py -->"
END = "<!-- CATALOG END -->"
HEADER = (
    "# HazardLens data catalogue. Written by pipelines/catalog.py after each download;\n"
    "# do not edit by hand. Downloaded files themselves live in data/raw/ (not in git).\n"
)


def load(path: Path = PATH) -> dict:
    if not path.exists():
        return {"sources": {}}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    data.setdefault("sources", {})
    return data


def save(data: dict, path: Path = PATH) -> None:
    text = yaml.safe_dump(data, sort_keys=True, allow_unicode=True, width=100)
    path.write_text(HEADER + text, encoding="utf-8")


def file_entry(path: Path, region: str | None = None) -> dict:
    rel = path.relative_to(settings.raw_dir).as_posix()
    entry = {
        "path": rel,
        "bytes": path.stat().st_size,
        "sha256": store.sha256(path),
        "downloaded_at": datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(
            timespec="seconds"
        ),
    }
    if region:
        entry["region"] = region
    return entry


def record(
    source: str,
    *,
    title: str,
    url: str,
    licence: str,
    date_range: str,
    variables: list[str],
    files: list[Path],
    region: str | None = None,
    citation: str | None = None,
    path: Path = PATH,
) -> dict:
    """Add or update a source and its files (matched by path). Returns the source entry."""
    data = load(path)
    entry = data["sources"].get(source, {})
    entry.update(
        {"title": title, "url": url, "licence": licence, "date_range": date_range,
         "variables": list(variables)}
    )  # fmt: skip
    if citation:
        entry["citation"] = citation
    known = {f["path"]: f for f in entry.get("files", [])}
    for f in files:
        new = file_entry(Path(f), region)
        known[new["path"]] = new
    entry["files"] = sorted(known.values(), key=lambda f: f["path"])
    data["sources"][source] = entry
    save(data, path)
    return entry


def problems(data: dict) -> list[str]:
    """Entries missing what every source must state."""
    out = []
    for name, entry in data["sources"].items():
        for key in ("title", "url", "licence", "date_range", "variables", "files"):
            if not entry.get(key):
                out.append(f"{name}: no {key}")
        for f in entry.get("files", []):
            if len(f.get("sha256", "")) != 64:
                out.append(f"{name}: {f.get('path')} has no SHA-256")
    return out


def render_data_log(data: dict | None = None, log: Path = DATA_LOG) -> str:
    """Rewrite the generated table in docs/data_log.md; returns the new file text."""
    data = data or load()
    rows = [
        "| Source | What | Licence | Dates covered | Files | Size |",
        "|---|---|---|---|---|---|",
    ]
    for name, e in sorted(data["sources"].items()):
        size = sum(f["bytes"] for f in e.get("files", []))
        rows.append(
            f"| `{name}`: {e['title']} | {', '.join(e['variables'])} | {e['licence']} | "
            f"{e['date_range']} | {len(e.get('files', []))} | {size / 1e6:.1f} MB |"
        )
    block = "\n".join(
        [START, "", "Sources from Stage 27 on, from `catalog.yaml` (URLs, hashes and dates there):",
         "", *rows, "", END]
    )  # fmt: skip
    text = log.read_text(encoding="utf-8")
    if START in text:
        head, rest = text.split(START, 1)
        tail = rest.split(END, 1)[1]
        text = head + block + tail
    else:
        text = text.rstrip("\n") + "\n\n" + block + "\n"
    log.write_text(text, encoding="utf-8")
    return text
