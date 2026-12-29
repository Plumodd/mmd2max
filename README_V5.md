# mmd2max v5

把 MMD 的 PMX 2.0 / 2.1 角色模型导入 3ds Max 2022。程序生成 OBJ、贴图和骨架数据表，自动创建 Biped、绑定 Skin、装配 Morpher 表情，并可生成物理代理。PMD 需要先在模型编辑器中另存为 PMX。

## 当前开发版的蒙皮与膝部修形

仓库根目录的 `mmd2max.exe` 已包含以下改动。旧场景会保留原来的修改器和贴图连接。需要使用新版绑定时，请在独立目录重新导出 PMX，再装配为新的 Max 文件。

Max 导入器会把底色位图的 Alpha 通道接入物理材质的 Cutout 或标准材质的不透明度贴图。眼罩网纱、丝带、头发高光和重叠衣料可以保留透明边缘。原 PNG 和 UV 不变。检查报告会核对底色贴图数、已连接的透明通道数、缺失文件和材质错误。MMD 球面高光与 Toon 着色效果仍需按所用渲染器调整。

GUI 在生成脚本和装配前会核对源文件、导出参数与数据表。切换同名模型时，请改用另一个输出目录，或先备份已有成果再确认覆盖。

导出时默认启用蒙皮增强。程序按每侧的实际骨长和截面选择连续的膝部网格，分开处理髌骨前方的体积和膝窝后方的折叠。向后屈膝时，折痕由内向外延伸，接触区两壁共享一条缓弧。中等屈膝时按小腿本身的轴向和静止半径恢复肌腹，深屈时将峰顶分摊到相邻截面，避免膝下出现突出的尖角。符合条件的贴身重合层使用相同位移。识别到同侧短裤口和完整腿带后，深屈膝也会调整这两层衣料。

在 3ds Max 2022 中退出 Biped 的 Figure 模式，转动 `Bip001 L Calf` 或 `Bip001 R Calf`。先看 65°、90° 和 115°，再检查 130°，最后回到直腿。左右独立，控制器读取骨骼相对角度。修改器堆栈中的 `Knee Contact` 在 Skin 下方，和表情 Morpher 分开。可以临时关闭它比较同姿势下的变化。不要在 Skin 上方再手动叠加一次同样的修形。

