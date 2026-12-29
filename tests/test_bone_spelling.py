"""Spelling normalization must apply to all configured names, with no substring guess."""
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from mmd2max import semantic


def rig(names):
    return NS(bones=[NS(name=name, name_en="", flags=0, parent_index=i-1,
                        position=(0, 80 + 7*i, 0)) for i, name in enumerate(names)])


class TestBoneSpelling(unittest.TestCase):
    def test_all_configured_names_share_one_fallback(self):
        m = rig([" 腰 ", "上半身", "上半身３", "上半身２", " 首", "頭 ", "　左足",
                 "左ひざ ", " 右腕 ", "右親指0", " 右人差指1 "])
        mapping, missing, _ = semantic.biped_targets(m)
        self.assertEqual(semantic.humanoid_kept_indices(m)[0], list(range(len(m.bones))))
        self.assertEqual(semantic.authored_spine_chain(m), (1, 2, 3))
        self.assertEqual(mapping[2], "Bip001 Spine1")
        self.assertEqual(mapping[6], "Bip001 L Thigh")
        self.assertEqual(mapping[8], "Bip001 R UpperArm")
        self.assertEqual(mapping[9], "Bip001 R Finger0")
        self.assertEqual(mapping[10], "Bip001 R Finger1")
        self.assertNotIn("LEG_LOWER_L", missing)

    def test_aliases_accept_case_and_spacing_but_reject_accessories(self):
        defs = semantic.load_config_definitions()
        defs = {sid: dict(entry) for sid, entry in defs.items()}
        for sid, alias in (("SPINE_1", "Upper body"), ("ARM_UPPER_L", "Left upper arm"),
                           ("HEAD", "Head"), ("NECK", "Neck")):
            defs[sid]["aliases"] = [alias]
        m = rig(["腰", "UPPER_BODY", "Neck", "頭", "LEFT.Upper-Arm", "HeadBand",
                 "Left upper arm DONOR", "Necklace", "左足D", "上半身3補助"])
        with patch.object(semantic, "load_config_definitions", return_value=defs):
            mapping, _, _ = semantic.biped_targets(m)
            self.assertEqual(set(mapping), {0, 1, 2, 3, 4})
            self.assertEqual(mapping[4], "Bip001 L UpperArm")

    def test_configured_exact_names_win_over_an_ambiguous_fold(self):
        names = semantic._name_to_sid({"A": {"ja": "BONE_1"}, "B": {"ja": "Bone.1"}})
        self.assertEqual(names.get("BONE_1"), "A")
        self.assertEqual(names.get("Bone.1"), "B")
        self.assertIsNone(names.get("bone-1"))
        self.assertIsNone(names.get("Bone.1x"))


if __name__ == "__main__":
    unittest.main()
