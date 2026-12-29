"""导出后剪枝使用新骨号，保留被剪分量在父链上的运动。"""
import unittest

from mmd2max.export_obj import _prune_weights
from mmd2max.pmx import PMXError


class SkinPruningTests(unittest.TestCase):
    def test_mixed_row_keeps_the_pruned_dominant_influence(self):
        rows = [[(2, .88), (1, .12)]]
        actual = _prune_weights(rows, [1, 1, 0, 0], [-1, 0, 3, 0])
        self.assertEqual(actual, [[(0, .88), (1, .12)]])
        self.assertEqual(rows, [[(2, .88), (1, .12)]])

    def test_siblings_merge_before_normalizing(self):
        actual = _prune_weights([[(1, .25), (2, .25), (3, .5)]],
                                [1, 0, 0, 1], [-1, 0, 0, -1])
        self.assertEqual(actual, [[(0, .5), (3, .5)]])

    def test_orphan_matches_in_scaled_max_space(self):
        actual = _prune_weights([[(1, 1.)]], [1, 0, 1], [-1, -1, -1],
                                positions=[(1, 3, 4)], scale=10,
                                heads=[(1, 3, 4), (0, 0, 0), (10, 40, 30)])
        self.assertEqual(actual, [[(2, 1.)]])

    def test_no_slots_rejected(self):
        with self.assertRaisesRegex(PMXError, "阈值"):
            _prune_weights([[(0, 1.)]], [0], [-1])

    def test_bad_parent_chain_rejected(self):
        with self.assertRaisesRegex(ValueError, "环"):
            _prune_weights([[(0, 1.)]], [1, 0], [1, 0])
