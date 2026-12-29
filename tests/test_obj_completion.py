"""只复核装配进程写出的文件，不启动 3ds Max。"""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


@unittest.skipUnless(sys.platform == "win32", "obj_run 依赖 Win32")
class ObjCompletionTests(unittest.TestCase):
    def setUp(self):
        from tools import obj_run
        self.driver = obj_run
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.scene = self.base / "模型.max"
        self.scene.write_bytes(b"scene")
        self.marker = self.base / "模型.success.json"
        self.marker.write_text(json.dumps(
            {"success": True, "output": str(self.scene)}, ensure_ascii=False),
            encoding="utf-8-sig")
        self.log = self.base / "模型_objrun.log"
        self.log.write_text("装配收尾完成 MMD2MAX_DONE（保存及后置步骤已结束）", encoding="utf-8")

    def result(self, dialog=False):
        with patch.object(self.driver, "log"):
            return self.driver.result_code(self.base, "模型", dialog_seen=dialog)

    def test_saved_and_finished(self):
        self.assertEqual(0, self.result())

    def test_dialog_or_late_error_overrides_saved_scene(self):
        self.assertEqual(3, self.result(dialog=True))
        self.marker.with_suffix(".json.error.txt").write_text("error", encoding="utf-8")
        self.assertEqual(4, self.result())

    def test_invalid_marker(self):
        for data in ("", "{", "[]", json.dumps({"success": False, "output": str(self.scene)}),
                     json.dumps({"success": True, "output": "other.max"})):
            with self.subTest(data=data):
                self.marker.write_text(data, encoding="utf-8")
                self.assertEqual(6, self.result())

    def test_missing_or_empty_scene(self):
        self.scene.write_bytes(b"")
        self.assertEqual(6, self.result())
        self.scene.unlink()
        self.assertEqual(6, self.result())

    def test_stale_scene_and_incomplete_log(self):
        self.log.write_text("OBJ: C:/MMD2MAX_DONE/model.obj", encoding="utf-8")
        self.assertEqual(5, self.result())
        self.log.unlink()
        self.assertEqual(5, self.result())
        self.marker.unlink()
        self.assertEqual(5, self.result())
