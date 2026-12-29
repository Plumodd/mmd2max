"""Tests for the bilateral knuckle correction, no fixture PMX or Max required."""
import math
import unittest
from mmd2max import export_obj


class MirroredKnuckles(unittest.TestCase):
    @staticmethod
    def _case(*, digit=1, scale=1.0, changed_cloud=False, wrong_parent=False,
              bent_hand=False, sample_count=24, anchor=10.4, symmetric=False):
        # Equal rings centered at x=±10.4 on the genuine skinning boundary.
        heads = [(4, 0, 0), (-4, 0, 0), (10.4 if symmetric else 10, 0, 0),
                 (-10.4, 0, 0), (13, 0, 0), (-13, 0, 0),
                 (15, 0, 0), (-15, 0, 0.25 if bent_hand else 0)]
        parents = [-1, -1, -1 if wrong_parent else 0, 1, 2, 3, 4, 5]
        mapping = {}
        positions = []
        weights = []
        for k, side in enumerate("LR"):
            mapping[100 + k] = "Bip001 " + side + " Hand"
            for segment, suffix in enumerate(("", "1", "2")):
                mapping[102 + k + 2 * segment] = f"Bip001 {side} Finger{digit}{suffix}"
            for j in range(sample_count):
                angle = 2 * math.pi * j / sample_count
                positions.append(((1 - 2 * k) * anchor / scale,
                                  math.cos(angle) * 0.4 / scale,
                                  math.sin(angle) * 0.4 / scale))
                w = 0.3 if k and changed_cloud else 0.4
                weights.append([(k, 1.0 - w), (k + 2, w)])
        before = list(heads)
        notes = export_obj._align_mirrored_knuckles(
            heads, parents, mapping, {i: i - 100 for i in mapping}, positions, weights, scale)
        return before, heads, notes

    def test_only_poorly_placed_knuckle_moves(self):
        for scale in (1.0, 7.2237):
            before, after, notes = self._case(scale=scale)
            self.assertEqual(len(notes), 1)
            self.assertEqual(after[2], (10.4, 0, 0))
            self.assertEqual([i for i in range(8) if before[i] != after[i]], [2])

    def test_right_hand_can_be_corrected_too(self):
        before, after, notes = self._case(anchor=10.0)
        self.assertEqual(len(notes), 1)
        self.assertEqual(after[3], (-10, 0, 0))
        self.assertEqual([i for i in range(8) if before[i] != after[i]], [3])

    def test_preserves_ambiguous_or_asymmetric_cases(self):
        for opts in (dict(anchor=10.2), dict(digit=0), dict(changed_cloud=True),
                     dict(wrong_parent=True), dict(bent_hand=True), dict(sample_count=6),
                     dict(symmetric=True)):
            with self.subTest(**opts):
                before, after, notes = self._case(**opts)
                self.assertEqual(before, after)
                self.assertEqual(notes, [])


if __name__ == "__main__":
    unittest.main()
