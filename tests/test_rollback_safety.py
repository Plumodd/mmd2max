"""离线检查可选的 Biped .fig 回滚路径，不启动 Max。"""
from pathlib import Path
import re
import unittest

from mmd2max import targets
from tools.check_ms import strip_comments


SCRIPT = strip_comments(
    (Path(__file__).resolve().parents[1] / "scripts" / "max_import_obj.ms")
    .read_text(encoding="utf-8-sig")
)


def body(name):
    block = SCRIPT.split("fn mmd2max" + name + " ", 1)[1].split("\nfn ", 1)[0]
    return " ".join(block.split())


class RollbackSafetyTests(unittest.TestCase):
    def ordered(self, source, *steps):
        pos = 0
        for step in steps:
            start = source.find(step, pos)
            self.assertGreaterEqual(start, 0, f"缺少步骤或执行顺序错误 {step}")
            pos = start + len(step)

    def test_save_uses_fresh_file_and_never_overwrites_existing_baseline(self):
        self.ordered(body("FigPath"), "token = genGUID", 'tag + "_" + token + ".fig"')
        op = body("FigOp")
        self.ordered(op, "ctrl.figureMode != true do return false",
                     "if modeFlag do", "if doesFileExist figPath do throw",
                     "biped.saveFigFile ctrl figPath", "if resultState == false do return false",
                     "if not (doesFileExist figPath) do return false",
                     "if not ((getFileSize figPath) > 0) do return false",
                     "if not modeFlag do resultState = biped.loadFigFile ctrl figPath",
                     "resultState != false and ctrl.figureMode == true")
        self.assertNotRegex(op, r"\bfigureMode\s*=(?!=)|mmd2maxFigureMode|deleteFile")
        self.assertIn("deleteFile figPath", body("FigRelease"))
        self.assertNotIn("deleteFile figPath", body("RollbackSelfTest"))
        self.assertNotIn("deleteFile rbFig", body("BuildBiped"))

    def test_self_test_cannot_perturb_before_save_or_skip_restore_on_read_error(self):
        src = body("RollbackSelfTest")
        self.ordered(src, 'mmd2maxFigPath "selftest"', "mmd2maxFigOp bipRoot figPath true",
                     "if not savedOp do throw", "mmd2maxFigVerify bipRoot limbs figPath marks0",
                     "try ( mmd2maxScaleBoneAxis", "catch ( pertError =",
                     "mmd2maxFigOp bipRoot figPath false", "if not loadOp do throw",
                     "mmd2maxFigVerify bipRoot limbs figPath marks0", "mmd2maxFigRelease figPath",
                     "if pertError != undefined do throw")
        self.assertEqual(src.count("mmd2maxScaleBoneAxis"), 1)
        self.assertNotIn("return", src)

    def test_foot_reach_requires_valid_save_and_checks_restore_before_resnap(self):
        src = body("BuildBiped").split("if MMD2MAX_FOOTREACH do", 1)[1]
        self.ordered(src, "if MMD2MAX_ROLLBACK do", 'mmd2maxFigPath "foot"',
                     "mmd2maxFigOp root rbFig true", "if not rbSaveOk do throw",
                     "mmd2maxFigVerify root limbs rbFig rbMarks", "mmd2maxFitBoneReach",
                     "if rbWorse > 0 then", "mmd2maxFigOp root rbFig false",
                     "if not rbLoad do throw", "mmd2maxFigVerify root limbs rbFig rbMarks",
                     '"foot_restored"', "mmd2maxFigRelease rbFig", "mmd2maxToeSnapBack")

    def test_missing_bones_and_wrong_pose_abort_even_if_load_did_not_throw(self):
        src = body("FigVerify")
        self.ordered(src, "baseline.count == 0 or currentMarks.count != baseline.count do throw",
                     "baseline[i][1] != currentMarks[i][1] do throw",
                     "currentMarks[i][5] == undefined do throw", "mmd2maxMarkGap",
                     "for k = 1 to 4 do", "if k == 4 then tolDeg else tolCm",
                     "if not (gap[k] >= 0.0 and gap[k] <= limit) do throw")
        for name, expected in (("tolCm", targets.ROLLBACK_TOL_CM),
                               ("tolDeg", targets.ROLLBACK_TOL_DEG)):
            match = re.search(rf"\blocal {name} = ([0-9.]+)\b", src)
            self.assertIsNotNone(match)
            self.assertEqual(float(match[1]), expected)


if __name__ == "__main__":
    unittest.main()
