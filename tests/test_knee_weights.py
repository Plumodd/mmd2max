"""Regression tests for the local two-bone skin gradient limiter."""
from copy import deepcopy
import math
from types import SimpleNamespace as NS
import unittest

from mmd2max.knee_weights import knee_weight_updates


def _plan(scale=1.0, minor=0.15):
    # Two rows on the inside of a knee. The first old vertex was dropped.
    faces = [face for i in range(3) for face in ((i, i+1, i+4), (i+1, i+5, i+4))]
    rows = [[(int(v >= 4), 1-minor), (int(v < 4), minor)] for v in range(8)]
    vertices = [NS(deform_type="BDEF2", weights=[((4, 8)[b], w) for b, w in row])
                for row in [rows[0], *rows]]
    mat = NS(name="腿", name_en="Leg.002", diffuse=(1, 1, 1, 1), index_count=18)
    return NS(
        model=NS(vertices=vertices, morphs=[], materials=[mat]),
        scale=scale, vert_remap=[-1, *range(8)], faces=faces, deform=rows,
        positions=[(x, y, 0.8) for y in (10.32, 9.68) for x in (-0.6, -0.2, 0.2, 0.6)],
        heads=[(0, 0, h*scale) for h in (20, 10, 0)],
        biped_mapping={4: "Bip001 L Thigh", 8: "Bip001 L Calf", 10: "Bip001 L Foot"},
        old_to_new={4: 0, 8: 1, 10: 2})


def _with_anchors(gap):
    plan = _plan(minor=0.05)
    for v, (x, y, z) in enumerate(plan.positions[:]):
        bone = int(v >= 4)
        plan.positions.append((x, y + (1-2*bone)*gap, z))
        plan.deform.append([(bone, 1.0)])
        plan.vert_remap.append(v + 8)
        plan.model.vertices.append(NS(deform_type="BDEF1", weights=[((4, 8)[bone], 1.0)]))
        if v % 4:
            plan.faces.extend(((v-1, v, v+7), (v, v+8, v+7)))
    plan.model.materials[0].index_count = 3 * len(plan.faces)
    return plan


