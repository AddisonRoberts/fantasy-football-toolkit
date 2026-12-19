"""Upload, validate and normalise ranking files from the browser.

Two rules shape this module, both inherited from how the loader already behaves.

**Validate before saving.** `scoring.uploads.load_source` raises on an unrecognised
layout, and it is called for *every* file in the directory. So a single bad upload does
not merely fail to import — it breaks every board in the app until someone deletes it by
hand. Uploads are therefore parsed in a temporary location first and only moved into
place once they are known to load.

**Convert on import rather than adding a parser.** An arbitrary CSV is normalised into
the column signature the loader already reads (`RK`, `PLAYER NAME`, `POS`, …) plus a
`SOURCE` column naming the provider. Nothing downstream needs to know the file was
imported, the stored file is plain readable CSV, and there is no second parser to drift
out of step with the first.

A mapped upload becomes its own provider (`custom:<label>`), so two people's rankings
never dedup against each other or against a real FantasyPros export, and each counts as
an independent opinion in `SPRD`.
"""

from __future__ import annotations

import csv
import io
import re
import shutil
import tempfile
from pathlib import Path

UPLOAD_DIR = Path("Uploaded-Rankings")
MAX_BYTES = 8 * 1024 * 1024

# Columns the loader understands, in the order they are written.
NORMALISED = ["RK", "TIERS", "PLAYER NAME", "TEAM", "POS", "BYE WEEK", "SOURCE"]


class ImportError_(Exception):
    """Readable failure, safe to show a user."""


def safe_name(name: str) -> str:
    """Filename with no path component and no surprises."""
    base = Path(name or "upload.csv").name
    base = re.sub(r"[^A-Za-z0-9 ._\-()]+", "_", base).strip() or "upload.csv"
    if not base.lower().endswith(".csv"):
        base += ".csv"
    return base[:120]


def list_files() -> list[dict]:
    out = []
    for p in sorted(UPLOAD_DIR.glob("*")):
        if p.is_dir():
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        out.append({"name": p.name, "bytes": st.st_size,
                    "modified": st.st_mtime})
    return out


def _probe(path: Path) -> dict:
    """Try every known parser. Never raises — the caller needs the reason."""
    from scoring.uploads import load_source, SharksFile
    try:
        src = load_source(path)
        return {"status": "ok", "format": src.fmt, "label": src.name,
                "players": len(src.players)}
    except SharksFile:
        # Draft Sharks exports are handled by their own loader, not uploads.load_source.
        from sources import draftsharks_csv as dsc
        return {"status": "ok", "format": "draftsharks",
                "label": "Draft Sharks", "players": None}
    except Exception as e:
        return {"status": "unknown", "reason": str(e)}


def inspect(filename: str, data: bytes) -> dict:
    """Can this file be imported as-is? If not, what columns does it have?"""
    if len(data) > MAX_BYTES:
        raise ImportError_(f"file is larger than {MAX_BYTES // (1024*1024)}MB")
    if not data.strip():
        raise ImportError_("file is empty")

    name = safe_name(filename)
    tmpdir = Path(tempfile.mkdtemp())
    tmp = tmpdir / name
    tmp.write_bytes(data)
    try:
        probe = _probe(tmp)
        if probe["status"] == "ok":
            return {"needs_mapping": False, "name": name, **probe}

        # Unrecognised: hand back the shape so the user can map it.
        try:
            text = data.decode("utf-8-sig", errors="replace")
            reader = csv.reader(io.StringIO(text))
            header = next(reader, [])
            sample = [row for _, row in zip(range(3), reader)]
        except Exception as e:
            raise ImportError_(f"could not read as CSV: {e}")
        if not header:
            raise ImportError_("no header row found")
        return {"needs_mapping": True, "name": name,
                "columns": [h.strip() for h in header], "sample": sample,
                "reason": probe.get("reason", "")}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def save_known(filename: str, data: bytes) -> dict:
    """Save a file the loader already understands, after proving it loads."""
    info = inspect(filename, data)
    if info.get("needs_mapping"):
        raise ImportError_("this file needs column mapping")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    dest = UPLOAD_DIR / info["name"]
    dest.write_bytes(data)
    return {"saved": dest.name, **{k: info[k] for k in ("format", "label", "players")
                                   if k in info}}


def save_mapped(filename: str, data: bytes, mapping: dict, label: str) -> dict:
    """Normalise an arbitrary CSV using the user's column mapping, then save it.

    `mapping` names the source column for each field: rank, name, and optionally
    position, team, tier, bye. Rank and name are required — without them there is no
    ranking, and a row that cannot supply both is skipped rather than invented.
    """
    label = (label or "").strip() or "Custom"
    if ":" in label:
        label = label.replace(":", "-")   # ':' delimits the fmt key
    col_rank = (mapping or {}).get("rank")
    col_name = (mapping or {}).get("name")
    if not col_rank or not col_name:
        raise ImportError_("map at least a rank column and a player-name column")

    text = data.decode("utf-8-sig", errors="replace")
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        raise ImportError_("no data rows")

    def cell(row, key):
        c = (mapping or {}).get(key)
        return (row.get(c) or "").strip() if c else ""

    out_rows, skipped = [], 0
    for row in rows:
        nm = cell(row, "name")
        rk = re.sub(r"[^\d]", "", cell(row, "rank"))
        if not nm or not rk:
            skipped += 1
            continue
        out_rows.append({
            "RK": rk, "TIERS": re.sub(r"[^\d]", "", cell(row, "tier")),
            "PLAYER NAME": nm, "TEAM": cell(row, "team"),
            "POS": cell(row, "position"),
            "BYE WEEK": re.sub(r"[^\d]", "", cell(row, "bye")),
            "SOURCE": label,
        })
    if not out_rows:
        raise ImportError_("no rows had both a rank and a player name")

    stem = re.sub(r"[^A-Za-z0-9]+", "-", label.lower()).strip("-") or "custom"
    name = safe_name(f"custom-{stem}.csv")

    # Write to a temp dir and prove it loads before it can affect any board.
    tmpdir = Path(tempfile.mkdtemp())
    tmp = tmpdir / name
    try:
        with tmp.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=NORMALISED)
            w.writeheader()
            w.writerows(out_rows)
        probe = _probe(tmp)
        if probe["status"] != "ok":
            raise ImportError_(f"normalised file still would not load: "
                               f"{probe.get('reason','unknown')}")
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copy2(tmp, UPLOAD_DIR / name)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    return {"saved": name, "format": probe["format"], "label": probe["label"],
            "players": probe["players"], "skipped": skipped}


def delete_file(name: str) -> bool:
    p = UPLOAD_DIR / safe_name(name)
    if p.exists() and p.is_file():
        p.unlink()
        return True
    return False
