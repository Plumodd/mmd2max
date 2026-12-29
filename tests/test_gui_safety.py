"""真实微型 PMX 和隐藏 Tk。所有 Max 操作、输入事件及对话框都用替身。"""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from tools import run_model

if __package__:
    from . import test_gui_layout as layout
    from .pmx_fixture import pmx_bytes
else:
    import test_gui_layout as layout
    from pmx_fixture import pmx_bytes


class ModelFixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "模型一.pmx"
        self.source.write_bytes(pmx_bytes())
        self.output = self.root / "导出" / self.source.stem

    def convert(self, *flags):
        with patch.object(run_model.console, "adopt_utf8_console"), \
                patch.object(run_model.app_paths, "test_runs_dir", return_value=self.output.parent), \
                patch.object(run_model.subprocess, "call", return_value=0) as invoke, \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(run_model.main(["tool", str(self.source), *flags]), 0)
        self.assertIn("--gen-only", invoke.call_args.args[0])
        return json.loads((self.output / run_model.EXPORT_RECORD).read_text(encoding="utf-8"))


class ExportRecordTests(ModelFixture):
    def test_reject_flag_prefixes_before_output(self):
        for flag in ("--no-skin", "--phys", "--drop-guide"):
            with self.subTest(flag=flag), self.assertRaises(SystemExit) as error:
                self.convert(flag)
            self.assertEqual(error.exception.code, 2)
        self.assertFalse(self.output.exists())

    def test_cli_overwrite_requires_consent_only_for_different_source(self):
        original = self.convert()
        self.assertEqual(self.convert(), original)
        self.source = self.root / "同名" / self.source.name
        self.source.parent.mkdir()
        self.source.write_bytes(pmx_bytes(material="衣"))
        with patch.object(run_model.console, "adopt_utf8_console"), \
                patch.object(run_model.app_paths, "test_runs_dir", return_value=self.output.parent), \
                patch.object(run_model, "_convert") as convert, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(run_model.main(["tool", str(self.source)]), 1)
            convert.assert_not_called()
            self.assertIn("--overwrite", err.getvalue())
        self.assertNotEqual(self.convert("--overwrite")["origin"], original["origin"])

    def test_old_directory_can_be_upgraded_without_overwrite_flag(self):
        self.output.mkdir(parents=True)
        weights = self.output / f"{self.source.stem}_weights.tsv"
        weights.write_bytes(b"legacy")
        self.assertFalse(run_model.different_source(self.source, self.output))
        self.assertTrue(run_model.export_problem(self.source, self.output, {}))
        params = self.convert()["settings"]
        self.assertNotEqual(weights.read_bytes(), b"legacy")
        self.assertFalse(run_model.export_problem(self.source, self.output, params))

    def test_child_receives_absolute_application_directory(self):
        name = run_model.app_paths.APP_DIR_ENV
        with patch.dict(os.environ, {name: "shared export"}):
            self.assertEqual(run_model.child_env()[name], str(Path("shared export").resolve()))
            self.assertEqual(os.environ[name], "shared export")

    def test_source_path_content_parameters_and_missing_or_modified_inputs(self):
        record = self.convert("--height", "172", "--no-skin-enhance", "--min-weight", ".1")
        params = record["settings"]
        self.assertEqual(params["scale"], 172)
        self.assertFalse(params["enhance_skin"])
        self.assertEqual(params["min_weight"], .1)
        self.assertNotIn(str(self.root), str(record))
        self.assertNotIn(self.source.name, str(record))
        self.assertEqual(run_model.export_problem(self.source, self.output, params), "")
        for key in run_model.EXPORT_SETTINGS:
            with self.subTest(key=key):
                self.assertTrue(run_model.export_problem(self.source, self.output, dict(params, **{key: None})))
        other = self.root / "同名" / self.source.name
        other.parent.mkdir()
        other.write_bytes(self.source.read_bytes())
        self.assertTrue(run_model.different_source(other, self.output))
        self.assertTrue(run_model.export_problem(other, self.output, params))
        self.source.write_bytes(pmx_bytes(material="衣"))
        self.assertTrue(run_model.export_problem(self.source, self.output, params))
        self.source.write_bytes(other.read_bytes())
        weights = self.output / f"{self.source.stem}_weights.tsv"
        weights.write_bytes(b"partial")
        self.assertTrue(run_model.export_problem(self.source, self.output, params))
        weights.unlink()
        with self.assertRaises(FileNotFoundError):
            run_model.export_problem(self.source, self.output, params)

    def test_failed_reexport_invalidates_previous_record(self):
        params = self.convert()["settings"]
        digest = run_model.file_digest(self.source)
        with patch.object(run_model.export_obj, "export", side_effect=OSError("disk full")), \
                self.assertRaises(OSError):
            run_model.export_recorded(self.source, self.output, None, digest)
        self.assertTrue(run_model.export_problem(self.source, self.output, params))
        self.assertFalse((self.output / run_model.EXPORT_RECORD).exists())

    def test_ascii_model_alias_only_normalizes_material_reference(self):
        self.source = self.root / "Model.pmx"
        self.source.write_bytes(pmx_bytes())
        self.output = self.root / "导出" / self.source.stem
        params = self.convert()["settings"]
        obj = self.output / "Model.obj"
        content = obj.read_bytes()
        obj.write_bytes(content.replace(b"mtllib Model.mtl", b"mtllib model.mtl", 1))
        self.assertFalse(run_model.export_problem(self.source, self.output, params))
        obj.write_bytes(content + b"v 1 2 3\n")
        self.assertTrue(run_model.export_problem(self.source, self.output, params))


