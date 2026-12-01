"""Walk a tree, hash MP3 audio bodies, group duplicates."""

from __future__ import annotations

import logging
import os
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from tqdm import tqdm

from mp3dupes.strip import AUDIO_EXTENSIONS, hash_audio
from mp3dupes.store import build_run

logger = logging.getLogger(__name__)

StatusFn = Callable[[str], None]


def _default_status(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


@dataclass
class FileRecord:
    path: str
    sha256: str
    size: int
    mtime_ns: int
    audio_bytes: int
    inode: int
    device: int


@dataclass
class ScanResult:
    root: str
    files: dict[str, dict[str, Any]] = field(default_factory=dict)
    duplicate_groups: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)
    hardlink_notes: list[str] = field(default_factory=list)
    roots: list[str] = field(default_factory=list)
    prefer: list[str] = field(default_factory=list)

    def to_run(self) -> dict[str, Any]:
        return build_run(
            root=self.root,
            files=self.files,
            duplicate_groups=self.duplicate_groups,
            errors=self.errors,
            roots=self.roots or [self.root],
            prefer=self.prefer or None,
        )

    @property
    def file_count(self) -> int:
        return len(self.files)


def default_dupes_dir(root: Path) -> Path:
    """Default quarantine tree: <root>/dupes (e.g. /srv/music/dupes)."""
    return (root / "dupes").resolve()


def _should_prune_dir(dirpath: Path, skip_dirs: list[Path]) -> bool:
    resolved = dirpath.resolve()
    for skip in skip_dirs:
        try:
            resolved.relative_to(skip)
            return True
        except ValueError:
            continue
    return False


def discover_audio_files(
    root: Path,
    *,
    status: StatusFn = _default_status,
    show_progress: bool = True,
    skip_dirs: list[Path] | None = None,
) -> list[str]:
    """Walk ROOT and return absolute paths of audio files (.mp3, .m4a).

    Directories under any path in skip_dirs (default: <root>/dupes) are pruned.
    """
    root = root.resolve()
    if skip_dirs is None:
        skip_dirs = [default_dupes_dir(root)]
    else:
        skip_dirs = [p.resolve() for p in skip_dirs]

    status(f"Walking {root} for audio files ({', '.join(sorted(AUDIO_EXTENSIONS))})…")
    if skip_dirs:
        status("  skipping: " + ", ".join(str(p) for p in skip_dirs))
    paths: list[str] = []
    dirs_seen = 0
    for dirpath, dirnames, filenames in os.walk(root):
        # Prune excluded trees in-place
        current = Path(dirpath)
        dirnames[:] = [
            d
            for d in dirnames
            if not _should_prune_dir(current / d, skip_dirs)
        ]
        if _should_prune_dir(current, skip_dirs):
            dirnames[:] = []
            continue
        dirs_seen += 1
        if show_progress and dirs_seen % 200 == 0:
            status(f"  …visited {dirs_seen} dirs, found {len(paths)} audio files so far")
        for name in filenames:
            if Path(name).suffix.lower() in AUDIO_EXTENSIONS:
                paths.append(str((Path(dirpath) / name).resolve()))
    status(f"Found {len(paths)} audio file(s) in {dirs_seen} director(ies).")
    return paths


# Back-compat name
discover_mp3_files = discover_audio_files


def _hash_one(path_str: str) -> tuple[str, dict[str, Any] | None, str | None]:
    """Worker: return (path, record_dict|None, error|None)."""
    path = Path(path_str)
    try:
        st = path.stat()
        digest, audio_len = hash_audio(path)
        if audio_len == 0:
            return path_str, None, "empty audio body after stripping tags"
        rec = {
            "sha256": digest,
            "size": st.st_size,
            "mtime_ns": getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9)),
            "audio_bytes": audio_len,
            "inode": st.st_ino,
            "device": st.st_dev,
        }
        return path_str, rec, None
    except Exception as exc:  # noqa: BLE001 — collect per-file errors
        return path_str, None, str(exc)


def _short_name(path_str: str, width: int = 48) -> str:
    name = Path(path_str).name
    if len(name) <= width:
        return name
    return name[: width - 1] + "…"


def scan_tree(
    root: str | Path,
    *,
    jobs: int = 1,
    show_progress: bool = True,
    status: StatusFn | None = None,
    dupes_dir: Path | None = None,
    prefer: list[Path] | None = None,
) -> ScanResult:
    return scan_trees(
        [root],
        jobs=jobs,
        show_progress=show_progress,
        status=status,
        dupes_dirs=[dupes_dir] if dupes_dir is not None else None,
        prefer=prefer,
    )


