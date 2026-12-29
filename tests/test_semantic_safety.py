"""检查 PMX 角色筛选、腿部副本归并和脚趾附件的实际导出结果。"""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mmd2max import export_obj, semantic
from mmd2max.pmx import Bone, Header, PMXModel, RigidBody, Vertex


def bone(name, parent=-1, y=0., *, z=0., en="", flags=0x1A, grant=-1):
    return Bone(name, en, (0., y, z), parent, 0, flags | (0x0100 if grant >= 0 else 0),
                inherit_parent_index=grant, inherit_weight=1.0 if grant >= 0 else 0.)


def rig(bones, rows, *, rigid=-1):
    vertices = [Vertex((i % 2, i // 2, 0), (0, 0, 1), (0, 0), row)
                for i, row in enumerate(rows)]
    faces = [(0, i - 1, i) for i in range(2, len(vertices))]
    material = SimpleNamespace(name="cloth", name_en="", index_count=len(faces) * 3)
    model = PMXModel("test", "", Header(2., "utf-8", 0, 1, 1, 1, 1, 1, 1),
                     vertices, faces, [], [material], bones)
    if rigid >= 0:
        model.rigid_bodies.append(RigidBody("rb", "", rigid, 0, 0, 0, (1, 1, 1),
                                            (0, 0, 0), (0, 0, 0), 1, 0, 0, 0, 0, 0))
    return model


def build(model):
    return export_obj.build_plan(Path("test.pmx"), scale=1., model=model, enhance_skin=False)


def leg(delta=0.):
    return [bone("腰", y=10), bone("左足", 0, 9), bone("左ひざ", 1, 5), bone("左足首", 2, 1),
            bone("左足D", 0, 9 + delta, grant=1), bone("左ひざD", 4, 5 + delta, grant=2),
            bone("左足首D", 5, 1 + delta, grant=3)]


def original_weights(plan):
    return [{plan.kept[i]: w for i, w in row} for row in plan.deform]


class RoleSafetyTests(unittest.TestCase):
    def test_mapped_upper_arm_survives_ctrl_label_even_when_unweighted(self):
        bones = [bone("左肩", y=9), bone("arm_Ctrl", 0, 8, en="左腕"),
                 bone("左腕捩", 1, 7), bone("左ひじ", 2, 5)]
        model = rig(bones, [[(2, 1.)]] * 3)
        plan = build(model)
        self.assertEqual(plan.biped_mapping[1], "Bip001 L UpperArm")
        self.assertEqual(semantic.classify_bone_roles(model)[1], "skeleton")
        self.assertEqual(plan.parents[plan.old_to_new[2]], plan.old_to_new[1])
        self.assertEqual(plan.parents[plan.old_to_new[3]], plan.old_to_new[1])
        self.assertEqual(original_weights(plan), [{2: 1.}] * 3)

    def test_ik_never_claims_a_biped_target_or_a_twist(self):
        for name, flags in (("左腕", 0x3A), ("ArmIK_L", 0x1A), ("左腕ＩＫ", 0x1A)):
            with self.subTest(name=name):
                model = rig([bone("左肩", y=9), bone(name, 0, 8, en="左腕", flags=flags),
                             bone("左腕捩", 1, 7), bone("左ひじ", 2, 5)], [[(1, .5), (2, .5)]] * 3)
                kept, _, missing, _ = semantic.humanoid_kept_indices(model)
                self.assertNotIn(1, kept)
                self.assertIn("ARM_UPPER_L", missing)
                plan = build(model)
                self.assertNotIn(1, plan.biped_mapping)
                self.assertNotIn(1, plan.kept)
                self.assertFalse(plan.twists)

    def test_explicit_non_skeleton_roles_override_weight_and_alias(self):
        model = rig([bone("arm_Ctrl", en="左腕")], [[(0, 1.)]] * 3)
        for role in ("control", "morph"):
            cfg = {"ARM_UPPER_L": {"ja": "左腕", "cat": "required", "role": role}}
            with self.subTest(role=role), patch.object(semantic, "_config_bones", return_value=cfg):
                self.assertFalse(semantic.biped_targets(model)[0])
                self.assertFalse(semantic.humanoid_kept_indices(model)[0])
                self.assertEqual(semantic.classify_bone_roles(model), {0: role})

    def test_weighted_physics_name_keeps_mesh_and_rigid_body(self):
        for label in ("前髪物理A", "袖剛体", "刚体B", "腕飾り_Ctrl"):
            with self.subTest(label=label):
                model = rig([bone("頭", y=10), bone(label, 0, 8)], [[(1, 1.)]] * 3, rigid=1)
                plan = build(model)
                self.assertEqual(original_weights(plan), [{1: 1.}] * 3)
                self.assertEqual(plan.physics_lines[-1].split("\t")[-1], label)

    def test_zero_and_roundoff_weights_do_not_restore_controls(self):
        controls = ["髪物理A", "剛体", "Ctrl", "ダミー物理", " 肩Ｐ ", "全ての親", "左足ＩＫ"]
        bones = [bone(label) for label in controls] + [bone("両目 "), bone("表情_まぶた")]
        rows = [[(0, 0.), (1, 1e-9), (2, -1e-9)]] + [[(i, 1.)] for i in range(3, len(bones))]
        self.assertEqual(list(semantic.classify_bone_roles(rig(bones, rows)).values()),
                         ["control"] * len(controls) + ["morph", "morph"])

    def test_only_unused_vertex_has_a_control_weight(self):
        model = rig([bone("頭", y=10), bone("前髪物理A", 0, 8)], [[(0, 1.)]] * 3)
        model.vertices.append(Vertex((0, 0, 0), (0, 0, 1), (0, 0), [(1, 1.)]))
        self.assertEqual(semantic.classify_bone_roles(model)[1], "control")
        self.assertEqual(build(model).kept, [0])


class TwinSafetyTests(unittest.TestCase):
    def test_full_grant_and_tiny_drift_preserve_leg_weights_and_shoe_parent(self):
        rows = [[(4, 1.)], [(5, 1.)], [(6, .5), (7, .5)], [(8, 1.)]]
        for delta in (0., .0011):
            with self.subTest(delta=delta):
                bones = leg(delta) + [bone("左足先ＥＸ", 6), bone("ShoeLace", 6, .75)]
                bones[1].name = "　左足 "
                bones[4].name = "左足Ｄ　"
                model = rig(bones, rows, rigid=6)
                plan = build(model)
                self.assertEqual(original_weights(plan), [{1: 1.}, {2: 1.}, {3: 1.}, {8: 1.}])
                self.assertEqual(plan.parents[plan.old_to_new[8]], plan.old_to_new[3])
                self.assertEqual(plan.physics_lines[-1].split("\t")[-1], "Bip001 L Foot")

    def test_new_tolerance_requires_evidence_and_is_limited_by_limb_length(self):
        for attr, value in (("flags", 0x1A), ("flags", 0x13A), ("inherit_weight", .9),
                            ("inherit_parent_index", 3), ("parent_index", 0),
                            ("position", (0, 5.005, 0))):
            with self.subTest(attr=attr):
                model = rig(leg(.0011), [])
                setattr(model.bones[5], attr, value)
                mapping = semantic.biped_targets(model)[0]
                self.assertNotIn(5, semantic.deform_twin_plan(model, mapping)[0])

    def test_redirects_cannot_create_a_cycle_even_when_the_source_is_acyclic(self):
        model = rig([bone("腰", y=10), bone("左足D", 0, 9), bone("左ひざD", 0, 5),
                     bone("左足", 2, 9), bone("左ひざ", 1, 5)], [[(1, .5), (2, .5)]] * 3)
        plan = build(model)
        for i in range(len(plan.kept)):
            seen = set()
            while i >= 0:
                self.assertNotIn(i, seen)
                seen.add(i)
                i = plan.parents[i]

    def test_distant_parent_with_same_name_does_not_prove_parallel_chain(self):
        model = rig(leg(.0011), [])
        model.bones[4].position = (0, 11, 0)
        mapping = semantic.biped_targets(model)[0]
        self.assertNotIn(5, semantic.deform_twin_plan(model, mapping)[0])

    def test_ambiguous_or_missing_reference_does_not_use_nearest_guess(self):
        model = rig(leg() + [bone("左足", 0, 9)], [])
        mapping = {1: "Bip001 L Thigh", 7: "Bip001 L Thigh"}
        self.assertEqual(semantic.deform_twin_plan(model, mapping), ({}, set()))
        model = rig(leg(.0011), [])
        self.assertEqual(semantic.deform_twin_plan(model, {1: "Bip001 L Thigh"}), ({}, set()))


class ToeSafetyTests(unittest.TestCase):
    def test_exact_marker_preserves_real_toe_and_independent_attachment(self):
        model = rig(leg() + [bone("左足先EX", 6, z=-2), bone("左つま先", 7, -.5, z=-3),
                             bone("靴リボン", 7, .5), bone("空き末端", 7, -.6),
                             bone("靴リボン先", 9, .1)],
                    [[(8, 1.)], [(9, 1.)], [(7, 1.)]], rigid=9)
        self.assertEqual(semantic.dropped_toe_ex_indices(model), {7, 10})
        plan = build(model)
        self.assertEqual(plan.biped_mapping[8], "Bip001 L Toe0")
        self.assertEqual(plan.parents[plan.old_to_new[8]], plan.old_to_new[3])
        self.assertEqual(plan.parents[plan.old_to_new[11]], plan.old_to_new[9])
        self.assertEqual(original_weights(plan), [{8: 1.}, {9: 1.}, {3: 1.}])
        self.assertEqual(plan.physics_lines[-1].split("\t")[-1], "靴リボン")

    def test_rigid_only_child_keeps_unweighted_pivot(self):
        model = rig(leg() + [bone("つま先ＥＸ_L", 6), bone("靴紐根", 7), bone("結び目", 8)],
                    [[(7, 1.)]] * 3, rigid=9)
        self.assertEqual(semantic.dropped_toe_ex_indices(model), {7})
        plan = build(model)
        self.assertEqual(plan.parents[plan.old_to_new[9]], plan.old_to_new[8])
        self.assertEqual(plan.physics_lines[-1].split("\t")[-1], "結び目")

    def test_substring_and_marker_with_confirmed_biped_target_survive(self):
        model = rig(leg() + [bone("左足先EXTRA_Ribbon", 6), bone("左足先EX", 6, z=-2, en="左つま先")],
                    [[(7, 1.)], [(8, 1.)], [(6, 1.)]])
        self.assertFalse(semantic.dropped_toe_ex_indices(model))
        self.assertEqual(original_weights(build(model)), [{7: 1.}, {8: 1.}, {3: 1.}])


if __name__ == "__main__":
    unittest.main()
