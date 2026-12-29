"""Read-only PMX texture and exported MTL audit. All public reports are JSON-safe.

Call audit_textures() with a parsed model or audit_pmx() with a filename.
The optional near-duplicate search examines only siblings of listed textures,
never a recursive walk. Set max_pairs=0 for a fast inventory without decoding.
"""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
from heapq import nsmallest
from itertools import zip_longest
import os
import ntpath
from pathlib import Path, PureWindowsPath
import stat
import struct
import zlib

from .texture_alpha import _BLOCK, _MAX_BYTES, _MAX_PIXELS, _idat_blocks, _unfilter

_IMAGES = {".png", ".bmp", ".tga", ".jpg", ".jpeg", ".dds", ".sph", ".spa", ".webp"}
_MODES = {0: "off", 1: "multiply", 2: "add", 3: "subtexture"}
_MAX_DIRS = 16
_MAX_ENTRIES = 512
_MAX_HASH_BYTES = 256 * 1024 * 1024
_MAX_AUTO_PIXELS = 8 * 1024 * 1024
_RGBA = "RGBA"


def _reserved(part: str) -> bool:
    # pathlib deprecated is_reserved() in Python 3.13 in favor of ntpath.
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(part)
    return PureWindowsPath(part).is_reserved()


def _digest(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(_BLOCK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _png_header(stream):
    raw = stream.read(33)
    if (len(raw) != 33 or raw[:16] != b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"
            or zlib.crc32(raw[12:29]) != int.from_bytes(raw[29:], "big")):
        raise ValueError("invalid PNG header")
    width, height, depth, kind, comp, filt, interlace = struct.unpack(">IIBBBBB", raw[16:29])
    if (not 0 < width <= 8192 or not 0 < height <= 8192 or width * height > _MAX_PIXELS
            or depth != 8 or kind not in (2, 6) or comp or filt or interlace):
        raise ValueError("requires a bounded, non-interlaced 8-bit RGB or RGBA PNG")
    return width, height, 4 if kind == 6 else 3


def expected_bitmap_slots(model, texture_paths, exported_dir):
    """Count exported material uses, including several slots sharing one bitmap.

    PNG colour type 6 has an explicit alpha channel. Other formats may carry
    transparency too, so this is a lower bound for the Max cutout readback.
    """
    rgba = {}
    slots = masks = 0
    for mat in model.materials:
        index = mat.texture_index
        if mat.index_count <= 0 or not 0 <= index < len(texture_paths):
            continue
        rel = texture_paths[index]
        if not rel:
            continue
        slots += 1
        if rel not in rgba:
            rgba[rel] = False
            file, _ = _local_file(exported_dir, rel)
            if file is not None and file.suffix.casefold() == ".png":
                try:
                    with file.open("rb") as src:
                        rgba[rel] = _png_header(src)[2] == 4
                except (OSError, ValueError, struct.error):
                    pass
        masks += rgba[rel]
    return slots, masks


def _png_rows(stream, width: int, height: int, components: int):
    """Unfilter by channel. Keep one previous row and bounded decompressed data."""
    # _idat_blocks rejects tRNS, so an RGB image here is always opaque.
    stride = width * components + 1
    previous = [bytearray(width) for _ in range(components)]
    opaque = bytes([255]) * width
    inflater = zlib.decompressobj()
    tail = b""
    count = 0
    for block in _idat_blocks(stream):
        while block:
            data = tail + inflater.decompress(block, _BLOCK)
            if inflater.unused_data:
                raise ValueError("trailing compressed data")
            block = inflater.unconsumed_tail
            end = len(data) // stride * stride
            for offset in range(0, end, stride):
                count += 1
                if count > height:
                    raise ValueError("too many PNG rows")
                for k in range(components):
                    raw = bytearray(data[offset + 1 + k:offset + stride:components])
                    previous[k] = _unfilter(data[offset], raw, previous[k])
                yield (*previous, opaque) if components == 3 else tuple(previous)
            tail = data[end:]
    if not inflater.eof or tail or count != height:
        raise ValueError("incomplete PNG image")


def _compare(left: Path, right: Path, *, near_only=False):
    """The optional early exit can reject a pair, never accept a partial decode."""
    files = []
    for p in (left, right):
        size = p.stat().st_size
        if size > _MAX_BYTES:
            raise ValueError("PNG file exceeds the size limit")
        files.append(dict(name=p.name, bytes=size, sha256=_digest(p)))
    fg = [sha256() for _ in _RGBA]
    bg = [sha256() for _ in _RGBA]
    changed = [0] * 4
    max_delta = [0] * 4
    pixels_changed = rgb_changed = transparent = faint = 0
    with left.open("rb") as a, right.open("rb") as b:
        x, y = _png_header(a), _png_header(b)
        if x[:2] != y[:2]:
            raise ValueError("PNG dimensions differ")
        width, height = x[:2]
        pixels = width * height
        for item, header in zip(files, (x, y)):
            item.update(mode=_RGBA[:header[2]], alpha_zero_pixels=0, alpha_opaque_pixels=0)
        for row_a, row_b in zip_longest(_png_rows(a, *x), _png_rows(b, *y)):
            if row_a is None or row_b is None:
                raise ValueError("PNG rows differ in count")
            for item, row in zip(files, (row_a, row_b)):
                item["alpha_zero_pixels"] += row[3].count(0)
                item["alpha_opaque_pixels"] += row[3].count(255)
            rgb = set()
            alpha_only = 0
            for k, (u, v) in enumerate(zip(row_a, row_b)):
                fg[k].update(u)
                bg[k].update(v)
                if u == v:
                    continue
                for i, (p, q) in enumerate(zip(u, v)):
                    if p != q:
                        if k < 3:
                            rgb.add(i)
                        elif i not in rgb:
                            alpha_only += 1
                        changed[k] += 1
                        max_delta[k] = max(max_delta[k], abs(p - q))
            pixels_changed += len(rgb) + alpha_only
            if near_only and pixels_changed * 100 > pixels:
                return None
            rgb_changed += len(rgb)
            for i in rgb:
                alpha = max(row_a[3][i], row_b[3][i])
                transparent += alpha == 0
                faint += 0 < alpha <= 8
    for file_info, hashes in zip(files, (fg, bg)):
        file_info["channel_sha256"] = {name: h.hexdigest() for name, h in zip(_RGBA, hashes)}
    return dict(left=files[0], right=files[1], width=width, height=height,
                identical_bytes=files[0]["sha256"] == files[1]["sha256"],
                pixels=pixels, different_pixels=pixels_changed,
                changed_by_channel=dict(zip(_RGBA, changed)),
                max_delta_by_channel=dict(zip(_RGBA, max_delta)),
                rgb_changed=rgb_changed, rgb_both_transparent=transparent,
                rgb_max_alpha_1_to_8=faint, rgb_max_alpha_gt_8=rgb_changed - transparent - faint)


def compare_png(left: str | Path, right: str | Path) -> dict:
    """Compare every decoded RGBA sample without premultiplication or color correction.

    RGB is compared as opaque RGBA. Unsupported, malformed and unequal-sized
    inputs raise ValueError; filesystem errors propagate to the caller.
    """
    try:
        return _compare(Path(left), Path(right))
    except (struct.error, zlib.error) as exc:
        raise ValueError("malformed PNG data") from exc


def _linked(info):
    return (stat.S_ISLNK(info.st_mode)
            or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))


def _local_file(root: Path, name: str):
    """Reject absolute, traversal, device and linked paths before opening files."""
    rel = PureWindowsPath(name)
    if not rel.parts or rel.anchor or any(
            part == ".." or any(ord(c) < 32 or c in '<>:"|?*' for c in part)
            or part.endswith((" ", "."))
            or _reserved(part) for part in rel.parts):
        return None, "unsafe"
    path = root
    try:
        for part in rel.parts:
            path = path / part
            info = path.lstat()
            if _linked(info):
                return None, "unsafe"
        if stat.S_ISREG(info.st_mode):
            return path, "ok"
        return None, "not_file"
    except FileNotFoundError:
        return None, "missing"
    except (OSError, ValueError):
        return None, "unreadable"


def _export_names(index, source, digest):
    """Use the original ASCII extension and stable alternatives for edited exports.

    Only request the source digest when the normal name is occupied. Keep
    alternate names bounded, including when someone edits an alternate too.
    """
    ext = source.suffix
    if not (ext.isascii() and ext[1:].isalnum() and len(ext) <= 17):
        ext = ".png"
    stem = f"textures/tex_{index:04d}"
    yield stem + ext
    checksum = digest(source)
    if checksum:
        yield f"{stem}_{checksum[:16]}{ext}"
        for n in range(2, 17):
            yield f"{stem}_{checksum[:16]}_{n}{ext}"


def _audit_copy(exported, index, source, digest):
    """Locate the copy selected by the exporter without opening paths from an MTL."""
    primary = None
    original = digest(source)
    for rel in _export_names(index, source, digest):
        copy, status = _local_file(exported, rel)
        copied = digest(copy) if original else None
        same = copied == original if copied and original else None
        row = dict(path=rel, status=status, same_bytes=same)
        if primary is None:
            primary = row
        if same is True:
            return row
        if status == "missing" or not original:
            break
    return primary


def _inventory(root, listed, directories, warnings):
    """Do not recurse, follow links or walk the whole Documents folder."""
    extra = []
    scanned = 0
    if len(directories) > _MAX_DIRS:
        warnings.append("directory_limit")
    for directory in sorted(directories, key=lambda p: (p == root, p))[:_MAX_DIRS]:
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if scanned >= _MAX_ENTRIES:
                        warnings.append("entry_limit")
                        return sorted(extra)
                    scanned += 1
                    path = Path(entry.path)
                    if (path not in listed and path.suffix.lower() in _IMAGES
                            and entry.is_file(follow_symlinks=False)):
                        rel = path.relative_to(root).as_posix()
                        if _local_file(root, rel)[0] is not None:
                            extra.append(rel)
        except OSError:
            warnings.append("directory_unreadable")
    return sorted(extra)


def _similar(root, diffuse, unlisted, max_pairs, warnings):
    # Only candidates of equal size in pixels in the same directory qualify.
    # Byte length ranks candidates but is never evidence of equal pixels.
    if max_pairs <= 0 or not unlisted or not diffuse:
        return []
    by_size = defaultdict(list)
    candidates = []
    if len(diffuse) > _MAX_ENTRIES:
        warnings.append("reference_limit")
    for p in [*list(diffuse)[:_MAX_ENTRIES], *(root / rel for rel in unlisted)]:
        if p.suffix.lower() != ".png":
            continue
        try:
            size = p.stat().st_size
            if size > _MAX_BYTES:
                continue
            with p.open("rb") as stream:
                key = (p.parent, *_png_header(stream)[:2])
        except (OSError, ValueError):
            continue
        if p in diffuse:
            by_size[key].append((p, size))
        else:
            nearby = nsmallest(max_pairs, by_size[key], key=lambda pair: abs(size - pair[1]))
            for other, length in nearby:
                candidates.append((abs(size - length) / max(size, length), p, other,
                                   key[1] * key[2]))
    out = []
    matched = set()
    remaining = _MAX_AUTO_PIXELS
    for _, p, other, pixels in sorted(candidates):
        if p in matched:
            continue
        if max_pairs <= 0 or pixels > remaining:
            if "comparison_limit" not in warnings:
                warnings.append("comparison_limit")
            if max_pairs <= 0:
                break
            continue
        max_pairs -= 1
        remaining -= pixels
        try:
            comparison = _compare(other, p, near_only=True)
        except (OSError, ValueError, struct.error, zlib.error):
            warnings.append("comparison_unreadable")
            continue
        if comparison is not None:
            matched.add(p)
            out.append(dict(referenced=other.relative_to(root).as_posix(),
                            unlisted=p.relative_to(root).as_posix(),
                            texture_index=diffuse[other], **comparison))
    return out


def _read_mtl(directory, stem, warnings):
    for name in (stem + ".mtl", "model.mtl"):
        file, status = _local_file(directory, name)
        if status == "missing":
            continue
        try:
            if file is None or file.stat().st_size > 4 * 1024 * 1024:
                break
            result = {}
            current = {}
            for row in file.read_text(encoding="utf-8-sig").splitlines():
                tokens = row.strip().split(maxsplit=1)
                if len(tokens) != 2:
                    continue
                key, value = tokens
                if key == "newmtl":
                    current = result[value] = {}
                elif key in ("map_Kd", "map_d", "d", "refl"):
                    current[key] = value
            if not result:
                warnings.append("mtl_empty")
            return result
        except (OSError, UnicodeError):
            break
    warnings.append("mtl_unavailable")
    return {}


def audit_textures(model, source: str | Path, *, exported_dir=None, max_pairs=2) -> dict:
    """Read texture references, sibling candidates and optional existing export.

    A near duplicate has at least 99% exactly equal RGBA pixels. Checks are
    bounded, not exhaustive. The only file bindings come from PMX indices.
    No material is changed, even for identical files or unused sphere maps.
    """
    source = Path(source).expanduser()
    root = source.parent.resolve()
    exported = Path(exported_dir).resolve() if exported_dir is not None else None
    warnings = []
    mtl = _read_mtl(exported, source.stem, warnings) if exported else {}
    cache = {}
    remaining = _MAX_HASH_BYTES

    def digest(file):
        nonlocal remaining
        if file is None:
            return None
        if file not in cache:
            try:
                size = file.stat().st_size
                if size > remaining:
                    if "hash_limit" not in warnings:
                        warnings.append("hash_limit")
                    return None
                remaining -= size
                cache[file] = _digest(file)
            except OSError:
                warnings.append("hash_unreadable")
                return None
        return cache[file]

    textures = []
    listed = set()
    paths = []
    for i, raw in enumerate(model.textures):
        file, status = _local_file(root, raw) if raw else (None, "empty")
        item = dict(index=i, path=raw.replace("\\", "/"), status=status,
                    sha256=digest(file), diffuse=[], sphere=[], toon=[])
        if file is not None:
            listed.add(file)
        if exported and file:
            item["export"] = _audit_copy(exported, i, file, digest)
            copy_status, same = item["export"]["status"], item["export"]["same_bytes"]
            if copy_status != "ok" or same is False:
                warnings.append(f"export_texture_{'changed' if same is False else copy_status}:{i}")
        paths.append(file)
        textures.append(item)

    materials = []
    diffuse = {}
    for i, material in enumerate(model.materials):
        mode = material.sphere_mode
        use = dict(diffuse=material.texture_index,
                   sphere=material.sphere_index if mode in (1, 2, 3) else -1,
                   toon=-1 if material.toon_shared else material.toon_index)
        for kind, index in use.items():
            if 0 <= index < len(textures):
                textures[index][kind].append(i)
                if kind == "diffuse" and paths[index]:
                    diffuse.setdefault(paths[index], index)
            elif index != -1:
                warnings.append(f"invalid_{kind}_index:{i}")
        row = dict(index=i, name=material.name, triangles=material.index_count // 3,
                   alpha=material.diffuse[3], diffuse_index=material.texture_index,
                   sphere_index=material.sphere_index, sphere_mode=mode,
                   sphere_mode_name=_MODES.get(mode, "unknown"),
                   toon_shared=material.toon_shared, toon_index=material.toon_index)
        if exported:
            row["mtl"] = mtl.get(f"mmdmat{i}")
            index = material.texture_index
            if row["mtl"] is None:
                if mtl:
                    warnings.append(f"missing_mtl_material:{i}")
            elif 0 <= index < len(paths) and paths[index]:
                actual = row["mtl"].get("map_Kd", "").replace("\\", "/")
                if actual != textures[index]["export"]["path"]:
                    warnings.append(f"wrong_mtl_diffuse:{i}")
            elif index == -1 and row["mtl"].get("map_Kd"):
                warnings.append(f"unexpected_mtl_diffuse:{i}")
        materials.append(row)
    unlisted = _inventory(root, listed, {p.parent for p in listed}, warnings)
    similar = _similar(root, diffuse, unlisted, max_pairs, warnings)
    return dict(source=source.name, textures=textures, materials=materials,
                unlisted=unlisted, near_duplicates=similar, warnings=warnings)


def audit_pmx(source: str | Path, *, exported_dir=None, max_pairs=2) -> dict:
    """Convenience wrapper for callers that have not already loaded the PMX."""
    from .pmx import load_pmx
    return audit_textures(load_pmx(source), source, exported_dir=exported_dir,
                          max_pairs=max_pairs)
