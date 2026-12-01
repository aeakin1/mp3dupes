"""Heuristically pick a keeper vs duplicates within identical-audio groups."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mutagen import MutagenError
from mutagen.easyid3 import EasyID3
from mutagen.id3 import ID3, ID3NoHeaderError
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4StreamInfoError


COPY_SUFFIX_RE = re.compile(r" \((\d+)\)\.(mp3|m4a)$", re.IGNORECASE)
TRACK_PREFIX_RE = re.compile(
    r"^(\d{1,3}([.-]\d{1,3})?\s*[-.]\s+|\d{1,3}\.\s+)",
    re.IGNORECASE,
)
GARBAGE_NAME_RE = re.compile(r"^-\s*\(\d+\)\.(mp3|m4a)$", re.IGNORECASE)
HEX_STUB_RE = re.compile(r"(^|[_\s-])[0-9a-f]{8}\.(mp3|m4a)$", re.IGNORECASE)
COPY_DIR_RE = re.compile(r"(?i)(?: \(\d+\)| copy(?: \d+)?| - copy)$")
# Folder names that are collection roots, not Artist or Album.
_GENERIC_DIR_NAMES = frozenset(
    {
        "audio",
        "desktop",
        "documents",
        "downloads",
        "home",
        "itunes",
        "itunes media",
        "library",
        "m4a",
        "media",
        "mnt",
        "mp3",
        "mp3s",
        "music",
        "songs",
        "srv",
        "users",
        "volumes",
    }
)


@dataclass
class RankedFile:
    path: str
    role: str  # keep | dup
    score: int
    path_score: int
    tag_score: int
    reasons: list[str] = field(default_factory=list)
    title: str = ""
    artist: str = ""
    album: str = ""


@dataclass
class RankedGroup:
    sha256: str
    files: list[RankedFile]

    @property
    def keep(self) -> RankedFile:
        for f in self.files:
            if f.role == "keep":
                return f
        return self.files[0]

    @property
    def dups(self) -> list[RankedFile]:
        return [f for f in self.files if f.role == "dup"]


def _is_generic_dir(name: str) -> bool:
    low = name.lower()
    return low in _GENERIC_DIR_NAMES or low.startswith("unknown")


def _dir_parts(path: str) -> list[str]:
    return [
        part
        for part in Path(path).parts[:-1]
        if part not in ("/", "\\") and not (len(part) == 2 and part[1] == ":")
    ]


def _layout_kind(path: str) -> str:
    """``album`` when the two nearest real directories look like Artist/Album."""
    dirs = _dir_parts(path)
    if not dirs or _is_generic_dir(dirs[-1]) or COPY_DIR_RE.search(dirs[-1]):
        return "none"
    if (
        len(dirs) >= 2
        and not _is_generic_dir(dirs[-2])
        and not COPY_DIR_RE.search(dirs[-2])
    ):
        return "album"
    return "artist"


def score_path(path: str) -> tuple[int, list[str]]:
    """Path-only score and reason codes."""
    score = 0
    reasons: list[str] = []
    name = Path(path).name

    if any(COPY_DIR_RE.search(part) for part in _dir_parts(path)):
        score -= 40
        reasons.append("copy_dir")

    m = COPY_SUFFIX_RE.search(name)
    if m:
        score -= 40
        # Prefer (1) over (9) among copies
        score -= min(int(m.group(1)), 20)
        reasons.append("copy_suffix")

    if "Unknown Artist" in path or "Unknown Album" in path:
        score -= 25
        reasons.append("unknown_placeholder")

    if GARBAGE_NAME_RE.match(name):
        score -= 45
        reasons.append("garbage_basename")
    elif HEX_STUB_RE.search(name):
        score -= 30
        reasons.append("hex_stub_name")
    elif Path(name).stem in {"-", "track"} or name.startswith("- "):
        score -= 20
        reasons.append("weak_basename")

    if TRACK_PREFIX_RE.match(name):
        score += 15
        reasons.append("has_tracknum")

    kind = _layout_kind(path)
    if kind == "album":
        score += 10
        reasons.append("album_layout")
    elif kind == "artist":
        score += 2
        reasons.append("artist_only_layout")

    # Prefer slightly longer, more descriptive basenames (capped)
    stem_len = len(Path(name).stem)
    bonus = min(stem_len // 20, 5)
    if bonus:
        score += bonus
        reasons.append("longer_name")

    return score, reasons


def _easy_text(audio: Any, key: str) -> str:
    try:
        vals = audio.get(key)
        if not vals:
            return ""
        return str(vals[0]).strip()
    except Exception:  # noqa: BLE001
        return ""


def _mp4_text(audio: MP4, key: str) -> str:
    try:
        vals = audio.tags.get(key) if audio.tags else None
        if not vals:
            return ""
        return str(vals[0]).strip()
    except Exception:  # noqa: BLE001
        return ""


def read_tags(path: str) -> tuple[int, list[str], str, str, str]:
    """Return (tag_score, reasons, title, artist, album)."""
    reasons: list[str] = []
    title = artist = album = ""
    track = date = ""
    score = 0
    p = Path(path)
    try:
        if p.suffix.lower() in {".m4a", ".m4b", ".mp4"}:
            try:
                mp4 = MP4(str(p))
                title = _mp4_text(mp4, "\xa9nam")
                artist = _mp4_text(mp4, "\xa9ART")
                album = _mp4_text(mp4, "\xa9alb")
                # tracknumber is often (track, total)
                try:
                    tr = mp4.tags.get("trkn") if mp4.tags else None
                    if tr and tr[0]:
                        track = str(tr[0][0])
                except Exception:  # noqa: BLE001
                    track = ""
                date = _mp4_text(mp4, "\xa9day")
                if mp4.tags and mp4.tags.get("covr"):
                    score += 5
                    reasons.append("has_cover")
            except (MP4StreamInfoError, MutagenError):
                reasons.append("tag_error:MP4")
                score -= 5
        else:
            try:
                easy = EasyID3(str(p))
            except ID3NoHeaderError:
                easy = None
            except MutagenError:
                easy = None

            if easy is not None:
                title = _easy_text(easy, "title")
                artist = _easy_text(easy, "artist")
                album = _easy_text(easy, "album")
                track = _easy_text(easy, "tracknumber")
                date = _easy_text(easy, "date") or _easy_text(easy, "originaldate")
            else:
                try:
                    mp3 = MP3(str(p))
                    tags = mp3.tags
                    if tags is not None:
                        title = str(tags.get("TIT2", "") or "").strip()
                        artist = str(tags.get("TPE1", "") or "").strip()
                        album = str(tags.get("TALB", "") or "").strip()
                except MutagenError:
                    pass

            try:
                id3 = ID3(str(p))
                if id3.getall("APIC"):
                    score += 5
                    reasons.append("has_cover")
            except (ID3NoHeaderError, MutagenError):
                pass

        if title and title not in {"-", "Unknown", "Unknown Title"}:
            score += 20
            reasons.append("has_title")
        else:
            score -= 15
            reasons.append("missing_or_weak_title")

        if artist and not artist.lower().startswith("unknown"):
            score += 15
            reasons.append("has_artist")
        elif artist.lower().startswith("unknown") if artist else False:
            score -= 10
            reasons.append("unknown_artist_tag")
        else:
            score -= 5
            reasons.append("missing_artist")

        if album and not album.lower().startswith("unknown"):
            score += 12
            reasons.append("has_album")
        elif album.lower().startswith("unknown") if album else False:
            score -= 8
            reasons.append("unknown_album_tag")

        if track:
            score += 8
            reasons.append("has_track_tag")
        if date:
            score += 5
            reasons.append("has_date")

    except Exception as exc:  # noqa: BLE001
        reasons.append(f"tag_error:{type(exc).__name__}")
        score -= 5

    return score, reasons, title, artist, album


def _under_any(path: str, prefixes: list[str]) -> bool:
    p = Path(path)
    for pref in prefixes:
        try:
            p.resolve().relative_to(Path(pref).resolve())
            return True
        except ValueError:
            # Also accept non-resolved string prefix (CIFS quirks)
            if path.startswith(pref.rstrip("/") + "/") or path == pref.rstrip("/"):
                return True
    return False


PREFER_BONUS = 1_000_000


def score_file(path: str, *, prefer: list[str] | None = None) -> RankedFile:
    path_score, path_reasons = score_path(path)
    tag_score, tag_reasons, title, artist, album = read_tags(path)
    reasons = path_reasons + tag_reasons
    if prefer and _under_any(path, prefer):
        path_score += PREFER_BONUS
        reasons.insert(0, "preferred_tree")
    # Total: path dominates (×1000), tags secondary (×10)
    total = path_score * 1000 + tag_score * 10
    return RankedFile(
        path=path,
        role="dup",  # assigned later
        score=total,
        path_score=path_score,
        tag_score=tag_score,
        reasons=reasons,
        title=title,
        artist=artist,
        album=album,
    )


def rank_group(
    sha256: str,
    paths: list[str],
    *,
    prefer: list[str] | None = None,
) -> RankedGroup:
    ranked = [score_file(p, prefer=prefer) for p in paths]
    # Within-group: boost longest basename (helps truncated remasters)
    max_stem = max((len(Path(f.path).stem) for f in ranked), default=0)
    for f in ranked:
        if max_stem > 0 and len(Path(f.path).stem) == max_stem:
            f.path_score += 3
            f.score = f.path_score * 1000 + f.tag_score * 10
            if "longest_in_group" not in f.reasons:
                f.reasons.append("longest_in_group")
    # Best score first; lexicographically smaller path wins ties.
    ranked.sort(key=lambda f: (-f.score, -f.path_score, -f.tag_score, f.path))
    for i, f in enumerate(ranked):
        f.role = "keep" if i == 0 else "dup"
    return RankedGroup(sha256=sha256, files=ranked)


def rank_run(
    run: dict[str, Any],
    *,
    prefer: list[str] | None = None,
) -> list[RankedGroup]:
    prefs = prefer if prefer is not None else list(run.get("prefer") or [])
    groups: list[RankedGroup] = []
    for group in run.get("duplicate_groups") or []:
        paths = list(group.get("paths") or [])
        if len(paths) < 2:
            continue
        groups.append(
            rank_group(str(group.get("sha256", "")), paths, prefer=prefs or None)
        )
    return groups


def format_ranked_text(run: dict[str, Any], groups: list[RankedGroup]) -> str:
    roots = run.get("roots") or [run.get("root", "")]
    lines: list[str] = [
        f"root: {run.get('root', '')}",
        f"roots: {' + '.join(str(r) for r in roots)}",
        f"prefer: {', '.join(run.get('prefer') or [])}",
        f"created_at: {run.get('created_at', '')}",
        f"file_count: {run.get('file_count', len(run.get('files') or {}))}",
        f"duplicate_groups: {len(groups)}",
        f"keepers: {sum(1 for g in groups if g.files)}",
        f"move_candidates: {sum(len(g.dups) for g in groups)}",
        "",
    ]
    if not groups:
        lines.append("No identical-audio duplicates.")
        return "\n".join(lines) + "\n"

    for i, group in enumerate(groups, 1):
        lines.append(
            f"[{i}] sha256={group.sha256} ({len(group.files)} files)"
        )
        for f in group.files:
            reason = ",".join(f.reasons[:8])
            lines.append(
                f"  {f.role.upper():4} score={f.score} "
                f"(path={f.path_score} tag={f.tag_score}) [{reason}]"
            )
            lines.append(f"       {f.path}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
