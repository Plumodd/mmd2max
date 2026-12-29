"""Regressions for shoe, bare-foot and independent lower-leg components."""
import copy
import math
import unittest
from types import SimpleNamespace

from mmd2max.export_obj import _split_toe_weights
from mmd2max.toe_guard import toe_split_exclusions


def fixture(side="L", scale=1., yaw=0., offset=(0., 0., 0.)):
    def world(x, y, z):
        a = math.radians(yaw)
        u = x * math.cos(a) - y * math.sin(a)
        v = x * math.sin(a) + y * math.cos(a)
        return u + offset[0], v + offset[1], z + offset[2]

    def pmx(*xyz):
        x, y, z = world(*xyz)
        return x, z, y

    # An independent shin with its highest point forward of the toe plane.
    # The foot vertices 0 and 1 would both be inside the default 20% band.
    positions = [pmx(0, -9, 7), pmx(1, -8.5, 8), pmx(0, -3, 12),
                 pmx(1, -1, 30), pmx(0, -13, 52)]
    faces = [(0, 1, 2), (2, 1, 3), (2, 3, 4)]
    heads = [tuple(scale * t for t in world(*p))
             for p in ((0, 0, 75), (0, -1, 40), (0, 0, 10), (0, -10, 0))]
    mapping = {i + 1: f"Bip001 {side} {name}"
               for i, name in enumerate(("Thigh", "Calf", "Foot", "Toe0"))}
    weights = [[(2, 1.)], [(2, .94), (1, .06)], [(1, 1.)], [(1, 1.)], [(0, 1.)]]
    # Source vertex and bone indices differ from the compact export indices.
    original = [[(5, 1.)]] + [[(b + 1, w) for b, w in row] for row in weights]
    model = SimpleNamespace(
        vertices=[SimpleNamespace(weights=row) for row in original],
        bones=[SimpleNamespace(parent_index=i - 1, name=nm, flags=0)
               for i, nm in enumerate(("腰", "足", "ひざ", "足首", "つま先", "足先EX"))])
    return dict(model=model, faces=faces, positions=positions, deform=weights,
                heads=heads, biped_mapping=mapping, old_to_new={i: i - 1 for i in mapping},
                scale=scale, vert_remap=[-1, 0, 1, 2, 3, 4], toe_ex={5})


class ToeGuardTest(unittest.TestCase):
    def test_left_right_scale_rotation_and_offset(self):
        for side in ("L", "R"):
            for scale, yaw in ((.01, -90), (1., 0.), (7.2237, 32.), (100., 180.)):
                with self.subTest(side=side, scale=scale, yaw=yaw):
                    args = fixture(side, scale, yaw, (7., 15., -30.))
                    initial = copy.deepcopy(args)
                    self.assertEqual(toe_split_exclusions(**args), {0, 1})
                    self.assertEqual(args, initial)

    def test_separate_upper_shoe_even_at_coincident_vertices(self):
        args = fixture()
        args["positions"].extend([args["positions"][0], (1, 8, -9), (0, 9, -7)])
        args["faces"].append((5, 6, 7))
        args["deform"].extend([[(2, 1.)] for _ in range(3)])
        args["model"].vertices.extend(SimpleNamespace(weights=[(3, 1.)]) for _ in range(3))
        args["vert_remap"].extend([5, 6, 7])
        self.assertEqual(toe_split_exclusions(**args), {0, 1})
        # A true shared mesh index makes this a single continuous boot.
        args["positions"][6] = (1, 1, -12)
        args["faces"].append((0, 5, 6))
        self.assertEqual(toe_split_exclusions(**args), set())

    def test_connected_bare_foot_and_boot_reaching_the_sole_or_ball(self):
        for point in ((0, 0, 2), (0, 5, -3), (0, 7, -10), (0, 9, -15)):
            with self.subTest(point=point):
                args = fixture()
                args["positions"][0] = point
                self.assertEqual(toe_split_exclusions(**args), set())

    def test_pmx_toe_or_ex_keeps_entire_piece_eligible_after_merge(self):
        for bone in (4, 5):
            args = fixture()
            # A source toe contribution may be absent after D-chain merging.
            args["model"].vertices[4].weights = [(bone, .001), (2, .999)]
            self.assertEqual(toe_split_exclusions(**args), set())
            args["model"].vertices[4].weights = [(bone, 0.), (2, 1.)]
            # A zero placeholder or an unreferenced EX vertex must not count.
            self.assertEqual(toe_split_exclusions(**args), {0, 1})

    def test_existing_mixed_toe_weight_is_locally_protected(self):
        args = fixture()
        args["deform"][1] = [(2, .8), (3, .2)]
        args["model"].vertices[2].weights = [(3, .8), (4, .2)]
        self.assertEqual(toe_split_exclusions(**args), {1})

    def test_split_changes_only_the_shoe_and_preserves_weight_sum(self):
        args = fixture()
        # Add an upper shoe strip with one authored Toe0 vertex. Keep the
        # authored share below the existing global skip threshold of 5%.
        for j in range(24):
            args["positions"].append((j % 2, 7 + .05 * j, -9.))
            args["deform"].append([(2, 1.)])
            args["model"].vertices.append(SimpleNamespace(weights=[(3, 1.)]))
            args["vert_remap"].append(5 + j)
            if j >= 2:
                args["faces"].append((3 + j, 4 + j, 5 + j))
        args["deform"][-1] = [(2, .8), (3, .2)]
        args["model"].vertices[-1].weights = [(3, .8), (4, .2)]
        protected = toe_split_exclusions(**args)
        self.assertEqual(protected, {0, 1, 28})
        before = args["deform"]
        result, _ = _split_toe_weights(
            copy.deepcopy(before), args["positions"], args["scale"], args["heads"],
            [-1, 0, 1, 2], args["biped_mapping"], args["old_to_new"], blocked=protected)
        self.assertEqual(result[:5], before[:5])
        self.assertEqual(result[-1], before[-1])
        for row in result[5:-1]:
            self.assertAlmostEqual(dict(row)[3], .25)
            self.assertAlmostEqual(sum(w for _, w in row), 1.)

    def test_uncertain_foot_or_chain_is_left_alone(self):
        for name, table, index, replacement in (
            ("missing calf", "biped_mapping", 2, None),
            ("mismatched side", "biped_mapping", 4, "Bip001 R Toe0"),
            ("no forward axis", "heads", 3, (0, 0, 0)),
            ("no drop", "heads", 3, (0, -10, 10)),
            ("other bones", "deform", 4, [(9, 1.)]),
        ):
            with self.subTest(name=name):
                args = fixture()
                args[table][index] = replacement
                self.assertEqual(toe_split_exclusions(**args), set())
        args = fixture()
        args["faces"].clear()
        self.assertEqual(toe_split_exclusions(**args), set())

    def test_short_shoe_shaft_or_unweighted_calf(self):
        args = fixture()
        args["positions"][3:] = [(1, 17, -4), (1, 21, -4)]
        self.assertEqual(toe_split_exclusions(**args), set())
        args = fixture()
        args["deform"] = [[(2, 1.)] for _ in args["positions"]]
        self.assertEqual(toe_split_exclusions(**args), set())

    def test_compact_identity_and_automatic_ex_lookup(self):
        args = fixture()
        del args["vert_remap"], args["toe_ex"]
        args["model"].vertices.pop(0)
        self.assertEqual(toe_split_exclusions(**args), {0, 1})
        args["model"].vertices[-1].weights = [(5, 1.)]
        self.assertEqual(toe_split_exclusions(**args), set())


if __name__ == "__main__":
    unittest.main()
