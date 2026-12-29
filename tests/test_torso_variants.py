"""Torso mapping invariants, including PMX files whose order and units differ."""
from types import SimpleNamespace as NS
import unittest

from mmd2max import export_obj, semantic


def bone(name, y, parent, x=0):
    return NS(name=name, name_en="", flags=0, position=(x, y, 0), parent_index=parent,
              tail_index=-1, tail_offset=(0, 1, 0))


def standard():
    return NS(bones=[bone("センター", 70, -1), bone("下半身", 80, 0),
                     bone("左足", 82, 1, 6), bone("右足", 82, 1, -6),
                     bone("上半身", 90, 0), bone("上半身2", 103, 4),
                     bone("首", 120, 5), bone("頭", 128, 6)])


class TestTorsoVariants(unittest.TestCase):
    def test_no_waist_is_planned_at_the_same_hip_as_export(self):
        for y in (89.8, 90, 91):
            with self.subTest(y=y):
                m = standard()
                m.bones[1].position = (0, y, 0)
                mapping, _, _ = semantic.biped_targets(m)
                self.assertEqual([mapping[i] for i in (1, 4, 5)],
                                 ["Bip001 Pelvis", "Bip001 Spine", "Bip001 Spine1"])
                self.assertEqual(semantic.dropped_torso_indices(m), set())
                _, remap, _, heads, tails = export_obj._build_skeleton_from_kept(
                    m, 1, list(range(len(m.bones))), mapping)
                export_obj._align_torso_tails(m, heads, tails, mapping, remap, 1)
                export_obj._align_pelvis(heads, tails, mapping, remap)
                self.assertEqual(heads[1], (0, 0, 82))
                self.assertEqual(tails[1], heads[4])

    def test_no_pelvis_source_does_not_consume_the_abdomen(self):
        m = standard()
        m.bones[1].name = "other"
        mapping, missing, _ = semantic.biped_targets(m)
        self.assertIn("LOWER_BODY", missing)
        self.assertNotIn("Bip001 Pelvis", mapping.values())
        self.assertEqual(mapping[4], "Bip001 Spine")
        self.assertEqual(mapping[5], "Bip001 Spine1")

    def test_same_height_keeps_the_flexion_joint(self):
        m = standard()
        m.bones.append(bone("腰", 80, 0))
        m.bones[1].position = m.bones[4].position
        mapping, _, _ = semantic.biped_targets(m)
        self.assertEqual(semantic.dropped_torso_indices(m), {1})
        self.assertEqual(mapping[8], "Bip001 Pelvis")
        self.assertEqual(mapping[4], "Bip001 Spine")

    def test_omitted_thigh_does_not_justify_a_new_pelvis_location(self):
        m = standard()
        m.bones[1].position = m.bones[4].position
        m.bones[3].name = "unknown"
        mapping, _, _ = semantic.biped_targets(m)
        self.assertEqual(semantic.spine_link_count(mapping), 1)
        self.assertEqual(mapping[1], "Bip001 Pelvis")
        self.assertEqual(mapping[5], "Bip001 Spine")

    def test_units_and_file_order_do_not_change_authored_links(self):
        for factor in (0.0001, 1, 10000):
            with self.subTest(factor=factor):
                m = standard()
                m.bones.append(bone("上半身3", 96, 4))
                m.bones[5].parent_index = 8
                m.bones.reverse()
                for b in m.bones:
                    b.position = tuple(v * factor for v in b.position)
                    if b.parent_index >= 0:
                        b.parent_index = len(m.bones) - 1 - b.parent_index
                mapping, _, _ = semantic.biped_targets(m)
                self.assertEqual(semantic.authored_spine_chain(m), (4, 0, 3))
                self.assertEqual(semantic.spine_link_count(mapping), 3)
                self.assertEqual(mapping[0], "Bip001 Spine1")

    def test_numbering_does_not_change_which_coincident_waist_link_is_removed(self):
        m = standard()
        m.bones.extend([bone("腰", 80, 0), bone("上半身3", 112, 5)])
        m.bones[6].parent_index = 9
        m.bones[1].position = (0, 89.2, 0)
        # 0.8 is larger than 3% of 103-80, but smaller than 3% of 112-80.
        for _ in range(2):
            mapping = semantic.biped_targets(m)[0]
            self.assertEqual(semantic.dropped_torso_indices(m), {1})
            self.assertEqual([mapping[i] for i in (4, 5, 9)],
                             ["Bip001 Spine", "Bip001 Spine1", "Bip001 Spine2"])
            m.bones[5].name, m.bones[9].name = m.bones[9].name, m.bones[5].name

    def test_duplicate_sources_stay_reported_without_adding_targets(self):
        m = standard()
        m.bones.extend([bone("上半身2", 107, 4, 5), bone("頭", 133, 7, 5)])
        mapping, _, conflict = semantic.biped_targets(m)
        self.assertEqual(set(conflict), {"上半身2", "頭"})
        self.assertEqual(len(mapping), len(set(mapping.values())))
        self.assertEqual(semantic.spine_link_count(mapping), 2)
        self.assertFalse({8, 9}.intersection(mapping))
        self.assertFalse({8, 9}.intersection(semantic.dropped_torso_indices(m)))

    def test_ik_cannot_be_reinserted_by_center_chain_planning(self):
        for by_name in (False, True):
            with self.subTest(by_name=by_name):
                m = standard()
                m.bones.append(bone("上半身3", 96, 4))
                m.bones[5].parent_index = 8
                if by_name:
                    m.bones[8].name, m.bones[8].name_en = "IK_target", "上半身3"
                else:
                    m.bones[8].flags = 0x0020
                self.assertFalse(semantic.authored_spine_chain(m))
                self.assertNotIn(8, semantic.biped_targets(m)[0])
                m.bones[5].flags = 0x0020
                self.assertNotIn(5, semantic.biped_targets(m)[0])


if __name__ == "__main__":
    unittest.main()
