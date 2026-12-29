# mmd2max

把 MMD 的 **PMX 角色模型**转换为可编辑的 **3ds Max 2022 场景**。在窗口里检查骨骼和权重，装配后就能用 Biped 摆姿势、用 Skin 调蒙皮、用 Morpher 调表情。

**[下载 Windows 版](https://raw.githubusercontent.com/Plumodd/mmd2max/main/mmd2max.exe)**　·　[下载完整项目 ZIP](https://github.com/Plumodd/mmd2max/archive/refs/heads/main.zip)　·　[进阶指南](README_V5.md)　·　[反馈问题](https://github.com/Plumodd/mmd2max/issues)

## 第一次使用

准备好 PMX 2.0 或 2.1 文件，保留模型包里原有的贴图目录。单文件版无需安装 Python。预览和导出可以独立运行，生成 `.max` 需要本机安装 **3ds Max 2022**。

1. **选模型**　把 `mmd2max.exe` 放在可写的文件夹里，双击运行，点「浏览…」选中 `.pmx`。
2. **看绑定**　首次使用保留默认参数。在「预览」里点一根骨骼，查看对应的 Biped 名称、父级和受影响的顶点。打开「警告」检查源模型。
3. **导出并装配**　点「① 导出 OBJ+TSV」，完成后直接点「③ 跑 3ds Max → .max」。程序会生成脚本、启动 Max 并保存场景。只有想手动运行脚本时才需要「② 生成 .ms」。
4. **检查结果**　点「打开输出目录」。例如 `Demo.pmx` 默认生成 `test_runs/Demo/Demo.max`。同时查看 `MMD2MAX.CHECK`，有 `FAIL` 时按对应条目排查。

![mmd2max 的预览窗口，选中左小腿后显示对应的 Biped 骨骼、父级、起止点和蒙皮权重](docs/images/rig-preview.png)

*图中选中了左小腿。蓝色表示权重低，红色表示权重高。切换正视、侧视或顶视，可检查关节位置和骨骼朝向。*

## 在 Max 里可以调什么

| 部位 | 装配结果 | 建议先试 |
| --- | --- | --- |
| 身体与附属骨 | 人形主骨拟合到 Biped，头发、裙摆等附属骨保留为 Bone | 转头、抬臂，检查头发和领口跟随 |
| 蒙皮与膝盖 | 用 Skin 绑定网格，给符合条件的膝部添加 `Knee Contact` 修形 | 退出 Figure 模式，弯曲左右小腿，观察膝窝折痕和小腿轮廓 |
| 表情 | 将 PMX 顶点表情导入 Morpher | 拖动眨眼或口型通道，检查眼睑和嘴角 |
| 材质与贴图 | 复制贴图，将底色图的 Alpha 接到材质透明通道 | 检查发梢、网纱和丝带的透明边缘 |

移动场景时请一起带走 `textures/`。修改身高、骨骼层级或蒙皮选项后，从第①步重新导出。已经手工调整过的 `.max` 请先另存，避免再次装配时覆盖。

## 命令行

在 `mmd2max.exe` 所在目录打开 PowerShell。将示例中的 `Demo.pmx` 换成自己的文件，第二条命令里的目录和模型名也要对应修改。

```powershell
.\mmd2max.exe --model ".\Demo.pmx"
.\mmd2max.exe --obj-run ".\test_runs\Demo" "Demo" --shot
```

第一条只导出数据和脚本。第二条调用 Max 装配，保存视口截图到 `shots/`，默认保留 Max 窗口供检查。

## 适用范围

- PMD 模型请先另存为 PMX。工具处理角色绑定和顶点表情，不导入 VMD 动作。
- 可选的物理代理用于后续设置刚体和关节。布料碰撞、极限姿势以及 MMD 的 Toon 和球面高光仍需在目标场景中调整。
- 已在 Windows 和 3ds Max 2022 上验证。其他 Max 版本的兼容性尚未确认。

[参数与输出路径](README_V5.md#options)　·　[膝部修形](README_V5.md#knee)　·　[装配排错](README_V5.md#checks)　·　[从源码运行和构建](README_V5.md#build)
