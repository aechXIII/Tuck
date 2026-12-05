"""Tell whether a Matroska or WebM file has Cues, the list of keyframe positions.

FFmpeg's seek uses the Cues when a file has them. Without them every seek reads the clusters
up to its target, so jumping from keyframe to keyframe would read the whole file.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import BinaryIO, NamedTuple

EBML = 0x1A45DFA3
SEGMENT = 0x18538067
SEEK_HEAD = 0x114D9B74
SEEK = 0x4DBB
SEEK_ID = 0x53AB
SEEK_POSITION = 0x53AC
CUES = 0x1C53BB6B
CLUSTER = 0x1F43B675
# muxers put a handful of elements before the first cluster
MAX_TOP_LEVEL = 64
MAX_SEEK_HEAD_BYTES = 1 << 20


class _Element(NamedTuple):
    id: int
    # None for an element whose size was left unknown, as a live recording writes it
    size: int | None
    # where its contents start
    data: int


def _vint(data: bytes, pos: int, *, marker: bool) -> tuple[int, int]:
    """Read one of EBML's variable-length numbers; returns it and where the next one starts.

    Element ids keep their length marker bits, sizes drop them.
    """
    if pos >= len(data) or data[pos] == 0:
        raise ValueError("not an EBML number")
    end = pos + 9 - data[pos].bit_length()
    if end > len(data):
        raise ValueError("EBML number cut short")
    value = int.from_bytes(data[pos:end], "big")
    if not marker:
        value &= (1 << 7 * (end - pos)) - 1
    return value, end


def _header(data: bytes, pos: int) -> tuple[int, int | None, int]:
    ident, size_at = _vint(data, pos, marker=True)
    size, end = _vint(data, size_at, marker=False)
    unknown = size == (1 << 7 * (end - size_at)) - 1
    return ident, None if unknown else size, end


def _element(file: BinaryIO, pos: int) -> _Element:
    file.seek(pos)
    ident, size, end = _header(file.read(12), 0)
    return _Element(ident, size, pos + end)


def _seek_entries(file: BinaryIO, head: _Element) -> list[tuple[int, int]]:
    """Return each (element id, position in the segment) a SeekHead lists."""
    if head.size is None or head.size > MAX_SEEK_HEAD_BYTES:
        return []
    file.seek(head.data)
    data = file.read(head.size)
    entries = []
    pos = 0
    while pos < len(data):
        ident, size, start = _header(data, pos)
        if size is None:
            break
        pos = start + size
        if ident != SEEK:
            continue
        target = position = None
        inner = start
        while inner < pos:
            field, length, at = _header(data, inner)
            if length is None:
                break
            value = int.from_bytes(data[at : at + length], "big")
            if field == SEEK_ID:
                target = value
            elif field == SEEK_POSITION:
                position = value
            inner = at + length
        if target is not None and position is not None:
            entries.append((target, position))
    return entries


def has_cues(path: Path) -> bool:
    """Whether the file has Cues that FFmpeg's seek can find.

    FFmpeg finds them through the SeekHead, or reads them when they come before the clusters.
    A file that can't be read this way answers False, so the caller reads every packet.
    """
    try:
        with path.open("rb") as file:
            length = os.fstat(file.fileno()).st_size
            header = _element(file, 0)
            if header.id != EBML or header.size is None:
                return False
            segment = _element(file, header.data + header.size)
            if segment.id != SEGMENT:
                return False
            start = segment.data
            end = length if segment.size is None else min(length, start + segment.size)
            heads: list[_Element] = []
            pos = start
            for _ in range(MAX_TOP_LEVEL):
                if pos >= end:
                    break
                element = _element(file, pos)
                if element.id == CUES:
                    return True
                if element.id == CLUSTER or element.size is None:
                    break
                if element.id == SEEK_HEAD:
                    heads.append(element)
                pos = element.data + element.size
            # a SeekHead may point to another one, usually written at the end of the file
            seen: set[int] = set()
            while heads:
                head = heads.pop()
                if head.data in seen:
                    continue
                seen.add(head.data)
                for target, position in _seek_entries(file, head):
                    if target not in (CUES, SEEK_HEAD) or start + position >= end:
                        continue
                    element = _element(file, start + position)
                    if element.id != target:
                        continue
                    if element.id == CUES:
                        return True
                    heads.append(element)
    except (OSError, ValueError):
        return False
    return False
