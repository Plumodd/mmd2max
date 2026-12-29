"""Byte-level PMX 2.1 tail fixtures. No user model or 3ds Max installation required."""
from itertools import product
from pathlib import Path
import struct
import tempfile
import unittest

from mmd2max.pmx import load_pmx, PMXError

if __package__:
    from .pmx_fixture import TRIANGLE, pmx_bytes
else:
    from pmx_fixture import TRIANGLE, pmx_bytes


def mixed_tail(morph_width, rigid_width, *, flip_value=.75, torque=3.5,
               impulse_body=1, local=1, joint_a=0, joint_b=1, joint_type=0):
    """Use different index widths so a wrong read cannot accidentally stay aligned."""
    # Keep the shared fixture through its last bone, before the five empty counts.
    data = bytearray(pmx_bytes(version=2.1)[:-20])
    data[15:17] = bytes((morph_width, rigid_width))
    fmt = {1: "b", 2: "h", 4: "i"}
    morph = fmt[morph_width]
    rigid = fmt[rigid_width]

    def put(code, *args):
        data.extend(struct.pack("<" + code, *args))

    def name(value):
        raw = value.encode("utf-8")
        put("i", len(raw))
        data.extend(raw)
        put("i", 0)  # English name.

    put("i", 4)
    name("Vertex")
    put("BBiB3f", 3, 1, 1, 0, 1, 2, 3)
    name("Group")
    put("BBi" + morph + "f", 4, 0, 1, 0, .5)
    name("Flip")
    put("BBi", 4, 9, 2)
    put(morph + "f", 0, .25)
    put(morph + "f", 1, flip_value)
    name("Impulse")
    put("BBi", 4, 10, 2)
    put(rigid + "B3f3f", impulse_body, 0, 1, 2, 3, -4, 5, 6)
    put(rigid + "B3f3f", 0, local, -1, 0, 1, 1.5, 2.5, torque)

    put("i", 1)
    name("Display")
    put("BiBbB" + morph, 0, 2, 0, 1, 1, 2)
    put("i", 2)
    for index in range(2):
        name("Rigid" + str(index))
        put("bBHB", index, 2, 0x0004, 0)
        put("3f3f3f", 1, 1, 1, 0, 1, 2, 0, 0, 0)
        put("5fB", 1.0, .25, .5, .25, .125, index)
    put("i", 1)
    name("Joint")
    put("B" + rigid * 2 + "24f", joint_type, joint_a, joint_b, *range(24))
    put("i", 0)  # PMX 2.1 soft body count.
    return bytes(data)


