# mp3-dupes

Find **audio files with identical payloads** (`.mp3` and `.m4a`), ignoring tags.  
Hashing is **read-only** — tags are skipped only while hashing.

For MP3, ID3/APE tag regions are excluded. For M4A, only `mdat` media data is hashed.

Also **saves each scan** as JSON, **compares runs**, **ranks keepers**, and can
**move duplicates** under a quarantine tree (never deletes).

## Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

## Scan

```bash
mp3-dupes scan ~/Music
mp3-dupes scan ~/Music -j 4
mp3-dupes scan ~/Music /mnt/music-copy -j 8 --prefer /mnt/music-copy
mp3-dupes scan ~/Music --runs-dir ~/music-runs
mp3-dupes scan ~/Music --no-save
```

By default the scanner **skips `<root>/dupes`** so quarantined copies are not
re-matched. Override with `--dupes-dir`.

`--prefer` marks a tree that wins keeper selection on later `rank` / `move`
(stored in the run JSON). Preferred-tree files are never moved.

Default run file: `./.mp3dupes/runs/<UTC-timestamp>.json`

## Compare

```bash
# two newest runs in ./.mp3dupes/runs
mp3-dupes compare

# explicit
mp3-dupes compare runA.json runB.json

# JSON output
mp3-dupes compare --json
```

Reports: added / removed / changed paths, new vs resolved duplicate groups, membership changes.

## Export duplicate list

```bash
mp3-dupes dupes
mp3-dupes dupes .mp3dupes/runs/2026-08-17T124259.841661Z.json
```

Writes next to the run file:

- `*.dupes.txt` — readable grouped list
- `*.dupes.csv` — one row per file (`group,sha256,n_in_group,path`)

## Rank keepers

For each identical-audio group, score paths (primary) and ID3 tags (secondary),
pick one **keep**, mark the rest as move candidates.

```bash
mp3-dupes rank
mp3-dupes rank .mp3dupes/runs/….json --stdout
```

Writes:

- `*.ranked.txt` / `*.ranked.csv` — keep vs dup with scores and reason codes
- `*.move-candidates.txt` — absolute paths of non-keepers

Path signals favor an `Artist/Album/track` layout and a track-number prefix.
They penalize `(N)` copy suffixes on the file or a parent directory,
`Unknown Artist` / `Unknown Album`, and weak names. Tags break ties
(title/artist/album/track/cover). Use `--prefer` when one whole tree should win.

## Move duplicates

Relocate ranked duplicates under `<first scan root>/dupes`, preserving the path
relative to the scan root. **Dry-run unless `--apply`.** Never deletes or
overwrites keepers. With several scan roots, pass `--dest` if the first root
is not where duplicates should go.

```bash
mp3-dupes move                     # plan only → *.moved.csv
mp3-dupes move --apply             # move under <first scan root>/dupes
mp3-dupes move --dest ~/Music/dupes --apply
```

Example: `~/Music/Incoming/Artist/Album/a.mp3` →
`~/Music/dupes/Incoming/Artist/Album/a.mp3`

## Notes

- Same audio with different tags → **match**
- Re-encoded / different bitrate → **no match**
- Hardlinks are noted when detected
- License: [MIT](LICENSE)
- Original design notes: [PLAN.md](PLAN.md). Rank, move, and M4A support landed after that plan.