class KneeWeightTests(unittest.TestCase):
    def test_folded_edge_recovers_at_sixty_degrees_without_switching_owner(self):
        plan = _plan()
        before = deepcopy(plan)
        result = knee_weight_updates(plan)
        self.assertEqual(plan, before)
        self.assertEqual(set(result), set(range(8)))
        for v, row in result.items():
            self.assertEqual([b for b, _ in row], [b for b, _ in plan.deform[v]])
            self.assertAlmostEqual(sum(w for _, w in row), 1)
            self.assertGreater(row[0][1], 0.5)
            self.assertLessEqual(abs(row[0][1] - plan.deform[v][0][1]), 0.220001)

        def bent(v, rows):
            _, h, y = plan.positions[v]
            z = h - 10
            w = dict(rows[v])[1]
            return (y*(1 - w/2) - z*w*math.sqrt(0.75), z*(1 - w/2) + y*w*math.sqrt(0.75))

        self.assertLess(math.dist(bent(1, plan.deform), bent(5, plan.deform)), 0.01)
        self.assertGreater(math.dist(bent(1, result), bent(5, result)), 0.30)

    def test_uv_duplicates_share_a_solution_and_protection(self):
        plan = _plan()
        expected = knee_weight_updates(plan)
        plan.positions.append(plan.positions[1])
        plan.deform.append(plan.deform[1])
        plan.model.vertices.append(deepcopy(plan.model.vertices[2]))
        plan.vert_remap.append(8)
        plan.faces[0] = (0, 8, 4)
        self.assertEqual(knee_weight_updates(plan), {**expected, 8: expected[1]})
        plan.model.vertices[-1].deform_type = "SDEF"
        self.assertTrue({1, 8}.isdisjoint(knee_weight_updates(plan)))

    def test_uv_split_coincident_only_after_obj_rounding_is_locked(self):
        plan = _plan()
        x, y, z = plan.positions[1]
        plan.positions.append((x - 2**-24, y, z))
        plan.deform.append(plan.deform[1])
        plan.model.vertices.append(deepcopy(plan.model.vertices[2]))
        plan.vert_remap.append(8)
        plan.faces[0] = (0, 8, 4)
        for kind in ("BDEF2", "SDEF"):
            plan.model.vertices[-1].deform_type = kind
            updates = knee_weight_updates(plan)
            self.assertTrue({1, 8}.isdisjoint(updates))
            self.assertIn(7, updates)

    def test_short_internal_edge_follows_its_partially_limited_neighbor(self):
        plan = _plan()
        plan.positions[1] = (-0.59, 10.32, 0.8)
        plan.positions.append((-0.65, 10.62, 0.8))
        plan.deform.append([(0, 1.)])
        plan.model.vertices.append(NS(deform_type="BDEF1", weights=[(4, 1.)]))
        plan.vert_remap.append(8)
        plan.faces.append((4, 0, 8))
        plan.model.materials[0].index_count += 3
        updated = knee_weight_updates(plan)
        w0, w1 = (dict(updated[i])[1] for i in (0, 1))
        self.assertGreater(w0, 0.15)
        radius = (math.hypot(0.6, 0.8) + math.hypot(0.59, 0.8)) / 2
        self.assertLessEqual(abs(w1 - w0) * radius / 0.01, 0.650001)

    def test_fixed_outer_rows_do_not_acquire_a_steeper_weight_jump(self):
        self.assertEqual(knee_weight_updates(_with_anchors(0.05)), {})
        plan = _with_anchors(0.20)
        updates = knee_weight_updates(plan)
        self.assertEqual(set(updates), set(range(8)))
        for i, row in updates.items():
            x, _, z = plan.positions[i]
            self.assertGreater(row[1][1], 0.05)
            self.assertLessEqual(row[1][1] * math.hypot(x, z) / 0.20, 0.650001)
        plan.deform[8] = [(2, 1.0)]
        self.assertTrue({0, 1}.isdisjoint(knee_weight_updates(plan)))

    def test_triangle_touching_at_one_corner_does_not_bridge_islands(self):
        plan = _plan()
        for point in (plan.positions[0], (-0.7, 10.31, 0.8), (-0.7, 10.34, 0.8)):
            plan.vert_remap.append(len(plan.positions))
            plan.positions.append(point)
            plan.deform.append(plan.deform[0])
            plan.model.vertices.append(deepcopy(plan.model.vertices[1]))
        plan.faces.append((8, 9, 10))
        plan.model.materials[0].index_count += 3
        updates = knee_weight_updates(plan)
        self.assertTrue({0, 8, 9, 10}.isdisjoint(updates))
        self.assertIn(7, updates)

    def test_clothes_mixed_labels_transparency_and_shared_faces_are_protected(self):
        for name, label in (("腿带", "Leg"), ("腿", "Stockings"), ("护甲", ""),
                            ("Skin", "Metal"), ("裤", ""), ("未知", ""), ("", "")):
            with self.subTest(name=name, label=label):
                plan = _plan()
                mat = plan.model.materials[0]
                mat.name, mat.name_en = name, label
                self.assertEqual(knee_weight_updates(plan), {})
        plan = _plan()
        plan.model.materials[0].diffuse = (1, 1, 1, 0.75)
        self.assertEqual(knee_weight_updates(plan), {})
        plan = _plan()
        plan.faces.append(plan.faces[0])
        plan.model.materials.append(NS(name="袜", name_en="", index_count=3))
        self.assertTrue(set(plan.faces[0]).isdisjoint(knee_weight_updates(plan)))

    def test_excludes_source_deformations_and_non_knee_rows(self):
        for kind in ("SDEF", "QDEF", "BDEF1", "BDEF4", "morph", "unrelated", "single"):
            with self.subTest(kind=kind):
                plan = _plan()
                src = plan.model.vertices[1]  # exported vertex 0
                if kind == "morph":
                    plan.model.morphs = [NS(morph_type=1, items=[(1, (0, 1, 0))])]
                elif kind == "unrelated":
                    plan.deform[0] = [(0, 0.85), (2, 0.15)]
                elif kind == "single":
                    plan.deform[0] = [(0, 1)]
                else:
                    src.deform_type = kind
                    if kind == "BDEF4":
                        src.weights.append((9, 0.01))
                result = knee_weight_updates(plan)
                self.assertNotIn(0, result)
                self.assertIn(7, result)

    def test_smooth_gradients_small_components_and_outlying_geometry_are_ignored(self):
        self.assertEqual(knee_weight_updates(_plan(minor=0.47)), {})
        plan = _plan()
        plan.faces = plan.faces[:2]
        plan.model.materials[0].index_count = 6
        self.assertEqual(knee_weight_updates(plan), {})
        plan = _plan()
        plan.positions = [(x, y + 4, z) for x, y, z in plan.positions]
        self.assertEqual(knee_weight_updates(plan), {})

    def test_scale_independence(self):
        expected = knee_weight_updates(_plan())
        for scale in (0.01, 3, 120):
            result = knee_weight_updates(_plan(scale))
            self.assertEqual(set(expected), set(result))
            for v in expected:
                self.assertAlmostEqual(expected[v][0][1], result[v][0][1])

    def test_incomplete_ambiguous_or_bent_skeleton_and_malformed_material_ranges(self):
        plan = _plan()
        plan.heads.pop()
        self.assertEqual(knee_weight_updates(plan), {})
        plan = _plan()
        plan.biped_mapping[11], plan.old_to_new[11] = "Bip001 L Calf", 0
        self.assertEqual(knee_weight_updates(plan), {})
        for ankle in ((0, 0, 10), (10, 0, 10)):
            plan = _plan()
            plan.heads[2] = ankle
            self.assertEqual(knee_weight_updates(plan), {})
        for count in (-3, 15, 17, 21):
            plan = _plan()
            plan.model.materials[0].index_count = count
            self.assertEqual(knee_weight_updates(plan), {})
        for index in (-1, 8):
            plan = _plan()
            plan.faces[0] = (0, 1, index)
            self.assertEqual(knee_weight_updates(plan), {})


if __name__ == "__main__":
    unittest.main()
