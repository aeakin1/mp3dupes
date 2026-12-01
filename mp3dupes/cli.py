"""Click CLI for mp3-dupes."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import click

from mp3dupes.compare import compare_runs, format_compare_report
from mp3dupes.move import default_move_dest, move_from_run
from mp3dupes.rank import format_ranked_text, rank_run
from mp3dupes.report import export_dupes, export_moved, export_ranked, format_dupes_text
from mp3dupes.scan import default_dupes_dir, format_duplicate_report, scan_trees
from mp3dupes.store import (
    default_runs_dir,
    latest_two_runs,
    list_run_files,
    load_run,
    run_filename,
    save_run,
)


def _resolve_run_file(
    run_file: Path | None,
    runs_dir: Path | None,
) -> Path:
    if run_file is not None:
        return run_file
    base = runs_dir if runs_dir is not None else default_runs_dir()
    files = list_run_files(base)
    if not files:
        raise FileNotFoundError(f"No run files in {base}")
    return files[-1]


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.option("-v", "--verbose", count=True, help="Increase log verbosity.")
def main(verbose: int) -> None:
    """Find MP3s with identical audio data (tags ignored). Save and compare runs."""
    level = logging.WARNING
    if verbose == 1:
        level = logging.INFO
    elif verbose >= 2:
        level = logging.DEBUG
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )


@main.command("scan")
@click.argument(
    "roots",
    nargs=-1,
    required=True,
    type=click.Path(exists=True, file_okay=False, readable=True, path_type=Path),
)
@click.option(
    "-j",
    "--jobs",
    type=click.IntRange(min=1),
    default=1,
    show_default=True,
    help="Parallel hash workers.",
)
@click.option(
    "--runs-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="Directory for run JSON files (default: ./.mp3dupes/runs).",
)
@click.option(
    "--out",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Explicit path for this run JSON (overrides --runs-dir naming).",
)
@click.option(
    "--no-save",
    is_flag=True,
    default=False,
    help="Do not write a run JSON file.",
)
@click.option(
    "--no-progress",
    is_flag=True,
    default=False,
    help="Disable the progress bar.",
)
@click.option(
    "--dupes-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    multiple=True,
    help="Skip this tree while scanning (repeatable). "
    "Default: <each-root>/dupes.",
)
@click.option(
    "--prefer",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=None,
    multiple=True,
    help="Preferred tree(s) when ranking keepers (repeatable). "
    "Stored in the run for rank/move.",
)
def scan_cmd(
    roots: tuple[Path, ...],
    jobs: int,
    runs_dir: Path | None,
    out: Path | None,
    no_save: bool,
    no_progress: bool,
    dupes_dir: tuple[Path, ...],
    prefer: tuple[Path, ...],
) -> None:
    """Scan ROOT(s) for MP3s, report identical-audio duplicates, save a run."""
    root_list = list(roots)
    if dupes_dir:
        skip_list: list[Path | None] = list(dupes_dir)
    else:
        skip_list = [default_dupes_dir(r) for r in root_list]
    prefer_list = list(prefer)
    click.echo(
        f"mp3-dupes scan: {' + '.join(str(r) for r in root_list)}"
        + (f" prefer={prefer_list}" if prefer_list else "")
        + f" (skip {skip_list})",
        err=True,
    )
    try:
        result = scan_trees(
            root_list,
            jobs=jobs,
            show_progress=not no_progress,
            status=lambda msg: click.echo(msg, err=True),
            dupes_dirs=skip_list,
            prefer=prefer_list or None,
        )
    except KeyboardInterrupt:
        click.echo("\nInterrupted.", err=True)
        sys.exit(130)
    except Exception as exc:
        click.echo(f"error: {exc}", err=True)
        sys.exit(1)

    click.echo(format_duplicate_report(result), nl=False)

    if no_save:
        click.echo("Run not saved (--no-save).", err=True)
        return

    click.echo("Writing run manifest…", err=True)
    run = result.to_run()
    if out is not None:
        dest = out
    else:
        base = runs_dir if runs_dir is not None else default_runs_dir()
        dest = base / run_filename(run["created_at"])
    save_run(run, dest)
    click.echo(f"Saved run: {dest}")


@main.command("compare")
@click.argument(
    "run_a",
    required=False,
    type=click.Path(exists=True, dir_okay=False, readable=True, path_type=Path),
)
@click.argument(
    "run_b",
    required=False,
    type=click.Path(exists=True, dir_okay=False, readable=True, path_type=Path),
)
@click.option(
    "--runs-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="If RUN_A/RUN_B omitted, compare the two newest JSON files here "
    "(default: ./.mp3dupes/runs).",
)
@click.option(
    "--json",
    "as_json",
    is_flag=True,
    default=False,
    help="Emit machine-readable JSON instead of text.",
)
def compare_cmd(
    run_a: Path | None,
    run_b: Path | None,
    runs_dir: Path | None,
    as_json: bool,
) -> None:
    """Diff two scan runs (explicit paths, or two newest in --runs-dir)."""
    try:
        if run_a is None and run_b is None:
            base = runs_dir if runs_dir is not None else default_runs_dir()
            run_a, run_b = latest_two_runs(base)
            click.echo(f"Using runs:\n  A={run_a}\n  B={run_b}\n", err=True)
        elif run_a is None or run_b is None:
            raise click.UsageError("Provide both RUN_A and RUN_B, or neither (auto).")

        a = load_run(run_a)
        b = load_run(run_b)
        diff = compare_runs(a, b)
    except Exception as exc:
        click.echo(f"error: {exc}", err=True)
        sys.exit(1)

    if as_json:
        click.echo(json.dumps(diff.to_dict(), indent=2))
    else:
        click.echo(format_compare_report(diff), nl=False)


@main.command("dupes")
@click.argument(
    "run_file",
    required=False,
    type=click.Path(exists=True, dir_okay=False, readable=True, path_type=Path),
)
@click.option(
    "--runs-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="If RUN_FILE omitted, use the newest JSON in this dir "
    "(default: ./.mp3dupes/runs).",
)
@click.option(
    "-o",
    "--out-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="Write dupes.txt and dupes.csv here (default: beside the run file).",
)
@click.option(
    "--stdout",
    "to_stdout",
    is_flag=True,
    default=False,
    help="Print the text list to stdout instead of (or as well as) writing files.",
)
def dupes_cmd(
    run_file: Path | None,
    runs_dir: Path | None,
    out_dir: Path | None,
    to_stdout: bool,
) -> None:
    """Export a duplicate list (text + CSV) from a saved run."""
    try:
        run_file = _resolve_run_file(run_file, runs_dir)
        click.echo(f"Using run: {run_file}", err=True)
        run = load_run(run_file)
    except Exception as exc:
        click.echo(f"error: {exc}", err=True)
        sys.exit(1)

    groups = run.get("duplicate_groups") or []
    click.echo(
        f"{len(groups)} duplicate group(s), "
        f"{sum(len(g.get('paths') or []) for g in groups)} file(s) involved",
        err=True,
    )

    if to_stdout:
        click.echo(format_dupes_text(run), nl=False)

    dest = out_dir if out_dir is not None else run_file.parent
    stem = run_file.stem
    written = export_dupes(
        run,
        text_path=dest / f"{stem}.dupes.txt",
        csv_path=dest / f"{stem}.dupes.csv",
    )
    for kind, path in written.items():
        click.echo(f"Wrote {kind}: {path}")


@main.command("rank")
@click.argument(
    "run_file",
    required=False,
    type=click.Path(exists=True, dir_okay=False, readable=True, path_type=Path),
)
@click.option(
    "--runs-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="If RUN_FILE omitted, use the newest JSON in this dir "
    "(default: ./.mp3dupes/runs).",
)
@click.option(
    "-o",
    "--out-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="Write ranked exports here (default: beside the run file).",
)
@click.option(
    "--stdout",
    "to_stdout",
    is_flag=True,
    default=False,
    help="Print the ranked text list to stdout.",
)
@click.option(
    "--prefer",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    multiple=True,
    help="Override preferred tree(s) (default: from run JSON).",
)
def rank_cmd(
    run_file: Path | None,
    runs_dir: Path | None,
    out_dir: Path | None,
    to_stdout: bool,
    prefer: tuple[Path, ...],
) -> None:
    """Score each duplicate group and mark one keeper vs move candidates."""
    try:
        run_file = _resolve_run_file(run_file, runs_dir)
        click.echo(f"Using run: {run_file}", err=True)
        run = load_run(run_file)
    except Exception as exc:
        click.echo(f"error: {exc}", err=True)
        sys.exit(1)

    prefer_list = [str(p.resolve()) for p in prefer] if prefer else None
    if prefer_list is None and run.get("prefer"):
        prefer_list = list(run["prefer"])
    click.echo(
        "Ranking duplicate groups (path first, tags second"
        + (f", prefer={prefer_list}" if prefer_list else "")
        + ")…",
        err=True,
    )
    try:
        groups = rank_run(run, prefer=prefer_list)
    except Exception as exc:
        click.echo(f"error: {exc}", err=True)
        sys.exit(1)

    n_dups = sum(len(g.dups) for g in groups)
    click.echo(
        f"{len(groups)} group(s), {len(groups)} keeper(s), {n_dups} move candidate(s)",
        err=True,
    )

    if to_stdout:
        click.echo(format_ranked_text(run, groups), nl=False)

    dest = out_dir if out_dir is not None else run_file.parent
    stem = run_file.stem
    written = export_ranked(
        run,
        groups,
        text_path=dest / f"{stem}.ranked.txt",
        csv_path=dest / f"{stem}.ranked.csv",
        candidates_path=dest / f"{stem}.move-candidates.txt",
    )
    for kind, path in written.items():
        click.echo(f"Wrote {kind}: {path}")


@main.command("move")
@click.argument(
    "run_file",
    required=False,
    type=click.Path(exists=True, dir_okay=False, readable=True, path_type=Path),
)
@click.option(
    "--runs-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="If RUN_FILE omitted, use the newest JSON in this dir "
    "(default: ./.mp3dupes/runs).",
)
@click.option(
    "--dest",
    "dest_root",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="Quarantine root for duplicate files (default: <first scan root>/dupes).",
)
@click.option(
    "--apply",
    "do_apply",
    is_flag=True,
    default=False,
    help="Actually move files. Without this flag, only plan and write CSV.",
)
@click.option(
    "-o",
    "--out-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="Write moved.csv / ranked exports here (default: beside the run file).",
)
@click.option(
    "--prefer",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    multiple=True,
    help="Override preferred tree(s); files under these are never moved.",
)
def move_cmd(
    run_file: Path | None,
    runs_dir: Path | None,
    dest_root: Path | None,
    do_apply: bool,
    out_dir: Path | None,
    prefer: tuple[Path, ...],
) -> None:
    """Move ranked duplicates under DEST (dry-run unless --apply). Never deletes."""
    try:
        run_file = _resolve_run_file(run_file, runs_dir)
        click.echo(f"Using run: {run_file}", err=True)
        run = load_run(run_file)
    except Exception as exc:
        click.echo(f"error: {exc}", err=True)
        sys.exit(1)

    prefer_list = [str(p.resolve()) for p in prefer] if prefer else None
    if dest_root is None:
        try:
            dest_root = default_move_dest(run)
        except ValueError as exc:
            click.echo(f"error: {exc}", err=True)
            sys.exit(1)
        roots = list(run.get("roots") or [])
        if len(roots) > 1:
            click.echo(
                f"Several scan roots; quarantining under the first ({roots[0]}). "
                "Pass --dest to choose another.",
                err=True,
            )
    mode = "APPLY" if do_apply else "DRY-RUN"
    click.echo(f"mp3-dupes move [{mode}] → {dest_root}", err=True)
    try:
        groups, items = move_from_run(
            run,
            dest_root=dest_root,
            apply=do_apply,
            prefer=prefer_list,
            status=lambda msg: click.echo(msg, err=True),
        )
    except Exception as exc:
        click.echo(f"error: {exc}", err=True)
        sys.exit(1)

    counts: dict[str, int] = {}
    for item in items:
        counts[item.status] = counts.get(item.status, 0) + 1
    click.echo(
        "Summary: "
        + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())),
        err=True,
    )

    dest = out_dir if out_dir is not None else run_file.parent
    stem = run_file.stem
    # Always refresh ranked exports alongside move plan
    written = export_ranked(
        run,
        groups,
        text_path=dest / f"{stem}.ranked.txt",
        csv_path=dest / f"{stem}.ranked.csv",
        candidates_path=dest / f"{stem}.move-candidates.txt",
    )
    moved_path = export_moved(items, csv_path=dest / f"{stem}.moved.csv")
    written["moved"] = moved_path
    for kind, path in written.items():
        click.echo(f"Wrote {kind}: {path}")

    if not do_apply:
        click.echo(
            "Dry-run only. Re-run with --apply to move files.",
            err=True,
        )


if __name__ == "__main__":
    main()
