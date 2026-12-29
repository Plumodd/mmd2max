"""Tiny synthetic PMX files for parser and exporter tests, with no external assets."""
from __future__ import annotations

import struct
from typing import NamedTuple


class Bone(NamedTuple):
    name: str
    parent: int
    position: tuple
    grant: tuple | None = None  # Rotation source index and ratio.


class Vertex(NamedTuple):
    position: tuple
    uv: tuple = (0, 0)
    weights: tuple = ((0, 1),)
    kind: str | None = None  # Infer BDEF1/2/4 from weights, or specify SDEF/QDEF.


ARM = (Bone("左腕", -1, (0, 10, 0)), Bone("左ひじ", 0, (10, 10, 0)),
       Bone("左手首", 1, (20, 10, 0)))
TRIANGLE = (Vertex((9, 10, 0), (0, .25)),
            Vertex((10, 11, 0), (.5, 0), ((0, .5), (1, .5))),
            Vertex((11, 10, 1), (1, .75), ((1, 1),)))


def pmx_bytes(*, version=2.0, encoding="utf-8", index_size=1, additional_uvs=0,
              bones=ARM, vertices=TRIANGLE, faces=((0, 1, 2),), material="肌",
              morphs=()) -> bytes:
    """Write one untextured material. Morphs are (name, type, items) tuples.

    Each item is (index, values). Use three floats for vertex offsets,
    seven for bone translation + quaternion, four for UV offsets.
    """
    data = bytearray()
    signed = {1: "b", 2: "h", 4: "i"}[index_size]
    unsigned = signed.upper()

    def put(fmt, *values):
        data.extend(struct.pack("<" + fmt, *values))

    def text(value):
        raw = value.encode(encoding)
        put("i", len(raw))
        data.extend(raw)

    put("4sfB8B", b"PMX ", version, 8, {"utf-16-le": 0, "utf-8": 1}[encoding],
        additional_uvs, *([index_size] * 6))
    for field in ("衣装試験", "fixture", "", ""):
        text(field)
    put("i", len(vertices))
    for v in vertices:
        put("3f3f2f", *v.position, 0, 0, 1, *v.uv)
        for _ in range(additional_uvs):
            put("4f", 1, 2, 3, 4)
        kind = v.kind or f"BDEF{len(v.weights)}"
        code = ("BDEF1", "BDEF2", "BDEF4", "SDEF", "QDEF").index(kind)
        count = (1, 2, 4, 2, 4)[code]
        put("B" + signed * count, code, *(i for i, w in v.weights))
        if count == 2:
            put("f", v.weights[0][1])
        elif count == 4:
            put("4f", *(w for i, w in v.weights))
        if code == 3:
            put("9f", *range(1, 10))  # SDEF C, R0, R1.
        put("f", 1)  # Edge scale.
    put("i", 3 * len(faces))
    for face in faces:
        put(unsigned * 3, *face)
    put("ii", 0, 1)  # Texture count, material count.
    text(material)
    text("")
    put("4f3ff3fB4ff", 1, 1, 1, 1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 1)
    put(signed * 2 + "3B", -1, -1, 0, 1, 0)
    text("")
    put("i", 3 * len(faces))
    put("i", len(bones))
    for bone in bones:
        text(bone.name)
        text("")
        flags = 0x001a | (0x0100 if bone.grant else 0)
        put("3f" + signed + "iH3f", *bone.position, bone.parent, 0, flags, 1, 0, 0)
        if bone.grant:
            put(signed + "f", *bone.grant)
    put("i", len(morphs))
    for name, kind, items in morphs:
        text(name)
        text("")
        put("BBi", 1, kind, len(items))
        for idx, values in items:
            put((signed if kind == 2 else unsigned) + "f" * len(values), idx, *values)
    put("iii", 0, 0, 0)  # Display frames, rigid bodies, joints.
    if version >= 2.1:
        put("i", 0)  # Soft bodies.
    return bytes(data)
