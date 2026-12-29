"""mmd2max 图形界面：调参 -> 立刻看结果 -> 一键出 .max。

为什么值得有个 GUI：管线的旋钮（骨架模式 / min_weight / 附属骨策略 / scale）对结果的
影响，以前只能「改命令行 -> 跑一遍 -> 读日志」，而真正的验收要开 3ds Max，一次几分钟。
这里把 `build_plan()`（纯计算、不写盘）搬到面板上：动一下控件，右侧数字立刻重算；
只有按「导出」才落盘，只有按「跑 3ds Max」才启动 Max（且执行前会二次确认）。

用法：python tools/gui.py [model.pmx]
依赖：只用标准库 tkinter（本机没装 PySide6 / PyQt）。
"""
from __future__ import annotations

import contextlib
import ctypes
import io
import math
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font, messagebox, ttk

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mmd2max import app_paths, export_obj           # noqa: E402
from mmd2max.coords import convert_vec              # noqa: E402
from mmd2max.rig_inspect import hit_bones, inspect_bone, weight_color  # noqa: E402
from mmd2max.pmx import PMXError, load_pmx          # noqa: E402

if __package__:
    from . import run_model
else:
    import run_model

DEBOUNCE_MS = 200
MODES = ("useful", "full", "humanoid")
MODE_HINT = {
    "useful": "剔除 IK / 物理哑骨 / 表情骨，衣服头发裙摆作附属骨保留（推荐）",
    "full": "保留控制骨与辅助骨。只有带有效权重的骨骼会进入 Skin。",
    "humanoid": "只留标准人形骨，附属骨权重归并到最近祖先（骨架最干净，丢细节）",
}
ACCESSORY_HINT = {
    "nearest": "腰部独立骨链可上移至邻近脊柱。保留手指、肩饰和共用布面的原父级。",
    "hierarchy": "跟随 MMD 层级（动画归属与原作者一致，但可能浮在半空）",
}


def plan_rows(plan) -> list:
    """Plan -> [(分组, 指标, 数值, 显示文本)]；「与基准的差」由界面按数值列算。"""
    m = plan.model
    rows = [
        ("网格", "顶点", len(plan.positions), f"{len(plan.positions):,}"),
        # Max 的 OBJ 导入器会丢「不被任何面引用」的顶点，导出侧先替它丢掉并重编号；
        # 这一行不是 0 就说明模型里真有这种顶点，权重表才不会整体错位。
        ("网格", "丢弃未引用顶点", plan.dropped_verts, str(plan.dropped_verts)),
        ("网格", "三角面", len(plan.faces), f"{len(plan.faces):,}"),
        ("网格", "材质", len(m.materials), str(len(m.materials))),
        ("骨骼", "原骨骼", len(m.bones), str(len(m.bones))),
        ("骨骼", "保留进骨架", len(plan.kept), str(len(plan.kept))),
        ("骨骼", "加入蒙皮", plan.skin_count, str(plan.skin_count)),
        ("骨骼", "手臂扭转骨", len(plan.twists), str(len(plan.twists))),
        ("骨骼", "膝辅助骨", len(plan.knee_drivers), str(len(plan.knee_drivers))),
        ("骨骼", "额外保体积顶点", len(plan.joint_blend), str(len(plan.joint_blend))),
        ("骨骼", "剔除 control", plan.n_control, str(plan.n_control)),
        ("骨骼", "剔除 morph", plan.n_morph, str(plan.n_morph)),
        ("Biped", "命中节点", len(plan.biped_map_lines) - 1,
         str(len(plan.biped_map_lines) - 1)),
        ("Biped", "缺失必需骨", len(plan.biped_missing), str(len(plan.biped_missing))),
        ("Biped", "语义冲突", len(plan.biped_conflicts), str(len(plan.biped_conflicts))),
        ("Biped", "脊柱节数 spine_links", plan.spine_links, str(plan.spine_links)),
        ("Biped", "手指 fingers", plan.fingers, str(plan.fingers)),
        ("Biped", "指节 finger_links", plan.finger_links, str(plan.finger_links)),
        ("Biped", "肢段表行数", plan.limb_count, str(plan.limb_count)),
        ("Biped", "手部粗细行数", plan.width_count, str(plan.width_count)),
        ("Biped", "Neck 修正", round(plan.neck_shift, 2), f"{plan.neck_shift:.2f} cm"),
        ("附属骨", "改挂链根", plan.reparented, str(plan.reparented)),
        ("表情", "Morpher 通道", plan.morph_count,
         f"{plan.morph_count} / {export_obj.MAX_MORPH_CHANNELS}"),
        ("表情", "顶点变形总数", plan.vertex_morphs, str(plan.vertex_morphs)),
        ("物理", "刚体", len(m.rigid_bodies), str(len(m.rigid_bodies))),
        ("物理", "关节", len(m.joints), str(len(m.joints))),
    ]
    return rows


# ---------------------------------------------------------------------------
# 预览：正/顶/侧三视图。手性（det=-1 的镜像）以前只能开 Max 用肉眼验，
# 这里在 Python 侧就能看出「正视图有没有脸、左腕是不是在屏幕右边」。
# ---------------------------------------------------------------------------

VIEWS = ("正视", "顶视", "侧视")
KIND_COLORS = {
    "biped": "#2e8b57",     # 命中 Biped 节点
    "twist": "#c18cff",     # 自动分散前臂、上臂扭转
    "reparent": "#d2691e",  # 附属骨链根且被改挂
    "accessory": "#4a7fb5",  # 其余保留骨（衣服/头发/裙摆）
    "dropped": "#9a9a9a",   # 被剔除的骨（IK / 哑骨 / 表情骨）
}


def project(point, view: str):
    """Max 世界坐标（Z-up）-> 视图平面坐标（u 右、v 上）。

    Max 的 Front 视图从 -Y 往 +Y 看：屏幕右 = +X、上 = +Z；
    Top 视图屏幕下 = +Y；Right 视图屏幕右 = +Y（角色背后方向）。
    """
    x, y, z = point
    if view == "正视":
        return (x, z)
    if view == "顶视":
        return (x, -y)
    return (y, z)


