"""Regression tests for ordinary RGBA garments and repeated PMX effects."""
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

from mmd2max.export_obj import _hidden_overlay_materials
from mmd2max.texture_alpha import nearly_transparent_png, overlay_alpha_png


def _chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data)))


def _png(width, height, raw, *, depth=8, kind=6, interlace=0):
    header = struct.pack(">IIBBBBB", width, height, depth, kind, 0, 0, interlace)
    compressed = zlib.compress(raw)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header)
            + _chunk(b"IDAT", compressed[:5]) + _chunk(b"IDAT", compressed[5:])
            + _chunk(b"IEND", b""))


def _encoded_rows(width, alpha, mode):
    # Encode independent RGBA scanlines, including nontrivial left/above ties.
    raw = bytearray()
    previous = bytes(width * 4)
    for begin in range(0, len(alpha), width):
        row = b"".join(bytes((77, 2, 202, a)) for a in alpha[begin:begin + width])
        raw.append(mode)
        for i, value in enumerate(row):
            left = row[i - 4] if i >= 4 else 0
            up = previous[i]
            corner = previous[i - 4] if i >= 4 else 0
            p = left + up - corner
            paeth = min((left, up, corner), key=lambda v: abs(v - p))
            pred = (0, left, up, (left + up) // 2, paeth)[mode]
            raw.append((value - pred) % 256)
        previous = row
    return raw


def _material(**changes):
    fields = dict(texture_index=0, sphere_index=1, sphere_mode=2,
                  diffuse=(1, 1, 1, 1), index_count=3)
    fields.update(changes)
    return SimpleNamespace(**fields)


class TextureAlphaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "part.png"

    def check_png(self, blob):
        self.path.write_bytes(blob)
        return nearly_transparent_png(self.path)

    def test_all_filters_distinguish_opaque_and_near_empty(self):
        alpha = [(i * 7 + i // 3) % 9 for i in range(250)]
        alpha[157] = 255   # 99.6% almost transparent.
        for mode in range(5):
            with self.subTest(mode=mode):
                self.assertTrue(self.check_png(_png(25, 10, _encoded_rows(25, alpha, mode))))
                full = _encoded_rows(25, [255] * 250, mode)
                self.assertFalse(self.check_png(_png(25, 10, full)))
                cutout = _encoded_rows(25, [0] * 245 + [255] * 5, mode)
                self.assertFalse(self.check_png(_png(25, 10, cutout)))

    def test_streamed_scanlines_and_inflation_bound(self):
        raw = b"\x04" + bytes(1024 * 4)
        self.assertTrue(self.check_png(_png(1024, 1024, raw * 1024)))
        self.assertFalse(self.check_png(_png(1, 1, raw * 1024)))
        self.assertFalse(self.check_png(_png(65535, 65535, b"")))

    def test_corrupt_or_unknown_image_stays_visible(self):
        self.assertFalse(nearly_transparent_png(self.path))
        raw = bytes(5)
        good = _png(1, 1, raw)
        for blob in (b"", b"BM" + raw, good[:-1], good[:-1] + b"x",
                     good + b"\0", _png(1, 1, raw, interlace=1),
                     good[:33] + _chunk(b"tRNS", bytes(6)) + good[33:],
                     good[:33] + _chunk(b"PLTE", bytes(2)) + good[33:],
                     _png(1, 1, raw, depth=16), _png(1, 1, raw, kind=2),
                     _png(1, 1, b"\x05" + bytes(4)), _png(1, 1, raw[:-1])):
            with self.subTest(length=len(blob)):
                self.assertFalse(self.check_png(blob))

    def test_only_hide_duplicate_sphere_layers(self):
        self.path.write_bytes(_png(1, 1, bytes(5)))
        vertices = [SimpleNamespace(position=p)
                    for p in [(0, 0, 0), (0, 1, 0), (1, 0, 0)] * 2 + [(0, 0, 1)]]
        mats = [_material(sphere_index=-1), _material(), _material(sphere_mode=1),
                _material(sphere_mode=0), _material(sphere_mode=3),
                _material(diffuse=(1, 1, 1, 0.5)), _material(texture_index=-1),
                _material(sphere_index=99), _material(texture_index=2)]
        faces = [(0, 1, 2), (5, 4, 3), (3, 4, 6)] + [(3, 4, 5)] * 6
        model = SimpleNamespace(materials=mats, faces=faces, vertices=vertices)
        paths = [self.path.name, "sphere.spa", ""]
        with patch("mmd2max.texture_alpha.overlay_alpha_png", wraps=overlay_alpha_png) as read:
            self.assertEqual(_hidden_overlay_materials(model, paths, self.path.parent), {1})
            read.assert_called_once_with(self.path)
        self.path.write_bytes(_png(1, 1, b"\0\0\0\0\xff"))
        self.assertEqual(_hidden_overlay_materials(model, paths, self.path.parent), set())

    def test_faint_additive_atlas_requires_full_uv_and_skin_overlap(self):
        def parts():
            return [SimpleNamespace(position=p, uv=p[:2], weights=[(0, .25), (1, .75)],
                                    deform_type="BDEF2")
                    for p in ((0, 0, 0), (0, 1, 0), (1, 0, 0))]

        model = SimpleNamespace(materials=[_material(sphere_index=-1), _material()],
                                faces=[(0, 1, 2), (5, 4, 3)], vertices=parts() + parts())
        paths = [self.path.name, "reflection.spa"]

        def hidden():
            return _hidden_overlay_materials(model, paths, self.path.parent)

        # Exactly 80% near zero, 19% partially transparent, 1% bright detail.
        alpha = [8] * 80 + [127] * 19 + [255]
        self.path.write_bytes(_png(10, 10, _encoded_rows(10, alpha, 4)))
        self.assertEqual(overlay_alpha_png(self.path), "faint")
        self.assertFalse(nearly_transparent_png(self.path))
        model.vertices[3].weights.reverse()
        self.assertEqual(hidden(), {1})
        model.materials[1].sphere_mode = 1
        self.assertEqual(hidden(), set())
        model.materials[1].sphere_mode = 2
        for attr, value in (("uv", (.5, .5)), ("weights", [(1, 1.)]), ("deform_type", "SDEF")):
            with self.subTest(attribute=attr):
                model.vertices[3] = parts()[0]
                setattr(model.vertices[3], attr, value)
                self.assertEqual(hidden(), set())
        model.vertices[3] = parts()[0]
        for alphas in ([8] * 79 + [9] * 21, [0] * 98 + [128] * 2, [80] * 100):
            self.path.write_bytes(_png(10, 10, _encoded_rows(10, alphas, 3)))
            self.assertEqual(hidden(), set())

    def test_two_transparent_overlays_cannot_hide_each_other(self):
        self.path.write_bytes(_png(1, 1, bytes(5)))
        model = SimpleNamespace(materials=[_material(), _material()],
                                faces=[(0, 1, 2), (0, 1, 2)],
                                vertices=[SimpleNamespace(position=(i, 0, 0)) for i in range(3)])
        self.assertEqual(_hidden_overlay_materials(model, [self.path.name, "s.spa"],
                                                   self.path.parent), set())

    def test_one_unique_face_preserves_entire_material(self):
        self.path.write_bytes(_png(1, 1, bytes(5)))
        model = SimpleNamespace(
            materials=[_material(sphere_index=-1), _material(index_count=300 * 3)],
            faces=[(0, 1, 2)] * 300 + [(1, 2, 3)],
            vertices=[SimpleNamespace(position=p)
                      for p in [(0, 0, 0), (0, 1, 0), (1, 0, 0), (0, 0, 1)]])
        self.assertEqual(_hidden_overlay_materials(model, [self.path.name, "s.spa"],
                                                   self.path.parent), set())


if __name__ == "__main__":
    unittest.main()
