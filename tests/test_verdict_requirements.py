"""Validate report coverage and shell failures without launching 3ds Max."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from mmd2max import passes, targets, verdicts
from tools import check_verdicts


def specification(**options):
    params = dict(model="fixture", config="unpriced", vertex_count=3, limbs=[],
                  skin_expect=verdicts.FIXTURE_SKIN_EXPECT, widths=[],
                  bones=verdicts.parse_table(verdicts.FIXTURE_BONES)[1],
                  biped_map=verdicts.parse_table(verdicts.FIXTURE_BIPED_MAP)[1],
                  morph_count=0, skin=False, shot=False, physics=None)
    return verdicts.build_spec(**dict(params, **options))


def sample(spec, iters=1, finish=False):
    """Synthetic successful report in the actual Max pass order."""
    rows = []
    for phase, check, subject, expected, _, _, when in spec:
        required = when == "always"
        if phase == "pass":
            required |= not passes.BY_ID[subject].optional or (finish and subject == "finish_pose")
        if phase == "converge" and subject.isdecimal():
            required = int(subject) <= iters
        if phase in ("pose_end", "rotate_end"):
            required = finish
        if not required:
            continue
        actual = expected or "0"
        if phase == "converge":
            actual = {"iters": str(iters), "exit_reason": "gate", "gate_satisfied": "true",
                      "dir_over": "0" if subject == str(iters) else "2"}.get(check, actual)
        rows.append(dict(phase=phase, check=check, subject=subject, actual=actual))
    return [tuple(r[k] for k in verdicts.REPORT_HEADER) for r in passes.report_order(rows)]


class VerdictRequirements(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)

    def check(self, spec, report, expected=0):
        (self.base / verdicts.SPEC_NAME).write_text(verdicts.spec_text(spec), encoding="utf-8")
        lines = ["\t".join(row) for row in [verdicts.REPORT_HEADER, *report]]
        (self.base / verdicts.REPORT_NAME).write_text("\n".join(lines) + "\n", encoding="utf-8")
        code, messages = check_verdicts.check(self.base)
        self.assertEqual(code, expected, messages[:4])
        return (self.base / check_verdicts.CHECK_NAME).read_text(encoding="utf-8")

    def test_found_files_do_not_compensate_for_missing_alpha(self):
        spec = specification(bitmap_slots=3, alpha_slots=2)
        report = sample(spec)
        self.check(spec, report)
        for key, value in [("bitmap_slots", "2"), ("alpha_bound", "1"),
                           ("missing_files", "1"), ("failed_slots", "1")]:
            bad = [(*r[:3], value) if r[:2] == ("material", key) else r for r in report]
            self.assertIn("FAIL\tmaterial\t" + key, self.check(spec, bad, expected=1))

    def test_requested_passes_require_each_measurement(self):
        spec = specification(morph_count=3, shot=True, physics=verdicts.PhysicsExpectation(4, 2, 3, 4, 4))
        report = sample(spec)
        self.check(spec, report)
        for row in spec:
            if row[0] in ("morpher", "shot_rb", "physics_rb"):
                self.assertEqual(row[-1], "always", row)
        for key in (("pass", "ran", "morpher_build"), ("morpher", "with_name", "-"),
                    ("morpher", "with_target", "-"), ("pass", "ran", "shot_capture"),
                    ("shot_rb", "pixel_sampled", "-"), ("shot_rb", "distinct_colors", "front"),
                    ("shot_rb", "neck_box_lo", "x"), ("shot_rb", "tight_h_lo", "neck_front"),
                    ("physics_rb", "rigid_created", "-"), ("physics_rb", "world_worst_cm", "-"),
                    ("pass", "ran", "physics_build")):
            with self.subTest(key=key):
                cut = [r for r in report if r[:3] != key]
                result = self.check(spec, cut, expected=1)
                self.assertIn("FAIL\t" + "\t".join(key) + "\t", result)
        for phase in ("shot_rb", "morpher", "physics_rb"):
            with self.subTest(whole_phase=phase):
                self.check(spec, [r for r in report if r[0] != phase], expected=1)

    def test_disabled_passes_and_empty_physics_table(self):
        for physical in (None, verdicts.PhysicsExpectation(0, 0, 0, 0, 0)):
            with self.subTest(physics=physical):
                spec = specification(physics=physical)
                report = sample(spec)
                self.assertFalse(any(r[0] in ("shot_rb", "morpher", "physics_rb",
                                              "leg_hinge", "skin_rb") for r in report))
                self.assertEqual(("pass", "ran", "physics_build", "1") in report,
                                 physical is not None)
                self.check(spec, report)

    def test_final_hinge_requires_the_right_leg_and_respects_angle_limit(self):
        leg = {"parent_target": "Bip001 R Thigh", "child_target": "Bip001 R Calf",
               "desired_len": "36.382676", "mode": "leg"}
        spec = specification(limbs=[leg])
        key = ("leg_hinge", "angle_deg", "Bip001 R Thigh")
        self.assertIn((*key, str(targets.HINGE_TOL_DEG), "0", "max", "always"), spec)
        report = sample(spec)
        self.check(spec, report)  # exactly at the allowed limit
        for field in ("angle_deg", "z_dot_bodyRight"):
            self.check(spec, [r for r in report if r[:2] != ("leg_hinge", field)], expected=1)
        for value in ("28.2906", "-1", "nan", "-1e999"):
            with self.subTest(angle=value):
                self.check(spec, [(*key, value) if r[:3] == key else r for r in report], expected=1)

    def test_executed_iterations_and_finish_cannot_skip_readings(self):
        spec = specification()
        self.check(spec, sample(spec, iters=1))
        report = sample(spec, iters=3, finish=True)
        self.check(spec, report)
        for key in (("converge", "raised", "2"), ("converge", "place_sum_cm", "3"),
                    ("pose_end", "failed_nodes", "-"), ("rotate_end", "not_improved", "-")):
            with self.subTest(key=key):
                self.check(spec, [r for r in report if r[:3] != key], expected=1)

    def test_duplicate_measurement_and_nonfinite_limits_cannot_pass(self):
        spec = specification(skin=True)
        report = sample(spec)
        index = next(i for i, r in enumerate(report) if r[:2] == ("skin_rb", "weight_err_max"))
        report.insert(index, (*report[index][:3], "1.0"))
        self.check(spec, report, expected=1)
        for kind, actual in (("min", "1e999"), ("max", "-inf"), ("gate", "nan")):
            row = dict(kind=kind, expected="1", tol="0")
            self.assertEqual(check_verdicts.grade(row, actual)[0], check_verdicts.FAIL)


class RegressionScripts(unittest.TestCase):
    def test_stage_exit_status_and_selected_options(self):
        if os.name == "nt":
            git = shutil.which("git")
            bash = Path(git).resolve().parents[1] / "bin" / "bash.exe" if git else None
        else:
            bash = shutil.which("bash")
        if not bash or not Path(bash).is_file():
            self.skipTest("Bash unavailable")
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for script in ("regress_nophys.sh", "regress_phys.sh"):
                shutil.copyfile(repo / script, root / script)
            # Isolated script copies with no real tools. BASH_ENV also applies to the physics wrapper.
            (root / "stub.bash").write_bytes(
                b'python() {\n  local stage="${1##*/}"\n  shift\n  echo "STAGE $stage $*"\n'
                b'  if [[ "$stage" == "$FAIL_AT" ]]; then return 17; fi\n  return 0\n}\n')
            for mode in ("nophys", "phys"):
                for fail in ("run_model.py", "obj_run.py", ""):
                    with self.subTest(mode=mode, fail=fail):
                        env = dict(os.environ, FAIL_AT=fail, BASH_ENV="stub.bash", MMD2MAX_APP_DIR="out dir")
                        run = subprocess.run([str(bash), f"regress_{mode}.sh", "a b.pmx", "second.pmx"],
                                             cwd=root, env=env, text=True, capture_output=True, timeout=15)
                        self.assertEqual(run.returncode, 17 if fail else 0, (run.stdout, run.stderr))
                        self.assertEqual("ALL DONE" in run.stdout, not fail)
                        stages = [s for s in run.stdout.splitlines() if s.startswith("STAGE ")]
                        self.assertEqual(len(stages), 1 if fail == "run_model.py" else 2 if fail else 4)
                        for line in stages:
                            self.assertEqual("--physics" in line, mode == "phys")
                        if len(stages) > 1:
                            self.assertIn("obj_run.py out dir/test_runs/a b a b --shot", stages[1])
