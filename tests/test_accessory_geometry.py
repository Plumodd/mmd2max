"""Joint positions, declared PMX targets and accessory-only display ends."""
from __future__ import annotations

import math
from types import SimpleNamespace
import unittest

from mmd2max.accessory_geometry import refine_accessory_tails
from mmd2max.coords import convert_vec
from mmd2max.pmx import Bone


def bone(position, parent=-1, name="strand", *, flags=1, **kwargs):
    return Bone(name, "", position, parent, 0, flags, **kwargs)


def run_case(bones, targets=None, *, vertices=(), rigid=(), scale=1, kept=None,
             original=None, managed=(), faces=None):
    model = SimpleNamespace(bones=bones, vertices=vertices, faces=faces,
                            rigid_bodies=[SimpleNamespace(bone_index=i) for i in rigid])
    if kept is None:
        kept = list(range(len(bones)))
    remap = {k: i for i, k in enumerate(kept)}
    parents = [remap.get(bones[k].parent_index, -1) for k in kept]
    heads = [convert_vec(bones[k].position, scale) for k in kept]
    tails = list(original if original is not None else heads)
    heads_before = list(heads)
    parents_before = list(parents)
    notes = refine_accessory_tails(model, scale, kept, parents, heads, tails,
                                   targets or {}, managed=managed)
    assert heads_before == heads and parents_before == parents
    assert not refine_accessory_tails(model, scale, kept, parents, heads, tails,
                                      targets or {}, managed=managed)
    return tails, notes


