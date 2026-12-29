"""骨架预览的拾取、标签和权重显示，不依赖 Tk 窗口或 Max。"""
from pathlib import Path
import unittest

from mmd2max.export_obj import Plan
from mmd2max.knee_driver import KneeDriver
from mmd2max.rig_inspect import hit_bones, inspect_bone, weight_color
from mmd2max.twist import Twist


def preview_plan():
    # PMX 序号和紧凑化的导出序号故意错开。导出骨 5 是捩骨，PMX 骨 5 是膝。
    kept = [0, 3, 5, 10, 15, 17, 23, 31, 37]
    return Plan(
        source=Path("preview.pmx"), model=None, scale=2.5, min_weight=0.,
        humanoid_only=False, filter_useless=True, accessory_parent="nearest",
        kept=kept, old_to_new={old: i for i, old in enumerate(kept)},
        bone_names=["センター", "左足", "左ひざ", "Bip001 L Foot", "左膝補助",
                    "左腕捩", "袖口", "袖先", "袖扣"],
        biped_mapping={0: "Bip001", 3: "Bip001 L Thigh", 5: "Bip001 L Calf",
                       10: "Bip001 L Foot"},
        knee_drivers={4: KneeDriver(thigh=1, calf=2, foot=3, fraction=.5)},
        twists={17: Twist(start=0, end=3, fraction=.75)},
        parents=[-1, 0, 1, 2, 2, 0, 1, 6, 6],
        max_parent_col=[-1, -1, -1, -1, 1, -1, 0, -1, -1],
        skin_flag=[0, 1, 1, 1, 1, 1, 0, 0, 1],
        heads=[(i-1., 2., 3.) for i in range(len(kept))],
        tails=[(i+2., 6., 15.) for i in range(len(kept))],
        positions=[(1., 2., 3.), (-1., 0., 4.)],
        deform=[[(2, .75), (4, .25)], [(5, 1.)]],
    )


class HitBones(unittest.TestCase):
    def test_finite_segments_include_end_caps_but_not_extensions(self):
        line = [(7, 0, 0, 3, 4)]
        for point in ((-3, -4), (6, 8)):
            with self.subTest(point=point):
                self.assertEqual(hit_bones(line, *point, radius=5), [7])
                self.assertEqual(hit_bones(line, *point, radius=4.99), [])
        self.assertEqual(hit_bones(line, 1.5, 2, radius=0), [7])
        self.assertEqual(hit_bones([], 0, 0), [])

    def test_overlaps_order_by_distance_then_midpoint_then_index(self):
        segments = [(12, 0, 0, 10, 0), (1, 5, 0, 15, 0), (3, 10, 0, 0, 0),
                    (9, 5, 1, 5, 1), (2, 0, 1, 10, 1)]
        for lines in (segments, reversed(segments)):
            self.assertEqual(hit_bones(lines, 5, 0, radius=1), [3, 12, 1, 2, 9])

    def test_end_on_projection_remains_selectable(self):
        point = [(4, 5, -2, 5, -2)]
        self.assertEqual(hit_bones(point, 5, -2, radius=0), [4])
        self.assertEqual(hit_bones(point, 12, -2), [4])
        self.assertEqual(hit_bones(point, 12.01, -2), [])


class InspectBone(unittest.TestCase):
    def setUp(self):
        self.plan = preview_plan()

    def test_knee_driver_uses_export_index_and_actual_parent(self):
        info = inspect_bone(self.plan, 4)
        self.assertEqual(info["kind"], "膝辅助骨 50%")
        self.assertEqual(info["name"], "左膝補助")
        self.assertEqual(info["parent"], "Bip001 L Thigh")
        self.assertEqual(info["points"], [((2.5, 7.5, 5.), .25)])
        self.assertEqual(info["count"], 1)
        # 没有蒙皮时也不应误标为普通的无权重末端。
        self.plan.skin_flag[4] = 0
        self.plan.knee_drivers[4] = KneeDriver(1, 2, 3, 1/3)
        info = inspect_bone(self.plan, 4)
        self.assertEqual(info["kind"], "膝辅助骨 33%")
        self.assertEqual((info["points"], info["count"]), ([], 0))

    def test_twist_uses_original_pmx_index(self):
        info = inspect_bone(self.plan, 5)
        self.assertEqual((info["kind"], info["name"]), ("自动扭转", "左腕捩"))
        self.assertEqual(info["points"], [((-2.5, 10., 0.), 1.)])

    def test_knee_name_alone_does_not_imply_rotation_driver(self):
        self.plan.knee_drivers.clear()
        self.plan.max_parent_col[4] = -1
        info = inspect_bone(self.plan, 4)
        self.assertEqual((info["kind"], info["parent"]), ("附属骨", "Bip001 L Calf"))

    def test_biped_labels_and_root(self):
        self.assertEqual(inspect_bone(self.plan, 0)["parent"], "根节点")
        info = inspect_bone(self.plan, 2)
        self.assertEqual(info["kind"], "Biped")
        self.assertEqual(info["name"], "左ひざ  →  Bip001 L Calf")
        self.assertEqual(info["parent"], "Bip001 L Thigh")
        self.assertEqual(inspect_bone(self.plan, 3)["name"], "Bip001 L Foot")

    def test_zero_parent_override_and_unweighted_terminal(self):
        parent = inspect_bone(self.plan, 6)
        self.assertEqual((parent["kind"], parent["parent"]), ("附属骨", "Bip001"))
        end = inspect_bone(self.plan, 7)
        self.assertEqual((end["kind"], end["parent"]), ("无权重末端", "袖口"))
        self.assertEqual(inspect_bone(self.plan, 8)["kind"], "附属骨")

    def test_head_tail_already_in_max_centimeters(self):
        info = inspect_bone(self.plan, 2)
        self.assertEqual(info["head"], (1., 2., 3.))
        self.assertEqual(info["tail"], (4., 6., 15.))
        self.assertEqual(info["length"], 13.)
        self.plan.tails[7] = self.plan.heads[7]
        self.assertEqual(inspect_bone(self.plan, 7)["length"], 0.)

    def test_count_matches_six_decimal_skin_links(self):
        self.plan.positions = [(i, 0., 0.) for i in range(5)]
        self.plan.deform = [[(4, w), (2, 1-w)] for w in (0., .00000049, .00000051, .1, .9)]
        info = inspect_bone(self.plan, 4)
        self.assertEqual(info["count"], 3)
        self.assertEqual([w for _, w in info["points"]], [.00000051, .1, .9])

    def test_decimation_keeps_full_count_and_weight_position_pairs(self):
        self.plan.positions = [(i, i+1, -i) for i in range(7)]
        self.plan.deform = [[(8, i/10), (6, 1-i/10)] for i in range(1, 8)]
        info = inspect_bone(self.plan, 8, limit=3)
        self.assertEqual(info["count"], 7)
        self.assertEqual(info["points"], [((0., 0., 2.5), .1), ((7.5, -7.5, 10.), .4),
                                          ((15., -15., 17.5), .7)])
        self.assertEqual(len(inspect_bone(self.plan, 8)["points"]), 7)


class WeightColor(unittest.TestCase):
    def test_gradient_clamps_and_interpolates_on_both_sides(self):
        for weight, color in ((-1., "#4892e8"), (0., "#4892e8"), (.25, "#a4b69e"),
                              (.5, "#ffda54"), (.75, "#ff9841"), (1., "#ff572e"),
                              (1.5, "#ff572e")):
            with self.subTest(weight=weight):
                self.assertEqual(weight_color(weight), color)


if __name__ == "__main__":
    unittest.main()