- `<模型名>_knee_poses.tsv` 记录各角度的稀疏顶点位移。没有符合条件的闭合膝部截面时会跳过这项修形。不要把另一份模型的校正表复制过来。
- `<模型名>_source_audit.json` 记录源文件中的可疑骨骼继承、IK、关节和贴图引用。报告不会改写原始 PMX。
- 这套算法使用姿势修形，未计算软组织动力学或全身布料碰撞。极限深蹲、鞋跟与裙摆、模型自带的重叠装饰需要单独检查。原网格较稀疏时轮廓仍可能有折角。
- 实现参考了 [character-rig-craft 的修形与验收建议](https://github.com/YILING0013/character-rig-craft/blob/main/references/corrective-deformation.md) 和 [姿势空间变形](https://www.scribblethink.org/Work/PSD/PSD.pdf)。使用原生 Morpher 和 Biped 控制器，不需要另外安装插件。

---

## 一、两种用法

### 1. 不需要 Python：双击 `mmd2max.exe`

- **双击** → 图形界面（选 PMX、调参数、点导出/装配）
- **命令行**（同一个 exe，三种子命令）：

```
mmd2max.exe --model "D:/models/角色.pmx"
mmd2max.exe --model "D:/models/角色.pmx" --drop-guides
mmd2max.exe --obj-run "test_runs/角色" 角色 --shot
```

### 2. 有 Python 3.8+（含 tkinter）：源码版

- 双击 `启动GUI.bat`，或 `python tools/gui.py [模型.pmx]`
- 命令行：`python tools/run_model.py <pmx> [参数]` 导出，`python tools/obj_run.py <产物目录> <模型名> [参数]` 装配

| 参数 | 作用 |
| --- | --- |
| `--drop-guides` | 不导出辅助骨（IK / 物理哑骨 / 表情骨等） |
| `--height N` | 目标身高厘米数，默认 160 |
| `--min-weight N` | 权重剪枝阈值，默认 0 |
| `--no-skin-enhance` | 导出时关闭额外蒙皮增强和膝部姿势修形 |
| `--overwrite` | 仅用于导出，允许替换来自另一目录的同名模型产物 |
| `--compare-textures` | 在源文件审计中逐像素对比候选重复 PNG，最多两对 |
| `--shot` | 装配结束后出视口截图 |
| `--physics` | 生成物理刚体代理 |
| `--no-skin` | 装配时不绑 Skin |
| `--gen-only` | 只生成交互式 MAXScript，不启动 3ds Max |
| `--manual` | 启动 Max 后交给用户操作，不轮询或自动退出 |
| `--quit` | 装配结束后让 3ds Max 自己退出（默认**保留现场**供检视） |

GUI 里点「导出并装配」已把两步串好，一般不用手打命令行。

**附属骨改挂**（GUI 的 `nearest` / `hierarchy` 单选，命令行第 7 参数）：决定裙摆、
领口、头发等附属骨链根挂到哪根 Biped 骨。默认 `nearest` 只把「PMX 原父在腰以下
（Pelvis / Spine）」的链根按几何最近提级；原父已是胸腔及以上
（Spine1 / Spine2 / Neck / Head）的链根一律保持 PMX 原父，避免领口骨被几何吸附
到脖子上。`hierarchy` 则所有附属骨都跟随原作者层级。
**注意：策略是在导出时算进 `bones.tsv` 的 `max_parent` 列的，改策略或升级版本后
必须重新导出 PMX 才生效**；拿旧产物重新装配不会重算父级。

**锁骨权重裁剪**（可选，默认关）：MMD 原作者常把锁骨内侧到上胸一片刷给「左肩/右肩」
骨（抬臂时领口跟随）；转成 Biped 后 `Bip001 L/R Clavicle` 成了整条手臂的根，
转动会同时甩手臂并带上胸，观感上像带错了权重。这是**动画意图的取舍，不是缺陷**，
原 PMX 与导出产物逐顶点完全一致。若确实想让胸腔完全不跟锁骨走，可开这个开关：

| 入口 | 写法 |
| --- | --- |
| GUI | 「锁骨权重裁剪（cm，0=关）」输入框 |
| 命令行导出 | `python -m mmd2max.export_obj <pmx> <目录> ... --clavicle-trim 2` |
| 一条龙 / exe | `mmd2max.exe --model <pmx或目录> --clavicle-trim 2` |

`T` 是裁剪宽度（厘米）：右肩裁 `x > −T`、左肩裁 `x < T` 的顶点，被裁掉的肩骨权重
按该顶点其余骨的原权重比例重新分配（权重总和不变，主要由「上半身2 / Bip001 Spine1」
接手）。林尼 24037 顶点的实测影响面：

| T | 影响顶点 | 让出权重 | 其中主控(≥0.5) |
| --- | --- | --- | --- |
| 0（只削越中线） | 129 | 2.9 | 0 |
| 2（默认示例） | 404 | 26.2 | 0 |
| 4 | 941 | 102.4 | 12 |
| 6 | 1197 | 203.9 | 92 |

温和档（T≤2）不动任何主控顶点，大概率看不出变化；要明显改善需 T≥4，代价是
明显偏离原作者绑定。**改了必须重新导出 PMX 才生效**——阈值在导出时算进
`weights.tsv`，装配侧改不动；`MMD2MAX.CFG` 里没有这个键，避免误以为改配置能切换。
导出产物 `<名>_meta.tsv` 的 `clavicle_trim_cm` 一行记录这一份是按哪个 T 导的。

---

## 二、产物写在哪

默认全部写在 **exe / 仓库自己所在目录**：

```
test_runs/<模型名>/    OBJ / MTL / 贴图 / 各种 .tsv / mmd2max_run.ms / <模型名>.max / shots/
```

想让产物落到别的盘，设环境变量 `MMD2MAX_APP_DIR=D:/输出根`，不用改代码。

---

## 三、改骨骼分类 / Biped 映射，不用重新打包

在 exe 旁边建 `mmd2max\configs\` 并放入三份 JSON（`pmx_definition.json`、`biped_definition.json`、`biped_to_pmx_mapping.json`），程序优先读你放的这一份；没有才用包内自带那份。源码版直接改 `mmd2max/configs/`。

---

## 四、边界（必须说清）

1. **3ds Max 本体装不进 exe**。目标机器仍需 3ds Max 2022，程序会自动发现安装位置（不写死 C 盘路径）。没装 Max 时导出段照跑，装配段会报「找不到 3dsmax.exe」。
2. **onefile 是 2 个进程**（引导进程 + 真正干活的）。要强制结束请用「任务管理器 → 结束进程树」或 `taskkill /T`。
3. 杀毒软件 / SmartScreen 可能拦未签名的单文件 exe（onefile 会在临时目录自解压）。这是打包方式的固有现象；介意就用源码版 + `启动GUI.bat`。
4. 自动装配只重置无文件名、无物体且无未保存更改的空场景。已有场景会中止自动装配。手动加载请先用 `--gen-only` 生成交互脚本，遇到已有场景时会先询问。装配默认保留现场，`--quit` 仅用于本次自动启动的空白进程，不能和 `--gen-only` 或 `--manual` 同时使用。

---

## 五、目录结构（最小核心）

```
mmd2max_v5/
├── mmd2max.exe              单文件可执行（GUI + 命令行）
├── README_V5.md             本文
├── 启动GUI.bat              源码版 GUI 启动器
├── mmd2max/                 Python 包
│   ├── *.py                 导出、语义映射、坐标、判据、配置路径
│   └── configs/*.json       骨骼定义 / Biped 映射（唯一事实来源）
├── scripts/
│   └── max_import_obj.ms    3ds Max 装配脚本模板
└── tools/
    ├── mmd2max_exe.py       exe 入口（三种跑法）
    ├── gui.py / run_model.py / obj_run.py
    ├── desktop.py / uia_dialog.py    Windows 弹窗处理
    └── check_ms.py / check_verdicts.py  运行期静态体检与判据汇总
```

依赖：**全部 Python 标准库**（GUI 用 tkinter），无第三方包。PyInstaller 只是构建工具，不进运行路径。

---

## 六、重建 exe

在一次性 venv 里构建，避免污染运行目录。Windows 下 `--add-data` 必须用**绝对路径**（相对路径会按 `--specpath` 解析，实测报 `Unable to find …\scripts`）：

```bat
python -m venv %TEMP%\mmd2max_build_venv
%TEMP%\mmd2max_build_venv\Scripts\python -m pip install pyinstaller

%TEMP%\mmd2max_build_venv\Scripts\python -m PyInstaller --noconfirm --clean ^
  --onefile --console --name mmd2max --paths ".;tools" ^
  --add-data "<v5绝对路径>\scripts;scripts" ^
  --add-data "<v5绝对路径>\mmd2max\configs;mmd2max\configs" ^
  --distpath <构建目录>\dist --workpath <构建目录>\build --specpath <构建目录> ^
  tools\mmd2max_exe.py
```

几条不能改的口径：

- **`--console` 而非 `--windowed`**：窗口化会把 `sys.stdout` 变成 None，而导出/装配整条链路靠 print 报数。
- **不用 `-OO`**：`run_model.main()` 的用法文本就是它的 `__doc__`，优化掉 docstring 会删掉参数提示。
- **`multiprocessing.freeze_support()` 必须是入口 `__main__` 第一句**：`export_obj.export()` 用 `ProcessPoolExecutor`，Windows 只有 spawn，冻结后子进程就是这个 exe 自己；不先认下来会 `BrokenProcessPool`。
- 构建 Python 必须带 **tkinter**（打 GUI）。

---

## 七、自检口径

不是「exe 能双击就算好」，而是**源码跑 vs exe 跑逐字节对撞**：同一份 PMX、同一组开关，两边各导一遍，整目录（含贴图）比哈希；差异只允许来自根路径字符串。exe 还应能自己驱动 3ds Max 跑完整一轮装配并让判据全绿。
