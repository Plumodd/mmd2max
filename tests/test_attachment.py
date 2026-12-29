"""Regression tests for accessory parent selection, independent of 3ds Max."""
import unittest

from mmd2max.attachment import accessory_parent_column


def attach(nodes, *, policy="nearest", deform=None):
    # Sparse original indices exercise PMX -> exported index conversion.
    kept = [3 + 2 * i for i in range(len(nodes))]
    mapping = {kept[i]: "Bip001 " + t
               for i, (t, _, _) in enumerate(nodes) if t}
    return accessory_parent_column(
        kept, {old: i for i, old in enumerate(kept)},
        [p for _, p, _ in nodes], [(0, 0, z) for _, _, z in nodes],
        mapping, policy, deform=deform)


TORSO = [("Pelvis", -1, 0), ("Spine", 0, 10), ("Spine1", 1, 20)]


class TestAttachment(unittest.TestCase):
    def test_pinky_never_attaches_to_ring_finger(self):
        for side in ("L", "R"):
            with self.subTest(side=side):
                nodes = TORSO + [(side + " Finger42", -1, 2),
                                 (side + " Finger32", -1, 4),
                                 (None, 3, 3.9)]
                self.assertEqual(attach(nodes), [-1] * len(nodes))

    def test_cape_does_not_follow_arm_neck_or_adjacent_spine(self):
        nodes = TORSO + [("R Clavicle", 2, 25), ("R UpperArm", 3, 30),
                         ("R Forearm", 4, 40), ("Neck", 2, 27),
                         (None, 3, 30), (None, 3, 40), (None, 3, 20),
                         (None, 2, 27), (None, 4, 40)]
        self.assertEqual(attach(nodes), [-1] * len(nodes))

    def test_only_waist_roots_change_and_hierarchy_is_identity(self):
        nodes = TORSO + [(None, 0, 10), (None, 3, 19), (None, 1, 19),
                         (None, 1, 1), (None, 0, 5), (None, -1, 19),
                         ("L UpperArm", 2, 19), ("Neck", 2, 22)]
        self.assertEqual(attach(nodes), [-1, -1, -1, 1, -1, 2] + [-1] * 5)
        self.assertEqual(attach(nodes, policy="hierarchy"), [-1] * len(nodes))

    def test_intermediate_unmapped_spine_keeps_parent(self):
        nodes = [("Pelvis", -1, 0), ("Spine", 0, 10), (None, 1, 19),
                 ("Spine1", 2, 20), (None, 1, 19)]
        self.assertEqual(attach(nodes), [-1, -1, -1, -1, 3])

    def test_shared_vertices_protect_whole_panel_only(self):
        # Three chains A/B/C share weights only on their descendants.
        # A stays on Pelvis. B/C must stay with A, D remains independently movable.
        nodes = TORSO + [(None, 0, 1), (None, 0, 8), (None, 0, 9),
                         (None, 0, 11), (None, 3, 0), (None, 4, 0),
                         (None, 5, 0), (None, 6, 0)]
        deform = [[(7, 0.25), (8, 0.75)], [(8, 0.4), (9, 0.6)],
                  [(9, 1.0), (10, 0.0)]]
        self.assertEqual(attach(nodes)[3:7], [-1, 1, 1, 1])
        self.assertEqual(attach(nodes, deform=deform)[3:7], [-1, -1, -1, 1])

    def test_uniform_promotion_keeps_shared_vertices_together(self):
        nodes = TORSO + [(None, 0, 1), (None, 0, 9), (None, 0, 11),
                         (None, 1, 19)]
        deform = [[(3, 0.5), (6, 0.5)], [(4, 0.5), (5, 0.5)]]
        self.assertEqual(attach(nodes, deform=deform)[3:], [-1, 1, 1, 2])

    def test_orphans_and_insufficient_torso_information(self):
        self.assertEqual(attach([]), [])
        self.assertEqual(attach([(None, -1, 1)]), [-1])
        self.assertEqual(attach([("Pelvis", -1, 0), (None, 0, 1)]), [-1, -1])
        self.assertEqual(attach(TORSO + [(None, 99, 19)])[-1], -1)


if __name__ == "__main__":
    unittest.main()
