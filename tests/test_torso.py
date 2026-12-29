"""Run with py -3 -m unittest discover -s tests -p test_torso.py."""
from types import SimpleNamespace as NS
import unittest

from mmd2max import export_obj, semantic


def rig():
    # PMX is Y-up. The optional third link can be between the first and second.
    names = ("腰", "上半身", "上半身3", "上半身2", "首", "頭", "左目")
    heights = (80, 90, 96, 103, 120, 128, 133)
    bones = [NS(name=name, name_en="", position=(0, y, 0), parent_index=i - 1,
                tail_index=-1, tail_offset=(0, 12, 0))
             for i, (name, y) in enumerate(zip(names, heights))]
    bones[6].position = (3, 133, -4)
    return NS(bones=bones)


def skeleton(model):
    mapping, _, _ = semantic.biped_targets(model)
    _, remap, _, heads, tails = export_obj._build_skeleton_from_kept(
        model, 1, list(range(len(model.bones))), mapping)
    return mapping, remap, heads, tails


class TorsoTest(unittest.TestCase):
    def test_use_deform_chain_without_inserting_new_pivots(self):
        m = rig()
        mapping, remap, heads, _ = skeleton(m)
        self.assertEqual(semantic.spine_link_count(mapping), 3)
        self.assertEqual(mapping[2], "Bip001 Spine1")
        self.assertEqual(mapping[3], "Bip001 Spine2")
        rows, _ = export_obj._limb_rows(m, 1, remap, heads, mapping)
        spine = [float(row.split("\t")[2]) for row in rows if row.startswith("Bip001 Spine")]
        self.assertEqual(spine, [6, 7, 17])

    def test_order_by_parent_and_geometry(self):
        m = rig()
        m.bones[2].name, m.bones[3].name = m.bones[3].name, m.bones[2].name
        self.assertEqual(semantic.authored_spine_chain(m), (1, 2, 3))

    def test_ignore_attachment_in_short_disconnected_or_steep_chain(self):
        for field, value in (("parent_index", 0), ("position", (0, 90.001, 0)),
                             ("position", (12, 96, 0)), ("name", "附件")):
            with self.subTest(field=field, value=value):
                model = rig()
                setattr(model.bones[2], field, value)
                mapping = semantic.biped_targets(model)[0]
                self.assertEqual(semantic.spine_link_count(mapping), 2)
                self.assertNotIn(2, mapping)
                self.assertEqual(mapping[3], "Bip001 Spine1")

    def test_ambiguous_source_leaves_original_mapping(self):
        m = rig()
        m.bones.append(m.bones[2])
        self.assertEqual(semantic.authored_spine_chain(m), ())
        self.assertEqual(semantic.spine_link_count(semantic.biped_targets(m)[0]), 2)

    def test_existing_spine_slots_are_not_displaced(self):
        m = rig()
        m.bones.append(NS(name="下半身", name_en="", position=(0, 85, 0), parent_index=0))
        mapping = semantic.biped_targets(m)[0]
        self.assertEqual(mapping[7], "Bip001 Spine")
        self.assertEqual(mapping[3], "Bip001 Spine2")
        self.assertNotIn(2, mapping)

    def test_neck_change_reaches_both_adjacent_bones_and_preserves_head(self):
        m = rig()
        mapping, remap, heads, tails = skeleton(m)
        heads[4] = (0, 2, 120)
        export_obj._align_torso_tails(m, heads, tails, mapping, remap, 1.0)
        self.assertEqual(tails[3], heads[4])
        self.assertEqual(tails[4], heads[5])
        self.assertEqual(tails[5], (0, 0, 140))
        self.assertNotEqual(tails[5], heads[6])

    def test_eye_is_not_a_cranial_axis(self):
        m = rig()
        m.bones[5].tail_index = 6
        mapping, remap, heads, tails = skeleton(m)
        export_obj._align_torso_tails(m, heads, tails, mapping, remap, 1.0)
        self.assertEqual(tails[5][:2], heads[5][:2])
        self.assertGreater(tails[5][2], heads[5][2])

    def test_pelvis_matches_hip_midpoint_and_preserves_leg_positions(self):
        heads = [(0, 2, 84), (0, -4, 89), (6, -3, 82), (-6, -3, 82)]
        before = heads[:]
        names = ("Bip001 Pelvis", "Bip001 Spine", "Bip001 L Thigh", "Bip001 R Thigh")
        export_obj._align_pelvis(heads, [], dict(enumerate(names)), {i: i for i in range(4)})
        self.assertEqual(heads[0], (0, -3, 82))
        self.assertEqual(heads[1:], before[1:])

    def test_pelvis_unmodified_when_hip_anchor_is_incomplete(self):
        heads = [(0, 2, 84), (0, -4, 89), (6, -3, 82)]
        before = heads[:]
        names = ("Bip001 Pelvis", "Bip001 Spine", "Bip001 L Thigh")
        export_obj._align_pelvis(heads, [], dict(enumerate(names)), {i: i for i in range(3)})
        self.assertEqual(heads, before)


if __name__ == "__main__":
    unittest.main()
