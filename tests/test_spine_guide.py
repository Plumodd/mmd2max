from mmd2max import semantic
from types import SimpleNamespace as NS
import unittest


def fixture():
    names = ("腰", "上半身", "補助", "上半身3", "上半身2", "首", "頭")
    bones = [NS(name=name, name_en="", parent_index=i-1, flags=0, position=(0, y, 0))
             for i, (name, y) in enumerate(zip(names, (80, 90, 94, 96, 103, 120, 128)))]
    return NS(bones=bones, vertices=[], rigid_bodies=[])


class TestSpineGuide(unittest.TestCase):
    def test_only_cross_empty_axis_helper(self):
        m = fixture()
        self.assertEqual(semantic.authored_spine_chain(m), (1, 3, 4))
        self.assertEqual(semantic.spine_link_count(semantic.biped_targets(m)[0]), 3)
        self.assertNotIn(2, semantic.biped_targets(m)[0])

    def test_do_not_cross_weighted_ik_physics_branch_or_ambiguous_helpers(self):
        for scenario in ("weighted", "ik", "physics", "child", "cycle", "inherit", "side",
                         "named", "editable", "morph", "driver", "target"):
            with self.subTest(scenario=scenario):
                m = fixture()
                if scenario == "weighted":
                    m.vertices.append(NS(weights=[(2, 1)]))
                elif scenario == "ik":
                    m.bones[2].flags = 0x0020
                elif scenario == "physics":
                    m.rigid_bodies.append(NS(bone_index=2))
                elif scenario == "child":
                    m.bones.append(NS(name="飾", name_en="", parent_index=2, flags=0))
                elif scenario == "cycle":
                    m.bones[2].parent_index = 2
                elif scenario == "inherit":
                    m.bones[2].flags = 0x0100
                elif scenario == "side":
                    m.bones[2].position = (3, 94, 0)
                elif scenario == "named":
                    m.bones[2].name = "左肩"
                elif scenario == "editable":
                    m.bones[2].flags = 0x0010
                elif scenario == "morph":
                    m.morphs = [NS(morph_type=2, items=[(2, (0, 0, 0), (0, 0, 0, 1))])]
                elif scenario == "driver":
                    m.bones[5].inherit_parent_index = 2
                elif scenario == "target":
                    m.bones[5].ik_target_index = 2
                self.assertEqual(semantic.authored_spine_chain(m), ())


if __name__ == "__main__":
    unittest.main()
