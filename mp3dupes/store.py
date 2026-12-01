"""Persist and load scan run manifests."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


RUN_VERSION = 1
DEFAULT_RUNS_DIRNAME = ".mp3dupes/runs"


def default_runs_dir(cwd: Path | None = None) -> Path:
    return (cwd or Path.cwd()) / ".mp3dupes" / "runs"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%S.%fZ")


def run_filename(created_at: str | None = None) -> str:
    stamp = created_at or utc_now_iso()
    # already compact UTC stamp
    return f"{stamp}.json"


def build_run(
    *,
    root: str,
    files: dict[str, dict[str, Any]],
    duplicate_groups: list[dict[str, Any]],
    errors: list[dict[str, str]] | None = None,
    created_at: str | None = None,
    roots: list[str] | None = None,
    prefer: list[str] | None = None,
) -> dict[str, Any]:
    created = created_at or utc_now_iso()
    run: dict[str, Any] = {
        "version": RUN_VERSION,
        "created_at": created,
        "root": root,
        "file_count": len(files),
        "files": files,
        "duplicate_groups": duplicate_groups,
        "errors": errors or [],
    }
    if roots:
        run["roots"] = roots
    if prefer:
        run["prefer"] = prefer
    return run


def save_run(run: dict[str, Any], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(run, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    return path


def load_run(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "files" not in data:
        raise ValueError(f"Not a valid mp3-dupes run file: {path}")
    return data


def list_run_files(runs_dir: Path) -> list[Path]:
    if not runs_dir.is_dir():
        return []
    return sorted(runs_dir.glob("*.json"), key=lambda p: p.name)


def latest_two_runs(runs_dir: Path) -> tuple[Path, Path]:
    files = list_run_files(runs_dir)
    if len(files) < 2:
        raise FileNotFoundError(
            f"Need at least 2 run files in {runs_dir} to compare (found {len(files)})"
        )
    return files[-2], files[-1]
