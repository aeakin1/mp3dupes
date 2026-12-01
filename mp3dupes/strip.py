"""Locate the audio byte range inside MP3/M4A files (tags ignored, file untouched)."""

from __future__ import annotations

import hashlib
from pathlib import Path


AUDIO_EXTENSIONS = {".mp3", ".m4a"}


def _synchsafe_to_int(b: bytes) -> int:
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def _id3v2_len(header10: bytes) -> int | None:
    """Return total ID3v2 tag length including the 10-byte header, or None."""
    if len(header10) < 10 or header10[0:3] != b"ID3":
        return None
    body = _synchsafe_to_int(header10[6:10])
    # footer flag (v2.4 bit 4 of flags byte)
    footer = 10 if (header10[5] & 0x10) else 0
    return 10 + body + footer


def _find_ape_footer(data: bytes, end: int) -> int | None:
    """If an APE tag footer sits just before `end`, return start offset of that tag."""
    if end < 32:
        return None
    foot = data[end - 32 : end]
    if foot[0:8] != b"APETAGEX":
        return None
    # bytes 12-15 little-endian: tag size including footer but excluding header
    tag_size = int.from_bytes(foot[12:16], "little")
    has_header = bool(int.from_bytes(foot[20:24], "little") & (1 << 31))
    total = tag_size + (32 if has_header else 0)
    start = end - total
    return start if start >= 0 else None


def mp3_audio_byte_range(path: str | Path) -> tuple[int, int]:
    """Return (start, end) offsets of the MPEG audio bitstream (end exclusive)."""
    path = Path(path)
    size = path.stat().st_size
    if size == 0:
        return 0, 0

    with path.open("rb") as fh:
        head = fh.read(10)
        start = _id3v2_len(head) or 0
        if start > size:
            start = 0

        end = size
        # ID3v1 at end
        if end >= 128:
            fh.seek(end - 128)
            if fh.read(3) == b"TAG":
                end -= 128
                # Enhanced TAG+ (227 bytes) immediately before ID3v1
                if end >= 227:
                    fh.seek(end - 227)
                    if fh.read(4) == b"TAG+":
                        end -= 227

        # APE before ID3v1 (or at EOF if no ID3v1)
        window = min(end, 1024 * 1024)
        fh.seek(end - window)
        chunk = fh.read(window)
        ape_start = _find_ape_footer(chunk, len(chunk))
        if ape_start is not None:
            end = (end - window) + ape_start

        # APE at beginning (after ID3v2)
        if start + 32 <= size:
            fh.seek(start)
            maybe = fh.read(32)
            if maybe[0:8] == b"APETAGEX":
                tag_size = int.from_bytes(maybe[12:16], "little")
                has_header = bool(int.from_bytes(maybe[20:24], "little") & (1 << 31))
                total = tag_size + (32 if has_header else 0)
                start = min(size, start + total)

    if start > end:
        return 0, 0
    return start, end


def m4a_mdat_ranges(path: str | Path) -> list[tuple[int, int]]:
    """Return list of (start, end) byte ranges for top-level `mdat` payloads.

    MP4/M4A metadata lives in `moov` (and friends); hashing `mdat` ignores tags.
    """
    path = Path(path)
    size = path.stat().st_size
    ranges: list[tuple[int, int]] = []
    if size < 8:
        return ranges

    with path.open("rb") as fh:
        offset = 0
        while offset + 8 <= size:
            fh.seek(offset)
            header = fh.read(8)
            if len(header) < 8:
                break
            box_size = int.from_bytes(header[0:4], "big")
            box_type = header[4:8]
            header_len = 8
            if box_size == 1:
                # 64-bit extended size
                ext = fh.read(8)
                if len(ext) < 8:
                    break
                box_size = int.from_bytes(ext, "big")
                header_len = 16
            elif box_size == 0:
                box_size = size - offset

            if box_size < header_len or offset + box_size > size:
                # Corrupt / unreadable — stop
                break

            payload_start = offset + header_len
            payload_end = offset + box_size
            if box_type == b"mdat" and payload_end > payload_start:
                ranges.append((payload_start, payload_end))

            offset += box_size

    return ranges


# Back-compat alias (MP3 only — M4A may have multiple mdat ranges)
def audio_byte_range(path: str | Path) -> tuple[int, int]:
    """Return (start, end) for a single contiguous MP3 audio region."""
    return mp3_audio_byte_range(path)


def hash_audio(path: str | Path, chunk_size: int = 1024 * 1024) -> tuple[str, int]:
    """SHA-256 the audio region (tags ignored). Returns (hex_digest, audio_byte_count)."""
    path = Path(path)
    suffix = path.suffix.lower()
    h = hashlib.sha256()
    length = 0

    if suffix in {".m4a", ".m4b", ".mp4"}:
        ranges = m4a_mdat_ranges(path)
        if not ranges:
            return h.hexdigest(), 0
        with path.open("rb") as fh:
            for start, end in ranges:
                fh.seek(start)
                remaining = end - start
                length += remaining
                while remaining > 0:
                    block = fh.read(min(chunk_size, remaining))
                    if not block:
                        break
                    h.update(block)
                    remaining -= len(block)
        return h.hexdigest(), length

    start, end = mp3_audio_byte_range(path)
    length = end - start
    if length <= 0:
        return h.hexdigest(), 0

    with path.open("rb") as fh:
        fh.seek(start)
        remaining = length
        while remaining > 0:
            block = fh.read(min(chunk_size, remaining))
            if not block:
                break
            h.update(block)
            remaining -= len(block)
    return h.hexdigest(), length
