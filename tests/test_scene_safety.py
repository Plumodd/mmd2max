"""Automated assembly must never operate on the user's other 3ds Max sessions."""
import contextlib
import io
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mmd2max.knee_contact import HEADER
from tools import obj_run, uia_dialog


TEMPLATE = (Path(__file__).resolve().parents[1] / "scripts" / "max_import_obj.ms").read_text(encoding="utf-8")


class StartupTests(unittest.TestCase):
    def test_unknown_flags_and_non_file_stems_never_reach_export(self):
        for tail in (["file", "--man"], ["file", "--gen-only", "--quit"],
                     ["file", "--manual", "--quit"], ["file", "--gen-only", "--manual"],
                     [".."], ["../temp"], ["X:bad"], ["a\tb"], [r"one\two"], ["."], ["a "],
                     ["file", "--physics-extra"]):
            with self.subTest(tail=tail), patch.object(sys, "argv", ["obj_run", ".", *tail]), \
                    patch.object(obj_run.console, "adopt_utf8_console"), patch.object(obj_run, "log"), \
                    patch.object(obj_run, "build_script") as build, contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    obj_run.main()
                self.assertEqual(caught.exception.code, 2)
                build.assert_not_called()

    def test_dialog_requires_process_and_exact_allowlist_pair(self):
        with patch.object(uia_dialog.subprocess, "run") as run:
            for pid, name, button in [(0, "Heads Up", "Continue"), (None, "Heads Up", "Continue"),
                                      (True, "Heads Up", "Continue"), (42, "Startup Failure", "Continue"),
                                      (42, "Heads Up", "Restore Factory Settings"), (42, "*", "Continue")]:
                with self.subTest(pid=pid, name=name, button=button):
                    ok, result = uia_dialog.invoke_safe_button(name, button, pid=pid)
                    self.assertFalse(ok)
                    self.assertTrue(result["error"])
            run.assert_not_called()
            run.return_value = SimpleNamespace(stdout="NO_WINDOW\n", returncode=0)
            self.assertFalse(uia_dialog.invoke_safe_button("Heads Up", "Continue", pid=420)[0])
            env = run.call_args.kwargs["env"]
            self.assertEqual(env["MMD2MAX_OWNER_PID"], "420")
            self.assertEqual(env["MMD2MAX_CLICK"], "1")
            self.assertIn("$found -eq 1 -and $targets.Count -eq 1", uia_dialog._PS)

    def test_noninteractive_reset_cannot_clear_a_dirty_named_or_occupied_scene(self):
        section = TEMPLATE.split("fn mmd2maxPrepareScene =", 1)[1].split("resetMaxFile #noPrompt", 1)[0]
        for guard in ("objects.count == 0", 'maxFileName == ""', "not (getSaveRequired())",
                      "if not fresh", "MMD2MAX_SCENE_IN_USE", "queryBox", "MMD2MAX_AUTO_CFG",
                      "fresh and autoSession and not (mmd2maxIsInteractive())"):
            self.assertIn(guard, section)
        self.assertIn("global MMD2MAX_AUTO_EXIT_ARMED = false", TEMPLATE)
        self.assertIn("if not MMD2MAX_AUTO_EXIT_ARMED do return true", TEMPLATE)
        self.assertEqual(2, TEMPLATE.count("if not mmd2maxKeepOpen() do"))

    def test_alpha_uses_an_independent_bitmap_and_the_alpha_channel(self):
        body = TEMPLATE.split("fn mmd2maxBindBitmapAlpha ", 1)[1].split("fn mmd2maxImportObj", 1)[0]
        for guard in ("sourceBitmap.hasAlpha", "getProperty sm mapSlot != undefined",
                      "local alphaTex = copy tex", "alphaTex.alphaSource = 0",
                      "alphaTex.monoOutput = 1", "sm.cutout_map_on = true", "sm.opacityMapEnable = true"):
            self.assertIn(guard, body)
        self.assertNotIn("sm.transparency =", body)
        self.assertIn("if mmd2maxBindBitmapAlpha sm tex", TEMPLATE)


class PoseTableTests(unittest.TestCase):
    def test_valid_range_and_invalid_pose_rows(self):
        good = "L\t1\t2\t3\t12\t30\t47\t4\t1.0\t0\t-0.01"
        obj_run._validate_knee_rows([good], 5)
        for field, value in ((0, "X"), (3, "2"), (4, "-1"), (5, "49"), (6, "nan"),
                             (7, "5"), (7, "-1"), (7, "1.5"), (9, "inf"), (9, "-1e99")):
            row = good.split("\t")
            row[field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                obj_run._validate_knee_rows(["\t".join(row)], 5)
        for row in (good, good.replace("12", "11"), good.replace("1\t2", "8\t2")):
            with self.subTest(row=row), self.assertRaises(ValueError):
                obj_run._validate_knee_rows([good, row], 5)

    def test_reject_invalid_table_before_publishing(self):
        with TemporaryDirectory() as d:
            base = Path(d)
            (base / "x_knee_poses.tsv").write_text(HEADER + "\nR\t1\t2\t3\t0\t30\t47\t0\t0\tNaN\t0\n",
                                                   encoding="utf-8")
            with self.assertRaises(SystemExit):
                obj_run._prepare_knee_poses(base, "x", {"knee_pose_rows": "1"}, 1)
            self.assertFalse((base / "knee_poses.tsv").exists())
            for data in ("0\tNaN", "1\t-0.1", "2\t0", "0\t1.2", "0\t0\n0\t1"):
                with self.subTest(data=data):
                    (base / "x_joint_blend.tsv").write_text("vertex_index\tdq_weight\n" + data + "\n",
                                                            encoding="utf-8")
                    with self.assertRaises(SystemExit):
                        obj_run._prepare_joint_blend(base, "x", {"joint_blend_count": str(len(data.splitlines()))}, 2)
                    self.assertFalse((base / "joint_blend.tsv").exists())
