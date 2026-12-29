"""膝辅助骨的识别、继承方向与导出索引。只用内存中的 PMX 数据。"""
import csv
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest

from mmd2max import export_obj
from mmd2max.knee_driver import KneeDriver, append_knee_columns, knee_drivers
from mmd2max.pmx import Bone, Header, PMXModel, Vertex


def joint(name, x, y, parent=-1):
    return Bone(name, "", (x, y, 0.), parent, layer=0, flags=0)


def helper(name, x, parent, source, fraction):
    return Bone(name, "", (x, 10., 0.), parent, layer=0, flags=0x0100,
                inherit_parent_index=source, inherit_weight=fraction,
                tail_offset=(0., 0., -.75))


class KneeDriverTests(unittest.TestCase):
    def setUp(self):
        self.bones = [
            joint("全ての親", 0., 0.),                         # 0，过滤
            joint("左足", 1., 30., 0),                         # 1
            joint("左足D", 1., 30., 0),                        # 2，重定向到 1
            joint("左ひざ", 1., 10., 1),                       # 3
            joint("左ひざD", 1., 10., 2),                      # 4，重定向到 3
            joint("左足首", 1., 0., 3),                        # 5
            helper("左ひざ補助", 1., 1, 3, .25),              # 6
            joint("右足", -1., 30., 0),                        # 7
            joint("右ひざ", -1., 10., 7),                      # 8
            joint("右足首", -1., 0., 8),                       # 9
            helper("右膝辅助", -1., 7, 8, .75),                # 10
        ]
        self.model = SimpleNamespace(bones=self.bones)
        self.mapping = {1: "Bip001 L Thigh", 3: "Bip001 L Calf", 5: "Bip001 L Foot",
                        7: "Bip001 R Thigh", 8: "Bip001 R Calf", 9: "Bip001 R Foot"}
        self.new = {old: i for i, old in enumerate((1, 3, 5, 6, 7, 8, 9, 10))}
        self.left = KneeDriver(0, 1, 2, .25)
        self.right = KneeDriver(4, 5, 6, .75)

    def resolve(self, redirects=None):
        return knee_drivers(self.model, self.mapping, self.new, redirects or {})

    def test_all_four_indices_are_export_indices_on_both_sides(self):
        self.assertEqual(self.resolve(), {3: self.left, 7: self.right})
        # 合法的索引 0 也可以是驱动目标和辅助骨自身。
        self.new[1], self.new[3] = self.new[3], self.new[1]
        self.new[6], self.new[5] = self.new[5], self.new[6]
        self.assertEqual(self.resolve(), {2: KneeDriver(1, 0, 3, .25), 7: self.right})
        self.new[3], self.new[6] = self.new[6], self.new[3]
        self.assertEqual(self.resolve(), {0: KneeDriver(1, 2, 3, .25), 7: self.right})

    def test_redirects_both_parent_and_rotation_source_before_compaction(self):
        bone = self.bones[6]
        bone.parent_index, bone.inherit_parent_index = 2, 4
        for redirects in ({}, {2: 1}, {4: 3}, {2: 1, 4: 8}):
            with self.subTest(redirects=redirects):
                self.assertEqual(self.resolve(redirects), {7: self.right})
        self.assertEqual(self.resolve({2: 1, 4: 3}), {3: self.left, 7: self.right})
        self.assertEqual((bone.parent_index, bone.inherit_parent_index), (2, 4))

    def test_only_thigh_parent_and_same_side_calf_source_are_valid(self):
        for parent, source in ((3, 1), (3, 3), (1, 1), (1, 5), (1, 8), (7, 3),
                               (-1, 3), (1, -1), (1, 6)):
            with self.subTest(parent=parent, source=source):
                self.bones[6].parent_index = parent
                self.bones[6].inherit_parent_index = source
                self.assertEqual(self.resolve(), {7: self.right})

    def test_name_matching_accepts_full_names_and_english_aliases(self):
        for ja, en in (("左ヒザ補正２", ""), ("左膝盖辅助", ""), ("膝蓋修正L", ""),
                       ("補助", "Left_Knee.Helper-02"), ("", "ＫＮＥＥ ＣＯＲＲＥＣＴＩＶＥ．Ｌ"),
                       ("", "knee_assist.003")):
            with self.subTest(ja=ja, en=en):
                self.bones[6].name, self.bones[6].name_en = ja, en
                self.assertEqual(self.resolve()[3], self.left)

    def test_partial_matches_and_nonhelpers_are_excluded(self):
        for name in ("左ひざ", "左ひざ補助IK", "护膝", "左膝辅助扣", "knee_pad",
                     "Metal Knee Helper", "kneehelper_extra", ""):
            with self.subTest(name=name):
                self.bones[6].name = name
                self.assertEqual(self.resolve(), {7: self.right})

    def test_rotation_grant_must_not_be_ik_local_translation_or_external(self):
        for flags in (0, 0x0200, 0x0120, 0x0180, 0x0300, 0x2100):
            with self.subTest(flags=hex(flags)):
                self.bones[6].flags = flags
                self.assertEqual(self.resolve(), {7: self.right})
        self.bones[6].flags = 0x011A  # 旋转付与和普通显示、编辑标记可并存。
        self.assertEqual(self.resolve()[3], self.left)

    def test_non_half_fractions_preserved_and_out_of_range_rejected(self):
        for fraction in (.01, .3333333432674408, .5, .625, .99):
            self.bones[6].inherit_weight = fraction
            self.assertEqual(self.resolve()[3].fraction, fraction)
        for fraction in (-.1, 0., 1., 1.1, float("nan"), float("inf"), -float("inf")):
            with self.subTest(fraction=fraction):
                self.bones[6].inherit_weight = fraction
                self.assertEqual(self.resolve(), {7: self.right})

    def test_pivot_tolerance_uses_shorter_leg_segment_in_three_dimensions(self):
        # 大腿长 20，小腿长 10。边界距离为 0.5，沿任意轴都应一致。
        for offset in ((.5, 0., 0.), (0., -.5, 0.), (0., 0., .5),
                       (0., 0., -.501), (.4, 0., .4)):
            with self.subTest(offset=offset):
                x, y, z = offset
                self.bones[6].position = (1.+x, 10.+y, z)
                self.assertEqual(3 in self.resolve(), x*x+y*y+z*z <= .25)
        # 反过来，大腿比小腿短时以大腿长度为准。
        self.bones[1].position = (1., 14., 0.)
        self.bones[6].position = (1., 10., .25)
        self.assertEqual(self.resolve(), {7: self.right})
        for endpoint in (1, 5):
            before = self.bones[endpoint].position
            self.bones[6].position = self.bones[endpoint].position = self.bones[3].position
            self.assertEqual(self.resolve(), {7: self.right})
            self.bones[endpoint].position = before

    def test_ambiguous_or_missing_targets_only_disable_affected_side(self):
        for old in (1, 3, 5):
            with self.subTest(old=old):
                self.mapping[2] = self.mapping[old]
                self.assertEqual(self.resolve()[3], self.left)  # 已移除的副本不构成歧义。
                self.new[2] = 8
                self.assertEqual(self.resolve(), {7: self.right})
                del self.new[2], self.mapping[2]
                target = self.mapping.pop(old)
                self.assertEqual(self.resolve(), {7: self.right})
                self.mapping[old] = target
        self.mapping.clear()
        self.assertEqual(self.resolve(), {})

    def test_filtered_or_biped_mapped_helper_is_not_driven(self):
        self.mapping[6] = "Bip001 L Toe0"
        self.assertEqual(self.resolve(), {7: self.right})
        del self.mapping[6], self.new[6]
        self.assertEqual(self.resolve(), {7: self.right})

    def test_optional_columns_keep_existing_data_and_preserve_float32(self):
        rows = ["idx\tbone_name\ttwist_target", "0\thelper\t-1", "1\tother\t0"]
        before = rows.copy()
        append_knee_columns(rows, {})
        self.assertEqual(rows, before)
        ratio = .3333333432674408
        append_knee_columns(rows, {0: KneeDriver(2, 1, 3, ratio)})
        self.assertEqual(rows[0], before[0]+"\tknee_target\tknee_fraction")
        self.assertEqual(rows[2], before[2]+"\t-1\t0")
        prefix, target, fraction = rows[1].rsplit("\t", 2)
        self.assertEqual((prefix, target), (before[1], "1"))
        self.assertEqual(struct.pack("<f", float(fraction)), struct.pack("<f", ratio))

    def test_build_plan_preserves_direction_weights_and_non_half_grant(self):
        bones = [self.bones[i] for i in (0, 1, 3, 5, 6)]
        bones[3].parent_index = 2
        bones[4].inherit_parent_index = 2
        bones[4].inherit_weight = .625
        vertices = [Vertex(p, (0, 0, 1), (0, 0), row) for p, row in (
            ((1., 10., .2), [(4, .4), (1, .6)]), ((1., 9., 0.), [(2, 1.)]),
            ((1.5, 0., 0.), [(3, 1.)]))]
        mat = SimpleNamespace(name="肌", name_en="", index_count=3, diffuse=(1.,)*4)
        model = PMXModel("leg", "", Header(2., 1, 0, 1, 1, 1, 1, 1, 1), vertices,
                         [(0, 1, 2)], [], [mat], bones)
        plan = export_obj.build_plan(Path("leg.pmx"), 2., model=model)
        self.assertEqual(plan.kept, [1, 2, 3, 4])
        self.assertEqual(plan.knee_drivers, {3: KneeDriver(0, 1, 2, .625)})
        self.assertEqual(plan.parents[3], 0)
        self.assertEqual(plan.heads[3], plan.heads[1])
        self.assertEqual(plan.tails[3], (2., -1.5, 20.))
        self.assertEqual(dict(plan.deform[0]), {0: .6, 3: .4})
        rows = list(csv.DictReader(plan.bones_lines, delimiter="\t"))
        self.assertEqual((rows[3]["parent"], rows[3]["knee_target"], rows[3]["knee_fraction"]),
                         ("0", "1", "0.625"))


if __name__ == "__main__":
    unittest.main()