def scan_trees(
    roots: list[str | Path],
    *,
    jobs: int = 1,
    show_progress: bool = True,
    status: StatusFn | None = None,
    dupes_dirs: list[Path | None] | None = None,
    prefer: list[Path] | None = None,
) -> ScanResult:
    """Walk one or more roots, hash, and group identical-audio duplicates."""
    status = status or _default_status
    resolved_roots = [Path(r).resolve() for r in roots]
    for root in resolved_roots:
        if not root.is_dir():
            raise NotADirectoryError(f"Not a directory: {root}")

    prefer_resolved = [p.resolve() for p in (prefer or [])]
    skip_dirs: list[Path] = []
    if dupes_dirs is not None:
        for d in dupes_dirs:
            if d is not None:
                skip_dirs.append(d.resolve())
    else:
        # Default: <each-root>/dupes when present under that root
        for root in resolved_roots:
            skip_dirs.append(default_dupes_dir(root))

    root_label = " + ".join(str(r) for r in resolved_roots)
    status(f"Starting scan of {root_label} (jobs={jobs})")
    paths: list[str] = []
    for root in resolved_roots:
        paths.extend(
            discover_audio_files(
                root,
                status=status,
                show_progress=show_progress,
                skip_dirs=skip_dirs,
            )
        )
    # De-dupe paths if roots overlap
    paths = sorted(set(paths))

    result = ScanResult(
        root=str(resolved_roots[0]),
        roots=[str(r) for r in resolved_roots],
        prefer=[str(p) for p in prefer_resolved],
    )
    if not paths:
        status("Nothing to hash.")
        return result

    status(f"Hashing audio payloads (tags ignored) with {jobs} worker(s)…")
    records: list[tuple[str, dict[str, Any]]] = []

    def _consume(path_str: str, rec: dict[str, Any] | None, err: str | None) -> None:
        if err:
            result.errors.append({"path": path_str, "error": err})
            status(f"  ! error: {Path(path_str).name}: {err}")
            logger.warning("%s: %s", path_str, err)
        elif rec is not None:
            records.append((path_str, rec))

    if jobs <= 1:
        bar: Any = (
            tqdm(paths, total=len(paths), desc="Hashing", unit="file", dynamic_ncols=True)
            if show_progress
            else paths
        )
        for path_str in bar:
            if show_progress and hasattr(bar, "set_postfix_str"):
                bar.set_postfix_str(_short_name(path_str), refresh=False)
            path_str_out, rec, err = _hash_one(path_str)
            _consume(path_str_out, rec, err)
    else:
        status(f"  submitting {len(paths)} jobs…")
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            futures = {pool.submit(_hash_one, p): p for p in paths}
            status("  hashing…")
            done: Any = as_completed(futures)
            if show_progress:
                done = tqdm(
                    done,
                    total=len(futures),
                    desc="Hashing",
                    unit="file",
                    dynamic_ncols=True,
                )
            for fut in done:
                path_str, rec, err = fut.result()
                if show_progress and hasattr(done, "set_postfix_str"):
                    done.set_postfix_str(_short_name(path_str), refresh=False)
                _consume(path_str, rec, err)

    status(
        f"Hashed {len(records)} file(s)"
        + (f", {len(result.errors)} error(s)" if result.errors else "")
        + "."
    )
    status("Grouping by audio hash…")

    by_inode: dict[tuple[int, int], list[str]] = defaultdict(list)
    for path_str, rec in records:
        by_inode[(rec["device"], rec["inode"])].append(path_str)
    for _key, group in by_inode.items():
        if len(group) > 1:
            result.hardlink_notes.append(
                "hardlink set: " + ", ".join(sorted(group))
            )

    for path_str, rec in records:
        result.files[path_str] = {
            "sha256": rec["sha256"],
            "size": rec["size"],
            "mtime_ns": rec["mtime_ns"],
            "audio_bytes": rec["audio_bytes"],
        }

    by_hash: dict[str, list[str]] = defaultdict(list)
    for path_str, rec in records:
        by_hash[rec["sha256"]].append(path_str)

    for digest, group in sorted(by_hash.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if len(group) >= 2:
            result.duplicate_groups.append(
                {"sha256": digest, "paths": sorted(group)}
            )

    status(
        f"Done. {len(result.duplicate_groups)} duplicate group(s), "
        f"{result.file_count} unique path(s)."
    )
    return result


def format_duplicate_report(result: ScanResult) -> str:
    lines: list[str] = []
    roots = result.roots or [result.root]
    lines.append(
        f"Scanned {result.file_count} audio file(s) under {' + '.join(roots)}"
    )
    if result.prefer:
        lines.append(f"Prefer: {', '.join(result.prefer)}")
    if result.errors:
        lines.append(f"Errors: {len(result.errors)}")
    lines.append(f"Duplicate groups: {len(result.duplicate_groups)}")
    lines.append("")
    if not result.duplicate_groups:
        lines.append("No identical-audio duplicates found.")
        return "\n".join(lines)

    for i, group in enumerate(result.duplicate_groups, 1):
        lines.append(f"[{i}] sha256={group['sha256'][:16]}… ({len(group['paths'])} files)")
        for p in group["paths"]:
            lines.append(f"  {p}")
        lines.append("")
    if result.hardlink_notes:
        lines.append("Hardlinks detected:")
        for note in result.hardlink_notes:
            lines.append(f"  {note}")
    return "\n".join(lines).rstrip() + "\n"
