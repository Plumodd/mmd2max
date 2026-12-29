"""The hand and the full forearm twist may trade flexion weight, never roll."""
from copy import deepcopy
import math
from types import SimpleNamespace as NS
import unittest

from mmd2max.joint_blend import joint_blend_weights
from mmd2max.twist import Twist
from mmd2max.wrist_weights import wrist_weight_updates


def _plan(side="L", scale=1.0, minor=0.15):
    # The PMX has a dropped vertex before the patch and a separate partial twist.
    faces = [face for i in range(3) for face in ((i, i+1, i+4), (i+1, i+5, i+4))]
    rows = [[(2, 1-minor), (1, minor)] for _ in range(4)]
    rows.extend([[(1, 1-minor), (2, minor)] for _ in range(4)])
    vertices = [NS(deform_type="BDEF2", weights=[(11 if b == 2 else 8, w) for b, w in row])
                for row in [rows[0], *rows]]
    mat = NS(name="手", name_en="Hand.001", diffuse=(1, 1, 1, 1), index_count=18)
    return NS(
        model=NS(vertices=vertices, materials=[mat], morphs=[]),
        positions=[(x, y, 1) for y in (10.24, 9.76) for x in (-0.6, -0.2, 0.2, 0.6)],
        scale=scale, faces=faces, vert_remap=[-1, *range(8)], deform=rows,
        heads=[(0, 0, h*scale) for h in (20, 10, 14, 12)],
        biped_mapping={4: f"Bip001 {side} Forearm", 8: f"Bip001 {side} Hand"},
        old_to_new={4: 0, 8: 1, 11: 2, 12: 3},
        twists={11: Twist(4, 8, 1.0), 12: Twist(4, 8, 0.75)})


def _edge_length(plan, degrees, roll=False):
    """Rotate the hand and its full twist around the same pivot."""
    dq = joint_blend_weights(plan)
    turn = math.radians(degrees)

    def pose(i):
        x, h, y = plan.positions[i]
        z = h - 10
        w = dict(plan.deform[i])[1]
        if roll:
            # Both bones follow the complete axial rotation.
            return (x*math.cos(turn)-y*math.sin(turn), x*math.sin(turn)+y*math.cos(turn), z)
        angle = 2*math.atan2(w*math.sin(turn/2), 1-w+w*math.cos(turn/2))
        c = (1-dq[i])*(1-w+w*math.cos(turn)) + dq[i]*math.cos(angle)
        s = (1-dq[i])*w*math.sin(turn) + dq[i]*math.sin(angle)
        return x, c*y-s*z, s*y+c*z

    return math.dist(pose(1), pose(5))


