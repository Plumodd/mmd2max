# mmd2max v5 进阶指南

[返回首页](README.md) · [参数与路径](#options) · [绑定与修形](#knee) · [验收与排错](#checks) · [源码与构建](#build)

第一次使用可从[图形界面](README.md#第一次使用)开始。下面的命令在 Windows PowerShell 中运行。示例假设 `Demo.pmx` 与 `mmd2max.exe` 位于同一目录，模型与贴图需要自行准备。

<a name="options"></a>

## 参数与输出路径

### 先导出，再装配

```powershell
.\mmd2max.exe --model ".\Demo.pmx" --height 160
.\mmd2max.exe --obj-run ".\test_runs\Demo" "Demo" --shot
```

`--model` 接受一个 PMX 文件，也接受只含一个 PMX 的目录。它生成 OBJ、MTL、贴图副本、数据表和 `mmd2max_run.ms`，到此不会启动 Max。`--obj-run` 的两个位置参数分别是导出目录和**不带扩展名的模型名**。它会按本次选项重新生成脚本。

| 导出选项 | 作用 |
| --- | --- |
| `--height 160` | 按目标身高换算比例，单位为厘米，默认 160 |
| `--min-weight 0` | 设定骨骼总权重阈值，默认 0。调高前先检查手指、衣袖和小饰件 |
| `--drop-guides` | 移除没有蒙皮权重和刚体的辅助节点 |
| `--clavicle-trim 2` | 在身体中线附近裁剪锁骨影响，单位为厘米，默认 0 表示关闭 |
| `--no-skin-enhance` | 关闭额外的关节、衣袖、硬饰件蒙皮处理和膝部姿势修形 |
| `--compare-textures` | 在源模型检查中逐像素比较可能重复的 PNG，最多两对 |
| `--overwrite` | 允许替换记录为来自其他路径的同名导出。操作前先备份手工修改的文件 |

| 装配选项 | 作用 |
| --- | --- |
| `--shot` | 将视口截图保存到导出目录下的 `shots/` |
| `--no-skin` | 只检查导入和建骨流程，跳过 Skin 绑定 |
| `--physics` | 创建刚体及关节代理。导出时也传入此选项，可让两个阶段生成的脚本设置一致 |
| `--gen-only` | 只生成供手动运行的交互脚本，对应界面的「② 生成 .ms」 |
| `--manual` | 启动交互式 Max，后续交给操作者，程序不再轮询结果 |
| `--quit` | 自动装配结束后退出本次启动的 Max 进程，适用于批量测试 |

`--gen-only`、`--manual`、`--quit` 三者互斥。默认自动装配会保留 Max 窗口。自动模式只允许重置无文件名、无物体且没有未保存更改的空场景。手动执行脚本前先保存当前工作，在空场景里运行本次生成的 `mmd2max_run.ms`。

### 换盘或指定 Max 版本

默认根目录是 EXE 所在目录，源码版使用仓库根目录。设置以下环境变量后，在**同一个 PowerShell 窗口**中启动程序。按本机情况替换两个路径。

```powershell
$env:MMD2MAX_APP_DIR = "D:\MMDWork"
$env:MMD2MAX_MAX_EXE = "C:\Program Files\Autodesk\3ds Max 2022\3dsmax.exe"
.\mmd2max.exe
```

本例的默认输出为 `D:\MMDWork\test_runs\Demo\`。图形界面也可以直接修改「输出目录」。未指定程序路径时，工具会检查注册表和常见安装目录，优先寻找 3ds Max 2022。

<a name="knee"></a>

## 绑定与修形

### 选择骨骼层级

图形界面默认使用 `useful` 骨架模式和 `nearest` 附属骨改挂。建议先在「预览」中检查链根的计划父级，再决定是否切换。

- **`nearest`** 允许腰部附近符合条件的独立骨链改挂到较近的脊柱骨。原本跟随上胸、颈部或头部的链根保留原有父级关系，减少领口被带向脖子的情况。
- **`hierarchy`** 按原模型的父子关系处理附属骨。需要保留原作者设计的跟随方式时，可以切换后对比。

父级结果写入 `<模型名>_bones.tsv` 的 `max_parent` 列。身高、层级、权重和修形参数在导出时计算。更改这些选项后请重新执行「① 导出 OBJ+TSV」，再装配新场景。旧场景里的修改器和材质连接会保持原样。

### 检查膝窝与小腿

默认启用「优化关节、衣袖和硬饰件蒙皮」。程序根据左右腿各自的骨长和网格截面计算修形，让膝窝从内侧开始贴合，维持膝盖前方和小腿的体积。符合条件的重合层、短裤口和腿带也会跟随调整。

1. 在 3ds Max 中退出 Biped 的 Figure 模式。选中 `Bip001 L Calf` 或 `Bip001 R Calf`。
2. 从侧面依次观察约 65°、90°、115° 和 130° 的屈膝姿势，再伸直。检查膝窝是否出现尖角、小腿是否突然变窄、衣料是否穿插。
3. 保持同一姿势，切换 Skin 下方的 `Knee Contact` 修改器比较效果。它由两侧骨骼的相对角度分别驱动，独立于表情 Morpher。无需在 Skin 上方重复添加。

`<模型名>_knee_poses.tsv` 保存各个姿势的顶点位移，只适用于对应网格。没有符合条件的连续闭合截面时会跳过这项修形。网格过疏、深蹲时的裙摆碰撞等情况仍需手工检查。

这部分实现参考了 [character-rig-craft 的修形建议](https://github.com/YILING0013/character-rig-craft/blob/main/references/corrective-deformation.md) 与 [Pose Space Deformation](https://www.scribblethink.org/Work/PSD/PSD.pdf)。修形使用 Max 原生 Morpher 和 Biped 控制器，无需额外插件。

### 调整上胸跟随

转动锁骨时，部分 PMX 模型的领口或上胸会跟着移动。先检查原模型的肩骨权重。若希望减少这种牵动，可在「锁骨权重裁剪」输入 `2` 厘米，再与关闭裁剪的结果对比。

程序将中线附近被裁掉的肩骨权重按比例分配给该顶点的其他骨骼。宽度越大，越可能改变原有的抬臂效果。导出后可在 `<模型名>_meta.tsv` 中查看 `clavicle_trim_cm`，在 `<模型名>_weights.tsv` 中核对权重。

<a name="checks"></a>

## 验收与排错

完成自动装配后，先查看本轮 `MMD2MAX.CHECK`。`PASS` 表示该项通过，`FAIL` 表示检查失败，`SKIP` 表示本轮没有执行该项。例如模型没有顶点表情时，对应的 Morpher 检查可能跳过。即使已有 `.max` 文件，也需要核对失败项和实际姿势。

| 遇到的情况 | 建议检查 |
| --- | --- |
| 找不到 `3dsmax.exe` | 确认本机已安装 Max，按上文指定 `MMD2MAX_MAX_EXE` 的完整路径 |
| 提示同名模型或参数变化 | 选择新输出目录，重新导出。`mmd2max_export.json` 记录来源、参数和数据表校验信息 |
| 骨骼、IK 或关节跟随异常 | 先看「警告」和 `<模型名>_source_audit.json`，核对源 PMX 的父级、继承和 IK 设置。检查过程不会改写原 PMX |
| 丝带、网纱或发梢显示黑边 | 先查 `textures/` 是否缺图，再查原图 Alpha。物理材质看 Cutout，标准材质看 Opacity。转移工程后按需重新链接贴图 |
| 装配中止或未生成检查表 | 先看界面「输出」和 `<模型名>_objrun.log`。如有错误截图，再查 `shots/` |
| 检查项失败 | 按 `MMD2MAX.CHECK` 的阶段和检查名，核对 `MMD2MAX.VERDICTS` 中的预期值与 `MMD2MAX.REPORT` 中的实测值 |

[反馈问题](https://github.com/Plumodd/mmd2max/issues)时请附程序版本或提交号、Max 版本、操作步骤和相关失败行。可附局部截图，请先移除私人路径，确认素材允许公开。

<a name="build"></a>

## 源码运行与构建

在完整项目根目录运行。日常使用只依赖 Python 标准库，图形界面需要 Tkinter。以下命令使用 Windows Python 启动器，已用 Python 3.12 测试。

```powershell
# 双击 启动GUI.bat 也可以打开界面
py -3 tools/gui.py

# 或逐步执行导出、装配
py -3 tools/run_model.py ".\Demo.pmx"
py -3 tools/obj_run.py ".\test_runs\Demo" "Demo" --shot
```

### 关键文件

| 路径 | 用途 |
| --- | --- |
| [mmd2max/](mmd2max/) | PMX 读取、骨骼映射、蒙皮处理和导出 |
| [mmd2max/configs/](mmd2max/configs/) | PMX 骨骼定义、Biped 定义与映射表 |
| [tools/gui.py](tools/gui.py) | 界面与预览 |
| [tools/run_model.py](tools/run_model.py) · [tools/obj_run.py](tools/obj_run.py) | 命令行导出与场景装配 |
| [scripts/max_import_obj.ms](scripts/max_import_obj.ms) | Max 端建骨、绑定、材质和验收脚本模板 |
| [tools/mmd2max_exe.py](tools/mmd2max_exe.py) | 单文件版入口 |
| [tests/](tests/) | 回归测试 |

要在单文件版中自定义骨骼映射，请将 [configs](mmd2max/configs/) 里的 `pmx_definition.json`、`biped_definition.json` 和 `biped_to_pmx_mapping.json` 一起复制到输出根目录下的 `mmd2max\configs\`，再编辑副本。程序优先读取这套配置，无需重新打包。

### 测试和打包

```powershell
py -3 -B -m unittest discover -s tests
py -3 -B tools/check_ms.py scripts/max_import_obj.ms
```

以下命令将构建依赖和产物放在 `outputs/` 下，生成 `outputs\dist\mmd2max.exe`。请使用含 Tkinter 的 Python 环境。

```powershell
$root = (Get-Location).Path
$out = Join-Path $root "outputs"
py -3 -m venv "$out\build-env"
$python = "$out\build-env\Scripts\python.exe"
& $python -m pip install pyinstaller
& $python -m PyInstaller --noconfirm --clean --onefile --console `
  --name mmd2max --paths ".;tools" `
  --add-data "$root\scripts;scripts" `
  --add-data "$root\mmd2max\configs;mmd2max\configs" `
  --distpath "$out\dist" --workpath "$out\work" --specpath "$out\spec" `
  "$root\tools\mmd2max_exe.py"
```

保留 `--console` 以输出装配日志，使用绝对路径打包脚本和配置。入口中的 `multiprocessing.freeze_support()` 用于 Windows 多进程导出，`-OO` 会移除帮助文本所依赖的文档字符串。

发布前，用同一份 PMX 和相同参数分别运行源码版和 EXE。对比导出的网格、权重表和贴图，再用 EXE 调用 Max，核对场景、检查表和视口截图。
