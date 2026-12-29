"""不同源名命中同一关节时，检查导出的节点、蒙皮和驱动是否仍然一致。"""
import unittest
from unittest.mock import patch

from mmd2max import export_obj, semantic
from mmd2max.pmx import PMXError

if __package__:
    from .test_semantic_safety import bone, build, original_weights, rig
else:
    from test_semantic_safety import bone, build, original_weights, rig


class BoneCollisionTests(unittest.TestCase):
    def test_exact_upper_arm_wins_in_either_order_and_twist_still_drives(self):
        for main, other in ((0, 1), (1, 0)):
            with self.subTest(main=main):
                bones = [None, None, bone("左腕捩", main, 6), bone("左ひじ", 2, 5)]
                bones[main] = bone("左腕", y=8)
                bones[other] = bone("左腕　", main, 7)
                rows = [[(main, 1.)], [(other, 1.)], [(2, .75), (main, .25)]]
                plan = build(rig(bones, rows, rigid=other))
                self.assertEqual(plan.biped_mapping,
                                 {main: "Bip001 L UpperArm", 3: "Bip001 L Forearm"})
                self.assertEqual(plan.biped_conflicts, ["左腕"])
                self.assertEqual(plan.twists[2].start, main)
                self.assertEqual(plan.parents[plan.old_to_new[other]], plan.old_to_new[main])
                self.assertEqual(original_weights(plan), [dict(row) for row in rows])
                self.assertEqual(plan.physics_lines[-1].split("\t")[-1], "左腕　")
                targets = [line.split("\t")[1] for line in plan.biped_map_lines[1:]]
                self.assertEqual(len(targets), len(set(targets)))
                self.assertEqual(plan.skin_count, 3)

    def test_exact_alias_precedes_folded_name_and_translation(self):
        cfg = {"ARM_UPPER_L": {"ja": "左腕", "aliases": ["UpperArm.L"], "cat": "required"}}
        # 同语义的两个非胜者都需要独立蒙皮，不能因主名带 Dummy 被当成空控制器。
        bones = [bone("UPPERARM_l", 2, 7), bone("Dummy", 2, 6, en="左腕"),
                 bone("UpperArm.L", y=8)]
        rows = [[(i, 1.)] for i in range(3)]
        model = rig(bones, rows)
        with patch.object(semantic, "load_config_definitions", return_value=cfg):
            plan = build(model)
            self.assertEqual(plan.biped_mapping, {2: "Bip001 L UpperArm"})
            self.assertEqual(original_weights(plan), [dict(row) for row in rows])
            # 纯人形模式不支持附件，仍然必须明确报告冲突。
            with self.assertRaisesRegex(PMXError, "语义冲突"):
                export_obj._humanoid_skeleton(model, 1., plan.biped_mapping)

    def test_equal_rank_keeps_first_and_ignores_an_ik_competitor(self):
        model = rig([bone("左腕", y=8, flags=0x3A), bone(" 左腕", y=7), bone("左_腕", 1, 6)],
                    [[(1, 1.)], [(2, 1.)], [(1, .5), (2, .5)]])
        plan = build(model)
        self.assertEqual(plan.biped_mapping, {1: "Bip001 L UpperArm"})
        self.assertEqual(plan.kept, [1, 2])
        self.assertEqual(original_weights(plan), [{1: 1.}, {2: 1.}, {1: .5, 2: .5}])

    def test_duplicate_center_name_does_not_claim_or_delete_real_pelvis(self):
        model = rig([bone(" 腰", 1, 9), bone("腰", y=8), bone("上半身", 1, 9)],
                    [[(i, 1.)] for i in range(3)])
        plan = build(model)
        self.assertEqual(plan.biped_mapping, {1: "Bip001 Pelvis", 2: "Bip001 Spine"})
        self.assertEqual(plan.kept, [0, 1, 2])

    def test_non_winner_is_not_reinterpreted_as_a_twist(self):
        model = rig([bone("左腕", y=8), bone("armTwist_L", 0, 7, en="左腕"),
                     bone("左ひじ", 0, 5)], [[(1, 1.)]] * 3)
        plan = build(model)
        self.assertFalse(plan.twists)
        self.assertEqual(original_weights(plan), [{1: 1.}] * 3)

    def test_twist_role_override_cannot_be_bypassed_by_spelling(self):
        for role in ("control", "morph"):
            cfg = {**semantic.DEFINITIONS, "ARM_TWIST_L": {
                "ja": "左腕捩", "aliases": ["armtwist_L"], "cat": "extended", "role": role}}
            for label, en in (("左腕捩 ", ""), ("ArmTwist.Ｌ", ""),
                              ("armTwist", " 左_腕捩")):
                with self.subTest(role=role, label=label), patch.object(
                        semantic, "load_config_definitions", return_value=cfg):
                    model = rig([bone("左腕", y=8), bone(label, 0, 7, en=en),
                                 bone("左ひじ", 1, 5)], [[(1, 1.)]] * 3)
                    plan = build(model)
                    self.assertEqual(plan.roles[1], role)
                    self.assertFalse(plan.twists)
                    self.assertNotIn(1, plan.kept)
                    self.assertEqual(original_weights(plan), [{0: 1.}] * 3)

    def test_custom_twist_alias_can_still_use_normalization(self):
        cfg = {**semantic.DEFINITIONS, "ARM_TWIST_L": {
            "ja": "左腕捩", "aliases": ["Roll A"], "cat": "extended", "role": "skeleton"}}
        model = rig([bone("左腕", y=8), bone("Ｒｏｌｌ_Ａ", 0, 7),
                     bone("左ひじ", 1, 5)], [[(1, 1.)]] * 3)
        with patch.object(semantic, "load_config_definitions", return_value=cfg):
            plan = build(model)
        self.assertEqual(plan.twists[1].start, 0)
        self.assertEqual(original_weights(plan), [{1: 1.}] * 3)