def build_preview(plan, mesh_limit: int = 1500) -> dict:
    """Plan -> 画布几何（Max 世界坐标）。

    坐标换算不便宜（2.5 万顶点），放在计算线程里做，界面线程只投影和画线。
    mesh 只按步长抽稀：预览要看的是轮廓与骨骼走向，不是完整网格。
    """
    scale = plan.scale
    # heads/tails 已经是 Max 世界坐标（bones.tsv 的 hx..tz 就取自它们），不能再换算一次
    heads = list(plan.heads)
    tails = list(plan.tails)
    biped_new = {plan.old_to_new[old] for old, target in plan.biped_mapping.items()
                 if target and old in plan.old_to_new}
    kinds = []
    for i in range(len(heads)):
        if plan.kept[i] in plan.twists or i in plan.knee_drivers:
            kinds.append("twist")
        elif plan.max_parent_col[i] >= 0:
            kinds.append("reparent")
        elif i in biped_new:
            kinds.append("biped")
        else:
            kinds.append("accessory")
    dropped = [convert_vec(bone.position, scale)
               for i, bone in enumerate(plan.model.bones) if i not in plan.old_to_new]
    verts = [convert_vec(p, scale) for p in plan.positions]
    step = max(1, len(plan.faces) // mesh_limit)
    mesh = []
    for fi in range(0, len(plan.faces), step):
        a, b, c = plan.faces[fi]
        pa, pb, pc = verts[a], verts[b], verts[c]
        mesh.extend(((pa, pb), (pb, pc), (pc, pa)))
    # 身高/厚度用全部顶点算（抽稀后的网格可能恰好漏掉极值），供画布角落自检
    zs = [p[2] for p in verts]
    ys = [p[1] for p in verts]
    return {"heads": heads, "tails": tails, "kinds": kinds, "dropped": dropped,
            "mesh": mesh, "max_parent": plan.max_parent_col,
            "body_height": (max(zs) - min(zs)) if verts else 0.0,
            "body_depth": (max(ys) - min(ys)) if verts else 0.0}


def _dpi_aware_before_first_window() -> None:
    """建第一个窗口之前声明 DPI 感知（重复声明会失败，忽略即可）。

    交付的 exe 由 PyInstaller 的 manifest 已经是 per-monitor aware；源码跑的 python.exe
    默认 unaware，在 125%/150% 的机器上整张界面被系统位图拉伸 —— 字发虚，而且**测试量到的
    窗口尺寸和交付件量到的不是同一个**（第 83 轮实测：源码 1509x999 / exe 1305x890）。
    """
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # PROCESS_PER_MONITOR_DPI_AWARE
    except Exception:  # noqa: BLE001
        with contextlib.suppress(Exception):
            ctypes.windll.user32.SetProcessDPIAware()


def _two_groups(parent):
    """宽窗口两端对齐，窄窗口整组换行。组内的按钮仍按自身字体申请宽度。"""
    bar = ttk.Frame(parent)
    bar.pack(fill="x")
    bar.columnconfigure(0, weight=1)
    left, right = ttk.Frame(bar), ttk.Frame(bar)
    left.grid(row=0, column=0, sticky="w")
    right.grid(row=0, column=1, sticky="e")

    def reflow(event):
        stacked = event.width < left.winfo_reqwidth() + right.winfo_reqwidth() + 8
        row = int(stacked)
        if right.grid_info()["row"] != row:
            right.grid_configure(row=row, column=1-row, sticky="w" if stacked else "e",
                                 pady=(3 if stacked else 0, 0))

    bar.bind("<Configure>", reflow)
    return left, right


def _scroll_when_needed(scroll):
    def update(first, last):
        scroll.set(first, last)
        if float(first) == 0 and float(last) == 1:
            scroll.grid_remove()
        else:
            scroll.grid()

    return update


def _readout(parent, var, lines, padding=0):
    """固定高度，选骨时模型不会跳动。长骨名、错误路径等可换行、滚动和复制。"""
    frame = ttk.Frame(parent)
    frame.columnconfigure(0, weight=1)
    box = tk.Text(frame, font="TkDefaultFont", width=1, height=lines, wrap="char",
                  bg=ttk.Style(parent).lookup("TFrame", "background"), relief="flat",
                  highlightthickness=0, borderwidth=0, padx=padding, pady=2, insertwidth=0)
    box.grid(row=0, column=0, sticky="ew")
    scroll = ttk.Scrollbar(frame, orient="vertical", command=box.yview)
    scroll.grid(row=0, column=1, sticky="ns")

    def show(*_):
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("1.0", var.get())
        box.configure(state="disabled")
        box.count("1.0", "end", "update", "ypixels")
        box.yview_moveto(0)

    box.configure(yscrollcommand=_scroll_when_needed(scroll))
    var.trace_add("write", show)
    show()
    return frame


class App(tk.Tk):
    def __init__(self, pmx_path: Path | None = None):
        if sys.platform == "win32":
            _dpi_aware_before_first_window()
        super().__init__()
        self.title("mmd2max · PMX -> 3ds Max 装配台")
        self.geometry(f"{min(1180, self.winfo_screenwidth()-24)}x"
                      f"{min(760, self.winfo_screenheight()-95)}")

        self.busy = False
        self.token = 0                 # 计算任务序号：只渲染最新一次结果
        self.results = queue.Queue()
        self.debounce = None
        self.model_cache = None        # (路径, 内容摘要, PMXModel)
        self.default_outdir = None
        self.base_rows = None          # 「基准」：手动钉住的指标值
        self.previous_rows = {}
        self.shown_rows = {}           # 上一次计算显示的指标（没钉基准时的对照）
        self.last_plan = None
        self.preview = None            # build_preview() 的结果（Max 世界坐标）
        self.selected_bone = None
        self.bone_info = None
        self.pick_lines = []
        self.preview_zoom = 1.0
        self.pan = (0.0, 0.0)
        self.redraw_job = None
        self.output_q = queue.Queue()  # 导出线程 / 子进程吐出来的日志行
        self.done_q = queue.Queue()    # (退出码, 一句话总结)
        self.job_title = ""            # 非空 = 有动作在跑，按钮锁住
        self.job_done = None           # 完成时生成状态行的回调
        self.close_pending = False
        self.main_ident = threading.get_ident()   # 界面线程 id：日志走哪条路看它

        self._vars()
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._close)
        if pmx_path:
            self.path_var.set(str(pmx_path))
            self._sync_output(pmx_path)
        self.path_var.trace_add("write", self._path_edited)
        self.after(60, self._poll)
        if pmx_path:
            self._kick()

    # ---------------------------------------------------------------- 参数变量
    def _vars(self):
        self.path_var = tk.StringVar()
        self.mode_var = tk.StringVar(value="useful")
        self.accessory_var = tk.StringVar(value="nearest")
        # 锁骨权重裁剪阈值（cm）：0 = 关，逐字保持原 PMX 权重。
        self.clavicle_trim_var = tk.StringVar(value="0")
        self.enhance_skin_var = tk.BooleanVar(value=True)
        self.min_weight_var = tk.StringVar(value="0.0")
        # 「保留辅助骨骼」：默认勾上 = 与历轮基线逐字相同。取消勾选就丢掉
        # 什么都不干的骨（センター2 / WeaponL·R / 十根指先 …），见 semantic.guide_bone_indices
        self.keep_guides_var = tk.BooleanVar(value=True)
        self.height_var = tk.StringVar(value="160")
        self.auto_scale_var = tk.BooleanVar(value=True)
        self.scale_var = tk.StringVar(value="8.0")
        self.outdir_var = tk.StringVar()
        self.view_var = tk.StringVar(value="正视")
        self.show_mesh_var = tk.BooleanVar(value=True)
        self.show_dropped_var = tk.BooleanVar(value=True)
        self.show_link_var = tk.BooleanVar(value=True)
        self.main_only_var = tk.BooleanVar(value=False)
        self.bone_label = tk.StringVar()
        self.physics_var = tk.BooleanVar(value=False)
        self.shot_var = tk.BooleanVar(value=True)
        self.noskin_var = tk.BooleanVar(value=False)

    # ------------------------------------------------------------------ 界面
    def _build_ui(self):
        top = ttk.Frame(self, padding=(10, 8, 10, 0))
        top.pack(fill="x")
        ttk.Label(top, text="PMX 文件").pack(side="left")
        path_entry = ttk.Entry(top, textvariable=self.path_var)
        path_entry.pack(side="left", fill="x", expand=True, padx=6)
        path_entry.bind("<Return>", self._changed)
        ttk.Button(top, text="浏览…", command=self._browse).pack(side="left")

        # 底部两条横条先 pack(side="bottom")，再放会伸缩的 body：
        # pack 是按申请顺序切分空间的，先占住才能保证窗口缩小时
        # 被裁掉的是中间区域，而不是「③ 跑 3ds Max」这颗按钮。
        bottom = ttk.Frame(self, padding=(10, 0, 10, 8))
        bottom.pack(side="bottom", fill="x")
        self.status_var = tk.StringVar(value="选择 PMX 文件后自动开始计算")
        self.status_label = _readout(bottom, self.status_var, lines=1)
        self.status_label.pack(fill="x")
        self._build_actions()          # 也在底部，所以落在状态条上方

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, padx=10, pady=8)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        self._build_params(body)

        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(0, weight=1)

        nb = ttk.Notebook(right)
        nb.grid(row=0, column=0, sticky="nsew")
        self.nb = nb
        # 切到预览页时画布才真正有尺寸，靠这个事件补一次绘制
        nb.bind("<<NotebookTabChanged>>", lambda _e: self._schedule_redraw())
        table_wrap = ttk.Frame(nb)
        table_wrap.columnconfigure(0, weight=1)
        table_wrap.rowconfigure(0, weight=1)
        # 分组已经在 #0。数据列和 _fill_table 写入的四项严格对应。
        face = font.nametofont("TkDefaultFont", root=self)
        line = face.metrics("linespace")
        ttk.Style(self).configure("Metrics.Treeview", rowheight=max(21, line + 5))
        self.tree = ttk.Treeview(
            table_wrap, columns=("name", "value", "base", "delta"),
            show="tree headings", selectmode="browse", style="Metrics.Treeview")
        self.tree.heading("#0", text="分组")
        group_width = max(76, face.measure("附属骨") + 38)
        self.tree.column("#0", width=group_width, minwidth=group_width, stretch=False)
        numeric = max(90, face.measure("▲12,345,678") + 14)
        for key, label, width in (("name", "指标", max(190, face.measure("脊柱节数 spine_links") + 28)),
                                  ("value", "当前", numeric), ("base", "基准", numeric),
                                  ("delta", "Δ", numeric)):
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, minwidth=width, anchor="e" if key != "name" else "w",
                             stretch=key == "name")
        scroll = ttk.Scrollbar(table_wrap, orient="vertical", command=self.tree.yview)
        across = ttk.Scrollbar(table_wrap, orient="horizontal", command=self.tree.xview)
        across.grid(row=1, column=0, sticky="ew")

        self.tree.configure(yscrollcommand=scroll.set, xscrollcommand=_scroll_when_needed(across))
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.tag_configure("group", font=("", 9, "bold"))
        nb.add(table_wrap, text=" 数字对照 ")

        self.output_tabs(nb)   # 警告 / 预览 / 输出 三个标签页

        # 参数可独立滚动，最小窗口只需装下操作区、校验提示和可用的预览。
        self.update_idletasks()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        available = max(1, sh - max(95, 5 * line))
        w = min(max(1180, body.winfo_reqwidth() + 20), max(1, sw - 24))
        h = min(max(760, self.winfo_reqheight()), available)
        min_w = max(860, self.param_panel.winfo_reqwidth() + max(430, 16 * line) + 44,
                    self.actions.winfo_reqwidth() + 28)
        self.minsize(min(w, min_w), min(h, max(520, line * 25)))
        self.geometry(f"{w}x{h}+{max(0, (sw - w)//2)}+{max(0, (available - h)//2)}")

    def output_tabs(self, nb):
        """警告页 + 预览页 + 输出页（导出/子进程的日志）。"""
        self.warn_text = tk.Text(nb, wrap="word", height=8, width=20, relief="flat",
                                 bg="#2b2b2b", fg="#f0d090", insertwidth=0)
        nb.add(self.warn_text, text=" 警告 0 ")
        # ttk.Notebook.add() 的返回值不可靠（这个版本返回 None），用控件反查下标
        self.warn_tab = nb.index(self.warn_text)

        page = ttk.Frame(nb)
        bar, filters = _two_groups(page)
        for view in VIEWS:
            ttk.Radiobutton(bar, text=view, value=view, variable=self.view_var,
                            command=self._reset_view).pack(side="left")
        for label, var in (("网格", self.show_mesh_var), ("剔除骨", self.show_dropped_var)):
            ttk.Checkbutton(bar, text=label, variable=var,
                            command=self._draw_preview).pack(side="left", padx=(10, 0))
        ttk.Checkbutton(filters, text="改挂连线", variable=self.show_link_var,
                        command=self._draw_preview).pack(side="left")
        ttk.Checkbutton(filters, text="只看主骨和自动骨", variable=self.main_only_var,
                        command=self._filter_preview).pack(side="left", padx=8)
        ttk.Button(filters, text="适合窗口", width=0, command=self._reset_view).pack(side="right")
        self._describe_bone()
        self.bone_details = _readout(page, self.bone_label, lines=3, padding=6)
        self.bone_details.pack(side="bottom", fill="x", pady=(0, 4))
        self.canvas = tk.Canvas(page, bg="#1e1e1e", highlightthickness=0, width=320, height=240)
        self.canvas.pack(fill="both", expand=True, padx=6, pady=6)
        self.canvas.bind("<Configure>", lambda _e: self._schedule_redraw())
        self.canvas.bind("<Button-1>", self._select_bone)
        self.canvas.bind("<MouseWheel>", self._zoom_preview)
        self.canvas.bind("<Button-3>", self._begin_pan)
        self.canvas.bind("<B3-Motion>", self._pan_preview)
        nb.add(page, text=" 预览 ")
        self.preview_frame = page

        self.log_text = tk.Text(nb, wrap="word", height=8, width=20, relief="flat",
                                bg="#222222", fg="#d6d6d6", insertwidth=0,
                                # Consolas 没有 ①②③，日志里会被画成「?」；这页几乎都是中文
                                font=("Microsoft YaHei UI", 9), state="disabled")
        nb.add(self.log_text, text=" 输出 ")
        self.log_tab = nb.index(self.log_text)

    def _build_actions(self):
        """三步动作区：导出 -> 生成脚本 -> 跑 Max。任务在跑时整排控件锁住。"""
        self.actions = panel = ttk.LabelFrame(self, text="动作", padding=(10, 6))
        panel.pack(side="bottom", fill="x", padx=10, pady=(0, 2))
        commands, options = _two_groups(panel)
        self.btn_export = ttk.Button(commands, text="① 导出 OBJ+TSV",
                                     command=self._export)
        self.btn_ms = ttk.Button(commands, text="② 生成 .ms", command=self._gen_ms)
        self.btn_max = ttk.Button(commands, text="③ 跑 3ds Max → .max",
                                  command=self._run_max)
        for button in (self.btn_export, self.btn_ms, self.btn_max):
            button.pack(side="left", padx=(0, 6))
        ttk.Button(options, text="打开输出目录",
                   command=self._open_outdir).pack(side="right")
        self.job_locks = []
        for label, var in (("跳过蒙皮", self.noskin_var),
                           ("截图", self.shot_var),
                           ("物理代理", self.physics_var)):
            check = ttk.Checkbutton(options, text=label, variable=var)
            check.pack(side="right", padx=(0, 10))
            self.job_locks.append(check)      # 跑到一半改标志会串产物文件名

    # ---------------------------------------------------------- 任务与日志
    def _log(self, text: str) -> None:
        """任何线程都能调；工作线程的行排队等 _poll，界面线程直接落屏（不等 100ms）。"""
        lines = str(text).splitlines()
        if threading.get_ident() == self.main_ident:
            for line in lines:
                self._append_log(line)
            return
        for line in lines:
            self.output_q.put(line)

    def _append_log(self, line: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", line + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")
        total = int(self.log_text.index("end-1c").split(".")[0])
        self.nb.tab(self.log_tab, text=f" 输出 {total} ")

    def _drain_log(self) -> None:
        try:
            while True:
                self._append_log(self.output_q.get_nowait())
        except queue.Empty:
            pass

    def _start_job(self, title: str, work, done) -> None:
        """work 在工作线程跑，done(退出码) 回界面线程生成状态行（要读产物文件）。"""
        if self.job_title:
            self.status_var.set(f"「{self.job_title}」还在跑，先等它结束")
            return
        self.job_title = title
        self.job_done = done
        self._set_job(True)
        self.status_var.set(title)
        self._log(f"━━ {title} ━━")
        # 退出时仍需等写盘或子进程结束。预览线程不写文件，可以随窗口退出。
        try:
            threading.Thread(target=work, daemon=False).start()
        except RuntimeError as exc:
            self._log(f"启动任务失败：{exc}")
            self.done_q.put((1,))

    def _close(self):
        if self.job_title:
            self.close_pending = True
            self._cancel_preview()
            self.status_var.set(f"正在{self.job_title}，任务结束后自动关闭窗口")
            return
        self.destroy()

    def _set_job(self, running: bool) -> None:
        state = "disabled" if running else "normal"
        for widget in [self.btn_export, self.btn_ms, self.btn_max, *self.job_locks]:
            widget.configure(state=state)

    def _finish_job(self, code: int) -> None:
        title, self.job_title = self.job_title, ""
        done, self.job_done = self.job_done, None
        self._set_job(False)
        self._log(f"━━ {title} 结束（退出码 {code}） ━━")
        try:
            summary = done(code) if done else ""
        except OSError as exc:
            summary = f"无法核对本轮产物：{exc}"
            self._log(summary)
        if code == 0:
            self.status_var.set(summary)
        else:
            self.status_var.set(f"失败（退出码 {code}）：{summary}")
            self.nb.select(self.log_tab)      # 出错时把日志翻到眼前

    def _run_script(self, argv: list, title: str, done) -> None:
        def work():
            code = 1
            try:
                cwd = app_paths.app_dir()
                with subprocess.Popen(
                        [str(a) for a in argv], cwd=str(cwd) if cwd.is_dir() else None,
                        env=run_model.child_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        text=True, encoding="utf-8", errors="replace",
                        bufsize=1) as proc:
                    for line in proc.stdout:
                        self.output_q.put(line.rstrip())
                    code = proc.wait()
            except Exception as exc:  # 线程边界，即使子进程读写失败也必须解除按钮锁
                self.output_q.put(f"执行失败：{exc}")
            finally:
                self.done_q.put((code,))
        self._start_job(title, work, done)

    def _checked(self) -> tuple[Path, Path, dict] | None:
        """动作区共用校验：模型文件 + 参数 + 导出目录。

        _source()/_params() 已经写过具体提示（缺文件 / 数字没填对），这里不重复覆盖。
        """
        source = self._source()
        params = self._params(source) if source else None
        if source is None or params is None:
            return None
        if self.busy:
            self.status_var.set("还在计算，稍等一下再导出")
            return None
        try:
            outdir = self._job_outdir(source)
            if outdir.exists() and not outdir.is_dir():
                self.status_var.set("输出目录不能是文件")
                return None
        except (OSError, ValueError, RuntimeError) as exc:
            self.status_var.set(f"输出目录无效：{exc}")
            return None
        return source, outdir, params

    def _export(self) -> None:
        checked = self._checked()
        if checked is None:
            return
        source, outdir, params = checked
        try:
            different = run_model.different_source(source, outdir)
            source_digest = run_model.file_digest(source)
        except OSError as exc:
            self.status_var.set(f"无法检查模型或输出目录：{exc}")
            return
        if different and not messagebox.askokcancel(
                "确认覆盖导出文件", f"该目录上次导出的是其他模型。继续将覆盖共用文件。\n{outdir}",
                icon="warning", default=messagebox.CANCEL):
            self.status_var.set("已取消，请另选输出目录")
            return

        def work():
            try:
                buffer = io.StringIO()
                # export() 里还有 print（进度/警告），一起收进「输出」页
                with contextlib.redirect_stdout(buffer):
                    model = self._model(source, source_digest)
                    plan = export_obj.build_plan(source, model=model, **params)
                    run_model.export_recorded(source, outdir, plan, source_digest)
                self._log(buffer.getvalue())
                self._log(f"下一步：② 生成 .ms（obj_run 会读 {source.stem}_*.tsv）")
                self.done_q.put((0,))
            except Exception as exc:                     # 线程边界：错误要可见
                self._log(f"{type(exc).__name__}: {exc}")
                self.done_q.put((1,))

        self._start_job(f"导出 {source.name} → {outdir}", work,
                        lambda code: "导出失败，请看输出页" if code else f"已导出到 {outdir}")

    def _require_export(self, source: Path, outdir: Path, params: dict) -> bool:
        """② 和 ③ 只能消费与当前模型、参数一致的完整导出。"""
        try:
            problem = run_model.export_problem(source, outdir, params)
        except OSError as exc:
            problem = f"无法核对导出文件：{exc}"
        if problem:
            self.status_var.set(f"{problem}，先按 ① 重新导出")
            return False
        return True

    def _gen_ms(self) -> None:
        checked = self._checked()
        if checked is None:
            return
        source, outdir, params = checked
        if not self._require_export(source, outdir, params):
            return
        script = outdir / "mmd2max_run.ms"
        argv = [*self._max_argv(outdir, source), "--gen-only"]
        self._run_script(argv, f"生成装配脚本 → {script}",
                         lambda code: (f"脚本已生成：{script}" if code == 0
                                       else "MAXScript 体检没过，见「输出」页"))

    def _max_argv(self, outdir: Path, source: Path) -> list:
        flags = []
        if self.noskin_var.get():
            flags.append("--no-skin")
        if self.physics_var.get():
            flags.append("--physics")
        if self.shot_var.get():
            flags.append("--shot")
        return app_paths.obj_run_command(outdir, source.stem, *flags)

    def _run_max(self) -> None:
        checked = self._checked()
        if checked is None:
            return
        source, outdir, params = checked
        if not self._require_export(source, outdir, params):
            return
        if __package__:
            from .obj_run import MAX_EXE_HINT, find_max_exe
        else:
            from obj_run import MAX_EXE_HINT, find_max_exe
        max_exe = find_max_exe()
        if max_exe is None:
            messagebox.showerror("找不到 3ds Max", MAX_EXE_HINT)
            return
        argv = self._max_argv(outdir, source)
        shown = subprocess.list2cmdline(argv)
        max_out = outdir / f"{source.stem}{self._max_suffix()}.max"
        overwrite = "已有同名场景，继续将覆盖该文件。请先备份手工修改。\n" if max_out.exists() else ""
        if not messagebox.askokcancel(
                "确认启动 3ds Max",
                f"将执行：\n  {shown}\n\n输出文件：{max_out}\n{overwrite}\n"
                "这一步有两件事会波及你在 Max 里的其它工作，先说清楚：\n"
                "  1) 装配脚本开头执行 resetMaxFile #noPrompt —— 当前 Max 场景直接"
                "清空，未保存的内容不会弹提示；\n"
                "  2) 装配结束后 3ds Max 会带着装好的场景留在屏幕上，不会自己退出、"
                "也不会被兜底 taskkill /F 强杀（要恢复旧的自动退出，命令行加 --quit）；"
                "再次装配前建议先关闭这个窗口。\n\n"
                f"启动的可执行文件：{max_exe}\n"
                "期间请不要动鼠标键盘（脚本要自己处理启动弹窗、抓截图）。\n"
                "整个过程可能持续几分钟到几十分钟。",
                # 默认焦点给「取消」：回车键不该把 Max 拉起来
                icon="warning", default=messagebox.CANCEL):
            self.status_var.set("已取消，没有启动 Max")
            return
        # 等待人工确认期间，磁盘上的源模型或导出表仍可能被其他程序替换。
        if not self._require_export(source, outdir, params):
            return
        try:
            before = self._round_files(max_out)
        except OSError as exc:
            self.status_var.set(f"无法核对已有场景：{exc}")
            return
        self._run_script(argv, f"3ds Max 装配 · {source.stem}",
                         lambda code: self._max_report(max_out, before, code))

    @staticmethod
    def _round_files(max_out: Path) -> dict:
        marker = max_out.with_suffix(".success.json")
        paths = [max_out, marker, Path(str(marker) + ".error.txt"),
                 max_out.parent / "mmd2max_cfg.error.txt"]
        paths.extend((max_out.parent / "shots").glob("*.png"))
        files = {}
        for path in paths:
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            files[path] = stat.st_ino, stat.st_mtime_ns, stat.st_size
        return files

    def _max_report(self, max_out: Path, before: dict, code: int) -> str:
        """只统计本次启动后新增或更新的文件，保留目录里的旧场景和截图。"""
        files = self._round_files(max_out)
        changed = {p for p, stat in files.items() if stat != before.get(p) and stat[2]}
        marker = max_out.with_suffix(".success.json")
        shots = sorted(p for p in changed if p.suffix.lower() == ".png")
        report = [f"退出码 {code}", f"本轮场景：{max_out.name if max_out in changed else '未更新'}",
                  f"本轮成功标记：{marker.name if marker in changed else '无'}"]
        for path in sorted(changed):
            if path.suffix == ".txt":
                report.append("Max 端报错：" + path.read_text(
                    encoding="utf-8", errors="replace").strip())
        report.append(f"本轮截图 {len(shots)} 张：{max_out.parent / 'shots'}")
        self._log("\n".join("  " + line for line in report))
        if shots:
            self._log("  逐张：" + "、".join(p.name for p in shots))
        if code == 0 and max_out in changed and marker in changed:
            return f"完成：{max_out}　截图 {len(shots)} 张"
        if max_out in changed:
            return f"{max_out.name} 已更新，本轮未通过核验，详见输出页"
        if max_out in files:
            return f"本轮未生成有效的新场景，目录里已有 {max_out.name}，详见输出页"
        return f"{max_out.name} 没生成，详见输出页"

    def _max_suffix(self) -> str:
        """跟着 obj_run 的命名规则走：--no-skin / --physics 会加后缀。"""
        parts = []
        if self.noskin_var.get():
            parts.append("noskin")
        if self.physics_var.get():
            parts.append("phys")
        return ("_" + "_".join(parts)) if parts else ""

    def _open_outdir(self) -> None:
        try:
            source = Path(self.path_var.get().strip())
            if not source.name and not self.outdir_var.get().strip():
                self.status_var.set("先选择 PMX 文件或输出目录")
                return
            outdir = self._job_outdir(source)
            if not outdir.is_dir():
                self.status_var.set(f"输出目录还不存在：{outdir}")
                return
            os.startfile(str(outdir))
        except (OSError, ValueError, RuntimeError) as exc:
            self.status_var.set(f"无法打开输出目录：{exc}")

    def _job_outdir(self, source: Path) -> Path:
        raw = self.outdir_var.get().strip()
        outdir = Path(raw).expanduser() if raw else app_paths.test_runs_dir() / source.stem
        return outdir.resolve()

    # -------------------------------------------------------------- 预览绘制
    def _describe_bone(self):
        info = self.bone_info
        if not info:
            self.bone_label.set("单击骨骼查看权重，重复单击切换，点空白取消。\n"
                                "滚轮缩放，右键平移。Max 会微调 Biped 坐标。")
            return

        def xyz(point):
            return "(" + ", ".join(f"{v:.2f}" for v in point) + ")"

        self.bone_label.set(
            f"{info['name']}  ·  {info['kind']}  ·  计划父级 {info['parent']}  ·  "
            f"影响 {info['count']:,} 点（蓝低红高）\n"
            f"起点 {xyz(info['head'])}   终点 {xyz(info['tail'])}   长度 {info['length']:.2f} cm")

    def _select_bone(self, event):
        hits = hit_bones(self.pick_lines, event.x, event.y)
        if self.selected_bone in hits:
            hits = hits[hits.index(self.selected_bone) + 1:] or hits
        self.selected_bone = hits[0] if hits else None
        self.bone_info = inspect_bone(self.last_plan, hits[0]) if hits else None
        self._describe_bone()
        self._draw_preview()

    def _filter_preview(self):
        if (self.main_only_var.get() and self.selected_bone is not None and
                self.preview["kinds"][self.selected_bone] not in ("biped", "twist")):
            self.selected_bone = self.bone_info = None
            self._describe_bone()
        self._draw_preview()

    def _reset_view(self):
        self.preview_zoom = 1.0
        self.pan = (0.0, 0.0)
        self._draw_preview()

    def _zoom_preview(self, event):
        zoom = min(30.0, max(1.0, self.preview_zoom * (1.25 if event.delta > 0 else 0.8)))
        if zoom == 1.0:
            self.pan = (0.0, 0.0)
        else:
            ratio = zoom / self.preview_zoom
            dx = event.x - self.canvas.winfo_width() / 2
            dy = event.y - self.canvas.winfo_height() / 2
            self.pan = (dx + (self.pan[0] - dx) * ratio, dy + (self.pan[1] - dy) * ratio)
        self.preview_zoom = zoom
        self._schedule_redraw()

    def _begin_pan(self, event):
        self.pan_origin = (event.x - self.pan[0], event.y - self.pan[1])

    def _pan_preview(self, event):
        self.pan = (event.x - self.pan_origin[0], event.y - self.pan_origin[1])
        self._schedule_redraw()

    def _schedule_redraw(self):
        """合并连续的重绘请求（拖窗口、切控件会连着触发好几次）。"""
        if not hasattr(self, "canvas"):
            return          # 首次 nb.add() 就会发 TabChanged，那时画布还没建
        if self.redraw_job is not None:
            self.after_cancel(self.redraw_job)
        self.redraw_job = self.after(50, self._redraw_now)

    def _redraw_now(self):
        self.redraw_job = None
        self._draw_preview()

    def _draw_preview(self):
        cv = self.canvas
        cv.delete("all")
        self.pick_lines = []
        view = self.view_var.get()
        width, height = cv.winfo_width(), cv.winfo_height()
        if width < 60 or height < 60:      # 尚未完成布局，winfo 给的是占位值
            return
        if self.preview is None:
            cv.create_text(width / 2, height / 2, text="等待计算结果…", fill="#777")
            return
        prev = self.preview
        nodes = [project(p, view) for p in prev["heads"]]
        tips = [project(p, view) for p in prev["tails"]]
        # 网格始终投影：取景范围要固定，勾掉「网格」时画面不该跟着缩放
        mesh = [(project(a, view), project(b, view)) for a, b in prev["mesh"]]
        main_only = self.main_only_var.get()
        dropped = ([project(p, view) for p in prev["dropped"]]
                   if self.show_dropped_var.get() and not main_only else [])
        everything = nodes + tips + dropped + [p for seg in mesh for p in seg]
        if not everything:
            return

        u0 = min(p[0] for p in everything)
        u1 = max(p[0] for p in everything)
        v0 = min(p[1] for p in everything)
        v1 = max(p[1] for p in everything)
        # 预先测量图例和状态文字，为模型保留净空。放大时最后再将文字置顶。
        pad = self._preview_hud(width, height, len(mesh), view)
        zoom = min((width - 2 * pad) / max(u1 - u0, 1e-6),
                   (height - 2 * pad) / max(v1 - v0, 1e-6)) * self.preview_zoom
        room_u = (width - 2 * pad - (u1 - u0) * zoom) / 2 + self.pan[0]
        room_v = (height - 2 * pad - (v1 - v0) * zoom) / 2 - self.pan[1]

        def spot(pt):
            # 屏幕 y 向下、Max 的 v 向上，所以要翻转；水平垂直各自居中
            return (pad + room_u + (pt[0] - u0) * zoom,
                    height - pad - room_v - (pt[1] - v0) * zoom)

        if self.show_mesh_var.get():
            for a, b in mesh:
                xa, ya = spot(a)
                xb, yb = spot(b)
                if max(xa, xb) < 0 or min(xa, xb) > width or max(ya, yb) < 0 or min(ya, yb) > height:
                    continue
                cv.create_line(xa, ya, xb, yb, fill="#3c3c3c")
        if self.bone_info:
            for pos, weight in self.bone_info["points"]:
                x, y = spot(project(pos, view))
                if 0 <= x <= width and 0 <= y <= height:
                    cv.create_oval(x-2, y-2, x+2, y+2, outline="", fill=weight_color(weight))
        for pt in dropped:
            x, y = spot(pt)
            cv.create_rectangle(x - 1.5, y - 1.5, x + 1.5, y + 1.5,
                                fill=KIND_COLORS["dropped"], outline="")
        kinds = prev["kinds"]
        for i, (head, tail) in enumerate(zip(nodes, tips)):
            if main_only and kinds[i] not in ("biped", "twist"):
                continue
            x0_, y0_ = spot(head)
            x1_, y1_ = spot(tail)
            self.pick_lines.append((i, x0_, y0_, x1_, y1_))
            cv.create_line(x0_, y0_, x1_, y1_, fill=KIND_COLORS[kinds[i]],
                           width=3 if kinds[i] == "biped" else 2 if kinds[i] == "twist" else 1,
                           capstyle="round")
        links = prev["max_parent"] if self.show_link_var.get() and not main_only else ()
        for i, target in enumerate(links):
            if target < 0:
                continue
            x0_, y0_ = spot(nodes[i])
            x1_, y1_ = spot(nodes[target])
            cv.create_line(x0_, y0_, x1_, y1_, fill=KIND_COLORS["reparent"],
                           dash=(2, 3))
        if self.selected_bone is not None:
            a, b = spot(nodes[self.selected_bone]), spot(tips[self.selected_bone])
            cv.create_line(*a, *b, fill="#fcf4b3", width=4, arrow=tk.LAST)
            cv.create_oval(a[0]-4, a[1]-4, a[0]+4, a[1]+4, fill="#fcf4b3", outline="#161616")

        cv.tag_raise("hud")

    def _preview_hud(self, width, height, segments, view):
        cv, prev = self.canvas, self.preview
        face = font.nametofont("TkDefaultFont", root=self)
        line = face.metrics("linespace")
        x, y = 10, 5
        for kind, label in (("biped", "Biped"), ("twist", "扭转与膝辅助"), ("reparent", "改挂链根"),
                            ("accessory", "附属骨"), ("dropped", "剔除")):
            if self.main_only_var.get() and kind not in ("biped", "twist"):
                continue
            if kind == "dropped" and not self.show_dropped_var.get():
                continue
            if x + 18 + face.measure(label) > width - 10:
                x, y = 10, y + line + 3
            mid = y + line // 2
            cv.create_line(x, mid, x + 14, mid, fill=KIND_COLORS[kind], width=3, tags="hud")
            text = cv.create_text(x + 18, y, anchor="nw", fill="#c8c8c8",
                                  font=face, text=label, tags="hud")
            x = cv.bbox(text)[2] + 12
        kept, dropped = len(prev["heads"]), len(prev["dropped"])
        count = segments if self.show_mesh_var.get() else 0
        size = (f"前后厚度 {prev['body_depth']:.1f} cm" if view == "顶视"
                else f"身高 {prev['body_height']:.1f} cm")
        caption = f"{view}　保留 {kept} 骨　剔除 {dropped} 骨　网格段 {count}　{size}"
        if face.measure(caption) > width - 20:
            caption = f"{view} {kept}骨 剔除{dropped} 网格{count}段 {size}"
        caption_id = cv.create_text(10, height - 5, anchor="sw", fill="#c8c8c8",
                                    font=face, width=width-20, text=caption, tags="hud")
        return min((min(width, height) - 18) / 2,
                   max(y + line, height - cv.bbox(caption_id)[1]) + 8)

    def _build_params(self, parent):
        self.param_panel = frame = ttk.LabelFrame(parent, text="参数", padding=(7, 4))
        frame.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        line = font.nametofont("TkDefaultFont", root=self).metrics("linespace")
        panel_width = max(310, 16 * line)
        self.param_canvas = pane = tk.Canvas(frame, highlightthickness=0, borderwidth=0,
                                              bg=ttk.Style(self).lookup("TFrame", "background"),
                                              width=panel_width, height=1)
        pane.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=pane.yview)
        scroll.grid(row=0, column=1, sticky="ns", padx=(4, 0))
        pane.configure(yscrollcommand=scroll.set)
        self.param_fields = panel = ttk.Frame(pane)
        pane.create_window(0, 0, anchor="nw", window=panel)
        panel.columnconfigure(1, weight=1)
        wrap_width = panel_width - 6

        def fit(_event):
            # 高度始终取表单自然高度，不将它用作主窗口的下限。
            width = max(panel_width, panel.winfo_reqwidth())
            height = panel.winfo_reqheight()
            if pane.winfo_reqwidth() < width:
                pane.configure(width=width)
            pane.configure(scrollregion=(0, 0, width, height))
            if height > pane.winfo_height():
                scroll.grid()
            else:
                pane.yview_moveto(0)
                scroll.grid_remove()

        def wheel(event):
            if panel.winfo_reqheight() <= pane.winfo_height():
                return
            delta = event.delta or (120 if event.num == 4 else -120)
            pane.yview_scroll(-1 if delta > 0 else 1, "units")
            return "break"

        def reveal(event):
            # 用 Tab 到达屏幕外的控件时同步滚动。只移动左栏，右侧预览不响应。
            widget = event.widget
            top = widget.winfo_rooty() - panel.winfo_rooty()
            bottom = top + widget.winfo_height()
            first = pane.canvasy(0)
            if top < first:
                pane.yview_moveto(max(0, top - 4) / panel.winfo_reqheight())
            elif bottom > first + pane.winfo_height():
                pane.yview_moveto((bottom + 4 - pane.winfo_height()) / panel.winfo_reqheight())

        def bind_scroll(widget):
            for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                widget.bind(sequence, wheel, add="+")
            widget.bind("<FocusIn>", reveal, add="+")
            for child in widget.winfo_children():
                bind_scroll(child)

        row = 0
        ttk.Label(panel, text="骨架模式").grid(row=row, column=0, sticky="w")
        row += 1
        modes = ttk.Frame(panel)
        modes.grid(row=row, column=0, columnspan=2, sticky="w")
        for mode in MODES:
            ttk.Radiobutton(modes, text=mode, value=mode, variable=self.mode_var,
                            command=self._changed).pack(side="left", padx=(0, 8))
        row += 1
        self.hint_var = tk.StringVar(value=MODE_HINT["useful"])
        ttk.Label(panel, textvariable=self.hint_var, wraplength=wrap_width,
                  foreground="#666").grid(row=row, column=0, columnspan=2,
                                         sticky="w", pady=(0, 8))
        self.mode_var.trace_add("write", lambda *_: self.hint_var.set(
            MODE_HINT.get(self.mode_var.get(), "")))

        row += 1
        ttk.Label(panel, text="附属骨改挂").grid(row=row, column=0, sticky="w")
        row += 1
        strategies = ttk.Frame(panel)
        strategies.grid(row=row, column=0, columnspan=2, sticky="w")
        for value in ("nearest", "hierarchy"):
            ttk.Radiobutton(strategies, text=value, value=value,
                            variable=self.accessory_var,
                            command=self._changed).pack(side="left", padx=(0, 8))
        row += 1
        ttk.Label(panel, textvariable=self._accessory_hint(), wraplength=wrap_width,
                  foreground="#666").grid(row=row, column=0, columnspan=2,
                                         sticky="w", pady=(0, 8))

        row += 1
        ttk.Checkbutton(panel, text="优化关节、衣袖和硬饰件蒙皮",
                        variable=self.enhance_skin_var,
                        command=self._changed).grid(row=row, column=0, columnspan=2,
                                                    sticky="w", pady=(0, 6))
        row += 1
        ttk.Label(panel, text="锁骨权重裁剪（cm，0=关）").grid(row=row, column=0, sticky="w")
        trim = ttk.Spinbox(panel, from_=0.0, to=30.0, increment=1.0,
                           textvariable=self.clavicle_trim_var, width=10, command=self._changed)
        trim.grid(row=row, column=1, sticky="e")
        trim.bind("<Return>", self._changed)
        trim.bind("<FocusOut>", self._changed)
        row += 1
        ttk.Label(panel, text="靠近身体中线的肩部权重转给胸腔等邻骨。改动后重新导出。",
                  wraplength=wrap_width, foreground="#666").grid(
                      row=row, column=0, columnspan=2, sticky="w", pady=(0, 8))

        row += 1
        ttk.Label(panel, text="最小总权重 min_weight").grid(row=row, column=0, sticky="w")
        spin = ttk.Spinbox(panel, from_=0.0, to=10000.0, increment=0.0005,
                           textvariable=self.min_weight_var, width=10,
                           format="%.4f", command=self._changed)
        spin.grid(row=row, column=1, sticky="e")
        spin.bind("<Return>", self._changed)
        spin.bind("<FocusOut>", self._changed)
        row += 1
        ttk.Label(panel, text="总权重低于此值的骨骼不参与蒙皮。", wraplength=wrap_width,
                  foreground="#666").grid(row=row, column=0, columnspan=2, sticky="w")

        row += 1
        ttk.Checkbutton(panel, text="保留无权重的辅助骨骼",
                        variable=self.keep_guides_var,
                        command=self._changed).grid(row=row, column=0, columnspan=2,
                                                    sticky="w", pady=(8, 0))
        row += 1
        ttk.Label(panel, text="关闭后移除无蒙皮、无刚体的辅助节点。",
                  wraplength=wrap_width, foreground="#666").grid(
            row=row, column=0, columnspan=2, sticky="w")

        row += 1
        grid = ttk.Frame(panel)
        grid.grid(row=row, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Checkbutton(grid, text="按身高换算", variable=self.auto_scale_var,
                        command=self._changed).pack(side="left")
        h = ttk.Spinbox(grid, from_=80, to=240, increment=5,
                        textvariable=self.height_var, width=6, command=self._changed)
        h.pack(side="left", padx=2)
        h.bind("<Return>", self._changed)
        h.bind("<FocusOut>", self._changed)
        ttk.Label(grid, text="cm   scale").pack(side="left")
        self.scale_entry = ttk.Entry(grid, textvariable=self.scale_var, width=9,
                                     state="disabled")
        self.scale_entry.pack(side="left", padx=2)
        self.scale_entry.bind("<Return>", self._changed)
        self.scale_entry.bind("<FocusOut>", self._changed)
        self.auto_scale_var.trace_add(
            "write", lambda *_: self.scale_entry.configure(
                state="normal" if not self.auto_scale_var.get() else "disabled"))

        row += 1
        wrap = ttk.Frame(panel)
        wrap.grid(row=row, column=0, columnspan=2, sticky="we", pady=(8, 0))
        wrap.columnconfigure(1, weight=1)
        ttk.Label(wrap, text="输出目录").grid(row=0, column=0, padx=(0, 4))
        ttk.Entry(wrap, textvariable=self.outdir_var, width=12).grid(row=0, column=1,
                                                                     sticky="we")
        ttk.Button(wrap, text="…", width=3, command=self._browse_dir).grid(
            row=0, column=2, padx=(4, 0))

        row += 1
        btns = ttk.Frame(panel)
        btns.grid(row=row, column=0, columnspan=2, sticky="w", pady=(7, 0))
        ttk.Button(btns, text="钉住为基准", command=self._pin_base).pack(side="left")
        ttk.Button(btns, text="清除基准", command=self._clear_base).pack(
            side="left", padx=6)
        self.base_label = ttk.Label(panel, text="基准：未钉住（Δ 与上一次计算相比）",
                                    wraplength=wrap_width, foreground="#666")
        row += 1
        self.base_label.grid(row=row, column=0, columnspan=2, sticky="w", pady=(4, 0))
        bind_scroll(pane)
        pane.bind("<Configure>", fit)
        panel.bind("<Configure>", fit)
        self.after_idle(fit, None)

    def _accessory_hint(self):
        var = tk.StringVar(value=ACCESSORY_HINT["nearest"])
        self.accessory_var.trace_add(
            "write", lambda *_: var.set(ACCESSORY_HINT.get(self.accessory_var.get(), "")))
        return var

    # ------------------------------------------------------------ 交互 -> 计算
    def _cancel_preview(self):
        # 先让计算中的旧结果失效，包括下一次输入未通过校验的情况。
        self.token += 1
        self.busy = False
        if self.debounce is not None:
            self.after_cancel(self.debounce)
            self.debounce = None

    def _discard_preview(self):
        self.preview = self.last_plan = None
        self.selected_bone = self.bone_info = None
        self.pick_lines = []
        self._describe_bone()
        self._fill_table([], None)
        self._set_warnings([])
        self._schedule_redraw()

    def _path_edited(self, *_):
        self.previous_rows = {}
        self.shown_rows = {}
        self.preview_zoom = 1.0
        self.pan = (0.0, 0.0)
        self._discard_preview()
        self._changed()

    def _changed(self, *_):
        """控件变化：先取消上一个待办，再延迟触发（避免拖 Spinbox 时狂算）。"""
        self._cancel_preview()
        if not self.close_pending:
            self.debounce = self.after(DEBOUNCE_MS, self._kick)

    def _sync_output(self, source: Path):
        current = self.outdir_var.get().strip()
        default = app_paths.test_runs_dir() / source.stem
        if not current or Path(current) == self.default_outdir:
            self.outdir_var.set(str(default))
        self.default_outdir = default

    def _browse(self):
        path = filedialog.askopenfilename(
            title="选择 PMX", filetypes=[("PMX 模型", "*.pmx"), ("所有文件", "*.*")])
        if path:
            self.path_var.set(path)
            self._kick()

    def _browse_dir(self):
        path = filedialog.askdirectory(title="导出目录")
        if path:
            self.outdir_var.set(path)

    def _params(self, source: Path) -> dict | None:
        mode = self.mode_var.get()
        try:
            if self.auto_scale_var.get():
                target = float(self.height_var.get())
                scale = export_obj.auto_scale(source, target, self._model(source))
                self.scale_var.set(str(scale))
            else:
                scale = float(self.scale_var.get())
            min_weight = float(self.min_weight_var.get())
            clavicle_trim = float(self.clavicle_trim_var.get())
        except (ValueError, PMXError, OSError) as exc:
            self.status_var.set(f"请检查模型或数值参数。{exc}")
            return None
        if not all(math.isfinite(n) for n in (scale, min_weight, clavicle_trim)):
            self.status_var.set("参数必须是有限数字")
            return None
        if min_weight < 0:
            self.status_var.set("最小权重不能为负")
            return None
        if scale <= 0:
            self.status_var.set("scale 必须大于 0")
            return None
        if clavicle_trim < 0.0:
            self.status_var.set("锁骨裁剪阈值不能为负")
            return None
        return {"scale": scale, "min_weight": min_weight,
                "humanoid_only": mode == "humanoid",
                "filter_useless": mode != "full",
                "accessory_parent": self.accessory_var.get(),
                "keep_guides": self.keep_guides_var.get(),
                "enhance_skin": self.enhance_skin_var.get(),
                "clavicle_trim_cm": clavicle_trim}

    def _source(self) -> Path | None:
        raw = self.path_var.get().strip()
        if not raw:
            self.status_var.set("先选择 PMX 文件")
            return None
        try:
            path = Path(raw).expanduser().resolve()
            if not path.is_file():
                self.status_var.set(f"文件不存在：{path}")
                return None
            self._sync_output(path)
        except (OSError, ValueError, RuntimeError) as exc:
            self.status_var.set(f"模型路径无效：{exc}")
            return None
        return path

    def _model(self, path: Path, digest=None):
        """同路径替换且保留时间戳时，仍能识别模型内容的变化。"""
        digest = digest or run_model.file_digest(path)
        cached = self.model_cache
        if cached and cached[:2] == (path, digest):
            return cached[2]
        model = load_pmx(path)
        self.model_cache = (path, digest, model)
        return model

    def _kick(self):
        self._cancel_preview()
        if self.close_pending:
            return
        source = self._source()
        params = self._params(source) if source else None
        if source is None or params is None:
            self._discard_preview()
            return
        mine = self.token
        self.busy = True
        if not self.job_title:
            self.status_var.set("计算中…")
        threading.Thread(target=self._worker, args=(mine, source, params),
                         daemon=True).start()

    def _worker(self, mine: int, source: Path, params: dict):
        started = time.perf_counter()
        try:
            plan = export_obj.build_plan(source, model=self._model(source), **params)
            # 坐标换算（2 万多顶点）也不便宜，一起放在线程里，界面只负责画线
            preview = build_preview(plan)
            payload = (mine, plan, preview, params, None,
                       time.perf_counter() - started)
        except Exception as exc:                      # 线程边界：异常要送回界面
            payload = (mine, None, None, params, f"{type(exc).__name__}: {exc}", 0.0)
        self.results.put(payload)

    def _poll(self):
        try:
            self._drain_results()
        finally:
            if self.close_pending and not self.job_title:
                self.destroy()
            else:
                self.after(100, self._poll)

    def _drain_results(self):
        try:
            while True:
                payload = self.results.get_nowait()
                if payload[0] == self.token:
                    self._render(*payload[1:])
        except queue.Empty:
            pass
        self._drain_log()
        try:
            code, = self.done_q.get_nowait()
        except queue.Empty:
            pass
        else:
            self._finish_job(code)

    # ------------------------------------------------------------------ 渲染
    def _render(self, plan, preview, params, error, elapsed):
        self.busy = False
        if error:
            self._discard_preview()
            self.status_var.set(f"计算失败：{error}")
            self._set_warnings([error])
            return
        self.last_plan = plan
        self.preview = preview
        self.selected_bone = self.bone_info = None
        self.pick_lines = []
        self._describe_bone()
        rows = plan_rows(plan)
        self.previous_rows = self.shown_rows
        base = self.base_rows if self.base_rows is not None else self.previous_rows
        self._fill_table(rows, base)
        if self.base_rows is None:
            self.base_label.configure(text="基准：上一次计算（可点「钉住为基准」固定）")
        self._set_warnings(plan.warnings)
        changed = [f"身高 {preview['body_height']:.2f} cm", f"蒙皮 {plan.skin_count} 骨",
                   f"扭转 {len(plan.twists)} 骨", "增强开启" if params["enhance_skin"] else "增强关闭"]
        self.shown_rows = {name: value for _g, name, value, _t in rows}
        self._schedule_redraw()
        if not self.job_title:      # 动作在跑时别把「3ds Max 装配…」覆盖掉
            self.status_var.set(
                f"{' · '.join(changed)}    用时 {elapsed * 1000:.0f} ms")

    def _fill_table(self, rows, base):
        self.tree.delete(*self.tree.get_children())
        seen_group = None
        for group, name, value, text in rows:
            shown = group if group != seen_group else ""
            seen_group = group
            base_value = (base or {}).get(name)
            if base_value is None:
                base_text, delta = "", ""
            else:
                diff = value - base_value
                base_text = f"{base_value:g}"
                # 用三角而不是 +30：Tk 会把看着像数字的串转回 int，正号会丢
                delta = "—" if diff == 0 else ("▲" if diff > 0 else "▼") + f"{abs(diff):g}"
            tags = ("group",) if shown else ()
            self.tree.insert("", "end", text=shown, tags=tags,
                             values=(name, text, base_text, delta))

    def _set_warnings(self, warnings):
        self.warn_text.configure(state="normal")
        self.warn_text.delete("1.0", "end")
        self.warn_text.insert("1.0", "\n".join(warnings) if warnings
                              else "（无警告）")
        self.warn_text.configure(state="disabled")
        self.nb.tab(self.warn_tab, text=f" 警告 {len(warnings)} ")

    def _pin_base(self):
        if self.last_plan is None:
            self.status_var.set("还没有可钉住的结果")
            return
        self.base_rows = dict(self.shown_rows)
        self.base_label.configure(text="基准：已钉住（下面钉住时的参数组合）")
        self._fill_table(plan_rows(self.last_plan), self.base_rows)

    def _clear_base(self):
        self.base_rows = None
        if self.last_plan is not None:
            self._fill_table(plan_rows(self.last_plan), self.previous_rows)
        self.base_label.configure(text="基准：未钉住（Δ 与上一次计算相比）")


def main(argv):
    path = Path(argv[1]) if len(argv) > 1 else None
    App(path).mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