@unittest.skipUnless(sys.platform == "win32", "Windows GUI")
class GuiSafetyTests(ModelFixture):
    window = layout.GuiLayoutTests.window

    def prepare(self, app):
        app.path_var.set(str(self.source))
        app._cancel_preview()
        app.outdir_var.set(str(self.output))

    def test_cli_to_gui_and_changed_options(self):
        from tools import gui, obj_run
        self.convert()
        with self.window() as app, patch.object(app, "_run_script") as invoke, \
                patch.object(obj_run, "find_max_exe", return_value="mock 3dsmax.exe"), \
                patch.object(gui.messagebox, "askokcancel", return_value=False) as confirm:
            self.prepare(app)
            app.physics_var.set(True)
            app.shot_var.set(False)
            app._gen_ms()
            argv = invoke.call_args.args[0]
            self.assertIn("--gen-only", argv)
            self.assertIn("--physics", argv)
            self.assertNotIn("--shot", argv)
            self.assertIn(str(self.output), argv)
            app.enhance_skin_var.set(False)
            app._gen_ms()
            app._run_max()
            self.assertIn("重新导出", app.status_var.get())
            confirm.assert_not_called()
            self.assertEqual(invoke.call_count, 1)
            app.enhance_skin_var.set(True)
            (self.output / f"{self.source.stem}_phys.max").write_bytes(b"old")
            app._run_max()
            self.assertIn("覆盖", confirm.call_args.args[1])
            self.assertEqual(invoke.call_count, 1)

    def test_gui_does_not_overwrite_other_source_on_cancel(self):
        from tools import gui
        self.convert()
        other = self.root / "同名" / self.source.name
        other.parent.mkdir()
        other.write_bytes(pmx_bytes())
        with self.window() as app, patch.object(app, "_start_job") as start, \
                patch.object(gui.messagebox, "askokcancel", return_value=False) as confirm:
            self.prepare(app)
            app.path_var.set(str(other))
            app._export()
            confirm.assert_called_once()
            start.assert_not_called()

    def test_gui_export_and_replaced_source_with_preserved_timestamp(self):
        with self.window() as app:
            self.prepare(app)
            old = app._model(self.source)
            stat = self.source.stat()
            self.source.write_bytes(pmx_bytes(material="衣"))
            os.utime(self.source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            self.assertIsNot(app._model(self.source), old)
            app._export()
            deadline = time.monotonic() + 5
            while app.job_title and time.monotonic() < deadline:
                app.update()
                time.sleep(.01)
            self.assertFalse(app.job_title)
            self.assertTrue(app._require_export(*app._checked()), app.status_var.get())
            (self.output / run_model.EXPORT_RECORD).write_text("{", encoding="utf-8")
            self.assertFalse(app._require_export(*app._checked()))

    def test_paths_clear_baseline_and_cancel_stale_preview(self):
        from tools import gui
        with self.window() as app:
            self.prepare(app)
            app.outdir_var.set("relative dir")
            self.assertEqual(app._checked()[1], Path("relative dir").resolve())
            params = app._params(self.source)
            plan = gui.export_obj.build_plan(self.source, **params)
            app.shown_rows = {"顶点": 8}
            app._render(plan, gui.build_preview(plan), params, None, .1)
            app._pin_base()
            app._clear_base()
            first = app.tree.get_children()[0]
            self.assertEqual(app.tree.set(first, "base"), "8")
            old = app.token
            app.busy = True
            app.path_var.set("")
            app._kick()
            app.results.put((old, None, None, {}, "old error", 0.))
            app._drain_results()
            self.assertIn("选择 PMX", app.status_var.get())
            self.assertFalse(app.busy)
            self.assertIsNone(app.last_plan)
            self.assertFalse(app.tree.get_children())

    def test_delayed_close_and_locked_result_file(self):
        release = threading.Event()
        with self.window() as app, patch.object(app, "destroy") as destroy:
            def worker():
                release.wait(3)
                app.done_q.put((0,))

            app._start_job("写入", worker, Mock(side_effect=PermissionError("locked")))
            app._close()
            destroy.assert_not_called()
            release.set()
            deadline = time.monotonic() + 3
            while not destroy.called and time.monotonic() < deadline:
                app.update()
                time.sleep(.01)
            destroy.assert_called_once()
            self.assertIn("locked", app.status_var.get())
            self.assertFalse(app.job_title)

    def test_old_scene_marker_and_shots_excluded(self):
        with self.window() as app:
            scene = self.root / "旧.max"
            marker = scene.with_suffix(".success.json")
            shots = self.root / "shots"
            shots.mkdir()
            for p in (scene, marker, shots / "old.png"):
                p.write_bytes(b"old")
            before = app._round_files(scene)
            self.assertIn("未生成", app._max_report(scene, before, 2))
            self.assertNotIn("完成", app._max_report(scene, before, 0))
            for p in (scene, marker, shots / "new.png"):
                p.write_bytes(b"current")
            self.assertIn("截图 1 张", app._max_report(scene, before, 0))

    def test_keyboard_and_clipboard_failure(self):
        from tools import desktop
        with patch.object(desktop, "keybd_event") as send, \
                patch.object(desktop, "set_clipboard", return_value=False):
            self.assertFalse(desktop.paste_text("不会粘贴旧内容"))
            send.assert_not_called()
            desktop.press_keys("CTRL+V")
            self.assertEqual([(c.args[0], c.args[2]) for c in send.call_args_list],
                             [(17, 0), (86, 0), (86, 2), (17, 2)])
