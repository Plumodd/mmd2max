"""手臂捩骨的纯 Python 回归用例，无需真实模型或 3ds Max。"""
from __future__ import annotations

import csv
import math
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mmd2max import export_obj, semantic
from mmd2max.pmx import Bone, Header, PMXModel, Vertex
from mmd2max.twist import append_twist_columns, apply_twist_geometry, twist_plan


def bone(name, x, parent=-1, *, grant=-1, ratio=0.0, flags=0, name_en=""):
    return Bone(name, name_en, (x, 0.0, 0.0), parent, layer=0,
                flags=flags | (0x0100 if grant >= 0 else 0),
                tail_offset=(0.0, 0.0, 0.0), inherit_parent_index=grant,
                inherit_weight=ratio)


class TwistTests(unittest.TestCase):
    def setUp(self):
        self.bones = [
            bone("全ての親", 0),                     # 0，过滤后 PMX 和导出序号不同
            bone("右腕", 0, 0),                     # 1
            bone("右腕捩", -6, 1),                  # 2
            bone("右腕捩１", -3, 1, grant=2, ratio=0.25),
            bone("右腕捩2", -5.8, 1, grant=2, ratio=0.5),
            bone("右ひじ", -10, 2),                 # 5，原模型以主捩为父
            bone("右手捩", -16, 5),                 # 6
            bone("右手捩3", -17, 5, grant=6, ratio=0.75),
            bone("右手首", -20, 6),                 # 8
        ]
        self.bones[2].fixed_axis = (-1.0, 0.0, 0.0)
        self.model = SimpleNamespace(bones=self.bones)
        self.mapping = {1: "Bip001 R UpperArm", 5: "Bip001 R Forearm", 8: "Bip001 R Hand"}

    def plan(self, *weighted):
        return twist_plan(self.model, self.mapping, [[(i, 1.0)] for i in weighted])

    def test_weighted_followers_keep_unweighted_drivers_only(self):
        twists = twist_plan(self.model, self.mapping, [[(3, 0.5), (7, 0.5), (4, 0.0)]])
        self.assertEqual({i: t.fraction for i, t in twists.items()},
                         {2: 1.0, 3: 0.25, 6: 1.0, 7: 0.75})
        self.assertEqual((twists[3].start, twists[3].end), (1, 5))
        self.assertEqual((twists[7].start, twists[7].end), (5, 8))
        self.assertFalse(self.plan(1, 5, 8))

    def test_build_plan_uses_referenced_vertices_and_keeps_required_guides(self):
        weights = [[(3, .5), (1, .5)], [(7, .9), (8, .1)], [(5, 1.)], [(4, 1.)]]
        vertices = [Vertex((-i, i % 2, 0), (0, 0, 1), (0, 0), row)
                    for i, row in enumerate(weights)]
        model = PMXModel("arm", "", Header(2., 1, 0, 1, 1, 1, 1, 1, 1), vertices, [(0, 1, 2)],
                         [], [SimpleNamespace(name="cloth", name_en="", index_count=3)], self.bones)
        plan = export_obj.build_plan(Path("arm.pmx"), 1., keep_guides=False, model=model)
        # 第四个顶点没被面引用。其独有的 4 号副捩应丢弃，2 和 6 虽无直接权重却是驱动源。
        self.assertEqual(plan.kept, [1, 2, 3, 5, 6, 7, 8])
        rows = list(csv.DictReader(plan.bones_lines, delimiter="\t"))
        self.assertEqual({plan.kept[i] for i, r in enumerate(rows) if int(r["twist_target"]) >= 0},
                         {2, 3, 6, 7})
        self.assertEqual([{plan.kept[b]: w for b, w in row} for row in plan.deform],
                         [dict(row) for row in weights[:3]])

    def test_skin_keeps_mixed_links_and_biped_keeps_its_chain(self):
        deform = [[(1, 0.15), (3, 0.85)], [(4, 0.6), (2, 0.4)], [(7, 0.35), (8, 0.65)]]
        twists = twist_plan(self.model, self.mapping, deform)
        roles = semantic.classify_bone_roles(self.model)
        roles.update(dict.fromkeys(twists, "skeleton"))
        kept, new, parents, heads, tails = export_obj._useful_skeleton(
            self.model, 2.0, roles, self.mapping)
        self.assertEqual(kept, list(range(1, 9)))
        original_heads = heads[:]
        max_parents = [new[5]] * len(kept)
        apply_twist_geometry(twists, new, parents, heads, tails, max_parents)
        self.assertEqual(original_heads, heads)
        self.assertEqual(parents[new[5]], new[1])
        self.assertEqual(parents[new[8]], new[5])
        self.assertEqual(tails[new[1]], heads[new[5]])
        self.assertEqual(tails[new[5]], heads[new[8]])
        for old, twist in twists.items():
            row = new[old]
            self.assertEqual(parents[row], new[twist.start])
            self.assertEqual(max_parents[row], -1)
            self.assertLess(tails[row][0], heads[row][0])
            self.assertEqual(tails[row][1:], heads[row][1:])
        self.assertLess(math.dist(heads[new[4]], tails[new[4]]),
                        math.dist(heads[new[4]], heads[new[2]]))
        remapped = export_obj._remap_humanoid(deform, [], self.model, set(kept), new, heads, 2)
        self.assertEqual(remapped, [[(new[b], w) for b, w in row] for row in deform])
        names = [self.bones[i].name for i in kept]
        lines = export_obj._bone_rows(names, kept, parents, heads, tails, [1] * len(kept),
                                      roles, self.mapping, max_parents)
        append_twist_columns(lines, twists, new)
        rows = list(csv.DictReader(lines, delimiter="\t"))
        for old in twists:
            row = rows[new[old]]
            self.assertEqual(row["biped_target"], "")
            self.assertEqual(int(row["twist_target"]), new[twists[old].end])
            self.assertEqual(float(row["twist_fraction"]), twists[old].fraction)
        for old, expected in self.mapping.items():
            row = rows[new[old]]
            self.assertEqual(row["biped_target"], expected)
            self.assertEqual((int(row["twist_target"]), float(row["twist_fraction"])), (-1, 0))

    def test_nested_grant_and_parent_are_flattened(self):
        self.bones[4].inherit_parent_index = 3
        self.bones[4].parent_index = 2
        twists = self.plan(4)
        self.assertEqual(set(twists), {2, 3, 4})
        self.assertEqual(twists[4].fraction, 0.125)
        self.assertEqual(twists[4].start, 1)

    def test_invalid_grants_cannot_drive_the_wrong_segment(self):
        self.bones[3].inherit_parent_index = 6
        self.assertFalse(self.plan(3))
        self.bones[3].inherit_parent_index = 4
        self.bones[4].inherit_parent_index = 3
        self.assertFalse(self.plan(3, 4))
        self.bones[3].inherit_parent_index = 2
        for ratio in (0.0, -0.2, 2.0, float("nan")):
            self.bones[3].inherit_weight = ratio
            self.assertFalse(self.plan(3))

    def test_no_drive_for_ik_foreign_accessories_or_explicit_control_role(self):
        self.bones[3].flags |= 0x0020
        self.bones.extend([bone("肩捩", -2, 1), bone("右腕捩ダミー", -2, 1),
                           bone("右手捩2", -2, 1), bone("右腕捩6", -30, 1),
                           bone("右腕捩4", -7, 1, flags=0x0200)])
        self.assertFalse(self.plan(3, 9, 10, 11, 12, 13))
        override = {"ARM_TWIST_R": {"ja": "右腕捩", "cls": "twist", "role": "control"}}
        with patch.object(semantic, "load_config_definitions", return_value=override):
            self.assertFalse(self.plan(2, 4))

    def test_custom_alias_and_early_parent_repair(self):
        self.bones[2].name = "custom_02"
        override = {"ARM_TWIST_R": {"ja": "右腕捩", "aliases": ["custom_02"]}}
        with patch.object(semantic, "load_config_definitions", return_value=override):
            twists = self.plan(3)
        self.assertEqual(set(twists), {2, 3})
        new = {i: i for i in range(len(self.bones))}
        heads = [b.position for b in self.bones]
        parents = [b.parent_index for b in self.bones]
        apply_twist_geometry(twists, new, parents, heads, heads[:])
        self.assertEqual(parents[5], 1)

    def test_no_drive_on_ambiguous_or_degenerate_segment(self):
        self.mapping[0] = "Bip001 R Forearm"
        self.assertFalse(self.plan(2, 3, 6, 7))
        del self.mapping[0]
        self.bones[5].position = self.bones[1].position
        self.assertFalse(self.plan(2, 3))
        del self.mapping[8]
        self.assertFalse(self.plan(6, 7))

    def test_aliases_numbered_without_grant_and_mirrored_semantics(self):
        self.bones[2] = bone("custom", -6, 1, name_en="arm twist_R")
        self.bones[3] = bone("右腕捩１", -3, 1)
        self.bones[6] = bone("前臂扭转", -16, 5)
        self.bones[7] = bone("custom1", -17, 5, name_en="wrist_twist_3_R")
        self.mapping = {k: v.replace(" R ", " L ") for k, v in self.mapping.items()}
        twists = self.plan(2, 3, 6, 7)
        self.assertEqual({i: t.fraction for i, t in twists.items()},
                         {2: 1.0, 3: 0.3, 6: 1.0, 7: 0.7})

    def test_no_twists_preserve_previous_format(self):
        lines = ["idx\tbone_name", "0\tA"]
        append_twist_columns(lines, {}, {0: 0})
        self.assertEqual(lines, ["idx\tbone_name", "0\tA"])


if __name__ == "__main__":
    unittest.main()
