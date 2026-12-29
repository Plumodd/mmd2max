"""验证装配时间轴和 MAXScript 的读数归属，不启动 3ds Max。"""
from pathlib import Path
import re
import unittest

from mmd2max import passes, verdicts
from tools.check_ms import strip_comments


SCRIPT = strip_comments(
    (Path(__file__).resolve().parents[1] / "scripts" / "max_import_obj.ms")
    .read_text(encoding="utf-8-sig")
)


def timeline(*, morph=True, skin=True, early_hinge=False, late_morph=False):
    """只为相关段落放入检查值，其余必经步骤保留收工行。"""
    rows = []

    def add(phase, check, subject="-", actual="1"):
        rows.append(dict(phase=phase, check=check, subject=subject, actual=actual))

    def add_morph():
        add("morpher", "built")
        add("pass", "ran", "morpher_build")

    for step in passes.PASSES:
        if step.optional:
            continue
        if step.id == "converge":
            add("converge", "dir_over", "1", "0")
            add("converge", "exit_reason", actual="gate")
            add("converge", "iters")
            add("converge", "gate_satisfied", actual="true")
        if step.id == ("leg_hinge" if early_hinge else "foot_chain_check"):
            add("leg_hinge", "z_dot_bodyRight", "Bip001 L Thigh")
            add("leg_hinge", "angle_deg", "Bip001 L Thigh", "0.08")
            add("leg_hinge", "foot_forward", "Bip001 L Foot")
        add("pass", "ran", step.id)
        if step.id == "accessory_build":
            if morph and not late_morph:
                add_morph()
            if skin:
                add("mesh", "vertex_count")
                add("pass", "ran", "skin_apply")
                add("skin_rb", "verts_read")
                add("pass", "ran", "skin_verify")
            if morph and late_morph:
                add_morph()
    return rows


class PassOrderTests(unittest.TestCase):
    def test_final_hinge_readings_belong_to_foot_chain(self):
        start = SCRIPT.index('mmd2maxReport "pass" "ran" "figure_exit"')
        end = SCRIPT.index('mmd2maxReport "pass" "ran" "foot_chain_check"')
        reports = list(re.finditer(r'mmd2maxReport\s+"leg_hinge"\s+"([^"]+)"', SCRIPT))
        keys = [hit.group(1) for hit in reports]
        self.assertCountEqual(keys, ["z_dot_bodyRight", "foot_forward", "angle_deg"])
        self.assertEqual(set(keys), {k for p, k in verdicts.CHANNELS if p == "leg_hinge"})
        for hit in reports:
            self.assertTrue(start < hit.start() < end, hit.group(1))
            self.assertEqual(passes.authors_of("leg_hinge", hit.group(1)), ("foot_chain_check",))
        self.assertLess(SCRIPT.rindex("mmd2maxLegHingeFix "), start)

    def test_initial_hinge_readings_become_stale(self):
        problems = passes.audit(timeline(early_hinge=True))
        self.assertTrue(any("STALE" in p and "leg_hinge" in p for p in problems), problems)
        self.assertTrue(any("leg_hinge/angle_deg" in p and "foot_chain_check" in p
                            for p in problems), problems)

    def test_face_and_knee_morphers_below_skin(self):
        main = SCRIPT.split("fn mmd2maxMain =", 1)[1]
        self.assertLess(main.index("mmd2maxBuildMorpher "), main.index("mmd2maxApplySkin "))
        apply_skin = SCRIPT.split("fn mmd2maxApplySkin ", 1)[1].split("\nfn ", 1)[0]
        self.assertLess(apply_skin.index("mmd2maxInstallKneePoses "), apply_skin.index("Skin()"))
        problems = passes.audit(timeline(late_morph=True))
        self.assertTrue(any("skin_apply" in p and "morpher_build" in p for p in problems),
                        problems)

    def test_optional_morph_and_skin_combinations(self):
        for morph in (True, False):
            for skin in (True, False):
                with self.subTest(morph=morph, skin=skin):
                    self.assertEqual([], passes.audit(timeline(morph=morph, skin=skin)))


class GateReadingTests(unittest.TestCase):
    def test_maxscript_exits_as_soon_as_direction_fit_passes(self):
        # MAXScript 里单独一行 break 只会读取变量，达标后仍然会继续摆骨。
        start = SCRIPT.index("for passNo = 1 to MMD2MAX_CONVERGE_MAX")
        end = SCRIPT.index('local gateHit =', start)
        self.assertRegex(
            SCRIPT[start:end],
            r'if\s+\(mmd2maxConvergeGate\s+sc\[1\]\)\s+do\s+'
            r'\(\s*convergeExit\s*=\s*"gate"\s+exit\s*\)',
        )

    def check_gate(self, *, iters="3", reason="gate", satisfied="true",
                   first="4", second="3", last="0"):
        rows = [
            dict(phase="converge", check=check, subject=subject, actual=value)
            for check, subject, value in (
                ("iters", "-", iters), ("exit_reason", "-", reason),
                ("gate_satisfied", "-", satisfied), ("dir_over", "1", first),
                ("dir_over", "2", second), ("dir_over", "3", last),
            ) if value is not None
        ]
        rows.append(dict(phase="pass", check="ran", subject="converge", actual="1"))
        return passes.audit_gate(rows)

    def test_stops_on_first_zero_direction_count(self):
        self.assertEqual([], self.check_gate(iters="1", first="0", second=None, last=None))
        self.assertEqual([], self.check_gate(iters="2", second="0", last=None))
        # 0 → 0 → 0 的最后一遍也达标，仍应检出多跑的两遍。
        self.assertTrue(self.check_gate(first="0", second="0"))
        self.assertTrue(self.check_gate(first=None))
        self.assertTrue(self.check_gate(second="1.5"))
        self.assertTrue(self.check_gate(second="0", reason="ceiling", satisfied="false", last="2"))

    def test_accepts_both_valid_last_iteration_outcomes(self):
        self.assertEqual([], self.check_gate(iters="3.0"))
        self.assertEqual([], self.check_gate(reason="ceiling", satisfied="false", last="2"))

    def test_rejects_non_integer_and_non_finite_counts(self):
        for value in ("3.9", "3.0000000000000001", "1e999", "nan", "inf", "-inf", "0"):
            with self.subTest(iters=value):
                self.assertTrue(self.check_gate(iters=value))
        for value in (None, "-1", "0.1", "nan", "inf", "1e-999"):
            with self.subTest(last=value):
                self.assertTrue(self.check_gate(last=value))

    def test_flag_and_last_direction_count_must_agree_with_exit(self):
        self.assertTrue(self.check_gate(satisfied="false"))
        self.assertTrue(self.check_gate(last="1"))
        self.assertTrue(self.check_gate(reason="ceiling", satisfied="false"))
        self.assertTrue(self.check_gate(reason="ceiling", last="1"))
