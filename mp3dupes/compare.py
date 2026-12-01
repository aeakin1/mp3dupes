"""Diff two scan run manifests."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class CompareResult:
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    changed: list[dict[str, str]] = field(default_factory=list)
    unchanged_count: int = 0
    new_duplicate_groups: list[dict[str, Any]] = field(default_factory=list)
    resolved_duplicate_groups: list[dict[str, Any]] = field(default_factory=list)
    grew_groups: list[dict[str, Any]] = field(default_factory=list)
    shrank_groups: list[dict[str, Any]] = field(default_factory=list)
    run_a: str = ""
    run_b: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_a": self.run_a,
            "run_b": self.run_b,
            "summary": {
                "added": len(self.added),
                "removed": len(self.removed),
                "changed": len(self.changed),
                "unchanged": self.unchanged_count,
                "new_duplicate_groups": len(self.new_duplicate_groups),
                "resolved_duplicate_groups": len(self.resolved_duplicate_groups),
                "grew_groups": len(self.grew_groups),
                "shrank_groups": len(self.shrank_groups),
            },
            "added": self.added,
            "removed": self.removed,
            "changed": self.changed,
            "new_duplicate_groups": self.new_duplicate_groups,
            "resolved_duplicate_groups": self.resolved_duplicate_groups,
            "grew_groups": self.grew_groups,
            "shrank_groups": self.shrank_groups,
        }


def _dup_map(run: dict[str, Any]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for g in run.get("duplicate_groups") or []:
        digest = g["sha256"]
        out[digest] = set(g.get("paths") or [])
    return out


def compare_runs(run_a: dict[str, Any], run_b: dict[str, Any]) -> CompareResult:
    files_a: dict[str, Any] = run_a.get("files") or {}
    files_b: dict[str, Any] = run_b.get("files") or {}
    paths_a = set(files_a)
    paths_b = set(files_b)

    result = CompareResult(
        run_a=str(run_a.get("created_at", "")),
        run_b=str(run_b.get("created_at", "")),
    )
    result.added = sorted(paths_b - paths_a)
    result.removed = sorted(paths_a - paths_b)

    for path in sorted(paths_a & paths_b):
        ha = files_a[path].get("sha256")
        hb = files_b[path].get("sha256")
        if ha == hb:
            result.unchanged_count += 1
        else:
            result.changed.append(
                {"path": path, "sha256_a": ha or "", "sha256_b": hb or ""}
            )

    dups_a = _dup_map(run_a)
    dups_b = _dup_map(run_b)
    hashes_a = set(dups_a)
    hashes_b = set(dups_b)

    for digest in sorted(hashes_b - hashes_a):
        result.new_duplicate_groups.append(
            {"sha256": digest, "paths": sorted(dups_b[digest])}
        )
    for digest in sorted(hashes_a - hashes_b):
        result.resolved_duplicate_groups.append(
            {"sha256": digest, "paths": sorted(dups_a[digest])}
        )
    for digest in sorted(hashes_a & hashes_b):
        a_set, b_set = dups_a[digest], dups_b[digest]
        if b_set - a_set and not (a_set - b_set):
            result.grew_groups.append(
                {
                    "sha256": digest,
                    "added_paths": sorted(b_set - a_set),
                    "paths": sorted(b_set),
                }
            )
        elif a_set - b_set and not (b_set - a_set):
            result.shrank_groups.append(
                {
                    "sha256": digest,
                    "removed_paths": sorted(a_set - b_set),
                    "paths": sorted(b_set),
                }
            )
        elif a_set != b_set:
            # both added and removed members
            result.grew_groups.append(
                {
                    "sha256": digest,
                    "added_paths": sorted(b_set - a_set),
                    "removed_paths": sorted(a_set - b_set),
                    "paths": sorted(b_set),
                }
            )

    return result


def format_compare_report(diff: CompareResult) -> str:
    s = diff.to_dict()["summary"]
    lines = [
        f"Compare runs: {diff.run_a or 'A'} → {diff.run_b or 'B'}",
        f"  added={s['added']}  removed={s['removed']}  changed={s['changed']}  "
        f"unchanged={s['unchanged']}",
        f"  new_dup_groups={s['new_duplicate_groups']}  "
        f"resolved_dup_groups={s['resolved_duplicate_groups']}  "
        f"grew={s['grew_groups']}  shrank={s['shrank_groups']}",
        "",
    ]

    def _section(title: str, items: list) -> None:
        if not items:
            return
        lines.append(f"{title} ({len(items)}):")
        for item in items:
            if isinstance(item, str):
                lines.append(f"  {item}")
            elif isinstance(item, dict) and "path" in item:
                lines.append(
                    f"  {item['path']}\n"
                    f"    {item.get('sha256_a', '')[:16]}… → {item.get('sha256_b', '')[:16]}…"
                )
            elif isinstance(item, dict) and "sha256" in item:
                lines.append(f"  sha256={item['sha256'][:16]}…")
                for p in item.get("paths") or []:
                    lines.append(f"    {p}")
                for p in item.get("added_paths") or []:
                    lines.append(f"    + {p}")
                for p in item.get("removed_paths") or []:
                    lines.append(f"    - {p}")
        lines.append("")

    _section("Added", diff.added)
    _section("Removed", diff.removed)
    _section("Changed (same path, different audio hash)", diff.changed)
    _section("New duplicate groups", diff.new_duplicate_groups)
    _section("Resolved duplicate groups", diff.resolved_duplicate_groups)
    _section("Grew / membership-changed groups", diff.grew_groups)
    _section("Shrank groups", diff.shrank_groups)

    if (
        not diff.added
        and not diff.removed
        and not diff.changed
        and not diff.new_duplicate_groups
        and not diff.resolved_duplicate_groups
        and not diff.grew_groups
        and not diff.shrank_groups
    ):
        lines.append("No differences in paths, hashes, or duplicate groups.")

    return "\n".join(lines).rstrip() + "\n"
