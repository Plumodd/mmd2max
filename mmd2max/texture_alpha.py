"""Conservative recognition of nearly transparent, duplicate PMX effect layers.

Only non-interlaced, 8-bit RGBA PNGs qualify. Unknown images stay visible.
The PNG predictor works independently on each channel, so only the alpha
bytes need reconstructing. No image library or GUI is required.
"""
from __future__ import annotations

from pathlib import Path
import struct
import zlib


_MAX_PIXELS = 4096 * 4096
_MAX_BYTES = 96 * 1024 * 1024
_BLOCK = 64 * 1024
_MAX_OVERLAY_FACES = 131072
# Exclude antialiasing noise. A highlight over the whole hair mesh may
# leave only about 0.4% visible pixels on an otherwise transparent texture.
_VISIBLE = bytes(int(alpha > 8) for alpha in range(256))
_HALF = bytes(int(alpha >= 128) for alpha in range(256))


def _idat_blocks(stream):
    """Read bounded pieces, requiring contiguous IDATs, intact CRCs and IEND."""
    started = finished = palette = False
    for _ in range(65536):
        size, kind = struct.unpack(">I4s", stream.read(8))
        if (size > _MAX_BYTES or kind in (b"acTL", b"fcTL", b"fdAT", b"tRNS")
                or not kind.isalpha() or kind[2] & 32):
            raise ValueError("unsupported PNG")
        if kind == b"IDAT":
            if finished:
                raise ValueError("non-contiguous IDAT")
            started = True
        else:
            if kind == b"IEND":
                if size or not started:
                    raise ValueError("invalid IEND")
            elif kind == b"PLTE":
                if started or palette or not 0 < size <= 768 or size % 3:
                    raise ValueError("invalid PNG palette")
                palette = True
            elif not (kind[0] & 32):
                raise ValueError("unknown critical PNG chunk")
            finished = started
        crc = zlib.crc32(kind)
        while size:
            block = stream.read(min(_BLOCK, size))
            if not block:
                raise ValueError("truncated PNG")
            size -= len(block)
            crc = zlib.crc32(block, crc)
            if kind == b"IDAT":
                yield block
        if stream.read(4) != struct.pack(">I", crc):
            raise ValueError("bad PNG checksum")
        if kind == b"IEND":
            if stream.read(1):
                raise ValueError("trailing PNG data")
            return
    raise ValueError("too many PNG chunks")


def _unfilter(kind: int, row: bytearray, previous: bytearray) -> bytearray:
    if kind == 0:
        return row
    if kind not in (1, 2, 3, 4):
        raise ValueError("unknown PNG filter")
    if kind in (2, 4) and row.count(0) == len(row):
        return previous
    left = corner = 0
    for i, delta in enumerate(row):
        above = previous[i]
        if kind == 1:
            predictor = left
        elif kind == 2:
            predictor = above
        elif kind == 3:
            predictor = (left + above) // 2
        else:  # Paeth, preserving the specified tie order.
            p = left + above - corner
            a, b, c = abs(p - left), abs(p - above), abs(p - corner)
            predictor = left if a <= b and a <= c else above if b <= c else corner
        left = row[i] = (delta + predictor) & 255
        corner = above
    return row


def overlay_alpha_png(path: Path) -> str | None:
    """Classify the whole alpha plane in one pass. Unknown images stay visible.

    'empty' requires 99% near-zero alpha. 'faint' allows a larger footprint
    only for additive effects, still requiring 80% near-zero alpha and 99%
    below half opacity. Neither classification alone proves duplication.
    """
    try:
        if path.stat().st_size > _MAX_BYTES:
            return None
        with path.open("rb") as stream:
            if stream.read(16) != b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR":
                return None
            header = stream.read(13)
            if stream.read(4) != struct.pack(">I", zlib.crc32(b"IHDR" + header)):
                return None
            width, height = struct.unpack(">II", header[:8])
            if (header[8:] != b"\x08\x06\0\0\0" or not 0 < width <= 8192
                    or not 0 < height <= 8192 or width * height > _MAX_PIXELS):
                return None
            stride = width * 4 + 1
            pixels = width * height
            visible = half = 0
            previous = bytearray(width)
            inflater = zlib.decompressobj()
            remainder = b""
            rows = 0
            for block in _idat_blocks(stream):
                while block:
                    data = remainder + inflater.decompress(block, _BLOCK)
                    if inflater.unused_data:
                        return None
                    block = inflater.unconsumed_tail
                    end = len(data) // stride * stride
                    for start in range(0, end, stride):
                        rows += 1
                        if rows > height:
                            return None
                        alpha = bytearray(data[start + 4:start + stride:4])
                        previous = _unfilter(data[start], alpha, previous)
                        visible += previous.translate(_VISIBLE).count(1)
                        half += previous.translate(_HALF).count(1)
                        if visible > pixels // 5 or half > pixels // 100:
                            return None
                    remainder = data[end:]
            if inflater.eof and not remainder and rows == height:
                return "empty" if visible <= pixels // 100 else "faint"
    except (OSError, ValueError, struct.error, zlib.error):
        return None
    return None


def nearly_transparent_png(path: Path) -> bool:
    """Require at least 99% near-zero alpha. Never hide an unreadable image."""
    return overlay_alpha_png(path) == "empty"


def duplicate_layers(model, candidates: set[int]) -> set[int]:
    """Keep unique geometry, including accessories using a tiny part of an atlas.

    PMX may store the second pass with independent vertex IDs and reversed
    winding. Require every triangle, UV, deformation type and bone weight
    to match. Parts coinciding only at rest may separate in animation.
    Skip this optional optimization if the candidate index is too large.
    """
    if not candidates:
        return set()
    faces = model.faces
    vertices = model.vertices

    labels = {}

    def triangle(i, register=False):
        corners = []
        for vi in faces[i]:
            v = vertices[vi]
            key = (v.position, getattr(v, "uv", ()), getattr(v, "deform_type", ""),
                   tuple(sorted(getattr(v, "weights", ()))))
            label = labels.get(key)
            if label is None:
                if not register:
                    return None
                label = labels[key] = len(labels)
            corners.append(label)
        return tuple(sorted(corners))

    overlays = {}
    base_ranges = []
    start = 0
    budget = _MAX_OVERLAY_FACES
    for index, mat in enumerate(model.materials):
        count, extra = divmod(mat.index_count, 3)
        end = start + count
        if extra or count < 0 or end > len(faces):
            return set()
        if index in candidates and count:
            budget -= count
            if budget < 0:
                return set()
            overlays[index] = {triangle(i, register=True) for i in range(start, end)}
        elif mat.diffuse[3] > 0:
            base_ranges.append(range(start, end))
        start = end
    if start != len(faces):
        return set()
    missing = set().union(*overlays.values())
    for indices in base_ranges:
        for i in indices:
            if not missing:
                return set(overlays)
            missing.discard(triangle(i))
    return {index for index, keys in overlays.items() if keys.isdisjoint(missing)}
