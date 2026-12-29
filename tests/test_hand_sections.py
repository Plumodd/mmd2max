"""Hand reference vectors and per-segment section tests. No Max or PMX required."""
import csv
import math
import unittest

from mmd2max import export_obj


class HandSectionTests(unittest.TestCase):
    def test_palm_aim_keeps_original_pivots(self):
        for side, sign in (("L", 1), ("R", -1)):
            names = ["Hand", "Finger0", "Finger1", "Finger2", "Finger3", "Finger4"]
            mapping = {100 + n: f"Bip001 {side} {name}" for n, name in enumerate(names)}
            indices = {100 + n: n for n in range(len(names))}
            heads = [(0, 0, 0), (sign, -4, 0)] + [(sign * 6, y, 0) for y in (-3, -1, 1, 3)]
            tails = [heads[1]] + [(sign * 7, 0, 0)] * 5
            before = list(heads)
            rest = tails[1:]
            export_obj._aim_palms(heads, tails, mapping, indices)
            self.assertEqual(tails[0], (sign * 6, 0, 0))
            self.assertEqual(tails[1:], rest)
            self.assertEqual(heads, before)

    def test_sparse_or_collapsed_knuckles_keep_existing_tail(self):
        mapping = {0: "Bip001 L Hand", 1: "Bip001 L Finger0", 2: "Bip001 L Finger1"}
        heads = [(0, 0, 0), (1, -4, 0), (4, 0, 0), (-4, 0, 0)]
        for count in (3, 4):
            tails = [(3, 0, 0)] * count
            if count == 4:
                mapping[3] = "Bip001 L Finger2"
            export_obj._aim_palms(heads, tails, mapping, {k: k for k in mapping})
            self.assertEqual(tails[0], (3, 0, 0))

    def _sections(self, scale=1.0, links=3, sparse_tip=False):
        heads = [(2 * j, 0, 0) for j in range(links)]
        tails = [(2 * j + 2, 0, 0) for j in range(links)]
        mapping = {i + 7: "Bip001 L Finger" + name
                   for i, name in enumerate(("1", "11", "12")[:links])}
        positions = []
        weights = []
        for j, radius in enumerate((0.8, 0.6, 0.4)[:links]):
            if sparse_tip and j == links - 1:
                continue
            for k in range(12):
                a = math.pi * k / 6
                positions.append(((2 * j + 1) / scale, radius * math.sin(a) / scale,
                                  radius * math.cos(a) / scale))
                weights.append([(j, 1.0)])
        # Simulate a dense nearby finger moving with another bone.
        positions.extend([(3.0 / scale, 1.95 / scale, 0)] * 100)
        weights.extend([[(30, 1.0)]] * 100)
        lines, count = export_obj._width_rows(scale, {7 + i: i for i in range(links)},
                                               heads, tails, mapping, positions, weights)
        rows = list(csv.DictReader(lines, delimiter="\t"))
        self.assertEqual(count, len(rows))
        return rows

    def test_mid_and_tip_have_distinct_widths_and_only_tip_sets_length(self):
        rows = self._sections()
        self.assertEqual([r["width"] for r in rows], ["1.6000", "1.2000", "0.8000"])
        self.assertEqual([r["palm_len"] for r in rows], ["", "", "2.0000"])
        self.assertEqual(rows, self._sections(scale=7.25))

    def test_sparse_tip_uses_middle_not_first(self):
        rows = self._sections(sparse_tip=True)
        self.assertEqual([r["width"] for r in rows], ["1.6000", "1.2000", "1.2000"])

    def test_two_link_rig(self):
        rows = self._sections(links=2)
        self.assertEqual([r["palm_len"] for r in rows], ["", "2.0000"])

    def test_loose_sleeve_does_not_set_palm_length(self):
        pts = [(x * 0.1, 0, 0) for x in range(-100, 60)]
        span = export_obj._palm_span(pts, 1, (0, 0, 0), (6, 0, 0))
        self.assertAlmostEqual(span, 6.0)


if __name__ == "__main__":
    unittest.main()
