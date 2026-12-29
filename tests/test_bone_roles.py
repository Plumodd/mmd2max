"""Ensure named attachments survive IK filtering and D-chain consolidation."""
from types import SimpleNamespace
import unittest

from mmd2max import export_obj, semantic
from mmd2max.pmx import Bone, RigidBody


def bone(name, parent=-1, height=0, flags=0):
    return Bone(name, "", (0, height, 0), parent, 0, flags)


def rigid(index):
    return RigidBody("proxy", "", index, 0, 0, 0, (1, 1, 1), (0, 0, 0),
                     (0, 0, 0), 1, 0, 0, 0, 0, 0)


class TestBoneRoles(unittest.TestCase):
    def test_ik_word_boundaries_and_flag(self):
        ordinary = ["BIKINI_02", "MIKU", "SPIKE", "ＢＩＫＩＮＩ", "HIKARI"]
        controls = ["左足IK親", "左つま先ＩＫ", "FootIK_L", "leftHandIK", "IK_target"]
        model = SimpleNamespace(bones=[bone(name) for name in ordinary + controls]
                                + [bone("BIKINI", flags=0x20)])
        roles = semantic.classify_bone_roles(model)
        self.assertEqual(list(roles.values()),
                         ["skeleton"] * len(ordinary) + ["control"] * (len(controls) + 1))

    def test_serial_d_is_not_a_parallel_twin(self):
        model = SimpleNamespace(bones=[bone("左足D"), bone("左足", parent=0)])
        self.assertEqual(semantic.deform_twin_plan(model, {1: "Bip001 L Thigh"}), ({}, set()))


class TestDChain(unittest.TestCase):
    def setUp(self):
        self.model = SimpleNamespace(bones=[
            bone("腰", -1, 8), bone("左足", 0, 7), bone("左足首", 1, 2),
            bone("左足Ｄ", 0, 7), bone("左足首D", 3, 2), bone("左足先EX", 4, 1),
            bone("ShoeLace", 4, 1.8), bone("ShoeLaceTip", 6, 1.7),
            bone("SkirtD", 3, 6), bone("左足首D", 3, 2.2)],
            rigid_bodies=[rigid(i) for i in (4, 5, 6, 7, 8)], joints=[])
        self.mapping = {0: "Bip001 Pelvis", 1: "Bip001 L Thigh", 2: "Bip001 L Foot"}
        self.redirect, self.drop = semantic.deform_twin_plan(self.model, self.mapping)

    def test_preserve_attachments_and_transfer_only_explicit_duplicates(self):
        self.assertEqual(self.redirect, {3: 1, 4: 2, 5: 2})
        self.assertEqual(self.drop, {3, 4, 5})
        roles = semantic.classify_bone_roles(self.model)
        kept, lookup, parents, heads, _ = export_obj._useful_skeleton(
            self.model, 1, roles, self.mapping, self.drop, self.redirect)
        self.assertEqual(kept, [0, 1, 2, 6, 7, 8, 9])
        self.assertEqual(parents, [-1, 0, 1, 2, 3, 1, 1])
        deform = export_obj._redirect_bone_pairs(
            [[(4, .25), (5, .25), (6, .5)], [(7, 1)]], self.redirect)
        result = export_obj._remap_humanoid(
            deform, [], self.model, set(kept), lookup, heads, 1, self.redirect)
        self.assertEqual(result, [[(2, .5), (3, .5)], [(4, 1)]])
        lines = export_obj._physics_rows(
            self.model, 1, lookup, set(kept), bone_redirect=self.redirect)
        self.assertEqual([int(line.split("\t")[4]) for line in lines[2:]], [2, 2, 3, 4, 5])

    def test_humanoid_fallback_follows_standard_foot_not_pelvis(self):
        lookup = {i: i for i in self.mapping}
        result = export_obj._remap_humanoid(
            [[(7, 1)], [(8, 1)]], [], self.model, set(lookup), lookup, [], 1, self.redirect)
        self.assertEqual(result, [[(2, 1)], [(1, 1)]])
        lines = export_obj._physics_rows(
            self.model, 1, lookup, set(lookup), bone_redirect=self.redirect)
        self.assertEqual([int(line.split("\t")[4]) for line in lines[2:]], [2, 2, 2, 2, 1])

    def test_full_mode_and_original_lookup_preserve_real_parents(self):
        kept = list(range(len(self.model.bones)))
        _, _, parents, _, _ = export_obj._build_skeleton_from_kept(
            self.model, 1, kept, self.mapping, self.redirect)
        self.assertEqual(parents, [node.parent_index for node in self.model.bones])
        self.assertEqual(export_obj._nearest_kept(self.model, {0: 0}, {0}, 7), 0)


if __name__ == "__main__":
    unittest.main()