class SideMatchingTests(unittest.TestCase):
    def test_normalized_or_translated_feet_correct_an_identical_mirror(self):
        names = ("センター", "左足首", "左つま先", "右足首", "右つま先")
        for variant in ("exact", "folded", "translated", "configured"):
            with self.subTest(variant=variant):
                cfg = {sid: dict(entry) for sid, entry in semantic.DEFINITIONS.items()}
                bones = []
                for index, label in enumerate(names):
                    alternate = ""
                    if variant == "folded":
                        label = "　" + label + " "
                    if variant == "translated":
                        label, alternate = "joint_" + str(index), " " + label + " "
                    if variant == "configured":
                        sid = ("CENTER", "FOOT_L", "TOE_L", "FOOT_R", "TOE_R")[index]
                        cfg[sid]["aliases"] = ["Joint " + str(index)]
                        label = "JOINT_" + str(index)
                    b = bone(label, en=alternate)
                    b.position = ((0, -5, -5, 5, 5)[index], 1, -3 if index in (2, 4) else 0)
                    bones.append(b)
                model = rig(bones, [])
                with patch.object(semantic, "load_config_definitions", return_value=cfg):
                    self.assertEqual(semantic.measure_forward(model), (0., -1.))
                    mapping = semantic.biped_targets(model)[0]
                self.assertEqual(mapping[1], "Bip001 R Foot")
                self.assertEqual(mapping[4], "Bip001 L Toe0")

    def test_translated_center_wins_over_one_sided_mesh_and_eyes_outrank_feet(self):
        bones = [bone("root.ctrl", en=" ｾﾝﾀｰ "), bone("左足首"), bone("左つま先"),
                 bone("左腕"), bone(" 左目 "), bone("視線", en="左_目先")]
        bones[1].position, bones[2].position = (5, 1, 0), (5, 1, 3)
        bones[3].position = (80, 12, 0)
        bones[4].position, bones[5].position = (1, 14, 0), (1, 14, -2)
        model = rig(bones, [])
        self.assertEqual(semantic.measure_forward(model), (0., -1.))
        self.assertEqual(semantic.biped_targets(model)[0][1], "Bip001 L Foot")

    def test_folded_decoy_and_ik_do_not_override_the_real_toe_direction(self):
        model = rig([bone("左足首"), bone("左_つま先", z=1), bone("左つま先", z=-1),
                     bone("右目"), bone("右目先", z=1, flags=0x3A)], [])
        self.assertEqual(semantic.measure_forward(model), (0., -1.))


if __name__ == "__main__":
    unittest.main()
