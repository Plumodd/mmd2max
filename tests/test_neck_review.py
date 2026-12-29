from mmd2max import export_obj
import unittest


class TestNeckReview(unittest.TestCase):
    def test_neck_warning_only_for_missing_or_inverted_neck(self):
        for links in (1, 2, 3):
            for z in (None, 100, 125, 120):
                with self.subTest(links=links, z=z):
                    top = "Bip001 Spine" + (str(links - 1) if links > 1 else "")
                    targets = {0: top, 1: "Bip001 Head"}
                    heads = [(0, 0, 100), (0, 0, 125)]
                    if z is not None:
                        targets[2] = "Bip001 Neck"
                        heads.append((0, 0, z))
                    before = list(heads)
                    note = export_obj._neck_warning(heads, targets, {k: k for k in targets})
                    self.assertEqual(note is None, z == 120)
                    self.assertEqual(before, heads)

    def test_no_body_no_warning(self):
        self.assertIsNone(export_obj._neck_warning([], {}, {}))


if __name__ == "__main__":
    unittest.main()