class AccessoryGeometryTests(unittest.TestCase):
    def test_null_index_ignores_reader_placeholder_and_continues_down_chain(self):
        bones = [bone((0, 5, 0), tail_index=1), bone((0, 2, 0), 0)]
        tails, _ = run_case(bones)
        self.assertEqual(tails[0], (0, 0, 2))
        self.assertEqual(tails[1], (0, 0, 1.4))
        # Units can differ between PMX files with the same final dimensions.
        scaled = [bone((0, 10, 0), tail_index=1), bone((0, 4, 0), 0)]
        self.assertEqual(tails, run_case(scaled, scale=0.5)[0])

    def test_explicit_offset_of_one_unit_is_a_real_direction(self):
        bones = [bone((0, 0, 0), flags=0, tail_offset=(0, 1, 0)),
                 bone((1, 0, 0), 0)]
        self.assertEqual(run_case(bones, scale=2)[0][0], (0, 0, 2))

    def test_branch_keeps_authored_target_including_filtered_tip(self):
        bones = [bone((5, 0, 0)), bone((0, 0, 0), tail_index=3),
                 bone((2, 0, 0), 1), bone((0, 2, 0), 1)]
        for kept in ([1, 2, 3], [1, 3, 2], [1, 2]):
            with self.subTest(kept=kept):
                self.assertEqual(run_case(bones, kept=kept)[0][0], (0, 0, 2))

    def test_unspecified_branch_is_balanced_and_ignores_coincident_child(self):
        bones = [bone((0, 0, 0)), bone((0, 0, 0), 0),
                 bone((1, -1, 0), 0), bone((-4, -4, 0), 0)]
        first, _ = run_case(bones)
        second, _ = run_case(bones, kept=[0, 3, 1, 2])
        self.assertEqual(first[0], second[0])
        self.assertEqual(first[0], (0, 0, -1))
        self.assertGreater(math.dist(first[1], (0, 0, 0)), 0)

    def test_direct_child_outranks_first_grandchild(self):
        bones = [bone((0, 0, 0)), bone((4, 1, 0), 2), bone((2, 0, 0), 0)]
        self.assertEqual(run_case(bones)[0][0], (2, 0, 0))

    def test_degenerate_tail_follows_chain_through_same_place_parent(self):
        bones = [bone((0, 0, 0)), bone((0, 0, 3), 0),
                 bone((0, 0, 3), 1, flags=0, tail_offset=(1e-6, 0, 0),
                      fixed_axis=(1, 0, 0))]
        self.assertEqual(run_case(bones)[0][2], (0, 3.6, 0))

    def test_collapsed_chain_opposed_branches_and_bare_root_are_finite(self):
        bones = [bone((0, 0, 0)), bone((2, 0, 0), 0), bone((-2, 0, 0), 0),
                 bone((0, 0, 0), local_x=(0, 0, 0))]
        tails, _ = run_case(bones)
        for index in (0, 3):
            length = math.hypot(*tails[index])
            self.assertGreaterEqual(length, 0.05)
            self.assertLessEqual(length, 0.8)

    def test_missing_endpoint_honors_author_local_x(self):
        bones = [bone((0, 0, 0)),
                 bone((0, 3, 0), 0, local_x=(0, 0, -2), local_z=(1, 0, 0))]
        point = run_case(bones)[0][1]
        self.assertAlmostEqual(point[1], -0.6)
        self.assertEqual((point[0], point[2]), (0, 3))

    def test_weighted_terminal_uses_region_and_ignores_outlier(self):
        bones = [bone((0, 4, 0)), bone((0, 0, 0), 0)]
        vertices = [SimpleNamespace(position=(x, 0, 0), weights=[(1, 1)])
                    for x in (2, 2.1, 2.2, 2.3, 200)]
        tails, _ = run_case(bones, vertices=vertices)
        self.assertEqual(tails[1], (2.3, 0, 0))

    def test_unreferenced_vertices_do_not_change_terminal_extent_or_marker(self):
        bones = [bone((0, 4, 0)), bone((0, 0, 0), 0),
                 bone((2, 4, 0), 0, "左小指先", flags=0, tail_offset=(1, 0, 0))]
        targets = {0: "Bip001 L Finger42"}
        points = [SimpleNamespace(position=(x, 0, 0), weights=[(1, 1.)])
                  for x in (2., 2.1, 2.2, 2.3)]
        faces = [(0, 1, 2), (0, 2, 3)]
        original, _ = run_case(bones, targets, vertices=points, faces=faces)
        self.assertEqual(original[1:], [(2.2, 0, 0), (2.4, 0, 4)])
        points.extend(SimpleNamespace(position=(120 + i, 0, 0), weights=[(1, .8), (2, .2)])
                      for i in range(6))
        updated, _ = run_case(bones, targets, vertices=points, faces=faces)
        self.assertEqual(updated, original)

    def test_small_residual_does_not_grow_a_fourth_phalanx(self):
        bones = [bone((0, 0, 0)),
                 bone((2, 0, 0), 0, "左小指先", flags=0, tail_offset=(1, 0, 0))]
        targets = {0: "Bip001 L Finger42"}
        original = [(1, 2, 3), (3, 0, 0)]
        tiny = [SimpleNamespace(weights=[(1, 0.00017)])] * 18
        tails, _ = run_case(bones, targets, vertices=tiny, original=original)
        self.assertEqual(tails[0], original[0])
        self.assertEqual(tails[1], (2.4, 0, 0))
        for options in (dict(rigid=[1]), dict(vertices=[SimpleNamespace(weights=[(1, 1)])])):
            self.assertEqual(run_case(bones, targets, original=original, **options)[0],
                             original)

    def test_no_biped_change_and_no_redundant_logs(self):
        bones = [bone((0, 0, 0)), bone((1, 0, 0), 0)]
        original = [(1, 0, 0), (2, 0, 0)]
        self.assertEqual(run_case(bones, {0: "Bip001", 1: "Bip001 Spine"},
                                  original=original), (original, []))

    def test_specialized_solver_uses_uncompressed_indices(self):
        bones = [bone((0, 0, 0)), bone((2, 0, 0), 0), bone((3, 0, 0), 1)]
        original = [(1, 0, 0), (5, 0, 0)]
        self.assertEqual(run_case(bones, {1: "Bip001 L UpperArm"}, kept=[1, 2],
                                  original=original, managed={2}), (original, []))


if __name__ == "__main__":
    unittest.main()
