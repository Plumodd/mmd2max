"""骨架索引与原有逐条爬父链算法的等价性。"""
import random
import unittest

from mmd2max.skeleton_index import first_kept_descendants, nearest_kept_indices


def reference(parents, kept, redirect=None):
    lookup = {old: new for new, old in enumerate(kept)}
    first = []
    nearest = []
    for old in range(len(parents)):
        for candidate in kept:
            i = parents[candidate]
            while i >= 0 and i != old:
                i = parents[i]
            if i == old:
                first.append(candidate)
                break
        else:
            first.append(None)
        i = old
        while i >= 0 and i not in lookup:
            i = (redirect or {}).get(i, parents[i])
        nearest.append(lookup.get(i, -1))
    return first, nearest


class TestSkeletonIndex(unittest.TestCase):
    def test_kept_order_wins_over_depth_and_old_id(self):
        # Child 1 and grandchild 4 sit under 0, but 4 is first in kept.
        parents = [-1, 0, 0, 1, 2, 2]
        kept = [4, 0, 3, 1, 2]
        self.assertEqual(first_kept_descendants(parents, kept),
                         [4, 3, 4, None, None, None])
        lookup = {old: new for new, old in enumerate(kept)}
        self.assertEqual(nearest_kept_indices(parents, lookup), [1, 3, 4, 2, 0, 4])

    def test_empty_and_separate_roots(self):
        self.assertEqual(first_kept_descendants([], []), [])
        self.assertEqual(nearest_kept_indices([], {}), [])
        parents = [2, -1, 1, -1, 3]
        self.assertEqual(first_kept_descendants(parents, []), [None] * 5)
        self.assertEqual(nearest_kept_indices(parents, {}), [-1] * 5)
        self.assertEqual(first_kept_descendants(parents, [0]), [None, 0, 0, None, None])
        self.assertEqual(nearest_kept_indices(parents, {1: 0}), [0, 0, 0, -1, -1])

    def test_d_chain_redirect_skips_removed_bones_only(self):
        parents = [-1, 0, 1, 0, 3, 4, 5]
        redirect = {3: 1, 4: 2, 5: 4}
        # The retained shoelace is still the first descendant of raw D foot.
        self.assertEqual(first_kept_descendants(parents, [0, 1, 2, 6]),
                         [1, 2, None, 6, 6, 6, None])
        nearest = nearest_kept_indices(parents, {0: 0, 1: 1, 2: 2, 6: 3}, redirect)
        self.assertEqual(nearest, [0, 1, 2, 1, 2, 2, 3])
        self.assertEqual(nearest[parents[6]], 2)
        full = {i: i for i in range(len(parents))}
        self.assertEqual(nearest_kept_indices(parents, full, redirect), list(full))
        self.assertEqual(parents, [-1, 0, 1, 0, 3, 4, 5])

    def test_invalid_input_cannot_wrap_around_or_hang(self):
        for parents in ([0], [1, 0], [-1, 2, 1], [-2], [1]):
            with self.subTest(parents=parents):
                with self.assertRaises(ValueError):
                    first_kept_descendants(parents, [])
                with self.assertRaises(ValueError):
                    nearest_kept_indices(parents, {})
        for kept in ([-1], [1], [0, 0]):
            with self.assertRaises(ValueError):
                first_kept_descendants([-1], kept)
        for lookup in ({-1: 0}, {1: 0}, {0: -1}):
            with self.assertRaises(ValueError):
                nearest_kept_indices([-1], lookup)
        for redirect in ({1: 1}, {1: 2}, {1: 3}, {-1: 0}, {3: 0}, {1: -1}):
            with self.assertRaises(ValueError):
                nearest_kept_indices([-1, 0, 1], {0: 0, 2: 1}, redirect)

    def test_long_reversed_chain_is_iterative(self):
        n = 20000
        parents = list(range(1, n)) + [-1]
        self.assertEqual(first_kept_descendants(parents, [0, n - 1]),
                         [None] + [0] * (n - 1))
        self.assertEqual(nearest_kept_indices(parents, {n - 1: 0}), [0] * n)

    def test_random_forests_match_legacy_parent_walk(self):
        rng = random.Random(712)
        for n in range(1, 64):
            order = rng.sample(range(n), n)
            parents = [-1] * n
            redirects = {}
            for pos, old in enumerate(order[1:], 1):
                parents[old] = rng.choice([-1] + order[:pos])
                if rng.randrange(4) == 0:
                    redirects[old] = rng.choice(order[:pos])
            kept = rng.sample(order, rng.randrange(n + 1))
            lookup = {old: new for new, old in enumerate(kept)}
            first, nearest = reference(parents, kept, redirects)
            self.assertEqual(first_kept_descendants(parents, kept), first)
            self.assertEqual(nearest_kept_indices(parents, lookup, redirects), nearest)


if __name__ == "__main__":
    unittest.main()
