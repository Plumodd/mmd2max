"""No source assets, image packages, Max session or network required."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

from mmd2max import texture_audit as audit
from mmd2max.export_obj import _copy_textures, _hidden_overlay_materials
from mmd2max.pmx import Material

try:
    from .pmx_fixture import pmx_bytes
except ImportError:
    from pmx_fixture import pmx_bytes


def chunk(name, data):
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))


def png(pixels, width=10, channels=4, mode=0, extra=b""):
    """Encode test rows independently of the decoder and split the zlib stream."""
    stride = width * channels
    assert len(pixels) % stride == 0
    header = struct.pack(">IIBBBBB", width, len(pixels) // stride, 8, 6 if channels == 4 else 2,
                         0, 0, 0)
    raw = bytearray()
    above = bytes(stride)
    for start in range(0, len(pixels), stride):
        row = pixels[start:start + stride]
        raw.append(mode)
        for i, value in enumerate(row):
            left = row[i - channels] if i >= channels else 0
            up = above[i]
            corner = above[i - channels] if i >= channels else 0
            p = left + up - corner
            paeth = min((left, up, corner), key=lambda x: abs(p - x))
            predictor = (0, left, up, (left + up) // 2, paeth)[mode]
            raw.append((value - predictor) & 255)
        above = row
    compressed = zlib.compress(raw)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + extra
            + chunk(b"IDAT", compressed[:3]) + chunk(b"IDAT", compressed[3:])
            + chunk(b"IEND", b""))


def material(diffuse=0, sphere=-1, mode=0, shared=True, toon=0):
    return Material("袖", "", (1., 1., 1., 1.), (0., 0., 0.), 0., (0., 0., 0.),
                    0, diffuse, sphere, mode, 3, shared, toon)


class TextureAuditTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.pmx = self.base / "装配" / "样本.pmx"
        self.pmx.parent.mkdir()
        self.tex = self.pmx.parent / "tex"
        self.tex.mkdir()
        self.left = self.tex / "体.png"
        self.right = self.tex / "Body_Diffuseout.png"
        self.raw = bytes((i * 113 + i // 9) % 256 for i in range(400))
        self.model = SimpleNamespace(textures=[r"tex\体.png"], materials=[material()])

    def test_bitmap_readback_counts_uses_not_distinct_images(self):
        self.left.write_bytes(png(self.raw))
        self.right.write_bytes(png(self.raw[:300], channels=3))
        model = SimpleNamespace(materials=[material(0), material(0), material(1),
                                           material(2), material(-1)])
        refs = [self.left.name, self.right.name, ""]
        self.assertEqual(audit.expected_bitmap_slots(model, refs, self.tex), (3, 2))
        self.left.write_bytes(b"bad png")
        self.assertEqual(audit.expected_bitmap_slots(model, refs, self.tex), (3, 0))

    def test_rgb_and_alpha_changes_are_counted_per_pixel(self):
        a = bytes([0, 0, 0, 0, 20, 20, 20, 8, 10, 20, 30, 9, 1, 2, 3, 255])
        b = bytes([100, 5, 1, 0, 20, 21, 21, 4, 11, 20, 30, 0, 1, 2, 3, 0])
        self.left.write_bytes(png(a, 2))
        self.right.write_bytes(png(b, 2))
        report = audit.compare_png(self.left, self.right)
        self.assertEqual(report["different_pixels"], 4)
        self.assertEqual(report["changed_by_channel"], dict(R=2, G=2, B=2, A=3))
        self.assertEqual(report["max_delta_by_channel"], dict(R=100, G=5, B=1, A=255))
        self.assertEqual(report["rgb_changed"], 3)
        self.assertEqual(report["rgb_both_transparent"], 1)
        self.assertEqual(report["rgb_max_alpha_1_to_8"], 1)
        self.assertEqual(report["rgb_max_alpha_gt_8"], 1)
        self.assertEqual(report["left"]["alpha_opaque_pixels"], 1)
        self.assertEqual(report["right"]["alpha_zero_pixels"], 3)

    def test_identical_pixels_different_filters_and_hashes(self):
        self.left.write_bytes(png(self.raw))
        for mode in range(5):
            with self.subTest(mode=mode):
                self.right.write_bytes(png(self.raw, mode=mode))
                result = audit.compare_png(self.left, self.right)
                self.assertEqual(result["different_pixels"], 0)
                self.assertEqual(result["identical_bytes"], mode == 0)
                self.assertEqual(result["left"]["channel_sha256"], result["right"]["channel_sha256"])
                for i, k in enumerate("RGBA"):
                    self.assertEqual(result["right"]["channel_sha256"][k],
                                     sha256(self.raw[i::4]).hexdigest())

    def test_rgb_and_untrusted_pngs(self):
        rgb = bytes((31, 16, 27)) * 100
        rgba = bytes((31, 16, 27, 255)) * 100
        self.left.write_bytes(png(rgba))
        self.right.write_bytes(png(rgb, channels=3))
        self.assertEqual(audit.compare_png(self.left, self.right)["different_pixels"], 0)
        valid = png(rgba)
        for blob in (valid[:-1], valid + b"x", valid[:-4] + bytes(4), png(rgba, 5),
                     png(rgb, channels=3, extra=chunk(b"tRNS", bytes(6))),
                     png(rgba, extra=chunk(b"acTL", bytes(8)))):
            self.right.write_bytes(blob)
            with self.assertRaises(ValueError):
                audit.compare_png(self.left, self.right)

    def test_identifies_unlisted_variant_without_rebinding_or_recursing(self):
        a = bytes([61, 20, 71, 0]) + self.raw[4:]
        b = bytes(4) + self.raw[4:]
        self.left.write_bytes(png(a))
        self.right.write_bytes(png(b))
        spa = self.pmx.parent / "spa"
        spa.mkdir()
        (spa / "hair_s.bmp").write_bytes(b"sphere")
        (spa / "Metal.png").write_bytes(png(self.raw))
        (self.tex / "nested").mkdir()
        (self.tex / "nested/other.png").write_bytes(png(self.raw))
        (self.pmx.parent / "toon.bmp").write_bytes(b"custom toon")
        model = SimpleNamespace(textures=["tex/体.png", r"spa\hair_s.bmp", "toon.bmp"],
                                materials=[material(0, 1, 2, False, 2),
                                           material(0, 1, 0, True, 2)])
        before = repr(model), self.left.read_bytes(), self.right.read_bytes()
        report = audit.audit_textures(model, self.pmx)
        self.assertEqual(report["unlisted"], ["spa/Metal.png", "tex/Body_Diffuseout.png"])
        self.assertEqual(report["textures"][0]["diffuse"], [0, 1])
        self.assertEqual(report["textures"][1]["sphere"], [0])
        self.assertEqual(report["textures"][2]["toon"], [0])
        self.assertEqual(report["materials"][0]["sphere_mode_name"], "add")
        self.assertEqual(report["near_duplicates"][0]["different_pixels"], 1)
        self.assertEqual(report["near_duplicates"][0]["changed_by_channel"]["A"], 0)
        self.assertEqual(report["near_duplicates"][0]["rgb_both_transparent"], 1)
        self.assertEqual(before, (repr(model), self.left.read_bytes(), self.right.read_bytes()))
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_rejects_unrelated_or_corrupt_candidates_and_respects_budgets(self):
        self.left.write_bytes(png(bytes(400)))
        self.right.write_bytes(png(bytes(392) + bytes([255]) * 8))  # two pixels of 100
        self.assertFalse(audit.audit_textures(self.model, self.pmx)["near_duplicates"])
        self.right.write_bytes(self.left.read_bytes()[:-1])
        report = audit.audit_textures(self.model, self.pmx)
        self.assertIn("comparison_unreadable", report["warnings"])
        self.assertFalse(report["near_duplicates"])
        with patch.object(audit, "_compare", side_effect=AssertionError):
            self.assertFalse(audit.audit_textures(self.model, self.pmx, max_pairs=0)["near_duplicates"])
            with patch.object(audit, "_MAX_AUTO_PIXELS", 10):
                self.assertIn("comparison_limit", audit.audit_textures(self.model, self.pmx)["warnings"])
            with patch.object(audit, "_MAX_ENTRIES", 1):
                report = audit.audit_textures(self.model, self.pmx, max_pairs=0)
                self.assertIn("entry_limit", report["warnings"])
            with patch.object(audit, "_MAX_HASH_BYTES", 2):
                report = audit.audit_textures(self.model, self.pmx, max_pairs=0)
                self.assertIn("hash_limit", report["warnings"])

    def test_outside_paths_and_invalid_indices(self):
        outside = self.base / "private.png"
        outside.write_bytes(png(self.raw))
        model = SimpleNamespace(
            textures=["../private.png", str(outside), "C:private", r"\\host\share\img.png",
                      "file:stream", "missing.png", ""],
            materials=[material(8, -1, 0, False, 7)])
        with patch.object(audit, "_digest", side_effect=AssertionError):
            report = audit.audit_textures(model, self.pmx)
        self.assertEqual([r["status"] for r in report["textures"]],
                         ["unsafe"] * 5 + ["missing", "empty"])
        self.assertIn("invalid_diffuse_index:0", report["warnings"])
        self.assertIn("invalid_toon_index:0", report["warnings"])
        self.assertEqual(report["unlisted"], [])

    def test_symlink_in_directory_cannot_escape(self):
        target = self.base / "external"
        target.mkdir()
        (target / "x.png").write_bytes(png(self.raw))
        try:
            (self.tex / "linked").symlink_to(target, target_is_directory=True)
        except (NotImplementedError, OSError):
            self.skipTest("Creating a symlink is unavailable")
        self.model.textures = ["tex/linked/x.png"]
        with patch.object(audit, "_digest", side_effect=AssertionError):
            report = audit.audit_textures(self.model, self.pmx)
        self.assertEqual(report["textures"][0]["status"], "unsafe")

    def test_copy_rejects_unsafe_names_before_io_and_preserves_mixed_case(self):
        self.left.write_bytes(png(self.raw))
        self.right = self.tex / "Body_Diffuse.MiXeD.PNG"
        self.right.write_bytes(png(bytes(400)))
        unsafe = ["a\0b.png", "../private.png", r"\\server\share\file.png",
                  r"\\?\C:\x.png", "C:private", "file.png:stream", "CON.bmp",
                  r"tex\..\secret.png", str(self.left), "x\n.png", "x.png "]
        with patch.object(Path, "lstat", side_effect=AssertionError):
            for path in unsafe:
                self.assertEqual(audit._local_file(self.pmx.parent, path), (None, "unsafe"))
        self.model.textures = [r".\tex\Body_Diffuse.MiXeD.PNG", "tex/体.png", *unsafe]
        out, warnings = self.base / "out", []
        paths = _copy_textures(self.model, self.pmx, out, warnings)
        self.assertEqual(paths[:2], ["textures/tex_0000.PNG", "textures/tex_0001.png"])
        self.assertEqual(paths[2:], [""] * len(unsafe))
        self.assertEqual(len(warnings), len(unsafe))
        self.assertEqual((out / paths[0]).read_bytes(), self.right.read_bytes())
        self.assertEqual((out / paths[1]).read_bytes(), self.left.read_bytes())
        self.assertEqual(len(list((out / "textures").iterdir())), 2)

    def test_reexport_preserves_edited_files_and_uses_current_bytes_for_alpha(self):
        model = SimpleNamespace(
            textures=[r"tex\体.png", "tex/sphere.spa"],
            materials=[material(-1), material(0, 1, 2)],
            faces=[(0, 1, 2), (2, 1, 0)],
            vertices=[SimpleNamespace(position=p) for p in [(0, 0, 0), (0, 1, 0), (1, 0, 0)]])
        (self.tex / "sphere.spa").write_bytes(b"sphere")
        out = self.base / "out"
        warnings = []
        old = png(bytes(400))
        self.left.write_bytes(old)
        paths = _copy_textures(model, self.pmx, out, warnings)
        self.assertEqual(_hidden_overlay_materials(model, paths, out), {1})
        new = png(bytes([100, 50, 25, 255]) * 100)
        self.left.write_bytes(new)
        updated = _copy_textures(model, self.pmx, out, warnings)
        self.assertNotEqual(updated[0], paths[0])
        self.assertEqual((out / paths[0]).read_bytes(), old)
        self.assertEqual((out / updated[0]).read_bytes(), new)
        self.assertEqual(_hidden_overlay_materials(model, updated, out), set())
        # Changing a same-length alternate must not overwrite the user's edit either.
        manual = new[:-1] + bytes([new[-1] ^ 1])
        (out / updated[0]).write_bytes(manual)
        current = _copy_textures(model, self.pmx, out, warnings)
        self.assertEqual((out / updated[0]).read_bytes(), manual)
        self.assertEqual((out / current[0]).read_bytes(), new)
        with patch("shutil.copyfileobj", side_effect=AssertionError):
            self.assertEqual(_copy_textures(model, self.pmx, out, warnings), current)
        self.assertFalse(warnings)
        (out / "样本.mtl").write_text("newmtl mmdmat0\nnewmtl mmdmat1\n"
                                     f"map_Kd {current[0]}\n", encoding="utf8")
        report = audit.audit_textures(model, self.pmx, exported_dir=out, max_pairs=0)
        self.assertEqual(report["warnings"], [])
        self.assertEqual(report["textures"][0]["export"],
                         dict(path=current[0], status="ok", same_bytes=True))

    def test_copy_skips_linked_sources_and_never_overwrites_linked_outputs(self):
        out = self.base / "out"
        (out / "textures").mkdir(parents=True)
        self.left.write_bytes(png(self.raw))
        external = self.base / "private"
        external.mkdir()
        private = external / "private.png"
        private.write_bytes(b"unchanged")
        other = self.base / "linked"
        other.mkdir()
        try:
            (self.tex / "linked.png").symlink_to(private)
            (self.tex / "sub").symlink_to(external, target_is_directory=True)
            (out / "textures/tex_0000.png").symlink_to(private)
            (other / "textures").symlink_to(external, target_is_directory=True)
        except (NotImplementedError, OSError):
            self.skipTest("Creating a symlink is unavailable")
        self.model.textures += ["tex/linked.png", "tex/sub/private.png"]
        warnings = []
        paths = _copy_textures(self.model, self.pmx, out, warnings)
        self.assertEqual(paths[1:], ["", ""])
        self.assertNotEqual(paths[0], "textures/tex_0000.png")
        self.assertEqual((out / paths[0]).read_bytes(), self.left.read_bytes())
        self.assertEqual(_copy_textures(self.model, self.pmx, other, warnings), [""] * 3)
        self.assertEqual(list(external.iterdir()), [private])
        self.assertEqual(private.read_bytes(), b"unchanged")

    def test_interrupted_copy_keeps_edits_and_does_not_leave_partial_textures(self):
        out = self.base / "out"
        (out / "textures").mkdir(parents=True)
        edited = out / "textures/tex_0000.png"
        edited.write_bytes(b"manual")
        self.left.write_bytes(png(self.raw))

        def interrupted(src, dst, _buffer_size):
            dst.write(src.read(4))
            raise OSError("copy interrupted")

        warnings = []
        with patch("shutil.copyfileobj", side_effect=interrupted):
            self.assertEqual(_copy_textures(self.model, self.pmx, out, warnings), [""])
        self.assertIn("copy interrupted", warnings[0])
        self.assertEqual(list((out / "textures").iterdir()), [edited])
        self.assertEqual(edited.read_bytes(), b"manual")

    def test_existing_export_tracks_mtl_and_stale_copies(self):
        out = self.base / "output"
        (out / "textures").mkdir(parents=True)
        self.left.write_bytes(png(self.raw))
        copy = out / "textures/tex_0000.png"
        copy.write_bytes(self.left.read_bytes())
        mtl = out / "model.mtl"
        mtl.write_text("newmtl mmdmat0\nd 0.75\nmap_Kd textures/tex_0000.png\n", encoding="utf8")
        report = audit.audit_textures(self.model, self.pmx, exported_dir=out)
        self.assertTrue(report["textures"][0]["export"]["same_bytes"])
        self.assertEqual(report["materials"][0]["mtl"]["d"], "0.75")
        self.assertEqual(report["warnings"], [])
        mtl.write_text("newmtl mmdmat0\nmap_Kd ../bad.png\n", encoding="utf8")
        copy.write_bytes(b"old")
        report = audit.audit_textures(self.model, self.pmx, exported_dir=out)
        self.assertIn("wrong_mtl_diffuse:0", report["warnings"])
        self.assertIn("export_texture_changed:0", report["warnings"])
        self.assertEqual(copy.read_bytes(), b"old")

    def test_pmx_wrapper_does_not_require_export(self):
        self.pmx.write_bytes(pmx_bytes())
        before = set(self.pmx.parent.iterdir())
        report = audit.audit_pmx(self.pmx)
        self.assertEqual(report["source"], self.pmx.name)
        self.assertEqual(report["materials"][0]["name"], "肌")
        self.assertTrue(report["materials"][0]["toon_shared"])
        self.assertEqual(report["textures"], [])
        self.assertEqual(before, set(self.pmx.parent.iterdir()))

    def test_source_named_mtl_takes_precedence_over_legacy_model_mtl(self):
        out = self.base / "output"
        out.mkdir()
        model = SimpleNamespace(textures=[], materials=[material(-1)])
        (out / "model.mtl").write_text("newmtl mmdmat0\n", encoding="utf8")
        mtl = out / "样本.mtl"
        mtl.write_text("newmtl mmdmat0\nmap_Kd stale.png\n", encoding="utf8")
        report = audit.audit_textures(model, self.pmx, exported_dir=out)
        self.assertEqual(report["warnings"], ["unexpected_mtl_diffuse:0"])
        mtl.write_text("# no material definitions", encoding="utf8")
        report = audit.audit_textures(model, self.pmx, exported_dir=out)
        self.assertEqual(report["warnings"], ["mtl_empty"])


if __name__ == "__main__":
    unittest.main()
