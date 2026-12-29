"""Local dual-quaternion blending on compacted, exported vertices."""
from copy import deepcopy
import math
from types import SimpleNamespace as NS
import unittest

from mmd2max.export_obj import _worker_vertices, _worker_weights
from mmd2max.joint_blend import joint_blend_weights


def _plan(name="腿", links=("L Thigh", "L Calf"), *, scale=1.0, name_en=""):
    # The source has a dropped vertex. Bone labels and PMX coordinates are in
    # source space, heads and weights already use the exported index space.
    return NS(
        model=NS(vertices=[NS(deform_type="BDEF2") for _ in range(4)],
                 materials=[NS(name=name, name_en=name_en, index_count=3)]),
        scale=scale, vert_remap=[0, -1, 1, 2],
        positions=[(0, 5, 1), (0.1, 5, 1), (0, 5, 1.1)],
        faces=[(0, 1, 2)],
        heads=[(0, scale, 15*scale), (0, scale, 5*scale)],
        biped_mapping={4: "Bip001 " + links[0], 8: "Bip001 " + links[1]},
        old_to_new={4: 0, 8: 1},
        deform=[[(0, 0.5), (1, 0.5)], [(1, 0.2), (0, 0.8)], [(0, 1.0)]])


class JointBlendTests(unittest.TestCase):
    def test_equal_weight_preserves_more_of_a_bent_knee(self):
        plan = _plan()
        previous = deepcopy(plan)
        extra = joint_blend_weights(plan)
        self.assertEqual(plan, previous)
        self.assertEqual(set(extra), {0, 1})
        self.assertTrue(0 < extra[1] < extra[0] < 1)
        # Ideal two-bone hinge at 90 degrees, with equal inter-bone weights.
        # Q and LBS have the same direction and radii 1 and cos(45 degrees).
        linear = math.sqrt(0.5)
        blended = linear + (1 - linear) * extra[0]
        self.assertGreater(blended, 0.84)
        self.assertLess(blended, 1)

    def test_sdef_qdef_keep_their_own_mapping_even_with_dropped_vertices(self):
        plan = _plan()
        plan.model.vertices[1].deform_type = "QDEF"  # dropped
        plan.model.vertices[2].deform_type = "SDEF"  # exported vertex 1
        self.assertEqual(set(joint_blend_weights(plan)), {0})
        plan.model.vertices[0].deform_type = "QDEF"
        self.assertEqual(joint_blend_weights(plan), {})

    def test_scale_and_order_do_not_change_blend(self):
        expected = joint_blend_weights(_plan())
        for scale in (0.08, 3.0, 100):
            plan = _plan(scale=scale)
            for w in plan.deform:
                w.reverse()
            self.assertEqual(joint_blend_weights(plan), expected)

    def test_only_recognised_soft_materials(self):
        skin = joint_blend_weights(_plan("材质013", name_en="Ｓｋｉｎ.001"))
        cloth = joint_blend_weights(_plan("裤"))
        self.assertTrue(0 < cloth[0] < skin[0])
        for name in ("手环", "外套扣", "手_Ring", "Skin_Metal", "Body_Armor",
                     "Arm_Guard", "Leg_Belt", "Skin_Decal", "Leg_Armor",
                     "腿带", "skirt", "hair", "Body_Cloth", "Material_001", ""):
            with self.subTest(name=name):
                self.assertEqual(joint_blend_weights(_plan(name)), {})
        for name, label in (("手", "Bracelet.002"), ("外套", "Button"),
                            ("腕輪", "Skin"), ("衣袖", "armor"), ("手环布带", "Bracelet")):
            self.assertFalse(joint_blend_weights(_plan(name, name_en=label)))

    def test_shared_vertices_across_material_types_are_ambiguous(self):
        plan = _plan()
        plan.faces.extend([(0, 1, 2), (0, 2, 1)])
        plan.model.materials.extend([NS(name=s, name_en="", index_count=3)
                                     for s in ("手环", "肌")])
        self.assertEqual(joint_blend_weights(plan), {})

    def test_split_uv_seams_require_matching_blend_for_identical_weights(self):
        plan = _plan("Skin")
        plan.positions.extend([plan.positions[0], plan.positions[1], (0, 4.9, 1)])
        plan.deform.extend([list(reversed(row)) for row in plan.deform])
        plan.model.vertices.extend(NS(deform_type="BDEF2") for _ in range(3))
        plan.vert_remap.extend((3, 4, 5))
        plan.faces.append((4, 3, 5))
        mat = NS(name="Skin", name_en="", index_count=3)
        plan.model.materials.append(mat)
        expected = joint_blend_weights(plan)
        self.assertGreater(expected[0], 0.0)
        self.assertEqual(expected[0], expected[3])
        self.assertEqual(expected[1], expected[4])
        for mat.name in ("Pants", "Unknown", "Belt"):
            self.assertEqual(joint_blend_weights(plan), {})
        # Different bone weights at the same point represent distinct layers.
        plan.deform[3] = [(0, 1.0)]
        self.assertEqual(joint_blend_weights(plan), {0: expected[0]})

    def test_uv_seam_uses_exported_position_and_weight_precision(self):
        plan = _plan("Skin")
        plan.positions[0] = (0., 5., 2.)
        plan.positions.extend([plan.positions[0], plan.positions[1], (0., 4.9, 1.)])
        plan.deform.extend([row.copy() for row in plan.deform])
        plan.model.vertices.extend(NS(deform_type="BDEF2") for _ in range(3))
        plan.vert_remap.extend((3, 4, 5))
        plan.faces.append((4, 3, 5))
        plan.model.materials.append(NS(name="Bracelet", name_en="", index_count=3))

        # 单精度的 0.5 与下一个可表示值导出后相同。舍零项和排列也不影响蒙皮。
        for row in ([(0, .5 + 2**-24), (1, .5 - 2**-24)],
                    [(1, .5 - 2**-23), (2, 2**-23), (0, .5)]):
            plan.deform[3] = row
            _, lines = _worker_weights((0, plan.deform))
            self.assertEqual(sorted(lines[0].split()), sorted(lines[3].split()))
            self.assertEqual(joint_blend_weights(plan), {})

        # 先缩放坐标，再用 OBJ 的六位小数判同位。零点两侧的符号无关。
        plan.deform[3] = plan.deform[0].copy()
        for dx, coincident in ((-2**-22, True), (-2**-20, False)):
            plan.positions[3] = (dx, 5., 2.)
            for y_up in (True, False):
                _, obj = _worker_vertices((0, plan.positions, plan.scale, y_up))
                self.assertEqual(obj[0] == obj[3], coincident)
            self.assertEqual(0 in joint_blend_weights(plan), not coincident)

        plan.scale = .25
        plan.heads = [tuple(c*plan.scale for c in head) for head in plan.heads]
        self.assertEqual(joint_blend_weights(plan), {})
        # 同位的独立刚体保留单骨绑定，不能抹去皮肤的 DQ。
        plan.deform[3] = [(2, 1.)]
        self.assertEqual(joint_blend_weights(plan), {0: .55})

    def test_invalid_ranges_do_not_wrap_or_index_past_exported_rows(self):
        for count in (-3, 0, 2, 6):
            plan = _plan()
            plan.model.materials[0].index_count = count
            self.assertEqual(joint_blend_weights(plan), {})
        for v in (-1, 3):
            plan = _plan()
            plan.faces = [(0, 1, v)]
            self.assertEqual(joint_blend_weights(plan), {})
        plan = _plan()
        plan.old_to_new[8] = 2
        self.assertEqual(joint_blend_weights(plan), {})

    def test_adjacent_same_side_only(self):
        for links in (("R UpperArm", "R Forearm"), ("L Forearm", "L Hand"),
                      ("R Calf", "R Foot"), ("L Hand", "L Finger4"),
                      ("R Finger0", "R Finger01"), ("R Finger31", "R Finger32")):
            self.assertTrue(joint_blend_weights(_plan("Body", links)), links)
        for links in (("R Thigh", "L Calf"), ("L Hand", "R Finger1"),
                      ("L Finger1", "L Finger21"), ("L Foot", "L Toe0"),
                      ("L Thigh", "L Foot"), ("L Hand", "wrist_chain")):
            self.assertFalse(joint_blend_weights(_plan("Body", links)), links)

    def test_ignore_far_vertices_and_ambiguous_or_degenerate_links(self):
        plan = _plan()
        plan.positions[0] = (3.4, 5, 1)
        plan.positions[1] = (5, 5, 1)
        result = joint_blend_weights(plan)
        self.assertEqual(set(result), {0})
        self.assertLess(result[0], joint_blend_weights(_plan())[0])
        plan.heads[1] = plan.heads[0]
        self.assertEqual(joint_blend_weights(plan), {})
        plan = _plan()
        plan.old_to_new[9] = 2
        plan.biped_mapping[9] = "Bip001 L Calf"
        self.assertEqual(joint_blend_weights(plan), {})

    def test_independent_chain_and_weak_pair_are_untouched(self):
        plan = _plan()
        plan.deform[0] = [(0, 0.5), (1, 0.48), (3, 0.02)]  # accessory
        plan.deform[1] = [(0, 0.4), (1, 0.5), (2, 0.10)]
        plan.old_to_new[9] = 2
        plan.biped_mapping[9] = "Bip001 Pelvis"
        self.assertEqual(joint_blend_weights(plan), {})

    def test_main_twist_keeps_the_distal_pair_without_merging_bones(self):
        plan = _plan("手", ("L Forearm", "L Hand"))
        expected = joint_blend_weights(plan)
        plan.old_to_new.update({20: 2, 21: 3})
        plan.twists = {20: NS(start=4, end=8, fraction=1.0),
                       21: NS(start=4, end=8, fraction=0.75)}
        plan.deform = [[(2, 0.5), (1, 0.5)], [(1, 0.2), (2, 0.8)],
                       [(3, 0.5), (1, 0.5)]]
        previous = deepcopy(plan)
        self.assertEqual(joint_blend_weights(plan), expected)
        self.assertEqual(plan, previous)
        plan.twists[20].fraction = 0.5
        self.assertEqual(joint_blend_weights(plan), {})


if __name__ == "__main__":
    unittest.main()
