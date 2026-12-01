> Design notes from before rank, move, and M4A support. The README describes the current CLI.

---
name: MP3 Audio Duplicate Scanner
overview: Python CLI that hashes MP3 audio bodies (tags stripped in memory only), reports duplicates, saves each run to JSON, and diffs two runs for added/removed/changed files and duplicate-set changes.
todos:
  - id: scaffold
    content: Scaffold mp3dupes package (pyproject, cli, strip, scan, store, compare)
    status: in_progress
  - id: strip-hash
    content: Implement ID3v1/v2/APE strip + SHA-256 of audio body (read-only)
    status: pending
  - id: scan-report
    content: Walk tree, group by hash, print duplicate sets with progress
    status: pending
  - id: save-runs
    content: Persist each scan as a JSON run manifest (files, hashes, dup groups, metadata)
    status: pending
  - id: compare-runs
    content: "CLI compare mode: diff two run files (added/removed/changed/dup deltas)"
    status: pending
isProject: false
---

# MP3 identical-audio scanner

## Difficulty: moderate (small project)

| Scope | Effort |
|-------|--------|
| Strip ID3v1/v2 (+ APE), SHA-256 body, group duplicates | ~2–4 hours |
| Save runs + compare two runs | +1–2 hours |
| Also skip Xing/LAME “Info” frame in stream | +2–4 hours |
| Decode to PCM and compare (re-encodes) | different tool; out of scope |

“Ignore headers and tags” / “audio data identical” = **same encoded MP3 frames after stripping tags**, not acoustic fingerprinting.

## How it works

```mermaid
flowchart LR
  walk[Walk tree for .mp3] --> strip[Strip ID3v2 / ID3v1 / APE in memory]
  strip --> hash[SHA-256 of remaining bytes]
  hash --> group[Group by hash]
  group --> report[Print duplicate sets]
  group --> save[Save run JSON]
  save --> compare[Compare two runs]
```

1. Recursively find `*.mp3` (case-insensitive).
2. For each file, read bytes and remove **in memory only**:
   - **ID3v2** at start, **ID3v1** at end, **APE** if present
3. Hash the leftover bitstream.
4. Index `hash -> [paths]`; report groups with 2+ files.
5. **Save the full run** to a JSON manifest (default on every scan).
6. **Compare** two manifests on a later rerun.

Identical tags-different copies match. Re-encodes do not.

## Safety: files are never modified

- Read-only opens; strip is in-memory only.
- No retag / rename / delete (report-only).
- Run JSON is new sidecar data written only where you choose (`--out` / default runs dir), never into the MP3s.

## Run persistence (every scan)

Default: write a timestamped file under `./.mp3dupes/runs/` (or `--runs-dir`), unless `--no-save`.

Example path: `.mp3dupes/runs/2026-08-16T211500Z.json`

Manifest schema (concrete):

```json
{
  "version": 1,
  "created_at": "2026-08-16T21:15:00Z",
  "root": "/path/to/music",
  "file_count": 1234,
  "files": {
    "/path/to/music/a.mp3": {
      "sha256": "abc...",
      "size": 4242420,
      "mtime_ns": 1710000000000000000
    }
  },
  "duplicate_groups": [
    { "sha256": "abc...", "paths": ["/path/to/music/a.mp3", "/path/to/music/copy.mp3"] }
  ]
}
```

Paths stored as absolute resolved paths so later compares are stable.

## Compare mode

```bash
mp3-dupes scan /path/to/music               # prints dups + saves run
mp3-dupes compare RUN_A.json RUN_B.json      # or --latest vs previous
mp3-dupes compare --runs-dir .mp3dupes/runs  # auto: newest vs previous
```

Diff report (stdout + optional `--json`):

| Category | Meaning |
|----------|---------|
| **Added** | Path in B only |
| **Removed** | Path in A only |
| **Changed** | Same path, different audio SHA-256 (retagged alone does **not** change hash) |
| **Unchanged** | Same path + same hash (count only) |
| **New duplicate groups** | Hash with 2+ files in B that was unique or absent in A |
| **Resolved duplicates** | Hash that was a dup group in A but not in B |
| **Grew / shrank groups** | Same hash, path set membership changed |

Also print summary counts at the top.

## Implementation choice

- **Language:** Python 3.9+
- **CLI:** Click — subcommands `scan` and `compare`
- **Tag strip:** manual ID3v2 / ID3v1 / APE offset detection (read-only; no mutagen write path)
- **Deps:** `click`, `tqdm`
- **Perf:** stream/hash per file; optional `-j N` process pool for scan
- **Layout:**

```
mp3dupes/
  pyproject.toml
  mp3dupes/cli.py
  mp3dupes/strip.py
  mp3dupes/scan.py
  mp3dupes/store.py     # load/save run JSON
  mp3dupes/compare.py   # diff two runs
  README.md
```

Install: `pip install -e .` → `mp3-dupes`.

## Edge cases

- Truncated / non-MP3 → skip with warning; record under `errors` in the run file
- Zero-length body after strip → warn
- Hardlinks / same inode → note in report if detected
- Compare across different roots → still works by absolute path; document that moved trees show as remove+add

## Out of scope (v1)

- Perceptual fingerprinting
- MP3 vs M4A/FLAC
- Auto-delete
- SQLite history DB (JSON run files are enough)

## Bottom line

Still a focused weekend CLI. Adding save/compare is a thin layer on top of the hash index and makes reruns useful for watching library drift.