class PMX21Tests(unittest.TestCase):
    def load(self, payload):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.pmx"
            path.write_bytes(payload)
            return load_pmx(path)

    def test_empty_soft_body_count_consumed_only_in_21(self):
        for version in (2.0, 2.1):
            raw = pmx_bytes(version=version)
            self.assertEqual(self.load(raw).header.version, version)
            with self.assertRaisesRegex(PMXError, "尾部"):
                self.load(raw + bytes(4))

    def test_flip_impulse_rigid_bodies_and_joint_alignment(self):
        for widths in product((1, 2, 4), repeat=2):
            with self.subTest(widths=widths):
                model = self.load(mixed_tail(*widths))
                vertex, group, flip, impulse = model.morphs
                self.assertEqual(vertex.items, [(0, (1, 2, 3))])
                self.assertEqual(group.group_refs, [(0, .5)])
                self.assertEqual(flip.items, [(0, .25), (1, .75)])
                self.assertEqual(impulse.items, [
                    (1, 0, (1, 2, 3), (-4, 5, 6)),
                    (0, 1, (-1, 0, 1), (1.5, 2.5, 3.5)),
                ])
                self.assertEqual([(b.name, b.physics_mode) for b in model.rigid_bodies],
                                 [("Rigid0", 0), ("Rigid1", 1)])
                joint, = model.joints
                self.assertEqual((joint.rigid_a, joint.rigid_b), (0, 1))
                self.assertEqual(joint.rot_spring, (21, 22, 23))

    def test_qdef_and_sdef_keep_their_distinct_types_and_weights(self):
        qdef = TRIANGLE[0]._replace(kind="QDEF", weights=(
            (0, .25), (1, .25), (2, .5), (-1, 0)))
        sdef = TRIANGLE[1]._replace(kind="SDEF")
        model = self.load(pmx_bytes(version=2.1, vertices=(qdef, sdef, TRIANGLE[2])))
        self.assertEqual([(v.deform_type, v.weights) for v in model.vertices[:2]], [
            ("QDEF", [(0, .25), (1, .25), (2, .5)]),
            ("SDEF", [(0, .5), (1, .5)])])
        self.assertIn("C/R0/R1", " ".join(model.warnings))
        self.assertNotIn("LBS", " ".join(model.warnings))

    def test_nonfinite_morph_values_rejected(self):
        with self.assertRaisesRegex(PMXError, "Flip.*NaN"):
            self.load(mixed_tail(2, 1, flip_value=float("nan")))
        with self.assertRaisesRegex(PMXError, "Impulse.*Inf"):
            self.load(mixed_tail(1, 4, torque=float("inf")))

    def test_legacy_21_exact_eof_warns_but_truncated_count_fails(self):
        raw = pmx_bytes(version=2.1)
        self.assertFalse(self.load(raw).warnings)
        self.assertIn("省略了软体计数", self.load(raw[:-4]).warnings[0])
        legacy = self.load(mixed_tail(1, 4)[:-4])
        self.assertEqual(legacy.joints[0].rot_spring, (21, 22, 23))
        self.assertIn("省略了软体计数", legacy.warnings[0])
        for cut in (1, 2, 3, 5):
            with self.subTest(cut=cut), self.assertRaises(PMXError):
                self.load(raw[:-cut])
        with self.assertRaisesRegex(PMXError, "软体.*非法"):
            self.load(raw[:-4] + struct.pack("<i", -1))

    def test_nonempty_soft_bodies_report_the_unsupported_feature(self):
        raw = pmx_bytes(version=2.1)
        with self.assertRaisesRegex(PMXError, "不支持.*软体"):
            self.load(raw[:-4] + struct.pack("<i", 1))

    def test_morph_references_are_checked_before_vertex_compaction(self):
        for kind, size in ((0, 1), (1, 3), (2, 7), (3, 4), (4, 4),
                           (5, 4), (6, 4), (7, 4), (9, 1)):
            with self.subTest(kind=kind), self.assertRaisesRegex(PMXError, "bad.*越界"):
                self.load(pmx_bytes(version=2.1, morphs=(("bad", kind, [(11, (0,) * size)]),)))
        with self.assertRaisesRegex(PMXError, "Impulse.*刚体.*越界"):
            self.load(mixed_tail(1, 2, impulse_body=2))
        with self.assertRaisesRegex(PMXError, "Impulse.*标志"):
            self.load(mixed_tail(4, 1, local=2))

    def test_flip_forward_and_self_references_are_valid(self):
        raw = pmx_bytes(version=2.1, morphs=(
            ("self", 9, [(0, (.75,)), (1, (.5,))]), ("next", 1, [(1, (0, 0, 1))])))
        self.assertEqual(self.load(raw).morphs[0].items, [(0, .75), (1, .5)])

    def test_all_materials_sentinel_is_valid(self):
        prefix = pmx_bytes()[:-16]
        for index in (-1, 0, 1):
            raw = prefix + struct.pack("<iiiBBibB28fiii", 1, 0, 0, 4, 8, 1,
                                       index, 0, *([1.] * 28), 0, 0, 0)
            if index == 1:
                with self.assertRaisesRegex(PMXError, "材质.*越界"):
                    self.load(raw)
            else:
                self.assertEqual(self.load(raw).morphs[0].items[0][0], index)

    def test_new_joint_types_allow_an_unbound_end_and_reject_bad_references(self):
        for kind in range(6):
            with self.subTest(kind=kind):
                joint, = self.load(mixed_tail(1, 2, joint_a=-1, joint_type=kind)).joints
                self.assertEqual((joint.joint_type, joint.rigid_a, joint.rigid_b), (kind, -1, 1))
        for invalid in (-2, 2):
            with self.assertRaisesRegex(PMXError, "刚体B.*越界"):
                self.load(mixed_tail(4, 1, joint_b=invalid))


if __name__ == "__main__":
    unittest.main()
