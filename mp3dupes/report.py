"""Export human-readable and CSV duplicate lists from a run."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, TextIO

from mp3dupes.move import MovePlanItem, write_moved_csv
from mp3dupes.rank import RankedGroup, format_ranked_text


def format_dupes_text(run: dict[str, Any]) -> str:
    groups = run.get("duplicate_groups") or []
    lines: list[str] = [
        f"root: {run.get('root', '')}",
        f"created_at: {run.get('created_at', '')}",
        f"file_count: {run.get('file_count', len(run.get('files') or {}))}",
        f"duplicate_groups: {len(groups)}",
        f"duplicate_files: {sum(len(g.get('paths') or []) for g in groups)}",
        "",
    ]
    if not groups:
        lines.append("No identical-audio duplicates.")
        return "\n".join(lines) + "\n"

    for i, group in enumerate(groups, 1):
        paths = group.get("paths") or []
        lines.append(f"[{i}] sha256={group.get('sha256', '')} ({len(paths)} files)")
        for p in paths:
            lines.append(f"  {p}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_dupes_csv(run: dict[str, Any], out: TextIO) -> int:
    """Write one row per file in a duplicate group. Returns row count."""
    writer = csv.writer(out)
    writer.writerow(["group", "sha256", "n_in_group", "path"])
    rows = 0
    for i, group in enumerate(run.get("duplicate_groups") or [], 1):
        paths = group.get("paths") or []
        digest = group.get("sha256", "")
        n = len(paths)
        for p in paths:
            writer.writerow([i, digest, n, p])
            rows += 1
    return rows


def write_ranked_csv(groups: list[RankedGroup], out: TextIO) -> int:
    writer = csv.writer(out)
    writer.writerow(
        [
            "group",
            "sha256",
            "role",
            "score",
            "path_score",
            "tag_score",
            "reasons",
            "path",
            "title",
            "artist",
            "album",
        ]
    )
    rows = 0
    for i, group in enumerate(groups, 1):
        for f in group.files:
            writer.writerow(
                [
                    i,
                    group.sha256,
                    f.role,
                    f.score,
                    f.path_score,
                    f.tag_score,
                    ";".join(f.reasons),
                    f.path,
                    f.title,
                    f.artist,
                    f.album,
                ]
            )
            rows += 1
    return rows


def export_dupes(
    run: dict[str, Any],
    *,
    text_path: Path | None = None,
    csv_path: Path | None = None,
) -> dict[str, Path]:
    written: dict[str, Path] = {}
    if text_path is not None:
        text_path.parent.mkdir(parents=True, exist_ok=True)
        text_path.write_text(format_dupes_text(run), encoding="utf-8")
        written["text"] = text_path
    if csv_path is not None:
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with csv_path.open("w", encoding="utf-8", newline="") as fh:
            write_dupes_csv(run, fh)
        written["csv"] = csv_path
    return written


def export_ranked(
    run: dict[str, Any],
    groups: list[RankedGroup],
    *,
    text_path: Path | None = None,
    csv_path: Path | None = None,
    candidates_path: Path | None = None,
) -> dict[str, Path]:
    written: dict[str, Path] = {}
    if text_path is not None:
        text_path.parent.mkdir(parents=True, exist_ok=True)
        text_path.write_text(format_ranked_text(run, groups), encoding="utf-8")
        written["text"] = text_path
    if csv_path is not None:
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with csv_path.open("w", encoding="utf-8", newline="") as fh:
            write_ranked_csv(groups, fh)
        written["csv"] = csv_path
    if candidates_path is not None:
        candidates_path.parent.mkdir(parents=True, exist_ok=True)
        lines = [f.path for g in groups for f in g.dups]
        candidates_path.write_text(
            "\n".join(lines) + ("\n" if lines else ""),
            encoding="utf-8",
        )
        written["candidates"] = candidates_path
    return written


def export_moved(
    items: list[MovePlanItem],
    *,
    csv_path: Path,
) -> Path:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        write_moved_csv(items, fh)
    return csv_path
