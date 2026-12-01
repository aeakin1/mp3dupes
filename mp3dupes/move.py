"""Move ranked duplicate files under a quarantine tree (never delete)."""

from __future__ import annotations

import csv
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, TextIO

from mp3dupes.rank import RankedGroup, rank_run

StatusFn = Callable[[str], None]


def default_move_dest(run: dict[str, Any]) -> Path:
    """Quarantine tree for a run: ``<first scan root>/dupes``.

    Matches the directory ``scan`` skips by default. Pass ``--dest`` when the
    run has several roots and the first one is not where duplicates should go.
    """
    roots = list(run.get("roots") or [])
    if not roots and run.get("root"):
        roots = [str(run["root"])]
    if not roots:
        raise ValueError("Run has no scan root; pass --dest")
    return (Path(roots[0]) / "dupes").resolve()


@dataclass
class MovePlanItem:
    src: str
    dest: str
    status: str  # planned | moved | skipped | error
    reason: str = ""


def _is_under(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def destination_for(
    src: str,
    *,
    roots: list[Path],
    dest_root: Path,
    sha256: str,
) -> Path:
    """Map source path to dest, preserving path relative to its scan root."""
    src_path = Path(src)
    dest_root = dest_root.resolve()
    for root in roots:
        try:
            rel = src_path.resolve().relative_to(root.resolve())
            return dest_root / rel
        except ValueError:
            continue
    return dest_root / "_outside" / src_path.name


def resolve_collision(dest: Path, sha256: str) -> Path:
    """If dest exists, insert __{sha8} (then __2, …) before the suffix."""
    if not dest.exists():
        return dest
    stem = dest.stem
    suffix = dest.suffix
    parent = dest.parent
    candidate = parent / f"{stem}__{sha256[:8]}{suffix}"
    if not candidate.exists():
        return candidate
    n = 2
    while True:
        candidate = parent / f"{stem}__{sha256[:8]}__{n}{suffix}"
        if not candidate.exists():
            return candidate
        n += 1


def plan_moves(
    run: dict[str, Any],
    groups: Iterable[RankedGroup],
    *,
    dest_root: Path | None = None,
    prefer: list[str] | None = None,
) -> list[MovePlanItem]:
    root_strs = list(run.get("roots") or [])
    if not root_strs and run.get("root"):
        root_strs = [str(run["root"])]
    roots = [Path(r).resolve() for r in root_strs]
    if not roots:
        raise ValueError("Run has no scan root; pass --dest")
    dest_root = (dest_root or default_move_dest(run)).resolve()
    prefs = prefer if prefer is not None else list(run.get("prefer") or [])
    prefer_paths = [Path(p).resolve() for p in prefs]
    keepers = {g.keep.path for g in groups}
    items: list[MovePlanItem] = []
    planned_dests: set[str] = set()

    for group in groups:
        for f in group.dups:
            src = Path(f.path)
            if prefer_paths and any(_is_under(src, p) for p in prefer_paths):
                items.append(
                    MovePlanItem(
                        src=f.path,
                        dest="",
                        status="skipped",
                        reason="under_preferred_tree",
                    )
                )
                continue
            if _is_under(src, dest_root):
                items.append(
                    MovePlanItem(
                        src=f.path,
                        dest="",
                        status="skipped",
                        reason="already_under_dest",
                    )
                )
                continue
            if not src.is_file():
                items.append(
                    MovePlanItem(
                        src=f.path,
                        dest="",
                        status="skipped",
                        reason="missing_source",
                    )
                )
                continue

            dest = destination_for(
                f.path, roots=roots, dest_root=dest_root, sha256=group.sha256
            )
            dest = resolve_collision(dest, group.sha256)
            n = 0
            while str(dest) in planned_dests or str(dest.resolve()) in keepers:
                n += 1
                dest = (
                    dest.parent
                    / f"{Path(f.path).stem}__{group.sha256[:8]}__p{n}{dest.suffix}"
                )
                if n > 100:
                    break

            if str(dest.resolve()) in keepers:
                items.append(
                    MovePlanItem(
                        src=f.path,
                        dest=str(dest),
                        status="skipped",
                        reason="would_overwrite_keeper",
                    )
                )
                continue

            planned_dests.add(str(dest))
            items.append(
                MovePlanItem(
                    src=f.path,
                    dest=str(dest),
                    status="planned",
                    reason="",
                )
            )
    return items


def apply_moves(
    items: list[MovePlanItem],
    *,
    apply: bool,
    status: StatusFn | None = None,
) -> list[MovePlanItem]:
    """Dry-run (apply=False) leaves planned; apply=True performs moves."""
    out: list[MovePlanItem] = []
    moved = 0
    for item in items:
        if item.status != "planned":
            out.append(item)
            continue
        if not apply:
            out.append(item)
            continue
        src = Path(item.src)
        dest = Path(item.dest)
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                dest = resolve_collision(dest, "collision")
            shutil.move(str(src), str(dest))
            moved += 1
            out.append(
                MovePlanItem(
                    src=item.src,
                    dest=str(dest),
                    status="moved",
                    reason="",
                )
            )
            if status and moved % 100 == 0:
                status(f"  moved {moved} file(s)…")
        except OSError as exc:
            out.append(
                MovePlanItem(
                    src=item.src,
                    dest=str(dest),
                    status="error",
                    reason=str(exc),
                )
            )
    if status and apply:
        status(f"Moved {sum(1 for i in out if i.status == 'moved')} file(s).")
    return out


def write_moved_csv(items: list[MovePlanItem], out: TextIO) -> int:
    writer = csv.writer(out)
    writer.writerow(["src", "dest", "status", "reason"])
    for item in items:
        writer.writerow([item.src, item.dest, item.status, item.reason])
    return len(items)


def move_from_run(
    run: dict[str, Any],
    *,
    dest_root: Path | None = None,
    apply: bool = False,
    groups: list[RankedGroup] | None = None,
    prefer: list[str] | None = None,
    status: StatusFn | None = None,
) -> tuple[list[RankedGroup], list[MovePlanItem]]:
    prefs = prefer if prefer is not None else list(run.get("prefer") or [])
    if groups is None:
        if status:
            status("Ranking duplicate groups…")
        groups = rank_run(run, prefer=prefs or None)
    if status:
        status(
            f"Planning moves for {sum(len(g.dups) for g in groups)} duplicate(s) "
            f"→ {dest_root or default_move_dest(run)}"
        )
    items = plan_moves(run, groups, dest_root=dest_root, prefer=prefs or None)
    items = apply_moves(items, apply=apply, status=status)
    return groups, items