class WristWeightTests(unittest.TestCase):
    def test_two_way_flexion_and_full_twist(self):
        plan = _plan()
        before = deepcopy(plan)
        updates = wrist_weight_updates(plan)
        self.assertEqual(plan, before)
        self.assertEqual(set(updates), set(range(8)))
        for i, row in updates.items():
            self.assertEqual([k for k, _ in row], [k for k, _ in plan.deform[i]])
            self.assertGreater(row[0][1], 0.5)
            self.assertAlmostEqual(sum(w for _, w in row), 1)
            self.assertLessEqual(abs(row[0][1]-plan.deform[i][0][1]), 0.180001)
            plan.deform[i] = row
        for angle in (-40, -20, 20, 40):
            self.assertLess(abs(_edge_length(plan, angle)-0.48),
                            abs(_edge_length(before, angle)-0.48))
        for angle in (-65, 65):
            self.assertAlmostEqual(_edge_length(plan, angle, True), 0.48)

    def test_requires_one_complete_same_side_twist(self):
        for twists in ({}, {11: Twist(4, 8, 0.75)}, {11: Twist(8, 4, 1.0)},
                       {11: Twist(4, 8, 1.0), 12: Twist(4, 8, 1.0)}):
            plan = _plan()
            plan.twists = twists
            self.assertEqual(wrist_weight_updates(plan), {})
        plan = _plan()
        plan.biped_mapping[8] = "Bip001 R Hand"
        self.assertEqual(wrist_weight_updates(plan), {})
        plan = _plan()
        plan.biped_mapping[17] = "Bip001 L Forearm"
        self.assertEqual(wrist_weight_updates(plan), {})
        plan = _plan()
        plan.old_to_new[11] = 17
        self.assertEqual(wrist_weight_updates(plan), {})

    def test_partial_twists_are_fixed_and_short_boundary_is_protected(self):
        plan = _plan()
        plan.positions.append((-0.6, 10.29, 1))
        plan.faces.append((1, 0, 8))
        plan.model.materials[0].index_count += 3
        plan.deform.append([(2, 0.25), (3, 0.75)])
        plan.vert_remap.append(8)
        plan.model.vertices.append(NS(deform_type="BDEF2", weights=[(11, 0.25), (12, 0.75)]))
        updates = wrist_weight_updates(plan)
        self.assertNotIn(8, updates)
        # The proximal side has zero Hand weight. The transition may narrow,
        # but the short edge may not gain a steeper jump than the input.
        self.assertLessEqual(dict(updates.get(0, plan.deform[0]))[1], 0.15)
        self.assertIn(7, updates)
        plan.deform[8] = [(1, 0.4), (4, 0.6)]  # independent finger or accessory
        self.assertTrue({0, 1, 8}.isdisjoint(wrist_weight_updates(plan)))

    def test_untouched_soft_transitions_authored_rows_and_other_materials(self):
        self.assertEqual(wrist_weight_updates(_plan(minor=0.48)), {})
        for label in ("手环", "Glove", "袖", "Wrist_Band", "Skin_Decal", "Unknown"):
            plan = _plan()
            plan.model.materials[0].name_en = label
            self.assertEqual(wrist_weight_updates(plan), {})
        for kind in ("SDEF", "QDEF"):
            plan = _plan()
            plan.model.vertices[1].deform_type = kind
            plan.model.morphs = [NS(morph_type=1, items=[(8, (0, 1, 0))])]
            self.assertTrue({0, 7}.isdisjoint(wrist_weight_updates(plan)))
        plan = _plan()
        for v in plan.model.vertices:
            v.weights = [(4, 0.85), (8, 0.15)]  # artificial pair after remapping
        self.assertEqual(wrist_weight_updates(plan), {})

    def test_uv_split_and_scale_do_not_bias_the_neighbor_average(self):
        expected = wrist_weight_updates(_plan())
        plan = _plan(side="R", scale=5.0)
        plan.positions.append(plan.positions[1])
        plan.deform.append(list(reversed(plan.deform[1])))
        plan.model.vertices.append(deepcopy(plan.model.vertices[2]))
        plan.vert_remap.append(8)
        plan.faces[0] = (0, 8, 4)
        updates = wrist_weight_updates(plan)
        self.assertEqual(dict(updates[8]), dict(updates[1]))
        for i in expected:
            self.assertAlmostEqual(dict(updates[i])[1], dict(expected[i])[1])

    def test_obj_rounding_is_checked_after_scale_including_a_protected_uv_copy(self):
        plan = _plan(scale=0.1)
        x, y, z = plan.positions[1]
        plan.positions.append((x - 2**-19, y, z))  # only coincident after scaling
        plan.deform.append(plan.deform[1])
        plan.model.vertices.append(deepcopy(plan.model.vertices[2]))
        plan.vert_remap.append(8)
        plan.faces[0] = (0, 8, 4)
        for kind in ("BDEF2", "QDEF"):
            plan.model.vertices[-1].deform_type = kind
            updates = wrist_weight_updates(plan)
            self.assertTrue({1, 8}.isdisjoint(updates))
            self.assertIn(7, updates)


if __name__ == "__main__":
    unittest.main()
