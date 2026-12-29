"""Regression coverage for unnumbered + 1 + 2 PMX torsos and tilted pelvis lengths."""
import math
from types import SimpleNamespace as NS
import unittest

from mmd2max import export_obj, semantic


def bone(name, y, z, parent):
    return NS(name=name, name_en="", flags=0, position=(0, y, z), parent_index=parent,
              tail_index=-1, tail_offset=(0, 1, 0))


def model(waist=103):
    bones = [bone("センター", 83, -3.7, -1), bone("腰", waist, -.25, 0),
             bone("下半身", 96.7, -5.2, 1), bone("上半身", 97.35, -5.4, 1),
             bone("上半身1", 102.5, -6.0, 3), bone("上半身2", 109, -5.2, 4),
             bone("首", 125.5, 0, 5), bone("頭", 132.8, -1, 6),
             bone("左足", 88.75, -3.75, 2), bone("右足", 88.75, -3.75, 2)]
    bones[8].position = (7.4, 88.75, -3.75)
    bones[9].position = (-7.4, 88.75, -3.75)
    return NS(bones=bones, vertices=[NS(weights=[(4, 1)])], rigid_bodies=[NS(bone_index=4)])


class TestNumberedSpine(unittest.TestCase):
    def test_high_waist_controller_does_not_consume_the_abdomen(self):
        for waist in (96.55, 103):
            with self.subTest(waist=waist):
                m = model(waist)
                mapping, _, conflicts = semantic.biped_targets(m)
                self.assertEqual(conflicts, [])
                self.assertEqual(semantic.dropped_torso_indices(m), {2})
                self.assertEqual(semantic.authored_spine_chain(m), (3, 4, 5))
                self.assertIn(4, semantic.humanoid_kept_indices(m)[0])
                self.assertEqual([mapping[i] for i in (1, 3, 4, 5)],
                                 ["Bip001 Pelvis", "Bip001 Spine", "Bip001 Spine1", "Bip001 Spine2"])

    def test_numbered_middle_is_required_to_be_on_the_ascending_parent_chain(self):
        for field, value in (("parent_index", 1), ("flags", 0x0020),
                             ("name", "上半身1補助"), ("position", (9, 102, -6))):
            with self.subTest(field=field):
                m = model()
                setattr(m.bones[4], field, value)
                self.assertFalse(semantic.authored_spine_chain(m))
                self.assertNotIn(4, semantic.biped_targets(m)[0])
        m = model()
        m.bones[4].name = "上半身１"
        self.assertEqual(semantic.authored_spine_chain(m), (3, 4, 5))

    def test_actual_waist_to_abdomen_uses_spatial_distance_for_all_three_link_layouts(self):
        for numbered in (True, False):
            with self.subTest(numbered=numbered):
                m = model(96.55)
                if not numbered:
                    # The less specific rig still gets three links, with a safe internal fallback.
                    m.bones[4].name = "衣装"
                    m.bones[1].position = (0, 89, -3.8)
                    m.bones[2].position = (0, 94, -5.2)
                mapping, _, _ = semantic.biped_targets(m)
                kept = sorted(set(range(len(m.bones))) - semantic.dropped_torso_indices(m))
                _, remap, _, heads, tails = export_obj._build_skeleton_from_kept(
                    m, 1., kept, mapping)
                export_obj._align_torso_tails(m, heads, tails, mapping, remap, 1.)
                export_obj._align_pelvis(heads, tails, mapping, remap)
                rows, _ = export_obj._limb_rows(m, 1., remap, heads, mapping)
                points = {t: heads[remap[i]] for i, t in mapping.items()}
                a, b = points["Bip001 Pelvis"], points["Bip001 Spine"]
                self.assertEqual(a, (0, -3.75, 88.75))
                parts = [line.split("\t") for line in rows if line.startswith("Bip001 Pelvis\tBip001 Spine\t")]
                self.assertEqual(len(parts), 1)
                self.assertEqual(tuple(map(float, parts[0][5:8])), b)
                self.assertAlmostEqual(float(parts[0][2]), math.dist(a, b), places=5)
                self.assertGreater(float(parts[0][2]), b[2] - a[2] + .05)
                self.assertEqual(semantic.spine_link_count(mapping), 3)
                links = [line.split("\t") for line in rows if line.startswith("Bip001 Spine")]
                self.assertEqual(tuple(map(float, links[-1][5:8])), points["Bip001 Neck"])
                for link in links:
                    endpoint = tuple(map(float, link[5:8]))
                    self.assertAlmostEqual(float(link[2]), math.dist(b, endpoint), places=5)
                    b = endpoint


if __name__ == "__main__":
    unittest.main()
