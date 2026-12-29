"""Windows 下用隐藏的 Tk 控件验证小屏布局，不启动 Max 或执行导出。"""
from contextlib import contextmanager
import sys
import unittest


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


@unittest.skipUnless(sys.platform == "win32", "仅测 Windows 版 Tk 布局")
class GuiLayoutTests(unittest.TestCase):
    @contextmanager
    def window(self, scale=1, minimum=False):
        from tools.gui import App

        errors = []

        class Hidden(App):
            def winfo_screenwidth(self):
                return 1366

            def winfo_screenheight(self):
                return 768

            def geometry(self, newGeometry=None):
                if newGeometry:
                    self.request = tuple(map(int, newGeometry.split("+")[0].split("x")))
                return super().geometry(newGeometry)

            def _build_ui(self):
                self.withdraw()  # 在首次 update_idletasks 前隐藏，测试不抢焦点。
                self.tk.call("tk", "scaling", 96 * scale / 72)
                super()._build_ui()
                self.nb.select(self.preview_frame)
                width, height = self.minsize() if minimum else self.request
                self.wm_geometry(f"{width}x{height}")
                # 隐藏的顶层窗口不会收到窗口管理器的实际尺寸通知。
                self.event_generate("<Configure>", width=width, height=height)
                self.update()

            def report_callback_exception(self, exc_type, exc, tb):
                errors.append(exc)

        app = Hidden()
        try:
            self.assertEqual(app.state(), "withdrawn")
            self.assertLessEqual(app.request[0], 1366 - 24)
            self.assertLessEqual(app.request[1], 768 - 95)
            yield app
            self.assertEqual(errors, [])
        finally:
            for job in app.tk.splitlist(app.tk.call("after", "info")):
                app.after_cancel(job)
            app.destroy()

    def test_controls_and_scrolling(self):
        for scale, minimum in ((1, False), (1, True), (1.25, False), (1.5, True), (2, False)):
            with self.subTest(scale=scale, minimum=minimum), self.window(scale, minimum) as app:
                for widget in descendants(app):
                    if widget.winfo_class() in {"TButton", "TCheckbutton", "TRadiobutton",
                                                 "TEntry", "TSpinbox", "TLabel"}:
                        self.assertGreaterEqual(widget.winfo_width(), widget.winfo_reqwidth(), str(widget))
                        self.assertGreaterEqual(widget.winfo_height(), widget.winfo_reqheight(), str(widget))
                self.assertGreater(app.canvas.winfo_height(), 100)
                for widget in (app.actions, app.status_label.master):
                    self.assertLessEqual(widget.winfo_y() + widget.winfo_height(), app.winfo_height())
                pane = app.param_canvas
                if pane.yview()[1] < 1:
                    pane.event_generate("<MouseWheel>", delta=-120)
                    self.assertGreater(pane.yview()[0], 0)
                    button = next(w for w in descendants(app.param_fields)
                                  if w.winfo_class() == "TButton" and w.cget("text") == "钉住为基准")
                    button.event_generate("<FocusIn>")
                    top = button.winfo_rooty() - app.param_fields.winfo_rooty()
                    self.assertGreaterEqual(top, pane.canvasy(0))
                    self.assertLessEqual(top + button.winfo_height(), pane.canvasy(pane.winfo_height()))
                    pane.yview_moveto(1)
                end = app.base_label.winfo_y() + app.base_label.winfo_height()
                self.assertLessEqual(end, pane.canvasy(pane.winfo_height()))

    def test_validation_actions_and_metrics(self):
        with self.window(minimum=True) as app:
            self.assertIsNone(app._checked())
            self.assertIn("选择 PMX", app.status_var.get())
            app.path_var.set(__file__)  # 手动比例时不解析模型
            app.auto_scale_var.set(False)
            app.min_weight_var.set("nan")
            self.assertIsNone(app._checked())
            self.assertIn("有限数字", app.status_var.get())
            app.min_weight_var.set("0")
            app.mode_var.set("humanoid")
            app.accessory_var.set("hierarchy")
            options = app._checked()[2]
            self.assertTrue(options["humanoid_only"])
            self.assertEqual(options["accessory_parent"], "hierarchy")
            for lock in (True, False):
                app._set_job(lock)
                for widget in (app.btn_export, app.btn_ms, app.btn_max, *app.job_locks):
                    self.assertEqual(widget.instate(["disabled"]), lock)
            app._fill_table([("网格", "顶点", 12345, "12,345")], {"顶点": 12500})
            row, = app.tree.get_children()
            self.assertEqual(app.tree.item(row, "text"), "网格")
            self.assertEqual(app.tree.set(row), {"name": "顶点", "value": "12,345",
                                                 "base": "12500", "delta": "▼155"})

    def test_long_labels_preserve_preview(self):
        with self.window(2, minimum=True) as app:
            height = app.canvas.winfo_height()
            app.bone_label.set("左手辅助骨" * 60)
            app.update()
            self.assertEqual(app.canvas.winfo_height(), height)
            box, scroll = app.bone_details.winfo_children()
            self.assertEqual(box.get("1.0", "end-1c"), app.bone_label.get())
            self.assertTrue(scroll.winfo_manager())
            box.yview_moveto(1)
            self.assertEqual(box.yview()[1], 1)
            app.preview = dict(heads=[(0, 0, 0)], tails=[(2, 2, 3)], kinds=["biped"],
                               mesh=[], max_parent=[-1], dropped=[], body_height=160, body_depth=75)
            app.view_var.set("顶视")
            app._draw_preview()
            left, top, right, bottom = app.canvas.bbox("hud")
            self.assertGreaterEqual(min(left, top), 0)
            self.assertLessEqual(right, app.canvas.winfo_width())
            self.assertLessEqual(bottom, height)
            self.assertEqual(len(app.pick_lines), 1)
